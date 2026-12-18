// Copyright (C) 2026 David L. F. Gaden.
// V2 snippet library, shared by Workbench and Schema Editor. All insertions use
// one preview transaction and durable fill markers, including migrated v1 items.
import {h, icon, mount} from '../../lib/dom.mjs';
import {libraryRequest} from '../../editor/insert-fields.mjs';
import {openLibraryPopover} from './library-popover.mjs';
import {configureOperation} from './operation-form.mjs';
import {parse, documentValue} from '../../editor/json-parse.mjs';
import {atPointer, replacing} from '../../editor/fill-data.mjs';
import {GROUPS} from '../variables/model.mjs';
import {createAuthoringGroups} from './authoring-groups.mjs';

function readPreferences(fallback = {recent: [], favourites: [], tray: false}) {
  try {
    const stored = localStorage.getItem('schemaxis.studio.library');
    if (!stored) return fallback;
    const value = JSON.parse(stored);
    return {recent: Array.isArray(value.recent) ? value.recent : [],
      favourites: Array.isArray(value.favourites) ? value.favourites : [], tray: value.tray === true};
  } catch {
    return fallback;
  }
}

export function createLibrary({ctx, editor, getDocument, getSpatialContext, getSelectedNode = () => null, showInput = () => {}, changed = () => {},
  caseNames = null, authoringScope = null, writable = () => true, getScenes = () => []}) {
  const authoringGroups = createAuthoringGroups(authoringScope);
  const element = h('div', {class: 'wb-library'});
  const bar = h('div', {class: 'library-bar', role: 'toolbar', 'aria-label': 'Snippet categories'});
  const section = h('div', {class: 'library-section', hidden: true});
  const hint = h('p', {class: 'wb-help library-summary'}, 'Focus or hover a snippet to preview its changes.');
  let metadata = {templates: [], snippets: [], categories: []};
  let preferences = readPreferences();
  let popover = null;
  let commands = null;
  let unregister = [];
  const key = (item) => `${metadata.id || 'library'}:${item.id}`;
  const savePreferences = () => {
    try {
      localStorage.setItem('schemaxis.studio.library', JSON.stringify(preferences));
    } catch {
      // Private browsing may disable persistence; this window still remembers.
    }
  };
  const ordered = (items) => [...items].sort((a, b) => {
    const rank = (item) => (preferences.favourites.includes(key(item)) ? 1000 : 0)
      + Math.max(0, 100 - preferences.recent.indexOf(key(item))) * Number(preferences.recent.includes(key(item)));
    return rank(b) - rank(a);
  });

  function preview(item) {
    try {
      const request = libraryRequest(item, getDocument());
      const result = editor.preview(request);
      if (!result) {
        throw new Error('Complete the JSON syntax before inserting a snippet.');
      }
      const entries = result.summaries || [];
      const additions = entries.map((entry) => `${entry.count} at ${entry.pointer || 'document'}`);
      const conflicts = result.conflicts || [];
      const message = (item.document ? 'Replaces this input. ' : '')
        + (additions.length > 1 ? `Adds ${additions.join('; ')}. ` : 'Preview only. ')
        + (conflicts.length ? `Replaces ${conflicts.map((entry) => entry.pointer).join(', ')}. ` : '')
        + 'Enter to insert; undo restores the previous input.';
      hint.textContent = message;
      return {result, request, message};
    } catch (error) {
      editor.clearPreview();
      hint.textContent = error.message;
      return {message: error.message};
    }
  }

  async function insert(item, done) {
    await ctx.call(async () => {
      if (!writable()) return;
      showInput();
      const {result, request} = preview(item);
      if (!result || !editor.commitPreview()) {
        throw new Error('Complete the JSON syntax before inserting a snippet.');
      }
      preferences.recent = [key(item), ...preferences.recent.filter((value) => value !== key(item))].slice(0, 30);
      savePreferences();
      changed();
      if (item.authoringGroup) authoringGroups.remember(item.authoringGroup);
      done?.();
      editor.startFill?.({pointers: result.pointers, fields: request.fields});
    }, {title: 'Could not insert the library item'});
  }

  function card(item, {inserted, previewed} = {}) {
    const focusPreview = () => {
      const result = preview(item);
      previewed?.(result.message);
    };
    const fields = Object.values(item.fields || {}).filter(field => field.type !== 'id').map((field) => field.label).join(', ');
    return h('div', {class: 'library-card-row', role: 'listitem'},
      h('button', {class: 'wb-library-card', type: 'button', dataset: {library: item.id},
        onMouseenter: focusPreview, onFocus: focusPreview,
        onMouseleave: () => editor.clearPreview(), onBlur: () => editor.clearPreview(),
        onClick: () => insert(item, inserted), onKeydown: (event) => {
          if (event.key === 'Enter') {
            event.preventDefault();
            insert(item, inserted);
          }
        }},
      h('span', {class: 'library-card-title'}, icon(item.icon || 'file-code'), h('strong', {}, item.title),
        item.complexity === 'composite' ? h('span', {class: 'badge'}, 'composite') : null),
      h('span', {class: 'library-card-description'}, item.description || 'Insert into the current document'),
      fields ? h('span', {class: 'library-card-fields'}, `Fill: ${fields}`) : null,
      item.requires ? h('span', {class: 'library-card-fields'}, `Requires: ${item.requires}`) : null),
      favouriteButton(item));
  }

  function rememberRecent(item) {
    preferences = readPreferences(preferences);
    const id = key(item);
    preferences.recent = [id, ...preferences.recent.filter(value => value !== id)].slice(0, 30);
    savePreferences();
  }

  function favouriteButton(item, changed) {
    const favourite = preferences.favourites.includes(key(item));
    return h('button', {class: 'library-favourite', type: 'button',
      'aria-label': `${favourite ? 'Remove favourite' : 'Favourite'}: ${item.title}`,
      'aria-pressed': String(favourite), onClick: event => {
        const id = key(item);
        preferences = readPreferences(preferences);
        const selected = !preferences.favourites.includes(id);
        preferences.favourites = selected ? [...preferences.favourites, id] : preferences.favourites.filter(value => value !== id);
        savePreferences();
        event.currentTarget.setAttribute('aria-pressed', String(selected));
        event.currentTarget.setAttribute('aria-label', `${selected ? 'Remove favourite' : 'Favourite'}: ${item.title}`);
        event.currentTarget.textContent = selected ? '★' : '☆';
        changed?.();
      }}, favourite ? '★' : '☆');
  }

  async function addOperation(item) {
    if (!writable()) return;
    popover?.close();
    await ctx.call(async () => {
      const variableSnapshot = await editor.getOption?.('variablesContext')?.();
      const configured = await configureOperation(ctx, {...item, requirements: metadata.addCatalogue?.requirements || []}, metadata.addCatalogue.definitions, getDocument, getSpatialContext,
        {selected: getSelectedNode(), operationKinds: metadata.operationKinds, variableSnapshot, caseData: caseNames});
      if (!configured || !writable()) return;
      if (configured.variableRoot && variableSnapshot) {
        const {result, request} = preview(configured);
        if (!result) throw Error('Complete the input syntax before adding the operation.');
        const source = editor.getValue();
        const candidate = parse(source.slice(0, result.from) + result.text + source.slice(result.to), editor.getOption('format') || 'json');
        editor.clearPreview();
        if (candidate.diagnostics.length) throw Error('The operation could not be added to this input.');
        const local = documentValue(candidate), base = variableSnapshot.base || '';
        const staged = atPointer(configured.variableRoot, base);
        for (const key of [...GROUPS, 'sweeps']) if (!Object.hasOwn(staged, key)) delete local[key];
        await variableSnapshot.commit(replacing(configured.variableRoot, base, local));
        rememberRecent(item);
        editor.startFill?.({pointers: result.pointers, fields: request.fields});
        if (configured.authoringGroup) authoringGroups.remember(configured.authoringGroup);
      } else await insert(configured);
    }, {title: 'Could not add operation'});
  }

  function settingsFor(pointer) {
    let document;
    try { document = getDocument(); } catch { return undefined; }
    const items = metadata.addCatalogue?.items || [];
    const node = atPointer(document, pointer);
    return items.find(entry => entry.at === '/nodes/-' && /^\/nodes\/\d+$/.test(pointer) && entry.operation === node?.filter)
      || getScenes().find(entry => entry.pointer === pointer)?.item;
  }

  /** Reopen the same settings form used by Add and apply one draft edit. */
  async function editOperation(pointer) {
    if (!writable()) return;
    await ctx.call(async () => {
      const version = editor.getTextVersion();
      const node = atPointer(getDocument(), pointer);
      const item = settingsFor(pointer);
      if (!item) throw Error('This item has no settings window. Edit it in the text.');
      const group = item.at === '/nodes/-' && item.authoring?.multiMode ? authoringGroups.find(getDocument(), node.id, node.filter) : null;
      const variableSnapshot = await editor.getOption?.('variablesContext')?.();
      const configured = await configureOperation(ctx, {...item, requirements: metadata.addCatalogue?.requirements || []},
        metadata.addCatalogue.definitions, getDocument, getSpatialContext,
        {operationKinds: metadata.operationKinds, variableSnapshot, existing: {pointer, value: node}, caseData: caseNames,
          ...(group ? {existingGroup: group.existing, groupStartingValue: group.startingValue} : {})});
      if (!configured || !writable()) return;
      if (editor.getTextVersion() !== version) throw Error('The draft changed while settings were open. Reopen the item.');
      showInput();
      if (configured.variableRoot && variableSnapshot) {
        const base = variableSnapshot.base || '';
        const local = replacing(atPointer(configured.variableRoot, base), configured.replace.pointer, configured.replace.value);
        await variableSnapshot.commit(replacing(configured.variableRoot, base, local));
      } else {
        let next = replacing(getDocument(), configured.replace.pointer, configured.replace.value);
        for (const addition of configured.inserts) next = replacing(next, addition.at, addition.values[0]);
        editor.replaceDocument(next);
        changed();
      }
      if (configured.authoringGroup) authoringGroups.remember({...configured.authoringGroup,
        // Keep deleted members in the provenance so Undo can restore their membership.
        members: [...new Set([...(group?.members || []), ...configured.authoringGroup.members])]});
      editor.revealPointer(pointer);
      if (Object.keys(configured.fields).length) editor.startFill?.({fields: configured.fields});
    }, {title: 'Could not edit the operation'});
  }

  function operationCard(item, {favouritesChanged}) {
    return h('div', {class: 'library-card-row', role: 'listitem'}, h('button', {
      class: 'wb-library-card', type: 'button', dataset: {library: item.id},
      onClick: () => addOperation(item),
    }, h('strong', {}, item.title), h('span', {}, item.description),
    h('small', {}, `${item.group}${item.coverage?.qualification ? ' · ' + item.coverage.qualification : ''}`)), favouriteButton(item, favouritesChanged));
  }

  function addCategory(id, title, items) {
    return h('button', {class: 'button library-category', type: 'button', 'aria-label': title,
      'aria-haspopup': 'dialog', 'aria-expanded': 'false', dataset: {add: id}, onClick: (event) => {
        popover?.close();
        preferences = readPreferences(preferences);
        const collator = new Intl.Collator(undefined, {sensitivity: 'base', numeric: true});
        const alphabetical = [...items].sort((a, b) => collator.compare(a.title, b.title) || collator.compare(a.id, b.id));
        function itemsForView(view) {
          if (view === 'favourites') return alphabetical.filter(item => preferences.favourites.includes(key(item)));
          if (view === 'recent') {
            const byKey = new Map(items.map(item => [key(item), item]));
            return preferences.recent.map(id => byKey.get(id)).filter(Boolean);
          }
          return alphabetical;
        }
        popover = openLibraryPopover({anchor: event.currentTarget, title, items: alphabetical, itemsForView, card: operationCard,
          clear: () => editor.clearPreview()});
      }}, title);
  }

  function category(category, items) {
    return h('button', {class: 'button library-category', type: 'button', title: category.title,
      'aria-label': category.title, 'aria-haspopup': 'dialog', 'aria-expanded': 'false',
      dataset: {category: category.id}, onClick: (event) => {
        popover?.close();
        const tray = event.currentTarget.closest('.library-tray');
        if (tray?.hidden) tray.previousElementSibling.querySelector('.library-more')?.click();
        popover = openLibraryPopover({anchor: event.currentTarget, title: category.title,
          items: ordered(items), card, preview, clear: () => editor.clearPreview()});
      }}, icon(category.icon || 'layers'), h('span', {}, category.title));
  }

  function renderCommands() {
    unregister.forEach((remove) => remove());
    unregister = [];
    if (commands) {
      unregister = metadata.snippets.map((item) => commands.register({
        id: `snippet:${metadata.id || 'library'}:${item.id}`, title: `Insert snippet: ${item.title}`,
        group: 'Snippets', icon: item.icon || 'file-code', roles: ['admin', 'dev'], run: () => insert(item),
      }));
    }
  }

  function updateSection() {
    const pointer = editor.getCursor?.().pointer || '';
    const collection = pointer.split('/').find((part) => ['nodes', 'scenes', 'sweeps', 'operations'].includes(part));
    const items = metadata.snippets.filter((item) => item.inserts?.some((insert) =>
      insert.at.split('/').includes(collection)));
    section.hidden = !collection || !items.length;
    mount(section, h('span', {}, `Start this section: ${collection || ''}`),
      ordered(items).slice(0, 3).map((item) => h('button', {class: 'button quiet', type: 'button',
        title: item.description || 'Click to insert; Ctrl+Z undoes the insertion.',
        onMouseenter: () => preview(item), onMouseleave: () => editor.clearPreview(),
        onFocus: () => preview(item), onBlur: () => editor.clearPreview(), onClick: () => insert(item)}, item.title)));
  }
  const selectionChanged = () => {
    if (document.activeElement === editor.textarea) {
      updateSection();
    }
  };
  editor.textarea?.addEventListener('keyup', selectionChanged);
  editor.textarea?.addEventListener('click', selectionChanged);
  const api = {element, bar, section, updateSection, editOperation, settingsFor,
    update(next) {
      metadata = {templates: [], snippets: [], categories: [], ...next};
      popover?.close();
      const categories = metadata.categories.length ? metadata.categories
        : [{id: 'general', title: 'Snippets', icon: 'layers'}];
      const operations = metadata.addCatalogue?.items || [];
      const groups = [['inputs', 'Add Input'], ['sources', 'Add Source'], ['filters', 'Add Filter'],
        ['outputs', 'Add Output'], ['presentation', 'Presentation & controls']];
      const tray = h('div', {class: 'library-tray', hidden: !preferences.tray},
        categories.map((entry) => category(entry, metadata.snippets.filter((item) =>
          item.category === entry.id || (!item.category && entry.id === 'general')))),
        metadata.templates.length ? category({id: 'templates', title: 'Templates', icon: 'file-code'},
          metadata.templates) : null);
      const more = h('button', {class: 'button library-more', type: 'button', 'aria-expanded': String(Boolean(preferences.tray)),
        title: 'Show or hide the snippet and template categories', onClick: () => {
          preferences = readPreferences(preferences);
          preferences.tray = tray.hidden;
          savePreferences();
          tray.hidden = !preferences.tray;
          more.setAttribute('aria-expanded', String(preferences.tray));
        }}, icon('layers'), h('span', {}, `Snippets & templates (${metadata.snippets.length + metadata.templates.length})`));
      mount(bar, h('div', {class: 'library-add'},
        operations.length ? addCategory('all', 'Add anything…', operations) : null,
        groups.filter(([id]) => operations.some((item) => item.group === id))
          .map(([id, title]) => addCategory(id, title, operations.filter((item) => item.group === id))),
        tray.childElementCount ? more : null), tray);
      mount(element, h('h3', {class: 'wb-section-title'}, 'Templates & snippets'), hint,
        metadata.templates.length ? h('h4', {}, 'Starter templates') : null,
        metadata.templates.map((item) => card(item)),
        metadata.snippets.length ? h('h4', {}, 'Snippets') : null,
        ordered(metadata.snippets).slice(0, 5).map((item) => card(item)),
        metadata.snippets.length > 5 ? h('p', {class: 'wb-help'},
          `${metadata.snippets.length} snippets · open Snippets & templates above the editor, or press Ctrl+K.`) : null,
        !metadata.templates.length && !metadata.snippets.length
          ? h('p', {class: 'wb-help'}, 'This adaptor has no packaged library yet.') : null);
      renderCommands();
      updateSection();
    },
    registerCommands(next) {
      commands = next;
      renderCommands();
      return () => { unregister.forEach((remove) => remove()); unregister = []; };
    },
    destroy() {
      editor.textarea?.removeEventListener('keyup', selectionChanged);
      editor.textarea?.removeEventListener('click', selectionChanged);
      popover?.close();
      unregister.forEach((remove) => remove());
      editor.clearPreview();
    },
  };
  return api;
}
