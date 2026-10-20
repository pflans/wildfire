"""The AI edit and summary inputs built from a report version (#168).

Inputs match `ai_prompts/<version>/schemas/*.input.schema.json`. They are built from the same
values the report shows: the version's source attributes and report view with its overrides
applied (report_fields.apply). `input_hash` fingerprints an input for staleness.
"""
import hashlib
import json

import locations_of_concern
import report_builder
import report_fields

# Section score field -> the schemas' score and checklist section key.
SECTIONS = {
    "score_acc": "site_access",
    "score_str": "structural",
    "score_z1": "zone_1",
    "score_z2": "zone_2",
    "score_z3": "zone_3",
}
# The Site and Access slope item of each profile. It is a terrain bucket, sent as `slope`
# rather than as a checklist item.
SLOPE_FIELDS = {"ac_overhang", "ac_slope_score"}
SLOPE_BUCKETS = {0: "<10°", 1: "10-20°", 2: "20-30°", 3: ">30°"}
BANDS = ("Low", "Moderate", "High", "Not Determinable")
# The attribute that holds the report-level assessor notes (General Notes).
NOTES_FIELD = "comments"


def _int(value):
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _scores(attrs):
    return {section: _int(attrs.get(field)) for field, section in SECTIONS.items()}


def _slope(attrs):
    for field in SLOPE_FIELDS:
        value = _int(attrs.get(field))
        if value is not None:
            return SLOPE_BUCKETS.get(value, SLOPE_BUCKETS[3])
    return None


def _checklist(attrs, profile):
    """The checklist conditions marked present, in report order, as
    {section, item, severity, points}. Inverted items count by the points they add."""
    groups, labels, severity_fields, inverted_fields = report_fields._ITEM_SOURCES.get(
        profile, report_fields._ITEM_SOURCES["default"])
    attrs = report_builder._eagle_cove_normalize_attrs(attrs, inverted_fields)
    checklist = []
    for _label, _header, component, names in groups:
        for name in names:
            points = _int(attrs.get(name))
            if name in SLOPE_FIELDS or not points or points <= 0:
                continue
            severity = report_builder.SEVERITY_WORDS.get(points, "High") if name in severity_fields else None
            checklist.append({
                "section": SECTIONS[component],
                "item": labels.get(name, name),
                "severity": severity,
                "points": points,
            })
    return checklist


def _items(report):
    """The polygons and markers. The polygon layer has no recommendation field, so a polygon's
    recommendation is empty and its finding is the fuel type and notes the report shows."""
    return [
        {
            "id": locations_of_concern.location_id(location),
            "type": location["kind"],
            "number": location["number"],
            "finding": location.get("findings") or "",
            "recommendation": location.get("recommendations") or "",
        }
        for location in (report or {}).get("locations_of_concern") or []
    ]


def _notes(attrs):
    text = (attrs.get(NOTES_FIELD) or "").strip()
    return [{"id": NOTES_FIELD, "text": text}] if text else []


def _band(attrs, total):
    """The rating band: risk_rate when it names a band (any case), else the band of the total
    score (risk_rate such as "Extreme"), else None."""
    words = {band.lower(): band for band in BANDS}
    band = words.get(str(attrs.get("risk_rate") or "").strip().lower())
    return band or report_builder._total_score_label(total)


def _apply(attrs, report, overrides):
    attrs, report = report_fields.apply(overrides or {}, attrs or {}, report)
    return attrs or {}, report


def build_edit_input(attrs, report, profile="default", overrides=None):
    """The edit-findings input for a report: attrs are its source attributes, report its
    report_render.version_report_view dict, overrides its override snapshot."""
    attrs, report = _apply(attrs, report, overrides)
    total = report_builder._total_score(attrs)
    return {
        "scores": {**_scores(attrs), "total": _int(total), "band": _band(attrs, total)},
        "slope": _slope(attrs),
        "checklist": [{**item, "present": True} for item in _checklist(attrs, profile)],
        "items": _items(report),
        "notes": _notes(attrs),
    }


def build_summary_input(attrs, report, accepted_items, profile="default", overrides=None,
                        accepted_notes=None, limitation=None, observed_band=None):
    """The summary input for a report, from the accepted polished items (edit output items).

    accepted_notes: the accepted polished note texts; None uses the assessor's own notes.
    limitation and observed_band (the observed vegetation and site access band) are only
    sent for a Not Determinable rating.
    """
    attrs, report = _apply(attrs, report, overrides)
    total = report_builder._total_score(attrs)
    band = _band(attrs, total)
    if band is None:
        raise ValueError("the report has no rating band: no recognized risk_rate and no total score")
    rating = {"band": band, "total": _int(total)}
    if band == "Not Determinable":
        rating["total"] = None
        rating["observed_vegetation_site_access_band"] = observed_band
        if limitation:
            rating["limitation"] = limitation
    if accepted_notes is None:
        accepted_notes = [note["text"] for note in _notes(attrs)]
    return {
        "rating": rating,
        "scores": _scores(attrs),
        "slope": _slope(attrs),
        "checklist": _checklist(attrs, profile),
        "items": [
            {key: item[key] for key in ("id", "type", "number", "finding", "recommendation")}
            for item in accepted_items
        ],
        "notes": list(accepted_notes),
    }


def canonical_json(payload):
    """Sorted keys, no whitespace: equal payloads give equal text."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def input_hash(payload):
    """SHA-256 hex digest of the payload's canonical JSON."""
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()
