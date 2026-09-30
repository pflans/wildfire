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

app = Flask(__name__)
app.secret_key = config.FLASK_SECRET_KEY
db.init_db(config.DATABASE)

MAX_RECORDS_PER_SYNC = 1
SYNC_WHERE_CLAUSE = "UTAddPtID='PARK CITY | 205 LOWER EVERGREEN DR'"
DISPLAY_OBJECTID = 54023
METERS_PER_MILE = 1609.344

GENERATED_DIR = "static/generated"
MAP_IMAGE_FILENAME = "map.png"
ELEVATION_IMAGE_FILENAME = "elevation.png"
ZONES_MAP_IMAGE_FILENAME = "zones_map.png"
STREETVIEW_IMAGE_FILENAME = "streetview.jpg"

FEET_PER_METER = 3.28084
ZONE_DISTANCES_FT = [100, 30, 5]  # outermost to innermost, matches mapping.ZONE_COLORS order
ELEVATION_IMAGE_WIDTH_MILES = 1.0
HISTORICAL_FIRE_SEARCH_RADIUS_MI = 5
MAX_HISTORICAL_FIRES_SHOWN = 10
os.makedirs(GENERATED_DIR, exist_ok=True)

EXPORT_DIR = "export"
os.makedirs(EXPORT_DIR, exist_ok=True)

REPORT_ASSETS_DIR = os.path.join("static", "report_assets")
REPORT_ASSET_FILENAMES = [
    "circle_logo.png",
    "wildwood_logo.png",
    "zones_diagram.png",
    "wildfire_ignition_infographic.png",
    "home_hardening_checklist.png",
]

ASSESSMENT_GROUPS = [
    ("Site and Access", "SITE AND ACCESS", "score_acc", ["ac_encroach", "ac_overhang", "ac_address"]),
    ("Structural Hardening and Ember Resistance", "STRUCTURAL HARDENING AND EMBER RESISTANCE", "score_str", ["st_gutters", "st_roofgood", "st_valleys", "st_garagegap", "st_wallstore", "st_cushions", "st_leafhome", "st_openings"]),
    ("Zone 1", "ZONE 1 (0-5 ft) Immediate Ignition Zone", "score_z1", ["z1_mulch", "z1_comb_veg", "z1_firewood", "z1_meter_comb", "z1_fence_att", "z1_underdeck"]),
    ("Zone 2", "ZONE 2 (5-30 ft) Intermediate Ignition Zone", "score_z2", ["z2_denseveg", "z2_ladder", "z2_crowns", "z2_eavesveg", "z2_firewood", "z2_deadtrees"]),
    ("Zone 3", "ZONE 3 (30-100 ft) Extended Zone", "score_z3", ["z3_contveg", "z3_deadwoody", "z3_stressed"]),
]
TEXT_FIELDS = {"UTAddPtID", "ParcelID", "assessor", "assess_date", "comments"}
SCORE_COMPONENT_FIELDS = ["score_z1", "score_z2", "score_z3", "score_str", "score_acc"]

SEVERITY_SCALE_FIELDS = {
    "ac_overhang",
    "z1_mulch", "z1_comb_veg", "z1_firewood", "z1_meter_comb", "z1_fence_att", "z1_underdeck",
    "z2_denseveg", "z2_ladder", "z2_crowns", "z2_eavesveg", "z2_firewood", "z2_deadtrees",
    "z3_contveg", "z3_deadwoody", "z3_stressed",
}
SEVERITY_WORDS = {1: "Low", 2: "Moderate", 3: "High"}


def _item_condition_label(field, value):
    if value is None or value <= 0:
        return "N"
    if field in SEVERITY_SCALE_FIELDS:
        return f"Y {SEVERITY_WORDS.get(value, 'High')}"
    return "Y"


_BINARY_RUBRIC = [
    {"lead": "Yes", "text": "(condition present) = 1 point"},
    {"lead": "No", "text": "(condition not present) = 0 points"},
]

_SEVERITY_RUBRIC = [
    {"lead": "No", "text": "(condition is not present) = 0 points"},
    {"lead": "Yes", "text": "(condition is present)"},
    {"lead": "1 point (Low):", "text": "contributes to risk but typically secondary"},
    {"lead": "2 points (Moderate):", "text": "increases exposure but usually needs compounding factors"},
    {"lead": "3 points (High severity):", "text": "common ignition pathways, direct ember/flame vulnerability close to structure."},
]

_SLOPE_BAND_RUBRIC = [
    {"lead": "Slope", "text": ""},
    {"lead": "Less than 10°", "text": "= 0 points"},
    {"lead": "10°-20°", "text": "= 1 point"},
    {"lead": "20°-30°", "text": "= 2 points"},
    {"lead": "Greater than 30°", "text": "= 3 points"},
]

SCORING_RUBRIC = {
    "Site and Access": _SLOPE_BAND_RUBRIC + _BINARY_RUBRIC,
    "Structural Hardening and Ember Resistance": _BINARY_RUBRIC,
    "Zone 1": _SEVERITY_RUBRIC,
    "Zone 2": _SEVERITY_RUBRIC,
    "Zone 3": _SEVERITY_RUBRIC,
}

ATTRIBUTE_LABELS = {
    # Identification
    "OBJECTID": "Object ID",
    "UTAddPtID": "Address",
    "ParcelID": "Parcel ID",
    "assessor": "Assessor",
    "assess_date": "Assessment Date",
    "comments": "Comments",

    # Scores
    "risk_rate": "Overall Ignition Vulnerability Rating",
    "score_z1": "Zone 1",
    "score_z2": "Zone 2",
    "score_z3": "Zone 3",
    "score_str": "Structural Hardening and Ember Resistance",
    "score_acc": "Site and Access",
    "score_tot": "Total Score",
    "auto_high": "Automatic High-Risk Flag",

    # Zone 1 · 0–5 ft (Immediate Ignition Zone)
    "z1_mulch": "Bark mulch or other combustible ground cover present",
    "z1_comb_veg": "Combustible landscaping vegetation present",
    "z1_firewood": "Firewood storage present",
    "z1_meter_comb": "Combustible material adjacent to natural gas service meter",
    "z1_fence_att": "Combustible fencing attached directly to structure",
    "z1_underdeck": "Combustible material stored on or beneath deck or stairs",

    # Zone 2 · 5–30 ft (Intermediate Ignition Zone)
    "z2_denseveg": "Landscape vegetation dense and continuous",
    "z2_ladder": "Significant ladder fuels present (shrubs beneath tree canopies)",
    "z2_crowns": "Tree crowns lack adequate horizontal spacing",
    "z2_eavesveg": "Shrubs or tall grass located beneath eaves or windows",
    "z2_firewood": "Firewood storage 5 - 30 feet of home",
    "z2_deadtrees": "Standing dead or visibly declining trees present",

    # Zone 3 · 30–100 ft (Extended Zone)
    "z3_contveg": "Continuous vegetation without openings present",
    "z3_deadwoody": "Heavy dead or woody material present",
    "z3_stressed": "Standing dead or visibly declining trees present",

    # Structural Hardening and Ember Resistance
    "st_gutters": "Gutters contain combustible debris",
    "st_roofgood": "Roof materials or condition contribute to elevated ignition vulnerability",
    "st_valleys": "Roof valleys contain leaf and needle litter",
    "st_garagegap": "Garage door gaps visible along sides and bottom",
    "st_wallstore": "Combustible material stored against exterior walls",
    "st_cushions": "Patio furniture cushions stored adjacent to structure",
    "st_leafhome": "Leaves/needles against home, under stairs, or beneath deck",
    "st_openings": "Unsealed openings or gaps are present at the foundation or siding",

    # Site and Access
    "ac_encroach": "Driveway access width is compromised by vegetation encroachment.",
    "ac_overhang": "Slope",
    "ac_address": "Nearest fire hydrant is not clearly visible.",
}

FIELD_RECOMMENDATIONS = {
    "ac_encroach": "Clear vegetation encroaching on the driveway to restore full access width for emergency vehicles.",
    "ac_overhang": "Where slope increases fire behavior potential, extend defensible space distances and prioritize fuels reduction on the downslope side of the structure.",
    "ac_address": "Ensure the nearest fire hydrant is clearly marked and visible from the street for responding fire crews.",

    "st_gutters": "Clear leaves and needles from gutters and maintain them regularly to reduce ember ignition potential.",
    "st_roofgood": "Upgrade to a Class A fire-rated roofing material and repair any damaged roofing to reduce ember ignition potential.",
    "st_valleys": "Clear leaf and needle litter from roof valleys and maintain them regularly.",
    "st_garagegap": "Seal gaps along the sides and bottom of the garage door to prevent ember intrusion.",
    "st_wallstore": "Relocate combustible materials away from exterior walls to eliminate direct flame contact points.",
    "st_cushions": "Store patio furniture cushions and other combustible items away from the structure, especially during fire season.",
    "st_leafhome": "Remove leaves and needles accumulated against the home, under stairs, or beneath the deck.",
    "st_openings": "Seal unsealed openings and gaps at the foundation and siding with 1/8-inch metal mesh or appropriate sealant to prevent ember intrusion.",

    "z1_mulch": "Replace combustible mulch in the first 0–5 feet with noncombustible ground cover such as gravel, rock, or hardscape.",
    "z1_comb_veg": "Remove or relocate flammable landscaping vegetation and replace with noncombustible ground cover or low growing, well spaced plants.",
    "z1_firewood": "Relocate firewood storage at least 30 feet from the structure.",
    "z1_meter_comb": "Clear combustible material from around the natural gas service meter.",
    "z1_fence_att": "Replace the section of combustible fencing attached to the structure with a noncombustible material or add a metal transition segment.",
    "z1_underdeck": "Remove combustible material stored on or beneath the deck or stairs.",

    "z2_denseveg": "Reduce continuous vegetation by creating separation breaks and reducing shrub density and continuity.",
    "z2_ladder": "Remove or thin shrubs beneath tree canopies and limb lower branches as needed to increase vertical clearance between surface vegetation and tree crowns.",
    "z2_crowns": "Thin trees to increase crown spacing and reduce canopy continuity.",
    "z2_eavesveg": "Remove shrubs/tall grass beneath eaves and windows; keep vegetation below window height and away from walls.",
    "z2_firewood": "Relocate firewood storage outside the 5–30 foot zone or at least 30 feet from the structure.",
    "z2_deadtrees": "Remove standing dead or visibly declining trees, while considering wildlife habitat where appropriate.",

    "z3_contveg": "Create openings through selective removal and clumping of vegetation to reduce horizontal fuel continuity while maintaining a natural appearance.",
    "z3_deadwoody": "Remove the majority of downed woody debris, while retaining heavily decomposed material where appropriate.",
    "z3_stressed": "Remove standing dead or visibly declining trees, while considering wildlife habitat where appropriate.",
}


def _field_label(field, include_raw=True):
    label = ATTRIBUTE_LABELS.get(field)
    if not label:
        return field
    return f"{label} ({field})" if include_raw else label


def _slugify(label):
    return label.lower().replace(" ", "-")


def _format_value(field, value):
    if value is None:
        return "—"
    if field == "assess_date" and isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc).strftime("%b %-d, %Y")
    return value


def _score_color(value):
    if value is None:
        return None
    if value <= 0:
        return "green"
    if value <= 3:
        return "yellow"
    return "red"


def _score_label(value):
    if value is None:
        return None
    if value <= 0:
        return "Low"
    if value <= 3:
        return "Medium"
    return "High"


def _total_score_color(value):
    if value is None:
        return None
    if value <= 14:
        return "green"
    if value <= 29:
        return "yellow"
    return "red"


def _total_score_label(value):
    if value is None:
        return None
    if value <= 14:
        return "Low"
    if value <= 29:
        return "Moderate"
    return "High"


def _total_score(attrs):
    numeric_values = [
        attrs[field] for field in SCORE_COMPONENT_FIELDS if isinstance(attrs.get(field), (int, float))
    ]
    if not numeric_values:
        return None
    return sum(numeric_values)


def _field_row(field, attrs, include_raw=True, show_score=False):
    value = attrs.get(field)
    numeric = show_score and isinstance(value, (int, float))
    return {
        "field": _field_label(field, include_raw=include_raw),
        "value": _format_value(field, value),
        "is_text": field in TEXT_FIELDS,
        "score_color": _score_color(value) if numeric else None,
        "score_label": _score_label(value) if numeric else None,
    }


def _build_header_view(attrs):
    ut_add_pt_id = attrs.get("UTAddPtID") or ""
    if "|" in ut_add_pt_id:
        city, street = (part.strip() for part in ut_add_pt_id.split("|", 1))
    else:
        city, street = "", ut_add_pt_id.strip()
    return {
        "street": street or "Unknown address",
        "city": city.title(),
        "zip_code": attrs.get("ZipCode"),
        "state": attrs.get("State"),
        "parcel_id": attrs.get("ParcelID"),
        "assess_date": _format_value("assess_date", attrs.get("assess_date")),
        "assessor": attrs.get("assessor"),
    }


def _build_identification_rows(attrs, lat=None, lon=None):
    rows = [
        _field_row(field, attrs, include_raw=False)
        for field in ["UTAddPtID", "ParcelID"]
    ]
    zip_state = ", ".join(v for v in [attrs.get("ZipCode"), attrs.get("State")] if v)
    rows.append({"field": "ZipCode / State", "value": zip_state or "—", "is_text": True})
    if lat is not None and lon is not None:
        rows.append({"field": "Latitude / Longitude", "value": f"{lat:.6f}, {lon:.6f}", "is_text": True})
    rows += [
        _field_row(field, attrs, include_raw=False)
        for field in ["comments"]
    ]
    return rows


SCORE_BREAKDOWN_FIELDS = ["score_acc", "score_str", "score_z1", "score_z2", "score_z3"]


def _build_score_breakdown(attrs, total_score):
    section_labels = [label for label, *_ in ASSESSMENT_GROUPS]
    rows = [
        {**_field_row(field, attrs, include_raw=False, show_score=True), "href": f"#{_slugify(label)}"}
        for field, label in zip(SCORE_BREAKDOWN_FIELDS, section_labels)
    ]
    rows.append({
        "field": "Overall Ignition Vulnerability Rating",
        "value": total_score if total_score is not None else "—",
        "is_text": False,
        "score_color": _total_score_color(total_score),
        "score_label": _total_score_label(total_score),
        "highlight": True,
    })
    return rows


def _build_assessment_groups(attrs):
    groups = []
    for label, table_header, total_field, fields in ASSESSMENT_GROUPS:
        rows = [
            {
                "field": _field_label(field, include_raw=False),
                "condition": _item_condition_label(field, attrs.get(field)),
                "value": _format_value(field, attrs.get(field)),
            }
            for field in fields
        ]
        recommendations = [
            FIELD_RECOMMENDATIONS[field]
            for field in fields
            if isinstance(attrs.get(field), (int, float)) and attrs.get(field) > 0
        ]
        total_value = attrs.get(total_field)
        groups.append({
            "label": label,
            "anchor": _slugify(label),
            "table_header": table_header,
            "rubric": SCORING_RUBRIC[label],
            "rows": rows,
            "total": {"value": total_value if total_value is not None else "—"},
            "recommendations": recommendations,
        })
    return groups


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


def _wui_zone_row(report):
    if report is None or report["in_wui_zone"] is None:
        return None
    return {
        "field": "High-Risk Wildland-Urban-Interface Zone",
        "value": "Yes" if report["in_wui_zone"] else "No",
        "is_text": True,
    }


def _fire_station_row(report):
    if report is None or report["fire_station_distance_mi"] is None:
        return None
    return {
        "field": "Distance to Nearest Fire Station",
        "value": f"{report['fire_station_distance_mi']:.1f} mi ({report['fire_station_name']})",
        "is_text": True,
    }


WIND_EXPOSURE_TEXT = (
    "Site features a high-elevation, mountain-slope wind exposure profile. The property "
    "experiences moderate average winds around 8 mph, but its ridge and canyon topography "
    "leaves it vulnerable to strong seasonal gusts, particularly from passing frontal "
    "systems funneled through the Wasatch Range."
)


def _wind_exposure_row():
    return {
        "field": "Wind Exposure",
        "value": WIND_EXPOSURE_TEXT,
        "is_text": True,
    }


def _historical_fire_rows(report):
    if report is None or not report["historical_fires"]:
        return []
    rows = []
    for fire in report["historical_fires"]:
        distance_mi = fire["distance_mi"]
        acres = fire.get("acres")
        rows.append({
            "name": fire.get("name") or "Unnamed fire",
            "year": str(fire["year"]) if fire.get("year") else "—",
            "distance": "In perimeter" if distance_mi <= 0 else f"{distance_mi:.1f} mi",
            "acres": f"{acres:,.0f}" if acres else "—",
        })
    return rows


def _slope_rows(report):
    if report is None:
        return []
    rows = []
    if report["site_slope_building_deg"] is not None:
        rows.append({
            "field": "Slope at Structure",
            "value": f"{report['site_slope_building_deg']:.0f}°",
            "is_text": True,
        })
    if report["site_slope_parcel_deg"] is not None:
        rows.append({
            "field": "Slope Across Parcel",
            "value": f"{report['site_slope_parcel_deg']:.0f}° avg",
            "is_text": True,
        })
    return rows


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
