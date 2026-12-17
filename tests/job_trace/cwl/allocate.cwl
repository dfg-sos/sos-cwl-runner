cwlVersion: v1.2
class: CommandLineTool
doc: Holds `mib` MiB in a grandchild process (sh -> python3) for 0.3 s, then exits with `code`.
baseCommand: [sh, -c, 'python3 -c "import time; b = b''x'' * ($0 * 2**20); time.sleep(0.3)" && exit $1']
inputs:
  mib: {type: int, inputBinding: {position: 1}}
  code: {type: int, default: 0, inputBinding: {position: 2}}
outputs: []
