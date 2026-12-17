"""JobTrace: the `job` record (exit code, status, command time, peak memory) and the job's logs."""

import json
import logging
import subprocess
from pathlib import Path

import pytest
from cwltool.docker import DockerCommandLineJob
from cwltool.job import CommandLineJob

from sos_cwl.core.cli import runner
from sos_cwl.core.extension import Extension, JobContext, Verdict
from sos_cwl.core.trace import TraceWriter
from sos_cwl.extensions.job_trace import JobTraceExtension
from sos_cwl.extensions.job_trace.job import JobTrace
from sos_cwl.extensions.job_trace.memory import MemorySampler

CWL = Path(__file__).parent / "cwl"
MIB = 2**20


def run_allocate(tmp_path, mib, code=0):
    trace = tmp_path / "t.jsonl"
    job = tmp_path / "job.json"
    job.write_text(json.dumps({"mib": mib, "code": code}))
    args = ["--quiet", "--no-container", "--outdir", str(tmp_path / "out"), "--trace-file", str(trace), "--job-trace"]
    rc = runner.main([*args, str(CWL / "allocate.cwl"), str(job)], extensions=[JobTraceExtension()])
    [record] = [r for r in map(json.loads, trace.read_text().splitlines()) if r["record"] == "job"]
    return rc, record


def test_exit_code_status_and_command_time(tmp_path):
    rc, record = run_allocate(tmp_path, mib=1)
    assert rc == 0
    assert record["exit_code"] == 0 and record["status"] == "success"
    assert 300 <= record["command_ms"] <= record["duration_ms"]  # the command sleeps 0.3 s


def test_failing_command(tmp_path):
    rc, record = run_allocate(tmp_path, mib=1, code=3)
    assert rc != 0
    assert record["exit_code"] == 3 and record["status"] == "permanentFail"


class Seeing(Extension):
    """Requires job-trace and keeps what its after_job sees of the command."""

    name = "seeing"
    requires = (JobTraceExtension,)
    active = True

    def __init__(self):
        self.measured = []

    def requested(self, args):
        return True

    def after_job(self, ctx, outputs):
        self.measured.append(self.dependency(JobTraceExtension).measured(ctx))
        return Verdict.ok()


def test_a_killed_command_is_measured_and_after_job_sees_it(tmp_path):
    trace, seeing = tmp_path / "t.jsonl", Seeing()
    args = ["--quiet", "--no-container", "--outdir", str(tmp_path / "out"), "--trace-file", str(trace)]
    assert runner.main([*args, str(CWL / "killed.cwl")], extensions=[JobTraceExtension(), seeing]) == 1
    [measured] = seeing.measured
    assert measured.exit_code == -9 and measured.command_ms > 0
    [record] = [r for r in map(json.loads, trace.read_text().splitlines()) if r["record"] == "job"]
    assert record["status"] == "permanentFail" and record["exit_code"] == -9


@pytest.mark.parametrize("mib", [1, 200])
def test_peak_memory_of_the_process_tree(tmp_path, mib):
    """The grandchild's allocation plus the interpreters (sh, python3), nothing of the runner."""
    rc, record = run_allocate(tmp_path, mib=mib)
    assert rc == 0
    assert mib * MIB <= record["peak_memory_bytes"] <= (mib + 50) * MIB


@pytest.fixture
def memory_sampler():
    with MemorySampler() as sampler:
        yield sampler


def test_no_memory_samples_of_daemon_containers(memory_sampler):
    """Their processes are not in the tree of the process cwltool starts (udocker's are)."""
    ext = JobTraceExtension()
    ext.memory_sampler = memory_sampler
    assert ext.sampler(CommandLineJob.__new__(CommandLineJob)) is memory_sampler
    assert ext.sampler(DockerCommandLineJob.__new__(DockerCommandLineJob)) is None
    ext.user_space_docker = True
    assert ext.sampler(DockerCommandLineJob.__new__(DockerCommandLineJob)) is memory_sampler


def traced(job_class, tmp_path, memory_sampler):
    """A JobTrace of a job not built by cwltool."""
    job = job_class.__new__(job_class)
    job.name = "j"
    job.output_callback = job.stdout = job.stderr = None
    ctx = JobContext(None, job, "s", TraceWriter(str(tmp_path / "t.jsonl")))
    return JobTrace.attach(ctx, memory_sampler, log_streams=False)


@pytest.mark.parametrize(("job_class", "sampled"), [(CommandLineJob, True), (DockerCommandLineJob, False)])
def test_cwltool_monitor_only_where_we_do_not_sample(tmp_path, caplog, memory_sampler, job_class, sampled):
    """Where we sample, cwltool's monitor would only sample again; Docker's also removes the cidfile."""
    run = traced(job_class, tmp_path, memory_sampler if sampled else None)
    monitored = []
    with caplog.at_level(logging.INFO, logger="cwltool"):
        prefix = memory_sampler.command_prefix if sampled else []  # as `_execute` starts it
        run._monitor(monitored.append, subprocess.Popen([*prefix, "sleep", "0.1"]))
    assert bool(monitored) is not sampled
    assert run.measured.exit_code == 0
    assert ("Max memory used" in caplog.text) is sampled  # the line cwltool's monitor logs


# ---------------------------------------------------------------- the jobs' logs


@pytest.mark.parametrize("parallel", [False, True])
def test_each_job_logs_the_streams_its_tool_does_not_declare(tmp_path, parallel):
    job = tmp_path / "job.json"
    job.write_text(json.dumps({"texts": ["a", "b"], "text": "c"}))
    trace = tmp_path / "t.jsonl"
    args = ["--quiet", "--no-container", "--outdir", str(tmp_path / "out"), "--trace-file", str(trace)]
    args += ["--run-id", "r1", "--job-trace-logs"]
    args += ["--parallel"] if parallel else []
    assert runner.main([*args, str(CWL / "talk-wf.cwl"), str(job)], extensions=[JobTraceExtension()]) == 0
    # each `job` record names its logs, relative to the trace's directory; null where the tool declares the stream
    jobs = [r for r in map(json.loads, trace.read_text().splitlines()) if r["record"] == "job"]
    logged = sorted(
        (r["step"], stream, (tmp_path / r[stream]).read_text() if r[stream] else None)
        for r in jobs
        for stream in ("stdout", "stderr")
    )
    assert logged == [
        ("declared", "stderr", "err c\n"),
        ("declared", "stdout", None),  # an output
        ("talk", "stderr", "err a\n"),
        ("talk", "stderr", "err b\n"),
        ("talk", "stdout", "out a\n"),
        ("talk", "stdout", "out b\n"),
    ]
    assert all(r["stderr"].startswith(f"t.logs/r1/{r['job']}/") for r in jobs)
    # outputs as without the logs, also through glob '*'
    outputs = {out.name: out.read_text() for out in (tmp_path / "out").iterdir()}
    assert outputs == {"result.txt": "a\n", "result.txt_2": "b\n", "said.txt": "out c\n"}


def test_without_job_trace_logs_the_streams_stay_with_cwltool(tmp_path, capfd):
    trace = tmp_path / "t.jsonl"
    args = ["--no-container", "--outdir", str(tmp_path / "out"), "--trace-file", str(trace), "--job-trace"]
    job = tmp_path / "job.json"
    job.write_text(json.dumps({"text": "a"}))
    assert runner.main([*args, str(CWL / "talk.cwl"), str(job)], extensions=[JobTraceExtension()]) == 0
    [record] = [r for r in map(json.loads, trace.read_text().splitlines()) if r["record"] == "job"]
    assert record["stdout"] is None and record["stderr"] is None
    assert "err a" in capfd.readouterr().err
    assert not (tmp_path / "t.logs").exists()


def test_job_trace_logs_and_log_dir_exclude_each_other(tmp_path, capsys):
    argv = ["--job-trace-logs", "--log-dir", str(tmp_path), str(CWL / "talk.cwl")]
    with pytest.raises(SystemExit) as exc:
        runner.main(argv, extensions=[JobTraceExtension()])
    assert exc.value.code == 2
    assert "does not work with --log-dir" in capsys.readouterr().err
