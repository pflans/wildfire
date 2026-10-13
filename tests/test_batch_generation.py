"""Eagle Cove import (sync_batch_source) and Eagle Cove report generation (#10), driven through
worker.run_once with every external service faked."""
import ast
import json
import shutil
import subprocess
import os

import pytest
import requests

import config
import db
import generation
import report_builder
from batches_support import (  # noqa: F401  (fixtures)
    FOOTPRINT_GEOM, HA_LAYER_URL, PARCEL_GEOM, api_app, client, fakes, ha_feature, ha_response,
    job_result, job_row, new_ec_batch, path, post_batch, root, seed_default_feature,
    seed_ec_features, storage_dir, wildwood,
)
from jobs_support import actions, run, seed_report, sql, staging_dirs, versions

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def three_features():
    return [
        ha_feature(1, "2-1"),
        ha_feature(2, "2-2", risk_rate="High"),
        ha_feature(3, "2-3", geometry=None),
    ]


def start_sync(client):
    resp = post_batch(client, name="Eagle Cove", source="eagle_cove_ha")
    assert resp.status_code == 201, resp.get_data(as_text=True)
    return resp.get_json()["id"], resp.get_json()["active_job"]["id"]


def resync(client, batch_id):
    resp = client.post(f"/api/v1/batches/{batch_id}/sync")
    assert resp.status_code == 202, resp.get_data(as_text=True)
    return resp.get_json()["id"]


# --- sync_batch_source -------------------------------------------------------------------------

def test_sync_imports_negated_features_without_touching_colliding_default(
        client, path, root, fakes):
    seed_default_feature(path, 2, risk_rate="DEFAULT-LAYER")
    default_rid = db.create_report(path, 2)
    feat_before = [tuple(r) for r in sql(path, "SELECT * FROM features WHERE objectid=2")]
    rep_before = [tuple(r) for r in sql(path, "SELECT * FROM reports WHERE objectid=2")]
    fakes.arcgis_client.fetch_all_features.return_value = ha_response(three_features())

    batch_id, sync_id = start_sync(client)
    assert run(path, root) == sync_id

    job = job_row(path, sync_id)
    assert job["status"] == "succeeded", job["error"]
    result = job_result(path, sync_id)
    assert result["created"] == 3 and result["updated"] == 0
    fakes.arcgis_client.get_access_token.assert_called_once_with("ww-id", "ww-secret")
    args, kwargs = fakes.arcgis_client.fetch_all_features.call_args
    assert args == ("tok", HA_LAYER_URL) and kwargs == {"where": "1=1"}

    feats = {r["objectid"]: r for r in sql(path, "SELECT * FROM features WHERE objectid < 0")}
    assert sorted(feats) == [-3, -2, -1]
    for n, source in zip((1, 2, 3), three_features()):
        row = feats[-n]
        assert json.loads(row["attributes"]) == source["attributes"]
        geom = source["geometry"]
        assert (row["lat"], row["lon"]) == ((geom["y"], geom["x"]) if geom else (None, None))
    reports = sql(path, "SELECT objectid, status, batch_id FROM reports WHERE objectid < 0 "
                        "ORDER BY objectid DESC")
    assert [tuple(r) for r in reports] == [(-1, "draft", batch_id), (-2, "draft", batch_id),
                                            (-3, "draft", batch_id)]
    # the default-layer feature and report at objectid 2 are byte-for-byte unchanged
    assert [tuple(r) for r in sql(path, "SELECT * FROM features WHERE objectid=2")] == feat_before
    assert [tuple(r) for r in sql(path, "SELECT * FROM reports WHERE objectid=2")] == rep_before
    assert sql(path, "SELECT batch_id FROM reports WHERE id=?", (default_rid,))[0][0] is None
    assert [e["action"] for e in db.list_audit_events(path, batch_id=batch_id)
            if e["action"] == "batch.synced"] == ["batch.synced"]


def test_resync_updates_attributes_without_new_reports_and_lists_missing(client, path, root, fakes):
    fakes.arcgis_client.fetch_all_features.return_value = ha_response(three_features())
    batch_id, first = start_sync(client)
    run(path, root)
    reports_before = [tuple(r) for r in sql(path, "SELECT * FROM reports ORDER BY id")]

    changed = three_features()
    changed[0]["attributes"]["risk_rate"] = "Extreme"
    fakes.arcgis_client.fetch_all_features.return_value = ha_response(changed)
    second = resync(client, batch_id)
    run(path, root)
    result = job_result(path, second)
    assert result["created"] == 0 and result["updated"] == 3 and result["missing"] == []
    attrs = json.loads(sql(path, "SELECT attributes FROM features WHERE objectid=-1")[0][0])
    assert attrs["risk_rate"] == "Extreme"
    assert sql(path, "SELECT COUNT(*) FROM reports")[0][0] == 3
    assert [tuple(r) for r in sql(path, "SELECT * FROM reports ORDER BY id")] == reports_before

    # feature 3 disappears from the layer: listed as missing, report untouched
    fakes.arcgis_client.fetch_all_features.return_value = ha_response(changed[:2])
    third = resync(client, batch_id)
    run(path, root)
    result = job_result(path, third)
    assert result["missing"] == [-3] and result["updated"] == 2 and result["created"] == 0
    assert [tuple(r) for r in sql(path, "SELECT * FROM reports ORDER BY id")] == reports_before


def test_sync_skips_features_without_positive_integer_id_and_flags_duplicates(
        client, path, root, fakes):
    feats = [ha_feature(1, "2-1"), ha_feature(2, "2-1")]
    bad = ha_feature(3, "9-9")
    bad["attributes"]["OBJECTID"] = None
    feats.append(bad)
    fakes.arcgis_client.fetch_all_features.return_value = ha_response(feats)
    _, jid = start_sync(client)
    run(path, root)
    result = job_result(path, jid)
    assert result["created"] == 2
    assert result["skipped"] == [{"reason": "no objectid", "building_id": "9-9"}]
    assert result["duplicate_building_ids"] == ["2-1"]


def test_sync_leaves_reports_of_other_batches_alone_and_lists_conflicts(client, path, root, fakes):
    other = db.create_batch(path, "other", profile="eagle_cove")
    seed_ec_features(path, [ha_feature(1, "2-1", risk_rate="OTHER")])
    rid = db.create_report(path, -1, batch_id=other)
    before = [tuple(r) for r in sql(path, "SELECT * FROM features WHERE objectid=-1")]
    fakes.arcgis_client.fetch_all_features.return_value = ha_response(three_features())
    batch_id, jid = start_sync(client)
    run(path, root)
    result = job_result(path, jid)
    assert result["conflicts"] == [rid] and result["created"] == 2
    assert sql(path, "SELECT batch_id FROM reports WHERE id=?", (rid,))[0][0] == other
    assert [tuple(r) for r in sql(path, "SELECT * FROM features WHERE objectid=-1")] == before


def test_sync_without_wildwood_credentials_fails_once_with_fetch_error(
        client, path, root, fakes, monkeypatch):
    monkeypatch.setattr(config, "WILDWOODRISK_CLIENT_ID", None)
    monkeypatch.setattr(config, "WILDWOODRISK_CLIENT_SECRET", None)
    _, jid = start_sync(client)
    run(path, root)
    job = job_row(path, jid)
    assert job["status"] == "failed" and job["attempts"] == 1
    assert job["error"].startswith("fetch: ")
    assert "WILDWOODRISK_CLIENT_ID/SECRET are not configured" in job["error"]
    fakes.arcgis_client.get_access_token.assert_not_called()
    assert sql(path, "SELECT COUNT(*) FROM features WHERE objectid < 0")[0][0] == 0


@pytest.mark.parametrize("where", ["token", "fetch"])
def test_runtime_error_from_arcgis_client_is_permanent(client, path, root, fakes, where):
    target = (fakes.arcgis_client.get_access_token if where == "token"
              else fakes.arcgis_client.fetch_all_features)
    target.side_effect = RuntimeError("ArcGIS said no")
    _, jid = start_sync(client)
    run(path, root)
    job = job_row(path, jid)
    assert job["status"] == "failed" and job["attempts"] == 1
    assert job["error"].startswith("fetch: ") and "ArcGIS said no" in job["error"]
    assert run(path, root) is None


def test_connection_error_is_retried_then_succeeds(client, path, root, fakes):
    fakes.arcgis_client.fetch_all_features.side_effect = [
        requests.ConnectionError("down"), ha_response(three_features())]
    batch_id, jid = start_sync(client)
    assert run(path, root) == jid
    assert job_row(path, jid)["status"] == "queued"
    assert run(path, root) == jid
    job = job_row(path, jid)
    assert job["status"] == "succeeded" and job["attempts"] == 2
    assert fakes.arcgis_client.fetch_all_features.call_count == 2
    assert sql(path, "SELECT COUNT(*) FROM reports WHERE batch_id=?", (batch_id,))[0][0] == 3


def test_sync_leaves_no_staging_directory(client, path, root, fakes):
    fakes.arcgis_client.fetch_all_features.return_value = ha_response(three_features())
    start_sync(client)
    run(path, root)
    assert staging_dirs(root) == []


# --- Eagle Cove generation -----------------------------------------------------------------------

@pytest.fixture
def ec(client, path, root, fakes):
    """A synced Eagle Cove batch with draft reports -1, -2, -3 (-3 has no point)."""
    fakes.arcgis_client.fetch_all_features.return_value = ha_response(three_features())
    batch_id, _ = start_sync(client)
    run(path, root)
    rid = {r[0]: r[1] for r in sql(path, "SELECT objectid, id FROM reports")}
    fakes.arcgis_client.reset_mock()
    return batch_id, rid


def regenerate(client, path, root, report_id):
    resp = client.post(f"/api/v1/reports/{report_id}/regenerate")
    assert resp.status_code == 202, resp.get_data(as_text=True)
    jid = resp.get_json()["id"]
    assert run(path, root) == jid
    return jid


def test_eagle_cove_report_uses_parcel_id_and_nearest_footprint_lookup(
        client, path, root, ec, fakes, monkeypatch):
    _, rid = ec
    seen = {}
    real = report_builder.compute_report

    def spy(*a, **kw):
        seen["args"] = a
        return real(*a, **kw)

    monkeypatch.setattr(report_builder, "compute_report", spy)
    jid = regenerate(client, path, root, rid[-2])
    assert job_row(path, jid)["status"] == "succeeded", job_row(path, jid)["error"]

    fakes.geometry.find_feature_by_property.assert_called_once_with(
        config.PARCELS_GEOJSON_PATH, "PARCEL_ID", "PARCEL-2")
    fakes.geometry.find_nearest_feature_within.assert_called_once_with(
        PARCEL_GEOM, 40.68, -111.50, config.EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH)
    fakes.arcgis_public.fetch_geojson_features_in_bbox.assert_not_called()
    fakes.geometry.find_largest_feature_within.assert_not_called()
    fakes.geometry.find_containing_feature.assert_not_called()
    assert seen["args"][3] == FOOTPRINT_GEOM

    (v1,) = versions(path, rid[-2])
    assert v1["version"] == 1 and v1["storage_path"] == f"reports/{rid[-2]}/v1"
    assert json.loads(v1["source_attributes_json"]) == three_features()[1]["attributes"]
    assert os.path.exists(os.path.join(root, v1["storage_path"], "images", "map.png"))


def test_parcel_id_miss_falls_back_to_point_in_polygon_with_note(client, path, root, ec, fakes):
    _, rid = ec
    fakes.geometry.find_feature_by_property.return_value = None
    jid = regenerate(client, path, root, rid[-1])
    assert job_row(path, jid)["status"] == "succeeded", job_row(path, jid)["error"]
    fakes.geometry.find_containing_feature.assert_called_once_with(
        40.68, -111.50, config.PARCELS_GEOJSON_PATH)
    assert "parcel: point-in-polygon fallback" in job_result(path, jid)["notes"]


def test_no_parcel_fails_with_locate_error(client, path, root, ec, fakes):
    _, rid = ec
    fakes.geometry.find_feature_by_property.return_value = None
    fakes.geometry.find_containing_feature.return_value = None
    fakes.geometry.find_nearest_feature.return_value = None
    jid = regenerate(client, path, root, rid[-1])
    job = job_row(path, jid)
    assert job["status"] == "failed" and job["attempts"] == 1
    assert job["error"] == "locate: Could not find a parcel for ParcelID='PARCEL-1'."
    assert sql(path, "SELECT status FROM reports WHERE id=?", (rid[-1],))[0][0] == "failed"
    assert versions(path, rid[-1]) == []


def test_null_point_fails_with_locate_error(client, path, root, ec, fakes):
    _, rid = ec
    jid = regenerate(client, path, root, rid[-3])
    job = job_row(path, jid)
    assert job["status"] == "failed" and job["attempts"] == 1
    assert job["error"] == "locate: Eagle Cove feature -3 has no point geometry."
    fakes.geometry.find_feature_by_property.assert_not_called()


def test_missing_ha_feature_row_fails_pointing_at_sync(client, path, root, ec):
    batch_id, rid = ec
    sql(path, "DELETE FROM features WHERE objectid=-1")
    jid = regenerate(client, path, root, rid[-1])
    job = job_row(path, jid)
    assert job["status"] == "failed"
    assert job["error"].startswith("locate: No synced Eagle Cove feature for objectid -1")


def test_no_footprint_still_succeeds_with_building_none_and_note(
        client, path, root, ec, fakes, monkeypatch):
    _, rid = ec
    fakes.geometry.find_nearest_feature_within.return_value = None
    seen = {}
    real = report_builder.compute_report
    monkeypatch.setattr(report_builder, "compute_report",
                        lambda *a, **kw: (seen.setdefault("args", a), real(*a, **kw))[1])
    jid = regenerate(client, path, root, rid[-1])
    assert job_row(path, jid)["status"] == "succeeded", job_row(path, jid)["error"]
    assert seen["args"][3] is None
    assert job_result(path, jid)["notes"].count("no building footprint found") == 1


def test_missing_parcel_id_attribute_goes_straight_to_point_in_polygon(
        client, path, root, fakes, wildwood):
    feat = ha_feature(9, "3-1")
    feat["attributes"]["ParcelID"] = None
    batch_id = new_ec_batch(client, path, features=[feat])
    (rid,) = [r[0] for r in sql(path, "SELECT id FROM reports WHERE batch_id=?", (batch_id,))]
    resp = client.post(f"/api/v1/reports/{rid}/regenerate")
    run(path, root)
    fakes.geometry.find_feature_by_property.assert_not_called()
    fakes.geometry.find_containing_feature.assert_called_once()
    assert job_row(path, resp.get_json()["id"])["status"] == "succeeded"


def test_blank_parcel_id_falls_back_to_the_nearest_parcel(client, path, root, fakes, wildwood):
    # BuildingID 1-1 has ParcelID " " and its point lies outside every parcel.
    feat = ha_feature(9, "1-1")
    feat["attributes"]["ParcelID"] = " "
    batch_id = new_ec_batch(client, path, features=[feat])
    (rid,) = [r[0] for r in sql(path, "SELECT id FROM reports WHERE batch_id=?", (batch_id,))]
    fakes.geometry.find_containing_feature.return_value = None
    fakes.geometry.find_nearest_feature.return_value = {"geometry": PARCEL_GEOM}
    jid = regenerate(client, path, root, rid)
    assert job_row(path, jid)["status"] == "succeeded", job_row(path, jid)["error"]
    fakes.geometry.find_feature_by_property.assert_not_called()
    fakes.geometry.find_nearest_feature.assert_called_once_with(
        40.68, -111.50, config.PARCELS_GEOJSON_PATH)
    assert "parcel: nearest parcel fallback" in job_result(path, jid)["notes"]


def test_blank_parcel_id_without_any_parcel_says_so(client, path, root, fakes, wildwood):
    feat = ha_feature(9, "1-1")
    feat["attributes"]["ParcelID"] = " "
    batch_id = new_ec_batch(client, path, features=[feat])
    (rid,) = [r[0] for r in sql(path, "SELECT id FROM reports WHERE batch_id=?", (batch_id,))]
    fakes.geometry.find_containing_feature.return_value = None
    fakes.geometry.find_nearest_feature.return_value = None
    jid = regenerate(client, path, root, rid)
    assert job_row(path, jid)["error"] == (
        "locate: Could not find a parcel: the property has no ParcelID and no parcel contains "
        "or is near its point.")


def test_default_source_regeneration_still_uses_default_lookup(client, path, root, fakes):
    rid = seed_report(path, root, objectid=5)
    resp = client.post(f"/api/v1/reports/{rid}/regenerate")
    run(path, root)
    assert job_row(path, resp.get_json()["id"])["status"] == "succeeded"
    fakes.geometry.find_feature_by_property.assert_not_called()
    fakes.geometry.find_nearest_feature_within.assert_not_called()
    fakes.arcgis_public.fetch_geojson_features_in_bbox.assert_called_once()
    fakes.geometry.find_largest_feature_within.assert_called()


# The #9 merge commit; pinned so the check keeps meaning the same after this branch merges.
ISSUE_9_COMMIT = "e59db3c"


def test_locate_default_body_matches_issue_9_locate():
    if shutil.which("git") is None:
        pytest.skip("git not available")
    proc = subprocess.run(["git", "show", f"{ISSUE_9_COMMIT}:generation.py"], capture_output=True,
                          text=True, cwd=REPO)
    if proc.returncode != 0:
        pytest.skip(f"commit {ISSUE_9_COMMIT} is not available")

    def body(source, name):
        for node in ast.parse(source).body:
            if isinstance(node, ast.FunctionDef) and node.name == name:
                stmts = node.body
                if isinstance(stmts[0], ast.Expr) and isinstance(stmts[0].value, ast.Constant):
                    stmts = stmts[1:]  # docstring wording may differ
                return [ast.dump(s) for s in stmts], ast.dump(node.args)
        raise AssertionError(f"{name} not found")

    current = open(os.path.join(REPO, "generation.py")).read()
    assert body(current, "_locate_default") == body(proc.stdout, "_locate")
