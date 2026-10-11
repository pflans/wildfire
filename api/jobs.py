"""Background jobs: status and result of a regeneration (or other) job."""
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


class JobResultSchema(ma.Schema):
    version = ma.fields.Integer(required=True, metadata={"description": "The version the job created"})
    storage_path = ma.fields.String(required=True)
    notes = ma.fields.List(ma.fields.String(), required=True, metadata={
        "description": "Lookups that failed softly (the job still succeeded)"})
    overrides = ma.fields.List(ma.fields.String(), required=True, metadata={
        "description": "Fields whose saved overrides apply on top of the new data"})


class JobSchema(ma.Schema):
    id = ma.fields.Integer(required=True)
    type = ma.fields.String(required=True)
    status = ma.fields.String(required=True, metadata={
        "description": "queued, running, succeeded, failed or cancelled"})
    report_id = ma.fields.Integer(allow_none=True)
    batch_id = ma.fields.Integer(allow_none=True)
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


def job_body(row):
    """A jobs row as a JobSchema dict. The result is stored inside progress_json."""
    progress = json.loads(row["progress_json"]) if row["progress_json"] else None
    result = None
    if progress is not None:
        result = progress.pop("result", None)
    body = {
        k: row[k] for k in (
            "id", "type", "status", "report_id", "batch_id", "attempts", "max_attempts",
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
