import json
import os
import re
import shutil
import tempfile
import zipfile
from datetime import datetime, timezone

from flask import Flask, flash, jsonify, redirect, render_template, request, send_file, url_for

import arcgis_client
import arcgis_public
import config
import db
import elevation
import geometry
import mapping
import pdf_export
import report_builder
import streetview
from report_builder import (
    METERS_PER_MILE, ELEVATION_IMAGE_WIDTH_MILES,
    HISTORICAL_FIRE_SEARCH_RADIUS_MI,
    REPORT_ASSET_FILENAMES,
    SCORING_RUBRIC,
    WIND_EXPOSURE_TEXT,
    _item_condition_label, _field_label, _format_value, _score_color, _score_label,
    _total_score, _field_row,
    _build_header_view, _build_identification_rows, _build_score_breakdown, _build_assessment_groups,
    _wui_zone_row, _fire_station_row, _wind_exposure_row, _historical_fire_rows, _slope_rows,
)

app = Flask(__name__)
app.secret_key = config.FLASK_SECRET_KEY
db.init_db(config.DATABASE)

MAX_RECORDS_PER_SYNC = 1
SYNC_WHERE_CLAUSE = "UTAddPtID='PARK CITY | 205 LOWER EVERGREEN DR'"
DISPLAY_OBJECTID = 54023

GENERATED_DIR = "static/generated"
MAP_IMAGE_FILENAME = "map.png"
ELEVATION_IMAGE_FILENAME = "elevation.png"
ZONES_MAP_IMAGE_FILENAME = "zones_map.png"
STREETVIEW_IMAGE_FILENAME = "streetview.jpg"

os.makedirs(GENERATED_DIR, exist_ok=True)

EXPORT_DIR = "export"
os.makedirs(EXPORT_DIR, exist_ok=True)

# (view url key, report row path key, filename inside an export bundle's images/ dir)
REPORT_IMAGE_FIELDS = (
    ("map_image_url", "map_image_path", MAP_IMAGE_FILENAME),
    ("elevation_image_url", "elevation_image_path", ELEVATION_IMAGE_FILENAME),
    ("zones_map_image_url", "zones_map_image_path", ZONES_MAP_IMAGE_FILENAME),
    ("streetview_image_url", "streetview_image_path", STREETVIEW_IMAGE_FILENAME),
)

EXPORT_FORMATS = ("html", "pdf")
BATCH_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _generated_file_path(filename):
    return os.path.join(GENERATED_DIR, filename)


def _static_relative_path(filename):
    return f"generated/{filename}"


def _generated_source_path(static_path):
    """Map a stored static-relative path ("generated/...") to its file under GENERATED_DIR."""
    return os.path.join(GENERATED_DIR, os.path.relpath(static_path, "generated"))


def _report_asset_urls(is_export):
    if is_export:
        return {name: f"images/{name}" for name in REPORT_ASSET_FILENAMES}
    return {
        name: url_for("static", filename=f"report_assets/{name}")
        for name in REPORT_ASSET_FILENAMES
    }


def _copy_report_images(report, report_row, images_dir):
    export_report = dict(report)
    os.makedirs(images_dir, exist_ok=True)
    for url_key, path_key, filename in REPORT_IMAGE_FIELDS:
        dest = os.path.join(images_dir, filename)
        if report[url_key]:
            shutil.copyfile(_generated_source_path(report_row[path_key]), dest)
            export_report[url_key] = f"images/{filename}"
        else:
            export_report[url_key] = None
            if os.path.exists(dest):
                os.remove(dest)
    return export_report


def _build_report_view(report_row):
    if report_row is None:
        return None

    cache_bust = report_row["generated_at"]
    map_image_url = None
    if report_row["map_image_path"]:
        map_image_url = url_for("static", filename=report_row["map_image_path"]) + f"?t={cache_bust}"

    elevation_image_url = None
    if report_row["elevation_image_path"]:
        elevation_image_url = (
            url_for("static", filename=report_row["elevation_image_path"]) + f"?t={cache_bust}"
        )

    zones_map_image_url = None
    if report_row["zones_map_image_path"]:
        zones_map_image_url = (
            url_for("static", filename=report_row["zones_map_image_path"]) + f"?t={cache_bust}"
        )

    streetview_image_url = None
    if report_row["streetview_status"] == "OK" and report_row["streetview_image_path"]:
        streetview_image_url = (
            url_for("static", filename=report_row["streetview_image_path"]) + f"?t={cache_bust}"
        )

    return {
        "parcel_acres": report_row["parcel_acres"],
        "building_sqft": report_row["building_sqft"],
        "map_image_url": map_image_url,
        "elevation_image_url": elevation_image_url,
        "zones_map_image_url": zones_map_image_url,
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
    }


def _load_latest_source(objectid):
    """The synced record and latest generated report for a property. Either may be None."""
    rows = db.list_features(config.DATABASE, objectid=objectid)
    return {
        "attrs": json.loads(rows[0]["attributes"]) if rows else None,
        "lat": rows[0]["lat"] if rows else None,
        "lon": rows[0]["lon"] if rows else None,
        "report_row": db.get_report(config.DATABASE, objectid),
    }


def _load_version_source(objectid, version):
    """The record and report as they were when a given report version was generated."""
    row = db.get_report_version(config.DATABASE, objectid, version)
    if row is None:
        return None
    return {
        "attrs": json.loads(row["attributes"]),
        "lat": row["lat"],
        "lon": row["lon"],
        "report_row": json.loads(row["report_json"]),
    }


def _build_page_context(source):
    attrs = source["attrs"]
    header = None
    identification_rows = []
    assessment_groups = []
    score_breakdown = []
    risk_rate = None
    total_score = None
    assessor_notes = None
    if attrs is not None:
        assessor_notes = attrs.get("recommendations")
        total_score = _total_score(attrs)
        attrs["score_tot"] = total_score
        header = _build_header_view(attrs)
        identification_rows = _build_identification_rows(attrs, source["lat"], source["lon"])
        assessment_groups = _build_assessment_groups(attrs)
        score_breakdown = _build_score_breakdown(attrs, total_score)
        risk_rate = attrs.get("risk_rate")

    report = _build_report_view(source["report_row"])
    wui_row = _wui_zone_row(report)
    if identification_rows and wui_row:
        identification_rows.append(wui_row)
    fire_station_row = _fire_station_row(report)
    if identification_rows and fire_station_row:
        identification_rows.append(fire_station_row)
    if identification_rows:
        identification_rows.extend(_slope_rows(report))
        identification_rows.append(_wind_exposure_row())
    historical_fire_rows = _historical_fire_rows(report)

    return {
        "header": header,
        "identification_rows": identification_rows,
        "assessment_groups": assessment_groups,
        "score_breakdown": score_breakdown,
        "report": report,
        "risk_rate": risk_rate,
        "total_score": total_score,
        "historical_fire_rows": historical_fire_rows,
        "assessor_notes": assessor_notes,
    }


def _write_report_bundle(source, dest_dir):
    """Write a standalone report (index.html plus images/) into dest_dir and return the
    path to index.html. This is the same output as /export-report."""
    context = _build_page_context(source)
    images_dir = os.path.join(dest_dir, "images")
    export_report_view = _copy_report_images(context["report"], source["report_row"], images_dir)
    report_builder.copy_report_assets(images_dir)
    html = render_template(
        "index.html",
        is_export=True,
        report_assets=_report_asset_urls(is_export=True),
        **{**context, "report": export_report_view},
    )
    index_path = os.path.join(dest_dir, "index.html")
    with open(index_path, "w", encoding="utf-8") as f:
        f.write(html)
    return index_path


def _snapshot_report_version(objectid, feature_row, report_fields):
    """Keep a copy of this generation's images and data so it can be exported later,
    after newer generations have overwritten static/generated/."""
    version = db.next_report_version(config.DATABASE, objectid)
    version_dir = f"versions/{objectid}/{version}"
    os.makedirs(_generated_file_path(version_dir), exist_ok=True)
    snapshot = dict(report_fields)
    for _, path_key, _ in REPORT_IMAGE_FIELDS:
        if snapshot[path_key]:
            filename = os.path.basename(snapshot[path_key])
            shutil.copyfile(
                _generated_source_path(snapshot[path_key]),
                _generated_file_path(f"{version_dir}/{filename}"),
            )
            snapshot[path_key] = _static_relative_path(f"{version_dir}/{filename}")
    db.save_report_version(
        config.DATABASE, objectid, version, snapshot["generated_at"],
        feature_row["attributes"], feature_row["lat"], feature_row["lon"], snapshot,
    )
    return version


@app.route("/")
def index():
    return render_template(
        "index.html",
        is_export=False,
        report_assets=_report_asset_urls(is_export=False),
        objectid=DISPLAY_OBJECTID,
        **_build_page_context(_load_latest_source(DISPLAY_OBJECTID)),
    )


@app.route("/sync", methods=["POST"])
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


@app.route("/generate-report", methods=["POST"])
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

    building = geometry.find_largest_feature_within(
        parcel["geometry"], config.BUILDING_FOOTPRINTS_PATH
    )
    if building is None:
        notes.append("no building footprint found")

    computed = report_builder.compute_report(
        lat, lon, parcel["geometry"], building["geometry"] if building else None, GENERATED_DIR,
        geometry=geometry, mapping=mapping, elevation=elevation,
        streetview=streetview, arcgis_public=arcgis_public,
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
    map_image_path = _static_relative_path(MAP_IMAGE_FILENAME) if computed["map_image_path"] else None
    elevation_image_path = _static_relative_path(ELEVATION_IMAGE_FILENAME) if computed["elevation_image_path"] else None
    zones_map_image_path = _static_relative_path(ZONES_MAP_IMAGE_FILENAME) if computed["zones_map_image_path"] else None
    streetview_image_path = _static_relative_path(STREETVIEW_IMAGE_FILENAME) if computed["streetview_image_path"] else None
    streetview_status = computed["streetview_status"]

    generated_at = datetime.now(timezone.utc).isoformat()
    report_fields = dict(
        parcel_acres=parcel_acres,
        building_sqft=building_sqft,
        map_image_path=map_image_path,
        elevation_image_path=elevation_image_path,
        zones_map_image_path=zones_map_image_path,
        streetview_image_path=streetview_image_path,
        streetview_status=streetview_status,
        generated_at=generated_at,
        in_wui_zone=in_wui_zone,
        fire_station_distance_mi=fire_station_distance_mi,
        fire_station_name=fire_station_name,
        historical_fires_json=historical_fires_json,
        site_slope_building_deg=site_slope_building_deg,
        site_slope_parcel_deg=site_slope_parcel_deg,
    )
    db.save_report(config.DATABASE, DISPLAY_OBJECTID, **report_fields)
    _snapshot_report_version(DISPLAY_OBJECTID, rows[0], report_fields)

    summary = "Report generated"
    if notes:
        summary += " (" + "; ".join(notes) + ")"
    flash(summary)
    return redirect(url_for("index"))


@app.route("/export-report", methods=["POST"])
def export_report():
    os.makedirs(EXPORT_DIR, exist_ok=True)

    source = _load_latest_source(DISPLAY_OBJECTID)
    if source["report_row"] is None:
        flash("Generate a report first.")
        return redirect(url_for("index"))

    _write_report_bundle(source, EXPORT_DIR)

    flash(f"Exported report to {EXPORT_DIR}/")
    return redirect(url_for("index"))


def _api_error(message, status):
    return jsonify({"error": message}), status


def _export_format():
    fmt = request.args.get("format", "html")
    return fmt if fmt in EXPORT_FORMATS else None


def _send_zip(entries, download_name):
    """Zip (file path, archive name) pairs into a temp file and send it as a download."""
    tmp = tempfile.TemporaryFile()
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, arcname in entries:
            zf.write(path, arcname)
    tmp.seek(0)
    return send_file(tmp, mimetype="application/zip", as_attachment=True, download_name=download_name)


def _tree_entries(root, arc_root):
    for dirpath, _, filenames in os.walk(root):
        for filename in sorted(filenames):
            path = os.path.join(dirpath, filename)
            yield path, os.path.join(arc_root, os.path.relpath(path, root))


def _send_pdf(html_path, download_name):
    try:
        pdf_bytes = pdf_export.render_pdf(html_path)
    except pdf_export.PdfRenderError as exc:
        return _api_error(f"PDF export unavailable: {exc}", 503)
    tmp = tempfile.TemporaryFile()
    tmp.write(pdf_bytes)
    tmp.seek(0)
    return send_file(tmp, mimetype="application/pdf", as_attachment=True, download_name=download_name)


@app.route("/api/reports/<int:objectid>/export")
def api_export_report(objectid):
    fmt = _export_format()
    if fmt is None:
        return _api_error(f"format must be one of: {', '.join(EXPORT_FORMATS)}", 400)

    version = request.args.get("version")
    if version is None:
        source = _load_latest_source(objectid)
        if source["report_row"] is None:
            return _api_error(f"No report generated for property {objectid}", 404)
        basename = f"report-{objectid}"
    else:
        if not version.isdigit():
            return _api_error("version must be a positive integer", 400)
        source = _load_version_source(objectid, int(version))
        if source is None:
            return _api_error(f"No version {version} of the report for property {objectid}", 404)
        basename = f"report-{objectid}-v{int(version)}"

    with tempfile.TemporaryDirectory() as bundle_dir:
        index_path = _write_report_bundle(source, bundle_dir)
        if fmt == "pdf":
            return _send_pdf(index_path, f"{basename}.pdf")
        return _send_zip(_tree_entries(bundle_dir, basename), f"{basename}.zip")


@app.route("/api/reports/<int:objectid>/versions")
def api_report_versions(objectid):
    versions = [
        {
            "version": row["version"],
            "generated_at": row["generated_at"],
            "html_url": url_for("api_export_report", objectid=objectid, version=row["version"], format="html"),
            "pdf_url": url_for("api_export_report", objectid=objectid, version=row["version"], format="pdf"),
        }
        for row in db.list_report_versions(config.DATABASE, objectid)
    ]
    return jsonify({"objectid": objectid, "versions": versions})


def _batch_report_dirs(name):
    """Per-building report folders (those holding an index.html) in export/<name>/."""
    batch_dir = os.path.join(EXPORT_DIR, name)
    if name == "images" or not os.path.isdir(batch_dir):
        return []
    return sorted(
        entry for entry in os.listdir(batch_dir)
        if os.path.isfile(os.path.join(batch_dir, entry, "index.html"))
    )


def _batch_summary_path(name):
    path = os.path.join(EXPORT_DIR, f"{name}_summary.html")
    return path if os.path.isfile(path) else None


@app.route("/api/batches")
def api_batches():
    names = set()
    if os.path.isdir(EXPORT_DIR):
        for entry in os.listdir(EXPORT_DIR):
            if entry.endswith("_summary.html"):
                entry = entry[: -len("_summary.html")]
            if BATCH_NAME_RE.match(entry) and (_batch_report_dirs(entry) or _batch_summary_path(entry)):
                names.add(entry)
    batches = []
    for name in sorted(names):
        has_summary = _batch_summary_path(name) is not None
        batches.append({
            "name": name,
            "report_count": len(_batch_report_dirs(name)),
            "has_summary": has_summary,
            "export_url": url_for("api_export_batch", name=name),
            "summary_url": url_for("api_batch_summary", name=name) if has_summary else None,
        })
    return jsonify({"batches": batches})


@app.route("/api/batches/<name>/export")
def api_export_batch(name):
    if not BATCH_NAME_RE.match(name):
        return _api_error("Invalid batch name", 400)
    report_dirs = _batch_report_dirs(name)
    if not report_dirs:
        return _api_error(f"No reports found for batch {name}", 404)

    entries = []
    for report_dir in report_dirs:
        entries.extend(_tree_entries(os.path.join(EXPORT_DIR, name, report_dir), os.path.join(name, report_dir)))
    summary_path = _batch_summary_path(name)
    if summary_path:
        entries.append((summary_path, os.path.join(name, os.path.basename(summary_path))))
    return _send_zip(entries, f"{name}.zip")


@app.route("/api/batches/<name>/summary")
def api_batch_summary(name):
    if not BATCH_NAME_RE.match(name):
        return _api_error("Invalid batch name", 400)
    fmt = _export_format()
    if fmt is None:
        return _api_error(f"format must be one of: {', '.join(EXPORT_FORMATS)}", 400)
    summary_path = _batch_summary_path(name)
    if summary_path is None:
        return _api_error(f"No summary sheet found for batch {name}", 404)

    if fmt == "pdf":
        return _send_pdf(summary_path, f"{name}_summary.pdf")
    return send_file(
        os.path.abspath(summary_path), mimetype="text/html", as_attachment=True,
        download_name=f"{name}_summary.html",
    )


if __name__ == "__main__":
    app.run(debug=True)
