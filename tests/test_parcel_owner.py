"""parcel_owner: owner names from the Summit and Wasatch county parcel layers, by parcel ID."""
from unittest.mock import MagicMock

import pytest

import config
import parcel_owner


def parcel(fips, parcel_id):
    return {"geometry": None, "properties": {"FIPS": fips, "PARCEL_ID": parcel_id}}


@pytest.fixture
def get(monkeypatch):
    def respond(features=None, body=None):
        response = MagicMock()
        response.json.return_value = body if body is not None else {
            "features": [{"attributes": a} for a in features or []]}
        mock.return_value = response
        return mock

    mock = MagicMock()
    monkeypatch.setattr(parcel_owner.requests, "get", mock)
    mock.respond = respond
    return mock


def test_summit_owner_by_serial(get):
    get.respond([{"OwnershipTable_SERIAL": "PE-2-214", "OwnershipTable_OWNER": "STOUT PAUL DOUGLAS"}])
    assert parcel_owner.lookup_owner(parcel(49043, "PE-2-214")) == "STOUT PAUL DOUGLAS"
    url, = get.call_args.args
    assert url == f"{config.SUMMIT_OWNERS_LAYER_URL}/query"
    assert get.call_args.kwargs["params"]["where"] == "OwnershipTable_SERIAL = 'PE-2-214'"


def test_wasatch_joins_names_and_drops_in_care_of(get):
    get.respond([{"Name1": "WEHRLE STEPHEN D", "Name2": "WEHRLE LAURA   (JT)"}])
    assert parcel_owner.lookup_owner(parcel(49051, "00-0020-3690")) == (
        "WEHRLE STEPHEN D, WEHRLE LAURA (JT)")
    assert get.call_args.args == (f"{config.WASATCH_OWNERS_LAYER_URL}/query",)
    assert get.call_args.kwargs["params"]["where"] == "TaxParcel = '00-0020-3690'"

    get.respond([{"Name1": "REINDEER CLUB LLC", "Name2": "% HAROLD HOPE"}])
    assert parcel_owner.lookup_owner(parcel(49051, "00-0020-3673")) == "REINDEER CLUB LLC"


def test_duplicate_rows_give_one_owner(get):
    get.respond([{"Name1": "A LLC", "Name2": ""}, {"Name1": "A LLC", "Name2": None}])
    assert parcel_owner.lookup_owner(parcel(49051, "1")) == "A LLC"


def test_no_match_or_blank_owner_is_none(get):
    get.respond([])
    assert parcel_owner.lookup_owner(parcel(49043, "X")) is None
    get.respond([{"OwnershipTable_OWNER": "  "}])
    assert parcel_owner.lookup_owner(parcel(49043, "X")) is None


@pytest.mark.parametrize("props", [
    {"FIPS": 49043, "PARCEL_ID": " "},
    {"FIPS": 49043, "PARCEL_ID": None},
    {"FIPS": 49035, "PARCEL_ID": "1"},  # Salt Lake: no owner layer
    {},
])
def test_no_lookup_without_county_layer_or_id(get, props):
    assert parcel_owner.lookup_owner({"properties": props}) is None
    get.assert_not_called()


def test_quotes_in_the_id_are_escaped(get):
    get.respond([])
    parcel_owner.lookup_owner(parcel(49043, "O'1"))
    assert get.call_args.kwargs["params"]["where"] == "OwnershipTable_SERIAL = 'O''1'"


def test_service_error_raises(get):
    get.respond(body={"error": {"code": 500, "message": "down"}})
    with pytest.raises(RuntimeError, match="owner layer query failed"):
        parcel_owner.lookup_owner(parcel(49043, "PE-2-214"))
