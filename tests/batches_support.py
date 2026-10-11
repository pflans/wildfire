"""Shared helpers for the batch tests (#10). All external services are faked; no network."""
import json
from unittest.mock import MagicMock

import pytest

import app as app_module
from auth_support import signed_in_client
import config
import db
from jobs_support import fake_services

PARCEL_GEOM = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
FOOTPRINT_GEOM = {"type": "Polygon", "coordinates": [[[0.1, 0.1], [0.2, 0.1], [0.2, 0.2], [0.1, 0.1]]]}
HA_LAYER_URL = "https://example.test/ha/FeatureServer/0"


def ha_feature(oid, building_id, *, parcel_id=None, lat=40.68, lon=-111.50, risk_rate="Low",
               geometry="point", **extra):
    """An Eagle Cove HA layer feature as returned by arcgis_client.fetch_all_features."""
    attrs = {
        "OBJECTID": oid, "BuildingID": building_id,
        "ParcelID": f"PARCEL-{oid}" if parcel_id is None else parcel_id,
        "UTAddPtID": f"PARK CITY | {oid} EAGLE COVE DR", "Status": "Done", "assessor": "AB",
        "assess_date": 1700000000000, "risk_rate": risk_rate, **extra,
    }
    geom = {"x": lon, "y": lat} if geometry == "point" else None
    return {"attributes": attrs, "geometry": geom}


def ha_response(features, id_field="OBJECTID"):
    return {"features": features, "objectIdFieldName": id_field}


@pytest.fixture
def storage_dir(tmp_path):
    p = tmp_path / "storage"
    p.mkdir()
    return p


@pytest.fixture
def api_app(tmp_path, storage_dir):
    return app_module.create_app({
        "DATABASE": str(tmp_path / "reports.db"), "STORAGE_DIR": str(storage_dir),
        "TESTING": True})


@pytest.fixture
def client(api_app):
    return signed_in_client(api_app, role="editor")


@pytest.fixture
def path(api_app):
    return api_app.config["DATABASE"]


@pytest.fixture
def root(storage_dir):
    return str(storage_dir)


@pytest.fixture
def wildwood(monkeypatch):
    """Configure the (fake) Eagle Cove credentials and layer URL."""
    monkeypatch.setattr(config, "WILDWOODRISK_CLIENT_ID", "ww-id")
    monkeypatch.setattr(config, "WILDWOODRISK_CLIENT_SECRET", "ww-secret")
    monkeypatch.setattr(config, "EAGLE_COVE_HA_LAYER_URL", HA_LAYER_URL)


@pytest.fixture
def fakes(monkeypatch, wildwood):
    """fake_services plus the Eagle Cove geometry helpers (not in the #9 fake)."""
    f = fake_services(monkeypatch)
    f.geometry.find_feature_by_property = MagicMock(return_value={"geometry": PARCEL_GEOM})
    f.geometry.find_nearest_feature_within = MagicMock(return_value={"geometry": FOOTPRINT_GEOM})
    f.arcgis_client.get_access_token.return_value = "tok"
    f.arcgis_client.fetch_all_features.return_value = ha_response([])
    return f


def seed_ec_features(path, features, synced_at="2026-10-01T00:00:00+00:00"):
    """Write HA features the way the import does: objectid = -OBJECTID, attributes unchanged."""
    ids = []
    conn = db.get_connection(path)
    try:
        for feat in features:
            attrs = feat["attributes"]
            geom = feat["geometry"] or {}
            oid = db.eagle_cove_objectid(attrs["OBJECTID"])
            conn.execute(
                "INSERT INTO features (objectid, attributes, lat, lon, synced_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(objectid) DO UPDATE SET "
                "attributes=excluded.attributes, lat=excluded.lat, lon=excluded.lon, "
                "synced_at=excluded.synced_at",
                (oid, json.dumps(attrs), geom.get("y"), geom.get("x"), synced_at))
            ids.append(oid)
        conn.commit()
    finally:
        conn.close()
    return ids


def seed_default_feature(path, objectid, **attrs):
    db.upsert_features(
        path, "OBJECTID",
        [{"attributes": {"OBJECTID": objectid, "UTAddPtID": f"ADDR {objectid}", **attrs},
          "geometry": {"x": -111.5, "y": 40.6}}],
        "2026-10-01T00:00:00+00:00")


def err(resp, status, code=None):
    assert resp.status_code == status, resp.get_data(as_text=True)
    assert resp.mimetype == "application/json"
    body = resp.get_json()["error"]
    if code:
        assert body["code"] == code
    return body


def post_batch(client, **body):
    return client.post("/api/v1/batches", json=body)


def new_ec_batch(client, path, oids=(1, 2, 3), name="Eagle Cove", features=None):
    """Seed HA features directly and create an eagle_cove batch of draft reports over them."""
    feats = features or [ha_feature(i, f"2-{i}") for i in oids]
    ids = seed_ec_features(path, feats)
    resp = post_batch(client, name=name, profile="eagle_cove", objectids=ids)
    assert resp.status_code == 201, resp.get_data(as_text=True)
    return resp.get_json()["id"]


def batch_reports(path, batch_id):
    conn = db.get_connection(path)
    try:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM reports WHERE batch_id = ? ORDER BY id", (batch_id,))]
    finally:
        conn.close()


def run_until_idle(path, root, limit=200, **kw):
    from jobs_support import run
    ran = []
    for _ in range(limit):
        job_id = run(path, root, **kw)
        if job_id is None:
            return ran
        ran.append(job_id)
    raise AssertionError("worker did not go idle")


def job_row(path, job_id):
    return dict(db.get_job(path, job_id))


def job_result(path, job_id):
    progress = json.loads(job_row(path, job_id)["progress_json"] or "null") or {}
    return progress.get("result")
