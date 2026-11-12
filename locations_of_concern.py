"""Locations of concern: treatment polygons and hazard markers that field assessors
drew in ArcGIS Field Maps, plus their photo attachments. They're numbered on the
reference map (polygons first, then markers, like the example reports in
example_reports/) and listed with their findings, recommendations and photos."""
import glob
import io
import os
import re

from PIL import Image, ImageOps
from shapely.geometry import shape

import arcgis_client
from arcgis_client import wildwood_token
import config

# Coded-value domain of the Recommended_Treatment layer's Fuel_Type field.
FUEL_TYPE_NAMES = {
    "SB": "Scrub Brush",
    "GO": "Gambel Oak",
    "MH": "Mixed Hardwood",
    "ASP": "Aspen",
    "CON": "Conifer",
}
# Standard recommendation for each fuel type. The polygon layer has no recommendation
# field, so a polygon's recommendation comes from its fuel type (#210).
POLYGON_RECOMMENDATIONS = {
    "SB": "Selectively thin the brush to create openings, improve spacing, and reduce fuel "
          "continuity.",
    "GO": "Selectively thin the Gambel oak to create openings, improve spacing, and reduce fuel "
          "continuity.",
    "MH": "Selectively thin the mixed hardwood vegetation to create openings and improve spacing "
          "between vegetation groups. Remove ladder fuels beneath the canopy and reduce "
          "horizontal and vertical fuel continuity while maintaining a natural appearance.",
    "ASP": "Remove standing dead and declining aspen and selectively thin the stand to improve "
           "spacing and reduce fuel continuity.",
    "CON": "Limb the conifers to provide approximately 6 feet of clearance from the ground, "
           "remove ladder fuels beneath the canopy, and thin to increase crown spacing.",
}
# Fuel type name (lower case) -> code, for versions saved before locations had fuel_type.
# Those findings start "Fuel type: <name>." with the old "Gamble Oak" spelling, or the raw
# code for a code the domain didn't name.
_FUEL_CODES = {
    **{code.lower(): code for code in FUEL_TYPE_NAMES},
    **{name.lower(): code for code, name in FUEL_TYPE_NAMES.items()},
    "gamble oak": "GO",
}
_FUEL_PREFIX = re.compile(r"Fuel type: ([^.]+)\.")
PHOTO_FILENAME_PREFIX = "concern_"
NOTE_PHOTO_FILENAME_PREFIX = "note_"
MAX_PHOTO_PX = 1600


def _features_on_parcel(token, layer_url, parcel_polygon, arcgis_client):
    min_lon, min_lat, max_lon, max_lat = parcel_polygon.bounds
    features = arcgis_client.fetch_features_in_bbox(token, layer_url, (min_lon, max_lon, min_lat, max_lat))
    on_parcel = [
        feature for feature in features
        if feature.get("geometry") and parcel_polygon.intersects(shape(feature["geometry"]))
    ]
    return sorted(on_parcel, key=lambda feature: feature["properties"].get("OBJECTID") or 0)


def _polygon_findings(properties):
    parts = []
    fuel_type = properties.get("Fuel_Type")
    if fuel_type:
        parts.append(f"Fuel type: {FUEL_TYPE_NAMES.get(fuel_type, fuel_type)}.")
    # The WildwoodRisk org's Recommended_Treatment layer names the field Findings; the old
    # org's copy named it Notes.
    text = properties.get("Findings") or properties.get("Notes")
    if text and text.strip():
        parts.append(text.strip())
    return " ".join(parts) or None


def _marker_findings(properties):
    return (properties.get("findings") or "").strip() or None


def _marker_recommendations(properties):
    return (properties.get("recom") or "").strip() or None


def _save_photo(image_bytes, path):
    """Re-encode as a JPEG no larger than MAX_PHOTO_PX, applying the EXIF rotation
    phone cameras record instead of rotating the pixels."""
    image = ImageOps.exif_transpose(Image.open(io.BytesIO(image_bytes))).convert("RGB")
    image.thumbnail((MAX_PHOTO_PX, MAX_PHOTO_PX))
    image.save(path, format="JPEG", quality=85)


def _download_photos(token, layer_url, object_id, number, image_dir, arcgis_client,
                     prefix=PHOTO_FILENAME_PREFIX):
    infos = [
        info for info in arcgis_client.fetch_attachment_infos(token, layer_url, object_id)
        if (info.get("contentType") or "").startswith("image/")
    ]
    filenames = []
    for index, info in enumerate(sorted(infos, key=lambda info: info.get("name") or ""), 1):
        image_bytes = arcgis_client.fetch_attachment(token, layer_url, object_id, info["id"])
        filename = f"{prefix}{number}_{index}.jpg"
        _save_photo(image_bytes, os.path.join(image_dir, filename))
        filenames.append(filename)
    return filenames


def location_id(location):
    """A location's stable id. Versions saved before ids were added get one derived from the
    kind and the map number, e.g. "polygon-n1"."""
    return location.get("id") or f"{location['kind']}-n{location['number']}"


def fuel_type(location):
    """A polygon's Fuel_Type code: its fuel_type, else read from its findings; None for a
    marker or a polygon without one."""
    if location.get("kind") != "polygon":
        return None
    if "fuel_type" in location:
        return location["fuel_type"]
    match = _FUEL_PREFIX.match(location.get("findings") or "")
    return _FUEL_CODES.get(match.group(1).strip().lower()) if match else None


def with_default_recommendations(locations):
    """Copies of the locations, each polygon without a recommendation given its fuel type's
    standard one. Markers and polygons with an unknown fuel type are unchanged."""
    result = []
    for location in locations or []:
        default = POLYGON_RECOMMENDATIONS.get(fuel_type(location))
        if default and not location.get("recommendations"):
            location = {**location, "recommendations": default}
        result.append(location)
    return result


def remove_old_photos(image_dir, prefix=PHOTO_FILENAME_PREFIX):
    for path in glob.glob(os.path.join(image_dir, f"{prefix}*.jpg")):
        os.remove(path)


def fetch_locations_of_concern(
    parcel_geometry, image_dir,
    polygons_layer_url=config.CONCERN_POLYGONS_LAYER_URL,
    markers_layer_url=config.CONCERN_MARKERS_LAYER_URL,
    arcgis_client=arcgis_client,
):
    """Return (locations, notes). Each location is a dict with id (stable across
    regenerations, e.g. "marker-12" from the OBJECTID), kind ("polygon"/"marker"),
    number, label (e.g. "Polygon 1"), fuel_type (a polygon's Fuel_Type code, else None),
    findings, recommendations, photos (filenames saved
    into image_dir) and geometry (GeoJSON). Only features that intersect the parcel are
    included. A photo download failure is reported in notes rather than raised, so one
    bad attachment doesn't drop the location from the report."""
    notes = []
    remove_old_photos(image_dir)
    token = wildwood_token(arcgis_client)
    parcel_polygon = shape(parcel_geometry)

    layers = [
        ("polygon", polygons_layer_url, _polygon_findings, lambda properties: None),
        ("marker", markers_layer_url, _marker_findings, _marker_recommendations),
    ]
    locations = []
    for kind, layer_url, findings, recommendations in layers:
        for feature in _features_on_parcel(token, layer_url, parcel_polygon, arcgis_client):
            properties = feature["properties"]
            number = len(locations) + 1
            label = f"{kind.title()} {number}"
            photos = []
            try:
                photos = _download_photos(
                    token, layer_url, properties["OBJECTID"], number, image_dir, arcgis_client,
                )
            except Exception as exc:
                notes.append(f"{label} photos failed: {exc}")
            locations.append({
                "id": f"{kind}-{properties['OBJECTID']}",
                "kind": kind,
                "number": number,
                "label": label,
                "fuel_type": properties.get("Fuel_Type") if kind == "polygon" else None,
                "findings": findings(properties),
                "recommendations": recommendations(properties),
                "photos": photos,
                "geometry": feature["geometry"],
            })
    return locations, notes


def fetch_general_notes(
    parcel_geometry, image_dir, layer_url=config.GENERAL_NOTES_LAYER_URL,
    arcgis_client=arcgis_client,
):
    """Return (general_notes, notes) for the GENERAL NOTES points on the parcel (#240). Each
    general note is a dict with id ("note-<OBJECTID>"), number, label (e.g. "General note 1"),
    notes (its text) and photos (note_<number>_<n>.jpg filenames saved into image_dir). Their
    photos are cover candidates; vacant land reports also show the text and photos (#242). A photo download failure is reported in notes,
    like for the locations of concern."""
    notes = []
    remove_old_photos(image_dir, NOTE_PHOTO_FILENAME_PREFIX)
    token = wildwood_token(arcgis_client)
    general_notes = []
    for feature in _features_on_parcel(token, layer_url, shape(parcel_geometry), arcgis_client):
        properties = feature["properties"]
        number = len(general_notes) + 1
        label = f"General note {number}"
        photos = []
        try:
            photos = _download_photos(
                token, layer_url, properties["OBJECTID"], number, image_dir, arcgis_client,
                prefix=NOTE_PHOTO_FILENAME_PREFIX,
            )
        except Exception as exc:
            notes.append(f"{label} photos failed: {exc}")
        text = properties.get("Notes") or properties.get("GeneralNotes")
        general_notes.append({
            "id": f"note-{properties['OBJECTID']}",
            "number": number,
            "label": label,
            "notes": text.strip() if text and text.strip() else None,
            "photos": photos,
        })
    return general_notes, notes


# The layers a report's photos come from, in the order the Photos tab lists them (#240).
PHOTO_LAYERS = {"note": "general_notes", "polygon": "recommendations", "marker": "observations"}


def report_photos(general_notes, locations):
    """Every photo of a version, the cover candidates (#240): the general notes' photos, then
    the treatment polygons' (Recommendations layer) and the markers' (Observations layer). Each
    is a dict with key ("<feature id>/<n>", e.g. "marker-12/1", stable across regenerations
    while the feature keeps its attachments), layer, label, caption (the note or findings
    text) and filename (in the version's images/)."""
    features = [("note", note, note.get("notes")) for note in general_notes or []]
    features += [
        (location["kind"], {**location, "id": location_id(location)}, location.get("findings"))
        for location in locations or []
    ]
    order = list(PHOTO_LAYERS)
    features.sort(key=lambda feature: order.index(feature[0]))
    return [
        {
            "key": f"{feature['id']}/{index}",
            "layer": PHOTO_LAYERS[kind],
            "label": feature["label"],
            "caption": caption,
            "filename": filename,
        }
        for kind, feature, caption in features
        for index, filename in enumerate(feature.get("photos") or [], 1)
    ]
