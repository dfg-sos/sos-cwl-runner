# Fixture C: output declares LineString geometry; with points.geojson it fails in metadata and content mode,
# with roads_stray_point.geojson (one Point among the LineStrings) only in content mode, roads.geojson passes.
cwlVersion: v1.2
$namespaces: {eo: "https://dfg-sos.github.io/ontologies/eo-formats#"}
$schemas: [https://dfg-sos.github.io/ontologies/eo-formats.owl]
class: CommandLineTool
baseCommand: cp
arguments: [$(inputs.src.path), out.geojson]
inputs: {src: File}
outputs:
  lines:
    type: File
    format: eo:GeoJSON
    eo:crs: "EPSG:4326"
    eo:geometryType: LineString
    outputBinding: {glob: out.geojson}
