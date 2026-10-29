"""Projects: create from objectids, a /reports filter or a source layer; bulk regenerate,
progress, retry failures, source re-sync, the summary sheet and export."""
import tempfile

import marshmallow as ma
import requests

import arcgis_client
import db
import report_export
import storage
from api import arcgis, downloads
from api.blueprint import Blueprint
from api.context import database, not_found, request_actor
from api.errors import abort
from api.jobs import BulkEnqueueSchema, JobSchema, job_body
from api.pagination import ListArgsSchema, offset, page_envelope, page_schema, parse_sort
from api.reports import StrictBoolean

blp = Blueprint(
    "projects", __name__, url_prefix="/api/v1/projects",
    description="Projects of reports: create, bulk regenerate, progress, retry failures, "
                "Eagle Cove import and summary sheet",
)

MAX_SELECTION = 1000
SORT_FIELDS = tuple(db.PROJECT_SORT_COLUMNS)
DEFAULT_SORT = "-created_at"
LOCATION = {"Location": {"description": "URL of the job", "schema": {"type": "string"}}}
PREPARED_FOR_MAX = 200


# --- Schemas ---------------------------------------------------------------------------------

class ProjectFilterSchema(ma.Schema):
    """The GET /reports list filters (without project_id, sort and pagination)."""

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


class CreateProjectSchema(ma.Schema):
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
        ProjectFilterSchema, metadata={"description": "Select the reports GET /reports would list"})
    source = ma.fields.String(
        metadata={"description": "URL of an ArcGIS point feature layer with the Eagle Cove HA "
                                 "schema to import into the new project (queues a sync job). "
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


class UpdateProjectSchema(ma.Schema):
    template = ma.fields.String(
        validate=ma.validate.OneOf(db.TEMPLATES), metadata={"description": "home or vacant_land"})
    prepared_for = PreparedFor()

    @ma.validates_schema
    def _not_empty(self, data, **kwargs):
        if not data:
            raise ma.ValidationError("Provide template or prepared_for.", "_schema")


class ProjectRegenerateSchema(ma.Schema):
    report_ids = ma.fields.List(
        ma.fields.Integer(), validate=ma.validate.Length(min=1, max=MAX_SELECTION),
        metadata={"description": "Subset of the project (default: all non-archived reports)"},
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


class ProjectListArgsSchema(ListArgsSchema):
    sort = ma.fields.String(
        load_default=None,
        metadata={"description": f"Comma-separated, '-' for descending. Fields: "
                                 f"{', '.join(SORT_FIELDS)}. Default: {DEFAULT_SORT}"},
    )


class ProjectSchema(ma.Schema):
    id = ma.fields.Integer(required=True)
    name = ma.fields.String(required=True)
    profile = ma.fields.String(required=True)
    source_url = ma.fields.String(allow_none=True, metadata={
        "description": "URL of the layer the project imports from (eagle_cove projects)"})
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
        "description": "The queued or running project-level job (sync or summary), if any"})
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


class ProjectJobRefSchema(ma.Schema):
    id = ma.fields.Integer(required=True)
    status = ma.fields.String(required=True)
    error = ma.fields.String(allow_none=True)
    finished_at = ma.fields.String(allow_none=True)


class ProjectProgressSchema(ma.Schema):
    counts = ma.fields.Dict(keys=ma.fields.String(), values=ma.fields.Integer(), required=True)
    total = ma.fields.Integer(required=True, metadata={"description": "Non-archived reports"})
    done = ma.fields.Boolean(required=True, metadata={
        "description": "True when no report is queued or generating"})
    failures = ma.fields.List(ma.fields.Nested(FailureSchema), required=True)
    active_jobs = ma.fields.Integer(required=True, metadata={
        "description": "Queued or running report jobs"})
    project_jobs = ma.fields.Dict(
        keys=ma.fields.String(), values=ma.fields.Nested(ProjectJobRefSchema, allow_none=True),
        required=True, metadata={"description": "Latest sync_project_source and project_summary jobs"},
    )


# --- Helpers ---------------------------------------------------------------------------------

def _project_body(view):
    body = dict(view)
    body["active_job"] = job_body(view["active_job"]) if view["active_job"] is not None else None
    return body


def _bulk_body(project_id, outcome):
    body = {"enqueued": outcome["enqueued"], "skipped": outcome["skipped"]}
    if project_id is not None:
        body["project_id"] = project_id
    return body


def _active_job_conflict(exc):
    job = exc.job
    abort(409, str(exc), details={"job_id": job["id"], "status": job["status"]} if job else None)


def _enqueue_project_job(project_id, type, payload):
    try:
        job = db.enqueue_project_job(database(), project_id, type, payload, actor=request_actor())
    except db.NotFoundError:
        not_found("Project", project_id)
    except db.ActiveJobError as exc:
        _active_job_conflict(exc)
    except db.ConflictError as exc:
        abort(409, str(exc))
    return job_body(job), 202, {"Location": f"/api/v1/jobs/{job['id']}"}


def _check_source_layer(url):
    """Abort unless the layer at url is reachable with the org credentials and is a point
    feature layer with SOURCE_LAYER_FIELDS."""
    token = arcgis.org_token()
    try:
        info = arcgis_client.fetch_layer_info(token, url)
    except (RuntimeError, requests.RequestException, ValueError) as exc:
        abort(422, f"The layer is not reachable with the org credentials: {exc}")
    problem = arcgis.layer_problem(info)
    if problem:
        message, missing = problem
        abort(422, message, details={"fields": missing} if missing else None)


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
    operationId="createProject",
    description="Create a project from objectids, from the /reports list filters, or by "
                "importing a source layer (source is the layer URL, or eagle_cove_ha for the "
                "configured Eagle Cove HA layer; queues a sync job: poll active_job with "
                "getJob). Creating from objectids or a filter is all-or-nothing.",
)
@blp.arguments(CreateProjectSchema, location="json")
@blp.response(201, ProjectSchema, headers={
    "Location": {"description": "URL of the project", "schema": {"type": "string"}}})
@blp.alt_response(409, response="CONFLICT", description=(
    "Duplicate name, or reports are archived or already in another project (details.report_ids)"))
@blp.alt_response(422, response="UNPROCESSABLE_ENTITY", description=(
    "Invalid selection (unknown objectids in details.objectids, empty or oversized filter, "
    "source with a non-eagle_cove profile, source layer unreachable or missing required "
    "fields in details.fields)"))
@blp.alt_response(503, response="SERVICE_UNAVAILABLE", description=(
    "The ArcGIS org credentials are not configured or sign-in failed"))
def create_project(body):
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
        project_id, _ = db.create_project_with_reports(
            database(), body["name"], profile, actor=request_actor(),
            template=body.get("template", "home"), prepared_for=body.get("prepared_for"),
            **kwargs
        )
    except db.SelectionError as exc:
        abort(422, str(exc), details=exc.details or None)
    except db.ProjectConflictError as exc:
        abort(409, str(exc), details={"report_ids": exc.report_ids})
    except db.ConflictError as exc:
        abort(409, str(exc))
    return _project_body(db.get_project(database(), project_id)), 201, {
        "Location": f"/api/v1/projects/{project_id}"}


@blp.route("", methods=["GET"])
@blp.doc(operationId="listProjects")
@blp.arguments(ProjectListArgsSchema, location="query")
@blp.response(200, page_schema(ProjectSchema))
def list_projects(args):
    sort = parse_sort(args["sort"], SORT_FIELDS, DEFAULT_SORT)
    views, total = db.list_projects_page(
        database(), sort=sort, limit=args["per_page"], offset=offset(args)
    )
    return page_envelope([_project_body(v) for v in views], args, total)


@blp.route("/<int:project_id>", methods=["GET"])
@blp.doc(operationId="getProject")
@blp.response(200, ProjectSchema)
@blp.alt_response(404, response="NOT_FOUND")
def get_project(project_id):
    view = db.get_project(database(), project_id)
    if view is None:
        not_found("Project", project_id)
    return _project_body(view)


@blp.route("/<int:project_id>", methods=["PATCH"])
@blp.doc(
    operationId="updateProject",
    description="Change the project's report template or Prepared for. Reports render on "
                "read, so previews, exports and existing versions follow the change.",
)
@blp.arguments(UpdateProjectSchema, location="json")
@blp.response(200, ProjectSchema)
@blp.alt_response(404, response="NOT_FOUND")
def update_project(body, project_id):
    try:
        db.update_project(database(), project_id, body, actor=request_actor())
    except db.NotFoundError:
        not_found("Project", project_id)
    return _project_body(db.get_project(database(), project_id))


@blp.route("/<int:project_id>/sync", methods=["POST"])
@blp.doc(
    operationId="syncProject",
    description="Re-import the project's source layer (source_url) into the project (new features "
                "create draft reports; existing ones get updated attributes). Poll the job "
                "with getJob.",
)
@blp.response(202, JobSchema, headers=LOCATION)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(409, response="CONFLICT", description=(
    "Not an eagle_cove project, no source layer, report jobs are active, or a project job is "
    "active (details.job_id)"))
def sync_project(project_id):
    return _enqueue_project_job(project_id, "sync_project_source", {"where": "1=1"})


@blp.route("/<int:project_id>/regenerate", methods=["POST"])
@blp.doc(
    operationId="regenerateProject",
    description="Queue one regeneration job per report (all non-archived reports, or the "
                "given subset). Reports that cannot be queued, such as ones with an active job, "
                "are listed under skipped, so repeating the call is safe.",
)
@blp.arguments(ProjectRegenerateSchema, location="json", required=False)
@blp.response(202, BulkEnqueueSchema)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(422, response="UNPROCESSABLE_ENTITY", description=(
    "report_ids outside the project (details.report_ids), or nothing selected"))
def regenerate_project(body, project_id):
    body = body or {}
    try:
        outcome = db.enqueue_project_regeneration(
            database(), project_id, report_ids=body.get("report_ids"), statuses=body.get("statuses"),
            resync=body.get("resync", False), actor=request_actor(),
        )
    except db.NotFoundError:
        not_found("Project", project_id)
    except db.SelectionError as exc:
        abort(422, str(exc), details=exc.details or None)
    return _bulk_body(project_id, outcome), 202


@blp.route("/<int:project_id>/retry-failed", methods=["POST"])
@blp.doc(
    operationId="retryFailedProjectReports",
    description="Queue a new regeneration for each failed report only, repeating the "
                "resync flag of its last job.",
)
@blp.response(202, BulkEnqueueSchema)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(409, response="CONFLICT", description="The project has no failed reports")
def retry_failed(project_id):
    try:
        outcome = db.retry_failed_project(database(), project_id, actor=request_actor())
    except db.NotFoundError:
        not_found("Project", project_id)
    except db.ConflictError as exc:
        abort(409, str(exc))
    return _bulk_body(project_id, outcome), 202


@blp.route("/<int:project_id>/progress", methods=["GET"])
@blp.doc(operationId="getProjectProgress", description="Poll until done is true.")
@blp.response(200, ProjectProgressSchema)
@blp.alt_response(404, response="NOT_FOUND")
def get_project_progress(project_id):
    try:
        progress = db.get_project_progress(database(), project_id)
    except db.NotFoundError:
        not_found("Project", project_id)
    return progress, 200, {"Cache-Control": "no-store"}


@blp.route("/<int:project_id>/summary", methods=["POST"])
@blp.doc(
    operationId="generateProjectSummary",
    description="Generate the summary sheet from the project's current report data (Eagle Cove "
                "projects only). Poll the job; result.url downloads the HTML.",
)
@blp.response(202, JobSchema, headers=LOCATION)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(409, response="CONFLICT", description=(
    "Not an eagle_cove project, or a project job is active (details.job_id)"))
def generate_project_summary(project_id):
    return _enqueue_project_job(project_id, "project_summary", {})


@blp.route("/<int:project_id>/summary", methods=["GET"])
@blp.doc(
    operationId="downloadProjectSummary",
    description="Download the latest generated summary sheet as HTML, or as a PDF printed "
                "from it. Generate one first with generateProjectSummary. With "
                "disposition=inline the browser shows it instead of downloading it.",
    responses=downloads.file_responses("The summary sheet", "html", "pdf"),
)
@blp.arguments(downloads.FormatArgsSchema, location="query")
@blp.alt_response(404, response="NOT_FOUND", description="Unknown project, or no summary sheet yet")
@blp.alt_response(503, response="SERVICE_UNAVAILABLE", description="The PDF renderer failed")
def download_project_summary(args, project_id):
    try:
        html_path = report_export.summary_path(database(), storage.root(), project_id)
    except db.NotFoundError:
        not_found("Project", project_id)
    if html_path is None:
        abort(404, f"Project {project_id} has no summary sheet yet; generate one first.")
    inline = args["disposition"] == "inline"
    if args["format"] == "pdf":
        data = downloads.pdf_or_503(report_export.summary_pdf, html_path)
        return downloads.send(data, "pdf", f"project-{project_id}-summary.pdf", inline=inline)
    return downloads.send(html_path, "html", f"project-{project_id}-summary.html", inline=inline)


@blp.route("/<int:project_id>/export", methods=["GET"])
@blp.doc(
    operationId="exportProject",
    description="Download every non-archived report in the project as one zip: "
                "project-<id>/<folder>/index.html plus images/ per report (its current version; "
                "the folder is the BuildingID, else the address, for Eagle Cove projects, else "
                "report-<id>), "
                "project-<id>/summary.html when a summary sheet exists, and "
                "project-<id>/manifest.json listing the included reports and the skipped ones "
                "(reason no_version or no_files). HTML only.",
    responses=downloads.file_responses("The project zip", "zip"),
)
@blp.alt_response(404, response="NOT_FOUND")
def export_project(project_id):
    # A project is about 55 reports of a few MB each: spool the zip to disk, not memory.
    fileobj = tempfile.TemporaryFile()
    try:
        report_export.project_zip(database(), storage.root(), project_id, fileobj)
    except db.NotFoundError:
        fileobj.close()
        not_found("Project", project_id)
    fileobj.seek(0)
    return downloads.send(fileobj, "zip", f"project-{project_id}.zip")
