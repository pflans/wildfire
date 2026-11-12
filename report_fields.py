"""Registry of report fields that can be overridden.

Top level (no Flask import) so the renderer and the summary sheet can use it too. `origin` says where the
source value comes from: a `report_versions` column ("version"), the ArcGIS attribute
snapshot ("attributes"), nowhere ("annotation", internal notes with no source value), or
the report's own text ("report": shown in the report, with a source value only when `default`
builds one from the version), a polygon's or marker's text in the version ("location", see
location_fields), a general note photo's place in the report ("photo", see photo_fields), a section's Recommendations box ("section", see SECTION_FIELDS), or the AI summary ("ai": text the AI wrote, stored in ai_fields
rather than as overrides, see SUMMARY_FIELDS). `templates` limits a field to reports with those project templates.
Override field names are the bare registry names; version columns and attribute names
never collide.
"""
import json
from dataclasses import dataclass

import marshmallow as ma
from marshmallow import fields, validate as v

import report_builder
from locations_of_concern import location_id, report_photos, with_default_recommendations
from report_builder import ATTRIBUTE_LABELS


@dataclass(frozen=True)
class FieldSpec:
    name: str
    label: str
    origin: str  # "version" | "attributes" | "annotation" | "report" | "location" | "photo" | "section" | "ai"
    field: ma.fields.Field  # validates the override value
    kind: str  # "number" | "integer" | "boolean" | "string" | "text"
    group: str | None = None  # an item score's assessment section, e.g. "Zone 1"
    component: str | None = None  # an item score's section score field, e.g. "score_z1"
    inverted: bool = False  # an item score where 1 means no risk (0 points)
    templates: tuple = None  # None: every template
    default: object = None  # "report"/"location"/"photo" origin: version row -> source value;
    # "section" origin: attrs -> source value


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


def _spec(name, label, origin, field, kind, **kwargs):
    return FieldSpec(name, label, origin, field, kind, **kwargs)


def default_recommendations(locations):
    """The vacant land Recommendations text before any edit: one paragraph per location of
    concern with a recommendation. Polygons have their fuel type's standard one."""
    paragraphs = []
    for location in with_default_recommendations(locations):
        if location.get("recommendations"):
            paragraphs.append(f"{location['label']} \u2013 {location['recommendations']}")
    return "\n\n".join(paragraphs) or None


def _version_locations(version_row):
    return with_default_recommendations(json.loads(version_row["locations_of_concern_json"] or "[]"))


def _version_recommendations(version_row):
    return default_recommendations(_version_locations(version_row))


def version_property_owner(version_row):
    """The parcel's owner the version looked up from the county, or None (older versions,
    home reports, or not found)."""
    return version_row["property_owner"] if "property_owner" in version_row.keys() else None


# Location text key -> its label after the location's, e.g. "Polygon 1 recommendation" (#211).
LOCATION_KEYS = {"findings": "findings", "recommendations": "recommendation"}
_LOCATION_PREFIX = "location:"


def _location_text(id, key):
    def default(version_row):
        for location in _version_locations(version_row):
            if location_id(location) == id:
                return location.get(key)
        return None
    return default


def location_fields(locations):
    """Field specs of the polygons' and markers' texts, in map order: "location:<id>:findings"
    and "location:<id>:recommendations". The source value is the version's text."""
    return {
        f"{_LOCATION_PREFIX}{location_id(location)}:{key}": FieldSpec(
            f"{_LOCATION_PREFIX}{location_id(location)}:{key}",
            f"{location['label']} {label}", "location", _text(), "text",
            default=_location_text(location_id(location), key))
        for location in locations or []
        for key, label in LOCATION_KEYS.items()
    }


def version_location_fields(version_row):
    """location_fields of a version row; none without a version."""
    return {} if version_row is None else location_fields(_version_locations(version_row))


def _apply_location(name, value, report):
    """Write a location field's override into report["locations_of_concern"]. Overrides of a
    location the version doesn't have are skipped."""
    id, _, key = name[len(_LOCATION_PREFIX):].rpartition(":")
    if key not in LOCATION_KEYS:
        return
    report["locations_of_concern"] = [
        {**location, key: value} if location_id(location) == id else location
        for location in report.get("locations_of_concern") or []
    ]


def version_general_notes(version_row):
    """The version's GENERAL NOTES points (#240); none for versions saved before them."""
    if "general_notes_json" not in version_row.keys():
        return []
    return json.loads(version_row["general_notes_json"] or "[]")


def default_lot_conditions(general_notes):
    """The vacant land Existing Lot Conditions text before any edit (#242): the general notes'
    text, one paragraph per note."""
    return "\n\n".join(note["notes"] for note in general_notes or [] if note.get("notes")) or None


def _version_lot_conditions(version_row):
    return default_lot_conditions(version_general_notes(version_row))


_PHOTO_PREFIX = "photo:"


def lot_photos(general_notes):
    """The general notes' photos the vacant land report shows (#242), as report_photos lists
    them (key, label, filename, ...)."""
    return report_photos(general_notes, [])


def photo_fields(general_notes):
    """Field specs of the general notes' photos (#242), "photo:<key>" (e.g. "photo:note-4/1"):
    whether the vacant land report shows the photo. The source value is true (shown); false
    hides it. Keyed like report_photos, so the choice carries over to the next version."""
    return {
        f"{_PHOTO_PREFIX}{photo['key']}": FieldSpec(
            f"{_PHOTO_PREFIX}{photo['key']}", f"{photo['label']} photo {photo['key'].rpartition('/')[2]}",
            "photo", _StrictBoolean(), "boolean", templates=_LOT, default=lambda version_row: True)
        for photo in lot_photos(general_notes)
    }


def version_photo_fields(version_row):
    """photo_fields of a version row; none without a version."""
    return {} if version_row is None else photo_fields(version_general_notes(version_row))


def hidden_photos(report):
    """Keys of the photos the report's overrides hide (#242), from report_fields.apply."""
    return set((report or {}).get("hidden_photos") or ())


_LOT = ("vacant_land",)
_HOME = ("home",)
# AI summary field -> its ai_fields name (#171). Only the home template shows the summary.
SUMMARY_FIELDS = {
    "summary_strengths": "summary:strengths",
    "summary_improvements": "summary:improvements",
    "summary_conclusion": "summary:conclusion",
}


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
        _spec("property_owner", "Property owner", "report", _short(200), "string", templates=_LOT,
              default=version_property_owner),
        _spec("lot_conditions", "Existing lot conditions", "report", _text(), "text",
              templates=_LOT, default=_version_lot_conditions),
        _spec("lot_recommendations", "Recommendations", "report", _text(), "text",
              templates=_LOT, default=_version_recommendations),
        _spec("summary_strengths", "Overall risk: strengths", "ai", _short(10000), "text",
              templates=_HOME),
        _spec("summary_improvements", "Overall risk: areas for improvement", "ai", _short(10000),
              "text", templates=_HOME),
        _spec("summary_conclusion", "Conclusion", "ai", _short(10000), "text", templates=_HOME),
    )
}


# Each profile's assessment items, the per-item scores the PDF shows under each section:
# (groups, labels, severity-scale fields, inverted fields), as report_render.PROFILES uses them.
ITEM_SOURCES = {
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
    groups, labels, severity_fields, inverted_fields = ITEM_SOURCES[profile]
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


ITEM_FIELDS = {profile: _item_specs(profile) for profile in ITEM_SOURCES}


def _section_source(profile, component):
    def default(attrs):
        recommendations = report_builder.triggered_recommendations(attrs, profile)[component]
        return "\n".join(recommendations)
    return default


def _section_specs(profile):
    """The profile's section Recommendations boxes (#212), "section:<id>:recommendations", in
    report order. The source value is the recommendations the item scores trigger, one per
    line; an override replaces the box's list. Only the home template has the boxes."""
    specs = {}
    for label, _header, component, _names in ITEM_SOURCES[profile][0]:
        name = f"section:{report_builder.SECTION_IDS[component]}:recommendations"
        specs[name] = FieldSpec(name, f"{label} recommendations", "section", _text(), "text",
                                component=component, templates=_HOME,
                                default=_section_source(profile, component))
    return specs


SECTION_FIELDS = {profile: _section_specs(profile) for profile in ITEM_SOURCES}
_ANY_SECTION = {name: spec for specs in SECTION_FIELDS.values() for name, spec in specs.items()}


def section_texts(report):
    """{section score field: edited text} of the section Recommendations overrides applied to
    report (a version_report_view dict, or None)."""
    return {
        spec.component: report[name]
        for name, spec in _ANY_SECTION.items()
        if report is not None and name in report
    }

# Every profile's items by name, for apply(): a report's overrides only hold its own items.
_ANY_ITEM = {name: spec for specs in ITEM_FIELDS.values() for name, spec in specs.items()}


def for_template(template, specs=None):
    """The registry fields (or the given specs) a report with this project template has."""
    return {
        name: spec for name, spec in (FIELDS if specs is None else specs).items()
        if spec.templates is None or template in spec.templates
    }


def fields_for(profile, template="home", version_row=None):
    """The fields a report of this profile and project template can override: its FIELDS, then
    its item scores in report order, the texts of the version's polygons and markers, its general
    note photos (vacant land) and its section Recommendations boxes."""
    sections = SECTION_FIELDS.get(profile, SECTION_FIELDS["default"])
    return {**for_template(template), **ITEM_FIELDS.get(profile, ITEM_FIELDS["default"]),
            **version_location_fields(version_row),
            **for_template(template, version_photo_fields(version_row)),
            **for_template(template, sections)}


def validate(name, value, profile="default", template="home", version_row=None):
    """Return the validated override value; raise marshmallow.ValidationError."""
    spec = fields_for(profile, template, version_row).get(name)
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
    if spec.origin == "section":
        return spec.default(attrs) if attrs else None
    if spec.default is not None and version_row is not None:
        return spec.default(version_row)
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
    "report" and "section" fields in report (a report_render.version_report_view dict),
    "location" fields in its locations_of_concern, and "photo" fields set to false in its
    hidden_photos (see hidden_photos). Annotation fields and names
    no longer in the registry are skipped. Empty attrs (no property record) and a None report
    stay as they are. Section scores follow their edited item scores (derived_components).
    Values derived from these (total score, score breakdown, recommendations) are recomputed
    by the renderer from the result.
    """
    derived = derived_components(overrides, attrs) if attrs else {}
    attrs = dict(attrs) if attrs else attrs
    report = dict(report) if report is not None else None
    for name, value in (overrides or {}).items():
        if name.startswith(_LOCATION_PREFIX):
            if report is not None:
                _apply_location(name, value, report)
            continue
        if name.startswith(_PHOTO_PREFIX):
            if report is not None and value is False:
                report["hidden_photos"] = [*report.get("hidden_photos", []), name[len(_PHOTO_PREFIX):]]
            continue
        spec = FIELDS.get(name) or _ANY_ITEM.get(name) or _ANY_SECTION.get(name)
        if spec is None:
            continue
        if spec.origin == "attributes" and attrs:
            attrs[name] = value
        elif spec.origin in ("version", "report", "section") and report is not None:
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
