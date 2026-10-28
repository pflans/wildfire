"""The AI summary of a report (#171): the Overall Risk paragraphs and the Conclusion paragraph,
written from the accepted (polished) findings and notes.

A summary has no review step: the job writes its fields as soon as the response passes its
checks. Field names are "summary:strengths", "summary:improvements" and "summary:conclusion";
they have no original text. People edit them through the report's summary_* fields
(report_fields.SUMMARY_FIELDS).
"""
import json
import re

import ai_client
import ai_inputs
import ai_prompts
import db
import report_render

FUNCTION = "summary"
# Numbers in a text, e.g. 30, 2.5 or 1,000 (thousands separators dropped), as ai_edit.
_NUMBER = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")
# The ignition zone boundaries in feet ("0-5 foot zone", "5 to 30 feet"); the prompt names
# zones this way, so they may appear without being in the input.
ZONE_FEET = {"0", "5", "30", "100"}


def current_input(db_path, report_id):
    """The summary payload of the report's current version, built from the text the report
    shows: accepted AI text of findings, recommendations and notes, else the assessor's."""
    summary = db.get_report_summary(db_path, report_id)
    if summary is None:
        raise db.NotFoundError(f"no report with id {report_id}")
    if summary["current_version"] is None:
        raise db.ConflictError(f"Report {report_id} has no version yet; generate it first.")
    row = db.get_version(db_path, report_id, summary["current_version"])
    _summary, attrs, report, _lat = report_render.version_values(db_path, report_id, row)
    profile = db.get_effective_profile(db_path, report_id)
    attrs, report = report_render.apply_ai_fields(db.list_ai_fields(db_path, report_id),
                                                  attrs, report, profile)
    items = ai_inputs.build_edit_input(attrs, report, profile)["items"]
    return ai_inputs.build_summary_input(attrs, report, items, profile)


def _numbers(text):
    return {n.replace(",", "") for n in _NUMBER.findall(text or "")}


def check_output(payload, output):
    """Reject an output whose rating_band is not the band that was sent, whose conclusion does
    not open with the standard sentence for that band, or that states a number found neither
    in the input's findings, recommendations, notes and checklist nor among the zone
    boundaries (so it cannot state a score or invent a distance)."""
    band = payload["rating"]["band"]
    if output["rating_band"] != band:
        raise ai_client.AIResponseError(
            f"response rating_band {output['rating_band']!r} differs from the input band {band!r}")
    if not output["conclusion"].startswith(report_render.conclusion_opening(band)):
        raise ai_client.AIResponseError("response conclusion does not open with the "
                                        f"standard sentence for the {band} band")
    allowed = set(ZONE_FEET)
    for text in [*payload["notes"], *(c["item"] for c in payload["checklist"]),
                 *(i[k] for i in payload["items"] for k in ("finding", "recommendation"))]:
        allowed |= _numbers(text)
    texts = [output["overall_risk"]["strengths"], output["overall_risk"]["improvements"],
             output["conclusion"]]
    extra = sorted(set().union(*map(_numbers, texts)) - allowed)
    if extra:
        raise ai_client.AIResponseError(
            f"response states numbers that are not in the input: {', '.join(extra)}")


def output_fields(output):
    """{field: (None, ai_text)} of a summary output, for db.accept_ai_result."""
    texts = {"strengths": output["overall_risk"]["strengths"],
             "improvements": output["overall_risk"]["improvements"],
             "conclusion": output["conclusion"]}
    return {f"summary:{key}": (None, texts[key]) for key in report_render.SUMMARY_KEYS}


def review(result, rows, current_hash):
    """The GET view of a summary result. rows: db.list_ai_fields of the report."""
    fields = output_fields(result["output"])
    view = {}
    for key in report_render.SUMMARY_KEYS:
        name = f"summary:{key}"
        row = rows.get(name)
        view[key] = {
            "field": name,
            "text": row["text"] if row else fields[name][1],
            "ai_text": fields[name][1],
            "state": row["state"] if row else "human",
        }
    return {
        "result_id": result["id"],
        "prompt_version": result["prompt_version"],
        "model": result["model"],
        "created_at": result["created_at"],
        "rating_band": result["output"]["rating_band"],
        "stale": result["input_hash"] != current_hash,
        **view,
    }


def prompt(result):
    """What produced a result: its prompt version, that version's system prompt (versions are
    frozen, so it is the text that was sent) and the exact user message stored with it."""
    return {
        "result_id": result["id"],
        "prompt_version": result["prompt_version"],
        "model": result["model"],
        "system_prompt": ai_prompts.load_prompt(FUNCTION, result["prompt_version"]),
        "user_message": result["user_message"],
        "payload": json.loads(result["user_message"]),
    }
