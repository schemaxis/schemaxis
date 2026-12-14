// Copyright (C) 2026 David L. F. Gaden.
// Bottom panel: Problems, Runs, Plan and Log.

import {h, icon, mount} from '../lib/dom.mjs';
import {copyButton, notificationText} from './notify.mjs';

const TABS = [
  {id: 'problems', label: 'Problems'},
  {id: 'runs', label: 'Runs'},
  {id: 'plan', label: 'Plan'},
  {id: 'log', label: 'Log'},
];
const LEVEL_ICON = {error: 'error', warn: 'alert', info: 'info', ok: 'check'};

function time(value) {
  return value.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', second: '2-digit'});
}

function entryRow(ctx, entry, {problem}) {
  const jump = typeof entry.location === 'string' && entry.source?.path;
  const actions = entry.actions?.length ? entry.actions : jump ? [{label: 'Show in input',
    run: () => ctx.bus.emit('reveal-location', {path: entry.source.path, location: entry.location})}] : [];
  return h('div', {
    class: ['panel-row', jump && 'clickable'],
    onClick: jump ? () => ctx.bus.emit('reveal-location', {path: entry.source.path, location: entry.location})
      : undefined,
  },
  icon(LEVEL_ICON[entry.level], null),
  h('div', {},
    h('div', {}, h('strong', {}, entry.title), entry.body ? ` — ${entry.body}` : ''),
    entry.code ? h('div', {class: 'detail'}, entry.code + (entry.location ? ` at ${entry.location}` : '')) : null,
    h('div', {class: 'panel-row-actions'},
      actions.map((action) => h('button', {type: 'button', class: 'button ghost small', onClick: (event) => {
        event.stopPropagation();
        action.run();
      }}, action.label)),
      problem && jump && entry.diagnostic ? h('button', {type: 'button', class: 'button ghost small',
        onClick: (event) => {
          event.stopPropagation();
          ctx.bus.emit('explain-problem', entry);
        }}, 'Explain') : null,
      copyButton('Copy', () => notificationText(entry)),
      problem ? h('button', {type: 'button', class: 'button ghost small', onClick: (event) => {
        event.stopPropagation();
        ctx.notify.dismissProblem(entry.id);
      }}, 'Clear') : null)),
  h('div', {class: 'when'}, time(entry.time)));
}

function logText(log) {
  return [...log].reverse().map(notificationText).join('\n\n');
}

/** The runs of the open files, each as its own run.json says. */
function runsView(ctx, runs) {
  const rows = Object.entries(runs || {}).flatMap(([path, entry]) => entry.runs.map((run) => ({...run, path})));
  if (!rows.length) return h('div', {class: 'empty-state'}, 'No runs of the open files yet.');
  return [...rows].reverse().map((run) => h('div', {class: 'panel-row run-row', dataset: {folder: run.folder,
    status: run.status}},
  icon(run.status === 'running' ? 'spinner' : run.status === 'complete' ? 'check' : 'error', null),
  h('div', {},
    h('div', {}, h('strong', {}, run.name), ' — ', h('span', {class: 'run-status'}, run.status)),
    h('div', {class: 'detail'}, h('span', {class: 'run-written'}, run.written || ''),
      run.activeJobCount === undefined ? '' : h('span', {class: 'run-active-jobs'},
        ` · ${run.activeJobCount} active ${run.activeJobCount === 1 ? 'job' : 'jobs'}`),
      run.fault ? ` · ${run.fault.code}: ${run.fault.message}` : ''),
    h('div', {class: 'panel-row-actions'},
      h('button', {type: 'button', class: 'button ghost small run-stop', disabled: !run.stoppable,
        title: run.stoppable ? 'Ask this run to end' : 'Studio can stop a run it started while it goes',
        onClick: () => ctx.stopRun(run.folder)}, 'Stop'),
      h('button', {type: 'button', class: 'button ghost small run-results',
        onClick: () => ctx.showResults(run.folder)}, 'Results'))),
  h('div', {class: 'when'}, run.path.split('/').at(-1))));
}

/** The plan the core gave for the active file. */
function planView(plan) {
  if (!plan) return h('div', {class: 'empty-state'}, 'Press Plan to see the states and jobs.');
  const states = plan.plan.states;
  const jobs = plan.plan.jobs;
  return [h('div', {class: 'panel-row plan-summary'}, icon('check', null),
    h('div', {}, h('strong', {}, `${states} state${states === 1 ? '' : 's'}, ${jobs.length} job${jobs.length === 1 ? '' : 's'}`),
      h('div', {class: 'detail'}, plan.path)), h('span')),
  ...jobs.map((job) => h('div', {class: 'panel-row plan-job'}, icon('play', null),
    h('div', {}, h('strong', {}, job.stage), h('div', {class: 'detail'},
      `states ${job.states.join(', ')} · ${Object.keys(job.sweepValues || {}).length ? JSON.stringify(job.sweepValues) : 'no sweep values'}`)),
    h('span', {class: 'when mono'}, job.id.slice(0, 10))))];
}

export function createPanel(ctx) {
  const tabs = h('div', {class: 'panel-tabs', role: 'tablist'});
  const actions = h('div', {class: 'panel-actions'});
  const body = h('div', {class: 'panel-body'});
  const element = h('section', {class: 'panel', hidden: true, 'aria-label': 'Bottom panel'},
    h('div', {class: 'panel-header'}, tabs, actions), body);
  let renderedTab, renderedItems, renderedTabs, renderedActions;

  function render() {
    const state = ctx.store.get();
    element.hidden = !state.panelOpen;
    if (!state.panelOpen) {
      return;
    }
    const {problems, log} = ctx.notify.store.get();
    const tabKey = JSON.stringify([state.panelTab, problems.length]);
    if (renderedTabs !== tabKey) {
      renderedTabs = tabKey;
      mount(tabs, TABS.map((tab) => h('button', {
        class: 'panel-tab', role: 'tab', 'aria-selected': String(state.panelTab === tab.id),
        onClick: () => ctx.store.set({panelTab: tab.id}),
      }, tab.label, tab.id === 'problems' && problems.length ? h('span', {class: 'count'}, problems.length) : null)));
    }
    const actionKey = JSON.stringify([state.panelTab, !!problems.length, !!log.length]);
    if (renderedActions !== actionKey) {
      renderedActions = actionKey;
      let controls = [];
      if (state.panelTab === 'problems') controls = [
        copyButton('Copy all', () => ctx.notify.problemText(), {disabled: !problems.length}),
        h('button', {type: 'button', class: 'button ghost small', disabled: !problems.length,
          onClick: () => ctx.notify.clearProblems()}, 'Clear all')];
      if (state.panelTab === 'log') controls = [
        copyButton('Copy all', () => logText(ctx.notify.store.get().log), {disabled: !log.length})];
      mount(actions, controls, h('button', {type: 'button', class: 'button ghost small icon-only', 'aria-label': 'Close panel',
        onClick: () => ctx.store.set({panelOpen: false})}, icon('close')));
    }
    const items = state.panelTab === 'problems' ? problems
      : state.panelTab === 'log' ? log
      : state.panelTab === 'runs' ? JSON.stringify(state.runs)
      : state.plan;
    // Polling changes server state without changing these rows. Keep their DOM
    // nodes so native browser text selection and copying survive the refresh.
    if (renderedTab === state.panelTab && renderedItems === items) return;
    renderedTab = state.panelTab;
    renderedItems = items;
    if (state.panelTab === 'problems') {
      mount(body, problems.length
        ? [...problems].reverse().map((entry) => entryRow(ctx, entry, {problem: true}))
        : h('div', {class: 'empty-state'}, icon('check'), 'No problems.'));
    } else if (state.panelTab === 'log') {
      mount(body, log.length ? [...log].reverse().map((entry) => entryRow(ctx, entry, {problem: false}))
        : h('div', {class: 'empty-state'}, 'Nothing logged yet.'));
    } else if (state.panelTab === 'runs') {
      mount(body, runsView(ctx, state.runs));
    } else if (state.panelTab === 'plan') {
      mount(body, planView(state.plan));
    }
  }
  ctx.store.subscribe(render);
  ctx.windows.store.subscribe(render);
  ctx.notify.store.subscribe(render);
  render();
  return element;
}
