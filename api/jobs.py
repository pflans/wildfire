"""Background jobs: status and result of a regeneration, project sync, summary or AI job."""
import json

import marshmallow as ma
from flask import current_app

import db
from api.blueprint import Blueprint
from api.errors import abort

blp = Blueprint(
    "jobs", __name__, url_prefix="/api/v1/jobs",
    description="Background jobs run by the worker process (python -m worker)",
)


class JobProgressSchema(ma.Schema):
    stage = ma.fields.String(required=True)
    completed = ma.fields.Integer(required=True)
    total = ma.fields.Integer(required=True)


class FailedReportSchema(ma.Schema):
    report_id = ma.fields.Integer(required=True)
    error = ma.fields.String(required=True)


class SkippedReportSchema(ma.Schema):
    report_id = ma.fields.Integer(required=True)
    reason = ma.fields.String(required=True, metadata={"description": (
        "current, not_found, archived, not_home, no_version, not_determinable or invalid_input")})


class RunReportSchema(ma.Schema):
    processed = ma.fields.Integer(required=True, metadata={"description": "Summaries stored"})
    skipped = ma.fields.Integer(required=True, metadata={"description": "Reports not sent"})
    failed = ma.fields.Integer(required=True, metadata={
        "description": "Reports whose request errored, whose result is missing, or whose "
                       "response failed the checks"})
    input_tokens = ma.fields.Integer(required=True)
    output_tokens = ma.fields.Integer(required=True)
    cache_read_tokens = ma.fields.Integer(required=True)
    cache_write_tokens = ma.fields.Integer(required=True)
    total_tokens = ma.fields.Integer(required=True)
    cache_hit_rate = ma.fields.Float(allow_none=True, metadata={
        "description": "Share of input tokens read from the cache; null when nothing was sent"})
    skipped_reports = ma.fields.List(ma.fields.Nested(SkippedReportSchema), required=True)
    failures = ma.fields.List(ma.fields.Nested(FailedReportSchema), required=True)


class JobResultSchema(ma.Schema):
    """Fields by job type; absent keys are omitted.

    regenerate_report: version, storage_path, notes, overrides.
    sync_project_source: created, updated, conflicts, missing, skipped, duplicate_building_ids.
    project_summary: storage_path, file, url, rows, pending, thumbnails_missing.
    ai_edit, ai_summary: result_id, skipped.
    ai_summary_batch: run_report.
    """
    version = ma.fields.Integer(metadata={"description": "The version the job created"})
    storage_path = ma.fields.String(metadata={"description": "Directory of the job's output under STORAGE_DIR"})
    notes = ma.fields.List(ma.fields.String(), metadata={
        "description": "Lookups that failed softly (the job still succeeded)"})
    overrides = ma.fields.List(ma.fields.String(), metadata={
        "description": "Fields whose saved overrides apply on top of the new data"})
    file = ma.fields.String(metadata={"description": "Output file name (project_summary)"})
    url = ma.fields.String(metadata={"description": "Download URL of the output (project_summary)"})
    rows = ma.fields.Integer(metadata={"description": "Summary rows (project_summary)"})
    pending = ma.fields.Integer(metadata={
        "description": "Summary rows whose report has no version yet (project_summary)"})
    thumbnails_missing = ma.fields.Integer(metadata={
        "description": "Summary rows without a thumbnail (project_summary)"})
    created = ma.fields.Integer(metadata={"description": "Reports created (sync_project_source)"})
    updated = ma.fields.Integer(metadata={"description": "Existing reports whose feature was updated (sync_project_source)"})
    conflicts = ma.fields.List(ma.fields.Integer(), metadata={
        "description": "Reports in another project, left untouched (sync_project_source)"})
    missing = ma.fields.List(ma.fields.Integer(), metadata={
        "description": "Objectids of project reports no longer in the layer (sync_project_source)"})
    skipped = ma.fields.List(ma.fields.Dict(), metadata={
        "description": "Features not imported, with reason and building_id (sync_project_source)"})
    result_id = ma.fields.Integer(metadata={"description": "The AI result the job saved or kept (ai_edit, ai_summary)"})
    skipped = ma.fields.Boolean(metadata={
        "description": "The latest result was made from the same input, so the AI was not called (ai_edit, ai_summary)"})
    run_report = ma.fields.Nested(RunReportSchema, metadata={
        "description": "End-of-run report (ai_summary_batch)"})
    duplicate_building_ids = ma.fields.List(ma.fields.String(), metadata={
        "description": "BuildingIDs that occur on more than one feature (sync_project_source)"})


class JobSchema(ma.Schema):
    id = ma.fields.Integer(required=True)
    type = ma.fields.String(required=True)
    status = ma.fields.String(required=True, metadata={
        "description": "queued, running, succeeded, failed or cancelled"})
    report_id = ma.fields.Integer(allow_none=True)
    project_id = ma.fields.Integer(allow_none=True)
    payload = ma.fields.Dict(required=True)
    attempts = ma.fields.Integer(required=True)
    max_attempts = ma.fields.Integer(required=True)
    progress = ma.fields.Nested(JobProgressSchema, allow_none=True)
    result = ma.fields.Nested(JobResultSchema, allow_none=True, metadata={
        "description": "Null until the job has succeeded"})
    error = ma.fields.String(allow_none=True, metadata={"description": "Last error message"})
    run_after = ma.fields.String(allow_none=True, metadata={"description": "Earliest next attempt (retry backoff)"})
    heartbeat_at = ma.fields.String(allow_none=True)
    created_at = ma.fields.String(required=True)
    started_at = ma.fields.String(allow_none=True)
    finished_at = ma.fields.String(allow_none=True)


class EnqueuedSchema(ma.Schema):
    report_id = ma.fields.Integer(required=True)
    job_id = ma.fields.Integer(required=True)


class SkippedSchema(ma.Schema):
    report_id = ma.fields.Integer(required=True)
    reason = ma.fields.String(required=True, metadata={"description": (
        "not_found, archived, active_job, resync_unsupported or project_sync_active")})
    job_id = ma.fields.Integer(allow_none=True, metadata={
        "description": "The active job (reason active_job)"})


class BulkEnqueueSchema(ma.Schema):
    project_id = ma.fields.Integer(metadata={"description": "Absent for a cross-project selection"})
    enqueued = ma.fields.List(ma.fields.Nested(EnqueuedSchema), required=True)
    skipped = ma.fields.List(ma.fields.Nested(SkippedSchema), required=True)


def job_body(row):
    """A jobs row as a JobSchema dict. The result is stored inside progress_json."""
    progress = json.loads(row["progress_json"]) if row["progress_json"] else None
    result = None
    if progress is not None:
        result = progress.pop("result", None)
    body = {
        k: row[k] for k in (
            "id", "type", "status", "report_id", "project_id", "attempts", "max_attempts",
            "error", "run_after", "heartbeat_at", "created_at", "started_at", "finished_at",
        )
    }
    body["payload"] = json.loads(row["payload_json"] or "{}")
    body["progress"] = progress
    body["result"] = result
    return body


@blp.route("/<int:job_id>", methods=["GET"])
@blp.doc(operationId="getJob", description="Poll this until status is succeeded or failed.")
@blp.response(200, JobSchema)
@blp.alt_response(404, response="NOT_FOUND")
def get_job(job_id):
    row = db.get_job(current_app.config["DATABASE"], job_id)
    if row is None:
        abort(404, f"Job {job_id} not found.")
    return job_body(row), 200, {"Cache-Control": "no-store"}
