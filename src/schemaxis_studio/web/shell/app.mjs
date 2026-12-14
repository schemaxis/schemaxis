// Copyright (C) 2026 David L. F. Gaden.
// Studio bootstrap: context, layout, polling and global shortcuts.

import {api} from '../lib/api.mjs';
import {h, icon} from '../lib/dom.mjs';
import {Bus, Store} from '../lib/store.mjs';
import {Notifier} from './notify.mjs';
import {Commands, openPalette} from './palette.mjs';
import {WindowManager} from './windows.mjs';
import {createPanel} from './panel.mjs';
import {applyTheme, readSettings, setSetting} from './preferences.mjs';
import {startWindow} from '../windows/start.mjs';
import {editorWindow} from '../windows/editor-window.mjs';
import {chooseFile} from '../windows/input-browser.mjs';

const RAIL = [
  {type: 'start', icon: 'home', label: 'Start'},
];
const RUNS_INTERVAL = 1000;

function createContext() {
  const bus = new Bus();
  const notify = new Notifier();
  const store = new Store({
    connection: 'connecting',
    settings: {values: readSettings()},
    panelOpen: false,
    panelTab: 'problems',
    runs: {},
    plan: null,
    operationHelpOpen: false,
  });
  const ctx = {api, bus, notify, store, commands: new Commands()};
  notify.openProblems = () => store.set({panelOpen: true, panelTab: 'problems'});

  /** Run an async action; report failures and return undefined on error. */
  ctx.call = async (action, {title, quiet, source} = {}) => {
    try {
      return await action();
    } catch (error) {
      if (!quiet) {
        notify.error(error, {title, source});
      }
      return undefined;
    }
  };

  ctx.setting = (key) => (store.get().settings ? store.get().settings.values[key] : undefined);

  /** The folder of the active file, where the file chooser starts. */
  ctx.folder = () => ctx.windows.active()?.window.path?.().replace(/\/[^/]*$/, '') || null;

  ctx.openFile = () => ctx.call(async () => {
    const path = await chooseFile(ctx, {label: 'file', extensions: ['json']});
    if (path) ctx.windows.open('editor', {path});
  }, {title: 'Could not open the file'});

  ctx.editors = () => [...ctx.windows.instances.values()].filter((instance) => instance.type === 'editor');

  /** Problems for one file replace that file's earlier problems. */
  ctx.reportProblems = (path, problems, title, revision) => {
    for (const entry of notify.store.get().problems.filter((item) => item.source?.path === path)) {
      notify.dismissProblem(entry.id);
    }
    notify.group(problems, {title, source: {path, revision}});
    if (problems.length) store.set({panelOpen: true, panelTab: 'problems'});
  };

  ctx.refreshRuns = async () => {
    const paths = ctx.editors().map((instance) => instance.window.path());
    try {
      const runs = paths.length ? await api.post('/api/runs', {paths}) : {};
      store.set({runs, connection: 'connected'});
      ctx.windows.renderTabs();
      return runs;
    } catch (error) {
      if (store.get().connection !== 'offline') {
        store.set({connection: 'offline'});
        notify.error(error, {title: 'Lost connection to the Studio server'});
      }
      return null;
    }
  };

  ctx.stopRun = (folder) => ctx.call(async () => {
    await api.post('/api/stop', {folder});
    await ctx.refreshRuns();
  }, {title: 'Could not stop the run'});

  ctx.showResults = (folder) => ctx.call(async () => {
    const {id} = await api.post('/api/viewer', {folder});
    const active = ctx.windows.active();
    const target = active?.type === 'editor' ? active : ctx.editors().find((instance) =>
      ctx.store.get().runs[instance.window.path()]?.runs.some((run) => run.folder === folder));
    if (!target) throw Error('Open the file whose run this is, then show its results.');
    ctx.windows.activate(target.key);
    target.window.showResults(id);
  }, {title: 'Could not show the results'});

  bus.on('reveal-location', (detail) => {
    const target = ctx.editors().find((item) => item.window.path() === detail.path);
    if (!target) return;
    ctx.windows.activate(target.key);
    target.window.reveal(detail.location);
  });
  bus.on('explain-problem', ({source, diagnostic}) => {
    const target = ctx.editors().find((item) => item.window.path() === source.path);
    if (!target) return;
    ctx.windows.activate(target.key);
    target.window.explain(target.window.editor.getTextVersion() === source.revision ? diagnostic : null);
  });
  return ctx;
}

function buildTopbar(ctx) {
  const connection = h('span', {class: 'connection', 'data-state': 'connecting'}, 'Connecting');
  const workspace = h('span', {class: 'workspace'});
  const themeButton = h('button', {class: 'button ghost small icon-only', 'aria-label': 'Toggle theme',
    'data-tooltip': 'Toggle theme', 'data-tooltip-position': 'below',
    onClick: () => {
      const dark = document.documentElement.dataset.theme === 'dark';
      setSetting(ctx, {theme: dark ? 'light' : 'dark'});
    }}, icon('moon'));
  const element = h('header', {class: 'topbar'},
    h('div', {class: 'brand'},
      h('span', {class: 'brand-mark', 'aria-hidden': 'true'}, 'S'),
      h('div', {}, h('div', {}, 'Schemaxis Studio'), workspace)),
    h('button', {class: 'topbar-search', onClick: () => showPalette(ctx)},
      icon('search'), 'Search commands and open files', h('kbd', {}, 'Ctrl K')),
    h('div', {class: 'topbar-actions'},
      connection,
      h('button', {class: 'button ghost small', onClick: () => ctx.openFile()}, icon('folder'), 'Open…'),
      h('button', {class: 'button ghost small', 'aria-label': 'Bottom panel',
        title: 'Show or hide Problems, Runs, Plan and Log (Ctrl+J)',
        onClick: () => ctx.store.set(state => ({panelOpen: !state.panelOpen}))}, icon('panel'), 'Panel'),
      themeButton));
  ctx.store.subscribe((state) => {
    connection.dataset.state = state.connection;
    connection.textContent = state.connection === 'connected' ? 'Connected'
      : state.connection === 'offline' ? 'Offline' : 'Connecting';
    const path = ctx.folder() || '';
    workspace.textContent = path.split('/').slice(-2).join('/');
    workspace.title = path;
    themeButton.firstChild.replaceWith(icon(document.documentElement.dataset.theme === 'dark' ? 'sun' : 'moon'));
  });
  return element;
}

function buildRail(ctx) {
  const element = h('nav', {class: 'rail', 'aria-label': 'Windows'});
  const render = () => {
    const active = ctx.windows.active();
    element.replaceChildren(...RAIL.map((item) => h('button', {
      class: 'rail-button', 'aria-label': item.label, 'data-tooltip': item.label,
      'aria-current': active && active.type === item.type ? 'page' : undefined,
      onClick: () => ctx.windows.open(item.type),
    }, icon(item.icon))), h('button', {
      class: 'rail-button', 'aria-label': 'Open a file', 'data-tooltip': 'Open a file',
      onClick: () => ctx.openFile(),
    }, icon('folder')), h('div', {class: 'rail-spacer'}), h('button', {
      class: 'rail-button', 'aria-label': 'Toggle bottom panel', 'data-tooltip': 'Problems, runs and log',
      onClick: () => ctx.store.set((state) => ({panelOpen: !state.panelOpen})),
    }, icon('panel')));
  };
  ctx.windows.store.subscribe(render);
  render();
  return element;
}

function buildStatusbar(ctx) {
  const problems = h('button', {onClick: () => ctx.store.set({panelOpen: true, panelTab: 'problems'})});
  const runs = h('button', {onClick: () => ctx.store.set({panelOpen: true, panelTab: 'runs'})});
  const documentInfo = h('span');
  const render = () => {
    const count = ctx.notify.store.get().problems.length;
    problems.replaceChildren(icon(count ? 'error' : 'check', null), `${count} problem${count === 1 ? '' : 's'}`);
    const running = Object.values(ctx.store.get().runs || {}).flatMap((entry) => entry.runs)
      .filter((run) => run.status === 'running').length;
    runs.replaceChildren(icon(running ? 'spinner' : 'play', null), running ? `${running} running` : 'No runs going');
    if (running) {
      runs.firstChild.classList.add('spin');
    }
    const active = ctx.windows.active();
    documentInfo.textContent = active?.type === 'editor' ? active.window.path() : '';
  };
  ctx.notify.store.subscribe(render);
  ctx.store.subscribe(render);
  ctx.windows.store.subscribe(render);
  render();
  return h('footer', {class: 'statusbar'}, problems, runs, h('span', {class: 'push'}), documentInfo);
}

function showPalette(ctx) {
  const documents = ctx.editors().map((instance) => ({
    title: instance.title,
    group: 'Open file',
    icon: 'file',
    run: () => ctx.windows.activate(instance.key),
  }));
  openPalette({commands: ctx.commands, role: ctx.windows.active()?.type, extraItems: documents});
}

function registerCommands(ctx) {
  const c = ctx.commands;
  c.register({id: 'window.start', title: 'Go to Start', group: 'Window', icon: 'home', run: () => ctx.windows.open('start')});
  c.register({id: 'file.open', title: 'Open file…', group: 'File', icon: 'folder', run: () => ctx.openFile()});
  c.register({id: 'operation.find', title: 'Find operation', group: 'Editor', icon: 'search', roles: ['editor'],
    run: () => ctx.windows.active()?.window.findOperation?.()});
  c.register({id: 'panel.toggle', title: 'Toggle bottom panel', group: 'View', icon: 'panel', shortcut: 'Ctrl J',
    run: () => ctx.store.set((state) => ({panelOpen: !state.panelOpen}))});
  c.register({id: 'theme.toggle', title: 'Toggle light / dark theme', group: 'View', icon: 'moon',
    run: () => setSetting(ctx, {theme: document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'})});
}

function installShortcuts(ctx) {
  window.addEventListener('beforeunload', (event) => {
    if ([...ctx.windows.instances.values()].some((instance) => instance.window.isDirty?.())) {
      event.preventDefault();
      event.returnValue = '';
    }
  });
  document.addEventListener('keydown', (event) => {
    const modifier = event.ctrlKey || event.metaKey;
    if (modifier && event.key.toLowerCase() === 'k') {
      event.preventDefault();
      showPalette(ctx);
    } else if (modifier && event.key.toLowerCase() === 'j') {
      event.preventDefault();
      ctx.store.set((state) => ({panelOpen: !state.panelOpen}));
    } else if (modifier && event.key.toLowerCase() === 's') {
      const active = ctx.windows.active();
      if (active?.type === 'editor') {
        event.preventDefault();
        ctx.call(() => active.window.save(), {title: 'Could not save'});
      }
    }
  });
}

async function start() {
  const ctx = createContext();
  const tabBar = h('div', {class: 'tabs', role: 'tablist', 'aria-label': 'Open windows'});
  const host = h('div', {class: 'window-host'});
  ctx.windows = new WindowManager(ctx, host, tabBar);
  ctx.windows.register(startWindow);
  ctx.windows.register(editorWindow);
  registerCommands(ctx);

  applyTheme(ctx.setting('theme') || 'system');
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => applyTheme(ctx.setting('theme') || 'system'));

  const layout = h('div', {class: 'studio'},
    buildTopbar(ctx),
    buildRail(ctx),
    h('main', {class: 'main'}, h('div', {class: 'tab-row'}, tabBar), host),
    createPanel(ctx),
    buildStatusbar(ctx));
  document.body.replaceChildren(layout, ctx.notify.container);
  installShortcuts(ctx);

  if (!ctx.windows.restore()) {
    ctx.windows.open('start');
  }
  const startup = await ctx.call(() => api.get('/api/startup'), {title: 'Could not open the file named at start'});
  if (startup?.path) ctx.windows.open('editor', {path: startup.path});
  await ctx.refreshRuns();
  setInterval(() => {
    if (!document.hidden) {
      ctx.refreshRuns();
    }
  }, RUNS_INTERVAL);
  window.studio = ctx;
}

start();
