// Copyright (C) 2026 David L. F. Gaden.
// Install Studio and C6, then exercise the real disk-only route without ParaView.
import assert from 'node:assert/strict';
import {mkdir, mkdtemp, readFile, readdir, rm, stat, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import test from 'node:test';

import {launchBrowser, startStudio, stopChild} from './core-harness.mjs';

const PANEL = '.window:not([hidden]) .live-bounds:not([hidden])';
const editor = 'studio.windows.active().window.editor';
const output = `document.querySelector('${PANEL} .live-stored-output')`;
const evidence = process.env.STUDIO_INSPECT_EVIDENCE;
const source = process.env.STUDIO_INSPECT_TEMPLATE;
const casePath = process.env.STUDIO_INSPECT_CASE;

function fitsEditor(layout, minimumEditorHeight) {
  return `(() => {
    const panel = document.querySelector('${PANEL}');
    const textarea = panel.parentElement.querySelector('textarea');
    return panel.closest('.wb-content').dataset.inputLayout === ${JSON.stringify(layout)}
      && panel.scrollWidth <= panel.clientWidth + 1 && panel.scrollHeight > panel.clientHeight
      && textarea.getBoundingClientRect().height >= ${minimumEditorHeight}
      && textarea.clientHeight >= parseFloat(getComputedStyle(textarea).lineHeight);
  })()`;
}

async function open(browser, path) {
  await browser.evaluate(`studio.windows.open('editor', {path: ${JSON.stringify(path)}})`);
  await browser.wait(`${editor}.getValue().length > 0`, 'open document text');
  await browser.clickButton('Live Data');
  await browser.wait(`[...document.querySelectorAll('${PANEL} button')]
    .some(button => button.textContent === 'Inspect files' && !button.disabled)`, 'enabled inspection');
}

async function choose(browser, label, value) {
  await browser.evaluate(`(() => {
    const control = [...document.querySelectorAll('${PANEL} label')]
      .find(label => label.firstChild.textContent === ${JSON.stringify(label)}).lastElementChild;
    control.value = ${JSON.stringify(value)};
    control.dispatchEvent(new Event(control.tagName === 'SELECT' ? 'change' : 'input', {bubbles: true}));
  })()`);
}

async function inspect(browser, summary) {
  await browser.clickButton('Inspect files', PANEL);
  await browser.wait(`${output}.textContent.includes(${JSON.stringify(summary)})`, summary, 4000)
    .catch(async (error) => {
      const observed = await browser.evaluate(`({
        text: document.querySelector('${PANEL}').innerText,
        requests: window.inspectionRequests, lastReply: window.lastInspectionReply,
      })`);
      throw new Error(`${error.message}: ${JSON.stringify(observed)}`, {cause: error});
    });
  return browser.evaluate(`${output}.innerText`);
}

async function tree(root) {
  const entries = (await readdir(root, {recursive: true})).sort();
  return Promise.all(entries.map(async (name) => {
    const path = join(root, name);
    const info = await stat(path);
    return info.isFile() ? [name, await readFile(path, 'utf8'), info.mtimeMs] : [name, info.mtimeMs];
  }));
}

test('installed Studio explicitly inspects stored reader samples, with no native application or writes', {
  skip: !process.env.STUDIO_INSTALLED || !source || !casePath, timeout: 90000,
}, async () => {
  if (evidence) await mkdir(evidence, {recursive: true});
  const root = await mkdtemp(join(evidence || tmpdir(), 'studio-inspect-'));
  const inputs = join(root, 'inputs');
  const path = join(inputs, 'r3.json');
  const partial = join(inputs, 'partial.json');
  const empty = join(inputs, 'empty.json');
  const log = join(root, 'launch.log');
  const sentinel = join(root, 'pvpython');
  const authored = JSON.parse(await readFile(source, 'utf8'));
  const draft = structuredClone(authored);
  draft.definitions.case = casePath;
  draft.settings.time = 0.7;
  await mkdir(join(inputs, 'partial', 'processor0', '1'), {recursive: true});
  await mkdir(join(inputs, 'partial', 'processor1', '1'), {recursive: true});
  await mkdir(join(inputs, 'empty'));
  function standalone(file) {
    return JSON.stringify({version: 'schemaxis/1', nodes: [
      {id: 'case', filter: 'readOpenFOAM', options: {file}},
    ]});
  }
  await Promise.all([
    writeFile(path, JSON.stringify(authored)),
    writeFile(partial, standalone('partial/case.foam')),
    writeFile(empty, standalone('empty/case.foam')),
    writeFile(join(inputs, 'partial', 'case.foam'), ''),
    writeFile(join(inputs, 'empty', 'case.foam'), ''),
    writeFile(join(inputs, 'partial', 'processor0', '1', 'p'),
      'FoamFile { version 2.0; format ascii; class volScalarField; object p; }'),
    writeFile(join(inputs, 'partial', 'processor1', '1', 'p'), 'FoamFile { class malformed'),
    ...[0, 1].map((part) => writeFile(join(inputs, 'partial', `processor${part}`, '1', 'U'),
      'FoamFile { version 2.0; format ascii; class volVectorField; object U; }')),
    writeFile(log, ''),
    writeFile(sentinel, '#!/bin/sh\nprintf "%s\\n" "$*" >> "$LIVE_PID_LOG"\nexit 99\n', {mode: 0o755}),
  ]);
  const before = await tree(inputs);
  const {server, url, errors} = await startStudio({executable: process.env.STUDIO_INSTALLED, cwd: root,
    env: {...process.env, SCHEMAXIS_PARAVIEW: sentinel, LIVE_PID_LOG: log}});
  const browser = await launchBrowser({width: 1000, height: 900});
  try {
    await browser.navigate(url);
    await browser.wait('Boolean(window.studio)', 'Studio starts');
    await browser.evaluate(`(() => {
      window.inspectionRequests = [];
      const post = studio.api.post.bind(studio.api);
      studio.api.post = async (path, body) => {
        if (path.startsWith('/api/live/')) window.inspectionRequests.push([path, body.time]);
        const reply = await post(path, body);
        if (path === '/api/live/nodes') window.lastDiscoveredDraft = body.text;
        if (path === '/api/live/inspect') window.lastInspectionReply = reply.problem || reply.result?.coverage;
        if (path === '/api/live/inspect' && window.holdInspection) {
          window.holdInspection = false;
          return new Promise(resolve => { window.deliverInspection = () => resolve(reply); });
        }
        return reply;
      };
    })()`);
    await open(browser, path);
    await browser.evaluate(`${editor}.setValue(${JSON.stringify(JSON.stringify(draft))})`);
    await browser.wait(`window.lastDiscoveredDraft === ${JSON.stringify(JSON.stringify(draft))}
      && [...document.querySelectorAll('${PANEL} button')]
      .some(button => button.textContent === 'Inspect files' && !button.disabled)`, 'draft nodes refreshed');
    assert.deepEqual(await browser.evaluate("inspectionRequests.filter(([path]) => path !== '/api/live/nodes')"), []);
    const latest = await inspect(browser, 'Stored sample 1 · 12 partitions · complete coverage');
    assert.match(latest, /\bU · volVectorField\b/);
    assert.match(latest, /\bp · volScalarField\b/);
    assert.equal(await browser.evaluate(`${output}.querySelectorAll('li').length`), 44);
    assert.deepEqual(await browser.evaluate(`Array.from([...document.querySelectorAll('${PANEL} select')].at(-1).options,
      option => option.textContent)`), ['Latest', '0.6', '0.8', '1']);
    await choose(browser, 'Stored sample', '0.6');
    assert.deepEqual(await browser.evaluate("inspectionRequests.filter(([path]) => path === '/api/live/inspect')"),
      [['/api/live/inspect', null]]);
    assert.equal(await browser.evaluate(`${output}.innerText`), latest);
    const earlier = await inspect(browser, 'Stored sample 0.6 · 12 partitions · complete coverage');
    assert.equal(await browser.evaluate(`${output}.querySelectorAll('li').length`), 41);

    for (const [label, layout] of [['Side by side', 'side-by-side'], ['Stacked', 'stacked']]) {
      await browser.clickButton(label);
      await browser.wait(fitsEditor(layout, 80), `${layout} inspection fits with editable source`, 4000);
      if (evidence) await browser.screenshot(join(root, `${layout}.png`));
    }
    await browser.evaluate(`(() => {
      const split = document.querySelector('${PANEL}').closest('.wb-content');
      split.querySelector('[role=separator]').dispatchEvent(new KeyboardEvent('keydown', {key: 'Home', bubbles: true}));
    })()`);
    await browser.wait(fitsEditor('stacked', 30), 'stacked inspection fits at the smallest editor share', 4000);
    if (evidence) await browser.screenshot(join(root, 'stacked-minimum.png'));
    const minimum = await browser.evaluate(`(() => {
      const panel = document.querySelector('${PANEL}');
      const source = panel.parentElement.querySelector('textarea');
      return {panelHeight: panel.clientHeight, panelScrollHeight: panel.scrollHeight,
        sourceHeight: source.getBoundingClientRect().height, sourceClientHeight: source.clientHeight,
        sourceLineHeight: getComputedStyle(source).lineHeight};
    })()`);
    console.log(JSON.stringify({minimumStacked: minimum}));

    await browser.evaluate('window.holdInspection = true');
    await browser.clickButton('Inspect files', PANEL);
    await browser.wait('Boolean(window.deliverInspection)', 'real dry response held');
    await choose(browser, 'Stored sample', '0.8');
    const changed = await inspect(browser, 'Stored sample 0.8 · 12 partitions · complete coverage');
    await browser.evaluate('window.deliverInspection(); true');
    assert.equal(await browser.evaluate(`${output}.innerText`), changed);
    await browser.evaluate('window.holdInspection = true; window.deliverInspection = null');
    await browser.clickButton('Inspect files', PANEL);
    await browser.wait('Boolean(window.deliverInspection)', 'second real dry response held');
    await open(browser, partial);
    const partly = await inspect(browser, 'Stored sample 1 · 2 partitions · partial coverage');
    assert.match(partly, /Unreadable or ambiguous entries/);
    assert.match(partly, /Field header declarations/);
    assert.match(partly, /\bU · volVectorField\b/);
    await browser.evaluate('window.deliverInspection(); true');
    assert.equal(await browser.evaluate(`${output}.innerText`), partly);
    if (evidence) await browser.screenshot(join(root, 'partial.png'));

    await open(browser, empty);
    const unavailable = await inspect(browser, 'Coverage: unavailable. No stored sample.');
    assert.match(unavailable, /No stored times were found/);
    await choose(browser, 'State (optional, zero-based)', '0');
    assert.equal(await browser.evaluate(`${output}.textContent`), '');
    assert.deepEqual(await browser.evaluate("inspectionRequests.filter(([path]) => path !== '/api/live/nodes')"), [
      ['/api/live/inspect', null], ['/api/live/inspect', 0.6], ['/api/live/inspect', 0.6],
      ['/api/live/inspect', 0.8], ['/api/live/inspect', 0.8], ['/api/live/inspect', null], ['/api/live/inspect', null],
    ]);
    assert.deepEqual(await tree(inputs), before);
    assert.deepEqual((await readdir(root)).filter((name) => !name.endsWith('.png')).sort(),
      ['inputs', 'launch.log', 'pvpython']);
    assert.equal(await readFile(log, 'utf8'), '');
    assert.deepEqual(errors, []);
    assert.deepEqual(browser.exceptions, []);
    console.log(JSON.stringify({latest: latest.split('\n')[0], earlier: earlier.split('\n')[0],
      partial: partly.split('\n')[0], unavailable: unavailable.split('\n')[0]}));
  } finally {
    await browser.close();
    await stopChild(server);
    if (!evidence) await rm(root, {recursive: true, force: true});
  }
});
