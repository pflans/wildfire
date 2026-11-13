"""Cover image (#114): upload and select the report's cover; versions snapshot it at generation,
and the preview and exports render it in place of the Street View photo."""
import io
import json
import os
import zipfile

import pytest
from PIL import Image

import app as app_module
import db
import locations_of_concern
from api import reports as reports_api
from jobs_support import actions, fake_services, run, seed_report, sql, versions

REPORTS = "/api/v1/reports"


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
    return seed_report(path, root, attrs={"UTAddPtID": "PARK CITY | 12 COVER LN"})


@pytest.fixture
def fakes(monkeypatch):
    return fake_services(monkeypatch)


def image_bytes(fmt="PNG", color="red"):
    buf = io.BytesIO()
    Image.new("RGB", (8, 6), color).save(buf, fmt)
    return buf.getvalue()


def upload(client, rid, data, filename="front.png"):
    return client.put(f"{REPORTS}/{rid}/cover/image",
                      data={"image": (io.BytesIO(data), filename)},
                      content_type="multipart/form-data")


def select(client, rid, source):
    return client.put(f"{REPORTS}/{rid}/cover", json={"source": source})


def regenerate(client, path, root, rid):
    assert client.post(f"{REPORTS}/{rid}/regenerate", json={}).status_code == 202
    run(path, root)
    return versions(path, rid)[-1]


def cover_files(root, rid):
    folder = os.path.join(root, f"reports/{rid}/cover")
    return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


def error(resp, status):
    assert resp.status_code == status, resp.get_data(as_text=True)
    return resp.get_json()["error"]


# --- upload ------------------------------------------------------------------------------------

@pytest.mark.parametrize("fmt, ext", [("PNG", "png"), ("JPEG", "jpg")])
def test_upload_stores_the_image_and_selects_it(client, path, root, rid, fmt, ext):
    data = image_bytes(fmt)

    resp = upload(client, rid, data, f"front.{ext}")

    assert resp.status_code == 200, resp.get_data(as_text=True)
    cover = resp.get_json()["cover"]
    assert cover["source"] == "upload"
    assert cover["upload_url"].startswith(f"/files/reports/{rid}/cover/")
    assert cover["upload_url"].endswith(f".{ext}")
    assert client.get(cover["upload_url"]).data == data
    (event,) = actions(path, rid, "cover.uploaded")
    assert json.loads(event["details_json"]) == {
        "filename": f"front.{ext}", "content_type": f"image/{'jpeg' if ext == 'jpg' else 'png'}",
        "bytes": len(data), "before": "streetview", "after": "upload",
    }


def test_new_upload_replaces_the_previous_file(client, root, rid):
    first = upload(client, rid, image_bytes(color="red")).get_json()["cover"]["upload_url"]
    second = upload(client, rid, image_bytes(color="blue")).get_json()["cover"]["upload_url"]

    assert first != second
    assert len(cover_files(root, rid)) == 1
    assert client.get(first).status_code == 404


@pytest.mark.parametrize("data", [
    b"not an image at all",
    image_bytes("GIF"),
    image_bytes("PNG")[:40],  # truncated
])
def test_upload_rejects_anything_but_a_jpeg_or_png(client, path, root, rid, data):
    body = error(upload(client, rid, data), 422)

    assert body["details"] == {"files": {"image": ["The image must be a JPEG or PNG file."]}}
    assert cover_files(root, rid) == []
    assert db.get_cover(path, rid) == ("streetview", None, None)
    assert actions(path, rid, "cover.uploaded") == []


def test_upload_rejects_an_image_over_the_size_limit(client, root, rid, monkeypatch):
    data = image_bytes()
    monkeypatch.setattr(reports_api, "COVER_MAX_BYTES", len(data) - 1)

    body = error(upload(client, rid, data), 422)

    assert "larger than" in body["details"]["files"]["image"][0]
    assert cover_files(root, rid) == []


def test_upload_without_an_image_field_is_422(client, rid):
    resp = client.put(f"{REPORTS}/{rid}/cover/image", data={},
                      content_type="multipart/form-data")

    assert "image" in error(resp, 422)["details"]["files"]


def test_upload_to_unknown_report_is_404(client):
    error(upload(client, 999, image_bytes()), 404)


def test_upload_to_archived_report_is_409_and_keeps_no_file(client, path, root, rid):
    assert client.delete(f"{REPORTS}/{rid}").status_code == 200

    error(upload(client, rid, image_bytes()), 409)

    assert cover_files(root, rid) == []


# --- selection ---------------------------------------------------------------------------------

def test_switching_to_streetview_keeps_the_upload_for_switching_back(client, path, rid):
    url = upload(client, rid, image_bytes()).get_json()["cover"]["upload_url"]

    resp = select(client, rid, "streetview")
    assert resp.status_code == 200
    assert resp.get_json()["cover"] == {"source": "streetview", "upload_url": url, "photo": None}
    assert client.get(url).status_code == 200

    assert select(client, rid, "upload").get_json()["cover"] == {"source": "upload", "upload_url": url, "photo": None}
    assert [json.loads(e["details_json"]) for e in actions(path, rid, "cover.selected")] == [
        {"before": "upload", "after": "streetview"}, {"before": "streetview", "after": "upload"},
    ]


def test_selecting_the_current_source_is_a_no_op(client, path, rid):
    assert select(client, rid, "streetview").status_code == 200
    assert actions(path, rid, "cover.selected") == []


def test_selecting_upload_without_an_uploaded_image_is_409(client, path, rid):
    assert "no uploaded cover" in error(select(client, rid, "upload"), 409)["message"]
    assert db.get_cover(path, rid) == ("streetview", None, None)


def test_select_validates_source_and_report(client, path, rid):
    assert "source" in error(select(client, rid, "satellite"), 422)["details"]["json"]
    error(select(client, 999, "streetview"), 404)
    assert client.delete(f"{REPORTS}/{rid}").status_code == 200
    error(select(client, rid, "streetview"), 409)


# --- regeneration ------------------------------------------------------------------------------

def test_regeneration_snapshots_the_uploaded_cover_and_keeps_it(client, path, root, rid, fakes):
    data = image_bytes()
    upload(client, rid, data)

    v2 = regenerate(client, path, root, rid)
    v3 = regenerate(client, path, root, rid)

    for v in (v2, v3):
        assert v["cover_image_path"] == "images/cover.png"
        with open(os.path.join(root, v["storage_path"], "images", "cover.png"), "rb") as f:
            assert f.read() == data
    assets = client.get(f"{REPORTS}/{rid}").get_json()["version"]["assets"]
    assert assets["cover_image"] == f"/files/reports/{rid}/v3/images/cover.png"
    assert assets["streetview_image"] == f"/files/reports/{rid}/v3/images/streetview.jpg"
    assert versions(path, rid)[0]["cover_image_path"] is None


def test_versions_keep_their_cover_after_the_upload_changes(client, path, root, rid, fakes):
    first = image_bytes(color="red")
    upload(client, rid, first)
    v2 = regenerate(client, path, root, rid)
    upload(client, rid, image_bytes("JPEG", color="blue"))
    select(client, rid, "streetview")

    v3 = regenerate(client, path, root, rid)

    assert v3["cover_image_path"] is None
    assets = client.get(f"{REPORTS}/{rid}").get_json()["version"]["assets"]
    assert assets["cover_image"] == assets["streetview_image"]
    with open(os.path.join(root, v2["storage_path"], "images", "cover.png"), "rb") as f:
        assert f.read() == first


def test_regeneration_without_an_upload_selected_has_no_cover_file(client, path, root, rid, fakes):
    upload(client, rid, image_bytes())
    select(client, rid, "streetview")

    v2 = regenerate(client, path, root, rid)

    assert v2["cover_image_path"] is None
    assert not os.path.exists(os.path.join(root, v2["storage_path"], "images", "cover.png"))


# --- rendering ---------------------------------------------------------------------------------

def preview(client, rid, version):
    resp = client.get(f"{REPORTS}/{rid}/versions/{version}/preview/")
    assert resp.status_code == 200
    return resp.get_data(as_text=True)


def test_preview_and_exports_use_the_uploaded_cover(client, path, root, rid, fakes):
    data = image_bytes()
    upload(client, rid, data)
    regenerate(client, path, root, rid)

    html = preview(client, rid, 2)
    assert 'src="images/cover.png" alt="Photo of 12 COVER LN"' in html
    assert 'src="images/streetview.jpg"' not in html
    assert client.get(f"{REPORTS}/{rid}/versions/2/preview/images/cover.png").data == data

    resp = client.get(f"{REPORTS}/{rid}/export?format=html")
    assert resp.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(resp.data))
    assert zf.read(f"report-{rid}-v2/images/cover.png") == data
    assert 'src="images/cover.png"' in zf.read(f"report-{rid}-v2/index.html").decode()


def test_preview_uses_streetview_by_default(client, path, root, rid, fakes):
    regenerate(client, path, root, rid)

    html = preview(client, rid, 2)

    assert 'src="images/streetview.jpg" alt="Street view of 12 COVER LN"' in html
    assert "images/cover" not in html


def test_upload_replaces_the_missing_streetview_note(client, path, root, rid, monkeypatch):
    fakes = fake_services(monkeypatch)
    fakes.streetview.fetch_streetview_image.return_value = (None, "ZERO_RESULTS")
    regenerate(client, path, root, rid)
    assert "No Street View imagery" in preview(client, rid, 2)

    upload(client, rid, image_bytes())
    regenerate(client, path, root, rid)

    html = preview(client, rid, 3)
    assert "No Street View imagery" not in html
    assert 'src="images/cover.png"' in html


def test_new_columns_default_for_existing_rows(path, rid):
    assert sql(path, "SELECT cover_source, cover_upload_path FROM reports WHERE id = ?",
               (rid,))[0][:] == ("streetview", None)
    assert versions(path, rid)[0]["cover_image_path"] is None


# --- report photos (#240) ----------------------------------------------------------------------

def _save_photo(image_dir, name, color):
    Image.new("RGB", (8, 6), color).save(os.path.join(image_dir, name), "JPEG")


def _fake_photos(fakes):
    """The fake ArcGIS layers have a general note photo and a marker photo."""
    def notes(area, image_dir):
        _save_photo(image_dir, "note_1_1.jpg", "green")
        return [{"id": "note-4", "number": 1, "label": "General note 1", "notes": "Oak stand",
                 "photos": ["note_1_1.jpg"]}], []

    def locations(area, image_dir):
        _save_photo(image_dir, "concern_1_1.jpg", "blue")
        return [{"id": "marker-12", "kind": "marker", "number": 1, "label": "Marker 1",
                 "findings": "Woodpile", "recommendations": None, "photos": ["concern_1_1.jpg"],
                 "geometry": {"type": "Point", "coordinates": [-111.5, 40.6]}}], []

    fakes.locations_of_concern.fetch_general_notes.side_effect = notes
    fakes.locations_of_concern.fetch_locations_of_concern.side_effect = locations
    fakes.locations_of_concern.report_photos.side_effect = locations_of_concern.report_photos


@pytest.fixture
def photographed(client, path, root, rid, fakes):
    """The report regenerated with a general note photo and a marker photo; returns v2."""
    _fake_photos(fakes)
    return regenerate(client, path, root, rid)


def photos(client, rid):
    resp = client.get(f"{REPORTS}/{rid}/photos")
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()["photos"]


def select_photo(client, rid, key):
    return client.put(f"{REPORTS}/{rid}/cover/photo", json={"photo": key})


def test_regeneration_stores_the_general_notes(path, rid, photographed):
    assert json.loads(photographed["general_notes_json"]) == [
        {"id": "note-4", "number": 1, "label": "General note 1", "notes": "Oak stand",
         "photos": ["note_1_1.jpg"]}]


def test_photos_lists_the_current_versions_photos(client, rid, photographed):
    listed = photos(client, rid)

    images = f"/files/reports/{rid}/v2/images"
    assert listed == [
        {"key": "note-4/1", "layer": "general_notes", "label": "General note 1",
         "caption": "Oak stand", "url": f"{images}/note_1_1.jpg"},
        {"key": "marker-12/1", "layer": "observations", "label": "Marker 1",
         "caption": "Woodpile", "url": f"{images}/concern_1_1.jpg"},
    ]
    assert client.get(listed[0]["url"]).status_code == 200


def test_photos_of_a_version_saved_before_general_notes(client, rid):
    assert photos(client, rid) == []


def test_photos_of_a_report_without_a_version_are_fetched_from_arcgis(client, path, root, fakes):
    _fake_photos(fakes)
    rid = seed_report(path, root, objectid=2, with_version=False)

    listed = photos(client, rid)

    images = f"/files/reports/{rid}/photos/images"
    assert [(p["key"], p["url"]) for p in listed] == [
        ("note-4/1", f"{images}/note_1_1.jpg"), ("marker-12/1", f"{images}/concern_1_1.jpg")]
    assert client.get(listed[1]["url"]).status_code == 200
    # The parcel the next generation would use.
    area = fakes.locations_of_concern.fetch_general_notes.call_args.args[0]
    assert area == fakes.geometry.find_containing_feature.return_value["geometry"]
    error(client.get(f"{REPORTS}/999/photos"), 404)


def test_photos_before_the_first_version_are_stored_until_a_refresh(client, path, root, fakes):
    _fake_photos(fakes)
    rid = seed_report(path, root, objectid=2, with_version=False)
    fetches = fakes.locations_of_concern.fetch_general_notes

    first = photos(client, rid)
    assert photos(client, rid) == first
    assert fetches.call_count == 1

    resp = client.get(f"{REPORTS}/{rid}/photos?refresh=true")
    assert resp.get_json()["photos"] == first
    assert fetches.call_count == 2


def test_photos_of_a_report_without_a_version_when_arcgis_fails(client, path, root, fakes):
    fakes.locations_of_concern.fetch_locations_of_concern.side_effect = RuntimeError("down")
    rid = seed_report(path, root, objectid=2, with_version=False)

    assert "down" in error(client.get(f"{REPORTS}/{rid}/photos"), 502)["message"]


def test_selecting_a_photo_before_the_first_version(client, path, root, fakes):
    _fake_photos(fakes)
    rid = seed_report(path, root, objectid=2, with_version=False)
    # Not listed yet, so there is nothing to copy in.
    error(select_photo(client, rid, "marker-12/1"), 422)
    photos(client, rid)

    resp = select_photo(client, rid, "marker-12/1")

    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert resp.get_json()["cover"]["photo"] == "marker-12/1"
    with open(os.path.join(root, f"reports/{rid}/photos/images/concern_1_1.jpg"), "rb") as f:
        assert client.get(resp.get_json()["cover"]["upload_url"]).data == f.read()
    assert regenerate(client, path, root, rid)["cover_image_path"] == "images/cover.jpg"


def test_selecting_a_photo_copies_it_in_as_the_cover(client, path, root, rid, photographed):
    resp = select_photo(client, rid, "note-4/1")

    assert resp.status_code == 200, resp.get_data(as_text=True)
    cover = resp.get_json()["cover"]
    assert cover["source"] == "upload"
    assert cover["photo"] == "note-4/1"
    original = os.path.join(root, f"reports/{rid}/v2/images/note_1_1.jpg")
    with open(original, "rb") as f:
        assert client.get(cover["upload_url"]).data == f.read()
    (event,) = actions(path, rid, "cover.uploaded")
    assert json.loads(event["details_json"])["photo"] == "note-4/1"

    v3 = regenerate(client, path, root, rid)
    assert v3["cover_image_path"] == "images/cover.jpg"


def test_another_photo_or_an_upload_replaces_the_selected_photo(client, root, rid, photographed):
    select_photo(client, rid, "note-4/1")
    assert select_photo(client, rid, "marker-12/1").get_json()["cover"]["photo"] == "marker-12/1"
    assert len(cover_files(root, rid)) == 1

    cover = upload(client, rid, image_bytes()).get_json()["cover"]
    assert cover["photo"] is None
    assert len(cover_files(root, rid)) == 1


def test_selecting_a_photo_the_version_lacks_is_422(client, path, root, rid, photographed):
    body = error(select_photo(client, rid, "marker-99/1"), 422)

    assert body["details"] == {"json": {"photo": ["The current version has no photo 'marker-99/1'."]}}
    assert cover_files(root, rid) == []
    assert "photo" in error(client.put(f"{REPORTS}/{rid}/cover/photo", json={}), 422)["details"]["json"]


def test_selecting_a_photo_on_an_archived_or_unknown_report(client, root, rid, photographed):
    error(select_photo(client, 999, "note-4/1"), 404)
    assert client.delete(f"{REPORTS}/{rid}").status_code == 200

    error(select_photo(client, rid, "note-4/1"), 409)
    assert cover_files(root, rid) == []
