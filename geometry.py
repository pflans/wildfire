import json
import math

from pyproj import Geod
from shapely.geometry import Point, shape
from shapely.ops import nearest_points, transform

_GEOD = Geod(ellps="WGS84")

METERS_PER_ACRE = 4046.8564224
METERS_PER_SQUARE_FOOT = 0.09290304
METERS_PER_DEGREE_LAT = 111_320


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


def find_feature_by_property(geojson_path, property_name, value):
    for feature in _load_features(geojson_path):
        if feature["properties"].get(property_name) == value:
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


def find_nearest_feature_within(parcel_geometry_dict, lat, lon, geojson_path):
    """Among features in geojson_path that intersect parcel_geometry_dict, return
    the one closest to (lat, lon). Returns None if none intersect."""
    parcel_polygon = shape(parcel_geometry_dict)
    point = Point(lon, lat)
    best_feature = None
    best_distance = None

    for feature in _load_features(geojson_path):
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
        feature for feature in _load_features(geojson_path)
        if shape(feature["geometry"]).intersects(envelope)
    ]


def bbox_center(geometries):
    """(lon, lat) center of the combined bounding box of one or more Polygon geometry dicts."""
    lons = []
    lats = []
    for geometry_dict in geometries:
        for ring in geometry_dict["coordinates"]:
            for lon, lat in ring:
                lons.append(lon)
                lats.append(lat)
    return (min(lons) + max(lons)) / 2, (min(lats) + max(lats)) / 2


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


def buffer_polygon_m(geometry_dict, distance_m):
    """Buffer a GeoJSON polygon outward by distance_m meters, using a local
    equirectangular approximation centered on the polygon (accurate enough at
    the scale of a single property). Returns a new Polygon geometry dict."""
    polygon = shape(geometry_dict)
    center_lon, center_lat = polygon.centroid.x, polygon.centroid.y
    lon_scale = METERS_PER_DEGREE_LAT * math.cos(math.radians(center_lat))
    lat_scale = METERS_PER_DEGREE_LAT

    to_local = lambda lon, lat: ((lon - center_lon) * lon_scale, (lat - center_lat) * lat_scale)
    to_lonlat = lambda x, y: (x / lon_scale + center_lon, y / lat_scale + center_lat)

    local_polygon = transform(to_local, polygon)
    buffered_local = local_polygon.buffer(distance_m, resolution=4).simplify(0.5, preserve_topology=True)
    buffered = transform(to_lonlat, buffered_local)
    return {"type": "Polygon", "coordinates": [list(buffered.exterior.coords)]}


def bbox_with_padding(geometry_dict, pad_m):
    """Return (left, right, bottom, top) in degrees: the geometry's bbox padded by pad_m meters."""
    polygon = shape(geometry_dict)
    min_lon, min_lat, max_lon, max_lat = polygon.bounds
    center_lat = (min_lat + max_lat) / 2
    dlat = pad_m / METERS_PER_DEGREE_LAT
    dlon = pad_m / (METERS_PER_DEGREE_LAT * math.cos(math.radians(center_lat)))
    return (min_lon - dlon, max_lon + dlon, min_lat - dlat, max_lat + dlat)


def polygon_area_m2(geometry_dict):
    area, _ = _GEOD.geometry_area_perimeter(shape(geometry_dict))
    return abs(area)


def acres(area_m2):
    return area_m2 / METERS_PER_ACRE


def square_feet(area_m2):
    return area_m2 / METERS_PER_SQUARE_FOOT
