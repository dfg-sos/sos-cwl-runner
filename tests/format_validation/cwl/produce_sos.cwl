# produce.cwl with the field of the retired cwl vocabulary, sos:expectedCRS, which the runner ignores.
cwlVersion: v1.2
class: CommandLineTool
$namespaces: {eo: "https://dfg-sos.github.io/ontologies/eo-formats#", sos: "https://dfg-sos.github.io/ontologies/cwl#"}
baseCommand: [sh, -c, 'echo "{\"type\": \"FeatureCollection\", \"features\": []}" > out.tif']
inputs: []
outputs:
  raster:
    type: File
    format: eo:GeoTIFF   # GeoTIFF label, but content is GeoJSON
    sos:expectedCRS: "EPSG:4326"
    outputBinding: {glob: out.tif}
