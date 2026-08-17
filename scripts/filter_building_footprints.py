import argparse
import json

import ijson


def _bbox(coordinates):
    lons = [pt[0] for ring in coordinates for pt in ring]
    lats = [pt[1] for ring in coordinates for pt in ring]
    return min(lons), min(lats), max(lons), max(lats)


def filter_building_footprints(input_path, output_path, lat, lon, radius_deg=0.005):
    min_lon, max_lon = lon - radius_deg, lon + radius_deg
    min_lat, max_lat = lat - radius_deg, lat + radius_deg

    matched = []
    with open(input_path, "rb") as f:
        for feature in ijson.items(f, "features.item", use_float=True):
            f_min_lon, f_min_lat, f_max_lon, f_max_lat = _bbox(feature["geometry"]["coordinates"])
            if f_max_lon < min_lon or f_min_lon > max_lon:
                continue
            if f_max_lat < min_lat or f_min_lat > max_lat:
                continue
            matched.append(feature)

    with open(output_path, "w") as f:
        json.dump({"type": "FeatureCollection", "features": matched}, f)

    return len(matched)


def main():
    parser = argparse.ArgumentParser(
        description="Filter a statewide building footprints GeoJSON down to features near a point."
    )
    parser.add_argument("input", help="Path to the large statewide building footprints GeoJSON")
    parser.add_argument("output", help="Path to write the filtered extract")
    parser.add_argument("--lat", type=float, required=True)
    parser.add_argument("--lon", type=float, required=True)
    parser.add_argument("--radius-deg", type=float, default=0.005)
    args = parser.parse_args()

    count = filter_building_footprints(args.input, args.output, args.lat, args.lon, args.radius_deg)
    print(f"Wrote {count} features to {args.output}")


if __name__ == "__main__":
    main()
