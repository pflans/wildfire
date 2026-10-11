import io
import json
import os
import shutil
import tempfile
from datetime import datetime, timezone

from flask import Flask, flash, redirect, render_template, send_file, url_for

import api
import auth
import arcgis_client
import arcgis_public
import config
import db
import elevation
import geometry
import locations_of_concern
import mapping
import pdf_export
import report_builder
import spa
import storage
import streetview
from report_builder import (
    METERS_PER_MILE,
    HISTORICAL_FIRE_SEARCH_RADIUS_MI,
    REPORT_ASSET_FILENAMES,
    SCORING_RUBRIC,
    _item_condition_label, _field_label, _format_value, _score_color, _score_label,
    _total_score, _field_row,
    _build_header_view, _build_identification_rows, _build_score_breakdown, _build_assessment_groups,
    _wui_zone_row, _fire_station_row, _historical_fire_rows, _slope_rows,
    _location_of_concern_rows,
)

MAX_RECORDS_PER_SYNC = 1
SYNC_WHERE_CLAUSE = "UTAddPtID='PARK CITY | 205 LOWER EVERGREEN DR'"
DISPLAY_OBJECTID = 54023

GENERATED_DIR = "static/generated"
MAP_IMAGE_FILENAME = "map.png"
STREETVIEW_IMAGE_FILENAME = "streetview.jpg"

EXPORT_DIR = "export"
EXPORT_PDF_FILENAME = "report.pdf"


def _generated_file_path(filename):
    return os.path.join(GENERATED_DIR, filename)


def _static_relative_path(filename):
    return f"generated/{filename}"


def _export_image_path(export_dir, filename):
    return os.path.join(export_dir, "images", filename)


def _report_asset_urls(is_export):
    if is_export:
        return {name: f"images/{name}" for name in REPORT_ASSET_FILENAMES}
    return {
        name: url_for("static", filename=f"report_assets/{name}")
        for name in REPORT_ASSET_FILENAMES
    }


def _copy_report_images(report, export_dir):
    export_report = dict(report)
    os.makedirs(os.path.join(export_dir, "images"), exist_ok=True)
    for url_key, filename in (
        ("map_image_url", MAP_IMAGE_FILENAME),
        ("streetview_image_url", STREETVIEW_IMAGE_FILENAME),
    ):
        dest = _export_image_path(export_dir, filename)
        if report[url_key]:
            shutil.copyfile(_generated_file_path(filename), dest)
            export_report[url_key] = f"images/{filename}"
        else:
            export_report[url_key] = None
            if os.path.exists(dest):
                os.remove(dest)
    locations_of_concern.remove_old_photos(os.path.join(export_dir, "images"))
    for location in report.get("locations_of_concern") or []:
        for filename in location["photos"]:
            shutil.copyfile(_generated_file_path(filename), _export_image_path(export_dir, filename))
    return export_report


def _build_report_view(report_row):
    if report_row is None:
        return None

    cache_bust = report_row["generated_at"]
    map_image_url = None
    if report_row["map_image_path"]:
        map_image_url = url_for("static", filename=report_row["map_image_path"]) + f"?t={cache_bust}"

    streetview_image_url = None
    if report_row["streetview_status"] == "OK" and report_row["streetview_image_path"]:
        streetview_image_url = (
            url_for("static", filename=report_row["streetview_image_path"]) + f"?t={cache_bust}"
        )

    return {
        "parcel_acres": report_row["parcel_acres"],
        "building_sqft": report_row["building_sqft"],
        "map_image_url": map_image_url,
        "streetview_image_url": streetview_image_url,
        "streetview_status": report_row["streetview_status"],
        "generated_at": report_row["generated_at"],
        "in_wui_zone": report_row["in_wui_zone"],
        "fire_station_distance_mi": report_row["fire_station_distance_mi"],
        "fire_station_name": report_row["fire_station_name"],
        "historical_fires": (
            json.loads(report_row["historical_fires_json"])
            if report_row["historical_fires_json"] else []
        ),
        "site_slope_building_deg": report_row["site_slope_building_deg"],
        "site_slope_parcel_deg": report_row["site_slope_parcel_deg"],
        "locations_of_concern": (
            json.loads(report_row["locations_of_concern_json"])
            if report_row["locations_of_concern_json"] else []
        ),
    }


def _build_page_context():
    rows = db.list_features(config.DATABASE, objectid=DISPLAY_OBJECTID)
    header = None
    identification_rows = []
    assessment_groups = []
    score_breakdown = []
    risk_rate = None
    total_score = None
    assessor_notes = None
    if rows:
        attrs = json.loads(rows[0]["attributes"])
        assessor_notes = attrs.get("recommendations")
        total_score = _total_score(attrs)
        attrs["score_tot"] = total_score
        header = _build_header_view(attrs)
        identification_rows = _build_identification_rows(attrs)
        assessment_groups = _build_assessment_groups(attrs)
        score_breakdown = _build_score_breakdown(attrs, total_score)
        risk_rate = attrs.get("risk_rate")

    report = _build_report_view(db.get_report(config.DATABASE, DISPLAY_OBJECTID))
    wui_row = _wui_zone_row(report)
    if identification_rows and wui_row:
        identification_rows.append(wui_row)
    fire_station_row = _fire_station_row(report)
    if identification_rows and fire_station_row:
        identification_rows.append(fire_station_row)
    if identification_rows:
        identification_rows.extend(_slope_rows(report))
    historical_fire_rows = _historical_fire_rows(report)
    location_of_concern_rows = []
    if report is not None:
        location_of_concern_rows = _location_of_concern_rows(
            report,
            photo_url=lambda filename: (
                url_for("static", filename=_static_relative_path(filename)) + f"?t={report['generated_at']}"
            ),
        )

    return {
        "header": header,
        "identification_rows": identification_rows,
        "assessment_groups": assessment_groups,
        "score_breakdown": score_breakdown,
        "report": report,
        "risk_rate": risk_rate,
        "total_score": total_score,
        "historical_fire_rows": historical_fire_rows,
        "location_of_concern_rows": location_of_concern_rows,
        "assessor_notes": assessor_notes if rows else None,
        "map_scale": mapping.scale_bar(rows[0]["lat"]) if rows else None,
    }


def info():
    body = (
        f"deployed commit: {os.environ.get('GIT_SHA', 'unknown')}\n"
        f"deployed at: {os.environ.get('DEPLOY_TIME', 'unknown')}\n"
    )
    return body, 200, {"Content-Type": "text/plain"}


def index():
    return render_template(
        "index.html",
        is_export=False,
        report_assets=_report_asset_urls(is_export=False),
        **_build_page_context(),
    )


def sync():
    try:
        token = arcgis_client.get_access_token(
            config.ARCGIS_CLIENT_ID, config.ARCGIS_CLIENT_SECRET
        )
        result = arcgis_client.fetch_all_features(
            token,
            config.ARCGIS_FEATURE_LAYER_URL,
            max_records=MAX_RECORDS_PER_SYNC,
            where=SYNC_WHERE_CLAUSE,
        )
        synced_at = datetime.now(timezone.utc).isoformat()
        n = db.upsert_features(
            config.DATABASE, result["objectIdFieldName"], result["features"], synced_at
        )
        flash(f"Synced {n} records")
    except Exception as exc:
        flash(f"Sync failed: {exc}")
    return redirect(url_for("index"))


def generate_report():
    os.makedirs(GENERATED_DIR, exist_ok=True)

    rows = db.list_features(config.DATABASE, objectid=DISPLAY_OBJECTID)
    if not rows:
        flash("Sync a record first.")
        return redirect(url_for("index"))

    lat, lon = rows[0]["lat"], rows[0]["lon"]
    notes = []

    parcel = geometry.find_containing_feature(lat, lon, config.PARCELS_GEOJSON_PATH)
    if parcel is None:
        parcel = geometry.find_nearest_feature(lat, lon, config.PARCELS_GEOJSON_PATH)
    if parcel is None:
        flash("Could not find a parcel for this property.")
        return redirect(url_for("index"))

    building = None
    try:
        footprints = arcgis_public.fetch_geojson_features_in_bbox(
            config.BUILDING_FOOTPRINTS_LAYER_URL, geometry.bbox_with_padding(parcel["geometry"], pad_m=0)
        )
        building = geometry.find_largest_feature_within(parcel["geometry"], features=footprints)
    except Exception as exc:
        notes.append(f"building footprint service lookup failed: {exc}")
    if building is None:
        building = geometry.find_largest_feature_within(
            parcel["geometry"], config.BUILDING_FOOTPRINTS_PATH
        )
        if building is not None:
            notes.append("building footprint from local extract")
    if building is None:
        notes.append("no building footprint found")

    computed = report_builder.compute_report(
        lat, lon, parcel["geometry"], building["geometry"] if building else None, GENERATED_DIR,
        geometry=geometry, mapping=mapping, elevation=elevation,
        streetview=streetview, arcgis_public=arcgis_public,
        locations_of_concern=locations_of_concern,
    )
    notes.extend(n for n in computed["notes"] if n != "no building footprint found")

    parcel_acres = computed["parcel_acres"]
    building_sqft = computed["building_sqft"]
    in_wui_zone = computed["in_wui_zone"]
    fire_station_distance_mi = computed["fire_station_distance_mi"]
    fire_station_name = computed["fire_station_name"]
    historical_fires_json = json.dumps(computed["historical_fires"]) if computed["historical_fires"] else None
    site_slope_building_deg = computed["site_slope_building_deg"]
    site_slope_parcel_deg = computed["site_slope_parcel_deg"]
    locations_of_concern_json = (
        json.dumps(computed["locations_of_concern"]) if computed["locations_of_concern"] else None
    )
    map_image_path = _static_relative_path(MAP_IMAGE_FILENAME) if computed["map_image_path"] else None
    streetview_image_path = _static_relative_path(STREETVIEW_IMAGE_FILENAME) if computed["streetview_image_path"] else None
    streetview_status = computed["streetview_status"]

    generated_at = datetime.now(timezone.utc).isoformat()
    db.save_report(
        config.DATABASE,
        DISPLAY_OBJECTID,
        actor=auth.current_actor(),
        parcel_acres=parcel_acres,
        building_sqft=building_sqft,
        map_image_path=map_image_path,
        streetview_image_path=streetview_image_path,
        streetview_status=streetview_status,
        generated_at=generated_at,
        in_wui_zone=in_wui_zone,
        fire_station_distance_mi=fire_station_distance_mi,
        fire_station_name=fire_station_name,
        historical_fires_json=historical_fires_json,
        site_slope_building_deg=site_slope_building_deg,
        site_slope_parcel_deg=site_slope_parcel_deg,
        locations_of_concern_json=locations_of_concern_json,
    )

    summary = "Report generated"
    if notes:
        summary += " (" + "; ".join(notes) + ")"
    flash(summary)
    return redirect(url_for("index"))


def _write_export(context, export_dir):
    """Write a standalone index.html plus its images/ into export_dir; return the HTML path."""
    export_report_view = _copy_report_images(context["report"], export_dir)
    report_builder.copy_report_assets(os.path.join(export_dir, "images"))
    html = render_template(
        "index.html",
        is_export=True,
        report_assets=_report_asset_urls(is_export=True),
        **{
            **context,
            "report": export_report_view,
            "location_of_concern_rows": _location_of_concern_rows(export_report_view),
        },
    )
    html_path = os.path.join(export_dir, "index.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)
    return html_path


def export_report():
    os.makedirs(EXPORT_DIR, exist_ok=True)

    context = _build_page_context()
    if context["report"] is None:
        flash("Generate a report first.")
        return redirect(url_for("index"))

    html_path = _write_export(context, EXPORT_DIR)
    pdf_path = os.path.join(EXPORT_DIR, EXPORT_PDF_FILENAME)
    try:
        pdf_export.html_file_to_pdf(html_path, pdf_path)
    except Exception as exc:
        if os.path.exists(pdf_path):
            os.remove(pdf_path)
        flash(f"Exported report to {EXPORT_DIR}/ (PDF failed: {exc})")
        return redirect(url_for("index"))

    flash(f"Exported report and PDF to {EXPORT_DIR}/")
    return redirect(url_for("index"))


def report_pdf():
    context = _build_page_context()
    if context["report"] is None:
        flash("Generate a report first.")
        return redirect(url_for("index"))

    with tempfile.TemporaryDirectory() as export_dir:
        html_path = _write_export(context, export_dir)
        pdf_path = os.path.join(export_dir, EXPORT_PDF_FILENAME)
        try:
            pdf_export.html_file_to_pdf(html_path, pdf_path)
        except Exception as exc:
            flash(f"PDF failed: {exc}")
            return redirect(url_for("index"))
        with open(pdf_path, "rb") as f:
            pdf_bytes = f.read()

    return send_file(
        io.BytesIO(pdf_bytes),
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"wildfire-report-{DISPLAY_OBJECTID}.pdf",
    )


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_mapping(
        SECRET_KEY=config.FLASK_SECRET_KEY,
        DATABASE=config.DATABASE,
        STORAGE_DIR=config.STORAGE_DIR,
        **auth.default_config(),
    )
    if test_config:
        app.config.update(test_config)

    db.init_db(app.config["DATABASE"])
    auth.init_app(app)
    auth.bootstrap_admin(app)
    os.makedirs(GENERATED_DIR, exist_ok=True)
    os.makedirs(EXPORT_DIR, exist_ok=True)

    # Legacy single-property page. Endpoint names match the view names, so url_for('sync') etc. still work.
    app.add_url_rule("/", view_func=index)
    app.add_url_rule("/sync", view_func=sync, methods=["POST"])
    app.add_url_rule("/generate-report", view_func=generate_report, methods=["POST"])
    app.add_url_rule("/export-report", view_func=export_report, methods=["POST"])
    app.add_url_rule("/report.pdf", view_func=report_pdf)
    app.add_url_rule("/info", view_func=info)

    # Report files (maps, photos) under STORAGE_DIR. Viewer role or above (auth.policy_for).
    app.add_url_rule("/files/<path:path>", endpoint="files", view_func=storage.serve_file,
                     merge_slashes=False)

    api.init_app(app)
    # The report management app's frontend build, at /reports, /batches, /jobs, /login.
    spa.register(app)
    return app


# Module-level instance for `python app.py`, `from app import app` in scripts/, and tests.
app = create_app()


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5050)
