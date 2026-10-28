"""The user payloads for the AI edit and summary functions (#168), built from a report version.

`attrs` is the version's ArcGIS attribute snapshot and `report` its version_report_view dict;
the version's overrides are applied first, so the payload matches what the report shows. The
payloads follow `ai_prompts/<version>/schemas/*.input.schema.json`. `input_hash` keys a stored
AI result to the input it was generated from, for staleness.
"""
import hashlib
import json

import report_builder
import report_fields
from locations_of_concern import location_id

# Section score field -> the schemas' section name.
SECTIONS = report_builder.SECTION_IDS
# The Site and Access slope item of each profile. It is a terrain bucket, not a checklist item.
SLOPE_FIELDS = {"ac_overhang", "ac_slope_score"}
SLOPE_BUCKETS = {0: "<10°", 1: "10-20°", 2: "20-30°", 3: ">30°"}
# risk_rate values (lower case) -> rating band. The schemas have no Extreme band.
BANDS = {
    "low": "Low",
    "moderate": "Moderate",
    "medium": "Moderate",
    "high": "High",
    "extreme": "High",
    "not determinable": "Not Determinable",
}
# Assessor text attributes sent as report-level notes, in report order.
NOTE_FIELDS = ["comments", "recommendations"]


def _int(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def _applied(attrs, report, overrides):
    attrs, report = report_fields.apply(overrides or {}, attrs or {}, report)
    return attrs or {}, report


def _scores(attrs):
    return {section: _int(attrs.get(field)) for field, section in SECTIONS.items()}


def _total(attrs):
    return _int(report_builder._total_score(attrs))


def rating_band(attrs):
    """The report's rating band: risk_rate, else the band of the total score. A report with
    neither has no rating, which is Not Determinable."""
    band = BANDS.get(str(attrs.get("risk_rate") or "").strip().lower())
    return band or report_builder._total_score_label(_total(attrs)) or "Not Determinable"


def _slope(attrs):
    for field in SLOPE_FIELDS:
        value = _int(attrs.get(field))
        if value is not None:
            return SLOPE_BUCKETS.get(value, SLOPE_BUCKETS[3])
    return None


def _checklist(attrs, profile):
    """The conditions marked present, in report order: section, item, severity, points."""
    groups, labels, severity_fields, _inverted = report_fields.ITEM_SOURCES.get(
        profile, report_fields.ITEM_SOURCES["default"])
    specs = report_fields.ITEM_FIELDS.get(profile, report_fields.ITEM_FIELDS["default"])
    checklist = []
    for _label, _header, component, names in groups:
        for name in names:
            if name in SLOPE_FIELDS:
                continue
            points = _int(report_fields.item_points(specs[name], attrs.get(name)))
            if not points or points <= 0:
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
    """Polygons and markers in map order. A polygon's recommendation is its fuel type's
    standard one (report_render.version_report_view), else empty."""
    return [
        {
            "id": location_id(location),
            "type": location["kind"],
            "number": location["number"],
            "finding": location.get("findings") or "",
            "recommendation": location.get("recommendations") or "",
        }
        for location in (report or {}).get("locations_of_concern") or []
    ]


def section_boxes(attrs, report, profile="default"):
    """{section id: [recommendation]} of the report's section Recommendations boxes, as the
    report lists them: the section's edited text (#212), else what its item scores trigger."""
    edited = report_fields.section_texts(report)
    triggered = report_builder.triggered_recommendations(attrs, profile)
    return {
        SECTIONS[component]: (report_builder.text_lines(edited[component])
                              if component in edited else recommendations)
        for component, recommendations in triggered.items()
    }


def _sections(attrs, report, profile, template):
    """The boxes with recommendations, in report order. Only home reports have boxes."""
    if template != "home":
        return []
    return [
        {"id": section, "recommendations": recommendations}
        for section, recommendations in section_boxes(attrs, report, profile).items()
        if recommendations
    ]


def _notes(attrs):
    return [
        {"id": field, "text": attrs[field].strip()}
        for field in NOTE_FIELDS
        if isinstance(attrs.get(field), str) and attrs[field].strip()
    ]


def build_edit_input(attrs, report, profile="default", overrides=None, template="home"):
    """The edit-findings payload: scores (with total and band), slope, checklist, items,
    notes and section Recommendations boxes. Scores are read-only context for the AI."""
    attrs, report = _applied(attrs, report, overrides)
    return {
        "scores": {**_scores(attrs), "total": _total(attrs), "band": rating_band(attrs)},
        "slope": _slope(attrs),
        "checklist": [{**entry, "present": True} for entry in _checklist(attrs, profile)],
        "items": _items(report),
        "notes": _notes(attrs),
        "sections": _sections(attrs, report, profile, template),
    }


def build_summary_input(attrs, report, accepted_items, profile="default", overrides=None,
                        accepted_notes=None, limitation=None, observed_band=None):
    """The summary payload, built on the accepted (polished) items.

    accepted_items: edit output items ({id, type, number, finding, recommendation, ...}).
    accepted_notes: edit output notes ({id, text}); None sends the report's own notes.
    limitation, observed_band: why a Not Determinable rating could not be determined, and the
    band the observed vegetation and site access point to. Ignored for other bands.
    """
    attrs, report = _applied(attrs, report, overrides)
    band = rating_band(attrs)
    rating = {"band": band, "total": None if band == "Not Determinable" else _total(attrs)}
    if band == "Not Determinable":
        rating["observed_vegetation_site_access_band"] = observed_band
        if limitation:
            rating["limitation"] = limitation
    notes = _notes(attrs) if accepted_notes is None else accepted_notes
    return {
        "rating": rating,
        "scores": _scores(attrs),
        "slope": _slope(attrs),
        "checklist": _checklist(attrs, profile),
        "items": [
            {key: item[key] for key in ("id", "type", "number", "finding", "recommendation")}
            for item in accepted_items
        ],
        "notes": [note["text"] for note in notes if note["text"].strip()],
    }


def input_hash(payload):
    """SHA-256 of the payload's canonical JSON (sorted keys, no whitespace)."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
