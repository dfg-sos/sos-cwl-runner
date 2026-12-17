"""Writing the run trace's records (see the package)."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


def now_ns() -> int:
    return time.perf_counter_ns()


def duration_ms(t_start: int, t_end: int) -> float:
    return (t_end - t_start) / 1e6


def default_trace_file(workflow: str | None) -> str:
    """`<workflow stem>-<YYYYmmdd-HHMMSS>.jsonl`, in the current directory."""
    stem = Path(urlparse(workflow or "").path).stem or "run"
    return f"{stem}-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"


class _TraceFile(argparse.Action):
    """`--trace-file FILE` turns on `--trace` too. FILE needs an extension: the files of its jobs go to a directory
    named like it without one."""

    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace, values: Any, *_: Any) -> None:
        if not Path(values).suffix:
            parser.error(f"--trace-file {values}: needs an extension (e.g. .jsonl), its jobs' files go to {values}/")
        namespace.trace, namespace.trace_file = True, values


class TraceWriter:
    """Appends records to the trace file; with path=None all writes are no-ops.

    Each record is a single `write` to a file opened with O_APPEND, so records of concurrent threads, and of
    concurrent runs appending to the same file, do not interleave (on a local file system, not on NFS). Every
    record gets the `run_id`, so the records of several runs in one file stay apart.
    """

    @staticmethod
    def add_arguments(group: argparse._ArgumentGroup) -> None:
        """`--trace`, `--trace-file` (sets `trace` too) and `--run-id`."""
        group.add_argument(
            "--trace",
            action="store_true",
            help="Append a trace of the run to <workflow>-<YYYYmmdd-HHMMSS>.jsonl in the current directory: "
            "environment, arguments, hook durations and the extensions' observations, one JSON object per line.",
        )
        group.add_argument(
            "--trace-file",
            action=_TraceFile,
            metavar="FILE.jsonl",
            help="Append the trace to this file instead (turns on --trace); runs appending to one file stay apart by "
            "their run id.",
        )
        group.add_argument("--run-id", default=None, help="Run id written to every trace record (default: random).")

    @classmethod
    def from_args(cls, args: argparse.Namespace) -> TraceWriter:
        """To the file of `--trace-file`; with `--trace` alone to `<workflow stem>-<YYYYmmdd-HHMMSS>.jsonl` in the
        current directory; without either, writing nothing."""
        if not args.trace:
            return cls(None)  # every write a no-op
        return cls(args.trace_file or default_trace_file(args.workflow), args.run_id)

    def __init__(self, path: str | None, run_id: str | None = None):
        self.run_id = run_id or uuid.uuid4().hex
        self.path = Path(path).absolute() if path else None
        self._fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644) if path else None

    @property
    def enabled(self) -> bool:
        return self._fd is not None

    @property
    def directory(self) -> Path:
        """The trace's directory; records name files relative to it."""
        assert self.path is not None
        return self.path.parent

    def job_dir(self, job: str) -> Path:
        """Where the files of `job` go, relative to `directory`: `<trace>/<run_id>/<job>/`, `<trace>` the trace's name
        without its extension. A directory per run, as runs appending to the same trace have jobs of the same names."""
        assert self.path is not None
        return Path(self.path.stem, self.run_id, job)

    def write(self, record_type: str, **fields: Any) -> None:
        if self._fd is None:
            return
        line = json.dumps({"record": record_type, "run_id": self.run_id, **fields}, default=str)
        os.write(self._fd, (line + "\n").encode())

    @contextlib.contextmanager
    def timed(self, record_type: str, **fields: Any) -> Iterator[dict[str, Any]]:
        """Writes a record with the duration of the `with` body (also if it raises); the body can add fields."""
        t_start = now_ns()
        try:
            yield fields
        finally:
            t_end = now_ns()
            self.write(record_type, **fields, t_start=t_start, t_end=t_end, duration_ms=duration_ms(t_start, t_end))

    def close(self) -> None:
        if self._fd is not None:
            fd, self._fd = self._fd, None
            os.close(fd)
