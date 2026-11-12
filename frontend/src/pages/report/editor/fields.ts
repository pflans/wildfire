import type { Schemas } from "../../../api/client";

export type Field = Schemas["FieldValue"] & { name: string };

export type Parsed = { ok: true; value: unknown } | { ok: false; error: string };

/** The editor's sections (wireframe 03): polygon and marker texts, general note photos,
 * section recommendations,
 * then text by kind, then item scores by their report section, then by where the source comes
 * from. */
function groupOf(field: Field): string {
  if (field.origin === "location") return "Polygons and markers";
  if (field.origin === "photo") return "Lot condition photos";
  if (field.origin === "section") return "Recommendations";
  if (field.kind === "text") return "Narrative";
  if (field.group) return `${field.group} items`;
  return field.origin === "version" || field.origin === "report" ? "Property" : "Scores";
}

/** The report's fields in registry order, split into the editor's sections: Scores, one per
 * report section with item scores (in report order), Property, Polygons and markers (in map
 * order), Lot condition photos (vacant land), Recommendations (in report order), Narrative. */
export function groupFields(fields: Schemas["ReportDetail"]["fields"]) {
  const list = Object.entries(fields).map(([name, field]) => ({ ...field, name }));
  const items = [...new Set(list.filter((f) => f.group).map(groupOf))];
  const order = ["Property", "Polygons and markers", "Lot condition photos", "Recommendations"];
  return ["Scores", ...items, ...order, "Narrative"]
    .map((title) => ({
      title,
      fields: list.filter((f) => groupOf(f) === title),
    }))
    .filter((group) => group.fields.length > 0);
}

/** Where the field's source value comes from, under its label. */
export function originText(field: Field): string {
  if (field.origin === "annotation") return "Not shown in the report";
  if (field.origin === "photo") return "From the general notes";
  if (field.origin === "attributes") return "From ArcGIS";
  if (field.origin === "report" && field.source == null) return "Shown in the report";
  return "From the generated report";
}

/** A value as the text in its input ("" for none; "true"/"false" for the boolean select). */
export function toInput(value: unknown): string {
  return value === null || value === undefined ? "" : String(value);
}

/** A value for display next to the input, e.g. the struck-through source value. */
export function display(value: unknown): string {
  if (value === null || value === undefined || value === "") return "none";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") return value.toLocaleString("en-US");
  return String(value);
}

/** Help text for the field's limits, e.g. "0 to 90". */
export function limitsText(field: Field): string | null {
  const { min, max } = field;
  if (min != null && max != null) return `${min} to ${max}`;
  if (min != null) return `${min} or more`;
  if (max != null) return `${max} or less`;
  return null;
}

/** Parse an input with the same rules as the API's field registry (report_fields.py). */
export function parseField(field: Field, input: string): Parsed {
  const text = input.trim();
  switch (field.kind) {
    case "boolean":
      if (text === "true" || text === "false") return { ok: true, value: text === "true" };
      return { ok: false, error: "Choose Yes or No" };
    case "number":
    case "integer": {
      if (text === "") return { ok: false, error: "Enter a value" };
      const value = Number(text.replaceAll(",", ""));
      if (!Number.isFinite(value)) return { ok: false, error: "Enter a number" };
      if (field.kind === "integer" && !Number.isInteger(value)) {
        return { ok: false, error: "Enter a whole number" };
      }
      if (field.min != null && value < field.min) {
        return { ok: false, error: `Enter ${limitsText(field)}` };
      }
      if (field.max != null && value > field.max) {
        return { ok: false, error: `Enter ${limitsText(field)}` };
      }
      return { ok: true, value };
    }
    default: {
      // Text keeps its whitespace; only the length rules apply.
      const value = field.kind === "text" ? input : text;
      if (field.min_length != null && value.length < field.min_length) {
        return { ok: false, error: field.min_length === 1 ? "Enter a value" : "Too short" };
      }
      if (field.max_length != null && value.length > field.max_length) {
        return {
          ok: false,
          error: `Use at most ${field.max_length.toLocaleString("en-US")} characters`,
        };
      }
      return { ok: true, value };
    }
  }
}

/** Whether an input changes the field: it does not parse, or parses to a different value. */
export function isChange(field: Field, input: string): boolean {
  if (input === toInput(field.value)) return false;
  const parsed = parseField(field, input);
  return !parsed.ok || parsed.value !== field.value;
}
