"""The shared render path (D6): a report version -> template context -> standalone HTML bundle.

Flask-free; never imports `app`. Values are the version's source snapshot with the version's
override snapshot applied (#89).
"""
import json
import os
import re
import shutil
from dataclasses import dataclass, field

import jinja2

import ai_inputs
import db
import mapping
import report_builder
import report_fields
from locations_of_concern import location_id, with_default_recommendations

TEMPLATE_NAME = "index.html"
# Template file per project template (db.TEMPLATES); vacant_land.html extends index.html.
TEMPLATE_FILES = {"home": TEMPLATE_NAME, "vacant_land": "vacant_land.html"}
_ROOT = os.path.dirname(os.path.abspath(__file__))
_TEMPLATES_DIR = os.path.join(_ROOT, "templates")
REPORT_ASSETS_DIR = os.path.join(_ROOT, report_builder.REPORT_ASSETS_DIR)
# Same autoescape rule as Flask's environment for .html templates. The template uses no Flask
# globals (url_for, get_flashed_messages).
_env = jinja2.Environment(
    loader=jinja2.FileSystemLoader(_TEMPLATES_DIR),
    autoescape=jinja2.select_autoescape(["html"]),
)

_EAGLE_COVE_LABELS = {"attribute_labels": report_builder.EAGLE_COVE_ATTRIBUTE_LABELS}
PROFILES = {
    "default": {"identification": {}, "assessment": {}, "breakdown": {}},
    "eagle_cove": {
        "identification": _EAGLE_COVE_LABELS,
        "assessment": report_builder.ASSESSMENT_PROFILES["eagle_cove"],
        "breakdown": {"assessment_groups": report_builder.EAGLE_COVE_ASSESSMENT_GROUPS},
    },
}


# "Polygon 1 – text": the label is shown in bold.
_LABELLED = re.compile(r"((?:Polygon|Marker) \d+)\s+[\u2013-]\s+(.*)", re.S)


def _paragraphs(text):
    """Blank-line separated paragraphs of an editable text, as {label, text} dicts."""
    paragraphs = []
    for part in re.split(r"\n\s*\n", (text or "").strip()):
        if not part.strip():
            continue
        match = _LABELLED.fullmatch(part.strip())
        label, body = match.groups() if match else (None, part.strip())
        paragraphs.append({"label": label, "text": body})
    return paragraphs


def _lot_view(report):
    """The vacant land texts (#142): overrides, else Existing Lot Conditions from the general
    notes (#242) and Recommendations built from the locations. Plus the general notes' photos
    the overrides don't hide."""
    if report is None:
        return None
    general_notes = report.get("general_notes")
    conditions = report.get("lot_conditions")
    if "lot_conditions" not in report:
        conditions = report_fields.default_lot_conditions(general_notes)
    recommendations = report.get("lot_recommendations")
    if "lot_recommendations" not in report:
        recommendations = report_fields.default_recommendations(report["locations_of_concern"])
    hidden = report_fields.hidden_photos(report)
    return {
        "property_owner": report.get("property_owner"),
        "conditions": _paragraphs(conditions),
        "recommendations": _paragraphs(recommendations),
        "photos": [
            {"label": photo["label"], "url": f"images/{photo['filename']}"}
            for photo in report_fields.lot_photos(general_notes) if photo["key"] not in hidden
        ],
    }


class NotFound(Exception):
    """The report or version does not exist."""


class NoFiles(Exception):
    """The version has no files of its own to export (no storage_path)."""


@dataclass
class Bundle:
    """A standalone report: index.html plus the files it references, as (arcname, path)."""
    html: str
    files: list = field(default_factory=list)


def version_report_view(version_row):
    """The template's `report` dict for a version, with image URLs relative to the bundle."""
    streetview_url = None
    if version_row["streetview_status"] == "OK" and version_row["streetview_image_path"]:
        streetview_url = version_row["streetview_image_path"]
    # The version's own copy of an uploaded cover (#114); computed data has none.
    cover_upload = (
        version_row["cover_image_path"] if "cover_image_path" in version_row.keys() else None
    )
    # Whether the version's map drew a layer (#133); older versions and computed data drew both.
    drawn = lambda column: column not in version_row.keys() or version_row[column] != 0
    return {
        "parcel_acres": version_row["parcel_acres"],
        "building_sqft": version_row["building_sqft"],
        "map_image_url": version_row["map_image_path"] or None,
        "streetview_image_url": streetview_url,
        "streetview_status": version_row["streetview_status"],
        "cover_image_url": cover_upload or streetview_url,
        "cover_is_upload": bool(cover_upload),
        "map_shows_parcels": drawn("map_show_parcels"),
        "map_shows_footprints": drawn("map_show_footprints"),
        # The zoom the version's map used (#134); older versions and computed data used the default.
        "map_zoom": (version_row["map_zoom"] if "map_zoom" in version_row.keys() else None)
                    or mapping.DEFAULT_ZOOM,
        "generated_at": version_row["generated_at"],
        "in_wui_zone": version_row["in_wui_zone"],
        "fire_station_distance_mi": version_row["fire_station_distance_mi"],
        "fire_station_name": version_row["fire_station_name"],
        "historical_fires": json.loads(version_row["historical_fires_json"] or "[]"),
        "site_slope_building_deg": version_row["site_slope_building_deg"],
        "site_slope_parcel_deg": version_row["site_slope_parcel_deg"],
        "locations_of_concern": with_default_recommendations(
            json.loads(version_row["locations_of_concern_json"] or "[]")),
        # The county's owner of the parcel (vacant land); an override replaces it.
        "property_owner": report_fields.version_property_owner(version_row),
        # The GENERAL NOTES points (#240); versions from before them and computed data have none.
        "general_notes": report_fields.version_general_notes(version_row),
    }


def build_context(attrs, report, profile="default", lat=None, pdf_link=None, prepared_for=None,
                  ai_summary=None):
    """Template context for a standalone report page.

    attrs: the property's source attributes ({} or None renders the "no record" page).
    report: a version_report_view dict, or None.
    pdf_link: href of a PDF shipped next to index.html; None leaves out the Download PDF
    button.
    prepared_for: the project's Prepared for (vacant land cover), or None.
    ai_summary: {strengths, improvements, conclusion} of the AI summary (home template), or
    None to leave its paragraphs out.
    """
    settings = PROFILES[profile]
    header = None
    identification_rows = []
    assessment_groups = []
    score_breakdown = []
    risk_rate = None
    total_score = None
    assessor_notes = None
    if attrs:
        attrs = dict(attrs)
        assessor_notes = note_lines(attrs.get("recommendations"))
        total_score = report_builder._total_score(attrs)
        attrs["score_tot"] = total_score
        header = report_builder._build_header_view(attrs)
        identification_rows = report_builder._build_identification_rows(
            attrs, **settings["identification"])
        assessment_groups = report_builder._build_assessment_groups(
            attrs, **settings["assessment"],
            section_recommendations=report_fields.section_texts(report))
        score_breakdown = report_builder._build_score_breakdown(
            attrs, total_score, **settings["breakdown"])
        risk_rate = attrs.get("risk_rate")

    wui_row = report_builder._wui_zone_row(report)
    if identification_rows and wui_row:
        identification_rows.append(wui_row)
    fire_station_row = report_builder._fire_station_row(report)
    if identification_rows and fire_station_row:
        identification_rows.append(fire_station_row)
    if identification_rows:
        identification_rows.extend(report_builder._slope_rows(report))

    return {
        "pdf_link": pdf_link,
        "report_assets": {name: f"images/{name}" for name in report_builder.REPORT_ASSET_FILENAMES},
        "header": header,
        "identification_rows": identification_rows,
        "assessment_groups": assessment_groups,
        "score_breakdown": score_breakdown,
        "report": report,
        "risk_rate": risk_rate,
        "total_score": total_score,
        "historical_fire_rows": report_builder._historical_fire_rows(report),
        "location_of_concern_rows": report_builder._location_of_concern_rows(report),
        "assessor_notes": assessor_notes,
        "lot": _lot_view(report),
        "prepared_for": prepared_for,
        "ai_summary": ai_summary,
        # The template shows the scale bar only on the map, so it needs both.
        "map_scale": (
            mapping.scale_bar(lat, report["map_zoom"])
            if lat is not None and report and report["map_image_url"]
            else None
        ),
    }


def render_html(context, template="home"):
    return _env.get_template(TEMPLATE_FILES[template]).render(**context)


# Location keys of the AI-editable item texts (ai_fields "item:<id>:<key>", #170).
AI_ITEM_KEYS = {"finding": "findings", "recommendation": "recommendations"}
# The AI summary texts (ai_fields "summary:<key>", #171).
SUMMARY_KEYS = ("strengths", "improvements", "conclusion")


CONCLUSION_OPENING = ("The residence evaluated in this assessment exhibits {band} wildfire "
                      "ignition vulnerability based on observed site conditions, vegetation "
                      "proximity, and structural features.")


def conclusion_opening(band):
    """The standard first sentence of the Conclusion for a rating band."""
    return CONCLUSION_OPENING.format(band=band.lower())


def note_lines(text):
    """The assessor's notes as a list of lines, blank lines and leading bullets dropped, so the
    report shows one note per line instead of one run-together paragraph."""
    return report_builder.text_lines(text)


def summary_texts(ai_fields, result_band, risk_rate):
    """{key: text} of the report's AI summary, or None when it has none or the rendered
    version's risk_rate is not the rating band it was written for (an "Extreme" or "Medium"
    report never shows a summary written for High or Moderate). The template writes the
    Conclusion's opening sentence itself, so the AI's is dropped."""
    band = str(risk_rate or "").strip().lower()
    if not result_band or band != result_band.lower() \
            or not all(f"summary:{k}" in ai_fields for k in SUMMARY_KEYS):
        return None
    texts = {key: ai_fields[f"summary:{key}"]["text"] for key in SUMMARY_KEYS}
    opening = conclusion_opening(band)
    if texts["conclusion"].startswith(opening):
        texts["conclusion"] = texts["conclusion"][len(opening):].lstrip()
    return texts


def apply_ai_fields(ai_fields, attrs, report, profile="default"):
    """attrs and report with the accepted AI text of location findings, recommendations,
    report notes and section Recommendations boxes (ai_fields rows by name, see
    db.list_ai_fields). A box's AI text goes in report as its section text (report_fields).

    A field shows its text only while the assessor's text it was made from (as sent by
    ai_inputs) is unchanged; otherwise, and without an accepted field, the assessor's text
    shows.
    """
    def text(name, current, sent):
        row = ai_fields.get(name)
        return row["text"] if row is not None and row["original_text"] == sent else current

    if not ai_fields:
        return attrs, report
    attrs = dict(attrs or {})
    for field in ai_inputs.NOTE_FIELDS:
        if isinstance(attrs.get(field), str):
            attrs[field] = text(f"note:{field}", attrs[field], attrs[field].strip())
    if report is not None:
        locations = []
        for location in report.get("locations_of_concern") or []:
            location = dict(location)
            for ai_key, key in AI_ITEM_KEYS.items():
                name = f"item:{location_id(location)}:{ai_key}"
                if name in ai_fields:
                    location[key] = text(name, location.get(key), location.get(key) or "")
            locations.append(location)
        report = {**report, "locations_of_concern": locations}
        for section, recommendations in ai_inputs.section_boxes(attrs, report, profile).items():
            row = ai_fields.get(f"section:{section}:recommendations")
            if row is not None and row["original_text"] == "\n".join(recommendations):
                report[f"section:{section}:recommendations"] = row["text"]
    return attrs, report


def version_values(db_path, report_id, row):
    """(summary, attrs, report, lat) of a version row: its source snapshot (else the synced
    feature) with its override snapshot applied."""
    summary = db.get_report_summary(db_path, report_id)
    features = db.list_features(db_path, objectid=summary["objectid"])
    if row["source_attributes_json"]:
        attrs = json.loads(row["source_attributes_json"])
    else:
        attrs = json.loads(features[0]["attributes"]) if features else {}
    lat = features[0]["lat"] if features else None
    attrs, report = report_fields.apply(
        json.loads(row["overrides_json"] or "{}"), attrs, version_report_view(row)
    )
    return summary, attrs, report, lat


def version_bundle(db_path, storage_root, report_id, version):
    """The standalone bundle for one report version, with the accepted AI text and summary. Raises
    NotFound or NoFiles."""
    row = db.get_version(db_path, report_id, version)
    if row is None:
        raise NotFound(f"Report {report_id} has no version {version}.")
    if not row["storage_path"]:
        raise NoFiles(
            f"Version {version} of report {report_id} has no stored files (it was generated by "
            "the retired single-property page); regenerate the report to export it."
        )
    summary, attrs, report, lat = version_values(db_path, report_id, row)
    ai_fields = db.list_ai_fields(db_path, report_id)
    profile = db.get_effective_profile(db_path, report_id)
    attrs, report = apply_ai_fields(ai_fields, attrs, report, profile)
    conclusion = ai_fields.get("summary:conclusion")
    result_band = (db.get_ai_result(db_path, conclusion["result_id"])["output"]["rating_band"]
                   if conclusion else None)
    ai_summary = summary_texts(ai_fields, result_band, (attrs or {}).get("risk_rate"))
    context = build_context(attrs, report, profile, lat,
                            prepared_for=summary["prepared_for"], ai_summary=ai_summary)
    return Bundle(html=render_html(context, summary["template"]),
                  files=version_files(storage_root, row))


def version_files(storage_root, version_row):
    """The (arcname, path) files a version's bundle ships: its images/, then the report assets."""
    images_dir = os.path.join(os.path.abspath(storage_root), version_row["storage_path"], "images")
    files = []
    if os.path.isdir(images_dir):
        files = [
            (f"images/{name}", os.path.join(images_dir, name))
            for name in sorted(os.listdir(images_dir))
            if os.path.isfile(os.path.join(images_dir, name))
        ]
    files += [
        (f"images/{name}", os.path.join(REPORT_ASSETS_DIR, name))
        for name in report_builder.REPORT_ASSET_FILENAMES
    ]
    return files


def write_dir(bundle, dest):
    """Write the bundle as dest/index.html plus dest/images/; returns the index.html path."""
    os.makedirs(os.path.join(dest, "images"), exist_ok=True)
    for arcname, src in bundle.files:
        shutil.copyfile(src, os.path.join(dest, arcname))
    html_path = os.path.join(dest, "index.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(bundle.html)
    return html_path


def write_zip(bundle, zf, prefix):
    """Add the bundle to an open ZipFile under prefix/ (index.html, images/...)."""
    zf.writestr(f"{prefix}/index.html", bundle.html)
    for arcname, src in bundle.files:
        zf.write(src, f"{prefix}/{arcname}")
