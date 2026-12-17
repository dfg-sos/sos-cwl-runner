"""At run time: a `demand` record per job of an annotated tool, with the measured variables."""

from __future__ import annotations

import gc
import json

import pytest
from cwltool.context import RuntimeContext
from rdflib import Namespace

from sos_cwl.core.cli import runner
from sos_cwl.core.extension import Extension, Verdict
from sos_cwl.extensions.job_trace import JobTraceExtension
from sos_cwl.extensions.resource_demand import Document, Factor, ResourceDemandExtension
from sos_cwl.extensions.resource_demand.annotations import Port, Variable
from sos_cwl.extensions.resource_demand.measure_factory import MeasureFactory
from sos_cwl.extensions.resource_demand.measures import AggregatedMeasure, Aggregation, DirectMeasure, Measurement
from sos_cwl.extensions.resource_demand.probes import ProbedMeasure, Prober
from sos_cwl.extensions.resource_demand.vocabulary import RD

from .conftest import DEFAULT_PROBES, EXAMPLES

EO = Namespace("https://dfg-sos.github.io/ontologies/eo-formats#")


def run(tmp_path, document, job, *argv, log=True):
    log_path = tmp_path / "t.jsonl"
    args = ["--quiet", "--no-container", "--outdir", str(tmp_path / "out")]
    if log:
        args += ["--trace-file", str(log_path), "--resource-demand", "log"]
    rc = runner.main(
        [*args, *argv, str(EXAMPLES / document), str(EXAMPLES / "jobs" / job)],
        extensions=[ResourceDemandExtension(), JobTraceExtension()],
    )
    records = [json.loads(line) for line in log_path.read_text().splitlines()] if log else []
    return rc, records


def demands(records):
    return [r for r in records if r["record"] == "demand"]


def test_generic_measures_are_taken(tmp_path):
    rc, records = run(tmp_path, "concat.cwl", "concat.yml")
    assert rc == 0
    [record] = demands(records)
    assert record["variables"] == {
        "k": {"port": "times", "measure": str(RD.Value), "value": 3},
        "b": {"port": "files", "measure": str(RD.FileSize), "value": 4 + 6, "aggregation": str(RD.Sum)},
        "m": {"port": "files", "measure": str(RD.ArrayLength), "value": 2},
    }
    assert record["source"] == "hints"
    assert record["demands"]["time"] == [
        [{"variable": "k", "complexity": str(RD.Linear)}, {"variable": "b", "complexity": str(RD.Linear)}]
    ]
    # The sample an estimator fits to: the variables and what was measured of the command.
    [job] = [r for r in records if r["record"] == "job"]
    assert record["job"] == job["job"]
    assert record["measured"] == {k: job[k] for k in ("exit_code", "command_ms", "peak_memory_bytes")}
    assert record["measured"]["exit_code"] == 0  # its peak memory may be null: `cat` is too small and short


def test_base_is_recorded_only_when_given(tmp_path):
    rc, records = run(tmp_path, "tiles.cwl", "tiles.yml")
    assert rc == 0
    [record] = demands(records)
    assert record["variables"]["d"]["value"] == 2
    assert record["demands"]["time"] == [
        [{"variable": "b", "complexity": str(RD.Linear)}],
        [{"variable": "d", "complexity": str(RD.Exponential), "base": 4}],
    ]
    assert record["demands"]["ram"] == [[]]


def test_a_factor_is_recorded_with_the_parameter_of_its_class():
    factor = Factor("n", str(RD.Polynomial), {"exponent": 1.5})
    assert factor.as_record() == {"variable": "n", "complexity": str(RD.Polynomial), "exponent": 1.5}


class Rejecting(Extension):
    name = "rejecting"
    active = True

    def before_job(self, ctx):
        return Verdict.fail("rejected")


def test_no_variables_are_kept_of_a_job_that_never_ran(tmp_path):
    """Another extension rejected it after its variables were measured: no after_job, no record, nothing kept."""
    ext = ResourceDemandExtension()
    args = ["--quiet", "--no-container", "--outdir", str(tmp_path / "out"), "--trace-file", str(tmp_path / "t.jsonl")]
    args += ["--resource-demand", "log", str(EXAMPLES / "concat.cwl"), str(EXAMPLES / "jobs" / "concat.yml")]
    assert runner.main(args, extensions=[ext, Rejecting(), JobTraceExtension()]) == 1
    gc.collect()  # cwltool's job and the core's wrappers refer to each other
    assert not ext.variables


def test_workflow_steps_and_unmeasured_variables(tmp_path):
    rc, records = run(tmp_path, "workflow.cwl", "mask.yml")
    assert rc == 0
    by_step = {r["step"]: r for r in demands(records)}
    assert set(by_step) == {"resample", "polygonize"}
    resample = by_step["resample"]["variables"]
    assert resample["s"]["value"] == 2.0  # default value of the input
    assert resample["n"] == {"port": "raster", "measure": str(EO.PixelCount), "value": None}  # not measured yet


def test_off(tmp_path):
    rc, records = run(tmp_path, "concat.cwl", "concat.yml", "--resource-demand", "off")
    assert rc == 0
    assert demands(records) == []
    assert records[0]["arguments"]["resource_demand"] == "off"


def test_off_by_default_like_plain_cwltool(tmp_path):
    ext = ResourceDemandExtension()
    argv = ["--quiet", "--no-container", "--outdir", str(tmp_path / "out")]
    assert (
        runner.main([*argv, str(EXAMPLES / "concat.cwl"), str(EXAMPLES / "jobs" / "concat.yml")], extensions=[ext]) == 0
    )
    assert not ext.tools  # annotations are not even read
    assert not ext.active


def test_log_turns_on_job_trace_and_the_trace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    argv = ["--quiet", "--no-container", "--outdir", "out", "--resource-demand", "log"]
    argv += [str(EXAMPLES / "concat.cwl"), str(EXAMPLES / "jobs" / "concat.yml")]
    assert runner.main(argv, extensions=[ResourceDemandExtension(), JobTraceExtension()]) == 0
    (trace,) = tmp_path.glob("concat-*.jsonl")
    records = [json.loads(line) for line in trace.read_text().splitlines()]
    assert len(demands(records)) == 1 and len([r for r in records if r["record"] == "job"]) == 1


def test_log_needs_job_trace_installed(capsys):
    argv = ["--resource-demand", "log", str(EXAMPLES / "concat.cwl"), str(EXAMPLES / "jobs" / "concat.yml")]
    with pytest.raises(SystemExit) as exc:
        runner.main(argv, extensions=[ResourceDemandExtension()])
    assert exc.value.code == 2
    assert "resource-demand needs job-trace, which is not installed" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("measure", "value", "expected"),
    [
        (DirectMeasure.VALUE, 3, 3),
        (DirectMeasure.VALUE, 2.5, 2.5),
        (DirectMeasure.VALUE, True, None),
        (DirectMeasure.VALUE, None, None),
        (DirectMeasure.ARRAY_LENGTH, [1, 2, 3], 3),
        (DirectMeasure.ARRAY_LENGTH, "abc", None),
        (DirectMeasure.FILE_SIZE, {"class": "File", "size": 7}, 7),
        (DirectMeasure.FILE_SIZE, None, None),
        (DirectMeasure.FILE_SIZE, {"class": "File", "location": "https://example.org/x.tif"}, None),
    ],
)
def test_direct_measures(measure, value, expected):
    assert measure.take(value).value == expected


# ---- arrays of Files


def sized(*sizes):
    return [{"class": "File", "size": size} for size in sizes]


@pytest.mark.parametrize(
    ("aggregation", "value", "expected"),
    [
        (Aggregation.SUM, sized(4, 1, 7), 12),
        (Aggregation.MAX, sized(4, 1, 7), 7),
        (Aggregation.MEAN, sized(4, 1, 7), 4),
        (Aggregation.MEDIAN, sized(4, 1, 7, 9), 5.5),
        (Aggregation.MAX, [], 0),
        (Aggregation.SUM, None, None),  # an optional array without a value
        (Aggregation.SUM, [*sized(4), {"class": "File"}], None),  # one File without a value
    ],
)
def test_per_file(aggregation, value, expected):
    assert AggregatedMeasure(DirectMeasure.FILE_SIZE, aggregation).take(value).value == expected


def test_probe_errors_and_durations_are_combined():
    taken = [Measurement(1, 10.0), Measurement(None, 5.0, "boom"), Measurement(None, 5.0, "boom")]
    assert Measurement.combined(taken, Aggregation.SUM) == Measurement(None, 20.0, "boom")


FILES = Port("p", "array", items="File")
FILE = Port("p", "File")
EO_GRAPH = Document.load(EXAMPLES / "count-features.cwl").schemas[0]


def variable(port, measure_iri, **fields):
    return Variable(port, "x", str(measure_iri), fields)


@pytest.mark.parametrize(
    ("var", "measure"),
    [
        (variable(FILE, RD.FileSize), DirectMeasure.FILE_SIZE),
        (variable(FILES, RD.FileSize), AggregatedMeasure(DirectMeasure.FILE_SIZE, Aggregation.SUM)),  # its default
        (
            variable(FILES, RD.FileSize, aggregation=str(RD.Max)),
            AggregatedMeasure(DirectMeasure.FILE_SIZE, Aggregation.MAX),
        ),
        (variable(FILES, RD.ArrayLength), DirectMeasure.ARRAY_LENGTH),
        (variable(FILE, EO.PixelCount), None),  # without --resource-demand-probes
        (variable(FILE, RD.DerivedMeasure, probe="p.cwl"), None),  # without --resource-demand-probes
    ],
)
def test_the_measure_of_a_variable(var, measure):
    assert MeasureFactory(None, EO_GRAPH).create(var) == measure


def test_the_default_probe_of_a_domain_measure():
    prober = Prober(RuntimeContext())
    factory = MeasureFactory(prober, EO_GRAPH)
    pixel_count = ProbedMeasure(prober, DEFAULT_PROBES + "v0.1.0/eo/pixel-count.cwl", "File")
    band_count = ProbedMeasure(prober, DEFAULT_PROBES + "v0.1.0/eo/band-count.cwl", "File")
    assert factory.create(variable(FILE, EO.PixelCount)) == pixel_count
    assert factory.create(variable(FILES, EO.PixelCount)) == AggregatedMeasure(pixel_count, Aggregation.SUM)
    with_max = variable(FILES, EO.BandCount, aggregation=str(RD.Max))
    assert factory.create(with_max) == AggregatedMeasure(band_count, Aggregation.MAX)
    assert factory.create(variable(FILES, EO.BandCount)) is None  # it has no default
    prober.close()


def test_files_are_probed_one_by_one_and_aggregated(tmp_path):
    rc, records = run(tmp_path, "count-features.cwl", "count-features.yml", "--resource-demand-probes")
    assert rc == 0
    [record] = demands(records)
    sizes = [(EXAMPLES / "jobs" / name).stat().st_size for name in ("a.txt", "b.txt")]
    total, largest = record["variables"]["f"], record["variables"]["l"]
    assert (total["value"], total["aggregation"]) == (sum(sizes), str(RD.Sum))  # eo:FeatureCount's default
    assert (largest["value"], largest["aggregation"]) == (max(sizes), str(RD.Max))
    assert total["probe_ms"] > 0
