"""The core's cwltool hooks, with a recording extension (no real extension involved)."""

from __future__ import annotations

import json
import logging
import re
from graphlib import CycleError
from importlib.metadata import distribution, entry_points, version
from pathlib import Path

import pytest
from packaging.requirements import Requirement

from sos_cwl.core.cli import runner
from sos_cwl.core.extension import EXTENSION_ENTRY_POINTS, Extension, Extensions, UsageError, Verdict
from sos_cwl.core.trace import RunTrace
from sos_cwl.core.trace.run import CORE_PACKAGES

CWL = Path(__file__).parent / "cwl"
WF = [str(CWL / "wf.cwl"), str(CWL / "job.yml")]


class Recorder(Extension):
    """Records every hook call; fails configure, a step's before/after hook, or close on request, or raises in a
    step's hook (`raise_in`: {(hook, step)})."""

    def __init__(
        self,
        name="recorder",
        *,
        requires=(),
        active=True,
        fail_configure=False,
        fail_before=(),
        fail_after=(),
        fail_close=False,
        raise_in=(),
    ):
        self.name = name
        self.requires = requires
        self._active = active
        self.fail_configure = fail_configure
        self.fail_before = set(fail_before)
        self.fail_after = set(fail_after)
        self.fail_close = fail_close
        self.raise_in = set(raise_in)
        self.calls: list[tuple] = []
        self.resolved: list[str] = []  # content of File inputs, read through ctx.resolve
        self.measured: list = []  # ctx.measured in after_job

    def add_arguments(self, group):
        group.add_argument(f"--{self.name}-level", dest=f"{self.name}_level", default="low")

    def requested(self, args):
        return getattr(args, f"{self.name}_level") != "off"

    def apply_defaults(self, args):
        setattr(args, f"{self.name}_level", "on")

    def configure(self, args):
        self.calls.append(("configure", getattr(args, f"{self.name}_level")))
        if self.fail_configure:
            raise UsageError("level does not fit")

    @property
    def active(self):
        return self._active

    def on_tool(self, tool):
        self.calls.append(("tool", Path(tool.tool["id"]).name))

    def before_job(self, ctx):
        assert ctx.measured is None  # the command has not run yet
        ctx.record("seen", inputs=sorted(ctx.inputs))
        self.calls.append(("before", ctx.step, sorted(ctx.inputs)))
        if ("before", ctx.step) in self.raise_in:
            raise RuntimeError(f"before {ctx.step} raised")
        if "file" in ctx.inputs:
            self.resolved.append(Path(ctx.resolve(ctx.inputs["file"]["location"])).read_text())
        return Verdict.fail(f"before {ctx.step} failed") if ctx.step in self.fail_before else Verdict.ok()

    def after_job(self, ctx, outputs):
        self.calls.append(("after", ctx.step, None if outputs is None else sorted(outputs)))
        self.measured.append(ctx.measured)
        if ("after", ctx.step) in self.raise_in:
            raise RuntimeError(f"after {ctx.step} raised")
        return Verdict.fail(f"after {ctx.step} failed") if ctx.step in self.fail_after else Verdict.ok()

    def close(self):
        self.calls.append(("close",))
        if self.fail_close:
            raise RuntimeError("close failed")

    def hooks(self, kind):
        return [c[1:] for c in self.calls if c[0] == kind]


def run(tmp_path, *extensions, argv=(), trace=True):
    trace_path = tmp_path / "t.jsonl"
    args = ["--quiet", "--no-container", "--outdir", str(tmp_path / "out")]
    if trace:
        args += ["--trace-file", str(trace_path)]
    rc = runner.main([*args, *argv, *WF], extensions=list(extensions))
    return rc, read_trace(trace_path) if trace else []


def read_trace(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def of(records, kind):
    return [r for r in records if r["record"] == kind]


def test_hooks_are_called_per_tool_and_job(tmp_path):
    ext = Recorder()
    rc, _ = run(tmp_path, ext, argv=["--recorder-level", "high"])
    assert rc == 0
    assert ext.calls[0] == ("configure", "high")
    assert sorted(ext.hooks("tool")) == [("consume.cwl",), ("produce.cwl",)]
    assert ext.hooks("before") == [("produce", ["text"]), ("consume", ["file"])]
    assert ext.hooks("after") == [("produce", ["out"]), ("consume", ["count"])]
    assert ext.resolved == ["hello\n"]  # consume's input: the file produce wrote
    assert ext.calls[-1] == ("close",)


def test_usage_error_in_configure_is_an_argument_error(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        run(tmp_path, Recorder(fail_configure=True), trace=False)
    assert exc.value.code == 2
    assert "recorder: level does not fit" in capsys.readouterr().err


def test_a_requested_extension_turns_on_what_it_requires(tmp_path, caplog):
    c, b, a = Recorder("c", requires=("b",)), Recorder("b", requires=("a",)), Recorder("a")
    with caplog.at_level(logging.INFO, logger="cwltool"):
        rc, records = run(tmp_path, c, b, a, argv=["--b-level", "off", "--a-level", "off"])
    assert rc == 0
    assert (c.calls[0], b.calls[0], a.calls[0]) == (("configure", "low"), ("configure", "on"), ("configure", "on"))
    assert "c turns on b" in caplog.text and "b turns on a" in caplog.text
    (run_record,) = of(records, "run")
    assert run_record["extensions"] == ["a", "b", "c"]  # each after those it requires
    assert run_record["arguments"]["a_level"] == "on"  # as turned on


def test_what_is_not_requested_turns_nothing_on(tmp_path):
    b, a = Recorder("b", requires=("a",)), Recorder("a")
    run(tmp_path, b, a, argv=["--b-level", "off", "--a-level", "off"])
    assert (b.calls[0], a.calls[0]) == (("configure", "off"), ("configure", "off"))


class Unswitchable(Recorder):
    apply_defaults = Extension.apply_defaults


@pytest.mark.parametrize(
    ("extensions", "message"),
    [
        ([Recorder("b", requires=("a",))], "b needs a, which is not installed"),
        ([Recorder("b", requires=("a",)), Unswitchable("a")], "b needs a: turn it on with its own flags"),
    ],
)
def test_a_requirement_that_cannot_be_turned_on_is_an_argument_error(tmp_path, capsys, extensions, message):
    argv = ["--a-level", "off"] if len(extensions) > 1 else []
    with pytest.raises(SystemExit) as exc:
        run(tmp_path, *extensions, argv=argv, trace=False)
    assert exc.value.code == 2
    assert message in capsys.readouterr().err


def test_a_dependency_cycle_is_an_error():
    with pytest.raises(CycleError):
        Extensions([Recorder("b", requires=("a",)), Recorder("a", requires=("b",))])


def test_before_job_failure_skips_the_job(tmp_path):
    ext = Recorder(fail_before={"produce"})
    rc, records = run(tmp_path, ext)
    assert rc == 1
    assert ext.hooks("before") == [("produce", ["text"])]  # consume never got its input
    assert ext.hooks("after") == []
    assert of(records, "job") == []  # no job ran


def test_after_job_failure_fails_the_step(tmp_path):
    ext = Recorder(fail_after={"produce"})
    rc, records = run(tmp_path, ext)
    assert rc == 1
    assert [r["step"] for r in of(records, "job")] == ["produce"]
    assert ext.hooks("before") == [("produce", ["text"])]


def test_after_job_without_outputs_when_collecting_fails(tmp_path):
    """A killed command left no output: after_job still runs, with None, and sees what was measured."""
    ext = Recorder()
    trace = tmp_path / "t.jsonl"
    args = ["--quiet", "--no-container", "--outdir", str(tmp_path / "out"), "--trace-file", str(trace)]
    rc = runner.main([*args, str(CWL / "killed.cwl")], extensions=[ext])
    assert rc == 1
    [(_, outputs)] = ext.hooks("after")
    assert outputs is None
    [measured] = ext.measured
    assert measured.exit_code == -9 and measured.command_ms > 0
    [job] = of(read_trace(trace), "job")
    assert job["status"] == "permanentFail" and job["exit_code"] == -9


@pytest.mark.parametrize("hook", ["before", "after"])
def test_a_raising_hook_fails_the_step_and_the_others_still_run(tmp_path, hook):
    raising, other = Recorder(raise_in={(hook, "produce")}), Recorder("other")
    rc, records = run(tmp_path, raising, other)
    assert rc == 1
    assert ("produce", ["text"]) in other.hooks("before")
    assert (hook != "after") or ("produce", ["out"]) in other.hooks("after")
    failed = {(r["extension"], r["hook"]) for r in of(records, "hook") if r["step"] == "produce" and r["failed"]}
    assert failed == {("recorder", f"{hook}_job")}


def test_a_raising_hook_does_not_replace_the_collection_error(tmp_path, caplog):
    raising, other = Recorder(raise_in={("after", "killed.cwl")}), Recorder("other")
    args = ["--no-container", "--outdir", str(tmp_path / "out")]
    rc = runner.main([*args, str(CWL / "killed.cwl")], extensions=[raising, other])
    assert rc == 1
    assert other.hooks("after") == [("killed.cwl", None)]
    job_errors = [r.getMessage() for r in caplog.records if "Job error" in r.getMessage()]
    assert job_errors and all("out.txt" in m and "raised" not in m for m in job_errors)


def test_inactive_extension_gets_no_job_hooks(tmp_path):
    ext = Recorder(active=False, fail_before={"produce"})
    rc, _ = run(tmp_path, ext)
    assert rc == 0
    assert len(ext.hooks("tool")) == 2  # load-time hook still runs
    assert ext.hooks("before") == ext.hooks("after") == []


def test_every_extension_is_asked(tmp_path):
    first, second = Recorder(), Recorder("second", fail_before={"consume"})
    rc, _ = run(tmp_path, first, second)
    assert rc == 1
    assert first.hooks("before") == second.hooks("before") == [("produce", ["text"]), ("consume", ["file"])]


def test_every_close_runs_and_the_trace_is_complete(tmp_path):
    failing, other = Recorder(fail_close=True), Recorder("other")
    with pytest.raises(RuntimeError, match="close failed"):
        run(tmp_path, failing, other)
    assert failing.calls[-1] == other.calls[-1] == ("close",)
    assert len(of(read_trace(tmp_path / "t.jsonl"), "job")) == 2


def test_trace_records_the_run(tmp_path):
    rc, records = run(tmp_path, Recorder(), argv=["--run-id", "r1"])
    assert rc == 0
    run_record = records[0]
    assert run_record["record"] == "run"
    assert all(r["run_id"] == "r1" for r in records)
    assert run_record["extensions"] == ["recorder"]
    # the core records the arguments of its own and of every extension's group, nothing of cwltool's
    assert run_record["arguments"] == {
        "trace": True,
        "trace_file": str(tmp_path / "t.jsonl"),
        "run_id": "r1",
        "recorder_level": "low",
    }
    assert run_record["versions"]["cwltool"] == version("cwltool")
    jobs = of(records, "job")
    assert [r["step"] for r in jobs] == ["produce", "consume"]
    assert all(r["job"].startswith(r["step"]) and r["duration_ms"] > 0 for r in jobs)
    hooks = [(r["extension"], r["hook"], r["step"], r["failed"]) for r in of(records, "hook")]
    assert hooks == [
        ("recorder", "before_job", "produce", False),
        ("recorder", "after_job", "produce", False),
        ("recorder", "before_job", "consume", False),
        ("recorder", "after_job", "consume", False),
    ]
    # an extension's own observations get the step and job added
    seen = [(r["step"], r["inputs"]) for r in of(records, "seen")]
    assert seen == [("produce", ["text"]), ("consume", ["file"])]
    assert all(r["job"] for r in of(records, "seen"))


def test_trace_without_a_file_goes_to_one_named_after_the_workflow(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert runner.main(["--quiet", "--no-container", "--outdir", "out", "--trace", *WF], extensions=[]) == 0
    (trace,) = tmp_path.glob("wf-*.jsonl")
    assert re.fullmatch(r"wf-\d{8}-\d{6}\.jsonl", trace.name)
    assert of(read_trace(trace), "run")[0]["arguments"] == {"trace": True, "trace_file": None, "run_id": None}


def test_cached_jobs_are_traced_and_skip_hooks(tmp_path):
    cache = ["--cachedir", str(tmp_path / "cache")]
    run(tmp_path, Recorder(), argv=cache)
    ext = Recorder()
    rc, records = run(tmp_path, ext, argv=cache)
    assert rc == 0
    assert sorted(r["step"] for r in of(records, "cached")) == ["consume", "produce"]
    assert ext.hooks("before") == []


def test_without_extensions_it_is_plain_cwltool_and_jobs_are_still_timed(tmp_path):
    rc, records = run(tmp_path)
    assert rc == 0
    assert [r["step"] for r in of(records, "job")] == ["produce", "consume"]
    assert of(records, "hook") == []


def test_versions_of_the_core_and_of_installed_extensions():
    assert set(RunTrace.collect([Recorder()], {}).versions) == set(CORE_PACKAGES)  # not installed: core only
    versions = RunTrace.collect(Extensions.installed(), {}).versions
    assert versions["cwltool"] == version("cwltool")
    dist = distribution("sos-cwl-runner")  # ships the installed extensions
    requirements = {r.name for r in map(Requirement, dist.requires or []) if r.marker is None}
    assert {dist.name, *requirements} <= set(versions)


def test_installed_extensions_are_found_in_entry_point_name_order():
    found = Extensions.installed()
    assert all(isinstance(e, Extension) for e in found)
    eps = sorted(entry_points(group=EXTENSION_ENTRY_POINTS), key=lambda ep: ep.name)
    assert eps and [type(e) for e in found] == [ep.load() for ep in eps]
