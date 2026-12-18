# Schemaxis

Schemaxis runs a workflow across applications on a Linux workstation. A template describes the work, its inputs and the files each stage publishes. Write it as a Python dictionary, or as JSON for the command line and Studio. The command line also accepts optional YAML input. A separate parameters file can vary inputs across a study. The engine plans the jobs, reuses work shared by several states and writes a run folder that you can open in Studio or Viewer.

## Install the Linux preview

From the source checkout, install the public packages together in a virtual environment.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install . ./core ./adaptors
```

If you have the preview wheels, install from their directory with `python -m pip install --no-index --find-links /path/to/wheels schemaxis`. The installation provides the rebuilt command line, Studio, Viewer and the public FreeCAD, Gmsh and ParaView adaptors. Install the native applications separately for workflows that need them.

## Run the command example

The first workflow uses the Linux commands `m4`, `xxd`, `wc`, `sh` and `sort`. From the checkout, copy the example into a writable directory.

```sh
example=$(mktemp -d)
cp -R core/reference/r1 "$example/r1"
cd "$example/r1"
schemaxis check template.json parameters.json
schemaxis plan template.json parameters.json
schemaxis run template.json parameters.json --folder run
schemaxis-viewer run
```

Open `schemaxis-studio template.json` to edit the workflow and start another run. The [Studio quickstart](docs/studio-preview-quickstart.md) walks through the example and its published results.

## Author a workflow in Python

Pass dictionaries directly to the installed `schemaxis_core` API. This example checks a command, plans its jobs and publishes a text file.

```python
from schemaxis_core import check, plan, run

workflow = {
    "version": "schemaxis.workflow/2",
    "stages": [{
        "id": "greeting",
        "document": {
            "version": "schemaxis.command/1",
            "command": ["printf", "Hello from Schemaxis!"],
            "stdout": "hello.txt",
            "outputs": {"message": {"path": "hello.txt", "type": "text"}},
        },
    }],
}
assert check(workflow) == []
print(plan(workflow).to_dict())
record = run(workflow, folder="python-run")
print(record["states"][0]["greeting"]["message"])
```

## Workflows and integrations

The [command study](core/reference/r1), [CAD and meshing study](adaptors/reference/r2) and [ParaView CFD study](adaptors/reference/r3) use the same workflow grammar. Native application locations can be supplied with `SCHEMAXIS_FREECAD`, `SCHEMAXIS_GMSH` and `SCHEMAXIS_PARAVIEW`. Install the optional [MCP server](mcp) for a trusted local client. The HELYX solver integration is distributed separately.

The Linux preview targets FreeCAD 1.1.4, Gmsh 4.15.2 and ParaView 5.13.3. ParaView 5.13.2 is also accepted for serial jobs. Run `schemaxis check template.json parameters.json --report` for program paths, versions, licence status and resource estimates. Sites running licensed software must verify any unknown entitlements. The [execution guide](docs/execution.md) covers optional YAML, readiness probes, sweep warnings, execution limits, parallel ParaView and CAD formats. See the [design](core/DESIGN.md) for the execution model.

## Studio

Run `schemaxis-studio` on Linux for the full desktop, including Adaptor
Workbench, Workflow Designer, Case Runner and the original help. Use
`schemaxis-studio --workspace ./study` for a separate workspace. The default
workspace is `$XDG_STATE_HOME/schemaxis/studio`, normally under
`~/.local/state`. Full Studio needs POSIX file locking.

For a first study, configure the ParaView installation in Studio, create a
ParaView instance from **Slice sweep**, enter 3 positions and run it.
For serial ParaView batches the core schedules a complete publication job.
The ParaView adaptor resolves expressions and handles each visit in that job.
Compatible jobs can reuse a process. Reopen the resulting checkpoint in the
Workbench to inspect its files. The job record is in `scheduler/run.json`
under the attempt directory.

MPI runs, custom application library paths and state bundles use the
isolated native launcher. Use `--isolated` to select that launcher for all
ParaView batches. Other desktop adaptors and live sessions keep their
existing execution paths.

The command line and `schemaxis-studio --preview` use
`schemaxis.workflow/2` and separate parameters. Opening a JSON file with
that version or `schemaxis.parameters/1` from the Studio command line
automatically selects the preview unless you pass full desktop options.
The full Designer still exports its original workflow format for Case Runner.
Opening an existing study does not convert its format.
Keep an existing installation separate when trying the preview.

See the [Viewer guide](docs/artifact-viewer.md) for file formats and limits
and the [open work](TODO.md) for remaining qualification.

## Licence

Copyright (C) 2026 David L. F. Gaden. Licensed under the
[Apache License 2.0](LICENSE). Third-party material keeps its own licence.
See [NOTICE](NOTICE) and [LICENSES/](LICENSES).

Integrated database-backed case history and CFD solver integrations are
separate components. See the [distribution boundary](docs/distribution.md).
"Schemaxis" is a trademark of David L. F. Gaden. See [TRADEMARKS.md](TRADEMARKS.md).
Application names are trademarks of their respective owners. Their use here
does not imply endorsement.
