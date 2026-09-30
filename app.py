import json
import os
import shutil
from datetime import datetime, timezone

from flask import Flask, flash, redirect, render_template, url_for

import arcgis_client
import arcgis_public
import config
import db
import elevation
import geometry
import mapping
import streetview
from report_builder import (
    METERS_PER_MILE, FEET_PER_METER, ZONE_DISTANCES_FT, ELEVATION_IMAGE_WIDTH_MILES,
    HISTORICAL_FIRE_SEARCH_RADIUS_MI, MAX_HISTORICAL_FIRES_SHOWN,
    REPORT_ASSETS_DIR, REPORT_ASSET_FILENAMES,
    ASSESSMENT_GROUPS, ATTRIBUTE_LABELS, FIELD_RECOMMENDATIONS, SEVERITY_SCALE_FIELDS,
    TEXT_FIELDS, SCORE_COMPONENT_FIELDS, SCORE_BREAKDOWN_FIELDS, SCORING_RUBRIC,
    WIND_EXPOSURE_TEXT,
    _item_condition_label, _field_label, _slugify, _format_value, _score_color, _score_label,
    _total_score_color, _total_score_label, _total_score, _field_row,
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


def _generated_file_path(filename):
    return os.path.join(GENERATED_DIR, filename)


def _static_relative_path(filename):
    return f"generated/{filename}"


def _export_image_path(filename):
    return os.path.join(EXPORT_DIR, "images", filename)


def _report_asset_urls(is_export):
    if is_export:
        return {name: f"images/{name}" for name in REPORT_ASSET_FILENAMES}
    return {
        name: url_for("static", filename=f"report_assets/{name}")
        for name in REPORT_ASSET_FILENAMES
    }


def _copy_report_assets():
    os.makedirs(os.path.join(EXPORT_DIR, "images"), exist_ok=True)
    for filename in REPORT_ASSET_FILENAMES:
        shutil.copyfile(
            os.path.join(REPORT_ASSETS_DIR, filename), _export_image_path(filename)
        )


def _copy_report_images(report):
    export_report = dict(report)
    os.makedirs(os.path.join(EXPORT_DIR, "images"), exist_ok=True)
    for url_key, filename in (
        ("map_image_url", MAP_IMAGE_FILENAME),
        ("elevation_image_url", ELEVATION_IMAGE_FILENAME),
        ("zones_map_image_url", ZONES_MAP_IMAGE_FILENAME),
        ("streetview_image_url", STREETVIEW_IMAGE_FILENAME),
    ):
        dest = _export_image_path(filename)
        if report[url_key]:
            shutil.copyfile(_generated_file_path(filename), dest)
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


def _build_page_context():
    rows = db.list_features(config.DATABASE, objectid=DISPLAY_OBJECTID)
    header = None
    identification_rows = []
    assessment_groups = []
    score_breakdown = []
    risk_rate = None
    total_score = None
    if rows:
        attrs = json.loads(rows[0]["attributes"])
        total_score = _total_score(attrs)
        attrs["score_tot"] = total_score
        header = _build_header_view(attrs)
        identification_rows = _build_identification_rows(attrs, rows[0]["lat"], rows[0]["lon"])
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
    }


@app.route("/")
def index():
    return render_template(
        "index.html",
        is_export=False,
        report_assets=_report_asset_urls(is_export=False),
        **_build_page_context(),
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

    parcel_acres = geometry.acres(geometry.polygon_area_m2(parcel["geometry"]))

    building = geometry.find_largest_feature_within(
        parcel["geometry"], config.BUILDING_FOOTPRINTS_PATH
    )
    building_sqft = None
    if building is not None:
        building_sqft = geometry.square_feet(geometry.polygon_area_m2(building["geometry"]))
    else:
        notes.append("no building footprint found")

    in_wui_zone = None
    try:
        in_wui_zone = arcgis_public.point_intersects_layer(lat, lon, config.WUI_LAYER_URL)
    except Exception as exc:
        notes.append(f"WUI zone check failed: {exc}")

    fire_station_distance_mi = None
    fire_station_name = None
    try:
        stations = arcgis_public.fetch_point_features(config.FIRE_STATIONS_LAYER_URL)
        points = [
            (station["geometry"]["y"], station["geometry"]["x"], station["attributes"].get("NAME"))
            for station in stations
            if station.get("geometry")
        ]
        nearest = geometry.nearest_point_m(lat, lon, points)
        if nearest is not None:
            distance_m, fire_station_name = nearest
            fire_station_distance_mi = distance_m / METERS_PER_MILE
    except Exception as exc:
        notes.append(f"fire station lookup failed: {exc}")

    site_slope_building_deg = None
    site_slope_parcel_deg = None
    try:
        site_slope_building_deg, site_slope_parcel_deg = elevation.compute_site_slope_degrees(
            parcel["geometry"],
            building["geometry"] if building else None,
            config.GPXZ_API_KEY,
            resolution_m=config.GPXZ_RESOLUTION_M,
            pad_m=config.GPXZ_PAD_M,
        )
    except Exception as exc:
        notes.append(f"site slope lookup failed: {exc}")

    historical_fires_json = None
    try:
        radius_m = HISTORICAL_FIRE_SEARCH_RADIUS_MI * METERS_PER_MILE
        perimeters = arcgis_public.fetch_polygon_features_near(
            config.FIRE_PERIMETERS_LAYER_URL, lat, lon, radius_m,
            out_fields="INCIDENT,FIRE_YEAR_INT,GIS_ACRES",
        )
        nearby = geometry.polygons_sorted_by_distance_m(lat, lon, perimeters)
        historical_fires = [
            {
                "distance_mi": distance_m / METERS_PER_MILE,
                "name": feature["attributes"].get("INCIDENT"),
                "year": feature["attributes"].get("FIRE_YEAR_INT"),
                "acres": feature["attributes"].get("GIS_ACRES"),
            }
            for distance_m, feature in nearby[:MAX_HISTORICAL_FIRES_SHOWN]
        ]
        historical_fires_json = json.dumps(historical_fires)
    except Exception as exc:
        notes.append(f"historical fire perimeter lookup failed: {exc}")

    map_image_path = None
    try:
        image_bytes = mapping.fetch_static_map_image(
            parcel["geometry"],
            building["geometry"] if building else None,
            config.AZURE_MAPS_KEY,
        )
        with open(_generated_file_path(MAP_IMAGE_FILENAME), "wb") as f:
            f.write(image_bytes)
        map_image_path = _static_relative_path(MAP_IMAGE_FILENAME)
    except Exception as exc:
        notes.append(f"map image failed: {exc}")

    elevation_image_path = None
    try:
        frame_geometries = [parcel["geometry"]] + ([building["geometry"]] if building else [])
        center_lon, center_lat = geometry.bbox_center(frame_geometries)
        half_extent_m = ELEVATION_IMAGE_WIDTH_MILES * METERS_PER_MILE / 2
        frame_bbox = elevation.bbox_centered(center_lon, center_lat, half_extent_m)

        road_features = []
        try:
            road_features = arcgis_public.fetch_line_features_in_bbox(config.ROADS_LAYER_URL, frame_bbox)
        except Exception as exc:
            notes.append(f"roads lookup failed: {exc}")

        other_building_geometries = []
        try:
            subject_geometry = building["geometry"] if building else None
            other_building_geometries = [
                nearby["geometry"]
                for nearby in geometry.features_within_bbox(config.BUILDING_FOOTPRINTS_PATH, frame_bbox)
                if nearby["geometry"] != subject_geometry
            ]
        except Exception as exc:
            notes.append(f"nearby buildings lookup failed: {exc}")

        image_bytes = elevation.render_elevation_image(
            parcel["geometry"],
            building["geometry"] if building else None,
            config.GPXZ_API_KEY,
            resolution_m=config.GPXZ_RESOLUTION_M,
            pad_m=config.GPXZ_PAD_M,
            contour_interval_ft=config.GPXZ_CONTOUR_INTERVAL_FT,
            center=(center_lon, center_lat),
            half_extent_m=half_extent_m,
            road_features=road_features,
            other_building_geometries=other_building_geometries,
        )
        with open(_generated_file_path(ELEVATION_IMAGE_FILENAME), "wb") as f:
            f.write(image_bytes)
        elevation_image_path = _static_relative_path(ELEVATION_IMAGE_FILENAME)
    except Exception as exc:
        notes.append(f"elevation image failed: {exc}")

    zones_map_image_path = None
    if building is not None:
        try:
            zone_geometries = [
                geometry.buffer_polygon_m(building["geometry"], distance_ft / FEET_PER_METER)
                for distance_ft in ZONE_DISTANCES_FT
            ]
            image_bytes = mapping.fetch_zones_map_image(
                parcel["geometry"],
                building["geometry"],
                zone_geometries,
                config.AZURE_MAPS_KEY,
            )
            with open(_generated_file_path(ZONES_MAP_IMAGE_FILENAME), "wb") as f:
                f.write(image_bytes)
            zones_map_image_path = _static_relative_path(ZONES_MAP_IMAGE_FILENAME)
        except Exception as exc:
            notes.append(f"zones map failed: {exc}")

    streetview_image_path = None
    streetview_status = None
    try:
        image_bytes, streetview_status = streetview.fetch_streetview_image(
            lat, lon, config.GOOGLE_MAPS_KEY
        )
        if image_bytes is not None:
            with open(_generated_file_path(STREETVIEW_IMAGE_FILENAME), "wb") as f:
                f.write(image_bytes)
            streetview_image_path = _static_relative_path(STREETVIEW_IMAGE_FILENAME)
        else:
            notes.append(f"street view: {streetview_status}")
    except Exception as exc:
        notes.append(f"street view failed: {exc}")

    generated_at = datetime.now(timezone.utc).isoformat()
    db.save_report(
        config.DATABASE,
        DISPLAY_OBJECTID,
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

    summary = "Report generated"
    if notes:
        summary += " (" + "; ".join(notes) + ")"
    flash(summary)
    return redirect(url_for("index"))


@app.route("/export-report", methods=["POST"])
def export_report():
    os.makedirs(EXPORT_DIR, exist_ok=True)

    context = _build_page_context()
    if context["report"] is None:
        flash("Generate a report first.")
        return redirect(url_for("index"))

    export_report_view = _copy_report_images(context["report"])
    _copy_report_assets()
    html = render_template(
        "index.html",
        is_export=True,
        report_assets=_report_asset_urls(is_export=True),
        **{**context, "report": export_report_view},
    )
    with open(os.path.join(EXPORT_DIR, "index.html"), "w", encoding="utf-8") as f:
        f.write(html)

    flash(f"Exported report to {EXPORT_DIR}/")
    return redirect(url_for("index"))


if __name__ == "__main__":
    app.run(debug=True)
