"""One cwltool job: its `job` record and logs. `JobTrace.attach` replaces methods of cwltool's job object (no fork of
cwltool, see docs/extensions/job-trace.md) and, with --job-trace-logs, sets the streams its tool does not declare:

    run              the whole job: the `job` record, with the job's inputs (inputs.py) and memory series
    _execute         its monitor_function gets the command's process: exit code, command time, peak memory
                     (`CommandMeasurement`, the memory from the run's `MemorySampler`, also of a daemon's container);
                     replaces cwltool's monitor where it samples, and there puts the sampler's `command_prefix` in
                     front of the command
    output_callback  cwltool's status
    stdout, stderr   where the tool declares none: the job's directory in the trace (`ctx.trace_job_dir`)

It works on the job's `JobContext`: records go through it.
"""

from __future__ import annotations

import functools
import logging
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from sos_cwl.core.extension import JobContext
from sos_cwl.core.trace.writer import duration_ms, now_ns

from .container import DaemonContainer
from .inputs import job_inputs
from .memory import MemorySampler

_logger = logging.getLogger("cwltool")


@dataclass
class CommandMeasurement:
    """What was measured of a job's command: in its `job` record, and for the extensions that require job-trace
    (`JobTraceExtension.measured`)."""

    exit_code: int | None = None  # None: no command ran; negative: killed by that signal (as Popen)
    command_ms: float | None = None  # from starting the command to its exit, container start-up included
    peak_memory_bytes: int | None = None  # None: not sampled (not on Linux, a daemon's container not found)


@dataclass
class JobTrace:
    """How one cwltool job ran; written as its `job` record when it ends."""

    ctx: JobContext
    memory_sampler: MemorySampler | None  # None: not sampled
    measured: CommandMeasurement = field(default_factory=CommandMeasurement)  # complete once the command exited
    status: str | None = None  # cwltool's processStatus (success, permanentFail, ...)
    # the job's logs, relative to the trace's directory; None without --job-trace-logs or where the tool declares it
    stdout_log: str | None = None
    stderr_log: str | None = None
    memory_series: bool = False  # with --job-trace-memory-series: the `memory_series` field
    container: DaemonContainer | None = None  # where a Docker or Podman daemon runs the command, if sampled
    remove_cidfile: bool = False  # what cwltool's monitor does, which `_monitor` replaces where it samples

    @classmethod
    def attach(
        cls, ctx: JobContext, memory_sampler: MemorySampler | None, *, log_streams: bool, memory_series: bool
    ) -> JobTrace:
        """Measure the job of `ctx`, its memory with `memory_sampler` (None: not sampled); with `log_streams` log its
        undeclared streams to `ctx.trace_job_dir`, with `memory_series` write its memory series there."""
        job_trace = cls(ctx, memory_sampler, memory_series=memory_series)
        ctx.job.run = functools.partial(job_trace._run, ctx.job.run)  # type: ignore[method-assign]
        ctx.job._execute = functools.partial(job_trace._execute, ctx.job._execute)  # type: ignore[method-assign]
        if ctx.job.output_callback is not None:
            ctx.job.output_callback = functools.partial(job_trace._output_callback, ctx.job.output_callback)
        if log_streams:
            job_trace._log_undeclared_streams()
        return job_trace

    def _log_undeclared_streams(self) -> None:
        """Write the streams the tool does not declare to `stdout.log` and `stderr.log` in the job's files, not to
        cwltool's stderr, where those of parallel jobs mix; recorded relative to the trace's directory, so a trace and
        its logs can be moved together. cwltool gets the absolute path, so it writes there (creating the directory)
        and copies nothing into the output directory, where an output glob could pick it up."""
        if self.ctx.job.stdout is None:
            self.stdout_log = str(self.ctx.trace_job_dir / "stdout.log")
            self.ctx.job.stdout = str(self.ctx.trace_dir / self.stdout_log)
        if self.ctx.job.stderr is None:
            self.stderr_log = str(self.ctx.trace_job_dir / "stderr.log")
            self.ctx.job.stderr = str(self.ctx.trace_dir / self.stderr_log)

    # ---- the wrappers of cwltool's methods
    def _run(self, run: Callable[..., None], *args: Any, **kwargs: Any) -> None:
        inputs = job_inputs(self.ctx)  # before staging
        with self.ctx.timed("job") as record:
            try:
                run(*args, **kwargs)
            finally:
                record.update(
                    asdict(self.measured),
                    status=self.status,
                    stdout=self.stdout_log,
                    stderr=self.stderr_log,
                    inputs=inputs,
                )
                if self.memory_series:  # null if no sample saw a process (or the command was not sampled)
                    written = (self.ctx.trace_dir / self._series_file).exists()
                    record["memory_series"] = str(self._series_file) if written else None

    @property
    def _series_file(self) -> Path:
        """The job's memory series, relative to the trace's directory."""
        return self.ctx.trace_job_dir / "memory.csv"

    def _execute(self, execute: Callable[..., None], runtime: Any, env: Any, context: Any, monitor: Any = None) -> None:
        """`runtime` is what cwltool puts in front of the command (the container's command line, if any)."""
        if self.memory_sampler:
            self.container = DaemonContainer.of(runtime)
            self.remove_cidfile = not context.cidfile_dir
            runtime = [*self.memory_sampler.command_prefix, *runtime]
        execute(runtime, env, context, functools.partial(self._monitor, monitor))

    def _monitor(
        self, cwltool_monitor: Callable[[subprocess.Popen[str]], None] | None, sproc: subprocess.Popen[str]
    ) -> None:
        t_start = now_ns()
        try:
            # Where we sample, cwltool's monitor (if any) would only sample memory again: once a second across all of
            # the host's processes, or Docker's or Podman's `stats`, which also removes the cidfile.
            if self.memory_sampler:
                series = self.ctx.trace_dir / self._series_file if self.memory_series else None
                self.measured.peak_memory_bytes = self.memory_sampler.wait(sproc, series, self.container)
                if self.container and self.remove_cidfile:
                    self.container.cidfile.unlink(missing_ok=True)
            else:
                if cwltool_monitor is not None:
                    cwltool_monitor(sproc)
                sproc.wait()
        finally:
            self.measured.command_ms = duration_ms(t_start, now_ns())
            self.measured.exit_code = sproc.returncode
        if self.measured.peak_memory_bytes is not None:  # the line cwltool's monitor logs
            _logger.info(
                "[job %s] Max memory used: %iMiB", self.ctx.name, round(self.measured.peak_memory_bytes / 2**20)
            )

    def _output_callback(self, callback: Callable[..., Any], outputs: Any, status: str) -> Any:
        self.status = status
        return callback(outputs, status)
