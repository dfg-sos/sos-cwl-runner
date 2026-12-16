"""The interface between the core (cwltool hooks, CLIs, run trace) and an extension.

An extension subclasses `Extension` and overrides what it needs. The core calls, per run:

    add_arguments(group)                 while building cwltool's argument parser
    requested(args)                      after parsing: whether its own flags turn it on
    apply_defaults(args)                 if not, but a requested extension `requires` it: turn on, other flags kept
    configure(args)                      then; set up clients, policies, ...
    on_tool(tool)                        for every CommandLineTool cwltool constructs (load time)
    before_job(ctx) -> Verdict           for every job, before its command runs
    after_job(ctx, outputs) -> Verdict   for every job, after its command ran; outputs are
                                         None if collecting them failed (the step fails anyway); `ctx.measured`
                                         holds what was measured of the command (with --trace)
    close()                              when cwltool is done

and, for `sos-cwl-lint`, `add_lint_arguments(group)` and `lint(document, args)`.

The core creates one argument group per extension, titled `title` (or `name`), and passes it to both
`add_arguments` and `add_lint_arguments`.

`Extensions` holds the extensions of a run, each after those it `requires`, in the order the core calls them.

`Verdict.fail(...)` from `before_job` ends the step `permanentFail` without running its command;
from `after_job` it fails the step after the command ran. A hook that raises fails the step the same way (logged
with its traceback); the other extensions' hooks still run. Only `active` extensions are called per
job, so an inactive extension costs nothing at run time; an extension is inactive unless it says otherwise.

The core records the run itself (environment, versions, every extension's arguments, command and hook durations);
an extension adds its own observations of a job with `ctx.record(...)`, or `with ctx.timed(...)` for timed ones.
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Iterable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from enum import StrEnum
from graphlib import TopologicalSorter
from importlib.metadata import entry_points
from typing import TYPE_CHECKING, Any, ClassVar

from .cwl_helpers import default_resolve

if TYPE_CHECKING:
    from cwltool.command_line_tool import CommandLineTool
    from cwltool.job import JobBase

    from .trace import TraceWriter

_logger = logging.getLogger("cwltool")

EXTENSION_ENTRY_POINTS = "sos_cwl.extensions"  # where installed extensions register their class (see pyproject.toml)


@dataclass
class CommandMeasurement:
    """What was measured of a job's command (with --trace), for `after_job`; also in the `job` record."""

    exit_code: int | None = None  # None: no command ran; negative: killed by that signal (as Popen)
    command_ms: float | None = None  # from starting the command to its exit, container start-up included
    peak_memory_bytes: int | None = None  # None: not sampled (containers of a Docker or Podman daemon)


@dataclass(eq=False)
class JobContext:
    """One cwltool job, for the extensions' hooks and the core's tracing; the core creates one per job. Compares and
    hashes by identity, so an extension can key what it keeps of a job on it."""

    # ---- the job
    tool: CommandLineTool
    job: JobBase  # cwltool's, for the core; extensions use `inputs`, `resolve` and `tool`
    step: str  # workflow step id (or the tool's id when run directly)
    _trace: TraceWriter = field(repr=False)  # the run's, for record() and timed()
    # ---- what was measured: set by the core (with --trace) once the command exited, so seen from after_job on
    measured: CommandMeasurement | None = None

    @property
    def name(self) -> str:
        """cwltool's unique job name (`_2`, `_3`, ... for scatter elements)."""
        return self.job.name

    @property
    def inputs(self) -> Mapping[str, Any]:
        """Bound input values by short port name."""
        return self.job.builder.job

    def resolve(self, location: str) -> str:
        """Host path (or URL) of a File location, also for staged and containerised jobs."""
        try:
            return self.job.pathmapper.mapper(location).resolved
        except KeyError:
            return default_resolve(location)

    # ---- its records
    def record(self, kind: str, **fields: Any) -> None:
        """Add an observation of this job to the run trace (with `step` and `job`); a no-op without `--trace`."""
        self._trace.write(kind, step=self.step, job=self.name, **fields)

    def timed(self, kind: str, **fields: Any) -> AbstractContextManager[dict[str, Any]]:
        """`record` once the `with` body is done (also if it raises), with its duration; the body can add fields."""
        return self._trace.timed(kind, step=self.step, job=self.name, **fields)


class UsageError(Exception):
    """Invalid arguments, found in `configure`; reported like an argparse error (exit code 2)."""


@dataclass(frozen=True)
class Verdict:
    """An extension's decision on a job: let it go on, or fail the step for the given reasons."""

    failed: bool = False
    reasons: tuple[str, ...] = ()

    @classmethod
    def ok(cls) -> Verdict:
        return cls()

    @classmethod
    def fail(cls, reason: str, *more: str) -> Verdict:
        return cls(True, (reason, *more))


class Severity(StrEnum):
    """How bad a design-time finding is: errors make `sos-cwl-lint` exit 1, warnings too with `--strict`."""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass
class Finding:
    """One result of a design-time check (`sos-cwl-lint`)."""

    severity: Severity
    location: str
    message: str


@dataclass
class LintResult:
    lines: list[str] = field(default_factory=list)  # report printed before the findings
    findings: list[Finding] = field(default_factory=list)


class Extension:
    name: ClassVar[str]  # short id, used in `--extension` and the run trace
    title: ClassVar[str] = ""  # argument group title (default: `name`)
    requires: ClassVar[tuple[str, ...]] = ()  # names of the extensions it needs; turned on with it

    @property
    def group_title(self) -> str:
        return self.title or self.name

    # ---- runtime
    def add_arguments(self, group: argparse._ArgumentGroup) -> None:
        """Add this extension's flags to its group of cwltool's parser (prefix them, e.g. `--format-...`)."""

    def requested(self, args: argparse.Namespace) -> bool:
        """Whether its own flags turn it on."""
        return False

    def apply_defaults(self, args: argparse.Namespace) -> None:
        """Turn on, as a requested extension requires it: set only the flag that turns it on in `args`, so the
        user's other settings of it stay."""
        raise UsageError("turn it on with its own flags")

    def configure(self, args: argparse.Namespace) -> None:
        """Set up from the parsed arguments; raise `UsageError` for an invalid combination."""

    @property
    def active(self) -> bool:
        """Whether the job hooks are called; off unless the extension turns it on (e.g. by one of its flags)."""
        return False

    def on_tool(self, tool: CommandLineTool) -> None:
        pass

    def before_job(self, ctx: JobContext) -> Verdict:
        return Verdict.ok()

    def after_job(self, ctx: JobContext, outputs: Mapping[str, Any] | None) -> Verdict:
        return Verdict.ok()

    def close(self) -> None:
        pass

    # ---- design time
    def add_lint_arguments(self, group: argparse._ArgumentGroup) -> None:
        pass

    def lint(self, document: str, args: argparse.Namespace) -> LintResult:
        return LintResult()


class Extensions(tuple[Extension, ...]):
    """The extensions of a run, each after those it requires."""

    def __new__(cls, extensions: Iterable[Extension] = ()) -> Extensions:
        """`extensions`, each after those it requires; raises `graphlib.CycleError` for a cycle."""
        by_name = {ext.name: ext for ext in extensions}
        graph = {ext.name: [name for name in ext.requires if name in by_name] for ext in by_name.values()}
        return super().__new__(cls, (by_name[name] for name in TopologicalSorter(graph).static_order()))

    @classmethod
    def installed(cls) -> Extensions:
        """One instance of every installed extension (see `EXTENSION_ENTRY_POINTS`), sorted by entry point name,
        then each after those it requires."""
        return cls(ep.load()() for ep in sorted(entry_points(group=EXTENSION_ENTRY_POINTS), key=lambda ep: ep.name))

    def resolve_dependencies(self, args: argparse.Namespace) -> None:
        """Turn on what the requested extensions require, transitively (`apply_defaults`)."""
        by_name = {ext.name: ext for ext in self}
        turned_on = [ext for ext in self if ext.requested(args)]
        for ext in turned_on:  # grows while iterating
            for name in ext.requires:
                if name not in by_name:
                    raise UsageError(f"{ext.name} needs {name}, which is not installed")
                required = by_name[name]
                if required in turned_on:
                    continue
                try:
                    required.apply_defaults(args)
                except UsageError as exc:
                    raise UsageError(f"{ext.name} needs {name}: {exc}") from exc
                turned_on.append(required)
                _logger.info("%s turns on %s", ext.name, name)

    @property
    def active(self) -> list[Extension]:
        """Those that get the job hooks; asked per job, as an extension may become active while loading tools."""
        return [ext for ext in self if ext.active]
