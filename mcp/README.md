# Schemaxis MCP

Install the MCP server with the sibling core package. Install the sibling
adaptors package for ParaView, FreeCAD and Gmsh discovery and execution.

```sh
python -m pip install ./core ./adaptors ./mcp
schemaxis-mcp --runs /path/to/run-folders --base /path/to/workflow-inputs
```

Configure the MCP client to launch this command over stdio. The client must be
trusted to run programs and access files as the server user. In particular,
a workflow can use the core command adaptor to execute local programs.
`--base` defaults to the launch directory and resolves relative inputs.

Start with `describe_workflow`, `find_operation` and `describe_operation`.
Discovery uses operation declarations from installed adaptors. Submit the
JSON objects to `check`, `plan` and `run`. The workflow and optional parameters are
recorded by the core once the run starts.

Pass `details: true` to `check` to see the selected programs, licence
status and resource estimates. Readiness can run fixed native version
probes. Use `readiness: false` for inspection alone. An unknown licence
requires site verification. An unused sweep may leave fewer states than
expected, so review any warnings before starting work.

The server handles one run at a time by default. Set `--max-runs` to a
positive integer to allow overlapping runs. Execution budgets apply per run,
so overlapping runs can multiply CPU and memory use. A start is refused when
all run slots are occupied. The server keeps one session and can reuse an idle
application between runs. On shutdown it cancels owned work, waits for it to
finish and closes the session's applications.

Poll `run_status` using the ID returned by `run`. `stop_run` requests
cancellation for that ID, even before the first record is written, and
`run_status` confirms the result. The run folder belongs to the user and
published outputs remain after a stop. If the
record is unreadable or too incomplete to report status, `stop_run` returns
`status: null` and a `recordError` message
identifying the run.

`run_status` reports the core record's `status`, `written`, `summary`, and
`fault` when available. `completedJobs` counts the jobs in that record.
`activeJobs` is present when the record reports in-flight job IDs from its
plan. A terminal record that supplies this field gives an empty list.
The server reports `starting` while it waits for the first record. If it
observes a failure without a terminal record, it reports `status: "failed"`
and places the same fault in `fault` and `serverFault`. If a record exists,
`recordStatus` gives the last status the core recorded. The server keeps
these observations in memory for the current server process.

Use `list_outputs` and pass a returned output ID or metadata ID to
`read_output`. A directory output takes a relative file name in `member`.
Reads default to base64. Use `encoding: "utf-8"` for plain text such as CSV
or JSON. The response provides the next byte offset if more data is available.
A UTF-8 page can extend by up to three bytes to finish a character. On restarting the server, run IDs with an existing record are
readable from the same `--runs` directory. A stale running record retains its
last-write timestamp.

To run the unattended native acceptance from the repository root, select a
working ParaView installation with `SCHEMAXIS_PARAVIEW` or put its `pvpython`
on the launch search path, then run:

```sh
python mcp/tests/test_stdio.py -v
```
