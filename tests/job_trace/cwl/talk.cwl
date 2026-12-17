cwlVersion: v1.2
class: CommandLineTool
doc: Writes to stdout, stderr and a file; collects everything in its output directory.
baseCommand: [sh, -c, 'echo "out $0"; echo "err $0" >&2; echo "$0" > result.txt']
inputs:
  text: {type: string, inputBinding: {position: 1}}
outputs:
  everything: {type: 'File[]', outputBinding: {glob: '*'}}
