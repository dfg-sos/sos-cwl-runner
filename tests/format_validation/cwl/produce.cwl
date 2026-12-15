cwlVersion: v1.2
class: CommandLineTool
$namespaces: {eo: "https://dfg-sos.github.io/ontologies/eo-formats#"}
baseCommand: [sh, -c, 'echo "{\"type\": \"FeatureCollection\", \"features\": []}" > out.tif']
inputs: []
outputs:
  raster:
    type: File
    format: eo:GeoTIFF   # GeoTIFF label, but content is GeoJSON
    eo:crs: "EPSG:4326"
    outputBinding: {glob: out.tif}
