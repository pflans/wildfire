import json

from pyproj import Geod
from shapely.geometry import Point, shape
from shapely.ops import nearest_points

_GEOD = Geod(ellps="WGS84")

METERS_PER_ACRE = 4046.8564224
METERS_PER_SQUARE_FOOT = 0.09290304


def _load_features(geojson_path):
    with open(geojson_path) as f:
        return json.load(f)["features"]


def _bbox_contains(geometry_dict, lon, lat):
    if geometry_dict.get("type") != "Polygon":
        return True
    exterior_ring = geometry_dict["coordinates"][0]
    lons = [pt[0] for pt in exterior_ring]
    lats = [pt[1] for pt in exterior_ring]
    return min(lons) <= lon <= max(lons) and min(lats) <= lat <= max(lats)


def find_containing_feature(lat, lon, geojson_path):
    point = Point(lon, lat)
    for feature in _load_features(geojson_path):
        if not _bbox_contains(feature["geometry"], lon, lat):
            continue
        if shape(feature["geometry"]).contains(point):
            return feature
    return None


def find_nearest_feature(lat, lon, geojson_path, max_distance_m=25):
    point = Point(lon, lat)
    best_feature = None
    best_distance = None

    for feature in _load_features(geojson_path):
        polygon = shape(feature["geometry"])
        nearest = nearest_points(polygon, point)[0]
        _, _, distance_m = _GEOD.inv(lon, lat, nearest.x, nearest.y)
        if best_distance is None or distance_m < best_distance:
            best_distance = distance_m
            best_feature = feature

    if best_feature is not None and best_distance <= max_distance_m:
        return best_feature
    return None


def find_largest_feature_within(parcel_geometry_dict, geojson_path):
    parcel_polygon = shape(parcel_geometry_dict)
    best_feature = None
    best_area = None

    for feature in _load_features(geojson_path):
        candidate = shape(feature["geometry"])
        if not parcel_polygon.intersects(candidate):
            continue
        area, _ = _GEOD.geometry_area_perimeter(candidate)
        area = abs(area)
        if best_area is None or area > best_area:
            best_area = area
            best_feature = feature

    return best_feature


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


def polygon_area_m2(geometry_dict):
    area, _ = _GEOD.geometry_area_perimeter(shape(geometry_dict))
    return abs(area)


def acres(area_m2):
    return area_m2 / METERS_PER_ACRE


def square_feet(area_m2):
    return area_m2 / METERS_PER_SQUARE_FOOT
