"""Generate a property report from fake data, offline, for checking styling and layout.

Runs the production generation and render path (report_builder.compute_report,
generation.version_data, report_render and pdf_export) with stubbed data sources: a fake
assessment record, parcel, building footprint, surrounding parcels, fire station, historical
fire perimeter, locations of concern (treatment polygons and hazard markers, some with
photos), a synthetic basemap, and a synthetic street view photo. Only the network calls are
faked. Geometry, map overlays, report building, the template and the PDF printing are the
production code paths.

Writes OUTPUT_DIR/index.html, OUTPUT_DIR/images/, OUTPUT_DIR/report.pdf and, with
--pages, OUTPUT_DIR/pages/page-NN.png (one PNG per PDF page, needs pymupdf).

    python scripts/generate_fixture_report.py export/fixture --pages

--no-parcel generates the report as if no parcel was found for the property (#139).
"""
import argparse
import io
import json
import os
import random
import sys
import tempfile
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

LAT, LON = 40.6612, -111.5208
# Degrees per meter at LAT, for laying out the fake parcels in meters.
DEG_PER_M_LAT = 1 / 111_320
DEG_PER_M_LON = 1 / (111_320 * 0.7581)


def _offset(east_m, north_m):
    return [round(LON + east_m * DEG_PER_M_LON, 7), round(LAT + north_m * DEG_PER_M_LAT, 7)]


def _rect(west_m, south_m, east_m, north_m):
    ring = [_offset(west_m, south_m), _offset(east_m, south_m), _offset(east_m, north_m),
            _offset(west_m, north_m), _offset(west_m, south_m)]
    return {"type": "Polygon", "coordinates": [ring]}


def _polygon(*points_m):
    ring = [_offset(e, n) for e, n in points_m]
    return {"type": "Polygon", "coordinates": [ring + ring[:1]]}


PARCEL = _polygon((-38, -30), (36, -34), (40, 28), (-34, 32))
BUILDING = _polygon((-12, -9), (10, -9), (10, 2), (16, 2), (16, 11), (-12, 11))
# A 3 x 3 grid of neighbors around the subject parcel, which sits in the middle.
SURROUNDING_PARCELS = [
    _rect(-38 + 76 * dx, -32 + 64 * dy, 38 + 76 * dx, 32 + 64 * dy)
    for dx in (-1, 0, 1) for dy in (-1, 0, 1) if (dx, dy) != (0, 0)
]
LOCATIONS_OF_CONCERN = [
    {
        "kind": "polygon",
        "geometry": _polygon((-34, 14), (-14, 18), (-12, 30), (-32, 30)),
        "findings": "Fuel type: Gamble Oak. Dense oak brush within 30 feet of the northwest corner "
                    "of the house, with dead stems and leaf litter under the canopy.",
        "recommendations": None,
        "photo_colors": [(86, 112, 60), (120, 98, 64)],
    },
    {
        "kind": "polygon",
        "geometry": _polygon((18, -32), (36, -33), (38, -12), (22, -14)),
        "findings": "Fuel type: Conifer. Continuous canopy of subalpine fir with ladder fuels.",
        "recommendations": None,
        "photo_colors": [],
    },
    {
        "kind": "marker",
        "geometry": {"type": "Point", "coordinates": _offset(-14, -2)},
        "findings": "Firewood stacked against the west wall.",
        "recommendations": "Move firewood at least 30 feet from the house.",
        "photo_colors": [(140, 104, 72)],
    },
    {
        "kind": "marker",
        "geometry": {"type": "Point", "coordinates": _offset(4, 13)},
        "findings": "Pine needles collected in the gutters and roof valley above the deck.",
        "recommendations": "Clear gutters and valleys each spring and fall, and consider gutter guards.",
        "photo_colors": [(96, 96, 104), (70, 84, 60)],
    },
    {
        "kind": "marker",
        "geometry": {"type": "Point", "coordinates": _offset(20, -4)},
        "findings": None,
        "recommendations": "Replace the bark mulch bed along the driveway with gravel.",
        "photo_colors": [],
    },
]
ATTRIBUTES = {
    "OBJECTID": 1,
    "UTAddPtID": "PARK CITY | 1234 FIXTURE RIDGE RD",
    "ZipCode": "84060",
    "State": "UT",
    "ParcelID": "FIX-0001",
    "assessor": "Sample Assessor",
    "assess_date": 1772227981819,
    "comments": "Fixture record with fake data for layout checks.",
    "z1_mulch": 1, "z1_comb_veg": 2, "z1_firewood": 1,
    "z1_meter_comb": 0, "z1_fence_att": 1, "z1_underdeck": 0,
    "z2_denseveg": 2, "z2_ladder": 1, "z2_crowns": 1,
    "z2_eavesveg": 0, "z2_firewood": 0, "z2_deadtrees": 3,
    "z3_contveg": 1, "z3_deadwoody": 2, "z3_stressed": 0,
    "st_gutters": 1, "st_roofgood": -2, "st_valleys": 1, "st_garagegap": 0,
    "st_wallstore": 0, "st_cushions": 1, "st_leafhome": 1, "st_openings": 0,
    "ac_encroach": 1, "ac_overhang": 0, "ac_address": 1,
    "score_z1": 5, "score_z2": 7, "score_z3": 3, "score_str": 2, "score_acc": 2,
    "score_tot": None, "auto_high": 0, "risk_rate": "Moderate",
    "recommendations": "Clear needles from gutters and roof valleys, move firewood 30 feet from the "
                       "house, and thin the oak brush northwest of the house to break up continuous fuel.",
    "GlobalID": "00000000-0000-4000-8000-000000000001", "Status": None,
}
FIRE_STATION = {"geometry": {"x": _offset(1800, 2400)[0], "y": _offset(1800, 2400)[1]},
                "attributes": {"NAME": "Park City Fire Station 33"}}
FIRE_PERIMETER = {
    "attributes": {"INCIDENT": "Fixture Canyon", "FIRE_YEAR_INT": 2018, "GIS_ACRES": 412.5},
    "geometry": {"rings": _rect(-3500, 1200, -1500, 2600)["coordinates"]},
}


def _image_bytes(size, color, seed, fmt):
    """A noisy solid-color image, so maps and photos look like images rather than flat boxes."""
    from PIL import Image, ImageDraw, ImageFilter

    rng = random.Random(seed)
    image = Image.new("RGB", size, color)
    draw = ImageDraw.Draw(image)
    for _ in range(size[0] * size[1] // 400):
        x, y = rng.randrange(size[0]), rng.randrange(size[1])
        r = rng.randrange(3, 14)
        delta = rng.randrange(-30, 30)
        shade = tuple(max(0, min(255, c + delta)) for c in color)
        draw.ellipse([x - r, y - r, x + r, y + r], fill=shade)
    image = image.filter(ImageFilter.GaussianBlur(2))
    buf = io.BytesIO()
    image.save(buf, format=fmt)
    return buf.getvalue()


def _fixture_mapping(mapping):
    """The real mapping module, except the Azure basemap is a synthetic image with the
    building outlined in white, as Azure draws it."""
    from PIL import Image, ImageDraw

    def fetch_static_map_image(parcel_geometry, building_geometry, api_key,
                               surrounding_parcel_geometries=(), locations_of_concern=(), point=None,
                               show_parcels=True, show_footprints=True, zoom=mapping.DEFAULT_ZOOM):
        _, params = mapping.build_static_map_params(parcel_geometry, building_geometry, point,
                                                    zoom=zoom)
        center_lon, center_lat = (float(v) for v in params["center"].split(","))
        size = mapping.DEFAULT_SIZE
        basemap = Image.open(io.BytesIO(_image_bytes((size, size), (74, 92, 58), 1, "PNG")))
        if building_geometry is not None and show_footprints:
            ring = building_geometry["coordinates"][0]
            points = [mapping.lonlat_to_pixel(lon, lat, center_lon, center_lat, params["zoom"], size)
                      for lon, lat in ring]
            ImageDraw.Draw(basemap).line(points, fill=(255, 255, 255), width=3)
        buf = io.BytesIO()
        basemap.save(buf, format="PNG")
        basemap = buf.getvalue()
        return mapping.draw_reference_overlays(
            basemap, center_lon, center_lat, params["zoom"],
            parcel_geometry if show_parcels else None,
            surrounding_parcel_geometries if show_parcels else (), locations_of_concern,
        )

    return SimpleNamespace(**{
        **{name: getattr(mapping, name) for name in dir(mapping) if not name.startswith("__")},
        "fetch_static_map_image": fetch_static_map_image,
    })


def _fixture_locations_of_concern(locations_of_concern):
    def fetch_locations_of_concern(parcel_geometry, image_dir, **kwargs):
        locations_of_concern.remove_old_photos(image_dir)
        locations = []
        for number, fixture in enumerate(LOCATIONS_OF_CONCERN, 1):
            photos = []
            for index, color in enumerate(fixture["photo_colors"], 1):
                filename = f"{locations_of_concern.PHOTO_FILENAME_PREFIX}{number}_{index}.jpg"
                with open(os.path.join(image_dir, filename), "wb") as f:
                    f.write(_image_bytes((800, 600), color, number * 10 + index, "JPEG"))
                photos.append(filename)
            locations.append({
                "kind": fixture["kind"],
                "number": number,
                "label": f"{fixture['kind'].title()} {number}",
                "findings": fixture["findings"],
                "recommendations": fixture["recommendations"],
                "photos": photos,
                "geometry": fixture["geometry"],
            })
        return locations, []

    return SimpleNamespace(
        fetch_locations_of_concern=fetch_locations_of_concern,
        remove_old_photos=locations_of_concern.remove_old_photos,
        PHOTO_FILENAME_PREFIX=locations_of_concern.PHOTO_FILENAME_PREFIX,
    )


def _fixture_arcgis_public():
    return SimpleNamespace(
        point_intersects_layer=lambda lat, lon, layer_url: True,
        fetch_point_features=lambda layer_url, **kwargs: [FIRE_STATION],
        fetch_polygon_features_near=lambda layer_url, lat, lon, radius_m, **kwargs: [FIRE_PERIMETER],
        fetch_geojson_features_in_bbox=lambda layer_url, bbox, **kwargs: [
            {"type": "Feature", "properties": {}, "geometry": BUILDING},
        ],
    )


def _write_geojson(path, geometries):
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {}, "geometry": g} for g in geometries
        ]}, f)


def render_pages(pdf_path, pages_dir, dpi=100):
    import pymupdf

    os.makedirs(pages_dir, exist_ok=True)
    paths = []
    with pymupdf.open(pdf_path) as doc:
        for number, page in enumerate(doc, 1):
            path = os.path.join(pages_dir, f"page-{number:02}.png")
            page.get_pixmap(dpi=dpi).save(path)
            paths.append(path)
    return paths


def generate(output_dir, pages=False, no_parcel=False, template="home", map_settings=None):
    output_dir = os.path.abspath(output_dir)
    work_dir = tempfile.mkdtemp(prefix="fixture-report-")
    parcels_path = os.path.join(work_dir, "parcels.geojson")
    footprints_path = os.path.join(work_dir, "footprints.geojson")
    _write_geojson(parcels_path, [PARCEL] + SURROUNDING_PARCELS)
    _write_geojson(footprints_path, [BUILDING])

    # Set before config is imported. Placeholder keys override any real ones in .env,
    # so a missed stub fails instead of calling a paid API.
    os.environ.update({
        "ARCGIS_CLIENT_ID": "fixture", "ARCGIS_CLIENT_SECRET": "fixture",
        "ARCGIS_FEATURE_LAYER_URL": "https://example.invalid/FeatureServer/0",
        "AZURE_MAPS_KEY": "fixture", "GOOGLE_MAPS_KEY": "fixture", "GPXZ_API_KEY": "fixture",
        "DATABASE": os.path.join(work_dir, "fixture.db"),
        "PARCELS_GEOJSON_PATH": parcels_path,
        "BUILDING_FOOTPRINTS_PATH": footprints_path,
    })
    os.chdir(ROOT)
    import generation
    import geometry
    import locations_of_concern
    import mapping
    import pdf_export
    import report_builder
    import report_render

    image_dir = os.path.join(output_dir, "images")
    os.makedirs(image_dir, exist_ok=True)
    computed = report_builder.compute_report(
        LAT, LON, None if no_parcel else PARCEL, BUILDING, image_dir,
        geometry=geometry,
        mapping=_fixture_mapping(mapping),
        elevation=SimpleNamespace(compute_site_slope_degrees=lambda *args, **kwargs: (8.4, 12.6)),
        streetview=SimpleNamespace(fetch_streetview_image=lambda *args, **kwargs: (
            _image_bytes((640, 400), (128, 142, 160), 2, "JPEG"), "OK",
        )),
        arcgis_public=_fixture_arcgis_public(),
        locations_of_concern=_fixture_locations_of_concern(locations_of_concern),
        parcels_path=parcels_path, map_settings=map_settings,
    )
    print(f"generated report ({'; '.join(computed['notes']) or 'no notes'})")
    report_builder.copy_report_assets(image_dir)

    data = generation.version_data(computed)
    data.update({f"map_{name}": int(value) for name, value in (map_settings or {}).items()})
    report = report_render.version_report_view(data)
    context = report_render.build_context(ATTRIBUTES, report, lat=LAT, pdf_link="report.pdf")
    html_path = os.path.join(output_dir, "index.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(report_render.render_html(context, template))

    pdf_path = os.path.join(output_dir, "report.pdf")
    pdf_export.html_file_to_pdf(html_path, pdf_path)
    print(f"wrote {pdf_path}")
    if pages:
        page_paths = render_pages(pdf_path, os.path.join(output_dir, "pages"))
        print(f"wrote {len(page_paths)} page images to {os.path.join(output_dir, 'pages')}")
    return pdf_path


def main():
    parser = argparse.ArgumentParser(description="Generate a property report from fake data, offline.")
    parser.add_argument("output_dir", nargs="?", default="export/fixture")
    parser.add_argument("--pages", action="store_true", help="Also render each PDF page to a PNG (needs pymupdf).")
    parser.add_argument("--no-parcel", action="store_true", help="Generate as if no parcel was found for the property.")
    parser.add_argument("--template", choices=["home", "vacant_land"], default="home",
                        help="Report template to render.")
    parser.add_argument("--hide-parcels", action="store_true", help="Leave the parcel outlines off the map.")
    parser.add_argument("--hide-footprints", action="store_true", help="Leave the building footprint off the map.")
    parser.add_argument("--zoom", type=int, default=18, help="Zoom level of the map (default 18).")
    args = parser.parse_args()
    map_settings = {"show_parcels": not args.hide_parcels, "show_footprints": not args.hide_footprints,
                    "zoom": args.zoom}
    generate(args.output_dir, pages=args.pages, no_parcel=args.no_parcel, template=args.template,
             map_settings=map_settings)


if __name__ == "__main__":
    main()
