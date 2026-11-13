"""Job handlers run by the worker (worker.py). Flask-free; never imports `app`.

regenerate_report re-computes a report's data and images into a staging directory and
publishes them as the next version. Saved overrides are keyed on the report and are never
changed here; db.complete_regeneration snapshots them into the new version (#89), and copies
an uploaded cover image into it (#114). The report's map settings pick the layers drawn on
the map, and the version records them (#133).

sync_project_source imports the project's source layer, an Eagle Cove-schema layer, into the project
(features stored under negative objectids, see db.layer_objectid); project_summary lives in
summary_sheet.

ai_edit runs the AI edit of a report's findings and notes (#170); it is queued on a report's
first version and afterwards only on request. ai_summary writes the report's summary text
(#171); the first one is queued when an edit is first accepted, later ones only on request.
ai_summary_batch sends many summaries through the Message Batches API (#174); it goes back in
the queue while the batch runs.
"""
import json
import os
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

import anthropic

import ai_batch
import ai_client
import ai_edit
import ai_inputs
import ai_prompts
import ai_summary
import arcgis_client
from arcgis_client import NotConfiguredError, wildwood_token
import arcgis_public
import config
import db
import elevation
import geometry
import locations_of_concern
import mapping
import parcel_owner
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


def _org_token():
    try:
        return wildwood_token(arcgis_client)
    except NotConfiguredError as exc:
        raise GenerationError(str(exc)) from exc


def _resync(objectid, ctx):
    if not config.ARCGIS_FEATURE_LAYER_URL:
        raise GenerationError("ARCGIS_FEATURE_LAYER_URL is not set; it is needed to resync a report.")
    result = arcgis_client.fetch_all_features(
        _org_token(), config.ARCGIS_FEATURE_LAYER_URL, max_records=1, where=f"OBJECTID={int(objectid)}"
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
            "run POST /projects/{id}/sync."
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


def render_map_preview(db_path, report_id, map_settings):
    """The reference map PNG for the report's property drawn with map_settings, as the next
    regeneration would draw the map but without the locations of concern. Raises
    GenerationError when the property cannot be located."""
    objectid = db.get_report_summary(db_path, report_id)["objectid"]
    ctx = JobContext(db_path=db_path, storage_root="", staging="", progress=lambda *args: None)
    lat, lon, parcel, building, _ = _locate(objectid, ctx)
    parcel_geometry = parcel["geometry"] if parcel else None
    building_geometry = building["geometry"] if building else None
    point = (lon, lat)
    zoom = map_settings["zoom"]
    surrounding = []
    if map_settings["show_parcels"]:
        surrounding = [
            nearby["geometry"]
            for nearby in geometry.features_within_bbox(
                config.PARCELS_GEOJSON_PATHS,
                mapping.static_map_bbox(parcel_geometry, building_geometry, point, zoom),
            )
            if nearby["geometry"] != parcel_geometry
        ]
    return mapping.fetch_static_map_image(
        parcel_geometry, building_geometry, config.AZURE_MAPS_KEY,
        surrounding_parcel_geometries=surrounding, point=point, zoom=zoom,
        show_parcels=map_settings["show_parcels"],
        show_footprints=map_settings["show_footprints"],
    )


def fetch_live_photos(db_path, storage_root, report_id):
    """The photos on the report's property straight from ArcGIS, for the Photos tab of a
    report with no version yet: the general notes' and the locations of concern's photos, as
    the next generation would fetch them, saved into storage.live_photos_relpath with a
    photos.json listing that live_photos reads back. Returns (relpath, photos as locations_of_concern.report_photos lists
    them). Raises GenerationError when the property cannot be located."""
    objectid = db.get_report_summary(db_path, report_id)["objectid"]
    ctx = JobContext(db_path=db_path, storage_root="", staging="", progress=lambda *args: None)
    lat, lon, parcel, _, _ = _locate(objectid, ctx)
    area = (parcel["geometry"] if parcel
            else geometry.point_buffer(lat, lon, geometry.NO_PARCEL_BUFFER_M))
    relpath = storage.live_photos_relpath(report_id)
    image_dir = os.path.join(storage_root, relpath, "images")
    os.makedirs(image_dir, exist_ok=True)
    locations, _ = locations_of_concern.fetch_locations_of_concern(area, image_dir)
    general_notes, _ = locations_of_concern.fetch_general_notes(area, image_dir)
    photos = locations_of_concern.report_photos(general_notes, locations)
    with open(os.path.join(storage_root, relpath, "photos.json"), "w") as f:
        json.dump(photos, f)
    return relpath, photos


def live_photos(storage_root, report_id):
    """(relpath, photos) that fetch_live_photos last saved for the report; photos is None
    before the first fetch."""
    relpath = storage.live_photos_relpath(report_id)
    try:
        with open(os.path.join(storage_root, relpath, "photos.json")) as f:
            return relpath, json.load(f)
    except FileNotFoundError:
        return relpath, None


def lookup_failures(notes):
    """The notes that report a failed lookup (e.g. "locations of concern lookup failed: ..."),
    as opposed to fallbacks and missing data such as "no parcel found"."""
    return [note for note in notes if "failed" in note]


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
            "SELECT r.id, r.objectid, p.template FROM reports r "
            "LEFT JOIN projects p ON p.id = r.project_id WHERE r.id = ?", (job["report_id"],)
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
    owner = None
    if report["template"] == "vacant_land" and parcel is not None:
        owner = _lookup_owner(parcel, notes)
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
        lookup_failures=lookup_failures(notes), general_notes=computed["general_notes"],
        property_owner=owner,
    )


def _lookup_owner(parcel, notes):
    """The parcel's owner from the county (vacant land reports), or None with a note."""
    try:
        owner = parcel_owner.lookup_owner(parcel)
    except Exception as exc:
        notes.append(f"parcel owner lookup failed: {exc}")
        return None
    if owner is None:
        notes.append("no parcel owner found")
    return owner


@contextmanager
def _ai_errors():
    """Turn AI client and API errors into job errors: retry later on 429, 5xx, overloaded
    and connection errors (the SDK has already retried them), else fail."""
    try:
        yield
    except (ai_client.AIDisabledError, ai_client.AIInputError, ai_client.AIResponseError) as exc:
        raise GenerationError(str(exc)) from exc
    except anthropic.APIConnectionError as exc:
        raise TransientError(str(exc)) from exc
    except anthropic.APIStatusError as exc:
        if exc.status_code == 429 or exc.status_code >= 500:
            raise TransientError(str(exc)) from exc
        raise GenerationError(str(exc)) from exc


def _run_ai(job, ctx, function, payload, check, accept=None):
    """Run an AI function on payload and save the result. Without force, a result for the
    same input is kept (no API call). A response that fails `check(payload, output)` fails the
    job and saves nothing."""
    force = bool(json.loads(job["payload_json"] or "{}").get("force"))
    input_hash = ai_inputs.input_hash(payload)
    version = ai_prompts.latest_version(function)
    latest = db.latest_ai_result(ctx.db_path, job["report_id"], function, version,
                                 config.AI_MODEL)
    if not force and latest is not None and latest["input_hash"] == input_hash:
        return db.complete_ai_job(ctx.db_path, job["id"], job["worker_id"], function,
                                  latest["id"], input_hash)

    ctx.progress(function, 1, 2)
    with _ai_errors():
        result = ai_client.run(function, payload, version=version)
        check(payload, result.output)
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


def _poll_later(job, ctx, payload, progress):
    run_after = datetime.now(timezone.utc) + timedelta(seconds=config.AI_BATCH_POLL_S)
    db.defer_job(ctx.db_path, job["id"], job["worker_id"], run_after.isoformat(), payload,
                 progress)


def ai_summary_batch(job, ctx):
    """Handler for 'ai_summary_batch' jobs (#174): send the selected reports' summaries
    through the Message Batches API, then store each result as it is read, with the same
    checks as a single run. The job is put back in the queue while the batch runs."""
    payload = json.loads(job["payload_json"])
    with _ai_errors():
        client = ai_client.make_client()
    if "message_batch_id" not in payload:
        ctx.progress("select", 0, 1)
        selected, skipped = ai_batch.select(ctx.db_path, payload["report_ids"], payload["force"])
        state = {"skipped": skipped, "prompt_version": ai_prompts.latest_version(ai_summary.FUNCTION),
                 "after_result_id": db.max_ai_result_id(ctx.db_path),
                 "input_hashes": {str(rid): ai_inputs.input_hash(p) for rid, p in selected.items()}}
        if not selected:
            return db.complete_project_job(ctx.db_path, job["id"], job["worker_id"],
                                         {"run_report": _run_report(state, [], [])})
        with _ai_errors():
            batch = client.messages.batches.create(requests=[
                {"custom_id": ai_batch.custom_id(rid),
                 "params": ai_client.request_params(ai_summary.FUNCTION, p, state["prompt_version"])}
                for rid, p in selected.items()])
        return _poll_later(job, ctx, {**payload, **state, "message_batch_id": batch.id},
                           {"stage": "batch", "completed": 0, "total": len(selected)})

    total = len(payload["input_hashes"])
    with _ai_errors():
        batch = client.messages.batches.retrieve(payload["message_batch_id"])
    if batch.processing_status != "ended":
        counts = batch.request_counts
        done = counts.succeeded + counts.errored + counts.canceled + counts.expired
        return _poll_later(job, ctx, payload, {"stage": "batch", "completed": done,
                                               "total": total})
    usages, failures, processed = [], [], 0
    with _ai_errors():
        results = list(client.messages.batches.results(payload["message_batch_id"]))
    returned = set()
    for i, item in enumerate(results):
        rid = ai_batch.report_id(item.custom_id)
        returned.add(str(rid))
        if item.result.type == "succeeded":
            usages.append(item.result.message.usage)
        try:
            _store_batch_summary(ctx.db_path, payload, rid, item.result)
            processed += 1
        except (ai_client.AIInputError, ai_client.AIResponseError, db.NotFoundError,
                db.ConflictError) as exc:
            failures.append({"report_id": rid, "error": str(exc)})
        ctx.progress("store", i + 1, total)
    failures += [{"report_id": int(rid), "error": "no result returned"}
                 for rid in payload["input_hashes"] if rid not in returned]
    return db.complete_project_job(ctx.db_path, job["id"], job["worker_id"], {
        "run_report": _run_report(payload, usages, failures, processed)})


def _store_batch_summary(db_path, state, rid, result):
    """Check one batch result against the report's current input and store it."""
    if result.type != "succeeded":
        raise ai_client.AIResponseError(f"request {result.type}")
    version, input_hash = state["prompt_version"], state["input_hashes"][str(rid)]
    latest = db.latest_ai_result(db_path, rid, ai_summary.FUNCTION, version, config.AI_MODEL)
    if latest and latest["id"] > state["after_result_id"] and latest["input_hash"] == input_hash:
        return  # stored by an earlier attempt of this job
    payload = ai_summary.current_input(db_path, rid)
    if ai_inputs.input_hash(payload) != input_hash:
        raise ai_client.AIResponseError("the report changed while the batch ran")
    ai_client.check_input(payload, ai_summary.FUNCTION, version)
    stored = ai_client.result_from(result.message, ai_summary.FUNCTION, version, payload)
    ai_summary.check_output(payload, stored.output)
    db.store_ai_summary(db_path, rid, stored, input_hash, ai_summary.output_fields(stored.output))


def _run_report(state, usages, failures, processed=0):
    """The end-of-run report of an ai_summary_batch job."""
    tokens = {
        "input_tokens": sum(u.input_tokens for u in usages),
        "output_tokens": sum(u.output_tokens for u in usages),
        "cache_read_tokens": sum(u.cache_read_input_tokens or 0 for u in usages),
        "cache_write_tokens": sum(u.cache_creation_input_tokens or 0 for u in usages),
    }
    prompt = tokens["input_tokens"] + tokens["cache_read_tokens"] + tokens["cache_write_tokens"]
    return {
        "processed": processed,
        "skipped": len(state["skipped"]),
        "failed": len(failures),
        **tokens,
        "total_tokens": prompt + tokens["output_tokens"],
        "cache_hit_rate": round(tokens["cache_read_tokens"] / prompt, 4) if prompt else None,
        "skipped_reports": state["skipped"],
        "failures": failures,
    }


def sync_project_source(job, ctx):
    """Handler for 'sync_project_source' jobs: import the project's source layer into the project."""
    payload = json.loads(job["payload_json"] or "{}")
    layer = db.get_project_source_layer(ctx.db_path, job["project_id"])
    if layer is None:
        raise GenerationError(f"Project {job['project_id']} has no source layer.")

    ctx.progress("fetch", 0, 2)
    result = arcgis_client.fetch_all_features(
        _org_token(), layer[1], where=payload.get("where") or "1=1"
    )
    id_field = result.get("objectIdFieldName") or "OBJECTID"

    ctx.progress("import", 1, 2)
    return db.complete_project_sync(
        ctx.db_path, job["id"], job["worker_id"], job["project_id"], result["features"], id_field,
        datetime.now(timezone.utc).isoformat(), actor=ctx.actor,
    )


HANDLERS = {
    "regenerate_report": regenerate_report,
    "sync_project_source": sync_project_source,
    "project_summary": summary_sheet.project_summary,
    "ai_edit": ai_edit_report,
    "ai_summary": ai_summary_report,
    "ai_summary_batch": ai_summary_batch,
}
