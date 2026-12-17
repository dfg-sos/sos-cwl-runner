# Development

## Layout
```
src/sos_cwl/core/                           the core: CLIs, hooks into cwltool, run trace; knows no extension
src/sos_cwl/extensions/job_trace/           the `job` record: durations, exit code, memory sampling, logs
src/sos_cwl/extensions/format_validation/   File Format Service client, runtime validation, format lint
src/sos_cwl/extensions/resource_demand/     annotations, SHACL validation, Big O, demand records, probes
tests/core/                                 the hooks (with a recording extension), the trace
tests/job_trace/                            one folder per extension, with its own fixtures
tests/format_validation/
tests/resource_demand/
docs/                                       the run trace, each extension, writing one, the core
```
The core's modules: [core.md](core.md#modules).

## Tests
```sh
uv run pytest                    # all unit tests (format service mocked; integration tests deselected)
uv run pytest -n auto            # the same, in parallel (as CI)
uv run pytest tests/core         # the core alone, without any extension
```
The integration tests run against a File Format Service with the test mappings:
```sh
docker run -d --rm --name sos-ffs-test -p 8000:8000 \
  -v "$PWD/tests/format_validation/fixtures/mappings:/app/mappings:ro" \
  ghcr.io/dfg-sos/file-format-service-eo:latest
uv run pytest -m "integration or not integration"   # everything
docker stop sos-ffs-test
```
The resource-demand tests need no network: they bring the vocabulary releases they use.

## Versions
cwltool 3.3.20260925135507 and cwl-utils 0.45 are pinned (`pyproject.toml`, `uv.lock`): the core
replaces methods of cwltool's jobs, so an upgrade must re-check the points in [core.md](core.md). After
changing the entry points in `pyproject.toml`, run `uv sync` again.
