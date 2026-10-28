"""Report map settings: show or hide the parcels and the building footprint on the reference
map (#133), and its zoom (#134). Versions record the layers their map drew, and the legend lists
only those, and the zoom it used, which sets the scale bar."""
import json
import os
import re

import pytest

import app as app_module
import db
import mapping
from jobs_support import MAP_BYTES, actions, fake_services, run, seed_report, sql, versions

REPORTS = "/api/v1/reports"
DEFAULTS = {"show_parcels": True, "show_footprints": True, "zoom": 18}
NO_OVERRIDES = {"show_parcels": None, "show_footprints": None, "zoom": None}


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
def rid(path, root):
    return seed_report(path, root)


@pytest.fixture
def fakes(monkeypatch):
    return fake_services(monkeypatch)


def put(client, rid, body):
    return client.put(f"{REPORTS}/{rid}/map", json=body)


def error(resp, status):
    assert resp.status_code == status, resp.get_data(as_text=True)
    return resp.get_json()["error"]


def regenerate(client, path, root, rid):
    assert client.post(f"{REPORTS}/{rid}/regenerate", json={}).status_code == 202
    run(path, root)
    return versions(path, rid)[-1]


# --- DB ----------------------------------------------------------------------------------------

def test_db_defaults_to_no_overrides(path, rid):
    assert db.get_map_settings(path, rid) == NO_OVERRIDES
    assert db.effective_map_settings(db.get_map_settings(path, rid)) == DEFAULTS
    assert db.get_map_settings(path, 999) is None


def test_db_set_changes_only_the_given_settings_and_audits_them(path, rid):
    assert db.set_map_settings(path, rid, {"show_parcels": False}, actor="ann") is True
    assert db.set_map_settings(path, rid, {"show_parcels": False, "show_footprints": None}) is False

    assert db.get_map_settings(path, rid) == {**NO_OVERRIDES, "show_parcels": False}
    assert db.effective_map_settings(db.get_map_settings(path, rid)) == {
        **DEFAULTS, "show_parcels": False}
    (event,) = actions(path, rid, "map.updated")
    assert event["actor"] == "ann"
    assert json.loads(event["details_json"]) == {
        "before": {"show_parcels": None}, "after": {"show_parcels": False}}


def test_db_set_raises_for_unknown_and_archived_reports(path, rid):
    with pytest.raises(db.NotFoundError):
        db.set_map_settings(path, 999, {"show_parcels": False})
    db.archive_report(path, rid)
    with pytest.raises(db.ConflictError):
        db.set_map_settings(path, rid, {"show_parcels": False})


# --- API ---------------------------------------------------------------------------------------

def test_get_returns_overrides_and_effective_values(client, rid):
    resp = client.get(f"{REPORTS}/{rid}/map")

    assert resp.status_code == 200
    assert resp.get_json() == {**NO_OVERRIDES, "effective": DEFAULTS}
    assert client.get(f"{REPORTS}/{rid}").get_json()["map"] == resp.get_json()
    error(client.get(f"{REPORTS}/999/map"), 404)


def test_put_sets_and_clears_overrides(client, path, rid):
    resp = put(client, rid, {"show_parcels": False, "show_footprints": False})
    assert resp.status_code == 200
    assert resp.get_json() == {
        "show_parcels": False, "show_footprints": False, "zoom": None,
        "effective": {"show_parcels": False, "show_footprints": False, "zoom": 18}}

    resp = put(client, rid, {"show_footprints": None})
    assert resp.get_json() == {
        "show_parcels": False, "show_footprints": None, "zoom": None,
        "effective": {"show_parcels": False, "show_footprints": True, "zoom": 18}}
    assert client.get(f"{REPORTS}/{rid}").get_json()["map"] == resp.get_json()
    assert [json.loads(e["details_json"]) for e in actions(path, rid, "map.updated")] == [
        {"before": {"show_parcels": None, "show_footprints": None},
         "after": {"show_parcels": False, "show_footprints": False}},
        {"before": {"show_footprints": False}, "after": {"show_footprints": None}},
    ]


def test_put_with_unchanged_values_is_a_no_op(client, path, rid):
    assert put(client, rid, {"show_parcels": None}).status_code == 200
    assert actions(path, rid, "map.updated") == []


@pytest.mark.parametrize("body", [
    {},
    {"show_parcels": 0},
    {"show_parcels": "false"},
    {"show_zoom": True},
    {"zoom": 14},
    {"zoom": 20},
    {"zoom": 17.5},
    {"zoom": "17"},
    {"zoom": True},
])
def test_put_validates_the_body(client, path, rid, body):
    error(put(client, rid, body), 422)
    assert actions(path, rid, "map.updated") == []


def test_put_sets_and_clears_the_zoom(client, path, rid):
    resp = put(client, rid, {"zoom": 16})
    assert resp.status_code == 200
    assert resp.get_json() == {**NO_OVERRIDES, "zoom": 16, "effective": {**DEFAULTS, "zoom": 16}}
    assert put(client, rid, {"zoom": 19}).get_json()["effective"]["zoom"] == 19

    assert put(client, rid, {"zoom": None}).get_json() == {**NO_OVERRIDES, "effective": DEFAULTS}
    assert [json.loads(e["details_json"]) for e in actions(path, rid, "map.updated")] == [
        {"before": {"zoom": None}, "after": {"zoom": 16}},
        {"before": {"zoom": 16}, "after": {"zoom": 19}},
        {"before": {"zoom": 19}, "after": {"zoom": None}},
    ]


def test_map_image_previews_the_current_settings(client, rid, fakes):
    put(client, rid, {"show_parcels": False, "zoom": 16})

    resp = client.get(f"{REPORTS}/{rid}/map/image")

    assert resp.status_code == 200
    assert resp.mimetype == "image/png"
    assert resp.headers["Cache-Control"] == "no-store"
    assert resp.data == MAP_BYTES
    kwargs = fakes.mapping.fetch_static_map_image.call_args.kwargs
    assert (kwargs["show_parcels"], kwargs["show_footprints"], kwargs["zoom"]) == (False, True, 16)
    assert kwargs["surrounding_parcel_geometries"] == []


def test_map_image_errors(client, rid, fakes):
    error(client.get(f"{REPORTS}/999/map/image"), 404)

    fakes.mapping.fetch_static_map_image.side_effect = RuntimeError("Azure down")
    assert "Azure down" in error(client.get(f"{REPORTS}/{rid}/map/image"), 502)["message"]


def test_zoom_default_matches_mapping():
    assert db.MAP_DEFAULTS["zoom"] == mapping.DEFAULT_ZOOM
    assert mapping.MIN_ZOOM <= mapping.DEFAULT_ZOOM <= mapping.MAX_ZOOM


def test_put_to_unknown_or_archived_report(client, rid):
    error(put(client, 999, {"show_parcels": False}), 404)
    assert client.delete(f"{REPORTS}/{rid}").status_code == 200
    error(put(client, rid, {"show_parcels": False}), 409)


# --- regeneration and rendering ----------------------------------------------------------------

def test_regeneration_draws_and_records_the_effective_settings(client, path, root, rid, fakes):
    v2 = regenerate(client, path, root, rid)
    put(client, rid, {"show_parcels": False})
    v3 = regenerate(client, path, root, rid)

    assert (v2["map_show_parcels"], v2["map_show_footprints"], v2["map_zoom"]) == (1, 1, 18)
    assert (v3["map_show_parcels"], v3["map_show_footprints"], v3["map_zoom"]) == (0, 1, 18)
    kwargs = fakes.mapping.fetch_static_map_image.call_args.kwargs
    assert (kwargs["show_parcels"], kwargs["show_footprints"]) == (False, True)
    assert kwargs["surrounding_parcel_geometries"] == []
    # Only v2 looked up the surrounding parcels.
    assert fakes.geometry.features_within_bbox.call_count == 1


def legend(client, rid, version):
    resp = client.get(f"{REPORTS}/{rid}/versions/{version}/preview/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    return [name for name in ("Parcel Boundary", "Surrounding Parcels", "Building Footprint")
            if f"</span>{name}</p>" in html]


@pytest.mark.parametrize("body, expected", [
    ({}, ["Parcel Boundary", "Surrounding Parcels", "Building Footprint"]),
    ({"show_parcels": False}, ["Building Footprint"]),
    ({"show_footprints": False}, ["Parcel Boundary", "Surrounding Parcels"]),
    ({"show_parcels": False, "show_footprints": False}, []),
])
def test_legend_lists_only_the_layers_the_version_drew(client, path, root, rid, fakes,
                                                       body, expected):
    if body:
        put(client, rid, body)
    regenerate(client, path, root, rid)
    # Later changes do not affect the published version.
    put(client, rid, {"show_parcels": None, "show_footprints": None})

    assert legend(client, rid, 2) == expected


def test_versions_from_before_the_settings_show_every_layer(client, path, rid):
    assert sql(path, "SELECT map_show_parcels, map_show_footprints FROM report_versions "
                     "WHERE report_id = ?", (rid,))[0][:] == (None, None)
    assert legend(client, rid, 1) == ["Parcel Boundary", "Surrounding Parcels",
                                      "Building Footprint"]


def test_regeneration_uses_and_records_the_zoom(client, path, root, rid, fakes):
    put(client, rid, {"zoom": 16})
    version = regenerate(client, path, root, rid)

    assert version["map_zoom"] == 16
    assert fakes.mapping.fetch_static_map_image.call_args.kwargs["zoom"] == 16
    assert fakes.mapping.static_map_bbox.call_args.args[3] == 16


def scale_bar(client, rid, version):
    html = client.get(f"{REPORTS}/{rid}/versions/{version}/preview/").get_data(as_text=True)
    (label,) = re.findall(r'<span style="left: 25%">([^<]+)</span>', html)
    return float(label)


@pytest.mark.parametrize("zoom", [15, 19])
def test_scale_bar_follows_the_version_zoom(client, path, root, rid, fakes, monkeypatch, zoom):
    monkeypatch.setattr(fakes.mapping, "scale_bar", mapping.scale_bar)
    put(client, rid, {"zoom": zoom})
    regenerate(client, path, root, rid)
    # Later changes do not affect the published version.
    put(client, rid, {"zoom": None})

    lat = 40.6  # the seeded feature's
    assert scale_bar(client, rid, 2) == mapping.scale_bar(lat, zoom)["half_ft"]
    assert scale_bar(client, rid, 2) != mapping.scale_bar(lat, 18)["half_ft"]


def test_versions_from_before_the_zoom_use_the_default_scale_bar(client, path, rid):
    assert sql(path, "SELECT map_zoom FROM report_versions WHERE report_id = ?", (rid,))[0][0] is None
    assert scale_bar(client, rid, 1) == mapping.scale_bar(40.6, 18)["half_ft"]
