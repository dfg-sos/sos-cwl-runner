cwlVersion: v1.2
class: Workflow
requirements:
  ScatterFeatureRequirement: {}
inputs:
  texts: string[]
  text: string
outputs:
  everything: {type: {type: array, items: {type: array, items: File}}, outputSource: talk/everything}
  said: {type: File, outputSource: declared/said}
steps:
  talk:
    run: talk.cwl
    scatter: text
    in: {text: texts}
    out: [everything]
  declared:
    run: talk-stdout.cwl
    in: {text: text}
    out: [said]
