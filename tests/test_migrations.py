import json
import sqlite3
import threading

import pytest

import db
import migrations

DATA_COLS = [
    "parcel_acres", "building_sqft", "map_image_path", "streetview_image_path",
    "streetview_status", "generated_at", "in_wui_zone", "fire_station_distance_mi",
    "fire_station_name", "historical_fires_json", "site_slope_building_deg",
    "site_slope_parcel_deg", "locations_of_concern_json",
]
LEGACY_14 = [
    ("objectid", "INTEGER PRIMARY KEY"), ("parcel_acres", "REAL"), ("building_sqft", "REAL"),
    ("map_image_path", "TEXT"), ("streetview_image_path", "TEXT"), ("streetview_status", "TEXT"),
    ("generated_at", "TEXT NOT NULL"), ("in_wui_zone", "INTEGER"),
    ("fire_station_distance_mi", "REAL"), ("fire_station_name", "TEXT"),
    ("historical_fires_json", "TEXT"), ("site_slope_building_deg", "REAL"),
    ("site_slope_parcel_deg", "REAL"), ("locations_of_concern_json", "TEXT"),
]
LEGACY_7 = LEGACY_14[:7]
LEGACY_12 = [
    ("objectid", "INTEGER PRIMARY KEY"), ("parcel_acres", "REAL"), ("building_sqft", "REAL"),
    ("map_image_path", "TEXT"), ("elevation_image_path", "TEXT"),
    ("zones_map_image_path", "TEXT"), ("streetview_image_path", "TEXT"),
    ("streetview_status", "TEXT"), ("generated_at", "TEXT NOT NULL"),
    ("in_wui_zone", "INTEGER"), ("fire_station_distance_mi", "REAL"),
    ("fire_station_name", "TEXT"),
]
SHAPES = {"7col": LEGACY_7, "12col": LEGACY_12, "14col": LEGACY_14}
ALL_TABLES = [
    "features", "property_reports_legacy", "projects", "reports", "report_versions",
    "report_overrides", "audit_events", "jobs", "schema_migrations", "source_layers",
    "ai_results", "ai_fields",
]
OBJECTIDS = [101, 202, 303]


def _value(col, ctype, row_index):
    """Distinct, non-NULL value for every (column, row) pair."""
    seed = sum(ord(c) for c in col) * 10 + row_index
    if ctype.startswith("INTEGER"):
        return seed
    if ctype.startswith("REAL"):
        return seed + 0.137
    if col == "generated_at":
        return f"2026-0{row_index + 1}-1{row_index}T0{row_index}:00:00+00:00"
    return f"{col}-value-{row_index}"


def _make_legacy(path, shape):
    cols = SHAPES[shape]
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE property_reports (" + ", ".join(f"{n} {t}" for n, t in cols) + ")"
    )
    expected = {}
    for i, objectid in enumerate(OBJECTIDS):
        row = {"objectid": objectid}
        for name, ctype in cols[1:]:
            row[name] = _value(name, ctype, i)
        expected[objectid] = row
        conn.execute(
            f"INSERT INTO property_reports ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
            tuple(row.values()),
        )
    conn.execute(
        "CREATE TABLE features (objectid INTEGER PRIMARY KEY, attributes TEXT NOT NULL, "
        "lat REAL, lon REAL, synced_at TEXT NOT NULL)"
    )
    for objectid in OBJECTIDS:
        conn.execute(
            "INSERT INTO features VALUES (?, ?, ?, ?, ?)",
            (objectid, json.dumps({"OBJECTID": objectid, "risk_rate": f"r{objectid}"}),
             40.0 + objectid / 1000, -111.0 - objectid / 1000, f"2026-08-14T00:00:{objectid % 60:02d}"),
        )
    conn.commit()
    conn.close()
    return expected


def _rows(path, sql, params=()):
    conn = db.get_connection(path)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _snapshot(path):
    """Every row of every user table, as comparable tuples."""
    conn = db.get_connection(path)
    try:
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )]
        return {
            n: [tuple(r) for r in conn.execute(f"SELECT * FROM {n} ORDER BY 1")]
            for n in names
        }
    finally:
        conn.close()


def _table_names(path):
    return {r[0] for r in _rows(path, "SELECT name FROM sqlite_master WHERE type='table'")}


# --- fresh database --------------------------------------------------------

def test_fresh_init_db_creates_all_tables_and_migration_rows(tmp_path):
    path = str(tmp_path / "fresh.db")
    db.init_db(path)

    tables = _table_names(path)
    for name in ALL_TABLES:
        assert name in tables, name
    assert "property_reports" not in tables

    rows = _rows(path, "SELECT version, name FROM schema_migrations ORDER BY version")
    assert [tuple(r) for r in rows] == [
        (1, "baseline"), (2, "report_versions"), (3, "version_overrides"),
        (4, "cover_image"), (5, "source_layers"), (6, "batch_template"), (7, "map_layers"),
        (8, "batch_prepared_for"), (9, "eagle_cove_ha2"), (10, "ai_results"),
            (11, "version_lookup_failures"), (12, "map_zoom"), (13, "projects"), (14, "general_notes"),
            (15, "version_property_owner")]


def test_fresh_legacy_table_is_empty_with_the_14_columns(tmp_path):
    path = str(tmp_path / "fresh.db")
    db.init_db(path)

    cols = [r["name"] for r in _rows(path, "PRAGMA table_info(property_reports_legacy)")]
    assert cols == [n for n, _ in LEGACY_14]
    assert _rows(path, "SELECT COUNT(*) FROM property_reports_legacy")[0][0] == 0
    for name in ("reports", "report_versions", "audit_events", "jobs", "projects"):
        assert _rows(path, f"SELECT COUNT(*) FROM {name}")[0][0] == 0


def test_fresh_report_versions_has_expected_columns(tmp_path):
    path = str(tmp_path / "fresh.db")
    db.init_db(path)
    cols = [r["name"] for r in _rows(path, "PRAGMA table_info(report_versions)")]
    for c in ["id", "report_id", "version", *DATA_COLS, "source_attributes_json",
              "storage_path", "created_by", "created_at"]:
        assert c in cols, c


def test_reports_objectid_unique_index_exists(tmp_path):
    path = str(tmp_path / "fresh.db")
    db.init_db(path)
    conn = db.get_connection(path)
    try:
        conn.execute("INSERT INTO reports (objectid, created_at, updated_at) VALUES (1, 'x', 'x')")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO reports (objectid, created_at, updated_at) VALUES (1, 'x', 'x')")
    finally:
        conn.close()


def test_versions_unique_per_report_and_version(tmp_path):
    path = str(tmp_path / "fresh.db")
    db.init_db(path)
    report_id, _ = db.save_report(path, 1, 1.0, 2.0, None, None, "OK", "2026-01-01T00:00:00")
    conn = db.get_connection(path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO report_versions (report_id, version, generated_at, created_at) "
                "VALUES (?, 1, 'x', 'x')", (report_id,),
            )
    finally:
        conn.close()


# --- legacy databases ------------------------------------------------------

@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_legacy_table_renamed_with_every_value_preserved(tmp_path, shape):
    path = str(tmp_path / "legacy.db")
    expected = _make_legacy(path, shape)

    db.init_db(path)

    tables = _table_names(path)
    assert "property_reports" not in tables
    rows = _rows(path, "SELECT * FROM property_reports_legacy ORDER BY objectid")
    assert len(rows) == len(expected)
    original_cols = {n for n, _ in SHAPES[shape]}
    for row in rows:
        want = expected[row["objectid"]]
        for col in row.keys():
            if col in original_cols:
                assert row[col] == want[col], (row["objectid"], col)
            else:
                assert row[col] is None, (row["objectid"], col)
    # Extra legacy columns stay put.
    if shape == "12col":
        assert "elevation_image_path" in rows[0].keys()
        assert "zones_map_image_path" in rows[0].keys()


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_legacy_backfill_reports_versions_and_get_report(tmp_path, shape):
    path = str(tmp_path / "legacy.db")
    expected = _make_legacy(path, shape)

    db.init_db(path)

    reports = _rows(path, "SELECT * FROM reports ORDER BY objectid")
    assert [r["objectid"] for r in reports] == sorted(expected)
    for r in reports:
        generated_at = expected[r["objectid"]]["generated_at"]
        assert r["status"] == "ready"
        assert r["project_id"] is None
        assert r["profile"] is None
        assert r["created_at"] == generated_at
        assert r["updated_at"] == generated_at

    versions = _rows(path, "SELECT * FROM report_versions ORDER BY report_id")
    assert len(versions) == len(reports)
    by_report = {r["id"]: r["objectid"] for r in reports}
    assert {v["report_id"] for v in versions} == set(by_report)
    for v in versions:
        want = expected[by_report[v["report_id"]]]
        assert v["version"] == 1
        for col in DATA_COLS:
            assert v[col] == want.get(col), (want["objectid"], col)
        assert v["source_attributes_json"] is None
        assert v["storage_path"] is None
        assert v["created_by"] is None

    for objectid, want in expected.items():
        got = db.get_report(path, objectid)
        assert got["objectid"] == objectid
        assert got["version"] == 1
        assert got["status"] == "ready"
        for col in DATA_COLS:
            assert got[col] == want.get(col), (objectid, col)


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_legacy_backfill_emits_one_migrated_event_per_report(tmp_path, shape):
    path = str(tmp_path / "legacy.db")
    _make_legacy(path, shape)

    db.init_db(path)

    reports = _rows(path, "SELECT id, objectid FROM reports")
    events = _rows(path, "SELECT * FROM audit_events")
    assert len(events) == len(reports)
    assert {e["action"] for e in events} == {"report.migrated"}
    assert {e["actor"] for e in events} == {"system:migration"}
    assert sorted(e["report_id"] for e in events) == sorted(r["id"] for r in reports)
    objectid_by_report = {r["id"]: r["objectid"] for r in reports}
    for e in events:
        details = json.loads(e["details_json"])
        assert details == {"legacy_table": "property_reports",
                           "objectid": objectid_by_report[e["report_id"]]}


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_legacy_features_unchanged_byte_for_byte(tmp_path, shape):
    path = str(tmp_path / "legacy.db")
    _make_legacy(path, shape)
    before = [tuple(r) for r in sqlite3.connect(path).execute("SELECT * FROM features ORDER BY objectid")]

    db.init_db(path)

    after = [tuple(r) for r in sqlite3.connect(path).execute("SELECT * FROM features ORDER BY objectid")]
    assert after == before
    assert len(before) == len(OBJECTIDS)


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_save_report_after_migration_appends_version_2(tmp_path, shape):
    path = str(tmp_path / "legacy.db")
    expected = _make_legacy(path, shape)
    db.init_db(path)

    report_id, version = db.save_report(path, 101, 9.5, 8.5, None, None, "OK", "2026-12-01T00:00:00")

    assert version == 2
    assert db.get_report(path, 101)["parcel_acres"] == 9.5
    assert db.get_version(path, report_id, 1)["parcel_acres"] == expected[101]["parcel_acres"]


def test_baseline_adds_missing_columns_with_null(tmp_path):
    path = str(tmp_path / "legacy.db")
    _make_legacy(path, "7col")
    db.init_db(path)
    cols = {r["name"] for r in _rows(path, "PRAGMA table_info(property_reports_legacy)")}
    assert set(DATA_COLS) | {"objectid"} <= cols


# --- idempotency -----------------------------------------------------------

def test_init_db_three_times_equals_once_on_fresh_db(tmp_path):
    path = str(tmp_path / "fresh.db")
    db.init_db(path)
    once = _snapshot(path)
    assert len(once["schema_migrations"]) == 15

    db.init_db(path)
    db.init_db(path)

    assert _snapshot(path) == once


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_init_db_three_times_equals_once_on_legacy_db(tmp_path, shape):
    path = str(tmp_path / "legacy.db")
    _make_legacy(path, shape)
    db.init_db(path)
    once = _snapshot(path)
    assert len(once["reports"]) == len(OBJECTIDS)

    db.init_db(path)
    db.init_db(path)

    assert _snapshot(path) == once


def test_init_db_does_not_clobber_saved_versions(tmp_path):
    path = str(tmp_path / "fresh.db")
    db.init_db(path)
    db.save_report(path, 5, 1.0, 2.0, None, None, "OK", "2026-01-01T00:00:00")
    db.save_report(path, 5, 3.0, 4.0, None, None, "OK", "2026-01-02T00:00:00")
    once = _snapshot(path)

    db.init_db(path)

    assert _snapshot(path) == once


# --- concurrency -----------------------------------------------------------

def _concurrent_init(path, n=2):
    barrier = threading.Barrier(n, timeout=10)
    errors = []

    def run():
        try:
            barrier.wait()
            db.init_db(path)
        except BaseException as exc:  # noqa: BLE001 - reported below
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not any(t.is_alive() for t in threads), "init_db thread hung"
    return errors


@pytest.mark.parametrize("round_", range(3))
def test_concurrent_init_db_on_fresh_file(tmp_path, round_):
    path = str(tmp_path / f"fresh{round_}.db")

    errors = _concurrent_init(path)

    assert errors == []
    rows = _rows(path, "SELECT version, name FROM schema_migrations ORDER BY version")
    assert [tuple(r) for r in rows] == [
        (1, "baseline"), (2, "report_versions"), (3, "version_overrides"),
        (4, "cover_image"), (5, "source_layers"), (6, "batch_template"), (7, "map_layers"),
        (8, "batch_prepared_for"), (9, "eagle_cove_ha2"), (10, "ai_results"),
            (11, "version_lookup_failures"), (12, "map_zoom"), (13, "projects"), (14, "general_notes"),
            (15, "version_property_owner")]
    assert "property_reports" not in _table_names(path)


@pytest.mark.parametrize("round_", range(3))
def test_concurrent_init_db_on_legacy_file_with_data(tmp_path, round_):
    path = str(tmp_path / f"legacy{round_}.db")
    expected = _make_legacy(path, "14col")

    errors = _concurrent_init(path)

    assert errors == []
    rows = _rows(path, "SELECT version FROM schema_migrations ORDER BY version")
    assert [r[0] for r in rows] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15]
    assert _rows(path, "SELECT COUNT(*) FROM reports")[0][0] == len(expected)
    assert _rows(path, "SELECT COUNT(*) FROM report_versions")[0][0] == len(expected)
    assert _rows(path, "SELECT COUNT(*) FROM audit_events")[0][0] == len(expected)
    assert _rows(path, "SELECT COUNT(*) FROM property_reports_legacy")[0][0] == len(expected)
    for objectid, want in expected.items():
        got = db.get_report(path, objectid)
        assert got["version"] == 1
        for col in DATA_COLS:
            assert got[col] == want[col]


def test_concurrent_save_report_assigns_distinct_consecutive_versions(tmp_path):
    path = str(tmp_path / "fresh.db")
    db.init_db(path)
    n = 4
    barrier = threading.Barrier(n, timeout=10)
    results, errors = [], []

    def run(i):
        try:
            barrier.wait()
            results.append(db.save_report(path, 1, float(i), 1.0, None, None, "OK", "2026-01-01T00:00:00"))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    assert errors == []
    assert sorted(v for _, v in results) == [1, 2, 3, 4]
    assert len({rid for rid, _ in results}) == 1
    assert _rows(path, "SELECT COUNT(*) FROM reports")[0][0] == 1
    actions = [e["action"] for e in db.list_audit_events(path)]
    assert actions.count("report.created") == 1
    assert actions.count("version.created") == 4


# --- failure atomicity / newer DB -----------------------------------------

def test_failing_migration_rolls_back_and_keeps_earlier_ones(tmp_path, monkeypatch):
    path = str(tmp_path / "fail.db")

    def boom(conn):
        conn.execute("CREATE TABLE doomed (x INTEGER)")
        conn.execute("INSERT INTO doomed VALUES (1)")
        conn.execute("ALTER TABLE reports ADD COLUMN doomed_col TEXT")
        raise RuntimeError("migration exploded")

    monkeypatch.setattr(migrations, "MIGRATIONS", [*migrations.MIGRATIONS, (16, "boom", boom)])

    with pytest.raises(RuntimeError, match="exploded"):
        db.init_db(path)

    rows = _rows(path, "SELECT version FROM schema_migrations ORDER BY version")
    assert [r[0] for r in rows] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15]
    assert "doomed" not in _table_names(path)
    cols = {r["name"] for r in _rows(path, "PRAGMA table_info(reports)")}
    assert "doomed_col" not in cols
    # earlier migrations are intact and usable
    assert "reports" in _table_names(path)
    # connection lock released: a normal write still works
    monkeypatch.undo()
    db.init_db(path)
    assert db.save_report(path, 1, 1.0, 1.0, None, None, "OK", "2026-01-01T00:00:00") == (1, 1)


def test_failing_migration_leaves_no_row_even_if_it_fails_after_other_pending(tmp_path, monkeypatch):
    path = str(tmp_path / "fail2.db")
    db.init_db(path)

    def boom(conn):
        conn.execute("CREATE TABLE doomed (x INTEGER)")
        raise ValueError("nope")

    monkeypatch.setattr(migrations, "MIGRATIONS", [*migrations.MIGRATIONS, (16, "boom", boom)])
    with pytest.raises(ValueError):
        db.init_db(path)

    assert [r[0] for r in _rows(path, "SELECT version FROM schema_migrations")] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15]
    assert "doomed" not in _table_names(path)


def test_failing_backfill_rolls_back_migration_2_entirely(tmp_path, monkeypatch):
    path = str(tmp_path / "legacy.db")
    _make_legacy(path, "14col")
    real = migrations.MIGRATIONS[1][2]

    def failing_report_versions(conn):
        real(conn)
        raise RuntimeError("late failure")

    monkeypatch.setattr(
        migrations, "MIGRATIONS",
        [migrations.MIGRATIONS[0], (2, "report_versions", failing_report_versions)],
    )
    with pytest.raises(RuntimeError):
        db.init_db(path)

    tables = _table_names(path)
    assert "property_reports" in tables
    assert "property_reports_legacy" not in tables
    for name in ("reports", "report_versions", "audit_events", "jobs", "batches"):
        assert name not in tables
    assert [r[0] for r in _rows(path, "SELECT version FROM schema_migrations")] == [1]
    assert _rows(path, "SELECT COUNT(*) FROM property_reports")[0][0] == len(OBJECTIDS)


def test_database_newer_than_code_raises(tmp_path):
    path = str(tmp_path / "newer.db")
    db.init_db(path)
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO schema_migrations VALUES (999, 'from_the_future', 'x')")
    conn.commit()
    conn.close()

    with pytest.raises(Exception):
        db.init_db(path)

    assert [r[0] for r in _rows(path, "SELECT version FROM schema_migrations ORDER BY version")] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 999]


# --- jobs table ------------------------------------------------------------

@pytest.fixture
def jobs_db(tmp_path):
    path = str(tmp_path / "jobs.db")
    db.init_db(path)
    return path


def _add_job(path, status="queued", report_id=None, project_id=None, type_="generate"):
    conn = db.get_connection(path)
    try:
        conn.execute(
            "INSERT INTO jobs (type, report_id, project_id, status, created_at) VALUES (?, ?, ?, ?, 'x')",
            (type_, report_id, project_id, status),
        )
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize("first", ["queued", "running"])
@pytest.mark.parametrize("second", ["queued", "running"])
def test_two_active_jobs_for_same_report_raise(jobs_db, first, second):
    rid = db.create_report(jobs_db, 1)
    _add_job(jobs_db, first, report_id=rid)
    with pytest.raises(sqlite3.IntegrityError):
        _add_job(jobs_db, second, report_id=rid)


@pytest.mark.parametrize("done", ["succeeded", "failed", "cancelled"])
def test_finished_job_plus_new_queued_job_is_allowed(jobs_db, done):
    rid = db.create_report(jobs_db, 1)
    _add_job(jobs_db, done, report_id=rid)
    _add_job(jobs_db, done, report_id=rid)
    _add_job(jobs_db, "queued", report_id=rid)
    assert _rows(jobs_db, "SELECT COUNT(*) FROM jobs WHERE report_id = ?", (rid,))[0][0] == 3


def test_active_jobs_for_different_reports_are_allowed(jobs_db):
    r1, r2 = db.create_report(jobs_db, 1), db.create_report(jobs_db, 2)
    _add_job(jobs_db, "queued", report_id=r1)
    _add_job(jobs_db, "queued", report_id=r2)


def test_two_active_project_level_jobs_for_same_project_raise(jobs_db):
    b = db.create_project(jobs_db, "b")
    _add_job(jobs_db, "queued", project_id=b, type_="project")
    with pytest.raises(sqlite3.IntegrityError):
        _add_job(jobs_db, "running", project_id=b, type_="project")


def test_finished_project_job_plus_new_queued_project_job_is_allowed(jobs_db):
    b = db.create_project(jobs_db, "b")
    _add_job(jobs_db, "succeeded", project_id=b, type_="project")
    _add_job(jobs_db, "queued", project_id=b, type_="project")


def test_per_report_jobs_sharing_a_project_are_allowed(jobs_db):
    b = db.create_project(jobs_db, "b")
    r1 = db.create_report(jobs_db, 1, project_id=b)
    r2 = db.create_report(jobs_db, 2, project_id=b)
    _add_job(jobs_db, "queued", report_id=r1, project_id=b)
    _add_job(jobs_db, "queued", report_id=r2, project_id=b)
    # and a project-level job alongside them
    _add_job(jobs_db, "queued", project_id=b, type_="project")


def test_invalid_job_status_raises(jobs_db):
    with pytest.raises(sqlite3.IntegrityError):
        _add_job(jobs_db, "paused")


def test_job_defaults(jobs_db):
    conn = db.get_connection(jobs_db)
    conn.execute("INSERT INTO jobs (type, created_at) VALUES ('t', 'x')")
    conn.commit()
    row = conn.execute("SELECT * FROM jobs").fetchone()
    conn.close()
    assert row["status"] == "queued"
    assert row["payload_json"] == "{}"
    assert row["attempts"] == 0
    assert row["max_attempts"] == 3


# --- audit triggers --------------------------------------------------------

def test_audit_triggers_block_update_and_delete(jobs_db):
    db.create_report(jobs_db, 1)
    conn = db.get_connection(jobs_db)
    try:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("UPDATE audit_events SET action = 'x'")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM audit_events")
    finally:
        conn.close()
    assert _rows(jobs_db, "SELECT COUNT(*) FROM audit_events")[0][0] == 1


def test_batch_template_defaults_to_home_for_existing_batches(tmp_path, monkeypatch):
    path = str(tmp_path / "template.db")
    monkeypatch.setattr(migrations, "MIGRATIONS", migrations.MIGRATIONS[:5])
    db.init_db(path)
    conn = db.get_connection(path)
    conn.execute("INSERT INTO batches (name, profile, created_at) VALUES ('Old', 'default', 'x')")
    conn.commit()
    conn.close()
    monkeypatch.undo()
    db.init_db(path)
    assert [tuple(r) for r in _rows(path, "SELECT name, template FROM projects")] == [("Old", "home")]
    with pytest.raises(sqlite3.IntegrityError):
        conn = db.get_connection(path)
        try:
            conn.execute("UPDATE projects SET template = 'mansion'")
        finally:
            conn.close()


def test_ai_results_added_to_an_existing_database(tmp_path, monkeypatch):
    path = str(tmp_path / "ai.db")
    monkeypatch.setattr(migrations, "MIGRATIONS", migrations.MIGRATIONS[:9])
    db.init_db(path)
    conn = sqlite3.connect(path)
    report_id = conn.execute(
        "INSERT INTO reports (objectid, status, created_at, updated_at) VALUES (101, 'draft', 'x', 'x')"
    ).lastrowid
    conn.commit()
    conn.close()
    monkeypatch.undo()
    db.init_db(path)

    assert {"ai_results", "ai_fields"} <= _table_names(path)
    conn = db.get_connection(path)
    try:
        insert = (
            "INSERT INTO ai_results (report_id, function, prompt_version, model, input_hash, "
            "output_json, user_message, input_tokens, output_tokens, created_at) "
            "VALUES (?, ?, 'v1', 'm', 'h', '{}', '{}', 1, 1, 'x')"
        )
        conn.execute(insert, (report_id, "summary"))
        row = conn.execute("SELECT status, flags_json, cache_read_tokens FROM ai_results").fetchone()
        assert tuple(row) == ("pending_review", "[]", 0)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(insert, (report_id, "translate"))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE ai_results SET status = 'maybe'")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(insert, (report_id + 1, "summary"))
    finally:
        conn.close()


def test_batches_become_projects_in_an_existing_database(tmp_path, monkeypatch):
    path = str(tmp_path / "projects.db")
    monkeypatch.setattr(migrations, "MIGRATIONS", migrations.MIGRATIONS[:12])
    db.init_db(path)
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO batches (name, profile, created_at) VALUES ('Old', 'default', 'x')")
    conn.execute("INSERT INTO reports (objectid, batch_id, status, created_at, updated_at) "
                 "VALUES (101, 1, 'draft', 'x', 'x')")
    conn.execute("INSERT INTO jobs (type, batch_id, status, created_at) "
                 "VALUES ('sync_batch_source', 1, 'succeeded', 'x')")
    conn.execute("INSERT INTO jobs (type, batch_id, status, created_at) "
                 "VALUES ('batch_summary', 1, 'queued', 'x')")
    conn.execute("INSERT INTO audit_events (occurred_at, action, entity_type, entity_id, batch_id) "
                 "VALUES ('x', 'batch.created', 'batch', 1, 1)")
    conn.commit()
    conn.close()
    monkeypatch.undo()

    db.init_db(path)

    tables = _table_names(path)
    assert "projects" in tables and "batches" not in tables
    assert db.get_project(path, 1)["name"] == "Old"
    assert [tuple(r) for r in _rows(path, "SELECT objectid, project_id FROM reports")] == [(101, 1)]
    assert [r["type"] for r in _rows(path, "SELECT type FROM jobs ORDER BY id")] == [
        "sync_project_source", "project_summary"]
    # Audit events are append-only: the old event keeps its action, under the new column.
    assert [tuple(r) for r in _rows(path, "SELECT action, project_id FROM audit_events")] == [
        ("batch.created", 1)]
    fks = {tuple(r)[2] for t in ("reports", "jobs", "audit_events")
           for r in _rows(path, f"PRAGMA foreign_key_list({t})")}
    assert "batches" not in fks and "projects" in fks
    indexes = {r[0] for r in _rows(path, "SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"reports_project_id_idx", "audit_events_project_idx",
            "jobs_one_active_per_project"} <= indexes
    assert not any("batch" in name for name in indexes)
    # The one-active-job-per-project index still holds after the rename.
    with pytest.raises(sqlite3.IntegrityError):
        _add_job(path, "running", project_id=1, type_="project_summary")
