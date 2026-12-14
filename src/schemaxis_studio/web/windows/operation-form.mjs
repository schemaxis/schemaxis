// Copyright (C) 2026 David L. F. Gaden.
// An operation form owns a draft against a specific tab and source revision.

import {h, icon, mount} from '../lib/dom.mjs';
import {parse, nodeAtPointer, formatPointer, parsePointer} from '../editor/json-parse.mjs';
import {sourceEdit, writeSource} from '../editor/source-edit.mjs';
import {parseExactJSON} from '../lib/exact-json.mjs';
import {operationShape, operationFields} from './operation-fields.mjs';

let lists = 0;

function itemName(name, taken) {
  const stem = name && /^[a-zA-Z][\w-]*$/.test(name) ? name : 'operation';
  let number = 1;
  while (taken.includes(`${stem}${number}`)) number += 1;
  return `${stem}${number}`;
}

/** Build one non-modal, tab-local operation editor backed by the source. */
export function operationForm(ctx, editor, report, picker) {
  const title = h('strong', {}, 'Operation form');
  const status = h('div', {class: 'operation-form-status', role: 'status'});
  const body = h('div', {class: 'operation-form-body'});
  const apply = h('button', {type: 'button', class: 'button small primary', disabled: true, onClick: commit}, 'Apply');
  const element = h('aside', {class: 'operation-form', hidden: true, 'aria-label': 'Operation form'},
    h('header', {class: 'panel-header'}, title,
      h('div', {class: 'operation-controls'}, apply,
        h('button', {type: 'button', class: 'button ghost small icon-only', 'aria-label': 'Close operation form',
          onClick: closeAndFocus}, icon('close')))),
    status, body);
  const listId = `operation-nodes-${++lists}`;
  let session, pending;

  function close() {
    cancelPick();
    session = null;
    element.hidden = true;
    mount(body);
  }

  function closeAndFocus() {
    close();
    editor.focus();
  }

  function live(draft) {
    return draft === session && draft.revision === editor.getTextVersion() && !editor.textarea.readOnly;
  }

  function invalidate() {
    if (!session || session.revision === editor.getTextVersion() || session.applying) return;
    cancelPick();
    apply.disabled = true;
    body.inert = true;
    status.textContent = 'Source changed. Reopen the form to edit this revision.';
  }

  async function open(context, row) {
    cancelPick();
    if (session && live(session) && (session.checking || session.form?.touched())) {
      status.textContent = 'Apply or close this draft before opening another operation.';
      return;
    }
    const {document, place, version, prefix} = context;
    const adding = Boolean(row);
    const collection = adding ? row.collection : place[0];
    const entries = document?.[collection];
    const index = adding ? entries?.length ?? 0 : Number(place[1]);
    const draft = {adding, revision: editor.getTextVersion(), source: editor.getValue(),
      path: prefix.concat(collection, index), documentPath: prefix, collection, entries};
    session = draft;
    title.textContent = adding ? `Add ${row.name}` : 'Edit operation';
    status.textContent = 'Loading operation form…';
    mount(body);
    body.inert = false;
    element.hidden = false;
    apply.disabled = true;
    apply.textContent = 'Apply';

    try {
      if (!version || !collection || !adding && (!/^(0|[1-9]\d*)$/.test(place[1]) || !Array.isArray(entries))
          || adding && row.documentVersion !== version || entries !== undefined && !Array.isArray(entries)) {
        throw Error('Select an operation in a readable document to use the form.');
      }
      const node = adding ? null : nodeAtPointer(parse(draft.source), formatPointer(draft.path));
      const selected = adding ? row.fragment : node && parseExactJSON(draft.source.slice(node.from, node.to));
      const schema = await ctx.api.post('/api/schema', {documentVersion: version});
      if (!live(draft)) return;
      const shape = schema && selected && typeof selected === 'object' && !Array.isArray(selected)
        && operationShape(schema, collection, selected);
      if (!shape) throw Error(`No operation form is available for this selection in ${version}. Edit the source directly.`);
      draft.initial = adding ? shape.constants : selected;
      const earlier = Array.isArray(document.nodes) ? (collection === 'nodes' ? document.nodes.slice(0, index) : document.nodes) : [];
      const nodes = earlier.map((node) => node?.id).filter((id) => typeof id === 'string');
      const names = (entries || []).map((entry) => entry?.id);
      const requested = row && shape.branch.properties[row.name] ? row.name : null;
      draft.form = operationFields(schema, shape.branch, draft.initial,
        {add: adding, name: itemName(row?.name, names), listId, nodes, requested, pick: pickPoint});
      mount(body, draft.form.content, h('datalist', {id: listId}, nodes.map((name) => h('option', {value: name}))));
      if (!adding && selected.id !== undefined) title.textContent = `Edit ${JSON.stringify(selected.id)}`;
      apply.disabled = false;
      status.textContent = '';
      refreshPick();
      body.querySelector('input:not([hidden]), select:not([hidden])')?.focus();
    } catch (error) {
      if (!live(draft)) return;
      status.textContent = error.message;
    }
  }

  function refreshPick() {
    const reason = pending ? 'Finish or cancel the current pick.' : picker.unavailable();
    for (const field of session?.form?.fields ?? []) field.pick?.(reason);
  }

  function cancelPick() {
    if (!pending) return;
    pending.cancel();
    pending = null;
    status.textContent = 'Pick canceled.';
    refreshPick();
  }

  function selectionChanged() {
    const {selectionStart, selectionEnd} = editor.textarea;
    return pending && (selectionStart !== pending.start || selectionEnd !== pending.end);
  }

  function cancelOnSelection() {
    if (selectionChanged()) cancelPick();
  }

  function cancelOnEscape(event) {
    if (event.key !== 'Escape' || !pending) return;
    event.preventDefault();
    event.stopPropagation();
    cancelPick();
  }

  function pickPoint(label, setPoint) {
    const draft = session;
    if (!live(draft) || draft.checking || pending || picker.unavailable()) return;
    const {selectionStart: start, selectionEnd: end} = editor.textarea;
    const request = {start, end, cancel: picker.pick(label, receive)};
    if (!request.cancel) return;
    pending = request;
    status.textContent = `Pick a point for ${label} in the results viewer. Esc cancels.`;
    refreshPick();

    function receive(point, reason) {
      if (request !== pending) return;
      const current = !selectionChanged() && live(draft) && !picker.unavailable();
      pending = null;
      if (current && point) {
        setPoint(point);
        status.textContent = 'Point added to the draft.';
      } else {
        status.textContent = reason || 'Pick canceled.';
      }
      refreshPick();
    }
  }

  function showProblems(draft, problems) {
    for (const field of draft.form.fields) field.problem.textContent = '';
    const place = formatPointer(draft.path);
    const local = problems.filter(({location}) => location === place || location?.startsWith(`${place}/`));
    const unmatched = [];
    for (const problem of local) {
      const parts = parsePointer(problem.location).slice(draft.path.length);
      const field = draft.form.fields.find(({path}) => path.every((part, index) => String(part) === parts[index]));
      if (field) field.problem.textContent = problem.message;
      else unmatched.push(problem.message);
    }
    return {local, unmatched};
  }

  async function commit() {
    const draft = session;
    if (!draft?.form || !live(draft) || draft.checking) return;
    cancelPick();
    apply.disabled = true;
    body.inert = true;
    status.textContent = 'Checking draft…';
    draft.checking = true;
    try {
      let candidate = draft.source;
      const changes = draft.form.changes();
      if (draft.adding) {
        candidate = draft.entries === undefined
          ? writeSource(candidate, draft.documentPath.concat(draft.collection), [draft.initial])
          : writeSource(candidate, draft.path, draft.initial);
      }
      for (const [path, value] of changes) candidate = writeSource(candidate, draft.path.concat(path), value);
      const result = await ctx.api.post('/api/check', {text: candidate, readiness: false});
      if (!live(draft)) return;
      const {local, unmatched} = showProblems(draft, result.problems);
      if (candidate !== draft.source && local.some(({code}) => code !== 'UNFILLED_VALUE')
          && draft.reviewed !== candidate) {
        draft.reviewed = candidate;
        apply.textContent = 'Apply with problems';
        status.textContent = unmatched.length ? unmatched.join(' ') : 'Review the problems shown beside the fields.';
        return;
      }
      if (candidate !== draft.source) {
        draft.applying = true;
        editor.applySourceEdit(draft.revision, sourceEdit(draft.source, candidate, formatPointer(draft.path)));
        report(result.problems, result.refused ? 'Values remain to be filled' : 'Check found a problem');
      }
      close();
    } catch (error) {
      if (live(draft)) status.textContent = error.message;
    } finally {
      draft.checking = false;
      draft.applying = false;
      if (live(draft)) {
        body.inert = false;
        apply.disabled = false;
      }
    }
  }

  editor.textarea.addEventListener('input', invalidate);
  editor.textarea.addEventListener('selectionchange', cancelOnSelection);
  document.addEventListener('keydown', cancelOnEscape, true);
  body.addEventListener('input', cancelPick);
  const unwatch = editor.onChange(invalidate);
  return {element, open, close, cancelPick, refreshPick, dispose() {
    close();
    editor.textarea.removeEventListener('input', invalidate);
    editor.textarea.removeEventListener('selectionchange', cancelOnSelection);
    document.removeEventListener('keydown', cancelOnEscape, true);
    unwatch();
  }};
}
