"""Sample resource demonstrating the API conventions: synced ArcGIS properties."""
import marshmallow as ma
from flask import current_app

import db
from api.blueprint import Blueprint
from api.errors import abort
from api.pagination import ListArgsSchema, offset, page_envelope, page_schema, parse_sort

blp = Blueprint(
    "properties", __name__, url_prefix="/api/v1/properties",
    description="Properties synced from the ArcGIS assessment layer",
)

SORT_FIELDS = tuple(db.FEATURE_SORT_COLUMNS)
DEFAULT_SORT = "objectid"


class PropertySchema(ma.Schema):
    objectid = ma.fields.Integer(required=True)
    address = ma.fields.String(allow_none=True)
    lat = ma.fields.Float(allow_none=True)
    lon = ma.fields.Float(allow_none=True)
    synced_at = ma.fields.String(required=True)


class PropertyListArgsSchema(ListArgsSchema):
    q = ma.fields.String(metadata={"description": "Case-insensitive substring match on the address"})
    sort = ma.fields.String(
        load_default=None,
        metadata={"description": f"Comma-separated, '-' for descending. Fields: {', '.join(SORT_FIELDS)}. "
                                 f"Default: {DEFAULT_SORT}"},
    )


@blp.route("")
@blp.doc(operationId="listProperties")
@blp.arguments(PropertyListArgsSchema, location="query")
@blp.response(200, page_schema(PropertySchema))
def list_properties(args):
    sort = parse_sort(args["sort"], SORT_FIELDS, DEFAULT_SORT)
    rows, total = db.list_features_page(
        current_app.config["DATABASE"], q=args.get("q"), sort=sort,
        limit=args["per_page"], offset=offset(args),
    )
    return page_envelope([dict(r) for r in rows], args, total)


@blp.route("/<int:objectid>")
@blp.doc(operationId="getProperty")
@blp.response(200, PropertySchema)
@blp.alt_response(404, response="NOT_FOUND")
def get_property(objectid):
    row = db.get_feature_summary(current_app.config["DATABASE"], objectid)
    if row is None:
        abort(404, f"Property {objectid} not found.")
    return dict(row)
