"""Shared helpers for the job/worker tests (#9). All external services are faked; no network."""
import json
import os
from types import SimpleNamespace
from unittest.mock import MagicMock

import db
import worker

PARCEL = {"type": "Polygon", "coordinates": [[[-111.51, 40.59], [-111.49, 40.59], [-111.49, 40.61],
                                              [-111.51, 40.61], [-111.51, 40.59]]]}
BUILDING = {"type": "Polygon", "coordinates": [[[-111.505, 40.595], [-111.50, 40.595],
                                                [-111.50, 40.60], [-111.505, 40.60],
                                                [-111.505, 40.595]]]}
BUFFER = {"type": "Polygon", "coordinates": [[[-111.5003, 40.5997], [-111.4997, 40.5997],
                                              [-111.4997, 40.6003], [-111.5003, 40.6003],
                                              [-111.5003, 40.5997]]]}
MAP_BYTES = b"MOCK-MAP-PNG-BYTES"
SV_BYTES = b"MOCK-STREETVIEW-JPG"
ACRES = 1.25
SQFT = 2400.0
STATION_M = 3218.688  # exactly 2.0 miles

RUN_KW = dict(timeout_s=30, retry_base_s=0, heartbeat_s=60)


def fake_services(monkeypatch, *, parcel=PARCEL, building=BUILDING, streetview_fails=False):
    """Replace every external dependency of `generation` with deterministic fakes."""
    import generation

    geometry = SimpleNamespace(
        find_containing_feature=MagicMock(return_value={"geometry": parcel} if parcel else None),
        find_nearest_feature=MagicMock(return_value=None),
        bbox_with_padding=MagicMock(return_value=(0, 0, 1, 1)),
        find_largest_feature_within=MagicMock(
            return_value={"geometry": building} if building else None),
        find_nearest_feature_within=MagicMock(
            return_value={"geometry": building} if building else None),
        point_buffer=MagicMock(return_value=BUFFER),
        NO_PARCEL_BUFFER_M=30,
        features_within_bbox=MagicMock(return_value=[]),
        polygon_area_m2=MagicMock(return_value=1.0),
        acres=MagicMock(return_value=ACRES),
        square_feet=MagicMock(return_value=SQFT),
        nearest_point_m=MagicMock(return_value=(STATION_M, "Station Mock")),
        polygons_sorted_by_distance_m=MagicMock(return_value=[]),
    )
    arcgis_public = MagicMock()
    arcgis_public.fetch_geojson_features_in_bbox.return_value = []
    arcgis_public.point_intersects_layer.return_value = True
    arcgis_public.fetch_point_features.return_value = [
        {"geometry": {"x": -111.5, "y": 40.6}, "attributes": {"NAME": "Station Mock"}}]
    arcgis_public.fetch_polygon_features_near.return_value = []
    mapping = MagicMock()
    mapping.fetch_static_map_image.return_value = MAP_BYTES
    mapping.static_map_bbox.return_value = (0, 0, 1, 1)
    mapping.scale_bar.return_value = {"label": "x"}
    elevation = MagicMock()
    elevation.compute_site_slope_degrees.return_value = (5.0, 8.0)
    streetview = MagicMock()
    if streetview_fails:
        streetview.fetch_streetview_image.side_effect = RuntimeError("sv down")
    else:
        streetview.fetch_streetview_image.return_value = (SV_BYTES, "OK")
    loc = MagicMock()
    loc.fetch_locations_of_concern.return_value = ([], [])
    loc.fetch_general_notes.return_value = ([], [])
    arcgis_client = MagicMock()
    for name, fake in dict(geometry=geometry, arcgis_public=arcgis_public, mapping=mapping,
                           elevation=elevation, streetview=streetview,
                           locations_of_concern=loc, arcgis_client=arcgis_client).items():
        monkeypatch.setattr(generation, name, fake)
    return SimpleNamespace(geometry=geometry, arcgis_public=arcgis_public, mapping=mapping,
                           elevation=elevation, streetview=streetview, arcgis_client=arcgis_client,
                           locations_of_concern=loc)


def seed_report(path, storage_root, objectid=1, attrs=None, with_version=True):
    """A feature row plus (optionally) a version 1 with files on disk. Returns the report id."""
    attributes = {"OBJECTID": objectid, "UTAddPtID": f"ADDR {objectid}", "risk_rate": "Low",
                  **(attrs or {})}
    db.upsert_features(path, "OBJECTID",
                       [{"attributes": attributes, "geometry": {"x": -111.5, "y": 40.6}}],
                       "2026-10-01T00:00:00+00:00")
    if not with_version:
        return db.create_report(path, objectid)
    return _seed_v1(path, storage_root, objectid)


def _seed_v1(path, storage_root, objectid):
    report_id = db.create_report(path, objectid)
    rel = f"reports/{report_id}/v1"
    os.makedirs(os.path.join(storage_root, rel, "images"))
    with open(os.path.join(storage_root, rel, "images", "map.png"), "wb") as f:
        f.write(b"V1-MAP")
    db.save_report(
        path, objectid, parcel_acres=0.5, building_sqft=1000.0, map_image_path="images/map.png",
        streetview_image_path="images/streetview.jpg", streetview_status="OK",
        generated_at="2026-10-05T12:00:00+00:00", in_wui_zone=0, fire_station_distance_mi=9.0,
        fire_station_name="Old Station", historical_fires_json=None,
        site_slope_building_deg=1.0, site_slope_parcel_deg=2.0, locations_of_concern_json=None,
        storage_path=rel,
    )
    return report_id


def run(path, root, worker_id="w1", **kw):
    return worker.run_once(path, root, worker_id, **{**RUN_KW, **kw})


def report_status(path, report_id):
    conn = db.get_connection(path)
    try:
        return conn.execute("SELECT status FROM reports WHERE id=?", (report_id,)).fetchone()[0]
    finally:
        conn.close()


def versions(path, report_id):
    return [dict(v) for v in db.list_versions(path, report_id)]


def actions(path, report_id, action=None):
    return [e for e in db.list_audit_events(path, report_id=report_id)
            if action is None or e["action"] == action]


def status_changes(path, report_id):
    return [(json.loads(e["details_json"])["from"], json.loads(e["details_json"])["to"])
            for e in actions(path, report_id, "report.status_changed")]


def sql(path, query, params=()):
    conn = db.get_connection(path)
    try:
        cur = conn.execute(query, params)
        conn.commit()
        return cur.fetchall()
    finally:
        conn.close()


def staging_dirs(root):
    found = []
    for base, dirs, _files in os.walk(root):
        found += [d for d in dirs if d.startswith(".staging-")]
    return found
