#!/usr/bin/env cwl-runner
# One input of every kind the `job` record describes.
cwlVersion: v1.2
class: CommandLineTool
baseCommand: ["true"]
inputs:
  raster: File
  tiles: File[]
  depth: int
  ratio: double
  name: string
  mode: {type: {type: enum, symbols: [fast, exact]}}
  verbose: boolean
  bands: int[]
  folder: Directory
  options: {type: {type: record, fields: {level: int}}}
  mask: File?
outputs: []
