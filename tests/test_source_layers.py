"""Projects import any Eagle Cove-schema ArcGIS layer (#108): the source_layers migration, the
per-layer objectid namespace, creating a project from a layer URL, sync and re-sync, report
generation and the summary sheet for a second layer. Every external service is faked."""
import importlib
import json
import sqlite3

import pytest

import api.arcgis
import api.projects
import config
import db
import migrations
import summary_sheet
from projects_support import (  # noqa: F401  (fixtures)
    HA_LAYER_URL, api_app, project_reports, client, err, fakes, ha_feature, ha_response,
    job_result, job_row, path, post_project, root, seed_ec_features, storage_dir, wildwood,
)
from jobs_support import run, sql
from test_summary_sheet import install, make_services, run_summary, summary_file

SECOND_URL = "https://example.test/other/FeatureServer/2"
SPAN = 2 ** 32


def layer_info(fields=("OBJECTID", "BuildingID", "ParcelID", "UTAddPtID", "risk_rate"),
               geometry_type="esriGeometryPoint", type="Feature Layer"):
    return {"type": type, "geometryType": geometry_type,
            "fields": [{"name": f} for f in fields]}


@pytest.fixture
def layers(monkeypatch, fakes):
    """Fake ArcGIS: the HA layer and a second layer with features of their own, both with the
    Eagle Cove HA schema. Returns {url: features}, which tests may change."""
    by_url = {HA_LAYER_URL: [], SECOND_URL: []}
    fakes.arcgis_client.fetch_all_features.side_effect = (
        lambda token, url, **kw: ha_response(by_url[url]))
    fakes.arcgis_client.fetch_layer_info.return_value = layer_info()
    monkeypatch.setattr(api.projects, "arcgis_client", fakes.arcgis_client)
    monkeypatch.setattr(api.arcgis, "arcgis_client", fakes.arcgis_client)
    return by_url


def create_from_layer(client, url=SECOND_URL, name="Second"):
    resp = post_project(client, name=name, source=url)
    assert resp.status_code == 201, resp.get_data(as_text=True)
    body = resp.get_json()
    return body["id"], body["active_job"]["id"]


def layer_key(path, project_id):
    return sql(path, "SELECT source_layer_key FROM projects WHERE id = ?", (project_id,))[0][0]


# --- objectid namespace -----------------------------------------------------------------------

def test_layer_objectids_keep_eagle_cove_ids_and_never_collide():
    assert db.layer_objectid(db.EAGLE_COVE_LAYER_KEY, 7) == db.eagle_cove_objectid(7) == -7
    assert db.layer_objectid(1, 7) == -(SPAN + 7)
    assert db.layer_key_of(-7) == 0 and db.layer_key_of(-(SPAN + 7)) == 1
    assert db.layer_key_of(db.layer_objectid(3, SPAN - 1)) == 3
    assert db.layer_key_of(5) is None
    ids = {db.layer_objectid(k, n) for k in range(3) for n in (1, 2, SPAN - 1)}
    assert len(ids) == 9 and all(i < 0 for i in ids)
    assert db.source_of(db.layer_objectid(2, 1)) == db.EAGLE_COVE_SOURCE


@pytest.mark.parametrize("bad", [0, -1, SPAN, 1.5, True])
def test_layer_objectid_rejects_ids_outside_the_32_bit_range(bad):
    with pytest.raises(ValueError):
        db.layer_objectid(1, bad)


# --- migration --------------------------------------------------------------------------------

def test_migration_points_existing_eagle_cove_projects_at_the_ha_layer(tmp_path, monkeypatch):
    path = str(tmp_path / "v4.db")
    monkeypatch.setattr(migrations, "MIGRATIONS", migrations.MIGRATIONS[:4])
    db.init_db(path)
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO batches (name, profile, created_at) VALUES ('ec', 'eagle_cove', 'x')")
    conn.execute("INSERT INTO batches (name, profile, created_at) VALUES ('d', 'default', 'x')")
    conn.execute("INSERT INTO features (objectid, attributes, synced_at) VALUES (-3, '{}', 'x')")
    conn.execute("INSERT INTO reports (objectid, batch_id, status, created_at, updated_at) "
                 "VALUES (-3, 1, 'draft', 'x', 'x')")
    conn.commit()
    conn.close()
    monkeypatch.undo()

    db.init_db(path)

    assert [tuple(r) for r in sql(path, "SELECT key, url FROM source_layers")] == [
        (0, HA_LAYER_URL)]
    assert [tuple(r) for r in sql(path, "SELECT name, source_layer_key FROM projects "
                                        "ORDER BY id")] == [("ec", 0), ("d", None)]
    assert sql(path, "SELECT objectid FROM reports")[0][0] == -3
    assert db.get_project(path, 1)["source_url"] == HA_LAYER_URL
    assert db.get_project(path, 2)["source_url"] is None


def test_migration_default_layer_url_matches_config(monkeypatch):
    # The tests set EAGLE_COVE_HA_LAYER_URL; compare the built-in defaults without it.
    monkeypatch.delenv("EAGLE_COVE_HA_LAYER_URL")
    try:
        importlib.reload(config)
        importlib.reload(migrations)
        assert migrations.EAGLE_COVE_HA_LAYER_URL == config.EAGLE_COVE_HA_LAYER_URL
        assert "/EagleMountainsHA2/" in config.EAGLE_COVE_HA_LAYER_URL
    finally:
        monkeypatch.undo()
        importlib.reload(config)
        importlib.reload(migrations)


def _v6_db(tmp_path, monkeypatch, layers):
    """A database at migration 6 with the given (key, url) source layers."""
    path = str(tmp_path / "v6.db")
    monkeypatch.setattr(migrations, "MIGRATIONS", migrations.MIGRATIONS[:6])
    db.init_db(path)
    conn = sqlite3.connect(path)
    conn.execute("DELETE FROM source_layers")
    conn.executemany("INSERT INTO source_layers (key, url, created_at) VALUES (?, ?, 'x')", layers)
    conn.execute("INSERT INTO batches (name, profile, created_at, source_layer_key) "
                 "VALUES ('ec', 'eagle_cove', 'x', 0)")
    conn.commit()
    conn.close()
    monkeypatch.undo()
    return path


def test_migration_moves_the_old_ha_layer_to_ha2(tmp_path, monkeypatch):
    path = _v6_db(tmp_path, monkeypatch, [(0, migrations.EAGLE_COVE_OLD_HA_LAYER_URL)])

    db.init_db(path)

    assert [tuple(r) for r in sql(path, "SELECT key, url FROM source_layers")] == [
        (0, HA_LAYER_URL)]
    assert db.get_project(path, 1)["source_url"] == HA_LAYER_URL


@pytest.mark.parametrize("layers", [
    [(0, "https://example.test/custom/FeatureServer/1")],
    [(0, migrations.EAGLE_COVE_OLD_HA_LAYER_URL), (1, HA_LAYER_URL)],
], ids=["other-url", "ha2-already-a-layer"])
def test_migration_leaves_other_layers_alone(tmp_path, monkeypatch, layers):
    path = _v6_db(tmp_path, monkeypatch, layers)

    db.init_db(path)

    assert [tuple(r) for r in sql(path, "SELECT key, url FROM source_layers ORDER BY key")] == layers


# --- create from a layer URL ------------------------------------------------------------------

def test_create_from_layer_url_stores_the_layer_and_queues_a_sync(client, path, layers, fakes):
    resp = post_project(client, name="Second", source=SECOND_URL + "/")
    assert resp.status_code == 201, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body["profile"] == "eagle_cove" and body["source_url"] == SECOND_URL
    assert body["active_job"]["type"] == "sync_project_source"
    fakes.arcgis_client.get_access_token.assert_called_with("ww-id", "ww-secret")
    fakes.arcgis_client.fetch_layer_info.assert_called_once_with("tok", SECOND_URL)
    assert layer_key(path, body["id"]) == 1

    # the same layer again reuses its key; the shorthand is the Eagle Cove HA layer
    again, _ = create_from_layer(client, name="Second again")
    assert layer_key(path, again) == 1
    ec = post_project(client, name="EC", source="eagle_cove_ha").get_json()
    assert ec["source_url"] == HA_LAYER_URL and layer_key(path, ec["id"]) == 0
    assert sql(path, "SELECT COUNT(*) FROM source_layers")[0][0] == 2


def test_create_rejects_a_layer_missing_required_fields(client, path, layers, fakes):
    fakes.arcgis_client.fetch_layer_info.return_value = layer_info(fields=("OBJECTID", "ParcelID"))
    body = err(post_project(client, name="x", source=SECOND_URL), 422)
    assert body["details"] == {"fields": ["UTAddPtID"]}
    assert sql(path, "SELECT COUNT(*) FROM projects")[0][0] == 0
    assert sql(path, "SELECT COUNT(*) FROM source_layers")[0][0] == 1


@pytest.mark.parametrize("info", [
    layer_info(geometry_type="esriGeometryPolygon"), layer_info(type="Table")])
def test_create_rejects_a_layer_that_is_not_a_point_feature_layer(client, layers, fakes, info):
    fakes.arcgis_client.fetch_layer_info.return_value = info
    assert "point feature layer" in err(post_project(client, name="x", source=SECOND_URL),
                                        422)["message"]


def test_create_rejects_an_unreachable_layer(client, path, layers, fakes):
    fakes.arcgis_client.fetch_layer_info.side_effect = RuntimeError("Layer lookup failed: 403")
    body = err(post_project(client, name="x", source=SECOND_URL), 422)
    assert "not reachable" in body["message"]
    assert sql(path, "SELECT COUNT(*) FROM projects")[0][0] == 0


def test_create_rejects_a_source_that_is_not_a_url(client, layers, fakes):
    err(post_project(client, name="x", source="not a url"), 422)
    fakes.arcgis_client.fetch_layer_info.assert_not_called()


def test_create_without_org_credentials_is_503(client, layers, monkeypatch):
    monkeypatch.setattr(config, "ARCGIS_CLIENT_ID", None)
    err(post_project(client, name="x", source=SECOND_URL), 503)


def test_eagle_cove_project_from_objectids_takes_their_layer_and_rejects_mixed_layers(
        client, path, layers):
    ec_ids = seed_ec_features(path, [ha_feature(1, "2-1")])
    create_from_layer(client)  # adds the second layer (key 1); its sync is not run
    second_oid = db.layer_objectid(1, 1)
    conn = db.get_connection(path)
    conn.execute("INSERT INTO features (objectid, attributes, synced_at) VALUES (?, '{}', 'x')",
                 (second_oid,))
    conn.commit()
    conn.close()

    body = err(post_project(client, name="mixed", objectids=[ec_ids[0], second_oid]), 422)
    assert body["details"] == {"objectids": [second_oid]}
    resp = post_project(client, name="picked", objectids=[second_oid])
    assert resp.status_code == 201, resp.get_data(as_text=True)
    assert resp.get_json()["source_url"] == SECOND_URL


# --- sync and re-sync -------------------------------------------------------------------------

def test_sync_and_resync_of_a_second_layer_do_not_collide_with_eagle_cove(
        client, path, root, layers, fakes):
    layers[HA_LAYER_URL] = [ha_feature(1, "2-1"), ha_feature(2, "2-2")]
    layers[SECOND_URL] = [ha_feature(1, "9-1"), ha_feature(2, "9-2"), ha_feature(3, "9-3")]
    ec = post_project(client, name="EC", source="eagle_cove_ha").get_json()
    assert run(path, root) == ec["active_job"]["id"]
    second, sync = create_from_layer(client)
    assert run(path, root) == sync

    assert job_row(path, sync)["status"] == "succeeded", job_row(path, sync)["error"]
    assert job_result(path, sync)["created"] == 3 and job_result(path, sync)["conflicts"] == []
    assert fakes.arcgis_client.fetch_all_features.call_args.args == ("tok", SECOND_URL)
    second_ids = [db.layer_objectid(1, n) for n in (1, 2, 3)]
    assert [r["objectid"] for r in project_reports(path, second)] == second_ids
    assert [r["objectid"] for r in project_reports(path, ec["id"])] == [-1, -2]
    attrs = {r["objectid"]: json.loads(r["attributes"])["BuildingID"]
             for r in sql(path, "SELECT * FROM features")}
    assert attrs == {-1: "2-1", -2: "2-2", second_ids[0]: "9-1", second_ids[1]: "9-2",
                     second_ids[2]: "9-3"}

    # re-sync reads the project's layer and only lists that layer's reports as missing
    layers[SECOND_URL] = [ha_feature(1, "9-1", risk_rate="Extreme"), ha_feature(2, "9-2")]
    resp = client.post(f"/api/v1/projects/{second}/sync")
    assert resp.status_code == 202, resp.get_data(as_text=True)
    assert run(path, root) == resp.get_json()["id"]
    result = job_result(path, resp.get_json()["id"])
    assert result["updated"] == 2 and result["created"] == 0
    assert result["missing"] == [second_ids[2]]
    assert fakes.arcgis_client.fetch_all_features.call_args.args == ("tok", SECOND_URL)
    risk = json.loads(sql(path, "SELECT attributes FROM features WHERE objectid = ?",
                          (second_ids[0],))[0][0])["risk_rate"]
    assert risk == "Extreme"
    assert [r["objectid"] for r in project_reports(path, ec["id"])] == [-1, -2]


def test_sync_skips_objectids_outside_the_32_bit_range(client, path, root, layers):
    layers[SECOND_URL] = [ha_feature(1, "9-1"), ha_feature(SPAN, "9-big")]
    second, sync = create_from_layer(client)
    run(path, root)
    result = job_result(path, sync)
    assert result["created"] == 1
    assert result["skipped"] == [{"reason": "objectid out of range", "building_id": "9-big"}]


def test_sync_needs_a_source_layer(path):
    db.init_db(path)
    project_id = db.create_project(path, "ec", profile="eagle_cove")
    conn = db.get_connection(path)
    conn.execute("UPDATE projects SET source_layer_key = NULL WHERE id = ?", (project_id,))
    conn.commit()
    conn.close()
    with pytest.raises(db.ConflictError, match="no source layer"):
        db.enqueue_project_job(path, project_id, "sync_project_source", {"where": "1=1"})


# --- generation and the summary sheet ---------------------------------------------------------

def test_second_layer_reports_generate_and_appear_on_the_summary_sheet(
        client, path, root, layers, fakes, monkeypatch):
    layers[SECOND_URL] = [ha_feature(1, "9-1", parcel_id="P-1"), ha_feature(2, "9-2")]
    second, sync = create_from_layer(client)
    run(path, root)
    reports = project_reports(path, second)

    resp = client.post(f"/api/v1/reports/{reports[0]['id']}/regenerate")
    assert resp.status_code == 202, resp.get_data(as_text=True)
    jid = resp.get_json()["id"]
    assert run(path, root) == jid
    assert job_row(path, jid)["status"] == "succeeded", job_row(path, jid)["error"]
    assert fakes.geometry.find_feature_by_property.call_args.args[1:] == ("PARCEL_ID", "P-1")

    install(monkeypatch, summary_sheet, make_services(layers[SECOND_URL]))
    sid = run_summary(client, path, root, second)
    assert job_row(path, sid)["status"] == "succeeded", job_row(path, sid)["error"]
    html = open(summary_file(root, second, sid), encoding="utf-8").read()
    assert ">9-1<" in html and ">9-2<" in html
    assert job_result(path, sid)["rows"] == 2 and job_result(path, sid)["pending"] == 1
