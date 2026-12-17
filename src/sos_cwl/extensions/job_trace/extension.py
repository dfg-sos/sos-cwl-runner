"""Job trace (`--job-trace`, turns on --trace): a `job` record per job, with its durations, exit code, status, peak
memory (Linux) and inputs; `measured(ctx)` gives the measurement to the extensions that require job-trace. With
`--job-trace-logs`, what a job writes to a stream its tool does not declare goes to a file of its own next to the
trace. Turned on by the extensions that require it (resource-demand).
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
from .memory import MemorySampler

_logger = logging.getLogger("cwltool")


class JobTraceExtension(Extension):
    name = "job-trace"
    title = "job trace (how each job ran)"

    def __init__(self) -> None:
        self.enabled = False
        self.log_streams = False  # --job-trace-logs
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
            help="Write what a job writes to a stdout or stderr its tool does not declare to FILE.logs/<run id>/<job>/ "
            "next to the trace, not to the terminal; the `job` record names the files (turns on --job-trace; not with "
            "--log-dir).",
        )

    def requested(self, args: argparse.Namespace) -> bool:
        return args.job_trace or args.job_trace_logs

    def apply_defaults(self, args: argparse.Namespace) -> None:
        args.job_trace = True

    def configure(self, args: argparse.Namespace) -> None:
        self.enabled = self.requested(args)
        self.log_streams = args.job_trace_logs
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
            self.memory_sampler = MemorySampler()

    def before_job(self, ctx: JobContext) -> Verdict:
        self.measurements[ctx] = JobTrace.attach(ctx, self.sampler(ctx.job), self.log_streams).measured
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
