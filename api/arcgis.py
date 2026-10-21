"""ArcGIS org layers that batches can import (the WILDWOODRISK org credentials)."""
import time

import marshmallow as ma
import requests
from flask import current_app

import arcgis_client
import config
import db
from api.blueprint import Blueprint
from api.errors import abort

blp = Blueprint(
    "arcgis", __name__, url_prefix="/api/v1/arcgis",
    description="Feature layers in the ArcGIS org, for importing into a batch",
)

# Fields a source layer needs to be imported with the Eagle Cove report profile. BuildingID is
# optional (Deer Crest has none, #128); see db.building_key.
SOURCE_LAYER_FIELDS = ("ParcelID", "UTAddPtID")
CACHE_SECONDS = 300
_ARCGIS_ERRORS = (RuntimeError, requests.RequestException, ValueError)
# {"at": time.monotonic() of the listing, "layers": [...]}, or empty before the first listing.
_cache = {}


class ArcgisLayerSchema(ma.Schema):
    url = ma.fields.String(required=True, metadata={"description": "Layer URL, the batch source"})
    name = ma.fields.String(required=True, metadata={"description": "Layer name"})
    service = ma.fields.String(required=True, metadata={"description": "Title of the service item"})
    compatible = ma.fields.Boolean(required=True, metadata={
        "description": "A point layer with the Eagle Cove HA fields, so it can be imported"})
    missing_fields = ma.fields.List(ma.fields.String(), required=True, metadata={
        "description": f"Which of {', '.join(SOURCE_LAYER_FIELDS)} the layer lacks"})


class ArcgisLayerListSchema(ma.Schema):
    data = ma.fields.List(ma.fields.Nested(ArcgisLayerSchema), required=True)


def org_token():
    """A token for the WILDWOODRISK org credentials (the API key when set); abort 503 when
    there is none."""
    if config.WILDWOODRISK_API_KEY:
        return config.WILDWOODRISK_API_KEY
    if not (config.WILDWOODRISK_CLIENT_ID and config.WILDWOODRISK_CLIENT_SECRET):
        abort(503, "WILDWOODRISK_API_KEY or WILDWOODRISK_CLIENT_ID/SECRET are not configured.")
    try:
        return arcgis_client.get_access_token(
            config.WILDWOODRISK_CLIENT_ID, config.WILDWOODRISK_CLIENT_SECRET)
    except _ARCGIS_ERRORS as exc:
        abort(503, f"Could not sign in to ArcGIS: {exc}")


def layer_problem(info):
    """None when the layer metadata is an importable point feature layer, else
    (message, missing fields)."""
    if info.get("type") != "Feature Layer" or info.get("geometryType") != "esriGeometryPoint":
        return "The source must be a point feature layer.", []
    names = {f.get("name") for f in info.get("fields") or []}
    missing = [f for f in SOURCE_LAYER_FIELDS if f not in names]
    if missing:
        return f"The layer is missing required fields: {', '.join(missing)}.", missing
    return None


def _org_layers(token):
    """The feature layers (not tables) of every feature service in the org. A service that
    cannot be read is left out."""
    items = arcgis_client.search_items(
        token, f'orgid:{arcgis_client.fetch_org_id(token)} AND type:"Feature Service"')
    layers = []
    for item in items:
        service_url = db.normalize_layer_url(item.get("url") or "")
        if not service_url:
            continue
        try:
            infos = arcgis_client.fetch_service_layers(token, service_url)
        except _ARCGIS_ERRORS as exc:
            current_app.logger.warning("ArcGIS service %s skipped: %s", service_url, exc)
            continue
        for info in infos:
            if info.get("type") != "Feature Layer":
                continue
            problem = layer_problem(info)
            layers.append({
                "url": f"{service_url}/{info['id']}", "name": info.get("name") or str(info["id"]),
                "service": item.get("title") or service_url, "compatible": problem is None,
                "missing_fields": problem[1] if problem else [],
            })
    layers.sort(key=lambda l: (l["service"].lower(), l["name"].lower(), l["url"]))
    return layers


@blp.route("/layers")
@blp.doc(
    operationId="listArcgisLayers",
    description="Every feature layer of the feature services in the ArcGIS org, marked "
                "compatible when it can be a batch source. Not paginated. Cached for "
                f"{CACHE_SECONDS} seconds.",
)
@blp.response(200, ArcgisLayerListSchema)
@blp.alt_response(502, response="BAD_GATEWAY", description="The org content search failed")
@blp.alt_response(503, response="SERVICE_UNAVAILABLE", description=(
    "The ArcGIS org credentials are not configured or sign-in failed"))
def list_layers():
    if not _cache or time.monotonic() - _cache["at"] > CACHE_SECONDS:
        token = org_token()
        try:
            layers = _org_layers(token)
        except _ARCGIS_ERRORS as exc:
            abort(502, f"Could not list the ArcGIS org layers: {exc}")
        _cache.update(at=time.monotonic(), layers=layers)
    return {"data": _cache["layers"]}
