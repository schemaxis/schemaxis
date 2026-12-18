// Copyright (C) 2026 David L. F. Gaden.
import {h, mount} from '../../lib/dom.mjs';
import {confirmDialog} from '../../shell/dialog.mjs';
import {atPointer, isFill} from '../../editor/fill-data.mjs';
import {identityPool, nextIdentity} from './authoring-defaults.mjs';
import {suggestedName, rowValue, groupRows, applyRows, splitMasterRows} from './element-authoring.mjs';

/** A local transaction: rows become ordinary elements only when the enclosing form applies. */
export function multiMode({item, documentValue, existing, existingGroup, groupStartingValue, readShared, selectionControl, isUserNamed = () => false, rowProperties, onActivate = () => {}}) {
  const policy = item.authoring.multiMode, path = policy.path;
  let rows = [], active = false, batch, startingValue, batchControl;
  const notice = h('p', {class: 'operation-error', role: 'alert'});
  const status = h('p', {class: 'wb-help multi-mode-status', role: 'status'});
  const list = h('div', {class: 'multi-mode-rows'});
  const batchPicker = h('div', {class: 'multi-mode-batch-picker'});
  const panel = h('section', {class: 'multi-mode', hidden: true});
  const fingerprint = value => JSON.stringify({...value, id: null});
  function captureRow(row) {
    if (!row.control) return;
    row.value = rowValue(row.value, path, row.control.read(), row.name.value.trim());
    row.renderedValue = fingerprint(row.value);
  }
  function capture() { rows.forEach(captureRow); }
  function rename() {
    const used = identityPool(documentValue);
    rows.filter(row => row.original || row.named).forEach(row => used.add(row.value.id));
    for (const row of rows) if (!row.original && !row.named) {
      row.value.id = suggestedName(item, row.value, used) || nextIdentity(item.operation, used);
      used.add(row.value.id);
      if (row.name) row.name.value = row.value.id;
    }
    rows.forEach(row => row.refresh?.());
  }
  function run(action) {
    try { capture(); notice.textContent = ''; status.textContent = ''; action(); rename(); render(); }
    catch (fault) { notice.textContent = fault.message; }
  }
  function add(value, {original = false, named = false, starter = false, expanded = true} = {}) {
    rows.push({value: structuredClone(value), original, named: original || named, selected: true, starter, expanded});
  }
  const describe = value => !value || (Array.isArray(value) && !value.length) ? `No ${policy.label.toLowerCase()} selected` : (Array.isArray(value) ? value : [value]).map(entry => typeof entry === 'string' ? entry
    : entry?.pattern ? `pattern: ${entry.pattern}` : entry?.exclude ? `exclude: ${entry.exclude}` : 'Choose items').join(', ');
  function render() {
    mount(list, rows.map((row, index) => {
      if (row.element && row.index === index && row.renderedValue === fingerprint(row.value)) {
        row.refresh(); return row.element;
      }
      row.name = h('input', {class: 'input', 'aria-label': `Row ${index + 1} Name`, value: row.value.id,
        readOnly: row.original,
        title: row.original ? 'Saved instance Names are fixed in multi-mode to preserve their identity and any references.' : undefined,
        onInput: () => { row.named = true; row.starter = false; row.value.id = row.name.value; row.refresh(); }});
      row.control = selectionControl(atPointer(row.value, path) || [], `Row ${index + 1}.${policy.label}`, row.value);
      const selection = h('input', {type: 'checkbox', checked: row.selected, 'aria-label': `Select row ${index + 1}`,
        onChange: event => { row.selected = event.target.checked; }});
      const summaryName = h('strong', {class: 'multi-mode-summary-name'});
      const summaryItems = h('span', {class: 'multi-mode-summary-items'});
      const toggle = h('button', {type: 'button', class: 'multi-mode-row-toggle',
        'aria-controls': `multi-instance-editor-${index + 1}`, onClick: () => {
          row.expanded = !row.expanded;
          if (!row.expanded) row.starter = false;
          row.refresh();
        }}, h('span', {class: 'multi-mode-summary-text'}, summaryName, summaryItems),
        row.original ? h('span', {class: 'badge'}, 'original') : null,
        h('span', {class: 'multi-mode-chevron', 'aria-hidden': 'true'}, '▾'));
      const header = h('div', {class: 'multi-mode-row-summary'}, selection, toggle);
      const controls = h('div', {class: 'multi-mode-selection'}, row.control.element);
      for (const event of ['input', 'change', 'click']) controls.addEventListener(event, () => {
        try {
          const before = JSON.stringify(row.value);
          captureRow(row); rename();
          if (before !== JSON.stringify(row.value)) row.starter = false;
          row.refresh();
        } catch { /* Incomplete text remains editable and is validated on outer Apply. */ }
      });
      const editor = h('div', {class: 'multi-mode-row-editor', id: `multi-instance-editor-${index + 1}`},
        h('label', {}, 'Name', row.name), controls,
        h('div', {class: 'wb-button-row'},
          rowProperties ? h('button', {type: 'button', class: 'button small', onClick: async () => {
            try {
              captureRow(row);
              const result = await rowProperties(structuredClone(row.value), {original: Boolean(row.original), userNamed: Boolean(row.named)});
              if (!result) return;
              if (row.original && result.value.id !== row.value.id) throw Error('The original Name must stay unchanged to preserve its references.');
              row.value = structuredClone(result.value); row.named = row.named || Boolean(result.userNamed);
              row.starter = false; notice.textContent = ''; rename(); render();
            } catch (fault) { notice.textContent = fault.message; }
          }}, 'Properties…') : null,
          h('button', {type: 'button', class: 'button small', disabled: row.original,
            title: row.original ? 'The original instance is kept because other elements may refer to it.' : undefined,
            onClick: async () => {
              if (await confirmDialog('Delete instance?', `Delete ${row.name.value || 'this instance'} from this draft?`, {confirm: 'Delete', danger: true})) {
                rows = rows.filter(candidate => candidate !== row); rename(); render();
              }
            }}, 'Delete')));
      const section = h('section', {class: 'multi-mode-row', 'aria-label': `Instance ${index + 1}`}, header, editor);
      row.refresh = () => {
        selection.hidden = !batch?.open;
        summaryName.textContent = row.value.id || 'Unnamed instance';
        summaryItems.textContent = `${policy.label}: ${describe(atPointer(row.value, path))}`;
        editor.hidden = !row.expanded;
        if (!row.expanded) section.style.minHeight = '';
        section.classList.toggle('compact', !row.expanded);
        section.classList.toggle('expanded', Boolean(row.expanded));
        toggle.setAttribute('aria-expanded', String(Boolean(row.expanded)));
      };
      row.element = section; row.index = index; row.renderedValue = fingerprint(row.value); row.refresh();
      return section;
    }));
  }
  const toolbar = h('div', {class: 'multi-mode-toolbar'},
    h('button', {type: 'button', class: 'button small primary', onClick: () => {
      let added;
      run(() => {
        rows.forEach(row => { row.expanded = false; });
        add(rowValue(startingValue, path, [], startingValue.id));
        added = rows.at(-1);
      });
      if (added) {
        (added.element.querySelector('.wb-case-name') || added.name).focus({preventScroll: true});
        // Keep the preceding summary above the new editor so adding a row is
        // visibly an addition. Scroll only this list, leaving its toolbar fixed.
        const previous = rows.at(-2)?.element;
        const layout = getComputedStyle(list);
        const padding = parseFloat(layout.paddingTop) + parseFloat(layout.paddingBottom);
        const contextHeight = previous ? previous.getBoundingClientRect().height + parseFloat(layout.rowGap) : 0;
        // Even a short editor fills the remaining viewport, so the scroll range
        // can place the preceding summary at the top instead of showing older rows.
        added.element.style.minHeight = `${Math.max(0, list.clientHeight - padding - contextHeight)}px`;
        const anchor = previous || added.element;
        list.scrollTop += anchor.getBoundingClientRect().top - list.getBoundingClientRect().top
          - list.clientTop - parseFloat(layout.paddingTop);
      }
    }}, 'Add instance'),
    batch = h('details', {class: 'multi-mode-batch', onToggle: () => rows.forEach(row => row.refresh?.())},
    h('summary', {}, 'Batch actions'),
    h('div', {class: 'multi-mode-batch-panel'},
    h('p', {class: 'wb-help'}, 'Select instance checkboxes to split, group or restore their starting settings. New instances always use the settings captured when multi-mode opened.'),
    batchPicker, h('div', {class: 'wb-button-row'},
    h('button', {type: 'button', class: 'button small primary', onClick: () => run(() => {
      const source = rowValue(startingValue, path, batchControl.read(), startingValue.id);
      const result = splitMasterRows(rows, source, path);
      rows = result.rows;
      batch.open = false;
      status.textContent = `${result.replaced ? 'Replaced the draft starter. ' : 'Kept existing instances. '}`
        + `Created ${result.added} instance${result.added === 1 ? '' : 's'}.`
        + (result.skipped ? ` ${result.skipped} selected item${result.skipped === 1 ? ' already has' : 's already have'} a matching instance.` : '');
    })}, 'One instance per selected item'),
    h('button', {type: 'button', class: 'button small', onClick: () => run(() => {
      const candidates = rows.filter(row => row.selected);
      if (!candidates.length || candidates.some(row => row.original)) throw Error('Select new rows to split. The original row keeps its identity.');
      if (candidates.some(row => { const values = atPointer(row.value, path); return !Array.isArray(values) || !values.length || values.some(value => typeof value !== 'string'); }))
        throw Error('Split exact entries only. Patterns and exclusions stay together.');
      rows = rows.flatMap(row => !row.selected ? [row] : atPointer(row.value, path).map((entry, index) =>
        ({value: rowValue(row.value, path, [entry], row.value.id), selected: true, named: index === 0 && row.named, expanded: false})));
    })}, 'Split selected rows'),
    h('button', {type: 'button', class: 'button small', onClick: () => run(() => {
      const source = startingValue;
      for (const row of rows.filter(row => row.selected)) {
        row.value = rowValue(source, path, atPointer(row.value, path), row.value.id); row.starter = false;
      }
    })}, 'Use starting settings for selected instances'),
    h('button', {type: 'button', class: 'button small', onClick: () => run(() => {
      rows = groupRows(rows, new Set(rows.flatMap((row, index) => row.selected ? [index] : [])), path);
      rows.forEach(row => { row.starter = false; row.expanded = false; });
    })}, 'Group selected rows')))));
  panel.append(toolbar, notice, status, list);
  function activate() {
    if (active) return;
    try {
      rows = [];
      let source = readShared();
      const selection = atPointer(source, path);
      if (selection === undefined || isFill(selection)) source = rowValue(source, path, [], source.id);
      startingValue = structuredClone(groupStartingValue || source);
      batchControl = selectionControl(atPointer(startingValue, path) || [], `Batch.${policy.label}`, startingValue);
      mount(batchPicker, batchControl.element);
      if (existingGroup) existingGroup.forEach(member => add(member.value, {original: true, expanded: false}));
      else add(source, {original: Boolean(existing), named: isUserNamed(), starter: !existing,
        expanded: !Array.isArray(selection) || !selection.length});
      rename(); render(); onActivate();
      active = true; panel.hidden = false; button.hidden = true; button.disabled = true; notice.textContent = '';
      panel.scrollIntoView({block: 'nearest'});
      if (rows[0].expanded) (rows[0].element.querySelector('.wb-case-name') || rows[0].name).focus({preventScroll: true});
    } catch (fault) { rows = []; panel.hidden = false; notice.textContent = fault.message; }
  }
  const button = h('button', {type: 'button', class: 'button', title: 'Create several instances using these starting settings. Later Properties changes affect only the edited instance.', onClick: activate}, 'Switch to multi-mode');
  function draft() {
    capture(); rename();
    return rows.map(row => structuredClone(row.value));
  }
  return {element: h('div', {class: 'multi-mode-host'}, button, panel), get active() { return active; }, activate,
    provenance() { return {operation: item.operation, members: rows.map(row => row.value.id), startingValue: structuredClone(startingValue)}; }, draft, read() {
    const values = draft();
    applyRows(documentValue, values, existing, existingGroup);
    return values;
  }};
}
