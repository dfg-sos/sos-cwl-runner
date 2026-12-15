"""The metadata of a port: eo:crs and eo:geometryType; the retired sos: fields are ignored."""

from __future__ import annotations

import pytest

from sos_cwl.extensions.format_validation.metadata import EO, expected_metadata

SOS_CWL = "https://dfg-sos.github.io/ontologies/cwl#"  # retired


@pytest.mark.parametrize(
    "port, expected",
    [
        ({EO + "crs": "EPSG:4326", EO + "geometryType": "Point"}, {"crs": "EPSG:4326", "geometry_type": "Point"}),
        ({"eo:crs": "EPSG:4326", "eo:geometryType": "Point"}, {"crs": "EPSG:4326", "geometry_type": "Point"}),  # prefix
        ({SOS_CWL + "expectedCRS": "EPSG:3857", "sos:expectedGeometryType": "Polygon"}, {}),  # retired
        ({EO + "crs": ""}, {}),
        ({EO + "crs": None}, {}),
        ({"format": EO + "GeoTIFF"}, {}),
    ],
)
def test_expected_metadata(port, expected):
    assert expected_metadata(port) == expected
