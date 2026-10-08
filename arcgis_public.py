import requests


def point_intersects_layer(lat, lon, layer_url):
    response = requests.get(
        f"{layer_url}/query",
        params={
            "geometry": f"{lon},{lat}",
            "geometryType": "esriGeometryPoint",
            "inSR": 4326,
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": "*",
            "returnGeometry": "false",
            "f": "json",
        },
    )
    data = response.json()
    if "features" not in data:
        raise RuntimeError(f"WUI layer query failed: {data}")
    return len(data["features"]) > 0


def fetch_point_features(layer_url, where="1=1", out_fields="*"):
    response = requests.get(
        f"{layer_url}/query",
        params={
            "where": where,
            "outFields": out_fields,
            "returnGeometry": "true",
            "outSR": 4326,
            "resultRecordCount": 2000,
            "f": "json",
        },
    )
    data = response.json()
    if "features" not in data:
        raise RuntimeError(f"Point layer query failed: {data}")
    return data["features"]


def fetch_polygon_features_near(layer_url, lat, lon, radius_m, out_fields="*", result_record_count=1000):
    """Query a polygon layer for features within radius_m meters of (lat, lon),
    using the server's spatial+distance filter so we don't have to page through
    every feature nationwide (e.g. NIFC's historical fire perimeter layer)."""
    response = requests.get(
        f"{layer_url}/query",
        params={
            "geometry": f"{lon},{lat}",
            "geometryType": "esriGeometryPoint",
            "inSR": 4326,
            "spatialRel": "esriSpatialRelIntersects",
            "distance": radius_m,
            "units": "esriSRUnit_Meter",
            "outFields": out_fields,
            "returnGeometry": "true",
            "outSR": 4326,
            "resultRecordCount": result_record_count,
            "f": "json",
        },
    )
    data = response.json()
    if "features" not in data:
        raise RuntimeError(f"Polygon layer query failed: {data}")
    return data["features"]


class ImageryFetchError(RuntimeError):
    """Raised by fetch_world_imagery_crop when the export endpoint returns a non-image
    response. status_code lets callers tell transient server errors (5xx) apart from
    permanent ones such as a 400 for a bad bbox."""

    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


def fetch_geojson_features_in_bbox(layer_url, bbox, out_fields="*", result_record_count=2000):
    """Query a layer for features intersecting bbox=(left, right, bottom, top) in
    degrees (WGS84) and return them as GeoJSON features, the shape the geometry
    module works with (e.g. building footprints around a parcel). Raises if the
    server truncated the result, so callers never silently pick from a partial set."""
    left, right, bottom, top = bbox
    response = requests.get(
        f"{layer_url}/query",
        params={
            "geometry": f"{left},{bottom},{right},{top}",
            "geometryType": "esriGeometryEnvelope",
            "inSR": 4326,
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": out_fields,
            "returnGeometry": "true",
            "outSR": 4326,
            "resultRecordCount": result_record_count,
            "f": "geojson",
        },
        timeout=30,
    )
    data = response.json()
    if "features" not in data:
        raise RuntimeError(f"GeoJSON layer query failed: {data}")
    if data.get("properties", {}).get("exceededTransferLimit"):
        raise RuntimeError(f"GeoJSON layer query exceeded {result_record_count} records")
    return data["features"]


def fetch_world_imagery_crop(layer_url, bbox, size=150):
    """Fetch a top-down aerial image crop for bbox=(left, right, bottom, top) in degrees
    (WGS84) from Esri's public World Imagery service. No API key required.
    Returns raw PNG bytes (this is the one function in this file that returns an
    image instead of parsed JSON feature data).

    The image is requested in Web Mercator (imageSR=3857) so the square output keeps
    true ground proportions; in plate carree (4326) buildings at Park City's latitude
    come out stretched about 1.3x east-west."""
    left, right, bottom, top = bbox
    response = requests.get(
        f"{layer_url}/export",
        params={
            "bbox": f"{left},{bottom},{right},{top}",
            "bboxSR": 4326,
            "imageSR": 3857,
            "size": f"{size},{size}",
            "format": "png",
            "f": "image",
        },
        timeout=60,
    )
    content_type = response.headers.get("Content-Type", "")
    if not content_type.startswith("image/"):
        raise ImageryFetchError(
            f"Failed to fetch aerial imagery (status {response.status_code}): {response.text[:200]}",
            status_code=response.status_code,
        )
    return response.content
