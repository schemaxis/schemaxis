# Shared JSON authoring

The terminal console, visual console and local agent tools now use the same
revision transitions, document records and undo history. `authoring.py` owns the
source/property/history operations; `AdaptorConsoleSession` retains durable
workspace and native-state ownership. `ExecutionService` captures the current
draft for the existing verified execution lifecycle.

This is the first M3 slice. It covers JSON documents supported by the console's
selected adaptor, including its assembly routes. [Workflow drafts](workflow-authoring.md)
now use the same source/history and `plan_draft` lifecycle. The next [typed inspection slice](typed-inspection.md) adds shared text/table/series
references and trusted workspace presets. YAML input remains future work.

## Visual and terminal editing

Start the ordinary console:

```sh
PYTHONPATH=src python3 -m schemaxis console --provider freecad --workspace evidence/my-authoring --web
```

Choose **Edit source / properties**. The dialog displays the current source,
revision and diagnostics. **Retain source** saves one undo group, including
invalid JSON. Closing and reopening the dialog keeps unsubmitted text in that
browser tab; only retained source survives a page/process restart. **Reload current
draft** explicitly discards local unsubmitted text. A stale revision blocks editing
until the client refreshes; background polling never replaces dirty editor text.

A property uses an RFC 6901 pointer such as `/nodes/0/options/height`. **Find in
source** selects the corresponding JSON value. **Inspect caret value** retrieves
the smallest value enclosing the source caret. **Apply property** replaces that
value through the same validated edit service. Source offsets count Unicode code
points; the browser converts them to DOM UTF-16 selection offsets.

Source edits retain the exact UTF-8 text. Property and command edits format the
whole JSON document; they preserve authored expressions and untouched values but
do not preserve whitespace or key ordering. Property groups are validated once at
their end, then persisted as one undo group. They support `add`, `replace`,
`remove` and `test`; there is no arbitrary code or implicit expression evaluation.

The terminal keeps existing commands and adds:

```text
draft
patch '[{"op":"replace","path":"/nodes/0/options/height","value":7.5}]'
undo
redo
write new-source.json
```

`source JSON_STRING` accepts a JSON-encoded source string as one shell-quoted
command argument. In Python, construct it with
`'source ' + shlex.quote(json.dumps(source))`. `open FILE` now retains invalid
UTF-8 JSON drafts rather than losing the attempted source. `inspect`, property
commands and native preview reject an invalid current draft (`INVALID_DRAFT`).
Syntax diagnostics include line, column and code-point offset; semantic diagnostics
retain the adaptor's structured fault location. Native geometry remains stale after
any authored edit or history travel, including undo to an earlier equal document.

## Sweep a line across a bounding box

In **Variables & expressions**, choose **Create sweep…**. On the minimum-X face
of the box, define the two endpoints of the line as follows. Choose the saved
corner variables and count from the field suggestions.

| Name | Start | End | Count | Sync group |
| --- | --- | --- | --- | --- |
| bottomSweep | bottom-left corner | bottom-right corner | streakResolution_horizontal | frontLine |
| topSweep | top-left corner | top-right corner | streakResolution_horizontal | frontLine |

Enter the group name for the first sweep, then select it for the second. Leave
the group empty for an independent sweep. Linear sweeps are saved as reusable
expressions. **Edit** reopens their start, end, count and sync group. The count
must be known during planning. Both endpoints can depend on observed bounds.

Use **Value or expression** beside **Point 1 (start)** and **Point 2 (end)** to
bind the saved sweeps. Make the line visible, or use it as the seed of a visible
tracer. At each visit the endpoints have the same Y and keep their respective
heights. Live Data can preview the coordinates once the source bounds are available.

## Agent authoring

Launch `schemaxis agent --workspace evidence/my-agent` as described in the
[agent guide](agent-service.md). Its authoring workspace is
`evidence/my-agent/authoring`, with the same `session.json` and exclusive ownership
lock as the console. No second editable document model is stored in agent state.

| Method | Purpose |
| --- | --- |
| `create_draft(provider, name?)` | Create a console-supported adaptor document. |
| `list_drafts(**page)` | Discover document identities, revisions and validity. |
| `draft(document_id, expected_revision, offset?, length?)` | Read exact source in slices, with diagnostics and history counts. |
| `edit_draft(document_id, expected_revision, source)` | Retain valid or invalid source in one undo group. |
| `patch_draft(document_id, expected_revision, edits)` | Apply an atomic group of validated pointer edits. |
| `locate_draft(document_id, expected_revision, pointer?, offset?)` | Map one pointer to a source range, or one caret to a value. |
| `undo_draft` / `redo_draft` | Travel one history group with a fresh monotonically increasing revision. |
| `draft_command(document_id, expected_revision, line)` | Run bounded authoring commands using the same console semantics. |
| `open_draft(document_id, expected_revision, filename)` | Retain source and its on-disk conflict baseline. |
| `write_draft(document_id, expected_revision, filename?)` | Write exact source with conflict detection. |
| `plan_draft(task_id, expected_revision, document_id, draft_revision, bindings?)` | Capture a valid draft under an authorised task. |

All edits require the displayed document identity and revision. Task-plan revisions
and document revisions are **different counters**: `plan_draft.expected_revision`
is the task's current plan revision, while `draft_revision` is the document revision.
Plans and jobs retain `draft: {document, revision, sourceDigest}`. An edit, undo or
redo after capture blocks that plan's execution, even if the JSON values return to
an earlier state. Capture a new plan to execute. The previous job and its evidence
remain observations of their original captured revision.

```json
{"id":1,"method":"create_draft","params":{"provider":"freecad","name":"Box study"}}
{"id":2,"method":"edit_draft","params":{"document_id":"DOCUMENT_ID","expected_revision":2,"source":"{\"version\":\"schemaxis.freecad/1\",\"nodes\":[{\"id\":\"body\",\"filter\":\"box\"}],\"output\":\"body\"}"}}
{"id":3,"method":"plan_draft","params":{"task_id":"TASK_ID","expected_revision":0,"document_id":"DOCUMENT_ID","draft_revision":3}}
```

Replace example identities/revisions with returned values. Create an authorised
task with `create_task` first; its provider and execution budgets still apply.
`draft_command` accepts only `add`, `set`, `remove`, `show`, `select`, `undo`, `redo`,
`patch` and `source`. It cannot invoke native preview, start live clients or change
runtime configuration to bypass the task's execution lifecycle.

The source limit is one MiB of UTF-8. Source reads default to 4,096 code points and
are capped at 16,384; each reply returns `nextOffset` and a source digest. Keep the
same expected revision across all slices. Located values are capped at 65,536
encoded bytes; inspect a smaller pointer if necessary. Structured property groups
contain 1–100 edits. Invalid groups and stale revisions publish no partial changes.

To continue in the terminal after the agent exits:

```sh
PYTHONPATH=src python3 -m schemaxis console --provider freecad --workspace evidence/my-agent/authoring
```

Reopening preserves draft identity and history. Two processes cannot own this
workspace simultaneously. Within one Python process, a console application may
use `service.authoring`, but callers must serialise access through a shared lock.
The current CLI does not launch simultaneous console and agent transports under
one process. Existing direct `plan(document, ...)` calls remain supported and do
not silently become linked to an unrelated draft.

## Files and recovery

The source editor persists into the workspace; it does not overwrite the input
file on every edit. `write` / `write_draft` writes exact current source, including
invalid drafts. Opening a file records its byte digest. Replacing that opened file
requires the digest still to match. Changed, deleted or symlinked destinations
raise `FILE_CONFLICT`; choose a new destination or reopen the external version.
A destination never opened by this workspace is created exclusively and cannot
silently replace an existing file. Existing `save FILE` keeps its previous
exclusive, validated document/native-export behaviour.

File baselines are separate from undo snapshots, so undo cannot roll the baseline
back and accidentally overwrite a later external change. Writes use atomic
publication and reconcile uncertain visible publication. Saving a source file and
updating session metadata is not a cross-file transaction; if the second step
fails, later writes conservatively conflict until the source is reopened. External
edit detection compares immediately before publication; it is not a filesystem
compare-and-swap against another process writing in that final interval.

Old session files remain readable; source is generated for legacy records until
the next edit. Invalid source, diagnostics and history live in the same checksummed
session file and survive restart. This is a trusted local editing service with
explicit paths, not an OS file-access sandbox.

Authored text may use any Unicode characters, including accented letters and
characters such as emoji outside the Basic Multilingual Plane, written directly or
as one escape (`\U0001F600` in YAML, or a paired `😀` escape in JSON, which
reads as one character). Text that parses to UTF-16 surrogate code points, such as
the YAML escape pair `"😀"` or a lone `\uD800`, cannot be stored
exactly. In source it becomes a kept draft with an `UNSUPPORTED_TEXT` diagnostic
naming the value, or the object whose key holds it. Undo, redo and reopen keep that
draft, but writing or saving it is refused with `UNSUPPORTED_TEXT` before any file
is touched, until the text is corrected. Property, patch, typed and batch edits
carrying such text, and source text that is not UTF-8, are refused with the same
code and publish nothing. Nothing is rewritten or replaced automatically.

## Stable history identity, typed edits and batches

Each authored snapshot of a Console session carries a core-minted history
vertex: `id`, `parent`, `branch`, `group` (one Undo group per publication) and
the publication `revision`. Undo and Redo restore the same vertex while the
document revision keeps increasing. Equal text never grants identity: an edit
after Undo starts a new branch and retires the discarded Redo vertices. Retired
detail is bounded (64 entries); its eviction never proves that a vertex or token
did not exist. `status()` and `draft()` report a compact `history` block.

`edit_typed(ops, document_id, expected_revision, base_vertex, operation=None,
ack=None)` publishes closed node edits recomputed from the exact base vertex:
`setOption`, `removeOption`, `setInput`, `removeInput`, `addNode` (optionally
`batch`) and `removeNode`. A node reference is `{"id": NAME}` or
`{"member": UUID}`. Option and input names, including nested names such as `id`
or `filter`, are ordinary keys; node `id`/`filter` and other root fields change
only through the checked `rename` or a raw edit. Workflow and design documents
are edited through one explicit `operation`; a missing operation never falls
back to the primary document. The Console `add`, `set ID OPTION`, `set document
FIELD` and `remove` commands record the same typed provenance when the adaptor
hook changes only unprotected document fields; otherwise they publish an
explicit raw `hook` edge. Hook failures and budget refusals propagate unchanged.

`create_batch(nodes, document_id, expected_revision, base_vertex, operation=None,
starting_value=None, ack=None)` explicitly groups 1..64 existing nodes with one
filter. It is a metadata-only publication: source bytes, selection and resident
native ownership stay exactly as they were. The default starting value is the
first listed node without its `id`, copied literally. Batch and member UUIDs are
always minted by the core. Typed edits keep members of the nodes they witness;
removal marks a member absent, and a later node with the same name never rejoins.
A checked rename moves members of its scope. Raw source, patch, open or document
replacement, including identical text, ends all batches; Undo restores the exact
earlier registry.

`ack` is an opaque correlation token (1..64 characters `A-Z a-z 0-9 . _ : -`),
not identity or permission. Reusing a retained token refuses with
`HISTORY_ACK_REUSED` and replays nothing. `history_ack(document_id, ack)` is a
read-only lookup reporting `retained` (with vertex and revisions), `retired` or
`unknown`. Stale `base_vertex` refuses with `STALE_HISTORY_VERTEX`.

History metadata is limited to 16 MiB per document and 32 MiB per workspace,
counted across all retained snapshots including identity evidence. Every new
publication, document creation and duplication checks the budget before copying
state and refuses with `HISTORY_METADATA_LIMIT` without changing files or native
state; write the source and open it as a new document to continue. Legacy undo is
never truncated. Older sessions receive provisional identities when opened; they
become durable with the next installed commit. A legacy history too large to
migrate keeps its previous behaviour and refuses identity-aware operations with
`HISTORY_IDENTITY_UNAVAILABLE`; so does a legacy history whose saved source or
identity evidence does not parse to exactly its saved document. Legacy migration
admits every projected vertex under the same per-vertex, document and workspace
limits recovery applies (for example, a rename inside an operation whose name
would make the history edge exceed 16 KiB keeps the legacy history without
identities) before minting any identity, and without copying the retained history. Recovery replays every
typed, identity and batch edge from its retained evidence and refuses inconsistent
metadata. Comparisons use exact canonical JSON: `false`, `0` and `0.0` are
different values, and every published source must parse to exactly its document.
Structured YAML edits therefore replace a scalar whose type changes (for example
`1.0` to `1`) while keeping surrounding comments and quotes. Metadata budgets are
measured as canonical bytes without first encoding or expanding oversized input. This is
semantic replay validation, not authentication against a consistent rewrite of
every trusted origin. Policy changes are described in the
[identity transaction contract](identity-authoring.md#continuity-barriers).

## HTTP surface and verification

`POST /api/authoring` accepts `document`, `revision`, `action`, and action fields.
Actions are `read`, `source`, `patch`, `locate`, `undo`, `redo` and `write`. Existing
loopback token/origin checks apply. Busy console commands reject edits with
`SESSION_BUSY`; browser commands also carry document/revision guards. Existing
terminal command callers can continue to use serial command submission.

[Verification](../verification/2026-09-27-shared-authoring.md) records host checks,
browser interaction and native acceptance. Reproduce the native serial case with:

```sh
PYTHONPATH=src python3 tools/qualify_authoring.py --output-directory evidence/authoring-qualification
```

## Pure identity rename previews

The [checked identity API](identity-authoring.md) produces a digest-checked cloned
candidate with declared references repaired. Its first policy covers ordinary
ParaView nodes, including workflow/design scopes. The pure API remains a programmatic preview. The dedicated `rename-preview` and
`rename` Console commands add checked durable history and resident alignment;
see the [transaction contract](identity-authoring.md#durable-console-identity-history).
Browser saved-name controls and local editor history remain pending.
