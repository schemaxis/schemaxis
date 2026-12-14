// Copyright (C) 2026 David L. F. Gaden.
// Studio presents the core's operation declarations at the current source location.

import {debounce, h, icon, mount} from '../lib/dom.mjs';
import {formatPointer, parsePointer} from '../editor/json-pointer.mjs';
import {openDialog} from '../shell/dialog.mjs';

export const WORKFLOW = 'schemaxis.workflow/2';

function object(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

/** Locate the document for either a standalone file or a workflow stage. */
export function operationContext(root, pointer) {
  const parts = parsePointer(pointer);
  let document = root;
  let place = parts;
  let prefix = [];
  if (root?.version === WORKFLOW) {
    const [section, index, field, ...relative] = parts;
    document = section === 'stages' && /^(0|[1-9]\d*)$/.test(index) && Array.isArray(root.stages)
      ? root.stages[index]?.document : null;
    if (document) prefix = ['stages', index, 'document'];
    place = field === 'document' ? relative : [];
  }
  const version = object(document) && typeof document.version === 'string' && document.version.trim()
    ? document.version : null;
  return {document, place, version, prefix};
}

/** Match the declaration's placement fragment to the collection entry at the pointer. */
export function declarationAt(rows, {document, place}) {
  const [collection, index, field, name] = place;
  if (!Array.isArray(document?.[collection]) || !/^(0|[1-9]\d*)$/.test(index)) return null;
  const entry = document[collection][index];
  if (!object(entry)) return null;

  const matches = rows.filter((row) => {
    if (row.collection !== collection || !object(row.fragment)) return false;
    const fields = Object.entries(row.fragment);
    const literals = fields.filter(([, value]) => typeof value === 'string' && !/^<.*>$/.test(value));
    // Some fragments distinguish a field by its presence, rather than by a literal value.
    return literals.length ? literals.every(([key, value]) => entry[key] === value)
      : field === row.name && Object.hasOwn(row.fragment, field) && Object.hasOwn(entry, field);
  });
  if (matches.length !== 1) return null;
  const row = matches[0];
  const option = field === 'options' && Object.hasOwn(row.definition.options || {}, name) ? name : null;
  return {row, option};
}

function metadata(label, value) {
  if (value === undefined || value === null || value === '') return null;
  return [h('dt', {}, label), h('dd', {}, typeof value === 'string' ? value : JSON.stringify(value))];
}

/** Accept only explicit web URLs with a host and without user information. */
function documentationURL(value) {
  if (typeof value !== 'string' || !/^https?:\/\/[^\s/@?#\\]+(?=[/?#]|$)/i.test(value)) return null;
  try {
    const url = new URL(value);
    return url.username || url.password ? null : url.href;
  } catch {
    return null;
  }
}

/** Format optional guidance supplied by an operation or field declaration. */
function guidance(definition) {
  const {units, mistakes, link} = definition;
  const notes = Array.isArray(mistakes) ? mistakes.filter((note) => typeof note === 'string' && note.trim()) : [];
  const href = documentationURL(link);
  return [typeof units === 'string' && units.trim() ? metadata('Units', units) : null,
    notes.length ? [h('dt', {}, 'Common mistakes'),
      h('dd', {}, h('ul', {}, notes.map((note) => h('li', {}, note))))] : null,
    href ? [h('dt', {}, 'Documentation'), h('dd', {},
      h('a', {href, target: '_blank', rel: 'noopener noreferrer'}, 'Application documentation'))] : null];
}

function facts(definition) {
  return [metadata('Type', definition.type),
    (definition.type || Object.hasOwn(definition, 'required'))
      ? metadata('Status', definition.required ? 'Required' : 'Optional') : null,
    metadata('Default', definition.default), metadata('Choices', definition.choices),
    metadata('Native setting', definition.sets), guidance(definition)];
}

function operationTitle(row) {
  return h('div', {class: 'operation-title'}, h('strong', {}, row.name),
    h('span', {class: 'secondary-text'}, [row.adaptor, row.kind, row.definition.native].filter(Boolean).join(' · ')));
}

/** Use one declaration card for a search result, an operation, or a specific option. */
function declarationCard({row, option}) {
  const {definition} = row;
  const options = option ? [[option, definition.options[option]]] : Object.entries(definition.options || {});
  return h('div', {class: 'operation-card'}, operationTitle(row),
    h('p', {}, definition.meaning), h('dl', {class: 'kv'}, facts(definition)),
    options.map(([name, spec]) => h('div', {class: 'operation-option'},
      h('strong', {}, name), h('p', {}, spec.meaning), h('dl', {class: 'kv'}, facts(spec)))));
}

/** Search through core ranking in the shared Studio dialog. */
export async function findOperation(api, version) {
  const input = h('input', {class: 'input', 'aria-label': 'Search operations', placeholder: 'Search operations…',
    autocomplete: 'off', spellcheck: 'false', onInput: queueSearch, onKeydown: searchKey});
  const scope = h('select', {class: 'input', 'aria-label': 'Operation search scope', onChange: queueSearch},
    version ? h('option', {value: 'document'}, `Current document · ${version}`) : null,
    h('option', {value: 'all'}, 'All installed adaptors'));
  const status = h('p', {class: 'secondary-text operation-search-status', role: 'status'});
  const results = h('ul', {class: 'list operation-results', 'aria-label': 'Matching operations', onKeydown: resultKey});
  let request = 0;
  const searchSoon = debounce(search, 125);

  function queueSearch() {
    request += 1;
    results.replaceChildren();
    status.textContent = 'Searching…';
    searchSoon();
  }

  async function search() {
    const id = request;
    try {
      const rows = await api.post('/api/operations', {query: input.value.trim(),
        documentVersion: scope.value === 'document' ? version : null});
      if (id !== request) return;
      status.textContent = rows.length ? '' : 'No matching operations.';
      mount(results, rows.map((row) => h('li', {}, h('button', {type: 'button', class: 'list-item operation-result',
        onClick: () => select(row)}, operationTitle(row), h('span', {}, row.definition.meaning)))));
    } catch (error) {
      if (id === request) status.textContent = error.message;
    }
  }

  function searchKey(event) {
    const first = results.querySelector('button');
    if (!first) return;
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      first.focus();
    } else if (event.key === 'Enter') {
      event.preventDefault();
      first.click();
    }
  }

  function resultKey(event) {
    if (event.key === 'Enter' && event.target instanceof HTMLButtonElement) {
      event.preventDefault();
      event.target.click();
      return;
    }
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
    const adjacent = event.key === 'ArrowDown' ? event.target.parentElement.nextElementSibling
      : event.target.parentElement.previousElementSibling;
    (adjacent?.querySelector('button') || (event.key === 'ArrowUp' ? input : event.target)).focus();
    event.preventDefault();
  }

  let select;
  const selected = await openDialog({title: 'Find operation', enterSubmits: false, initialFocus: '[aria-label="Search operations"]',
    className: 'operation-search', content(close) {
      select = close;
      queueSearch();
      return h('div', {class: 'operation-search-body'}, input,
        scope,
        status, results);
    }});
  request += 1;
  searchSoon.cancel();
  return selected;
}

/** Keep an open help pane aligned with the active tab and editor selection. */
export function createOperationHelp(ctx, editor, form) {
  const body = h('div', {class: 'operation-help-body', 'aria-live': 'polite'});
  const button = h('button', {type: 'button', class: 'button small', 'aria-expanded': 'false',
    onClick: () => explain()}, 'Explain');
  const element = h('aside', {class: 'operation-help', hidden: true, 'aria-label': 'Operation help'},
    h('header', {class: 'panel-header'}, h('strong', {}, 'Operation help'),
      h('button', {type: 'button', class: 'button ghost small icon-only', 'aria-label': 'Close operation help',
        onClick: close}, icon('close'))), body);
  let active = false;
  let request = 0;
  let documentVersion;
  let document;
  let selection = '';
  let searching = false;
  let shownBySearch = false;
  let activation = 0;
  let rows;
  let rowsVersion;
  const noDeclaration = 'No operation declaration at this location.';

  function snapshot() {
    const cursor = editor.getCursor();
    const revision = editor.getTextVersion();
    if (documentVersion !== revision) {
      documentVersion = revision;
      try {
        document = editor.getDocument();
      } catch {
        document = null;
      }
    }
    return {cursor, document, selection: JSON.stringify([revision, cursor.selectionStart, cursor.selectionEnd])};
  }

  function show(card, available, message, action) {
    mount(body, action, card ? declarationCard(card) : h('p', {class: 'secondary-text'}, message),
      Array.isArray(available) && available.length
        ? h('dl', {class: 'kv'}, metadata('Available', available)) : null);
    body.scrollTop = 0;
  }

  function setOpen(open) {
    element.hidden = !open;
    button.setAttribute('aria-expanded', String(open));
  }

  async function update(pointer, available) {
    const id = ++request;
    const state = snapshot();
    selection = state.selection;
    const context = operationContext(state.document, pointer ?? state.cursor.pointer);
    if (!context.version || context.place.length < 2) {
      show(null, available, noDeclaration);
      return;
    }
    try {
      if (rowsVersion !== context.version) {
        show(null, available, 'Loading operation help…');
        const declarations = await ctx.api.post('/api/operations', {documentVersion: context.version});
        if (id !== request || snapshot().selection !== selection) return;
        rows = declarations;
        rowsVersion = context.version;
      }
      show(declarationAt(rows, context), available, noDeclaration);
    } catch (error) {
      if (id === request) show(null, available, error.message);
    }
  }

  function follow(event) {
    if (!active || element.hidden) return;
    if (snapshot().selection !== selection || (shownBySearch && event?.type === 'pointerup')) {
      shownBySearch = false;
      update();
    }
  }

  function explain(problem) {
    if (problem) {
      let place = parsePointer(editor.pointerForLocation(problem.location));
      while (place.length && !editor.revealPointer(formatPointer(place))) place = place.slice(0, -1);
    }
    ctx.store.set({operationHelpOpen: true});
    shownBySearch = false;
    update(problem && editor.pointerForLocation(problem.location), problem?.observed?.available);
  }

  async function find() {
    if (searching) return;
    searching = true;
    const openedAt = activation;
    const state = snapshot();
    const context = operationContext(state.document, state.cursor.pointer);
    const {version} = context;
    const row = await findOperation(ctx.api, version);
    searching = false;
    if (!row || !active || openedAt !== activation || snapshot().selection !== state.selection) return;
    ctx.store.set({operationHelpOpen: true});
    request += 1;
    selection = state.selection;
    shownBySearch = true;
    function add() {
      if (active && snapshot().selection === state.selection) form.open(context, row);
    }
    show({row}, null, null, h('button', {type: 'button', class: 'button small',
      disabled: version !== row.documentVersion, onClick: add}, 'Add to document'));
  }

  function close() {
    ctx.store.set({operationHelpOpen: false});
    request += 1;
    button.focus();
  }

  const unwatch = ctx.store.watch((state) => state.operationHelpOpen, (open) => setOpen(active && open));
  editor.textarea.addEventListener('selectionchange', follow);
  editor.textarea.addEventListener('pointerup', follow);
  editor.textarea.addEventListener('input', follow);

  return {element, button, find, explain,
    onShow() {
      active = true;
      activation += 1;
      shownBySearch = false;
      setOpen(ctx.store.get().operationHelpOpen);
      if (!element.hidden) update();
    },
    onHide() {
      active = false;
      request += 1;
      setOpen(false);
    },
    refresh: follow,
    dispose() {
      active = false;
      request += 1;
      unwatch();
      editor.textarea.removeEventListener('selectionchange', follow);
      editor.textarea.removeEventListener('pointerup', follow);
      editor.textarea.removeEventListener('input', follow);
    }};
}
