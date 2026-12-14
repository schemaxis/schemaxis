# Schemaxis Studio preview on Linux

Run the R1 command workflow, inspect its published text in Viewer, then change
the height in Studio and compare the new result.

You need Bash, Python 3.10 or newer with `venv` and pip, a web browser, and the
commands `m4`, `xxd`, `wc`, `sh` and `sort` on your `PATH`.

## Install and run R1

From a source checkout, start in the repository root and run

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install . ./core ./adaptors
WORK=$(mktemp -d)
cp -R core/reference/r1 "$WORK/r1"
cd "$WORK"
```

If you have a preview archive instead, extract it first.
Set `BUNDLE` to the absolute path of the extracted
directory containing `wheels/` and `core/`. The following commands create a new
working directory and virtual environment.

```bash
BUNDLE=/absolute/path/to/extracted-preview
WORK=$(mktemp -d)
cd "$WORK"
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --no-index --find-links "$BUNDLE/wheels" schemaxis
cp -R "$BUNDLE/core/reference/r1" r1
```

In the same shell, check and plan the copied workflow, then run it with the
template defaults. Keep all the files in `r1/` together so the workflow can find
its input files.

```bash
schemaxis check r1/template.json
schemaxis plan r1/template.json
schemaxis run r1/template.json --folder cli-run
```

The check prints `[]` when it finds no problems. The plan lists five jobs and
the run summary reports `"run": 5`. The run record in `cli-run/run.json` records
`"status": "complete"`. Published files are under `cli-run/outputs/`.

## Inspect the published output

```bash
schemaxis-viewer --no-browser cli-run/outputs/make/box.txt
```

Open the local URL printed in the terminal. Double-click `box.txt` in Viewer.
The text reads `box height 5 width 2`. Press Ctrl+C in the terminal when done.

## Edit and rerun in Studio

```bash
schemaxis-studio --no-browser r1/template.json
```

Open the local URL printed in the terminal. In the JSON editor, change
`"height": 5` to `"height": 7` in `settings`. Click **Save** and wait for the dot on the
`template.json` tab to disappear, then click **Run**.
In the **Runs** panel, wait for the new row to show **complete**, then click its
**Results** button. In the results viewer, click `outputs`, then `make`.
Double-click `box.txt` to see `box height 7 width 2`.

Studio saves your edit in `r1/template.json` and writes the new result to
`r1/runs/template-<timestamp>/outputs/make/box.txt`. The first result remains in
`cli-run/outputs/make/box.txt`. Press Ctrl+C in the terminal to stop Studio.
