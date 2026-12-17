"""The core does not import extensions, and an extension imports only the core and the extensions it requires."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from sos_cwl.core.extension import Extensions

SRC = Path(__file__).resolve().parents[2] / "src" / "sos_cwl"
EXTENSIONS = sorted(p.name for p in (SRC / "extensions").iterdir() if (p / "__init__.py").exists())


def package(cls: type) -> str:
    """`sos_cwl.extensions.<name>` of an extension class."""
    return ".".join(cls.__module__.split(".")[:3])


INSTALLED = {package(type(ext)): type(ext) for ext in Extensions.installed()}


def imported_modules(package: Path) -> set[str]:
    found = set()
    for path in package.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                found.add(node.module)
            elif isinstance(node, ast.Import):
                found.update(alias.name for alias in node.names)
    return found


def test_core_does_not_import_extensions():
    assert not {m for m in imported_modules(SRC / "core") if m.startswith("sos_cwl.extensions")}


@pytest.mark.parametrize("name", EXTENSIONS)
def test_extension_imports_only_core_and_what_it_requires(name):
    allowed = {"sos_cwl.core", *map(package, INSTALLED[f"sos_cwl.extensions.{name}"].requires)}
    imports = {m for m in imported_modules(SRC / "extensions" / name) if m.startswith("sos_cwl")}
    assert all(any(m == a or m.startswith(f"{a}.") for a in allowed) for m in imports), imports
