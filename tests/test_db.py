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


def test_save_report_stores_elevation_image_path(db_path):
    db.save_report(
        db_path, 54023,
        parcel_acres=0.56, building_sqft=2781.6,
        map_image_path=None, streetview_image_path=None, streetview_status="OK",
        generated_at="2026-08-17T00:00:00",
        elevation_image_path="generated/elevation.png",
    )

    report = db.get_report(db_path, 54023)
    assert report["elevation_image_path"] == "generated/elevation.png"


def test_save_report_defaults_elevation_image_path_to_none_when_omitted(db_path):
    db.save_report(
        db_path, 54023,
        parcel_acres=0.56, building_sqft=2781.6,
        map_image_path=None, streetview_image_path=None, streetview_status="OK",
        generated_at="2026-08-17T00:00:00",
    )

    assert db.get_report(db_path, 54023)["elevation_image_path"] is None


def test_init_db_migrates_legacy_table_missing_elevation_image_path(tmp_path):
    path = str(tmp_path / "legacy2.db")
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
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(property_reports)")}
    conn.close()

    assert "elevation_image_path" in cols


def test_save_report_stores_zones_map_image_path(db_path):
    db.save_report(
        db_path, 54023,
        parcel_acres=0.56, building_sqft=2781.6,
        map_image_path=None, streetview_image_path=None, streetview_status="OK",
        generated_at="2026-08-17T00:00:00",
        zones_map_image_path="generated/zones_map.png",
    )

    report = db.get_report(db_path, 54023)
    assert report["zones_map_image_path"] == "generated/zones_map.png"


def test_save_report_defaults_zones_map_image_path_to_none_when_omitted(db_path):
    db.save_report(
        db_path, 54023,
        parcel_acres=0.56, building_sqft=2781.6,
        map_image_path=None, streetview_image_path=None, streetview_status="OK",
        generated_at="2026-08-17T00:00:00",
    )

    assert db.get_report(db_path, 54023)["zones_map_image_path"] is None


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
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(property_reports)")}
    conn.close()

    assert "historical_fires_json" in cols


def test_init_db_migrates_legacy_table_missing_zones_map_image_path(tmp_path):
    path = str(tmp_path / "legacy3.db")
    conn = sqlite3.connect(path)
    conn.execute(
        """
        CREATE TABLE property_reports (
            objectid              INTEGER PRIMARY KEY,
            parcel_acres          REAL,
            building_sqft         REAL,
            map_image_path        TEXT,
            elevation_image_path  TEXT,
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
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(property_reports)")}
    conn.close()

    assert "zones_map_image_path" in cols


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
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(property_reports)")}
    row = conn.execute("SELECT * FROM property_reports WHERE objectid = 54023").fetchone()
    conn.close()

    assert "in_wui_zone" in cols
    assert row["parcel_acres"] == 0.56
    assert row["in_wui_zone"] is None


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
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(property_reports)")}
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
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(property_reports)")}
    conn.close()
    assert "locations_of_concern_json" in cols
