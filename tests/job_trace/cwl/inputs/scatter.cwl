#!/usr/bin/env cwl-runner
# One job per file.
cwlVersion: v1.2
class: Workflow
requirements:
  ScatterFeatureRequirement: {}
inputs:
  files: File[]
outputs: []
steps:
  count:
    run:
      class: CommandLineTool
      baseCommand: ["true"]
      inputs:
        file: File
      outputs: []
    scatter: file
    in: {file: files}
    out: []
