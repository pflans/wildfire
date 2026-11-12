"""Property owner names from the counties' public parcel services.

The statewide UGRC parcel files (config.PARCELS_GEOJSON_PATHS) have no owner names, so the
owner comes from the county's own parcel layer: the one behind Summit County's Parcel
Viewer, and Wasatch County's parcel layer. Lookups go by parcel ID, never by point: one
point on a condo building hits every unit, each with its own owner.
"""
import requests

import config

SUMMIT_FIPS = 49043
WASATCH_FIPS = 49051


def _join(*names):
    """The owner names in one line, without blanks and "% <name>" (in care of) entries."""
    names = [" ".join(n.split()) for n in names if n and n.strip()]
    return ", ".join(n for n in names if not n.startswith("%")) or None


# FIPS -> (layer URL, parcel ID field, function of a feature's attributes -> owner)
COUNTIES = {
    SUMMIT_FIPS: (
        config.SUMMIT_OWNERS_LAYER_URL, "OwnershipTable_SERIAL",
        lambda a: _join(a.get("OwnershipTable_OWNER")),
    ),
    WASATCH_FIPS: (
        config.WASATCH_OWNERS_LAYER_URL, "TaxParcel",
        lambda a: _join(a.get("Name1"), a.get("Name2")),
    ),
}


def lookup_owner(parcel, timeout=20):
    """The owner of a parcel feature from config.PARCELS_GEOJSON_PATHS, or None when its
    county has no owner layer, it has no parcel ID, or the county has no owner for it.
    Raises when the county's service fails."""
    props = parcel.get("properties") or {}
    parcel_id = (props.get("PARCEL_ID") or "").strip()
    county = COUNTIES.get(props.get("FIPS"))
    if county is None or not parcel_id:
        return None
    url, id_field, owner = county
    escaped = parcel_id.replace("'", "''")
    response = requests.get(
        f"{url}/query",
        params={
            "where": f"{id_field} = '{escaped}'",
            "outFields": "*",
            "returnGeometry": "false",
            "f": "json",
        },
        timeout=timeout,
    )
    data = response.json()
    if "features" not in data:
        raise RuntimeError(f"owner layer query failed: {data.get('error', data)}")
    owners = {owner(f["attributes"]) for f in data["features"]} - {None}
    return ", ".join(sorted(owners)) or None
