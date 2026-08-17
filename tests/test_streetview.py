from unittest.mock import MagicMock, patch

import pytest

import streetview


def test_compute_heading_north():
    heading = streetview.compute_heading(0.0, 0.0, 1.0, 0.0)
    assert heading == pytest.approx(0.0, abs=0.01)


def test_compute_heading_east():
    heading = streetview.compute_heading(0.0, 0.0, 0.0, 1.0)
    assert heading == pytest.approx(90.0, abs=0.01)


def test_compute_heading_south():
    heading = streetview.compute_heading(0.0, 0.0, -1.0, 0.0)
    assert heading == pytest.approx(180.0, abs=0.01)


def test_compute_heading_west():
    heading = streetview.compute_heading(0.0, 0.0, 0.0, -1.0)
    assert heading == pytest.approx(270.0, abs=0.01)


def _mock_response(json_data=None, content=None):
    resp = MagicMock()
    if json_data is not None:
        resp.json.return_value = json_data
    if content is not None:
        resp.content = content
    return resp


@patch("streetview.requests.get")
def test_fetch_streetview_image_returns_none_when_metadata_not_ok(mock_get):
    mock_get.return_value = _mock_response(json_data={"status": "ZERO_RESULTS"})

    content, status = streetview.fetch_streetview_image(40.7, -111.6, "test-key")

    assert content is None
    assert status == "ZERO_RESULTS"
    assert mock_get.call_count == 1


@patch("streetview.requests.get")
def test_fetch_streetview_image_returns_bytes_when_ok(mock_get):
    metadata_resp = _mock_response(
        json_data={"status": "OK", "location": {"lat": 40.7001, "lng": -111.6001}}
    )
    image_resp = _mock_response(content=b"fake-jpeg-bytes")
    mock_get.side_effect = [metadata_resp, image_resp]

    content, status = streetview.fetch_streetview_image(40.7, -111.6, "test-key")

    assert content == b"fake-jpeg-bytes"
    assert status == "OK"
    assert mock_get.call_count == 2
    image_call_params = mock_get.call_args_list[1].kwargs["params"]
    assert image_call_params["location"] == "40.7,-111.6"
    assert "heading" in image_call_params
