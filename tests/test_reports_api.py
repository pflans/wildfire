import json
import os

import pytest

import app as app_module
import db
import locations_of_concern
import report_builder
import report_fields
from report_builder import _total_score

SUMMARY_KEYS = {
    "id", "objectid", "address", "parcel_id", "building_id", "assessor", "assess_date", "project_id",
    "profile", "template",
    "status",
    "current_version", "generated_at", "risk_rate", "total_score", "override_count",
    "created_at", "updated_at", "last_error",
}
DETAIL_KEYS = SUMMARY_KEYS | {"version_count", "version", "fields", "overrides", "source_synced_at",
                              "cover", "map"}
FIELD_KEYS = {
    "label", "origin", "kind", "source", "override", "value", "overridden",
    "min", "max", "min_length", "max_length", "group", "inverted",
}


@pytest.fixture
def storage_dir(tmp_path):
    path = tmp_path / "storage"
    path.mkdir()
    return path


@pytest.fixture
def api_app(tmp_path, storage_dir):
    return app_module.create_app({
        "DATABASE": str(tmp_path / "reports.db"), "STORAGE_DIR": str(storage_dir), "TESTING": True,
    })


@pytest.fixture
def client(api_app):
    return api_app.test_client()


@pytest.fixture
def path(api_app):
    return api_app.config["DATABASE"]


def feature(path, objectid, **attrs):
    attributes = {"OBJECTID": objectid, "UTAddPtID": f"ADDR {objectid}", **attrs}
    db.upsert_features(
        path, "OBJECTID", [{"attributes": attributes, "geometry": {"x": -111.5, "y": 40.6}}],
        "2026-10-01T00:00:00+00:00",
    )
    return attributes


def save(path, objectid, generated_at="2026-10-05T12:00:00+00:00", **kwargs):
    base = dict(
        parcel_acres=0.5, building_sqft=2000.0, map_image_path="images/map.png",
        streetview_image_path="images/sv.jpg", streetview_status="OK",
        generated_at=generated_at, in_wui_zone=1, fire_station_distance_mi=2.5,
        fire_station_name="Station 1", historical_fires_json=json.dumps([{"name": "Old Fire"}]),
        site_slope_building_deg=10.0, site_slope_parcel_deg=20.0,
        locations_of_concern_json=json.dumps([{"id": "marker-1", "kind": "marker", "number": 1, "label": "Marker 1", "photos": ["a.jpg", "b.jpg"]}]),
    )
    base.update(kwargs)
    return db.save_report(path, objectid, **base)


def make(path, objectid, attrs=None, **save_kwargs):
    feature(path, objectid, **(attrs or {}))
    return save(path, objectid, **save_kwargs)[0]


def draft(path, objectid, **attrs):
    feature(path, objectid, **attrs)
    return db.create_report(path, objectid)


def set_updated(path, report_id, value):
    conn = db.get_connection(path)
    conn.execute("UPDATE reports SET updated_at = ? WHERE id = ?", (value, report_id))
    conn.commit()
    conn.close()


def set_status_raw(path, report_id, status):
    db.set_report_status(path, report_id, status)


def ids(resp):
    return [item["id"] for item in resp.get_json()["data"]]


def error(resp, status, code):
    assert resp.status_code == status, resp.get_data(as_text=True)
    assert resp.mimetype == "application/json"
    body = resp.get_json()
    assert set(body) == {"error"}
    assert body["error"]["code"] == code
    return body["error"]


def patch(client, rid, overrides):
    return client.patch(f"/api/v1/reports/{rid}", json={"overrides": overrides})


def events(path, rid, action=None):
    rows = db.list_audit_events(path, report_id=rid)
    return [e for e in rows if action is None or e["action"] == action]


# --- list --------------------------------------------------------------------

def test_list_envelope_and_item_keys(client, path):
    make(path, 1, {"ParcelID": "P1", "BuildingID": "B1", "assessor": "J. Doe", "assess_date": 1700000000000,
                   "score_z1": 2, "score_z2": 3, "risk_rate": "Low"})

    resp = client.get("/api/v1/reports")

    assert resp.status_code == 200
    body = resp.get_json()
    assert set(body) == {"data", "meta"}
    assert body["meta"] == {"page": 1, "per_page": 25, "total": 1, "total_pages": 1}
    item = body["data"][0]
    assert set(item) == SUMMARY_KEYS
    assert item["address"] == "ADDR 1"
    assert item["parcel_id"] == "P1" and item["building_id"] == "B1"
    assert item["assessor"] == "J. Doe" and item["assess_date"] == 1700000000000
    assert item["objectid"] == 1
    assert item["status"] == "ready"
    assert item["profile"] == "default"
    assert item["current_version"] == 1
    assert item["generated_at"] == "2026-10-05T12:00:00+00:00"
    assert item["risk_rate"] == "Low"
    assert item["total_score"] == 5
    assert item["override_count"] == 0


def test_list_report_without_versions_uses_live_features(client, path):
    draft(path, 1, score_z1=4, score_z3=6, risk_rate="Moderate")

    item = client.get("/api/v1/reports").get_json()["data"][0]

    assert item["current_version"] is None
    assert item["generated_at"] is None
    assert item["total_score"] == 10
    assert item["risk_rate"] == "Moderate"
    assert item["status"] == "draft"


def test_list_uses_latest_version_snapshot_not_live_feature(client, path):
    rid = make(path, 1, {"score_z1": 5})
    feature(path, 1, score_z1=9)  # live feature changes after the snapshot

    item = client.get("/api/v1/reports").get_json()["data"][0]
    assert item["total_score"] == 5

    save(path, 1)  # new version snapshots the new live value
    item = client.get("/api/v1/reports").get_json()["data"][0]
    assert item["total_score"] == 9
    assert item["current_version"] == 2
    assert item["id"] == rid


def test_list_null_snapshot_falls_back_to_live_attributes(client, path):
    rid = make(path, 1, {"score_z1": 5, "risk_rate": "Low"})
    conn = db.get_connection(path)
    conn.execute("UPDATE report_versions SET source_attributes_json = NULL WHERE report_id = ?", (rid,))
    conn.commit()
    conn.close()
    feature(path, 1, score_z1=9, risk_rate="High")

    item = client.get("/api/v1/reports").get_json()["data"][0]

    assert item["total_score"] == 9
    assert item["risk_rate"] == "High"


def test_q_matches_address_parcel_and_building_case_insensitive(client, path):
    a = make(path, 1, {"UTAddPtID": "PARK CITY | 10 Aspen Way", "ParcelID": "XYZ-1", "BuildingID": "b-9"})
    b = make(path, 2, {"UTAddPtID": "HEBER | 5 Main", "ParcelID": 12345, "BuildingID": "BLD-2"})

    def q(term):
        return ids(client.get("/api/v1/reports", query_string={"q": term}))

    assert q("aspen") == [a]
    assert q("xyz-1") == [a]
    assert q("B-9") == [a]
    assert q("234") == [b]  # numeric ParcelID matches as text
    assert q("bld") == [b]
    assert q("nomatch") == []


def test_q_treats_wildcards_literally(client, path):
    a = make(path, 1, {"UTAddPtID": "100% DONE_ST"})
    make(path, 2, {"UTAddPtID": "PLAIN ROAD"})

    assert ids(client.get("/api/v1/reports", query_string={"q": "%"})) == [a]
    assert ids(client.get("/api/v1/reports", query_string={"q": "_"})) == [a]
    assert ids(client.get("/api/v1/reports", query_string={"q": "0% D"})) == [a]
    assert ids(client.get("/api/v1/reports", query_string={"q": "N_R"})) == []


def test_archived_excluded_by_default_and_includable(client, path):
    keep = make(path, 1)
    gone = make(path, 2)
    client.delete(f"/api/v1/reports/{gone}")

    assert ids(client.get("/api/v1/reports")) == [keep]
    assert ids(client.get("/api/v1/reports?status=archived")) == [gone]
    assert sorted(ids(client.get("/api/v1/reports?status=ready,archived"))) == [keep, gone]


def test_status_filter_ignores_spaces_around_commas(client, path):
    keep = make(path, 1)
    gone = make(path, 2)
    client.delete(f"/api/v1/reports/{gone}")

    resp = client.get("/api/v1/reports", query_string={"status": "ready, archived"})
    assert sorted(ids(resp)) == [keep, gone]


def test_bogus_status_is_422(client):
    err = error(client.get("/api/v1/reports?status=bogus"), 422, "validation_error")
    assert "status" in err["details"]["query"]
    error(client.get("/api/v1/reports?status=ready,bogus"), 422, "validation_error")


def test_project_id_filter(client, path):
    project = db.create_project(path, "b1")
    feature(path, 1)
    in_project = db.create_report(path, 1, project_id=project)
    make(path, 2)

    assert ids(client.get(f"/api/v1/reports?project_id={project}")) == [in_project]
    item = client.get(f"/api/v1/reports/{in_project}").get_json()
    assert item["project_id"] == project


def test_effective_profile_in_list(client, path):
    project = db.create_project(path, "ec", profile="eagle_cove")
    feature(path, 1)
    rid = db.create_report(path, 1, project_id=project)
    assert client.get("/api/v1/reports").get_json()["data"][0]["profile"] == "eagle_cove"
    assert rid


def test_risk_rate_filter_case_insensitive_and_override_wins(client, path):
    a = make(path, 1, {"risk_rate": "High"})
    b = make(path, 2, {"risk_rate": "Low"})

    assert ids(client.get("/api/v1/reports?risk_rate=high")) == [a]
    patch(client, b, {"risk_rate": "HIGH"})
    assert sorted(ids(client.get("/api/v1/reports?risk_rate=High"))) == [a, b]
    patch(client, a, {"risk_rate": "Low"})
    assert ids(client.get("/api/v1/reports?risk_rate=high")) == [b]
    items = {i["id"]: i for i in client.get("/api/v1/reports").get_json()["data"]}
    assert items[a]["risk_rate"] == "Low" and items[b]["risk_rate"] == "HIGH"


def test_total_score_range_inclusive_and_override_changes_membership(client, path):
    low = make(path, 1, {"score_z1": 5})
    mid = make(path, 2, {"score_z1": 10})
    high = make(path, 3, {"score_z1": 15})
    none = make(path, 4, {})

    assert sorted(ids(client.get("/api/v1/reports?total_score_min=10"))) == [mid, high]
    assert sorted(ids(client.get("/api/v1/reports?total_score_max=10"))) == [low, mid]
    assert ids(client.get("/api/v1/reports?total_score_min=10&total_score_max=10")) == [mid]
    assert none not in ids(client.get("/api/v1/reports?total_score_min=-1000&total_score_max=1000"))

    patch(client, low, {"score_z1": 12})
    assert sorted(ids(client.get("/api/v1/reports?total_score_min=10"))) == [low, mid, high]


def test_generated_date_range_inclusive_uses_latest_version(client, path):
    a = make(path, 1, generated_at="2026-10-01T00:00:00+00:00")
    b = make(path, 2, generated_at="2026-10-05T23:59:59+00:00")
    c = make(path, 3, generated_at="2026-10-09T10:00:00+00:00")
    d = draft(path, 4)
    save_again = save(path, 1, generated_at="2026-10-20T00:00:00+00:00")
    assert save_again[1] == 2

    def get(**params):
        return sorted(ids(client.get("/api/v1/reports", query_string=params)))

    assert get(generated_from="2026-10-05", generated_to="2026-10-09") == [b, c]
    assert get(generated_from="2026-10-05", generated_to="2026-10-05") == [b]
    assert get(generated_from="2026-10-10") == [a]  # latest version of a is 10-20
    assert get(generated_to="2026-10-05") == [b]
    assert d not in get(generated_from="2000-01-01")


def test_filters_combine(client, path):
    a = make(path, 1, {"UTAddPtID": "OAK 1", "risk_rate": "High", "score_z1": 10})
    make(path, 2, {"UTAddPtID": "OAK 2", "risk_rate": "Low", "score_z1": 10})
    make(path, 3, {"UTAddPtID": "PINE 3", "risk_rate": "High", "score_z1": 10})
    make(path, 4, {"UTAddPtID": "OAK 4", "risk_rate": "High", "score_z1": 1})

    resp = client.get("/api/v1/reports?q=oak&risk_rate=high&total_score_min=5&status=ready")

    assert ids(resp) == [a]
    assert resp.get_json()["meta"]["total"] == 1


@pytest.mark.parametrize("query", [
    "total_score_min=10&total_score_max=5",
    "generated_from=2026-10-10&generated_to=2026-10-01",
    "generated_from=notadate",
    "generated_to=2026-13-45",
    "total_score_min=abc",
    "project_id=x",
    "bogus=1",
])
def test_invalid_list_queries_are_422(client, query):
    error(client.get(f"/api/v1/reports?{query}"), 422, "validation_error")


def test_unknown_sort_field_is_422(client):
    err = error(client.get("/api/v1/reports?sort=risk_rate"), 422, "validation_error")
    assert "sort" in err["details"]["query"]


@pytest.fixture
def sortable(path):
    r1 = make(path, 1, {"UTAddPtID": "C", "score_z1": 5}, generated_at="2026-10-03T00:00:00+00:00")
    r2 = make(path, 2, {"UTAddPtID": "A", "score_z1": 20}, generated_at="2026-10-01T00:00:00+00:00")
    r3 = make(path, 3, {"UTAddPtID": "B", "score_z1": 5}, generated_at="2026-10-02T00:00:00+00:00")
    r4 = draft(path, 4, UTAddPtID="D")
    set_updated(path, r1, "2026-10-01T00:00:00+00:00")
    set_updated(path, r2, "2026-10-03T00:00:00+00:00")
    set_updated(path, r3, "2026-10-02T00:00:00+00:00")
    set_updated(path, r4, "2026-10-04T00:00:00+00:00")
    return r1, r2, r3, r4


def test_sort_fields(client, sortable):
    r1, r2, r3, r4 = sortable

    def get(sort):
        return ids(client.get("/api/v1/reports", query_string={"sort": sort}))

    assert get("id") == [r1, r2, r3, r4]
    assert get("-id") == [r4, r3, r2, r1]
    assert get("address") == [r2, r3, r1, r4]
    assert get("-address") == [r4, r1, r3, r2]
    assert get("updated_at") == [r1, r3, r2, r4]
    assert get("-updated_at") == [r4, r2, r3, r1]
    assert get("generated_at") == [r4, r2, r3, r1]  # NULL first ascending
    assert get("-generated_at") == [r1, r3, r2, r4]  # NULL last descending
    assert get("status") == [r4, r1, r2, r3]  # draft < ready, id tiebreak
    assert get("-status") == [r1, r2, r3, r4]
    assert get("total_score") == [r4, r1, r3, r2]  # tie r1/r3 -> id asc
    assert get("-total_score") == [r2, r1, r3, r4]


def test_sort_by_parcel_and_building_id(client, path):
    r1 = make(path, 1, {"ParcelID": "P2", "BuildingID": "B1"})
    r2 = make(path, 2, {"ParcelID": "P1", "BuildingID": "B3"})
    r3 = make(path, 3, {"ParcelID": "P3", "BuildingID": "B2"})

    def get(sort):
        return ids(client.get("/api/v1/reports", query_string={"sort": sort}))

    assert get("parcel_id") == [r2, r1, r3]
    assert get("-building_id") == [r2, r3, r1]


def test_sort_by_assessor_and_assess_date(client, path):
    r1 = make(path, 1, {"assessor": "B", "assess_date": 1700000000000})
    r2 = make(path, 2, {"assessor": "A", "assess_date": 1600000000000})
    r3 = make(path, 3, {"assessor": "C", "assess_date": 1800000000000})

    def get(sort):
        return ids(client.get("/api/v1/reports", query_string={"sort": sort}))

    assert get("assessor") == [r2, r1, r3]
    assert get("-assess_date") == [r3, r1, r2]


def test_default_sort_is_newest_updated_first(client, sortable):
    r1, r2, r3, r4 = sortable
    assert ids(client.get("/api/v1/reports")) == [r4, r2, r3, r1]


def test_patch_moves_report_to_top_under_default_sort(client, sortable):
    r1, *_ = sortable

    assert patch(client, r1, {"notes": "hi"}).status_code == 200

    assert ids(client.get("/api/v1/reports"))[0] == r1


def test_list_pagination(client, path):
    made = [make(path, i) for i in range(1, 6)]
    resp = client.get("/api/v1/reports?sort=id&per_page=2&page=3")
    assert ids(resp) == [made[4]]
    assert resp.get_json()["meta"] == {"page": 3, "per_page": 2, "total": 5, "total_pages": 3}


TOTAL_CASES = {
    "ints": {"score_z1": 1, "score_z2": 2, "score_z3": 3, "score_str": 4, "score_acc": 5},
    "negative": {"score_z1": 5, "score_str": -2},
    "float": {"score_z1": 1.5, "score_z2": 2},
    "numeric_string": {"score_z1": "7", "score_z2": 2},
    "null": {"score_z1": None, "score_z2": 4},
    "boolean": {"score_z1": True, "score_z2": 3},
    "false": {"score_z1": False, "score_z2": 3},
    "missing_keys": {"score_acc": 6},
    "all_non_numeric": {"score_z1": "x", "score_z2": None, "score_z3": "3"},
    "empty": {},
    "zero": {"score_z1": 0},
}


ITEM_TOTAL_CASES = {
    "items": {"score_z1": 4, "z1_mulch": 1, "z1_firewood": 0, "score_str": 2, "st_gutters": 0},
    "item_sources_not_numeric": {"score_z1": "x", "z1_mulch": None, "st_gutters": "1"},
    "roof_intact": {"score_str": 2, "st_roof_intact": 1, "score_z1": 1},
}
ITEM_OVERRIDES = {
    "items": {"z1_mulch": 3, "z1_firewood": 2, "st_gutters": 1},
    "item_sources_not_numeric": {"z1_mulch": 2, "st_gutters": 1},
    "roof_intact": {"st_roof_intact": 0},
}


@pytest.mark.parametrize("override_case", [None, {"score_z1": 100}, {"score_str": -50, "score_acc": 3}])
def test_sql_total_score_matches_python_total_and_detail(client, path, override_case):
    rids = {}
    for i, (name, attrs) in enumerate(TOTAL_CASES.items(), start=1):
        rids[name] = (make(path, i, attrs), attrs)
    if override_case:
        for rid, _ in rids.values():
            assert patch(client, rid, override_case).status_code == 200

    items = {i["id"]: i for i in client.get("/api/v1/reports?per_page=100").get_json()["data"]}

    for name, (rid, attrs) in rids.items():
        effective = {**attrs, **(override_case or {})}
        expected = _total_score(effective)
        assert items[rid]["total_score"] == expected, name
        detail = client.get(f"/api/v1/reports/{rid}").get_json()
        assert detail["total_score"] == expected, name
    assert items[rids["all_non_numeric"][0]]["total_score"] is None or override_case


@pytest.mark.parametrize("own_override", [None, {"score_z1": 10}])
def test_sql_total_score_follows_item_scores_like_the_detail(client, path, own_override):
    rids = {}
    for i, (name, attrs) in enumerate(ITEM_TOTAL_CASES.items(), start=1):
        if name == "roof_intact":
            project = db.create_project(path, "ec", profile="eagle_cove")
            feature(path, i, **attrs)
            rids[name] = db.create_report(path, i, project_id=project)
        else:
            rids[name] = make(path, i, attrs)
        assert patch(client, rids[name], {**ITEM_OVERRIDES[name], **(own_override or {})}).status_code == 200

    items = {i["id"]: i for i in client.get("/api/v1/reports?per_page=100").get_json()["data"]}

    expected = {"items": 4 + 4 + 2 + 1, "item_sources_not_numeric": 0 + 2 + 1, "roof_intact": 2 + 1 + 1}
    if own_override:
        expected = {"items": 10 + 3, "item_sources_not_numeric": 10 + 1, "roof_intact": 10 + 3}
    for name, rid in rids.items():
        detail = client.get(f"/api/v1/reports/{rid}").get_json()
        assert detail["total_score"] == expected[name], name
        assert items[rid]["total_score"] == expected[name], name


def test_detail_section_score_follows_items_but_keeps_its_arcgis_source(client, path):
    rid = make(path, 1, {"score_z1": 4, "z1_mulch": 1})
    patch(client, rid, {"z1_mulch": 3})

    z1 = client.get(f"/api/v1/reports/{rid}").get_json()["fields"]["score_z1"]

    assert z1["value"] == 6 and z1["source"] == 4 and z1["overridden"] is False


# --- detail ------------------------------------------------------------------

def test_detail_shape(client, path):
    rid = make(path, 1, {"risk_rate": "Low", "score_z1": 3, "score_str": -2, "comments": "c"})

    body = client.get(f"/api/v1/reports/{rid}").get_json()

    assert set(body) == DETAIL_KEYS
    assert body["version_count"] == 1
    assert body["current_version"] == 1
    assert body["version"]["version"] == 1
    assert body["overrides"] == []
    assert body["cover"] == {"source": "streetview", "upload_url": None, "photo": None}
    specs = report_fields.fields_for("default", version_row=db.get_version(path, rid, 1))
    assert list(body["fields"]) == list(specs)
    for name, f in body["fields"].items():
        assert set(f) == FIELD_KEYS, name
        spec = specs[name]
        assert f["label"] == spec.label and f["origin"] == spec.origin and f["kind"] == spec.kind
        assert f["group"] == spec.group
        assert f["overridden"] is False and f["override"] is None
        assert f["value"] == f["source"]
    assert body["fields"]["parcel_acres"]["source"] == 0.5
    assert body["fields"]["in_wui_zone"]["source"] is True
    assert body["fields"]["score_str"]["source"] == -2
    assert body["fields"]["risk_rate"]["source"] == "Low"
    assert body["fields"]["notes"]["source"] is None
    assert body["fields"]["site_slope_building_deg"]["min"] == 0
    assert body["fields"]["site_slope_building_deg"]["max"] == 90
    assert body["fields"]["fire_station_name"]["max_length"] == 200
    assert body["total_score"] == 1
    assert body["source_synced_at"] == "2026-10-01T00:00:00+00:00"


def test_detail_source_synced_at_is_null_without_a_feature(client, path):
    rid = db.create_report(path, 99)

    assert client.get(f"/api/v1/reports/{rid}").get_json()["source_synced_at"] is None


def test_detail_draft_has_null_version_and_sources(client, path):
    rid = draft(path, 1, risk_rate="Low")

    body = client.get(f"/api/v1/reports/{rid}").get_json()

    assert body["version"] is None
    assert body["version_count"] == 0
    assert len(body["fields"]) == len(report_fields.fields_for("default"))
    for name, spec in report_fields.FIELDS.items():
        if spec.origin == "version":
            assert body["fields"][name]["source"] is None
    assert body["fields"]["risk_rate"]["source"] == "Low"


def test_detail_after_overrides(client, path):
    rid = make(path, 1, {"risk_rate": "Low"})

    resp = patch(client, rid, {"parcel_acres": 9.25, "risk_rate": "Extreme"})

    assert resp.status_code == 200
    body = client.get(f"/api/v1/reports/{rid}").get_json()
    acres = body["fields"]["parcel_acres"]
    assert acres["value"] == 9.25 and acres["override"] == 9.25
    assert acres["source"] == 0.5 and acres["overridden"] is True
    rr = body["fields"]["risk_rate"]
    assert rr["value"] == "Extreme" and rr["source"] == "Low" and rr["overridden"] is True
    assert body["risk_rate"] == "Extreme"
    assert body["override_count"] == 2
    assert [o["field"] for o in body["overrides"]] == ["parcel_acres", "risk_rate"]
    assert set(body["overrides"][0]) == {"field", "value", "created_by", "created_at", "updated_at"}
    assert resp.get_json() == body


def test_override_equal_to_source_is_still_overridden(client, path):
    rid = make(path, 1)
    patch(client, rid, {"parcel_acres": 0.5})
    f = client.get(f"/api/v1/reports/{rid}").get_json()["fields"]["parcel_acres"]
    assert f["overridden"] is True and f["value"] == 0.5


def test_effective_total_score_in_detail_uses_overrides(client, path):
    rid = make(path, 1, {"score_z1": 2, "score_z2": 3})
    patch(client, rid, {"score_z1": 10})
    assert client.get(f"/api/v1/reports/{rid}").get_json()["total_score"] == 13


def test_detail_includes_overrides_for_unregistered_fields(client, path):
    rid = make(path, 1)
    db.set_override(path, rid, "legacy_field", "keep me")
    body = client.get(f"/api/v1/reports/{rid}").get_json()
    assert [(o["field"], o["value"]) for o in body["overrides"]] == [("legacy_field", "keep me")]


def test_detail_missing_is_404(client):
    err = error(client.get("/api/v1/reports/999"), 404, "not_found")
    assert "999" in err["message"]


# --- PATCH -------------------------------------------------------------------

def test_patch_three_fields_three_events(client, path):
    rid = make(path, 1)
    before = len(events(path, rid))

    resp = patch(client, rid, {"parcel_acres": 1.0, "notes": "n", "score_z1": 4})

    assert resp.status_code == 200
    body = resp.get_json()
    assert body["fields"]["parcel_acres"]["value"] == 1.0
    assert body["fields"]["notes"]["value"] == "n"
    assert body["fields"]["score_z1"]["value"] == 4
    new = events(path, rid)[before:]
    assert [e["action"] for e in new] == ["override.set"] * 3
    details = [json.loads(e["details_json"]) for e in new]
    assert {d["field"] for d in details} == {"parcel_acres", "notes", "score_z1"}
    by_field = {d["field"]: d for d in details}
    assert by_field["parcel_acres"] == {"field": "parcel_acres", "before": None, "after": 1.0}
    assert all(e["actor"] is None for e in new)
    assert {o["field"]: json.loads(o["value_json"]) for o in db.list_overrides(path, rid)} == {
        "parcel_acres": 1.0, "notes": "n", "score_z1": 4,
    }


def test_patch_event_records_before_value(client, path):
    rid = make(path, 1)
    patch(client, rid, {"notes": "one"})
    patch(client, rid, {"notes": "two"})
    last = events(path, rid, "override.set")[-1]
    assert json.loads(last["details_json"]) == {"field": "notes", "before": "one", "after": "two"}


def test_patch_null_clears_existing_override(client, path):
    rid = make(path, 1)
    patch(client, rid, {"notes": "n"})

    resp = patch(client, rid, {"notes": None})

    assert resp.status_code == 200
    assert resp.get_json()["fields"]["notes"]["overridden"] is False
    assert db.list_overrides(path, rid) == []
    cleared = events(path, rid, "override.cleared")
    assert len(cleared) == 1
    assert json.loads(cleared[0]["details_json"]) == {"field": "notes", "before": "n"}


def test_patch_noops_write_no_events(client, path):
    rid = make(path, 1)
    patch(client, rid, {"notes": "n"})
    count = len(events(path, rid))

    assert patch(client, rid, {"parcel_acres": None}).status_code == 200  # nothing to clear
    assert patch(client, rid, {"notes": "n"}).status_code == 200  # identical value
    assert patch(client, rid, {}).status_code == 200  # empty

    assert len(events(path, rid)) == count


def test_patch_bool_and_zero_overrides_roundtrip(client, path):
    rid = make(path, 1)
    resp = patch(client, rid, {"in_wui_zone": False, "parcel_acres": 0, "score_str": -2})
    fields = resp.get_json()["fields"]
    assert fields["in_wui_zone"]["value"] is False and fields["in_wui_zone"]["source"] is True
    assert fields["parcel_acres"]["value"] == 0
    assert fields["score_str"]["value"] == -2


def test_detail_lists_the_profiles_item_scores(client, path):
    rid = make(path, 1, {"st_gutters": 1, "z1_mulch": 2})
    project = db.create_project(path, "ec", profile="eagle_cove")
    feature(path, 2, z1_comb_landscape=3)
    ec = db.create_report(path, 2, project_id=project)

    fields = client.get(f"/api/v1/reports/{rid}").get_json()["fields"]
    ec_fields = client.get(f"/api/v1/reports/{ec}").get_json()["fields"]

    assert fields["st_gutters"] == {
        "label": "Gutters contain combustible debris", "origin": "attributes", "kind": "integer",
        "source": 1, "override": None, "value": 1, "overridden": False, "min": 0, "max": 1,
        "min_length": None, "max_length": None,
        "group": "Structural Hardening and Ember Resistance", "inverted": False,
    }
    assert fields["z1_mulch"]["max"] == 3 and fields["z1_mulch"]["group"] == "Zone 1"
    assert fields["score_z1"]["group"] is None
    assert "z1_comb_landscape" not in fields
    assert ec_fields["z1_comb_landscape"]["value"] == 3
    assert ec_fields["st_roof_intact"]["label"] == "Roof coverings intact"
    assert ec_fields["st_roof_intact"]["inverted"] is True
    assert "z1_comb_veg" not in ec_fields


def test_patch_item_score_sets_and_clears_override(client, path):
    rid = make(path, 1, {"z2_ladder": 0})

    item = patch(client, rid, {"z2_ladder": 1}).get_json()["fields"]["z2_ladder"]
    assert item["value"] == 1 and item["source"] == 0 and item["overridden"] is True

    item = patch(client, rid, {"z2_ladder": None}).get_json()["fields"]["z2_ladder"]
    assert item["value"] == 0 and item["overridden"] is False


@pytest.mark.parametrize("field,value", [
    ("st_gutters", 2), ("z2_ladder", -1), ("z2_ladder", 4), ("z2_ladder", True),
    ("z1_comb_landscape", 1),  # an Eagle Cove item, not in the default profile
])
def test_patch_invalid_item_score_is_422(client, path, field, value):
    rid = make(path, 1)
    err = error(patch(client, rid, {field: value}), 422, "validation_error")
    assert field in err["details"]["json"]["overrides"]


@pytest.mark.parametrize("body", [
    {},
    {"overrides": None},
    {"overrides": []},
    {"overrides": {}, "extra": 1},
    {"extra": 1},
])
def test_patch_bad_body_is_422(client, path, body):
    rid = make(path, 1)
    err = error(client.patch(f"/api/v1/reports/{rid}", json=body), 422, "validation_error")
    assert "json" in err["details"]
    assert events(path, rid, "override.set") == []


def test_patch_unknown_field_is_422(client, path):
    rid = make(path, 1)
    err = error(patch(client, rid, {"bogus": 1}), 422, "validation_error")
    assert err["details"]["json"]["overrides"]["bogus"]
    assert db.list_overrides(path, rid) == []


def test_lot_fields_only_on_vacant_land_reports(client, path):
    home = make(path, 1)
    error(patch(client, home, {"property_owner": "X"}), 422, "validation_error")
    assert "lot_recommendations" not in client.get(f"/api/v1/reports/{home}").get_json()["fields"]

    concerns = [{"id": "polygon-1", "kind": "polygon", "number": 1, "label": "Polygon 1",
                 "findings": "Fuel type: Aspen."}]
    rid = make(path, 2, locations_of_concern_json=json.dumps(concerns))
    project_id = db.create_project(path, "Lots", template="vacant_land")
    conn = db.get_connection(path)
    conn.execute("UPDATE reports SET project_id = ? WHERE id = ?", (project_id, rid))
    conn.commit()
    conn.close()
    fields = client.get(f"/api/v1/reports/{rid}").get_json()["fields"]
    assert fields["lot_recommendations"]["source"] == (
        "Polygon 1 \u2013 " + locations_of_concern.POLYGON_RECOMMENDATIONS["ASP"])
    assert fields["property_owner"]["origin"] == "report"
    assert fields["property_owner"]["source"] is None

    fields = patch(client, rid, {"property_owner": "Inskeep Family LLC"}).get_json()["fields"]
    assert fields["property_owner"]["value"] == "Inskeep Family LLC"


def test_vacant_land_lot_conditions_and_photo_fields_from_the_general_notes(client, path):
    notes = [{"id": "note-4", "number": 1, "label": "General note 1", "notes": "Dense maple.",
              "photos": ["note_1_1.jpg", "note_1_2.jpg"]}]
    rid = make(path, 2)
    project_id = db.create_project(path, "Lots", template="vacant_land")
    conn = db.get_connection(path)
    conn.execute("UPDATE reports SET project_id = ? WHERE id = ?", (project_id, rid))
    conn.execute("UPDATE report_versions SET general_notes_json = ? WHERE report_id = ?",
                 (json.dumps(notes), rid))
    conn.commit()
    conn.close()
    fields = client.get(f"/api/v1/reports/{rid}").get_json()["fields"]
    assert fields["lot_conditions"]["source"] == "Dense maple."
    assert fields["photo:note-4/2"] == {
        "label": "General note 1 photo 2", "origin": "photo", "kind": "boolean",
        "source": True, "override": None, "value": True, "overridden": False,
        "group": None, "inverted": False,
        "min": None, "max": None, "min_length": None, "max_length": None}

    fields = patch(client, rid, {"photo:note-4/2": False}).get_json()["fields"]
    assert fields["photo:note-4/2"]["value"] is False
    assert fields["photo:note-4/1"]["value"] is True
    error(patch(client, rid, {"photo:note-4/3": False}), 422, "validation_error")
    fields = patch(client, rid, {"photo:note-4/2": None}).get_json()["fields"]
    assert fields["photo:note-4/2"]["overridden"] is False


def test_patch_score_tot_is_not_editable(client, path):
    rid = make(path, 1)
    error(patch(client, rid, {"score_tot": 5}), 422, "validation_error")


@pytest.mark.parametrize("field,value", [
    ("parcel_acres", -1), ("in_wui_zone", "yes"), ("in_wui_zone", 1), ("score_z1", 3.5),
    ("score_z1", "3"), ("site_slope_parcel_deg", 91), ("risk_rate", ""),
    ("fire_station_name", "x" * 201),
])
def test_patch_invalid_value_is_422(client, path, field, value):
    rid = make(path, 1)
    err = error(patch(client, rid, {field: value}), 422, "validation_error")
    assert field in err["details"]["json"]["overrides"]


def test_patch_nan_literal_is_422(client, path):
    rid = make(path, 1)
    resp = client.patch(
        f"/api/v1/reports/{rid}", data='{"overrides": {"parcel_acres": NaN}}',
        content_type="application/json",
    )
    assert resp.status_code == 422
    assert db.list_overrides(path, rid) == []


def test_patch_one_bad_field_writes_nothing(client, path):
    rid = make(path, 1)
    count = len(events(path, rid))

    resp = patch(client, rid, {"notes": "ok", "parcel_acres": -5, "score_z1": 2, "bogus": 1})

    err = error(resp, 422, "validation_error")
    assert set(err["details"]["json"]["overrides"]) == {"parcel_acres", "bogus"}
    assert db.list_overrides(path, rid) == []
    assert len(events(path, rid)) == count


def test_patch_archived_is_409_and_writes_nothing(client, path):
    rid = make(path, 1)
    client.delete(f"/api/v1/reports/{rid}")
    count = len(events(path, rid))

    error(patch(client, rid, {"notes": "x"}), 409, "conflict")

    assert db.list_overrides(path, rid) == []
    assert len(events(path, rid)) == count


def test_patch_missing_is_404(client):
    error(patch(client, 999, {"notes": "x"}), 404, "not_found")


def test_patch_ignores_client_supplied_actor(client, path):
    rid = make(path, 1)
    client.patch(f"/api/v1/reports/{rid}", json={"overrides": {"notes": "x"}},
                 headers={"X-Actor": "mallory"})
    assert events(path, rid, "override.set")[0]["actor"] is None


def test_overrides_survive_regeneration(client, path):
    rid = make(path, 1, {"risk_rate": "Low"})
    patch(client, rid, {"parcel_acres": 9.0, "risk_rate": "Extreme"})
    feature(path, 1, risk_rate="Moderate")

    assert save(path, 1, parcel_acres=0.75)[1] == 2

    body = client.get(f"/api/v1/reports/{rid}").get_json()
    assert body["current_version"] == 2 and body["version_count"] == 2
    assert body["version"]["version"] == 2
    acres = body["fields"]["parcel_acres"]
    assert acres["overridden"] is True and acres["value"] == 9.0 and acres["source"] == 0.75
    rr = body["fields"]["risk_rate"]
    assert rr["value"] == "Extreme" and rr["source"] == "Moderate"
    assert {o["field"] for o in body["overrides"]} == {"parcel_acres", "risk_rate"}
    log = client.get(f"/api/v1/reports/{rid}/audit-events").get_json()["data"]
    actions = [e["action"] for e in log]
    assert actions.count("override.set") == 2
    assert actions.count("version.created") == 2


# --- archive / restore -------------------------------------------------------

def test_delete_archives_and_is_idempotent(client, path):
    rid = make(path, 1)

    resp = client.delete(f"/api/v1/reports/{rid}")

    assert resp.status_code == 200
    assert set(resp.get_json()) == DETAIL_KEYS
    assert resp.get_json()["status"] == "archived"
    archived = events(path, rid, "report.archived")
    assert len(archived) == 1
    assert json.loads(archived[0]["details_json"]) == {"from": "ready", "to": "archived"}

    again = client.delete(f"/api/v1/reports/{rid}")
    assert again.status_code == 200 and again.get_json()["status"] == "archived"
    assert len(events(path, rid, "report.archived")) == 1


@pytest.mark.parametrize("status", ["queued", "generating"])
def test_delete_in_flight_is_409(client, path, status):
    rid = draft(path, 1)
    set_status_raw(path, rid, status)

    error(client.delete(f"/api/v1/reports/{rid}"), 409, "conflict")

    assert client.get(f"/api/v1/reports/{rid}").get_json()["status"] == status


def test_delete_and_restore_missing_are_404(client):
    error(client.delete("/api/v1/reports/999"), 404, "not_found")
    error(client.post("/api/v1/reports/999/restore"), 404, "not_found")


def test_restore_to_ready_or_draft(client, path):
    with_version = make(path, 1)
    without = draft(path, 2)
    client.delete(f"/api/v1/reports/{with_version}")
    client.delete(f"/api/v1/reports/{without}")

    r1 = client.post(f"/api/v1/reports/{with_version}/restore")
    r2 = client.post(f"/api/v1/reports/{without}/restore")

    assert r1.status_code == 200 and r1.get_json()["status"] == "ready"
    assert set(r1.get_json()) == DETAIL_KEYS
    assert r2.status_code == 200 and r2.get_json()["status"] == "draft"
    restored = events(path, without, "report.restored")
    assert len(restored) == 1
    assert json.loads(restored[0]["details_json"]) == {"from": "archived", "to": "draft"}


def test_restore_not_archived_is_409(client, path):
    rid = make(path, 1)
    error(client.post(f"/api/v1/reports/{rid}/restore"), 409, "conflict")
    assert events(path, rid, "report.restored") == []


def test_edit_works_again_after_restore(client, path):
    rid = make(path, 1)
    client.delete(f"/api/v1/reports/{rid}")
    client.post(f"/api/v1/reports/{rid}/restore")
    assert patch(client, rid, {"notes": "x"}).status_code == 200


# --- versions ----------------------------------------------------------------

def test_versions_list_paginated_newest_first(client, path):
    rid = make(path, 1)
    save(path, 1)
    save(path, 1)

    resp = client.get(f"/api/v1/reports/{rid}/versions")

    body = resp.get_json()
    assert [v["version"] for v in body["data"]] == [3, 2, 1]
    assert set(body["data"][0]) == {"version", "generated_at", "created_at", "created_by", "storage_path"}
    assert body["meta"]["total"] == 3
    asc = client.get(f"/api/v1/reports/{rid}/versions?sort=version")
    assert [v["version"] for v in asc.get_json()["data"]] == [1, 2, 3]
    page = client.get(f"/api/v1/reports/{rid}/versions?per_page=2&page=2")
    assert [v["version"] for v in page.get_json()["data"]] == [1]


def test_versions_other_sort_is_422_and_missing_report_404(client, path):
    rid = make(path, 1)
    error(client.get(f"/api/v1/reports/{rid}/versions?sort=generated_at"), 422, "validation_error")
    error(client.get("/api/v1/reports/999/versions"), 404, "not_found")


def test_version_detail_returns_that_versions_values(client, path):
    rid = make(path, 1, {"risk_rate": "Low"}, parcel_acres=1.0, in_wui_zone=1,
               historical_fires_json=json.dumps([{"name": "F1", "acres": 10}]))
    feature(path, 1, risk_rate="High")
    save(path, 1, parcel_acres=2.0, in_wui_zone=0, historical_fires_json=None,
         locations_of_concern_json=None)

    v1 = client.get(f"/api/v1/reports/{rid}/versions/1").get_json()
    v2 = client.get(f"/api/v1/reports/{rid}/versions/2").get_json()

    assert v1["report_id"] == rid and v1["version"] == 1
    assert v1["parcel_acres"] == 1.0 and v2["parcel_acres"] == 2.0
    assert v1["in_wui_zone"] is True and v2["in_wui_zone"] is False
    assert v1["historical_fires"] == [{"name": "F1", "acres": 10}]
    assert v2["historical_fires"] == []
    assert v1["locations_of_concern"][0]["label"] == "Marker 1"
    assert v2["locations_of_concern"] == []
    assert v1["source_attributes"]["risk_rate"] == "Low"
    assert v2["source_attributes"]["risk_rate"] == "High"
    assert v1["map_image_path"] == "images/map.png"
    assert v1["fire_station_name"] == "Station 1"
    assert v1["site_slope_building_deg"] == 10.0
    assert set(v1["assets"]) == {"map_image", "streetview_image", "cover_image"}
    for key in ("storage_path", "created_by", "created_at", "generated_at", "streetview_status"):
        assert key in v1


def test_version_detail_null_snapshot_and_in_wui_null(client, path):
    rid = make(path, 1, in_wui_zone=None)
    conn = db.get_connection(path)
    conn.execute("UPDATE report_versions SET source_attributes_json = NULL")
    conn.commit()
    conn.close()
    v = client.get(f"/api/v1/reports/{rid}/versions/1").get_json()
    assert v["source_attributes"] is None and v["in_wui_zone"] is None


def test_version_detail_404s(client, path):
    rid = make(path, 1)
    error(client.get(f"/api/v1/reports/{rid}/versions/2"), 404, "not_found")
    error(client.get("/api/v1/reports/999/versions/1"), 404, "not_found")


def test_assets_null_without_storage_path(client, path):
    rid = make(path, 1)

    v = client.get(f"/api/v1/reports/{rid}/versions/1").get_json()
    detail = client.get(f"/api/v1/reports/{rid}").get_json()

    for body in (v, detail["version"]):
        assert body["assets"] == {"map_image": None, "streetview_image": None, "cover_image": None}
        assert body["locations_of_concern"][0]["photo_urls"] == [None, None]
        assert body["map_image_path"] == "images/map.png"


def _set_storage_path(path, rid, version, storage_path):
    conn = db.get_connection(path)
    conn.execute("UPDATE report_versions SET storage_path = ? WHERE report_id = ? AND version = ?",
                 (storage_path, rid, version))
    conn.commit()
    conn.close()


def test_assets_use_storage_path(client, path):
    rid = make(path, 1, map_image_path="images/map.png", streetview_image_path="images/streetview.jpg")
    save(path, 1, map_image_path="images/map.png", streetview_image_path="images/streetview.jpg",
         streetview_status="ZERO_RESULTS")
    _set_storage_path(path, rid, 1, "reports/1/v1")
    _set_storage_path(path, rid, 2, "reports/1/v2")

    v1 = client.get(f"/api/v1/reports/{rid}/versions/1").get_json()
    v2 = client.get(f"/api/v1/reports/{rid}/versions/2").get_json()

    assert v1["assets"] == {
        "map_image": "/files/reports/1/v1/images/map.png",
        "streetview_image": "/files/reports/1/v1/images/streetview.jpg",
        "cover_image": "/files/reports/1/v1/images/streetview.jpg",
    }
    assert v2["assets"]["map_image"] == "/files/reports/1/v2/images/map.png"
    assert v2["assets"]["streetview_image"] is None and v2["assets"]["cover_image"] is None
    assert v2["locations_of_concern"][0]["photo_urls"] == [
        "/files/reports/1/v2/images/a.jpg", "/files/reports/1/v2/images/b.jpg",
    ]
    assert client.get(f"/api/v1/reports/{rid}").get_json()["version"]["assets"] == v2["assets"]
    assert v2["storage_path"] == "reports/1/v2"


def test_asset_url_quotes_segments(client, path):
    rid = make(path, 1, locations_of_concern_json=json.dumps([{"title": "L", "photos": ["my photo.jpg"]}]))
    _set_storage_path(path, rid, 1, "reports/1/v1")
    v = client.get(f"/api/v1/reports/{rid}/versions/1").get_json()
    assert v["locations_of_concern"][0]["photo_urls"] == ["/files/reports/1/v1/images/my%20photo.jpg"]


# --- audit events ------------------------------------------------------------

def test_audit_events_paginated_newest_first_parsed_and_scoped(client, path):
    rid = make(path, 1)
    other = make(path, 2)
    patch(client, rid, {"notes": "n"})
    patch(client, other, {"notes": "other"})

    resp = client.get(f"/api/v1/reports/{rid}/audit-events")

    body = resp.get_json()
    data = body["data"]
    assert set(data[0]) == {"id", "occurred_at", "actor", "action", "entity_type", "entity_id",
                            "report_id", "project_id", "details"}
    assert [e["id"] for e in data] == sorted((e["id"] for e in data), reverse=True)
    assert {e["report_id"] for e in data} == {rid}
    assert [e["action"] for e in data] == ["override.set", "version.created", "report.created"]
    assert data[0]["details"] == {"field": "notes", "before": None, "after": "n"}
    assert body["meta"]["total"] == 3

    asc = client.get(f"/api/v1/reports/{rid}/audit-events?sort=id").get_json()["data"]
    assert [e["action"] for e in asc] == ["report.created", "version.created", "override.set"]
    page = client.get(f"/api/v1/reports/{rid}/audit-events?per_page=2&page=2").get_json()
    assert [e["action"] for e in page["data"]] == ["report.created"]


def test_audit_events_bad_sort_and_missing_report(client, path):
    rid = make(path, 1)
    error(client.get(f"/api/v1/reports/{rid}/audit-events?sort=action"), 422, "validation_error")
    error(client.get("/api/v1/reports/999/audit-events"), 404, "not_found")


# --- files route -------------------------------------------------------------

def test_files_route_serves_bytes(client, storage_dir):
    target = storage_dir / "reports" / "1" / "v2" / "images"
    target.mkdir(parents=True)
    (target / "map.png").write_bytes(b"\x89PNG-bytes")

    resp = client.get("/files/reports/1/v2/images/map.png")

    assert resp.status_code == 200
    assert resp.data == b"\x89PNG-bytes"


def test_files_missing_is_404(client):
    assert client.get("/files/reports/1/v2/images/nope.png").status_code == 404


@pytest.mark.parametrize("url", [
    "/files/../reports.db",
    "/files/%2e%2e/reports.db",
    "/files/..%2freports.db",
    "/files/reports/%2e%2e/%2e%2e/reports.db",
    "/files//etc/passwd",
    "/files/%2fetc/passwd",
])
def test_files_traversal_is_404_and_never_serves_outside_root(client, tmp_path, url):
    (tmp_path / "secret.txt").write_text("SECRET")
    resp = client.get(url)
    assert resp.status_code == 404
    assert b"SECRET" not in resp.data
    assert b"SQLite" not in resp.data


def test_files_route_is_get_only_and_html_errors(client):
    assert client.post("/files/x").status_code == 405
    assert client.get("/files/missing").mimetype == "text/html"


def test_storage_dir_config_default(tmp_path):
    flask_app = app_module.create_app({"DATABASE": str(tmp_path / "x.db")})
    assert "STORAGE_DIR" in flask_app.config
    assert not os.path.exists(os.path.join(str(tmp_path), "storage"))


# --- OpenAPI -----------------------------------------------------------------

def test_openapi_documents_report_operations(client):
    spec = client.get("/api/v1/openapi.json").get_json()
    paths = spec["paths"]
    expected = {
        ("/api/v1/reports", "get"): ("listReports", {"422"}),
        ("/api/v1/reports/{report_id}", "get"): ("getReport", {"404"}),
        ("/api/v1/reports/{report_id}", "patch"): ("updateReport", {"404", "409", "422"}),
        ("/api/v1/reports/{report_id}", "delete"): ("archiveReport", {"404", "409"}),
        ("/api/v1/reports/{report_id}/restore", "post"): ("restoreReport", {"404", "409"}),
        ("/api/v1/reports/{report_id}/versions", "get"): ("listReportVersions", {"404", "422"}),
        ("/api/v1/reports/{report_id}/versions/{version}", "get"): ("getReportVersion", {"404"}),
        ("/api/v1/reports/{report_id}/audit-events", "get"): ("listReportAuditEvents", {"404", "422"}),
    }
    found = {}
    for p, methods in paths.items():
        for method, op in methods.items():
            if isinstance(op, dict) and "operationId" in op:
                found[op["operationId"]] = (p, method, op)
    for (_, method), (op_id, codes) in expected.items():
        assert op_id in found, op_id
        _, found_method, op = found[op_id]
        assert found_method == method
        assert codes <= set(op["responses"]), op_id


# --- last_error and counts ----------------------------------------------------

def add_failed_job(path, report_id, error_text, status="failed"):
    conn = db.get_connection(path)
    conn.execute(
        "INSERT INTO jobs (type, report_id, status, error, created_at) "
        "VALUES ('regenerate_report', ?, ?, ?, '2026-10-05T00:00:00+00:00')", (report_id, status, error_text),
    )
    conn.commit()
    conn.close()


def item(client, rid):
    data = client.get("/api/v1/reports", query_string={"status": "draft,ready,failed"}).get_json()["data"]
    return next(i for i in data if i["id"] == rid)


def test_last_error_is_latest_failed_job_only_for_failed_reports(client, path):
    failed = make(path, 1)
    ready = make(path, 2)
    no_job = make(path, 3)
    add_failed_job(path, failed, "old error")
    add_failed_job(path, failed, "Street View: quota exceeded.")
    add_failed_job(path, ready, "stale failure")
    for rid in (failed, no_job):
        set_status_raw(path, rid, "failed")

    assert item(client, failed)["last_error"] == "Street View: quota exceeded."
    assert item(client, ready)["last_error"] is None
    assert item(client, no_job)["last_error"] is None


@pytest.fixture
def counted(path):
    b1 = db.create_project(path, "B1")
    r1 = make(path, 1, {"score_z1": 10, "risk_rate": "High"})
    r2 = make(path, 2, {"score_z1": 20, "risk_rate": "high"})
    r3 = make(path, 3, {"score_z1": 30, "risk_rate": "Low"})
    r4 = make(path, 4, {"score_z1": 40})
    r5 = draft(path, 5, UTAddPtID="MARKER")
    r6 = make(path, 6, {"score_z1": 99, "risk_rate": "Low"})
    set_status_raw(path, r3, "failed")
    db.archive_report(path, r6)
    conn = db.get_connection(path)
    conn.execute("UPDATE reports SET project_id = ? WHERE id IN (?, ?)", (b1, r1, r3))
    conn.commit()
    conn.close()
    return dict(b1=b1, r1=r1, r2=r2, r3=r3, r4=r4, r5=r5, r6=r6)


def counts(client, **query):
    resp = client.get("/api/v1/reports/counts", query_string=query)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()


def risk(body):
    return {r["risk_rate"]: r["count"] for r in body["risk_rates"]}


def test_counts_defaults(client, path, counted):
    body = counts(client)

    assert body["statuses"] == {
        "draft": 1, "queued": 0, "generating": 0, "ready": 3, "failed": 1, "archived": 1,
    }
    assert body["total"] == 5
    assert body["avg_total_score"] == pytest.approx(25.0)
    assert risk(body) == {"High": 2, "Low": 1, None: 2}
    assert body["risk_rates"][-1]["risk_rate"] is None
    assert client.get("/api/v1/reports/counts").headers["Cache-Control"] == "no-store"


def test_counts_average_uses_overrides(client, path, counted):
    patch(client, counted["r1"], {"score_z1": 110})
    assert counts(client)["avg_total_score"] == pytest.approx(50.0)


def test_counts_status_filter_ignores_own_dimension(client, path, counted):
    base, body = counts(client), counts(client, status="failed")

    assert body["statuses"] == base["statuses"]
    assert body["total"] == 1
    assert body["avg_total_score"] == pytest.approx(30.0)
    assert risk(body) == {"Low": 1}


def test_counts_risk_filter_ignores_own_dimension_and_merges_case(client, path, counted):
    base, body = counts(client), counts(client, risk_rate="HIGH")

    assert body["risk_rates"] == base["risk_rates"]
    assert body["total"] == 2
    assert body["statuses"]["ready"] == 2 and body["statuses"]["failed"] == 0


def test_counts_honour_other_filters_and_match_list_total(client, path, counted):
    for query in (
        {"q": "ADDR 1"}, {"project_id": counted["b1"]}, {"total_score_min": 15, "total_score_max": 35},
        {"generated_from": "2026-10-05", "generated_to": "2026-10-05"}, {"status": "draft,archived"},
    ):
        listed = client.get("/api/v1/reports", query_string=query).get_json()["meta"]["total"]
        assert counts(client, **query)["total"] == listed, query
    assert counts(client, project_id=counted["b1"])["total"] == 2
    assert counts(client, generated_from="2027-01-01")["total"] == 0


@pytest.mark.parametrize("query", [
    "status=bogus", "total_score_min=5&total_score_max=1", "generated_from=2026-02-01&generated_to=2026-01-01",
])
def test_counts_validation_matches_list(client, query):
    error(client.get(f"/api/v1/reports/counts?{query}"), 422, "validation_error")


def test_counts_route_is_not_the_detail_route(client, path):
    make(path, 1)
    assert client.get("/api/v1/reports/counts").get_json()["total"] == 1
    assert client.get("/api/v1/reports/1").get_json()["id"] == 1


CONCERNS = [
    {"id": "polygon-8", "kind": "polygon", "number": 1, "label": "Polygon 1",
     "fuel_type": "CON", "findings": "Fuel type: Conifer.", "recommendations": None},
    {"id": "marker-5", "kind": "marker", "number": 2, "label": "Marker 2",
     "findings": "Woodpile", "recommendations": "Move it."},
]


def test_location_texts_are_fields_in_map_order(client, path):
    rid = make(path, 1, locations_of_concern_json=json.dumps(CONCERNS))
    fields = client.get(f"/api/v1/reports/{rid}").get_json()["fields"]
    names = [name for name in fields if name.startswith("location:")]
    assert names == [
        "location:polygon-8:findings", "location:polygon-8:recommendations",
        "location:marker-5:findings", "location:marker-5:recommendations",
    ]
    polygon = fields["location:polygon-8:recommendations"]
    assert polygon["label"] == "Polygon 1 recommendation"
    assert polygon["origin"] == "location" and polygon["kind"] == "text"
    assert polygon["source"] == locations_of_concern.POLYGON_RECOMMENDATIONS["CON"]
    assert fields["location:marker-5:findings"]["value"] == "Woodpile"


def test_patch_location_text(client, path):
    rid = make(path, 1, locations_of_concern_json=json.dumps(CONCERNS))
    body = patch(client, rid, {"location:marker-5:recommendations": "Relocate the firewood."})
    field = body.get_json()["fields"]["location:marker-5:recommendations"]
    assert field["overridden"] and field["value"] == "Relocate the firewood."
    assert field["source"] == "Move it."

    error(patch(client, rid, {"location:marker-9:findings": "X"}), 422, "validation_error")
    error(patch(client, rid, {"location:marker-5:photos": "X"}), 422, "validation_error")
    # A location the current version no longer has can still be cleared.
    assert patch(client, rid, {"location:marker-9:findings": None}).status_code == 200


def test_location_fields_need_a_version(client, path):
    rid = draft(path, 1)
    fields = client.get(f"/api/v1/reports/{rid}").get_json()["fields"]
    assert not any(name.startswith("location:") for name in fields)
    error(patch(client, rid, {"location:marker-5:findings": "X"}), 422, "validation_error")


def test_section_recommendations_follow_edited_item_scores(client, path):
    rid = make(path, 1, {"z1_mulch": 0, "z1_firewood": 0})
    name = "section:zone_1:recommendations"
    field = client.get(f"/api/v1/reports/{rid}").get_json()["fields"][name]
    assert field["origin"] == "section" and field["source"] == ""

    field = patch(client, rid, {"z1_firewood": 1}).get_json()["fields"][name]
    assert field["source"] == report_builder.FIELD_RECOMMENDATIONS["z1_firewood"]

    field = patch(client, rid, {name: "Move the firewood."}).get_json()["fields"][name]
    assert field["overridden"] and field["value"] == "Move the firewood."
