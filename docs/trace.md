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
| `hook` | extension, hook (`before_job`/`after_job`), step, job, failed, t_start, t_end, duration_ms: one extension hook for one job |
| `cached` | step (a `--cachedir` hit; no hooks run) |

The extensions add their own (`job`, how each job ran: [job-trace](extensions/job-trace.md); `check`, `skip`:
[format-validation](extensions/format-validation.md); `demand`: [resource-demand](extensions/resource-demand.md)).
Files of a job (job-trace's logs) go to `<trace>/<run_id>/<job>/` next to the trace (`run.jsonl`: `run/`), named
in the records relative to the trace's directory, so a trace and its files can be moved together.
