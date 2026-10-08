"""List conventions: page/per_page pagination, `sort` parsing, and the page envelope.

    GET /api/v1/things?page=2&per_page=25&sort=-updated_at,name&<filter>=<value>

    {"data": [...], "meta": {"page": 2, "per_page": 25, "total": 54, "total_pages": 3}}
"""
import math

import marshmallow as ma

from api.errors import abort

DEFAULT_PER_PAGE = 25
MAX_PER_PAGE = 100


class ListArgsSchema(ma.Schema):
    """Base query schema for list endpoints; subclass it to add filters."""

    page = ma.fields.Integer(
        load_default=1, validate=ma.validate.Range(min=1), metadata={"description": "1-based page number"},
    )
    per_page = ma.fields.Integer(
        load_default=DEFAULT_PER_PAGE,
        validate=ma.validate.Range(min=1, max=MAX_PER_PAGE),
        metadata={"description": f"Items per page (max {MAX_PER_PAGE})"},
    )
    sort = ma.fields.String(
        load_default=None,
        metadata={"description": "Comma-separated fields; prefix with '-' for descending, e.g. '-synced_at,objectid'"},
    )


def parse_sort(raw, allowed, default):
    """Parse `sort` into [(field, descending), ...]; 422 for fields not in `allowed`."""
    result = []
    for part in (raw or default).split(","):
        part = part.strip()
        field = part.removeprefix("-")
        if field not in allowed:
            abort(422, details={"query": {"sort": [
                f"Unknown sort field '{field}'. Allowed: {', '.join(sorted(allowed))}."
            ]}})
        result.append((field, part.startswith("-")))
    return result


def offset(args):
    return (args["page"] - 1) * args["per_page"]


def page_envelope(items, args, total):
    return {
        "data": items,
        "meta": {
            "page": args["page"],
            "per_page": args["per_page"],
            "total": total,
            "total_pages": math.ceil(total / args["per_page"]),
        },
    }


class PageMetaSchema(ma.Schema):
    page = ma.fields.Integer(required=True)
    per_page = ma.fields.Integer(required=True)
    total = ma.fields.Integer(required=True)
    total_pages = ma.fields.Integer(required=True)


_page_schemas = {}


def page_schema(item_schema):
    """Response schema `{data: [item_schema], meta: PageMeta}`, one class per item schema."""
    name = item_schema.__name__.removesuffix("Schema") + "PageSchema"
    if name not in _page_schemas:
        _page_schemas[name] = ma.Schema.from_dict(
            {
                "data": ma.fields.List(ma.fields.Nested(item_schema), required=True),
                "meta": ma.fields.Nested(PageMetaSchema, required=True),
            },
            name=name,
        )
    return _page_schemas[name]
