"""What plain CWL knows about the inputs of a job, for its `job` record: each input port's type and, by type, the size
and format of a File, the count and summed size of a File[], the length of another array, or the value of a number,
string, enum or boolean. Only the CWL values are read, never a file."""

from __future__ import annotations

from typing import Any

from cwltool.process import shortname

from sos_cwl.core.cwl_helpers import CWLPortType, type_kind, type_name
from sos_cwl.core.extension import JobContext

VALUES = ("int", "long", "float", "double", "string", "enum", "boolean")  # recorded as they are


def job_inputs(ctx: JobContext) -> dict[str, dict[str, Any] | None]:
    """Every input port of the job's tool, by short name."""
    ports = {shortname(param["id"]): param["type"] for param in ctx.tool.tool["inputs"]}
    return {port: input_entry(cwl_type, ctx.inputs.get(port)) for port, cwl_type in ports.items()}


def input_entry(cwl_type: Any, value: CWLPortType) -> dict[str, Any] | None:
    """One input; None for an optional input without a value."""
    if value is None:
        return None
    kind, items = type_kind(cwl_type)
    entry: dict[str, Any] = {"type": type_name(kind, items)}
    if kind == "File" and isinstance(value, dict):
        entry |= {"size": value.get("size"), "format": value.get("format")}
    elif kind == "array" and items == "File" and isinstance(value, list):
        sizes = [file.get("size") for file in value]
        entry |= {"count": len(value), "size": None if None in sizes else sum(sizes)}
    elif kind == "array" and isinstance(value, list):
        entry["length"] = len(value)
    elif kind in VALUES:
        entry["value"] = value
    return entry
