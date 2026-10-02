from unittest.mock import patch, MagicMock

import pytest

import arcgis_client


def _mock_response(json_data):
    resp = MagicMock()
    resp.json.return_value = json_data
    return resp


@patch("arcgis_client.requests.post")
def test_get_access_token_returns_token_on_success(mock_post):
    mock_post.return_value = _mock_response({"access_token": "abc123", "expires_in": 1800})

    token = arcgis_client.get_access_token("client-id", "client-secret")

    assert token == "abc123"
    args, kwargs = mock_post.call_args
    assert args[0] == arcgis_client.config.ARCGIS_TOKEN_URL
    assert kwargs["data"]["grant_type"] == "client_credentials"
    assert kwargs["data"]["client_id"] == "client-id"
    assert kwargs["data"]["client_secret"] == "client-secret"


@patch("arcgis_client.requests.post")
def test_get_access_token_raises_on_error_response(mock_post):
    mock_post.return_value = _mock_response({"error": {"message": "Invalid client_id"}})

    with pytest.raises(RuntimeError, match="Invalid client_id"):
        arcgis_client.get_access_token("bad-id", "bad-secret")


@patch("arcgis_client.requests.get")
def test_fetch_all_features_single_page(mock_get):
    page = {
        "objectIdFieldName": "OBJECTID",
        "features": [{"attributes": {"OBJECTID": 1}, "geometry": {"x": 1.0, "y": 2.0}}],
    }
    mock_get.return_value = _mock_response(page)

    result = arcgis_client.fetch_all_features("token123", "https://example.com/FeatureServer/0")

    assert result["objectIdFieldName"] == "OBJECTID"
    assert len(result["features"]) == 1
    assert mock_get.call_count == 1
    assert mock_get.call_args.kwargs["params"]["where"] == "1=1"


@patch("arcgis_client.requests.get")
def test_fetch_all_features_paginates_when_exceeded_transfer_limit(mock_get):
    page1 = {
        "objectIdFieldName": "OBJECTID",
        "exceededTransferLimit": True,
        "features": [{"attributes": {"OBJECTID": i}, "geometry": {"x": 0.0, "y": 0.0}} for i in range(2)],
    }
    page2 = {
        "objectIdFieldName": "OBJECTID",
        "features": [{"attributes": {"OBJECTID": 2}, "geometry": {"x": 0.0, "y": 0.0}}],
    }
    mock_get.side_effect = [_mock_response(page1), _mock_response(page2)]

    result = arcgis_client.fetch_all_features(
        "token123", "https://example.com/FeatureServer/0", page_size=2
    )

    assert len(result["features"]) == 3
    assert mock_get.call_count == 2
    first_call_params = mock_get.call_args_list[0].kwargs["params"]
    second_call_params = mock_get.call_args_list[1].kwargs["params"]
    assert first_call_params["resultOffset"] == 0
    assert second_call_params["resultOffset"] == 2


@patch("arcgis_client.requests.get")
def test_fetch_all_features_stops_at_max_records(mock_get):
    page = {
        "objectIdFieldName": "OBJECTID",
        "exceededTransferLimit": True,
        "features": [{"attributes": {"OBJECTID": 1}, "geometry": {"x": 0.0, "y": 0.0}}],
    }
    mock_get.return_value = _mock_response(page)

    result = arcgis_client.fetch_all_features(
        "token123", "https://example.com/FeatureServer/0", max_records=1
    )

    assert len(result["features"]) == 1
    assert mock_get.call_count == 1
    params = mock_get.call_args.kwargs["params"]
    assert params["resultRecordCount"] == 1


@patch("arcgis_client.requests.get")
def test_fetch_all_features_uses_custom_where_clause(mock_get):
    page = {
        "objectIdFieldName": "OBJECTID",
        "features": [{"attributes": {"OBJECTID": 1}, "geometry": {"x": 0.0, "y": 0.0}}],
    }
    mock_get.return_value = _mock_response(page)

    arcgis_client.fetch_all_features(
        "token123",
        "https://example.com/FeatureServer/0",
        where="UTAddPtID='PARK CITY | 205 LOWER EVERGREEN DR'",
    )

    params = mock_get.call_args.kwargs["params"]
    assert params["where"] == "UTAddPtID='PARK CITY | 205 LOWER EVERGREEN DR'"


@patch("arcgis_client.requests.get")
def test_fetch_all_features_raises_on_error_response(mock_get):
    # ArcGIS reports query failures as a 200 with an "error" body. Treating that as
    # zero features would make a failed lookup look like an empty layer.
    mock_get.return_value = _mock_response({"error": {"code": 498, "message": "Invalid token."}})

    with pytest.raises(RuntimeError, match="Invalid token"):
        arcgis_client.fetch_all_features("bad-token", "https://example.com/FeatureServer/0")
