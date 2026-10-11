// Fails when src/api/schema.d.ts is out of date with openapi.json.
// Regenerate both with `npm run gen:api` (needs the Python environment).
import { readFile } from "node:fs/promises";
import openapiTS, { astToString } from "openapi-typescript";

const spec = new URL("../openapi.json", import.meta.url);
const committed = new URL("../src/api/schema.d.ts", import.meta.url);

const expected = astToString(await openapiTS(spec));
const actual = await readFile(committed, "utf8");

if (!actual.includes(expected.trim())) {
  console.error("src/api/schema.d.ts is stale. Run `npm run gen:types` (or `npm run gen:api`).");
  process.exit(1);
}
console.log("src/api/schema.d.ts matches openapi.json.");
