"""Write the /api/v1 OpenAPI document to a file, without running a server or calling any API.

The frontend's typed client (frontend/src/api/schema.d.ts) is generated from this file:

    cd frontend && npm run gen:api

Importing the app needs the config environment, so missing keys get placeholders and the
database goes to a temporary file. The spec does not depend on either.
"""
import argparse
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

PLACEHOLDER_ENV = (
    "ARCGIS_CLIENT_ID", "ARCGIS_CLIENT_SECRET", "ARCGIS_FEATURE_LAYER_URL",
    "AZURE_MAPS_KEY", "GOOGLE_MAPS_KEY", "GPXZ_API_KEY",
)


def build_spec():
    tmp = tempfile.mkdtemp(prefix="wildfire-openapi-")
    for key in PLACEHOLDER_ENV:
        os.environ.setdefault(key, "unused")
    # Always a throwaway database: importing app runs create_app(), which migrates it.
    os.environ["DATABASE"] = os.path.join(tmp, "openapi.db")
    import app as app_module
    response = app_module.app.test_client().get("/api/v1/openapi.json")
    if response.status_code != 200:
        raise SystemExit(f"GET /api/v1/openapi.json returned {response.status_code}")
    return response.get_json()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("output", help="path of the JSON file to write")
    args = parser.parse_args()
    spec = build_spec()
    with open(args.output, "w") as f:
        json.dump(spec, f, indent=2, sort_keys=False)
        f.write("\n")
    print(f"Wrote {args.output} ({len(spec.get('paths', {}))} paths)")


if __name__ == "__main__":
    main()
