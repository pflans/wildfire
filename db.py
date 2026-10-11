import json
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone

import migrations

# Same as report_builder.SCORE_COMPONENT_FIELDS (a test keeps them equal). Copied, not imported,
# so db.py does not pull in config and the API clients, which need every API key set.
SCORE_COMPONENT_FIELDS = ("score_z1", "score_z2", "score_z3", "score_str", "score_acc")

PROFILES = ("default", "eagle_cove")
STATUSES = ("draft", "queued", "generating", "ready", "failed", "archived")
JOB_TYPES = ("regenerate_report",)

class NotFoundError(ValueError):
    """The report (or other entity) does not exist."""


class ConflictError(Exception):
    """The operation is not allowed in the report's current state."""


class ActiveJobError(ConflictError):
    """The report already has a queued or running job; `.job` is that job's row."""

    def __init__(self, message, job=None):
        super().__init__(message)
        self.job = job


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
            raise NotFoundError(f"no report with id {report_id}")
        conn.execute(
            "UPDATE reports SET status = ?, updated_at = ? WHERE id = ?",
            (status, _now(), report_id),
        )
        _audit(conn, "report.status_changed", "report", report_id, report_id=report_id,
               batch_id=row["batch_id"], details={"from": row["status"], "to": status},
               actor=actor)


def _insert_version(conn, objectid, data, storage_path, actor, extra_details=None):
    """Append a version inside an open write transaction and set the report 'ready'.

    `data` maps every column in migrations.DATA_COLUMNS to its value (named, never positional,
    so columns cannot be swapped). Creates the report if the property has none.
    Returns (report_id, version).
    """
    missing = set(_DATA_COLS) - set(data)
    extra = set(data) - set(_DATA_COLS)
    if missing or extra:
        raise ValueError(f"bad version data: missing {sorted(missing)}, unexpected {sorted(extra)}")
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
        f"VALUES (?, ?, {placeholders}, ?, ?, ?, ?)",
        (
            report_id, version, *(data[c] for c in _DATA_COLS),
            feat["attributes"] if feat else None, storage_path, actor, now,
        ),
    )
    conn.execute(
        "UPDATE reports SET status = 'ready', updated_at = ? WHERE id = ?",
        (now, report_id),
    )
    _audit(conn, "version.created", "report", report_id, report_id=report_id,
           batch_id=batch_id, details={"version": version, **(extra_details or {})},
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


def _set_override(conn, report, field, value, actor=None):
    """Upsert one override inside an open transaction. `report` has id and batch_id."""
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
           batch_id=report["batch_id"],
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
           batch_id=report["batch_id"],
           details={"field": field, "before": json.loads(row["value_json"])},
           actor=actor)
    return True


def _get_report_row(conn, report_id):
    report = conn.execute(
        "SELECT id, batch_id, status FROM reports WHERE id = ?", (report_id,)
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
            "SELECT id, batch_id FROM reports WHERE id = ?", (report_id,)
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
               batch_id=report["batch_id"], details={"from": old, "to": "archived"},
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
               batch_id=report["batch_id"], details={"from": "archived", "to": new},
               actor=actor)
        return new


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
        raise NotFoundError(f"no report with id {report_id}")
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


def _total_score_sql():
    # Mirrors report_builder._total_score: numeric components only (JSON strings come back
    # as text and JSON null as NULL, both excluded); NULL when no component is numeric.
    effs = [_eff(f, f"o_{f}") for f in SCORE_COMPONENT_FIELDS]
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
    SELECT r.id AS id, r.objectid AS objectid, r.batch_id AS batch_id,
           COALESCE(r.profile, b.profile, 'default') AS profile,
           r.status AS status, r.created_at AS created_at, r.updated_at AS updated_at,
           l.version AS current_version, l.generated_at AS generated_at,
           COALESCE(l.source_attributes_json, f.attributes) AS attrs,
           (SELECT COUNT(*) FROM report_versions WHERE report_id = r.id) AS version_count,
           (SELECT COUNT(*) FROM report_overrides WHERE report_id = r.id) AS override_count
    FROM reports r
    LEFT JOIN latest l ON l.report_id = r.id
    LEFT JOIN features f ON f.objectid = r.objectid
    LEFT JOIN batches b ON b.id = r.batch_id
)
"""

_REPORTS_QUERY = (
    _REPORTS_CTE
    + "SELECT * FROM ("
    + "SELECT a.id AS id, a.objectid AS objectid, "
    "json_extract(a.attrs, '$.UTAddPtID') AS address, "
    "json_extract(a.attrs, '$.ParcelID') AS parcel_id, "
    "json_extract(a.attrs, '$.BuildingID') AS building_id, "
    "a.batch_id AS batch_id, a.profile AS profile, a.status AS status, "
    "a.current_version AS current_version, a.generated_at AS generated_at, "
    f"({_eff('risk_rate', 'o_risk_rate')}) AS risk_rate, "
    f"({_total_score_sql()}) AS total_score, "
    "a.override_count AS override_count, a.version_count AS version_count, "
    "a.created_at AS created_at, a.updated_at AS updated_at "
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
}


def _escape_like(q):
    return q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_reports_page(
    db_path, *, q=None, statuses=None, batch_id=None, risk_rate=None,
    total_score_min=None, total_score_max=None, generated_from=None, generated_to=None,
    sort=(("updated_at", True),), limit=25, offset=0,
):
    """One page of report summaries (latest version, effective values) plus the total.

    Summaries use the effective risk_rate and total_score (overrides applied). `sort` is a
    sequence of (field, descending) with fields from REPORT_SORT_COLUMNS; id is the final
    tiebreaker. NULLs sort first ascending and last descending.
    """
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
    if statuses is None:
        where.append("status != 'archived'")
    else:
        statuses = list(statuses)
        where.append(f"status IN ({', '.join('?' for _ in statuses)})")
        params += statuses
    if batch_id is not None:
        where.append("batch_id = ?")
        params.append(batch_id)
    if risk_rate is not None:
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

def _set_report_status(conn, report_id, batch_id, new, job_id, actor=None):
    """Move a report to `new` inside an open transaction, with a status_changed event."""
    old = conn.execute("SELECT status FROM reports WHERE id = ?", (report_id,)).fetchone()["status"]
    conn.execute(
        "UPDATE reports SET status = ?, updated_at = ? WHERE id = ?", (new, _now(), report_id)
    )
    _audit(conn, "report.status_changed", "report", report_id, report_id=report_id,
           batch_id=batch_id, details={"from": old, "to": new, "job_id": job_id}, actor=actor)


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


def enqueue_regeneration(db_path, report_id, resync=False, actor=None):
    """Queue a regenerate_report job and move the report to 'queued'. Returns the job row.

    Raises NotFoundError, ConflictError (archived, or resync on a non-default profile) or
    ActiveJobError (a queued/running job exists; `.job` is that row).
    """
    with _write_txn(db_path) as conn:
        report = conn.execute(
            "SELECT r.id AS id, r.batch_id AS batch_id, r.status AS status, "
            "COALESCE(r.profile, b.profile, 'default') AS profile "
            "FROM reports r LEFT JOIN batches b ON b.id = r.batch_id WHERE r.id = ?",
            (report_id,),
        ).fetchone()
        if report is None:
            raise NotFoundError(f"no report with id {report_id}")
        if report["status"] == "archived":
            raise ConflictError(f"Report {report_id} is archived.")
        if resync and report["profile"] != "default":
            raise ConflictError(
                f"Re-sync is only supported for the default profile, not {report['profile']!r}."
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
                "INSERT INTO jobs (type, report_id, batch_id, payload_json, status, created_at) "
                "VALUES ('regenerate_report', ?, ?, ?, 'queued', ?)",
                (report_id, report["batch_id"], json.dumps({"resync": bool(resync)}), now),
            )
        except sqlite3.IntegrityError:
            active = conn.execute(
                "SELECT * FROM jobs WHERE report_id = ? AND status IN ('queued','running')",
                (report_id,),
            ).fetchone()
            raise ActiveJobError(f"Report {report_id} already has an active job.", active)
        job_id = cur.lastrowid
        _audit(conn, "job.enqueued", "job", job_id, report_id=report_id,
               batch_id=report["batch_id"],
               details={"job_id": job_id, "resync": bool(resync)}, actor=actor)
        _set_report_status(conn, report_id, report["batch_id"], "queued", job_id, actor)
        return _fetch_job(conn, job_id)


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
        if job["report_id"] is not None:
            _set_report_status(conn, job["report_id"], job["batch_id"], "generating", job["id"],
                               actor=worker_id)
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
                          notes, actor=None):
    """Publish a regenerated version in one transaction. Returns the new version number.

    `finalize_storage(version) -> storage_path` runs under the write lock (it moves the staged
    files into place); if anything later fails the transaction rolls back and no row points
    at the files. Overrides are not touched.
    """
    with _write_txn(db_path) as conn:
        job = _leased_job(conn, job_id, worker_id)
        next_version = conn.execute(
            "SELECT COALESCE(MAX(version), 0) + 1 FROM report_versions WHERE report_id = ?",
            (job["report_id"],),
        ).fetchone()[0]
        storage_path = finalize_storage(next_version)
        report_id, version = _insert_version(
            conn, objectid, data, storage_path, actor, extra_details={"job_id": job_id}
        )
        if report_id != job["report_id"] or version != next_version:
            raise RuntimeError(f"Job {job_id} produced a version for the wrong report.")
        # _insert_version already set the report 'ready'; record the transition.
        _audit(conn, "report.status_changed", "report", report_id, report_id=report_id,
               batch_id=job["batch_id"],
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
           batch_id=job["batch_id"], details=details, actor=actor)
    if job["report_id"] is not None:
        _set_report_status(conn, job["report_id"], job["batch_id"], new_report_status,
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
