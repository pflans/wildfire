import json
import sqlite3

import pytest

import db


@pytest.fixture
def db_path(tmp_path):
    path = str(tmp_path / "test.db")
    db.init_db(path)
    return path


def test_init_db_creates_features_table(db_path):
    conn = db.get_connection(db_path)
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='features'"
    ).fetchone()
    conn.close()
    assert row is not None


def test_upsert_features_inserts_new_records(db_path):
    features = [
        {"attributes": {"OBJECTID": 1, "status": "active"}, "geometry": {"x": -122.4, "y": 37.7}},
        {"attributes": {"OBJECTID": 2, "status": "closed"}, "geometry": {"x": -122.5, "y": 37.8}},
    ]

    count = db.upsert_features(db_path, "OBJECTID", features, "2026-08-14T00:00:00")

    assert count == 2
    rows = db.list_features(db_path)
    assert len(rows) == 2
    assert rows[0]["objectid"] == 1
    assert json.loads(rows[0]["attributes"]) == {"OBJECTID": 1, "status": "active"}
    assert rows[0]["lon"] == -122.4
    assert rows[0]["lat"] == 37.7
    assert rows[0]["synced_at"] == "2026-08-14T00:00:00"


def test_upsert_features_updates_existing_record_on_conflict(db_path):
    first = [{"attributes": {"OBJECTID": 1, "status": "active"}, "geometry": {"x": -122.4, "y": 37.7}}]
    db.upsert_features(db_path, "OBJECTID", first, "2026-08-14T00:00:00")

    second = [{"attributes": {"OBJECTID": 1, "status": "closed"}, "geometry": {"x": -100.0, "y": 40.0}}]
    count = db.upsert_features(db_path, "OBJECTID", second, "2026-08-14T01:00:00")

    assert count == 1
    rows = db.list_features(db_path)
    assert len(rows) == 1
    assert json.loads(rows[0]["attributes"]) == {"OBJECTID": 1, "status": "closed"}
    assert rows[0]["lon"] == -100.0
    assert rows[0]["lat"] == 40.0
    assert rows[0]["synced_at"] == "2026-08-14T01:00:00"


def test_list_features_orders_by_objectid(db_path):
    features = [
        {"attributes": {"OBJECTID": 5}, "geometry": {"x": 1.0, "y": 2.0}},
        {"attributes": {"OBJECTID": 2}, "geometry": {"x": 1.0, "y": 2.0}},
    ]
    db.upsert_features(db_path, "OBJECTID", features, "2026-08-14T00:00:00")

    rows = db.list_features(db_path)

    assert [r["objectid"] for r in rows] == [2, 5]


def test_list_features_filters_by_objectid(db_path):
    features = [
        {"attributes": {"OBJECTID": 1}, "geometry": {"x": 1.0, "y": 2.0}},
        {"attributes": {"OBJECTID": 2}, "geometry": {"x": 3.0, "y": 4.0}},
    ]
    db.upsert_features(db_path, "OBJECTID", features, "2026-08-14T00:00:00")

    rows = db.list_features(db_path, objectid=2)

    assert [r["objectid"] for r in rows] == [2]


def _seed_addresses(db_path):
    db.upsert_features(db_path, "OBJECTID", [
        {"attributes": {"OBJECTID": 1, "UTAddPtID": "B ST"}, "geometry": {"x": 1.0, "y": 2.0}},
        {"attributes": {"OBJECTID": 2, "UTAddPtID": "A ST"}, "geometry": {"x": 1.0, "y": 2.0}},
        {"attributes": {"OBJECTID": 3, "UTAddPtID": "100% B_ST"}, "geometry": {"x": 1.0, "y": 2.0}},
        {"attributes": {"OBJECTID": 4}, "geometry": {"x": 1.0, "y": 2.0}},
    ], "2026-08-14T00:00:00")


def test_list_features_page_returns_page_and_total(db_path):
    _seed_addresses(db_path)

    rows, total = db.list_features_page(db_path, limit=2, offset=2)

    assert total == 4
    assert [r["objectid"] for r in rows] == [3, 4]
    assert rows[0]["address"] == "100% B_ST"
    assert rows[1]["address"] is None


def test_list_features_page_sorts_with_objectid_tiebreaker(db_path):
    _seed_addresses(db_path)

    rows, _ = db.list_features_page(db_path, sort=[("synced_at", True)])
    by_address, _ = db.list_features_page(db_path, sort=[("address", False)])

    assert [r["objectid"] for r in rows] == [1, 2, 3, 4]
    assert [r["objectid"] for r in by_address] == [4, 3, 2, 1]


def test_list_features_page_q_escapes_like_wildcards(db_path):
    _seed_addresses(db_path)

    assert [r["objectid"] for r in db.list_features_page(db_path, q="b_st")[0]] == [3]
    assert [r["objectid"] for r in db.list_features_page(db_path, q="0%")[0]] == [3]
    rows, total = db.list_features_page(db_path, q="b st")
    assert ([r["objectid"] for r in rows], total) == ([1], 1)


def test_get_feature_summary(db_path):
    _seed_addresses(db_path)

    assert dict(db.get_feature_summary(db_path, 2))["address"] == "A ST"
    assert db.get_feature_summary(db_path, 99) is None


def test_schema_version_is_latest_migration(db_path):
    assert db.schema_version(db_path) == max(v for v, _, _ in db.migrations.MIGRATIONS)


def test_get_report_returns_none_when_no_report(db_path):
    assert db.get_report(db_path, 54023) is None


def test_save_report_inserts_new_report(db_path):
    db.save_report(
        db_path,
        54023,
        parcel_acres=0.56,
        building_sqft=2781.6,
        map_image_path="static/generated/map.png",
        streetview_image_path="static/generated/streetview.jpg",
        streetview_status="OK",
        generated_at="2026-08-15T00:00:00",
    )

    report = db.get_report(db_path, 54023)

    assert report["objectid"] == 54023
    assert report["parcel_acres"] == 0.56
    assert report["building_sqft"] == 2781.6
    assert report["map_image_path"] == "static/generated/map.png"
    assert report["streetview_image_path"] == "static/generated/streetview.jpg"
    assert report["streetview_status"] == "OK"
    assert report["generated_at"] == "2026-08-15T00:00:00"


def test_save_report_updates_existing_report_on_conflict(db_path):
    db.save_report(
        db_path,
        54023,
        parcel_acres=0.56,
        building_sqft=2781.6,
        map_image_path="static/generated/map.png",
        streetview_image_path="static/generated/streetview.jpg",
        streetview_status="OK",
        generated_at="2026-08-15T00:00:00",
    )

    db.save_report(
        db_path,
        54023,
        parcel_acres=0.56,
        building_sqft=None,
        map_image_path="static/generated/map.png",
        streetview_image_path=None,
        streetview_status="ZERO_RESULTS",
        generated_at="2026-08-15T01:00:00",
    )

    report = db.get_report(db_path, 54023)
    assert report["building_sqft"] is None
    assert report["streetview_status"] == "ZERO_RESULTS"
    assert report["generated_at"] == "2026-08-15T01:00:00"


def test_save_report_stores_in_wui_zone_true_and_false(db_path):
    db.save_report(
        db_path, 54023,
        parcel_acres=0.56, building_sqft=2781.6,
        map_image_path=None, streetview_image_path=None, streetview_status="OK",
        generated_at="2026-08-15T00:00:00", in_wui_zone=True,
    )
    assert db.get_report(db_path, 54023)["in_wui_zone"] == 1

    db.save_report(
        db_path, 54023,
        parcel_acres=0.56, building_sqft=2781.6,
        map_image_path=None, streetview_image_path=None, streetview_status="OK",
        generated_at="2026-08-15T01:00:00", in_wui_zone=False,
    )
    assert db.get_report(db_path, 54023)["in_wui_zone"] == 0


def test_save_report_defaults_in_wui_zone_to_none_when_omitted(db_path):
    db.save_report(
        db_path, 54023,
        parcel_acres=0.56, building_sqft=2781.6,
        map_image_path=None, streetview_image_path=None, streetview_status="OK",
        generated_at="2026-08-15T00:00:00",
    )

    assert db.get_report(db_path, 54023)["in_wui_zone"] is None


def test_save_report_stores_fire_station_distance_and_name(db_path):
    db.save_report(
        db_path, 54023,
        parcel_acres=0.56, building_sqft=2781.6,
        map_image_path=None, streetview_image_path=None, streetview_status="OK",
        generated_at="2026-08-15T00:00:00",
        fire_station_distance_mi=2.35, fire_station_name="Park City Fire District Station 34",
    )

    report = db.get_report(db_path, 54023)
    assert report["fire_station_distance_mi"] == 2.35
    assert report["fire_station_name"] == "Park City Fire District Station 34"


def test_save_report_defaults_fire_station_fields_to_none_when_omitted(db_path):
    db.save_report(
        db_path, 54023,
        parcel_acres=0.56, building_sqft=2781.6,
        map_image_path=None, streetview_image_path=None, streetview_status="OK",
        generated_at="2026-08-15T00:00:00",
    )

    report = db.get_report(db_path, 54023)
    assert report["fire_station_distance_mi"] is None
    assert report["fire_station_name"] is None


def test_save_report_stores_historical_fires_json(db_path):
    fires_json = json.dumps([
        {"distance_mi": 4.2, "name": "Parleys Canyon Fire", "year": 2021, "acres": 8913.0},
        {"distance_mi": 6.7, "name": "Iron Mine", "year": 1977, "acres": 109.33},
    ])
    db.save_report(
        db_path, 54023,
        parcel_acres=0.56, building_sqft=2781.6,
        map_image_path=None, streetview_image_path=None, streetview_status="OK",
        generated_at="2026-08-17T00:00:00",
        historical_fires_json=fires_json,
    )

    report = db.get_report(db_path, 54023)
    assert json.loads(report["historical_fires_json"]) == json.loads(fires_json)


def test_save_report_defaults_historical_fires_json_to_none_when_omitted(db_path):
    db.save_report(
        db_path, 54023,
        parcel_acres=0.56, building_sqft=2781.6,
        map_image_path=None, streetview_image_path=None, streetview_status="OK",
        generated_at="2026-08-17T00:00:00",
    )

    report = db.get_report(db_path, 54023)
    assert report["historical_fires_json"] is None


def test_init_db_migrates_legacy_table_missing_historical_fires_json(tmp_path):
    path = str(tmp_path / "legacy4.db")
    conn = sqlite3.connect(path)
    conn.execute(
        """
        CREATE TABLE property_reports (
            objectid              INTEGER PRIMARY KEY,
            parcel_acres          REAL,
            building_sqft         REAL,
            map_image_path        TEXT,
            elevation_image_path  TEXT,
            zones_map_image_path  TEXT,
            streetview_image_path TEXT,
            streetview_status     TEXT,
            generated_at          TEXT NOT NULL,
            in_wui_zone           INTEGER,
            fire_station_distance_mi REAL,
            fire_station_name     TEXT
        );
        """
    )
    conn.commit()
    conn.close()

    db.init_db(path)

    conn = db.get_connection(path)
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(property_reports_legacy)")}
    conn.close()

    assert "historical_fires_json" in cols


def test_init_db_migrates_legacy_property_reports_table(tmp_path):
    path = str(tmp_path / "legacy.db")
    conn = sqlite3.connect(path)
    conn.execute(
        """
        CREATE TABLE property_reports (
            objectid              INTEGER PRIMARY KEY,
            parcel_acres          REAL,
            building_sqft         REAL,
            map_image_path        TEXT,
            streetview_image_path TEXT,
            streetview_status     TEXT,
            generated_at          TEXT NOT NULL
        );
        """
    )
    conn.execute(
        "INSERT INTO property_reports VALUES (54023, 0.56, 2781.6, 'map.png', 'sv.jpg', 'OK', '2026-08-15T00:00:00')"
    )
    conn.commit()
    conn.close()

    db.init_db(path)

    conn = db.get_connection(path)
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(property_reports_legacy)")}
    row = conn.execute("SELECT * FROM property_reports_legacy WHERE objectid = 54023").fetchone()
    conn.close()

    assert "in_wui_zone" in cols
    assert row["parcel_acres"] == 0.56
    assert row["in_wui_zone"] is None

    # The data also survives into the versioned model, readable through get_report.
    report = db.get_report(path, 54023)
    assert report["parcel_acres"] == 0.56
    assert report["building_sqft"] == 2781.6
    assert report["generated_at"] == "2026-08-15T00:00:00"
    assert report["in_wui_zone"] is None


def test_save_report_stores_site_slope_degrees(db_path):
    db.save_report(
        db_path, 54023,
        parcel_acres=0.56, building_sqft=2781.6,
        map_image_path=None, streetview_image_path=None, streetview_status="OK",
        generated_at="2026-08-18T00:00:00",
        site_slope_building_deg=24.3, site_slope_parcel_deg=18.1,
    )

    report = db.get_report(db_path, 54023)
    assert report["site_slope_building_deg"] == pytest.approx(24.3)
    assert report["site_slope_parcel_deg"] == pytest.approx(18.1)


def test_save_report_defaults_site_slope_degrees_to_none_when_omitted(db_path):
    db.save_report(
        db_path, 54023,
        parcel_acres=0.56, building_sqft=2781.6,
        map_image_path=None, streetview_image_path=None, streetview_status="OK",
        generated_at="2026-08-18T00:00:00",
    )

    report = db.get_report(db_path, 54023)
    assert report["site_slope_building_deg"] is None
    assert report["site_slope_parcel_deg"] is None


def test_init_db_migrates_legacy_table_missing_site_slope_degrees(tmp_path):
    path = str(tmp_path / "legacy5.db")
    conn = sqlite3.connect(path)
    conn.execute(
        """
        CREATE TABLE property_reports (
            objectid              INTEGER PRIMARY KEY,
            parcel_acres          REAL,
            building_sqft         REAL,
            map_image_path        TEXT,
            elevation_image_path  TEXT,
            zones_map_image_path  TEXT,
            streetview_image_path TEXT,
            streetview_status     TEXT,
            generated_at          TEXT NOT NULL,
            in_wui_zone           INTEGER,
            fire_station_distance_mi REAL,
            fire_station_name     TEXT,
            historical_fires_json TEXT
        );
        """
    )
    conn.commit()
    conn.close()

    db.init_db(path)

    conn = db.get_connection(path)
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(property_reports_legacy)")}
    conn.close()

    assert "site_slope_building_deg" in cols
    assert "site_slope_parcel_deg" in cols


def test_save_report_stores_locations_of_concern_json(db_path):
    db.save_report(
        db_path, 54023,
        parcel_acres=0.56, building_sqft=2781.6,
        map_image_path=None, streetview_image_path=None, streetview_status="OK",
        generated_at="2026-10-02T00:00:00",
        locations_of_concern_json='[{"label": "Marker 1"}]',
    )

    report = db.get_report(db_path, 54023)
    assert report["locations_of_concern_json"] == '[{"label": "Marker 1"}]'


def test_init_db_migrates_legacy_table_missing_locations_of_concern(tmp_path):
    path = str(tmp_path / "legacy6.db")
    conn = sqlite3.connect(path)
    conn.execute(
        """
        CREATE TABLE property_reports (
            objectid              INTEGER PRIMARY KEY,
            parcel_acres          REAL,
            building_sqft         REAL,
            map_image_path        TEXT,
            streetview_image_path TEXT,
            streetview_status     TEXT,
            generated_at          TEXT NOT NULL
        );
        """
    )
    conn.commit()
    conn.close()

    db.init_db(path)

    conn = db.get_connection(path)
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(property_reports_legacy)")}
    conn.close()
    assert "locations_of_concern_json" in cols


# ---------------------------------------------------------------------------
# Versioned report model (issue #6)
# ---------------------------------------------------------------------------

def _save(db_path, objectid=54023, **overrides):
    kwargs = dict(
        parcel_acres=0.56, building_sqft=2781.6,
        map_image_path="static/generated/map.png",
        streetview_image_path="static/generated/streetview.jpg",
        streetview_status="OK", generated_at="2026-08-15T00:00:00",
    )
    kwargs.update(overrides)
    return db.save_report(db_path, objectid, **kwargs)


def _actions(db_path, report_id):
    return [e["action"] for e in db.list_audit_events(db_path, report_id=report_id)]


def _sync_feature(db_path, objectid, **attrs):
    attributes = {"OBJECTID": objectid, **attrs}
    db.upsert_features(
        db_path, "OBJECTID",
        [{"attributes": attributes, "geometry": {"x": -111.6, "y": 40.7}}],
        "2026-08-14T00:00:00",
    )
    return attributes


def test_get_connection_pragmas(db_path):
    conn = db.get_connection(db_path)
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        conn.close()


def test_foreign_keys_are_enforced(db_path):
    conn = db.get_connection(db_path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO report_versions (report_id, version, generated_at, created_at) "
                "VALUES (9999, 1, 'x', 'x')"
            )
    finally:
        conn.close()


def test_save_report_twice_creates_versions_1_and_2(db_path):
    first = _save(db_path, parcel_acres=0.56, building_sqft=2781.6,
                  generated_at="2026-08-15T00:00:00")
    second = _save(db_path, parcel_acres=1.23, building_sqft=999.5,
                   generated_at="2026-08-15T01:00:00")

    assert first[1] == 1
    assert second[1] == 2
    assert first[0] == second[0]
    report_id = first[0]

    latest = db.get_report(db_path, 54023)
    assert latest["version"] == 2
    assert latest["report_id"] == report_id
    assert latest["parcel_acres"] == 1.23
    assert latest["building_sqft"] == 999.5
    assert latest["generated_at"] == "2026-08-15T01:00:00"

    v1 = db.get_version(db_path, report_id, 1)
    assert v1["parcel_acres"] == 0.56
    assert v1["building_sqft"] == 2781.6
    assert v1["generated_at"] == "2026-08-15T00:00:00"
    assert [v["version"] for v in db.list_versions(db_path, report_id)] == [1, 2]


def test_get_report_picks_highest_version_not_latest_generated_at(db_path):
    # A wrong ORDER BY (generated_at or id) would return version 1 here.
    _save(db_path, parcel_acres=1.0, generated_at="2026-09-01T00:00:00")
    _save(db_path, parcel_acres=2.0, generated_at="2026-01-01T00:00:00")

    report = db.get_report(db_path, 54023)
    assert report["version"] == 2
    assert report["parcel_acres"] == 2.0


def test_get_report_exposes_legacy_columns_and_new_columns(db_path):
    _save(
        db_path, in_wui_zone=True, fire_station_distance_mi=2.35,
        fire_station_name="Station 34", historical_fires_json='[{"a": 1}]',
        site_slope_building_deg=24.3, site_slope_parcel_deg=18.1,
        locations_of_concern_json='[{"label": "Marker 1"}]',
    )
    report = db.get_report(db_path, 54023)
    expected = {
        "objectid": 54023, "parcel_acres": 0.56, "building_sqft": 2781.6,
        "map_image_path": "static/generated/map.png",
        "streetview_image_path": "static/generated/streetview.jpg",
        "streetview_status": "OK", "generated_at": "2026-08-15T00:00:00",
        "in_wui_zone": 1, "fire_station_distance_mi": 2.35,
        "fire_station_name": "Station 34", "historical_fires_json": '[{"a": 1}]',
        "site_slope_building_deg": 24.3, "site_slope_parcel_deg": 18.1,
        "locations_of_concern_json": '[{"label": "Marker 1"}]',
        "status": "ready", "project_id": None, "profile": None, "version": 1,
    }
    for key, value in expected.items():
        assert report[key] == value, key
    assert "report_id" in report.keys()


def test_save_report_snapshots_feature_attributes(db_path):
    attrs = _sync_feature(db_path, 54023, risk_rate="High", score_tot=17)

    report_id, version = _save(db_path)

    stored = db.get_version(db_path, report_id, version)["source_attributes_json"]
    assert json.loads(stored) == attrs
    assert stored == db.list_features(db_path, objectid=54023)[0]["attributes"]


def test_save_report_snapshot_is_per_version(db_path):
    _sync_feature(db_path, 54023, risk_rate="Low")
    report_id, _ = _save(db_path)
    _sync_feature(db_path, 54023, risk_rate="High")
    _save(db_path)

    v1 = db.get_version(db_path, report_id, 1)
    v2 = db.get_version(db_path, report_id, 2)
    assert json.loads(v1["source_attributes_json"])["risk_rate"] == "Low"
    assert json.loads(v2["source_attributes_json"])["risk_rate"] == "High"


def test_save_report_snapshot_null_without_feature_row(db_path):
    report_id, version = _save(db_path, objectid=777)

    row = db.get_version(db_path, report_id, version)
    assert row["source_attributes_json"] is None
    assert row["storage_path"] is None


def test_save_report_sets_status_ready_and_emits_events(db_path):
    report_id, _ = _save(db_path)
    assert _actions(db_path, report_id) == ["report.created", "version.created"]
    created = [e for e in db.list_audit_events(db_path, report_id=report_id)
               if e["action"] == "version.created"][0]
    assert json.loads(created["details_json"]) == {"version": 1}

    db.set_report_status(db_path, report_id, "failed")
    _save(db_path)

    assert db.get_report(db_path, 54023)["status"] == "ready"
    # report.created only on the first call
    actions = _actions(db_path, report_id)
    assert actions.count("report.created") == 1
    assert actions.count("version.created") == 2
    last = db.list_audit_events(db_path, report_id=report_id)[-1]
    assert last["action"] == "version.created"
    assert json.loads(last["details_json"]) == {"version": 2}


def test_save_report_records_actor(db_path):
    report_id, version = _save(db_path, actor="alice")

    events = db.list_audit_events(db_path, report_id=report_id)
    assert {e["actor"] for e in events} == {"alice"}
    assert db.get_version(db_path, report_id, version)["created_by"] == "alice"


def test_save_report_returns_report_id_and_version_tuple(db_path):
    result = _save(db_path)
    assert tuple(result) == (db.get_report(db_path, 54023)["report_id"], 1)


def test_get_report_none_for_unknown_objectid(db_path):
    _save(db_path, objectid=1)
    assert db.get_report(db_path, 2) is None


def test_get_report_none_for_draft_report_without_versions(db_path):
    db.create_report(db_path, 54023)
    assert db.get_report(db_path, 54023) is None


def test_save_report_on_existing_draft_report_creates_version_1(db_path):
    report_id = db.create_report(db_path, 54023)
    assert _save(db_path) == (report_id, 1)
    assert db.get_report(db_path, 54023)["status"] == "ready"
    assert _actions(db_path, report_id).count("report.created") == 1


def test_create_report_starts_as_draft(db_path):
    report_id = db.create_report(db_path, 54023)
    conn = db.get_connection(db_path)
    row = conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
    conn.close()
    assert row["status"] == "draft"
    assert row["objectid"] == 54023
    assert row["project_id"] is None
    assert row["profile"] is None


def test_second_create_report_for_same_objectid_raises(db_path):
    db.create_report(db_path, 54023)
    with pytest.raises(sqlite3.IntegrityError):
        db.create_report(db_path, 54023)


def test_failed_write_rolls_back_whole_transaction(db_path):
    db.create_report(db_path, 54023)
    with pytest.raises(sqlite3.IntegrityError):
        db.create_report(db_path, 54023)
    # The failed insert must not leave a stray audit event behind.
    events = [e for e in db.list_audit_events(db_path) if e["action"] == "report.created"]
    assert len(events) == 1


def test_set_report_status_valid_change_emits_event_with_from_and_to(db_path):
    report_id, _ = _save(db_path)

    db.set_report_status(db_path, report_id, "archived", actor="bob")

    assert db.get_report(db_path, 54023)["status"] == "archived"
    event = db.list_audit_events(db_path, report_id=report_id)[-1]
    assert event["action"] == "report.status_changed"
    assert event["actor"] == "bob"
    assert json.loads(event["details_json"]) == {"from": "ready", "to": "archived"}


@pytest.mark.parametrize("bad", ["done", "READY", "", "queued ", None])
def test_set_report_status_rejects_invalid_status(db_path, bad):
    report_id, _ = _save(db_path)
    before = len(db.list_audit_events(db_path, report_id=report_id))

    with pytest.raises((ValueError, sqlite3.IntegrityError)):
        db.set_report_status(db_path, report_id, bad)

    assert db.get_report(db_path, 54023)["status"] == "ready"
    assert len(db.list_audit_events(db_path, report_id=report_id)) == before


@pytest.mark.parametrize("status", ["draft", "queued", "generating", "ready", "failed", "archived"])
def test_set_report_status_accepts_all_six_statuses(db_path, status):
    report_id = db.create_report(db_path, 54023)
    db.set_report_status(db_path, report_id, status)
    conn = db.get_connection(db_path)
    got = conn.execute("SELECT status FROM reports WHERE id = ?", (report_id,)).fetchone()[0]
    conn.close()
    assert got == status


def test_raw_sql_invalid_report_status_raises_integrity_error(db_path):
    report_id = db.create_report(db_path, 54023)
    conn = db.get_connection(db_path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE reports SET status = 'bogus' WHERE id = ?", (report_id,))
    finally:
        conn.close()


def test_set_report_status_unknown_report_raises_value_error(db_path):
    with pytest.raises(ValueError):
        db.set_report_status(db_path, 9999, "ready")


# --- overrides -------------------------------------------------------------

def test_override_survives_new_version_and_is_not_applied(db_path):
    report_id, _ = _save(db_path, parcel_acres=0.56)
    db.set_override(db_path, report_id, "parcel_acres", 99.9, actor="carol")
    before = [dict(r) for r in db.list_overrides(db_path, report_id)]

    _save(db_path, parcel_acres=0.75)

    assert [dict(r) for r in db.list_overrides(db_path, report_id)] == before
    report = db.get_report(db_path, 54023)
    assert report["version"] == 2
    assert report["parcel_acres"] == 0.75
    assert json.loads(before[0]["value_json"]) == 99.9


def test_second_set_override_updates_row_and_records_before_after(db_path):
    report_id, _ = _save(db_path)
    db.set_override(db_path, report_id, "fire_station_name", "Old")
    db.set_override(db_path, report_id, "fire_station_name", "New")

    rows = db.list_overrides(db_path, report_id)
    assert len(rows) == 1
    assert rows[0]["field"] == "fire_station_name"
    assert json.loads(rows[0]["value_json"]) == "New"

    events = [e for e in db.list_audit_events(db_path, report_id=report_id)
              if e["action"] == "override.set"]
    assert len(events) == 2
    first, second = (json.loads(e["details_json"]) for e in events)
    assert first["before"] is None and first["after"] == "Old"
    assert second["before"] == "Old" and second["after"] == "New"
    assert second["field"] == "fire_station_name"


def test_overrides_are_per_field(db_path):
    report_id, _ = _save(db_path)
    db.set_override(db_path, report_id, "a", 1)
    db.set_override(db_path, report_id, "b", {"x": [1, 2]})
    rows = {r["field"]: json.loads(r["value_json"]) for r in db.list_overrides(db_path, report_id)}
    assert rows == {"a": 1, "b": {"x": [1, 2]}}


def test_clear_override_removes_row_and_emits_event(db_path):
    report_id, _ = _save(db_path)
    db.set_override(db_path, report_id, "parcel_acres", 5.5)

    assert db.clear_override(db_path, report_id, "parcel_acres", actor="dave") is True

    assert db.list_overrides(db_path, report_id) == []
    event = db.list_audit_events(db_path, report_id=report_id)[-1]
    assert event["action"] == "override.cleared"
    assert event["actor"] == "dave"
    assert json.loads(event["details_json"])["field"] == "parcel_acres"


def test_clear_override_with_nothing_to_clear_returns_false_without_event(db_path):
    report_id, _ = _save(db_path)
    before = len(db.list_audit_events(db_path, report_id=report_id))

    assert db.clear_override(db_path, report_id, "nope") is False

    assert len(db.list_audit_events(db_path, report_id=report_id)) == before


def test_set_override_unknown_report_raises_value_error(db_path):
    with pytest.raises(ValueError):
        db.set_override(db_path, 9999, "f", 1)


# --- projects / profiles ----------------------------------------------------

@pytest.mark.parametrize("profile", ["default", "eagle_cove"])
def test_create_project_accepts_known_profiles(db_path, profile):
    project_id = db.create_project(db_path, f"project-{profile}", profile=profile)
    conn = db.get_connection(db_path)
    row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    conn.close()
    assert row["profile"] == profile
    assert row["name"] == f"project-{profile}"


def test_create_project_defaults_to_default_profile(db_path):
    project_id = db.create_project(db_path, "b")
    conn = db.get_connection(db_path)
    assert conn.execute("SELECT profile FROM projects WHERE id = ?", (project_id,)).fetchone()[0] == "default"
    conn.close()


def test_create_project_rejects_unknown_profile(db_path):
    with pytest.raises(ValueError):
        db.create_project(db_path, "b", profile="nonsense")
    conn = db.get_connection(db_path)
    assert conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 0
    conn.close()


def test_create_report_rejects_unknown_profile(db_path):
    with pytest.raises(ValueError):
        db.create_report(db_path, 1, profile="nonsense")


def test_duplicate_project_name_raises_integrity_error(db_path):
    db.create_project(db_path, "same")
    with pytest.raises(sqlite3.IntegrityError):
        db.create_project(db_path, "same", profile="eagle_cove")


def test_create_project_emits_audit_event_scoped_to_project(db_path):
    project_id = db.create_project(db_path, "b1", actor="erin")
    events = db.list_audit_events(db_path, project_id=project_id)
    assert len(events) == 1
    assert events[0]["actor"] == "erin"
    assert events[0]["project_id"] == project_id


def test_effective_profile_prefers_report_then_project_then_default(db_path):
    project_id = db.create_project(db_path, "b", profile="eagle_cove")

    own = db.create_report(db_path, 1, project_id=project_id, profile="default")
    inherited = db.create_report(db_path, 2, project_id=project_id)
    own_eagle = db.create_report(db_path, 3, profile="eagle_cove")
    neither = db.create_report(db_path, 4)

    assert db.get_effective_profile(db_path, own) == "default"
    assert db.get_effective_profile(db_path, inherited) == "eagle_cove"
    assert db.get_effective_profile(db_path, own_eagle) == "eagle_cove"
    assert db.get_effective_profile(db_path, neither) == "default"


# --- audit -----------------------------------------------------------------

def test_audit_events_cannot_be_updated_or_deleted(db_path):
    report_id, _ = _save(db_path)
    event_id = db.list_audit_events(db_path, report_id=report_id)[0]["id"]
    conn = db.get_connection(db_path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE audit_events SET actor = 'x' WHERE id = ?", (event_id,))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM audit_events WHERE id = ?", (event_id,))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM audit_events")
    finally:
        conn.close()
    assert len(db.list_audit_events(db_path, report_id=report_id)) == 2


def test_list_audit_events_ordered_by_id_and_filtered(db_path):
    project_id = db.create_project(db_path, "b")
    r1 = db.create_report(db_path, 1, project_id=project_id)
    r2 = db.create_report(db_path, 2)
    db.set_report_status(db_path, r1, "queued")
    db.set_report_status(db_path, r2, "queued")

    all_events = db.list_audit_events(db_path)
    ids = [e["id"] for e in all_events]
    assert ids == sorted(ids)
    assert {e["report_id"] for e in db.list_audit_events(db_path, report_id=r1)} == {r1}
    project_events = db.list_audit_events(db_path, project_id=project_id)
    assert {e["project_id"] for e in project_events} == {project_id}
    assert r1 in {e["report_id"] for e in project_events}
    assert r2 not in {e["report_id"] for e in project_events}


# --- reports API helpers (issue #8) ----------------------------------------

def _overrides(db_path, report_id):
    return {o["field"]: json.loads(o["value_json"]) for o in db.list_overrides(db_path, report_id)}


def _events(db_path, report_id, action):
    return [e for e in db.list_audit_events(db_path, report_id=report_id) if e["action"] == action]


def test_not_found_error_is_value_error():
    assert issubclass(db.NotFoundError, ValueError)
    assert issubclass(db.ConflictError, Exception)
    assert not issubclass(db.ConflictError, ValueError)


def test_existing_helpers_raise_not_found_error_for_missing_report(db_path):
    with pytest.raises(db.NotFoundError):
        db.set_report_status(db_path, 99, "ready")
    with pytest.raises(db.NotFoundError):
        db.set_override(db_path, 99, "notes", "x")
    with pytest.raises(db.NotFoundError):
        db.get_effective_profile(db_path, 99)


def test_apply_overrides_sets_clears_and_audits(db_path):
    report_id, _ = _save(db_path)
    db.set_override(db_path, report_id, "notes", "old")

    changed = db.apply_overrides(
        db_path, report_id, {"parcel_acres": 1.5, "risk_rate": "High", "notes": None}, actor="me"
    )

    assert changed == ["notes", "parcel_acres", "risk_rate"]
    assert _overrides(db_path, report_id) == {"parcel_acres": 1.5, "risk_rate": "High"}
    sets = _events(db_path, report_id, "override.set")
    assert [json.loads(e["details_json"])["field"] for e in sets[1:]] == ["parcel_acres", "risk_rate"]
    assert json.loads(sets[1]["details_json"]) == {"field": "parcel_acres", "before": None, "after": 1.5}
    assert all(e["actor"] == "me" for e in sets[1:])
    cleared = _events(db_path, report_id, "override.cleared")
    assert len(cleared) == 1
    assert json.loads(cleared[0]["details_json"]) == {"field": "notes", "before": "old"}


def test_apply_overrides_noops_write_nothing(db_path):
    report_id, _ = _save(db_path)
    db.apply_overrides(db_path, report_id, {"parcel_acres": 1.5})
    before_events = len(db.list_audit_events(db_path, report_id=report_id))
    before_updated = db.get_report_summary(db_path, report_id)["updated_at"]

    changed = db.apply_overrides(db_path, report_id, {"parcel_acres": 1.5, "notes": None})
    changed_empty = db.apply_overrides(db_path, report_id, {})

    assert changed == [] and changed_empty == []
    assert len(db.list_audit_events(db_path, report_id=report_id)) == before_events
    assert db.get_report_summary(db_path, report_id)["updated_at"] == before_updated


def test_apply_overrides_bumps_updated_at_only_when_changed(db_path):
    report_id, _ = _save(db_path)
    conn = db.get_connection(db_path)
    conn.execute("UPDATE reports SET updated_at = '2000-01-01T00:00:00' WHERE id = ?", (report_id,))
    conn.commit()
    conn.close()

    db.apply_overrides(db_path, report_id, {"notes": None})
    assert db.get_report_summary(db_path, report_id)["updated_at"] == "2000-01-01T00:00:00"
    db.apply_overrides(db_path, report_id, {"notes": "x"})
    assert db.get_report_summary(db_path, report_id)["updated_at"] > "2000-01-01T00:00:00"


def test_set_and_clear_override_do_not_bump_updated_at(db_path):
    report_id, _ = _save(db_path)
    conn = db.get_connection(db_path)
    conn.execute("UPDATE reports SET updated_at = '2000-01-01T00:00:00' WHERE id = ?", (report_id,))
    conn.commit()
    conn.close()

    db.set_override(db_path, report_id, "notes", "x")
    db.clear_override(db_path, report_id, "notes")

    assert db.get_report_summary(db_path, report_id)["updated_at"] == "2000-01-01T00:00:00"


def test_apply_overrides_missing_and_archived(db_path):
    with pytest.raises(db.NotFoundError):
        db.apply_overrides(db_path, 99, {"notes": "x"})
    report_id, _ = _save(db_path)
    db.archive_report(db_path, report_id)
    n_events = len(db.list_audit_events(db_path, report_id=report_id))

    with pytest.raises(db.ConflictError):
        db.apply_overrides(db_path, report_id, {"notes": "x"})

    assert db.list_overrides(db_path, report_id) == []
    assert len(db.list_audit_events(db_path, report_id=report_id)) == n_events


def test_apply_overrides_is_atomic_when_exception_injected(db_path, monkeypatch):
    report_id, _ = _save(db_path)
    n_events = len(db.list_audit_events(db_path, report_id=report_id))
    calls = {"n": 0}
    original = db._set_override

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("boom")
        return original(*args, **kwargs)

    monkeypatch.setattr(db, "_set_override", flaky)

    with pytest.raises(RuntimeError):
        db.apply_overrides(db_path, report_id, {"a_field": 1, "b_field": 2, "c_field": 3})

    assert calls["n"] == 2
    assert db.list_overrides(db_path, report_id) == []
    assert len(db.list_audit_events(db_path, report_id=report_id)) == n_events


def test_set_override_still_audits_same_value_and_clear_returns_false(db_path):
    report_id, _ = _save(db_path)
    db.set_override(db_path, report_id, "notes", "x")
    db.set_override(db_path, report_id, "notes", "x")
    assert len(_events(db_path, report_id, "override.set")) == 2
    assert db.clear_override(db_path, report_id, "nothing") is False
    assert _events(db_path, report_id, "override.cleared") == []


def test_archive_report(db_path):
    report_id, _ = _save(db_path)

    assert db.archive_report(db_path, report_id, actor="a") is True

    assert db.get_report_summary(db_path, report_id)["status"] == "archived"
    events = _events(db_path, report_id, "report.archived")
    assert len(events) == 1 and events[0]["actor"] == "a"
    assert json.loads(events[0]["details_json"]) == {"from": "ready", "to": "archived"}
    assert db.archive_report(db_path, report_id) is False
    assert len(_events(db_path, report_id, "report.archived")) == 1


@pytest.mark.parametrize("status", ["queued", "generating"])
def test_archive_report_conflicts_while_in_flight(db_path, status):
    report_id = db.create_report(db_path, 1)
    db.set_report_status(db_path, report_id, status)

    with pytest.raises(db.ConflictError):
        db.archive_report(db_path, report_id)

    assert db.get_report_summary(db_path, report_id)["status"] == status
    assert _events(db_path, report_id, "report.archived") == []


def test_archive_missing_report(db_path):
    with pytest.raises(db.NotFoundError):
        db.archive_report(db_path, 99)


def test_restore_report_goes_to_ready_with_versions_else_draft(db_path):
    with_version, _ = _save(db_path, objectid=1)
    without = db.create_report(db_path, 2)
    for rid in (with_version, without):
        db.archive_report(db_path, rid)

    assert db.restore_report(db_path, with_version) == "ready"
    assert db.restore_report(db_path, without, actor="z") == "draft"

    assert db.get_report_summary(db_path, without)["status"] == "draft"
    ev = _events(db_path, without, "report.restored")
    assert len(ev) == 1 and ev[0]["actor"] == "z"
    assert json.loads(ev[0]["details_json"]) == {"from": "archived", "to": "draft"}


def test_restore_errors(db_path):
    report_id, _ = _save(db_path)
    with pytest.raises(db.ConflictError):
        db.restore_report(db_path, report_id)
    with pytest.raises(db.NotFoundError):
        db.restore_report(db_path, 99)


def test_list_reports_page_defaults_exclude_archived_and_count(db_path):
    a, _ = _save(db_path, objectid=1)
    b, _ = _save(db_path, objectid=2)
    db.archive_report(db_path, b)

    rows, total = db.list_reports_page(db_path)
    assert [r["id"] for r in rows] == [a] and total == 1
    rows, total = db.list_reports_page(db_path, statuses=["archived"])
    assert [r["id"] for r in rows] == [b] and total == 1
    rows, total = db.list_reports_page(db_path, limit=1, offset=0, statuses=["ready", "archived"],
                                       sort=(("id", False),))
    assert [r["id"] for r in rows] == [a] and total == 2


def test_get_report_summary_has_no_status_filter_and_missing_is_none(db_path):
    rid, _ = _save(db_path)
    db.archive_report(db_path, rid)
    assert db.get_report_summary(db_path, rid)["id"] == rid
    assert db.get_report_summary(db_path, 99) is None


def test_list_versions_page_and_audit_page(db_path):
    rid, _ = _save(db_path)
    _save(db_path)
    _save(db_path)

    rows, total = db.list_versions_page(db_path, rid, descending=True, limit=2, offset=0)
    assert [r["version"] for r in rows] == [3, 2] and total == 3
    rows, _ = db.list_versions_page(db_path, rid, descending=False, limit=2, offset=2)
    assert [r["version"] for r in rows] == [3]

    rows, total = db.list_audit_events_page(db_path, rid, descending=False, limit=100, offset=0)
    ids = [r["id"] for r in rows]
    assert ids == sorted(ids) and total == 4  # report.created + 3 x version.created
    rows, _ = db.list_audit_events_page(db_path, rid, descending=True, limit=100, offset=0)
    assert [r["id"] for r in rows] == sorted(ids, reverse=True)


def test_db_score_component_fields_match_report_builder():
    import report_builder

    assert tuple(db.SCORE_COMPONENT_FIELDS) == tuple(report_builder.SCORE_COMPONENT_FIELDS)


def test_item_score_fields_match_the_registry():
    import report_fields
    specs = [s for profile in report_fields.ITEM_FIELDS.values() for s in profile.values()]
    assert {f: set(names) for f, names in db.ITEM_SCORE_FIELDS.items()} == {
        f: {s.name for s in specs if s.component == f} for f in db.SCORE_COMPONENT_FIELDS
    }
    assert set(db.INVERTED_ITEM_FIELDS) == {s.name for s in specs if s.inverted}


# --- override snapshot (#89) -------------------------------------------------------------------

def test_version_snapshots_the_overrides_saved_when_it_was_created(db_path):
    report_id, v1 = _save(db_path)
    db.set_override(db_path, report_id, "risk_rate", "High")
    db.set_override(db_path, report_id, "score_z1", 9)
    _, v2 = _save(db_path)
    db.set_override(db_path, report_id, "risk_rate", "Extreme")
    db.clear_override(db_path, report_id, "score_z1")
    _, v3 = _save(db_path)

    snapshots = [db.get_version(db_path, report_id, v)["overrides_json"] for v in (v1, v2, v3)]
    assert snapshots[0] is None
    assert json.loads(snapshots[1]) == {"risk_rate": "High", "score_z1": 9}
    assert json.loads(snapshots[2]) == {"risk_rate": "Extreme"}


def test_override_snapshot_belongs_to_its_own_report(db_path):
    report_id, _ = _save(db_path, objectid=1)
    db.set_override(db_path, report_id, "risk_rate", "High")
    other_id, version = _save(db_path, objectid=2)
    assert db.get_version(db_path, other_id, version)["overrides_json"] is None
