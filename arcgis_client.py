import requests

import config


class NotConfiguredError(RuntimeError):
    """No WILDWOODRISK_API_KEY and no WILDWOODRISK_CLIENT_ID/SECRET."""


def wildwood_token(client):
    """A token for the WildwoodRisk ArcGIS org, which holds every layer the app reads: the
    API key when set, else a client credentials token from client.get_access_token (this
    module, or the fake a test injects). Raises NotConfiguredError."""
    if config.WILDWOODRISK_API_KEY:
        return config.WILDWOODRISK_API_KEY
    if not (config.WILDWOODRISK_CLIENT_ID and config.WILDWOODRISK_CLIENT_SECRET):
        raise NotConfiguredError(
            "WILDWOODRISK_API_KEY or WILDWOODRISK_CLIENT_ID/SECRET are not configured.")
    return client.get_access_token(config.WILDWOODRISK_CLIENT_ID, config.WILDWOODRISK_CLIENT_SECRET)


def get_access_token(client_id, client_secret):
    response = requests.post(
        config.ARCGIS_TOKEN_URL,
        data={
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
            "f": "json",
        },
    )
    data = response.json()
    if "access_token" not in data:
        raise RuntimeError(f"Failed to get ArcGIS access token: {data}")
    return data["access_token"]


def fetch_layer_info(token, layer_url):
    """The layer's metadata (name, type, geometryType, fields, ...)."""
    response = requests.get(layer_url, params={"f": "json", "token": token})
    data = response.json()
    if "error" in data:
        raise RuntimeError(f"Layer lookup failed: {data['error']}")
    return data


def fetch_org_id(token):
    """The id of the org the token signs in to. An app (client credentials) token gets the
    public portal, with the app's org under appInfo instead of a top-level id."""
    response = requests.get(f"{config.ARCGIS_SHARING_URL}/portals/self",
                            params={"f": "json", "token": token})
    data = response.json()
    org_id = data.get("id") or (data.get("appInfo") or {}).get("orgId")
    if not org_id:
        raise RuntimeError(f"Org lookup failed: {data.get('error') or 'no org id in portals/self'}")
    return org_id


def search_items(token, query, page_size=100):
    """Every item matching an ArcGIS content search query, following nextStart."""
    items = []
    start = 1
    while start > 0:
        response = requests.get(
            f"{config.ARCGIS_SHARING_URL}/search",
            params={"q": query, "num": page_size, "start": start, "f": "json", "token": token},
        )
        data = response.json()
        if "results" not in data:
            raise RuntimeError(f"Content search failed: {data}")
        items.extend(data["results"])
        start = data.get("nextStart", -1)
    return items


def fetch_service_layers(token, service_url):
    """The layers of a feature service with their metadata, fields included (one request)."""
    response = requests.get(f"{service_url}/layers", params={"f": "json", "token": token})
    data = response.json()
    if "layers" not in data:
        raise RuntimeError(f"Service lookup failed: {data}")
    return data["layers"]


def fetch_all_features(token, layer_url, page_size=1000, max_records=None, where="1=1"):
    features = []
    object_id_field = None
    offset = 0

    while True:
        request_count = page_size
        if max_records is not None:
            request_count = min(page_size, max_records - len(features))

        response = requests.get(
            f"{layer_url}/query",
            params={
                "where": where,
                "outFields": "*",
                "f": "json",
                "outSR": 4326,
                "returnGeometry": "true",
                "token": token,
                "resultOffset": offset,
                "resultRecordCount": request_count,
            },
        )
        page = response.json()
        if "error" in page:
            raise RuntimeError(f"Feature layer query failed: {page['error']}")
        if "features" not in page:
            raise RuntimeError(f"Feature layer query failed: {page}")
        object_id_field = page.get("objectIdFieldName", object_id_field)
        page_features = page["features"]
        features.extend(page_features)

        if max_records is not None and len(features) >= max_records:
            features = features[:max_records]
            break
        if not page.get("exceededTransferLimit"):
            break
        offset += len(page_features)

    return {"objectIdFieldName": object_id_field, "features": features}


def fetch_features_in_bbox(token, layer_url, bbox, out_fields="*"):
    """Query a layer for features intersecting bbox=(left, right, bottom, top) in degrees
    (WGS84). Returns GeoJSON features (geometry in GeoJSON, attributes under "properties")."""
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
            "f": "geojson",
            "token": token,
        },
    )
    data = response.json()
    if "features" not in data:
        raise RuntimeError(f"Layer query failed: {data}")
    return data["features"]


def fetch_attachment_infos(token, layer_url, object_id):
    response = requests.get(
        f"{layer_url}/{object_id}/attachments",
        params={"f": "json", "token": token},
    )
    data = response.json()
    if "attachmentInfos" not in data:
        raise RuntimeError(f"Attachment lookup failed: {data}")
    return data["attachmentInfos"]


def fetch_attachment(token, layer_url, object_id, attachment_id):
    response = requests.get(
        f"{layer_url}/{object_id}/attachments/{attachment_id}",
        params={"token": token},
    )
    content_type = response.headers.get("Content-Type", "")
    if not content_type.startswith("image/"):
        raise RuntimeError(f"Failed to fetch attachment (status {response.status_code}): {response.text[:200]}")
    return response.content
