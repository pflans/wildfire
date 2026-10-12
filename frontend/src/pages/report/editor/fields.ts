import type { Schemas } from "../../../api/client";

export type Field = Schemas["FieldValue"] & { name: string };

const GROUPS = ["Scores", "Property", "Narrative"] as const;

/** The editor's sections (wireframe 03): text first by kind, then by where the source comes from. */
function groupOf(field: Field): (typeof GROUPS)[number] {
  if (field.kind === "text") return "Narrative";
  return field.origin === "version" ? "Property" : "Scores";
}

/** The report's fields in registry order, split into the editor's sections. */
export function groupFields(fields: Schemas["ReportDetail"]["fields"]) {
  const list = Object.entries(fields).map(([name, field]) => ({ ...field, name }));
  return GROUPS.map((title) => ({
    title,
    fields: list.filter((f) => groupOf(f) === title),
  })).filter((group) => group.fields.length > 0);
}

/** Where the field's source value comes from, under its label. */
export function originText(field: Field): string {
  if (field.origin === "annotation") return "Not shown in the report";
  if (field.origin === "attributes") return "From ArcGIS";
  return "From the generated report";
}

/** A value as the text in its input ("" for none; "true"/"false" for the boolean select). */
export function toInput(value: unknown): string {
  return value === null || value === undefined ? "" : String(value);
}
