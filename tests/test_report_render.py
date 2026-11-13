"""report_render (#11, D6): the version template context and the version bundle."""
import json
import os
import subprocess
import sys

import pytest

import db
import locations_of_concern
import report_builder
import report_fields
import report_render
from scripts.generate_fixture_report import ATTRIBUTES as FIXTURE_ATTRS

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAT, LON = 40.6612, -111.5208
FIRES = [{"distance_mi": 1.4, "name": "Fixture Canyon", "year": 2018, "acres": 412.5},
         {"distance_mi": 3.9, "name": None, "year": None, "acres": None}]
CONCERNS = [
    {"kind": "polygon", "number": 1, "label": "A", "fuel_type": "GO", "findings": "Dense oak brush.",
     "recommendations": None, "photos": ["concern_1_1.jpg", "concern_1_2.jpg"]},
    {"kind": "marker", "number": 2, "label": "1", "findings": None, "recommendations": "Move firewood.",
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


def _seed_feature(path, objectid, attrs, lat=LAT, lon=LON):
    db.upsert_features(path, "OBJECTID", [{"attributes": {**attrs, "OBJECTID": objectid},
                                           "geometry": {"x": lon, "y": lat}}],
                       "2026-10-01T00:00:00+00:00")


def _version_html(attrs, data, profile, lat=LAT, pdf_link="report.pdf"):
    return report_render.render_html(report_render.build_context(
        attrs, report_render.version_report_view(data), profile, lat, pdf_link=pdf_link))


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
    project_id = db.create_project(path, "EC", profile="eagle_cove")
    report_id = _seed_version(path, root, -1, attrs)
    conn = db.get_connection(path)
    conn.execute("UPDATE reports SET project_id = ? WHERE id = ?", (project_id, report_id))
    conn.commit()
    conn.close()
    data = _data("images/")
    assert report_render.version_bundle(path, root, report_id, 1).html == \
        _version_html(attrs, data, "eagle_cove", pdf_link=None)
    assert _version_html(attrs, data, "eagle_cove") != _version_html(attrs, data, "default")


def test_version_bundle_renders_the_project_template(tmp_path):
    path, root = str(tmp_path / "r.db"), str(tmp_path / "storage")
    db.init_db(path)
    project_id = db.create_project(path, "Lots", template="vacant_land")
    db.update_project(path, project_id, {"prepared_for": "Deer Crest Master Association"})
    report_id = _seed_version(path, root, 7, FIXTURE_ATTRS)
    conn = db.get_connection(path)
    conn.execute("UPDATE reports SET project_id = ? WHERE id = ?", (project_id, report_id))
    conn.commit()
    conn.close()

    html = report_render.version_bundle(path, root, report_id, 1).html

    assert "Vacant Land<br>Wildfire Risk Assessment" in html
    assert "<strong>Prepared for:</strong><br>Deer Crest Master Association" in html
    # The three report pages and a page of polygon and marker photos.
    assert html.count('class="page ') == 4
    assert "Site Conditions and Mitigation Recommendations" in html
    # Findings from the locations of concern, leaving out blanks; Recommendations default to
    # the polygon's fuel type recommendation and the marker recommendations.
    assert "<strong>A</strong> &ndash; Dense oak brush." in html
    assert "&ndash; —" not in html
    assert ">A \u2013 Selectively thin the Gambel oak to create openings" in html
    assert ">1 \u2013 Move firewood.</p>" in html
    assert "Property Owner:" not in html and "Existing Lot Conditions" not in html
    for home_only in ("HAZARD RATING:", "Assessment Results</h2>", "Check List</h2>",
                      "</span>Building Footprint"):
        assert home_only not in html


def test_polygon_recommendation_from_its_fuel_type():
    report = report_render.version_report_view(_data("images/"))
    assert report["locations_of_concern"][0]["recommendations"] == (
        locations_of_concern.POLYGON_RECOMMENDATIONS["GO"])
    html = report_render.render_html(report_render.build_context(FIXTURE_ATTRS, report))
    assert f"<td>{locations_of_concern.POLYGON_RECOMMENDATIONS['GO']}</td>" in html
    assert "<td>Move firewood.</td>" in html


def _lot_html(overrides):
    attrs, report = report_fields.apply(
        overrides, FIXTURE_ATTRS, report_render.version_report_view(_data("images/")))
    return report_render.render_html(report_render.build_context(attrs, report), "vacant_land")


def test_vacant_land_renders_the_edited_texts():
    html = _lot_html({
        "property_owner": "Inskeep Family LLC",
        "lot_conditions": "Dense oak.\n\nAn access road breaks the fuel.",
        "lot_recommendations": "Polygon 1 \u2013 Thin the oak.\n\nKeep the road clear.",
    })
    assert "<strong>Property Owner:</strong><br>Inskeep Family LLC" in html
    assert "Existing Lot Conditions</h3>" in html
    assert ">Dense oak.</p>" in html and ">An access road breaks the fuel.</p>" in html
    assert "<strong>Polygon 1</strong> &ndash; Thin the oak.</p>" in html
    assert ">Keep the road clear.</p>" in html
    assert "Move firewood." not in html
    assert "Prepared for:" not in html
    # An emptied Recommendations text hides the section.
    assert "Recommendations</h3>" not in _lot_html({"lot_recommendations": ""})


def test_vacant_land_owner_from_the_county_unless_edited():
    def html(overrides):
        attrs, report = report_fields.apply(overrides, FIXTURE_ATTRS, report_render.version_report_view(
            _data("images/", property_owner="STOUT PAUL DOUGLAS")))
        return report_render.render_html(report_render.build_context(attrs, report), "vacant_land")

    assert "<strong>Property Owner:</strong><br>STOUT PAUL DOUGLAS" in html({})
    edited = html({"property_owner": "Stout Family Trust"})
    assert "Stout Family Trust" in edited and "STOUT PAUL DOUGLAS" not in edited


GENERAL_NOTES = [
    {"id": "note-4", "number": 1, "label": "General note 1",
     "notes": "Dense maple and Gambel oak stand.", "photos": ["note_1_1.jpg", "note_1_2.jpg"]},
    {"id": "note-9", "number": 2, "label": "General note 2", "notes": None,
     "photos": ["note_2_1.jpg", "note_2_2.jpg", "note_2_3.jpg"]},
]


def _notes_html(overrides, general_notes=GENERAL_NOTES):
    data = _data("images/", general_notes_json=json.dumps(general_notes))
    attrs, report = report_fields.apply(
        overrides, FIXTURE_ATTRS, report_render.version_report_view(data))
    return report_render.render_html(report_render.build_context(attrs, report), "vacant_land")


def test_vacant_land_lot_conditions_and_photos_from_the_general_notes():
    html = _notes_html({})
    assert "Existing Lot Conditions</h3>" in html
    assert ">Dense maple and Gambel oak stand.</p>" in html
    # Five photos, four to a page, after the three report pages, then the polygon photos.
    assert html.count('class="page ') == 6
    assert html.count("Photos of the existing lot conditions") == 2
    for name in ("note_1_1", "note_1_2", "note_2_1", "note_2_2", "note_2_3"):
        assert f'src="images/{name}.jpg"' in html
    assert '<figcaption>General note 2</figcaption>' in html


def test_vacant_land_edited_lot_conditions_replace_the_general_notes():
    html = _notes_html({"lot_conditions": "Cleared last spring."})
    assert ">Cleared last spring.</p>" in html
    assert "Dense maple" not in html
    assert "Existing Lot Conditions</h3>" not in _notes_html({"lot_conditions": ""})


def test_vacant_land_leaves_out_hidden_photos():
    html = _notes_html({"photo:note-4/2": False, "photo:note-9/1": False, "photo:note-9/2": True})
    assert "note_1_2.jpg" not in html and "note_2_1.jpg" not in html
    assert 'src="images/note_1_1.jpg"' in html and 'src="images/note_2_2.jpg"' in html
    assert html.count('class="page ') == 5
    hide_all = {f"photo:{note['id']}/{n}": False
                for note in GENERAL_NOTES for n in range(1, len(note["photos"]) + 1)}
    assert "Photos of the existing lot conditions" not in _notes_html(hide_all)


def test_vacant_land_without_general_notes_has_no_photo_pages():
    html = _notes_html({}, general_notes=[])
    assert html.count('class="page ') == 4
    assert "Photos of the existing lot conditions" not in html
    assert "Existing Lot Conditions" not in html


def test_vacant_land_shows_polygon_and_marker_photos_after_the_general_notes():
    html = _notes_html({})
    assert html.count("Photos from polygons and markers") == 1
    for name in ("concern_1_1", "concern_1_2"):
        assert f'src="images/{name}.jpg"' in html
    assert '<figcaption>A</figcaption>' in html
    assert html.index("note_2_3.jpg") < html.index("concern_1_1.jpg") < html.index("Conclusion and Disclaimer")


def test_vacant_land_without_polygon_or_marker_photos_has_no_photo_pages():
    data = _data("images/", locations_of_concern_json=json.dumps(
        [{**concern, "photos": []} for concern in CONCERNS]))
    html = report_render.render_html(report_render.build_context(
        FIXTURE_ATTRS, report_render.version_report_view(data)), "vacant_land")
    assert html.count('class="page ') == 3
    assert "Photos from polygons and markers" not in html


@pytest.mark.parametrize("shown", [None, 1, 0])
def test_vacant_land_legend_follows_the_version_parcel_setting(shown):
    report = report_render.version_report_view(_data("images/", map_show_parcels=shown))
    html = report_render.render_html(
        report_render.build_context(FIXTURE_ATTRS, report), "vacant_land")

    for name in ("Parcel Boundary", "Surrounding Parcels"):
        assert (f"</span>{name}</p>" in html) == (shown != 0)


def test_vacant_land_without_a_record_or_report(tmp_path):
    html = report_render.render_html(report_render.build_context({}, None), "vacant_land")
    assert "No record synced yet." in html and html.count('class="page ') == 1
    html = report_render.render_html(report_render.build_context(FIXTURE_ATTRS, None), "vacant_land")
    assert "No report generated yet." in html and "Findings</h3>" not in html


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


# --- overrides (#89) ---------------------------------------------------------------------------

OVERRIDES = {
    "risk_rate": "Extreme", "score_z1": 12, "comments": "OVERRIDE-MARKER comment",
    "recommendations": "OVERRIDE-MARKER recommendation", "parcel_acres": 3.5,
    "fire_station_name": "Override Station", "in_wui_zone": False, "notes": "INTERNAL-ONLY",
    "st_garagegap": 1,
}


def test_version_bundle_applies_the_versions_override_snapshot(tmp_path):
    path, root = str(tmp_path / "r.db"), str(tmp_path / "storage")
    db.init_db(path)
    report_id = _seed_version(path, root, 7, FIXTURE_ATTRS)
    for name, value in OVERRIDES.items():
        db.set_override(path, report_id, name, value)
    os.makedirs(os.path.join(root, f"reports/{report_id}/v2/images"))
    db.save_report(path, 7, **_data("images/"), storage_path=f"reports/{report_id}/v2")

    html = report_render.version_bundle(path, root, report_id, 2).html

    attrs = {**FIXTURE_ATTRS, "OBJECTID": 7, "risk_rate": "Extreme", "score_z1": 12,
             "comments": "OVERRIDE-MARKER comment",
             "recommendations": "OVERRIDE-MARKER recommendation", "st_garagegap": 1,
             "score_str": 3}
    data = _data("images/", parcel_acres=3.5, fire_station_name="Override Station", in_wui_zone=0)
    assert html == _version_html(attrs, data, "default", pdf_link=None)
    # The total score is recomputed from the overridden component and the structure score,
    # which follows its edited item (2 + 1): 12 + 7 + 3 + 3 + 2.
    assert "HAZARD RATING: 27<br>(Extreme)" in html
    assert "OVERRIDE-MARKER comment" in html and "OVERRIDE-MARKER recommendation" in html
    assert "3.50 ac" in html and "Override Station" in html
    assert "INTERNAL-ONLY" not in html
    # An item score override changes its row and adds its recommendation.
    garage = report_builder.FIELD_RECOMMENDATIONS["st_garagegap"]
    assert garage in html
    # Version 1 was generated before the edits and still renders its source values.
    v1 = report_render.version_bundle(path, root, report_id, 1).html
    assert "HAZARD RATING: 19<br>(Moderate)" in v1 and "OVERRIDE-MARKER" not in v1
    assert garage not in v1


def test_location_text_overrides_show_in_the_report():
    report = report_render.version_report_view(_data("images/"))
    location_id = locations_of_concern.location_id(report["locations_of_concern"][0])
    attrs, report = report_fields.apply(
        {f"location:{location_id}:recommendations": "Remove the oak within 30 feet."},
        FIXTURE_ATTRS, report)
    html = report_render.render_html(report_render.build_context(attrs, report))
    assert "<td>Remove the oak within 30 feet.</td>" in html
    assert locations_of_concern.POLYGON_RECOMMENDATIONS["GO"] not in html


def _section_html(attrs, overrides, profile="default"):
    attrs, report = report_fields.apply(
        overrides, attrs, report_render.version_report_view(_data("images/")))
    return report_render.render_html(report_render.build_context(attrs, report, profile))


def test_section_recommendations_override_replaces_the_box():
    attrs = dict(FIXTURE_ATTRS, z1_mulch=2, z1_firewood=0)
    default = _section_html(attrs, {})
    assert f"<li>{report_builder.FIELD_RECOMMENDATIONS['z1_mulch']}</li>" in default

    html = _section_html(attrs, {"section:zone_1:recommendations":
                                 "- Replace the bark mulch with gravel.\n\nRake the needles."})
    assert f"<li>{report_builder.FIELD_RECOMMENDATIONS['z1_mulch']}</li>" not in html
    assert "<li>Replace the bark mulch with gravel.</li>" in html
    assert "<li>Rake the needles.</li>" in html


def test_emptied_section_recommendations_hide_the_box():
    attrs = {"risk_rate": "Moderate", "score_z1": 2, "z1_mulch": 2}
    assert html_boxes(_section_html(attrs, {})) == 1
    assert html_boxes(_section_html(attrs, {"section:zone_1:recommendations": ""})) == 0
    # Eagle Cove shows its no-recommendations text instead.
    html = _section_html({"score_z1": 1, "z1_mulch": 1}, {"section:zone_1:recommendations": ""},
                         "eagle_cove")
    assert report_builder.EAGLE_COVE_NO_RECOMMENDATIONS_TEXT in html


def html_boxes(html):
    return html.count('<p class="recommendations-label">Recommendations:</p>')
