import math

import requests

METADATA_URL = "https://maps.googleapis.com/maps/api/streetview/metadata"
IMAGE_URL = "https://maps.googleapis.com/maps/api/streetview"


def get_metadata(lat, lon, api_key):
    response = requests.get(
        METADATA_URL,
        params={"location": f"{lat},{lon}", "key": api_key},
    )
    return response.json()


def compute_heading(from_lat, from_lon, to_lat, to_lon):
    lat1 = math.radians(from_lat)
    lat2 = math.radians(to_lat)
    delta_lon = math.radians(to_lon - from_lon)

    x = math.sin(delta_lon) * math.cos(lat2)
    y = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(delta_lon)
    bearing = math.degrees(math.atan2(x, y))
    return (bearing + 360) % 360


def fetch_streetview_image(lat, lon, api_key, size="640x400", fov=80):
    metadata = get_metadata(lat, lon, api_key)
    status = metadata.get("status", "UNKNOWN")
    if status != "OK":
        return None, status

    pano_location = metadata["location"]
    heading = compute_heading(pano_location["lat"], pano_location["lng"], lat, lon)

    response = requests.get(
        IMAGE_URL,
        params={
            "location": f"{lat},{lon}",
            "size": size,
            "heading": heading,
            "fov": fov,
            "key": api_key,
            "return_error_code": "true",
        },
    )
    return response.content, "OK"
