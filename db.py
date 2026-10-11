import json
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS features (
    objectid   INTEGER PRIMARY KEY,
    attributes TEXT NOT NULL,
    lat        REAL,
    lon        REAL,
    synced_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS property_reports (
    objectid               INTEGER PRIMARY KEY,
    parcel_acres           REAL,
    building_sqft          REAL,
    map_image_path         TEXT,
    elevation_image_path   TEXT,
    zones_map_image_path   TEXT,
    streetview_image_path  TEXT,
    streetview_status      TEXT,
    generated_at           TEXT NOT NULL,
    in_wui_zone            INTEGER,
    fire_station_distance_mi REAL,
    fire_station_name      TEXT,
    historical_fires_json  TEXT,
    site_slope_building_deg REAL,
    site_slope_parcel_deg  REAL
);

CREATE TABLE IF NOT EXISTS report_versions (
    objectid      INTEGER NOT NULL,
    version       INTEGER NOT NULL,
    generated_at  TEXT NOT NULL,
    attributes    TEXT NOT NULL,
    lat           REAL,
    lon           REAL,
    report_json   TEXT NOT NULL,
    PRIMARY KEY (objectid, version)
);
"""


def get_connection(db_path):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path):
    conn = get_connection(db_path)
    conn.executescript(SCHEMA)
    existing_cols = {row["name"] for row in conn.execute("PRAGMA table_info(property_reports)")}
    if "in_wui_zone" not in existing_cols:
        conn.execute("ALTER TABLE property_reports ADD COLUMN in_wui_zone INTEGER")
    if "fire_station_distance_mi" not in existing_cols:
        conn.execute("ALTER TABLE property_reports ADD COLUMN fire_station_distance_mi REAL")
    if "fire_station_name" not in existing_cols:
        conn.execute("ALTER TABLE property_reports ADD COLUMN fire_station_name TEXT")
    if "elevation_image_path" not in existing_cols:
        conn.execute("ALTER TABLE property_reports ADD COLUMN elevation_image_path TEXT")
    if "zones_map_image_path" not in existing_cols:
        conn.execute("ALTER TABLE property_reports ADD COLUMN zones_map_image_path TEXT")
    if "historical_fires_json" not in existing_cols:
        conn.execute("ALTER TABLE property_reports ADD COLUMN historical_fires_json TEXT")
    if "site_slope_building_deg" not in existing_cols:
        conn.execute("ALTER TABLE property_reports ADD COLUMN site_slope_building_deg REAL")
    if "site_slope_parcel_deg" not in existing_cols:
        conn.execute("ALTER TABLE property_reports ADD COLUMN site_slope_parcel_deg REAL")
    conn.commit()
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


def save_report(
    db_path,
    objectid,
    parcel_acres,
    building_sqft,
    map_image_path,
    streetview_image_path,
    streetview_status,
    generated_at,
    elevation_image_path=None,
    zones_map_image_path=None,
    in_wui_zone=None,
    fire_station_distance_mi=None,
    fire_station_name=None,
    historical_fires_json=None,
    site_slope_building_deg=None,
    site_slope_parcel_deg=None,
):
    conn = get_connection(db_path)
    conn.execute(
        """
        INSERT INTO property_reports (
            objectid, parcel_acres, building_sqft, map_image_path, elevation_image_path,
            zones_map_image_path, streetview_image_path, streetview_status, generated_at,
            in_wui_zone, fire_station_distance_mi, fire_station_name, historical_fires_json,
            site_slope_building_deg, site_slope_parcel_deg
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(objectid) DO UPDATE SET
            parcel_acres              = excluded.parcel_acres,
            building_sqft             = excluded.building_sqft,
            map_image_path            = excluded.map_image_path,
            elevation_image_path      = excluded.elevation_image_path,
            zones_map_image_path      = excluded.zones_map_image_path,
            streetview_image_path     = excluded.streetview_image_path,
            streetview_status         = excluded.streetview_status,
            generated_at              = excluded.generated_at,
            in_wui_zone               = excluded.in_wui_zone,
            fire_station_distance_mi  = excluded.fire_station_distance_mi,
            fire_station_name         = excluded.fire_station_name,
            historical_fires_json     = excluded.historical_fires_json,
            site_slope_building_deg   = excluded.site_slope_building_deg,
            site_slope_parcel_deg     = excluded.site_slope_parcel_deg
        """,
        (
            objectid,
            parcel_acres,
            building_sqft,
            map_image_path,
            elevation_image_path,
            zones_map_image_path,
            streetview_image_path,
            streetview_status,
            generated_at,
            in_wui_zone,
            fire_station_distance_mi,
            fire_station_name,
            historical_fires_json,
            site_slope_building_deg,
            site_slope_parcel_deg,
        ),
    )
    conn.commit()
    conn.close()


def get_report(db_path, objectid):
    conn = get_connection(db_path)
    row = conn.execute(
        "SELECT * FROM property_reports WHERE objectid = ?", (objectid,)
    ).fetchone()
    conn.close()
    return row


def next_report_version(db_path, objectid):
    conn = get_connection(db_path)
    row = conn.execute(
        "SELECT MAX(version) AS v FROM report_versions WHERE objectid = ?", (objectid,)
    ).fetchone()
    conn.close()
    return (row["v"] or 0) + 1


def save_report_version(db_path, objectid, version, generated_at, attributes, lat, lon, report):
    conn = get_connection(db_path)
    conn.execute(
        """
        INSERT INTO report_versions (objectid, version, generated_at, attributes, lat, lon, report_json)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (objectid, version, generated_at, attributes, lat, lon, json.dumps(report)),
    )
    conn.commit()
    conn.close()


def list_report_versions(db_path, objectid):
    conn = get_connection(db_path)
    rows = conn.execute(
        "SELECT version, generated_at FROM report_versions WHERE objectid = ? ORDER BY version",
        (objectid,),
    ).fetchall()
    conn.close()
    return rows


def get_report_version(db_path, objectid, version):
    conn = get_connection(db_path)
    row = conn.execute(
        "SELECT * FROM report_versions WHERE objectid = ? AND version = ?", (objectid, version)
    ).fetchone()
    conn.close()
    return row
