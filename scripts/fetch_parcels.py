"""Download the Summit County parcels GeoJSON that report generation reads (PARCELS_GEOJSON_PATH).

The file is too large to commit, so a fresh checkout or container has no copy. This pages
through UGRC's public Parcels_Summit layer, the source of the original download, and writes
the same FeatureCollection. It does nothing when the file already exists, unless --force.

    python scripts/fetch_parcels.py /data/parcels/Parcels_Summit_County.geojson
"""
import argparse
import json
import os
import sys

import requests

PARCELS_LAYER_URL = (
    "https://services1.arcgis.com/99lidPhWCzftIe9K/arcgis/rest/services/Parcels_Summit/FeatureServer/0"
)
PAGE_SIZE = 2000


def fetch_parcels(layer_url=PARCELS_LAYER_URL, page_size=PAGE_SIZE, session=requests):
    """Return every feature of the layer as GeoJSON features (WGS84), in OBJECTID order."""
    features = []
    while True:
        response = session.get(
            f"{layer_url}/query",
            params={
                "where": "1=1",
                "outFields": "*",
                "returnGeometry": "true",
                "outSR": 4326,
                "orderByFields": "OBJECTID",
                "resultOffset": len(features),
                "resultRecordCount": page_size,
                "f": "geojson",
            },
            timeout=120,
        )
        response.raise_for_status()
        data = response.json()
        if "features" not in data:
            raise RuntimeError(f"Parcels query failed: {data}")
        features.extend(data["features"])
        exceeded = data.get("exceededTransferLimit") or data.get("properties", {}).get(
            "exceededTransferLimit")
        if not data["features"] or not exceeded:
            return features


def write_parcels(path, features):
    """Write the FeatureCollection atomically, so a failed run never leaves a partial file."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w") as f:
        json.dump({
            "type": "FeatureCollection",
            "crs": {"type": "name", "properties": {"name": "EPSG:4326"}},
            "features": features,
        }, f)
    os.replace(tmp, path)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Download the Summit County parcels GeoJSON.")
    parser.add_argument("output", help="Where to write the GeoJSON (PARCELS_GEOJSON_PATH)")
    parser.add_argument("--force", action="store_true", help="Download even if the file exists")
    parser.add_argument("--layer-url", default=PARCELS_LAYER_URL)
    args = parser.parse_args(argv)

    if os.path.exists(args.output) and not args.force:
        print(f"{args.output} already exists; skipping download")
        return 0
    features = fetch_parcels(args.layer_url)
    if not features:
        print("the parcels layer returned no features", file=sys.stderr)
        return 1
    write_parcels(args.output, features)
    print(f"wrote {len(features)} parcels to {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
