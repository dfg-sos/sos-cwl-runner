"""The memory of a process tree, and the sampler process."""

import csv
import logging
import os
import resource
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from sos_cwl.extensions.job_trace import memory
from sos_cwl.extensions.job_trace.memory import MemorySampler

MIB = 2**20
PYTHON = Path(sys.executable).name[:15]  # the name of the processes it runs: of the path exec'd (python, python3)
pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="memory is measured on Linux only")


@pytest.fixture
def sampler():
    with MemorySampler() as sampler:
        yield sampler


def started(command, sampler):
    """`command` behind the sampler's `command_prefix`, as JobTrace starts it."""
    return subprocess.Popen([*sampler.command_prefix, *command])


def sampled_peak(command, sampler):
    """Only the sampled peak, without the kernel's of the largest process (`MemorySampler.wait` takes both)."""
    with started(command, sampler) as child:
        sampler._start(child.pid)
        child.wait()
        return sampler._stop(child.pid)


def test_peak_of_the_tree(sampler):
    """sh -> python3 holding 200 MiB for a while."""
    peak = sampled_peak(
        ["sh", "-c", f"{sys.executable} -c \"x = b'x' * 200 * 2**20; import time; time.sleep(0.3)\"; true"], sampler
    )
    assert 200 * MIB <= peak <= 250 * MIB


def test_peak_shorter_than_the_interval(sampler):
    """Allocated and freed between two samples: the process's own peak (VmHWM) still counts."""
    code = "x = b'x' * 200 * 2**20; del x; import time; time.sleep(0.3)"
    assert sampled_peak([sys.executable, "-c", code], sampler) >= 200 * MIB


def test_parallel_jobs_with_a_busy_runner(sampler):
    """16 parallel jobs, each with a short-lived process holding 100 MiB for 0.1 s (as Apptainer's unsquashfs), while
    the runner's main thread is busy, as cwltool's is. The sampler is a process of its own, so its sampling does not
    wait for the runner's GIL (sampling threads in the runner took ~370 ms per sample here)."""
    peak = "x = b'x' * 100 * 2**20; import time; time.sleep(0.1)"
    command = ["sh", "-c", f'sleep 0.3; {sys.executable} -c "{peak}"; sleep 0.3']
    peaks = []
    threads = [threading.Thread(target=lambda: peaks.append(sampled_peak(command, sampler))) for _ in range(16)]
    for t in threads:
        t.start()
    while any(t.is_alive() for t in threads):
        sum(range(10_000))
    assert len(peaks) == 16 and all(p >= 100 * MIB for p in peaks)


def test_each_process_with_its_parent(sampler):
    """sh -> two python3: both, with sh as their parent, and sh with memory_wrapper.py as its."""
    hold = "import time; time.sleep(0.5)"
    child = started(["sh", "-c", f'{sys.executable} -c "{hold}" & {sys.executable} -c "{hold}"; wait'], sampler)
    try:
        time.sleep(0.3)
        processes = memory.command_processes(child.pid)
    finally:
        child.wait()
    [sh] = [p for p in processes if p.name == "sh"]
    assert sh.ppid == child.pid
    assert [p.ppid for p in processes if p.pid != sh.pid] == [sh.pid, sh.pid]
    assert all(p.rss_bytes > 0 and p.hwm_bytes >= p.rss_bytes for p in processes)


def test_daemon_container_tree(sampler):
    """A daemon's container is not under the command: its first process and that one's children count too."""
    hold = "import time; time.sleep(0.5)"
    child = started(["sleep", "0.5"], sampler)
    container = subprocess.Popen(["sh", "-c", f'{sys.executable} -c "{hold}"; true'])
    try:
        time.sleep(0.3)
        processes = memory.command_processes(child.pid, container.pid)
    finally:
        child.wait()
        container.wait()
    assert sorted((p.name, p.ppid) for p in processes) == [
        (PYTHON, container.pid),
        ("sh", os.getpid()),
        ("sleep", child.pid),
    ]


class FoundContainer:
    """A DaemonContainer whose first process is `process`; None: not found."""

    def __init__(self, process):
        self.process = process

    def host_pid(self, command):
        return self.process.pid if self.process else None


def test_peak_and_series_with_the_daemon_container(sampler, tmp_path):
    """The container's 100 MiB count, though not under the command."""
    hold = "import time; x = b'x' * 100 * 2**20; time.sleep(0.5)"
    series = tmp_path / "memory.csv"
    with subprocess.Popen([sys.executable, "-c", hold]) as container:
        peak = sampler.wait(started(["sleep", "0.3"], sampler), series, FoundContainer(container))
    assert 100 * MIB <= peak <= 150 * MIB
    with series.open() as f:
        assert str(container.pid) in {r["pid"] for r in csv.DictReader(f)}


def test_no_peak_if_the_daemon_container_is_not_found(sampler):
    """Docker Desktop, or a container gone before it was found: `docker run`'s memory is not the tool's."""
    command = started([sys.executable, "-c", "x = b'x' * 100 * 2**20; import time; time.sleep(0.3)"], sampler)
    assert sampler.wait(command, container=FoundContainer(None)) is None


def test_series_of_two_processes(sampler, tmp_path):
    """Each sample has a row per process; their sum is the sampled peak, as neither holds as much alone."""
    hold = "import time; x = b'x' * 100 * 2**20; time.sleep(0.5)"
    series = tmp_path / "job" / "memory.csv"
    two = started(["sh", "-c", f'{sys.executable} -c "{hold}" & {sys.executable} -c "{hold}"; wait'], sampler)
    peak = sampler.wait(two, series)
    with series.open() as f:
        rows = list(csv.DictReader(f))
    assert tuple(rows[0]) == memory.SERIES_COLUMNS
    summed = {}
    for r in rows:
        summed[r["t_ns"]] = summed.get(r["t_ns"], 0) + int(r["rss_bytes"])
    assert len({r["pid"] for r in rows if r["name"] == PYTHON}) == 2
    assert 200 * MIB <= max(summed.values()) == peak


def test_samples_every_interval(tmp_path):
    """After the sample at start, at most one sample per interval (load only makes them sparser)."""
    series = tmp_path / "memory.csv"
    with MemorySampler(interval_ms=100) as sampler:
        sampler.wait(started(["sh", "-c", "sleep 0.6"], sampler), series)
    with series.open() as f:
        times = sorted({int(r["t_ns"]) for r in csv.DictReader(f)})
    gaps = [b - a for a, b in zip(times[1:], times[2:], strict=False)]
    assert gaps and min(gaps) >= 95_000_000


def test_no_series_file_without_a_sample(sampler, tmp_path):
    child = started(["true"], sampler)
    child.wait()
    time.sleep(0.05)
    series = tmp_path / "memory.csv"
    sampler._start(child.pid, series)
    assert sampler._stop(child.pid) is None
    assert not series.exists()


def test_exited_before_the_first_sample(sampler):
    child = started(["true"], sampler)
    child.wait()
    time.sleep(0.05)
    sampler._start(child.pid)
    assert sampler._stop(child.pid) is None


def test_a_dead_sampler_gives_no_peak(caplog):
    """The jobs run on without their peaks; one warning."""
    sampler = MemorySampler()
    sampler._process.kill()
    sampler._process.wait()
    with caplog.at_level(logging.WARNING, logger="cwltool"):
        for code in (0, 3):
            child = started(["sh", "-c", f"exit {code}"], sampler)
            assert sampler.wait(child) is None  # `sh` has only memory_wrapper.py's peak, which is not counted
            assert child.returncode == code
    assert caplog.text.count("Memory sampler") == 1 and "exit code -9" in caplog.text
    sampler.close()


# ---------------------------------------------------------------- the kernel's peak of the largest process


def short_lived(mib):
    """sh -> python3 allocating `mib` MiB and exiting at once: between two samples."""
    return ["sh", "-c", f"{sys.executable} -c \"x = b'x' * {mib} * 2**20\"; true"]


def test_kernel_peak_below_the_runners(sampler):
    """A runner larger than the command does not hide the command's peak."""
    runner_peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    ballast = b"x" * (runner_peak + 300 * MIB)  # noqa: F841  # the runner's peak, above the command's
    child = started(short_lived(200), sampler)
    assert child.wait() == 0
    assert 200 * MIB <= sampler._kernel_peak(child.pid) <= 250 * MIB
    assert sampler._kernel_peak(child.pid) is None  # read once: the pid can be reused


def test_no_kernel_peak_of_a_small_command(sampler):
    """`true` has only memory_wrapper.py's peak, which it inherits; that is not its own."""
    child = started(["true"], sampler)
    assert child.wait() == 0
    assert sampler._kernel_peak(child.pid) is None


@pytest.mark.parametrize(("command", "code"), [("exit 3", 3), ("kill -9 $$", -9), ("kill -TERM $$", -15)])
def test_exits_as_the_command(sampler, command, code):
    child = started(["sh", "-c", command], sampler)
    assert child.wait() == code


def test_command_not_found(sampler, capfd):
    child = started(["no-such-command-sos-cwl"], sampler)
    assert child.wait() == 127
    assert "no-such-command-sos-cwl" in capfd.readouterr().err
    assert sampler._kernel_peak(child.pid) is None


def test_terminate_reaches_the_command(sampler):
    """cwltool's time limit terminates the process it started: memory_wrapper.py passes SIGTERM on."""
    child = started(["sleep", "10"], sampler)
    time.sleep(0.3)
    child.terminate()
    assert child.wait(timeout=5) == -15


def test_kill_reaches_the_command(sampler, tmp_path):
    """cwltool kills its commands on exit: the command dies with memory_wrapper.py."""
    marker = tmp_path / "pid"
    child = started(["sh", "-c", f"echo $$ > {marker}; sleep 10"], sampler)
    while not marker.exists() or not marker.read_text().strip():
        time.sleep(0.01)
    command_pid = int(marker.read_text())
    child.kill()
    child.wait()
    for _ in range(100):
        try:
            os.kill(command_pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.02)
    else:
        pytest.fail("the command outlived memory_wrapper.py")


def test_wait_takes_the_larger_peak(sampler):
    """A short-lived grandchild: the kernel's peak; a long-lived tree of two: the sampled sum."""
    hold = "import time; x = b'x' * 100 * 2**20; time.sleep(0.5)"
    assert sampler.wait(started(short_lived(200), sampler)) >= 200 * MIB
    two = started(["sh", "-c", f'{sys.executable} -c "{hold}" & {sys.executable} -c "{hold}"; wait'], sampler)
    assert 200 * MIB <= sampler.wait(two) <= 250 * MIB


def test_memory_wrapper_is_left_out(sampler):
    """Only the command's memory, not that of memory_wrapper.py in front of it."""
    child = started(["sleep", "10"], sampler)
    try:
        while not (command := Path(f"/proc/{child.pid}/task/{child.pid}/children").read_text().split()):
            time.sleep(0.01)
        time.sleep(0.1)  # exec'd
        status = dict(line.split(":", 1) for line in Path(f"/proc/{command[0]}/status").read_text().splitlines())
        own = max(int(status[key].split()[0]) for key in ("VmRSS", "VmHWM")) * 1024
        assert memory.peak(memory.command_processes(child.pid)) == own
    finally:
        child.kill()
        child.wait()
