"""AI edit of a report's findings and notes (#170): run, review, accept and revert."""
import marshmallow as ma

import ai_edit
import ai_inputs
import ai_prompts
import config
import db
from api.blueprint import Blueprint
from api.context import database, not_found, request_actor
from api.errors import abort
from api.jobs import JobSchema, job_body

blp = Blueprint(
    "ai", __name__, url_prefix="/api/v1/reports",
    description="AI edits of a report's findings, recommendations and notes. The AI polishes "
                "text only; scores, severities and Y/N values are never read from its output.",
)


class RunAIEditSchema(ma.Schema):
    force = ma.fields.Boolean(load_default=False, metadata={
        "description": "Call the AI even when the latest result was made from the same input"})


class AcceptAIEditSchema(ma.Schema):
    result_id = ma.fields.Integer(required=True, metadata={
        "description": "The reviewed result (result.result_id of getAIEdit)"})
    fields = ma.fields.List(ma.fields.String(), validate=ma.validate.Length(min=1), metadata={
        "description": "Fields to accept, e.g. item:<id>:finding or note:<id>; all when absent"})


class RevertAIEditSchema(ma.Schema):
    fields = ma.fields.List(ma.fields.String(), required=True,
                            validate=ma.validate.Length(min=1))


class AIFieldSchema(ma.Schema):
    field = ma.fields.String(required=True)
    original = ma.fields.String(required=True, metadata={"description": "The assessor's text as sent"})
    polished = ma.fields.String(required=True, metadata={"description": "The AI's text"})
    text = ma.fields.String(required=True, metadata={"description": "What the report shows"})
    state = ma.fields.String(required=True, metadata={
        "description": "ai, ai-edited-by-human, stale or human"})
    accepted = ma.fields.Boolean(required=True, metadata={
        "description": "The report shows this result's text for the field"})


class AIEditItemSchema(ma.Schema):
    id = ma.fields.String(required=True)
    type = ma.fields.String(required=True, metadata={"description": "polygon or marker"})
    number = ma.fields.Integer(required=True)
    finding = ma.fields.Nested(AIFieldSchema, required=True)
    recommendation = ma.fields.Nested(AIFieldSchema, required=True)


class AIEditNoteSchema(AIFieldSchema):
    id = ma.fields.String(required=True)


class AIFlagSchema(ma.Schema):
    id = ma.fields.String(required=True, metadata={"description": "Item or note id"})
    issue = ma.fields.String(required=True)


class AIEditResultSchema(ma.Schema):
    result_id = ma.fields.Integer(required=True)
    status = ma.fields.String(required=True, metadata={
        "description": "pending_review, accepted or rejected"})
    prompt_version = ma.fields.String(required=True)
    model = ma.fields.String(required=True)
    created_at = ma.fields.String(required=True)
    stale = ma.fields.Boolean(required=True, metadata={
        "description": "The report's findings or notes changed since this result was made"})
    flags = ma.fields.List(ma.fields.Nested(AIFlagSchema), required=True, metadata={
        "description": "Possible text/score mismatches to review; they never block acceptance"})
    items = ma.fields.List(ma.fields.Nested(AIEditItemSchema), required=True)
    notes = ma.fields.List(ma.fields.Nested(AIEditNoteSchema), required=True)


class AIEditSchema(ma.Schema):
    enabled = ma.fields.Boolean(required=True, metadata={"description": "AI is configured"})
    job = ma.fields.Nested(JobSchema, allow_none=True, metadata={"description": "Latest ai_edit job"})
    result = ma.fields.Nested(AIEditResultSchema, allow_none=True, metadata={
        "description": "Latest result for the current prompt version and model"})


def _edit_view(report_id):
    path = database()
    if db.get_report_summary(path, report_id) is None:
        not_found("Report", report_id)
    job = db.latest_ai_edit_job(path, report_id)
    body = {"enabled": config.AI_ENABLED, "job": job_body(job) if job else None, "result": None}
    result = db.latest_ai_result(path, report_id, ai_edit.FUNCTION, ai_prompts.latest_version(),
                                 config.AI_MODEL)
    if result is not None:
        try:
            current_hash = ai_inputs.input_hash(ai_edit.current_input(path, report_id))
        except db.ConflictError:
            current_hash = None
        rows = db.list_ai_fields(path, report_id, {ai_edit.FUNCTION: current_hash})
        body["result"] = ai_edit.review(result, rows, current_hash)
    return body


def _edit_result(report_id, result_id):
    try:
        result = db.get_ai_result(database(), result_id)
    except db.NotFoundError:
        result = None
    if result is None or result["report_id"] != report_id or result["function"] != ai_edit.FUNCTION:
        abort(404, f"Report {report_id} has no AI edit result {result_id}.")
    return result


def _unknown(fields, known):
    unknown = sorted(set(fields) - set(known))
    if unknown:
        abort(422, "Unknown AI fields.", details={"json": {"fields": unknown}})


@blp.route("/<int:report_id>/ai/edit", methods=["POST"])
@blp.doc(operationId="runAIEdit", description=(
    "Queue an AI edit of the current version's findings, recommendations and notes. Poll the "
    "job with getJob, then review with getAIEdit. A report's first generation queues one "
    "automatically; afterwards it runs only on request. Without force, a result made from the "
    "same input is kept and no tokens are spent."))
@blp.arguments(RunAIEditSchema, location="json", required=False)
@blp.response(202, JobSchema)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(409, response="CONFLICT", description=(
    "The report is archived, has no version yet, or has an active job (details.job_id)"))
@blp.alt_response(503, response="SERVICE_UNAVAILABLE", description="AI is not configured")
def run_ai_edit(body, report_id):
    if not config.AI_ENABLED:
        abort(503, "AI is not configured (ANTHROPIC_API_KEY).")
    try:
        job = db.enqueue_ai_edit(database(), report_id, force=(body or {}).get("force", False),
                                 actor=request_actor())
    except db.NotFoundError:
        not_found("Report", report_id)
    except db.ActiveJobError as exc:
        abort(409, str(exc), details={"job_id": exc.job["id"], "status": exc.job["status"]})
    except db.ConflictError as exc:
        abort(409, str(exc))
    return job_body(job), 202, {"Location": f"/api/v1/jobs/{job['id']}"}


@blp.route("/<int:report_id>/ai/edit", methods=["GET"])
@blp.doc(operationId="getAIEdit", description=(
    "The latest AI edit: original and polished text, the text the report shows and the state "
    "of every field, the flags, and the latest job."))
@blp.response(200, AIEditSchema)
@blp.alt_response(404, response="NOT_FOUND")
def get_ai_edit(report_id):
    return _edit_view(report_id), 200, {"Cache-Control": "no-store"}


@blp.route("/<int:report_id>/ai/edit/accept", methods=["POST"])
@blp.doc(operationId="acceptAIEdit", description=(
    "Show the result's polished text in the report, for all fields or the given ones. The "
    "original text is kept for revert. Flags never block acceptance."))
@blp.arguments(AcceptAIEditSchema, location="json")
@blp.response(200, AIEditSchema)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(409, response="CONFLICT", description="The result was rejected")
def accept_ai_edit(body, report_id):
    result = _edit_result(report_id, body["result_id"])
    fields = ai_edit.result_fields(result)
    names = body.get("fields") or list(fields)
    _unknown(names, fields)
    try:
        db.accept_ai_result(database(), result["id"], {name: fields[name] for name in names},
                            actor=request_actor())
    except db.ConflictError as exc:
        abort(409, str(exc))
    return _edit_view(report_id)


@blp.route("/<int:report_id>/ai/edit/revert", methods=["POST"])
@blp.doc(operationId="revertAIEdit",
         description="Put the assessor's original text back in the given fields.")
@blp.arguments(RevertAIEditSchema, location="json")
@blp.response(200, AIEditSchema)
@blp.alt_response(404, response="NOT_FOUND")
def revert_ai_edit(body, report_id):
    path = database()
    if db.get_report_summary(path, report_id) is None:
        not_found("Report", report_id)
    rows = db.list_ai_fields(path, report_id)
    _unknown(body["fields"], [n for n, row in rows.items() if row["function"] == ai_edit.FUNCTION])
    for name in body["fields"]:
        db.revert_ai_field(path, report_id, name, actor=request_actor())
    return _edit_view(report_id)
