"""`sos-cwl-runner`: unmodified cwltool with the hooks of all installed extensions.

Extensions are found through the entry point group `sos_cwl.extensions` (see pyproject.toml), so
the core does not import them. Every cwltool flag works as usual; each extension adds its own. A requested extension
turns on those it requires.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import os
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

import cwltool.main
from cwltool.argparser import arg_parser
from cwltool.context import LoadingContext

from ..extension import Extension, Extensions, UsageError
from ..tool import ExtensibleCommandLineTool
from ..trace import RunTrace, TraceWriter


def parse_args(argv: Sequence[str], extensions: Extensions) -> tuple[argparse.Namespace, list[str]]:
    """cwltool's arguments plus the core's and every extension's group, configured; also the destinations of the
    core's and the extensions' arguments, for the run record."""
    parser = arg_parser()
    parser.prog = Path(sys.argv[0]).name if sys.argv and sys.argv[0] else "sos-cwl-runner"
    core = parser.add_argument_group("run trace")
    TraceWriter.add_arguments(core)
    groups = [core]
    for ext in extensions:
        groups.append(parser.add_argument_group(ext.group_title))
        ext.add_arguments(groups[-1])
    addl = [x for x in os.environ.get("CWLTOOL_OPTIONS", "").split(" ") if x]
    args = parser.parse_args(addl + list(argv))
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
    trace = TraceWriter.from_args(args)
    trace.write("run", **asdict(run))  # first, so every run in a trace says what it was started with
    with contextlib.ExitStack() as cleanup:  # closes in reverse: every extension, then the trace
        cleanup.callback(trace.close)
        for ext in extensions:
            cleanup.callback(ext.close)
        loading_context = LoadingContext(vars(args))
        loading_context.construct_tool_object = functools.partial(ExtensibleCommandLineTool.make, extensions, trace)
        return cwltool.main.main(args=args, loadingContext=loading_context)


if __name__ == "__main__":
    sys.exit(main())
