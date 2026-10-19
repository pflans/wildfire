import json
import logging
import math
import os

from pyproj import Geod
from shapely.geometry import Point, shape
from shapely.ops import nearest_points

_GEOD = Geod(ellps="WGS84")

log = logging.getLogger("geometry")

METERS_PER_ACRE = 4046.8564224
METERS_PER_SQUARE_FOOT = 0.09290304
METERS_PER_DEGREE_LAT = 111_320

# Radius of the area searched for a building footprint, and used for the map and slope, when a
# property has no parcel (#139).
NO_PARCEL_BUFFER_M = 30


# Parsed GeoJSON files, keyed by path. The parcel file is about 52 MB and takes about 0.7 s to
# parse, and a report looks it up several times. An entry is reused while the file's mtime and
# size are unchanged. Callers must not mutate the returned features.
_features_cache = {}


def _load_features(geojson_path):
    stat = os.stat(geojson_path)
    signature = (stat.st_mtime_ns, stat.st_size)
    cached = _features_cache.get(geojson_path)
    if cached is not None and cached[0] == signature:
        return cached[1]
    with open(geojson_path) as f:
        features = json.load(f)["features"]
    _features_cache[geojson_path] = (signature, features)
    return features


def _features_in(geojson_paths):
    """Yields the features of one GeoJSON path, or of each path in a list in order. A missing
    file in a list is skipped with a warning, so an optional county parcel file (#127) can be
    left out of a local setup."""
    if isinstance(geojson_paths, str):
        yield from _load_features(geojson_paths)
        return
    for path in geojson_paths:
        try:
            features = _load_features(path)
        except FileNotFoundError:
            log.warning("GeoJSON file %s not found; skipping it", path)
            continue
        yield from features


def _bbox_contains(geometry_dict, lon, lat):
    if geometry_dict.get("type") != "Polygon":
        return True
    exterior_ring = geometry_dict["coordinates"][0]
    lons = [pt[0] for pt in exterior_ring]
    lats = [pt[1] for pt in exterior_ring]
    return min(lons) <= lon <= max(lons) and min(lats) <= lat <= max(lats)


def find_containing_feature(lat, lon, geojson_path):
    """geojson_path may be a list of paths, searched in order (as may the path arguments of
    find_feature_by_property, find_nearest_feature and features_within_bbox)."""
    point = Point(lon, lat)
    for feature in _features_in(geojson_path):
        if not _bbox_contains(feature["geometry"], lon, lat):
            continue
        if shape(feature["geometry"]).contains(point):
            return feature
    return None


def find_feature_by_property(geojson_path, property_name, value):
    for feature in _features_in(geojson_path):
        if feature["properties"].get(property_name) == value:
            return feature
    return None


def find_nearest_feature(lat, lon, geojson_path, max_distance_m=25):
    point = Point(lon, lat)
    best_feature = None
    best_distance = None

    for feature in _features_in(geojson_path):
        polygon = shape(feature["geometry"])
        nearest = nearest_points(polygon, point)[0]
        _, _, distance_m = _GEOD.inv(lon, lat, nearest.x, nearest.y)
        if best_distance is None or distance_m < best_distance:
            best_distance = distance_m
            best_feature = feature

    if best_feature is not None and best_distance <= max_distance_m:
        return best_feature
    return None


def find_largest_feature_within(parcel_geometry_dict, geojson_path=None, features=None):
    """Return the largest feature (by geodesic area) that intersects the parcel, from
    either a GeoJSON file at geojson_path or an already-loaded list of GeoJSON
    features (e.g. fetched from a feature service). Returns None if none intersect."""
    parcel_polygon = shape(parcel_geometry_dict)
    best_feature = None
    best_area = None

    for feature in features if features is not None else _load_features(geojson_path):
        candidate = shape(feature["geometry"])
        if not parcel_polygon.intersects(candidate):
            continue
        area, _ = _GEOD.geometry_area_perimeter(candidate)
        area = abs(area)
        if best_area is None or area > best_area:
            best_area = area
            best_feature = feature

    return best_feature


def find_nearest_feature_within(parcel_geometry_dict, lat, lon, geojson_path=None, features=None):
    """Among features that intersect parcel_geometry_dict, from either a GeoJSON file at
    geojson_path or an already-loaded list of GeoJSON features, return the one closest to
    (lat, lon). Returns None if none intersect."""
    parcel_polygon = shape(parcel_geometry_dict)
    point = Point(lon, lat)
    best_feature = None
    best_distance = None

    for feature in features if features is not None else _load_features(geojson_path):
        candidate = shape(feature["geometry"])
        if not parcel_polygon.intersects(candidate):
            continue
        nearest = nearest_points(candidate, point)[0]
        _, _, distance_m = _GEOD.inv(lon, lat, nearest.x, nearest.y)
        if best_distance is None or distance_m < best_distance:
            best_distance = distance_m
            best_feature = feature

    return best_feature


def features_within_bbox(geojson_path, bbox):
    """Return GeoJSON features from geojson_path whose geometry intersects
    bbox=(left, right, bottom, top) in degrees."""
    left, right, bottom, top = bbox
    envelope = shape({"type": "Polygon", "coordinates": [[
        [left, bottom], [right, bottom], [right, top], [left, top], [left, bottom],
    ]]})
    return [
        feature for feature in _features_in(geojson_path)
        if shape(feature["geometry"]).intersects(envelope)
    ]


def nearest_point_m(lat, lon, points):
    best = None
    best_distance = None

    for point_lat, point_lon, payload in points:
        _, _, distance_m = _GEOD.inv(lon, lat, point_lon, point_lat)
        if best_distance is None or distance_m < best_distance:
            best_distance = distance_m
            best = payload

    if best is None:
        return None
    return best_distance, best


def polygons_sorted_by_distance_m(lat, lon, features):
    """features: Esri JSON feature dicts with geometry {"rings": [...]} (as returned by
    arcgis_public.fetch_polygon_features_near). Returns a list of (distance_m, feature)
    tuples sorted nearest-first. distance_m is 0 if the point falls inside a perimeter."""
    point = Point(lon, lat)
    results = []

    for feature in features:
        rings = (feature.get("geometry") or {}).get("rings")
        if not rings:
            continue
        polygon = shape({"type": "Polygon", "coordinates": rings})
        nearest = nearest_points(polygon, point)[0]
        _, _, distance_m = _GEOD.inv(lon, lat, nearest.x, nearest.y)
        results.append((distance_m, feature))

    results.sort(key=lambda pair: pair[0])
    return results


def bbox_with_padding(geometry_dict, pad_m):
    """Return (left, right, bottom, top) in degrees: the geometry's bbox padded by pad_m meters."""
    polygon = shape(geometry_dict)
    min_lon, min_lat, max_lon, max_lat = polygon.bounds
    center_lat = (min_lat + max_lat) / 2
    dlat = pad_m / METERS_PER_DEGREE_LAT
    dlon = pad_m / (METERS_PER_DEGREE_LAT * math.cos(math.radians(center_lat)))
    return (min_lon - dlon, max_lon + dlon, min_lat - dlat, max_lat + dlat)


def point_buffer(lat, lon, radius_m, segments=32):
    """A GeoJSON Polygon approximating a circle of radius_m meters around (lat, lon)."""
    dlat = radius_m / METERS_PER_DEGREE_LAT
    dlon = radius_m / (METERS_PER_DEGREE_LAT * math.cos(math.radians(lat)))
    ring = [
        [lon + dlon * math.cos(2 * math.pi * i / segments),
         lat + dlat * math.sin(2 * math.pi * i / segments)]
        for i in range(segments)
    ]
    return {"type": "Polygon", "coordinates": [ring + [ring[0]]]}


def polygon_area_m2(geometry_dict):
    area, _ = _GEOD.geometry_area_perimeter(shape(geometry_dict))
    return abs(area)


def acres(area_m2):
    return area_m2 / METERS_PER_ACRE


def square_feet(area_m2):
    return area_m2 / METERS_PER_SQUARE_FOOT
