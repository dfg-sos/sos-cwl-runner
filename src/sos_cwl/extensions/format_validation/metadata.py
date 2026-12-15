"""Metadata for `metadata` and `content` mode: the CRS and geometry type the file on a File port must have.

Declare in a CWL document (fields of the EO vocabulary since eo-formats 2.0.0):
    $namespaces: {eo: "https://dfg-sos.github.io/ontologies/eo-formats#"}
    ...
    outputs:
      roads: {type: File, format: eo:GeoJSON, eo:crs: "EPSG:4326", eo:geometryType: LineString}
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

EO = "https://dfg-sos.github.io/ontologies/eo-formats#"

# The service's `expected_metadata` key -> `eo:` field
FIELDS = {"crs": "crs", "geometry_type": "geometryType"}


def _field(port: Mapping[str, Any], name: str) -> str | None:
    """Value of the field `eo:<name>`, or None if it is not set or empty.

    schema-salad expands namespaced keys to the full IRI; the prefixed form is accepted too.
    """
    value = port.get(EO + name, port.get(f"eo:{name}"))
    return str(value) if value not in (None, "") else None


def expected_metadata(port: Mapping[str, Any]) -> dict[str, str]:
    """The port's extension fields as the service's `expected_metadata` keys (only those set)."""
    values = {key: _field(port, name) for key, name in FIELDS.items()}
    return {key: value for key, value in values.items() if value}
