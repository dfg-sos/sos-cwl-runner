"""The container a Docker or Podman daemon runs for a job's command: its processes are children of the daemon, not of
the command (`docker run`), so the memory sampler is told the container's first process (`DaemonContainer.host_pid`).
"""

from __future__ import annotations

import contextlib
import subprocess
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

POLL_S = 0.01  # between two looks for the container


@dataclass(frozen=True)
class DaemonContainer:
    engine: str  # docker or podman: the first word of the command line
    cidfile: Path  # where the engine writes the container's id once it created it

    @classmethod
    def of(cls, runtime: Sequence[str]) -> DaemonContainer | None:
        """The container of the command line `runtime` cwltool starts; None if it names no cidfile (no container,
        udocker, whose containers are children of the command)."""
        for arg in runtime:
            if arg.startswith("--cidfile="):
                return cls(runtime[0], Path(arg.removeprefix("--cidfile=")))
        return None

    def host_pid(self, process: subprocess.Popen[str]) -> int | None:
        """The host pid of the container's first process, once the daemon started it. None if `process` exited
        before, the engine does not tell, or the pid is not in the container's cgroup on this host (Docker Desktop
        runs containers in a VM)."""
        cid = self._id(process)
        while cid and process.poll() is None:
            inspect = [self.engine, "inspect", "--format", "{{.State.Pid}}", cid]
            try:
                if pid := int(subprocess.run(inspect, capture_output=True, text=True, timeout=10, check=True).stdout):
                    return pid if cid in Path(f"/proc/{pid}/cgroup").read_text() else None
            except (OSError, ValueError, subprocess.SubprocessError):
                return None
            time.sleep(POLL_S)  # 0: created, not started yet
        return None

    def _id(self, process: subprocess.Popen[str]) -> str | None:
        """The container's id, once the engine created it; None if `process` exited before."""
        while process.poll() is None:
            with contextlib.suppress(OSError):  # not written yet
                if cid := self.cidfile.read_text().strip():
                    return cid
            time.sleep(POLL_S)
        return None
