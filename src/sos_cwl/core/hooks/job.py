"""The extensions' hooks of one cwltool job (see the package)."""

from __future__ import annotations

import functools
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from cwltool.errors import WorkflowException

from ..extension import Extension, JobContext, Verdict

_logger = logging.getLogger("cwltool")


class Hook(StrEnum):
    """The per-job hooks of `Extension`, by name (the `hook` field of `hook` records)."""

    BEFORE_JOB = "before_job"
    AFTER_JOB = "after_job"


@dataclass
class JobHooks:
    """The hooks of `extensions` for the job of `ctx`: `call_before_job`, then `attach_after_job`."""

    ctx: JobContext
    extensions: Sequence[Extension]

    def call_before_job(self) -> Verdict:
        """Before the job is run; failed if any failed, for all their reasons."""
        return self._call(Hook.BEFORE_JOB, lambda ext: ext.before_job(self.ctx))

    def attach_after_job(self) -> None:
        """Call each extension's `after_job` once cwltool collected the outputs."""
        self.ctx.job.collect_outputs = functools.partial(  # type: ignore[method-assign]
            self._collect_outputs, self.ctx.job.collect_outputs
        )

    def _call(self, hook: Hook, call: Callable[[Extension], Verdict]) -> Verdict:
        """`call` the `hook` of each extension (a `hook` record each); failed if any failed, for all their reasons. A
        hook that raises fails too, and the other hooks still run."""
        verdicts = []
        for ext in self.extensions:
            with self.ctx.timed("hook", extension=ext.name, hook=hook) as record:
                try:
                    verdict = call(ext)
                except Exception as exc:
                    _logger.exception("[%s] %s of step %s raised", ext.name, hook, self.ctx.step)
                    verdict = Verdict.fail(f"{ext.name}: {hook} raised {exc!r}")
                record["failed"] = verdict.failed
            verdicts.append(verdict)
        failed = [v for v in verdicts if v.failed]
        return Verdict(bool(failed), tuple(reason for v in failed for reason in v.reasons))

    def _collect_outputs(self, collect: Callable[[str, int], Any], outdir: str, rcode: int) -> Any:
        """Collect as cwltool does, then call each `after_job`; with None if collecting failed (e.g. outputs missing
        after the command was killed), then raise that error (a hook that raises does not replace it). cwltool calls
        this after the command exited."""
        try:
            outputs = collect(outdir, rcode)
        except Exception:
            self._call(Hook.AFTER_JOB, lambda ext: ext.after_job(self.ctx, None))  # the step fails anyway
            raise
        verdict = self._call(Hook.AFTER_JOB, lambda ext: ext.after_job(self.ctx, outputs))
        if verdict.failed:  # raised inside JobBase._execute -> the job ends permanentFail with this message
            raise WorkflowException("\n".join(verdict.reasons))
        return outputs
