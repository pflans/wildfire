"""Source layers without BuildingID, like Deer Crest (#128): import, the summary sheet, export
folder names, the Assessment_Date fallback and footprints from the footprint service. Every
external service is faked."""
import json

import pytest

import config
import db
import generation
import report_builder
import summary_sheet
from projects_support import (  # noqa: F401  (fixtures)
    HA_LAYER_URL, api_app, project_reports, client, err, fakes, ha_feature, job_result, job_row,
    new_ec_project, path, root, storage_dir, wildwood,
)
from jobs_support import run, sql
from test_export_api import add_version, unzip
from test_report_render import _data, _version_html
from test_source_layers import SECOND_URL, create_from_layer, layer_info, layers  # noqa: F401
from test_summary_sheet import install, make_services, run_summary, summary_file

DC_FIELDS = ("OBJECTID", "ParcelID", "UTAddPtID", "risk_rate", "assess_date", "Assessment_Date")


def dc_feature(oid, address, **extra):
    """A Deer Crest layer feature: the Eagle Cove HA schema without BuildingID."""
    feature = ha_feature(oid, None, UTAddPtID=address, **extra)
    del feature["attributes"]["BuildingID"]
    return feature


@pytest.fixture
def dc_layer(layers, fakes):
    fakes.arcgis_client.fetch_layer_info.return_value = layer_info(fields=DC_FIELDS)
    return layers


def test_building_key_falls_back_to_the_address_then_the_objectid():
    assert db.building_key({"BuildingID": "2-1", "UTAddPtID": "A", "OBJECTID": 1}) == "2-1"
    assert db.building_key({"BuildingID": " ", "UTAddPtID": "HEBER | 1 X", "OBJECTID": 1}) \
        == "HEBER | 1 X"
    assert db.building_key({"UTAddPtID": None, "OBJECTID": 7}) == "7"
    assert db.building_key({}) is None and db.building_key(None) is None


def test_create_accepts_a_layer_without_building_id(client, dc_layer, fakes):
    project_id, _ = create_from_layer(client)
    assert project_id
    fakes.arcgis_client.fetch_layer_info.return_value = layer_info(fields=("OBJECTID", "ParcelID"))
    assert err(client.post("/api/v1/projects", json={"name": "x", "source": SECOND_URL + "/x"}),
               422)["details"] == {"fields": ["UTAddPtID"]}


def test_sync_of_a_layer_without_building_id(client, path, root, dc_layer):
    no_oid = dc_feature(None, "HEBER CITY | 3 DEER CREST")
    no_oid["attributes"].pop("OBJECTID")
    dc_layer[SECOND_URL] = [dc_feature(1, "HEBER CITY | 1 DEER CREST"),
                            dc_feature(2, "HEBER CITY | 1 DEER CREST"), no_oid]
    project_id, sync = create_from_layer(client, name="Deer Crest")
    assert run(path, root) == sync
    assert job_row(path, sync)["status"] == "succeeded", job_row(path, sync)["error"]
    result = job_result(path, sync)
    assert result["created"] == 2
    assert result["skipped"] == [{"reason": "no objectid",
                                  "building_id": "HEBER CITY | 3 DEER CREST"}]
    # Shared addresses are not duplicate buildings.
    assert result["duplicate_building_ids"] == []
    assert [r["objectid"] for r in project_reports(path, project_id)] == [
        db.layer_objectid(1, 1), db.layer_objectid(1, 2)]


def test_summary_sheet_of_a_layer_without_building_id(
        client, path, root, dc_layer, monkeypatch):
    dc_layer[SECOND_URL] = [
        dc_feature(1, "HEBER CITY | 20 B ST", assess_date=None, Assessment_Date=1727654400000),
        dc_feature(2, "HEBER CITY | 10 A ST"),
        dc_feature(3, None, parcel_id=" "),
    ]
    project_id, _ = create_from_layer(client, name="Deer Crest")
    run(path, root)
    svc = make_services(dc_layer[SECOND_URL])
    fetched = []
    fetch = svc.arcgis_client.fetch_all_features
    svc.arcgis_client.fetch_all_features = lambda token, url, **kw: fetched.append(url) or fetch(
        token, url, **kw)
    install(monkeypatch, summary_sheet, svc)

    sid = run_summary(client, path, root, project_id)

    assert job_row(path, sid)["status"] == "succeeded", job_row(path, sid)["error"]
    html = open(summary_file(root, project_id, sid), encoding="utf-8").read()
    assert "<h1>Deer Crest Property Summary" in html
    assert "Building ID" not in html and "None" not in html
    assert fetched == []  # the Eagle Mountain related layers are not queried
    for label, _ in config.EAGLE_COVE_RELATED_LAYERS:
        assert label not in html
    # By address; a row with neither BuildingID nor address goes last. A blank ParcelID is a dash.
    rows = html.split("<tbody>")[1].split("<tr>")[1:]
    assert ["10 A ST" in rows[0], "20 B ST" in rows[1], "<td>—</td>" in rows[2]] == [True] * 3
    assert "Sep 30, 2024" in html  # Assessment_Date when assess_date is empty


def test_summary_sheet_keeps_building_id_and_related_columns_for_eagle_cove(
        client, path, root, monkeypatch, wildwood):
    project_id = new_ec_project(client, path, features=[ha_feature(1, "2-1")])
    install(monkeypatch, summary_sheet, make_services([]))
    sid = run_summary(client, path, root, project_id)
    html = open(summary_file(root, project_id, sid), encoding="utf-8").read()
    assert "<h1>Eagle Cove Property Summary" in html and "<th>Building ID</th>" in html
    assert all(label in html for label, _ in config.EAGLE_COVE_RELATED_LAYERS)


def test_export_folders_fall_back_to_the_address_then_the_objectid(client, path, root):
    feats = [dc_feature(1, "HEBER CITY | 10 N SUMMIT VIEW DR"), dc_feature(2, None),
             ha_feature(3, "2-3")]
    project_id = new_ec_project(client, path, features=feats)
    for oid in (1, 2, 3):
        add_version(path, root, -oid)

    manifest = json.loads(unzip(client.get(f"/api/v1/projects/{project_id}/export")).read(
        f"project-{project_id}/manifest.json"))

    assert [(r["folder"], r["building_id"]) for r in manifest["reports"]] == [
        ("HEBER_CITY_10_N_SUMMIT_VIEW_DR", None), ("2", None), ("2-3", "2-3")]


def test_assessment_date_falls_back_to_assessment_date_field(client, path):
    db.init_db(path)
    attrs = {"UTAddPtID": "HEBER CITY | 1 X", "assess_date": None,
             "Assessment_Date": 1727654400000, "z1_eaves_shrubs": 1}
    assert report_builder.assessment_date(attrs) == 1727654400000
    assert report_builder.assessment_date({"assess_date": 5, "Assessment_Date": 6}) == 5
    # No z2_eaves_shrubs on the layer: the report still renders, with the date.
    html = _version_html(attrs, _data("images/"), "eagle_cove")
    assert "Assessment Date : Sep 30, 2024" in html

    db.upsert_features(path, "OBJECTID", [{"attributes": {**attrs, "OBJECTID": 1},
                                           "geometry": {"x": -111.4, "y": 40.6}}], "x")
    db.save_report(path, 1, **_data("images/"))
    item = client.get("/api/v1/reports").get_json()["data"][0]
    assert item["assess_date"] == 1727654400000


def test_locate_uses_the_footprint_service_when_the_local_file_has_none(monkeypatch):
    parcel = {"geometry": {"parcel": 1}}
    service = [{"geometry": {"building": "svc"}}]
    monkeypatch.setattr(report_builder, "find_eagle_cove_parcel", lambda *a, **kw: (parcel, None))
    monkeypatch.setattr(generation.geometry, "bbox_with_padding", lambda geom, pad_m: "bbox")
    monkeypatch.setattr(generation.arcgis_public, "fetch_geojson_features_in_bbox",
                        lambda url, bbox: service if url == config.BUILDING_FOOTPRINTS_LAYER_URL
                        else None)

    def nearest(area, lat, lon, geojson_path=None, features=None):
        return features[0] if features else None
    monkeypatch.setattr(generation.geometry, "find_nearest_feature_within", nearest)

    _, building, notes = generation.locate_eagle_cove({"ParcelID": " "}, 40.6, -111.4)
    assert building == service[0]
    assert notes == ["building footprint from the footprint service"]

    monkeypatch.setattr(generation.arcgis_public, "fetch_geojson_features_in_bbox",
                        lambda url, bbox: (_ for _ in ()).throw(RuntimeError("down")))
    _, building, notes = generation.locate_eagle_cove({"ParcelID": " "}, 40.6, -111.4)
    assert building is None
    assert notes == ["building footprint service lookup failed: down",
                     "no building footprint found"]
