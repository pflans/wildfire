"""Batches: create from objectids, a /reports filter or a source layer; bulk regenerate,
progress, retry failures, source re-sync, the summary sheet and export."""
import tempfile

import marshmallow as ma
import requests

import arcgis_client
import config
import db
import report_export
import storage
from api import downloads
from api.blueprint import Blueprint
from api.context import database, not_found, request_actor
from api.errors import abort
from api.jobs import BulkEnqueueSchema, JobSchema, job_body
from api.pagination import ListArgsSchema, offset, page_envelope, page_schema, parse_sort
from api.reports import StrictBoolean

blp = Blueprint(
    "batches", __name__, url_prefix="/api/v1/batches",
    description="Batches of reports: create, bulk regenerate, progress, retry failures, "
                "Eagle Cove import and summary sheet",
)

MAX_SELECTION = 1000
# Fields a source layer needs to be imported with the Eagle Cove report profile.
SOURCE_LAYER_FIELDS = ("BuildingID", "ParcelID", "UTAddPtID")
SORT_FIELDS = tuple(db.BATCH_SORT_COLUMNS)
DEFAULT_SORT = "-created_at"
LOCATION = {"Location": {"description": "URL of the job", "schema": {"type": "string"}}}
PREPARED_FOR_MAX = 200


# --- Schemas ---------------------------------------------------------------------------------

class BatchFilterSchema(ma.Schema):
    """The GET /reports list filters (without batch_id, sort and pagination)."""

    q = ma.fields.String()
    status = ma.fields.String(metadata={"description": "Comma-separated statuses"})
    risk_rate = ma.fields.String()
    total_score_min = ma.fields.Float()
    total_score_max = ma.fields.Float()
    generated_from = ma.fields.Date()
    generated_to = ma.fields.Date()

    @ma.validates("status")
    def _check_status(self, value, **kwargs):
        bad = [s.strip() for s in value.split(",") if s.strip() not in db.STATUSES]
        if bad:
            raise ma.ValidationError(
                f"Unknown status {', '.join(repr(s) for s in bad)}. Allowed: {', '.join(db.STATUSES)}."
            )


class PreparedFor(ma.fields.String):
    """Optional text, trimmed; blank or null stores null (left off the cover)."""

    def __init__(self, **kwargs):
        super().__init__(
            allow_none=True,
            metadata={"maxLength": PREPARED_FOR_MAX,
                      "description": "Who the reports are prepared for, e.g. an HOA; shown "
                                     "on the vacant land cover. Blank or null clears it"},
            **kwargs,
        )

    def _deserialize(self, value, attr, data, **kwargs):
        value = super()._deserialize(value, attr, data, **kwargs).strip()
        if len(value) > PREPARED_FOR_MAX:
            raise ma.ValidationError(f"Longer than {PREPARED_FOR_MAX} characters.")
        return value or None


class CreateBatchSchema(ma.Schema):
    name = ma.fields.String(required=True, validate=ma.validate.Length(min=1, max=200))
    profile = ma.fields.String(
        validate=ma.validate.OneOf(db.PROFILES),
        metadata={"description": "default or eagle_cove. Omitted: eagle_cove for a source or "
                                 "all-negative (Eagle Cove) objectids, else default"},
    )
    template = ma.fields.String(
        validate=ma.validate.OneOf(db.TEMPLATES),
        metadata={"description": "Report template: home (default) or vacant_land, for lots "
                                 "without buildings"},
    )
    prepared_for = PreparedFor()
    objectids = ma.fields.List(
        ma.fields.Integer(), validate=ma.validate.Length(min=1, max=MAX_SELECTION),
        metadata={"description": "Properties with a synced feature; reports are created or attached"},
    )
    filter = ma.fields.Nested(
        BatchFilterSchema, metadata={"description": "Select the reports GET /reports would list"})
    source = ma.fields.String(
        metadata={"description": "URL of an ArcGIS point feature layer with the Eagle Cove HA "
                                 "schema to import into the new batch (queues a sync job). "
                                 f"{db.EAGLE_COVE_SOURCE} is the configured Eagle Cove HA layer"},
    )

    @ma.validates("source")
    def _check_source(self, value, **kwargs):
        if value == db.EAGLE_COVE_SOURCE:
            return
        try:
            ma.validate.URL(schemes={"http", "https"})(value.strip())
        except ma.ValidationError:
            raise ma.ValidationError(f"Must be a layer URL or {db.EAGLE_COVE_SOURCE!r}.")

    @ma.validates("objectids")
    def _unique(self, value, **kwargs):
        if len(set(value)) != len(value):
            raise ma.ValidationError("objectids must be unique.")

    @ma.validates_schema
    def _exactly_one(self, data, **kwargs):
        given = [k for k in ("objectids", "filter", "source") if k in data]
        if len(given) != 1:
            raise ma.ValidationError(
                "Provide exactly one of objectids, filter or source.", "_schema")


class UpdateBatchSchema(ma.Schema):
    template = ma.fields.String(
        validate=ma.validate.OneOf(db.TEMPLATES), metadata={"description": "home or vacant_land"})
    prepared_for = PreparedFor()

    @ma.validates_schema
    def _not_empty(self, data, **kwargs):
        if not data:
            raise ma.ValidationError("Provide template or prepared_for.", "_schema")


class BatchRegenerateSchema(ma.Schema):
    report_ids = ma.fields.List(
        ma.fields.Integer(), validate=ma.validate.Length(min=1, max=MAX_SELECTION),
        metadata={"description": "Subset of the batch (default: all non-archived reports)"},
    )
    statuses = ma.fields.List(
        ma.fields.String(validate=ma.validate.OneOf(db.STATUSES)),
        validate=ma.validate.Length(min=1),
        metadata={"description": "Only reports currently in one of these statuses, e.g. [\"draft\"]"},
    )
    resync = StrictBoolean(
        load_default=False,
        metadata={"description": "Re-fetch ArcGIS attributes first (default-profile reports only)"},
    )


class BatchListArgsSchema(ListArgsSchema):
    sort = ma.fields.String(
        load_default=None,
        metadata={"description": f"Comma-separated, '-' for descending. Fields: "
                                 f"{', '.join(SORT_FIELDS)}. Default: {DEFAULT_SORT}"},
    )


class BatchSchema(ma.Schema):
    id = ma.fields.Integer(required=True)
    name = ma.fields.String(required=True)
    profile = ma.fields.String(required=True)
    source_url = ma.fields.String(allow_none=True, metadata={
        "description": "URL of the layer the batch imports from (eagle_cove batches)"})
    template = ma.fields.String(required=True, metadata={"description": "home or vacant_land"})
    prepared_for = ma.fields.String(required=True, allow_none=True, metadata={
        "description": "Shown as Prepared for on the vacant land cover"})
    created_at = ma.fields.String(required=True)
    report_count = ma.fields.Integer(required=True, metadata={"description": "Non-archived reports"})
    counts = ma.fields.Dict(
        keys=ma.fields.String(), values=ma.fields.Integer(), required=True,
        metadata={"description": "Reports per status; every status is present"},
    )
    active_job = ma.fields.Nested(JobSchema, allow_none=True, metadata={
        "description": "The queued or running batch-level job (sync or summary), if any"})
    summary_url = ma.fields.String(allow_none=True, metadata={
        "description": "Download URL of the latest generated summary sheet"})


class FailureSchema(ma.Schema):
    report_id = ma.fields.Integer(required=True)
    objectid = ma.fields.Integer(required=True)
    building_id = ma.fields.Raw(allow_none=True)
    address = ma.fields.Raw(allow_none=True)
    job_id = ma.fields.Integer(allow_none=True)
    error = ma.fields.String(allow_none=True)
    finished_at = ma.fields.String(allow_none=True)


class BatchJobRefSchema(ma.Schema):
    id = ma.fields.Integer(required=True)
    status = ma.fields.String(required=True)
    error = ma.fields.String(allow_none=True)
    finished_at = ma.fields.String(allow_none=True)


class BatchProgressSchema(ma.Schema):
    counts = ma.fields.Dict(keys=ma.fields.String(), values=ma.fields.Integer(), required=True)
    total = ma.fields.Integer(required=True, metadata={"description": "Non-archived reports"})
    done = ma.fields.Boolean(required=True, metadata={
        "description": "True when no report is queued or generating"})
    failures = ma.fields.List(ma.fields.Nested(FailureSchema), required=True)
    active_jobs = ma.fields.Integer(required=True, metadata={
        "description": "Queued or running report jobs"})
    batch_jobs = ma.fields.Dict(
        keys=ma.fields.String(), values=ma.fields.Nested(BatchJobRefSchema, allow_none=True),
        required=True, metadata={"description": "Latest sync_batch_source and batch_summary jobs"},
    )


# --- Helpers ---------------------------------------------------------------------------------

def _batch_body(view):
    body = dict(view)
    body["active_job"] = job_body(view["active_job"]) if view["active_job"] is not None else None
    return body


def _bulk_body(batch_id, outcome):
    body = {"enqueued": outcome["enqueued"], "skipped": outcome["skipped"]}
    if batch_id is not None:
        body["batch_id"] = batch_id
    return body


def _active_job_conflict(exc):
    job = exc.job
    abort(409, str(exc), details={"job_id": job["id"], "status": job["status"]} if job else None)


def _enqueue_batch_job(batch_id, type, payload):
    try:
        job = db.enqueue_batch_job(database(), batch_id, type, payload, actor=request_actor())
    except db.NotFoundError:
        not_found("Batch", batch_id)
    except db.ActiveJobError as exc:
        _active_job_conflict(exc)
    except db.ConflictError as exc:
        abort(409, str(exc))
    return job_body(job), 202, {"Location": f"/api/v1/jobs/{job['id']}"}


def _check_source_layer(url):
    """Abort unless the layer at url is reachable with the org credentials and is a point
    feature layer with SOURCE_LAYER_FIELDS."""
    if not (config.WILDWOODRISK_CLIENT_ID and config.WILDWOODRISK_CLIENT_SECRET):
        abort(503, "WILDWOODRISK_CLIENT_ID/SECRET are not configured.")
    try:
        token = arcgis_client.get_access_token(
            config.WILDWOODRISK_CLIENT_ID, config.WILDWOODRISK_CLIENT_SECRET)
    except (RuntimeError, requests.RequestException, ValueError) as exc:
        abort(503, f"Could not sign in to ArcGIS: {exc}")
    try:
        info = arcgis_client.fetch_layer_info(token, url)
    except (RuntimeError, requests.RequestException, ValueError) as exc:
        abort(422, f"The layer is not reachable with the org credentials: {exc}")
    if info.get("type") != "Feature Layer" or info.get("geometryType") != "esriGeometryPoint":
        abort(422, "The source must be a point feature layer.")
    names = {f.get("name") for f in info.get("fields") or []}
    missing = [f for f in SOURCE_LAYER_FIELDS if f not in names]
    if missing:
        abort(422, f"The layer is missing required fields: {', '.join(missing)}.",
              details={"fields": missing})


def _resolve_filter(flt):
    statuses = [s.strip() for s in flt["status"].split(",")] if flt.get("status") else None
    rows, total = db.list_reports_page(
        database(), q=flt.get("q"), statuses=statuses, risk_rate=flt.get("risk_rate"),
        total_score_min=flt.get("total_score_min"), total_score_max=flt.get("total_score_max"),
        generated_from=flt.get("generated_from"), generated_to=flt.get("generated_to"),
        sort=(("id", False),), limit=MAX_SELECTION + 1,
    )
    if total == 0:
        abort(422, "The filter matches no reports.")
    if total > MAX_SELECTION:
        abort(422, f"The filter matches more than {MAX_SELECTION} reports; narrow it.")
    return [r["id"] for r in rows]


# --- Endpoints -------------------------------------------------------------------------------

@blp.route("", methods=["POST"])
@blp.doc(
    operationId="createBatch",
    description="Create a batch from objectids, from the /reports list filters, or by "
                "importing a source layer (source is the layer URL, or eagle_cove_ha for the "
                "configured Eagle Cove HA layer; queues a sync job: poll active_job with "
                "getJob). Creating from objectids or a filter is all-or-nothing.",
)
@blp.arguments(CreateBatchSchema, location="json")
@blp.response(201, BatchSchema, headers={
    "Location": {"description": "URL of the batch", "schema": {"type": "string"}}})
@blp.alt_response(409, response="CONFLICT", description=(
    "Duplicate name, or reports are archived or already in another batch (details.report_ids)"))
@blp.alt_response(422, response="UNPROCESSABLE_ENTITY", description=(
    "Invalid selection (unknown objectids in details.objectids, empty or oversized filter, "
    "source with a non-eagle_cove profile, source layer unreachable or missing required "
    "fields in details.fields)"))
@blp.alt_response(503, response="SERVICE_UNAVAILABLE", description=(
    "The ArcGIS org credentials are not configured or sign-in failed"))
def create_batch(body):
    source = body.get("source")
    profile = body.get("profile")
    if source:
        if profile not in (None, "eagle_cove"):
            abort(422, "A source layer requires profile 'eagle_cove'.")
        profile = "eagle_cove"
        if source != db.EAGLE_COVE_SOURCE:
            source = db.normalize_layer_url(source)
            _check_source_layer(source)
    elif profile is None and "objectids" in body and all(
            db.source_of(oid) == db.EAGLE_COVE_SOURCE for oid in body["objectids"]):
        profile = "eagle_cove"
    profile = profile or "default"
    kwargs = {}
    if source:
        kwargs["source"] = source
    elif "objectids" in body:
        kwargs["objectids"] = body["objectids"]
    else:
        kwargs["report_ids"] = _resolve_filter(body["filter"])
    try:
        batch_id, _ = db.create_batch_with_reports(
            database(), body["name"], profile, actor=request_actor(),
            template=body.get("template", "home"), prepared_for=body.get("prepared_for"),
            **kwargs
        )
    except db.SelectionError as exc:
        abort(422, str(exc), details=exc.details or None)
    except db.BatchConflictError as exc:
        abort(409, str(exc), details={"report_ids": exc.report_ids})
    except db.ConflictError as exc:
        abort(409, str(exc))
    return _batch_body(db.get_batch(database(), batch_id)), 201, {
        "Location": f"/api/v1/batches/{batch_id}"}


@blp.route("", methods=["GET"])
@blp.doc(operationId="listBatches")
@blp.arguments(BatchListArgsSchema, location="query")
@blp.response(200, page_schema(BatchSchema))
def list_batches(args):
    sort = parse_sort(args["sort"], SORT_FIELDS, DEFAULT_SORT)
    views, total = db.list_batches_page(
        database(), sort=sort, limit=args["per_page"], offset=offset(args)
    )
    return page_envelope([_batch_body(v) for v in views], args, total)


@blp.route("/<int:batch_id>", methods=["GET"])
@blp.doc(operationId="getBatch")
@blp.response(200, BatchSchema)
@blp.alt_response(404, response="NOT_FOUND")
def get_batch(batch_id):
    view = db.get_batch(database(), batch_id)
    if view is None:
        not_found("Batch", batch_id)
    return _batch_body(view)


@blp.route("/<int:batch_id>", methods=["PATCH"])
@blp.doc(
    operationId="updateBatch",
    description="Change the batch's report template or Prepared for. Reports render on "
                "read, so previews, exports and existing versions follow the change.",
)
@blp.arguments(UpdateBatchSchema, location="json")
@blp.response(200, BatchSchema)
@blp.alt_response(404, response="NOT_FOUND")
def update_batch(body, batch_id):
    try:
        db.update_batch(database(), batch_id, body, actor=request_actor())
    except db.NotFoundError:
        not_found("Batch", batch_id)
    return _batch_body(db.get_batch(database(), batch_id))


@blp.route("/<int:batch_id>/sync", methods=["POST"])
@blp.doc(
    operationId="syncBatch",
    description="Re-import the batch's source layer (source_url) into the batch (new features "
                "create draft reports; existing ones get updated attributes). Poll the job "
                "with getJob.",
)
@blp.response(202, JobSchema, headers=LOCATION)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(409, response="CONFLICT", description=(
    "Not an eagle_cove batch, no source layer, report jobs are active, or a batch job is "
    "active (details.job_id)"))
def sync_batch(batch_id):
    return _enqueue_batch_job(batch_id, "sync_batch_source", {"where": "1=1"})


@blp.route("/<int:batch_id>/regenerate", methods=["POST"])
@blp.doc(
    operationId="regenerateBatch",
    description="Queue one regeneration job per report (all non-archived reports, or the "
                "given subset). Reports that cannot be queued, such as ones with an active job, "
                "are listed under skipped, so repeating the call is safe.",
)
@blp.arguments(BatchRegenerateSchema, location="json", required=False)
@blp.response(202, BulkEnqueueSchema)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(422, response="UNPROCESSABLE_ENTITY", description=(
    "report_ids outside the batch (details.report_ids), or nothing selected"))
def regenerate_batch(body, batch_id):
    body = body or {}
    try:
        outcome = db.enqueue_batch_regeneration(
            database(), batch_id, report_ids=body.get("report_ids"), statuses=body.get("statuses"),
            resync=body.get("resync", False), actor=request_actor(),
        )
    except db.NotFoundError:
        not_found("Batch", batch_id)
    except db.SelectionError as exc:
        abort(422, str(exc), details=exc.details or None)
    return _bulk_body(batch_id, outcome), 202


@blp.route("/<int:batch_id>/retry-failed", methods=["POST"])
@blp.doc(
    operationId="retryFailedBatchReports",
    description="Queue a new regeneration for each failed report only, repeating the "
                "resync flag of its last job.",
)
@blp.response(202, BulkEnqueueSchema)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(409, response="CONFLICT", description="The batch has no failed reports")
def retry_failed(batch_id):
    try:
        outcome = db.retry_failed_batch(database(), batch_id, actor=request_actor())
    except db.NotFoundError:
        not_found("Batch", batch_id)
    except db.ConflictError as exc:
        abort(409, str(exc))
    return _bulk_body(batch_id, outcome), 202


@blp.route("/<int:batch_id>/progress", methods=["GET"])
@blp.doc(operationId="getBatchProgress", description="Poll until done is true.")
@blp.response(200, BatchProgressSchema)
@blp.alt_response(404, response="NOT_FOUND")
def get_batch_progress(batch_id):
    try:
        progress = db.get_batch_progress(database(), batch_id)
    except db.NotFoundError:
        not_found("Batch", batch_id)
    return progress, 200, {"Cache-Control": "no-store"}


@blp.route("/<int:batch_id>/summary", methods=["POST"])
@blp.doc(
    operationId="generateBatchSummary",
    description="Generate the summary sheet from the batch's current report data (Eagle Cove "
                "batches only). Poll the job; result.url downloads the HTML.",
)
@blp.response(202, JobSchema, headers=LOCATION)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(409, response="CONFLICT", description=(
    "Not an eagle_cove batch, or a batch job is active (details.job_id)"))
def generate_batch_summary(batch_id):
    return _enqueue_batch_job(batch_id, "batch_summary", {})


@blp.route("/<int:batch_id>/summary", methods=["GET"])
@blp.doc(
    operationId="downloadBatchSummary",
    description="Download the latest generated summary sheet as HTML, or as a PDF printed "
                "from it. Generate one first with generateBatchSummary. With "
                "disposition=inline the browser shows it instead of downloading it.",
    responses=downloads.file_responses("The summary sheet", "html", "pdf"),
)
@blp.arguments(downloads.FormatArgsSchema, location="query")
@blp.alt_response(404, response="NOT_FOUND", description="Unknown batch, or no summary sheet yet")
@blp.alt_response(503, response="SERVICE_UNAVAILABLE", description="The PDF renderer failed")
def download_batch_summary(args, batch_id):
    try:
        html_path = report_export.summary_path(database(), storage.root(), batch_id)
    except db.NotFoundError:
        not_found("Batch", batch_id)
    if html_path is None:
        abort(404, f"Batch {batch_id} has no summary sheet yet; generate one first.")
    inline = args["disposition"] == "inline"
    if args["format"] == "pdf":
        data = downloads.pdf_or_503(report_export.summary_pdf, html_path)
        return downloads.send(data, "pdf", f"batch-{batch_id}-summary.pdf", inline=inline)
    return downloads.send(html_path, "html", f"batch-{batch_id}-summary.html", inline=inline)


@blp.route("/<int:batch_id>/export", methods=["GET"])
@blp.doc(
    operationId="exportBatch",
    description="Download every non-archived report in the batch as one zip: "
                "batch-<id>/<folder>/index.html plus images/ per report (its current version; "
                "the folder is the BuildingID for Eagle Cove batches, else report-<id>), "
                "batch-<id>/summary.html when a summary sheet exists, and "
                "batch-<id>/manifest.json listing the included reports and the skipped ones "
                "(reason no_version or no_files). HTML only.",
    responses=downloads.file_responses("The batch zip", "zip"),
)
@blp.alt_response(404, response="NOT_FOUND")
def export_batch(batch_id):
    # A batch is about 55 reports of a few MB each: spool the zip to disk, not memory.
    fileobj = tempfile.TemporaryFile()
    try:
        report_export.batch_zip(database(), storage.root(), batch_id, fileobj)
    except db.NotFoundError:
        fileobj.close()
        not_found("Batch", batch_id)
    fileobj.seek(0)
    return downloads.send(fileobj, "zip", f"batch-{batch_id}.zip")
