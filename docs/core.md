# The core
The core runs cwltool unmodified and adds two things to every job: the extensions' hooks and, with
`--trace`, the run trace. It neither forks nor patches cwltool. It uses one documented extension point,
the tool factory in `LoadingContext`, and replaces methods on each job object cwltool creates. That
works because cwltool is pure Python and calls those methods through the instance.

Everything below refers to the pinned cwltool 3.3.20260925135507. A cwltool upgrade must re-check
these points; the [tests](#tests) do.

## Modules
```
src/sos_cwl/core/
  cli/runner.py    sos-cwl-runner: parses the arguments, writes the `run` record, starts cwltool
  cli/lint.py      sos-cwl-lint: the extensions' design-time checks
  runtime.py       Runtime: one run; its tool factory makes every CommandLineTool an
                   ExtensibleCommandLineTool, which gives each job a JobContext, a JobTrace and JobHooks
  hooks/job.py     JobHooks: the extensions' before_job and after_job of one job
  trace/writer.py  TraceWriter: appends the records
  trace/run.py     RunTrace: the `run` record
  trace/job.py     JobTrace: the `job` record and the job's logs
  trace/inputs.py  what CWL knows about a job's inputs, for its `job` record
  trace/memory.py  MemorySampler: the peak memory of the commands' process trees, from a process of its own
  trace/memory_wrapper.py  wraps each command to trace its memory: the kernel's peak of its largest process
  extension.py     the extension API: Extension, JobContext, Verdict, ...
  cwl_helpers.py   reading CWL documents and values, for the extensions and the core
  cache.py         released files (vocabularies, probes), downloaded once into the user's cache
```
`cli/` uses `runtime.py`, which connects `hooks/` and `trace/`; those two know nothing of each other
and work on the job's `JobContext` from `extension.py`. Per job there is one `JobContext`: the
extensions' hooks get it, and the records of the job (`hook`, `job`, the extensions' own) go through it.

## Extension hooks

| Hook | Where the core attaches | What it relies on |
|---|---|---|
| `on_tool(tool)` | `LoadingContext.construct_tool_object = Runtime.make_tool`: every `CommandLineTool` becomes an `ExtensibleCommandLineTool`; other classes go to cwltool's `default_make_tool` | cwltool builds every process through this factory, workflow steps included (`load_tool.py`, `workflow.py`) |
| `before_job(ctx)` | `ExtensibleCommandLineTool.job()` calls cwltool's `job()` and runs the hook on each job before yielding it | the yielded `JobBase` already holds the bound inputs (`j.builder.job`) and the path mapper |
| `after_job(ctx, outputs)` | the job's `collect_outputs` is replaced by a wrapper that collects as before, then runs the hook; if collecting raises, it runs the hook with `None` and raises again | `JobBase._execute` calls `self.collect_outputs(...)` after the command, also after a failed one; outputs carry their `format` |

### Failing a step
- **Before the job:** the core calls `j.output_callback({}, "permanentFail")` and does not yield the
  job. The command never runs, the step ends `permanentFail`, and steps that do not depend on it still run.
- **After the job:** the wrapper raises `WorkflowException`. `JobBase._execute` catches it, so the
  step ends `permanentFail` with the extensions' reasons as message.

## Tracing (`--trace`)
The records and the logs themselves: [trace.md](trace.md).


| What | Where the core attaches | What it relies on |
|---|---|---|
| `job` record | the job's `run` is replaced by a wrapper that times it | both executors call `job.run(runtime_context)` (`executors.py`) |
| exit_code, command_ms, peak memory | the job's private `_execute(runtime, env, runtimeContext, monitor_function)` is replaced by a wrapper that passes its own `monitor_function`. Where it samples memory it puts memory_wrapper.py in front of the command (`runtime`, ahead of the container's command line) and replaces cwltool's (local jobs and udocker: a psutil walk every second, only logged; Apptainer gets none) and logs the same "Max memory used" line; otherwise it calls cwltool's (Docker, Podman: `stats`, and removing the cidfile) | `_job_popen` calls `monitor_function(sproc)` right after starting the command and before `sproc.wait()`, for every kind of job |
| status | the job's `output_callback` is wrapped | `JobBase._execute` calls `self.output_callback(outputs, processStatus)` inside `run` |
| the job's logs | where the tool declares no `stdout`/`stderr`, the job's `stdout`/`stderr` is set to an absolute path in the run's logs directory | `_execute` joins `base_path_logs` (the output directory, or `--log-dir/<job>`) with it, so an absolute path is used as is; with `--log-dir` cwltool would then copy the file onto itself, so the two exclude each other |

## Jobs
- **Step and job names:** `step` is `runtimeContext.name` (the workflow step id), or the tool's short id
  when a tool is run directly. `job` is cwltool's unique job name (`_2`, `_3`, … for scatter elements).
- **Files:** `File.path` in the bound inputs is the staged path, which for container jobs is the path
  inside the container; `JobContext.resolve(location)` returns the host path via
  `j.pathmapper.mapper(location).resolved`. Collected outputs have `file://` locations on the host and
  the `format` the tool declares. Namespaced fields on ports (e.g. `eo:crs`) are kept in
  `tool["inputs"]` / `tool["outputs"]`, keyed by the expanded IRI
  (`https://dfg-sos.github.io/ontologies/eo-formats#crs`).
- **Container jobs** (`DockerCommandLineJob`) go through the same hooks. The `job` duration covers the
  whole `docker run`, including container start-up and, the first time, the image pull. A Docker or
  Podman daemon runs the container outside the process tree that is sampled, so for those jobs
  `peak_memory_bytes` is `null`; udocker runs it as a child, so its jobs are sampled.
- **Cache hits** (`--cachedir`): cwltool yields a `CallbackJob` instead of a `JobBase`. Nothing is
  executed, so no hooks run; the core writes a `cached` record.
- **Without `--trace` and active extensions** the job is yielded unchanged: the run is plain cwltool.

## Tests
- [`tests/core/test_runner.py`](../tests/core/test_runner.py): all hooks with a recording extension,
  failing before and after a job, cache hits, the trace.
- [`tests/core/trace/`](../tests/core/trace/): the writer, the `run` record, the `job` record (exit
  code, status, command time, peak memory, logs, inputs, also with `--parallel`), memory sampling.
- [`tests/core/test_layering.py`](../tests/core/test_layering.py): the core imports no extension, and
  no extension another.
- [`tests/format_validation/test_runner.py`](../tests/format_validation/test_runner.py): host jobs
  with a mocked format service.
- `tests/format_validation/test_integration.py::test_container_jobs_are_checked`: Docker jobs against
  a running service (`-m integration`).
