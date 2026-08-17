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
