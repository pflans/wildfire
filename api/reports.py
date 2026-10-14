"""Reports: filtered list, detail with effective values, overrides, versions, audit log, archive."""
import json

import marshmallow as ma
from flask import make_response, send_file

import db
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
    batch_id = ma.fields.Integer(allow_none=True)
    profile = ma.fields.String(required=True, metadata={"description": "Effective profile"})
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
    total_score = ma.fields.Float(allow_none=True, metadata={
        "description": "Sum of the score components, with the edits saved in this version"})


class AssetsSchema(ma.Schema):
    map_image = ma.fields.String(allow_none=True)
    streetview_image = ma.fields.String(allow_none=True)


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


class OverrideSchema(ma.Schema):
    field = ma.fields.String(required=True)
    value = ma.fields.Raw(allow_none=True)
    created_by = ma.fields.String(allow_none=True)
    created_at = ma.fields.String(required=True)
    updated_at = ma.fields.String(required=True)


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


class AuditEventSchema(ma.Schema):
    id = ma.fields.Integer(required=True)
    occurred_at = ma.fields.String(required=True)
    actor = ma.fields.String(allow_none=True)
    action = ma.fields.String(required=True)
    entity_type = ma.fields.String(required=True)
    entity_id = ma.fields.Integer(allow_none=True)
    report_id = ma.fields.Integer(allow_none=True)
    batch_id = ma.fields.Integer(allow_none=True)
    details = ma.fields.Dict(allow_none=True)


class _ReportFilterFields:
    """Filter fields and validators shared by the list and counts arguments."""

    q = ma.fields.String(metadata={"description": "Case-insensitive substring of address, parcel ID, or building ID"})
    status = ma.fields.String(metadata={
        "description": f"Comma-separated statuses ({', '.join(db.STATUSES)}). Default: all except archived",
    })
    batch_id = ma.fields.Integer()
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


class _CompareArgsSchema(ma.Schema):
    from_ = ma.fields.Integer(required=True, data_key="from", metadata={"description": "Older version"})
    to = ma.fields.Integer(required=True, metadata={"description": "Newer version"})


class VersionChangeSchema(ma.Schema):
    field = ma.fields.String(required=True, metadata={
        "description": "Field name, or total_score for the derived total"})
    label = ma.fields.String(required=True)
    kind = ma.fields.String(required=True)
    from_ = ma.fields.Raw(allow_none=True, data_key="from")
    to = ma.fields.Raw(allow_none=True)
    changed = ma.fields.Boolean(required=True)
    reason = ma.fields.String(allow_none=True, metadata={
        "description": "Why it changed: edit, source (ArcGIS data), lookup (regenerated lookup) "
                       "or derived (total score); null when unchanged"})


class VersionComparisonSchema(ma.Schema):
    from_ = ma.fields.Nested(ReportVersionSummarySchema, required=True, data_key="from")
    to = ma.fields.Nested(ReportVersionSummarySchema, required=True)
    fields = ma.fields.List(ma.fields.Nested(VersionChangeSchema), required=True, metadata={
        "description": "Total score, then every editable field in display order"})


class UpdateReportSchema(ma.Schema):
    overrides = ma.fields.Dict(
        keys=ma.fields.String(), values=ma.fields.Raw(allow_none=True), required=True,
        metadata={"description": "Field name to new value; null clears that override. "
                                 f"Fields: {', '.join(report_fields.FIELDS)}"},
    )


class StrictBoolean(ma.fields.Boolean):
    """Accept only JSON true/false; `1 == True` would otherwise slip through."""

    def _deserialize(self, value, attr, data, **kwargs):
        if not isinstance(value, bool):
            raise self.make_error("invalid", input=value)
        return value


class RegenerateSchema(ma.Schema):
    resync = StrictBoolean(
        load_default=False,
        metadata={"description": "Re-fetch the property's ArcGIS attributes first "
                                 "(default profile only)"},
    )


class RegenerateReportsSchema(ma.Schema):
    report_ids = ma.fields.List(
        ma.fields.Integer(), required=True, validate=ma.validate.Length(min=1, max=1000),
        metadata={"description": "Reports to regenerate, from any batches (max 1000)"},
    )
    resync = StrictBoolean(
        load_default=False,
        metadata={"description": "Re-fetch ArcGIS attributes first (default-profile reports only)"},
    )


# --- Serialization helpers --------------------------------------------------------------------

def _version_attrs(row, live_attrs=None):
    """The version's source attributes with its saved edits applied (#89).

    Versions without a snapshot (legacy) fall back to `live_attrs`, as their preview does.
    """
    attrs = json.loads(row["source_attributes_json"]) if row["source_attributes_json"] else live_attrs
    attrs, _ = report_fields.apply(json.loads(row["overrides_json"] or "{}"), attrs)
    return attrs or {}


def _version_summary(row, live_attrs=None):
    body = {k: row[k] for k in ReportVersionSummarySchema().fields if k != "total_score"}
    body["total_score"] = report_builder._total_score(_version_attrs(row, live_attrs))
    return body


def _version_fields(row, live_attrs):
    """Each editable field's value in the version (its saved edits applied), and its edits."""
    attrs = json.loads(row["source_attributes_json"]) if row["source_attributes_json"] else live_attrs
    edits = json.loads(row["overrides_json"] or "{}")
    values = {
        name: edits[name] if name in edits else report_fields.source_value(spec, row, attrs)
        for name, spec in report_fields.FIELDS.items()
    }
    return values, edits


def _compare(old, new, live_attrs):
    """Total score and every editable field of two versions, with why each one changed."""
    old_summary, new_summary = _version_summary(old, live_attrs), _version_summary(new, live_attrs)
    old_values, old_edits = _version_fields(old, live_attrs)
    new_values, new_edits = _version_fields(new, live_attrs)
    score_changed = old_summary["total_score"] != new_summary["total_score"]
    rows = [{
        "field": "total_score", "label": "Total score", "kind": "number",
        "from_": old_summary["total_score"], "to": new_summary["total_score"],
        "changed": score_changed, "reason": "derived" if score_changed else None,
    }]
    for name, spec in report_fields.FIELDS.items():
        changed = old_values[name] != new_values[name]
        reason = None
        if changed:
            edited = name in old_edits or name in new_edits
            reason = "edit" if edited else "source" if spec.origin == "attributes" else "lookup"
        rows.append({
            "field": name, "label": spec.label, "kind": spec.kind, "from_": old_values[name],
            "to": new_values[name], "changed": changed, "reason": reason,
        })
    return {"from_": old_summary, "to": new_summary, "fields": rows}


def _live_attrs(report_id):
    """The property's current ArcGIS attributes, or None."""
    features = db.list_features(database(), db.get_report_summary(database(), report_id)["objectid"])
    return json.loads(features[0]["attributes"]) if features else None


def _version_body(row, live_attrs=None):
    body = _version_summary(row, live_attrs)
    for col in (
        "report_id", "parcel_acres", "building_sqft", "map_image_path", "streetview_image_path",
        "streetview_status", "fire_station_distance_mi", "fire_station_name",
        "site_slope_building_deg", "site_slope_parcel_deg",
    ):
        body[col] = row[col]
    body["in_wui_zone"] = None if row["in_wui_zone"] is None else bool(row["in_wui_zone"])
    body["historical_fires"] = json.loads(row["historical_fires_json"] or "[]")
    body["locations_of_concern"] = storage.version_locations(row)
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

    effective_attrs = dict(source_attrs)
    fields = {}
    for name, spec in report_fields.FIELDS.items():
        source = report_fields.source_value(spec, version_row, source_attrs)
        row = overrides.get(name)
        override = json.loads(row["value_json"]) if row else None
        value = override if row else source
        if row and spec.origin == "attributes":
            effective_attrs[name] = override
        fields[name] = {
            "label": spec.label, "origin": spec.origin, "kind": spec.kind,
            "source": source, "override": override, "value": value, "overridden": row is not None,
            **report_fields.constraints(spec),
        }

    body = dict(summary)
    body["source_synced_at"] = feature["synced_at"] if feature is not None else None
    body["risk_rate"] = effective_attrs.get("risk_rate")
    body["total_score"] = report_builder._total_score(effective_attrs)
    body["version"] = (
        _version_body(version_row, json.loads(feature["attributes"]) if feature else None)
        if version_row is not None else None
    )
    body["fields"] = fields
    body["overrides"] = [
        {
            "field": r["field"], "value": json.loads(r["value_json"]), "created_by": r["created_by"],
            "created_at": r["created_at"], "updated_at": r["updated_at"],
        }
        for r in overrides.values()
    ]
    return body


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
        database(), q=args.get("q"), statuses=statuses, batch_id=args.get("batch_id"),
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
        database(), q=args.get("q"), statuses=statuses, batch_id=args.get("batch_id"),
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
    changes, errors = {}, {}
    for name, value in body["overrides"].items():
        try:
            # null clears the override; the name must still be a known field.
            changes[name] = None if value is None and name in report_fields.FIELDS \
                else report_fields.validate(name, value)
        except ma.ValidationError as exc:
            errors[name] = exc.messages
    if errors:
        abort(422, details={"json": {"overrides": errors}})
    try:
        db.apply_overrides(database(), report_id, changes, actor=request_actor())
    except db.NotFoundError:
        not_found("Report", report_id)
    except db.ConflictError as exc:
        _conflict(exc)
    return _detail(report_id)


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
    live = _live_attrs(report_id)
    return page_envelope([_version_summary(r, live) for r in rows], args, total)


@blp.route("/<int:report_id>/versions/compare")
@blp.doc(operationId="compareReportVersions", description=(
    "Field-by-field comparison of two versions, using the values each version shows (source "
    "data with that version's saved edits)."))
@blp.arguments(_CompareArgsSchema, location="query")
@blp.response(200, VersionComparisonSchema)
@blp.alt_response(404, response="NOT_FOUND")
def compare_report_versions(args, report_id):
    _require_report(report_id)
    rows = []
    for number in (args["from_"], args["to"]):
        row = db.get_version(database(), report_id, number)
        if row is None:
            abort(404, f"Report {report_id} has no version {number}.")
        rows.append(row)
    return _compare(*rows, _live_attrs(report_id))


@blp.route("/<int:report_id>/versions/<int:version>")
@blp.doc(operationId="getReportVersion")
@blp.response(200, ReportVersionSchema)
@blp.alt_response(404, response="NOT_FOUND")
def get_report_version(report_id, version):
    _require_report(report_id)
    row = db.get_version(database(), report_id, version)
    if row is None:
        abort(404, f"Report {report_id} has no version {version}.")
    return _version_body(row, _live_attrs(report_id))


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
