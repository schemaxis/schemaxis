// Copyright (C) 2026 David L F Gaden
// Searchable keyboard-first library popover. The owning library handles preview
// and insertion; dismissing the popover always clears its temporary preview.
import {h, mount} from '../../lib/dom.mjs';
import {searchAdd} from '../../lib/search.mjs';

export function openLibraryPopover({anchor, title, items, itemsForView, card, clear}) {
  const search = h('input', {class: 'input', placeholder: 'Search names, descriptions and groups…', 'aria-label': `Search ${title}`,
    autocomplete: 'off', spellcheck: 'false'});
  const list = h('div', {class: 'library-grid', role: 'list', 'aria-label': title});
  const summary = h('p', {class: 'library-summary', 'aria-live': 'polite'}, 'Focus a snippet to preview every change.');
  const view = itemsForView ? h('select', {class: 'select', 'aria-label': 'Catalogue view', onChange: update},
    h('option', {value: 'all'}, 'All · A–Z'), h('option', {value: 'recent'}, 'Recently used'),
    h('option', {value: 'favourites'}, 'Favourites')) : null;
  if (view) summary.hidden = true;
  let matches = items;
  let selected = -1;
  let limit = 60;
  const close = () => {
    element.remove();
    window.removeEventListener('resize', position);
    window.removeEventListener('scroll', position, true);
    document.removeEventListener('pointerdown', outside);
    clear();
    anchor.setAttribute('aria-expanded', 'false');
  };
  const choose = (index) => {
    if (!matches.length) {
      return;
    }
    selected = (index + Math.min(limit, matches.length)) % Math.min(limit, matches.length);
    list.querySelectorAll('[data-library]')[selected]?.focus();
  };
  const render = () => {
    mount(list, matches.length ? matches.slice(0, limit).map((item) => card(item, {
      inserted: () => close(),
      favouritesChanged: () => { if (view?.value === 'favourites') { update(); view.focus(); } },
      previewed: (message) => { summary.textContent = message; },
    })) : h('p', {class: 'library-summary'}, !view ? 'No matching snippets.' : search.value.trim() ? 'No matching operations.' : view.value === 'favourites'
      ? 'Star an item to add it to Favourites.' : view?.value === 'recent' ? 'No recently added operations in this category.' : 'No matching operations.'));
    if (matches.length > limit) list.append(h('button', {class: 'button small', type: 'button', onClick: () => {
      limit += 60; render();
    }}, `Show more (${matches.length - limit} remaining)`));
  };
  const element = h('section', {class: 'library-popover', role: 'dialog', 'aria-label': title,
    onKeydown: (event) => {
      if (event.key === 'Escape') {
        close();
        anchor.focus();
      } else if (['ArrowDown', 'ArrowRight', 'ArrowUp', 'ArrowLeft'].includes(event.key)
          && event.target !== view && (event.target !== search || ['ArrowDown', 'ArrowUp'].includes(event.key))) {
        const buttons = [...list.querySelectorAll('[data-library]')];
        const current = buttons.indexOf(document.activeElement);
        choose(current + (['ArrowDown', 'ArrowRight'].includes(event.key) ? 1 : -1));
        event.preventDefault();
      }
    }}, h('div', {class: 'library-popover-heading'}, h('strong', {}, title),
    h('button', {class: 'button quiet', type: 'button', 'aria-label': view ? 'Close catalogue' : 'Close snippets', onClick: () => {
      close();
      anchor.focus();
    }}, '×')), view ? h('div', {class: 'library-popover-heading'}, search, view) : search, list, summary);
  function outside(event) {
    if (!element.contains(event.target) && event.target !== anchor && !anchor.contains(event.target)) {
      close();
    }
  }
  function update() {
    const query = search.value.trim().toLocaleLowerCase();
    matches = searchAdd(view ? itemsForView(view.value) : items, query);
    selected = -1;
    limit = 60;
    clear();
    render();
  }
  search.addEventListener('input', update);
  function position() {
    if (!anchor.isConnected || anchor.closest('[hidden]')) { close(); return; }
    const rect = anchor.getBoundingClientRect(), width = Math.min(760, innerWidth - 24);
    element.style.position = 'fixed'; element.style.width = width + 'px';
    element.style.left = Math.max(12, Math.min(rect.left, innerWidth - width - 12)) + 'px';
    element.style.top = Math.max(12, Math.min(rect.bottom, innerHeight - 300)) + 'px';
    element.style.maxHeight = Math.max(120, innerHeight - parseFloat(element.style.top) - 12) + 'px';
  }
  document.body.append(element);
  position();
  window.addEventListener('resize', position);
  window.addEventListener('scroll', position, true);
  anchor.setAttribute('aria-expanded', 'true');
  document.addEventListener('pointerdown', outside);
  render();
  search.focus();
  return {close, element};
}
