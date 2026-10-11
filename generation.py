"""Job handlers run by the worker (worker.py). Flask-free; never imports `app`.

regenerate_report re-computes a report's data and images into a staging directory and
publishes them as the next version. The parcel/building lookup is copied from
app.generate_report (the legacy route stays untouched; a follow-up should retire it).
Saved overrides are keyed on the report and are never read or changed here.
"""
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

import arcgis_client
import arcgis_public
import config
import db
import elevation
import geometry
import locations_of_concern
import mapping
import report_builder
import storage
import streetview


class GenerationError(Exception):
    """A permanent failure with a user-facing message (not retried)."""


class TransientError(Exception):
    """A failure worth retrying."""


@dataclass
class JobContext:
    db_path: str
    storage_root: str
    staging: str
    progress: Callable[[str, int, int], None]
    actor: str = "system:worker"


def _resync(objectid, ctx):
    token = arcgis_client.get_access_token(config.ARCGIS_CLIENT_ID, config.ARCGIS_CLIENT_SECRET)
    result = arcgis_client.fetch_all_features(
        token, config.ARCGIS_FEATURE_LAYER_URL, max_records=1, where=f"OBJECTID={int(objectid)}"
    )
    id_field = result["objectIdFieldName"]
    matches = [f for f in result["features"] if f["attributes"].get(id_field) == int(objectid)]
    if len(result["features"]) != 1 or len(matches) != 1:
        raise GenerationError(
            f"ArcGIS did not return exactly one feature with {id_field}={objectid} "
            f"(got {len(result['features'])} feature(s), {len(matches)} matching)."
        )
    synced_at = datetime.now(timezone.utc).isoformat()
    db.upsert_features(ctx.db_path, result["objectIdFieldName"], result["features"], synced_at)


def _locate(objectid, ctx):
    """Returns (lat, lon, parcel, building, notes). Copied from app.generate_report."""
    rows = db.list_features(ctx.db_path, objectid=objectid)
    if not rows:
        raise GenerationError(
            f"No synced ArcGIS feature for objectid {objectid}; regenerate with resync=true."
        )
    lat, lon = rows[0]["lat"], rows[0]["lon"]
    notes = []

    parcel = geometry.find_containing_feature(lat, lon, config.PARCELS_GEOJSON_PATH)
    if parcel is None:
        parcel = geometry.find_nearest_feature(lat, lon, config.PARCELS_GEOJSON_PATH)
    if parcel is None:
        raise GenerationError("Could not find a parcel for this property.")

    building = None
    try:
        footprints = arcgis_public.fetch_geojson_features_in_bbox(
            config.BUILDING_FOOTPRINTS_LAYER_URL,
            geometry.bbox_with_padding(parcel["geometry"], pad_m=0),
        )
        building = geometry.find_largest_feature_within(parcel["geometry"], features=footprints)
    except Exception as exc:
        notes.append(f"building footprint service lookup failed: {exc}")
    if building is None:
        building = geometry.find_largest_feature_within(
            parcel["geometry"], config.BUILDING_FOOTPRINTS_PATH
        )
        if building is not None:
            notes.append("building footprint from local extract")
    if building is None:
        notes.append("no building footprint found")
    return lat, lon, parcel, building, notes


def regenerate_report(job, ctx):
    """Handler for 'regenerate_report' jobs. Returns the new version number."""
    payload = json.loads(job["payload_json"] or "{}")
    resync = bool(payload.get("resync"))
    total = 4 if resync else 3
    step = 0

    conn = db.get_connection(ctx.db_path)
    try:
        report = conn.execute(
            "SELECT id, objectid FROM reports WHERE id = ?", (job["report_id"],)
        ).fetchone()
    finally:
        conn.close()
    if report is None:
        raise GenerationError(f"Report {job['report_id']} not found.")
    objectid = report["objectid"]

    if resync:
        ctx.progress("resync", step, total)
        _resync(objectid, ctx)
        step += 1

    ctx.progress("locate", step, total)
    lat, lon, parcel, building, notes = _locate(objectid, ctx)
    step += 1

    ctx.progress("compute", step, total)
    computed = report_builder.compute_report(
        lat, lon, parcel["geometry"], building["geometry"] if building else None,
        os.path.join(ctx.staging, "images"),
        geometry=geometry, mapping=mapping, elevation=elevation,
        streetview=streetview, arcgis_public=arcgis_public,
        locations_of_concern=locations_of_concern,
    )
    notes.extend(n for n in computed["notes"] if n != "no building footprint found")
    step += 1

    ctx.progress("save", step, total)
    data = {
        "parcel_acres": computed["parcel_acres"],
        "building_sqft": computed["building_sqft"],
        "map_image_path": computed["map_image_path"] or None,
        "streetview_image_path": computed["streetview_image_path"] or None,
        "streetview_status": computed["streetview_status"],
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "in_wui_zone": computed["in_wui_zone"],
        "fire_station_distance_mi": computed["fire_station_distance_mi"],
        "fire_station_name": computed["fire_station_name"],
        "historical_fires_json": (
            json.dumps(computed["historical_fires"]) if computed["historical_fires"] else None
        ),
        "site_slope_building_deg": computed["site_slope_building_deg"],
        "site_slope_parcel_deg": computed["site_slope_parcel_deg"],
        "locations_of_concern_json": (
            json.dumps(computed["locations_of_concern"])
            if computed["locations_of_concern"] else None
        ),
    }
    return db.complete_regeneration(
        ctx.db_path, job["id"], job["worker_id"], objectid, data,
        finalize_storage=lambda version: storage.promote(
            ctx.storage_root, ctx.staging, job["report_id"], version
        ),
        notes=notes, actor=ctx.actor,
    )


HANDLERS = {"regenerate_report": regenerate_report}
