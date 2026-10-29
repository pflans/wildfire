/** The project report templates (db.TEMPLATES), in the order the selects list them. */
export const TEMPLATES = [
  { value: "home", label: "Home" },
  { value: "vacant_land", label: "Vacant land" },
] as const;

export type Template = (typeof TEMPLATES)[number]["value"];
