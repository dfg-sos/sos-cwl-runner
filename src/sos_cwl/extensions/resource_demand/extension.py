"""Resource demand: parametric dependency annotations at design time and at run time.

Design time (`sos-cwl-lint`): read the annotations of every CommandLineTool, validate them with
the SHACL shapes released with the rd vocabulary, and show each demand in Big O notation.

Run time (`--resource-demand log`, needs `--trace`): for every job of an annotated tool, measure the complexity
variables that can be measured from the job's inputs before it runs (on an array of Files, per File and aggregated;
with `--resource-demand-probes` also derived and domain measures, by running their probes); after its command ran,
add a `demand` record to the run trace with the annotated demands, the variables and what was measured of the
command (time, peak memory). These are the samples an estimator fits its coefficients to, also of killed commands.
Nothing is changed in the job.
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Mapping
from dataclasses import asdict
from enum import StrEnum
from typing import Any
from weakref import WeakKeyDictionary

from cwltool.command_line_tool import CommandLineTool
from cwltool.context import RuntimeContext
from cwltool.process import shortname

from sos_cwl.core import cwl_helpers
from sos_cwl.core.extension import Extension, JobContext, LintResult, UsageError, Verdict

from .annotations import ToolAnnotation, Variable
from .lint import lint_document
from .measure_factory import MeasureFactory
from .measures import AggregatedMeasure, Measure, Measurement
from .probes import Prober
from .vocabulary import RD_VERSION, release_url

_logger = logging.getLogger("cwltool")


class Mode(StrEnum):
    OFF = "off"  # ignore the annotations
    LOG = "log"  # a `demand` record per job of an annotated tool


class ResourceDemandExtension(Extension):
    name = "resource-demand"
    title = "resource demand (parametric dependencies)"

    mode: Mode = Mode.OFF

    def __init__(self) -> None:
        self.tools: dict[str, ToolAnnotation] = {}  # tool id -> annotation, annotated tools only
        self.measures: dict[str, dict[str, Measure | None]] = {}  # tool id -> symbol -> how it is taken
        self.prober: Prober | None = None  # with --resource-demand-probes
        # job -> its variables, from before_job to after_job. Weak: after_job does not run for every job
        # (another extension rejected it, or its command could not be started); then the entry goes with the job.
        self.variables: WeakKeyDictionary[JobContext, dict[str, Any]] = WeakKeyDictionary()

    # ---- runtime
    def add_arguments(self, group: argparse._ArgumentGroup) -> None:
        group.add_argument(
            "--resource-demand",
            type=Mode,
            choices=list(Mode),
            default=Mode.OFF,
            help="off: ignore the annotations (default); log: add a `demand` record per job of an annotated tool "
            "to the run trace (needs --trace).",
        )
        group.add_argument(
            "--resource-demand-probes",
            action="store_true",
            help="Run the probe of every derived measure (rd:DerivedMeasure) on the job's input, and the default "
            "probe of every domain measure (rd:defaultProbe) on each of its Files, before the job; without, their "
            "value is null. Needs --resource-demand log.",
        )

    def requested(self, args: argparse.Namespace) -> bool:
        return args.resource_demand == Mode.LOG

    def configure(self, args: argparse.Namespace) -> None:
        self.mode = args.resource_demand
        if self.mode == Mode.LOG and not args.trace:
            raise UsageError("--resource-demand log needs --trace, where the demand records go")
        if args.resource_demand_probes:
            if self.mode != Mode.LOG:
                raise UsageError("--resource-demand-probes needs --resource-demand log")
            self.prober = Prober(RuntimeContext(vars(args)))

    @property
    def active(self) -> bool:
        return self.mode == Mode.LOG and bool(self.tools)

    def on_tool(self, tool: CommandLineTool) -> None:
        if self.mode == Mode.OFF:
            return
        ann = ToolAnnotation.from_tool(tool.tool, cwl_helpers.namespaces(tool))
        for finding in ann.findings:
            _logger.warning("[resource demand] %s: %s", shortname(ann.tool_id), finding.message)
        if ann.annotated:
            self.tools[ann.tool_id] = ann
            factory = MeasureFactory(self.prober, tool.formatgraph)
            self.measures[ann.tool_id] = {symbol: factory.create(var) for symbol, var in ann.variables.items()}

    def before_job(self, ctx: JobContext) -> Verdict:
        ann = self.tools.get(ctx.tool.tool["id"])
        if ann is None:
            return Verdict.ok()
        measures = self.measures[ann.tool_id]
        self.variables[ctx] = {s: self.variable(var, measures[s], ctx) for s, var in ann.variables.items()}
        return Verdict.ok()

    def after_job(self, ctx: JobContext, outputs: Mapping[str, Any] | None) -> Verdict:
        ann = self.tools.get(ctx.tool.tool["id"])
        if ann is None:
            return Verdict.ok()
        assert ctx.measured is not None  # --resource-demand log needs --trace
        ctx.record(
            "demand",
            tool=ann.tool_id,
            source=ann.demand_source,
            variables=self.variables.pop(ctx),
            demands={res: [[f.as_record() for f in term] for term in terms] for res, terms in ann.demands.items()},
            measured=asdict(ctx.measured),
        )
        return Verdict.ok()

    def variable(self, var: Variable, measure: Measure | None, ctx: JobContext) -> dict[str, Any]:
        """The variable's entry in the `demand` record: its port, measure and value (and how the probes went)."""
        port = shortname(var.port.id)
        measurement = measure.take(ctx.inputs.get(port)) if measure else Measurement(None)
        if measurement.error:
            _logger.warning("[resource demand] %s: %s", ctx.step, measurement.error)
        entry = {"port": port, "measure": var.measure, **measurement.as_record()}
        if isinstance(measure, AggregatedMeasure):
            entry["aggregation"] = measure.aggregation
        return entry

    def close(self) -> None:
        if self.prober:
            self.prober.close()

    # ---- design time
    def add_lint_arguments(self, group: argparse._ArgumentGroup) -> None:
        group.add_argument(
            "--resource-demand-vocabulary",
            metavar="VERSION|URL",
            default=RD_VERSION,
            help=f"Release of the resource demand vocabulary and its shapes (default %(default)s, from "
            f"{release_url('VERSION')}, downloaded once and cached), or the URL or path of an unreleased one, with "
            "its shapes next to it. Domain vocabularies (formats, measures such as eo:PixelCount) come from the "
            "document's $schemas.",
        )

    def lint(self, document: str, args: argparse.Namespace) -> LintResult:
        return lint_document(document, args.resource_demand_vocabulary)
