import base64
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import arcgis_client
import arcgis_public
import config
import geometry
from app import app

FOOTPRINT_PAD_M = 5
THUMBNAIL_SIZE = 150


def _building_id_sort_key(building_id):
    """Sort BuildingIDs like '2-1', '2-23', '1-13' numerically by (phase, unit) so
    phases group together and units within a phase sort 1, 2, ..., 23 instead of
    lexicographically (which would put '2-10' before '2-2'). Anything that doesn't
    match the phase-unit pattern sorts after everything that does."""
    parts = (building_id or "").split("-", 1)
    try:
        return (0, int(parts[0]), int(parts[1]))
    except (ValueError, IndexError):
        return (1, 0, building_id or "")


def _build_row(feature):
    attrs = feature.get("attributes") or {}
    ut_add_pt_id = attrs.get("UTAddPtID") or ""
    address = ut_add_pt_id.split("|", 1)[1].strip() if "|" in ut_add_pt_id else ut_add_pt_id.strip()

    row = {
        "address": address,
        "building_id": attrs.get("BuildingID"),
        "parcel_id": attrs.get("ParcelID"),
        "status": attrs.get("Status"),
        "assessor": attrs.get("assessor"),
        "assess_date": attrs.get("assess_date"),
        "risk_rate": attrs.get("risk_rate"),
        "thumbnail_data_uri": None,
    }

    # Every property must appear as a row, always — even if geometry is missing/null, or
    # parcel/building resolution itself raises (a malformed geometry, a missing key, a
    # file error), not just when a lookup cleanly returns None. `row` is already fully
    # built from attrs above (using .get() throughout, never a bare subscript), so
    # wrapping everything else in one try guarantees this function never raises.
    try:
        lat, lon = feature["geometry"]["y"], feature["geometry"]["x"]

        parcel = geometry.find_feature_by_property(config.PARCELS_GEOJSON_PATH, "PARCEL_ID", attrs.get("ParcelID"))
        if parcel is None:
            parcel = geometry.find_containing_feature(lat, lon, config.PARCELS_GEOJSON_PATH)
        if parcel is None:
            return row

        building = geometry.find_nearest_feature_within(
            parcel["geometry"], lat, lon, config.EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH
        )
        if building is None:
            building = geometry.find_largest_feature_within(
                parcel["geometry"], config.EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH
            )
        if building is None:
            return row

        bbox = geometry.bbox_with_padding(building["geometry"], pad_m=FOOTPRINT_PAD_M)
        image_bytes = arcgis_public.fetch_world_imagery_crop(
            config.WORLD_IMAGERY_LAYER_URL, bbox, size=THUMBNAIL_SIZE
        )
        row["thumbnail_data_uri"] = "data:image/png;base64," + base64.b64encode(image_bytes).decode("ascii")
    except Exception as exc:
        print(f"BuildingID {row['building_id']}: footprint/imagery resolution failed: {exc}")

    return row


def generate_summary(output_path="export/eagle_cove_summary.html"):
    token = arcgis_client.get_access_token(config.WILDWOODRISK_CLIENT_ID, config.WILDWOODRISK_CLIENT_SECRET)
    result = arcgis_client.fetch_all_features(token, config.EAGLE_COVE_HA_LAYER_URL, where="1=1")
    features = result["features"]

    rows = []
    for i, feature in enumerate(features, 1):
        row = _build_row(feature)
        rows.append(row)
        status = "with thumbnail" if row["thumbnail_data_uri"] else "no thumbnail"
        print(f"[{i}/{len(features)}] BuildingID {row['building_id']} ({status})")

    rows.sort(key=lambda r: _building_id_sort_key(r["building_id"]))

    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    with app.app_context():
        from flask import render_template
        html = render_template("eagle_cove_summary.html", rows=rows)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)

    print(f"\nWrote {len(rows)} rows to {output_path}")


def main():
    generate_summary()


if __name__ == "__main__":
    main()
