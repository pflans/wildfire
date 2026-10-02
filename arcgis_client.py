import requests

import config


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
        object_id_field = page.get("objectIdFieldName", object_id_field)
        page_features = page.get("features", [])
        features.extend(page_features)

        if max_records is not None and len(features) >= max_records:
            features = features[:max_records]
            break
        if not page.get("exceededTransferLimit"):
            break
        offset += len(page_features)

    return {"objectIdFieldName": object_id_field, "features": features}
