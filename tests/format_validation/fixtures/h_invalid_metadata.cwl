# Fixture H: a GeoTIFF output annotated with eo:geometryType, which raster formats do not support.
# In metadata and content mode the service rejects the request (400) -> error: fails by default, a warning with
# --format-service-error warn. Basic mode sends no metadata and passes.
cwlVersion: v1.2
$namespaces: {eo: "https://dfg-sos.github.io/ontologies/eo-formats#"}
$schemas: [https://dfg-sos.github.io/ontologies/eo-formats.owl]
class: CommandLineTool
baseCommand: cp
arguments: [$(inputs.src.path), out.tif]
inputs: {src: File}
outputs:
  raster:
    type: File
    format: eo:GeoTIFF
    eo:geometryType: Point
    outputBinding: {glob: out.tif}
