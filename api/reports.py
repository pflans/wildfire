"""Reports: filtered list, detail with effective values, overrides, cover image, map settings,
versions, audit log, archive."""
import io
import json
import os

import marshmallow as ma
from PIL import Image
from flask import make_response, send_file

import db
import generation
import locations_of_concern
import mapping
import report_builder
import report_export
import report_fields
import report_render
import storage
from api import downloads
from api.blueprint import Blueprint
from api.context import database, not_found, request_actor
from api.errors import abort
from api.jobs import BulkEnqueueSchema, JobSchema, job_body
from api.pagination import ListArgsSchema, offset, page_envelope, page_schema, parse_sort

blp = Blueprint(
    "reports", __name__, url_prefix="/api/v1/reports",
    description="Property reports: versions, editable overrides, audit log, archive/restore, "
                "export",
)

SORT_FIELDS = tuple(db.REPORT_SORT_COLUMNS)
DEFAULT_SORT = "-updated_at"


def _split_statuses(raw):
    return [s.strip() for s in raw.split(",")]


# --- Schemas ---------------------------------------------------------------------------------

class ReportSummarySchema(ma.Schema):
    id = ma.fields.Integer(required=True)
    objectid = ma.fields.Integer(required=True)
    address = ma.fields.Raw(allow_none=True)
    parcel_id = ma.fields.Raw(allow_none=True)
    building_id = ma.fields.Raw(allow_none=True)
    assessor = ma.fields.Raw(allow_none=True)
    assess_date = ma.fields.Raw(
        allow_none=True, metadata={"description": "Assessment date, epoch milliseconds as in the source layer"})
    project_id = ma.fields.Integer(allow_none=True)
    profile = ma.fields.String(required=True, metadata={"description": "Effective profile"})
    template = ma.fields.String(
        required=True, metadata={"description": "The project's report template; home without a project"})
    status = ma.fields.String(required=True)
    current_version = ma.fields.Integer(allow_none=True)
    generated_at = ma.fields.String(allow_none=True, metadata={"description": "Latest version's generation time"})
    risk_rate = ma.fields.Raw(allow_none=True, metadata={"description": "Effective (override wins)"})
    total_score = ma.fields.Float(allow_none=True, metadata={"description": "Effective sum of the score components"})
    override_count = ma.fields.Integer(required=True)
    created_at = ma.fields.String(required=True)
    updated_at = ma.fields.String(required=True)
    last_error = ma.fields.String(
        allow_none=True,
        metadata={"description": "Error of the latest failed job; set only while status is failed"},
    )


class ReportVersionSummarySchema(ma.Schema):
    version = ma.fields.Integer(required=True)
    generated_at = ma.fields.String(allow_none=True)
    created_at = ma.fields.String(required=True)
    created_by = ma.fields.String(allow_none=True)
    storage_path = ma.fields.String(allow_none=True)


class AssetsSchema(ma.Schema):
    map_image = ma.fields.String(allow_none=True)
    streetview_image = ma.fields.String(allow_none=True)
    cover_image = ma.fields.String(allow_none=True, metadata={
        "description": "The version's cover: its uploaded cover image, else its street view photo"})


class ReportVersionSchema(ReportVersionSummarySchema):
    report_id = ma.fields.Integer(required=True)
    parcel_acres = ma.fields.Float(allow_none=True)
    building_sqft = ma.fields.Float(allow_none=True)
    map_image_path = ma.fields.String(allow_none=True)
    streetview_image_path = ma.fields.String(allow_none=True)
    streetview_status = ma.fields.String(allow_none=True)
    in_wui_zone = ma.fields.Boolean(allow_none=True)
    fire_station_distance_mi = ma.fields.Float(allow_none=True)
    fire_station_name = ma.fields.String(allow_none=True)
    historical_fires = ma.fields.List(ma.fields.Raw(), required=True)
    site_slope_building_deg = ma.fields.Float(allow_none=True)
    site_slope_parcel_deg = ma.fields.Float(allow_none=True)
    locations_of_concern = ma.fields.List(ma.fields.Dict(), required=True)
    lookup_failures = ma.fields.List(ma.fields.String(), required=True, metadata={
        "description": "Data lookups that failed while generating the version, e.g. the "
                       "locations of concern layers; their data is missing from it"})
    source_attributes = ma.fields.Dict(allow_none=True)
    assets = ma.fields.Nested(AssetsSchema, required=True)


class FieldValueSchema(ma.Schema):
    label = ma.fields.String(required=True)
    origin = ma.fields.String(required=True)
    kind = ma.fields.String(required=True)
    source = ma.fields.Raw(allow_none=True)
    override = ma.fields.Raw(allow_none=True)
    value = ma.fields.Raw(allow_none=True)
    overridden = ma.fields.Boolean(required=True)
    # The registry's validator limits, so clients validate as the PATCH does (null: no limit).
    min = ma.fields.Float(allow_none=True)
    max = ma.fields.Float(allow_none=True)
    min_length = ma.fields.Integer(allow_none=True)
    max_length = ma.fields.Integer(allow_none=True)
    group = ma.fields.String(allow_none=True, metadata={
        "description": "The report section an item score belongs to, e.g. Zone 1 (null: not an item)"})
    inverted = ma.fields.Boolean(metadata={
        "description": "An item score where 1 means no risk, so it adds 1 - value points"})


class OverrideSchema(ma.Schema):
    field = ma.fields.String(required=True)
    value = ma.fields.Raw(allow_none=True)
    created_by = ma.fields.String(allow_none=True)
    created_at = ma.fields.String(required=True)
    updated_at = ma.fields.String(required=True)


class CoverSchema(ma.Schema):
    source = ma.fields.String(required=True, metadata={
        "description": "Selected cover: streetview (default) or upload. Versions use it from "
                       "the next regeneration on"})
    upload_url = ma.fields.String(allow_none=True, metadata={
        "description": "The uploaded cover image, kept while Street View is selected (null: none)"})
    photo = ma.fields.String(allow_none=True, metadata={
        "description": "Key of the report photo the uploaded cover was copied from (null: a "
                       "file the user uploaded, or none)"})


class PhotoSchema(ma.Schema):
    key = ma.fields.String(required=True, metadata={
        "description": "<feature id>/<n>, e.g. marker-12/1. Stays the same across "
                       "regenerations while the feature keeps its photos"})
    layer = ma.fields.String(required=True, metadata={
        "description": "general_notes, recommendations (treatment polygons) or observations "
                       "(markers)"})
    label = ma.fields.String(required=True, metadata={
        "description": "The feature's label, e.g. General note 1 or Marker 3"})
    caption = ma.fields.String(allow_none=True, metadata={
        "description": "The note's text or the location's findings"})
    url = ma.fields.String(allow_none=True)


class PhotoListArgsSchema(ma.Schema):
    refresh = ma.fields.Boolean(load_default=False, metadata={
        "description": "Before the first version, fetch the photos from ArcGIS again instead "
                       "of listing the stored ones"})


class PhotoListSchema(ma.Schema):
    photos = ma.fields.List(ma.fields.Nested(PhotoSchema), required=True)


class MapLayersSchema(ma.Schema):
    show_parcels = ma.fields.Boolean(required=True, metadata={
        "description": "Draw the subject and surrounding parcel outlines"})
    show_footprints = ma.fields.Boolean(required=True, metadata={
        "description": "Draw the building footprint outline"})
    zoom = ma.fields.Integer(required=True, metadata={
        "description": "Satellite map zoom level; each step up halves the area shown"})


class MapSettingsSchema(ma.Schema):
    show_parcels = ma.fields.Boolean(required=True, allow_none=True, metadata={
        "description": "The report's override (null: use the default)"})
    show_footprints = ma.fields.Boolean(required=True, allow_none=True, metadata={
        "description": "The report's override (null: use the default)"})
    zoom = ma.fields.Integer(required=True, allow_none=True, metadata={
        "description": "The report's override (null: use the default)"})
    effective = ma.fields.Nested(MapLayersSchema, required=True, metadata={
        "description": "The values the next regeneration uses"})


class ReportDetailSchema(ReportSummarySchema):
    version_count = ma.fields.Integer(required=True)
    source_synced_at = ma.fields.String(allow_none=True, metadata={
        "description": "When the property's ArcGIS record was last synced (null if it never was)"})
    version = ma.fields.Nested(ReportVersionSchema, allow_none=True)
    fields = ma.fields.Dict(
        keys=ma.fields.String(), values=ma.fields.Nested(FieldValueSchema), required=True,
        metadata={"description": "Every editable field by name, in display order"},
    )
    overrides = ma.fields.List(ma.fields.Nested(OverrideSchema), required=True)
    cover = ma.fields.Nested(CoverSchema, required=True)
    map = ma.fields.Nested(MapSettingsSchema, required=True)


class AuditEventSchema(ma.Schema):
    id = ma.fields.Integer(required=True)
    occurred_at = ma.fields.String(required=True)
    actor = ma.fields.String(allow_none=True)
    action = ma.fields.String(required=True)
    entity_type = ma.fields.String(required=True)
    entity_id = ma.fields.Integer(allow_none=True)
    report_id = ma.fields.Integer(allow_none=True)
    project_id = ma.fields.Integer(allow_none=True)
    details = ma.fields.Dict(allow_none=True)


class _ReportFilterFields:
    """Filter fields and validators shared by the list and counts arguments."""

    q = ma.fields.String(metadata={"description": "Case-insensitive substring of address, parcel ID, or building ID"})
    status = ma.fields.String(metadata={
        "description": f"Comma-separated statuses ({', '.join(db.STATUSES)}). Default: all except archived",
    })
    project_id = ma.fields.Integer()
    risk_rate = ma.fields.String(metadata={"description": "Case-insensitive match on the effective rating"})
    total_score_min = ma.fields.Float(metadata={"description": "Inclusive"})
    total_score_max = ma.fields.Float(metadata={"description": "Inclusive"})
    generated_from = ma.fields.Date(metadata={"description": "Inclusive, UTC date of the latest version"})
    generated_to = ma.fields.Date(metadata={"description": "Inclusive, UTC date of the latest version"})

    @ma.validates("status")
    def _check_status(self, value, **kwargs):
        bad = [s for s in _split_statuses(value) if s not in db.STATUSES]
        if bad:
            raise ma.ValidationError(
                f"Unknown status {', '.join(repr(s) for s in bad)}. Allowed: {', '.join(db.STATUSES)}."
            )

    @ma.validates_schema
    def _check_ranges(self, data, **kwargs):
        lo, hi = data.get("total_score_min"), data.get("total_score_max")
        if lo is not None and hi is not None and lo > hi:
            raise ma.ValidationError("total_score_min must not exceed total_score_max.", "total_score_min")
        start, end = data.get("generated_from"), data.get("generated_to")
        if start is not None and end is not None and start > end:
            raise ma.ValidationError("generated_from must not be after generated_to.", "generated_from")


class ReportListArgsSchema(_ReportFilterFields, ListArgsSchema):
    sort = ma.fields.String(
        load_default=None,
        metadata={"description": f"Comma-separated, '-' for descending. Fields: {', '.join(SORT_FIELDS)}. "
                                 f"Default: {DEFAULT_SORT}. NULLs sort first ascending, last descending"},
    )


class ReportCountsArgsSchema(_ReportFilterFields, ma.Schema):
    pass


class RiskRateCountSchema(ma.Schema):
    risk_rate = ma.fields.String(allow_none=True, metadata={"description": "null: not rated"})
    count = ma.fields.Integer(required=True)


class ReportCountsSchema(ma.Schema):
    total = ma.fields.Integer(required=True, metadata={"description": "Reports matching every filter"})
    avg_total_score = ma.fields.Float(allow_none=True, metadata={"description": "Mean effective score of those reports"})
    statuses = ma.fields.Dict(
        keys=ma.fields.String(), values=ma.fields.Integer(), required=True,
        metadata={"description": "Count per status (every status present), ignoring the status filter"},
    )
    risk_rates = ma.fields.List(
        ma.fields.Nested(RiskRateCountSchema), required=True,
        metadata={"description": "Count per effective risk rating, ignoring the risk_rate filter"},
    )


class _VersionListArgsSchema(ListArgsSchema):
    sort = ma.fields.String(
        load_default=None,
        metadata={"description": "Field: version; '-' for descending. Default: -version"},
    )


class _AuditListArgsSchema(ListArgsSchema):
    sort = ma.fields.String(
        load_default=None,
        metadata={"description": "Field: id; '-' for descending. Default: -id (newest first)"},
    )


class UpdateReportSchema(ma.Schema):
    overrides = ma.fields.Dict(
        keys=ma.fields.String(), values=ma.fields.Raw(allow_none=True), required=True,
        metadata={"description": "Field name to new value; null clears that override. "
                                 f"Fields: {', '.join(report_fields.FIELDS)}, plus the item "
                                 "scores of the report's profile and the location:<id>:findings "
                                 "and location:<id>:recommendations texts of its current "
                                 "version's polygons and markers, the photo:<key> flags of "
                                 "its general note photos on vacant land reports (false hides "
                                 "the photo from the report), and the "
                                 "section:<id>:recommendations boxes of home reports, one "
                                 "recommendation per line (see the detail's fields). "
                                 "The summary_* fields edit the AI summary's text; null puts "
                                 "the AI text back"},
    )


COVER_SOURCES = ("streetview", "upload")
COVER_MAX_BYTES = 10 * 1024 * 1024
COVER_FORMATS = {"JPEG": ("jpg", "image/jpeg"), "PNG": ("png", "image/png")}


class CoverUploadSchema(ma.Schema):
    image = ma.fields.Raw(required=True, metadata={
        "type": "string", "format": "binary",
        "description": f"JPEG or PNG, at most {COVER_MAX_BYTES // (1024 * 1024)} MB"})


class SelectCoverSchema(ma.Schema):
    source = ma.fields.String(required=True, validate=ma.validate.OneOf(COVER_SOURCES))


class SelectCoverPhotoSchema(ma.Schema):
    photo = ma.fields.String(required=True, metadata={
        "description": "Key of one of the photos listReportPhotos lists"})


class StrictBoolean(ma.fields.Boolean):
    """Accept only JSON true/false; `1 == True` would otherwise slip through."""

    def _deserialize(self, value, attr, data, **kwargs):
        if not isinstance(value, bool):
            raise self.make_error("invalid", input=value)
        return value


class UpdateMapSettingsSchema(ma.Schema):
    show_parcels = StrictBoolean(allow_none=True, metadata={
        "description": "Draw the parcel outlines; null clears the override"})
    show_footprints = StrictBoolean(allow_none=True, metadata={
        "description": "Draw the building footprint; null clears the override"})
    zoom = ma.fields.Integer(
        strict=True, allow_none=True,
        validate=ma.validate.Range(mapping.MIN_ZOOM, mapping.MAX_ZOOM),
        metadata={"description": f"Satellite map zoom level, {mapping.MIN_ZOOM}-"
                                 f"{mapping.MAX_ZOOM} (default {mapping.DEFAULT_ZOOM}); "
                                 "null clears the override"},
    )

    @ma.validates_schema
    def _check_not_empty(self, data, **kwargs):
        if not data:
            raise ma.ValidationError(f"Set at least one of {', '.join(db.MAP_DEFAULTS)}.")


class RegenerateSchema(ma.Schema):
    resync = StrictBoolean(
        load_default=False,
        metadata={"description": "Re-fetch the property's ArcGIS attributes first "
                                 "(default profile only)"},
    )


class RegenerateReportsSchema(ma.Schema):
    report_ids = ma.fields.List(
        ma.fields.Integer(), required=True, validate=ma.validate.Length(min=1, max=1000),
        metadata={"description": "Reports to regenerate, from any projects (max 1000)"},
    )
    resync = StrictBoolean(
        load_default=False,
        metadata={"description": "Re-fetch ArcGIS attributes first (default-profile reports only)"},
    )


# --- Serialization helpers --------------------------------------------------------------------

def _version_summary(row):
    return {k: row[k] for k in ReportVersionSummarySchema().fields}


def _version_body(row):
    body = {k: row[k] for k in ReportVersionSummarySchema().fields}
    for col in (
        "report_id", "parcel_acres", "building_sqft", "map_image_path", "streetview_image_path",
        "streetview_status", "fire_station_distance_mi", "fire_station_name",
        "site_slope_building_deg", "site_slope_parcel_deg",
    ):
        body[col] = row[col]
    body["in_wui_zone"] = None if row["in_wui_zone"] is None else bool(row["in_wui_zone"])
    body["historical_fires"] = json.loads(row["historical_fires_json"] or "[]")
    body["locations_of_concern"] = storage.version_locations(row)
    body["lookup_failures"] = json.loads(row["lookup_failures_json"] or "[]")
    body["source_attributes"] = (
        json.loads(row["source_attributes_json"]) if row["source_attributes_json"] else None
    )
    body["assets"] = storage.version_assets(row)
    return body


def _source_attrs(feature, version_row):
    """Latest version's snapshot, else the live feature attributes, else {}."""
    if version_row is not None and version_row["source_attributes_json"]:
        return json.loads(version_row["source_attributes_json"])
    return json.loads(feature["attributes"]) if feature is not None else {}


def _detail(report_id):
    path = database()
    summary = db.get_report_summary(path, report_id)
    if summary is None:
        not_found("Report", report_id)
    version_row = (
        db.get_version(path, report_id, summary["current_version"])
        if summary["current_version"] is not None else None
    )
    features = db.list_features(path, summary["objectid"])
    feature = features[0] if features else None
    source_attrs = _source_attrs(feature, version_row)
    overrides = {r["field"]: r for r in db.list_overrides(path, report_id)}
    ai_fields = db.list_ai_fields(path, report_id)

    effective_attrs = dict(source_attrs)
    # Section scores without their own override follow their edited item scores.
    derived = report_fields.derived_components(
        {name: json.loads(r["value_json"]) for name, r in overrides.items()}, source_attrs)
    effective_attrs.update(derived)
    fields = {}
    for name, spec in report_fields.fields_for(
            summary["profile"], summary["template"], version_row).items():
        # Section boxes follow the edited item scores, which come before them in the loop.
        source = report_fields.source_value(
            spec, version_row, effective_attrs if spec.origin == "section" else source_attrs)
        row = overrides.get(name)
        override = json.loads(row["value_json"]) if row else None
        value = override if row else derived.get(name, source)
        if spec.origin == "ai":
            # The AI summary's text: source is what the AI wrote, override a person's edit.
            ai = ai_fields.get(report_fields.SUMMARY_FIELDS[name])
            source = ai["ai_text"] if ai else None
            row = ai if ai and ai["text"] != ai["ai_text"] else None
            override, value = (ai["text"] if row else None), (ai["text"] if ai else None)
        if row and spec.origin == "attributes":
            effective_attrs[name] = override
        fields[name] = {
            "label": spec.label, "origin": spec.origin, "kind": spec.kind,
            "source": source, "override": override, "value": value, "overridden": row is not None,
            "group": spec.group, "inverted": spec.inverted, **report_fields.constraints(spec),
        }

    body = dict(summary)
    body["source_synced_at"] = feature["synced_at"] if feature is not None else None
    body["risk_rate"] = effective_attrs.get("risk_rate")
    body["total_score"] = report_builder._total_score(effective_attrs)
    body["version"] = _version_body(version_row) if version_row is not None else None
    body["fields"] = fields
    body["overrides"] = [
        {
            "field": r["field"], "value": json.loads(r["value_json"]), "created_by": r["created_by"],
            "created_at": r["created_at"], "updated_at": r["updated_at"],
        }
        for r in overrides.values()
    ]
    cover_source, cover_upload, cover_photo = db.get_cover(path, report_id)
    body["cover"] = {"source": cover_source, "upload_url": storage.cover_upload_url(cover_upload),
                     "photo": cover_photo}
    body["map"] = _map_body(db.get_map_settings(path, report_id))
    return body


def _map_body(overrides):
    return {**overrides, "effective": db.effective_map_settings(overrides)}


def _require_report(report_id):
    if db.get_report_summary(database(), report_id) is None:
        not_found("Report", report_id)


def _single_sort(raw, field, default):
    (name, desc), = parse_sort(raw, (field,), default)
    return desc


def _conflict(exc):
    abort(409, str(exc))


# --- Endpoints --------------------------------------------------------------------------------

@blp.route("")
@blp.doc(operationId="listReports")
@blp.arguments(ReportListArgsSchema, location="query")
@blp.response(200, page_schema(ReportSummarySchema))
def list_reports(args):
    sort = parse_sort(args["sort"], SORT_FIELDS, DEFAULT_SORT)
    statuses = _split_statuses(args["status"]) if args.get("status") else None
    rows, total = db.list_reports_page(
        database(), q=args.get("q"), statuses=statuses, project_id=args.get("project_id"),
        risk_rate=args.get("risk_rate"), total_score_min=args.get("total_score_min"),
        total_score_max=args.get("total_score_max"), generated_from=args.get("generated_from"),
        generated_to=args.get("generated_to"), sort=sort, limit=args["per_page"],
        offset=offset(args),
    )
    return page_envelope([dict(r) for r in rows], args, total)


@blp.route("/counts")
@blp.doc(
    operationId="countReports",
    description="Dashboard aggregates for the list's filters. statuses ignores the status "
                "filter and risk_rates ignores risk_rate, so each breakdown stays visible while "
                "filtering by it; total and avg_total_score apply every filter.",
)
@blp.arguments(ReportCountsArgsSchema, location="query")
@blp.response(200, ReportCountsSchema)
def count_reports(args):
    statuses = _split_statuses(args["status"]) if args.get("status") else None
    body = db.count_reports(
        database(), q=args.get("q"), statuses=statuses, project_id=args.get("project_id"),
        risk_rate=args.get("risk_rate"), total_score_min=args.get("total_score_min"),
        total_score_max=args.get("total_score_max"), generated_from=args.get("generated_from"),
        generated_to=args.get("generated_to"),
    )
    return body, 200, {"Cache-Control": "no-store"}


@blp.route("/<int:report_id>", methods=["GET"])
@blp.doc(operationId="getReport")
@blp.response(200, ReportDetailSchema)
@blp.alt_response(404, response="NOT_FOUND")
def get_report(report_id):
    return _detail(report_id)


@blp.route("/<int:report_id>", methods=["PATCH"])
@blp.doc(operationId="updateReport")
@blp.arguments(UpdateReportSchema, location="json")
@blp.response(200, ReportDetailSchema)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(409, response="CONFLICT", description="The report is archived")
def update_report(body, report_id):
    summary = db.get_report_summary(database(), report_id)
    if summary is None:
        not_found("Report", report_id)
    version_row = (
        db.get_version(database(), report_id, summary["current_version"])
        if summary["current_version"] is not None else None
    )
    known = report_fields.fields_for(summary["profile"], summary["template"], version_row)
    changes, errors = {}, {}
    for name, value in body["overrides"].items():
        try:
            # null clears the override; the name must still be a known field, or the text of
            # a location the current version no longer has.
            clearable = name in known or name.startswith("location:")
            changes[name] = None if value is None and clearable \
                else report_fields.validate(
                    name, value, summary["profile"], summary["template"], version_row)
        except ma.ValidationError as exc:
            errors[name] = exc.messages
    ai_changes = {name: changes.pop(name) for name in list(changes)
                  if name in known and known[name].origin == "ai"}
    ai_fields = db.list_ai_fields(database(), report_id) if ai_changes else {}
    for name in ai_changes:
        if report_fields.SUMMARY_FIELDS[name] not in ai_fields:
            errors[name] = ["The report has no AI summary yet."]
    if errors:
        abort(422, details={"json": {"overrides": errors}})
    try:
        db.apply_overrides(database(), report_id, changes, actor=request_actor())
        for name, value in ai_changes.items():
            field = report_fields.SUMMARY_FIELDS[name]
            text = ai_fields[field]["ai_text"] if value is None else value
            db.edit_ai_field(database(), report_id, field, text, actor=request_actor())
    except db.NotFoundError:
        not_found("Report", report_id)
    except db.ConflictError as exc:
        _conflict(exc)
    return _detail(report_id)


# --- Cover image (#114) -----------------------------------------------------------------------

def _read_cover(upload):
    """The upload's bytes and its COVER_FORMATS entry; 422 unless a JPEG/PNG within the limit."""
    def invalid(message):
        abort(422, details={"files": {"image": [message]}})

    data = upload.stream.read(COVER_MAX_BYTES + 1)
    if len(data) > COVER_MAX_BYTES:
        invalid(f"The image is larger than {COVER_MAX_BYTES // (1024 * 1024)} MB.")
    try:
        with Image.open(io.BytesIO(data)) as img:
            fmt = img.format
            img.verify()
    except Exception:
        fmt = None
    if fmt not in COVER_FORMATS:
        invalid("The image must be a JPEG or PNG file.")
    return data, COVER_FORMATS[fmt]


@blp.route("/<int:report_id>/cover/image", methods=["PUT"])
@blp.doc(
    operationId="uploadReportCover",
    description="Upload a cover image (multipart field `image`) and select it as the cover. "
                "It replaces an earlier upload. Like saved edits, it shows in the report from "
                "the next regeneration on, and later regenerations keep it until Street View "
                "is selected again.",
)
@blp.arguments(CoverUploadSchema, location="files")
@blp.response(200, ReportDetailSchema)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(409, response="CONFLICT", description="The report is archived")
def upload_report_cover(files, report_id):
    _require_report(report_id)
    upload = files["image"]
    data, (ext, content_type) = _read_cover(upload)
    details = {"filename": upload.filename or None, "content_type": content_type,
               "bytes": len(data)}
    return _save_cover(report_id, data, ext, details)


def _save_cover(report_id, data, ext, details, photo=None):
    """Store the image as the report's uploaded cover and select it; returns the detail."""
    root = storage.root()
    relpath = storage.save_cover_upload(root, report_id, data, ext)
    try:
        replaced = db.set_cover_upload(database(), report_id, relpath, details,
                                       actor=request_actor(), photo=photo)
    except BaseException as exc:
        storage.remove_file(root, relpath)
        if isinstance(exc, db.NotFoundError):
            not_found("Report", report_id)
        if isinstance(exc, db.ConflictError):
            _conflict(exc)
        raise
    # Versions keep their own copies, so the replaced upload is no longer needed.
    storage.remove_file(root, replaced)
    return _detail(report_id)


@blp.route("/<int:report_id>/cover", methods=["PUT"])
@blp.doc(
    operationId="selectReportCover",
    description="Select the cover: `streetview` (the default) or `upload` (the uploaded "
                "image, which switching to Street View keeps). Shows from the next "
                "regeneration on.",
)
@blp.arguments(SelectCoverSchema, location="json")
@blp.response(200, ReportDetailSchema)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(409, response="CONFLICT", description=(
    "The report is archived, or `upload` was selected without an uploaded image"))
def select_report_cover(body, report_id):
    try:
        db.set_cover_source(database(), report_id, body["source"], actor=request_actor())
    except db.NotFoundError:
        not_found("Report", report_id)
    except db.ConflictError as exc:
        _conflict(exc)
    return _detail(report_id)


# --- Map settings (#133, #134) ----------------------------------------------------------------

@blp.route("/<int:report_id>/map", methods=["GET"])
@blp.doc(operationId="getReportMapSettings")
@blp.response(200, MapSettingsSchema)
@blp.alt_response(404, response="NOT_FOUND")
def get_report_map_settings(report_id):
    overrides = db.get_map_settings(database(), report_id)
    if overrides is None:
        not_found("Report", report_id)
    return _map_body(overrides)


@blp.route("/<int:report_id>/map", methods=["PUT"])
@blp.doc(
    operationId="updateReportMapSettings",
    description="Override which layers the reference map draws and its zoom. Settings left "
                "out are not changed; null clears the override, so the default applies "
                "(layers shown, zoom 18). Like saved edits, they show from the next "
                "regeneration on.",
)
@blp.arguments(UpdateMapSettingsSchema, location="json")
@blp.response(200, MapSettingsSchema)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(409, response="CONFLICT", description="The report is archived")
def update_report_map_settings(body, report_id):
    path = database()
    try:
        db.set_map_settings(path, report_id, body, actor=request_actor())
    except db.NotFoundError:
        not_found("Report", report_id)
    except db.ConflictError as exc:
        _conflict(exc)
    return _map_body(db.get_map_settings(path, report_id))


@blp.route("/<int:report_id>/map/image", methods=["GET"])
@blp.doc(
    operationId="getReportMapImage",
    description="Preview of the reference map drawn with the report's current map settings, "
                "as the next regeneration would draw it but without the locations of "
                "concern. Each request fetches a new map image.",
    responses={"200": {"description": "The map image",
                        "content": {"image/png": {"schema": {"type": "string", "format": "binary"}}}}},
)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(502, response="BAD_GATEWAY", description="The map could not be rendered")
def get_report_map_image(report_id):
    overrides = db.get_map_settings(database(), report_id)
    if overrides is None:
        not_found("Report", report_id)
    try:
        image = generation.render_map_preview(
            database(), report_id, db.effective_map_settings(overrides))
    except Exception as exc:
        abort(502, f"Could not render the map: {exc}")
    response = send_file(io.BytesIO(image), mimetype="image/png")
    response.headers["Cache-Control"] = "no-store"
    return response


@blp.route("/<int:report_id>", methods=["DELETE"])
@blp.doc(operationId="archiveReport", description="Soft delete. Idempotent.")
@blp.response(200, ReportDetailSchema)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(409, response="CONFLICT", description="The report is queued or generating")
def archive_report(report_id):
    try:
        db.archive_report(database(), report_id, actor=request_actor())
    except db.NotFoundError:
        not_found("Report", report_id)
    except db.ConflictError as exc:
        _conflict(exc)
    return _detail(report_id)


@blp.route("/<int:report_id>/restore", methods=["POST"])
@blp.doc(operationId="restoreReport")
@blp.response(200, ReportDetailSchema)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(409, response="CONFLICT", description="The report is not archived")
def restore_report(report_id):
    try:
        db.restore_report(database(), report_id, actor=request_actor())
    except db.NotFoundError:
        not_found("Report", report_id)
    except db.ConflictError as exc:
        _conflict(exc)
    return _detail(report_id)


@blp.route("/<int:report_id>/versions")
@blp.doc(operationId="listReportVersions")
@blp.arguments(_VersionListArgsSchema, location="query")
@blp.response(200, page_schema(ReportVersionSummarySchema))
@blp.alt_response(404, response="NOT_FOUND")
def list_report_versions(args, report_id):
    _require_report(report_id)
    desc = _single_sort(args["sort"], "version", "-version")
    rows, total = db.list_versions_page(
        database(), report_id, descending=desc, limit=args["per_page"], offset=offset(args),
    )
    return page_envelope([_version_summary(r) for r in rows], args, total)


@blp.route("/<int:report_id>/versions/<int:version>")
@blp.doc(operationId="getReportVersion")
@blp.response(200, ReportVersionSchema)
@blp.alt_response(404, response="NOT_FOUND")
def get_report_version(report_id, version):
    _require_report(report_id)
    row = db.get_version(database(), report_id, version)
    if row is None:
        abort(404, f"Report {report_id} has no version {version}.")
    return _version_body(row)


@blp.route("/<int:report_id>/audit-events")
@blp.doc(operationId="listReportAuditEvents")
@blp.arguments(_AuditListArgsSchema, location="query")
@blp.response(200, page_schema(AuditEventSchema))
@blp.alt_response(404, response="NOT_FOUND")
def list_report_audit_events(args, report_id):
    _require_report(report_id)
    desc = _single_sort(args["sort"], "id", "-id")
    rows, total = db.list_audit_events_page(
        database(), report_id, descending=desc, limit=args["per_page"], offset=offset(args),
    )
    items = []
    for r in rows:
        item = {k: r[k] for k in AuditEventSchema().fields if k != "details"}
        item["details"] = json.loads(r["details_json"]) if r["details_json"] else None
        items.append(item)
    return page_envelope(items, args, total)


@blp.route("/regenerate", methods=["POST"])
@blp.doc(
    operationId="regenerateReports",
    description="Queue one regeneration job per selected report in a single transaction. "
                "Reports that cannot be queued (active job, archived, unknown, ...) are listed "
                "under skipped, so repeating the call is safe.",
)
@blp.arguments(RegenerateReportsSchema, location="json")
@blp.response(202, BulkEnqueueSchema)
def regenerate_reports(body):
    outcome = db.enqueue_bulk_regeneration(
        database(), body["report_ids"], resync=body["resync"], actor=request_actor()
    )
    return outcome, 202


@blp.route("/<int:report_id>/regenerate", methods=["POST"])
@blp.doc(
    operationId="regenerateReport",
    description="Queue a background regeneration (new version). Poll the returned job "
                "with getJob. Saved overrides are kept, and the new version's report shows "
                "them on top of the new data.",
)
@blp.arguments(RegenerateSchema, location="json", required=False)
@blp.response(202, JobSchema, headers={"Location": {"description": "URL of the job", "schema": {"type": "string"}}})
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(409, response="CONFLICT", description=(
    "The report is archived, a re-sync was requested for a non-default profile, or the "
    "report already has an active job (details.job_id)"))
def regenerate_report(body, report_id):
    resync = (body or {}).get("resync", False)
    try:
        job = db.enqueue_regeneration(database(), report_id, resync=resync, actor=request_actor())
    except db.NotFoundError:
        not_found("Report", report_id)
    except db.ActiveJobError as exc:
        abort(409, str(exc), details={"job_id": exc.job["id"], "status": exc.job["status"]})
    except db.ConflictError as exc:
        _conflict(exc)
    return job_body(job), 202, {"Location": f"/api/v1/jobs/{job['id']}"}


# --- Export (#11) -----------------------------------------------------------------------------

EXPORT_DESCRIPTION = (
    "Download the report as a zipped HTML bundle (index.html plus images/, the same page as "
    "the on-screen report without the toolbar) or as a PDF printed from that page. Values "
    "are the version's source data with the overrides saved when the version was generated; "
    "edits saved later show from the next regeneration. With "
    "disposition=inline the browser shows the file instead of downloading it; that is a view, "
    "so it is not audited as an export."
)


def _export(report_id, version, fmt, inline=False):
    path, root = database(), storage.root()
    try:
        if fmt == "pdf":
            data = downloads.pdf_or_503(report_export.report_pdf, path, root, report_id, version)
        else:
            data = report_export.report_zip(path, root, report_id, version)
    except report_render.NotFound as exc:
        abort(404, str(exc))
    except report_render.NoFiles as exc:
        abort(409, str(exc))
    kind = "pdf" if fmt == "pdf" else "zip"
    if not inline:
        db.record_export(path, report_id, version, kind, actor=request_actor())
    return downloads.send(data, kind, f"{report_export.report_basename(report_id, version)}.{kind}",
                          inline=inline)


@blp.route("/<int:report_id>/export")
@blp.doc(operationId="exportReport", description=EXPORT_DESCRIPTION + " Exports the current "
         "(latest) version.", responses=downloads.file_responses("The report file", "zip", "pdf"))
@blp.arguments(downloads.FormatArgsSchema, location="query")
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(409, response="CONFLICT", description=(
    "The report has no version yet, or its version has no stored files (legacy page output)"))
@blp.alt_response(503, response="SERVICE_UNAVAILABLE", description="The PDF renderer failed")
def export_report(args, report_id):
    summary = db.get_report_summary(database(), report_id)
    if summary is None:
        not_found("Report", report_id)
    if summary["current_version"] is None:
        abort(409, f"Report {report_id} has no version yet; generate it first.")
    return _export(report_id, summary["current_version"], args["format"],
                   args["disposition"] == "inline")


@blp.route("/<int:report_id>/versions/<int:version>/export")
@blp.doc(operationId="exportReportVersion", description=EXPORT_DESCRIPTION,
         responses=downloads.file_responses("The report file", "zip", "pdf"))
@blp.arguments(downloads.FormatArgsSchema, location="query")
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(409, response="CONFLICT", description=(
    "The version has no stored files (legacy page output)"))
@blp.alt_response(503, response="SERVICE_UNAVAILABLE", description="The PDF renderer failed")
def export_report_version(args, report_id, version):
    _require_report(report_id)
    return _export(report_id, version, args["format"], args["disposition"] == "inline")


# --- Preview (#16) ----------------------------------------------------------------------------

def _bundle_version(report_id, version):
    """The version row, if it exists and has stored files; else 404 or 409 as in export."""
    _require_report(report_id)
    row = db.get_version(database(), report_id, version)
    if row is None:
        abort(404, f"Report {report_id} has no version {version}.")
    if not row["storage_path"]:
        abort(409, f"Version {version} of report {report_id} has no stored files (it was "
                   "generated by the legacy page); regenerate the report to preview it.")
    return row


@blp.route("/<int:report_id>/versions/<int:version>/preview/")
@blp.doc(
    operationId="previewReportVersion",
    description="The version's report page: the same index.html as in the HTML export, so the "
                "preview matches the export. Its relative images/... URLs resolve to files "
                "served under this path. Values are the version's source data with the "
                "overrides saved when the version was generated.",
    responses={"200": {"description": "The report page",
                        "content": {"text/html": {"schema": {"type": "string"}}}}},
)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(409, response="CONFLICT", description=(
    "The version has no stored files (legacy page output)"))
def preview_report_version(report_id, version):
    _bundle_version(report_id, version)
    html = report_render.version_bundle(database(), storage.root(), report_id, version).html
    response = make_response(html)
    response.mimetype = "text/html"
    response.headers["Cache-Control"] = "no-cache"
    return response


@blp.route("/<int:report_id>/versions/<int:version>/preview/images/<name>")
@blp.doc(
    operationId="previewReportVersionFile",
    description="A file the preview page references (images/<name>): the version's maps and "
                "photos, and the fixed report assets.",
    responses={"200": {"description": "The file",
                        "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}},
)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(409, response="CONFLICT", description=(
    "The version has no stored files (legacy page output)"))
def preview_report_version_file(report_id, version, name):
    row = _bundle_version(report_id, version)
    files = dict(report_render.version_files(storage.root(), row))
    if f"images/{name}" not in files:
        abort(404, f"Version {version} of report {report_id} has no file {name!r}.")
    return send_file(files[f"images/{name}"])


# --- Photos (#240) ----------------------------------------------------------------------------

def _current_photos(report_id, fetch=False, refresh=False):
    """(storage path, photos) of the report's current version. Before the first version, the
    photos stored from ArcGIS: fetched when `fetch` and not stored yet, or when `refresh`."""
    summary = db.get_report_summary(database(), report_id)
    if summary is None:
        not_found("Report", report_id)
    if summary["current_version"] is None:
        relpath, photos = generation.live_photos(storage.root(), report_id)
        if not (fetch and (refresh or photos is None)):
            return relpath, photos or []
        try:
            return generation.fetch_live_photos(database(), storage.root(), report_id)
        except Exception as exc:
            abort(502, f"Could not fetch the photos from ArcGIS: {exc}")
    version_row = db.get_version(database(), report_id, summary["current_version"])
    return version_row["storage_path"], locations_of_concern.report_photos(
        json.loads(version_row["general_notes_json"] or "[]"),
        json.loads(version_row["locations_of_concern_json"] or "[]"),
    )


@blp.route("/<int:report_id>/photos", methods=["GET"])
@blp.doc(
    operationId="listReportPhotos",
    description="The photos taken on the property, from the current version: the GENERAL NOTES "
                "layer's, then the treatment polygons' (Recommendations) and the markers' "
                "(Observations). Before the first version, they come from ArcGIS: fetched on "
                "the first request and stored, then fetched again with `refresh`. Any of them "
                "can be selected as the cover.",
)
@blp.arguments(PhotoListArgsSchema, location="query")
@blp.response(200, PhotoListSchema)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(502, response="BAD_GATEWAY", description=(
    "The report has no version yet and its photos could not be fetched from ArcGIS"))
def list_report_photos(args, report_id):
    storage_path, photos = _current_photos(report_id, fetch=True, refresh=args["refresh"])
    return {"photos": [
        {**photo, "url": storage.asset_url(storage_path, f"images/{photo['filename']}")}
        for photo in photos
    ]}


@blp.route("/<int:report_id>/cover/photo", methods=["PUT"])
@blp.doc(
    operationId="selectReportCoverPhoto",
    description="Copy one of the current version's photos (before the first version, one "
                "listReportPhotos fetched) in as the uploaded cover and select it. It replaces "
                "an earlier upload and shows from the next regeneration on.",
)
@blp.arguments(SelectCoverPhotoSchema, location="json")
@blp.response(200, ReportDetailSchema)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(409, response="CONFLICT", description="The report is archived")
@blp.alt_response(422, response="UNPROCESSABLE_ENTITY",
                  description="The current version has no photo with that key")
def select_report_cover_photo(body, report_id):
    storage_path, photos = _current_photos(report_id)
    photo = next((p for p in photos if p["key"] == body["photo"]), None)
    if photo is None or not storage_path:
        abort(422, details={"json": {"photo": [
            f"The current version has no photo {body['photo']!r}."]}})
    path = os.path.join(storage.root(), storage_path, "images", photo["filename"])
    with open(path, "rb") as f:
        data = f.read()
    details = {"photo": photo["key"], "content_type": "image/jpeg", "bytes": len(data)}
    return _save_cover(report_id, data, "jpg", details, photo=photo["key"])
