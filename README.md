# SOS CWL Runner
Unmodified [cwltool](https://github.com/common-workflow-language/cwltool) with the CWL extensions of
the DFG project SOS: format validation of the real files and the resource demand of tools, plus a trace
of each run for analysing it afterwards.

## Quick start
```sh
uv sync
uv run sos-cwl-runner workflow.cwl job.yml                         # plain cwltool
uv run sos-cwl-runner --job-trace workflow.cwl job.yml             # also: a trace of how each job ran
uv run sos-cwl-runner --format-validation fail workflow.cwl job.yml   # validate each step's files (needs the service)
uv run sos-cwl-lint workflow.cwl                                   # design-time checks
```
- `sos-cwl-runner` accepts every cwltool flag, plus each extension's flags; without them it behaves like
  plain cwltool. `uv run sos-cwl-runner --help` lists the extensions' flags.
- `--trace` writes one JSON record per run, hook and extension observation to
  `<workflow>-<YYYYmmdd-HHMMSS>.jsonl` (`--trace-file FILE.jsonl` to append to a file of your choice). See
  [the run trace](docs/trace.md).
- `sos-cwl-lint` runs the design-time checks of all extensions (`--extension NAME` for some); exit code 1
  on errors (`--strict`: also on warnings).

## Extensions
All are off by default; an extension turns on those it requires (resource-demand: job-trace).

| Extension | Design time (`sos-cwl-lint`) | Run time (`sos-cwl-runner`) | Docs |
|---|---|---|---|
| `job-trace` | – | a `job` record per job: durations, exit code, peak memory, inputs; with `--job-trace-logs` its stdout and stderr, with `--job-trace-memory-series` the memory of each process over time | [job-trace.md](docs/extensions/job-trace.md) |
| `format-validation` | connected ports have compatible formats | validate the real files of each step with the [SOS File Format Service](https://github.com/dfg-sos/file-format-service) | [format-validation.md](docs/extensions/format-validation.md) |
| `resource-demand` | parametric dependency annotations are valid; shown as Big O | log the annotated demand and the measured inputs of each job | [resource-demand.md](docs/extensions/resource-demand.md) |

The extension fields (`eo:crs`, `rd:complexityVariables`, `rd:ramDemand`, ...) and the
vocabularies they refer to are defined at [dfg-sos.github.io/ontologies](https://dfg-sos.github.io/ontologies/).

## Documentation
| | |
|---|---|
| [docs/trace.md](docs/trace.md) | the run trace: its records, the jobs' logs, peak memory |
| [docs/extensions/](docs/extensions/) | each extension: its annotations, flags and records |
| [docs/writing-extensions.md](docs/writing-extensions.md) | writing an extension: the hooks, `JobContext`, registering it |
| [docs/core.md](docs/core.md) | the core: its modules, how it hooks into cwltool (no fork) |
| [docs/development.md](docs/development.md) | the repository's layout, tests, pinned versions |
