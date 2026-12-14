// Copyright (C) 2026 David L. F. Gaden.
// Present schema suggestions over the source editor without interrupting typing.

import {debounce, h, mount} from '../lib/dom.mjs';
import {completions, hoverDetail} from './schema-assist.mjs';

let listSequence = 0;

/** Attach schema assistance to one source editor and its active window. */
export function createSchemaPopup(core, schema) {
  const {textarea, view, state, ensureAst} = core;
  const list = h('div', {class: 'sx-ed-popup-list', role: 'listbox', id: `sx-schema-list-${++listSequence}`,
    'aria-label': 'Schema suggestions'});
  const popup = h('div', {class: 'sx-ed-popup', hidden: true}, list);
  const tooltip = h('div', {class: 'sx-ed-tooltip', role: 'tooltip', hidden: true});
  view.root.append(popup, tooltip);
  let active = true;
  let request = 0;
  let pending = false;
  let items = [];
  let selected = 0;
  let stillCurrent = null;

  function clear() {
    request += 1;
    pending = false;
    stillCurrent = null;
    popup.hidden = true;
    tooltip.hidden = true;
    textarea.removeAttribute('aria-activedescendant');
    textarea.removeAttribute('aria-controls');
    hoverSoon.cancel();
  }

  function position(element, anchor) {
    const {clientWidth, clientHeight} = view.root;
    element.style.maxWidth = `${clientWidth}px`;
    element.style.maxHeight = `${Math.min(clientHeight, anchor.lineHeight * 13)}px`;
    element.hidden = false;
    const {offsetWidth, offsetHeight} = element;
    const below = anchor.y + anchor.lineHeight;
    const top = below + offsetHeight <= clientHeight ? below : anchor.y - offsetHeight;
    element.style.left = `${Math.max(0, Math.min(anchor.x, clientWidth - offsetWidth))}px`;
    element.style.top = `${Math.max(0, Math.min(top, clientHeight - offsetHeight))}px`;
  }

  function select(index) {
    list.children[selected]?.classList.remove('selected');
    list.children[selected]?.setAttribute('aria-selected', 'false');
    selected = index;
    const row = list.children[index];
    row.classList.add('selected');
    row.setAttribute('aria-selected', 'true');
    textarea.setAttribute('aria-activedescendant', row.id);
    if (row.offsetTop < list.scrollTop) list.scrollTop = row.offsetTop;
    if (row.offsetTop + row.offsetHeight > list.scrollTop + list.clientHeight) {
      list.scrollTop = row.offsetTop + row.offsetHeight - list.clientHeight;
    }
  }

  function accept(index) {
    if (stillCurrent?.()) core.applyEdit(items[index].edit);
    clear();
  }

  async function open() {
    clear();
    const id = request;
    const ast = ensureAst();
    const offset = textarea.selectionStart;
    const end = textarea.selectionEnd;
    function current() {
      return active && id === request && ast === ensureAst() && textarea.selectionStart === offset
        && textarea.selectionEnd === end && textarea === document.activeElement;
    }
    if (offset !== end) return;
    pending = true;
    const root = await schema();
    if (id === request) pending = false;
    if (!current()) return;
    items = completions(root, ast, offset);
    if (!items.length) return;
    stillCurrent = current;
    mount(list, items.map(({label}, index) => h('div', {class: 'sx-ed-item', role: 'option',
      id: `${list.id}-${index}`, 'aria-selected': 'false', onMousedown: keepFocus,
      onClick: () => accept(index)}, h('span', {class: 'sx-ed-item-label'}, label))));
    textarea.setAttribute('aria-controls', list.id);
    position(popup, core.anchorAt(offset));
    select(0);
  }

  function keepFocus(event) {
    event.preventDefault();
  }

  async function hover(offset) {
    const id = ++request;
    const ast = ensureAst();
    const root = await schema();
    if (!active || id !== request || ast !== ensureAst()) return;
    const detail = hoverDetail(root, ast, offset);
    if (!detail) return;
    mount(tooltip, h('div', {class: 'sx-ed-tip-head'}, h('strong', {class: 'sx-ed-tip-key'}, detail.name),
      h('span', {class: 'sx-ed-tip-type'}, detail.type)),
    detail.description && h('div', {class: 'sx-ed-tip-body'}, detail.description));
    position(tooltip, core.anchorAt(offset));
  }

  const hoverSoon = debounce(hover, 220);
  function move(event) {
    if (!active || !popup.hidden || pending) return;
    clear();
    const {line, column} = view.positionAt(event.clientX, event.clientY);
    const from = state.lineStarts[line];
    const end = state.lineStarts[line + 1] ?? textarea.value.length + 1;
    if (from !== undefined && column >= 0 && from + column < end - 1) hoverSoon(from + column);
  }

  function selectionChanged() {
    if (stillCurrent && !stillCurrent()) clear();
  }

  function scrolled() {
    if (!popup.hidden && stillCurrent?.()) position(popup, core.anchorAt(textarea.selectionStart));
    else if (!pending) clear();
  }

  const listeners = [['pointermove', move], ['pointerleave', clearHover], ['input', clear],
    ['blur', clear], ['scroll', scrolled], ['selectionchange', selectionChanged]];
  function clearHover() {
    if (popup.hidden && !pending) clear();
  }
  for (const [event, handler] of listeners) textarea.addEventListener(event, handler);

  return {
    keydown(event) {
      if (!active || state.readOnly) return false;
      if (event.code === 'Space' && event.ctrlKey && !event.altKey && !event.shiftKey && !event.metaKey) {
        open();
        return true;
      }
      if (event.key === 'Escape' && (!popup.hidden || pending || !tooltip.hidden)) {
        clear();
        return true;
      }
      if (popup.hidden) {
        if (pending) clear();
        return false;
      }
      if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
        const delta = event.key === 'ArrowUp' ? -1 : 1;
        select((selected + delta + items.length) % items.length);
        return true;
      }
      if (event.key === 'Enter' && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
        accept(selected);
        return true;
      }
      clear();
      return false;
    },
    setActive(value) {
      active = value;
      clear();
    },
    destroy() {
      clear();
      for (const [event, handler] of listeners) textarea.removeEventListener(event, handler);
    },
  };
}
