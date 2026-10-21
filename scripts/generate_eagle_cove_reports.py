"""Write a standalone report per BuildingID of the live Eagle Cove HA layer.

    python scripts/generate_eagle_cove_reports.py [--only 2-23] [--dry-run] [--output-root DIR]

A thin wrapper over the app's generation path: generation.locate_eagle_cove finds the parcel
and footprint, report_builder.compute_report the data and images, and report_render renders
the page with the eagle_cove profile. In the app, an eagle_cove batch does the same per report.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import arcgis_client  # noqa: E402  (needs the repo root on sys.path)
import config  # noqa: E402
import generation  # noqa: E402
import report_builder  # noqa: E402
import report_render  # noqa: E402

DRY_RUN_COMPUTED = {
    "parcel_acres": None, "building_sqft": None, "in_wui_zone": None,
    "fire_station_distance_mi": None, "fire_station_name": None,
    "historical_fires": [], "site_slope_building_deg": None, "site_slope_parcel_deg": None,
    "map_image_path": None, "streetview_image_path": None,
    "streetview_status": None, "locations_of_concern": [],
    "notes": ["dry run: images/lookups skipped"],
}


def render_report_html(attrs, computed, lat=None):
    """The report page for one building, rendered as a version of it would be."""
    report = report_render.version_report_view(generation.version_data(computed))
    return report_render.render_html(
        report_render.build_context(attrs, report, profile="eagle_cove", lat=lat)
    )


def generate_all(output_root="export/eagle_cove", only_building_id=None, dry_run=False):
    succeeded = []
    failed = []

    token = config.WILDWOODRISK_API_KEY or arcgis_client.get_access_token(
        config.WILDWOODRISK_CLIENT_ID, config.WILDWOODRISK_CLIENT_SECRET)
    result = arcgis_client.fetch_all_features(token, config.EAGLE_COVE_HA_LAYER_URL, where="1=1")
    features = result["features"]

    for i, feature in enumerate(features, 1):
        attrs = feature["attributes"]
        building_id = attrs.get("BuildingID")
        if only_building_id is not None and building_id != only_building_id:
            continue

        try:
            lat, lon = feature["geometry"]["y"], feature["geometry"]["x"]
            output_dir = os.path.join(output_root, building_id)
            image_dir = os.path.join(output_dir, "images")

            parcel, building, notes = generation.locate_eagle_cove(attrs, lat, lon)

            os.makedirs(image_dir, exist_ok=True)
            if dry_run:
                computed = DRY_RUN_COMPUTED
            else:
                computed = report_builder.compute_report(
                    lat, lon, parcel["geometry"] if parcel else None,
                    building["geometry"] if building else None, image_dir,
                )
            notes += [n for n in computed["notes"] if n not in notes]
            report_builder.copy_report_assets(image_dir)

            html = render_report_html(attrs, computed, lat)
            with open(os.path.join(output_dir, "index.html"), "w", encoding="utf-8") as f:
                f.write(html)

            succeeded.append(building_id)
            print(f"[{i}/{len(features)}] BuildingID {building_id} -> {output_dir}/ (ok; {'; '.join(notes) or 'no notes'})")
        except Exception as exc:
            failed.append({"building_id": building_id, "error": str(exc)})
            print(f"[{i}/{len(features)}] BuildingID {building_id} (failed: {exc})")

    print(f"\n{len(succeeded)} succeeded, {len(failed)} failed.")
    if failed:
        print("Failed:", json.dumps(failed, indent=2))

    return {"succeeded": succeeded, "failed": failed}


def main():
    parser = argparse.ArgumentParser(description="Generate a property report per BuildingID for the Eagle Cove development.")
    parser.add_argument("--only", dest="only_building_id", default=None, help="Generate a single BuildingID instead of all 55.")
    parser.add_argument("--dry-run", action="store_true", help="Resolve parcel/building geometry and render HTML but skip paid image API calls.")
    parser.add_argument("--output-root", default="export/eagle_cove", help="Directory to write per-building report folders into.")
    args = parser.parse_args()

    generate_all(output_root=args.output_root, only_building_id=args.only_building_id, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
