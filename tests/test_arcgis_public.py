from unittest.mock import MagicMock, patch

import pytest

import arcgis_public


def _mock_response(json_data):
    resp = MagicMock()
    resp.json.return_value = json_data
    return resp


@patch("arcgis_public.requests.get")
def test_point_intersects_layer_returns_true_when_features_present(mock_get):
    mock_get.return_value = _mock_response({"features": [{"attributes": {"FID": 285, "Id": 0}}]})

    result = arcgis_public.point_intersects_layer(40.7, -111.6, "https://example.com/FeatureServer/1")

    assert result is True


@patch("arcgis_public.requests.get")
def test_point_intersects_layer_returns_false_when_no_features(mock_get):
    mock_get.return_value = _mock_response({"features": []})

    result = arcgis_public.point_intersects_layer(40.7, -111.6, "https://example.com/FeatureServer/1")

    assert result is False


@patch("arcgis_public.requests.get")
def test_point_intersects_layer_raises_on_error_response(mock_get):
    mock_get.return_value = _mock_response({"error": {"message": "Invalid layer"}})

    with pytest.raises(RuntimeError, match="Invalid layer"):
        arcgis_public.point_intersects_layer(40.7, -111.6, "https://example.com/FeatureServer/1")


@patch("arcgis_public.requests.get")
def test_point_intersects_layer_sends_correct_query_params(mock_get):
    mock_get.return_value = _mock_response({"features": []})
    lat, lon = 40.743337980327205, -111.60892606823687

    arcgis_public.point_intersects_layer(lat, lon, "https://example.com/FeatureServer/1")

    args, kwargs = mock_get.call_args
    assert args[0] == "https://example.com/FeatureServer/1/query"
    params = kwargs["params"]
    assert params["geometry"] == f"{lon},{lat}"
    assert params["geometryType"] == "esriGeometryPoint"
    assert params["inSR"] == 4326
    assert params["spatialRel"] == "esriSpatialRelIntersects"
    assert params["returnGeometry"] == "false"
    assert params["f"] == "json"


@patch("arcgis_public.requests.get")
def test_fetch_point_features_returns_features_list(mock_get):
    features = [{"attributes": {"NAME": "Station 1"}, "geometry": {"x": -111.6, "y": 40.7}}]
    mock_get.return_value = _mock_response({"features": features})

    result = arcgis_public.fetch_point_features("https://example.com/FeatureServer/0")

    assert result == features


@patch("arcgis_public.requests.get")
def test_fetch_point_features_raises_on_error_response(mock_get):
    mock_get.return_value = _mock_response({"error": {"message": "Invalid layer"}})

    with pytest.raises(RuntimeError, match="Invalid layer"):
        arcgis_public.fetch_point_features("https://example.com/FeatureServer/0")


@patch("arcgis_public.requests.get")
def test_fetch_point_features_sends_correct_query_params(mock_get):
    mock_get.return_value = _mock_response({"features": []})

    arcgis_public.fetch_point_features("https://example.com/FeatureServer/0")

    args, kwargs = mock_get.call_args
    assert args[0] == "https://example.com/FeatureServer/0/query"
    params = kwargs["params"]
    assert params["where"] == "1=1"
    assert params["outFields"] == "*"
    assert params["returnGeometry"] == "true"
    assert params["outSR"] == 4326
    assert params["f"] == "json"


@patch("arcgis_public.requests.get")
def test_fetch_polygon_features_near_returns_features_list(mock_get):
    features = [{"attributes": {"INCIDENT": "Test Fire"}, "geometry": {"rings": [[[0, 0]]]}}]
    mock_get.return_value = _mock_response({"features": features})

    result = arcgis_public.fetch_polygon_features_near(
        "https://example.com/FeatureServer/0", 40.7, -111.6, 80467,
    )

    assert result == features


@patch("arcgis_public.requests.get")
def test_fetch_polygon_features_near_raises_on_error_response(mock_get):
    mock_get.return_value = _mock_response({"error": {"message": "Invalid layer"}})

    with pytest.raises(RuntimeError, match="Invalid layer"):
        arcgis_public.fetch_polygon_features_near(
            "https://example.com/FeatureServer/0", 40.7, -111.6, 80467,
        )


@patch("arcgis_public.requests.get")
def test_fetch_polygon_features_near_sends_correct_query_params(mock_get):
    mock_get.return_value = _mock_response({"features": []})
    lat, lon = 40.7, -111.6

    arcgis_public.fetch_polygon_features_near(
        "https://example.com/FeatureServer/0", lat, lon, 80467, out_fields="INCIDENT,FIRE_YEAR_INT",
    )

    args, kwargs = mock_get.call_args
    assert args[0] == "https://example.com/FeatureServer/0/query"
    params = kwargs["params"]
    assert params["geometry"] == f"{lon},{lat}"
    assert params["geometryType"] == "esriGeometryPoint"
    assert params["inSR"] == 4326
    assert params["spatialRel"] == "esriSpatialRelIntersects"
    assert params["distance"] == 80467
    assert params["units"] == "esriSRUnit_Meter"
    assert params["outFields"] == "INCIDENT,FIRE_YEAR_INT"
    assert params["returnGeometry"] == "true"
    assert params["outSR"] == 4326
    assert params["f"] == "json"


@patch("arcgis_public.requests.get")
def test_fetch_world_imagery_crop_returns_image_bytes_on_success(mock_get):
    resp = MagicMock()
    resp.headers = {"Content-Type": "image/png"}
    resp.content = b"fake-png-bytes"
    mock_get.return_value = resp

    result = arcgis_public.fetch_world_imagery_crop(
        "https://example.com/MapServer", (-111.61, -111.59, 40.70, 40.71),
    )

    assert result == b"fake-png-bytes"


@patch("arcgis_public.requests.get")
def test_fetch_world_imagery_crop_raises_on_non_image_response(mock_get):
    resp = MagicMock()
    resp.headers = {"Content-Type": "application/json"}
    resp.text = '{"error": "bad bbox"}'
    mock_get.return_value = resp

    resp.status_code = 400

    with pytest.raises(arcgis_public.ImageryFetchError, match="bad bbox") as excinfo:
        arcgis_public.fetch_world_imagery_crop(
            "https://example.com/MapServer", (-111.61, -111.59, 40.70, 40.71),
        )
    assert excinfo.value.status_code == 400


@patch("arcgis_public.requests.get")
def test_fetch_world_imagery_crop_sends_correct_export_params(mock_get):
    resp = MagicMock()
    resp.headers = {"Content-Type": "image/png"}
    resp.content = b"fake-png-bytes"
    mock_get.return_value = resp

    arcgis_public.fetch_world_imagery_crop(
        "https://example.com/MapServer", (-111.61, -111.59, 40.70, 40.71), size=150,
    )

    args, kwargs = mock_get.call_args
    assert args[0] == "https://example.com/MapServer/export"
    params = kwargs["params"]
    assert params["bbox"] == "-111.61,40.7,-111.59,40.71"
    assert params["bboxSR"] == 4326
    assert params["imageSR"] == 3857
    assert params["size"] == "150,150"
    assert params["format"] == "png"
    assert params["f"] == "image"
    assert kwargs["timeout"] == 60


@patch("arcgis_public.requests.get")
def test_fetch_geojson_features_in_bbox_returns_features_list(mock_get):
    features = [{"type": "Feature", "properties": {"OBJECTID": 1}, "geometry": {"type": "Polygon", "coordinates": []}}]
    mock_get.return_value = _mock_response({"type": "FeatureCollection", "features": features})

    result = arcgis_public.fetch_geojson_features_in_bbox(
        "https://example.com/FeatureServer/0", (-111.61, -111.59, 40.70, 40.71),
    )

    assert result == features


@patch("arcgis_public.requests.get")
def test_fetch_geojson_features_in_bbox_raises_on_error_response(mock_get):
    mock_get.return_value = _mock_response({"error": {"message": "Invalid layer"}})

    with pytest.raises(RuntimeError, match="Invalid layer"):
        arcgis_public.fetch_geojson_features_in_bbox(
            "https://example.com/FeatureServer/0", (-111.61, -111.59, 40.70, 40.71),
        )


@patch("arcgis_public.requests.get")
def test_fetch_geojson_features_in_bbox_raises_when_transfer_limit_exceeded(mock_get):
    mock_get.return_value = _mock_response({
        "type": "FeatureCollection",
        "properties": {"exceededTransferLimit": True},
        "features": [{"type": "Feature"}],
    })

    with pytest.raises(RuntimeError, match="exceeded 2000 records"):
        arcgis_public.fetch_geojson_features_in_bbox(
            "https://example.com/FeatureServer/0", (-111.61, -111.59, 40.70, 40.71),
        )


@patch("arcgis_public.requests.get")
def test_fetch_geojson_features_in_bbox_sends_correct_query_params(mock_get):
    mock_get.return_value = _mock_response({"type": "FeatureCollection", "features": []})

    arcgis_public.fetch_geojson_features_in_bbox(
        "https://example.com/FeatureServer/0", (-111.61, -111.59, 40.70, 40.71),
    )

    args, kwargs = mock_get.call_args
    assert args[0] == "https://example.com/FeatureServer/0/query"
    params = kwargs["params"]
    assert params["geometry"] == "-111.61,40.7,-111.59,40.71"
    assert params["geometryType"] == "esriGeometryEnvelope"
    assert params["inSR"] == 4326
    assert params["spatialRel"] == "esriSpatialRelIntersects"
    assert params["returnGeometry"] == "true"
    assert params["outSR"] == 4326
    assert params["resultRecordCount"] == 2000
    assert params["f"] == "geojson"
    assert kwargs["timeout"] == 30
