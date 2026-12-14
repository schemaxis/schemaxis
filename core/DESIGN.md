# Schemaxis design

Draft 4, 2 December 2026. This page governs the code in this folder. Where
the page and the code disagree, the page is the intent, and a change to one is
committed with the matching change to the other.

## 1. What Schemaxis is

One language for describing a workflow that runs through several applications,
and an engine that checks the workflow before anything starts and then runs it
without repeating work. The first target industry is CAE. ParaView is a primary
target: it stands in for VTK-based post-processing, as FreeCAD stands in for
OpenCASCADE-based pre-processing.

## 2. Words

| Word | Meaning |
| --- | --- |
| Workflow | A template plus parameters. |
| Template | Everything the workflow does: applications, data, actions. Important values are left as variables, sweeps, references and expressions. |
| Parameters | The user-facing values for one template. With them, every variable in the template has a concrete value. A parameter may be a sweep. |
| Stage | One application's part of the workflow: an `id` and a `document`. The old code's `operations` list. |
| Operation | One action inside a document: one filter, one mesh, one command. The old code's `nodes`. |
| Document | What one application is asked to do, in that application's Schemaxis vocabulary. |
| Variable | A named, typed value in `dimensions`, `settings` or `definitions`. Custom sections: later, if ever. |
| Sweep | A variable that takes a list of values (a table or an analytic series). |
| State | One combination of everything that varies across the pipeline: sweeps, times, anything iterable. Replaces "visit". |
| Job | One stage at one combination of the things that stage actually reads. |
| Output | A file or value a job produces. A later stage may name it as an input before it exists. |
| Check | Inspection plus optional site readiness. Inspection starts no applications. Readiness may run fixed adaptor probes. |
| Run | Everything one action by the user sets going, from start to finish: one template with one full set of parameters, every state and every job. Pressing start, pressing enter and submitting a prompt each begin a run. It ends with a summary, shown where the action was taken. |
| Record | What a run leaves behind: what was asked, what was produced. |
| Adaptor | An application's Schemaxis vocabulary, and the code that carries it out. The vocabulary sits above the application's own API: at the least a thin wrapper (a file converter), at the most a declarative pipeline with its own data handling, iteration and output management (ParaView). |
| Worker | A running application the engine is keeping open. |
| Session | A running engine. It holds its workers for as long as it lives. |

Python dictionaries are the native form of a template and of parameters; JSON
and YAML are two ways of writing the same dictionaries.

**States are numbered like digits.** Sweeps that share a `sync` name step
together. Otherwise the first sweep steps fastest: a0 b0, a1 b0, a2 b0, a0 b1,
a1 b1, a2 b1. This numbering names the states; it is not the order they run in
(section 5.5).

**Scope of a sweep.** A sweep declared at workflow level has the same
value in every stage that reads it, so stages are in step without any `sync`.
`sync` joins two sweeps declared in the same place. A sweep declared inside one
stage's document belongs to that stage and cannot be joined by name to a sweep
inside another stage's document; declare it at workflow level instead.

## 3. The three foundations of the language

Everything in layer 1 is built from three things, and the rest of the core
reads the workflow only through them.

1. **The lookup.** Any place in a workflow can be read from any other place,
   by pointer (`$document`) or by name (inside an expression). What comes back
   is the data itself with its type, not a description of where the data is.
   This holds for an output that does not exist yet: its type and what it
   waits for are known at once, its value when the job that makes it has
   finished. In the code this is one class, `Late`.
2. **Expressions.** Arithmetic on scalars, vectors and boxes; text joined with
   `+`; names from any section, any sweep and any earlier stage's outputs
   (`stages.mesh.cells * 2`); functions with positional and named arguments,
   including functions an adaptor provides.
3. **Sweeps.** One written value becomes a series: a table of values or an
   analytic series. A sweep value may be anything a variable may be: a number,
   text, a vector, a list of any length, a dictionary.

Checking, planning and running are the same reading done at three moments.
Which sweeps a stage reads, which earlier stages it waits for, and whether two
states give it the same document all come from the lookup, with no separate
bookkeeping.

A basic user writes plain values in a parameters file. An advanced user writes
expressions, references and sweeps in the same places.

## 4. The five layers

1. **Language.** Stages across any number of applications, references to other
   places in the workflow, outputs named as future inputs, typed variables,
   sweeps. An application is a black box: the engine iterates it over the states
   whether or not it has any notion of a pipeline, down to a single console
   command.
2. **Execution.** The engine does no work twice. An application stays open
   while later jobs still need it, loaded data stays loaded while later jobs
   still need it, an identical job is not run again, and independent jobs run
   at the same time.
3. **Checking.** Every value and every output has a type. The whole workflow
   can be checked by inspection without opening one application.
4. **Access.** Python, command line, console, MCP for AI, text editing and the
   GUI. None adds behaviour of its own.
5. **Enterprise.** Storage, database, who ran what and when, archive, backup,
   restore. Built on the record; never required for a run.

**The core** is layers 1 to 3 together with the two thinnest parts of layer 4:
the Python functions and a small command line. Console, MCP and the GUI are
separate packages that hold a session.

## 5. The core

### 5.1 Shape and repositories

A Python package, `schemaxis_core`, with no dependencies outside the standard
library.

```python
problems = check(template, parameters)        # no application is started
plan     = plan(template, parameters)         # states, jobs, order, estimates
result   = run(template, parameters, "runs/x")
```

`run` opens a session, runs and closes it. A console, Studio or an MCP server
keeps one session open across many runs, so the next run finds its
applications still open. There is one way of executing, used by all of them.

| Repository | Holds |
| --- | --- |
| This repository | The core, the open-source adaptors, reference workflows R1 to R3 and their tests |
| A separate private repository | A proprietary CFD integration: the adaptor for a solver's batch commands and their vocabulary, reference workflow R4 and its tests |

An adaptor is found through Python's installed-package entry points. Installing
the private package makes its adaptor available; the core never names it.

### 5.2 Grammar kept

- Workflow keys: `version`, `stages`, `dimensions`, `settings`,
  `definitions`, `sweeps`, `maxStates`, `execution`.
- Stage keys: `id`, `document`, `execution`.
- Markers handled by the core: `$document`, `$expr` (both forms), `$value`
  (both forms), `$analytic`, `$sweep`, `$artifact`.
- Markers that belong to an application with a live pipeline (`$time`,
  `$observe`, `$sample`, `$calc`, `$call`, `$object`, `$create`) arrive with
  that application's adaptor.
- `$resource` and `$fill` wait for layers 4 and 5.

Changes from the old grammar:

- The stage list is written `stages`, so the version is
  `schemaxis.workflow/2`.
- A document may be a console command (section 5.4).
- **Parameters.** A parameters dictionary has the version
  `schemaxis.parameters/1` and any of `dimensions`, `settings`,
  `definitions`. Each entry replaces the template variable of that name. The
  template's own value is the default and fixes the type, so a template is
  itself a complete workflow. A parameter may be a sweep. The old manifest
  with pointers and labels is not carried over.
  `schemaxis_core.variables(template)` gives each variable's `section`,
  `name`, `default` as written and `type` as inferred by parameter checking.
  A sweep or a future output can have a known type. If the type cannot be
  inferred, it is `unknown`. A fault reading a default appears as `problem`
  on that row. Errors in the workflow structure raise a fault. This lookup
  neither plans jobs nor looks for applications.
- **Outputs have names.** `{"$artifact": "mesh", "name": "msh"}`;
  the old `index` still works. In an expression the same output is
  `stages.mesh.msh`. An output declared as a value (a number a solver wrote,
  for example) is read as that value.
- **Names.** A bare name is looked for in the stage's own document
  first, then in the workflow. `workflow.settings.x` still names the workflow
  explicitly.
- Text is joined with `+`, and `text(x)` turns a number into text.
- Six numbers are a list of six numbers (a symmetric tensor has six values
  too). They are a box only where a function expects a box, or where the
  author writes `box(x)`. The old code read any six numbers as a box.

### 5.3 What an adaptor provides

| It provides | Used for |
| --- | --- |
| The document version it handles and the skeleton used to generate its schema | Finding the adaptor and authoring documents |
| `check(document)` | Layer 3. Runs without the application. |
| `outputs(document)`: the outputs the document will produce, each with a type, and optionally the `times` it will hold | Layer 3. Lets `$artifact` be checked before anything runs. |
| Optionally `selections(document)` and `selected(document)`: the places in the document that stand for several values, and those values | Layer 1. A sweep inside the stage whose length may arrive late. |
| The input types it accepts | Layer 3 |
| `locate()`: where the application is on this machine, and its version | Readiness check; starting it |
| Either a command line for the job, or the file that runs inside the kept-open application (section 5.8) | Layer 2 |
| Metadata for an output that has any, in a file beside it (section 5.7) | The viewer; anything that reads results |
| Optionally: its variations on guarantee 1, in words, and its own comparison of two results (section 5.5) | Comparing runs |
| Optionally: whether the application is licensed; rough estimates of time, memory and output size | Readiness check; ordering |

**A finished adaptor** has, beyond the table above:

| It has | When |
| --- | --- |
| Faults with a code and a location for an invalid document, tested | Now |
| Its variations stated; a reference workflow, or a part in one, with the alone-against-together acceptance | Now |
| One small workflow of its own that a user can run and change | Now for new adaptors |
| The application versions it has passed on | With several versions (section 5.4) |
| Every operation and field declared as data, not as checking code | Operation declarations and document skeletons below. |
| For every operation and field: what it means, units, default, usual mistakes, a link to the application's own documentation | With the declarations. ParaView's have the meaning; the rest not yet |
| Search terms: purpose, synonyms, the application's own names | With the declarations |

The declarations, meanings and search terms are what Studio needs to explain
the part of an input a user clicks on, to edit it in a form, and to add an
operation from a list; and what an agent needs to find an operation. Not
taken from the old checklist: reading a setting back from the application
after setting it, qualification receipts, assessment scores, and a review
note for every change.

**Operation declarations (layer 3).** `schemaxis_core.installed()` gives
the adaptors by document version, including registered ones. The adaptor's
`operations()` gives read-only declarations in the order it chooses. An
adaptor without these still handles its documents and contributes no rows.

`schemaxis_core.operations(query='', *, adaptor=None, kind=None, document_version=None)`
gives a list of independent copies with the version added. No application
is located or started. Each filter matches exactly. An empty query keeps
declaration order. Otherwise every word must occur, ignoring case, somewhere
in the name, native name, meaning or search terms. Exact name or native name
matches come first. When none of the operations in scope match, try again
including option names, meanings and search terms.

Each row is a JSON object. The document version and the three names together
identify one operation.

| Key | Value |
| --- | --- |
| `documentVersion` | The version handled by the adaptor, supplied by the core |
| `adaptor`, `kind`, `name` | Short adaptor name, kind of operation and its name, each non-empty text |
| `definition` | The declaration used to check the document, as below |
| `collection` | The document key whose list takes this operation |
| `fragment` | An example list entry with replaceable values in angle brackets |

To explain an entry, match its document version and collection, then its
literal discriminator in the fragment (for example `"filter": "slice"` or
`"format": "csv"`). A setting declared directly as an option matches the
property with that name in the entry. A fragment guides placement. Other
parts of the document can still be needed for the operation to work.

A definition has a `meaning` in words and a `search` list of terms. A
named native operation has `native` (the application's name for it) and
`options` (a mapping by option name, possibly empty). If present, `inputs`
maps each port to a native name for one earlier node or to
`{"sets": "Input"}` for a non-empty list of earlier nodes. A format can
declare its `output` type and omit `native` and unused `options`. A single
setting is itself an option with search terms. Adaptors can add details
such as fixed properties, outputs written, arguments, and `changes`,
`adds` and `removes` (lists of path patterns in the case).

Operations and options can give `units` as text, `mistakes` as a list of
common mistakes in words and `link` as a documentation URL. An option can
give its own `search` terms.

An option declares its `type` and `meaning`. It can name the native property
it `sets`. `required` is a boolean, false if absent. A `default` gives the
value used on omission where known. Without one, leave the option absent.
`choices` lists the allowed values of a `choice`. These are the literal
values before considering expressions or references. The adaptor checks
any further restrictions, such as a positive length.

| Type | Value |
| --- | --- |
| `text`, `file`, `mesh` | Non-empty text, a file name, or a mesh file name, respectively |
| `path`, `time` | A normalized case-relative path, or the name of a time directory such as `"0.5"` |
| `value` | Non-empty text or a number |
| `boolean`, `integer`, `number` | `true` or `false`, a whole number, or a number |
| `choice` | One string from `choices` |
| `names`, `numbers` | A non-empty list of names or numbers, respectively |
| `files` | A list with one file name, or one or more if `series` is true |
| `vector`, `range` | Three numbers, or a pair of numbers |
| `extent` | Six integer indices, a lower and upper bound per direction |
| `field` | `["POINTS", "name"]` or `["CELLS", "name"]` |
| `colour` | A cell field name or a `field` |
| `camera` | An object with `direction` and `up`, both vectors |
| `size` | Two positive integers, width and height in pixels |

**Authoring schemas (layer 3).** `schemaxis_core.schema(version)` generates
a fresh JSON Schema (draft 2020-12) for the workflow, parameters or a
document. An unknown version or an adaptor without a skeleton gives
`None`. The workflow includes one document branch per installed version,
leaving the fields open for older adaptors. Checking still decides whether
the references, order of operations and values are meaningful.

An adaptor's `skeleton()` declares the fields specific to its document.
Use `record` and `array` from `schemaxis_core.schemas` to group fields,
`variants` with the adaptor's vocabulary and discriminator for a list of
operations, and `options` for settings on the same object. The core adds
`version`, the variable sections and `sweeps`. Schemas are generated on
request and are never maintained as separate files. The core reserves
the root `$defs`, `$id` and `$schema` keys. A skeleton that declares any
of them raises `INVALID_SKELETON`, both alone and inside a workflow.

A named operation is a `oneOf` branch with a `const` discriminator.
Descriptions, defaults, choices and requirements come from the declarations.
An option's `x-schemaxis-type` names its control type. A reference to a
node carries `node` on the reference itself, including each item in a list.
An option declared with `"pick": "point"` also carries
`"x-schemaxis-pick": "point"` beside its type. The editor can offer to fill
that value with a position picked in a view. A vector alone may be a
direction, so its type does not imply that a point can be picked.
The `$defs` entry for each shared type explains the literal value in words.
An unfamiliar option type keeps its name and accepts a general JSON value.
`value` adds the common marker alternative to a literal shape, including
at individual components of a vector. An authored field, list or object
has its literal shape first in `anyOf`, followed by the shared marker
reference. An operation can also have a marker for its discriminator.
The check resolves that value before choosing the operation.

**An adaptor knows its application.** Principles stated on 3 December 2026.
The mechanisms after them are proposed and not built.

1. *The application is used as its users use it.* A CFD case changes in place
   as it passes through set-up, meshing, renumbering, redistribution, solving
   and post-processing, and the people who run it work that way. Schemaxis
   works with that and does not ask them to change it.
2. *An adaptor knows what each operation does to what it is given:* which
   files it rewrites, which it adds, which it removes. From this the engine
   keeps every state a case passes through and gives any job the state it
   needs, without copying what does not change. A job that is repeated, or
   that starts from an earlier state, sees the files as they were; the user
   sees each case in its later state.
3. *An adaptor knows, before a run, what an operation will leave behind,* as
   far as its documents say. For a solver: which times will be stored, from
   the write interval, the number of times kept, the end time, and whether
   the run may stop when it has converged. Where one document's content is
   written by another operation (a set-up tool writing the solver's
   controls), the adaptor follows that too.
4. *Known before the run where it can be, an error at the moment where it
   cannot, never silent.* Asking for the last three times of a run that keeps
   one is a fault at the check. Where the number cannot be known, the
   selection is made when the data exists, and asking for more than exists is
   an error then.
5. *The most general request needs no count.* `all` is everything there when
   the job that makes it has finished; `latest` is the last of it.
6. *Every result is its own file, with a name and metadata that say what it
   is.* Whoever reads the results groups them (every time of one field, one
   field along a sweep) from the names and the metadata.

*Handing over* is built for adaptors that run a command (section 5.4): the
files an operation changes are copied into the job's folder and everything
else is linked, so the earlier job's folder is the earlier state; an input
from outside the run is copied in once in a run. After the job the size and
time of change of the linked files are compared, and a difference is an
error that names the file.

*Facts about a future output* are built as far as a list: an output's
declaration may carry `times` beside its type, the times it will hold.
Bounds on their number, and a declaration that follows a document another
operation writes, are not built.

*A sweep whose length arrives late* is built. An adaptor may say that a
place in its document stands for several values (`selections`); that place
is then a sweep inside the stage, ordered and named like any other. Where
the adaptor can give the values at the check, from the facts, the plan is
complete before the run. Where it cannot, the place counts as one value
until the stage's inputs exist at the state that runs first; the adaptor
then gives the values (`selected`) and the plan is made again with them.
Jobs are identified by what goes into them, so the jobs that have run are
the same jobs in the new plan, and the stages that wait for the length do
not start before it is known. A selection that cannot be met is a fault at
the check where the facts are known and fails the run at that moment where
they are not. The values are taken once, from the state that runs first,
and used for every state: where two states hold different times (two solves
that stop at different steps) the result is not defined, and a time that a
state does not hold takes the nearest it does.

In the ParaView adaptor a document's `time` may be one time (a number,
`"latest"` or `"first"`, taken from those stored when the job runs) or a
selection of several: `"all"`, `{"latest": n}`, `{"first": n}`, `values`,
`valueRange`, `indices`, `indexRange`. The several are taken from the time
folders of the OpenFOAM cases the document reads; the times of other files
cannot be listed without ParaView, so a selection of several in a document
that reads no OpenFOAM case is a fault at the check.

An adaptor does not decide whether it may stay open, does not see other
states, and does not verify anything about processes. The document's content is
the adaptor's business: the core reads only the markers and the declared inputs
and outputs.

### 5.4 Console commands and finding applications

A document may be a console command. Any program on the machine may be named
(`xxd`, `m4`, `tail`, `find`).

```json
{"version": "schemaxis.command/1",
 "command": ["m4", {"$expr": "'-DHEIGHT=' + text(height)"}, "box.m4"],
 "inputs":  {"box.m4": "templates/box.m4"},
 "stdout":  "box.txt",
 "outputs": {"text": {"path": "box.txt", "type": "text"}}}
```

The command runs in the job's own folder. `inputs` names the files put into
that folder before it starts and where each comes from: a path, or another
stage's output. An input may say what the command changes in it:
`"changes": ["system", "*/boundary"]`, or `true` for all of it. Those files
are the job's own copies and the rest are linked, so the earlier job's folder
stays as that job left it. A linked file that the job changed all the same is
the fault `INPUT_CHANGED`, which names the file. A file from outside the run
is copied into the run once, under `inputs/`, and handed on from there. `outputs` names the files it leaves there, each with a type.

The user tells Schemaxis where an application is only as a last resort. The
order is:

1. what the user has set, if anything;
2. the environment Schemaxis was started in (the search path; an application's
   sourced environment);
3. the places the adaptor knows the application is usually installed.

Where several versions are found, the newest one the adaptor supports is used,
unless the user has said which version to use. `check` shows which was chosen
and the record keeps it. How one adaptor serves several versions of its
application is not designed yet. Containers are a further
kind of location, added later.

### 5.5 Execution

**Guarantees.** These always hold. If one cannot be met, the run stops with an
error. An application that cannot meet one exactly is not shut out: its adaptor
states its *variation* in words and works within it. The first case is a file
that records when it was written. FreeCAD's STEP header does, so two STEP
files of one model differ in that field; the adaptor says so and compares
STEP files without it. The core's `compare` asks each adaptor whether two
results are the same, and compares bytes where the adaptor has nothing to
say.

1. The results are the same as if every job had been run on its own.
2. Inputs are bound when the job starts, by content. A file outside the run
   is read for its content once in a run, and again only if its size or time
   of change has changed since. An output that did not exist when the run
   began is an ordinary input once it does. A file inside the run is read for
   its content once, however many jobs hold it by link.
3. A job is identified by what goes into it: same application, same document,
   same input contents. It is run once in a run; wherever else that run needs
   its outputs they are given a second name by hard link, or copied where the
   storage cannot link. Nothing is taken from an earlier run.
4. An output's name says what it is: its stage's folder, the file name its
   adaptor gave it, and the value of every sweep that reaches it
   (`outputs/inspect/picture__height_7.png`). The record lists the outputs of
   every state. States that give a stage the same job share one file; its
   name carries the values of the first of them, and the record and the
   output's metadata list the values of all, as they were given.

**Policies.** These affect speed only. They never change results and never
cause a refusal.

5. *What stays open.* For each job the engine takes the cheapest thing that
   works: skip it, change the settings of the open application, replace part of
   what it has loaded, reset it, restart it, or run the job on its own. When
   memory is short an idle application lets go of what it can make again, and
   if that is not enough the one needed furthest in the future is closed and
   reopened later.
6. *Order.* A sweep that reaches an early stage forces every later stage to run
   again, so those sweeps change least often. This needs no numbers, only the
   shape of the workflow. Inside one stage the adaptor says how early in its
   own pipeline each sweep lands (`levels`), and the earliest changes least
   often. For ParaView, slowest first: the time read from the case; what
   changes the data in the volume, upstream before downstream; the colouring;
   cameras and images. If no rule fits
   every case, the order comes from measured times (the cost model).
7. *Running at the same time.* Jobs that do not depend on each other run
   together within the `execution` budget (workers, CPUs, memory, GPUs). An
   application with its own parallelism is given its ranks and threads. Where
   no memory budget is given it is the machine's physical memory, swap not
   counted. A job with nothing running beside it always starts.

The only errors are a job that fails and a single job that does not fit, on
its own, a budget the user set.

**Warnings and the summary.** A policy never refuses, but the user is told
what it cost. A warning goes to the error stream at the moment it happens and
again into the summary that ends the run, wherever the run was started. Built:
an application closed for want of memory while still needed (how often, how
much it held, what starting it again took), and swapping by the machine during
the run, which may be this run's or another program's. Wanted, with the cost
model: swapping by the run's own applications; the time lost to swapping; the same
warnings from the check before a run starts; and a choice between swapping and
closing applications when a run reaches the point where either is possible.

**The cost model.** It is a table of measurements, nothing more.

- Measured for every job: time to start the application, time to load each
  input, time to apply and write, peak memory of the worker, bytes written.
- Before anything has run, the engine has the adaptor's rough estimates or
  nothing. Policy 6 does not need them.
- After the first state, measurements replace the estimates, the remaining
  states are planned again once, and the resource bounds of section 5.6 are
  checked again.
- Later measurements adjust what stays open and what runs together.
- An estimate never stops a job from being attempted and is never verified.
  Efficiency is reported at the end.

A worker kept open across several MPI ranks is not promised until a trial with
ParaView has shown it works.

### 5.6 Checking

**Inspection** always runs; it is the same pass that produces the plan.

- The template and parameters follow the schema of the core and of each
  adaptor involved, and with the parameters every value is concrete.
- Every reference resolves and every expression has a type.
- Synchronised sweeps have equal lengths; the number of states is within
  `maxStates`.
- Every `$artifact` and result `$value` names an earlier stage and an output it
  declares, of a type the receiver accepts. A type has three parts: what the
  data means, how it is laid out, how it is encoded. Where they differ and
  exactly one registered conversion applies, it is added to the plan and
  shown; otherwise it is a fault.

**Readiness** runs by default and can be switched off.

- Every application needed is found, in a supported version, and licensed for
  what is asked.
- Estimated number of states, output size, peak memory and run time are within
  what the machine has or the user allows. Before the first state these are
  rough and give warnings; after the first state they are measured, and a run
  that will not fit stops there with the projection.

### 5.7 The record

One `run.json` in the run folder: the template and parameters as given, the
plan, which application versions were used, for each job its inputs and
outputs with content hashes, its times and memory, and where a linked output
came from, the outputs of each state, and the summary with its warnings. It
contains nothing about processes.

The record is there from the start of a run. While its status is `running`,
`jobs` holds finished work and `activeJobs` lists the ids of jobs in flight
at the snapshot, in submission order. Look up each id in `plan.jobs` for its
stage and states. Older records may omit `activeJobs`. At the end the status
is `complete`, `failed` or `stopped` and `activeJobs` is empty.

Each update replaces the whole record atomically. To keep the cost of writing
near a twentieth of the run time or less, an update can wait until twenty
times the previous write cost has elapsed. Quick jobs can finish between
snapshots. A long job becomes visible when that delay expires. No update
is written just because time has passed. Several updates can share the same
`written` second. A killed engine leaves its last snapshot marked `running`.
While a sweep's length has not arrived, the plan in the record gives that
length as null and counts the sweep as one value.

A run is stopped through its session (`stop()`), or at the command line by
an interrupt or a request to end. No further job starts; each process that
is doing a job is ended together with the processes it started, which is
why every job and every application runs in a process group of its own;
what the run has published stays; an application that was idle stays open.

```
run.json
outputs/<stage>/<name>__<sweep>_<value>.<ext>     what the run produced
outputs/<stage>/<the same>.metadata.json          what the adaptor knows about it
jobs/<stage>-<job>/  and  .log                    where each job worked
inputs/<content>/<name>                           a command's input from outside the run
```

File names follow the standard the viewer reads (`schemaxis.artifact-name/1`,
without its leading counter). A metadata file (`schemaxis.artifact-metadata/1`)
names the file it describes with its content hash, repeats the sweep values as
`properties`, and carries what the adaptor wrote: for an image, the camera and
the position of its four corners in space.

**Whose data it is.** The core does not manage data. A run folder is the
user's and is complete in itself: ordinary files, none pointing outside it, to
move, copy, archive, change or delete at any time. Every run writes all of
its own files and takes nothing from an earlier run; a session carries only
its open applications from one run to the next. Hard links are used inside
one run folder only; where the storage cannot make one the data is copied,
and the run warns how many bytes are on disk twice. Proposed: after a run, telling the user what it holds
that another run folder also holds, and offering to link the two. Proposed: a
store that outlives a run, with libraries, back-up and sharing, belongs to
layer 5 and answers the one question the engine already asks of the current
run, whether a job with this identity is finished and where its outputs are.

### 5.8 Workers and where adaptors live

**An adaptor has two halves.**

- *Outside the application*, in the engine's process, importing nothing from
  the application: `version`, `check`, `outputs`, `accepts`, `locate` and,
  where the cost of a change depends on where it lands, `levels` (section
  5.3). `locate` gives the application's own Python: `freecadcmd`, a
  Python with Gmsh, `pvpython`.
- *Inside the application*: one Python file, the adaptor's *inside file*, with
  the function `apply(document, folder, inputs)`. It makes the application
  write one job's outputs into `folder`. The document has every value in
  place; `inputs` gives the content identity of each input file, so data
  already loaded is recognised whatever folder it now sits in.

**The one rule for `apply`:** what it writes depends only on the document and
the contents of its inputs, never on what was applied before, apart from the
adaptor's stated variations. How much of what is loaded it keeps on the way is
its own business. FreeCAD and Gmsh clear and rebuild. ParaView keeps every
reader whose files have the same content, every filter on the same inputs and
every view, and sets a changed option on the open filter; before it fits
colours or a camera it brings the view up to this job's data, so nothing of
an earlier job shows.

**A worker** is one application that the engine has started and is keeping
open. Two files run inside it. The core's *loop* is the same for every
application: it waits for the engine to send a job, moves to the folder the
document's own paths start from, calls `apply` from the adaptor's inside
file, and answers with what the job cost or with the error.
Starting, closing and the channel between engine and loop belong to the core,
so no adaptor contains process code. A session lends a run the idle workers
its plan needs. Each run has exclusive use of its workers until it finishes.
Overlapping runs can start separate copies of one application. The session
keeps at most one idle worker per application and closes duplicates.

**Several runs in a session.** Calls to `session.run(...)` may overlap in
different threads. Give each a separate folder. Each has its own record,
cache, warnings and execution budget. Two runs allowing four workers each
can use eight in total. Their memory budgets add too. Each run can reclaim
memory from idle applications in the session before starting a job. Workers
lent to another active run remain under that run's budget.

For cancellation, create `handle = session.new_run()` before handing
`handle.run` to a thread. It accepts the same arguments as `session.run`,
once. `handle.stop()` affects only that run, including before the thread
starts. It is harmless after completion. `session.stop()` stops a sole
active run or, when idle, the next one to start. With several active it
raises `MULTIPLE_RUNS`. Use their handles to choose which to stop.
`session.close()` and context exit reject further starts and wait for
active runs to finish before closing the applications. Request cancellation
first if those runs should end early.

**Explicit reader inspection.** `live.inspect(template, stage, node,
parameters=..., state=..., base=..., time=...)` asks the optional
`inspect_reader` hook for stored times and field declarations at one sample.
It neither starts an application nor changes an open worker. Omit `time` for
the latest sample or choose an exact entry in `times`. The document's time
and downstream operations can still be unfinished when no state is needed.
As for bounds, a numbered state requires a checked plan.

The response identifies the stage, node, state, stored `time` and number of
`partitions`. The list of `times` is their union. Each item in `fields`
gives a `name` and `class` declared across every partition. Header declarations
alone cannot guarantee that an application will load the corresponding arrays.
`coverage` is `complete`, `partial` or `unavailable`, with `warnings` for
missing samples, inconsistent declarations or unreadable headers. Without
a stored sample `time` is null. Only an explicit request reads headers.

**Explicit live bounds.** Keep one `LiveData()` per enabled stage, separate
from a run. `live.nodes(template, stage, parameters=...)` lists the adaptor's
node ids without launching anything. Only a call to
`live.bounds(template, stage, node, parameters=..., base=..., state=...)`
can start its worker. Leave state out for an unswept target. An explicit
zero-based state uses the checked workflow's numbering. A required prior
output or an unresolved sweep or time choice reports `LIVE_DATA_PENDING`.
The client ties each reply to the edit that requested it and discards stale
replies. Nothing in the workflow is changed.

The adaptor's `bounds_document` follows the requested node's inputs, reading
values by their original pointers. Each request enumerates and hashes the
inputs again. The inside file's optional `bounds(document, inputs, node)`
inspects that pipeline without a job folder, exports or views. The reply gives
the box as `bounds.min` and `bounds.max`, the stage, node, state, requested
pipeline `time`, newly made node ids in `made`, and resident `memoryBytes`.
A numeric time stays as requested. The reader may select a nearby stored
sample or the pipeline may interpolate. An empty `made` means the application
reused its nodes and updated their data for the request. The same memory measurement
is available as `live.memory_bytes`. A normal run can hold a second copy.
`live.release()` or context exit interrupts pending bounds requests and
closes that live application. A request waiting on the worker reports
`LIVE_DATA_CANCELLED`. A later request starts afresh. Clients retiring a
stage can call `live.close()`, which also rejects future bounds requests
on that instance. Reading headers and listing nodes use no worker.

**What the engine does for each job (policy 5), cheapest first.**

1. *Skip.* An identical job has finished in this run: take its outputs.
2. *Apply* to the open worker. Changing settings, replacing part of what is
   loaded and resetting all happen inside `apply`, because only the adaptor
   knows what its document means.
3. *Restart.* No worker is open: start one. If `apply` fails in a worker that
   has done earlier jobs, the engine starts a fresh one and applies once more.
   Only a failure in a fresh application is the job's failure. The retry is
   reported at debug level, for whoever maintains the adaptor.
4. *On its own.* An adaptor that gives a command line runs one process per
   job, as console commands do.

An adaptor can also give `shared_outputs(document)` for part of a job.
It returns the part of the resolved document that determines those outputs
and their names. The engine binds that key to the stage and input contents
within the run. When a match exists it passes the names to `apply` as
`reused`, then links or copies those files from the producing job. ParaView
uses the document without its scenes to share tables and exports across
views. The record identifies the producer of each reused output.

Within a run there is one worker per application. Its jobs queue, and different
applications work at the same time. ParaView can use multiple ranks within
one worker for supported jobs. When the memory budget is short an idle worker
releases or is closed (below), with a warning if it is needed again.

**What every worker reports**, with no code in the adaptor: the time it took to
start, the time each job took, the memory it holds after each job and the most
it has held. These go into the record and are what the cost model works from.

**One request beyond `apply`.** An inside file may also give `release()`: let
go of whatever can be made again, and stay open. For ParaView that is
everything made from the data it has read (filters, views and what they
show); the readers stay with what they have read, so the next job does not
wait for it to be read again. When the memory budget is short, every idle
application is asked to release, the one needed furthest in the future first,
and only if that is not enough are idle applications closed. The core's loop
hands the freed memory back to the system, and the worker reports what it
holds afterwards as after any job. There are no named modes: bytes and
seconds are the only vocabulary the engine and an adaptor share. Choosing
between keeping, releasing and closing by the measured memory and seconds of
each belongs to the cost model, which is not built. More than one level of
release, as a memory allowance, is to be looked at later.

**What is not there.** The adaptor has no say in whether it stays open and
sees no plan and no other state. Nothing about processes is checked or
recorded. That `apply` keeps its rule is not checked during a run; each
adaptor's reference workflow proves it (section 7, rule 6).

**Where adaptors live**, outside the core's line budget:

```
core/                      schemaxis_core, its tests, R1
adaptors/                  one package for the open-source adaptors
  src/schemaxis_adaptors/
    freecad/__init__.py    the outside half
    freecad/inside.py      the inside file      (gmsh/ and paraview/ the same)
  tests/  reference/r2/    adaptor tests; R2 and R3 with their acceptance
```

Premium adaptors are a second package of the same shape, in their own
repository.

## 6. What the core does not contain

Console, Studio, Viewer, MCP, schema store, containers, scheduler triggers,
identity renaming, feedback loops and control systems, storage management,
qualification tools, and any knowledge of a particular application's document.

## 7. Rules for building it

1. Every module names the layer and rule it serves. A module that serves none
   is not added.
2. Size budget: 8,000 lines for the core, adaptors excluded. Going over needs
   the maintainer's agreement.
3. No check, record or safeguard is added unless the maintainer asked for it.
4. Deleting is as welcome as adding.
5. An adaptor for an application covers as much of its API as can be
   supported. Where that is too large, workflows choose the subsets. Every
   operation declared must be understood, both what it does and how it
   would be used in a workflow, even an invented one. Each has a test
   that runs it in the application.
6. Acceptance is the reference workflows, each compared against a run where
   every job is run on its own: same results, fewer application starts.
7. Tests live beside what they test: core tests in the core's repository, each
   adaptor's tests in the adaptor's repository.

## 8. Reference workflows

| | Workflow | Repository | What it proves |
| --- | --- | --- | --- |
| R1 | A console command swept over a table, feeding a second command | public | The language, template plus parameters, sweeps, references, future outputs, checking with no application, identical jobs skipped, independent jobs run together |
| R2 | FreeCAD → Gmsh → ParaView, box height 5, 7, 5 mm | public | Three applications kept open, each state's new output accepted downstream, the repeated state linked |
| R3 | ParaView on a large case: time × slice position × colouring → images | public | Data loaded once per time, not once per state; order chosen by the shape of the workflow; ParaView's own parallelism |
| R4 | CFD study: a geometry parameter (FreeCAD) and a boundary-condition parameter; mesh → renumber and decompose → case set-up → solve → post-processing in ParaView | private | Batch commands and kept-open applications in one workflow; the mesh made once per geometry and reused for every boundary condition; a solver result read by a later stage |

## 9. What is built

The table below is the initial implementation snapshot. The [execution guide](../docs/execution.md)
describes the current CLI, site configuration, supported versions, projection
limits, MPI and format selection.

The engine asks each adaptor for readiness once per stage with a shared
per-request probe cache. Explicit choices are binding. The record retains
the selected launch and any resource projections. A site without a licence
query reports unknown. The planner can request another representation from
the producer through `representations` and `with_outputs`. A conversion
appears in the plan at the receiving port. General chains of external
converters remain outside the implemented subset.

Under memory pressure, workers first release disposable data. Idle workers
with no further jobs close first. For those needed again, eviction favours
low measured restart time per byte, with next use breaking ties. This does
not measure per-job swap delay. A two-rank ParaView worker supports the
tested scene and integral path. Aggregate MPI memory is unknown.

### Historical implementation snapshot

| Part | State on 3 December 2026 |
| --- | --- |
| Lookup, expressions, sweeps, template plus parameters | Built |
| A sweep inside a stage whose length arrives late; `times` declared beside an output's type | Built |
| Inspection: references, expression types, sweep lengths, `maxStates`, output names, hand-over types | Built. Conversions between types: not yet (R2 needs none) |
| Readiness | Programs found: built. Licences and resource bounds: not yet |
| Execution: jobs identified by content and linked, outputs named by what they are, independent jobs together within `maxWorkers`, `cpus`, `memoryMB` | Built |
| Order by workflow shape (policy 6) | Built between stages, and inside one stage from the adaptor's `levels`, which ParaView gives |
| Kept-open applications (policy 5): workers held by the session, one per application, retry in a fresh one, idle worker released then closed when the memory budget is short | Built; the budget is the machine's physical memory where none is given. `release()` is given by ParaView. An application's own parallelism, a second worker of one application: not yet |
| Warnings and the run summary | Built for memory and swapping by the machine. Swapping by the run's own applications, the time it lost, and the same warnings before a run: not yet |
| Variations on guarantee 1, `compare` | Built; FreeCAD's STEP time of writing is the first |
| Metadata files beside outputs | Built in the core; ParaView images carry camera and corners. Other outputs: not yet |
| The cost model's re-plan | Not yet |
| Record `run.json`, there from the start of a run; stopping a run; command line (`check`, `plan`, `run`) | Built |
| Console-command adaptor | Built. A job is handed links, and its own copies of what its command is declared to change |
| FreeCAD, Gmsh and ParaView adaptors, the part R2 and R3 use | Built under `adaptors/`, kept open. ParaView's 61 operations, eight scene settings and five export formats are declared as data, each with its meaning and search terms, and each run in ParaView alone and together. Several times selected by rule, one job each: built for OpenFOAM cases |
| `$value` markers, `sweep(...)` inside an expression, adaptor functions, YAML | Not yet |
| R1 | Passes: 3 states, 8 jobs run where 15 run alone, same files |
| R2 | Passes: 3 states, 3 application starts where 9 start alone, same results. Ten heights: 30 jobs, still 3 starts |
| R3 | Passes on a CFD case that is not in the repository (the test takes it from `SCHEMAXIS_R3_CASE`): 16 states, one start and the case opened once where 16 start alone, same results; after a release the case is still read and the results are the same. Not yet: ParaView's own parallelism, the cost model |
| R4 | Passes outside this repository, on a CFD solver that is not public: 2 heights by 2 inlet speeds, 20 jobs, 16 starts where 28 start alone, same results, one mesh per height |

Size: core 2,090 lines written, 1,740 carried over (`expr/`), 1,060 lines of
tests. Adaptors (outside the budget): 940 lines of code, 1,550 lines of
declarations, 1,440 lines of tests.

## 10. What is carried over

| Existing code | Lines | State |
| --- | ---: | --- |
| `expr/` expression language | 1,700 | Carried over with its tests; text joining and `text()` added |
| `core/composition.py` (`$expr` in its object form) | 110 | Carried over |
| `core/documents.py` (`$document`) | 275 | Not carried over; the lookup replaces it in about 40 lines |
| `core/declarations.py` typed argument checking | 530 | Waits for the first adaptor with functions |
| `core/contracts.py` (types with meaning, layout, encoding) | 215 | Not carried over yet; hand-over types are compared in 10 lines |
| `core/yaml_documents.py` | 140 | Waits; needs the optional YAML library |
| Template and values contract (`workflow_templates.py`) | 410 | Not carried over; replaced by the parameters rule in section 5.2 |

Comments and documents in the old code use "operation" for today's stage list
and also for ParaView's 645 filters. Read them with that in mind.
