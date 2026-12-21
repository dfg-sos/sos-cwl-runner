# job-trace
How each job ran: a `job` record per job in the [run trace](../trace.md), and what was measured of its command
(`CommandMeasurement`) for the extensions that require it: `self.dependency(JobTraceExtension).measured(ctx)`, complete
from `after_job` on. Off by default.

```sh
uv run sos-cwl-runner --job-trace workflow.cwl job.yml        # turns on --trace
uv run sos-cwl-runner --job-trace-logs workflow.cwl job.yml   # also the jobs' logs; turns on --job-trace
uv run sos-cwl-runner --job-trace-memory-series workflow.cwl job.yml   # also each job's memory series
uv run sos-cwl-runner --job-trace-memory-interval 100 --job-trace workflow.cwl job.yml   # sample every 100 ms
```
- `--job-trace` adds the `job` records; it turns on `--trace` (to `<workflow>-<YYYYmmdd-HHMMSS>.jsonl`, or the
  `--trace-file`).
- `--job-trace-logs` writes what each job writes to an undeclared stdout or stderr to a file of its own (see
  [below](#the-jobs-logs---job-trace-logs)); it turns on `--job-trace`.
- `--job-trace-memory-series` writes every memory sample of every process of each job's command to a file of its own
  (see [below](#memory-series---job-trace-memory-series)); it turns on `--job-trace`. Linux only.
- `--job-trace-memory-interval MS` sets how often memory is sampled, for the peak and the series (default 20 ms).
- Extensions that need the measurement require it (`requires = (JobTraceExtension,)`) and turn it on:
  resource-demand.

## The `job` record
step, job, t_start, t_end (ns, monotonic), duration_ms: the whole job as cwltool runs it (staging, for containers image pull and start-up, the command, collecting outputs including the `after_job` hooks; `before_job` hooks run before it); exit_code (of the command; `null` if none ran, negative if killed by that signal), status (cwltool's: `success`, `permanentFail`, ...), command_ms (from starting the command to its exit, container start-up included), peak_memory_bytes (see [below](#peak-memory); `null` if not sampled, or if the command was too small and short to measure), stdout and stderr (the job's [logs](#the-jobs-logs---job-trace-logs), with `--job-trace-logs`; `null` without, or where the tool declares the stream), inputs (see [below](#the-jobs-inputs)), memory_series (only with `--job-trace-memory-series`: the job's [memory series](#memory-series---job-trace-memory-series), relative to the trace's directory; `null` if no sample saw a process of the command)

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

## The jobs' logs (`--job-trace-logs`)
With `--job-trace-logs`, what a job writes to a stream its tool does not declare (`stdout:`, `stderr:`) goes to a
file of its own next to the trace, not to cwltool's stderr, where the output of parallel jobs mixes:
`<trace>/<run_id>/<job>/stdout.log` and `stderr.log` (`run.jsonl`: `run/<run_id>/<job>/`). The `job` record names
them, relative to the trace's directory, so a trace and its logs can be moved together. Declared streams stay as in cwltool
(an output, or discarded). With `--job-trace-logs`, a tool's own output therefore does not show in the terminal;
cwltool's `--log-dir` does not work with it. cwltool's `--log-dir` itself only moves the streams a tool declares.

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
- the summed memory of its process tree, sampled every `--job-trace-memory-interval` (20 ms): covers tools whose processes add up;
- the peak of its largest process seen in a sample (`VmHWM`, recorded by the kernel): a process seen once gives
  its true peak, however short;
- the peak of its largest process, recorded by the kernel for the command once it exited (`ru_maxrss`): covers
  processes that started and exited between two samples (Apptainer's image unpacking). A small Python process
  (`memory_wrapper.py`) in front of the command reads it, since the runner's own child would inherit the runner's
  peak. The command still inherits the memory of the wrapper's process (~8 MiB, counted with a margin of 4 MiB), so
  a smaller command that is also shorter than a sample gets `null`. cwltool's log shows the wrapper in front of each command line, and command_ms includes its
  start (~20 ms).

One sampler process samples all jobs of a run, so a busy runner does not slow the sampling; a round over many
large trees still takes longer than 20 ms; a longer interval samples less often.

The container of a Docker or Podman daemon is a child of the daemon, not of the command (`docker run`): its first
process is found through the cidfile cwltool passes to `docker run` and `docker inspect`, and sampled with its
children from then on, besides `docker run` itself. It is found about 150–200 ms after the command started, so a
peak in that time is missed; the kernel's peak covers only `docker run`. Where it is not found (Docker Desktop runs
containers in a VM; a container gone before) the peak is `null`, as `docker run` alone is not the tool. udocker runs
containers as children of the command.
Memory is measured on Linux only (it reads `/proc`); elsewhere `peak_memory_bytes` is `null`.

## Memory series (`--job-trace-memory-series`)
With `--job-trace-memory-series`, the sampler writes what it reads of each process of a command at each sample to
`<trace>/<run_id>/<job>/memory.csv`, which the `job` record names (`memory_series`). It shows which process holds the
memory over time, e.g. a container runtime next to the tool, and the whole memory profile of a job, not only its peak.

| Column | |
|---|---|
| `t_ns` | time of the sample, on the clock of `t_start` and `t_end` in the trace |
| `pid`, `ppid` | the process and its parent, to rebuild the tree (the command's first process has memory_wrapper.py as parent, which is not in the series) |
| `name` | `Name` in `/proc/<pid>/status` |
| `rss_bytes` | `VmRSS`: resident now |
| `hwm_bytes` | `VmHWM`: the process's peak since its exec |

The command line is left out: it holds host paths and input names. The rows come from the reads the peak is sampled
from, so the largest per-sample sum of `rss_bytes`, or the largest `hwm_bytes` if larger, is the sampled part of
`peak_memory_bytes`. One row per process per sample: at 20 ms, a 1 h job with 5 processes gives about 900 000 rows (~30 MB).
The first sample is taken when the command starts, before it may have started its first process; a command shorter
than that has no series (`null`), its peak still comes from the kernel. For a daemon's container the series has
`docker run` from the first sample and the container's processes from when it is found; the container's first
process has the daemon's shim as parent, which is not in the series.

## How it attaches
It replaces methods on each job object cwltool creates (no fork of cwltool, see [core.md](../core.md)), in
`before_job`, before cwltool runs the job.

| What | Where job-trace attaches (in `before_job`) | What it relies on |
|---|---|---|
| `job` record | the job's `run` is replaced by a wrapper that times it | both executors call `job.run(runtime_context)` (`executors.py`) |
| exit_code, command_ms, peak memory | the job's private `_execute(runtime, env, runtimeContext, monitor_function)` is replaced by a wrapper that passes its own `monitor_function`. Where it samples memory it puts memory_wrapper.py in front of the command (`runtime`, ahead of the container's command line) and replaces cwltool's (local jobs and udocker: a psutil walk every second, only logged; Docker, Podman: `stats`, and removing the cidfile, which it then removes itself unless `--cidfile-dir`; Apptainer gets none) and logs the same "Max memory used" line; otherwise (not on Linux) it calls cwltool's | `_job_popen` calls `monitor_function(sproc)` right after starting the command and before `sproc.wait()`, for every kind of job |
| status | the job's `output_callback` is wrapped | `JobBase._execute` calls `self.output_callback(outputs, processStatus)` inside `run` |
| the job's logs (`--job-trace-logs`) | where the tool declares no `stdout`/`stderr`, the job's `stdout`/`stderr` is set to an absolute path in the run's logs directory | `_execute` joins `base_path_logs` (the output directory, or `--log-dir/<job>`) with it, so an absolute path is used as is; with `--log-dir` cwltool would then copy the file onto itself, so the two exclude each other |

## Tests
- [`tests/job_trace/`](../../tests/job_trace/): the `job` record (exit code, status, command time, peak memory,
  logs, inputs, also with `--parallel`), memory sampling and series, a daemon's container (stand-ins for docker).
