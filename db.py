import json
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone

import migrations

PROFILES = ("default", "eagle_cove")
STATUSES = ("draft", "queued", "generating", "ready", "failed", "archived")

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


def _audit(conn, action, entity_type, entity_id=None, report_id=None, batch_id=None,
           details=None, actor=None):
    conn.execute(
        "INSERT INTO audit_events (occurred_at, actor, action, entity_type, entity_id, "
        "report_id, batch_id, details_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            _now(), actor, action, entity_type, entity_id, report_id, batch_id,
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


def create_batch(db_path, name, profile="default", actor=None):
    _check_profile(profile)
    with _write_txn(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO batches (name, profile, created_at) VALUES (?, ?, ?)",
            (name, profile, _now()),
        )
        batch_id = cur.lastrowid
        _audit(conn, "batch.created", "batch", batch_id, batch_id=batch_id,
               details={"name": name, "profile": profile}, actor=actor)
    return batch_id


def _create_report(conn, objectid, batch_id=None, profile=None, actor=None):
    now = _now()
    cur = conn.execute(
        "INSERT INTO reports (objectid, batch_id, profile, status, created_at, updated_at) "
        "VALUES (?, ?, ?, 'draft', ?, ?)",
        (objectid, batch_id, profile, now, now),
    )
    report_id = cur.lastrowid
    _audit(conn, "report.created", "report", report_id, report_id=report_id,
           batch_id=batch_id, details={"objectid": objectid}, actor=actor)
    return report_id


def create_report(db_path, objectid, batch_id=None, profile=None, actor=None):
    if profile is not None:
        _check_profile(profile)
    with _write_txn(db_path) as conn:
        return _create_report(conn, objectid, batch_id, profile, actor)


def set_report_status(db_path, report_id, status, actor=None):
    if status not in STATUSES:
        raise ValueError(f"invalid status {status!r}; expected one of {STATUSES}")
    with _write_txn(db_path) as conn:
        row = conn.execute(
            "SELECT status, batch_id FROM reports WHERE id = ?", (report_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"no report with id {report_id}")
        conn.execute(
            "UPDATE reports SET status = ?, updated_at = ? WHERE id = ?",
            (status, _now(), report_id),
        )
        _audit(conn, "report.status_changed", "report", report_id, report_id=report_id,
               batch_id=row["batch_id"], details={"from": row["status"], "to": status},
               actor=actor)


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
):
    """Append a new immutable version for the property. Returns (report_id, version)."""
    data = (
        parcel_acres, building_sqft, map_image_path, streetview_image_path,
        streetview_status, generated_at, in_wui_zone, fire_station_distance_mi,
        fire_station_name, historical_fires_json, site_slope_building_deg,
        site_slope_parcel_deg, locations_of_concern_json,
    )
    with _write_txn(db_path) as conn:
        report = conn.execute(
            "SELECT id, batch_id FROM reports WHERE objectid = ?", (objectid,)
        ).fetchone()
        if report is None:
            report_id = _create_report(conn, objectid, actor=actor)
            batch_id = None
        else:
            report_id, batch_id = report["id"], report["batch_id"]
        version = conn.execute(
            "SELECT COALESCE(MAX(version), 0) + 1 FROM report_versions WHERE report_id = ?",
            (report_id,),
        ).fetchone()[0]
        feat = conn.execute(
            "SELECT attributes FROM features WHERE objectid = ?", (objectid,)
        ).fetchone()
        now = _now()
        placeholders = ", ".join("?" for _ in _DATA_COLS)
        conn.execute(
            f"INSERT INTO report_versions (report_id, version, {_DATA_COLS_SQL}, "
            f"source_attributes_json, storage_path, created_by, created_at) "
            f"VALUES (?, ?, {placeholders}, ?, NULL, ?, ?)",
            (report_id, version, *data, feat["attributes"] if feat else None, actor, now),
        )
        conn.execute(
            "UPDATE reports SET status = 'ready', updated_at = ? WHERE id = ?",
            (now, report_id),
        )
        _audit(conn, "version.created", "report", report_id, report_id=report_id,
               batch_id=batch_id, details={"version": version}, actor=actor)
    return report_id, version


_REPORT_SELECT = (
    "SELECT r.objectid AS objectid, "
    + ", ".join(f"v.{c} AS {c}" for c in _DATA_COLS)
    + ", r.id AS report_id, v.version AS version, r.status AS status, "
    "r.batch_id AS batch_id, r.profile AS profile "
    "FROM reports r JOIN report_versions v ON v.report_id = r.id "
)


def get_report(db_path, objectid):
    """Latest version of the report for objectid (overrides not applied), or None."""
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


def set_override(db_path, report_id, field, value, actor=None):
    value_json = json.dumps(value)
    with _write_txn(db_path) as conn:
        report = conn.execute(
            "SELECT batch_id FROM reports WHERE id = ?", (report_id,)
        ).fetchone()
        if report is None:
            raise ValueError(f"no report with id {report_id}")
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
            (report_id, field, value_json, actor, now, now),
        )
        _audit(conn, "override.set", "report_override", report_id, report_id=report_id,
               batch_id=report["batch_id"],
               details={
                   "field": field,
                   "before": json.loads(before["value_json"]) if before else None,
                   "after": value,
               }, actor=actor)


def clear_override(db_path, report_id, field, actor=None):
    with _write_txn(db_path) as conn:
        row = conn.execute(
            "SELECT o.value_json, r.batch_id FROM report_overrides o "
            "JOIN reports r ON r.id = o.report_id "
            "WHERE o.report_id = ? AND o.field = ?",
            (report_id, field),
        ).fetchone()
        if row is None:
            return False
        conn.execute(
            "DELETE FROM report_overrides WHERE report_id = ? AND field = ?",
            (report_id, field),
        )
        _audit(conn, "override.cleared", "report_override", report_id, report_id=report_id,
               batch_id=row["batch_id"],
               details={"field": field, "before": json.loads(row["value_json"])},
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
            "LEFT JOIN batches b ON b.id = r.batch_id WHERE r.id = ?",
            (report_id,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise ValueError(f"no report with id {report_id}")
    return row["rp"] or row["bp"] or "default"


def list_audit_events(db_path, report_id=None, batch_id=None):
    query = "SELECT * FROM audit_events"
    clauses, params = [], []
    if report_id is not None:
        clauses.append("report_id = ?")
        params.append(report_id)
    if batch_id is not None:
        clauses.append("batch_id = ?")
        params.append(batch_id)
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY id"
    conn = get_connection(db_path)
    try:
        return conn.execute(query, params).fetchall()
    finally:
        conn.close()
