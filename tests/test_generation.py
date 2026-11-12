"""regenerate_report end to end through worker.run_once, with every external service faked."""
import json
import os
from unittest.mock import MagicMock

import pytest

import app as app_module
import db
import generation
from jobs_support import (
    ACRES, BUFFER, BUILDING, MAP_BYTES, PARCEL, SQFT, SV_BYTES, actions, fake_services, report_status, run, seed_report,
    sql, staging_dirs, status_changes, versions,
)


@pytest.fixture
def api_app(tmp_path):
    root = tmp_path / "storage"
    root.mkdir()
    return app_module.create_app({
        "DATABASE": str(tmp_path / "reports.db"), "STORAGE_DIR": str(root), "TESTING": True})


@pytest.fixture
def client(api_app):
    return api_app.test_client()


@pytest.fixture
def path(api_app):
    return api_app.config["DATABASE"]


@pytest.fixture
def root(api_app):
    return os.path.abspath(api_app.config["STORAGE_DIR"])


@pytest.fixture
def fakes(monkeypatch):
    return fake_services(monkeypatch)


@pytest.fixture
def rid(path, root):
    return seed_report(path, root)


def enqueue(client, rid, **body):
    resp = client.post(f"/api/v1/reports/{rid}/regenerate", json=body)
    assert resp.status_code == 202, resp.get_data(as_text=True)
    return resp.get_json()["id"]


def job(path, job_id):
    return db.get_job(path, job_id)


# --- acceptance ------------------------------------------------------------------------------

def test_regenerate_end_to_end(client, path, root, rid, fakes):
    v1_before = versions(path, rid)[0]
    v1_files = open(os.path.join(root, f"reports/{rid}/v1/images/map.png"), "rb").read()
    assert client.patch(f"/api/v1/reports/{rid}", json={"overrides": {"parcel_acres": 7.5, "risk_rate": "High"}}).status_code == 200
    overrides_before = [dict(o) for o in db.list_overrides(path, rid)]
    assert report_status(path, rid) == "ready"

    job_id = enqueue(client, rid)
    assert report_status(path, rid) == "queued"
    assert run(path, root) == job_id

    j = client.get(f"/api/v1/jobs/{job_id}").get_json()
    assert j["status"] == "succeeded" and j["attempts"] == 1 and j["error"] is None
    assert j["result"]["version"] == 2
    assert j["result"]["storage_path"] == f"reports/{rid}/v2"
    assert j["result"]["overrides"] == ["parcel_acres", "risk_rate"]
    assert j["progress"] == {"stage": "done", "completed": 3, "total": 3}

    assert report_status(path, rid) == "ready"
    vs = versions(path, rid)
    assert [v["version"] for v in vs] == [1, 2]
    v2 = vs[1]
    assert v2["storage_path"] == f"reports/{rid}/v2"
    assert v2["parcel_acres"] == ACRES and v2["building_sqft"] == SQFT
    assert v2["in_wui_zone"] == 1
    assert v2["fire_station_distance_mi"] == pytest.approx(2.0)
    assert v2["fire_station_name"] == "Station Mock"
    assert v2["site_slope_building_deg"] == 5.0 and v2["site_slope_parcel_deg"] == 8.0
    assert v2["map_image_path"] == "images/map.png"
    assert v2["streetview_image_path"] == "images/streetview.jpg" and v2["streetview_status"] == "OK"
    assert v2["historical_fires_json"] is None and v2["locations_of_concern_json"] is None
    assert open(os.path.join(root, f"reports/{rid}/v2/images/map.png"), "rb").read() == MAP_BYTES
    assert open(os.path.join(root, f"reports/{rid}/v2/images/streetview.jpg"), "rb").read() == SV_BYTES

    detail = client.get(f"/api/v1/reports/{rid}").get_json()
    assert detail["current_version"] == 2
    assets = detail["version"]["assets"]
    assert assets["map_image"] == f"/files/reports/{rid}/v2/images/map.png"
    served = client.get(assets["map_image"])
    assert served.status_code == 200 and served.data == MAP_BYTES

    # version 1 untouched, on disk and in the DB
    assert versions(path, rid)[0] == v1_before
    assert open(os.path.join(root, f"reports/{rid}/v1/images/map.png"), "rb").read() == v1_files

    # overrides unchanged; value is the override, source is the new data
    assert [dict(o) for o in db.list_overrides(path, rid)] == overrides_before
    f = detail["fields"]
    assert f["parcel_acres"]["value"] == 7.5 and f["parcel_acres"]["source"] == ACRES
    assert f["risk_rate"]["value"] == "High" and f["risk_rate"]["overridden"] is True

    assert staging_dirs(root) == []
    assert len(actions(path, rid, "job.enqueued")) == 1
    assert json.loads(actions(path, rid, "version.created")[-1]["details_json"]) == {"version": 2, "job_id": job_id}


def test_lifecycle_observable_during_run(path, root, rid, fakes, monkeypatch, client):
    job_id = enqueue(client, rid)
    seen = {}
    real = generation.report_builder.compute_report

    def spy(*a, **k):
        j = db.get_job(path, job_id)
        seen.update(report=report_status(path, rid), job=j["status"], worker=j["worker_id"],
                    hb=j["heartbeat_at"], stage=json.loads(j["progress_json"])["stage"])
        return real(*a, **k)

    monkeypatch.setattr(generation.report_builder, "compute_report", spy)
    run(path, root, worker_id="wx")
    assert seen == {"report": "generating", "job": "running", "worker": "wx",
                    "hb": seen["hb"], "stage": "compute"} and seen["hb"]
    assert status_changes(path, rid)[-3:] == [("ready", "queued"), ("queued", "generating"), ("generating", "ready")]


def _record_progress(monkeypatch):
    stages = []
    real = db.heartbeat_job

    def rec(db_path, job_id, worker_id, progress=None):
        if progress is not None:
            stages.append(progress)
        return real(db_path, job_id, worker_id, progress=progress)

    monkeypatch.setattr(db, "heartbeat_job", rec)
    return stages


def test_progress_stages_without_resync(client, path, root, rid, fakes, monkeypatch):
    stages = _record_progress(monkeypatch)
    jid = enqueue(client, rid)
    run(path, root)
    assert [s["stage"] for s in stages] == ["locate", "compute", "save"]
    assert {s["total"] for s in stages} == {3}
    assert json.loads(job(path, jid)["progress_json"])["stage"] == "done"


def test_progress_stages_with_resync(client, path, root, rid, fakes, monkeypatch):
    fakes.arcgis_client.fetch_all_features.return_value = {
        "objectIdFieldName": "OBJECTID",
        "features": [{"attributes": {"OBJECTID": 1}, "geometry": {"x": -111.5, "y": 40.6}}]}
    stages = _record_progress(monkeypatch)
    jid = enqueue(client, rid, resync=True)
    run(path, root)
    assert [s["stage"] for s in stages] == ["resync", "locate", "compute", "save"]
    assert {s["total"] for s in stages} == {4}
    done = json.loads(job(path, jid)["progress_json"])
    assert done["stage"] == "done" and done["completed"] == done["total"] == 4


def test_resync_without_feature_layer_url_fails_the_job(client, path, root, rid, fakes, monkeypatch):
    monkeypatch.setattr(generation.config, "ARCGIS_FEATURE_LAYER_URL", None)
    jid = enqueue(client, rid, resync=True)
    run(path, root)
    j = job(path, jid)
    assert j["status"] == "failed" and "ARCGIS_FEATURE_LAYER_URL" in j["error"]
    fakes.arcgis_client.fetch_all_features.assert_not_called()


def test_compute_notes_do_not_cause_retry(client, path, root, rid, monkeypatch):
    fake_services(monkeypatch, streetview_fails=True)
    jid = enqueue(client, rid)
    run(path, root)
    j = job(path, jid)
    assert j["status"] == "succeeded" and j["attempts"] == 1
    notes = json.loads(j["progress_json"])["result"]["notes"]
    assert any("street view failed: sv down" in n for n in notes)
    assert versions(path, rid)[-1]["streetview_image_path"] is None
    assert actions(path, rid, "job.retry_scheduled") == []


def test_failed_lookups_are_saved_on_the_version(client, path, root, rid, monkeypatch):
    fake_services(monkeypatch, streetview_fails=True, building=None)
    enqueue(client, rid)
    run(path, root)
    failures = json.loads(versions(path, rid)[-1]["lookup_failures_json"])
    assert failures == ["street view failed: sv down"]
    body = client.get(f"/api/v1/reports/{rid}").get_json()
    assert body["version"]["lookup_failures"] == failures


def test_version_without_failed_lookups_saves_none(client, path, root, rid, fakes):
    enqueue(client, rid)
    run(path, root)
    assert versions(path, rid)[-1]["lookup_failures_json"] is None
    body = client.get(f"/api/v1/reports/{rid}").get_json()
    assert body["version"]["lookup_failures"] == []


def test_lookup_failures_keeps_only_failed_notes():
    notes = ["no parcel found", "locations of concern lookup failed: 403",
             "building footprint from local extract", "street view: ZERO_RESULTS"]
    assert generation.lookup_failures(notes) == ["locations of concern lookup failed: 403"]


def test_building_footprint_fallbacks_become_notes(client, path, root, rid, monkeypatch):
    fakes = fake_services(monkeypatch)
    fakes.arcgis_public.fetch_geojson_features_in_bbox.side_effect = RuntimeError("svc down")
    jid = enqueue(client, rid)
    run(path, root)
    notes = json.loads(job(path, jid)["progress_json"])["result"]["notes"]
    assert "building footprint service lookup failed: svc down" in notes
    assert job(path, jid)["status"] == "succeeded"


def test_no_building_still_succeeds_with_single_note(client, path, root, rid, monkeypatch):
    fake_services(monkeypatch, building=None)
    jid = enqueue(client, rid)
    run(path, root)
    j = job(path, jid)
    notes = json.loads(j["progress_json"])["result"]["notes"]
    assert j["status"] == "succeeded" and notes.count("no building footprint found") == 1
    assert versions(path, rid)[-1]["building_sqft"] is None


def test_run_once_idle_returns_none_and_changes_nothing(path, root, rid, fakes):
    before = sql(path, "SELECT COUNT(*) FROM audit_events")[0][0]
    assert run(path, root) is None
    assert sql(path, "SELECT COUNT(*) FROM audit_events")[0][0] == before
    assert report_status(path, rid) == "ready"


def test_future_run_after_not_claimed(client, path, root, rid, fakes):
    jid = enqueue(client, rid)
    sql(path, "UPDATE jobs SET run_after = '2999-01-01T00:00:00+00:00' WHERE id = ?", (jid,))
    assert run(path, root) is None
    assert job(path, jid)["status"] == "queued" and job(path, jid)["attempts"] == 0


def test_second_regeneration_makes_v3(client, path, root, rid, fakes):
    for expected in (2, 3):
        jid = enqueue(client, rid)
        run(path, root)
        assert json.loads(job(path, jid)["progress_json"])["result"]["version"] == expected
        assert os.path.isfile(os.path.join(root, f"reports/{rid}/v{expected}/images/map.png"))


def test_each_version_has_its_own_files(client, path, root, rid, fakes):
    enqueue(client, rid)
    run(path, root)
    fakes.mapping.fetch_static_map_image.return_value = b"SECOND"
    enqueue(client, rid)
    run(path, root)
    read = lambda v: open(os.path.join(root, f"reports/{rid}/v{v}/images/map.png"), "rb").read()
    assert (read(1), read(2), read(3)) == (b"V1-MAP", MAP_BYTES, b"SECOND")


def test_historical_fires_and_concerns_serialised_as_json(client, path, root, rid, fakes):
    fakes.geometry.polygons_sorted_by_distance_m.return_value = [
        (1609.344, {"attributes": {"INCIDENT": "Big", "FIRE_YEAR_INT": 2012, "GIS_ACRES": 100.0}})]
    fakes.arcgis_public.fetch_polygon_features_near.return_value = [{}]
    generation.locations_of_concern.fetch_locations_of_concern.return_value = (
        [{"title": "Tank", "photos": ["p.jpg"], "geometry": {"x": 1}}], [])
    enqueue(client, rid)
    run(path, root)
    v2 = versions(path, rid)[-1]
    assert json.loads(v2["historical_fires_json"]) == [
        {"distance_mi": 1.0, "name": "Big", "year": 2012, "acres": 100.0}]
    assert json.loads(v2["locations_of_concern_json"]) == [{"title": "Tank", "photos": ["p.jpg"]}]


# --- resync ----------------------------------------------------------------------------------

def test_resync_upserts_and_snapshots_new_attributes(client, path, root, rid, fakes):
    new_attrs = {"OBJECTID": 1, "UTAddPtID": "NEW ADDR", "risk_rate": "High"}
    fakes.arcgis_client.get_access_token.return_value = "tok"
    fakes.arcgis_client.fetch_all_features.return_value = {
        "objectIdFieldName": "OBJECTID",
        "features": [{"attributes": new_attrs, "geometry": {"x": -111.5, "y": 40.6}}]}
    client.patch(f"/api/v1/reports/{rid}", json={"overrides": {"risk_rate": "Low"}})
    jid = enqueue(client, rid, resync=True)
    run(path, root)
    assert job(path, jid)["status"] == "succeeded"
    fakes.arcgis_client.get_access_token.assert_called_once()
    fakes.arcgis_client.fetch_all_features.assert_called_once()
    args, kwargs = fakes.arcgis_client.fetch_all_features.call_args
    assert args[0] == "tok" and kwargs == {"max_records": 1, "where": "OBJECTID=1"}
    assert json.loads(versions(path, rid)[-1]["source_attributes_json"]) == new_attrs
    assert json.loads(db.list_features(path, objectid=1)[0]["attributes"]) == new_attrs
    f = client.get(f"/api/v1/reports/{rid}").get_json()["fields"]["risk_rate"]
    assert f["source"] == "High" and f["value"] == "Low" and f["overridden"]


def test_no_resync_never_touches_arcgis_client(client, path, root, rid, fakes):
    enqueue(client, rid, resync=False)
    run(path, root)
    assert fakes.arcgis_client.mock_calls == []


def test_resync_zero_features_fails_after_one_attempt(client, path, root, rid, fakes):
    fakes.arcgis_client.fetch_all_features.return_value = {"objectIdFieldName": "OBJECTID", "features": []}
    jid = enqueue(client, rid, resync=True)
    run(path, root)
    j = job(path, jid)
    assert j["status"] == "failed" and j["attempts"] == 1
    assert j["error"] == (
        "resync: ArcGIS did not return exactly one feature with OBJECTID=1 "
        "(got 0 feature(s), 0 matching).")
    assert report_status(path, rid) == "failed"
    assert len(versions(path, rid)) == 1
    assert staging_dirs(root) == []


def test_resync_runtime_error_is_permanent(client, path, root, rid, fakes):
    fakes.arcgis_client.get_access_token.side_effect = RuntimeError("token request failed")
    jid = enqueue(client, rid, resync=True)
    run(path, root)
    j = job(path, jid)
    assert j["status"] == "failed" and j["attempts"] == 1
    assert j["error"].startswith("resync: ") and "token request failed" in j["error"]
    body = client.get(f"/api/v1/jobs/{jid}").get_json()
    assert "Traceback" not in json.dumps(body)



def test_resync_rejects_feature_that_is_not_the_requested_property(client, path, root, rid, fakes):
    # Layer keyed on FID: the OBJECTID where-clause can return some other property.
    fakes.arcgis_client.fetch_all_features.return_value = {
        "objectIdFieldName": "FID",
        "features": [{"attributes": {"FID": 999, "OBJECTID": 1, "risk_rate": "Extreme"},
                      "geometry": {"x": -111.5, "y": 40.6}}]}
    jid = enqueue(client, rid, resync=True)
    run(path, root)
    j = job(path, jid)
    assert j["status"] == "failed" and j["attempts"] == 1
    assert "exactly one feature with FID=1" in j["error"]
    assert len(versions(path, rid)) == 1
    assert db.list_features(path, objectid=999) == []

# --- permanent errors ------------------------------------------------------------------------

def test_no_feature_row_fails_with_clear_message(client, path, root, fakes):
    r = db.create_report(path, 55)
    jid = enqueue(client, r)
    run(path, root)
    j = job(path, jid)
    assert j["status"] == "failed" and j["attempts"] == 1
    assert j["error"] == "locate: No synced ArcGIS feature for objectid 55; regenerate with resync=true."
    assert report_status(path, r) == "failed"


def test_no_parcel_still_succeeds_with_parcel_values_empty(client, path, root, rid, monkeypatch):
    fakes = fake_services(monkeypatch, parcel=None)
    jid = enqueue(client, rid)
    run(path, root)
    j = job(path, jid)
    assert j["status"] == "succeeded", j["error"]
    notes = json.loads(j["progress_json"])["result"]["notes"]
    assert "no parcel found" in notes and "no building footprint found" not in notes

    v2 = versions(path, rid)[-1]
    assert v2["version"] == 2
    assert v2["parcel_acres"] is None and v2["site_slope_parcel_deg"] is None
    assert v2["building_sqft"] == SQFT and v2["site_slope_building_deg"] == 5.0
    assert v2["map_image_path"] == "images/map.png"

    # the footprint is the one nearest the point within a buffer around it, not the largest
    fakes.geometry.point_buffer.assert_any_call(40.6, -111.5, 30)
    fakes.arcgis_public.fetch_geojson_features_in_bbox.assert_called_once()
    fakes.geometry.find_largest_feature_within.assert_not_called()
    assert fakes.geometry.find_nearest_feature_within.call_args.args == (BUFFER, 40.6, -111.5)
    # slope and map use the building footprint; the map is centered without a parcel outline
    assert fakes.elevation.compute_site_slope_degrees.call_args.args[:2] == (BUILDING, BUILDING)
    args, kwargs = fakes.mapping.fetch_static_map_image.call_args
    assert args[:2] == (None, BUILDING) and kwargs["point"] == (-111.5, 40.6)


def test_no_parcel_and_no_building_skips_slope(client, path, root, rid, monkeypatch):
    fakes = fake_services(monkeypatch, parcel=None, building=None)
    jid = enqueue(client, rid)
    run(path, root)
    j = job(path, jid)
    assert j["status"] == "succeeded", j["error"]
    notes = json.loads(j["progress_json"])["result"]["notes"]
    assert "no parcel found" in notes and notes.count("no building footprint found") == 1
    fakes.elevation.compute_site_slope_degrees.assert_not_called()
    args, kwargs = fakes.mapping.fetch_static_map_image.call_args
    assert args[:2] == (None, None) and kwargs["point"] == (-111.5, 40.6)
    v2 = versions(path, rid)[-1]
    assert v2["parcel_acres"] is None and v2["building_sqft"] is None
    assert v2["site_slope_building_deg"] is None and v2["site_slope_parcel_deg"] is None


def test_locate_uses_nearest_parcel_when_none_contains_point(client, path, root, rid, fakes):
    fakes.geometry.find_containing_feature.return_value = None
    fakes.geometry.find_nearest_feature.return_value = {"geometry": {"type": "Polygon", "coordinates": []}}
    jid = enqueue(client, rid)
    run(path, root)
    assert job(path, jid)["status"] == "succeeded"
    fakes.geometry.find_nearest_feature.assert_called_once()
    lat, lon = fakes.geometry.find_containing_feature.call_args[0][:2]
    assert (lat, lon) == (40.6, -111.5)


def test_unexpected_exception_in_compute_is_permanent_and_traceback_free(client, path, root, rid, fakes, monkeypatch):
    monkeypatch.setattr(generation.report_builder, "compute_report",
                        lambda *a, **k: (_ for _ in ()).throw(ValueError("bad geometry")))
    jid = enqueue(client, rid)
    run(path, root)
    j = job(path, jid)
    assert j["status"] == "failed" and j["attempts"] == 1
    assert j["error"] == "compute: ValueError: bad geometry"
    assert "Traceback" not in client.get(f"/api/v1/jobs/{jid}").get_data(as_text=True)
    assert staging_dirs(root) == []



# --- property owner (vacant land) ------------------------------------------------------------

def _vacant_land(path, rid):
    db.create_project_with_reports(path, "Lots", report_ids=[rid], template="vacant_land")


def test_vacant_land_version_saves_the_county_owner(client, path, root, rid, fakes, monkeypatch):
    _vacant_land(path, rid)
    lookup = MagicMock(return_value="STOUT PAUL DOUGLAS")
    monkeypatch.setattr(generation.parcel_owner, "lookup_owner", lookup)
    enqueue(client, rid)
    run(path, root)
    assert lookup.call_args.args[0]["geometry"] == PARCEL
    assert versions(path, rid)[-1]["property_owner"] == "STOUT PAUL DOUGLAS"
    field = client.get(f"/api/v1/reports/{rid}").get_json()["fields"]["property_owner"]
    assert field["source"] == "STOUT PAUL DOUGLAS" and field["value"] == "STOUT PAUL DOUGLAS"


def test_home_report_skips_the_owner_lookup(client, path, root, rid, fakes, monkeypatch):
    lookup = MagicMock(return_value="X")
    monkeypatch.setattr(generation.parcel_owner, "lookup_owner", lookup)
    enqueue(client, rid)
    run(path, root)
    lookup.assert_not_called()
    assert versions(path, rid)[-1]["property_owner"] is None


def test_failed_owner_lookup_is_a_lookup_failure(client, path, root, rid, fakes, monkeypatch):
    _vacant_land(path, rid)
    monkeypatch.setattr(generation.parcel_owner, "lookup_owner",
                        MagicMock(side_effect=RuntimeError("down")))
    job_id = enqueue(client, rid)
    run(path, root)
    assert job(path, job_id)["status"] == "succeeded"
    assert versions(path, rid)[-1]["property_owner"] is None
    assert json.loads(versions(path, rid)[-1]["lookup_failures_json"]) == [
        "parcel owner lookup failed: down"]


def test_owner_not_found_is_a_note_not_a_failure(client, path, root, rid, fakes, monkeypatch):
    _vacant_land(path, rid)
    monkeypatch.setattr(generation.parcel_owner, "lookup_owner", MagicMock(return_value=None))
    enqueue(client, rid)
    run(path, root)
    assert versions(path, rid)[-1]["property_owner"] is None
    assert versions(path, rid)[-1]["lookup_failures_json"] is None
