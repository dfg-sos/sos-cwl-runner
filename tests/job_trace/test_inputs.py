"""The inputs of a job in its `job` record: what CWL knows about each input."""

import json
from pathlib import Path

from sos_cwl.core.cli import runner
from sos_cwl.extensions.job_trace import JobTraceExtension

INPUTS = Path(__file__).parent / "cwl" / "inputs"
GEOTIFF = "https://dfg-sos.github.io/ontologies/eo-formats#GeoTIFF"


def jobs(tmp_path, document, job):
    trace = tmp_path / "t.jsonl"
    args = ["--quiet", "--no-container", "--outdir", str(tmp_path / "out"), "--trace-file", str(trace), "--job-trace"]
    assert runner.main([*args, str(INPUTS / document), str(INPUTS / job)], extensions=[JobTraceExtension()]) == 0
    return [r for r in map(json.loads, trace.read_text().splitlines()) if r["record"] == "job"]


def test_every_kind_of_input(tmp_path):
    [record] = jobs(tmp_path, "every-kind.cwl", "every-kind.yml")
    assert record["inputs"] == {
        "raster": {"type": "File", "size": 4, "format": GEOTIFF},
        "tiles": {"type": "File[]", "count": 2, "size": 4 + 6},
        "depth": {"type": "int", "value": 3},
        "ratio": {"type": "double", "value": 0.5},
        "name": {"type": "string", "value": "north"},
        "mode": {"type": "enum", "value": "exact"},
        "verbose": {"type": "boolean", "value": True},
        "bands": {"type": "int[]", "length": 3},
        "folder": {"type": "Directory"},
        "options": {"type": "record"},
        "mask": None,  # optional, not given
    }


def test_each_scattered_job_has_its_own(tmp_path):
    records = jobs(tmp_path, "scatter.cwl", "scatter.yml")
    assert sorted(r["inputs"]["file"]["size"] for r in records) == [4, 6]
