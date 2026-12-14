// Copyright (C) 2026 David L. F. Gaden. SPDX-License-Identifier: Apache-2.0
// Run against the Viewer and Studio commands installed from wheels.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createHash} from 'node:crypto';
import {mkdir, mkdtemp, readFile, rename, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {dirname, join} from 'node:path';
import {createInterface} from 'node:readline';
import test from 'node:test';

import {delay, launchBrowser, REPOSITORY, stopChild} from '../studio/core-harness.mjs';

const VIEWER = process.env.EXPLORER_INSTALLED;
const STUDIO = process.env.STUDIO_INSTALLED;
const FRAME = 'document.querySelector(".window:not([hidden]) iframe.results-frame")';
const PICK = 'document.querySelector(".operation-form [aria-label=\\"Pick options.origin\\"]")';
const IMAGE = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAAL0lEQVR4nGOQDLhDEjLf8owkxDBqwagFoxaMWjBqwagFoxYMFQsA18EsW6DgS1YAAAAASUVORK5CYII=', 'base64');
const WRITTEN = '2026-12-09T18:00:00Z';

async function publish(run, count, {status = 'running', pending = false, fault = null} = {}) {
  const jobs = {}, plan = {jobs: [], sweeps: pending ? [{length: null}] : []};
  for (let index = 1; index <= 5; index++) {
    const id = 'frame' + index;
    const relative = `outputs/paint/${id}.png`;
    const file = join(run, relative);
    plan.jobs.push({id, properties: {time: index}});
    if (index > count) continue;
    await mkdir(dirname(file), {recursive: true});
    try {
      await writeFile(file, IMAGE, {flag: 'wx'});
    } catch (error) {
      if (error.code !== 'EEXIST') throw error;
    }
    const output = {published: relative};
    if (index === 1) {
      output.metadata = relative + '.metadata.json';
      try {
        await writeFile(file + '.metadata.json', JSON.stringify({version: 'schemaxis.artifact-metadata/1',
          artifact: {file: id + '.png', sha256: createHash('sha256').update(IMAGE).digest('hex')},
          spatial: {state: 'known', frame: 'model', units: 'm', corners: [[10, 24, 30], [14, 24, 30], [14, 20, 30], [10, 20, 30]]}}),
        {flag: 'wx'});
      } catch (error) {
        if (error.code !== 'EEXIST') throw error;
      }
    }
    jobs[id] = {stage: 'paint', outputs: {frame: output}};
  }
  const part = join(run, 'run.json.part');
  await writeFile(part, JSON.stringify({version: 'schemaxis.run/1', status, written: WRITTEN, plan, jobs, fault}));
  await rename(part, join(run, 'run.json'));
}

async function launch(t, executable, input, root, label) {
  const env = {...process.env, XDG_STATE_HOME: join(root, 'state'), PYTHONNOUSERSITE: '1'};
  delete env.PYTHONPATH;
  delete env.PYTHONHOME;
  const server = spawn(executable, ['--no-browser', input], {cwd: root, env, stdio: ['ignore', 'pipe', 'inherit']});
  t.after(() => stopChild(server));
  const lines = createInterface({input: server.stdout});
  const url = await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(Error(`${label} did not announce its address`)), 15_000);
    server.once('error', reject);
    lines.once('close', () => reject(Error(`${label} closed before announcing its address`)));
    lines.on('line', line => {
      if (!line.startsWith(label + ': ')) return;
      clearTimeout(timer);
      resolve(line.slice(label.length + 2));
    });
    server.once('exit', () => clearTimeout(timer));
  });
  const browser = await launchBrowser({width: 1720, height: 1000});
  t.after(() => browser.close());
  await browser.navigate(url);
  return browser;
}

function explorer(browser, window = 'window') {
  const evaluate = body => browser.evaluate(`(async () => { const w = ${window}, d = w.document, a = w.artifactExplorer;
    ${body} })()`);
  const wait = (condition, description) => browser.wait(`(() => { const w = ${window}, d = w.document, a = w.artifactExplorer;
    return ${condition}; })()`, description);
  const count = value => wait(`a?.collection?.items.length === ${value} && !a.metaPending`, `${value} visible collection entries`);
  const status = text => wait(`d.querySelector('.run-state')?.textContent.includes(${JSON.stringify(text)})`, text);
  const inventory = () => evaluate(`return {
    all: a.collection.items.map(({name, path, id, root, url}) => ({name, path, id, root, url})),
    selected: [...a.selection], focus: a.focus, folder: a.state.folder,
    filters: [...a.state.filters].map(([key, values]) => [key, [...values]]),
    query: a.state.query, source: new URL(a.collection.items[0].url, w.location.href).pathname.split('/').at(-2)
  };`);
  return {evaluate, wait, count, status, inventory};
}

async function arrange(e) {
  await e.count(2);
  await e.evaluate(`
    a.set({recursive: true, view: 'files'});
    a.setSelection([a.collection.items[0].id], true);
    a.setFocus(a.collection.items[0].id);
    a.toggleFilter('output', JSON.stringify('frame'));
    a.set({query: 'frame'});
  `);
  return e.inventory();
}

async function retained(e, initial, size) {
  const current = await e.inventory();
  assert.equal(current.all.length, size);
  assert.deepEqual(current.all.slice(0, 2), initial.all);
  const {all, ...state} = current, {all: original, ...originalState} = initial;
  assert.deepEqual(state, originalState);
  assert.ok(all.every(item => item.path.includes('/outputs/paint/')));
  const response = await fetch(original[0].url.startsWith('/') ? new URL(original[0].url,
    await e.evaluate('return w.location.href;')) : original[0].url);
  assert.equal(response.status, 200);
  assert.deepEqual(Buffer.from(await response.arrayBuffer()), IMAGE);
}

async function witness(e, selector) {
  await e.evaluate(`const original = a.rebuildCollection.bind(a);
    w.refreshEvidence = {collection: a.collection, view: d.querySelector(${JSON.stringify(selector)}), rebuilt: 0};
    a.rebuildCollection = function countRebuilds() { w.refreshEvidence.rebuilt++; original(); };
  `);
}

async function deferred(e, interaction, selector) {
  assert.deepEqual(await e.evaluate(`return [a.collection === w.refreshEvidence.collection,
    d.querySelector(${JSON.stringify(selector)}) === w.refreshEvidence.view, Boolean(${interaction}),
    w.refreshEvidence.rebuilt];`), [true, true, true, 0]);
}

async function recent(e, label) {
  const row = `[...d.querySelectorAll('.welcome .recent-row')].find(button =>
    button.querySelector('strong')?.textContent === ${JSON.stringify(label)})`;
  await e.evaluate(`[...d.querySelectorAll('#topbar button')].find(button => button.textContent === 'Open').click();
    [...d.querySelectorAll('.menu button')].find(button => button.textContent === 'Close collection').click();`);
  await e.wait(`Boolean(${row})`, `${label} appears on the welcome screen`);
  await e.evaluate(`${row}.click();`);
}

test('installed standalone Explorer holds inventory during playback, then applies the latest snapshot once', {
  skip: !VIEWER, timeout: 60000,
}, async t => {
  const root = await mkdtemp(join(tmpdir(), 'explorer-refresh-'));
  t.after(() => rm(root, {recursive: true, force: true}));
  const run = join(root, 'run');
  const other = join(root, 'other');
  await publish(run, 2, {pending: true});
  await publish(other, 1);
  await mkdir(join(run, 'jobs'));
  await writeFile(join(run, 'jobs', 'private.txt'), 'working file');
  const browser = await launch(t, VIEWER, run, root, 'Artifact viewer');
  const e = explorer(browser);
  let initial = await arrange(e);
  const originalSource = initial.source;
  await e.status('1 sweep length not known yet');

  // Delay a genuine response from an observed run while the welcome screen opens another one.
  const registration = await e.evaluate(`const realFetch = w.fetch.bind(w);
    w.fetch = async function holdInventory(url, options) {
      const response = await realFetch(url, options);
      if (!w.releaseInventory && new URL(url).searchParams.get('id') === ${JSON.stringify(initial.source)}) {
        await new Promise(resolve => { w.releaseInventory = resolve; });
      }
      return response;
    };
    const opened = await realFetch(new URL('api/open', w.location.href), {method: 'POST',
      headers: {'Content-Type': 'application/json'}, body: JSON.stringify({paths: [${JSON.stringify(other)}]})});
    if (!opened.ok) throw Error('Could not register alternate run');
    await a.refreshRecent();
    return {opened: await opened.json(), recent: a.recent, hostAvailable: a.hostAvailable};
  `);
  assert.ok(registration.hostAvailable);
  assert.equal(registration.recent.find(row => row.label === 'other')?.id, registration.opened.id);
  assert.equal(registration.recent.find(row => row.label === 'run')?.id, originalSource);
  await e.wait('Boolean(w.releaseInventory)', 'old source observation in flight');
  await recent(e, 'other');
  await e.count(1);
  const changed = await e.inventory();
  assert.equal(changed.source, registration.opened.id);
  await e.evaluate('w.releaseInventory();');
  await delay(250);
  assert.deepEqual(await e.inventory(), changed);
  await recent(e, 'run');
  initial = await arrange(e);
  assert.equal(initial.all[0].name, 'frame1.png');
  assert.equal(initial.source, originalSource);

  await e.evaluate("a.setView('player');");
  await e.wait("d.querySelector('.transport .play')", 'player transport');
  await e.evaluate("d.querySelector('.transport .play').click();");
  await witness(e, '.player');
  await writeFile(join(run, 'run.json'), '{"version":"schemaxis.run/1",');
  await delay(2200);
  await e.status('1 sweep length not known yet');
  await deferred(e, 'a.view.timer', '.player');
  await publish(run, 3);
  await e.status('3 of 5 jobs finished');
  await deferred(e, 'a.view.timer', '.player');
  await publish(run, 4);
  await e.status('4 of 5 jobs finished');
  await deferred(e, 'a.view.timer', '.player');
  // Another reader advances the library between Explorer's two reads.
  const inventoryURL = await e.evaluate(`const liveFetch = w.fetch.bind(w);
    w.fetch = async function holdListing(url, options) {
      if (!w.releaseTerminalListing && new URL(url).pathname.endsWith('/api/library')) {
        await new Promise(resolve => { w.releaseTerminalListing = resolve; });
      }
      return liveFetch(url, options);
    };
    return new URL('api/inventory?id=' + ${JSON.stringify(initial.source)}, w.location.href).href;
  `);
  await e.wait('Boolean(w.releaseTerminalListing)', 'Explorer has read the pre-terminal inventory');
  await publish(run, 5, {status: 'failed', fault: {message: 'synthetic terminal fault'}});
  const terminal = await fetch(inventoryURL);
  assert.equal(terminal.status, 200);
  assert.equal((await terminal.json()).length, 6);
  await e.evaluate('w.releaseTerminalListing();');
  await e.status('synthetic terminal fault');
  await deferred(e, 'a.view.timer', '.player');
  await e.evaluate("d.querySelector('.transport .play').click();");
  await e.count(5);
  await retained(e, initial, 5);
  await delay(2200);
  assert.equal(await e.evaluate('return w.refreshEvidence.rebuilt;'), 1);
  assert.deepEqual(browser.exceptions, []);
  console.log('standalone: late source response discarded, same-time 3/4/5 observed during playback, one reconciliation on pause, stable file bytes');
});

test('installed Studio Runs opens the actual embedded Explorer and keeps its point pick across live updates', {
  skip: !STUDIO, timeout: 60000,
}, async t => {
  const root = await mkdtemp(join(tmpdir(), 'explorer-embedded-refresh-'));
  t.after(() => rm(root, {recursive: true, force: true}));
  const input = join(root, 'fixture.json');
  const run = join(root, 'runs', 'fixture-20261209T180000Z');
  await writeFile(input, await readFile(join(REPOSITORY, 'adaptors/reference/r3/template.json')));
  await publish(run, 2, {pending: true});
  const browser = await launch(t, STUDIO, input, root, 'Schemaxis Studio');
  await browser.wait('studio.windows.active()?.type === "editor"', 'Studio opened the starting workflow');
  await browser.clickButton('Panel', '.topbar');
  await browser.clickButton('Runs', '.panel');
  await browser.wait('document.querySelector(".run-results")', 'Synthetic run appears in the normal Runs panel');
  await browser.clickButton('Results', '.panel');
  const e = explorer(browser, `${FRAME}?.contentWindow`);
  await browser.wait(`Boolean(${FRAME}?.contentWindow.artifactExplorer)`, 'actual Studio frame');
  const initial = await arrange(e);
  await browser.evaluate("studio.windows.active().window.editor.revealPointer('/stages/0/document/nodes/1/options/origin')");
  await browser.clickButton('Edit in form', '.window:not([hidden]) .window-header');
  await browser.wait(`${PICK} && !${PICK}.disabled`, 'operation form ready to request a point');
  await browser.clickElement(PICK, 'Pick options.origin');
  await e.wait('a.spaceState.request && a.view?.renderer?.planes.length', 'host point request and pickable plane');
  await witness(e, 'canvas');
  await publish(run, 3);
  await e.status('3 of 5 jobs finished');
  await deferred(e, 'a.spaceState.request', 'canvas');
  await publish(run, 4);
  await e.status('4 of 5 jobs finished');
  await deferred(e, 'a.spaceState.request', 'canvas');

  await e.evaluate('a.view.canvas.focus();');
  await browser.key('Escape');
  await e.count(4);
  await retained(e, initial, 4);
  assert.equal(await e.evaluate('return w.refreshEvidence.rebuilt;'), 1);
  await browser.wait(`${PICK} && !${PICK}.disabled`, 'cancellation returned to Studio');
  await browser.clickElement(PICK, 'Pick options.origin again');
  await e.wait('a.spaceState.request && a.view?.renderer?.planes.length', 'second real point request');
  await publish(run, 5, {status: 'complete'});
  await e.status('Run complete');
  assert.equal(await e.evaluate('return a.collection.items.length;'), 4);
  const point = await browser.evaluate(`(() => {
    const frame = ${FRAME}, view = frame.contentWindow.artifactExplorer.view;
    const canvas = view.canvas.getBoundingClientRect(), outer = frame.getBoundingClientRect();
    const [x, y] = view.renderer.project([12, 22, 30]);
    return [outer.left + canvas.left + x, outer.top + canvas.top + y];
  })()`);
  await browser.click(...point);
  await browser.wait('document.querySelector(".operation-form-status")?.textContent === "Point added to the draft."',
    'actual pick applied to Studio draft');
  await e.count(5);
  await retained(e, initial, 5);
  assert.equal(await e.evaluate('return w.refreshEvidence.rebuilt;'), 2);
  assert.deepEqual(browser.exceptions, []);
  console.log('embedded: same-time 3/4 observed during pending Studio pick, cancellation reconciled 4 once, terminal 5 observed during next pick and applied after taking the point');
});
