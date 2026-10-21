"""The Eagle Cove summary sheet. Flask-free; never imports `app`.

The 'batch_summary' job builds it from a batch's committed report data (latest version
snapshot with its overrides applied, else the synced feature). layer_summary builds the same
sheet from a live fetch of the HA layer, for scripts/generate_eagle_cove_summary.py.
"""
import base64
import logging
import os
import time
from collections import Counter

import jinja2
import requests

import arcgis_client
import arcgis_public
import config
import db
import geometry
import report_builder
import report_fields
import storage
from arcgis_public import ImageryFetchError

log = logging.getLogger("summary_sheet")

FOOTPRINT_PAD_M = 5
THUMBNAIL_SIZE = 150
IMAGERY_RETRY_ATTEMPTS = 2
IMAGERY_RETRY_DELAY_S = 1.0

TEMPLATE_NAME = "eagle_cove_summary.html"
_TEMPLATES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
# Same autoescape rule as Flask's environment for .html templates; the template uses no Flask
# globals (url_for, request, ...).
_env = jinja2.Environment(
    loader=jinja2.FileSystemLoader(_TEMPLATES_DIR),
    autoescape=jinja2.select_autoescape(["html"]),
)


def _generation_error(message):
    # generation imports this module for its HANDLERS table, so import it lazily here.
    import generation
    return generation.GenerationError(message)


def _is_transient_imagery_error(exc):
    """Only network-level failures and 5xx responses are worth retrying."""
    if isinstance(exc, (requests.ConnectionError, requests.Timeout)):
        return True
    if isinstance(exc, ImageryFetchError):
        return exc.status_code is not None and exc.status_code >= 500
    return False


def _fetch_world_imagery_with_retry(bbox):
    """The World Imagery export endpoint occasionally returns a transient 500 for a request
    that succeeds moments later on retry. Retry a couple of times on transient errors."""
    for attempt in range(IMAGERY_RETRY_ATTEMPTS + 1):
        try:
            return arcgis_public.fetch_world_imagery_crop(
                config.WORLD_IMAGERY_LAYER_URL, bbox, size=THUMBNAIL_SIZE
            )
        except Exception as exc:
            if attempt == IMAGERY_RETRY_ATTEMPTS or not _is_transient_imagery_error(exc):
                raise
            time.sleep(IMAGERY_RETRY_DELAY_S)


def _building_id_sort_key(building_id):
    """Sort BuildingIDs like '2-1', '2-23', '1-13' numerically by (phase, unit). Anything that
    doesn't match the phase-unit pattern sorts after everything that does."""
    parts = (building_id or "").split("-", 1)
    try:
        return (0, int(parts[0]), int(parts[1]))
    except (ValueError, IndexError):
        return (1, 0, building_id or "")


def _fetch_related_counts(token):
    """Count the features in each of config.EAGLE_COVE_RELATED_LAYERS per BuildingID.
    Returns {label: Counter of BuildingID -> count}. A layer whose query fails maps to None
    instead, so the sheet can show it as unavailable rather than as zero."""
    counts = {}
    for label, layer_url in config.EAGLE_COVE_RELATED_LAYERS:
        try:
            features = arcgis_client.fetch_all_features(token, layer_url, where="1=1")["features"]
        except Exception as exc:
            log.warning("%s: related layer query failed: %s", label, exc)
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


def _point(lat, lon):
    """(lat, lon), or None when either is missing."""
    if lat is None or lon is None:
        return None
    return lat, lon


def _build_row(attrs, lat, lon):
    attrs = attrs or {}
    ut_add_pt_id = attrs.get("UTAddPtID") or ""
    address = ut_add_pt_id.split("|", 1)[1].strip() if "|" in ut_add_pt_id else ut_add_pt_id.strip()

    row = {
        "address": address,
        "building_id": attrs.get("BuildingID"),
        "key": db.building_key(attrs),
        "parcel_id": attrs.get("ParcelID"),
        "status": attrs.get("Status"),
        "assessor": attrs.get("assessor"),
        "assess_date": report_builder._format_value(
            "assess_date", report_builder.assessment_date(attrs)),
        "risk_rate": attrs.get("risk_rate"),
        "thumbnail_data_uri": None,
        "thumbnail_note": None,
    }

    # Every property must appear as a row, always: `row` is fully built above, so wrapping the
    # rest in one try guarantees this function never raises.
    try:
        # Only the point-in-polygon and nearest-building steps need the point, so a null
        # geometry must not stop the ParcelID match from producing a thumbnail.
        point = _point(lat, lon)
        parcel, _ = report_builder.find_eagle_cove_parcel(
            attrs.get("ParcelID"), point, geometry=geometry
        )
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
            # No footprint for this building in the extracted dataset (a source-data gap) or no
            # point to pick one with: fall back to an aerial crop of the parcel itself.
            bbox = geometry.bbox_with_padding(parcel["geometry"], pad_m=FOOTPRINT_PAD_M)

        image_bytes = _fetch_world_imagery_with_retry(bbox)
        row["thumbnail_data_uri"] = (
            "data:image/png;base64," + base64.b64encode(image_bytes).decode("ascii")
        )
    except Exception as exc:
        row["thumbnail_note"] = "Imagery unavailable"
        log.warning("%s: footprint/imagery resolution failed: %s", row["key"], exc)

    return row


def build_rows(sources, related_counts, progress=None):
    """One summary row per source ({"attrs", "lat", "lon"}), sorted by BuildingID (else
    address, else OBJECTID, see db.building_key).
    progress(completed, total, row) is called after each row."""
    rows = []
    for i, source in enumerate(sources, 1):
        row = _build_row(source["attrs"], source["lat"], source["lon"])
        building_id = (row["building_id"] or "").strip()
        row["related_counts"] = [
            None if layer_counts is None else layer_counts[building_id]
            for layer_counts in related_counts.values()
        ]
        rows.append(row)
        if progress is not None:
            progress(i, len(sources), row)
    # Rows keyed on their OBJECTID (no BuildingID or address) go last.
    rows.sort(key=lambda r: (not (r["building_id"] or r["address"]),
                             _building_id_sort_key(r["key"])))
    return rows


def render(rows, related_counts, title="Eagle Cove"):
    """The sheet's HTML. The Building ID column is left out when no row has a BuildingID."""
    return _env.get_template(TEMPLATE_NAME).render(
        rows=rows, related_labels=list(related_counts), title=title,
        show_building_id=any(r["building_id"] for r in rows),
    )


def layer_summary(progress=None):
    """The summary sheet for the whole live Eagle Cove HA layer, as (html, rows). Used by
    scripts/generate_eagle_cove_summary.py; the batch job reads its rows from the database."""
    token = config.WILDWOODRISK_API_KEY or arcgis_client.get_access_token(
        config.WILDWOODRISK_CLIENT_ID, config.WILDWOODRISK_CLIENT_SECRET
    )
    features = arcgis_client.fetch_all_features(
        token, config.EAGLE_COVE_HA_LAYER_URL, where="1=1"
    )["features"]
    related_counts = _fetch_related_counts(token)
    sources = [
        {"attrs": feature.get("attributes"),
         "lat": (feature.get("geometry") or {}).get("y"),
         "lon": (feature.get("geometry") or {}).get("x")}
        for feature in features
    ]
    rows = build_rows(sources, related_counts, progress)
    return render(rows, related_counts), rows


def batch_summary(job, ctx):
    """Handler for 'batch_summary' jobs. Returns the job's result dict."""
    batch_id = job["batch_id"]

    ctx.progress("related", 0, 1)
    # The related layers are Eagle Mountain's, keyed on its BuildingIDs: other layers (Deer
    # Crest, #128) get no related-count columns and are titled with the batch name.
    layer = db.get_batch_source_layer(ctx.db_path, batch_id)
    title, related_counts = db.get_batch(ctx.db_path, batch_id)["name"], {}
    if layer is None or layer[0] == db.EAGLE_COVE_LAYER_KEY:
        if not (config.WILDWOODRISK_API_KEY
                or (config.WILDWOODRISK_CLIENT_ID and config.WILDWOODRISK_CLIENT_SECRET)):
            raise _generation_error(
                "WILDWOODRISK_API_KEY or WILDWOODRISK_CLIENT_ID/SECRET are not configured.")
        token = config.WILDWOODRISK_API_KEY or arcgis_client.get_access_token(
            config.WILDWOODRISK_CLIENT_ID, config.WILDWOODRISK_CLIENT_SECRET
        )
        title, related_counts = "Eagle Cove", _fetch_related_counts(token)

    source_rows = [
        {**s, "attrs": report_fields.apply(s["overrides"], s["attrs"])[0]}
        for s in db.list_batch_summary_rows(ctx.db_path, batch_id)
    ]
    total = len(source_rows)
    ctx.progress("rows", 0, total)
    rows = build_rows(source_rows, related_counts,
                      progress=lambda i, total, row: ctx.progress("rows", i, total))

    ctx.progress("render", total, total)
    html = render(rows, related_counts, title)
    with open(os.path.join(ctx.staging, "summary.html"), "w", encoding="utf-8") as f:
        f.write(html)

    relpath = storage.summary_relpath(batch_id, job["id"])
    result = {
        "file": "summary.html",
        "url": storage.asset_url(relpath, "summary.html"),
        "rows": total,
        "pending": sum(1 for s in source_rows if not s["has_version"]),
        "thumbnails_missing": sum(1 for r in rows if not r["thumbnail_data_uri"]),
    }
    db.complete_batch_job(
        ctx.db_path, job["id"], job["worker_id"], result,
        finalize_storage=lambda: storage.promote_summary(
            ctx.storage_root, ctx.staging, batch_id, job["id"]
        ),
    )
    return result
