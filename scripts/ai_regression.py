"""Regression check of an AI prompt version against held-out reports (#176).

Runs the edit function and then the summary (on the polished edit output) for about 10 reports
from an app database, with the output schema enforced, and applies the automated checks below
to every response. Results go to export/ai-regression/<version>-<UTC time>/. Prints a pass/fail
table and exits 1 when any check fails. The tone read is left to a person.

    ANTHROPIC_API_KEY=... python scripts/ai_regression.py --db wildfire.db [--version v2]

By default it picks reports round-robin across phases (the BuildingID prefix) and rating
bands, skipping Not Determinable reports (they have no limitation source) and the reports the
version's examples are taken from. Pass --report to choose the reports yourself.
"""
import argparse
import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import ai_client  # noqa: E402  (needs ROOT on sys.path)
import ai_edit  # noqa: E402
import ai_inputs  # noqa: E402
import ai_prompts  # noqa: E402
import ai_summary  # noqa: E402
import db  # noqa: E402
import report_builder  # noqa: E402
import report_render  # noqa: E402

# A space or any hyphen or dash between two words.
_GAP = r"[\s\-\u2010-\u2015]"
# House-style phrases the outputs must never use (style-guide.md), case-insensitive.
BANNED = {
    "Wild fire": rf"\bwild{_GAP}fire",
    "non-combustible": rf"\bnon{_GAP}combustible",
    "you": r"\byou(?:rs?|rself|rselves)?\b",
    "we": r"\bwe\b",
    "our": r"\bours?\b",
    "must": r"\bmust\b",
    "Low Moderate": rf"\blow{_GAP}moderate\b",
}
# Word counts of the published corpus (style-guide.md): strengths plus improvements, and the
# AI-written conclusion paragraph.
OVERALL_WORDS = (35, 80)
CONCLUSION_WORDS = (70, 110)
# A house address in an example's _source, e.g. "DC 10230 N Summit View Dr" or
# "PHASE1__DC_10230_N_SummitView_Dr.txt".
_SOURCE_ADDRESS = re.compile(r"\d{3,5}[ _]+[NSEW][ _]+[A-Za-z _]+?[ _]+(?:Dr|Ct|Rd|Ln|Way|Ave)\b")


# --- Checks: each returns None on a pass, else what is wrong ----------------------------------

def check_schema(function, output, version=None):
    return ai_client._first_error(ai_prompts.load_schema(function, "output", version), output)


def check_round_trip(payload, output):
    try:
        ai_edit.check_round_trip(payload, output)
    except ai_client.AIResponseError as e:
        return str(e)
    return None


def check_numbers(payload, output):
    """Each edited text has the same numbers as its input text, and a blank stays blank (the
    app's own check, ai_edit.check_facts)."""
    try:
        ai_edit.check_facts(payload, output)
    except ai_client.AIResponseError as e:
        return str(e)
    return None


def output_texts(function, output):
    if function == ai_edit.FUNCTION:
        texts = [i[k] for i in output["items"] for k in report_render.AI_ITEM_KEYS]
        return texts + [n["text"] for n in output["notes"]] + [
            r for s in output.get("sections", []) for r in s["recommendations"]]
    return [output["overall_risk"]["strengths"], output["overall_risk"]["improvements"],
            output["conclusion"]]


def check_banned(texts):
    found = [name for name, pattern in BANNED.items()
             if any(re.search(pattern, t, re.IGNORECASE) for t in texts)]
    return f"uses {', '.join(repr(f) for f in found)}" if found else None


def check_band(payload, output):
    band = payload["rating"]["band"]
    if output["rating_band"] != band:
        return f"rating_band {output['rating_band']!r}, input band {band!r}"
    return None


def _input_numbers(payload):
    texts = [*payload["notes"], *(c["item"] for c in payload["checklist"]),
             *(i[k] for i in payload["items"] for k in ("finding", "recommendation"))]
    return set().union(*map(ai_summary._numbers, texts))


def check_grounded(payload, output):
    """Every number stated is in the input's text or is a zone boundary (as
    ai_summary.check_output), so no score or distance is invented."""
    stated = set().union(*map(ai_summary._numbers, output_texts(ai_summary.FUNCTION, output)))
    extra = sorted(stated - _input_numbers(payload) - ai_summary.ZONE_FEET)
    return f"states numbers not in the input: {', '.join(extra)}" if extra else None


def check_score(payload, output):
    """No score (total or section) is stated as a score, even when the same number appears in
    the input's text: "rating of 16", "scored 6", "16 points"."""
    scores = {payload["rating"]["total"], *payload["scores"].values()} - {None}
    for score in sorted(scores):
        pattern = rf"\b(?:rating|rated|score|scored|total)\b\W+(?:\w+\W+){{0,3}}?(?<!zone ){score}\b|\b{score}[\s\-]points?\b"
        if any(re.search(pattern, t, re.IGNORECASE)
               for t in output_texts(ai_summary.FUNCTION, output)):
            return f"states the score {score}"
    return None


def check_opener(payload, output):
    if not output["conclusion"].startswith(report_render.conclusion_opening(payload["rating"]["band"])):
        return "conclusion does not open with the standard sentence"
    return None


def _length(texts, low, high):
    words = sum(len(t.split()) for t in texts)
    return None if low <= words <= high else f"{words} words, expected {low}-{high}"


def check_overall_length(output):
    risk = output["overall_risk"]
    return _length([risk["strengths"], risk["improvements"]], *OVERALL_WORDS)


def check_conclusion_length(output):
    return _length([output["conclusion"]], *CONCLUSION_WORDS)


def edit_checks(payload, output, version=None):
    """[(check, error or None)] of an edit output. The rest are not run on a schema failure,
    and the number check not on a round-trip failure."""
    payload = {"notes": [], **payload}  # notes are optional in the input schema
    schema = check_schema(ai_edit.FUNCTION, output, version)
    if schema:
        return [("schema", schema)]
    round_trip = check_round_trip(payload, output)
    return [
        ("schema", None),
        ("id round-trip", round_trip),
        ("numbers kept", "not run" if round_trip else check_numbers(payload, output)),
        ("banned phrases", check_banned(output_texts(ai_edit.FUNCTION, output))),
    ]


def summary_checks(payload, output, version=None):
    """[(check, error or None)] of a summary output. The rest are not run on a schema failure."""
    schema = check_schema(ai_summary.FUNCTION, output, version)
    if schema:
        return [("schema", schema)]
    return [
        ("schema", None),
        ("band echo", check_band(payload, output)),
        ("banned phrases", check_banned(output_texts(ai_summary.FUNCTION, output))),
        ("numbers grounded", check_grounded(payload, output)),
        ("score not stated", check_score(payload, output)),
        ("conclusion opener", check_opener(payload, output)),
        ("overall risk length", check_overall_length(output)),
        ("conclusion length", check_conclusion_length(output)),
    ]


# --- Report selection --------------------------------------------------------------------------

def _normalized(text):
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


def example_addresses(version=None):
    """Normalized addresses of the reports the version's examples come from."""
    found = set()
    for function in ai_prompts.FUNCTIONS:
        for example in ai_prompts.load_examples(function, ai_prompts.version_for(function, version)):
            source = example.get("_source", "")
            addresses = _SOURCE_ADDRESS.findall(source)
            if not addresses and re.search(r"\bDC\b", source):
                # Fail closed: an unrecognized address would leave that report "held out".
                raise ValueError(f"no address found in example _source {source!r}")
            found |= {_normalized(a) for a in addresses}
    return found


def _is_example(address, excluded):
    address = _normalized(address)
    return any(e and e in address for e in excluded)


def select_reports(db_path, count, version=None):
    """Up to count report ids, round-robin across (phase, band) groups."""
    excluded = example_addresses(version)
    groups = defaultdict(list)
    for row in db.list_reports_page(db_path, sort=(("id", False),), limit=100000)[0]:
        if row["current_version"] is None:
            continue
        band = (ai_inputs.BANDS.get(str(row["risk_rate"] or "").strip().lower())
                or report_builder._total_score_label(row["total_score"]))
        if band in (None, "Not Determinable") or _is_example(row["address"], excluded):
            continue
        phase = str(row["building_id"] or "").split("-")[0]
        groups[(phase, band)].append(row["id"])
    picked, queues = [], [groups[k] for k in sorted(groups)]
    while len(picked) < count and any(queues):
        for queue in queues:
            if queue and len(picked) < count:
                picked.append(queue.pop(0))
    return picked


# --- Running -----------------------------------------------------------------------------------

def call(client, function, payload, version, model):
    """(output, error): the response JSON, not yet schema-checked, or why there is none."""
    try:
        ai_client.check_input(payload, function, version)
        response = client.messages.create(**ai_client.request_params(function, payload, version, model))
    except Exception as e:  # any failure (input schema, API) is a result, not a crash
        return None, f"{type(e).__name__}: {e}"
    if response.stop_reason != "end_turn":
        return None, f"stopped with {response.stop_reason!r}"
    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        return json.loads(text), None
    except json.JSONDecodeError as e:
        return None, f"not JSON: {e}"


def summary_input(db_path, report_id, edit_output):
    """The summary payload built on the edit output's polished items and notes."""
    row = db.get_version(db_path, report_id, db.get_report_summary(db_path, report_id)["current_version"])
    _summary, attrs, report, _lat = report_render.version_values(db_path, report_id, row)
    return ai_inputs.build_summary_input(attrs, report, edit_output["items"],
                                         db.get_effective_profile(db_path, report_id),
                                         accepted_notes=edit_output["notes"])


def run_report(client, db_path, report_id, version, model):
    """The result record of one report: both payloads, outputs and checks."""
    record = {"report_id": report_id}
    try:
        payload = ai_edit.current_input(db_path, report_id)
    except Exception as e:  # e.g. no such report or no version; keep the other results
        return {**record, **{fn: {"input": None, "output": None,
                                  "checks": [("response", f"{type(e).__name__}: {e}")]}
                             for fn in ("edit", "summary")}}
    edit_version = ai_prompts.version_for(ai_edit.FUNCTION, version)
    output, error = call(client, ai_edit.FUNCTION, payload, edit_version, model)
    checks = [("response", error)] if error else edit_checks(payload, output, edit_version)
    record["edit"] = {"input": payload, "output": output, "checks": checks}
    if error or any(e for _name, e in checks[:2]):
        record["summary"] = {"input": None, "output": None,
                             "checks": [("response", "not run: the edit output failed")]}
        return record
    try:
        payload = summary_input(db_path, report_id, output)
    except Exception as e:
        record["summary"] = {"input": None, "output": None,
                             "checks": [("response", f"{type(e).__name__}: {e}")]}
        return record
    summary_version = ai_prompts.version_for(ai_summary.FUNCTION, version)
    output, error = call(client, ai_summary.FUNCTION, payload, summary_version, model)
    checks = [("response", error)] if error else summary_checks(payload, output, summary_version)
    record["summary"] = {"input": payload, "output": output, "checks": checks}
    return record


def table(records):
    """The pass/fail table and the failure details, as lines."""
    lines, details = [], []
    for record in records:
        for function in ("edit", "summary"):
            checks = record[function]["checks"]
            failed = [(name, e) for name, e in checks if e]
            lines.append(f"{record['report_id']:>8}  {function:<8} {'FAIL' if failed else 'PASS'}  "
                         + "  ".join(f"{name}:{'x' if e else 'ok'}" for name, e in checks))
            details += [f"  report {record['report_id']} {function} {name}: {e}" for name, e in failed]
    return lines + ([""] + details if details else [])


def main(argv=None, client=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--db", default=os.environ.get("DATABASE", "wildfire.db"))
    parser.add_argument("--version", default=None, help="prompt version (default: latest)")
    parser.add_argument("--model", default=None, help="model (default: AI_MODEL)")
    parser.add_argument("--report", type=int, action="append", help="report id (repeatable)")
    parser.add_argument("--count", type=int, default=10)
    parser.add_argument("--out", default=os.path.join(ROOT, "export"))
    args = parser.parse_args(argv)

    version = args.version or ai_prompts.versions()[-1]
    try:
        client = client or ai_client.make_client()
    except ai_client.AIDisabledError as e:
        print(e, file=sys.stderr)
        return 2
    report_ids = args.report or select_reports(args.db, args.count, version)
    excluded = example_addresses(version)
    for rid in args.report or []:
        summary = db.get_report_summary(args.db, rid)
        if summary and _is_example(summary["address"], excluded):
            print(f"warning: report {rid} is an example of {version}, not held out", file=sys.stderr)
    if not report_ids:
        print("no reports to run", file=sys.stderr)
        return 2
    records = [run_report(client, args.db, rid, version, args.model) for rid in report_ids]

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = os.path.join(args.out, "ai-regression", f"{version}-{stamp}")
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "results.json"), "w") as f:
        json.dump({"prompt_version": version, "records": records}, f, indent=2, ensure_ascii=False)
    lines = table(records)
    with open(os.path.join(out_dir, "table.txt"), "w") as f:
        f.write("\n".join(lines) + "\n")
    print(f"prompt {version}, {len(records)} reports, results in {out_dir}")
    print("\n".join(lines))
    failed = any(e for r in records for fn in ("edit", "summary") for _name, e in r[fn]["checks"])
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
