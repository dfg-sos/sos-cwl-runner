cwlVersion: v1.2
class: CommandLineTool
doc: Killed (SIGKILL, as by the OOM killer) before writing its output, so collecting the output fails.
baseCommand: [sh, -c, 'kill -9 $$']
inputs: []
outputs:
  out: {type: File, outputBinding: {glob: out.txt}}
