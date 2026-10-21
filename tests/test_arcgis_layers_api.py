"""GET /api/v1/arcgis/layers (#109): the org's feature layers, marked compatible when a batch
can import them. ArcGIS is faked."""
from unittest.mock import MagicMock

import pytest

import api.arcgis
from batches_support import api_app, client, err, storage_dir, wildwood  # noqa: F401  (fixtures)

ORG = "https://services3.arcgis.com/org/arcgis/rest/services"


def point_layer(id, name, fields=("OBJECTID", "BuildingID", "ParcelID", "UTAddPtID")):
    return {"id": id, "name": name, "type": "Feature Layer", "geometryType": "esriGeometryPoint",
            "fields": [{"name": f} for f in fields]}


SERVICES = {
    f"{ORG}/EagleMountainsHA2/FeatureServer": [
        point_layer(3, "Assessments"),
        point_layer(1, "Trim Trees", fields=("OBJECTID", "BuildingID")),
        {"id": 4, "name": "Notes", "type": "Table", "fields": [{"name": "BuildingID"}]},
    ],
    f"{ORG}/DeerCrest/FeatureServer": [
        {**point_layer(0, "Lots"), "geometryType": "esriGeometryPolygon"},
    ],
}


@pytest.fixture
def arcgis(monkeypatch, wildwood):
    fake = MagicMock()
    fake.get_access_token.return_value = "tok"
    fake.fetch_org_id.return_value = "ORG1"
    fake.search_items.return_value = [
        {"title": "Eagle Mountain HA2", "url": f"{ORG}/EagleMountainsHA2/FeatureServer/"},
        {"title": "Deer Crest", "url": f"{ORG}/DeerCrest/FeatureServer"},
        {"title": "No URL", "url": None},
    ]
    fake.fetch_service_layers.side_effect = lambda token, url: SERVICES[url]
    monkeypatch.setattr(api.arcgis, "arcgis_client", fake)
    monkeypatch.setattr(api.arcgis, "_cache", {})
    return fake


def test_lists_the_org_feature_layers_and_marks_compatible_ones(client, arcgis):
    resp = client.get("/api/v1/arcgis/layers")
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert resp.get_json()["data"] == [
        {"url": f"{ORG}/DeerCrest/FeatureServer/0", "name": "Lots", "service": "Deer Crest",
         "compatible": False, "missing_fields": []},
        {"url": f"{ORG}/EagleMountainsHA2/FeatureServer/3", "name": "Assessments",
         "service": "Eagle Mountain HA2", "compatible": True, "missing_fields": []},
        {"url": f"{ORG}/EagleMountainsHA2/FeatureServer/1", "name": "Trim Trees",
         "service": "Eagle Mountain HA2", "compatible": False,
         "missing_fields": ["ParcelID", "UTAddPtID"]},
    ]
    query = arcgis.search_items.call_args.args[1]
    assert query == 'orgid:ORG1 AND type:"Feature Service"'


def test_caches_the_listing(client, arcgis, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(api.arcgis.time, "monotonic", lambda: clock[0])
    client.get("/api/v1/arcgis/layers")
    clock[0] += api.arcgis.CACHE_SECONDS - 1
    client.get("/api/v1/arcgis/layers")
    assert arcgis.search_items.call_count == 1
    clock[0] += 2
    client.get("/api/v1/arcgis/layers")
    assert arcgis.search_items.call_count == 2


def test_skips_a_service_that_cannot_be_read(client, arcgis):
    def layers(token, url):
        if "DeerCrest" in url:
            raise RuntimeError("Service lookup failed: {'error': 'Token required'}")
        return SERVICES[url]
    arcgis.fetch_service_layers.side_effect = layers
    data = client.get("/api/v1/arcgis/layers").get_json()["data"]
    assert [d["name"] for d in data] == ["Assessments", "Trim Trees"]


def test_failed_search_is_502_and_not_cached(client, arcgis):
    arcgis.search_items.side_effect = RuntimeError("Content search failed")
    assert "Content search failed" in err(client.get("/api/v1/arcgis/layers"), 502)["message"]
    arcgis.search_items.side_effect = None
    assert client.get("/api/v1/arcgis/layers").status_code == 200


def test_sign_in_failure_is_503(client, arcgis):
    arcgis.get_access_token.side_effect = RuntimeError("invalid_client")
    err(client.get("/api/v1/arcgis/layers"), 503)


def test_missing_credentials_is_503(client, arcgis, monkeypatch):
    monkeypatch.setattr(api.arcgis.config, "WILDWOODRISK_CLIENT_ID", None)
    assert "not configured" in err(client.get("/api/v1/arcgis/layers"), 503)["message"]


def test_api_key_is_used_as_the_token(client, arcgis, monkeypatch):
    monkeypatch.setattr(api.arcgis.config, "WILDWOODRISK_API_KEY", "key123")
    monkeypatch.setattr(api.arcgis.config, "WILDWOODRISK_CLIENT_ID", None)
    assert client.get("/api/v1/arcgis/layers").status_code == 200
    arcgis.get_access_token.assert_not_called()
    assert arcgis.fetch_org_id.call_args.args == ("key123",)
