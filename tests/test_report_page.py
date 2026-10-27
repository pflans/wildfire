"""The report page and the default-profile generation path, end to end: a regeneration job
through the worker (generation, report_builder, storage), then the page as report_render
renders and exports the stored version. External services are mocked."""
import json
import os
from unittest.mock import patch

import pytest

import db
import config
import generation
import geometry
import mapping
import report_builder
import report_render
from jobs_support import run

OBJECTID = 54023


@pytest.fixture(autouse=True)
def no_locations_of_concern(monkeypatch):
    """Keep generation offline: the real lookup fetches an ArcGIS token."""
    monkeypatch.setattr(
        generation.locations_of_concern, "fetch_locations_of_concern", lambda *args, **kwargs: ([], []),
    )


class Page:
    """The report for OBJECTID. generate() runs a regeneration job through the worker; html()
    renders the latest version (or the no-report page) the way the export does; bundle()
    writes the export of the latest version to a directory."""

    def __init__(self, path, root, tmp_path):
        self.path, self.root, self.tmp_path = path, root, tmp_path

    def _report_id(self):
        row = db.get_report(self.path, OBJECTID)
        if row is not None:
            return row["report_id"]
        conn = db.get_connection(self.path)
        try:
            found = conn.execute("SELECT id FROM reports WHERE objectid = ?", (OBJECTID,)).fetchone()
        finally:
            conn.close()
        return found[0] if found else db.create_report(self.path, OBJECTID)

    def generate(self):
        """Regenerate and return the finished job, with its result's notes as job["notes"]."""
        job = db.enqueue_regeneration(self.path, self._report_id())
        run(self.path, self.root)
        job = dict(db.get_job(self.path, job["id"]))
        result = (json.loads(job["progress_json"] or "{}") or {}).get("result") or {}
        job["notes"] = result.get("notes", [])
        return job

    def report(self):
        return db.get_report(self.path, OBJECTID)

    def image_path(self, name):
        latest = self.report()
        version = db.get_version(self.path, latest["report_id"], latest["version"])
        return os.path.join(self.root, version["storage_path"], "images", name)

    def html(self):
        rows = db.list_features(self.path, objectid=OBJECTID)
        attrs = json.loads(rows[0]["attributes"]) if rows else {}
        version = self.report()
        report = report_render.version_report_view(version) if version else None
        return report_render.render_html(report_render.build_context(
            attrs, report, lat=rows[0]["lat"] if rows else None))

    def bundle(self):
        """Export the latest version; returns the export directory."""
        version = self.report()
        bundle = report_render.version_bundle(
            self.path, self.root, version["report_id"], version["version"])
        dest = str(self.tmp_path / "export")
        report_render.write_dir(bundle, dest)
        return dest


@pytest.fixture
def page(tmp_path, monkeypatch):
    db_path = str(tmp_path / "report_page.db")
    root = tmp_path / "storage"
    root.mkdir()
    monkeypatch.setattr(config, "DATABASE", db_path)
    db.init_db(db_path)
    return Page(db_path, str(root), tmp_path)


def _full_attrs(**overrides):
    attrs = {
        "OBJECTID": OBJECTID,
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


def test_index_no_record_shows_empty_state(page):
    text = page.html()

    assert "No record synced yet" in text


def test_index_shows_header_from_record(page):
    _sync_display_record()

    text = page.html()

    assert "205 LOWER EVERGREEN DR" in text
    assert "UT" in text
    assert "84098" in text
    assert "SU-G-25" in text


def test_index_only_shows_the_display_objectid(page):
    db.upsert_features(
        config.DATABASE,
        "OBJECTID",
        [{"attributes": {"OBJECTID": 1, "UTAddPtID": "OTHER CITY | 1 OTHER ST"}, "geometry": {"x": 0.0, "y": 0.0}}],
        "2026-08-14T00:00:00",
    )
    _sync_display_record()

    text = page.html()

    assert "OTHER ST" not in text
    assert "205 LOWER EVERGREEN DR" in text


def test_index_shows_identification_table(page):
    _sync_display_record()

    text = page.html()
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


def test_index_omits_removed_sections(page):
    _sync_display_record()
    db.save_report(
        config.DATABASE, OBJECTID,
        parcel_acres=0.56, building_sqft=2781.6, map_image_path="generated/map.png",
        streetview_image_path=None, streetview_status="ZERO_RESULTS",
        generated_at="2026-10-01T00:00:00",
    )

    text = page.html()

    assert "Parcel &amp; footprint outline - Satellite" in text
    assert "Defensible Space Zones" not in text
    assert "Elevation &amp; terrain" not in text
    assert "Latitude / Longitude" not in text
    assert "Wind Exposure" not in text


def _save_map_report():
    db.save_report(
        config.DATABASE, OBJECTID,
        parcel_acres=0.56, building_sqft=2781.6, map_image_path="generated/map.png",
        streetview_image_path=None, streetview_status="ZERO_RESULTS",
        generated_at="2026-10-01T00:00:00",
    )


def test_index_reference_map_has_scale_bar_north_arrow_legend_and_logos(page):
    _sync_display_record(lat=40.7)
    _save_map_report()

    text = page.html()
    start = text.index('class="page reference-map-section"')
    map_html = text[start:text.index("</section>", start)]

    scale = mapping.scale_bar(40.7)
    assert f"calc(var(--map-width) * {scale['width_pct'] / 100:.4f})" in map_html
    assert ">100<" in map_html and ">50<" in map_html and "US Feet" in map_html
    assert 'class="north-arrow"' in map_html
    assert "Parcel Boundary" in map_html
    assert "Building Footprint" in map_html
    assert "wildwood_logo.png" in map_html
    assert "circle_logo.png" in map_html
    assert "205 LOWER EVERGREEN DR" in map_html


def test_index_uses_sample_report_static_text(page):
    _sync_display_record(_full_attrs(st_gutters=1))

    text = page.html()

    assert "Key Takeaway:" in text
    assert "Wildfire resilience begins at the structure and moves outward." in text
    assert "exhibits low wildfire ignition vulnerability based on observed site conditions" in text
    assert "wildland-urban interface environments such as Park City." in text
    assert "This property received an overall risk rating" not in text
    assert "risk-reduction guidance" in text
    # The Check List is page 12: cover, purpose, map, property info, results,
    # five findings pages, then the ignition page.
    assert "Review Home Hardening recommendations on page 12" in text


def test_index_shows_findings_and_scores_categories_in_order(page):
    _sync_display_record()

    text = page.html()
    section_start = text.index("Findings and Scores")

    assert "Site and Access" in text
    assert "Structural Hardening and Ember Resistance" in text
    assert "Zone 1" in text
    order = [
        text.index(label, section_start)
        for label in ["Site and Access", "Structural Hardening and Ember Resistance", "Zone 1", "Zone 2", "Zone 3"]
    ]
    assert order == sorted(order)


def test_index_shows_risk_summary_above_field_assessment_data(page):
    _sync_display_record()

    text = page.html()

    # Without an AI summary only the template's opening sentence shows (#171).
    assert "combustible bark mulch and landscaping vegetation" not in text
    assert "The home appears to be at" in text
    assert "Assessment Results" in text
    assert text.index("Assessment Results") < text.index("Findings and Scores")


def test_index_shows_assessment_results_score_breakdown(page):
    _sync_display_record()

    text = page.html()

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


def test_index_score_breakdown_rows_link_to_findings_and_scores_sections(page):
    _sync_display_record()

    text = page.html()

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


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_generate_report_full_success(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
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

    job = page.generate()

    assert job["status"] == "succeeded", job["error"]
    report = db.get_report(config.DATABASE, OBJECTID)
    assert report["parcel_acres"] == 0.56
    assert report["building_sqft"] == 2781.6
    assert report["streetview_status"] == "OK"
    with open(page.image_path("map.png"), "rb") as f:
        assert f.read() == b"fake-map-bytes"
    with open(page.image_path("streetview.jpg"), "rb") as f:
        assert f.read() == b"fake-streetview-bytes"
    assert sorted(os.listdir(os.path.dirname(page.image_path("map.png")))) == ["map.png", "streetview.jpg"]


@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_generate_report_no_record_synced_yet(mock_geometry, mock_mapping, mock_elevation, mock_streetview, page):
    job = page.generate()

    assert job["status"] == "failed"
    assert "No synced ArcGIS feature" in job["error"]
    assert db.get_report(config.DATABASE, OBJECTID) is None
    mock_geometry.find_containing_feature.assert_not_called()


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_generate_report_no_parcel_match_still_renders(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
    _sync_display_record()
    building = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = None
    mock_geometry.find_nearest_feature.return_value = None
    mock_geometry.find_nearest_feature_within.return_value = building
    mock_geometry.square_feet.return_value = 2781.6
    mock_geometry.features_within_bbox.return_value = []
    mock_geometry.polygons_sorted_by_distance_m.return_value = []
    mock_geometry.nearest_point_m.return_value = None
    mock_elevation.compute_site_slope_degrees.return_value = (6.0, 9.0)
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_mapping.scale_bar.return_value = {"length_ft": 50, "half_ft": 25, "width_pct": 40}
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True
    mock_arcgis_public.fetch_geojson_features_in_bbox.return_value = []
    mock_arcgis_public.fetch_point_features.return_value = []
    mock_arcgis_public.fetch_polygon_features_near.return_value = []

    job = page.generate()

    assert job["status"] == "succeeded", job["error"]
    assert "no parcel found" in job["notes"]
    report = page.report()
    assert report["parcel_acres"] is None and report["site_slope_parcel_deg"] is None
    assert report["building_sqft"] == 2781.6 and report["site_slope_building_deg"] == 6.0
    args, _ = mock_mapping.fetch_static_map_image.call_args
    assert args[:2] == (None, building["geometry"])
    text = page.html()
    assert "Not available" in text and "Slope Across Parcel" not in text
    assert "2782 sq ft" in text


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_generate_report_no_building_found_partial_success(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True

    page.generate()

    report = db.get_report(config.DATABASE, OBJECTID)
    assert report is not None
    assert report["parcel_acres"] == 0.56
    assert report["building_sqft"] is None
    mock_mapping.fetch_static_map_image.assert_called_once_with(
        parcel["geometry"], None, config.AZURE_MAPS_KEY,
        surrounding_parcel_geometries=[], locations_of_concern=[], point=(-111.6, 40.7),
        show_parcels=True, show_footprints=True, zoom=18,
    )


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_generate_report_streetview_not_found_partial_success(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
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

    page.generate()

    report = db.get_report(config.DATABASE, OBJECTID)
    assert report is not None
    assert report["streetview_image_path"] is None
    assert report["streetview_status"] == "ZERO_RESULTS"


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_generate_report_stores_wui_true_when_in_zone(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
    _sync_display_record(lat=40.7, lon=-111.6)
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True

    page.generate()

    report = db.get_report(config.DATABASE, OBJECTID)
    assert report["in_wui_zone"] == 1
    mock_arcgis_public.point_intersects_layer.assert_called_once_with(40.7, -111.6, config.WUI_LAYER_URL)


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_generate_report_stores_wui_false_when_not_in_zone(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = False

    page.generate()

    report = db.get_report(config.DATABASE, OBJECTID)
    assert report["in_wui_zone"] == 0


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_generate_report_wui_check_failure_is_soft_fail(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.side_effect = RuntimeError("boom")

    page.generate()

    report = db.get_report(config.DATABASE, OBJECTID)
    assert report is not None
    assert report["in_wui_zone"] is None
    assert report["parcel_acres"] == 0.56
    mock_mapping.fetch_static_map_image.assert_called_once()


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_generate_report_stores_fire_station_distance_when_found(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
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

    page.generate()

    report = db.get_report(config.DATABASE, OBJECTID)
    assert report["fire_station_distance_mi"] == pytest.approx(2.0, rel=0.01)
    assert report["fire_station_name"] == "Park City Fire District Station 34"
    mock_arcgis_public.fetch_point_features.assert_called_once_with(config.FIRE_STATIONS_LAYER_URL)


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_generate_report_fire_station_lookup_failure_is_soft_fail(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = False
    mock_arcgis_public.fetch_point_features.side_effect = RuntimeError("boom")

    page.generate()

    report = db.get_report(config.DATABASE, OBJECTID)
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
def footprint_client(page, tmp_path, monkeypatch):
    """Real geometry selection over a fake footprint service and a one-building local extract."""
    _sync_display_record()
    local_path = tmp_path / "footprints.geojson"
    local_path.write_text(json.dumps({"type": "FeatureCollection", "features": [LOCAL_EXTRACT_FOOTPRINT]}))
    monkeypatch.setattr(config, "BUILDING_FOOTPRINTS_PATH", str(local_path))
    with patch("generation.geometry.find_containing_feature", return_value=FOOTPRINT_TEST_PARCEL), \
            patch("generation.arcgis_public") as mock_arcgis_public, \
            patch("generation.mapping") as mock_mapping, \
            patch("generation.elevation"), \
            patch("generation.streetview") as mock_streetview:
        mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
        mock_streetview.fetch_streetview_image.return_value = (None, "ZERO_RESULTS")
        mock_arcgis_public.point_intersects_layer.return_value = True
        mock_arcgis_public.fetch_point_features.return_value = []
        mock_arcgis_public.fetch_polygon_features_near.return_value = []
        yield page, mock_arcgis_public, mock_mapping


def _map_building_geometry(mock_mapping):
    return mock_mapping.fetch_static_map_image.call_args.args[1]


def test_generate_report_uses_largest_service_footprint_on_parcel(footprint_client):
    page, mock_arcgis_public, mock_mapping = footprint_client
    small = _footprint("small", -111.6005, 40.7005, 0.0001)
    large = _footprint("large", -111.5995, 40.6995, 0.0003)
    larger_off_parcel = _footprint("off-parcel", -111.59, 40.71, 0.0005)
    mock_arcgis_public.fetch_geojson_features_in_bbox.return_value = [small, large, larger_off_parcel]

    job = page.generate()

    layer_url, bbox = mock_arcgis_public.fetch_geojson_features_in_bbox.call_args.args
    assert layer_url == config.BUILDING_FOOTPRINTS_LAYER_URL
    assert bbox == pytest.approx((-111.601, -111.599, 40.699, 40.701))
    assert _map_building_geometry(mock_mapping) == large["geometry"]
    assert not any("local extract" in note for note in job["notes"])
    assert "no building footprint found" not in job["notes"]
    report = db.get_report(config.DATABASE, OBJECTID)
    assert report["building_sqft"] == pytest.approx(
        geometry.square_feet(geometry.polygon_area_m2(large["geometry"]))
    )


def test_generate_report_falls_back_to_local_extract_when_service_has_no_building(footprint_client):
    page, mock_arcgis_public, mock_mapping = footprint_client
    mock_arcgis_public.fetch_geojson_features_in_bbox.return_value = [
        _footprint("off-parcel", -111.59, 40.71, 0.0005),
    ]

    job = page.generate()

    assert "building footprint from local extract" in job["notes"]
    assert _map_building_geometry(mock_mapping) == LOCAL_EXTRACT_FOOTPRINT["geometry"]
    assert db.get_report(config.DATABASE, OBJECTID)["building_sqft"] is not None


def test_generate_report_falls_back_to_local_extract_when_service_fails(footprint_client):
    page, mock_arcgis_public, mock_mapping = footprint_client
    mock_arcgis_public.fetch_geojson_features_in_bbox.side_effect = RuntimeError("service down")

    job = page.generate()

    assert job["status"] == "succeeded", job["error"]
    assert "building footprint service lookup failed: service down" in job["notes"]
    assert "building footprint from local extract" in job["notes"]
    assert _map_building_geometry(mock_mapping) == LOCAL_EXTRACT_FOOTPRINT["geometry"]
    assert db.get_report(config.DATABASE, OBJECTID)["building_sqft"] is not None


def test_generate_report_service_failure_and_no_local_footprint(footprint_client, tmp_path, monkeypatch):
    page, mock_arcgis_public, mock_mapping = footprint_client
    empty_path = tmp_path / "empty.geojson"
    empty_path.write_text(json.dumps({"type": "FeatureCollection", "features": []}))
    monkeypatch.setattr(config, "BUILDING_FOOTPRINTS_PATH", str(empty_path))
    mock_arcgis_public.fetch_geojson_features_in_bbox.side_effect = RuntimeError("service down")

    job = page.generate()

    assert "building footprint service lookup failed: service down" in job["notes"]
    assert "no building footprint found" in job["notes"]
    assert _map_building_geometry(mock_mapping) is None
    assert db.get_report(config.DATABASE, OBJECTID)["building_sqft"] is None


def test_fire_station_row_none_when_no_report():
    assert report_builder._fire_station_row(None) is None


def test_fire_station_row_none_when_distance_unknown():
    assert report_builder._fire_station_row({"fire_station_distance_mi": None, "fire_station_name": None}) is None


def test_fire_station_row_formats_distance_and_name():
    row = report_builder._fire_station_row({"fire_station_distance_mi": 2.001, "fire_station_name": "Station 34"})
    assert row["field"] == "Distance to Nearest Fire Station"
    assert row["value"] == "2.0 mi (Station 34)"
    assert row["is_text"] is True


def test_wui_zone_row_none_when_no_report():
    assert report_builder._wui_zone_row(None) is None


def test_wui_zone_row_none_when_unknown():
    assert report_builder._wui_zone_row({"in_wui_zone": None}) is None


def test_wui_zone_row_yes_when_true():
    row = report_builder._wui_zone_row({"in_wui_zone": 1})
    assert row == {"field": "High-Risk Wildland-Urban-Interface Zone", "value": "Yes", "is_text": True}


def test_wui_zone_row_no_when_false():
    row = report_builder._wui_zone_row({"in_wui_zone": 0})
    assert row["value"] == "No"


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_index_shows_wui_zone_yes_row(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True
    page.generate()

    text = page.html()

    assert "High-Risk Wildland-Urban-Interface Zone" in text
    assert "Yes" in text


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_index_shows_fire_station_distance_row(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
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
    page.generate()

    text = page.html()
    property_info_idx = text.index("Property Info")
    end_idx = text.index("</table>", property_info_idx)
    property_info_html = text[property_info_idx:end_idx]

    assert "Distance to Nearest Fire Station" in property_info_html
    assert "2.0 mi (Park City Fire District Station 34)" in property_info_html


def test_index_hides_wui_zone_row_when_no_report_yet(page):
    _sync_display_record()

    text = page.html()

    assert "High-Risk Wildland-Urban-Interface Zone" not in text


def test_index_shows_assessor_notes_when_present(page):
    _sync_display_record(_full_attrs(recommendations="Trim the large pine near the east wall."))

    text = page.html()

    assert "Trim the large pine near the east wall." in text


def test_index_lists_assessor_notes_one_per_line(page):
    notes = "Clean the gutters.\n\n- Repair the roof.\r\n• Screen the vents.  \n"
    _sync_display_record(_full_attrs(recommendations=notes))

    text = page.html()

    assert ("<li>Clean the gutters.</li>" in text and "<li>Repair the roof.</li>" in text
            and "<li>Screen the vents.</li>" in text)


def test_note_lines_drops_blank_lines_and_bullets():
    assert report_render.note_lines("a\n\n - b\n* c\n•  d") == ["a", "b", "c", "d"]
    assert report_render.note_lines(None) == []
    assert report_render.note_lines("   ") == []


def test_index_hides_assessor_notes_when_absent(page):
    _sync_display_record()

    text = page.html()

    assert "Assessor Notes" not in text


def test_historical_fire_rows_empty_when_no_report():
    assert report_builder._historical_fire_rows(None) == []


def test_historical_fire_rows_empty_when_no_fires():
    assert report_builder._historical_fire_rows({"historical_fires": []}) == []


def test_historical_fire_rows_formats_distance_name_year_acres():
    rows = report_builder._historical_fire_rows({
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
    rows = report_builder._historical_fire_rows({
        "historical_fires": [
            {"distance_mi": 0.0, "name": "Parleys Canyon Fire", "year": 2021, "acres": 8913.0},
        ],
    })
    assert rows[0]["distance"] == "In perimeter"


def test_historical_fire_rows_defaults_missing_year_and_acres_to_dash():
    rows = report_builder._historical_fire_rows({
        "historical_fires": [
            {"distance_mi": 4.2, "name": "Parleys Canyon Fire", "year": None, "acres": None},
        ],
    })
    assert rows[0]["year"] == "—"
    assert rows[0]["acres"] == "—"


def test_historical_fire_rows_returns_one_row_per_fire():
    rows = report_builder._historical_fire_rows({
        "historical_fires": [
            {"distance_mi": 1.6, "name": "Parleys", "year": 2001, "acres": 8913.0},
            {"distance_mi": 3.0, "name": "Iron Mine", "year": 1977, "acres": 109.33},
        ],
    })
    assert len(rows) == 2
    assert rows[0]["name"] == "Parleys"
    assert rows[1]["name"] == "Iron Mine"


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_generate_report_stores_historical_fires_json(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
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

    page.generate()

    report = db.get_report(config.DATABASE, OBJECTID)
    fires = json.loads(report["historical_fires_json"])
    assert len(fires) == 2
    assert fires[0]["name"] == "Parleys"
    assert fires[0]["distance_mi"] == pytest.approx(1.6, abs=0.01)
    assert fires[0]["acres"] == 8913.0
    assert fires[1]["name"] == "Iron Mine"
    args, kwargs = mock_arcgis_public.fetch_polygon_features_near.call_args
    assert args[0] == config.FIRE_PERIMETERS_LAYER_URL
    assert args[3] == report_builder.HISTORICAL_FIRE_SEARCH_RADIUS_MI * report_builder.METERS_PER_MILE
    assert "GIS_ACRES" in kwargs["out_fields"]


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_index_shows_historical_fire_activity_section(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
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
    page.generate()

    text = page.html()

    assert "Historical Fire Activity" in text
    assert "Fire Name" in text
    assert "Parleys" in text
    assert "2001" in text
    assert "1.6 mi" in text
    assert "8,913" in text


def test_index_hides_historical_fire_activity_section_when_no_report_yet(page):
    _sync_display_record()

    text = page.html()

    assert "Historical Fire Activity" not in text


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_index_hides_wui_zone_row_when_report_exists_but_wui_check_failed(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.side_effect = RuntimeError("boom")
    page.generate()

    text = page.html()

    assert "0.56" in text
    assert "High-Risk Wildland-Urban-Interface Zone" not in text


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_index_shows_generated_report(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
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
    page.generate()

    text = page.html()

    assert "0.56" in text
    assert "2782" in text
    assert "Feb 27, 2026" in text


def test_index_shows_no_report_yet_message(page):
    _sync_display_record()

    text = page.html()

    assert "No report generated yet" in text


def test_format_value_none_returns_dash():
    assert report_builder._format_value("comments", None) == "—"


def test_format_value_assess_date_formats_epoch_ms():
    assert report_builder._format_value("assess_date", 1772227981819) == "Feb 27, 2026"


def test_format_value_passthrough():
    assert report_builder._format_value("score_z1", 5) == 5


def test_build_header_view_splits_city_and_street():
    header = report_builder._build_header_view(_full_attrs())

    assert header["street"] == "205 LOWER EVERGREEN DR"
    assert header["city"] == "Park City"
    assert header["zip_code"] == "84098"
    assert header["state"] == "UT"
    assert header["parcel_id"] == "SU-G-25"
    assert header["assess_date"] == "Feb 27, 2026"


def test_build_identification_rows_includes_merged_zip_state():
    rows = report_builder._build_identification_rows(_full_attrs())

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
    groups = report_builder._build_assessment_groups(_full_attrs())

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
    assert zone_1["rubric"] == report_builder.SCORING_RUBRIC["Zone 1"]
    assert zone_1["total"]["value"] == 5

    comb_veg_row = next(r for r in zone_1["rows"] if r["field"] == "Combustible landscaping vegetation present")
    assert comb_veg_row["condition"] == "Y Moderate"
    assert comb_veg_row["value"] == 2

    assert "Remove or relocate flammable landscaping vegetation and replace with noncombustible ground cover or low growing, well spaced plants." in zone_1["recommendations"]

    anchors = [g["anchor"] for g in groups]
    assert anchors == ["site-and-access", "structural-hardening-and-ember-resistance", "zone-1", "zone-2", "zone-3"]


def test_build_score_breakdown_rows_link_to_matching_findings_and_scores_section():
    attrs = _full_attrs()
    breakdown = report_builder._build_score_breakdown(attrs, report_builder._total_score(attrs))

    by_field = {row["field"]: row for row in breakdown}
    assert by_field["Site and Access"]["href"] == "#site-and-access"
    assert by_field["Structural Hardening and Ember Resistance"]["href"] == "#structural-hardening-and-ember-resistance"
    assert by_field["Zone 1"]["href"] == "#zone-1"
    assert by_field["Zone 2"]["href"] == "#zone-2"
    assert by_field["Zone 3"]["href"] == "#zone-3"
    assert "href" not in by_field["Overall Ignition Vulnerability Rating"]


def test_item_condition_label_binary_field_has_no_severity_word():
    assert report_builder._item_condition_label("ac_encroach", 1) == "Y"
    assert report_builder._item_condition_label("ac_encroach", 0) == "N"


def test_item_condition_label_severity_field_shows_severity_word():
    assert report_builder._item_condition_label("z1_mulch", 1) == "Y Low"
    assert report_builder._item_condition_label("z1_mulch", 2) == "Y Moderate"
    assert report_builder._item_condition_label("z1_mulch", 3) == "Y High"
    assert report_builder._item_condition_label("z1_mulch", 0) == "N"


def test_item_condition_label_negative_value_is_n():
    assert report_builder._item_condition_label("st_roofgood", -2) == "N"


def test_field_label_uses_human_readable_name_when_known():
    assert report_builder._field_label("z1_mulch") == "Bark mulch or other combustible ground cover present (z1_mulch)"


def test_field_label_falls_back_to_raw_name_when_unknown():
    assert report_builder._field_label("GlobalID") == "GlobalID"


def test_field_label_omits_raw_name_when_include_raw_false():
    assert report_builder._field_label("z1_mulch", include_raw=False) == "Bark mulch or other combustible ground cover present"


def test_score_color_green_for_non_positive():
    assert report_builder._score_color(0) == "green"
    assert report_builder._score_color(-2) == "green"


def test_score_color_yellow_for_moderate():
    assert report_builder._score_color(1) == "yellow"
    assert report_builder._score_color(3) == "yellow"


def test_score_color_red_for_high():
    assert report_builder._score_color(4) == "red"
    assert report_builder._score_color(5) == "red"


def test_score_color_none_for_none():
    assert report_builder._score_color(None) is None


def test_field_row_includes_score_color_for_score_fields():
    row = report_builder._field_row("score_z1", {"score_z1": 5}, show_score=True)
    assert row["score_color"] == "red"


def test_field_row_no_score_color_when_show_score_not_requested():
    row = report_builder._field_row("z1_mulch", {"z1_mulch": 1})
    assert row["score_color"] is None


def test_field_row_shows_score_color_for_any_field_when_requested():
    row = report_builder._field_row("z1_mulch", {"z1_mulch": 1}, show_score=True)
    assert row["score_color"] == "yellow"


def test_field_row_show_score_ignores_non_numeric_values():
    row = report_builder._field_row("risk_rate", {"risk_rate": "Low"}, show_score=True)
    assert row["score_color"] is None
    assert row["score_label"] is None


def test_field_row_no_score_color_when_value_missing():
    row = report_builder._field_row("score_tot", {"score_tot": None})
    assert row["score_color"] is None


def test_score_label_low_for_non_positive():
    assert report_builder._score_label(0) == "Low"
    assert report_builder._score_label(-2) == "Low"


def test_score_label_medium_for_moderate():
    assert report_builder._score_label(1) == "Medium"
    assert report_builder._score_label(3) == "Medium"


def test_score_label_high_for_high():
    assert report_builder._score_label(4) == "High"
    assert report_builder._score_label(5) == "High"


def test_score_label_none_for_none():
    assert report_builder._score_label(None) is None


def test_field_row_includes_score_label_for_score_fields():
    row = report_builder._field_row("score_z1", {"score_z1": 5}, show_score=True)
    assert row["score_label"] == "High"


def test_field_row_no_score_label_when_show_score_not_requested():
    row = report_builder._field_row("z1_mulch", {"z1_mulch": 1})
    assert row["score_label"] is None


def test_field_row_shows_score_label_for_any_field_when_requested():
    row = report_builder._field_row("z1_mulch", {"z1_mulch": 1}, show_score=True)
    assert row["score_label"] == "Medium"


def test_index_shows_score_dot_for_high_scores(page):
    _sync_display_record()

    text = page.html()

    assert 'class="score-dot red"' in text


def test_index_shows_score_label_next_to_score(page):
    _sync_display_record()

    text = page.html()
    table_start = text.index("Findings and Scores")
    z1_idx = text.index("Zone 1", table_start)
    z2_idx = text.index("Zone 2", z1_idx)
    section_html = text[z1_idx:z2_idx]

    assert "High" in section_html


def test_index_findings_and_scores_zone_1_has_rubric_header_and_recommendations(page):
    _sync_display_record()

    text = page.html()
    section_start = text.index("Findings and Scores")
    zone_1_idx = text.index("Zone 1", section_start)
    zone_2_idx = text.index("Zone 2", zone_1_idx)
    zone_1_html = text[zone_1_idx:zone_2_idx]

    assert "contributes to risk but typically secondary" in zone_1_html
    assert "<th>ZONE 1 (0-5 ft) Immediate Ignition Zone</th>" in zone_1_html
    assert "<th>Y/N</th>" in zone_1_html
    assert "Recommendations:" in zone_1_html
    assert "Remove or relocate flammable landscaping vegetation" in zone_1_html


def test_index_findings_and_scores_omits_recommendations_box_when_nothing_triggered(page):
    _sync_display_record()

    text = page.html()
    section_start = text.index("Findings and Scores")
    structural_idx = text.index("Structural Hardening and Ember Resistance", section_start)
    zone_1_idx = text.index("Zone 1", structural_idx)
    structural_html = text[structural_idx:zone_1_idx]

    assert "Recommendations:" not in structural_html


def test_index_shows_severity_word_on_individual_finding_rows(page):
    _sync_display_record()

    text = page.html()
    row_idx = text.index("Combustible landscaping vegetation present")
    next_row_idx = text.index("<tr", row_idx)
    row_html = text[row_idx:next_row_idx]

    assert '<td class="condition">Y Moderate</td>' in row_html


def test_index_property_info_rows_have_no_score_dots(page):
    _sync_display_record()

    text = page.html()
    property_info_idx = text.index("Property Info")
    assessment_results_idx = text.index("Assessment Results")
    property_info_html = text[property_info_idx:assessment_results_idx]

    assert '<span class="score-dot' not in property_info_html


def test_index_shows_findings_and_scores_category_total_score(page):
    _sync_display_record()

    text = page.html()
    section_idx = text.index("Findings and Scores")
    site_access_idx = text.index("Site and Access", section_idx)
    total_idx = text.index("Total Score", site_access_idx)
    end_idx = text.index("</table>", total_idx)
    row_html = text[total_idx:end_idx]

    assert ">0<" in row_html


def test_field_row_risk_rate_is_right_aligned():
    row = report_builder._field_row("risk_rate", {"risk_rate": "Low"})
    assert row["is_text"] is False


def test_index_dots_render_in_their_own_column(page):
    _sync_display_record()

    text = page.html()

    assert '<td class="score-dot-cell">' in text


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_export_report_writes_standalone_html_with_both_images(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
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
    page.generate()

    export_dir = page.bundle()

    export_html_path = os.path.join(export_dir, "index.html")
    assert os.path.exists(export_html_path)
    with open(os.path.join(export_dir, "images", "map.png"), "rb") as f:
        assert f.read() == b"fake-map-bytes"
    with open(os.path.join(export_dir, "images", "streetview.jpg"), "rb") as f:
        assert f.read() == b"fake-streetview-bytes"

    exported = open(export_html_path, encoding="utf-8").read()
    assert "205 LOWER EVERGREEN DR" in exported
    assert "0.56" in exported
    assert "2782" in exported
    assert 'src="images/map.png"' in exported
    assert "/static/generated" not in exported


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_export_report_includes_historical_fire_activity_section(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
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
    page.generate()

    export_dir = page.bundle()

    exported = open(os.path.join(export_dir, "index.html"), encoding="utf-8").read()
    assert "Historical Fire Activity" in exported
    assert "Parleys" in exported


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_export_has_no_action_buttons(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True
    page.generate()
    export_dir = page.bundle()

    exported = open(os.path.join(export_dir, "index.html"), encoding="utf-8").read()

    assert 'class="toolbar"' not in exported  # the bundle ships no PDF to link to


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_export_report_only_map_image_when_streetview_failed(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (None, "ZERO_RESULTS")
    mock_arcgis_public.point_intersects_layer.return_value = True
    page.generate()

    export_dir = page.bundle()

    assert os.path.exists(os.path.join(export_dir, "images", "map.png"))
    assert not os.path.exists(os.path.join(export_dir, "images", "streetview.jpg"))
    exported = open(os.path.join(export_dir, "index.html"), encoding="utf-8").read()
    assert "No Street View imagery available" in exported


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_export_report_stale_generated_file_not_reused(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_arcgis_public.point_intersects_layer.return_value = True

    mock_streetview.fetch_streetview_image.return_value = (b"old-streetview-bytes", "OK")
    page.generate()

    mock_streetview.fetch_streetview_image.return_value = (None, "ZERO_RESULTS")
    page.generate()

    export_dir = page.bundle()

    assert not os.path.exists(os.path.join(export_dir, "images", "streetview.jpg"))
    exported = open(os.path.join(export_dir, "index.html"), encoding="utf-8").read()
    assert "images/streetview.jpg" not in exported


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_report_page_renders_with_data(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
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
    page.generate()

    text = page.html()

    assert "205 LOWER EVERGREEN DR" in text
    assert "0.56" in text
    assert "2782" in text
    assert 'src=\"images/map.png\"' in text

    map_heading_idx = text.index("Reference Map and Locations of Concern")
    map_image_idx = text.index('src=\"images/map.png\"')
    assert map_heading_idx < map_image_idx


def test_print_report_shows_logos_even_without_record(page):
    text = page.html()

    assert "images/circle_logo.png" in text
    assert "images/wildwood_logo.png" in text


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_print_report_cover_uses_streetview_as_main_image(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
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
    page.generate()

    text = page.html()

    cover_photo_idx = text.index('class="cover-photo"')
    purpose_idx = text.index("Purpose and Scope")
    streetview_idx = text.index('src=\"images/streetview.jpg\"')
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


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_print_report_shows_common_report_sections(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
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
    page.generate()

    text = page.html()

    assert "Purpose and Scope" in text
    assert "three distinct zones" in text
    assert "images/zones_diagram.png" in text
    assert "Understanding How Wildfires Ignite" in text
    assert "direct flame, ember intrusion" in text
    assert "images/wildfire_ignition_infographic.png" in text
    assert "Check List" in text
    assert "images/home_hardening_checklist.png" in text
    assert "Conclusion and Disclaimer" in text
    assert "does not totally eliminate wildfire risk" in text


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_export_report_copies_report_assets_with_relative_paths(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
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
    page.generate()

    export_dir = page.bundle()

    for filename in report_builder.REPORT_ASSET_FILENAMES:
        assert os.path.exists(os.path.join(export_dir, "images", filename))

    assert not os.path.exists(os.path.join(export_dir, "report.html"))

    exported = open(os.path.join(export_dir, "index.html"), encoding="utf-8").read()
    assert "images/circle_logo.png" in exported
    assert "images/zones_diagram.png" in exported
    assert "images/montserrat.woff2" in exported
    assert "images/nunito_sans.woff2" in exported
    assert "/static/report_assets" not in exported


def test_slope_rows_empty_when_no_report():
    assert report_builder._slope_rows(None) == []


def test_slope_rows_empty_when_both_values_missing():
    assert report_builder._slope_rows({
        "site_slope_building_deg": None, "site_slope_parcel_deg": None,
    }) == []


def test_slope_rows_formats_both_values():
    rows = report_builder._slope_rows({
        "site_slope_building_deg": 24.4, "site_slope_parcel_deg": 18.2,
    })
    assert rows == [
        {"field": "Slope at Structure", "value": "24°", "is_text": True},
        {"field": "Slope Across Parcel", "value": "18° avg", "is_text": True},
    ]


def test_slope_rows_omits_missing_building_value():
    rows = report_builder._slope_rows({
        "site_slope_building_deg": None, "site_slope_parcel_deg": 18.2,
    })
    assert rows == [{"field": "Slope Across Parcel", "value": "18° avg", "is_text": True}]


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_generate_report_stores_site_slope_degrees(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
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

    page.generate()

    report = db.get_report(config.DATABASE, OBJECTID)
    assert report["site_slope_building_deg"] == pytest.approx(24.4)
    assert report["site_slope_parcel_deg"] == pytest.approx(18.2)
    args, kwargs = mock_elevation.compute_site_slope_degrees.call_args
    assert args[0] == parcel["geometry"]
    assert args[1] == building["geometry"]
    assert args[2] == config.GPXZ_API_KEY
    assert kwargs["resolution_m"] == config.GPXZ_RESOLUTION_M
    assert kwargs["pad_m"] == config.GPXZ_PAD_M


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_index_shows_slope_rows(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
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
    page.generate()

    text = page.html()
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


def _generate_with_locations(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page, monkeypatch):
    monkeypatch.setattr(generation.locations_of_concern, "fetch_locations_of_concern", _fake_fetch_locations)
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_arcgis_public.point_intersects_layer.return_value = True
    mock_geometry.features_within_bbox.return_value = []
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (None, "ZERO_RESULTS")
    page.generate()


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_generate_report_stores_locations_of_concern(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page, monkeypatch):
    _generate_with_locations(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page, monkeypatch)

    report = db.get_report(config.DATABASE, OBJECTID)
    stored = json.loads(report["locations_of_concern_json"])
    assert [loc["label"] for loc in stored] == ["Polygon 1", "Marker 2"]
    assert "geometry" not in stored[0]
    _, kwargs = mock_mapping.fetch_static_map_image.call_args
    assert kwargs["locations_of_concern"] == _CONCERN_LOCATIONS


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_index_renders_locations_of_concern_section_and_photos(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page, monkeypatch):
    _generate_with_locations(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page, monkeypatch)

    text = page.html()

    assert "For polygons and markers on reference map (see page 3)" in text
    assert "Fuel type: Conifer. Standing dead" in text
    assert "Install 1/8-inch mesh" in text
    assert 'class="page concern-photos-section"' in text
    assert 'src=\"images/concern_2_1.jpg\"' in text
    concern_section = text.index('class="page locations-of-concern-section"')
    assert text.index("Findings and Scores</h2>") < concern_section < text.index('class="page education-section"')
    legend = text[text.index('class="map-legend"'):]
    for entry in ("Markers", "Polygons", "Parcel Boundary", "Surrounding Parcels", "Building Footprint"):
        assert entry in legend


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_index_omits_locations_of_concern_section_when_none(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = None
    mock_geometry.acres.return_value = 0.56
    mock_arcgis_public.point_intersects_layer.return_value = True
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_streetview.fetch_streetview_image.return_value = (None, "ZERO_RESULTS")
    page.generate()

    text = page.html()

    legend = text[text.index('class="map-legend"'):]
    legend = legend[:legend.index("</div>")]
    assert "Markers" not in legend and "Polygons" not in legend
    assert "Parcel Boundary" in legend
    assert 'class="page locations-of-concern-section"' not in text
    assert 'class="page concern-photos-section"' not in text


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_export_report_copies_location_of_concern_photos(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page, monkeypatch):
    _generate_with_locations(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page, monkeypatch)

    export_dir = page.bundle()

    with open(os.path.join(export_dir, "images", "concern_2_1.jpg"), "rb") as f:
        assert f.read() == b"marker-photo"
    exported = open(os.path.join(export_dir, "index.html"), encoding="utf-8").read()
    assert 'src="images/concern_2_1.jpg"' in exported
    assert "/static/generated" not in exported


def test_index_page_numbers_account_for_locations_of_concern_pages(page):
    _sync_display_record(_full_attrs(st_gutters=1))
    locations = [
        {"kind": "polygon", "number": 1, "label": "Polygon 1", "findings": "f", "recommendations": None,
         "photos": [f"concern_1_{i}.jpg" for i in range(1, 5)]},
        {"kind": "marker", "number": 2, "label": "Marker 2", "findings": "f", "recommendations": "r",
         "photos": ["concern_2_1.jpg"]},
    ]
    db.save_report(
        config.DATABASE, OBJECTID,
        parcel_acres=0.56, building_sqft=2781.6, map_image_path="generated/map.png",
        streetview_image_path=None, streetview_status="ZERO_RESULTS",
        generated_at="2026-10-01T00:00:00",
        locations_of_concern_json=json.dumps(locations),
    )

    text = page.html()

    # Cover, purpose, map, property info, results and five findings pages come first,
    # so the concern table is page 11 and its 5 photos fill pages 12-13 (4 per page).
    assert "See photos on page 12" in text
    assert text.count('class="page concern-photos-section"') == 2
    # Ignition page 14, then the Check List on 15.
    assert "Review Home Hardening recommendations on page 15" in text


@patch("generation.arcgis_public")
@patch("generation.streetview")
@patch("generation.elevation")
@patch("generation.mapping")
@patch("generation.geometry")
def test_two_generate_report_posts_create_versions_1_and_2_and_index_shows_version_2(
    mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, page,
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
    page.generate()
    mock_geometry.acres.return_value = 7.89
    page.generate()

    report = db.get_report(config.DATABASE, OBJECTID)
    assert report["version"] == 2
    assert report["parcel_acres"] == 7.89
    v1 = db.get_version(config.DATABASE, report["report_id"], 1)
    v2 = db.get_version(config.DATABASE, report["report_id"], 2)
    assert v1["parcel_acres"] == 0.56
    assert v2["parcel_acres"] == 7.89
    assert [v["version"] for v in db.list_versions(config.DATABASE, report["report_id"])] == [1, 2]

    text = page.html()
    assert "7.89 ac" in text
    assert "0.56 ac" not in text
