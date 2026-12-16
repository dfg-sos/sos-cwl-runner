"""`sos-cwl-runner`: unmodified cwltool with the hooks of all installed extensions.

Extensions are found through the entry point group `sos_cwl.extensions` (see pyproject.toml), so
the core does not import them. Every cwltool flag works as usual; each extension adds its own. A requested extension
turns on those it requires.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

import cwltool.main
from cwltool.argparser import arg_parser
from cwltool.context import LoadingContext

from ..extension import Extension, Extensions, UsageError
from ..runtime import Runtime
from ..trace import MemorySampler, RunTrace, TraceWriter


def parse_args(argv: Sequence[str], extensions: Extensions) -> tuple[argparse.Namespace, list[str]]:
    """cwltool's arguments plus the core's and every extension's group, configured; also the destinations of the
    core's and the extensions' arguments, for the run record."""
    parser = arg_parser()
    parser.prog = Path(sys.argv[0]).name if sys.argv and sys.argv[0] else "sos-cwl-runner"
    core = parser.add_argument_group("SOS runner")
    core.add_argument(
        "--trace",
        metavar="FILE.jsonl",
        default=None,
        help="Append a trace of the run: environment, arguments, how each job ran (durations, exit code, peak "
        "memory), hook durations and the extensions' observations (one JSON object per line). What a job writes to "
        "a stdout or stderr its tool does not declare goes to FILE.logs/<run id>/<job>/ (not with --log-dir).",
    )
    core.add_argument("--run-id", default=None, help="Run id written to every trace record (default: random).")
    groups = [core]
    for ext in extensions:
        groups.append(parser.add_argument_group(ext.group_title))
        ext.add_arguments(groups[-1])
    addl = [x for x in os.environ.get("CWLTOOL_OPTIONS", "").split(" ") if x]
    args = parser.parse_args(addl + list(argv))
    if args.trace and args.log_dir:  # cwltool would copy each job's logs onto themselves
        parser.error("--trace writes the jobs' logs next to the trace; it does not work with --log-dir")
    # What cwltool.main.main does after parsing; it skips that when given parsed `args`.
    if args.record_container_id:
        if not args.cidfile_dir:
            args.cidfile_dir = os.getcwd()
        del args.record_container_id
    try:
        extensions.resolve_dependencies(args)
    except UsageError as exc:
        parser.error(str(exc))
    for ext in extensions:
        try:
            ext.configure(args)
        except UsageError as exc:
            parser.error(f"{ext.name}: {exc}")
    return args, [a.dest for g in groups for a in g._group_actions]


def main(argv: Sequence[str] | None = None, extensions: Sequence[Extension] | None = None) -> int:
    extensions = Extensions.installed() if extensions is None else Extensions(extensions)
    args, recorded = parse_args(sys.argv[1:] if argv is None else argv, extensions)
    run = RunTrace.collect(extensions, arguments={dest: getattr(args, dest) for dest in recorded})
    trace = TraceWriter(args.trace, args.run_id)
    trace.write("run", **asdict(run))  # first, so every run in a trace says what it was started with
    with contextlib.ExitStack() as cleanup:  # closes in reverse: the memory sampler, every extension, the trace
        cleanup.callback(trace.close)
        for ext in extensions:
            cleanup.callback(ext.close)
        sample_memory = trace.enabled and sys.platform == "linux"  # elsewhere peak_memory_bytes is null
        memory_sampler = cleanup.enter_context(MemorySampler()) if sample_memory else None
        runtime = Runtime(extensions, trace, memory_sampler)
        loading_context = LoadingContext(vars(args))
        loading_context.construct_tool_object = runtime.make_tool
        return cwltool.main.main(args=args, loadingContext=loading_context)


if __name__ == "__main__":
    sys.exit(main())
