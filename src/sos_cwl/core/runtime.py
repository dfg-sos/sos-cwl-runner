"""One run inside cwltool: its tool factory makes every CommandLineTool one that traces each job and calls the
extensions' hooks around it.

    Runtime                         one run: extensions, the trace, where the jobs' logs go, the memory sampler
      .make_tool                    cwltool's tool factory -> ExtensibleCommandLineTool, `on_tool`
    ExtensibleCommandLineTool.job   per job: its `JobContext`, then with --trace a `JobTrace` (trace/): the `job`
                                    record and logs; with active extensions `JobHooks` (hooks/): `before_job`,
                                    `after_job`

See docs/core.md for why these hook points (and no fork of cwltool) suffice.
"""

from __future__ import annotations

from collections.abc import Generator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cwltool.command_line_tool import CommandLineTool
from cwltool.context import LoadingContext, RuntimeContext
from cwltool.job import JobBase
from cwltool.process import shortname
from cwltool.workflow import default_make_tool

from .extension import Extensions, JobContext
from .hooks import JobHooks
from .trace import JobTrace, MemorySampler, TraceWriter


@dataclass
class Runtime:
    """Shared state for one cwltool run."""

    extensions: Extensions
    trace: TraceWriter
    memory_sampler: MemorySampler | None  # with --trace

    @property
    def tracing(self) -> bool:
        """With --trace: every job gets a `JobTrace`, also for the plain-cwltool baseline."""
        return self.trace.enabled

    @property
    def trace_dir(self) -> Path:
        """The directory of the trace (with --trace); the `job` records name the logs relative to it."""
        assert self.trace.path is not None
        return self.trace.path.parent

    @property
    def logs_dir(self) -> Path:
        """Where the jobs' logs go, relative to `trace_dir`: `FILE.logs/<run_id>/`. A directory per run, as runs
        appending to the same trace have jobs of the same names."""
        assert self.trace.path is not None
        return Path(self.trace.path.with_suffix(".logs").name, self.trace.run_id)

    # ---- set up by the runner
    def make_tool(self, toolpath_object: Any, loadingContext: LoadingContext) -> Any:
        """For `LoadingContext.construct_tool_object`: our CommandLineTool, everything else as cwltool does."""
        if toolpath_object.get("class") == "CommandLineTool":
            tool = ExtensibleCommandLineTool(toolpath_object, loadingContext, self)
            for ext in self.extensions:
                ext.on_tool(tool)
            return tool
        return default_make_tool(toolpath_object, loadingContext)


class ExtensibleCommandLineTool(CommandLineTool):
    def __init__(self, toolpath_object: Any, loadingContext: LoadingContext, runtime: Runtime) -> None:
        """Built by `Runtime.make_tool`, cwltool's tool factory (cwltool builds no tool objects itself)."""
        super().__init__(toolpath_object, loadingContext)
        self.runtime = runtime

    def job(
        self,
        job_order: Any,
        output_callbacks: Any,
        runtimeContext: RuntimeContext,
    ) -> Generator[Any, None, None]:
        step = runtimeContext.name or shortname(self.tool["id"])
        for j in super().job(job_order, output_callbacks, runtimeContext):
            if not isinstance(j, JobBase):
                if j is not None:  # CallbackJob: cache hit, nothing is executed or checked
                    self.runtime.trace.write("cached", step=step)
                yield j
                continue
            # Without --trace and active extensions nothing is attached: the job runs as in plain cwltool.
            ctx = JobContext(self, j, step, self.runtime.trace)
            if self.runtime.tracing:
                JobTrace.attach(
                    ctx, runtimeContext, self.runtime.trace_dir, self.runtime.logs_dir, self.runtime.memory_sampler
                )
            extensions = self.runtime.extensions.active
            if extensions:
                hooks = JobHooks(ctx, extensions)
                if hooks.call_before_job().failed:
                    # Same outcome as a failed command: the step ends permanentFail and the
                    # workflow continues with whatever does not depend on it.
                    j.output_callback({}, "permanentFail")
                    continue
                hooks.attach_after_job()
            yield j
