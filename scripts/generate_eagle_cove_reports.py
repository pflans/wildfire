import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import arcgis_client
import config
import geometry
import report_builder
from app import app


def render_report_html(building_id, attrs, lat, lon, computed, output_dir):
    normalized_attrs = dict(attrs)
    total_score = report_builder._total_score(normalized_attrs)
    normalized_attrs["score_tot"] = total_score
    header = report_builder._build_header_view(normalized_attrs)
    identification_rows = report_builder._build_identification_rows(
        normalized_attrs, lat, lon, attribute_labels=report_builder.EAGLE_COVE_ATTRIBUTE_LABELS,
    )
    assessment_groups = report_builder._build_assessment_groups(
        normalized_attrs,
        assessment_groups=report_builder.EAGLE_COVE_ASSESSMENT_GROUPS,
        attribute_labels=report_builder.EAGLE_COVE_ATTRIBUTE_LABELS,
        field_recommendations=report_builder.EAGLE_COVE_FIELD_RECOMMENDATIONS,
        severity_scale_fields=report_builder.EAGLE_COVE_SEVERITY_SCALE_FIELDS,
        inverted_fields=report_builder.EAGLE_COVE_INVERTED_FIELDS,
    )
    score_breakdown = report_builder._build_score_breakdown(
        normalized_attrs, total_score, assessment_groups=report_builder.EAGLE_COVE_ASSESSMENT_GROUPS,
    )
    risk_rate = normalized_attrs.get("risk_rate")

    report_view = {
        "parcel_acres": computed["parcel_acres"],
        "building_sqft": computed["building_sqft"],
        "map_image_url": computed["map_image_path"],
        "elevation_image_url": computed["elevation_image_path"],
        "zones_map_image_url": computed["zones_map_image_path"],
        "streetview_image_url": computed["streetview_image_path"] if computed["streetview_status"] == "OK" else None,
        "streetview_status": computed["streetview_status"],
        "generated_at": None,
        "in_wui_zone": computed["in_wui_zone"],
        "fire_station_distance_mi": computed["fire_station_distance_mi"],
        "fire_station_name": computed["fire_station_name"],
        "historical_fires": computed["historical_fires"],
        "site_slope_building_deg": computed["site_slope_building_deg"],
        "site_slope_parcel_deg": computed["site_slope_parcel_deg"],
        "locations_of_concern": computed.get("locations_of_concern", []),
    }
    wui_row = report_builder._wui_zone_row(report_view)
    if identification_rows and wui_row:
        identification_rows.append(wui_row)
    fire_station_row = report_builder._fire_station_row(report_view)
    if identification_rows and fire_station_row:
        identification_rows.append(fire_station_row)
    if identification_rows:
        identification_rows.extend(report_builder._slope_rows(report_view))
        identification_rows.append(report_builder._wind_exposure_row())
    historical_fire_rows = report_builder._historical_fire_rows(report_view)

    with app.test_request_context():
        from flask import render_template
        return render_template(
            "index.html",
            is_export=True,
            report_assets={name: f"images/{name}" for name in report_builder.REPORT_ASSET_FILENAMES},
            header=header,
            identification_rows=identification_rows,
            assessment_groups=assessment_groups,
            score_breakdown=score_breakdown,
            report=report_view,
            risk_rate=risk_rate,
            total_score=total_score,
            historical_fire_rows=historical_fire_rows,
            location_of_concern_rows=report_builder._location_of_concern_rows(report_view),
            assessor_notes=normalized_attrs.get("recommendations"),
        )


def generate_all(output_root="export/eagle_cove", only_building_id=None, dry_run=False):
    succeeded = []
    failed = []

    token = arcgis_client.get_access_token(config.WILDWOODRISK_CLIENT_ID, config.WILDWOODRISK_CLIENT_SECRET)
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

            parcel_source = "ParcelID match"
            parcel = geometry.find_feature_by_property(
                config.PARCELS_GEOJSON_PATH, "PARCEL_ID", attrs["ParcelID"]
            )
            if parcel is None:
                parcel = geometry.find_containing_feature(lat, lon, config.PARCELS_GEOJSON_PATH)
                parcel_source = "point-in-polygon fallback"
            if parcel is None:
                raise RuntimeError(f"no parcel found for ParcelID={attrs['ParcelID']!r}")

            building_source = "nearest-to-point"
            building = geometry.find_nearest_feature_within(
                parcel["geometry"], lat, lon, config.EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH
            )
            if building is None:
                building = geometry.find_largest_feature_within(
                    parcel["geometry"], config.EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH
                )
                building_source = "largest-in-parcel fallback" if building is not None else "no footprint found"

            os.makedirs(image_dir, exist_ok=True)

            if dry_run:
                computed = {
                    "parcel_acres": None, "building_sqft": None, "in_wui_zone": None,
                    "fire_station_distance_mi": None, "fire_station_name": None,
                    "historical_fires": [], "site_slope_building_deg": None, "site_slope_parcel_deg": None,
                    "map_image_path": None, "elevation_image_path": None,
                    "zones_map_image_path": None, "streetview_image_path": None,
                    "streetview_status": None, "locations_of_concern": [],
                    "notes": ["dry run: images/lookups skipped"],
                }
            else:
                computed = report_builder.compute_report(
                    lat, lon, parcel["geometry"], building["geometry"] if building else None, image_dir,
                    footprints_path=config.EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH,
                )

            report_builder.copy_report_assets(image_dir)

            html = render_report_html(building_id, attrs, lat, lon, computed, output_dir)
            with open(os.path.join(output_dir, "index.html"), "w", encoding="utf-8") as f:
                f.write(html)

            details = [f"parcel: {parcel_source}", f"building: {building_source}"]
            if computed.get("notes"):
                details.append(f"notes: {computed['notes']}")
            succeeded.append(building_id)
            print(f"[{i}/{len(features)}] BuildingID {building_id} -> {output_dir}/ (ok; {'; '.join(details)})")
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
