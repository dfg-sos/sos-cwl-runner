"""Peak memory of the jobs' commands (Linux only): `MemorySampler.wait` takes the larger of two lower
bounds,

- sampled while the command runs (`descendants_memory`): covers tools whose processes add up, but may miss short-lived
  processes. Sampled in a process of its own (`serve`, this file run as a script), as a thread in the runner would
  wait for cwltool's GIL on every /proc read (~170 ms instead of 20 ms per sample);
- recorded by the kernel once the command exited: the peak of its largest process, also of short-lived ones.
  Read by memory_wrapper.py in front of the command (`MemorySampler.command_prefix`).
"""

from __future__ import annotations

import contextlib
import logging
import os
import select
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

INTERVAL_S = 0.02
MEMORY_WRAPPER = Path(__file__).with_name("memory_wrapper.py")

_logger = logging.getLogger("cwltool")  # where cwltool logs its jobs


def descendants_memory(pid: int) -> int:
    """A lower bound of the peak memory of the descendants of `pid` (the command behind memory_wrapper.py) so far:
    their summed resident memory, or the largest peak of one of them (VmHWM, since its exec), if that is larger. So a
    process seen once gives its peak, however short. Follows /proc/<pid>/task/*/children (a kernel with
    CONFIG_PROC_CHILDREN, the default of common distributions), which visits only the tree, not every process on the
    host."""
    rss = largest_process_peak = 0
    pids = [pid]
    for p in pids:  # breadth-first: children are appended while iterating
        with contextlib.suppress(OSError):  # exited meanwhile
            if p != pid:  # not memory_wrapper.py itself
                for line in Path(f"/proc/{p}/status").read_text().splitlines():  # a zombie has neither field
                    key, _, value = line.partition(":")
                    if key == "VmRSS":
                        rss += int(value.split()[0]) * 1024  # kB
                    elif key == "VmHWM":
                        largest_process_peak = max(largest_process_peak, int(value.split()[0]) * 1024)
            for thread in os.listdir(f"/proc/{p}/task"):  # not Path.glob: ~5x slower with many threads
                with open(f"/proc/{p}/task/{thread}/children") as children:
                    pids += map(int, children.read().split())
    return max(rss, largest_process_peak)


def serve() -> None:
    """The sampler process: reads `start <pid>` and `stop <pid>` lines on stdin and answers each `stop` on stdout
    with the peak of that pid's `descendants_memory` (0: the command exited before the first sample). Samples each
    started pid every INTERVAL_S; ends when stdin closes."""
    peaks: dict[int, int] = {}
    next_sample = time.monotonic()
    with open(sys.stdin.fileno(), "rb", buffering=0) as commands:  # unbuffered: what select sees is not read yet
        while True:
            if select.select([commands], [], [], max(0.0, next_sample - time.monotonic()))[0]:
                line = commands.readline()
                if not line:
                    return
                command, pid = line.split()
                if command == b"start":
                    peaks[int(pid)] = descendants_memory(int(pid))  # at once, for commands shorter than a round
                else:
                    print(peaks.pop(int(pid), 0), flush=True)
            if time.monotonic() >= next_sample:
                for wrapper, peak in peaks.items():
                    peaks[wrapper] = max(peak, descendants_memory(wrapper))
                next_sample = time.monotonic() + INTERVAL_S


class MemorySampler:
    """The runner's end of the sampler process, shared by the threads of parallel jobs: start a command behind
    `command_prefix`, then `wait` for it and get its peak memory."""

    def __init__(self) -> None:
        # what memory_wrapper.py writes, by its pid
        self._wrapper_results = tempfile.TemporaryDirectory(prefix="sos-cwl-memory-wrapper-")
        # -P: not this file's directory on sys.path, where its siblings could shadow modules
        self._process = subprocess.Popen(
            [sys.executable, "-P", __file__], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1
        )
        self._lock = threading.Lock()
        self._gone = False  # then the jobs run on without peaks

    @property
    def command_prefix(self) -> list[str]:
        """What to put in front of a command to `wait` for: memory_wrapper.py."""
        return [sys.executable, "-I", "-S", str(MEMORY_WRAPPER), self._wrapper_results.name]

    def wait(self, process: subprocess.Popen[str]) -> int | None:
        """Waits for `process`, started behind `command_prefix`, to exit, as `Popen.wait` does, and returns the peak
        memory of the command's tree: the larger of the sampled one and the kernel's of its largest process; None if
        neither."""
        self._start(process.pid)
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

    def _start(self, pid: int) -> None:
        """Sample the descendants of `pid` from now on."""
        with self._lock, contextlib.suppress(OSError):  # the sampler is gone: `_stop` warns
            assert self._process.stdin
            self._process.stdin.write(f"start {pid}\n")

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
    serve()
