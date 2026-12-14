# Checking and running a study

Run these commands from the checkout or extracted Linux preview in the environment where
you installed Schemaxis. Give each run an empty folder.

```bash
schemaxis check core/reference/r1/template.json core/reference/r1/parameters.json --report
schemaxis plan core/reference/r1/template.json core/reference/r1/parameters.json
schemaxis run core/reference/r1/template.json core/reference/r1/parameters.json --folder study
schemaxis-viewer study
```

R1 has three states. The first and third share outputs because the height and
width repeat together. Inspect `states` in `study/run.json` to find each
published path. The plan lists every job's state numbers and sweep values.
A sweep with no consumer adds no states. Check, the plan and the run summary
warn about omitted sweeps so you can reconnect the input or remove it.
Unused ordinary constants are allowed.

When you reopen a run, Viewer keeps its original status and reports
missing published paths separately. This checks presence. Use the
recorded hashes to verify file contents.

For a ParaView study, change the time and slice position to change the
physical data. Changing just the scene, such as the colouring or camera,
keeps the existing integral tables and data exports. Each view still has
its own published paths. In `run.json`, `reusedOutputs` maps each shared
output name to the job that produced it. Treat linked results as read-only
or request `copyOutputs` before editing individual copies.

Inspect the images as well as the tables. Forcing software OpenGL with
`LIBGL_ALWAYS_SOFTWARE=1` can produce images containing only the axes on
some Linux systems. If this happens, try the site's default renderer and
compare slices at different positions.

## Readiness

The ordinary check writes its list of faults to standard output and reports
programs and warnings on standard error. Add `--report` for a JSON object
containing the faults, warnings, planned state count, applications and
resource estimates. Python callers can use `schemaxis_core.assess` or keep
using `check` for the fault list. Planning, discovery and inspection with
`--no-readiness` do not launch applications.
Studio also applies form edits by inspection. Use Check or Run for
site readiness.

Readiness uses trusted site installations. The public application adaptors
run a fixed version query in each candidate's Python with a ten-second
timeout per candidate. Probes add startup time. They are shared within a
check or run. Workflow commands are never executed by check. Run uses the
selected native launch path and records it under `applications`. The summary
counts job and worker starts separately from these readiness queries.

| Environment variable | Select this executable | Accepted release |
| --- | --- | --- |
| `SCHEMAXIS_FREECAD` | FreeCAD command-line Python or its site launcher | 1.1.4 |
| `SCHEMAXIS_GMSH` | Python with the Gmsh module and matching native library | 4.15.2 |
| `SCHEMAXIS_PARAVIEW` | pvpython | 5.13.3 or 5.13.2 for serial work |

An explicit choice takes precedence and never silently falls back to another
installation. A site wrapper must pass the script, flags and worker pipes
through. Without an override the engine selects the newest supported release
on the search path. Gmsh defaults to the current Python environment when
the module is present. ParaView 5.13.2 has narrower test coverage, limited
to serial coupe slices. An unknown or unsupported public application version
fails readiness. Use `--no-readiness` on check or run only when managing
these checks yourself. Run still has to find an executable.

`licence` describes the availability of a native runtime entitlement.
`not-required` means the adaptor needs no licence checkout. A site adaptor
can report `available` or `unavailable`. The latter stops readiness.
`unknown` leaves verification to the site, including arbitrary command
stages and integrations without a licence query. A successful check cannot
reserve a seat. A program selected from a previous job's output can only be
resolved during execution. A sweep over known command names is checked
before any job starts. The report lists each name and its selected path
under `programs` for that stage.

## Execution limits and preferences

Set `SCHEMAXIS_EXECUTION` to an explicit JSON or YAML file to provide
defaults. For example, the following site settings allow two workers and
give each command a one-minute timeout.

```json
{
  "execution": {"maxWorkers": 2, "cpus": 4, "memoryMB": 4096},
  "adaptors": {"schemaxis.command/1": {"timeoutSeconds": 60}}
}
```

Defaults apply in order from site to adaptor document version to workflow
to stage. A parameters document's `execution` overrides shared settings
last. Workflow and parameters `cpus` and `memoryMB` are run budgets.
Stage and adaptor values reserve capacity per job. `maxWorkers` is a
run-wide concurrency limit. Budgets apply separately to concurrent runs.
The scheduler learns memory use from finished jobs and tries releasing
derived data before closing workers. The record lists these actions and
measured restart costs in `memoryActions`.

- `timeoutSeconds` limits one job's native startup and execution, including
  a retry. The default is unlimited. A timeout fails the job and preserves
  the record and completed results.
- Commands receive a copy of external input data by default. Use
  `linkExternalInputs: true` only for trusted, immutable inputs. An
  undeclared edit through a hard link can change the original before
  detection. Declare `changes` on inputs a command will edit. Use
  `copyOutputs: true` to detach handed-on and published files.
- Stage `estimatedSeconds` and `estimatedOutputMB` give initial estimates.
  Use workflow `maxSeconds` and `maxOutputMB` for projection limits. An
  initial overestimate warns. With readiness enabled, explicit limits
  trigger a first-state check before the rest of a sweep. If projected work
  exceeds a limit the run fails with `RESOURCE_LIMIT` and keeps that state.
  Look at `projection` in the record. Estimates use distinct planned jobs,
  serial work seconds, declared output bytes and the largest single-job
  memory peak. MB settings use 1,048,576 bytes. Null means unknown.
  These projections cannot guarantee elapsed time, total disk usage or a
  process memory ceiling. OS resource controls still apply.

To run a ParaView stage on two ranks, put `"execution": {"ranks": 2}`
beside its `id` and `document`. Reserve at least two CPUs. Local MPI
requires matching `mpiexec` and `pvbatch` beside `pvpython` from ParaView
5.13.3. The two-rank Linux check covers scenes and integrated tables.
Use one rank for explicit exports. Partition interfaces can duplicate
point rows in parallel CSV files. Worker memory covers the controlling
rank only. Aggregate MPI peak memory is unknown.

## Choosing the solid format

FreeCAD exports STEP by default. Set `"formats": ["brep"]` or
`"formats": ["step", "brep"]` in its document to select the files.
If a typed input requests another encoding of the same solid, the planner
can ask the producer for exactly one matching representation. For example,
a typed command input can request BREP from a STEP-producing CAD stage.

```json
{
  "source": {"$artifact": "cad", "name": "step"},
  "type": {"meaning": "solid", "encoding": "brep"}
}
```

The plan lists the connection under `conversions`. Existing STEP receivers
keep their original file. Ambiguous and unsupported conversions fail check.

## Optional YAML

Install `schemaxis[yaml]` with the preview wheels and access to PyYAML 6
or newer. The CLI recognises `.yaml` and `.yml` for either input.
Python callers may use `schemaxis_core.load_document(path)`. JSON and
Python dictionaries need no YAML package. Studio edits JSON.

Use UTF-8, a single document, unique string keys and finite JSON-compatible
values. Use true and false for booleans. Quote timestamps and dates used as
text. Explicit tags, anchors, aliases and merges are unsupported. The reader
limits composition to 128 levels and 100,000 nodes.
