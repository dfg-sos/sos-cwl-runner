"""Job trace (`--job-trace`, turns on --trace): a `job` record per job, with its durations, exit code, status, peak
memory (Linux) and inputs; `measured(ctx)` gives the measurement to the extensions that require job-trace. With
`--job-trace-logs`, what a job writes to a stream its tool does not declare goes to a file of its own next to the
trace; with `--job-trace-memory-series`, every memory sample of every process of its command too. Turned on by the
extensions that require it (resource-demand).
"""

from __future__ import annotations

import argparse
import logging
import sys
from weakref import WeakKeyDictionary

from cwltool.command_line_tool import CommandLineTool
from cwltool.docker import DockerCommandLineJob
from cwltool.job import JobBase

from sos_cwl.core.extension import Extension, JobContext, UsageError, Verdict

from .job import CommandMeasurement, JobTrace
from .memory import INTERVAL_MS, MemorySampler

_logger = logging.getLogger("cwltool")


class JobTraceExtension(Extension):
    name = "job-trace"
    title = "job trace (how each job ran)"

    def __init__(self) -> None:
        self.enabled = False
        self.log_streams = False  # --job-trace-logs
        self.memory_series = False  # --job-trace-memory-series
        self.memory_interval_ms = INTERVAL_MS  # --job-trace-memory-interval
        self.user_space_docker = False  # udocker runs containers as children of the command, so they are sampled
        self.memory_sampler: MemorySampler | None = None  # started with the first tool, on Linux
        # job -> what is measured of its command. Weak: the entry goes with the job.
        self.measurements: WeakKeyDictionary[JobContext, CommandMeasurement] = WeakKeyDictionary()

    # ---- runtime
    def add_arguments(self, group: argparse._ArgumentGroup) -> None:
        group.add_argument(
            "--job-trace",
            action="store_true",
            help="Add a `job` record per job to the run trace (turns on --trace): durations, exit code, status, peak "
            "memory (Linux), inputs.",
        )
        group.add_argument(
            "--job-trace-logs",
            action="store_true",
            help="Write what a job writes to a stdout or stderr its tool does not declare to <trace>/<run id>/<job>/ "
            "next to the trace, not to the terminal; the `job` record names the files (turns on --job-trace; not with "
            "--log-dir).",
        )
        group.add_argument(
            "--job-trace-memory-series",
            action="store_true",
            help="Write every memory sample of every process of a job's command to "
            "<trace>/<run id>/<job>/memory.csv: t_ns, pid, ppid, name, rss_bytes, hwm_bytes; the `job` record names "
            "the file (turns on --job-trace; Linux only).",
        )
        group.add_argument(
            "--job-trace-memory-interval",
            metavar="MS",
            type=float,
            default=INTERVAL_MS,
            help="Milliseconds between two memory samples of a job's command (default %(default)s): shorter catches "
            "shorter peaks of the summed memory, longer makes smaller memory series.",
        )

    def requested(self, args: argparse.Namespace) -> bool:
        return args.job_trace or args.job_trace_logs or args.job_trace_memory_series

    def apply_defaults(self, args: argparse.Namespace) -> None:
        args.job_trace = True

    def configure(self, args: argparse.Namespace) -> None:
        self.enabled = self.requested(args)
        self.log_streams = args.job_trace_logs
        self.memory_series = args.job_trace_memory_series
        self.memory_interval_ms = args.job_trace_memory_interval
        if self.memory_interval_ms <= 0:
            raise UsageError("--job-trace-memory-interval must be positive")
        if self.memory_series and sys.platform != "linux":
            raise UsageError("--job-trace-memory-series reads /proc: Linux only")
        if self.log_streams and args.log_dir:  # cwltool would copy each job's logs onto themselves
            raise UsageError("--job-trace-logs does not work with --log-dir")
        if self.enabled and not args.trace:
            args.trace = True
            _logger.info("job-trace turns on --trace")
        self.user_space_docker = bool(args.user_space_docker_cmd)

    @property
    def active(self) -> bool:
        return self.enabled

    def on_tool(self, tool: CommandLineTool) -> None:
        # Not in configure: a later argument error would leave the sampler behind.
        if self.enabled and self.memory_sampler is None and sys.platform == "linux":
            self.memory_sampler = MemorySampler(self.memory_interval_ms)

    def before_job(self, ctx: JobContext) -> Verdict:
        job_trace = JobTrace.attach(
            ctx, self.sampler(ctx.job), log_streams=self.log_streams, memory_series=self.memory_series
        )
        self.measurements[ctx] = job_trace.measured
        return Verdict.ok()

    def measured(self, ctx: JobContext) -> CommandMeasurement:
        """What was measured of the command of the job of `ctx`; complete from `after_job` on."""
        return self.measurements[ctx]

    def sampler(self, job: JobBase) -> MemorySampler | None:
        """The memory sampler of `job`, if its command's processes descend from the one cwltool starts: not so for
        the containers of a Docker or Podman daemon; udocker runs them as children."""
        if isinstance(job, DockerCommandLineJob) and not self.user_space_docker:
            return None
        return self.memory_sampler

    def close(self) -> None:
        if self.memory_sampler:
            self.memory_sampler.close()
