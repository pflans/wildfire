"""The AI edit of a report's findings and notes (#170): the job handler's input and checks,
and the review of a result (original vs polished text per field).

The edit polishes text only. Scores, severities and Y/N values go to the AI as read-only
context and are never read back from its output; accepting a result writes text fields only.
Field names follow db.accept_ai_result: "item:<id>:finding", "item:<id>:recommendation",
"note:<id>" and "section:<id>:recommendations" (a section's bullets, one per line, #213).
Results of prompt v1 have no sections.
"""
import json
import re

import ai_client
import ai_inputs
import db
import report_render

FUNCTION = "edit-findings"
# Numbers in a text, e.g. 30, 2.5 or 1,000 (thousands separators dropped).
_NUMBER = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")


def current_input(db_path, report_id):
    """The edit payload of the report's current version, as the report shows it."""
    summary = db.get_report_summary(db_path, report_id)
    if summary is None:
        raise db.NotFoundError(f"no report with id {report_id}")
    if summary["current_version"] is None:
        raise db.ConflictError(f"Report {report_id} has no version yet; generate it first.")
    row = db.get_version(db_path, report_id, summary["current_version"])
    _summary, attrs, report, _lat = report_render.version_values(db_path, report_id, row)
    return ai_inputs.build_edit_input(attrs, report, db.get_effective_profile(db_path, report_id),
                                      template=summary["template"])


def section_field(section_id):
    return f"section:{section_id}:recommendations"


def check_round_trip(payload, output):
    """Reject an output whose items or notes are not the ones sent, in the same order."""
    key = lambda item: (item["id"], item["type"], item["number"])
    if [key(i) for i in output["items"]] != [key(i) for i in payload["items"]]:
        raise ai_client.AIResponseError(
            "response items differ from the items sent (id, type, number and order must match)")
    if [n["id"] for n in output["notes"]] != [n["id"] for n in payload["notes"]]:
        raise ai_client.AIResponseError("response notes differ from the notes sent")
    key = lambda section: (section["id"], len(section["recommendations"]))
    if [key(s) for s in output.get("sections", [])] != [key(s) for s in payload.get("sections", [])]:
        raise ai_client.AIResponseError(
            "response sections differ from the sections sent (id, order and number of "
            "recommendations must match)")


def _numbers(text):
    return {n.replace(",", "") for n in _NUMBER.findall(text or "")}


def check_facts(payload, output):
    """Reject an output that writes text into a blank field or changes the numbers (counts,
    distances) of a text. Call after check_round_trip."""
    pairs = [
        (f"item {before['id']} {key}", before[key], after[key])
        for before, after in zip(payload["items"], output["items"])
        for key in report_render.AI_ITEM_KEYS
    ] + [
        (f"note {before['id']}", before["text"], after["text"])
        for before, after in zip(payload["notes"], output["notes"])
    ] + [
        (f"section {before['id']} recommendation {n}", original, polished)
        for before, after in zip(payload.get("sections", []), output.get("sections", []))
        for n, (original, polished) in enumerate(
            zip(before["recommendations"], after["recommendations"]), 1)
    ]
    for where, original, polished in pairs:
        if not original.strip() and polished.strip():
            raise ai_client.AIResponseError(f"response adds text to the blank {where}")
        if _numbers(original) != _numbers(polished):
            raise ai_client.AIResponseError(f"response changes the numbers in {where}")


def result_fields(result):
    """{field: (original, polished)} of an edit result, the originals from its stored user
    message (the exact payload sent)."""
    sent = json.loads(result["user_message"])
    output = result["output"]
    fields = {}
    for before, after in zip(sent["items"], output["items"]):
        for key in report_render.AI_ITEM_KEYS:
            fields[f"item:{before['id']}:{key}"] = (before[key], after[key])
    for before, after in zip(sent["notes"], output["notes"]):
        fields[f"note:{before['id']}"] = (before["text"], after["text"])
    for before, after in zip(sent.get("sections", []), output.get("sections", [])):
        fields[section_field(before["id"])] = (
            "\n".join(before["recommendations"]), "\n".join(after["recommendations"]))
    return fields


def _field_view(name, original, polished, rows, result_id):
    row = rows.get(name)
    return {
        "field": name,
        "original": original,
        "polished": polished,
        "text": row["text"] if row else original,
        "state": row["state"] if row else "human",
        "accepted": row is not None and row["result_id"] == result_id,
    }


def review(result, rows, current_hash):
    """The GET view of an edit result. rows: db.list_ai_fields of the report."""
    sent = json.loads(result["user_message"])
    fields = result_fields(result)
    view = lambda name: _field_view(name, *fields[name], rows, result["id"])
    return {
        "result_id": result["id"],
        "status": result["status"],
        "prompt_version": result["prompt_version"],
        "model": result["model"],
        "created_at": result["created_at"],
        "stale": result["input_hash"] != current_hash,
        "flags": result["flags"],
        "items": [
            {
                "id": item["id"], "type": item["type"], "number": item["number"],
                **{key: view(f"item:{item['id']}:{key}") for key in report_render.AI_ITEM_KEYS},
            }
            for item in sent["items"]
        ],
        "notes": [{"id": note["id"], **view(f"note:{note['id']}")} for note in sent["notes"]],
        "sections": [
            {"id": section["id"], "recommendations": view(section_field(section["id"]))}
            for section in sent.get("sections", [])
        ],
    }
