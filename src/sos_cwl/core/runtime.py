"""One run inside cwltool: its tool factory makes every CommandLineTool one that traces each job and calls the
extensions' hooks around it.

    Runtime                         one run: extensions, the trace
      .make_tool                    cwltool's tool factory -> ExtensibleCommandLineTool, `on_tool`
    ExtensibleCommandLineTool.job   per job: with active extensions its `JobContext` and `JobHooks` (hooks/):
                                    `before_job`, `after_job`

See docs/core.md for why these hook points (and no fork of cwltool) suffice.
"""

from __future__ import annotations

from collections.abc import Generator
from dataclasses import dataclass
from typing import Any

from cwltool.command_line_tool import CommandLineTool
from cwltool.context import LoadingContext, RuntimeContext
from cwltool.job import JobBase
from cwltool.process import shortname
from cwltool.workflow import default_make_tool

from .extension import Extensions, JobContext
from .hooks import JobHooks
from .trace import TraceWriter


@dataclass
class Runtime:
    """Shared state for one cwltool run."""

    extensions: Extensions
    trace: TraceWriter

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
            extensions = self.runtime.extensions.active
            if extensions:  # without, nothing is attached: the job runs as in plain cwltool
                hooks = JobHooks(JobContext(self, j, step, self.runtime.trace), extensions)
                if hooks.call_before_job().failed:
                    # Same outcome as a failed command: the step ends permanentFail and the
                    # workflow continues with whatever does not depend on it.
                    j.output_callback({}, "permanentFail")
                    continue
                hooks.attach_after_job()
            yield j
