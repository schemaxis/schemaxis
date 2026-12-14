// Copyright (C) 2026 David L. F. Gaden.
// Start window: what to do next.

import {h, icon, mount} from '../lib/dom.mjs';

function action(iconName, title, description, run) {
  return h('button', {class: 'start-action card', onClick: run},
    h('span', {class: 'start-action-icon'}, icon(iconName)),
    h('span', {class: 'start-action-text'},
      h('span', {class: 'title'}, title),
      h('span', {class: 'subtitle'}, description)));
}

export const startWindow = {
  type: 'start',
  title: 'Start',
  icon: 'home',
  singleton: true,
  create(ctx) {
    const actions = h('div', {class: 'start-actions'});
    const greeting = h('p', {class: 'secondary-text'},
      'Open a workflow, its parameters or a document of one application; check it, plan it and run it.');
    mount(actions,
      action('folder', 'Open…', 'A workflow template, parameters or one application\'s document', () => ctx.openFile()));
    const element = h('div', {class: 'window-body start'},
      h('div', {class: 'start-inner'},
        h('div', {class: 'start-hero'}, h('h1', {}, 'Schemaxis Studio'), greeting),
        actions));
    return {element};
  },
};
