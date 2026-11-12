import json
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone

import migrations

# Same as report_builder.SCORE_COMPONENT_FIELDS (a test keeps them equal). Copied, not imported,
# so db.py does not pull in config and the API clients, which need every API key set.
SCORE_COMPONENT_FIELDS = ("score_z1", "score_z2", "score_z3", "score_str", "score_acc")
# Every profile's item scores by section score, and the inverted ones (1 = no risk), as in
# report_fields.ITEM_FIELDS (a test keeps them equal). Copied for the same reason.
ITEM_SCORE_FIELDS = {
    "score_z1": ("z1_mulch", "z1_comb_veg", "z1_firewood", "z1_meter_comb", "z1_fence_att",
                 "z1_underdeck", "z1_comb_landscape", "z1_fence_attached",
                 "z1_underdeck_storage", "z1_eaves_shrubs"),
    "score_z2": ("z2_denseveg", "z2_ladder", "z2_crowns", "z2_eavesveg", "z2_firewood",
                 "z2_deadtrees", "z2_eaves_shrubs", "z2_deadwoody"),
    "score_z3": ("z3_contveg", "z3_deadwoody", "z3_stressed", "z3_crowns"),
    "score_str": ("st_gutters", "st_roofgood", "st_valleys", "st_garagegap", "st_wallstore",
                  "st_cushions", "st_leafhome", "st_openings", "st_gutters_debris",
                  "st_roof_intact", "st_roof_valleys_litter", "st_vents_no_screen",
                  "st_garage_gaps", "st_wall_storage", "st_patio_cushions",
                  "st_leaves_against", "st_openings_unsealed"),
    "score_acc": ("ac_encroach", "ac_overhang", "ac_address", "ac_driveway_encroach",
                  "ac_slope_score", "ac_hydrant_far"),
}
INVERTED_ITEM_FIELDS = ("st_roof_intact",)

PROFILES = ("default", "eagle_cove")
# Report templates a project can render with; reports without a project use "home".
TEMPLATES = ("home", "vacant_land")
STATUSES = ("draft", "queued", "generating", "ready", "failed", "archived")
JOB_TYPES = ("regenerate_report", "sync_project_source", "project_summary", "ai_edit", "ai_summary",
             "ai_summary_batch")
# AI job type -> the AI function it runs.
AI_JOB_FUNCTIONS = {"ai_edit": "edit-findings", "ai_summary": "summary"}
PROJECT_JOB_TYPES = ("sync_project_source", "project_summary")

# Q1(b), #108: features of a source layer (an ArcGIS layer with the Eagle Cove HA schema, see
# source_layers) are stored under -(layer key * LAYER_OID_SPAN + layer OBJECTID), so they never
# collide with the (always positive) default-layer OBJECTIDs or with another layer's. The Eagle
# Cove HA layer has key 0, so its features keep the negated layer OBJECTID. Nothing else may
# map between the namespaces; use these helpers.
DEFAULT_SOURCE = "default"
EAGLE_COVE_SOURCE = "eagle_cove_ha"
EAGLE_COVE_LAYER_KEY = 0
LAYER_OID_SPAN = 2 ** 32
# Audit actor of events the worker writes (the worker id stays on the job row).
WORKER_ACTOR = "system:worker"


def source_of(objectid):
    return EAGLE_COVE_SOURCE if int(objectid) < 0 else DEFAULT_SOURCE


def layer_objectid(layer_key, layer_oid):
    """The features/reports objectid for OBJECTID layer_oid of source layer layer_key."""
    if (isinstance(layer_oid, bool) or int(layer_oid) != layer_oid
            or not 0 < int(layer_oid) < LAYER_OID_SPAN):
        raise ValueError(
            f"invalid layer OBJECTID {layer_oid!r}; expected a positive 32-bit integer"
        )
    return -(int(layer_key) * LAYER_OID_SPAN + int(layer_oid))


def layer_key_of(objectid):
    """The source layer key of a features/reports objectid, or None for the default layer."""
    return -int(objectid) // LAYER_OID_SPAN if int(objectid) < 0 else None


def eagle_cove_objectid(ha_oid):
    """The features/reports objectid for an Eagle Cove HA layer OBJECTID."""
    return layer_objectid(EAGLE_COVE_LAYER_KEY, ha_oid)


def normalize_layer_url(url):
    return url.strip().rstrip("/")


def building_key(attrs):
    """What identifies a source layer feature: its BuildingID, else its address (UTAddPtID),
    else its OBJECTID, as a string; None when it has none. Some layers (Deer Crest, #128)
    have no BuildingID."""
    for field in ("BuildingID", "UTAddPtID", "OBJECTID"):
        value = (attrs or {}).get(field)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


class NotFoundError(ValueError):
    """The report (or other entity) does not exist."""


class ConflictError(Exception):
    """The operation is not allowed in the report's current state."""


class ActiveJobError(ConflictError):
    """The report already has a queued or running job; `.job` is that job's row."""

    def __init__(self, message, job=None):
        super().__init__(message)
        self.job = job


class SelectionError(ValueError):
    """A project/bulk selection is invalid (HTTP 422); `.details` is the error details dict."""

    def __init__(self, message, details=None):
        super().__init__(message)
        self.details = details or {}


class ProjectConflictError(ConflictError):
    """Selected reports cannot join the project; `.report_ids` lists the offending reports."""

    def __init__(self, message, report_ids=()):
        super().__init__(message)
        self.report_ids = list(report_ids)


class _SkipReport(ConflictError):
    """Internal: why a report cannot be enqueued; `.reason` is the bulk skip reason."""

    def __init__(self, message, reason):
        super().__init__(message)
        self.reason = reason


_DATA_COLS = migrations.DATA_COLUMNS
_DATA_COLS_SQL = ", ".join(_DATA_COLS)


def _now():
    return datetime.now(timezone.utc).isoformat()


def _configure(conn):
    # busy_timeout first so the WAL switch waits on a competing starter.
    conn.execute("PRAGMA busy_timeout=5000")
    for attempt in range(2):
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            break
        except sqlite3.OperationalError:
            if attempt:
                raise
            time.sleep(0.1)
    conn.execute("PRAGMA foreign_keys=ON")


def get_connection(db_path, isolation_level="default"):
    if isolation_level == "default":
        conn = sqlite3.connect(db_path)
    else:
        conn = sqlite3.connect(db_path, isolation_level=isolation_level)
    conn.row_factory = sqlite3.Row
    _configure(conn)
    return conn


@contextmanager
def _write_txn(db_path):
    """BEGIN IMMEDIATE ... COMMIT/ROLLBACK around the body."""
    conn = get_connection(db_path, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
    finally:
        conn.close()


def _audit(conn, action, entity_type, entity_id=None, report_id=None, project_id=None,
           details=None, actor=None):
    conn.execute(
        "INSERT INTO audit_events (occurred_at, actor, action, entity_type, entity_id, "
        "report_id, project_id, details_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            _now(), actor, action, entity_type, entity_id, report_id, project_id,
            json.dumps(details) if details is not None else None,
        ),
    )


def init_db(db_path):
    conn = get_connection(db_path, isolation_level=None)
    try:
        migrations.apply_migrations(conn)
    finally:
        conn.close()


def upsert_features(db_path, objectid_field, features, synced_at):
    conn = get_connection(db_path)
    for feature in features:
        attrs = feature["attributes"]
        geometry = feature.get("geometry") or {}
        conn.execute(
            """
            INSERT INTO features (objectid, attributes, lat, lon, synced_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(objectid) DO UPDATE SET
                attributes = excluded.attributes,
                lat        = excluded.lat,
                lon        = excluded.lon,
                synced_at  = excluded.synced_at
            """,
            (
                attrs[objectid_field],
                json.dumps(attrs),
                geometry.get("y"),
                geometry.get("x"),
                synced_at,
            ),
        )
    conn.commit()
    conn.close()
    return len(features)


def list_features(db_path, objectid=None):
    conn = get_connection(db_path)
    query = "SELECT objectid, attributes, lat, lon, synced_at FROM features"
    params = ()
    if objectid is not None:
        query += " WHERE objectid = ?"
        params = (objectid,)
    query += " ORDER BY objectid"
    rows = conn.execute(query, params).fetchall()
    conn.close()
    return rows


_FEATURE_ADDRESS_SQL = "json_extract(attributes, '$.UTAddPtID')"
FEATURE_SORT_COLUMNS = {
    "objectid": "objectid",
    "address": _FEATURE_ADDRESS_SQL,
    "synced_at": "synced_at",
}


def list_features_page(db_path, q=None, sort=(("objectid", False),), limit=25, offset=0):
    """One page of features plus the total match count.

    `sort` is a sequence of (field, descending) with fields from FEATURE_SORT_COLUMNS;
    objectid is always the final tiebreaker so pages are stable.
    """
    where, params = "", []
    if q:
        where = f" WHERE {_FEATURE_ADDRESS_SQL} LIKE ? ESCAPE '\\'"
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params.append(f"%{escaped}%")
    order = [
        f"{FEATURE_SORT_COLUMNS[field]} {'DESC' if desc else 'ASC'}" for field, desc in sort
    ]
    if not any(field == "objectid" for field, _ in sort):
        order.append("objectid ASC")
    conn = get_connection(db_path)
    try:
        total = conn.execute(f"SELECT COUNT(*) FROM features{where}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT objectid, {_FEATURE_ADDRESS_SQL} AS address, lat, lon, synced_at "
            f"FROM features{where} ORDER BY {', '.join(order)} LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
    finally:
        conn.close()
    return rows, total


def get_feature_summary(db_path, objectid):
    conn = get_connection(db_path)
    try:
        return conn.execute(
            f"SELECT objectid, {_FEATURE_ADDRESS_SQL} AS address, lat, lon, synced_at "
            "FROM features WHERE objectid = ?",
            (objectid,),
        ).fetchone()
    finally:
        conn.close()


def schema_version(db_path):
    conn = get_connection(db_path)
    try:
        return conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
    finally:
        conn.close()


def _check_profile(profile):
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r}; expected one of {PROFILES}")


def _check_template(template):
    if template not in TEMPLATES:
        raise ValueError(f"unknown template {template!r}; expected one of {TEMPLATES}")


def _insert_project(conn, name, profile, layer_key, actor, template="home", prepared_for=None):
    cur = conn.execute(
        "INSERT INTO projects (name, profile, source_layer_key, template, prepared_for, "
        "created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (name, profile, layer_key, template, prepared_for, _now()),
    )
    project_id = cur.lastrowid
    _audit(conn, "project.created", "project", project_id, project_id=project_id,
           details={"name": name, "profile": profile, "template": template,
                    "prepared_for": prepared_for}, actor=actor)
    return project_id


def create_project(db_path, name, profile="default", actor=None, template="home"):
    """Create an empty project. An eagle_cove project imports from the Eagle Cove HA layer."""
    _check_profile(profile)
    _check_template(template)
    layer_key = EAGLE_COVE_LAYER_KEY if profile == "eagle_cove" else None
    with _write_txn(db_path) as conn:
        return _insert_project(conn, name, profile, layer_key, actor, template)


def _source_layer_key(conn, url):
    """The key of the source layer at url, adding the layer if it is new."""
    url = normalize_layer_url(url)
    row = conn.execute("SELECT key FROM source_layers WHERE url = ?", (url,)).fetchone()
    if row is not None:
        return row["key"]
    return conn.execute(
        "INSERT INTO source_layers (url, created_at) VALUES (?, ?)", (url, _now())
    ).lastrowid


def get_project_source_layer(db_path, project_id):
    """(key, url) of the layer the project imports from, or None. Raises NotFoundError."""
    conn = get_connection(db_path)
    try:
        project = _require_project(conn, project_id)
        row = conn.execute(
            "SELECT key, url FROM source_layers WHERE key = ?", (project["source_layer_key"],)
        ).fetchone()
    finally:
        conn.close()
    return None if row is None else (row["key"], row["url"])


def _create_report(conn, objectid, project_id=None, profile=None, actor=None):
    now = _now()
    cur = conn.execute(
        "INSERT INTO reports (objectid, project_id, profile, status, created_at, updated_at) "
        "VALUES (?, ?, ?, 'draft', ?, ?)",
        (objectid, project_id, profile, now, now),
    )
    report_id = cur.lastrowid
    _audit(conn, "report.created", "report", report_id, report_id=report_id,
           project_id=project_id, details={"objectid": objectid}, actor=actor)
    return report_id


def create_report(db_path, objectid, project_id=None, profile=None, actor=None):
    if profile is not None:
        _check_profile(profile)
    with _write_txn(db_path) as conn:
        return _create_report(conn, objectid, project_id, profile, actor)


def set_report_status(db_path, report_id, status, actor=None):
    if status not in STATUSES:
        raise ValueError(f"invalid status {status!r}; expected one of {STATUSES}")
    with _write_txn(db_path) as conn:
        row = conn.execute(
            "SELECT status, project_id FROM reports WHERE id = ?", (report_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError(f"no report with id {report_id}")
        conn.execute(
            "UPDATE reports SET status = ?, updated_at = ? WHERE id = ?",
            (status, _now(), report_id),
        )
        _audit(conn, "report.status_changed", "report", report_id, report_id=report_id,
               project_id=row["project_id"], details={"from": row["status"], "to": status},
               actor=actor)


def _insert_version(conn, objectid, data, storage_path, actor, extra_details=None,
                    cover_image_path=None, map_settings=None, lookup_failures=(),
                    general_notes=(), property_owner=None):
    """Append a version inside an open write transaction and set the report 'ready'.

    `data` maps every column in migrations.DATA_COLUMNS to its value (named, never positional,
    so columns cannot be swapped). Creates the report if the property has none. The version
    snapshots the source attributes and the report's saved overrides, so it always renders
    the same way (#89). `cover_image_path` is the version's own copy of an uploaded cover
    (relative to its directory), or None for its Street View photo (#114). `map_settings` is
    what the version's map drew ({"show_parcels": bool, "show_footprints": bool, "zoom": int}),
    or None for both at the default zoom (#133, #134). `lookup_failures` lists the data lookups that failed while generating it.
    `general_notes` are its GENERAL NOTES points with their photos (#240). `property_owner` is
    the parcel's owner from the county (see parcel_owner), or None when not looked up.
    Returns (report_id, version).
    """
    missing = set(_DATA_COLS) - set(data)
    extra = set(data) - set(_DATA_COLS)
    if missing or extra:
        raise ValueError(f"bad version data: missing {sorted(missing)}, unexpected {sorted(extra)}")
    report = conn.execute(
        "SELECT id, project_id FROM reports WHERE objectid = ?", (objectid,)
    ).fetchone()
    if report is None:
        report_id = _create_report(conn, objectid, actor=actor)
        project_id = None
    else:
        report_id, project_id = report["id"], report["project_id"]
    version = conn.execute(
        "SELECT COALESCE(MAX(version), 0) + 1 FROM report_versions WHERE report_id = ?",
        (report_id,),
    ).fetchone()[0]
    feat = conn.execute(
        "SELECT attributes FROM features WHERE objectid = ?", (objectid,)
    ).fetchone()
    overrides = {
        r["field"]: json.loads(r["value_json"]) for r in conn.execute(
            "SELECT field, value_json FROM report_overrides WHERE report_id = ? ORDER BY field",
            (report_id,),
        )
    }
    now = _now()
    placeholders = ", ".join("?" for _ in _DATA_COLS)
    conn.execute(
        f"INSERT INTO report_versions (report_id, version, {_DATA_COLS_SQL}, "
        f"source_attributes_json, overrides_json, cover_image_path, {_MAP_COLS_SQL}, "
        f"lookup_failures_json, general_notes_json, property_owner, storage_path, created_by, "
        f"created_at) "
        f"VALUES (?, ?, {placeholders}, ?, ?, ?, {_MAP_PLACEHOLDERS}, ?, ?, ?, ?, ?, ?)",
        (
            report_id, version, *(data[c] for c in _DATA_COLS),
            feat["attributes"] if feat else None,
            json.dumps(overrides) if overrides else None, cover_image_path,
            *(map_settings[name] if map_settings else None for name in MAP_DEFAULTS),
            json.dumps(list(lookup_failures)) if lookup_failures else None,
            json.dumps(list(general_notes)) if general_notes else None,
            property_owner, storage_path, actor, now,
        ),
    )
    conn.execute(
        "UPDATE reports SET status = 'ready', updated_at = ? WHERE id = ?",
        (now, report_id),
    )
    _audit(conn, "version.created", "report", report_id, report_id=report_id,
           project_id=project_id, details={"version": version, **(extra_details or {})},
           actor=actor)
    return report_id, version


def save_report(
    db_path,
    objectid,
    parcel_acres,
    building_sqft,
    map_image_path,
    streetview_image_path,
    streetview_status,
    generated_at,
    in_wui_zone=None,
    fire_station_distance_mi=None,
    fire_station_name=None,
    historical_fires_json=None,
    site_slope_building_deg=None,
    site_slope_parcel_deg=None,
    locations_of_concern_json=None,
    *,
    actor=None,
    storage_path=None,
):
    """Append a new immutable version for the property. Returns (report_id, version)."""
    data = {
        "parcel_acres": parcel_acres,
        "building_sqft": building_sqft,
        "map_image_path": map_image_path,
        "streetview_image_path": streetview_image_path,
        "streetview_status": streetview_status,
        "generated_at": generated_at,
        "in_wui_zone": in_wui_zone,
        "fire_station_distance_mi": fire_station_distance_mi,
        "fire_station_name": fire_station_name,
        "historical_fires_json": historical_fires_json,
        "site_slope_building_deg": site_slope_building_deg,
        "site_slope_parcel_deg": site_slope_parcel_deg,
        "locations_of_concern_json": locations_of_concern_json,
    }
    with _write_txn(db_path) as conn:
        return _insert_version(conn, objectid, data, storage_path, actor)


_REPORT_SELECT = (
    "SELECT r.objectid AS objectid, "
    + ", ".join(f"v.{c} AS {c}" for c in _DATA_COLS)
    + ", r.id AS report_id, v.version AS version, r.status AS status, "
    "r.project_id AS project_id, r.profile AS profile "
    "FROM reports r JOIN report_versions v ON v.report_id = r.id "
)


def get_report(db_path, objectid):
    """Latest version of the report for objectid (source columns, overrides not applied), or None."""
    conn = get_connection(db_path)
    try:
        return conn.execute(
            _REPORT_SELECT + "WHERE r.objectid = ? ORDER BY v.version DESC LIMIT 1",
            (objectid,),
        ).fetchone()
    finally:
        conn.close()


def list_versions(db_path, report_id):
    conn = get_connection(db_path)
    try:
        return conn.execute(
            "SELECT * FROM report_versions WHERE report_id = ? ORDER BY version",
            (report_id,),
        ).fetchall()
    finally:
        conn.close()


def get_version(db_path, report_id, version):
    conn = get_connection(db_path)
    try:
        return conn.execute(
            "SELECT * FROM report_versions WHERE report_id = ? AND version = ?",
            (report_id, version),
        ).fetchone()
    finally:
        conn.close()


def _set_override(conn, report, field, value, actor=None):
    """Upsert one override inside an open transaction. `report` has id and project_id."""
    report_id = report["id"]
    before = conn.execute(
        "SELECT value_json FROM report_overrides WHERE report_id = ? AND field = ?",
        (report_id, field),
    ).fetchone()
    now = _now()
    conn.execute(
        """
        INSERT INTO report_overrides
            (report_id, field, value_json, created_by, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(report_id, field) DO UPDATE SET
            value_json = excluded.value_json,
            updated_at = excluded.updated_at
        """,
        (report_id, field, json.dumps(value), actor, now, now),
    )
    _audit(conn, "override.set", "report_override", report_id, report_id=report_id,
           project_id=report["project_id"],
           details={
               "field": field,
               "before": json.loads(before["value_json"]) if before else None,
               "after": value,
           }, actor=actor)


def _clear_override(conn, report, field, actor=None):
    """Delete one override inside an open transaction; False when there was none."""
    report_id = report["id"]
    row = conn.execute(
        "SELECT value_json FROM report_overrides WHERE report_id = ? AND field = ?",
        (report_id, field),
    ).fetchone()
    if row is None:
        return False
    conn.execute(
        "DELETE FROM report_overrides WHERE report_id = ? AND field = ?",
        (report_id, field),
    )
    _audit(conn, "override.cleared", "report_override", report_id, report_id=report_id,
           project_id=report["project_id"],
           details={"field": field, "before": json.loads(row["value_json"])},
           actor=actor)
    return True


def _get_report_row(conn, report_id):
    report = conn.execute(
        "SELECT id, project_id, status FROM reports WHERE id = ?", (report_id,)
    ).fetchone()
    if report is None:
        raise NotFoundError(f"no report with id {report_id}")
    return report


def set_override(db_path, report_id, field, value, actor=None):
    with _write_txn(db_path) as conn:
        _set_override(conn, _get_report_row(conn, report_id), field, value, actor)


def clear_override(db_path, report_id, field, actor=None):
    with _write_txn(db_path) as conn:
        # Same as before: a missing report simply has nothing to clear.
        report = conn.execute(
            "SELECT id, project_id FROM reports WHERE id = ?", (report_id,)
        ).fetchone()
        if report is None:
            return False
        return _clear_override(conn, report, field, actor)


def apply_overrides(db_path, report_id, changes, actor=None):
    """Apply {field: value | None} in one transaction; None clears. Returns changed fields.

    Field names and values are not validated here; the API checks them against
    report_fields first. Identical values and clears of absent overrides are no-ops.
    """
    changed = []
    with _write_txn(db_path) as conn:
        report = _get_report_row(conn, report_id)
        if report["status"] == "archived":
            raise ConflictError(f"Report {report_id} is archived.")
        for field in sorted(changes):
            value = changes[field]
            if value is None:
                if _clear_override(conn, report, field, actor):
                    changed.append(field)
                continue
            current = conn.execute(
                "SELECT value_json FROM report_overrides WHERE report_id = ? AND field = ?",
                (report_id, field),
            ).fetchone()
            if current is not None and current["value_json"] == json.dumps(value):
                continue
            _set_override(conn, report, field, value, actor)
            changed.append(field)
        if changed:
            conn.execute(
                "UPDATE reports SET updated_at = ? WHERE id = ?", (_now(), report_id)
            )
    return changed


def archive_report(db_path, report_id, actor=None):
    """Soft delete. True if archived now, False if it already was."""
    with _write_txn(db_path) as conn:
        report = _get_report_row(conn, report_id)
        old = report["status"]
        if old in ("queued", "generating"):
            raise ConflictError(f"Report {report_id} is {old}; wait for it to finish.")
        if old == "archived":
            return False
        conn.execute(
            "UPDATE reports SET status = 'archived', updated_at = ? WHERE id = ?",
            (_now(), report_id),
        )
        _audit(conn, "report.archived", "report", report_id, report_id=report_id,
               project_id=report["project_id"], details={"from": old, "to": "archived"},
               actor=actor)
        return True


def restore_report(db_path, report_id, actor=None):
    """Un-archive: status becomes 'ready' if the report has a version, else 'draft'."""
    with _write_txn(db_path) as conn:
        report = _get_report_row(conn, report_id)
        if report["status"] != "archived":
            raise ConflictError(f"Report {report_id} is not archived.")
        has_version = conn.execute(
            "SELECT 1 FROM report_versions WHERE report_id = ? LIMIT 1", (report_id,)
        ).fetchone()
        new = "ready" if has_version else "draft"
        conn.execute(
            "UPDATE reports SET status = ?, updated_at = ? WHERE id = ?",
            (new, _now(), report_id),
        )
        _audit(conn, "report.restored", "report", report_id, report_id=report_id,
               project_id=report["project_id"], details={"from": "archived", "to": new},
               actor=actor)
        return new


def record_export(db_path, report_id, version, fmt, actor=None):
    """Audit a successful download of one report version as `fmt` ("pdf" or "zip")."""
    with _write_txn(db_path) as conn:
        report = _get_report_row(conn, report_id)
        _audit(conn, "report.exported", "report", report_id, report_id=report_id,
               project_id=report["project_id"], details={"version": version, "format": fmt},
               actor=actor)


def get_cover(db_path, report_id):
    """The report's cover selection: (cover_source, cover_upload_path, cover_photo), or None
    (#114). cover_photo is the key of the report photo the upload was copied from (#240)."""
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT cover_source, cover_upload_path, cover_photo FROM reports WHERE id = ?",
            (report_id,),
        ).fetchone()
        return None if row is None else (
            row["cover_source"], row["cover_upload_path"], row["cover_photo"])
    finally:
        conn.close()


def _cover_report(conn, report_id):
    report = conn.execute(
        "SELECT id, project_id, status, cover_source, cover_upload_path FROM reports WHERE id = ?",
        (report_id,),
    ).fetchone()
    if report is None:
        raise NotFoundError(f"no report with id {report_id}")
    if report["status"] == "archived":
        raise ConflictError(f"Report {report_id} is archived.")
    return report


def set_cover_upload(db_path, report_id, upload_path, details, actor=None, photo=None):
    """Make an uploaded image (path under STORAGE_DIR) the report's cover (#114).

    Returns the replaced upload's path (the caller deletes that file), or None. `details`
    (file name, type, size) goes into the audit event. `photo` is the key of the report photo
    the image was copied from (#240), None for a file the user uploaded.
    """
    with _write_txn(db_path) as conn:
        report = _cover_report(conn, report_id)
        conn.execute(
            "UPDATE reports SET cover_source = 'upload', cover_upload_path = ?, cover_photo = ?, "
            "updated_at = ? WHERE id = ?", (upload_path, photo, _now(), report_id),
        )
        _audit(conn, "cover.uploaded", "report", report_id, report_id=report_id,
               project_id=report["project_id"],
               details={**details, "before": report["cover_source"], "after": "upload"},
               actor=actor)
        return report["cover_upload_path"]


def set_cover_source(db_path, report_id, source, actor=None):
    """Select the report's cover: 'streetview' or 'upload' (#114). False if already selected.

    Switching to Street View keeps the uploaded image, so the user can switch back.
    """
    with _write_txn(db_path) as conn:
        report = _cover_report(conn, report_id)
        if source == report["cover_source"]:
            return False
        if source == "upload" and not report["cover_upload_path"]:
            raise ConflictError(f"Report {report_id} has no uploaded cover image.")
        conn.execute(
            "UPDATE reports SET cover_source = ?, updated_at = ? WHERE id = ?",
            (source, _now(), report_id),
        )
        _audit(conn, "cover.selected", "report", report_id, report_id=report_id,
               project_id=report["project_id"],
               details={"before": report["cover_source"], "after": source}, actor=actor)
        return True


# Reference map settings: layers (#133) and zoom (#134), setting name -> built-in default. A
# report stores each setting as an override in reports.map_<setting>, NULL meaning "use the
# default". The zoom default is mapping.DEFAULT_ZOOM (a test keeps them equal).
MAP_DEFAULTS = {"show_parcels": True, "show_footprints": True, "zoom": 18}
_MAP_COLS_SQL = ", ".join(f"map_{name}" for name in MAP_DEFAULTS)
_MAP_PLACEHOLDERS = ", ".join("?" for _ in MAP_DEFAULTS)


def _map_overrides(row):
    return {
        name: None if row[f"map_{name}"] is None else type(default)(row[f"map_{name}"])
        for name, default in MAP_DEFAULTS.items()
    }


def effective_map_settings(overrides):
    """Each map setting's value: the report's override, else the built-in default."""
    return {name: MAP_DEFAULTS[name] if overrides.get(name) is None else overrides[name]
            for name in MAP_DEFAULTS}


def get_map_settings(db_path, report_id):
    """The report's map setting overrides, {name: value or None}, or None if no report."""
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            f"SELECT {_MAP_COLS_SQL} FROM reports WHERE id = ?",
            (report_id,),
        ).fetchone()
        return None if row is None else _map_overrides(row)
    finally:
        conn.close()


def set_map_settings(db_path, report_id, changes, actor=None):
    """Set or clear (None) map setting overrides. False if nothing changed.

    Like the cover, they apply from the next regeneration on.
    """
    with _write_txn(db_path) as conn:
        report = conn.execute(
            f"SELECT id, project_id, status, {_MAP_COLS_SQL} FROM reports WHERE id = ?",
            (report_id,),
        ).fetchone()
        if report is None:
            raise NotFoundError(f"no report with id {report_id}")
        if report["status"] == "archived":
            raise ConflictError(f"Report {report_id} is archived.")
        before = _map_overrides(report)
        changed = {name: value for name, value in changes.items() if before[name] != value}
        if not changed:
            return False
        assignments = ", ".join(f"map_{name} = ?" for name in changed)
        conn.execute(
            f"UPDATE reports SET {assignments}, updated_at = ? WHERE id = ?",
            (*changed.values(), _now(), report_id),
        )
        _audit(conn, "map.updated", "report", report_id, report_id=report_id,
               project_id=report["project_id"],
               details={"before": {n: before[n] for n in changed}, "after": changed},
               actor=actor)
        return True


def list_overrides(db_path, report_id):
    conn = get_connection(db_path)
    try:
        return conn.execute(
            "SELECT * FROM report_overrides WHERE report_id = ? ORDER BY field",
            (report_id,),
        ).fetchall()
    finally:
        conn.close()


def get_effective_profile(db_path, report_id):
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT r.profile AS rp, b.profile AS bp FROM reports r "
            "LEFT JOIN projects b ON b.id = r.project_id WHERE r.id = ?",
            (report_id,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise NotFoundError(f"no report with id {report_id}")
    return row["rp"] or row["bp"] or "default"


def list_audit_events(db_path, report_id=None, project_id=None):
    query = "SELECT * FROM audit_events"
    clauses, params = [], []
    if report_id is not None:
        clauses.append("report_id = ?")
        params.append(report_id)
    if project_id is not None:
        clauses.append("project_id = ?")
        params.append(project_id)
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY id"
    conn = get_connection(db_path)
    try:
        return conn.execute(query, params).fetchall()
    finally:
        conn.close()


def _page_order(sort, columns, tiebreaker):
    order = [f"{columns[field]} {'DESC' if desc else 'ASC'}" for field, desc in sort]
    if not any(field == tiebreaker for field, _ in sort):
        order.append(f"{columns[tiebreaker]} ASC")
    return ", ".join(order)


def list_versions_page(db_path, report_id, *, descending=True, limit=25, offset=0):
    """One page of a report's versions (all columns) plus the total, ordered by version."""
    direction = "DESC" if descending else "ASC"
    conn = get_connection(db_path)
    try:
        total = conn.execute(
            "SELECT COUNT(*) FROM report_versions WHERE report_id = ?", (report_id,)
        ).fetchone()[0]
        rows = conn.execute(
            "SELECT * FROM report_versions WHERE report_id = ? "
            f"ORDER BY version {direction} LIMIT ? OFFSET ?",
            (report_id, limit, offset),
        ).fetchall()
    finally:
        conn.close()
    return rows, total


def list_audit_events_page(db_path, report_id, *, descending=True, limit=25, offset=0):
    """One page of a report's audit events plus the total, ordered by id."""
    direction = "DESC" if descending else "ASC"
    conn = get_connection(db_path)
    try:
        total = conn.execute(
            "SELECT COUNT(*) FROM audit_events WHERE report_id = ?", (report_id,)
        ).fetchone()[0]
        rows = conn.execute(
            "SELECT * FROM audit_events WHERE report_id = ? "
            f"ORDER BY id {direction} LIMIT ? OFFSET ?",
            (report_id, limit, offset),
        ).fetchall()
    finally:
        conn.close()
    return rows, total


def _eff(field, alias):
    """SQL for a field's effective value: the override if present, else the source attribute."""
    return (
        f"CASE WHEN {alias}.report_id IS NOT NULL THEN json_extract({alias}.value_json, '$') "
        f"ELSE json_extract(a.attrs, '$.{field}') END"
    )


def _item_points_sql(value):
    """SQL for report_fields.item_points of item override row i: 0 unless numeric."""
    inverted = ", ".join(f"'{f}'" for f in INVERTED_ITEM_FIELDS)
    return (
        f"(CASE WHEN typeof({value}) NOT IN ('integer','real') THEN 0 "
        f"WHEN i.field IN ({inverted}) THEN 1 - {value} ELSE {value} END)"
    )


def _component_sql(field):
    """A section score's effective value, as report_fields.apply: its override, else its
    source plus the points its edited item scores add, else its source."""
    items = ", ".join(f"'{f}'" for f in ITEM_SCORE_FIELDS[field])
    source = f"json_extract(a.attrs, '$.{field}')"
    edited = f"FROM report_overrides i WHERE i.report_id = a.id AND i.field IN ({items})"
    new = _item_points_sql("json_extract(i.value_json, '$')")
    old = _item_points_sql("json_extract(a.attrs, '$.' || i.field)")
    return (
        f"CASE WHEN o_{field}.report_id IS NOT NULL THEN json_extract(o_{field}.value_json, '$') "
        f"WHEN EXISTS (SELECT 1 {edited}) THEN "
        f"(CASE WHEN typeof({source}) IN ('integer','real') THEN {source} ELSE 0 END) "
        f"+ (SELECT SUM({new} - {old}) {edited}) "
        f"ELSE {source} END"
    )


def _total_score_sql():
    # Mirrors report_builder._total_score: numeric components only (JSON strings come back
    # as text and JSON null as NULL, both excluded); NULL when no component is numeric.
    effs = [_component_sql(f) for f in SCORE_COMPONENT_FIELDS]
    numeric = [f"typeof({e}) IN ('integer','real')" for e in effs]
    total = " + ".join(f"(CASE WHEN {n} THEN {e} ELSE 0 END)" for n, e in zip(numeric, effs))
    return f"CASE WHEN NOT ({' OR '.join(numeric)}) THEN NULL ELSE {total} END"


# Field names come from SCORE_COMPONENT_FIELDS, never from a request.
_OVERRIDE_JOINS = " ".join(
    f"LEFT JOIN report_overrides o_{f} ON o_{f}.report_id = a.id AND o_{f}.field = '{f}'"
    for f in (*SCORE_COMPONENT_FIELDS, "risk_rate")
)

_REPORTS_CTE = """
WITH latest AS (
    SELECT v.* FROM report_versions v
    WHERE v.version = (SELECT MAX(version) FROM report_versions WHERE report_id = v.report_id)
),
base AS (
    SELECT r.id AS id, r.objectid AS objectid, r.project_id AS project_id,
           COALESCE(r.profile, b.profile, 'default') AS profile,
           COALESCE(b.template, 'home') AS template, b.prepared_for AS prepared_for,
           r.status AS status, r.created_at AS created_at, r.updated_at AS updated_at,
           l.version AS current_version, l.generated_at AS generated_at,
           COALESCE(l.source_attributes_json, f.attributes) AS attrs,
           (SELECT COUNT(*) FROM report_versions WHERE report_id = r.id) AS version_count,
           (SELECT COUNT(*) FROM report_overrides WHERE report_id = r.id) AS override_count
    FROM reports r
    LEFT JOIN latest l ON l.report_id = r.id
    LEFT JOIN features f ON f.objectid = r.objectid
    LEFT JOIN projects b ON b.id = r.project_id
)
"""

_REPORTS_QUERY = (
    _REPORTS_CTE
    + "SELECT * FROM ("
    + "SELECT a.id AS id, a.objectid AS objectid, "
    "json_extract(a.attrs, '$.UTAddPtID') AS address, "
    "json_extract(a.attrs, '$.ParcelID') AS parcel_id, "
    "json_extract(a.attrs, '$.BuildingID') AS building_id, "
    "json_extract(a.attrs, '$.assessor') AS assessor, "
    "COALESCE(json_extract(a.attrs, '$.assess_date'), "
    "json_extract(a.attrs, '$.Assessment_Date')) AS assess_date, "
    "a.project_id AS project_id, a.profile AS profile, a.template AS template, "
    "a.prepared_for AS prepared_for, "
    "a.status AS status, "
    "a.current_version AS current_version, a.generated_at AS generated_at, "
    f"({_eff('risk_rate', 'o_risk_rate')}) AS risk_rate, "
    f"({_total_score_sql()}) AS total_score, "
    "a.override_count AS override_count, a.version_count AS version_count, "
    "a.created_at AS created_at, a.updated_at AS updated_at, "
    "CASE WHEN a.status = 'failed' THEN (SELECT error FROM jobs j WHERE j.report_id = a.id "
    "AND j.type = 'regenerate_report' AND j.status = 'failed' ORDER BY j.id DESC LIMIT 1) "
    "END AS last_error "
    f"FROM base a {_OVERRIDE_JOINS}"
    ") "
)

REPORT_SORT_COLUMNS = {
    "id": "id",
    "address": "address",
    "status": "status",
    "updated_at": "updated_at",
    "generated_at": "generated_at",
    "total_score": "total_score",
    "parcel_id": "parcel_id",
    "building_id": "building_id",
    "assessor": "assessor",
    "assess_date": "assess_date",
}


def _escape_like(q):
    return q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _report_filters(
    q=None, statuses=None, project_id=None, risk_rate=None, total_score_min=None,
    total_score_max=None, generated_from=None, generated_to=None, *, skip=(),
):
    """WHERE clause and params over _REPORTS_QUERY. `skip` names filters to leave out
    ("status", "risk_rate"); skipping status means every status, archived included."""
    where, params = [], []
    if q:
        like = f"%{_escape_like(q)}%"
        where.append(
            "(" + " OR ".join(
                f"CAST({col} AS TEXT) LIKE ? ESCAPE '\\'"
                for col in ("address", "parcel_id", "building_id")
            ) + ")"
        )
        params += [like] * 3
    if "status" in skip:
        pass
    elif statuses is None:
        where.append("status != 'archived'")
    else:
        statuses = list(statuses)
        where.append(f"status IN ({', '.join('?' for _ in statuses)})")
        params += statuses
    if project_id is not None:
        where.append("project_id = ?")
        params.append(project_id)
    if risk_rate is not None and "risk_rate" not in skip:
        where.append("lower(risk_rate) = lower(?)")
        params.append(risk_rate)
    if total_score_min is not None:
        where.append("total_score >= ?")
        params.append(total_score_min)
    if total_score_max is not None:
        where.append("total_score <= ?")
        params.append(total_score_max)
    if generated_from is not None:
        where.append("substr(generated_at, 1, 10) >= ?")
        params.append(str(generated_from))
    if generated_to is not None:
        where.append("substr(generated_at, 1, 10) <= ?")
        params.append(str(generated_to))
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    return clause, params


def list_reports_page(
    db_path, *, q=None, statuses=None, project_id=None, risk_rate=None,
    total_score_min=None, total_score_max=None, generated_from=None, generated_to=None,
    sort=(("updated_at", True),), limit=25, offset=0,
):
    """One page of report summaries (latest version, effective values) plus the total.

    Summaries use the effective risk_rate and total_score (overrides applied). `sort` is a
    sequence of (field, descending) with fields from REPORT_SORT_COLUMNS; id is the final
    tiebreaker. NULLs sort first ascending and last descending.
    """
    clause, params = _report_filters(
        q, statuses, project_id, risk_rate, total_score_min, total_score_max,
        generated_from, generated_to,
    )
    order = _page_order(sort, REPORT_SORT_COLUMNS, "id")
    conn = get_connection(db_path)
    try:
        total = conn.execute(
            f"SELECT COUNT(*) FROM ({_REPORTS_QUERY}){clause}", params
        ).fetchone()[0]
        rows = conn.execute(
            f"{_REPORTS_QUERY}{clause} ORDER BY {order} LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
    finally:
        conn.close()
    return rows, total


def count_reports(
    db_path, *, q=None, statuses=None, project_id=None, risk_rate=None, total_score_min=None,
    total_score_max=None, generated_from=None, generated_to=None,
):
    """Aggregates for the reports dashboard, from one snapshot.

    statuses ignores the status filter (archived included), risk_rates ignores the risk_rate
    filter; total and avg_total_score apply every filter. Risk ratings that differ only in
    case merge under the most common spelling; unrated reports form a None bucket.
    """
    args = (q, statuses, project_id, risk_rate, total_score_min, total_score_max,
            generated_from, generated_to)
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN")
        clause, params = _report_filters(*args, skip=("status",))
        status_counts = dict.fromkeys(STATUSES, 0)
        for r in conn.execute(
                f"SELECT status, COUNT(*) AS n FROM ({_REPORTS_QUERY}){clause} GROUP BY status",
                params):
            status_counts[r["status"]] = r["n"]
        clause, params = _report_filters(*args, skip=("risk_rate",))
        raw = conn.execute(
            f"SELECT risk_rate, COUNT(*) AS n FROM ({_REPORTS_QUERY}){clause} "
            "GROUP BY risk_rate", params).fetchall()
        clause, params = _report_filters(*args)
        total, avg = conn.execute(
            f"SELECT COUNT(*), AVG(total_score) FROM ({_REPORTS_QUERY}){clause}", params
        ).fetchone()
        conn.execute("COMMIT")
    finally:
        conn.close()
    merged = {}
    for r in raw:
        value = r["risk_rate"]
        key = None if value is None else str(value).lower()
        spellings, n = merged.setdefault(key, ({}, [0]))
        spellings[value] = r["n"]
        n[0] += r["n"]
    risk_rates = []
    for key, (spellings, n) in merged.items():
        name = None if key is None else min(spellings, key=lambda v: (-spellings[v], str(v)))
        risk_rates.append({"risk_rate": name, "count": n[0]})
    risk_rates.sort(key=lambda x: (x["risk_rate"] is None, str(x["risk_rate"]).lower()))
    return {"total": total, "avg_total_score": avg, "statuses": status_counts,
            "risk_rates": risk_rates}


def get_report_summary(db_path, report_id):
    """Summary row (as in list_reports_page, plus version_count) for one report, or None."""
    conn = get_connection(db_path)
    try:
        return conn.execute(
            f"{_REPORTS_QUERY} WHERE id = ?", (report_id,)
        ).fetchone()
    finally:
        conn.close()


# --- Background jobs (D4): the jobs table is the queue; a separate worker process polls it ----

def _set_report_status(conn, report_id, project_id, new, job_id, actor=None):
    """Move a report to `new` inside an open transaction, with a status_changed event."""
    old = conn.execute("SELECT status FROM reports WHERE id = ?", (report_id,)).fetchone()["status"]
    conn.execute(
        "UPDATE reports SET status = ?, updated_at = ? WHERE id = ?", (new, _now(), report_id)
    )
    _audit(conn, "report.status_changed", "report", report_id, report_id=report_id,
           project_id=project_id, details={"from": old, "to": new, "job_id": job_id}, actor=actor)


def _fetch_job(conn, job_id):
    return conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()


def _leased_job(conn, job_id, worker_id):
    """The job row if this worker still holds the lease, else ConflictError."""
    job = _fetch_job(conn, job_id)
    if job is None or job["status"] != "running" or job["worker_id"] != worker_id:
        raise ConflictError(f"Job {job_id} is no longer leased to worker {worker_id}.")
    return job


def get_job(db_path, job_id):
    conn = get_connection(db_path)
    try:
        return _fetch_job(conn, job_id)
    finally:
        conn.close()


def _active_project_job(conn, project_id, type=None):
    """The queued/running project-level job (report_id NULL) of the project, or None."""
    query = ("SELECT * FROM jobs WHERE project_id = ? AND report_id IS NULL "
             "AND status IN ('queued','running')")
    params = [project_id]
    if type is not None:
        query += " AND type = ?"
        params.append(type)
    return conn.execute(query, params).fetchone()


def _enqueue_regeneration(conn, report_id, resync, actor):
    """Queue a regenerate_report job inside an open write transaction. Returns the job row.

    Raises NotFoundError or ConflictError (ActiveJobError when a job is active). No row is
    written before a raise, so callers may catch and continue in the same transaction.
    """
    report = conn.execute(
        "SELECT r.id AS id, r.objectid AS objectid, r.project_id AS project_id, "
        "r.status AS status, COALESCE(r.profile, b.profile, 'default') AS profile "
        "FROM reports r LEFT JOIN projects b ON b.id = r.project_id WHERE r.id = ?",
        (report_id,),
    ).fetchone()
    if report is None:
        raise NotFoundError(f"no report with id {report_id}")
    if report["status"] == "archived":
        raise _SkipReport(f"Report {report_id} is archived.", "archived")
    if resync and source_of(report["objectid"]) != DEFAULT_SOURCE:
        raise _SkipReport(
            "Re-sync Eagle Cove reports with POST /projects/{id}/sync.", "resync_unsupported"
        )
    if resync and report["profile"] != "default":
        raise _SkipReport(
            f"Re-sync is only supported for the default profile, not {report['profile']!r}.",
            "resync_unsupported",
        )
    if report["project_id"] is not None and _active_project_job(
            conn, report["project_id"], "sync_project_source") is not None:
        raise _SkipReport(
            f"Project {report['project_id']} is syncing its source layer; try again when it finishes.",
            "project_sync_active",
        )
    active = conn.execute(
        "SELECT * FROM jobs WHERE report_id = ? AND status IN ('queued','running')",
        (report_id,),
    ).fetchone()
    if active is not None:
        raise ActiveJobError(
            f"Report {report_id} already has an active job ({active['id']}).", active
        )
    now = _now()
    try:
        cur = conn.execute(
            "INSERT INTO jobs (type, report_id, project_id, payload_json, status, created_at) "
            "VALUES ('regenerate_report', ?, ?, ?, 'queued', ?)",
            (report_id, report["project_id"], json.dumps({"resync": bool(resync)}), now),
        )
    except sqlite3.IntegrityError:
        active = conn.execute(
            "SELECT * FROM jobs WHERE report_id = ? AND status IN ('queued','running')",
            (report_id,),
        ).fetchone()
        raise ActiveJobError(f"Report {report_id} already has an active job.", active)
    job_id = cur.lastrowid
    _audit(conn, "job.enqueued", "job", job_id, report_id=report_id,
           project_id=report["project_id"],
           details={"job_id": job_id, "resync": bool(resync)}, actor=actor)
    _set_report_status(conn, report_id, report["project_id"], "queued", job_id, actor)
    return _fetch_job(conn, job_id)


def enqueue_regeneration(db_path, report_id, resync=False, actor=None):
    """Queue a regenerate_report job and move the report to 'queued'. Returns the job row.

    Raises NotFoundError, ConflictError (archived, resync on a non-default profile or an
    Eagle Cove report, or the project is syncing its source) or ActiveJobError (a queued/running
    job exists; `.job` is that row).
    """
    with _write_txn(db_path) as conn:
        return _enqueue_regeneration(conn, report_id, resync, actor)


def _bulk_enqueue(conn, items, actor):
    """items: [(report_id, resync)]. Enqueue each, skipping what cannot be queued."""
    project_of = {}
    for report_id, _ in items:
        row = conn.execute("SELECT project_id FROM reports WHERE id = ?", (report_id,)).fetchone()
        project_of[report_id] = row["project_id"] if row else None
    enqueued, skipped = [], []
    for report_id, resync in items:
        try:
            job = _enqueue_regeneration(conn, report_id, resync, actor)
        except NotFoundError:
            skipped.append({"report_id": report_id, "reason": "not_found"})
        except ActiveJobError as exc:
            skipped.append({"report_id": report_id, "reason": "active_job",
                            "job_id": exc.job["id"] if exc.job is not None else None})
        except _SkipReport as exc:
            skipped.append({"report_id": report_id, "reason": exc.reason})
        else:
            enqueued.append({"report_id": report_id, "job_id": job["id"]})
    per_project = {}
    for entry in enqueued:
        per_project.setdefault(project_of[entry["report_id"]], [0, 0])[0] += 1
    for entry in skipped:
        per_project.setdefault(project_of.get(entry["report_id"]), [0, 0])[1] += 1
    for project_id, (count, n_skipped) in per_project.items():
        if project_id is not None:
            _audit(conn, "project.regenerate_requested", "project", project_id, project_id=project_id,
                   details={"count": count, "skipped": n_skipped}, actor=actor)
    return {"enqueued": enqueued, "skipped": skipped}


def enqueue_bulk_regeneration(db_path, report_ids, resync=False, actor=None):
    """Queue one regenerate_report job per report in a single transaction.

    Returns {"enqueued": [{report_id, job_id}], "skipped": [{report_id, reason[, job_id]}]}.
    Reasons: not_found, archived, active_job, resync_unsupported, project_sync_active.
    """
    ids = list(dict.fromkeys(report_ids))
    with _write_txn(db_path) as conn:
        return _bulk_enqueue(conn, [(i, resync) for i in ids], actor)


def _require_project(conn, project_id):
    project = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if project is None:
        raise NotFoundError(f"no project with id {project_id}")
    return project


def enqueue_project_regeneration(db_path, project_id, report_ids=None, statuses=None,
                               resync=False, actor=None):
    """Bulk-regenerate a project (or a subset). Targets are resolved and enqueued atomically.

    Default targets: every non-archived report in the project. Raises NotFoundError (project) and
    SelectionError (`report_ids` outside the project, or nothing selected).
    """
    with _write_txn(db_path) as conn:
        _require_project(conn, project_id)
        members = conn.execute(
            "SELECT id, status FROM reports WHERE project_id = ? ORDER BY id", (project_id,)
        ).fetchall()
        by_id = {r["id"]: r["status"] for r in members}
        if report_ids is not None:
            outside = [i for i in dict.fromkeys(report_ids) if i not in by_id]
            if outside:
                raise SelectionError(
                    f"Reports not in project {project_id}: {outside}.", {"report_ids": outside}
                )
            targets = list(dict.fromkeys(report_ids))
        else:
            targets = [i for i, st in by_id.items() if st != "archived"]
        if statuses is not None:
            targets = [i for i in targets if by_id[i] in statuses]
        if not targets:
            raise SelectionError("No reports match the selection.")
        return _bulk_enqueue(conn, [(i, resync) for i in targets], actor)


def retry_failed_project(db_path, project_id, actor=None):
    """Re-enqueue the project's failed reports, each with its last job's resync flag.

    Raises NotFoundError (project) and ConflictError when no report is failed.
    """
    with _write_txn(db_path) as conn:
        _require_project(conn, project_id)
        failed = conn.execute(
            "SELECT id FROM reports WHERE project_id = ? AND status = 'failed' ORDER BY id",
            (project_id,),
        ).fetchall()
        if not failed:
            raise ConflictError(f"Project {project_id} has no failed reports.")
        items = []
        for r in failed:
            last = conn.execute(
                "SELECT payload_json FROM jobs WHERE report_id = ? AND type = 'regenerate_report' "
                "ORDER BY id DESC LIMIT 1", (r["id"],),
            ).fetchone()
            resync = bool(json.loads(last["payload_json"] or "{}").get("resync")) if last else False
            items.append((r["id"], resync))
        return _bulk_enqueue(conn, items, actor)


def claim_next_job(db_path, worker_id, now=None):
    """Atomically claim the oldest due queued job; returns its row or None."""
    now = now or _now()
    with _write_txn(db_path) as conn:
        job = conn.execute(
            "SELECT * FROM jobs WHERE status = 'queued' AND (run_after IS NULL OR run_after <= ?) "
            "ORDER BY COALESCE(run_after, created_at), id LIMIT 1",
            (now,),
        ).fetchone()
        if job is None:
            return None
        conn.execute(
            "UPDATE jobs SET status = 'running', attempts = attempts + 1, worker_id = ?, "
            "heartbeat_at = ?, started_at = COALESCE(started_at, ?) WHERE id = ?",
            (worker_id, now, now, job["id"]),
        )
        # Only a regeneration changes the report's status; an AI job leaves it ready.
        if job["type"] == "regenerate_report":
            _set_report_status(conn, job["report_id"], job["project_id"], "generating", job["id"],
                               actor=WORKER_ACTOR)
        return _fetch_job(conn, job["id"])


def heartbeat_job(db_path, job_id, worker_id, progress=None):
    """Refresh the lease (and progress when given). ConflictError if the lease was lost."""
    with _write_txn(db_path) as conn:
        _leased_job(conn, job_id, worker_id)
        if progress is None:
            conn.execute("UPDATE jobs SET heartbeat_at = ? WHERE id = ?", (_now(), job_id))
        else:
            conn.execute(
                "UPDATE jobs SET heartbeat_at = ?, progress_json = ? WHERE id = ?",
                (_now(), json.dumps(progress), job_id),
            )


def complete_regeneration(db_path, job_id, worker_id, objectid, data, finalize_storage,
                          notes, actor=None, stage_cover=None, map_settings=None,
                          queue_ai_edit=False, lookup_failures=(), general_notes=(),
                          property_owner=None):
    """Publish a regenerated version in one transaction. Returns the new version number.

    `finalize_storage(version) -> storage_path` runs under the write lock (it moves the staged
    files into place); if anything later fails the transaction rolls back and no row points
    at the files. Overrides are not changed; the new version snapshots them.
    `stage_cover(upload_path) -> relpath` (optional) also runs under the lock, before
    finalize_storage, when the report's cover is an upload: it copies that image into the
    staged files so the version keeps its own cover (#114).
    `map_settings` is what the version's map drew, `lookup_failures` the lookups that failed,
    `general_notes` the GENERAL NOTES points and `property_owner` the parcel's owner (see
    _insert_version).
    `queue_ai_edit` queues an ai_edit job when this is the report's first version (#170); later
    versions run the edit only on request.
    """
    with _write_txn(db_path) as conn:
        job = _leased_job(conn, job_id, worker_id)
        next_version = conn.execute(
            "SELECT COALESCE(MAX(version), 0) + 1 FROM report_versions WHERE report_id = ?",
            (job["report_id"],),
        ).fetchone()[0]
        cover = conn.execute(
            "SELECT cover_source, cover_upload_path FROM reports WHERE id = ?",
            (job["report_id"],),
        ).fetchone()
        cover_image_path = None
        if stage_cover is not None and cover["cover_source"] == "upload":
            cover_image_path = stage_cover(cover["cover_upload_path"])
        storage_path = finalize_storage(next_version)
        report_id, version = _insert_version(
            conn, objectid, data, storage_path, actor, extra_details={"job_id": job_id},
            cover_image_path=cover_image_path,
            map_settings=map_settings, lookup_failures=lookup_failures,
            general_notes=general_notes, property_owner=property_owner,
        )
        if report_id != job["report_id"] or version != next_version:
            raise RuntimeError(f"Job {job_id} produced a version for the wrong report.")
        # _insert_version already set the report 'ready'; record the transition.
        _audit(conn, "report.status_changed", "report", report_id, report_id=report_id,
               project_id=job["project_id"],
               details={"from": "generating", "to": "ready", "job_id": job_id}, actor=actor)
        overrides = [
            r["field"] for r in conn.execute(
                "SELECT field FROM report_overrides WHERE report_id = ? ORDER BY field",
                (report_id,),
            )
        ]
        prior = json.loads(job["progress_json"] or "{}")
        total = prior.get("total") or 1
        progress = {
            "stage": "done", "completed": total, "total": total,
            "result": {
                "version": version, "storage_path": storage_path,
                "notes": list(notes), "overrides": overrides,
            },
        }
        conn.execute(
            "UPDATE jobs SET status = 'succeeded', progress_json = ?, error = NULL, "
            "finished_at = ?, heartbeat_at = ? WHERE id = ?",
            (json.dumps(progress), _now(), _now(), job_id),
        )
        if queue_ai_edit and version == 1:
            _insert_ai_job(conn, "ai_edit", report_id, job["project_id"], False, actor)
        return version


def _requeue_or_fail(conn, job, error, retry_at, actor=None):
    """Retry (job back to queued) when allowed, else fail. Returns the new job status."""
    retry = retry_at is not None and job["attempts"] < job["max_attempts"]
    if retry:
        conn.execute(
            "UPDATE jobs SET status = 'queued', run_after = ?, worker_id = NULL, error = ? "
            "WHERE id = ?",
            (retry_at, error, job["id"]),
        )
        action, new_report_status = "job.retry_scheduled", "queued"
        details = {"job_id": job["id"], "attempt": job["attempts"], "error": error,
                   "run_after": retry_at}
    else:
        conn.execute(
            "UPDATE jobs SET status = 'failed', error = ?, finished_at = ? WHERE id = ?",
            (error, _now(), job["id"]),
        )
        action, new_report_status = "job.failed", "failed"
        details = {"job_id": job["id"], "attempt": job["attempts"], "error": error}
    _audit(conn, action, "job", job["id"], report_id=job["report_id"],
           project_id=job["project_id"], details=details, actor=actor)
    if job["type"] == "regenerate_report":
        _set_report_status(conn, job["report_id"], job["project_id"], new_report_status,
                           job["id"], actor)
    return "queued" if retry else "failed"


def fail_job(db_path, job_id, worker_id, error, retry_at=None, actor=None):
    """Record a failed attempt: schedule a retry at `retry_at` if attempts remain, else fail.

    Returns the job's new status. ConflictError if the lease was lost.
    """
    with _write_txn(db_path) as conn:
        job = _leased_job(conn, job_id, worker_id)
        return _requeue_or_fail(conn, job, error, retry_at, actor)


def sweep_stale_jobs(db_path, stale_before, now=None):
    """Requeue (or fail, when out of attempts) running jobs whose heartbeat is older than
    `stale_before`. Returns the swept job ids."""
    now = now or _now()
    swept = []
    with _write_txn(db_path) as conn:
        stale = conn.execute(
            "SELECT * FROM jobs WHERE status = 'running' AND heartbeat_at < ? ORDER BY id",
            (stale_before,),
        ).fetchall()
        for job in stale:
            _requeue_or_fail(conn, job, "worker stopped responding", now)
            swept.append(job["id"])
    return swept


# --- Projects (#10): creation, project-level jobs, import, progress, summary rows ------------------

def _enqueue_project_job(conn, project, type, payload, actor):
    """Insert a project-level job (report_id NULL) inside an open write transaction."""
    if type not in PROJECT_JOB_TYPES:
        raise ValueError(f"not a project job type: {type!r}")
    project_id = project["id"]
    if project["profile"] != "eagle_cove":
        raise ConflictError(
            f"Project {project_id} has profile {project['profile']!r}; {type} needs 'eagle_cove'."
        )
    active = _active_project_job(conn, project_id)
    if active is not None:
        raise ActiveJobError(f"Project {project_id} already has an active job ({active['id']}).", active)
    if type == "sync_project_source":
        if project["source_layer_key"] is None:
            raise ConflictError(f"Project {project_id} has no source layer to sync.")
        busy = conn.execute(
            "SELECT 1 FROM jobs WHERE project_id = ? AND report_id IS NOT NULL "
            "AND status IN ('queued','running') LIMIT 1", (project_id,),
        ).fetchone()
        if busy is not None:
            raise ConflictError(
                f"Project {project_id} has report jobs in progress; wait for them before syncing."
            )
    try:
        cur = conn.execute(
            "INSERT INTO jobs (type, report_id, project_id, payload_json, status, created_at) "
            "VALUES (?, NULL, ?, ?, 'queued', ?)",
            (type, project_id, json.dumps(payload), _now()),
        )
    except sqlite3.IntegrityError:
        raise ActiveJobError(
            f"Project {project_id} already has an active job.", _active_project_job(conn, project_id)
        )
    job_id = cur.lastrowid
    _audit(conn, "job.enqueued", "job", job_id, project_id=project_id,
           details={"job_id": job_id, "type": type}, actor=actor)
    return _fetch_job(conn, job_id)


def enqueue_project_job(db_path, project_id, type, payload, actor=None):
    """Queue a project-level job (sync_project_source or project_summary). Returns the job row.

    Raises NotFoundError, ConflictError (project is not eagle_cove, or a sync is requested while
    report jobs are active) or ActiveJobError (another project-level job is active).
    """
    with _write_txn(db_path) as conn:
        return _enqueue_project_job(conn, _require_project(conn, project_id), type, payload, actor)


def _resolve_selection(conn, objectids, report_ids, profile):
    """Resolve to (objectid, existing report row or None) pairs, validating sign vs profile and
    that an eagle_cove selection comes from one source layer."""
    pairs = []
    if objectids is not None:
        ids = list(dict.fromkeys(objectids))
        known = {
            r["objectid"] for r in conn.execute(
                f"SELECT objectid FROM features WHERE objectid IN ({','.join('?' * len(ids))})",
                ids,
            )
        } if ids else set()
        unknown = [i for i in ids if i not in known]
        if unknown:
            raise SelectionError("Some objectids have no synced feature.", {"objectids": unknown})
        for oid in ids:
            pairs.append((oid, conn.execute(
                "SELECT id, objectid, project_id, status FROM reports WHERE objectid = ?", (oid,)
            ).fetchone()))
    else:
        ids = list(dict.fromkeys(report_ids))
        missing = []
        for rid in ids:
            row = conn.execute(
                "SELECT id, objectid, project_id, status FROM reports WHERE id = ?", (rid,)
            ).fetchone()
            if row is None:
                missing.append(rid)
            else:
                pairs.append((row["objectid"], row))
        if missing:
            raise SelectionError("Some reports do not exist.", {"report_ids": missing})
    wanted = EAGLE_COVE_SOURCE if profile == "eagle_cove" else DEFAULT_SOURCE
    wrong = [oid for oid, _ in pairs if source_of(oid) != wanted]
    if wrong:
        raise SelectionError(
            f"A {profile!r} project can only hold {wanted!r} properties.", {"objectids": wrong}
        )
    if profile == "eagle_cove" and pairs:
        first = layer_key_of(pairs[0][0])
        other = [oid for oid, _ in pairs if layer_key_of(oid) != first]
        if other:
            raise SelectionError(
                "An 'eagle_cove' project can only hold properties of one source layer.",
                {"objectids": other},
            )
    return pairs


def create_project_with_reports(db_path, name, profile="default", objectids=None, report_ids=None,
                              source=None, actor=None, template="home", prepared_for=None):
    """Create a project and populate it in one transaction. Returns (project_id, job_row or None).

    Exactly one of `objectids` (properties with a synced feature; reports are created or
    attached), `report_ids` (existing reports) or `source` (the URL of an Eagle Cove-schema
    layer, or EAGLE_COVE_SOURCE for the Eagle Cove HA layer; the project starts empty and a sync_project_source job is queued) is required. An
    eagle_cove project imports from the layer of its properties, else from the Eagle Cove HA
    layer.

    Raises SelectionError (unknown or wrong-source ids), ProjectConflictError (a report is
    archived or already in another project; `.report_ids`), ConflictError (duplicate name).
    """
    _check_profile(profile)
    _check_template(template)
    if sum(x is not None for x in (objectids, report_ids, source)) != 1:
        raise ValueError("exactly one of objectids, report_ids, source is required")
    if source is not None and profile != "eagle_cove":
        raise ValueError(f"source {source!r} needs profile 'eagle_cove'")
    with _write_txn(db_path) as conn:
        pairs = []
        layer_key = EAGLE_COVE_LAYER_KEY if profile == "eagle_cove" else None
        if source == EAGLE_COVE_SOURCE:
            layer_key = EAGLE_COVE_LAYER_KEY
        elif source is not None:
            layer_key = _source_layer_key(conn, source)
        else:
            pairs = _resolve_selection(conn, objectids, report_ids, profile)
            if profile == "eagle_cove" and pairs:
                layer_key = layer_key_of(pairs[0][0])
            archived = [r["id"] for _, r in pairs if r is not None and r["status"] == "archived"]
            elsewhere = [r["id"] for _, r in pairs
                         if r is not None and r["project_id"] is not None
                         and r["status"] != "archived"]
            if archived:
                raise ProjectConflictError("Some reports are archived.", archived)
            if elsewhere:
                raise ProjectConflictError("Some reports already belong to another project.", elsewhere)
        try:
            project_id = _insert_project(conn, name, profile, layer_key, actor, template,
                                     prepared_for)
        except sqlite3.IntegrityError:
            raise ConflictError(f"A project named {name!r} already exists.")
        if source is not None:
            project = _require_project(conn, project_id)
            job = _enqueue_project_job(conn, project, "sync_project_source", {"where": "1=1"}, actor)
            return project_id, job
        created, attached = [], []
        for oid, row in pairs:
            if row is None:
                created.append(_create_report(conn, oid, project_id, None, actor))
            else:
                conn.execute(
                    "UPDATE reports SET project_id = ?, updated_at = ? WHERE id = ?",
                    (project_id, _now(), row["id"]),
                )
                attached.append(row["id"])
        _audit(conn, "project.reports_added", "project", project_id, project_id=project_id,
               details={"report_ids": created + attached, "created": created,
                        "attached": attached}, actor=actor)
        return project_id, None


def ensure_default_projects(db_path, projects):
    """Create each (name, source) eagle_cove project that no project is named after yet, queueing
    its sync_project_source job. Returns the new project ids."""
    conn = get_connection(db_path)
    try:
        names = {row["name"] for row in conn.execute("SELECT name FROM projects")}
    finally:
        conn.close()
    created = []
    for name, source in projects:
        if name in names:
            continue
        try:
            project_id, _ = create_project_with_reports(db_path, name, "eagle_cove", source=source)
        except ConflictError:  # another process created it first
            continue
        created.append(project_id)
    return created


def complete_project_job(db_path, job_id, worker_id, result, finalize_storage=None):
    """Mark a leased project-level job succeeded with `result`.

    `finalize_storage() -> relpath` (optional) runs under the write lock to move staged files
    into place; its relpath becomes result["storage_path"]. If anything fails the transaction
    rolls back and nothing references the files.
    """
    with _write_txn(db_path) as conn:
        job = _leased_job(conn, job_id, worker_id)
        if job["report_id"] is not None:
            raise ValueError(f"Job {job_id} is not a project-level job.")
        result = dict(result)
        if finalize_storage is not None:
            result["storage_path"] = finalize_storage()
        prior = json.loads(job["progress_json"] or "{}")
        total = prior.get("total") or 1
        now = _now()
        conn.execute(
            "UPDATE jobs SET status = 'succeeded', progress_json = ?, error = NULL, "
            "finished_at = ?, heartbeat_at = ? WHERE id = ?",
            (json.dumps({"stage": "done", "completed": total, "total": total, "result": result}),
             now, now, job_id),
        )
        if job["type"] == "project_summary":
            _audit(conn, "project.summary_generated", "project", job["project_id"],
                   project_id=job["project_id"], details={"job_id": job_id}, actor=WORKER_ACTOR)


def complete_project_sync(db_path, job_id, worker_id, project_id, features, id_field, synced_at,
                        actor=None):
    """Import features of the project's source layer into it and mark the sync job succeeded.

    Each feature with layer OBJECTID n is stored as features.objectid = layer_objectid(key, n)
    and gets a draft report in the project unless one exists. Reports of other projects are left alone (listed in
    `conflicts`; their feature is not touched either). Returns the job result dict.
    """
    with _write_txn(db_path) as conn:
        job = _leased_job(conn, job_id, worker_id)
        if job["project_id"] != project_id or job["report_id"] is not None:
            raise ValueError(f"Job {job_id} is not the sync job of project {project_id}.")
        layer_key = _require_project(conn, project_id)["source_layer_key"]
        if layer_key is None:
            raise ConflictError(f"Project {project_id} has no source layer to sync.")
        created = updated = 0
        conflicts, skipped, seen, building_ids = [], [], set(), []
        for feature in features:
            attrs = feature.get("attributes") or {}
            building_id = attrs.get("BuildingID")
            ha_oid = attrs.get(id_field)
            if isinstance(ha_oid, bool) or not isinstance(ha_oid, int) or ha_oid <= 0:
                skipped.append({"reason": "no objectid", "building_id": building_key(attrs)})
                continue
            if ha_oid >= LAYER_OID_SPAN:
                skipped.append({"reason": "objectid out of range",
                                "building_id": building_key(attrs)})
                continue
            objectid = layer_objectid(layer_key, ha_oid)
            seen.add(objectid)
            if building_id:
                building_ids.append(building_id)
            report = conn.execute(
                "SELECT id, project_id FROM reports WHERE objectid = ?", (objectid,)
            ).fetchone()
            if report is not None and report["project_id"] not in (None, project_id):
                conflicts.append(report["id"])
                continue
            geometry = feature.get("geometry") or {}
            conn.execute(
                """
                INSERT INTO features (objectid, attributes, lat, lon, synced_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(objectid) DO UPDATE SET
                    attributes = excluded.attributes, lat = excluded.lat,
                    lon = excluded.lon, synced_at = excluded.synced_at
                """,
                (objectid, json.dumps(attrs), geometry.get("y"), geometry.get("x"), synced_at),
            )
            if report is None:
                _create_report(conn, objectid, project_id, None, actor)
                created += 1
            else:
                if report["project_id"] is None:
                    conn.execute(
                        "UPDATE reports SET project_id = ?, updated_at = ? WHERE id = ?",
                        (project_id, _now(), report["id"]),
                    )
                updated += 1
        missing = [
            r["objectid"] for r in conn.execute(
                "SELECT objectid FROM reports WHERE project_id = ? AND objectid < 0 "
                "AND status != 'archived' ORDER BY objectid DESC", (project_id,))
            if layer_key_of(r["objectid"]) == layer_key and r["objectid"] not in seen
        ]
        counts = {}
        for b in building_ids:
            counts[b] = counts.get(b, 0) + 1
        result = {
            "created": created, "updated": updated, "conflicts": conflicts, "missing": missing,
            "skipped": skipped,
            "duplicate_building_ids": sorted(b for b, n in counts.items() if n > 1),
        }
        prior = json.loads(job["progress_json"] or "{}")
        total = prior.get("total") or 1
        now = _now()
        conn.execute(
            "UPDATE jobs SET status = 'succeeded', progress_json = ?, error = NULL, "
            "finished_at = ?, heartbeat_at = ? WHERE id = ?",
            (json.dumps({"stage": "done", "completed": total, "total": total, "result": result}),
             now, now, job_id),
        )
        _audit(conn, "project.synced", "project", project_id, project_id=project_id,
               details={"job_id": job_id, "created": created, "updated": updated,
                        "conflicts": len(conflicts), "missing": len(missing),
                        "skipped": len(skipped)}, actor=actor or worker_id)
        return result


def _status_counts(conn, project_id):
    counts = dict.fromkeys(STATUSES, 0)
    for r in conn.execute(
            "SELECT status, COUNT(*) AS n FROM reports WHERE project_id = ? GROUP BY status",
            (project_id,)):
        counts[r["status"]] = r["n"]
    return counts


def _job_result(job):
    progress = json.loads(job["progress_json"] or "null") or {}
    return progress.get("result")


def _latest_summary_result(conn, project_id):
    """The result of the project's latest succeeded project_summary job, or None."""
    summary_job = conn.execute(
        "SELECT * FROM jobs WHERE project_id = ? AND report_id IS NULL AND type = 'project_summary' "
        "AND status = 'succeeded' ORDER BY id DESC LIMIT 1", (project_id,),
    ).fetchone()
    return _job_result(summary_job) if summary_job else None


def _source_layer_url(conn, layer_key):
    row = conn.execute("SELECT url FROM source_layers WHERE key = ?", (layer_key,)).fetchone()
    return None if row is None else row["url"]


def _project_view(conn, project):
    counts = _status_counts(conn, project["id"])
    summary_url = (_latest_summary_result(conn, project["id"]) or {}).get("url")
    return {
        "id": project["id"], "name": project["name"], "profile": project["profile"],
        "source_url": _source_layer_url(conn, project["source_layer_key"]),
        "template": project["template"], "prepared_for": project["prepared_for"],
        "created_at": project["created_at"],
        "report_count": sum(v for k, v in counts.items() if k != "archived"),
        "counts": counts, "active_job": _active_project_job(conn, project["id"]),
        "summary_url": summary_url,
    }


def update_project(db_path, project_id, changes, actor=None):
    """Set a project's template and/or prepared_for (the keys of `changes`), with a
    project.updated event listing the fields that changed. Raises NotFoundError."""
    unknown = set(changes) - {"template", "prepared_for"}
    if unknown:
        raise ValueError(f"unknown project fields {sorted(unknown)}")
    if "template" in changes:
        _check_template(changes["template"])
    with _write_txn(db_path) as conn:
        project = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if project is None:
            raise NotFoundError(f"project {project_id} not found")
        changed = {k: {"from": project[k], "to": v} for k, v in changes.items() if project[k] != v}
        if not changed:
            return
        # Column names come from the fixed set checked above.
        conn.execute(
            f"UPDATE projects SET {', '.join(f'{k} = ?' for k in changed)} WHERE id = ?",
            (*(c["to"] for c in changed.values()), project_id),
        )
        _audit(conn, "project.updated", "project", project_id, project_id=project_id, details=changed,
               actor=actor)


PROJECT_SORT_COLUMNS = {"id": "id", "name": "name", "created_at": "created_at"}


def get_project(db_path, project_id):
    """Project with report counts, its active project-level job row and summary_url; or None."""
    conn = get_connection(db_path)
    try:
        project = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        return _project_view(conn, project) if project else None
    finally:
        conn.close()


def list_projects_page(db_path, *, sort=(("created_at", True),), limit=25, offset=0):
    """One page of project views (as get_project) plus the total."""
    order = _page_order(sort, PROJECT_SORT_COLUMNS, "id")
    conn = get_connection(db_path)
    try:
        total = conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM projects ORDER BY {order} LIMIT ? OFFSET ?", (limit, offset)
        ).fetchall()
        return [_project_view(conn, b) for b in rows], total
    finally:
        conn.close()


def get_project_progress(db_path, project_id):
    """Status aggregate for a project: counts, failures with their last job error, project jobs.

    Raises NotFoundError. All reads share one snapshot.
    """
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN")
        if conn.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone() is None:
            raise NotFoundError(f"no project with id {project_id}")
        counts = _status_counts(conn, project_id)
        failures = []
        for r in conn.execute(
                "SELECT r.id AS id, r.objectid AS objectid, "
                "COALESCE(f.attributes, "
                "  (SELECT source_attributes_json FROM report_versions v WHERE v.report_id = r.id "
                "   ORDER BY v.version DESC LIMIT 1)) AS attrs "
                "FROM reports r LEFT JOIN features f ON f.objectid = r.objectid "
                "WHERE r.project_id = ? AND r.status = 'failed' ORDER BY r.id", (project_id,)):
            job = conn.execute(
                "SELECT id, error, finished_at FROM jobs WHERE report_id = ? "
                "AND type = 'regenerate_report' ORDER BY id DESC "
                "LIMIT 1", (r["id"],),
            ).fetchone()
            attrs = json.loads(r["attrs"]) if r["attrs"] else {}
            failures.append({
                "report_id": r["id"], "objectid": r["objectid"],
                "building_id": attrs.get("BuildingID"), "address": attrs.get("UTAddPtID"),
                "job_id": job["id"] if job else None, "error": job["error"] if job else None,
                "finished_at": job["finished_at"] if job else None,
            })
        active_jobs = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE project_id = ? AND report_id IS NOT NULL "
            "AND status IN ('queued','running')", (project_id,),
        ).fetchone()[0]
        project_jobs = {}
        for type in PROJECT_JOB_TYPES:
            job = conn.execute(
                "SELECT id, status, error, finished_at FROM jobs WHERE project_id = ? "
                "AND report_id IS NULL AND type = ? ORDER BY id DESC LIMIT 1", (project_id, type),
            ).fetchone()
            project_jobs[type] = dict(job) if job else None
        conn.execute("COMMIT")
    finally:
        conn.close()
    return {
        "counts": counts,
        "total": sum(v for k, v in counts.items() if k != "archived"),
        "done": counts["queued"] == 0 and counts["generating"] == 0,
        "failures": failures, "active_jobs": active_jobs, "project_jobs": project_jobs,
    }


def list_project_summary_rows(db_path, project_id):
    """One row per non-archived report in the project, for the summary sheet.

    attrs is the latest version's source snapshot, else the synced feature's attributes;
    overrides is that version's override snapshot ({} without a version). Raises NotFoundError.
    """
    conn = get_connection(db_path)
    try:
        if conn.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone() is None:
            raise NotFoundError(f"no project with id {project_id}")
        rows = conn.execute(
            "SELECT r.id AS report_id, r.objectid AS objectid, f.lat AS lat, f.lon AS lon, "
            "v.version AS version, v.source_attributes_json AS snapshot, "
            "v.overrides_json AS overrides, f.attributes AS live FROM reports r "
            "LEFT JOIN features f ON f.objectid = r.objectid "
            "LEFT JOIN report_versions v ON v.report_id = r.id AND v.version = "
            "  (SELECT MAX(version) FROM report_versions WHERE report_id = r.id) "
            "WHERE r.project_id = ? AND r.status != 'archived' ORDER BY r.id", (project_id,),
        ).fetchall()
    finally:
        conn.close()
    result = []
    for r in rows:
        raw = r["snapshot"] or r["live"]
        result.append({
            "report_id": r["report_id"], "objectid": r["objectid"],
            "attrs": json.loads(raw) if raw else {}, "lat": r["lat"], "lon": r["lon"],
            "overrides": json.loads(r["overrides"] or "{}"),
            "has_version": r["version"] is not None,
        })
    return result


def latest_project_summary(db_path, project_id):
    """(storage_path, file) of the project's latest generated summary sheet, or None.

    Raises NotFoundError for an unknown project.
    """
    conn = get_connection(db_path)
    try:
        _require_project(conn, project_id)
        result = _latest_summary_result(conn, project_id) or {}
    finally:
        conn.close()
    if not result.get("storage_path") or not result.get("file"):
        return None
    return result["storage_path"], result["file"]


def list_project_export_rows(db_path, project_id):
    """(project, rows) for the project export: rows has one entry per non-archived report, by id.

    version and storage_path are the latest version's (None without one); attrs is that
    version's source snapshot, else the synced feature's attributes. Raises NotFoundError.
    """
    conn = get_connection(db_path)
    try:
        project = _require_project(conn, project_id)
        rows = conn.execute(
            "SELECT r.id AS report_id, r.objectid AS objectid, v.version AS version, "
            "v.storage_path AS storage_path, v.source_attributes_json AS snapshot, "
            "f.attributes AS live FROM reports r "
            "LEFT JOIN features f ON f.objectid = r.objectid "
            "LEFT JOIN report_versions v ON v.report_id = r.id AND v.version = "
            "  (SELECT MAX(version) FROM report_versions WHERE report_id = r.id) "
            "WHERE r.project_id = ? AND r.status != 'archived' ORDER BY r.id", (project_id,),
        ).fetchall()
    finally:
        conn.close()
    result = []
    for r in rows:
        raw = r["snapshot"] or r["live"]
        result.append({
            "report_id": r["report_id"], "objectid": r["objectid"], "version": r["version"],
            "storage_path": r["storage_path"], "attrs": json.loads(raw) if raw else {},
        })
    return dict(project), result


# --- AI results and provenance (#169) ---------------------------------------------------------

AI_FUNCTIONS = ("edit-findings", "summary")
# updated_by of a field the AI wrote last (the accepting user is on the audit event).
AI_ACTOR = "system:ai"
# Provenance states of an AI-writable report field.
FIELD_STATES = ("ai", "ai-edited-by-human", "stale", "human")


def _ai_result_view(row):
    result = dict(row)
    result["output"] = json.loads(result.pop("output_json"))
    result["flags"] = json.loads(result.pop("flags_json"))
    return result


def _fetch_ai_result(conn, result_id):
    row = conn.execute("SELECT * FROM ai_results WHERE id = ?", (result_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"no AI result with id {result_id}")
    return row


def save_ai_result(db_path, report_id, function, result, input_hash, actor=None):
    """Store an ai_client.AIResult as soon as it completes; returns the new result id.

    The result is pending_review until accepted or rejected. Its flags are the output's
    `flags` (the edit function's; the summary has none).
    """
    with _write_txn(db_path) as conn:
        return _insert_ai_result(conn, report_id, function, result, input_hash, actor)


def _insert_ai_result(conn, report_id, function, result, input_hash, actor):
    if function not in AI_FUNCTIONS:
        raise ValueError(f"unknown AI function {function!r}")
    report = _get_report_row(conn, report_id)
    result_id = conn.execute(
        "INSERT INTO ai_results (report_id, function, prompt_version, model, input_hash, "
        "output_json, user_message, input_tokens, output_tokens, cache_read_tokens, "
        "cache_write_tokens, flags_json, created_by, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            report_id, function, result.prompt_version, result.model, input_hash,
            json.dumps(result.output), result.user_message, result.input_tokens,
            result.output_tokens, result.cache_read_tokens, result.cache_write_tokens,
            json.dumps(result.output.get("flags") or []), actor, _now(),
        ),
    ).lastrowid
    _audit(conn, "ai.run", "ai_result", result_id, report_id=report_id,
           project_id=report["project_id"], actor=actor, details={
               "function": function, "prompt_version": result.prompt_version,
               "model": result.model, "input_hash": input_hash,
               "input_tokens": result.input_tokens, "output_tokens": result.output_tokens,
               "cache_read_tokens": result.cache_read_tokens,
               "cache_write_tokens": result.cache_write_tokens,
           })
    return result_id


def get_ai_result(db_path, result_id):
    """The result as a dict with `output` and `flags` decoded. Raises NotFoundError."""
    conn = get_connection(db_path)
    try:
        return _ai_result_view(_fetch_ai_result(conn, result_id))
    finally:
        conn.close()


def latest_ai_result(db_path, report_id, function, prompt_version, model):
    """The newest result for the key (report_id, function, prompt_version, model), or None.
    prompt_version None: of any prompt version."""
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM ai_results WHERE report_id = ? AND function = ? "
            "AND (? IS NULL OR prompt_version = ?) AND model = ? ORDER BY id DESC LIMIT 1",
            (report_id, function, prompt_version, prompt_version, model),
        ).fetchone()
    finally:
        conn.close()
    return _ai_result_view(row) if row else None


def is_current(db_path, report_id, function, prompt_version, model, input_hash):
    """True when a result exists for the key and was generated from input_hash."""
    latest = latest_ai_result(db_path, report_id, function, prompt_version, model)
    return latest is not None and latest["input_hash"] == input_hash


def needs_ai_run(db_path, report_id, function, prompt_version, model, input_hash, force=False):
    """Whether to call the API: always with force, else only without a current result."""
    return force or not is_current(db_path, report_id, function, prompt_version, model,
                                   input_hash)


def accept_ai_result(db_path, result_id, fields, actor=None):
    """Accept a result and write the AI text of `fields` to the report.

    fields: {field: (original_text, ai_text)}, field names such as "item:<id>:finding",
    "note:<id>" or "summary:conclusion"; original_text is None for text the assessor never
    wrote. A field already written by an earlier result is replaced. Fields left out keep
    their current text, so edits can be accepted one at a time.
    """
    with _write_txn(db_path) as conn:
        result = _fetch_ai_result(conn, result_id)
        if result["status"] == "rejected":
            raise ConflictError(f"AI result {result_id} was rejected.")
        _accept_ai_fields(conn, result, fields, actor)


def _accept_ai_fields(conn, result, fields, actor):
    report = _get_report_row(conn, result["report_id"])
    now = _now()
    for field, (original, ai_text) in sorted(fields.items()):
        conn.execute(
            """
            INSERT INTO ai_fields (report_id, field, result_id, original_text, ai_text,
                                   text, updated_by, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(report_id, field) DO UPDATE SET
                result_id = excluded.result_id, original_text = excluded.original_text,
                ai_text = excluded.ai_text, text = excluded.text,
                updated_by = excluded.updated_by, updated_at = excluded.updated_at
            """,
            (report["id"], field, result["id"], original, ai_text, ai_text, AI_ACTOR, now),
        )
    conn.execute("UPDATE ai_results SET status = 'accepted' WHERE id = ?", (result["id"],))
    _audit(conn, "ai.accepted", "ai_result", result["id"], report_id=report["id"],
           project_id=report["project_id"], actor=actor,
           details={"function": result["function"], "fields": sorted(fields)})


def reject_ai_result(db_path, result_id, actor=None):
    """Reject a pending result; the report keeps its current text."""
    with _write_txn(db_path) as conn:
        result = _fetch_ai_result(conn, result_id)
        if result["status"] != "pending_review":
            raise ConflictError(f"AI result {result_id} is {result['status']}.")
        report = _get_report_row(conn, result["report_id"])
        conn.execute("UPDATE ai_results SET status = 'rejected' WHERE id = ?", (result_id,))
        _audit(conn, "ai.rejected", "ai_result", result_id, report_id=report["id"],
               project_id=report["project_id"], actor=actor,
               details={"function": result["function"]})


def _fetch_ai_field(conn, report_id, field):
    row = conn.execute(
        "SELECT * FROM ai_fields WHERE report_id = ? AND field = ?", (report_id, field)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"report {report_id} has no AI field {field!r}")
    return row


def _set_ai_field_text(conn, report_id, row, text, action, actor):
    report = _get_report_row(conn, report_id)
    conn.execute(
        "UPDATE ai_fields SET text = ?, updated_by = ?, updated_at = ? WHERE id = ?",
        (text, actor, _now(), row["id"]),
    )
    _audit(conn, action, "ai_field", row["id"], report_id=report_id,
           project_id=report["project_id"], actor=actor,
           details={"field": row["field"], "before": row["text"], "after": text})


def edit_ai_field(db_path, report_id, field, text, actor=None):
    """A person changes an AI field's text, which makes it ai-edited-by-human."""
    with _write_txn(db_path) as conn:
        row = _fetch_ai_field(conn, report_id, field)
        if text != row["text"]:
            _set_ai_field_text(conn, report_id, row, text, "ai.field_edited", actor)


def revert_ai_field(db_path, report_id, field, actor=None):
    """Put the assessor's original text back, which makes the field human again."""
    with _write_txn(db_path) as conn:
        row = _fetch_ai_field(conn, report_id, field)
        if row["original_text"] is None:
            raise ConflictError(f"AI field {field!r} has no original text to revert to.")
        _set_ai_field_text(conn, report_id, row, row["original_text"], "ai.reverted", actor)


def field_state(field, current_hash=None):
    """The provenance state of an ai_fields row joined with its result's input_hash.

    human: no AI text (field is None) or the original text was put back. stale: the AI
    result was generated from inputs other than current_hash; it is only displayed and never
    triggers an API call. ai-edited-by-human: a person changed the AI text. ai: unchanged.
    """
    if field is None:
        return "human"
    if field["text"] != field["ai_text"] and field["text"] == field["original_text"]:
        return "human"
    if current_hash is not None and field["input_hash"] != current_hash:
        return "stale"
    return "ai" if field["text"] == field["ai_text"] else "ai-edited-by-human"


def list_ai_fields(db_path, report_id, current_hashes=None):
    """The report's AI fields by name, each with its function and provenance `state`.

    current_hashes: {function: input hash of the report's current input}; a function left
    out is never stale. Fields the AI never wrote are absent (their state is human).
    """
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT f.*, r.function AS function, r.input_hash AS input_hash FROM ai_fields f "
            "JOIN ai_results r ON r.id = f.result_id WHERE f.report_id = ? ORDER BY f.field",
            (report_id,),
        ).fetchall()
    finally:
        conn.close()
    current_hashes = current_hashes or {}
    return {
        row["field"]: {**dict(row), "state": field_state(row, current_hashes.get(row["function"]))}
        for row in rows
    }


# --- AI jobs: edit (#170) and summary (#171) ----------------------------------------------------

def _insert_ai_job(conn, job_type, report_id, project_id, force, actor):
    """Queue an ai_edit or ai_summary job inside an open write transaction. ActiveJobError
    when the report already has a queued or running job."""
    try:
        job_id = conn.execute(
            "INSERT INTO jobs (type, report_id, project_id, payload_json, status, created_at) "
            "VALUES (?, ?, ?, ?, 'queued', ?)",
            (job_type, report_id, project_id, json.dumps({"force": bool(force)}), _now()),
        ).lastrowid
    except sqlite3.IntegrityError:
        active = conn.execute(
            "SELECT * FROM jobs WHERE report_id = ? AND status IN ('queued','running')",
            (report_id,),
        ).fetchone()
        raise ActiveJobError(f"Report {report_id} already has an active job ({active['id']}).",
                             active)
    _audit(conn, "job.enqueued", "job", job_id, report_id=report_id, project_id=project_id,
           details={"job_id": job_id, "type": job_type, "force": bool(force)}, actor=actor)
    return _fetch_job(conn, job_id)


def enqueue_ai_job(db_path, report_id, job_type, force=False, actor=None):
    """Queue an AI job (ai_edit or ai_summary) on the report's current version. Returns the
    job row.

    Raises NotFoundError, ConflictError (archived, or no version yet) or ActiveJobError.
    """
    with _write_txn(db_path) as conn:
        report = _get_report_row(conn, report_id)
        if report["status"] == "archived":
            raise ConflictError(f"Report {report_id} is archived.")
        if conn.execute("SELECT 1 FROM report_versions WHERE report_id = ?",
                        (report_id,)).fetchone() is None:
            raise ConflictError(f"Report {report_id} has no version yet; generate it first.")
        return _insert_ai_job(conn, job_type, report_id, report["project_id"], force, actor)


def queue_first_ai_summary(db_path, report_id, actor=None):
    """Queue the report's first ai_summary job, once (#171). Returns the job row, or None
    when the report already had a summary job or result, or has an active job."""
    with _write_txn(db_path) as conn:
        report = _get_report_row(conn, report_id)
        done = conn.execute(
            "SELECT 1 FROM jobs WHERE report_id = ? AND type = 'ai_summary' UNION ALL "
            "SELECT 1 FROM ai_results WHERE report_id = ? AND function = 'summary'",
            (report_id, report_id),
        ).fetchone()
        if done is not None or report["status"] == "archived":
            return None
        try:
            return _insert_ai_job(conn, "ai_summary", report_id, report["project_id"], False, actor)
        except ActiveJobError:
            return None


def latest_ai_job(db_path, report_id, job_type):
    """The report's newest job row of this type, or None."""
    conn = get_connection(db_path)
    try:
        return conn.execute(
            "SELECT * FROM jobs WHERE report_id = ? AND type = ? ORDER BY id DESC LIMIT 1",
            (report_id, job_type),
        ).fetchone()
    finally:
        conn.close()


def complete_ai_job(db_path, job_id, worker_id, function, result, input_hash, accept=None):
    """Mark a leased AI job succeeded. `result` is the ai_client.AIResult to save (in the same
    transaction), or the id of the current result that was kept without an API call.
    `accept(output) -> {field: (original, ai_text)}` accepts a saved result's fields at once
    (the summary has no review step). Returns the job result: {result_id, skipped}."""
    with _write_txn(db_path) as conn:
        job = _leased_job(conn, job_id, worker_id)
        if isinstance(result, int):
            outcome = {"result_id": result, "skipped": True}
        else:
            result_id = _insert_ai_result(conn, job["report_id"], function, result, input_hash,
                                          WORKER_ACTOR)
            if accept is not None:
                _accept_ai_fields(conn, _fetch_ai_result(conn, result_id), accept(result.output),
                                  WORKER_ACTOR)
            outcome = {"result_id": result_id, "skipped": False}
        now = _now()
        conn.execute(
            "UPDATE jobs SET status = 'succeeded', progress_json = ?, error = NULL, "
            "finished_at = ?, heartbeat_at = ? WHERE id = ?",
            (json.dumps({"stage": "done", "completed": 1, "total": 1, "result": outcome}),
             now, now, job_id),
        )
        return outcome


# --- Batch AI summaries (#174) ----------------------------------------------------------------

def ai_summary_report_ids(db_path):
    """Ids of the reports that are not archived and have at least one AI summary result."""
    conn = get_connection(db_path)
    try:
        return [r[0] for r in conn.execute(
            "SELECT DISTINCT r.id FROM reports r JOIN ai_results a ON a.report_id = r.id "
            "WHERE a.function = 'summary' AND r.status != 'archived' ORDER BY r.id")]
    finally:
        conn.close()


def enqueue_ai_summary_batch(db_path, payload, actor=None):
    """Queue an ai_summary_batch job (no report or project). ActiveJobError when one is already
    queued or running."""
    with _write_txn(db_path) as conn:
        active = conn.execute(
            "SELECT * FROM jobs WHERE type = 'ai_summary_batch' AND status IN ('queued','running')"
        ).fetchone()
        if active is not None:
            raise ActiveJobError(f"A batch summary job is already active ({active['id']}).",
                                 active)
        job_id = conn.execute(
            "INSERT INTO jobs (type, payload_json, status, created_at) "
            "VALUES ('ai_summary_batch', ?, 'queued', ?)",
            (json.dumps(payload), _now()),
        ).lastrowid
        _audit(conn, "job.enqueued", "job", job_id, actor=actor, details={
            "job_id": job_id, "type": "ai_summary_batch", "reports": len(payload["report_ids"]),
            "force": payload["force"]})
        return _fetch_job(conn, job_id)


def defer_job(db_path, job_id, worker_id, run_after, payload, progress):
    """Put a leased job back in the queue until run_after without using up an attempt (a job
    waiting on outside work, such as a Message Batch). Its payload and progress are replaced."""
    with _write_txn(db_path) as conn:
        _leased_job(conn, job_id, worker_id)
        conn.execute(
            "UPDATE jobs SET status = 'queued', attempts = attempts - 1, worker_id = NULL, "
            "run_after = ?, payload_json = ?, progress_json = ?, heartbeat_at = ? WHERE id = ?",
            (run_after, json.dumps(payload), json.dumps(progress), _now(), job_id),
        )


def max_ai_result_id(db_path):
    conn = get_connection(db_path)
    try:
        return conn.execute("SELECT COALESCE(MAX(id), 0) FROM ai_results").fetchone()[0]
    finally:
        conn.close()


def store_ai_summary(db_path, report_id, result, input_hash, fields):
    """Save a batch summary result and show its fields in the report at once (as
    complete_ai_job does for a single run). Returns the result id."""
    with _write_txn(db_path) as conn:
        result_id = _insert_ai_result(conn, report_id, "summary", result, input_hash,
                                      WORKER_ACTOR)
        _accept_ai_fields(conn, _fetch_ai_result(conn, result_id), fields, WORKER_ACTOR)
        return result_id
