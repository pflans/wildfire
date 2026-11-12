from datetime import datetime, timezone
import json
import os
import re
import shutil

import arcgis_public
import config
import elevation
import geometry
import locations_of_concern
import mapping
import streetview

METERS_PER_MILE = 1609.344
HISTORICAL_FIRE_SEARCH_RADIUS_MI = 5
MAX_HISTORICAL_FIRES_SHOWN = 10

REPORT_ASSETS_DIR = "static/report_assets"
REPORT_ASSET_FILENAMES = [
    "circle_logo.png",
    "wildwood_logo.png",
    "zones_diagram.png",
    "wildfire_ignition_infographic.png",
    "home_hardening_checklist.png",
    # Report typefaces (SIL OFL 1.1, see *_OFL.txt alongside). Nunito Sans stands
    # in for Avenir Next, the original reports' body face, where it isn't installed.
    "montserrat.woff2",
    "nunito_sans.woff2",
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


def compute_report(
    lat, lon, parcel_geometry, building_geometry, image_dir,
    geometry=geometry, mapping=mapping, elevation=elevation,
    streetview=streetview, arcgis_public=arcgis_public,
    locations_of_concern=locations_of_concern,
    parcels_path=config.PARCELS_GEOJSON_PATHS, map_settings=None,
):
    """Compute all derived property data and render the map/street-view images into
    image_dir (fixed filenames: map.png, streetview.jpg, plus concern_<number>_<n>.jpg
    photos for the locations of concern listed in "locations_of_concern" and note_<number>_<n>.jpg
    photos for the "general_notes"). Returns a dict matching the property_reports row shape
    (historical_fires and locations_of_concern as lists, not JSON) plus the general_notes list
    and a "notes" list of any lookup failures. Never raises — every
    external lookup is wrapped so one failure doesn't block the rest.

    parcel_geometry may be None (no parcel found, #139): the parcel values are then None, the
    map and slope use the building footprint, and locations of concern are searched within
    geometry.NO_PARCEL_BUFFER_M of the point.

    map_settings ({"show_parcels": bool, "show_footprints": bool, "zoom": int}, default both
    shown at mapping.DEFAULT_ZOOM) picks the layers drawn on the reference map (#133) and its
    zoom (#134). Hidden parcels also skip the surrounding parcel lookup."""
    notes = []
    os.makedirs(image_dir, exist_ok=True)
    point = (lon, lat)

    parcel_acres = None
    if parcel_geometry is not None:
        parcel_acres = geometry.acres(geometry.polygon_area_m2(parcel_geometry))

    building_sqft = None
    if building_geometry is not None:
        building_sqft = geometry.square_feet(geometry.polygon_area_m2(building_geometry))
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
    # Without a parcel only the slope at the structure is reported, so there is nothing to
    # compute without a footprint either.
    slope_area = parcel_geometry or building_geometry
    if slope_area is not None:
        try:
            site_slope_building_deg, site_slope_parcel_deg = elevation.compute_site_slope_degrees(
                slope_area,
                building_geometry,
                config.GPXZ_API_KEY,
                resolution_m=config.GPXZ_RESOLUTION_M,
                pad_m=config.GPXZ_PAD_M,
            )
        except Exception as exc:
            notes.append(f"site slope lookup failed: {exc}")
        if parcel_geometry is None:
            site_slope_parcel_deg = None

    historical_fires = []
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
    except Exception as exc:
        notes.append(f"historical fire perimeter lookup failed: {exc}")

    concerns = []
    general_notes = []
    try:
        concern_area = parcel_geometry or geometry.point_buffer(lat, lon, geometry.NO_PARCEL_BUFFER_M)
        concerns, concern_notes = locations_of_concern.fetch_locations_of_concern(concern_area, image_dir)
        notes.extend(concern_notes)
    except Exception as exc:
        notes.append(f"locations of concern lookup failed: {exc}")
    try:
        general_notes, general_note_notes = locations_of_concern.fetch_general_notes(
            concern_area, image_dir)
        notes.extend(general_note_notes)
    except Exception as exc:
        notes.append(f"general notes lookup failed: {exc}")

    map_image_path = None
    map_scale = None
    try:
        show_parcels = map_settings["show_parcels"] if map_settings else True
        show_footprints = map_settings["show_footprints"] if map_settings else True
        zoom = map_settings["zoom"] if map_settings else mapping.DEFAULT_ZOOM
        surrounding_parcel_geometries = []
        try:
            if show_parcels:
                surrounding_parcel_geometries = [
                    nearby["geometry"]
                    for nearby in geometry.features_within_bbox(
                        parcels_path,
                        mapping.static_map_bbox(parcel_geometry, building_geometry, point, zoom),
                    )
                    if nearby["geometry"] != parcel_geometry
                ]
        except Exception as exc:
            notes.append(f"surrounding parcels lookup failed: {exc}")

        image_bytes = mapping.fetch_static_map_image(
            parcel_geometry, building_geometry, config.AZURE_MAPS_KEY,
            surrounding_parcel_geometries=surrounding_parcel_geometries,
            locations_of_concern=concerns, point=point,
            show_parcels=show_parcels, show_footprints=show_footprints, zoom=zoom,
        )
        with open(os.path.join(image_dir, "map.png"), "wb") as f:
            f.write(image_bytes)
        map_image_path = "images/map.png"
        map_scale = mapping.scale_bar(lat, zoom)
    except Exception as exc:
        notes.append(f"map image failed: {exc}")

    streetview_image_path = None
    streetview_status = None
    try:
        image_bytes, streetview_status = streetview.fetch_streetview_image(
            lat, lon, config.GOOGLE_MAPS_KEY
        )
        if image_bytes is not None:
            with open(os.path.join(image_dir, "streetview.jpg"), "wb") as f:
                f.write(image_bytes)
            streetview_image_path = "images/streetview.jpg"
        else:
            notes.append(f"street view: {streetview_status}")
    except Exception as exc:
        notes.append(f"street view failed: {exc}")

    return {
        "parcel_acres": parcel_acres,
        "building_sqft": building_sqft,
        "in_wui_zone": in_wui_zone,
        "fire_station_distance_mi": fire_station_distance_mi,
        "fire_station_name": fire_station_name,
        "historical_fires": historical_fires,
        "site_slope_building_deg": site_slope_building_deg,
        "site_slope_parcel_deg": site_slope_parcel_deg,
        "map_image_path": map_image_path,
        "map_scale": map_scale,
        "streetview_image_path": streetview_image_path,
        "streetview_status": streetview_status,
        "locations_of_concern": [
            {key: value for key, value in concern.items() if key != "geometry"} for concern in concerns
        ],
        "general_notes": general_notes,
        "notes": notes,
    }


def find_eagle_cove_parcel(parcel_id, point, geometry=geometry):
    """The parcel of an Eagle Cove property: the ParcelID match, else the parcel containing the
    point, else the nearest parcel within 25 m, searching every county parcel file
    (config.PARCELS_GEOJSON_PATHS). A blank ParcelID (some features have " ") is
    treated as missing. Returns (parcel, note): note names the fallback used, and parcel is None
    when nothing matched."""
    parcel_id = (parcel_id or "").strip()
    if parcel_id:
        parcel = geometry.find_feature_by_property(config.PARCELS_GEOJSON_PATHS, "PARCEL_ID", parcel_id)
        if parcel is not None:
            return parcel, None
    if point is None:
        return None, None
    parcel = geometry.find_containing_feature(*point, config.PARCELS_GEOJSON_PATHS)
    if parcel is not None:
        return parcel, "parcel: point-in-polygon fallback"
    parcel = geometry.find_nearest_feature(*point, config.PARCELS_GEOJSON_PATHS)
    if parcel is not None:
        return parcel, "parcel: nearest parcel fallback"
    return None, None


def _item_condition_label(field, value, severity_scale_fields=SEVERITY_SCALE_FIELDS):
    if value is None or value <= 0:
        return "N"
    if field in severity_scale_fields:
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
    {"lead": "10°- 20°", "text": "= 1 point"},
    {"lead": "20°- 30°", "text": "= 2 points"},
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

EAGLE_COVE_ASSESSMENT_GROUPS = [
    ("Site and Access", "SITE AND ACCESS", "score_acc", ["ac_driveway_encroach", "ac_slope_score", "ac_hydrant_far"]),
    ("Structural Hardening and Ember Resistance", "STRUCTURAL HARDENING AND EMBER RESISTANCE", "score_str",
     ["st_gutters_debris", "st_roof_intact", "st_roof_valleys_litter", "st_vents_no_screen",
      "st_garage_gaps", "st_wall_storage", "st_patio_cushions", "st_leaves_against", "st_openings_unsealed"]),
    ("Zone 1", "ZONE 1 (0-5 ft) Immediate Ignition Zone", "score_z1",
     ["z1_mulch", "z1_comb_landscape", "z1_firewood", "z1_meter_comb", "z1_fence_attached", "z1_underdeck_storage",
      "z1_eaves_shrubs"]),
    ("Zone 2", "ZONE 2 (5-30 ft) Intermediate Ignition Zone", "score_z2",
     ["z2_denseveg", "z2_ladder", "z2_crowns", "z2_eaves_shrubs", "z2_firewood", "z2_deadtrees", "z2_deadwoody"]),
    ("Zone 3", "ZONE 3 (30-100 ft) Extended Zone", "score_z3",
     ["z3_contveg", "z3_deadwoody", "z3_stressed", "z3_crowns"]),
]

# Fields where the EagleMountainsHA2 domain is a 0-3 severity scale ("Score123": None/Low/Moderate/High),
# confirmed against ArcGIS field domain metadata — NOT copied from the old schema's SEVERITY_SCALE_FIELDS,
# since several fields that were severity-scaled in the old schema are plain Yes/No here.
EAGLE_COVE_SEVERITY_SCALE_FIELDS = {
    "ac_slope_score",
    "z1_comb_landscape", "z1_eaves_shrubs",
    "z2_denseveg", "z2_crowns", "z2_eaves_shrubs", "z2_deadtrees", "z2_deadwoody",
    "z3_contveg", "z3_deadwoody", "z3_stressed", "z3_crowns",
}

# st_roof_intact: 1 = "roof IS intact" (no risk) — opposite polarity from every other Yes/No
# field here, where 1 = "condition present" (risk). _build_assessment_groups/_item_condition_label
# don't know about this inversion, so the value is pre-inverted before it reaches them (see
# EAGLE_COVE_ATTRIBUTE_LABELS/_eagle_cove_normalize_attrs below).
EAGLE_COVE_INVERTED_FIELDS = {"st_roof_intact"}


def _eagle_cove_normalize_attrs(attrs, inverted_fields):
    """Return a copy of attrs with the given fields flipped (1<->0) so downstream
    scoring/recommendation logic can treat every field's 1 as "risk condition present"."""
    normalized = dict(attrs)
    for field in inverted_fields:
        value = normalized.get(field)
        if isinstance(value, (int, float)):
            normalized[field] = 1 - value
    return normalized


EAGLE_COVE_ATTRIBUTE_LABELS = {
    "OBJECTID": "Object ID",
    "UTAddPtID": "Address",
    "ParcelID": "Parcel ID",
    "assessor": "Assessor",
    "assess_date": "Assessment Date",
    "comments": "General Notes",

    "risk_rate": "Overall Ignition Vulnerability Rating",
    "score_z1": "Zone 1",
    "score_z2": "Zone 2",
    "score_z3": "Zone 3",
    "score_str": "Structural Hardening and Ember Resistance",
    "score_acc": "Site and Access",
    "score_tot": "Total Score",

    "z1_mulch": "Bark mulch or combustible ground cover present",
    "z1_comb_landscape": "Combustible landscaping vegetation present",
    "z1_firewood": "Firewood storage present",
    "z1_meter_comb": "Combustible material adjacent to natural gas meter",
    "z1_fence_attached": "Combustible fencing attached to structure",
    "z1_underdeck_storage": "Combustible material stored under deck/stairs",
    "z1_eaves_shrubs": "Shrubs/tall grass beneath eaves or windows",

    "z2_denseveg": "Landscape vegetation dense and continuous",
    "z2_ladder": "Significant ladder fuels present",
    "z2_crowns": "Tree crowns lack adequate horizontal spacing",
    "z2_eaves_shrubs": "Shrubs/tall grass beneath eaves or windows",
    "z2_firewood": "Firewood storage within 30 ft",
    "z2_deadtrees": "Standing dead trees present",
    "z2_deadwoody": "Heavy dead or woody material present",

    "z3_contveg": "Continuous vegetation without openings",
    "z3_deadwoody": "Heavy dead or woody material present",
    "z3_stressed": "Standing dead or drought/insect-stressed tree present",
    "z3_crowns": "Tree crowns lack adequate horizontal spacing",

    "st_gutters_debris": "Gutters contain combustible debris",
    "st_roof_intact": "Roof coverings damaged or not intact",
    "st_roof_valleys_litter": "Roof valleys contain combustible debris",
    "st_vents_no_screen": "Vents lack 1/8-inch metal screens",
    "st_garage_gaps": "Garage door gaps visible",
    "st_wall_storage": "Combustible material stored against exterior wall",
    "st_patio_cushions": "Patio furniture adjacent to structure",
    "st_leaves_against": "Leaves/needles against home, under stairs, or beneath deck",
    "st_openings_unsealed": "Visible openings/unsealed penetrations",

    "ac_slope_score": "Slope",
    "ac_driveway_encroach": "Driveway corridor encroached by vegetation",
    "ac_hydrant_far": "Fire hydrant >800ft from home or obscured by vegetation",
}

# Recommendation text and trigger rules from issue #31. A recommendation fires when the
# (normalized) field value is > 0, unless the field has a higher threshold below.
EAGLE_COVE_FIELD_RECOMMENDATIONS = {
    "ac_slope_score": "Steep slope: increase defensible space distances downslope and prioritize fuels reduction below the home.",
    "ac_driveway_encroach": "Driveway access: clear encroaching vegetation and maintain adequate width/vertical clearance for fire apparatus.",
    "ac_hydrant_far": "Water access: clear/mark hydrant access and ensure responders can locate it quickly (visibility and approach).",

    "st_gutters_debris": "Clean gutters/roof edges and keep them free of leaf/needle debris; consider gutter guards if debris is persistent.",
    "st_roof_intact": "Roof condition: repair/replace damaged roofing; prioritize a Class A roof assembly and keep roof surfaces clean of debris.",
    "st_roof_valleys_litter": "Clean roof valleys regularly and reduce overhanging fuels that contribute litter; consider metal valley flashing.",
    "st_vents_no_screen": "Install 1/8-inch metal ember screens (or ember-resistant vents) on all vents to reduce ember intrusion.",
    "st_garage_gaps": "Seal garage door gaps: add weather stripping and a threshold seal to reduce ember entry.",
    "st_wall_storage": "Remove combustible storage from against exterior walls (maintain a 5+ ft buffer) and keep siding/foundation clear.",
    "st_patio_cushions": "Store patio cushions/fabric items indoors or in noncombustible storage during fire season.",
    "st_leaves_against": "Remove leaves/needles against the home and under decks/stairs; keep all horizontal surfaces clear.",
    "st_openings_unsealed": "Seal gaps at siding/foundation/utility penetrations with fire- and rodent-resistant materials to limit ember entry.",

    "z1_mulch": "Zone 1: replace combustible mulch in the first 0–5 ft with noncombustible ground cover (gravel/rock/hardscape).",
    "z1_comb_landscape": "Zone 1: remove/relocate flammable landscaping; use low-resin, well-spaced, irrigated plants away from walls.",
    "z1_firewood": "Zone 1: move firewood out of the 0–5 ft zone (ideally 30+ ft away) and store on a noncombustible base.",
    "z1_meter_comb": "Zone 1: maintain a noncombustible buffer around the gas meter (keep ~3 ft clearance).",
    "z1_fence_attached": "Zone 1: add a noncombustible break (metal gate/transition) where fencing meets the structure.",
    "z1_underdeck_storage": "Zone 1: remove combustibles from under/on decks and stairs; consider noncombustible screening/enclosure where appropriate.",
    "z1_eaves_shrubs": "Zone 1: remove shrubs/tall grass beneath eaves and windows; keep vegetation below window height and away from walls.",

    "z2_denseveg": "Zone 2: reduce continuous vegetation by creating separation breaks and reducing shrub mass/continuity.",
    "z2_ladder": "Zone 2: reduce ladder fuels by limbing up trees and removing shrubs beneath canopies.",
    "z2_crowns": "Zone 2: thin trees to increase crown spacing and reduce canopy continuity.",
    "z2_eaves_shrubs": "Zone 2: remove shrubs/tall grass beneath eaves and windows; keep vegetation below window height and away from walls.",
    "z2_firewood": "Zone 2: relocate firewood beyond 30 ft and store it on a noncombustible base.",
    "z2_deadtrees": "Zone 2: remove dead/diseased/stressed trees, prioritizing those closest to the structure and along access routes.",
    "z2_deadwoody": "Zone 2: reduce heavy dead/down fuels and slash concentrations.",

    "z3_contveg": "Zone 3: create openings/fuel breaks and maintain a mosaic pattern of spacing to slow fire spread.",
    "z3_deadwoody": "Zone 3: reduce heavy dead/down fuels and slash concentrations.",
    "z3_stressed": "Zone 3: remove or mitigate dead/stressed hazard trees, especially upslope and in aligned drainages.",
    "z3_crowns": "Zone 3: thin trees to increase crown spacing and reduce canopy continuity.",
}

# Minimum value that triggers a field's recommendation, for fields where any score > 0 isn't
# enough. ac_slope_score: only 20°+ slopes (score 2 or 3) get the steep-slope recommendation.
EAGLE_COVE_RECOMMENDATION_THRESHOLDS = {"ac_slope_score": 2}

EAGLE_COVE_NO_RECOMMENDATIONS_TEXT = "No priority recommendations triggered by scored items."

# Each profile's _build_assessment_groups settings (report_render.PROFILES uses them).
ASSESSMENT_PROFILES = {
    "default": {},
    "eagle_cove": {
        "assessment_groups": EAGLE_COVE_ASSESSMENT_GROUPS,
        "attribute_labels": EAGLE_COVE_ATTRIBUTE_LABELS,
        "field_recommendations": EAGLE_COVE_FIELD_RECOMMENDATIONS,
        "severity_scale_fields": EAGLE_COVE_SEVERITY_SCALE_FIELDS,
        "inverted_fields": EAGLE_COVE_INVERTED_FIELDS,
        "recommendation_thresholds": EAGLE_COVE_RECOMMENDATION_THRESHOLDS,
        "no_recommendations_text": EAGLE_COVE_NO_RECOMMENDATIONS_TEXT,
    },
}
# Section score field -> the section's id in field names and the AI schemas.
SECTION_IDS = {
    "score_acc": "site_access",
    "score_str": "structural",
    "score_z1": "zone_1",
    "score_z2": "zone_2",
    "score_z3": "zone_3",
}


def _field_label(field, include_raw=True, attribute_labels=ATTRIBUTE_LABELS):
    label = attribute_labels.get(field)
    if not label:
        return field
    return f"{label} ({field})" if include_raw else label


def _slugify(label):
    return label.lower().replace(" ", "-")


def assessment_date(attrs):
    """assess_date, else Assessment_Date: some Deer Crest features (#128) only fill the latter."""
    value = attrs.get("assess_date")
    return attrs.get("Assessment_Date") if value is None else value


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


def _field_row(field, attrs, include_raw=True, show_score=False, attribute_labels=ATTRIBUTE_LABELS):
    value = attrs.get(field)
    numeric = show_score and isinstance(value, (int, float))
    return {
        "field": _field_label(field, include_raw=include_raw, attribute_labels=attribute_labels),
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
        "assess_date": _format_value("assess_date", assessment_date(attrs)),
        "assessor": attrs.get("assessor"),
    }


def _build_identification_rows(attrs, attribute_labels=ATTRIBUTE_LABELS):
    rows = [
        _field_row(field, attrs, include_raw=False, attribute_labels=attribute_labels)
        for field in ["UTAddPtID", "ParcelID"]
    ]
    zip_state = ", ".join(v for v in [attrs.get("ZipCode"), attrs.get("State")] if v)
    rows.append({"field": "ZipCode / State", "value": zip_state or "—", "is_text": True})
    rows += [
        _field_row(field, attrs, include_raw=False, attribute_labels=attribute_labels)
        for field in ["comments"]
    ]
    return rows


SCORE_BREAKDOWN_FIELDS = ["score_acc", "score_str", "score_z1", "score_z2", "score_z3"]


def _build_score_breakdown(attrs, total_score, assessment_groups=ASSESSMENT_GROUPS):
    section_labels = [label for label, *_ in assessment_groups]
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


def text_lines(text):
    """A text as a list of lines, blank lines and leading bullets dropped, so the report shows
    one item per line instead of one run-together paragraph."""
    lines = (re.sub(r"^[-*•]\s+", "", line.strip()) for line in (text or "").splitlines())
    return [line for line in lines if line]


def _build_assessment_groups(
    attrs,
    assessment_groups=ASSESSMENT_GROUPS,
    attribute_labels=ATTRIBUTE_LABELS,
    field_recommendations=FIELD_RECOMMENDATIONS,
    severity_scale_fields=SEVERITY_SCALE_FIELDS,
    scoring_rubric=SCORING_RUBRIC,
    inverted_fields=frozenset(),
    recommendation_thresholds=None,
    no_recommendations_text=None,
    section_recommendations=None,
):
    """section_recommendations: {section score field: edited Recommendations text, one per
    line} (#212); a section without one lists the recommendations its item scores trigger."""
    recommendation_thresholds = recommendation_thresholds or {}
    section_recommendations = section_recommendations or {}
    if inverted_fields:
        attrs = _eagle_cove_normalize_attrs(attrs, inverted_fields)
    groups = []
    for label, table_header, total_field, fields in assessment_groups:
        rows = [
            {
                "field": _field_label(field, include_raw=False, attribute_labels=attribute_labels),
                "condition": _item_condition_label(field, attrs.get(field), severity_scale_fields=severity_scale_fields),
                "value": _format_value(field, attrs.get(field)),
            }
            for field in fields
        ]
        recommendations = [
            field_recommendations[field]
            for field in fields
            if isinstance(attrs.get(field), (int, float))
            and (
                attrs.get(field) >= recommendation_thresholds[field]
                if field in recommendation_thresholds
                else attrs.get(field) > 0
            )
        ]
        if total_field in section_recommendations:
            recommendations = text_lines(section_recommendations[total_field])
        total_value = attrs.get(total_field)
        groups.append({
            "label": label,
            "component": total_field,
            "anchor": _slugify(label),
            "table_header": table_header,
            "rubric": scoring_rubric[label],
            "rows": rows,
            "total": {"value": total_value if total_value is not None else "—"},
            "recommendations": recommendations,
            "no_recommendations_text": no_recommendations_text,
        })
    return groups


def triggered_recommendations(attrs, profile="default"):
    """{section score field: [recommendation]} the item scores in attrs trigger, as the
    report's Recommendations boxes list them without an edit."""
    groups = _build_assessment_groups(attrs or {}, **ASSESSMENT_PROFILES[profile])
    return {group["component"]: group["recommendations"] for group in groups}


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


def _location_of_concern_rows(report, photo_url=lambda filename: f"images/{filename}"):
    """photo_url maps a stored photo filename to the src used in the rendered page."""
    if report is None or not report.get("locations_of_concern"):
        return []
    return [
        {
            "kind": location["kind"],
            "label": location["label"],
            "findings": location.get("findings") or "—",
            "recommendations": location.get("recommendations") or "—",
            "photo_urls": [photo_url(filename) for filename in location.get("photos", [])],
        }
        for location in report["locations_of_concern"]
    ]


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


def copy_report_assets(dest_images_dir):
    """Copy the shared branding images (logo, infographic, checklist, zones diagram)
    and report fonts into dest_images_dir, which must already exist."""
    for filename in REPORT_ASSET_FILENAMES:
        shutil.copyfile(
            f"{REPORT_ASSETS_DIR}/{filename}", f"{dest_images_dir}/{filename}"
        )
