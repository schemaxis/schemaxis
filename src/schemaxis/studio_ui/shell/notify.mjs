// Copyright (C) 2026 David L F Gaden
// Notifications: transient toasts plus a durable Problems/Log history.
// Errors are never silently replaced; each one stays in Problems until cleared.

import {h, icon} from '../lib/dom.mjs';
import {Store} from '../lib/store.mjs';

const ICONS = {error: 'error', warn: 'alert', info: 'info', ok: 'check'};
const DURATION = {info: 4000, ok: 3500, warn: 8000, error: 0};

let nextId = 1;

function nativeOutput(fault) {
  return typeof fault.observed?.output === 'string' ? fault.observed.output : undefined;
}

/** Plain-text diagnostic shared by toasts and the bottom panel. */
export function notificationText(entry) {
  const heading = entry.body ? `${entry.title} — ${entry.body}` : entry.title;
  const location = [entry.code, entry.location].filter(Boolean).join(entry.code ? ' at ' : '');
  return [`[${entry.time.toISOString()}] ${entry.level.toUpperCase()} ${heading}`, location, entry.details].filter(Boolean).join('\n');
}

/** Copy without adding a new entry to the history being copied. */
export function copyButton(label, getText, {disabled = false} = {}) {
  return h('button', {type: 'button', class: 'button ghost small', disabled, onClick: async (event) => {
    event.stopPropagation();
    const button = event.currentTarget;
    const idle = button.textContent;
    button.disabled = true;
    try {
      await navigator.clipboard.writeText(getText());
      button.textContent = 'Copied';
      button.removeAttribute('title');
    } catch (error) {
      button.textContent = 'Copy failed';
      button.title = error.message;
    }
    setTimeout(() => {
      button.disabled = false;
      button.textContent = idle;
    }, 1500);
  }}, label);
}

export class Notifier {
  constructor() {
    this.suppressed = false;
    this.openProblems = null;
    this.store = new Store({problems: [], log: []});
    this.container = h('div', {class: 'toasts', role: 'region', 'aria-label': 'Notifications'});
  }

  /** Record and show a message. Returns the entry. */
  push(level, title, {body, code, location, source, actions, sticky, details} = {}) {
    const entry = {
      id: nextId++, level, title, body, code, location, source, actions, details,
      time: new Date(),
    };
    const log = [...this.store.get().log, entry].slice(-500);
    const update = {log};
    if (level === 'error' || level === 'warn') {
      update.problems = [...this.store.get().problems, entry];
    }
    this.store.set(update);
    this.toast(entry, actions, sticky, level === 'error' || level === 'warn' ? {problem: entry.id} : {});
    return entry;
  }

  info(title, options) {
    return this.push('info', title, options);
  }

  ok(title, options) {
    return this.push('ok', title, options);
  }

  warn(title, options) {
    return this.push('warn', title, options);
  }

  /** Report an ApiError, Error or plain fault object. */
  error(error, {title, source, actions} = {}) {
    const fault = error && error.fault ? error.fault : error || {};
    const message = fault.message || (error && error.message) || 'Something went wrong.';
    const recovery = fault.recovery ? ` ${fault.recovery}` : '';
    return this.push('error', title || humanise(fault.code) || 'Error', {
      body: message + recovery,
      code: fault.code,
      location: fault.location,
      details: nativeOutput(fault),
      source,
      actions,
    });
  }

  /** One toast per explicit action; each diagnostic remains independently actionable in Problems. */
  group(diagnostics, {title = 'Input needs attention', source, actions = () => []} = {}) {
    if (!diagnostics.length) return [];
    const group = nextId++;
    const entries = diagnostics.map((item) => ({
      id: nextId++, group, level: item.severity === 'warning' ? 'warn' : 'error', title,
      body: item.message, code: item.code, location: `${item.pointer || item.location || '$'}${item.line ? ` · line ${item.line}, column ${item.column || 1}` : ''}`, source,
      actions: actions(item), details: nativeOutput(item), time: new Date(),
    }));
    this.store.set((state) => ({problems: [...state.problems, ...entries],
      log: [...state.log, ...entries].slice(-500)}));
    this.toast({level: entries.some((item) => item.level === 'error') ? 'error' : 'warn',
      title: problemSummary(entries.length), activate: () => this.openProblems?.()},
      [{label: 'Show Problems', run: () => this.openProblems?.()}], false, {group});
    return entries;
  }

  dismissProblem(id) {
    this.store.set((state) => ({problems: state.problems.filter((item) => item.id !== id)}));
    this.container.querySelector(`[data-problem="${id}"]`)?.remove();
    const remaining = this.store.get().problems;
    for (const toast of this.container.querySelectorAll('[data-group]')) {
      const count = remaining.filter((item) => item.group === Number(toast.dataset.group)).length;
      if (count) toast.querySelector('.toast-title').textContent = problemSummary(count);
      else toast.remove();
    }
  }

  clearProblems() {
    this.store.set({problems: []});
    for (const toast of this.container.querySelectorAll('[data-problem], [data-group]')) toast.remove();
  }

  /** Format pending problems in the same order as the Problems tab. */
  problemText() {
    return [...this.store.get().problems].reverse().map(notificationText).join('\n\n');
  }

  toast(entry, actions = [], sticky = false, dataset = {}) {
    if (this.suppressed) return;
    const close = () => {
      element.remove();
    };
    const actionButtons = (actions || []).map((action) => h('button', {
      class: 'button small',
      onClick: () => {
        action.run();
        close();
      },
    }, action.label));
    if (dataset.problem) actionButtons.push(copyButton('Copy', () => notificationText(entry)));
    if (dataset.group) actionButtons.push(copyButton('Copy all', () => this.problemText()),
      h('button', {type: 'button', class: 'button ghost small', onClick: () => this.clearProblems()}, 'Clear all'));
    const element = h('div', {class: ['toast', entry.level], role: entry.level === 'error' ? 'alert' : 'status',
      dataset,
      onClick: entry.activate ? event => { if (!event.target.closest('button')) entry.activate(); } : undefined},
      icon(ICONS[entry.level]),
      h('div', {},
        h('div', {class: 'toast-title'}, entry.title),
        entry.body ? h('div', {class: 'toast-body'}, entry.body) : null,
        entry.code ? h('div', {class: 'toast-code'},
          entry.code + (entry.location ? ` · ${entry.location}` : '')) : null,
        actionButtons.length ? h('div', {class: 'toast-actions'}, actionButtons) : null),
      h('button', {class: 'button ghost small icon-only', 'aria-label': 'Dismiss', onClick: close}, icon('close')));
    this.container.append(element);
    while (this.container.children.length > 4) {
      this.container.firstElementChild.remove();
    }
    const duration = sticky ? 0 : DURATION[entry.level];
    if (duration) {
      setTimeout(close, duration);
    }
  }
}

function problemSummary(count) {
  return `${count} problem${count === 1 ? '' : 's'} — see Problems`;
}

/** Turn FAULT_CODE into "Fault code". */
export function humanise(code) {
  if (!code) {
    return '';
  }
  const words = code.toLowerCase().split('_').join(' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}
