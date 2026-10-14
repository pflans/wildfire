"""Registry of report fields that can be overridden.

Top level (no Flask import) so the renderer and the summary sheet can use it too. `origin` says where the
source value comes from: a `report_versions` column ("version"), the ArcGIS attribute
snapshot ("attributes"), or nowhere ("annotation", internal notes with no source value).
Override field names are the bare registry names; version columns and attribute names
never collide.
"""
import json
from dataclasses import dataclass

import marshmallow as ma
from marshmallow import fields, validate as v

from report_builder import ATTRIBUTE_LABELS


@dataclass(frozen=True)
class FieldSpec:
    name: str
    label: str
    origin: str  # "version" | "attributes" | "annotation"
    field: ma.fields.Field  # validates the override value
    kind: str  # "number" | "integer" | "boolean" | "string" | "text"


class _StrictBoolean(fields.Boolean):
    """JSON true/false only (marshmallow's Boolean would also accept 1, 0, "yes", ...)."""

    def _deserialize(self, value, attr, data, **kwargs):
        if not isinstance(value, bool):
            raise self.make_error("invalid", input=value)
        return value


class _StrictFloat(fields.Float):
    """Float that accepts JSON numbers only (no numeric strings or booleans); NaN/Infinity rejected."""

    def _validated(self, value):
        if isinstance(value, (bool, str)):
            raise self.make_error("invalid")
        return super()._validated(value)


def _nonneg_float():
    return _StrictFloat(validate=v.Range(min=0))


def _slope():
    return _StrictFloat(validate=v.Range(min=0, max=90))


def _score():
    return fields.Integer(strict=True)


def _short(maximum):
    return fields.String(validate=v.Length(min=1, max=maximum))


def _text():
    return fields.String(validate=v.Length(max=10000))


def _spec(name, label, origin, field, kind):
    return FieldSpec(name, label, origin, field, kind)


FIELDS = {
    spec.name: spec
    for spec in (
        _spec("parcel_acres", "Parcel size (acres)", "version", _nonneg_float(), "number"),
        _spec("building_sqft", "Building size (sq ft)", "version", _nonneg_float(), "number"),
        _spec("in_wui_zone", "In WUI zone", "version", _StrictBoolean(), "boolean"),
        _spec("fire_station_name", "Nearest fire station", "version", _short(200), "string"),
        _spec("fire_station_distance_mi", "Fire station distance (mi)", "version", _nonneg_float(), "number"),
        _spec("site_slope_building_deg", "Slope at building (°)", "version", _slope(), "number"),
        _spec("site_slope_parcel_deg", "Slope across parcel (°)", "version", _slope(), "number"),
        _spec("risk_rate", ATTRIBUTE_LABELS["risk_rate"], "attributes", _short(50), "string"),
        _spec("score_z1", ATTRIBUTE_LABELS["score_z1"], "attributes", _score(), "integer"),
        _spec("score_z2", ATTRIBUTE_LABELS["score_z2"], "attributes", _score(), "integer"),
        _spec("score_z3", ATTRIBUTE_LABELS["score_z3"], "attributes", _score(), "integer"),
        _spec("score_str", ATTRIBUTE_LABELS["score_str"], "attributes", _score(), "integer"),
        _spec("score_acc", ATTRIBUTE_LABELS["score_acc"], "attributes", _score(), "integer"),
        _spec("recommendations", "Assessor recommendations", "attributes", _text(), "text"),
        _spec("comments", ATTRIBUTE_LABELS["comments"], "attributes", _text(), "text"),
        _spec("notes", "Internal notes", "annotation", _text(), "text"),
    )
}


def validate(name, value):
    """Return the validated override value; raise marshmallow.ValidationError."""
    spec = FIELDS.get(name)
    if spec is None:
        raise ma.ValidationError("Unknown field.")
    return spec.field.deserialize(value)


def source_value(spec, version_row, attrs):
    """The value the field has without any override, or None when unavailable."""
    if spec.origin == "version":
        if version_row is None:
            return None
        value = version_row[spec.name]
        if spec.name == "in_wui_zone" and value is not None:
            return bool(value)
        return value
    if spec.origin == "attributes":
        return None if attrs is None else attrs.get(spec.name)
    return None


def version_values(version_row, attrs):
    """Every registry field's value as the version renders it: its override snapshot, else the
    source value from the version row and `attrs` (its source snapshot)."""
    overrides = json.loads(version_row["overrides_json"] or "{}")
    return {
        name: overrides[name] if name in overrides else source_value(spec, version_row, attrs)
        for name, spec in FIELDS.items()
    }


def apply(overrides, attrs, report=None):
    """A version's override snapshot applied to its source values (#89).

    Returns copies of (attrs, report): "attributes" fields replace values in attrs, "version"
    fields in report (a report_render.version_report_view dict). Annotation fields and names
    no longer in the registry are skipped. Empty attrs (no property record) and a None report
    stay as they are. Values derived from these (total score, score breakdown, recommendations)
    are recomputed by the renderer from the result.
    """
    attrs = dict(attrs) if attrs else attrs
    report = dict(report) if report is not None else None
    for name, value in (overrides or {}).items():
        spec = FIELDS.get(name)
        if spec is None:
            continue
        if spec.origin == "attributes" and attrs:
            attrs[name] = value
        elif spec.origin == "version" and report is not None:
            report[name] = value
    return attrs, report


def constraints(spec):
    """The limits of the field's validators, for clients: min/max (Range) and min_length/max_length (Length)."""
    limits = {"min": None, "max": None, "min_length": None, "max_length": None}
    for validator in spec.field.validators:
        if isinstance(validator, v.Range):
            limits["min"], limits["max"] = validator.min, validator.max
        elif isinstance(validator, v.Length):
            limits["min_length"], limits["max_length"] = validator.min, validator.max
    return limits
