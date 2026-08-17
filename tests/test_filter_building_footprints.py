import json

from scripts.filter_building_footprints import filter_building_footprints


def _feature(lon, lat, half_size=0.0001):
    coords = [
        [lon - half_size, lat - half_size],
        [lon + half_size, lat - half_size],
        [lon + half_size, lat + half_size],
        [lon - half_size, lat + half_size],
        [lon - half_size, lat - half_size],
    ]
    return {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [coords]}, "properties": {}}


def test_filter_keeps_only_features_near_target(tmp_path):
    near = _feature(-111.6089, 40.7433)
    far = _feature(-100.0, 30.0)
    input_path = tmp_path / "input.geojson"
    input_path.write_text(json.dumps({"type": "FeatureCollection", "features": [near, far]}))
    output_path = tmp_path / "output.geojson"

    count = filter_building_footprints(
        str(input_path), str(output_path), lat=40.7433, lon=-111.6089, radius_deg=0.005
    )

    assert count == 1
    result = json.loads(output_path.read_text())
    assert len(result["features"]) == 1
    assert result["features"][0]["geometry"]["coordinates"][0][0] == near["geometry"]["coordinates"][0][0]


def test_filter_writes_empty_collection_when_nothing_matches(tmp_path):
    far = _feature(-100.0, 30.0)
    input_path = tmp_path / "input.geojson"
    input_path.write_text(json.dumps({"type": "FeatureCollection", "features": [far]}))
    output_path = tmp_path / "output.geojson"

    count = filter_building_footprints(
        str(input_path), str(output_path), lat=40.7433, lon=-111.6089, radius_deg=0.005
    )

    assert count == 0
    result = json.loads(output_path.read_text())
    assert result["features"] == []
