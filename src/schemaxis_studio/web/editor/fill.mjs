// Copyright (C) 2026 David L. F. Gaden.
// Fill mode is a small editor controller. Markers stay ordinary, durable JSON.
import {h, mount} from '../lib/dom.mjs';
import {dragSurface} from '../lib/drag.mjs';
import {documentValue} from './json-parse.mjs';
import {fillDecorations} from './highlight.mjs';
import {
  findFills, parseField, checkField, fieldChoices, atPointer, replacing, substituteField, uniqueFieldValue,
} from './fill-data.mjs';

/** core is the editor's internal editing bridge. */
export function createFillMode(core) {
  let fields = {};
  let markers = [];
  let active = new Set();
  let current = null;
  let recent = new Map();
  let input = null;
  let message = null;
  let acceptButton = null;
  let dirty = false;
  let applying = false;
  let pinned = null;
  const popover = h('section', {class: 'sx-fill-popover', hidden: true, role: 'dialog',
    'aria-label': 'Fill a value', onKeydown: (event) => {
      if (controller.keydown(event)) {
        event.preventDefault();
        event.stopPropagation();
      }
    }});
  const badge = h('button', {class: 'sx-fill-badge', type: 'button', hidden: true,
    onClick: () => controller.start()}, '');
  core.view.root.append(popover, badge);

  const data = () => documentValue(core.ensureAst());
  const list = () => {
    const seen = new Set();
    return markers.filter((marker) => {
      if (!active.has(marker.pointer) || seen.has(marker.field.$fill)) return false;
      seen.add(marker.field.$fill);
      return true;
    });
  };
  const item = () => markers.find((marker) => marker.pointer === current);
  const close = () => {
    current = null;
    pinned = null;
    active.clear();
    popover.hidden = true;
    core.requestRender();
  };
  const reposition = () => {
    const marker = item();
    if (!marker || popover.hidden) return;
    const width = core.view.root.clientWidth;
    const height = core.view.root.clientHeight;
    if (pinned) {
      popover.style.left = `${Math.round(Math.max(0, Math.min(pinned.x, width - popover.offsetWidth)))}px`;
      popover.style.top = `${Math.round(Math.max(0, Math.min(pinned.y, height - 40)))}px`;
      return;
    }
    const anchor = core.anchorAt(marker.from);
    const x = Math.max(0, Math.min(anchor.x, width - popover.offsetWidth));
    const below = anchor.y + anchor.lineHeight;
    const y = Math.max(0, Math.min(below, height - popover.offsetHeight - badge.offsetHeight));
    popover.style.left = `${Math.round(x)}px`;
    popover.style.top = `${Math.round(y)}px`;
  };
  const read = () => {
    const marker = item();
    if (!marker) throw new Error('This field is no longer present.');
    const value = parseField(input.value, marker.field);
    const problem = checkField(value, marker.field);
    if (problem) throw new Error(problem);
    return {value};
  };
  const validate = () => {
    if (!message) return false;
    try {
      read();
      message.textContent = 'Ready to accept';
      message.classList.remove('sx-fill-error');
      acceptButton.disabled = false;
      return true;
    } catch (error) {
      message.textContent = error instanceof SyntaxError ? 'Enter a complete JSON value, such as 5, "text" or [1, 2].'
        : error.message;
      message.classList.add('sx-fill-error');
      acceptButton.disabled = true;
      return false;
    }
  };
  const changed = () => {
    dirty = true;
    validate();
  };

  function show(pointer) {
    const marker = markers.find((entry) => entry.pointer === pointer);
    if (!marker || core.state.readOnly) return close();
    current = pointer;
    dirty = false;
    input = h('input', {type: 'text', class: 'sx-fill-value', 'aria-label': 'Value',
      value: marker.field.default === undefined ? '' : (typeof marker.field.default === 'string'
        && marker.field.type !== 'enum' ? marker.field.default : JSON.stringify(marker.field.default)),
      placeholder: ['string', 'id', 'path'].includes(marker.field.type) ? 'Type a value' : 'Type a JSON value',
      onInput: changed});
    message = h('div', {class: 'sx-fill-message', role: 'status', 'aria-live': 'polite'});
    acceptButton = h('button', {type: 'button', class: 'button small primary', onClick: () => accept(1)}, 'Accept');
    const body = h('div', {class: 'sx-fill-body'}, input);
    const choices = fieldChoices(marker.field, {recent: recent.get(marker.field.type) || []});
    if (choices.length) {
      const select = h('select', {'aria-label': 'Choose a value'},
        h('option', {value: ''}, 'Choose a value…'), choices.map((value, index) =>
          h('option', {value: String(index)}, typeof value === 'string' ? value : JSON.stringify(value))));
      select.addEventListener('change', () => {
        if (select.value === '') return;
        const value = choices[Number(select.value)];
        input.value = typeof value === 'string' && marker.field.type !== 'enum' ? value : JSON.stringify(value);
        changed();
        input.focus();
      });
      body.append(select);
    }
    const index = list().findIndex((entry) => entry.pointer === pointer);
    const heading = h('div', {class: 'sx-fill-heading', title: 'Drag to move this window off the text'},
      h('strong', {}, marker.field.label || marker.field.$fill),
      h('span', {}, `${index + 1} of ${list().length}${marker.field.required !== false ? ' · required' : ''}`));
    let grabbed = null;
    dragSurface(heading, {
      onStart: () => { grabbed = {x: popover.offsetLeft, y: popover.offsetTop}; },
      onMove: (dx, dy) => { pinned = {x: grabbed.x + dx, y: grabbed.y + dy}; reposition(); },
    });
    mount(popover, heading,
      h('div', {class: 'sx-fill-pointer'}, pointer || '/'),
      marker.field.description ? h('p', {class: 'sx-fill-help'}, marker.field.description) : null,
      body, message,
      h('div', {class: 'sx-fill-actions'}, acceptButton,
        h('button', {type: 'button', class: 'button small', onClick: () => move(1)}, 'Leave for later'),
        h('button', {type: 'button', class: 'button small',
          onClick: () => { close(); core.textarea.focus(); }}, 'Done')),
      h('div', {class: 'sx-fill-help'},
        'Tab: next · Shift+Tab: previous · ↓: choices · Enter: accept · Esc: leave'));
    popover.hidden = false;
    core.textarea.setSelectionRange(marker.from, marker.to);
    core.afterProgrammaticSelection();
    validate();
    reposition();
    input.focus({preventScroll: true});
    core.requestRender();
  }

  function move(direction) {
    const candidates = list();
    if (!candidates.length) return close();
    const index = candidates.findIndex((entry) => entry.pointer === current);
    show(candidates[(index + direction + candidates.length) % candidates.length].pointer);
  }

  function accept(direction) {
    if (core.state.readOnly) return false;
    if (!validate()) return false;
    const marker = item();
    const {value} = read();
    const before = list();
    const index = before.findIndex((entry) => entry.pointer === current);
    const group = markers.filter((entry) => entry.field.$fill === marker.field.$fill
      && (!active.size || active.has(entry.pointer)));
    let result = value;
    if (marker.field.type === 'id') result = uniqueFieldValue(data(), group, result);
    let document = data();
    for (const entry of group) {
      document = replacing(document, entry.pointer, substituteField(entry.field, result));
    }
    applying = true;
    const sorted = group.slice().sort((a, b) => a.from - b.from);
    const from = sorted[0].from;
    const to = sorted.at(-1).to;
    let text = core.textarea.value.slice(from, to);
    for (const entry of sorted.reverse()) {
      text = text.slice(0, entry.from - from) + JSON.stringify(atPointer(document, entry.pointer))
        + text.slice(entry.to - from);
    }
    core.replaceText(from, to, text);
    applying = false;
    const history = recent.get(marker.field.type) || [];
    recent.set(marker.field.type, [value, ...history].slice(0, 8));
    controller.refresh();
    const remaining = list();
    if (remaining.length) {
      const next = Math.max(0, Math.min(index + (direction < 0 ? -1 : 0), remaining.length - 1));
      show(remaining[next].pointer);
    } else {
      close();
    }
    return true;
  }

  const controller = {
    start({pointers, fields: definitions = {}} = {}) {
      if (core.state.readOnly) return false;
      fields = {...fields, ...definitions};
      controller.refresh();
      active = new Set(markers.filter((marker) => !pointers || pointers.includes(marker.pointer))
        .map((marker) => marker.pointer));
      if (!active.size) return false;
      show(list()[0].pointer);
      return true;
    },
    stop: close,
    markers: () => markers.map(({pointer, field}) => ({pointer, name: field.$fill})),
    refresh() {
      if (applying) return;
      markers = findFills(core.ensureAst(), fields);
      const count = new Set(markers.map((marker) => marker.field.$fill)).size;
      badge.hidden = count === 0;
      badge.textContent = `${count} value${count === 1 ? '' : 's'} to fill`;
      if (current && !item()) {
        if (list().length) show(list()[0].pointer);
        else close();
      }
      reposition();
    },
    decorations: () => fillDecorations(markers, active, current),
    keydown(event) {
      if (core.state.readOnly || (event.key === 'Escape' && !popover.hidden && !current)) {
        close();
        return event.key === 'Escape';
      }
      if (event.key === 'Enter' && event.target?.tagName === 'BUTTON' && !popover.hidden) {
        event.target.click();
        return true;
      }
      if (!current || event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return false;
      if (event.target === input && event.key === 'ArrowDown') {
        popover.querySelector('[aria-label="Choose a value"]')?.focus();
        return true;
      }
      if (event.key === 'Escape') {
        close();
        core.textarea.focus();
        return true;
      }
      if (event.key === 'Enter' && event.target?.tagName !== 'BUTTON') return accept(1) || true;
      if (event.key === 'Tab' && (event.target === input || event.target === core.textarea)) {
        const direction = event.shiftKey ? -1 : 1;
        if (dirty) accept(direction);
        else move(direction);
        return true;
      }
      return false;
    },
    destroy() {
      core.textarea.removeEventListener('scroll', reposition);
      popover.remove();
      badge.remove();
      recent.clear();
    },
  };
  core.textarea.addEventListener('scroll', reposition);
  controller.refresh();
  return controller;
}
