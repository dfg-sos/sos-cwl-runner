# Writing an extension
Subclass [`sos_cwl.core.extension.Extension`](../src/sos_cwl/core/extension.py), override the hooks you
need and register the class in your distribution's `pyproject.toml`:
```toml
[project.entry-points."sos_cwl.extensions"]
my-extension = "my_package:MyExtension"
```
The core finds installed extensions there and never imports them itself. An extension imports only
`sos_cwl.core` and the extensions it [requires](#dependencies) (checked by
[`tests/core/test_layering.py`](../tests/core/test_layering.py)). The extensions in
[`src/sos_cwl/extensions/`](../src/sos_cwl/extensions/) are examples.

## Hooks

| Hook | When |
|---|---|
| `add_arguments(group)`, `configure(args)` | building and parsing cwltool's arguments; the core creates the group, titled `title` (or `name`), and records its arguments in the trace; prefix the flags with the name (`--format-...`); `configure` raises `UsageError` for invalid combinations |
| `requested(args)`, `apply_defaults(args)` | after parsing, before any `configure`: whether its own flags turn it on; if not, but a requested extension requires it, set the flag that turns it on (see [below](#dependencies)) |
| `on_tool(tool)` | every CommandLineTool cwltool constructs (load time) |
| `before_job(ctx) -> Verdict` | before a job's command; `Verdict.fail(...)` ends the step `permanentFail` without running it |
| `after_job(ctx, outputs) -> Verdict` | after its command ran, with its outputs, or `None` if collecting them failed (e.g. a killed command left none; the step fails anyway); `Verdict.fail(...)` fails the step |
| `active` | only active extensions get the job hooks, so an inactive one costs nothing at run time; a job hook that raises fails the step like `Verdict.fail` (logged with its traceback), and the other extensions' hooks still run |
| `close()` | after the run |
| `add_lint_arguments(group)`, `lint(document, args) -> LintResult` | `sos-cwl-lint` |

`active` is `False` in the base class: an extension turns it on itself, best by a flag that defaults to off, as
the extensions here do (`--format-validation off`, `--resource-demand off`).

## Dependencies
An extension names the extension classes it needs in `requires` (`requires = (JobTraceExtension,)`) and gets
their instances with `self.dependency(JobTraceExtension)`, typed, to use what they offer (resource-demand:
`self.dependency(JobTraceExtension).measured(ctx)`). When an extension is `requested`, the core turns on what it
requires, transitively, by calling their `apply_defaults(args)` (logged: `resource-demand turns on job-trace`), and
gives it their instances, before it calls any `configure`. `apply_defaults` sets only the flag that
turns the extension on, so settings the user gave it stay; the `run` record shows the arguments as turned on. The
base class raises `UsageError`: an extension that can be required overrides it. The core calls the extensions'
`configure` and hooks in dependency order, each after those it requires.

## `JobContext`
The job hooks get `ctx`, one [`JobContext`](../src/sos_cwl/core/extension.py) per job:
- `step`, `name` (the job's), `tool`, `inputs` (the bound input values by port), `resolve(location)` for
  the host path of a staged file;
- `record(kind, **fields)` adds an observation of the job to the [run trace](trace.md) (a no-op without
  `--trace`); `with ctx.timed(kind, **fields) as rec:` one with the duration of the `with` body (`rec`
  takes more fields); `trace_job_dir` is where files of the job go, relative to the trace's directory `trace_dir`
  (with `--trace`).

It compares and hashes by identity, so an extension can key what it keeps of a job on it.

Helpers for reading CWL documents and values (loading a document, its tools and `$namespaces`, the
File objects of a value) are in [`sos_cwl.core.cwl_helpers`](../src/sos_cwl/core/cwl_helpers.py). How the hooks
attach to cwltool: [core.md](core.md).
