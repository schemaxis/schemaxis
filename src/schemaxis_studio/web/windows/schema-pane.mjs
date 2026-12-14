// Copyright (C) 2026 David L. F. Gaden.
import {h} from '../lib/dom.mjs';

/** Show the current file's generated schema beside the existing authoring controls. */
export function schemaPane(editorHost, editor, path) {
  let active = false;
  let request = null;
  const message = h('p', {class: 'secondary-text', role: 'status'});
  const text = h('pre', {class: 'mono schema-pane-json', tabIndex: 0, hidden: true,
    'aria-label': 'Generated schema JSON'});
  const pane = h('section', {class: 'schema-pane', hidden: true, 'aria-label': 'Generated schema'},
    h('p', {class: 'secondary-text'}, 'Generated authoring schema. Use Check to validate your file.'),
    message, text);
  const source = h('button', {type: 'button', class: 'button ghost small', 'aria-pressed': 'true',
    onClick: showSource}, 'Source');
  const schema = h('button', {type: 'button', class: 'button ghost small', 'aria-pressed': 'false',
    onClick: showSchema}, 'Schema');
  const element = h('div', {class: 'wb-editor-host'},
    h('div', {class: 'schema-pane-controls', role: 'group', 'aria-label': 'Editor view'}, source, schema),
    h('div', {class: 'schema-pane-body'}, editorHost, pane));

  /** Follow the open file and version while this view is visible. */
  async function refresh() {
    if (!active || pane.hidden) return;
    const version = editor.documentVersion();
    const identity = path();
    if (request?.version === version && request.identity === identity) return;
    const pending = {version, identity};
    request = pending;
    text.hidden = true;
    text.textContent = '';
    message.textContent = version === null ? 'This file has no document version.' : `Loading schema for ${version}…`;
    if (version === null) return;
    function current() {
      return request === pending && path() === identity && editor.documentVersion() === version;
    }
    try {
      const document = await editor.schemaForVersion(version);
      if (!current()) return;
      if (document) {
        text.textContent = JSON.stringify(document, null, 2);
        text.scrollTop = 0;
        text.hidden = false;
        message.textContent = `${document.title ?? 'Schema'} · ${version}`;
      } else {
        message.textContent = `No generated schema is available for ${version}.`;
      }
    } catch {
      if (current()) message.textContent = `Could not load the schema for ${version}.`;
    }
  }

  function select(show) {
    pane.hidden = !show;
    // Keep the textarea laid out so it retains its native scroll position and history.
    editorHost.inert = show;
    source.setAttribute('aria-pressed', String(!show));
    schema.setAttribute('aria-pressed', String(show));
    setActive(active);
  }

  function showSource() {
    if (!pane.hidden) {
      select(false);
      editor.textarea.focus({preventScroll: true});
    }
  }

  function showSchema() {
    select(true);
  }

  function setActive(value) {
    active = value;
    editor.setSchemaAssistActive(active && pane.hidden);
    if (!active || pane.hidden) request = null;
    else refresh();
  }

  return {element, refresh, showSource, setActive};
}
