# The run trace
`sos-cwl-runner --trace` writes a trace of the run, for analysing it afterwards, to
`<workflow>-<YYYYmmdd-HHMMSS>.jsonl` in the current directory; `--trace-file FILE.jsonl` appends it to that file
instead. One JSON object per line, each with `record` and `run_id` (`--run-id`, default random). Several runs can
append to the same file; their records stay apart by `run_id`. Records of one run join on `run_id`, `step` (the
workflow step id) and `job` (cwltool's unique job name, `_2`, `_3`… for scatter elements).

## Records
The core writes:

| `record` | Fields |
|---|---|
| `run` | the first of a run: versions (cwltool, cwl-utils, schema-salad, and each extension's distribution with its requirements), extensions, arguments (the core's and every extension's, not cwltool's), wall_time, python, host, platform, machine, processor, cpu_count |
| `job` | step, job, t_start, t_end (ns, monotonic), duration_ms: the whole job as cwltool runs it (staging, for containers image pull and start-up, the command, collecting outputs including the `after_job` hooks; `before_job` hooks run before it); exit_code (of the command; `null` if none ran, negative if killed by that signal), status (cwltool's: `success`, `permanentFail`, ...), command_ms (from starting the command to its exit, container start-up included), peak_memory_bytes (see [below](#peak-memory); `null` if not sampled, or if the command was too small and short to measure), stdout and stderr (the job's [logs](#the-jobs-logs); `null` where the tool declares the stream), inputs (see [below](#the-jobs-inputs)) |
| `hook` | extension, hook (`before_job`/`after_job`), step, job, failed, t_start, t_end, duration_ms: one extension hook for one job |
| `cached` | step (a `--cachedir` hit; no hooks run) |

The extensions add their own (`check`, `skip`: [format-validation](extensions/format-validation.md);
`demand`: [resource-demand](extensions/resource-demand.md)).

## The jobs' inputs
`inputs` in the `job` record is what plain CWL knows about each input of the job, for any tool, read from the CWL
values before the job runs, without opening a file: `{port: entry}`, the entry `null` for an optional input without
a value. An entry has the port's `type` as written in CWL (`File`, `File[]`, `int`, ..., without `?`) and, by type:

| Type | Entry |
|---|---|
| `File` | `size` (bytes, as cwltool gives it), `format` (IRI, or `null`) |
| `File[]` | `count`, `size` (the sum; `null` if a File has none) |
| other arrays | `length` |
| `int`, `long`, `float`, `double`, `string`, `enum`, `boolean` | `value` |
| `Directory`, `record`, unions, ... | `type` only |

```json
"inputs": {"features": {"type": "File", "size": 65011712, "format": "https://dfg-sos.github.io/ontologies/eo-formats#GeoPackage"},
           "partitionDepth": {"type": "int", "value": 3},
           "tiles": {"type": "File[]", "count": 64, "size": 812345344}}
```

## The jobs' logs
What a job writes to a stream its tool does not declare (`stdout:`, `stderr:`) goes to a file of its own
next to the trace, not to cwltool's stderr, where the output of parallel jobs mixes:
`FILE.logs/<run_id>/<job>/stdout.log` and `stderr.log`. The `job` record names them, relative to the
trace's directory, so a trace and its logs can be moved together. Declared streams stay as in cwltool
(an output, or discarded). With `--trace`, a tool's own output therefore no longer shows in the terminal;
cwltool's `--log-dir` does not work with it.

A tool's own figures on stdout join what was measured of it:
```python
import json
from pathlib import Path

trace = Path("run.jsonl")
for r in map(json.loads, trace.open()):
    if r["record"] == "job" and r["stdout"]:
        print(r["job"], r["peak_memory_bytes"], r["command_ms"], (trace.parent / r["stdout"]).read_text())
```

## Peak memory
`peak_memory_bytes` is the largest of three lower bounds of the command's peak resident memory:
- the summed memory of its process tree, sampled every 20 ms: covers tools whose processes add up;
- the peak of its largest process seen in a sample (`VmHWM`, recorded by the kernel): a process seen once gives
  its true peak, however short;
- the peak of its largest process, recorded by the kernel for the command once it exited (`ru_maxrss`): covers
  processes that started and exited between two samples (Apptainer's image unpacking). A small Python process
  (`memory_wrapper.py`) in front of the command reads it, since the runner's own child would inherit the runner's
  peak. The command still inherits the memory of the wrapper's process (~8 MiB, counted with a margin of 4 MiB), so
  a smaller command that is also shorter than a sample gets `null`. cwltool's log shows the wrapper in front of each command line, and command_ms includes its
  start (~20 ms).

One sampler process samples all jobs of a run, so a busy runner does not slow the sampling; a round over many
large trees still takes longer than 20 ms. Containers of a Docker or Podman daemon are not in the command's
tree; for them it is `null`. udocker runs them as children, so its jobs are measured.
Memory is measured on Linux only (it reads `/proc`); elsewhere `peak_memory_bytes` is `null`.
