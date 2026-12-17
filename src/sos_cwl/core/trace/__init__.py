"""The run trace (`--trace`, `--trace-file FILE.jsonl`): what happened in a run, one JSON object per line.

Every record has `record` (its kind) and `run_id`. The core writes `run` (environment, versions, arguments),
`cached` and `hook` (how long an extension's job hook took); extensions add their own observations through
`JobContext.record`. Records of one run join on `run_id`, `step` and `job`.
Files of a job go to `<trace>/<run_id>/<job>/` (`JobContext.trace_job_dir`), `<trace>` the trace's name without its
extension, and are named relative to the trace's directory.

    writer.py   TraceWriter: its arguments, appends the records
    run.py      RunTrace: the `run` record, what a run was started with
"""

from .run import RunTrace
from .writer import TraceWriter

__all__ = ["RunTrace", "TraceWriter"]
