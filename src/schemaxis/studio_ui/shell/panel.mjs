// Copyright (C) 2026 David L F Gaden
// Bottom panel: Problems, Jobs, Log and the command Console.

import {h, icon, mount} from '../lib/dom.mjs';
import {downloadText} from '../windows/source-files.mjs';
import {copyButton, notificationText} from './notify.mjs';

const TABS = [
  {id: 'problems', label: 'Problems'},
  {id: 'jobs', label: 'Jobs'},
  {id: 'log', label: 'Log'},
  {id: 'console', label: 'Console'},
];
const LEVEL_ICON = {error: 'error', warn: 'alert', info: 'info', ok: 'check'};

function time(value) {
  return value.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', second: '2-digit'});
}

function entryRow(ctx, entry, {problem}) {
  const jump = typeof entry.location === 'string' && entry.source?.document;
  const actions = entry.actions?.length ? entry.actions : jump ? [{label: 'Show in input',
    run: () => ctx.bus.emit('reveal-location', {document: entry.source.document, location: entry.location})}] : [];
  return h('div', {
    class: ['panel-row', jump && 'clickable'],
    onClick: jump ? () => ctx.bus.emit('reveal-location', {document: entry.source.document, location: entry.location})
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
      copyButton('Copy', () => notificationText(entry)),
      problem ? h('button', {type: 'button', class: 'button ghost small', onClick: (event) => {
        event.stopPropagation();
        ctx.notify.dismissProblem(entry.id);
      }}, 'Clear') : null)),
  h('div', {class: 'when'}, time(entry.time)));
}

function jobText(job) {
  return [`${job.label || 'Command'} — ${job.status}`, `Job ${job.id}`, job.message].filter(Boolean).join('\n');
}

function jobRow(job) {
  return h('div', {class: 'panel-row'},
    icon(job.status === 'running' ? 'spinner' : job.status === 'failed' ? 'error' : 'check', null),
    h('div', {}, h('strong', {}, job.label || 'Command'), ` — ${job.status}`,
      job.message ? h('div', {class: 'detail'}, job.message) : null,
      h('div', {class: 'panel-row-actions'}, copyButton('Copy', () => jobText(job)))),
    h('div', {class: 'detail'}, job.id.slice(0, 8)));
}

function logText(log) {
  return [...log].reverse().map(notificationText).join('\n\n');
}

async function saveLog(ctx, text) {
  try {
    const filename = 'schemaxis-studio.log';
    if (!window.showSaveFilePicker) {
      downloadText(filename, text, 'text/plain;charset=utf-8');
      return;
    }
    const file = await window.showSaveFilePicker({suggestedName: filename,
      types: [{description: 'Studio log', accept: {'text/plain': ['.log', '.txt']}}]});
    const writer = await file.createWritable();
    await writer.write(text);
    await writer.close();
  } catch (error) {
    if (error.name !== 'AbortError') ctx.notify.warn('Could not save log', {body: error.message});
  }
}

function createConsole(ctx) {
  const output = h('div', {class: 'panel-body'});
  const history = [];
  let cursor = 0;
  const input = h('input', {class: 'input', placeholder: 'Console command, e.g. help, status, list',
    'aria-label': 'Console command', spellcheck: 'false', autocomplete: 'off'});
  const append = (level, text) => {
    output.append(h('div', {class: 'panel-row'}, icon(LEVEL_ICON[level], null),
      h('pre', {class: 'mono', style: {margin: 0, whiteSpace: 'pre-wrap'}}, text), h('span')));
    output.scrollTop = output.scrollHeight;
  };
  const run = async () => {
    if (!ctx.canAuthor()) return;
    const line = input.value.trim();
    if (!line) {
      return;
    }
    history.push(line);
    cursor = history.length;
    input.value = '';
    append('info', `› ${line}`);
    try {
      const job = await ctx.api.post('/api/command', {line});
      const result = await ctx.api.waitForJob(job.job);
      append('ok', JSON.stringify(result.result, null, 2));
    } catch (error) {
      append('error', `${error.code}: ${error.message}`);
    }
    ctx.refresh();
  };
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      run();
    } else if (event.key === 'ArrowUp' && cursor > 0) {
      cursor -= 1;
      input.value = history[cursor];
      event.preventDefault();
    } else if (event.key === 'ArrowDown' && cursor < history.length) {
      cursor += 1;
      input.value = history[cursor] || '';
      event.preventDefault();
    }
  });
  return h('div', {style: {display: 'flex', flexDirection: 'column', height: '100%'}},
    output,
    h('div', {class: 'console-input'}, input, h('button', {class: 'button', onClick: run}, 'Run')));
}

export function createPanel(ctx) {
  const tabs = h('div', {class: 'panel-tabs', role: 'tablist'});
  const actions = h('div', {class: 'panel-actions'});
  const body = h('div', {class: 'panel-body'});
  const consoleView = createConsole(ctx);
  const failures = h('input', {type: 'checkbox', onChange: render});
  const successes = h('input', {type: 'checkbox', onChange: render});
  const filters = h('div', {class: 'panel-job-filters', role: 'group', 'aria-label': 'Filter jobs'},
    'Filter:', h('label', {}, failures, 'Failures'), h('label', {}, successes, 'Successes'));
  const element = h('section', {class: 'panel', hidden: true, 'aria-label': 'Bottom panel'},
    h('div', {class: 'panel-header'}, tabs, actions), body);
  let renderedTab, renderedItems, renderedTabs, renderedActions;

  function shownJobs() {
    const jobs = ctx.store.get().server?.jobs || [];
    return [...jobs].reverse().filter((job) => (!failures.checked && !successes.checked)
      || (failures.checked && job.status === 'failed') || (successes.checked && job.status === 'succeeded'));
  }

  function render() {
    const state = ctx.store.get();
    const showConsole = ctx.canAuthor();
    if (!showConsole && state.panelTab === 'console') {
      ctx.store.set({panelTab: 'problems'});
      return;
    }
    element.hidden = !state.panelOpen;
    if (!state.panelOpen) {
      return;
    }
    const {problems, log} = ctx.notify.store.get();
    const jobs = state.panelTab === 'jobs' ? shownJobs() : [];
    const tabKey = JSON.stringify([state.panelTab, problems.length, showConsole]);
    if (renderedTabs !== tabKey) {
      renderedTabs = tabKey;
      mount(tabs, TABS.filter(tab => showConsole || tab.id !== 'console').map((tab) => h('button', {
        class: 'panel-tab', role: 'tab', 'aria-selected': String(state.panelTab === tab.id),
        onClick: () => ctx.store.set({panelTab: tab.id}),
      }, tab.label, tab.id === 'problems' && problems.length ? h('span', {class: 'count'}, problems.length) : null)));
    }
    const actionKey = JSON.stringify([state.panelTab, !!problems.length, !!jobs.length, !!log.length]);
    if (renderedActions !== actionKey) {
      renderedActions = actionKey;
      let controls = [];
      if (state.panelTab === 'problems') controls = [
        copyButton('Copy all', () => ctx.notify.problemText(), {disabled: !problems.length}),
        h('button', {type: 'button', class: 'button ghost small', disabled: !problems.length,
          onClick: () => ctx.notify.clearProblems()}, 'Clear all')];
      if (state.panelTab === 'jobs') controls = [
        copyButton('Copy all', () => shownJobs().map(jobText).join('\n\n'), {disabled: !jobs.length}), filters];
      if (state.panelTab === 'log') controls = [
        copyButton('Copy all', () => logText(ctx.notify.store.get().log), {disabled: !log.length}),
        h('button', {type: 'button', class: 'button ghost small', disabled: !log.length,
          onClick: () => saveLog(ctx, logText(ctx.notify.store.get().log))}, 'Save as')];
      mount(actions, controls, h('button', {type: 'button', class: 'button ghost small icon-only', 'aria-label': 'Close panel',
        onClick: () => ctx.store.set({panelOpen: false})}, icon('close')));
    }
    const items = state.panelTab === 'problems' ? problems
      : state.panelTab === 'log' ? log
      : state.panelTab === 'jobs' ? JSON.stringify([failures.checked, successes.checked, jobs])
      : consoleView;
    // Polling changes server state without changing these rows. Keep their DOM
    // nodes so native browser text selection and copying survive the refresh.
    if (renderedTab === state.panelTab && renderedItems === items) return;
    renderedTab = state.panelTab;
    renderedItems = items;
    if (state.panelTab === 'console') {
      if (body.firstChild !== consoleView) {
        mount(body, consoleView);
      }
      return;
    }
    if (state.panelTab === 'problems') {
      mount(body, problems.length
        ? [...problems].reverse().map((entry) => entryRow(ctx, entry, {problem: true}))
        : h('div', {class: 'empty-state'}, icon('check'), 'No problems.'));
    } else if (state.panelTab === 'log') {
      mount(body, log.length ? [...log].reverse().map((entry) => entryRow(ctx, entry, {problem: false}))
        : h('div', {class: 'empty-state'}, 'Nothing logged yet.'));
    } else if (state.panelTab === 'jobs') {
      mount(body, jobs.length ? jobs.map(jobRow) : h('div', {class: 'empty-state'},
        failures.checked || successes.checked ? 'No jobs match the filters.' : 'No jobs have run in this session.'));
    }
  }
  ctx.store.subscribe(render);
  ctx.windows.store.subscribe(render);
  ctx.notify.store.subscribe(render);
  render();
  return element;
}
