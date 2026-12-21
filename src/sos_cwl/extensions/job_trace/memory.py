"""Peak memory of the jobs' commands (Linux only): `MemorySampler.wait` takes the larger of two lower
bounds,

- sampled while the command runs (`descendant_processes`, `peak`): covers tools whose processes add up, but may miss
  short-lived processes. Sampled in a process of its own (`serve`, this file run as a script), as a thread in the
  runner would wait for cwltool's GIL on every /proc read (~170 ms instead of 20 ms per sample);
- recorded by the kernel once the command exited: the peak of its largest process, also of short-lived ones.
  Read by memory_wrapper.py in front of the command (`MemorySampler.command_prefix`).

On request the sampler also writes every sample of every process of a command to a CSV file (`SERIES_COLUMNS`).
"""

from __future__ import annotations

import contextlib
import csv
import logging
import os
import select
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Sequence
from dataclasses import astuple, dataclass
from pathlib import Path
from typing import IO, Any

INTERVAL_MS = 20.0  # between two samples, by default
MEMORY_WRAPPER = Path(__file__).with_name("memory_wrapper.py")

_logger = logging.getLogger("cwltool")  # where cwltool logs its jobs


# a memory series' header; t_ns on the clock of the trace's t_start and t_end (time.perf_counter_ns: CLOCK_MONOTONIC)
SERIES_COLUMNS = ("t_ns", "pid", "ppid", "name", "rss_bytes", "hwm_bytes")


@dataclass(frozen=True)
class ProcessMemory:
    """One process at one sample, from /proc/<pid>/status."""

    pid: int
    ppid: int
    name: str
    rss_bytes: int  # VmRSS: resident now
    hwm_bytes: int  # VmHWM: its peak since its exec


def descendant_processes(pid: int) -> list[ProcessMemory]:
    """The descendants of `pid` (the command behind memory_wrapper.py), not `pid` itself, with their memory now.
    Follows /proc/<pid>/task/*/children (a kernel with CONFIG_PROC_CHILDREN, the default of common distributions),
    which visits only the tree, not every process on the host."""
    processes = []
    pids = [pid]
    for p in pids:  # breadth-first: children are appended while iterating
        with contextlib.suppress(OSError):  # exited meanwhile
            if p != pid:
                status = dict(line.partition(":")[::2] for line in Path(f"/proc/{p}/status").read_text().splitlines())
                if "VmRSS" in status:  # a zombie has no memory
                    processes.append(
                        ProcessMemory(
                            p, int(status["PPid"]), status["Name"].strip(), kib(status["VmRSS"]), kib(status["VmHWM"])
                        )
                    )
            for thread in os.listdir(f"/proc/{p}/task"):  # not Path.glob: ~5x slower with many threads
                with open(f"/proc/{p}/task/{thread}/children") as children:
                    pids += map(int, children.read().split())
    return processes


def kib(value: str) -> int:
    """Bytes of a /proc/<pid>/status value in kB (`  1234 kB`)."""
    return int(value.split()[0]) * 1024


def peak(processes: Sequence[ProcessMemory]) -> int:
    """A lower bound of the peak memory of `processes` so far: their summed resident memory, or the largest peak of one
    of them (VmHWM), if that is larger. So a process seen once gives its peak, however short."""
    return max(sum(p.rss_bytes for p in processes), max((p.hwm_bytes for p in processes), default=0))


class CommandSampling:
    """What `serve` keeps of one command: its peak so far and, if asked for, its series, written from the first
    sample with a process on (no file if none)."""

    def __init__(self, wrapper: int, series: str | None) -> None:
        self.wrapper = wrapper  # the pid of memory_wrapper.py in front of the command
        self.series = Path(series) if series else None
        self.peak = 0
        self._file: IO[str] | None = None
        self._writer: Any = None  # csv.writer of `_file`

    def sample(self) -> None:
        t_ns = time.perf_counter_ns()
        processes = descendant_processes(self.wrapper)
        self.peak = max(self.peak, peak(processes))
        if self.series and processes:
            if self._writer is None:
                self.series.parent.mkdir(parents=True, exist_ok=True)
                self._file = self.series.open("w", newline="")
                self._writer = csv.writer(self._file)
                self._writer.writerow(SERIES_COLUMNS)
            self._writer.writerows((t_ns, *astuple(p)) for p in processes)

    def close(self) -> int:
        """The peak; the series, if any, is complete."""
        if self._file:
            self._file.close()
        return self.peak


def serve(interval_ms: float) -> None:
    """The sampler process: reads `start <pid> [<series file>]` and `stop <pid>` lines on stdin and answers each `stop`
    on stdout with the peak of the descendants of that pid (0: the command exited before the first sample), once its
    series file is complete. Samples each started pid every `interval_ms`; ends when stdin closes."""
    commands: dict[int, CommandSampling] = {}
    next_sample = time.monotonic()
    with open(sys.stdin.fileno(), "rb", buffering=0) as lines:  # unbuffered: what select sees is not read yet
        while True:
            if select.select([lines], [], [], max(0.0, next_sample - time.monotonic()))[0]:
                line = lines.readline()
                if not line:
                    return
                command, pid, *series = line.decode().rstrip("\n").split(" ", 2)
                if command == "start":
                    commands[int(pid)] = sampling = CommandSampling(int(pid), series[0] if series else None)
                    sampling.sample()  # at once, for commands shorter than a round
                else:
                    sampling = commands.pop(int(pid), None)
                    print(sampling.close() if sampling else 0, flush=True)
            if time.monotonic() >= next_sample:
                for sampling in commands.values():
                    sampling.sample()
                next_sample = time.monotonic() + interval_ms / 1000


class MemorySampler:
    """The runner's end of the sampler process, shared by the threads of parallel jobs: start a command behind
    `command_prefix`, then `wait` for it and get its peak memory."""

    def __init__(self, interval_ms: float = INTERVAL_MS) -> None:
        # what memory_wrapper.py writes, by its pid
        self._wrapper_results = tempfile.TemporaryDirectory(prefix="sos-cwl-memory-wrapper-")
        # -P: not this file's directory on sys.path, where its siblings could shadow modules
        self._process = subprocess.Popen(
            [sys.executable, "-P", __file__, str(interval_ms)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._lock = threading.Lock()
        self._gone = False  # then the jobs run on without peaks

    @property
    def command_prefix(self) -> list[str]:
        """What to put in front of a command to `wait` for: memory_wrapper.py."""
        return [sys.executable, "-I", "-S", str(MEMORY_WRAPPER), self._wrapper_results.name]

    def wait(self, process: subprocess.Popen[str], series: Path | None = None) -> int | None:
        """Waits for `process`, started behind `command_prefix`, to exit, as `Popen.wait` does, and returns the peak
        memory of the command's tree: the larger of the sampled one and the kernel's of its largest process; None if
        neither. With `series`, every sample of every process of the tree goes to that CSV file (no file if no sample
        saw a process), complete when this returns."""
        self._start(process.pid, series)
        try:
            process.wait()
        finally:
            sampled_peak = self._stop(process.pid)
        return max(sampled_peak or 0, self._kernel_peak(process.pid) or 0) or None

    def _kernel_peak(self, pid: int) -> int | None:
        """The kernel's peak memory_wrapper.py with `pid` wrote; None if none. Read once."""
        result = Path(self._wrapper_results.name, str(pid))
        try:
            return int(result.read_text()) or None
        except (OSError, ValueError):
            return None
        finally:
            result.unlink(missing_ok=True)

    def _start(self, pid: int, series: Path | None = None) -> None:
        """Sample the descendants of `pid` from now on, writing each sample to `series` if given."""
        with self._lock, contextlib.suppress(OSError):  # the sampler is gone: `_stop` warns
            assert self._process.stdin
            self._process.stdin.write(f"start {pid} {series}\n" if series else f"start {pid}\n")

    def _stop(self, pid: int) -> int | None:
        """The sampled peak of the descendants of `pid` since `_start`; None if not sampled."""
        with self._lock:
            if self._gone:
                return None
            with contextlib.suppress(OSError):
                assert self._process.stdin and self._process.stdout
                self._process.stdin.write(f"stop {pid}\n")
                if answer := self._process.stdout.readline():  # empty at its end
                    return int(answer) or None
            self._gone = True
            _logger.warning(
                "Memory sampler (pid %s) is gone (exit code %s): peak_memory_bytes is null for this and later jobs",
                self._process.pid,
                self._process.poll(),
            )
            return None

    def close(self) -> None:
        with contextlib.suppress(OSError):
            assert self._process.stdin
            self._process.stdin.close()  # ends `serve`
        self._process.wait()
        self._wrapper_results.cleanup()

    def __enter__(self) -> MemorySampler:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl-C reaches the whole process group; the runner closes us
    serve(float(sys.argv[1]))
