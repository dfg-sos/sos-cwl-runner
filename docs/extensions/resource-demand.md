# Extension: resource demand
Annotates how the memory and time of a tool grow with its inputs (**parametric dependencies**),
next to the input schema. `sos-cwl-lint` validates the annotation with SHACL against the
[SOS vocabularies](https://dfg-sos.github.io/ontologies/) and shows it in Big O notation;
`sos-cwl-runner` logs it with the measured inputs of every job. The annotation states only the
**shape**; an estimator, a separate service, fits the coefficients to the measurements.

## Annotation
```yaml
$schemas: [https://dfg-sos.github.io/ontologies/releases/eo-formats/2.0.0/eo-formats.owl]
$namespaces:
  eo:  "https://dfg-sos.github.io/ontologies/eo-formats#"
  rd:  "https://dfg-sos.github.io/ontologies/resource-demand#"
hints:
  ResourceRequirement:
    rd:ramDemand:                          # O(n + v)
      - {n: rd:Linear}
      - {v: rd:Linear}
    rd:timeDemand:                         # O(b · n + v): rasterize the zones, scan every band
      - {b: rd:Linear, n: rd:Linear}
      - {v: rd:Linear}
inputs:
  raster:
    type: File
    format: eo:GeoTIFF
    rd:complexityVariables:
      - {symbol: n, measure: eo:PixelCount}
      - {symbol: b, measure: eo:BandCount}
  zones:
    type: File
    format: eo:GeoJSON
    rd:complexityVariables:
      - {symbol: v, measure: eo:VertexCount}
```
- **Inputs** declare *what* drives demand: variables, each a `symbol` and a `measure`.
- **`ResourceRequirement`** (`hints` or `requirements`) declares *how*, per resource: a list of
  terms that are **added**, each mapping variables to complexity classes that are **multiplied**.
  `{}` is a constant; `k: rd:Constant` says `k` was considered and has no effect.
- `rd:Exponential` grows as 2^x; a factor gives another base as a mapping:
  `{d: {complexity: rd:Exponential, base: 4}}` is 4^d (a quadtree of depth d,
  [example](../../tests/resource_demand/cwl/tiles.cwl)). The base is part of the class, not a coefficient.
- `rd:Polynomial` grows as x^k for the factor's `exponent` (k ≥ 0): `{n: {complexity: rd:Polynomial,
  exponent: 1.5}}` is n^1.5, between the named classes.
- On a `File[]` input, `rd:FileSize` and domain measures are taken from each File and combined by the
  variable's `aggregation`, else the measure's `rd:defaultAggregation`: `{symbol: l, measure: eo:FeatureCount,
  aggregation: rd:Max}` is the largest file's feature count ([example](../../tests/resource_demand/cwl/count-features.cwl)).
  `rd:ArrayLength` and derived measures are taken from the whole array.
- Plain cwltool accepts and ignores the annotation. Symbols must not be `id`, `name`, `type` or
  `format`, which CWL's loader rewrites into IRIs.

| Vocabulary terms | |
|---|---|
| Resources | `rd:ramDemand` (MiB, as `ramMin`), `rd:timeDemand` (seconds, wall clock) |
| Complexity classes | `rd:Constant`, `Logarithmic`, `Linear`, `Linearithmic`, `Quadratic`, `Cubic`, `Polynomial` (`rd:exponent`), `Exponential` (`rd:base`, default 2) |
| Direct measures | `rd:Value` (numbers), `rd:ArrayLength` (arrays), `rd:FileSize` (File, File[]) |
| Domain measures | `rd:Measure` subclasses from `$schemas`, e.g. `eo:PixelCount`, `eo:FeatureCount`; `rd:appliesToFormat` names their formats, `rd:defaultProbe` their probe |
| Derived measures | `rd:DerivedMeasure` + `probe: probes/x.cwl`, see [Probes](#probes) |
| Aggregations | `rd:Sum` (`rd:FileSize`'s default), `rd:Max`, `rd:Mean`, `rd:Median`; 0 for an empty array |

Examples, all tested: [`tests/resource_demand/cwl/`](../../tests/resource_demand/cwl/).

## Design time: `sos-cwl-lint`
```sh
uv run sos-cwl-lint --extension resource-demand tests/resource_demand/cwl/zonal-stats.cwl
```
```
[resource-demand] tests/resource_demand/cwl/zonal-stats.cwl
  tests/resource_demand/cwl/zonal-stats.cwl
    n = eo:PixelCount(raster)
    b = eo:BandCount(raster)
    v = eo:VertexCount(zones)
    ram:  O(n + v)
    time: O(b · n + v)
```
The vocabularies: `rd:` is a release, `--resource-demand-vocabulary VERSION` (default `1.7.0`),
downloaded once into `~/.cache/sos-cwl/` (or `$SOS_CWL_CACHE`), or the URL or path of an unreleased
file; domain vocabularies are the document's `$schemas`. The SHACL shapes are released with `rd:`
([`resource-demand-shapes.ttl`](https://dfg-sos.github.io/ontologies/releases/resource-demand/1.7.0/resource-demand-shapes.ttl);
next to an unreleased file). They check that
- a `symbol` is a name and a `measure` a `rd:Measure` subclass that fits its input: its type
  (`Value` on numbers, ...) and, with `rd:appliesToFormat`, its declared format;
- `DerivedMeasure` has a `probe` and no other measure has one;
- every factor names a declared variable and a complexity class; unused variables are warnings;
- a `base` is a number greater than 1, and only next to `rd:Exponential`; an `exponent` a number of at
  least 0, needed by `rd:Polynomial` and only there;
- an `aggregation` is a `rd:Aggregation` on a `File[]` input, not for a measure of the whole array;
  a measure without `rd:defaultAggregation` (`eo:BandCount`) needs one there;
- a variable or factor has no unexpected keys (a misspelled `meassure`).

Probes are checked against their [contract](#probes) by loading them. Malformed annotations
(no `symbol`, a symbol twice, a demand that is not a list of mappings, a factor mapping without
`complexity`) are reported before SHACL: the run time reads the annotation without the shapes.

## Run time: `demand` records
```sh
uv run sos-cwl-runner --trace-file run.jsonl --resource-demand log tests/resource_demand/cwl/concat.cwl tests/resource_demand/cwl/jobs/concat.yml
```
- `--resource-demand log` (turns on [job-trace](job-trace.md), and so `--trace`) adds a `demand` record per job of an annotated tool, after its
  command ran (also when it failed or was killed);
  `off` (the default) does not read the annotations. A job is never changed.
- `--resource-demand-probes` also runs the [probes](#probes); without, derived and domain measures are `null`.
- The `job` record has the [inputs](../trace.md#the-jobs-inputs) of every job, annotated or not.

| `record` | Fields |
|---|---|
| `demand` | step, job, tool, source (`hints`/`requirements`), variables (`{symbol: {port, measure, value}}`, aggregated ones also `aggregation`, probed ones `probe_ms` and `error`), demands (`{ram\|time: [[{variable, complexity}, ...], ...]}`, a factor with `base` or `exponent` only where the annotation gives one), measured (`{exit_code, command_ms, peak_memory_bytes}`, as in the `job` record) |

Each is one sample for fitting the coefficients: the variables, measured before the job, and the measured time
(`command_ms`) and RAM (`peak_memory_bytes`). Killed commands are samples too. Their `exit_code` is the raw code
of the command cwltool starts, so how a kill shows depends on the runtime: for a local job it is the negative
signal (`-9` for SIGKILL, as by the OOM killer); a container client exits normally and reports `128 + signal`
(`137` from `docker run`). Deciding what counts as a memory kill is left to the analysis. A kill of the runner
itself (e.g. by a batch system's memory limit) leaves no record.

## Probes
A probe is a `CommandLineTool` with exactly one input and exactly one numeric output. It takes
- a derived measure, from the whole input: the annotation names it,
  `{symbol: c, measure: rd:DerivedMeasure, probe: probes/cloud-fraction.cwl}`
  ([example](../../tests/resource_demand/cwl/probes/cloud-fraction.cwl)); its input has the annotated input's type;
- a domain measure, from one `File`: its vocabulary names it (`rd:defaultProbe`, e.g. the
  [EO probes](https://dfg-sos.github.io/parametric-dependency-probes/)); on a `File[]` it runs once per File,
  and `probe_ms` adds up their times.

The runner runs it before the job with cwltool's Python API, staged and containerised like any step
with the run's settings; its outputs go to a temporary directory. Each value is probed once per run.
A released probe (a URL with a version folder, `/v0.1.0/`) is downloaded once into the cache, like `rd:`.
A broken or failing probe never fails the job: the value is `null`, the record gets `error`. Probing
counts towards the `hook` record; cwltool's overhead makes even a trivial probe take about a second.

## Tests
```sh
uv run pytest tests/resource_demand
```
No network needed: [`tests/resource_demand/vocabularies/`](../../tests/resource_demand/vocabularies/)
holds the rd release and `eo-formats.owl`, which the examples name in `$schemas`. The tests' cache holds the
rd release and, in place of the EO default probes, a stand-in
([`byte-count.cwl`](../../tests/resource_demand/cwl/probes/byte-count.cwl)).

## Not yet covered
- `ResourceRequirement` of a workflow or step; only the tool's own is read.
- Lint does not check the contract of default probes.
- Nested arrays (`File[][]`) are not aggregated.
- A probe has no time limit, and its input's format is not checked.
- Big O shorthand (`rd:timeDemand: "O(n * d)"`); only the structured form.
- Output sizes as demands, to chain estimates along a workflow.
- The memory of jobs in containers of a Docker or Podman daemon: `peak_memory_bytes` is `null`.
