"""AI edit of a report's findings and notes (#170): run, review, accept and revert. AI summary
(#171): run, view, and the prompt that produced it. Batch summaries (#174): estimate and run."""
import marshmallow as ma

import ai_batch
import ai_edit
import ai_inputs
import ai_prompts
import ai_summary
import config
import db
from api.blueprint import Blueprint
from api.context import database, not_found, request_actor
from api.errors import abort
from api.jobs import JobSchema, SkippedReportSchema, job_body

blp = Blueprint(
    "ai", __name__, url_prefix="/api/v1/reports",
    description="AI edits of a report's findings, recommendations and notes, and the AI summary "
                "(Overall Risk and Conclusion text). The AI writes text only; scores, severities "
                "and Y/N values are never read from its output.",
)


batch_blp = Blueprint(
    "ai-batch", __name__, url_prefix="/api/v1/ai",
    description="AI summaries of many reports at once, through the Message Batches API.",
)


class SummarySelectionSchema(ma.Schema):
    report_ids = ma.fields.List(ma.fields.Integer(), validate=ma.validate.Length(min=1),
                                metadata={"description": "Reports to summarize"})
    all_stale = ma.fields.Boolean(load_default=False, metadata={
        "description": "Every report whose summary is stale (instead of report_ids)"})
    force = ma.fields.Boolean(load_default=False, metadata={
        "description": "Also send the given reports whose summary is current"})

    @ma.validates_schema
    def one_selection(self, data, **kwargs):
        if bool(data.get("report_ids")) == bool(data.get("all_stale")):
            raise ma.ValidationError("Give report_ids or all_stale: true.", "report_ids")


class RunSummaryBatchSchema(SummarySelectionSchema):
    confirmed = ma.fields.Boolean(required=True, validate=ma.validate.Equal(True), metadata={
        "description": "Must be true: the user has seen the estimate"})


class CostRangeSchema(ma.Schema):
    low = ma.fields.Float(required=True)
    high = ma.fields.Float(required=True)


class SummaryEstimateSchema(ma.Schema):
    report_count = ma.fields.Integer(required=True, metadata={"description": "Reports to send"})
    skipped = ma.fields.List(ma.fields.Nested(SkippedReportSchema), required=True)
    input_tokens = ma.fields.Integer(required=True, metadata={
        "description": "Input tokens of all requests, from the token-counting endpoint"})
    model = ma.fields.String(required=True)
    cost_usd = ma.fields.Nested(CostRangeSchema, allow_none=True, metadata={
        "description": "Rough batch cost; null when the model's prices are unknown"})
    note = ma.fields.String(required=True)


ESTIMATE_NOTE = (
    "The system prompt is cached and shared by every report; cache hits inside a batch are "
    "best-effort, so the low cost assumes every report after the first reads it from the cache "
    f"and the high cost assumes none do. Output is assumed to be {ai_batch.OUTPUT_TOKENS[0]} to "
    f"{ai_batch.OUTPUT_TOKENS[1]} tokens per report. Batches cost half the standard price.")


def _selection(body):
    if not config.AI_ENABLED:
        abort(503, "AI is not configured (ANTHROPIC_API_KEY).")
    return ai_batch.select(database(), body.get("report_ids"), body["force"])


@batch_blp.route("/summary/estimate", methods=["POST"])
@batch_blp.doc(operationId="estimateAISummaryBatch", description=(
    "How many reports a batch summary run would send, which it would skip and why, their "
    "input tokens and a rough cost. Counting tokens is free; nothing is generated."))
@batch_blp.arguments(SummarySelectionSchema, location="json")
@batch_blp.response(200, SummaryEstimateSchema)
@batch_blp.alt_response(503, response="SERVICE_UNAVAILABLE", description="AI is not configured")
def estimate_ai_summary_batch(body):
    selected, skipped = _selection(body)
    return {**ai_batch.estimate(selected), "skipped": skipped, "note": ESTIMATE_NOTE}


@batch_blp.route("/summary/batch", methods=["POST"])
@batch_blp.doc(operationId="runAISummaryBatch", description=(
    "Queue an ai_summary_batch job that sends the selected reports through the Message "
    "Batches API and shows each summary in its report as it is stored. Without force, reports "
    "whose summary is current are skipped. Poll the job with getJob; its result.run_report "
    "has the counts and token use."))
@batch_blp.arguments(RunSummaryBatchSchema, location="json")
@batch_blp.response(202, JobSchema)
@batch_blp.alt_response(409, response="CONFLICT", description=(
    "No report to send, or a batch summary job is already active (details.job_id)"))
@batch_blp.alt_response(503, response="SERVICE_UNAVAILABLE", description="AI is not configured")
def run_ai_summary_batch(body):
    selected, skipped = _selection(body)
    if not selected:
        abort(409, "No report needs a summary.", details={"skipped": skipped})
    try:
        job = db.enqueue_ai_summary_batch(
            database(), {"report_ids": list(selected), "force": body["force"]},
            actor=request_actor())
    except db.ActiveJobError as exc:
        abort(409, str(exc), details={"job_id": exc.job["id"], "status": exc.job["status"]})
    return job_body(job), 202, {"Location": f"/api/v1/jobs/{job['id']}"}


class RunAIEditSchema(ma.Schema):
    force = ma.fields.Boolean(load_default=False, metadata={
        "description": "Call the AI even when the latest result was made from the same input"})


class AcceptAIEditSchema(ma.Schema):
    result_id = ma.fields.Integer(required=True, metadata={
        "description": "The reviewed result (result.result_id of getAIEdit)"})
    fields = ma.fields.List(ma.fields.String(), validate=ma.validate.Length(min=1), metadata={
        "description": "Fields to accept, e.g. item:<id>:finding, note:<id> or "
                       "section:<id>:recommendations; all when absent"})


class RevertAIEditSchema(ma.Schema):
    fields = ma.fields.List(ma.fields.String(), required=True,
                            validate=ma.validate.Length(min=1))


class EditAITextSchema(ma.Schema):
    texts = ma.fields.Dict(keys=ma.fields.String(), values=ma.fields.String(), required=True,
                           validate=ma.validate.Length(min=1), metadata={
        "description": "New report text by accepted field, e.g. {\"item:<id>:finding\": \"...\"}"})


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


class AIEditSectionSchema(ma.Schema):
    id = ma.fields.String(required=True, metadata={
        "description": "site_access, structural, zone_1, zone_2 or zone_3"})
    recommendations = ma.fields.Nested(AIFieldSchema, required=True, metadata={
        "description": "The section's Recommendations box, one recommendation per line"})


class AIFlagSchema(ma.Schema):
    id = ma.fields.String(required=True, metadata={"description": "Item, note or section id"})
    issue = ma.fields.String(required=True)


class AIEditResultSchema(ma.Schema):
    result_id = ma.fields.Integer(required=True)
    status = ma.fields.String(required=True, metadata={
        "description": "pending_review, accepted or rejected"})
    prompt_version = ma.fields.String(required=True)
    model = ma.fields.String(required=True)
    created_at = ma.fields.String(required=True)
    stale = ma.fields.Boolean(required=True, metadata={
        "description": "The report's findings, notes or section recommendations changed since "
                       "this result was made, or it was made with an older prompt version"})
    flags = ma.fields.List(ma.fields.Nested(AIFlagSchema), required=True, metadata={
        "description": "Possible text/score mismatches to review; they never block acceptance"})
    items = ma.fields.List(ma.fields.Nested(AIEditItemSchema), required=True)
    notes = ma.fields.List(ma.fields.Nested(AIEditNoteSchema), required=True)
    sections = ma.fields.List(ma.fields.Nested(AIEditSectionSchema), required=True, metadata={
        "description": "Section Recommendations boxes (prompt v2 on); empty for older results"})


class AISummaryFieldSchema(ma.Schema):
    field = ma.fields.String(required=True, metadata={"description": "e.g. summary:conclusion"})
    text = ma.fields.String(required=True, metadata={"description": "What the report shows"})
    ai_text = ma.fields.String(required=True, metadata={"description": "The AI's text"})
    state = ma.fields.String(required=True, metadata={
        "description": "ai, ai-edited-by-human or stale"})


class AISummaryResultSchema(ma.Schema):
    result_id = ma.fields.Integer(required=True)
    prompt_version = ma.fields.String(required=True)
    model = ma.fields.String(required=True)
    created_at = ma.fields.String(required=True)
    rating_band = ma.fields.String(required=True)
    stale = ma.fields.Boolean(required=True, metadata={
        "description": "The report's scores, findings or notes changed since this summary was "
                       "made; it is only regenerated on request"})
    strengths = ma.fields.Nested(AISummaryFieldSchema, required=True)
    improvements = ma.fields.Nested(AISummaryFieldSchema, required=True)
    conclusion = ma.fields.Nested(AISummaryFieldSchema, required=True)


class AISummarySchema(ma.Schema):
    enabled = ma.fields.Boolean(required=True, metadata={"description": "AI is configured"})
    job = ma.fields.Nested(JobSchema, allow_none=True, metadata={
        "description": "Latest ai_summary job"})
    result = ma.fields.Nested(AISummaryResultSchema, allow_none=True, metadata={
        "description": "Latest summary for the current prompt version and model"})


class AISummaryPromptSchema(ma.Schema):
    result_id = ma.fields.Integer(required=True)
    prompt_version = ma.fields.String(required=True)
    model = ma.fields.String(required=True)
    system_prompt = ma.fields.String(required=True, metadata={
        "description": "The system prompt of that (frozen) prompt version"})
    user_message = ma.fields.String(required=True, metadata={
        "description": "The exact user message that was sent"})
    payload = ma.fields.Dict(required=True, metadata={"description": "user_message, parsed"})


class AIEditSchema(ma.Schema):
    enabled = ma.fields.Boolean(required=True, metadata={"description": "AI is configured"})
    job = ma.fields.Nested(JobSchema, allow_none=True, metadata={"description": "Latest ai_edit job"})
    result = ma.fields.Nested(AIEditResultSchema, allow_none=True, metadata={
        "description": "Latest result for the model, of any prompt version"})


def _edit_view(report_id):
    path = database()
    if db.get_report_summary(path, report_id) is None:
        not_found("Report", report_id)
    job = db.latest_ai_job(path, report_id, "ai_edit")
    body = {"enabled": config.AI_ENABLED, "job": job_body(job) if job else None, "result": None}
    # Of any prompt version, so a result made before a new version still shows (as stale).
    result = db.latest_ai_result(path, report_id, ai_edit.FUNCTION, None, config.AI_MODEL)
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
    return _enqueue(report_id, "ai_edit", body)


def _enqueue(report_id, job_type, body):
    try:
        job = db.enqueue_ai_job(database(), report_id, job_type,
                                force=(body or {}).get("force", False), actor=request_actor())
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
    # The first accepted edit queues the report's first summary; later ones only make it stale.
    if config.AI_ENABLED and db.get_report_summary(database(), report_id)["template"] == "home":
        db.queue_first_ai_summary(database(), report_id, actor=request_actor())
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


@blp.route("/<int:report_id>/ai/edit/text", methods=["POST"])
@blp.doc(operationId="editAIEditText", description=(
    "Change the report text of accepted AI edit fields by hand. The AI and original text are "
    "kept, so the field shows as edited and can still be reverted."))
@blp.arguments(EditAITextSchema, location="json")
@blp.response(200, AIEditSchema)
@blp.alt_response(404, response="NOT_FOUND")
def edit_ai_edit_text(body, report_id):
    path = database()
    if db.get_report_summary(path, report_id) is None:
        not_found("Report", report_id)
    rows = db.list_ai_fields(path, report_id)
    _unknown(body["texts"], [n for n, row in rows.items() if row["function"] == ai_edit.FUNCTION])
    for name, text in body["texts"].items():
        db.edit_ai_field(path, report_id, name, text, actor=request_actor())
    return _edit_view(report_id)


def _latest_summary(path, report_id):
    if db.get_report_summary(path, report_id) is None:
        not_found("Report", report_id)
    return db.latest_ai_result(path, report_id, ai_summary.FUNCTION, ai_prompts.latest_version(ai_summary.FUNCTION),
                               config.AI_MODEL)


@blp.route("/<int:report_id>/ai/summary", methods=["POST"])
@blp.doc(operationId="runAISummary", description=(
    "Queue a new AI summary from the current version's scores and the text the report shows "
    "(accepted AI edits included). The summary is shown in the report as soon as the job "
    "succeeds. The first accepted AI edit queues one automatically; afterwards it runs only "
    "on request. Without force, a summary made from the same input is kept."))
@blp.arguments(RunAIEditSchema, location="json", required=False)
@blp.response(202, JobSchema)
@blp.alt_response(404, response="NOT_FOUND")
@blp.alt_response(409, response="CONFLICT", description=(
    "The report is archived, has no version yet, is not a home report, or has an active job "
    "(details.job_id)"))
@blp.alt_response(503, response="SERVICE_UNAVAILABLE", description="AI is not configured")
def run_ai_summary(body, report_id):
    if not config.AI_ENABLED:
        abort(503, "AI is not configured (ANTHROPIC_API_KEY).")
    summary = db.get_report_summary(database(), report_id)
    if summary is None:
        not_found("Report", report_id)
    if summary["template"] != "home":
        abort(409, "Only home reports have a summary.")
    return _enqueue(report_id, "ai_summary", body)


@blp.route("/<int:report_id>/ai/summary", methods=["GET"])
@blp.doc(operationId="getAISummary", description=(
    "The latest AI summary: the text the report shows, the AI's text and the state of each "
    "field, whether it is stale, and the latest job. Reading it never calls the AI."))
@blp.response(200, AISummarySchema)
@blp.alt_response(404, response="NOT_FOUND")
def get_ai_summary(report_id):
    path = database()
    result = _latest_summary(path, report_id)
    job = db.latest_ai_job(path, report_id, "ai_summary")
    body = {"enabled": config.AI_ENABLED, "job": job_body(job) if job else None, "result": None}
    if result is not None:
        try:
            current_hash = ai_inputs.input_hash(ai_summary.current_input(path, report_id))
        except db.ConflictError:
            current_hash = None
        rows = db.list_ai_fields(path, report_id, {ai_summary.FUNCTION: current_hash})
        body["result"] = ai_summary.review(result, rows, current_hash)
    return body, 200, {"Cache-Control": "no-store"}


@blp.route("/<int:report_id>/ai/summary/prompt", methods=["GET"])
@blp.doc(operationId="getAISummaryPrompt", description=(
    "What produced the latest summary: its prompt version, that version's system prompt and "
    "the exact user payload, as stored with the result (not rebuilt from current data)."))
@blp.response(200, AISummaryPromptSchema)
@blp.alt_response(404, response="NOT_FOUND", description="No report, or no summary yet")
def get_ai_summary_prompt(report_id):
    result = _latest_summary(database(), report_id)
    if result is None:
        abort(404, f"Report {report_id} has no AI summary.")
    return ai_summary.prompt(result)
