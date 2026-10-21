"""Job handlers run by the worker (worker.py). Flask-free; never imports `app`.

regenerate_report re-computes a report's data and images into a staging directory and
publishes them as the next version. Saved overrides are keyed on the report and are never
changed here; db.complete_regeneration snapshots them into the new version (#89), and copies
an uploaded cover image into it (#114). The report's map settings pick the layers drawn on
the map, and the version records them (#133).

sync_batch_source imports the batch's source layer, an Eagle Cove-schema layer, into the batch
(features stored under negative objectids, see db.layer_objectid); batch_summary lives in
summary_sheet.

ai_edit runs the AI edit of a report's findings and notes (#170); it is queued on a report's
first version and afterwards only on request. ai_summary writes the report's summary text
(#171); the first one is queued when an edit is first accepted, later ones only on request.
"""
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

import anthropic

import ai_client
import ai_edit
import ai_inputs
import ai_prompts
import ai_summary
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
import summary_sheet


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
    actor: str = db.WORKER_ACTOR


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


def _locate_default(objectid, ctx):
    """Returns (lat, lon, parcel, building, notes): the parcel containing the point (else the
    nearest within 25 m, with a note, else None) from any county parcel file, and the largest footprint on it from the footprint service (else the
    local extract). With no parcel, the footprint nearest the point within
    geometry.NO_PARCEL_BUFFER_M is used instead."""
    rows = db.list_features(ctx.db_path, objectid=objectid)
    if not rows:
        raise GenerationError(
            f"No synced ArcGIS feature for objectid {objectid}; regenerate with resync=true."
        )
    lat, lon = rows[0]["lat"], rows[0]["lon"]
    notes = []

    parcel = geometry.find_containing_feature(lat, lon, config.PARCELS_GEOJSON_PATHS)
    if parcel is None:
        parcel = geometry.find_nearest_feature(lat, lon, config.PARCELS_GEOJSON_PATHS)
        if parcel is not None:
            notes.append("parcel: nearest parcel fallback")
    if parcel is None:
        notes.append("no parcel found")
        area = geometry.point_buffer(lat, lon, geometry.NO_PARCEL_BUFFER_M)
        pick = lambda **source: geometry.find_nearest_feature_within(area, lat, lon, **source)
    else:
        area = parcel["geometry"]
        pick = lambda **source: geometry.find_largest_feature_within(area, **source)

    building = None
    try:
        footprints = arcgis_public.fetch_geojson_features_in_bbox(
            config.BUILDING_FOOTPRINTS_LAYER_URL, geometry.bbox_with_padding(area, pad_m=0),
        )
        building = pick(features=footprints)
    except Exception as exc:
        notes.append(f"building footprint service lookup failed: {exc}")
    if building is None:
        building = pick(geojson_path=config.BUILDING_FOOTPRINTS_PATH)
        if building is not None:
            notes.append("building footprint from local extract")
    if building is None:
        notes.append("no building footprint found")
    return lat, lon, parcel, building, notes


def locate_eagle_cove(attrs, lat, lon):
    """Returns (parcel, building, notes) for an Eagle Cove feature: the parcel from
    report_builder.find_eagle_cove_parcel (None if not found), and the footprint nearest the
    point within the parcel, else within geometry.NO_PARCEL_BUFFER_M of the point, from the
    local Eagle Cove extract, else from the footprint service. Also used by
    scripts/generate_eagle_cove_reports.py."""
    notes = []
    parcel, parcel_note = report_builder.find_eagle_cove_parcel(
        attrs.get("ParcelID"), (lat, lon), geometry=geometry
    )
    if parcel is None:
        parcel_id = (attrs.get("ParcelID") or "").strip()
        notes.append(f"no parcel found for ParcelID={parcel_id!r}" if parcel_id else "no parcel found")
        area = geometry.point_buffer(lat, lon, geometry.NO_PARCEL_BUFFER_M)
    else:
        area = parcel["geometry"]
    if parcel_note:
        notes.append(parcel_note)

    building = geometry.find_nearest_feature_within(
        area, lat, lon, config.EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH
    )
    if building is None:
        # The local extract only covers Eagle Cove; other layers (Deer Crest, #128) use the
        # statewide footprint service.
        try:
            footprints = arcgis_public.fetch_geojson_features_in_bbox(
                config.BUILDING_FOOTPRINTS_LAYER_URL, geometry.bbox_with_padding(area, pad_m=0),
            )
            building = geometry.find_nearest_feature_within(area, lat, lon, features=footprints)
        except Exception as exc:
            notes.append(f"building footprint service lookup failed: {exc}")
        if building is not None:
            notes.append("building footprint from the footprint service")
    if building is None:
        notes.append("no building footprint found")
    return parcel, building, notes


def _locate_eagle_cove(objectid, ctx):
    """Returns (lat, lon, parcel, building, notes) for a synced Eagle Cove feature."""
    rows = db.list_features(ctx.db_path, objectid=objectid)
    if not rows:
        raise GenerationError(
            f"No synced Eagle Cove feature for objectid {objectid}; "
            "run POST /batches/{id}/sync."
        )
    lat, lon = rows[0]["lat"], rows[0]["lon"]
    if lat is None or lon is None:
        raise GenerationError(f"Eagle Cove feature {objectid} has no point geometry.")
    parcel, building, notes = locate_eagle_cove(json.loads(rows[0]["attributes"]), lat, lon)
    return lat, lon, parcel, building, notes


def _locate(objectid, ctx):
    """Dispatch on the property's source namespace (negative objectids are Eagle Cove)."""
    if db.source_of(objectid) == db.EAGLE_COVE_SOURCE:
        return _locate_eagle_cove(objectid, ctx)
    return _locate_default(objectid, ctx)


def version_data(computed):
    """The report_versions columns for a report_builder.compute_report result."""
    return {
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
    map_settings = db.effective_map_settings(db.get_map_settings(ctx.db_path, job["report_id"]))

    if resync:
        ctx.progress("resync", step, total)
        _resync(objectid, ctx)
        step += 1

    ctx.progress("locate", step, total)
    lat, lon, parcel, building, notes = _locate(objectid, ctx)
    step += 1

    ctx.progress("compute", step, total)
    computed = report_builder.compute_report(
        lat, lon, parcel["geometry"] if parcel else None,
        building["geometry"] if building else None,
        os.path.join(ctx.staging, "images"),
        geometry=geometry, mapping=mapping, elevation=elevation,
        streetview=streetview, arcgis_public=arcgis_public,
        locations_of_concern=locations_of_concern, map_settings=map_settings,
    )
    notes.extend(n for n in computed["notes"] if n != "no building footprint found")
    step += 1

    ctx.progress("save", step, total)
    data = version_data(computed)
    return db.complete_regeneration(
        ctx.db_path, job["id"], job["worker_id"], objectid, data,
        finalize_storage=lambda version: storage.promote(
            ctx.storage_root, ctx.staging, job["report_id"], version
        ),
        notes=notes, actor=ctx.actor,
        stage_cover=lambda upload: storage.stage_cover(ctx.storage_root, ctx.staging, upload),
        map_settings=map_settings, queue_ai_edit=config.AI_ENABLED,
    )


def _run_ai(job, ctx, function, payload, check, accept=None):
    """Run an AI function on payload and save the result. Without force, a result for the
    same input is kept (no API call). A response that fails `check(payload, output)` fails the
    job and saves nothing."""
    force = bool(json.loads(job["payload_json"] or "{}").get("force"))
    input_hash = ai_inputs.input_hash(payload)
    version = ai_prompts.latest_version()
    latest = db.latest_ai_result(ctx.db_path, job["report_id"], function, version,
                                 config.AI_MODEL)
    if not force and latest is not None and latest["input_hash"] == input_hash:
        return db.complete_ai_job(ctx.db_path, job["id"], job["worker_id"], function,
                                  latest["id"], input_hash)

    ctx.progress(function, 1, 2)
    try:
        result = ai_client.run(function, payload, version=version)
        check(payload, result.output)
    except (ai_client.AIDisabledError, ai_client.AIInputError, ai_client.AIResponseError) as exc:
        raise GenerationError(str(exc)) from exc
    except anthropic.APIConnectionError as exc:
        raise TransientError(str(exc)) from exc
    except anthropic.APIStatusError as exc:
        # The SDK has already retried 429, 5xx and overloaded; the worker retries them later.
        if exc.status_code == 429 or exc.status_code >= 500:
            raise TransientError(str(exc)) from exc
        raise GenerationError(str(exc)) from exc
    return db.complete_ai_job(ctx.db_path, job["id"], job["worker_id"], function, result,
                              input_hash, accept=accept)


def ai_edit_report(job, ctx):
    """Handler for 'ai_edit' jobs: polish the current version's findings and notes and save
    the result for review. Checks: schema, items and notes sent, blank fields, numbers."""
    ctx.progress("input", 0, 2)
    payload = ai_edit.current_input(ctx.db_path, job["report_id"])

    def check(payload, output):
        ai_edit.check_round_trip(payload, output)
        ai_edit.check_facts(payload, output)

    return _run_ai(job, ctx, ai_edit.FUNCTION, payload, check)


def ai_summary_report(job, ctx):
    """Handler for 'ai_summary' jobs: write the Overall Risk and Conclusion text from the
    accepted findings and notes, and show it in the report at once. Checks: schema, the
    rating band echo, the conclusion's opening sentence and numbers."""
    ctx.progress("input", 0, 2)
    payload = ai_summary.current_input(ctx.db_path, job["report_id"])
    if payload["rating"]["band"] == "Not Determinable":
        # The report data has no limitation or observed band for the prompt to use.
        raise GenerationError("A Not Determinable report has no AI summary.")
    return _run_ai(job, ctx, ai_summary.FUNCTION, payload, ai_summary.check_output,
                   accept=ai_summary.output_fields)


def sync_batch_source(job, ctx):
    """Handler for 'sync_batch_source' jobs: import the batch's source layer into the batch."""
    payload = json.loads(job["payload_json"] or "{}")
    layer = db.get_batch_source_layer(ctx.db_path, job["batch_id"])
    if layer is None:
        raise GenerationError(f"Batch {job['batch_id']} has no source layer.")

    ctx.progress("fetch", 0, 2)
    if not (config.WILDWOODRISK_API_KEY
            or (config.WILDWOODRISK_CLIENT_ID and config.WILDWOODRISK_CLIENT_SECRET)):
        raise GenerationError(
            "WILDWOODRISK_API_KEY or WILDWOODRISK_CLIENT_ID/SECRET are not configured.")
    token = config.WILDWOODRISK_API_KEY or arcgis_client.get_access_token(
        config.WILDWOODRISK_CLIENT_ID, config.WILDWOODRISK_CLIENT_SECRET
    )
    result = arcgis_client.fetch_all_features(
        token, layer[1], where=payload.get("where") or "1=1"
    )
    id_field = result.get("objectIdFieldName") or "OBJECTID"

    ctx.progress("import", 1, 2)
    return db.complete_batch_sync(
        ctx.db_path, job["id"], job["worker_id"], job["batch_id"], result["features"], id_field,
        datetime.now(timezone.utc).isoformat(), actor=ctx.actor,
    )


HANDLERS = {
    "regenerate_report": regenerate_report,
    "sync_batch_source": sync_batch_source,
    "batch_summary": summary_sheet.batch_summary,
    "ai_edit": ai_edit_report,
    "ai_summary": ai_summary_report,
}
