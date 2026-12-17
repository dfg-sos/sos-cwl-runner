cwlVersion: v1.2
class: CommandLineTool
doc: Declares its stdout as an output, not its stderr.
baseCommand: [sh, -c, 'echo "out $0"; echo "err $0" >&2']
stdout: said.txt
inputs:
  text: {type: string, inputBinding: {position: 1}}
outputs:
  said: {type: stdout}
