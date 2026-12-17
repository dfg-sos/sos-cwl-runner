"""cwltool's tool factory makes every CommandLineTool an `ExtensibleCommandLineTool`, which calls the extensions'
hooks around each of its jobs.

    ExtensibleCommandLineTool.make  cwltool's tool factory (with the run's extensions and trace bound), `on_tool`
    ExtensibleCommandLineTool.job   per job: with active extensions its `JobContext` and `JobHooks` (hooks/):
                                    `before_job`, `after_job`

See docs/core.md for why these hook points (and no fork of cwltool) suffice.
"""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

from cwltool.command_line_tool import CommandLineTool
from cwltool.context import LoadingContext, RuntimeContext
from cwltool.job import JobBase
from cwltool.process import shortname
from cwltool.workflow import default_make_tool

from .extension import Extensions, JobContext
from .hooks import JobHooks
from .trace import TraceWriter


class ExtensibleCommandLineTool(CommandLineTool):
    def __init__(
        self, toolpath_object: Any, loadingContext: LoadingContext, extensions: Extensions, trace: TraceWriter
    ) -> None:
        """Built by `make`, cwltool's tool factory (cwltool builds no tool objects itself)."""
        super().__init__(toolpath_object, loadingContext)
        self.extensions = extensions
        self.trace = trace

    @classmethod
    def make(
        cls, extensions: Extensions, trace: TraceWriter, toolpath_object: Any, loadingContext: LoadingContext
    ) -> Any:
        """For `LoadingContext.construct_tool_object`, with the run's `extensions` and `trace` bound: this class for
        a CommandLineTool, everything else as cwltool makes it."""
        if toolpath_object.get("class") != "CommandLineTool":
            return default_make_tool(toolpath_object, loadingContext)
        tool = cls(toolpath_object, loadingContext, extensions, trace)
        for ext in extensions:
            ext.on_tool(tool)
        return tool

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
                    self.trace.write("cached", step=step)
                yield j
                continue
            extensions = self.extensions.active
            if extensions:  # without, nothing is attached: the job runs as in plain cwltool
                hooks = JobHooks(JobContext(self, j, step, self.trace), extensions)
                if hooks.call_before_job().failed:
                    # Same outcome as a failed command: the step ends permanentFail and the
                    # workflow continues with whatever does not depend on it.
                    j.output_callback({}, "permanentFail")
                    continue
                hooks.attach_after_job()
            yield j
