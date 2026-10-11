import json
import os
from unittest.mock import patch

import pytest

import app as app_module
from auth_support import signed_in_client
import config
import db
import geometry


@pytest.fixture(autouse=True)
def no_locations_of_concern(monkeypatch):
    """Keep generate-report tests offline: the real lookup fetches an ArcGIS token."""
    monkeypatch.setattr(
        app_module.locations_of_concern, "fetch_locations_of_concern", lambda *args, **kwargs: ([], []),
    )


@pytest.fixture(autouse=True)
def fake_pdf_export(monkeypatch):
    """Skip headless Chromium in app tests; record each print and write a stub PDF."""
    printed = []

    def html_file_to_pdf(html_path, pdf_path):
        printed.append(open(html_path, encoding="utf-8").read())
        with open(pdf_path, "wb") as f:
            f.write(b"%PDF-fake")

    monkeypatch.setattr(app_module.pdf_export, "html_file_to_pdf", html_file_to_pdf)
    return printed


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = str(tmp_path / "app_test.db")
    monkeypatch.setattr(config, "DATABASE", db_path)
    monkeypatch.setattr(app_module, "GENERATED_DIR", str(tmp_path / "generated"))
    monkeypatch.setattr(app_module, "EXPORT_DIR", str(tmp_path / "export"))
    db.init_db(db_path)
    return signed_in_client(app_module.app, role="editor")


def _full_attrs(**overrides):
    attrs = {
        "OBJECTID": app_module.DISPLAY_OBJECTID,
        "UTAddPtID": "PARK CITY | 205 LOWER EVERGREEN DR",
        "ZipCode": "84098",
        "State": "UT",
        "ParcelID": "SU-G-25",
        "assessor": "Al",
        "assess_date": 1772227981819,
        "comments": "NA",
        "z1_mulch": 1, "z1_comb_veg": 2, "z1_firewood": 0,
        "z1_meter_comb": 0, "z1_fence_att": 0, "z1_underdeck": 0,
        "z2_denseveg": 1, "z2_ladder": 0, "z2_crowns": 1,
        "z2_eavesveg": 0, "z2_firewood": 0, "z2_deadtrees": 1,
        "z3_contveg": 0, "z3_deadwoody": 0, "z3_stressed": 0,
        "st_gutters": 0, "st_roofgood": -2, "st_valleys": 0, "st_garagegap": 0,
        "st_wallstore": 0, "st_cushions": 0, "st_leafhome": 0, "st_openings": 0,
        "ac_encroach": 0, "ac_overhang": 0, "ac_address": 0,
        "score_z1": 5, "score_z2": 3, "score_z3": 0, "score_str": -2, "score_acc": 0,
        "score_tot": None, "auto_high": 0, "risk_rate": "Low",
        "GlobalID": "82330913-0073-4184-9470-a5df8d522341", "Status": None,
    }
    attrs.update(overrides)
    return attrs


def _sync_display_record(attrs=None, lat=40.7, lon=-111.6):
    db.upsert_features(
        config.DATABASE,
        "OBJECTID",
        [{"attributes": attrs or _full_attrs(), "geometry": {"x": lon, "y": lat}}],
        "2026-08-14T00:00:00",
    )


def test_index_no_record_shows_empty_state(client):
    resp = client.get("/")

    assert resp.status_code == 200
    assert b"No record synced yet" in resp.data
    assert b"Sync Now" in resp.data
    assert b"Generate Report" not in resp.data


def test_index_shows_header_from_record(client):
    _sync_display_record()

    resp = client.get("/")

    assert resp.status_code == 200
    assert b"205 LOWER EVERGREEN DR" in resp.data
    assert b"UT" in resp.data
    assert b"84098" in resp.data
    assert b"SU-G-25" in resp.data
    assert b"Sync Now" in resp.data
    assert b"Generate Report" in resp.data


def test_index_only_shows_the_display_objectid(client):
    db.upsert_features(
        config.DATABASE,
        "OBJECTID",
        [{"attributes": {"OBJECTID": 1, "UTAddPtID": "OTHER CITY | 1 OTHER ST"}, "geometry": {"x": 0.0, "y": 0.0}}],
        "2026-08-14T00:00:00",
    )
    _sync_display_record()

    resp = client.get("/")

    assert b"OTHER ST" not in resp.data
    assert b"205 LOWER EVERGREEN DR" in resp.data


def test_index_shows_identification_table(client):
    _sync_display_record()

    resp = client.get("/")
    text = resp.data.decode()
    property_info_idx = text.index("Property Info")
    end_idx = text.index("</table>", property_info_idx)
    property_info_html = text[property_info_idx:end_idx]

    assert "Object ID" not in property_info_html
    assert "Address" in property_info_html
    assert "(UTAddPtID)" not in property_info_html
    assert "Parcel ID" in property_info_html
    assert "(ParcelID)" not in property_info_html
    assert "Assessor" not in property_info_html
    assert "Assessment Date" not in property_info_html
    assert "Comments" in property_info_html


def test_index_omits_removed_sections(client):
    _sync_display_record()
    db.save_report(
        config.DATABASE, app_module.DISPLAY_OBJECTID,
        parcel_acres=0.56, building_sqft=2781.6, map_image_path="generated/map.png",
        streetview_image_path=None, streetview_status="ZERO_RESULTS",
        generated_at="2026-10-01T00:00:00",
    )

    text = client.get("/").get_data(as_text=True)

    assert "Parcel &amp; footprint outline - Satellite" in text
    assert "Defensible Space Zones" not in text
    assert "Elevation &amp; terrain" not in text
    assert "Latitude / Longitude" not in text
    assert "Wind Exposure" not in text


def _save_map_report():
    db.save_report(
        config.DATABASE, app_module.DISPLAY_OBJECTID,
        parcel_acres=0.56, building_sqft=2781.6, map_image_path="generated/map.png",
        streetview_image_path=None, streetview_status="ZERO_RESULTS",
        generated_at="2026-10-01T00:00:00",
    )


def test_index_reference_map_has_scale_bar_north_arrow_legend_and_logos(client):
    _sync_display_record(lat=40.7)
    _save_map_report()

    text = client.get("/").get_data(as_text=True)
    start = text.index('class="page reference-map-section"')
    map_html = text[start:text.index("</section>", start)]

    scale = app_module.mapping.scale_bar(40.7)
    assert f"calc(var(--map-width) * {scale['width_pct'] / 100:.4f})" in map_html
    assert ">100<" in map_html and ">50<" in map_html and "US Feet" in map_html
    assert 'class="north-arrow"' in map_html
    assert "Parcel Boundary" in map_html
    assert "Building Footprint" in map_html
    assert "wildwood_logo.png" in map_html
    assert "circle_logo.png" in map_html
    assert "205 LOWER EVERGREEN DR" in map_html


def test_index_uses_sample_report_static_text(client):
    _sync_display_record(_full_attrs(st_gutters=1))

    text = client.get("/").get_data(as_text=True)

    assert "Key Takeaway:" in text
    assert "Wildfire resilience begins at the structure and moves outward." in text
    assert "exhibits low wildfire ignition vulnerability based on observed site conditions" in text
    assert "wildland-urban interface environments such as Park City." in text
    assert "This property received an overall risk rating" not in text
    assert "risk-reduction guidance" in text
    # The Check List is page 12: cover, purpose, map, property info, results,
    # five findings pages, then the ignition page.
    assert "Review Home Hardening recommendations on page 12" in text


def test_index_shows_findings_and_scores_categories_in_order(client):
    _sync_display_record()

    resp = client.get("/")
    text = resp.data.decode()
    section_start = text.index("Findings and Scores")

    assert "Site and Access" in text
    assert "Structural Hardening and Ember Resistance" in text
    assert "Zone 1" in text
    order = [
        text.index(label, section_start)
        for label in ["Site and Access", "Structural Hardening and Ember Resistance", "Zone 1", "Zone 2", "Zone 3"]
    ]
    assert order == sorted(order)


def test_index_shows_risk_summary_above_field_assessment_data(client):
    _sync_display_record()

    resp = client.get("/")
    text = resp.data.decode()

    assert "combustible bark mulch and landscaping vegetation" in text
    assert "Assessment Results" in text
    assert text.index("Assessment Results") < text.index("Findings and Scores")


def test_index_shows_assessment_results_score_breakdown(client):
    _sync_display_record()

    resp = client.get("/")
    text = resp.data.decode()

    assessment_results_idx = text.index("Assessment Results")
    field_assessment_idx = text.index("Findings and Scores")
    section_html = text[assessment_results_idx:field_assessment_idx]

    assert "at <strong>Low risk</strong>" in section_html
    assert "overall ignition vulnerability rating of 6" in section_html
    assert "Site and Access" in section_html
    assert "Structural Hardening and Ember Resistance" in section_html
    assert "Zone 1" in section_html
    assert "Zone 2" in section_html
    assert "Zone 3" in section_html
    assert "Overall Ignition Vulnerability Rating" in section_html
    assert "TOTAL SCORE</strong> = Zone 1 + Zone 2 + Zone 3 + Structural + Access" in section_html
    assert "Low (0" in section_html
    assert "Moderate (15" in section_html

    rating_idx = section_html.index("Overall Ignition Vulnerability Rating")
    end_idx = section_html.index("</table>", rating_idx)
    rating_row_html = section_html[rating_idx:end_idx]
    assert '<span class="score-dot green"' in rating_row_html
    assert ">Low<" in rating_row_html
    assert "High (30+)" in section_html


def test_index_score_breakdown_rows_link_to_findings_and_scores_sections(client):
    _sync_display_record()

    resp = client.get("/")
    text = resp.data.decode()

    assert '<a href="#site-and-access">Site and Access</a>' in text
    assert '<a href="#structural-hardening-and-ember-resistance">Structural Hardening and Ember Resistance</a>' in text
    assert '<a href="#zone-1">Zone 1</a>' in text
    assert '<a href="#zone-2">Zone 2</a>' in text
    assert '<a href="#zone-3">Zone 3</a>' in text

    assert 'id="site-and-access"' in text
    assert 'id="zone-1"' in text
    assert 'id="zone-2"' in text
    assert 'id="zone-3"' in text
    assert 'id="structural-hardening-and-ember-resistance"' in text


@patch("app.arcgis_client.fetch_all_features")
@patch("app.arcgis_client.get_access_token")
def test_sync_success_flashes_message_and_upserts(mock_get_token, mock_fetch, client):
    mock_get_token.return_value = "fake-token"
    mock_fetch.return_value = {
        "objectIdFieldName": "OBJECTID",
        "features": [{"attributes": {"OBJECTID": 1}, "geometry": {"x": 1.0, "y": 2.0}}],
    }

    resp = client.post("/sync", follow_redirects=True)

    assert resp.status_code == 200
    assert b"Synced 1 records" in resp.data
    rows = db.list_features(config.DATABASE)
    assert len(rows) == 1
    mock_fetch.assert_called_once_with(
        "fake-token",
        config.ARCGIS_FEATURE_LAYER_URL,
        max_records=1,
        where=app_module.SYNC_WHERE_CLAUSE,
    )


@patch("app.arcgis_client.get_access_token")
def test_sync_failure_flashes_error_message(mock_get_token, client):
    mock_get_token.side_effect = RuntimeError("bad credentials")

    resp = client.post("/sync", follow_redirects=True)

    assert resp.status_code == 200
    assert b"Sync failed" in resp.data
    assert b"bad credentials" in resp.data


def test_info_route_reports_commit_and_deploy_time(client, monkeypatch):
    monkeypatch.setenv("GIT_SHA", "abc123")
    monkeypatch.setenv("DEPLOY_TIME", "2026-10-10T12:00:00Z")

    resp = client.get("/info")

    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "deployed commit: abc123" in body
    assert "deployed at: 2026-10-10T12:00:00Z" in body


def test_info_route_defaults_to_unknown(client, monkeypatch):
    monkeypatch.delenv("GIT_SHA", raising=False)
    monkeypatch.delenv("DEPLOY_TIME", raising=False)

    resp = client.get("/info")

    body = resp.get_data(as_text=True)
    assert "deployed commit: unknown" in body
    assert "deployed at: unknown" in body


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_generate_report_full_success(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = building
    mock_geometry.acres.return_value = 0.56
    mock_geometry.square_feet.return_value = 2781.6
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True

    resp = client.post("/generate-report", follow_redirects=True)

    assert resp.status_code == 200
    assert b"Report generated" in resp.data
    report = db.get_report(config.DATABASE, app_module.DISPLAY_OBJECTID)
    assert report["parcel_acres"] == 0.56
    assert report["building_sqft"] == 2781.6
    assert report["streetview_status"] == "OK"
    map_path = app_module.GENERATED_DIR + "/" + app_module.MAP_IMAGE_FILENAME
    with open(map_path, "rb") as f:
        assert f.read() == b"fake-map-bytes"
    streetview_path = app_module.GENERATED_DIR + "/" + app_module.STREETVIEW_IMAGE_FILENAME
    with open(streetview_path, "rb") as f:
        assert f.read() == b"fake-streetview-bytes"
    assert sorted(os.listdir(app_module.GENERATED_DIR)) == ["map.png", "streetview.jpg"]


@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_generate_report_no_record_synced_yet(mock_geometry, mock_mapping, mock_elevation, mock_streetview, client):
    resp = client.post("/generate-report", follow_redirects=True)

    assert resp.status_code == 200
    assert b"Sync a record first" in resp.data
    assert db.get_report(config.DATABASE, app_module.DISPLAY_OBJECTID) is None
    mock_geometry.find_containing_feature.assert_not_called()


@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_generate_report_no_parcel_match_aborts(mock_geometry, mock_mapping, mock_elevation, mock_streetview, client):
    _sync_display_record()
    mock_geometry.find_containing_feature.return_value = None
    mock_geometry.find_nearest_feature.return_value = None

    resp = client.post("/generate-report", follow_redirects=True)

    assert resp.status_code == 200
    assert b"parcel" in resp.data.lower()
    assert db.get_report(config.DATABASE, app_module.DISPLAY_OBJECTID) is None
    mock_mapping.fetch_static_map_image.assert_not_called()


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_generate_report_no_building_found_partial_success(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True

    resp = client.post("/generate-report", follow_redirects=True)

    assert resp.status_code == 200
    report = db.get_report(config.DATABASE, app_module.DISPLAY_OBJECTID)
    assert report is not None
    assert report["parcel_acres"] == 0.56
    assert report["building_sqft"] is None
    mock_mapping.fetch_static_map_image.assert_called_once_with(
        parcel["geometry"], None, config.AZURE_MAPS_KEY,
        surrounding_parcel_geometries=[], locations_of_concern=[],
    )


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_generate_report_streetview_not_found_partial_success(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = building
    mock_geometry.acres.return_value = 0.56
    mock_geometry.square_feet.return_value = 2781.6
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (None, "ZERO_RESULTS")
    mock_arcgis_public.point_intersects_layer.return_value = True

    resp = client.post("/generate-report", follow_redirects=True)

    assert resp.status_code == 200
    report = db.get_report(config.DATABASE, app_module.DISPLAY_OBJECTID)
    assert report is not None
    assert report["streetview_image_path"] is None
    assert report["streetview_status"] == "ZERO_RESULTS"


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_generate_report_stores_wui_true_when_in_zone(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record(lat=40.7, lon=-111.6)
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True

    client.post("/generate-report")

    report = db.get_report(config.DATABASE, app_module.DISPLAY_OBJECTID)
    assert report["in_wui_zone"] == 1
    mock_arcgis_public.point_intersects_layer.assert_called_once_with(40.7, -111.6, config.WUI_LAYER_URL)


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_generate_report_stores_wui_false_when_not_in_zone(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = False

    client.post("/generate-report")

    report = db.get_report(config.DATABASE, app_module.DISPLAY_OBJECTID)
    assert report["in_wui_zone"] == 0


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_generate_report_wui_check_failure_is_soft_fail(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.side_effect = RuntimeError("boom")

    resp = client.post("/generate-report", follow_redirects=True)

    assert resp.status_code == 200
    report = db.get_report(config.DATABASE, app_module.DISPLAY_OBJECTID)
    assert report is not None
    assert report["in_wui_zone"] is None
    assert report["parcel_acres"] == 0.56
    mock_mapping.fetch_static_map_image.assert_called_once()


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_generate_report_stores_fire_station_distance_when_found(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record(lat=40.7, lon=-111.6)
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = False
    mock_arcgis_public.fetch_point_features.return_value = [
        {"attributes": {"NAME": "Park City Fire District Station 34"}, "geometry": {"x": -111.61, "y": 40.701}},
    ]
    mock_geometry.nearest_point_m.return_value = (3218.7, "Park City Fire District Station 34")

    client.post("/generate-report")

    report = db.get_report(config.DATABASE, app_module.DISPLAY_OBJECTID)
    assert report["fire_station_distance_mi"] == pytest.approx(2.0, rel=0.01)
    assert report["fire_station_name"] == "Park City Fire District Station 34"
    mock_arcgis_public.fetch_point_features.assert_called_once_with(config.FIRE_STATIONS_LAYER_URL)


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_generate_report_fire_station_lookup_failure_is_soft_fail(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = False
    mock_arcgis_public.fetch_point_features.side_effect = RuntimeError("boom")

    resp = client.post("/generate-report", follow_redirects=True)

    assert resp.status_code == 200
    report = db.get_report(config.DATABASE, app_module.DISPLAY_OBJECTID)
    assert report is not None
    assert report["fire_station_distance_mi"] is None
    assert report["fire_station_name"] is None
    assert report["parcel_acres"] == 0.56


def _square_geometry(center_lon, center_lat, half_size_deg):
    return {"type": "Polygon", "coordinates": [[
        [center_lon - half_size_deg, center_lat - half_size_deg],
        [center_lon + half_size_deg, center_lat - half_size_deg],
        [center_lon + half_size_deg, center_lat + half_size_deg],
        [center_lon - half_size_deg, center_lat + half_size_deg],
        [center_lon - half_size_deg, center_lat - half_size_deg],
    ]]}


def _footprint(name, center_lon, center_lat, half_size_deg):
    return {"type": "Feature", "properties": {"name": name},
            "geometry": _square_geometry(center_lon, center_lat, half_size_deg)}


FOOTPRINT_TEST_PARCEL = {"properties": {}, "geometry": _square_geometry(-111.6, 40.7, 0.001)}
LOCAL_EXTRACT_FOOTPRINT = _footprint("local", -111.6, 40.7, 0.0001)


@pytest.fixture
def footprint_client(client, tmp_path, monkeypatch):
    """Real geometry selection over a fake footprint service and a one-building local extract."""
    _sync_display_record()
    local_path = tmp_path / "footprints.geojson"
    local_path.write_text(json.dumps({"type": "FeatureCollection", "features": [LOCAL_EXTRACT_FOOTPRINT]}))
    monkeypatch.setattr(config, "BUILDING_FOOTPRINTS_PATH", str(local_path))
    with patch("app.geometry.find_containing_feature", return_value=FOOTPRINT_TEST_PARCEL), \
            patch("app.arcgis_public") as mock_arcgis_public, \
            patch("app.mapping") as mock_mapping, \
            patch("app.elevation"), \
            patch("app.streetview") as mock_streetview:
        mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
        mock_streetview.fetch_streetview_image.return_value = (None, "ZERO_RESULTS")
        mock_arcgis_public.point_intersects_layer.return_value = True
        mock_arcgis_public.fetch_point_features.return_value = []
        mock_arcgis_public.fetch_polygon_features_near.return_value = []
        yield client, mock_arcgis_public, mock_mapping


def _map_building_geometry(mock_mapping):
    return mock_mapping.fetch_static_map_image.call_args.args[1]


def test_generate_report_uses_largest_service_footprint_on_parcel(footprint_client):
    client, mock_arcgis_public, mock_mapping = footprint_client
    small = _footprint("small", -111.6005, 40.7005, 0.0001)
    large = _footprint("large", -111.5995, 40.6995, 0.0003)
    larger_off_parcel = _footprint("off-parcel", -111.59, 40.71, 0.0005)
    mock_arcgis_public.fetch_geojson_features_in_bbox.return_value = [small, large, larger_off_parcel]

    resp = client.post("/generate-report", follow_redirects=True)

    assert resp.status_code == 200
    layer_url, bbox = mock_arcgis_public.fetch_geojson_features_in_bbox.call_args.args
    assert layer_url == config.BUILDING_FOOTPRINTS_LAYER_URL
    assert bbox == pytest.approx((-111.601, -111.599, 40.699, 40.701))
    assert _map_building_geometry(mock_mapping) == large["geometry"]
    assert b"local extract" not in resp.data
    assert b"no building footprint found" not in resp.data
    report = db.get_report(config.DATABASE, app_module.DISPLAY_OBJECTID)
    assert report["building_sqft"] == pytest.approx(
        geometry.square_feet(geometry.polygon_area_m2(large["geometry"]))
    )


def test_generate_report_falls_back_to_local_extract_when_service_has_no_building(footprint_client):
    client, mock_arcgis_public, mock_mapping = footprint_client
    mock_arcgis_public.fetch_geojson_features_in_bbox.return_value = [
        _footprint("off-parcel", -111.59, 40.71, 0.0005),
    ]

    resp = client.post("/generate-report", follow_redirects=True)

    assert b"building footprint from local extract" in resp.data
    assert _map_building_geometry(mock_mapping) == LOCAL_EXTRACT_FOOTPRINT["geometry"]
    assert db.get_report(config.DATABASE, app_module.DISPLAY_OBJECTID)["building_sqft"] is not None


def test_generate_report_falls_back_to_local_extract_when_service_fails(footprint_client):
    client, mock_arcgis_public, mock_mapping = footprint_client
    mock_arcgis_public.fetch_geojson_features_in_bbox.side_effect = RuntimeError("service down")

    resp = client.post("/generate-report", follow_redirects=True)

    assert resp.status_code == 200
    assert b"Report generated" in resp.data
    assert b"building footprint service lookup failed: service down" in resp.data
    assert b"building footprint from local extract" in resp.data
    assert _map_building_geometry(mock_mapping) == LOCAL_EXTRACT_FOOTPRINT["geometry"]
    assert db.get_report(config.DATABASE, app_module.DISPLAY_OBJECTID)["building_sqft"] is not None


def test_generate_report_service_failure_and_no_local_footprint(footprint_client, tmp_path, monkeypatch):
    client, mock_arcgis_public, mock_mapping = footprint_client
    empty_path = tmp_path / "empty.geojson"
    empty_path.write_text(json.dumps({"type": "FeatureCollection", "features": []}))
    monkeypatch.setattr(config, "BUILDING_FOOTPRINTS_PATH", str(empty_path))
    mock_arcgis_public.fetch_geojson_features_in_bbox.side_effect = RuntimeError("service down")

    resp = client.post("/generate-report", follow_redirects=True)

    assert b"building footprint service lookup failed: service down" in resp.data
    assert b"no building footprint found" in resp.data
    assert _map_building_geometry(mock_mapping) is None
    assert db.get_report(config.DATABASE, app_module.DISPLAY_OBJECTID)["building_sqft"] is None


def test_fire_station_row_none_when_no_report():
    assert app_module._fire_station_row(None) is None


def test_fire_station_row_none_when_distance_unknown():
    assert app_module._fire_station_row({"fire_station_distance_mi": None, "fire_station_name": None}) is None


def test_fire_station_row_formats_distance_and_name():
    row = app_module._fire_station_row({"fire_station_distance_mi": 2.001, "fire_station_name": "Station 34"})
    assert row["field"] == "Distance to Nearest Fire Station"
    assert row["value"] == "2.0 mi (Station 34)"
    assert row["is_text"] is True


def test_wui_zone_row_none_when_no_report():
    assert app_module._wui_zone_row(None) is None


def test_wui_zone_row_none_when_unknown():
    assert app_module._wui_zone_row({"in_wui_zone": None}) is None


def test_wui_zone_row_yes_when_true():
    row = app_module._wui_zone_row({"in_wui_zone": 1})
    assert row == {"field": "High-Risk Wildland-Urban-Interface Zone", "value": "Yes", "is_text": True}


def test_wui_zone_row_no_when_false():
    row = app_module._wui_zone_row({"in_wui_zone": 0})
    assert row["value"] == "No"


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_index_shows_wui_zone_yes_row(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True
    client.post("/generate-report")

    resp = client.get("/")

    assert b"High-Risk Wildland-Urban-Interface Zone" in resp.data
    assert b"Yes" in resp.data


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_index_shows_fire_station_distance_row(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = False
    mock_arcgis_public.fetch_point_features.return_value = [
        {"attributes": {"NAME": "Park City Fire District Station 34"}, "geometry": {"x": -111.61, "y": 40.701}},
    ]
    mock_geometry.nearest_point_m.return_value = (3218.7, "Park City Fire District Station 34")
    client.post("/generate-report")

    resp = client.get("/")
    text = resp.data.decode()
    property_info_idx = text.index("Property Info")
    end_idx = text.index("</table>", property_info_idx)
    property_info_html = text[property_info_idx:end_idx]

    assert "Distance to Nearest Fire Station" in property_info_html
    assert "2.0 mi (Park City Fire District Station 34)" in property_info_html


def test_index_hides_wui_zone_row_when_no_report_yet(client):
    _sync_display_record()

    resp = client.get("/")

    assert b"High-Risk Wildland-Urban-Interface Zone" not in resp.data


def test_index_shows_assessor_notes_when_present(client):
    _sync_display_record(_full_attrs(recommendations="Trim the large pine near the east wall."))

    resp = client.get("/")

    assert b"Trim the large pine near the east wall." in resp.data


def test_index_hides_assessor_notes_when_absent(client):
    _sync_display_record()

    resp = client.get("/")

    assert b"Assessor Notes" not in resp.data


def test_historical_fire_rows_empty_when_no_report():
    assert app_module._historical_fire_rows(None) == []


def test_historical_fire_rows_empty_when_no_fires():
    assert app_module._historical_fire_rows({"historical_fires": []}) == []


def test_historical_fire_rows_formats_distance_name_year_acres():
    rows = app_module._historical_fire_rows({
        "historical_fires": [
            {"distance_mi": 4.2, "name": "Parleys Canyon Fire", "year": 2021, "acres": 8913.0},
        ],
    })
    assert rows == [{
        "name": "Parleys Canyon Fire",
        "year": "2021",
        "distance": "4.2 mi",
        "acres": "8,913",
    }]


def test_historical_fire_rows_handles_point_inside_perimeter():
    rows = app_module._historical_fire_rows({
        "historical_fires": [
            {"distance_mi": 0.0, "name": "Parleys Canyon Fire", "year": 2021, "acres": 8913.0},
        ],
    })
    assert rows[0]["distance"] == "In perimeter"


def test_historical_fire_rows_defaults_missing_year_and_acres_to_dash():
    rows = app_module._historical_fire_rows({
        "historical_fires": [
            {"distance_mi": 4.2, "name": "Parleys Canyon Fire", "year": None, "acres": None},
        ],
    })
    assert rows[0]["year"] == "—"
    assert rows[0]["acres"] == "—"


def test_historical_fire_rows_returns_one_row_per_fire():
    rows = app_module._historical_fire_rows({
        "historical_fires": [
            {"distance_mi": 1.6, "name": "Parleys", "year": 2001, "acres": 8913.0},
            {"distance_mi": 3.0, "name": "Iron Mine", "year": 1977, "acres": 109.33},
        ],
    })
    assert len(rows) == 2
    assert rows[0]["name"] == "Parleys"
    assert rows[1]["name"] == "Iron Mine"


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_generate_report_stores_historical_fires_json(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = False
    mock_arcgis_public.fetch_polygon_features_near.return_value = [
        {"attributes": {"INCIDENT": "Parleys", "FIRE_YEAR_INT": 2001, "GIS_ACRES": 8913.0}, "geometry": {"rings": [[[0, 0]]]}},
        {"attributes": {"INCIDENT": "Iron Mine", "FIRE_YEAR_INT": 1977, "GIS_ACRES": 109.33}, "geometry": {"rings": [[[0, 0]]]}},
    ]
    mock_geometry.polygons_sorted_by_distance_m.return_value = [
        (2575.0, {"attributes": {"INCIDENT": "Parleys", "FIRE_YEAR_INT": 2001, "GIS_ACRES": 8913.0}}),
        (4828.0, {"attributes": {"INCIDENT": "Iron Mine", "FIRE_YEAR_INT": 1977, "GIS_ACRES": 109.33}}),
    ]

    client.post("/generate-report")

    report = db.get_report(config.DATABASE, app_module.DISPLAY_OBJECTID)
    fires = json.loads(report["historical_fires_json"])
    assert len(fires) == 2
    assert fires[0]["name"] == "Parleys"
    assert fires[0]["distance_mi"] == pytest.approx(1.6, abs=0.01)
    assert fires[0]["acres"] == 8913.0
    assert fires[1]["name"] == "Iron Mine"
    args, kwargs = mock_arcgis_public.fetch_polygon_features_near.call_args
    assert args[0] == config.FIRE_PERIMETERS_LAYER_URL
    assert args[3] == app_module.HISTORICAL_FIRE_SEARCH_RADIUS_MI * app_module.METERS_PER_MILE
    assert "GIS_ACRES" in kwargs["out_fields"]


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_index_shows_historical_fire_activity_section(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = False
    mock_arcgis_public.fetch_polygon_features_near.return_value = [
        {"attributes": {"INCIDENT": "Parleys", "FIRE_YEAR_INT": 2001, "GIS_ACRES": 8913.0}, "geometry": {"rings": [[[0, 0]]]}},
    ]
    mock_geometry.polygons_sorted_by_distance_m.return_value = [
        (2575.0, {"attributes": {"INCIDENT": "Parleys", "FIRE_YEAR_INT": 2001, "GIS_ACRES": 8913.0}}),
    ]
    client.post("/generate-report")

    resp = client.get("/")

    assert b"Historical Fire Activity" in resp.data
    assert b"Fire Name" in resp.data
    assert b"Parleys" in resp.data
    assert b"2001" in resp.data
    assert b"1.6 mi" in resp.data
    assert b"8,913" in resp.data


def test_index_hides_historical_fire_activity_section_when_no_report_yet(client):
    _sync_display_record()

    resp = client.get("/")

    assert b"Historical Fire Activity" not in resp.data


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_index_hides_wui_zone_row_when_report_exists_but_wui_check_failed(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.side_effect = RuntimeError("boom")
    client.post("/generate-report")

    resp = client.get("/")

    assert b"0.56" in resp.data
    assert b"High-Risk Wildland-Urban-Interface Zone" not in resp.data


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_index_shows_generated_report(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = building
    mock_geometry.acres.return_value = 0.56
    mock_geometry.square_feet.return_value = 2781.6
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True
    client.post("/generate-report")

    resp = client.get("/")

    assert b"0.56" in resp.data
    assert b"2782" in resp.data
    assert b"Feb 27, 2026" in resp.data


def test_index_shows_no_report_yet_message(client):
    _sync_display_record()

    resp = client.get("/")

    assert b"No report generated yet" in resp.data


def test_format_value_none_returns_dash():
    assert app_module._format_value("comments", None) == "—"


def test_format_value_assess_date_formats_epoch_ms():
    assert app_module._format_value("assess_date", 1772227981819) == "Feb 27, 2026"


def test_format_value_passthrough():
    assert app_module._format_value("score_z1", 5) == 5


def test_build_header_view_splits_city_and_street():
    header = app_module._build_header_view(_full_attrs())

    assert header["street"] == "205 LOWER EVERGREEN DR"
    assert header["city"] == "Park City"
    assert header["zip_code"] == "84098"
    assert header["state"] == "UT"
    assert header["parcel_id"] == "SU-G-25"
    assert header["assess_date"] == "Feb 27, 2026"


def test_build_identification_rows_includes_merged_zip_state():
    rows = app_module._build_identification_rows(_full_attrs())

    fields = [r["field"] for r in rows]
    assert fields == [
        "Address",
        "Parcel ID",
        "ZipCode / State",
        "Comments",
    ]
    zip_state_row = next(r for r in rows if r["field"] == "ZipCode / State")
    assert zip_state_row["value"] == "84098, UT"


def test_build_assessment_groups_has_a_table_per_category_with_its_own_total():
    groups = app_module._build_assessment_groups(_full_attrs())

    labels = [g["label"] for g in groups]
    assert labels == [
        "Site and Access",
        "Structural Hardening and Ember Resistance",
        "Zone 1",
        "Zone 2",
        "Zone 3",
    ]

    zone_1 = groups[2]
    assert zone_1["table_header"] == "ZONE 1 (0-5 ft) Immediate Ignition Zone"
    assert zone_1["rubric"] == app_module.SCORING_RUBRIC["Zone 1"]
    assert zone_1["total"]["value"] == 5

    comb_veg_row = next(r for r in zone_1["rows"] if r["field"] == "Combustible landscaping vegetation present")
    assert comb_veg_row["condition"] == "Y Moderate"
    assert comb_veg_row["value"] == 2

    assert "Remove or relocate flammable landscaping vegetation and replace with noncombustible ground cover or low growing, well spaced plants." in zone_1["recommendations"]

    anchors = [g["anchor"] for g in groups]
    assert anchors == ["site-and-access", "structural-hardening-and-ember-resistance", "zone-1", "zone-2", "zone-3"]


def test_build_score_breakdown_rows_link_to_matching_findings_and_scores_section():
    attrs = _full_attrs()
    breakdown = app_module._build_score_breakdown(attrs, app_module._total_score(attrs))

    by_field = {row["field"]: row for row in breakdown}
    assert by_field["Site and Access"]["href"] == "#site-and-access"
    assert by_field["Structural Hardening and Ember Resistance"]["href"] == "#structural-hardening-and-ember-resistance"
    assert by_field["Zone 1"]["href"] == "#zone-1"
    assert by_field["Zone 2"]["href"] == "#zone-2"
    assert by_field["Zone 3"]["href"] == "#zone-3"
    assert "href" not in by_field["Overall Ignition Vulnerability Rating"]


def test_item_condition_label_binary_field_has_no_severity_word():
    assert app_module._item_condition_label("ac_encroach", 1) == "Y"
    assert app_module._item_condition_label("ac_encroach", 0) == "N"


def test_item_condition_label_severity_field_shows_severity_word():
    assert app_module._item_condition_label("z1_mulch", 1) == "Y Low"
    assert app_module._item_condition_label("z1_mulch", 2) == "Y Moderate"
    assert app_module._item_condition_label("z1_mulch", 3) == "Y High"
    assert app_module._item_condition_label("z1_mulch", 0) == "N"


def test_item_condition_label_negative_value_is_n():
    assert app_module._item_condition_label("st_roofgood", -2) == "N"


def test_field_label_uses_human_readable_name_when_known():
    assert app_module._field_label("z1_mulch") == "Bark mulch or other combustible ground cover present (z1_mulch)"


def test_field_label_falls_back_to_raw_name_when_unknown():
    assert app_module._field_label("GlobalID") == "GlobalID"


def test_field_label_omits_raw_name_when_include_raw_false():
    assert app_module._field_label("z1_mulch", include_raw=False) == "Bark mulch or other combustible ground cover present"


def test_score_color_green_for_non_positive():
    assert app_module._score_color(0) == "green"
    assert app_module._score_color(-2) == "green"


def test_score_color_yellow_for_moderate():
    assert app_module._score_color(1) == "yellow"
    assert app_module._score_color(3) == "yellow"


def test_score_color_red_for_high():
    assert app_module._score_color(4) == "red"
    assert app_module._score_color(5) == "red"


def test_score_color_none_for_none():
    assert app_module._score_color(None) is None


def test_field_row_includes_score_color_for_score_fields():
    row = app_module._field_row("score_z1", {"score_z1": 5}, show_score=True)
    assert row["score_color"] == "red"


def test_field_row_no_score_color_when_show_score_not_requested():
    row = app_module._field_row("z1_mulch", {"z1_mulch": 1})
    assert row["score_color"] is None


def test_field_row_shows_score_color_for_any_field_when_requested():
    row = app_module._field_row("z1_mulch", {"z1_mulch": 1}, show_score=True)
    assert row["score_color"] == "yellow"


def test_field_row_show_score_ignores_non_numeric_values():
    row = app_module._field_row("risk_rate", {"risk_rate": "Low"}, show_score=True)
    assert row["score_color"] is None
    assert row["score_label"] is None


def test_field_row_no_score_color_when_value_missing():
    row = app_module._field_row("score_tot", {"score_tot": None})
    assert row["score_color"] is None


def test_score_label_low_for_non_positive():
    assert app_module._score_label(0) == "Low"
    assert app_module._score_label(-2) == "Low"


def test_score_label_medium_for_moderate():
    assert app_module._score_label(1) == "Medium"
    assert app_module._score_label(3) == "Medium"


def test_score_label_high_for_high():
    assert app_module._score_label(4) == "High"
    assert app_module._score_label(5) == "High"


def test_score_label_none_for_none():
    assert app_module._score_label(None) is None


def test_field_row_includes_score_label_for_score_fields():
    row = app_module._field_row("score_z1", {"score_z1": 5}, show_score=True)
    assert row["score_label"] == "High"


def test_field_row_no_score_label_when_show_score_not_requested():
    row = app_module._field_row("z1_mulch", {"z1_mulch": 1})
    assert row["score_label"] is None


def test_field_row_shows_score_label_for_any_field_when_requested():
    row = app_module._field_row("z1_mulch", {"z1_mulch": 1}, show_score=True)
    assert row["score_label"] == "Medium"


def test_index_shows_score_dot_for_high_scores(client):
    _sync_display_record()

    resp = client.get("/")

    assert b'class="score-dot red"' in resp.data


def test_index_shows_score_label_next_to_score(client):
    _sync_display_record()

    resp = client.get("/")
    text = resp.data.decode()
    table_start = text.index("Findings and Scores")
    z1_idx = text.index("Zone 1", table_start)
    z2_idx = text.index("Zone 2", z1_idx)
    section_html = text[z1_idx:z2_idx]

    assert "High" in section_html


def test_index_findings_and_scores_zone_1_has_rubric_header_and_recommendations(client):
    _sync_display_record()

    resp = client.get("/")
    text = resp.data.decode()
    section_start = text.index("Findings and Scores")
    zone_1_idx = text.index("Zone 1", section_start)
    zone_2_idx = text.index("Zone 2", zone_1_idx)
    zone_1_html = text[zone_1_idx:zone_2_idx]

    assert "contributes to risk but typically secondary" in zone_1_html
    assert "<th>ZONE 1 (0-5 ft) Immediate Ignition Zone</th>" in zone_1_html
    assert "<th>Y/N</th>" in zone_1_html
    assert "Recommendations:" in zone_1_html
    assert "Remove or relocate flammable landscaping vegetation" in zone_1_html


def test_index_findings_and_scores_omits_recommendations_box_when_nothing_triggered(client):
    _sync_display_record()

    resp = client.get("/")
    text = resp.data.decode()
    section_start = text.index("Findings and Scores")
    structural_idx = text.index("Structural Hardening and Ember Resistance", section_start)
    zone_1_idx = text.index("Zone 1", structural_idx)
    structural_html = text[structural_idx:zone_1_idx]

    assert "Recommendations:" not in structural_html


def test_index_shows_severity_word_on_individual_finding_rows(client):
    _sync_display_record()

    resp = client.get("/")
    text = resp.data.decode()
    row_idx = text.index("Combustible landscaping vegetation present")
    next_row_idx = text.index("<tr", row_idx)
    row_html = text[row_idx:next_row_idx]

    assert '<td class="condition">Y Moderate</td>' in row_html


def test_index_property_info_rows_have_no_score_dots(client):
    _sync_display_record()

    resp = client.get("/")
    text = resp.data.decode()
    property_info_idx = text.index("Property Info")
    assessment_results_idx = text.index("Assessment Results")
    property_info_html = text[property_info_idx:assessment_results_idx]

    assert '<span class="score-dot' not in property_info_html


def test_index_shows_findings_and_scores_category_total_score(client):
    _sync_display_record()

    resp = client.get("/")
    text = resp.data.decode()
    section_idx = text.index("Findings and Scores")
    site_access_idx = text.index("Site and Access", section_idx)
    total_idx = text.index("Total Score", site_access_idx)
    end_idx = text.index("</table>", total_idx)
    row_html = text[total_idx:end_idx]

    assert ">0<" in row_html


def test_field_row_risk_rate_is_right_aligned():
    row = app_module._field_row("risk_rate", {"risk_rate": "Low"})
    assert row["is_text"] is False


def test_index_dots_render_in_their_own_column(client):
    _sync_display_record()

    resp = client.get("/")

    assert b'<td class="score-dot-cell">' in resp.data


def test_export_report_no_report_yet_redirects_with_flash(client):
    _sync_display_record()

    resp = client.post("/export-report", follow_redirects=True)

    assert resp.status_code == 200
    assert b"Generate a report first" in resp.data
    assert not os.path.exists(os.path.join(app_module.EXPORT_DIR, "index.html"))


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_flash_message_not_baked_into_exported_html(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True

    client.post("/generate-report")
    client.post("/export-report")

    exported = open(os.path.join(app_module.EXPORT_DIR, "index.html"), encoding="utf-8").read()
    assert "class=\"flash\"" not in exported
    assert "Report generated" not in exported


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_export_report_writes_standalone_html_with_both_images(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = building
    mock_geometry.acres.return_value = 0.56
    mock_geometry.square_feet.return_value = 2781.6
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True
    client.post("/generate-report")

    resp = client.post("/export-report", follow_redirects=True)

    assert resp.status_code == 200
    export_html_path = os.path.join(app_module.EXPORT_DIR, "index.html")
    assert os.path.exists(export_html_path)
    with open(os.path.join(app_module.EXPORT_DIR, "images", "map.png"), "rb") as f:
        assert f.read() == b"fake-map-bytes"
    with open(os.path.join(app_module.EXPORT_DIR, "images", "streetview.jpg"), "rb") as f:
        assert f.read() == b"fake-streetview-bytes"

    exported = open(export_html_path, encoding="utf-8").read()
    assert "205 LOWER EVERGREEN DR" in exported
    assert "0.56" in exported
    assert "2782" in exported
    assert 'src="images/map.png"' in exported
    assert "/static/generated" not in exported


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_export_report_includes_historical_fire_activity_section(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = False
    mock_arcgis_public.fetch_polygon_features_near.return_value = [
        {"attributes": {"INCIDENT": "Parleys", "FIRE_YEAR_INT": 2001, "GIS_ACRES": 127.0}, "geometry": {"rings": [[[0, 0]]]}},
    ]
    mock_geometry.polygons_sorted_by_distance_m.return_value = [
        (2575.0, {"attributes": {"INCIDENT": "Parleys", "FIRE_YEAR_INT": 2001, "GIS_ACRES": 127.0}}),
    ]
    client.post("/generate-report")

    client.post("/export-report")

    exported = open(os.path.join(app_module.EXPORT_DIR, "index.html"), encoding="utf-8").read()
    assert "Historical Fire Activity" in exported
    assert "Parleys" in exported


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_export_report_omits_action_buttons(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True
    client.post("/generate-report")
    client.post("/export-report")

    exported = open(os.path.join(app_module.EXPORT_DIR, "index.html"), encoding="utf-8").read()

    assert "Sync Now" not in exported
    assert "Generate Report" not in exported
    assert "Export Report" not in exported
    assert 'href="report.pdf" download' in exported


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_index_shows_pdf_download_link_when_report_exists(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True
    client.post("/generate-report")

    resp = client.get("/")

    assert b'href="/report.pdf">Download PDF</a>' in resp.data
    assert b"window.print()" not in resp.data


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_export_report_only_map_image_when_streetview_failed(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (None, "ZERO_RESULTS")
    mock_arcgis_public.point_intersects_layer.return_value = True
    client.post("/generate-report")

    client.post("/export-report")

    assert os.path.exists(os.path.join(app_module.EXPORT_DIR, "images", "map.png"))
    assert not os.path.exists(os.path.join(app_module.EXPORT_DIR, "images", "streetview.jpg"))
    exported = open(os.path.join(app_module.EXPORT_DIR, "index.html"), encoding="utf-8").read()
    assert "No Street View imagery available" in exported


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_export_report_stale_generated_file_not_reused(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_arcgis_public.point_intersects_layer.return_value = True

    mock_streetview.fetch_streetview_image.return_value = (b"old-streetview-bytes", "OK")
    client.post("/generate-report")

    mock_streetview.fetch_streetview_image.return_value = (None, "ZERO_RESULTS")
    client.post("/generate-report")

    client.post("/export-report")

    assert not os.path.exists(os.path.join(app_module.EXPORT_DIR, "images", "streetview.jpg"))
    exported = open(os.path.join(app_module.EXPORT_DIR, "index.html"), encoding="utf-8").read()
    assert "images/streetview.jpg" not in exported


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_export_report_removes_stale_image_from_previous_export(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_arcgis_public.point_intersects_layer.return_value = True

    mock_streetview.fetch_streetview_image.return_value = (b"old-streetview-bytes", "OK")
    client.post("/generate-report")
    client.post("/export-report")
    assert os.path.exists(os.path.join(app_module.EXPORT_DIR, "images", "streetview.jpg"))

    mock_streetview.fetch_streetview_image.return_value = (None, "ZERO_RESULTS")
    client.post("/generate-report")
    client.post("/export-report")

    assert not os.path.exists(os.path.join(app_module.EXPORT_DIR, "images", "streetview.jpg"))


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_index_unaffected_after_export(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True
    client.post("/generate-report")
    client.post("/export-report")

    resp = client.get("/")

    assert b"Sync Now" in resp.data
    assert b"Generate Report" in resp.data
    assert b"Export Report" in resp.data
    assert b"/static/generated/map.png?t=" in resp.data
    assert b'src="images/map.png"' not in resp.data


def test_copy_report_images_does_not_mutate_input_dict(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "EXPORT_DIR", str(tmp_path / "export"))
    monkeypatch.setattr(app_module, "GENERATED_DIR", str(tmp_path / "generated"))
    os.makedirs(app_module.GENERATED_DIR)
    with open(os.path.join(app_module.GENERATED_DIR, "map.png"), "wb") as f:
        f.write(b"real-map-bytes")

    report = {
        "map_image_url": "/static/generated/map.png?t=x",
        "streetview_image_url": None,
        "parcel_acres": 0.56,
    }

    exported = app_module._copy_report_images(report, app_module.EXPORT_DIR)

    assert exported["map_image_url"] == "images/map.png"
    assert report["map_image_url"] == "/static/generated/map.png?t=x"


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_print_report_route_renders_with_data(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = building
    mock_geometry.acres.return_value = 0.56
    mock_geometry.square_feet.return_value = 2781.6
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True
    client.post("/generate-report")

    resp = client.get("/")

    assert resp.status_code == 200
    assert b"205 LOWER EVERGREEN DR" in resp.data
    assert b"0.56" in resp.data
    assert b"2782" in resp.data
    assert b"/static/generated/map.png?t=" in resp.data

    text = resp.data.decode()
    map_heading_idx = text.index("Reference Map and Locations of Concern")
    map_image_idx = text.index("/static/generated/map.png?t=")
    assert map_heading_idx < map_image_idx


def test_print_report_shows_logos_even_without_record(client):
    resp = client.get("/")

    assert resp.status_code == 200
    assert b"/static/report_assets/circle_logo.png" in resp.data
    assert b"/static/report_assets/wildwood_logo.png" in resp.data


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_print_report_cover_uses_streetview_as_main_image(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = building
    mock_geometry.acres.return_value = 0.56
    mock_geometry.square_feet.return_value = 2781.6
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True
    client.post("/generate-report")

    resp = client.get("/")
    text = resp.data.decode()

    cover_photo_idx = text.index('class="cover-photo"')
    purpose_idx = text.index("Purpose and Scope")
    streetview_idx = text.index("/static/generated/streetview.jpg?t=")
    assert cover_photo_idx < streetview_idx < purpose_idx

    assert "HAZARD RATING: 6" in text
    assert "(Low)" in text
    assert "Assessment Date : Feb 27, 2026" in text
    assert "Assessor: Al" in text
    assert "Prepared for" not in text
    assert "Prepared For" not in text

    assess_date_idx = text.index("Assessment Date : Feb 27, 2026")
    rule_idx = text.index('<hr class="rule">', assess_date_idx)
    prepared_by_idx = text.index("Prepared by:")
    assert assess_date_idx < rule_idx < prepared_by_idx < purpose_idx

    assert "Wildwood Risk Consulting LLC" in text
    assert "info@wildwoodrisk.com | 435-962-0318" in text
    assert "Circle Forestry &amp; Tree Care" in text
    assert "al@circle-forestry.com | 801-382-7619" in text


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_print_report_shows_common_report_sections(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = building
    mock_geometry.acres.return_value = 0.56
    mock_geometry.square_feet.return_value = 2781.6
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True
    client.post("/generate-report")

    resp = client.get("/")
    text = resp.data.decode()

    assert "Purpose and Scope" in text
    assert "three distinct zones" in text
    assert "/static/report_assets/zones_diagram.png" in text
    assert "Understanding How Wildfires Ignite" in text
    assert "direct flame, ember intrusion" in text
    assert "/static/report_assets/wildfire_ignition_infographic.png" in text
    assert "Check List" in text
    assert "/static/report_assets/home_hardening_checklist.png" in text
    assert "Conclusion and Disclaimer" in text
    assert "does not totally eliminate wildfire risk" in text


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_export_report_copies_report_assets_with_relative_paths(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = building
    mock_geometry.acres.return_value = 0.56
    mock_geometry.square_feet.return_value = 2781.6
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True
    client.post("/generate-report")

    client.post("/export-report")

    for filename in app_module.REPORT_ASSET_FILENAMES:
        assert os.path.exists(os.path.join(app_module.EXPORT_DIR, "images", filename))

    assert not os.path.exists(os.path.join(app_module.EXPORT_DIR, "report.html"))

    exported = open(os.path.join(app_module.EXPORT_DIR, "index.html"), encoding="utf-8").read()
    assert "images/circle_logo.png" in exported
    assert "images/zones_diagram.png" in exported
    assert "images/montserrat.woff2" in exported
    assert "images/nunito_sans.woff2" in exported
    assert "/static/report_assets" not in exported


def test_slope_rows_empty_when_no_report():
    assert app_module._slope_rows(None) == []


def test_slope_rows_empty_when_both_values_missing():
    assert app_module._slope_rows({
        "site_slope_building_deg": None, "site_slope_parcel_deg": None,
    }) == []


def test_slope_rows_formats_both_values():
    rows = app_module._slope_rows({
        "site_slope_building_deg": 24.4, "site_slope_parcel_deg": 18.2,
    })
    assert rows == [
        {"field": "Slope at Structure", "value": "24°", "is_text": True},
        {"field": "Slope Across Parcel", "value": "18° avg", "is_text": True},
    ]


def test_slope_rows_omits_missing_building_value():
    rows = app_module._slope_rows({
        "site_slope_building_deg": None, "site_slope_parcel_deg": 18.2,
    })
    assert rows == [{"field": "Slope Across Parcel", "value": "18° avg", "is_text": True}]


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_generate_report_stores_site_slope_degrees(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = building
    mock_geometry.acres.return_value = 0.56
    mock_geometry.square_feet.return_value = 2781.6
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_elevation.compute_site_slope_degrees.return_value = (24.4, 18.2)
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = False

    client.post("/generate-report")

    report = db.get_report(config.DATABASE, app_module.DISPLAY_OBJECTID)
    assert report["site_slope_building_deg"] == pytest.approx(24.4)
    assert report["site_slope_parcel_deg"] == pytest.approx(18.2)
    args, kwargs = mock_elevation.compute_site_slope_degrees.call_args
    assert args[0] == parcel["geometry"]
    assert args[1] == building["geometry"]
    assert args[2] == config.GPXZ_API_KEY
    assert kwargs["resolution_m"] == config.GPXZ_RESOLUTION_M
    assert kwargs["pad_m"] == config.GPXZ_PAD_M


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_index_shows_slope_rows(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = building
    mock_geometry.acres.return_value = 0.56
    mock_geometry.square_feet.return_value = 2781.6
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_elevation.compute_site_slope_degrees.return_value = (24.4, 18.2)
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = False
    client.post("/generate-report")

    resp = client.get("/")
    text = resp.data.decode()
    property_info_idx = text.index("Property Info")
    end_idx = text.index("</table>", property_info_idx)
    property_info_html = text[property_info_idx:end_idx]

    assert "Slope at Structure" in property_info_html
    assert "24°" in property_info_html
    assert "Slope Across Parcel" in property_info_html
    assert "18° avg" in property_info_html


_CONCERN_LOCATIONS = [
    {"kind": "polygon", "number": 1, "label": "Polygon 1", "findings": "Fuel type: Conifer. Standing dead",
     "recommendations": None, "photos": [], "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}},
    {"kind": "marker", "number": 2, "label": "Marker 2", "findings": "Vent lacks ember screen",
     "recommendations": "Install 1/8-inch mesh", "photos": ["concern_2_1.jpg"],
     "geometry": {"type": "Point", "coordinates": [0, 0]}},
]


def _fake_fetch_locations(parcel_geometry, image_dir):
    with open(os.path.join(image_dir, "concern_2_1.jpg"), "wb") as f:
        f.write(b"marker-photo")
    return _CONCERN_LOCATIONS, []


def _generate_with_locations(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client, monkeypatch):
    monkeypatch.setattr(app_module.locations_of_concern, "fetch_locations_of_concern", _fake_fetch_locations)
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_arcgis_public.point_intersects_layer.return_value = True
    mock_geometry.features_within_bbox.return_value = []
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (None, "ZERO_RESULTS")
    client.post("/generate-report")


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_generate_report_stores_locations_of_concern(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client, monkeypatch):
    _generate_with_locations(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client, monkeypatch)

    report = db.get_report(config.DATABASE, app_module.DISPLAY_OBJECTID)
    stored = json.loads(report["locations_of_concern_json"])
    assert [loc["label"] for loc in stored] == ["Polygon 1", "Marker 2"]
    assert "geometry" not in stored[0]
    _, kwargs = mock_mapping.fetch_static_map_image.call_args
    assert kwargs["locations_of_concern"] == _CONCERN_LOCATIONS


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_index_renders_locations_of_concern_section_and_photos(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client, monkeypatch):
    _generate_with_locations(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client, monkeypatch)

    text = client.get("/").data.decode()

    assert "For polygons and markers on reference map (see page 3)" in text
    assert "Fuel type: Conifer. Standing dead" in text
    assert "Install 1/8-inch mesh" in text
    assert 'class="page concern-photos-section"' in text
    assert "/static/generated/concern_2_1.jpg?t=" in text
    concern_section = text.index('class="page locations-of-concern-section"')
    assert text.index("Findings and Scores</h2>") < concern_section < text.index('class="page education-section"')
    legend = text[text.index('class="map-legend"'):]
    for entry in ("Markers", "Polygons", "Parcel Boundary", "Surrounding Parcels", "Building Footprint"):
        assert entry in legend


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_index_omits_locations_of_concern_section_when_none(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_arcgis_public.point_intersects_layer.return_value = True
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (None, "ZERO_RESULTS")
    client.post("/generate-report")

    text = client.get("/").data.decode()

    assert 'class="map-legend"' in text
    assert 'class="page locations-of-concern-section"' not in text
    assert 'class="page concern-photos-section"' not in text


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_export_report_copies_location_of_concern_photos(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client, monkeypatch):
    _generate_with_locations(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client, monkeypatch)
    os.makedirs(os.path.join(app_module.EXPORT_DIR, "images"), exist_ok=True)
    stale = os.path.join(app_module.EXPORT_DIR, "images", "concern_9_1.jpg")
    with open(stale, "wb") as f:
        f.write(b"old")

    client.post("/export-report")

    with open(os.path.join(app_module.EXPORT_DIR, "images", "concern_2_1.jpg"), "rb") as f:
        assert f.read() == b"marker-photo"
    assert not os.path.exists(stale)
    exported = open(os.path.join(app_module.EXPORT_DIR, "index.html"), encoding="utf-8").read()
    assert 'src="images/concern_2_1.jpg"' in exported
    assert "/static/generated" not in exported


def test_index_page_numbers_account_for_locations_of_concern_pages(client):
    _sync_display_record(_full_attrs(st_gutters=1))
    locations = [
        {"kind": "polygon", "number": 1, "label": "Polygon 1", "findings": "f", "recommendations": None,
         "photos": [f"concern_1_{i}.jpg" for i in range(1, 5)]},
        {"kind": "marker", "number": 2, "label": "Marker 2", "findings": "f", "recommendations": "r",
         "photos": ["concern_2_1.jpg"]},
    ]
    db.save_report(
        config.DATABASE, app_module.DISPLAY_OBJECTID,
        parcel_acres=0.56, building_sqft=2781.6, map_image_path="generated/map.png",
        streetview_image_path=None, streetview_status="ZERO_RESULTS",
        generated_at="2026-10-01T00:00:00",
        locations_of_concern_json=json.dumps(locations),
    )

    text = client.get("/").get_data(as_text=True)

    # Cover, purpose, map, property info, results and five findings pages come first,
    # so the concern table is page 11 and its 5 photos fill pages 12-13 (4 per page).
    assert "See photos on page 12" in text
    assert text.count('class="page concern-photos-section"') == 2
    # Ignition page 14, then the Check List on 15.
    assert "Review Home Hardening recommendations on page 15" in text


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_two_generate_report_posts_create_versions_1_and_2_and_index_shows_version_2(
    mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client,
):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.square_feet.return_value = 0
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = False
    mock_arcgis_public.fetch_point_features.return_value = []

    mock_geometry.acres.return_value = 0.56
    client.post("/generate-report")
    mock_geometry.acres.return_value = 7.89
    client.post("/generate-report")

    report = db.get_report(config.DATABASE, app_module.DISPLAY_OBJECTID)
    assert report["version"] == 2
    assert report["parcel_acres"] == 7.89
    v1 = db.get_version(config.DATABASE, report["report_id"], 1)
    v2 = db.get_version(config.DATABASE, report["report_id"], 2)
    assert v1["parcel_acres"] == 0.56
    assert v2["parcel_acres"] == 7.89
    assert [v["version"] for v in db.list_versions(config.DATABASE, report["report_id"])] == [1, 2]

    text = client.get("/").get_data(as_text=True)
    assert "7.89 ac" in text
    assert "0.56 ac" not in text


def _generate_display_report(client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    with patch("app.arcgis_public") as mock_arcgis_public, patch("app.streetview") as mock_streetview, \
            patch("app.elevation"), patch("app.mapping") as mock_mapping, patch("app.geometry") as mock_geometry:
        mock_geometry.find_containing_feature.return_value = parcel
        mock_geometry.find_largest_feature_within.return_value = None
        mock_geometry.acres.return_value = 0.56
        mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
        mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
        mock_arcgis_public.point_intersects_layer.return_value = True
        client.post("/generate-report")


def test_export_report_writes_pdf_printed_from_exported_html(client, fake_pdf_export):
    _generate_display_report(client)

    resp = client.post("/export-report", follow_redirects=True)

    assert b"Exported report and PDF" in resp.data
    with open(os.path.join(app_module.EXPORT_DIR, "report.pdf"), "rb") as f:
        assert f.read() == b"%PDF-fake"
    exported = open(os.path.join(app_module.EXPORT_DIR, "index.html"), encoding="utf-8").read()
    assert fake_pdf_export == [exported]


def test_export_report_keeps_html_when_pdf_fails(client, monkeypatch):
    _generate_display_report(client)

    def failing_pdf(html_path, pdf_path):
        raise RuntimeError("chromium missing")

    monkeypatch.setattr(app_module.pdf_export, "html_file_to_pdf", failing_pdf)

    resp = client.post("/export-report", follow_redirects=True)

    assert b"PDF failed: chromium missing" in resp.data
    assert os.path.exists(os.path.join(app_module.EXPORT_DIR, "index.html"))
    assert not os.path.exists(os.path.join(app_module.EXPORT_DIR, "report.pdf"))


def test_report_pdf_downloads_pdf_printed_from_export_html(client, fake_pdf_export):
    _generate_display_report(client)

    resp = client.get("/report.pdf")

    assert resp.status_code == 200
    assert resp.mimetype == "application/pdf"
    assert resp.data == b"%PDF-fake"
    assert f"wildfire-report-{app_module.DISPLAY_OBJECTID}.pdf" in resp.headers["Content-Disposition"]
    assert len(fake_pdf_export) == 1
    assert 'src="images/map.png"' in fake_pdf_export[0]
    assert "/static/generated" not in fake_pdf_export[0]
    assert not os.path.exists(os.path.join(app_module.EXPORT_DIR, "index.html"))


def test_report_pdf_without_report_redirects_with_flash(client):
    _sync_display_record()

    resp = client.get("/report.pdf", follow_redirects=True)

    assert b"Generate a report first" in resp.data
