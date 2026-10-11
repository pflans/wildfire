"""report_render (#11, D6): byte parity with the legacy page export and the Eagle Cove script,
and the version bundle."""
import json
import os
import subprocess
import sys

import pytest

import app as app_module
import config
import db
import report_builder
import report_render
import scripts.generate_eagle_cove_reports as ec_script
from scripts.generate_fixture_report import ATTRIBUTES as FIXTURE_ATTRS

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAT, LON = 40.6612, -111.5208
FIRES = [{"distance_mi": 1.4, "name": "Fixture Canyon", "year": 2018, "acres": 412.5},
         {"distance_mi": 3.9, "name": None, "year": None, "acres": None}]
CONCERNS = [
    {"kind": "polygon", "label": "A", "findings": "Dense oak brush.", "recommendations": None,
     "photos": ["concern_1_1.jpg", "concern_1_2.jpg"]},
    {"kind": "marker", "label": "1", "findings": None, "recommendations": "Move firewood.",
     "photos": []},
]


def _data(prefix, **overrides):
    """Version data columns; prefix is where the images live ('generated/' or 'images/')."""
    data = {
        "parcel_acres": 0.62, "building_sqft": 2875.0,
        "map_image_path": f"{prefix}map.png", "streetview_image_path": f"{prefix}streetview.jpg",
        "streetview_status": "OK", "generated_at": "2026-10-05T12:00:00+00:00",
        "in_wui_zone": 1, "fire_station_distance_mi": 2.34,
        "fire_station_name": "Park City Fire Station 33",
        "historical_fires_json": json.dumps(FIRES), "site_slope_building_deg": 6.2,
        "site_slope_parcel_deg": 11.8, "locations_of_concern_json": json.dumps(CONCERNS),
    }
    data.update(overrides)
    return data


@pytest.fixture
def legacy(tmp_path, monkeypatch):
    """The legacy page's state: config.DATABASE and static/generated redirected to tmp_path."""
    path = str(tmp_path / "legacy.db")
    generated = tmp_path / "generated"
    generated.mkdir()
    for name in ("map.png", "streetview.jpg", "concern_1_1.jpg", "concern_1_2.jpg"):
        (generated / name).write_bytes(b"IMG-" + name.encode())
    monkeypatch.setattr(config, "DATABASE", path)
    monkeypatch.setattr(app_module, "GENERATED_DIR", str(generated))
    db.init_db(path)
    return path


def _seed_feature(path, objectid, attrs, lat=LAT, lon=LON):
    db.upsert_features(path, "OBJECTID", [{"attributes": {**attrs, "OBJECTID": objectid},
                                           "geometry": {"x": lon, "y": lat}}],
                       "2026-10-01T00:00:00+00:00")


def _legacy_export_html(tmp_path):
    with app_module.app.test_request_context():
        html_path = app_module._write_export(app_module._build_page_context(),
                                             str(tmp_path / "export"))
    with open(html_path, encoding="utf-8") as f:
        return f.read()


def _version_html(attrs, data, profile, lat=LAT, pdf_link="report.pdf"):
    """Rendered with the legacy exports' PDF link, so the parity checks cover the toolbar too."""
    return report_render.render_html(report_render.build_context(
        attrs, report_render.version_report_view(data), profile, lat, pdf_link=pdf_link))


@pytest.mark.parametrize("overrides", [
    {},
    {"streetview_status": "ZERO_RESULTS", "streetview_image_path": None},
    {"map_image_path": None, "historical_fires_json": None, "locations_of_concern_json": None,
     "in_wui_zone": None, "fire_station_distance_mi": None, "site_slope_building_deg": None,
     "site_slope_parcel_deg": None},
])
def test_default_profile_matches_legacy_export(tmp_path, legacy, overrides):
    objectid = app_module.DISPLAY_OBJECTID
    _seed_feature(legacy, objectid, FIXTURE_ATTRS)
    db.save_report(legacy, objectid, **_data("generated/", **overrides))

    expected = _legacy_export_html(tmp_path)
    actual = _version_html(dict(FIXTURE_ATTRS, OBJECTID=objectid),
                           _data("images/", **overrides), "default")
    assert "1234 FIXTURE RIDGE RD" in expected
    assert ("images/map.png" in expected) == (overrides.get("map_image_path", "") is not None)
    assert actual == expected


def test_default_profile_without_a_record_matches_legacy_export(tmp_path, legacy):
    db.save_report(legacy, app_module.DISPLAY_OBJECTID, **_data("generated/"))
    assert _version_html({}, _data("images/"), "default", lat=None) == _legacy_export_html(tmp_path)


@pytest.mark.parametrize("attrs", [
    {"risk_rate": "High", "recommendations": "Clear gutters.", "st_roof_intact": 0,
     "ac_slope_score": 3, "z1_mulch": 2, "score_z1": 4, "score_acc": 3, "assessor": "AB",
     "assess_date": 1700000000000},
    {},
])
def test_eagle_cove_profile_matches_script(attrs):
    full = {
        "BuildingID": "2-23", "ParcelID": "CEM-II-71-1AM",
        "UTAddPtID": "PARK CITY | 2691 EAGLE COVE DR", "ZipCode": "84060", "State": "UT", **attrs,
    }
    data = _data("images/")
    computed = {
        **{k: data[k] for k in ("parcel_acres", "building_sqft", "map_image_path",
                                "streetview_image_path", "streetview_status", "in_wui_zone",
                                "fire_station_distance_mi", "fire_station_name",
                                "site_slope_building_deg", "site_slope_parcel_deg")},
        "historical_fires": FIRES, "locations_of_concern": CONCERNS,
        "map_scale": report_render.mapping.scale_bar(LAT),
    }
    expected = ec_script.render_report_html("2-23", full, computed, "/unused")
    assert "2691 EAGLE COVE DR" in expected and "images/concern_1_2.jpg" in expected
    assert _version_html(full, data, "eagle_cove") == expected


# --- version_bundle ---------------------------------------------------------------------------

def _seed_version(path, root, objectid, attrs, *, profile=None, files=("map.png",), data=None):
    _seed_feature(path, objectid, attrs)
    report_id = db.create_report(path, objectid, profile=profile)
    rel = f"reports/{report_id}/v1"
    os.makedirs(os.path.join(root, rel, "images"))
    for name in files:
        with open(os.path.join(root, rel, "images", name), "wb") as f:
            f.write(b"V1-" + name.encode())
    db.save_report(path, objectid, **(data or _data("images/")), storage_path=rel)
    return report_id


def test_version_bundle_uses_the_snapshot_and_lists_files(tmp_path):
    path, root = str(tmp_path / "r.db"), str(tmp_path / "storage")
    db.init_db(path)
    report_id = _seed_version(path, root, 7, dict(FIXTURE_ATTRS, risk_rate="Moderate"),
                              files=("map.png", "streetview.jpg", "concern_1_1.jpg"))
    # The live feature changes after the version; the export keeps the version's snapshot.
    _seed_feature(path, 7, dict(FIXTURE_ATTRS, UTAddPtID="PARK CITY | 9 CHANGED RD"))

    bundle = report_render.version_bundle(path, root, report_id, 1)

    assert "1234 FIXTURE RIDGE RD" in bundle.html
    assert "9 CHANGED RD" not in bundle.html
    names = [arcname for arcname, _ in bundle.files]
    assert names[:3] == ["images/concern_1_1.jpg", "images/map.png", "images/streetview.jpg"]
    assert names[3:] == [f"images/{n}" for n in report_builder.REPORT_ASSET_FILENAMES]
    assert all(os.path.isfile(src) for _, src in bundle.files)


def test_version_bundle_falls_back_to_the_live_feature_without_a_snapshot(tmp_path):
    path, root = str(tmp_path / "r.db"), str(tmp_path / "storage")
    db.init_db(path)
    report_id = _seed_version(path, root, 7, FIXTURE_ATTRS)
    conn = db.get_connection(path)
    conn.execute("UPDATE report_versions SET source_attributes_json = NULL")
    conn.commit()
    conn.close()
    assert "1234 FIXTURE RIDGE RD" in report_render.version_bundle(path, root, report_id, 1).html


def test_version_bundle_uses_the_effective_profile(tmp_path):
    path, root = str(tmp_path / "r.db"), str(tmp_path / "storage")
    db.init_db(path)
    attrs = {"BuildingID": "2-1", "UTAddPtID": "PARK CITY | 1 EAGLE COVE DR", "st_roof_intact": 0}
    batch_id = db.create_batch(path, "EC", profile="eagle_cove")
    report_id = _seed_version(path, root, -1, attrs)
    conn = db.get_connection(path)
    conn.execute("UPDATE reports SET batch_id = ? WHERE id = ?", (batch_id, report_id))
    conn.commit()
    conn.close()
    data = _data("images/")
    assert report_render.version_bundle(path, root, report_id, 1).html == \
        _version_html(attrs, data, "eagle_cove", pdf_link=None)
    assert _version_html(attrs, data, "eagle_cove") != _version_html(attrs, data, "default")


def test_version_bundle_errors(tmp_path):
    path, root = str(tmp_path / "r.db"), str(tmp_path / "storage")
    db.init_db(path)
    report_id = _seed_version(path, root, 7, FIXTURE_ATTRS)
    with pytest.raises(report_render.NotFound):
        report_render.version_bundle(path, root, report_id, 2)
    db.save_report(path, 7, **_data("generated/"))  # legacy page: no storage_path
    with pytest.raises(report_render.NoFiles):
        report_render.version_bundle(path, root, report_id, 2)


def test_write_dir_and_zip_reference_only_bundled_files(tmp_path):
    import re
    import zipfile
    path, root = str(tmp_path / "r.db"), str(tmp_path / "storage")
    db.init_db(path)
    report_id = _seed_version(path, root, 7, FIXTURE_ATTRS,
                              files=("map.png", "streetview.jpg", "concern_1_1.jpg",
                                     "concern_1_2.jpg"))
    bundle = report_render.version_bundle(path, root, report_id, 1)

    html_path = report_render.write_dir(bundle, str(tmp_path / "out"))
    referenced = set(re.findall(r'(?:src|url\()=?"?(images/[^"\')]+)', bundle.html))
    assert referenced
    for ref in referenced:
        assert os.path.isfile(os.path.join(os.path.dirname(html_path), ref)), ref

    zpath = tmp_path / "b.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        report_render.write_zip(bundle, zf, "r")
    with zipfile.ZipFile(zpath) as zf:
        names = set(zf.namelist())
        assert zf.read("r/index.html").decode() == bundle.html
    assert {f"r/{ref}" for ref in referenced} <= names


def test_report_render_does_not_import_flask_app():
    code = "import report_render, sys; assert 'app' not in sys.modules and 'flask' not in sys.modules"
    subprocess.run([sys.executable, "-c", code], cwd=REPO, check=True)


def test_bundle_has_no_download_pdf_button_without_a_pdf():
    data = _data("images/")
    with_link = _version_html(FIXTURE_ATTRS, data, "default")
    without = _version_html(FIXTURE_ATTRS, data, "default", pdf_link=None)
    assert '<a class="ghost-button" href="report.pdf" download>Download PDF</a>' in with_link
    assert 'class="toolbar"' not in without
    assert without == with_link.replace(
        '\n    <div class="toolbar">\n      <a class="ghost-button" href="report.pdf" download>'
        'Download PDF</a>\n    </div>\n  ', '')
