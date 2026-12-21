"""Finding the container a Docker or Podman daemon runs for a command."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from sos_cwl.extensions.job_trace.container import DaemonContainer

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="memory is measured on Linux only")


def test_of_the_command_line():
    container = DaemonContainer.of(["podman", "run", "-i", "--cidfile=/tmp/x/1.cid", "--rm", "img"])
    assert container == DaemonContainer("podman", Path("/tmp/x/1.cid"))
    assert DaemonContainer.of(["udocker", "run", "img"]) is None
    assert DaemonContainer.of([]) is None


def engine(tmp_path, script):
    """A stand-in for docker: `inspect` runs `script`."""
    path = tmp_path / "engine"
    path.write_text(f"#!/bin/sh\n{script}\n")
    path.chmod(0o755)
    return str(path)


@pytest.fixture
def command():
    with subprocess.Popen(["sleep", "5"]) as process:
        yield process
        process.kill()


def test_none_if_the_command_exits_first(tmp_path):
    container = DaemonContainer(engine(tmp_path, "exit 1"), tmp_path / "c.cid")
    assert container.host_pid(subprocess.Popen(["true"])) is None


def test_none_if_the_engine_fails(tmp_path, command):
    (tmp_path / "c.cid").write_text("abc\n")
    assert DaemonContainer(engine(tmp_path, "exit 1"), tmp_path / "c.cid").host_pid(command) is None


def test_none_if_the_pid_is_not_the_containers(tmp_path, command):
    """Docker Desktop: the pid is one in its VM, on the host another process."""
    (tmp_path / "c.cid").write_text("not-in-this-cgroup\n")
    container = DaemonContainer(engine(tmp_path, f"echo {os.getpid()}"), tmp_path / "c.cid")
    assert container.host_pid(command) is None


def test_waits_until_started(tmp_path, command):
    """The engine says 0 until the container started; the pid's cgroup names the container."""
    cgroup = Path("/proc/self/cgroup").read_text().strip().rsplit("/", 1)[-1]
    if not cgroup:
        pytest.skip("in the root cgroup")
    (tmp_path / "c.cid").write_text(f"{cgroup}\n")
    counter = tmp_path / "n"
    script = f"n=$(cat {counter} 2>/dev/null || echo 0); echo $((n+1)) > {counter}; "
    script += f'[ "$n" -ge 2 ] && echo {os.getpid()} || echo 0'  # 0, 0, then the pid
    assert DaemonContainer(engine(tmp_path, script), tmp_path / "c.cid").host_pid(command) == os.getpid()
    assert counter.read_text().strip() == "3"
