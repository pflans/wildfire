import base64
import os
import sys
import time
from collections import Counter

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import arcgis_client
import arcgis_public
import config
import geometry
import report_builder
from app import app
from arcgis_public import ImageryFetchError

FOOTPRINT_PAD_M = 5
THUMBNAIL_SIZE = 150
IMAGERY_RETRY_ATTEMPTS = 2
IMAGERY_RETRY_DELAY_S = 1.0


def _is_transient_imagery_error(exc):
    """Only network-level failures and 5xx responses are worth retrying. Anything else
    (a 400 for a bad bbox, a TypeError from a malformed bbox) fails the same way every
    time, so retrying it just wastes requests and sleep."""
    if isinstance(exc, (requests.ConnectionError, requests.Timeout)):
        return True
    if isinstance(exc, ImageryFetchError):
        return exc.status_code is not None and exc.status_code >= 500
    return False


def _fetch_world_imagery_with_retry(bbox):
    """The World Imagery export endpoint occasionally returns a transient 500 for a
    request that succeeds moments later on retry (confirmed empirically). Retry a
    couple of times on transient errors before giving up."""
    for attempt in range(IMAGERY_RETRY_ATTEMPTS + 1):
        try:
            return arcgis_public.fetch_world_imagery_crop(config.WORLD_IMAGERY_LAYER_URL, bbox, size=THUMBNAIL_SIZE)
        except Exception as exc:
            if attempt == IMAGERY_RETRY_ATTEMPTS or not _is_transient_imagery_error(exc):
                raise
            time.sleep(IMAGERY_RETRY_DELAY_S)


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


def _fetch_related_counts(token):
    """Count the features in each of config.EAGLE_COVE_RELATED_LAYERS per BuildingID.
    Returns {label: Counter of BuildingID -> count}. A layer whose query fails maps to
    None instead, so the sheet can show it as unavailable rather than as zero."""
    counts = {}
    for label, layer_url in config.EAGLE_COVE_RELATED_LAYERS:
        try:
            features = arcgis_client.fetch_all_features(token, layer_url, where="1=1")["features"]
        except Exception as exc:
            print(f"{label}: related layer query failed: {exc}")
            counts[label] = None
            continue
        counts[label] = Counter(
            building_id
            for building_id in (
                ((feature.get("attributes") or {}).get("BuildingID") or "").strip()
                for feature in features
            )
            if building_id
        )
    return counts


def _feature_point(feature):
    """Return (lat, lon) for an ArcGIS point feature, or None when the geometry is
    missing or null."""
    geom = feature.get("geometry") or {}
    lat, lon = geom.get("y"), geom.get("x")
    if lat is None or lon is None:
        return None
    return lat, lon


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
        "assess_date": report_builder._format_value("assess_date", attrs.get("assess_date")),
        "risk_rate": attrs.get("risk_rate"),
        "thumbnail_data_uri": None,
        "thumbnail_note": None,
    }

    # Every property must appear as a row, always — even if geometry is missing/null, or
    # parcel/building resolution itself raises (a malformed geometry, a missing key, a
    # file error), not just when a lookup cleanly returns None. `row` is already fully
    # built from attrs above (using .get() throughout, never a bare subscript), so
    # wrapping everything else in one try guarantees this function never raises.
    try:
        # Only the point-in-polygon and nearest-building steps need the point, so a
        # null geometry must not stop the ParcelID match from producing a thumbnail.
        point = _feature_point(feature)
        parcel_id = (attrs.get("ParcelID") or "").strip()

        parcel = None
        if parcel_id:
            parcel = geometry.find_feature_by_property(config.PARCELS_GEOJSON_PATH, "PARCEL_ID", parcel_id)
        if parcel is None and point is not None:
            parcel = geometry.find_containing_feature(*point, config.PARCELS_GEOJSON_PATH)
        if parcel is None:
            row["thumbnail_note"] = "No parcel found"
            return row

        building = None
        if point is not None:
            building = geometry.find_nearest_feature_within(
                parcel["geometry"], *point, config.EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH
            )

        if building is not None:
            bbox = geometry.bbox_with_padding(building["geometry"], pad_m=FOOTPRINT_PAD_M)
        else:
            # No footprint for this building in the Microsoft dataset we extracted from
            # (a real gap in that source data, not a lookup bug), or no point to pick the
            # nearest one with -- fall back to an aerial crop of the parcel itself so the
            # row still shows some site context instead of nothing.
            bbox = geometry.bbox_with_padding(parcel["geometry"], pad_m=FOOTPRINT_PAD_M)

        image_bytes = _fetch_world_imagery_with_retry(bbox)
        row["thumbnail_data_uri"] = "data:image/png;base64," + base64.b64encode(image_bytes).decode("ascii")
    except Exception as exc:
        row["thumbnail_note"] = "Imagery unavailable"
        print(f"BuildingID {row['building_id']}: footprint/imagery resolution failed: {exc}")

    return row


def generate_summary(output_path="export/eagle_cove_summary.html"):
    token = arcgis_client.get_access_token(config.WILDWOODRISK_CLIENT_ID, config.WILDWOODRISK_CLIENT_SECRET)
    result = arcgis_client.fetch_all_features(token, config.EAGLE_COVE_HA_LAYER_URL, where="1=1")
    features = result["features"]
    related_counts = _fetch_related_counts(token)

    rows = []
    for i, feature in enumerate(features, 1):
        row = _build_row(feature)
        building_id = (row["building_id"] or "").strip()
        row["related_counts"] = [
            None if layer_counts is None else layer_counts[building_id]
            for layer_counts in related_counts.values()
        ]
        rows.append(row)
        status = "with thumbnail" if row["thumbnail_data_uri"] else "no thumbnail"
        print(f"[{i}/{len(features)}] BuildingID {row['building_id']} ({status})")

    rows.sort(key=lambda r: _building_id_sort_key(r["building_id"]))

    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    with app.app_context():
        from flask import render_template
        html = render_template(
            "eagle_cove_summary.html", rows=rows, related_labels=list(related_counts),
        )
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)

    print(f"\nWrote {len(rows)} rows to {output_path}")


def main():
    generate_summary()


if __name__ == "__main__":
    main()
