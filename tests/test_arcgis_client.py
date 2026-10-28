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


def test_wildwood_token_prefers_the_api_key(monkeypatch):
    monkeypatch.setattr(arcgis_client.config, "WILDWOODRISK_API_KEY", "api-key")
    client = MagicMock()

    assert arcgis_client.wildwood_token(client) == "api-key"
    client.get_access_token.assert_not_called()


def test_wildwood_token_falls_back_to_client_credentials(monkeypatch):
    monkeypatch.setattr(arcgis_client.config, "WILDWOODRISK_API_KEY", "")
    monkeypatch.setattr(arcgis_client.config, "WILDWOODRISK_CLIENT_ID", "ww-id")
    monkeypatch.setattr(arcgis_client.config, "WILDWOODRISK_CLIENT_SECRET", "ww-secret")
    client = MagicMock()
    client.get_access_token.return_value = "tok"

    assert arcgis_client.wildwood_token(client) == "tok"
    client.get_access_token.assert_called_once_with("ww-id", "ww-secret")


def test_wildwood_token_without_credentials_raises(monkeypatch):
    monkeypatch.setattr(arcgis_client.config, "WILDWOODRISK_API_KEY", "")
    monkeypatch.setattr(arcgis_client.config, "WILDWOODRISK_CLIENT_ID", None)

    with pytest.raises(arcgis_client.NotConfiguredError):
        arcgis_client.wildwood_token(MagicMock())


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


@patch("arcgis_client.requests.get")
def test_fetch_all_features_raises_when_response_has_no_features(mock_get):
    # A layer URL missing its layer index (".../FeatureServer") answers /query with the
    # service description, not an error. Treating that as zero features hid the bad URL.
    mock_get.return_value = _mock_response({"layers": []})

    with pytest.raises(RuntimeError, match="layers"):
        arcgis_client.fetch_all_features("tok", "https://example.com/FeatureServer")


@patch("arcgis_client.requests.get")
def test_fetch_features_in_bbox_queries_envelope_as_geojson(mock_get):
    features = [{"type": "Feature", "properties": {"OBJECTID": 1}, "geometry": {"type": "Point", "coordinates": [1, 2]}}]
    mock_get.return_value = _mock_response({"type": "FeatureCollection", "features": features})

    result = arcgis_client.fetch_features_in_bbox("tok", "https://example.com/FeatureServer/27", (-111.7, -111.6, 40.7, 40.8))

    assert result == features
    args, kwargs = mock_get.call_args
    assert args[0] == "https://example.com/FeatureServer/27/query"
    assert kwargs["params"]["geometry"] == "-111.7,40.7,-111.6,40.8"
    assert kwargs["params"]["geometryType"] == "esriGeometryEnvelope"
    assert kwargs["params"]["f"] == "geojson"
    assert kwargs["params"]["token"] == "tok"


@patch("arcgis_client.requests.get")
def test_fetch_features_in_bbox_raises_on_error(mock_get):
    mock_get.return_value = _mock_response({"error": {"code": 498, "message": "Invalid token"}})

    with pytest.raises(RuntimeError, match="Invalid token"):
        arcgis_client.fetch_features_in_bbox("bad", "https://example.com/FeatureServer/27", (0, 1, 0, 1))


@patch("arcgis_client.requests.get")
def test_fetch_attachment_infos_returns_infos(mock_get):
    infos = [{"id": 2, "name": "Photo 1.jpg", "contentType": "image/jpeg"}]
    mock_get.return_value = _mock_response({"attachmentInfos": infos})

    result = arcgis_client.fetch_attachment_infos("tok", "https://example.com/FeatureServer/27", 5)

    assert result == infos
    assert mock_get.call_args.args[0] == "https://example.com/FeatureServer/27/5/attachments"


@patch("arcgis_client.requests.get")
def test_fetch_attachment_infos_raises_on_error(mock_get):
    mock_get.return_value = _mock_response({"error": {"message": "Unable to get feature attachments."}})

    with pytest.raises(RuntimeError, match="Unable to get feature attachments"):
        arcgis_client.fetch_attachment_infos("tok", "https://example.com/FeatureServer/27", 5)


@patch("arcgis_client.requests.get")
def test_fetch_attachment_returns_image_bytes(mock_get):
    resp = MagicMock()
    resp.headers = {"Content-Type": "image/jpeg"}
    resp.content = b"jpeg-bytes"
    mock_get.return_value = resp

    result = arcgis_client.fetch_attachment("tok", "https://example.com/FeatureServer/27", 5, 2)

    assert result == b"jpeg-bytes"
    assert mock_get.call_args.args[0] == "https://example.com/FeatureServer/27/5/attachments/2"


@patch("arcgis_client.requests.get")
def test_fetch_attachment_raises_on_non_image(mock_get):
    resp = MagicMock()
    resp.headers = {"Content-Type": "application/json"}
    resp.status_code = 403
    resp.text = '{"error": "denied"}'
    mock_get.return_value = resp

    with pytest.raises(RuntimeError, match="denied"):
        arcgis_client.fetch_attachment("tok", "https://example.com/FeatureServer/27", 5, 2)


@patch("arcgis_client.requests.get")
def test_search_items_follows_next_start(mock_get):
    mock_get.side_effect = [
        _mock_response({"results": [{"id": "a"}], "nextStart": 2}),
        _mock_response({"results": [{"id": "b"}], "nextStart": -1}),
    ]

    items = arcgis_client.search_items("token123", 'type:"Feature Service"', page_size=1)

    assert items == [{"id": "a"}, {"id": "b"}]
    assert [c.kwargs["params"]["start"] for c in mock_get.call_args_list] == [1, 2]
    assert mock_get.call_args.args[0] == f"{arcgis_client.config.ARCGIS_SHARING_URL}/search"


@patch("arcgis_client.requests.get")
def test_fetch_org_id_reads_user_and_app_tokens(mock_get):
    mock_get.return_value = _mock_response({"id": "userOrg"})
    assert arcgis_client.fetch_org_id("token123") == "userOrg"

    # An app token gets the public portal (no id) with the app's org under appInfo.
    mock_get.return_value = _mock_response({"customBaseUrl": "maps.arcgis.com",
                                            "appInfo": {"orgId": "appOrg"}})
    assert arcgis_client.fetch_org_id("token123") == "appOrg"


@patch("arcgis_client.requests.get")
def test_org_and_service_lookups_raise_on_error_response(mock_get):
    mock_get.return_value = _mock_response({"error": {"message": "Token required"}})

    with pytest.raises(RuntimeError, match="Org lookup failed"):
        arcgis_client.fetch_org_id("token123")
    with pytest.raises(RuntimeError, match="Content search failed"):
        arcgis_client.search_items("token123", "q")
    with pytest.raises(RuntimeError, match="Service lookup failed"):
        arcgis_client.fetch_service_layers("token123", "https://example.com/FeatureServer")
