"""Registry of report fields that can be overridden.

Top level (no Flask import) so the renderer and the summary sheet can use it too. `origin` says where the
source value comes from: a `report_versions` column ("version"), the ArcGIS attribute
snapshot ("attributes"), or nowhere ("annotation", internal notes with no source value).
Override field names are the bare registry names; version columns and attribute names
never collide.
"""
from dataclasses import dataclass

import marshmallow as ma
from marshmallow import fields, validate as v

import report_builder
from report_builder import ATTRIBUTE_LABELS


@dataclass(frozen=True)
class FieldSpec:
    name: str
    label: str
    origin: str  # "version" | "attributes" | "annotation"
    field: ma.fields.Field  # validates the override value
    kind: str  # "number" | "integer" | "boolean" | "string" | "text"
    group: str | None = None  # an item score's assessment section, e.g. "Zone 1"
    component: str | None = None  # an item score's section score field, e.g. "score_z1"
    inverted: bool = False  # an item score where 1 means no risk (0 points)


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


# Each profile's assessment items, the per-item scores the PDF shows under each section:
# (groups, labels, severity-scale fields, inverted fields), as report_render.PROFILES uses them.
_ITEM_SOURCES = {
    "default": (
        report_builder.ASSESSMENT_GROUPS, ATTRIBUTE_LABELS,
        report_builder.SEVERITY_SCALE_FIELDS, frozenset(),
    ),
    "eagle_cove": (
        report_builder.EAGLE_COVE_ASSESSMENT_GROUPS, report_builder.EAGLE_COVE_ATTRIBUTE_LABELS,
        report_builder.EAGLE_COVE_SEVERITY_SCALE_FIELDS, report_builder.EAGLE_COVE_INVERTED_FIELDS,
    ),
}

# Inverted fields store 1 for "no risk", so the editor labels them by what 1 means.
_INVERTED_LABELS = {"st_roof_intact": "Roof coverings intact"}


def _item_specs(profile):
    groups, labels, severity_fields, inverted_fields = _ITEM_SOURCES[profile]
    specs = {}
    for group, _header, component, names in groups:
        for name in names:
            inverted = name in inverted_fields
            label = _INVERTED_LABELS[name] if inverted else labels.get(name, name)
            top = 3 if name in severity_fields else 1
            field = fields.Integer(strict=True, validate=v.Range(min=0, max=top))
            specs[name] = FieldSpec(
                name, label, "attributes", field, "integer", group, component, inverted)
    return specs


ITEM_FIELDS = {profile: _item_specs(profile) for profile in _ITEM_SOURCES}

# Every profile's items by name, for apply(): a report's overrides only hold its own items.
_ANY_ITEM = {name: spec for specs in ITEM_FIELDS.values() for name, spec in specs.items()}


def fields_for(profile):
    """The fields a report of this profile can override: FIELDS, then its item scores in
    report order."""
    return {**FIELDS, **ITEM_FIELDS.get(profile, ITEM_FIELDS["default"])}


def validate(name, value, profile="default"):
    """Return the validated override value; raise marshmallow.ValidationError."""
    spec = fields_for(profile).get(name)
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


def item_points(spec, value):
    """The points an item score adds to its section score: its value, or 1 - value for an
    inverted item; 0 when not numeric. Same as db._item_points_sql."""
    if not isinstance(value, (int, float)):
        return 0
    return 1 - value if spec.inverted else value


def derived_components(overrides, attrs):
    """Section scores that follow edited item scores: {component: value}.

    A section score without its own override, but with an edited item, is its source value
    (0 when not numeric) plus each edited item's change in points. Sections without edited
    items keep their source value and are left out. Same as db._component_sql.
    """
    overrides, attrs = overrides or {}, attrs or {}
    derived = {}
    for name, value in overrides.items():
        spec = _ANY_ITEM.get(name)
        if spec is None or spec.component in overrides:
            continue
        if spec.component not in derived:
            base = attrs.get(spec.component)
            derived[spec.component] = base if isinstance(base, (int, float)) else 0
        derived[spec.component] += item_points(spec, value) - item_points(spec, attrs.get(name))
    return derived


def apply(overrides, attrs, report=None):
    """A version's override snapshot applied to its source values (#89).

    Returns copies of (attrs, report): "attributes" fields replace values in attrs, "version"
    fields in report (a report_render.version_report_view dict). Annotation fields and names
    no longer in the registry are skipped. Empty attrs (no property record) and a None report
    stay as they are. Section scores follow their edited item scores (derived_components).
    Values derived from these (total score, score breakdown, recommendations) are recomputed
    by the renderer from the result.
    """
    derived = derived_components(overrides, attrs) if attrs else {}
    attrs = dict(attrs) if attrs else attrs
    report = dict(report) if report is not None else None
    for name, value in (overrides or {}).items():
        spec = FIELDS.get(name) or _ANY_ITEM.get(name)
        if spec is None:
            continue
        if spec.origin == "attributes" and attrs:
            attrs[name] = value
        elif spec.origin == "version" and report is not None:
            report[name] = value
    if attrs:
        attrs.update(derived)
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
