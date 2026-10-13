"""The real job worker (`python -m worker`) with every external service faked, for e2e tests.

    python e2e/fake_worker.py

Generation uses the fixture report's stand-ins (scripts/generate_fixture_report.py): a
synthetic basemap and street view photo, a fire station, a fire perimeter, and locations of
concern. ArcGIS resync always fails. Geometry, report building, storage and the job queue are
the production code. Point PARCELS_GEOJSON_PATH and BUILDING_FOOTPRINTS_PATH at files written
by `write_geojson` so properties at the fixture's LAT, LON find a parcel and a building.
"""
import os
import sys
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import generate_fixture_report as fixture  # noqa: E402  (needs scripts/ on sys.path)

LAT, LON = fixture.LAT, fixture.LON


def write_geojson(parcels_path, footprints_path):
    fixture._write_geojson(parcels_path, [fixture.PARCEL] + fixture.SURROUNDING_PARCELS)
    fixture._write_geojson(footprints_path, [fixture.BUILDING])


def _no_arcgis(*args, **kwargs):
    raise RuntimeError("ArcGIS is not available in e2e tests")


def install_fakes():
    import generation

    generation.mapping = fixture._fixture_mapping(generation.mapping)
    generation.locations_of_concern = fixture._fixture_locations_of_concern(
        generation.locations_of_concern
    )
    generation.arcgis_public = fixture._fixture_arcgis_public()
    generation.arcgis_client = SimpleNamespace(
        get_access_token=_no_arcgis, fetch_all_features=_no_arcgis
    )
    generation.elevation = SimpleNamespace(
        compute_site_slope_degrees=lambda *args, **kwargs: (8.4, 12.6)
    )
    generation.streetview = SimpleNamespace(fetch_streetview_image=lambda *args, **kwargs: (
        fixture._image_bytes((640, 400), (128, 142, 160), 2, "JPEG"), "OK",
    ))


if __name__ == "__main__":
    os.chdir(ROOT)
    install_fakes()
    import worker

    worker.main()
