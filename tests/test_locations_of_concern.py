import io
import os
from unittest.mock import MagicMock

from PIL import Image

import locations_of_concern

PARCEL = {"type": "Polygon", "coordinates": [[[0, 0], [0.001, 0], [0.001, 0.001], [0, 0.001], [0, 0]]]}
POLYGONS_URL = "https://example.com/Recommended_Treatment/FeatureServer/25"
MARKERS_URL = "https://example.com/Hazards/FeatureServer/27"


def _jpeg_bytes(size=(40, 20)):
    buf = io.BytesIO()
    Image.new("RGB", size, color=(10, 120, 10)).save(buf, format="JPEG")
    return buf.getvalue()


def _square(lon, lat, half=0.0001):
    return {"type": "Polygon", "coordinates": [[
        [lon - half, lat - half], [lon + half, lat - half], [lon + half, lat + half],
        [lon - half, lat + half], [lon - half, lat - half],
    ]]}


def _point(lon, lat):
    return {"type": "Point", "coordinates": [lon, lat]}


def _client(polygons, markers, attachments=None):
    """attachments: {(layer_url, object_id): [info, ...]}"""
    attachments = attachments or {}
    client = MagicMock()
    client.get_access_token.return_value = "tok"
    client.fetch_features_in_bbox.side_effect = lambda token, url, bbox: polygons if url == POLYGONS_URL else markers
    client.fetch_attachment_infos.side_effect = lambda token, url, oid: attachments.get((url, oid), [])
    client.fetch_attachment.return_value = _jpeg_bytes()
    return client


def _fetch(client, image_dir):
    return locations_of_concern.fetch_locations_of_concern(
        PARCEL, str(image_dir),
        polygons_layer_url=POLYGONS_URL, markers_layer_url=MARKERS_URL, arcgis_client=client,
    )


def test_numbers_polygons_before_markers_in_objectid_order(tmp_path):
    polygons = [
        {"properties": {"OBJECTID": 8, "Fuel_Type": "CON", "Notes": "Standing dead "}, "geometry": _square(0.0005, 0.0005)},
    ]
    markers = [
        {"properties": {"OBJECTID": 5, "findings": "Vent unscreened", "recom": "Screen vent"}, "geometry": _point(0.0006, 0.0006)},
        {"properties": {"OBJECTID": 2, "findings": "Woodpile", "recom": None}, "geometry": _point(0.0004, 0.0004)},
    ]

    locations, notes = _fetch(_client(polygons, markers), tmp_path)

    assert notes == []
    assert [loc["label"] for loc in locations] == ["Polygon 1", "Marker 2", "Marker 3"]
    assert [loc["id"] for loc in locations] == ["polygon-8", "marker-2", "marker-5"]
    assert locations[0]["findings"] == "Fuel type: Conifer. Standing dead"
    assert locations[0]["recommendations"] is None
    assert locations[1]["findings"] == "Woodpile"
    assert locations[1]["recommendations"] is None
    assert locations[2]["recommendations"] == "Screen vent"
    assert locations[2]["geometry"] == _point(0.0006, 0.0006)


def test_excludes_features_that_do_not_intersect_the_parcel(tmp_path):
    markers = [
        {"properties": {"OBJECTID": 1, "findings": "on parcel"}, "geometry": _point(0.0005, 0.0005)},
        {"properties": {"OBJECTID": 2, "findings": "neighbor"}, "geometry": _point(0.002, 0.002)},
    ]
    polygons = [
        {"properties": {"OBJECTID": 3}, "geometry": _square(0.0011, 0.0005, half=0.0002)},  # overlaps edge
        {"properties": {"OBJECTID": 4}, "geometry": _square(0.005, 0.005)},
    ]

    locations, _ = _fetch(_client(polygons, markers), tmp_path)

    assert [(loc["kind"], loc["findings"]) for loc in locations] == [("polygon", None), ("marker", "on parcel")]


def test_queries_both_layers_with_the_parcel_bbox(tmp_path):
    client = _client([], [])

    _fetch(client, tmp_path)

    urls = [call.args[1] for call in client.fetch_features_in_bbox.call_args_list]
    assert urls == [POLYGONS_URL, MARKERS_URL]
    assert client.fetch_features_in_bbox.call_args.args[2] == (0, 0.001, 0, 0.001)


def test_saves_image_attachments_as_numbered_jpegs(tmp_path):
    markers = [{"properties": {"OBJECTID": 5}, "geometry": _point(0.0005, 0.0005)}]
    attachments = {(MARKERS_URL, 5): [
        {"id": 12, "name": "Photo 2.jpg", "contentType": "image/jpeg"},
        {"id": 11, "name": "Photo 1.jpg", "contentType": "image/jpeg"},
        {"id": 13, "name": "notes.pdf", "contentType": "application/pdf"},
    ]}
    client = _client([], markers, attachments)

    locations, _ = _fetch(client, tmp_path)

    assert locations[0]["photos"] == ["concern_1_1.jpg", "concern_1_2.jpg"]
    assert [call.args[3] for call in client.fetch_attachment.call_args_list] == [11, 12]
    with Image.open(tmp_path / "concern_1_1.jpg") as image:
        assert image.format == "JPEG"


def test_downscales_large_photos(tmp_path):
    markers = [{"properties": {"OBJECTID": 5}, "geometry": _point(0.0005, 0.0005)}]
    attachments = {(MARKERS_URL, 5): [{"id": 1, "name": "Photo 1.jpg", "contentType": "image/jpeg"}]}
    client = _client([], markers, attachments)
    client.fetch_attachment.return_value = _jpeg_bytes(size=(4000, 3000))

    _fetch(client, tmp_path)

    with Image.open(tmp_path / "concern_1_1.jpg") as image:
        assert max(image.size) == locations_of_concern.MAX_PHOTO_PX


def test_photo_failure_keeps_location_and_adds_note(tmp_path):
    markers = [{"properties": {"OBJECTID": 5, "findings": "x"}, "geometry": _point(0.0005, 0.0005)}]
    client = _client([], markers)
    client.fetch_attachment_infos.side_effect = RuntimeError("boom")

    locations, notes = _fetch(client, tmp_path)

    assert locations[0]["photos"] == []
    assert notes == ["Marker 1 photos failed: boom"]


def test_removes_photos_from_a_previous_run(tmp_path):
    stale = tmp_path / "concern_9_1.jpg"
    stale.write_bytes(b"old")
    keep = tmp_path / "map.png"
    keep.write_bytes(b"map")

    _fetch(_client([], []), tmp_path)

    assert not stale.exists()
    assert keep.exists()
