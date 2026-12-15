from __future__ import annotations

import atexit
import json
import os
import shutil
import tempfile
from pathlib import Path
from urllib.parse import urljoin

import pytest
from rdflib import Graph

from sos_cwl.core.cache import location
from sos_cwl.core.extension import Finding
from sos_cwl.extensions.resource_demand import Document, Vocabulary, validate
from sos_cwl.extensions.resource_demand.vocabulary import RD, RD_VERSION, SHAPES, release_url

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = Path(__file__).resolve().parent / "cwl"
VOCABULARIES = Path(__file__).resolve().parent / "vocabularies"
EO_FORMATS = VOCABULARIES / "eo-formats.owl"  # eo-formats 2.0.0, the domain vocabulary of the examples
RD_OWL = VOCABULARIES / "resource-demand" / RD_VERSION / "resource-demand.owl"  # the release loaded by default
RD_SHAPES = RD_OWL.with_name(SHAPES)

DEFAULT_PROBES = "https://dfg-sos.github.io/parametric-dependency-probes/"  # the eo: measures' rd:defaultProbe
STAND_IN_PROBE = EXAMPLES / "probes" / "byte-count.cwl"  # needs neither Docker nor the network

# A temporary cache, so the tests need no network and never write into the repository. It holds the rd release
# with its shapes and, in place of the eo: default probes, the stand-in.
_cache = Path(tempfile.mkdtemp(prefix="sos-cwl-cache-"))
atexit.register(shutil.rmtree, _cache, ignore_errors=True)
os.environ["SOS_CWL_CACHE"] = str(_cache)
_seeds = {release_url(RD_VERSION): RD_OWL, urljoin(release_url(RD_VERSION), SHAPES): RD_SHAPES}
_seeds |= {str(probe): STAND_IN_PROBE for probe in Graph().parse(EO_FORMATS).objects(None, RD.defaultProbe)}
for url, file in _seeds.items():
    location(url).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(file, location(url))


NAMESPACES = {
    "eo": "https://dfg-sos.github.io/ontologies/eo-formats#",
    "rd": "https://dfg-sos.github.io/ontologies/resource-demand#",
}


@pytest.fixture(scope="session")
def vocabulary() -> Vocabulary:
    """rd alone: enough for Big O."""
    return Vocabulary.load()


def make_tool(inputs: dict, ram: list | None = None, time: list | None = None, section: str = "hints", **extra) -> dict:
    requirement: dict = {"class": "ResourceRequirement"}
    if ram is not None:
        requirement["rd:ramDemand"] = ram
    if time is not None:
        requirement["rd:timeDemand"] = time
    tool = {
        "cwlVersion": "v1.2",
        "class": "CommandLineTool",
        "$namespaces": NAMESPACES,
        "$schemas": [EO_FORMATS.as_uri()],
        "baseCommand": ["true"],
        "inputs": inputs,
        "outputs": [],
    }
    if len(requirement) > 1:
        tool[section] = [requirement]
    tool.update(extra)
    return tool


def factor(variable: str, complexity: str = "rd:Linear") -> tuple[str, str]:
    return variable, complexity


def term(*factors: tuple[str, str]) -> dict:
    return dict(factors)


def raster(*variables: dict, fmt: str | None = "eo:GeoTIFF", type_: object = "File") -> dict:
    port: dict = {"type": type_, "rd:complexityVariables": list(variables)}
    if fmt is not None:
        port["format"] = fmt
    return port


@pytest.fixture
def check(tmp_path: Path):
    """Write a tool document, load it with cwltool and return the validation findings."""

    def run(tool: dict) -> list[Finding]:
        path = tmp_path / "tool.cwl"
        path.write_text(json.dumps(tool, indent=1))  # JSON is valid YAML
        doc = Document.load(path)
        return validate(doc.annotations, doc.vocabulary())

    return run


def messages(findings: list[Finding], severity: str | None = None) -> list[str]:
    return [i.message for i in findings if severity is None or i.severity == severity]
