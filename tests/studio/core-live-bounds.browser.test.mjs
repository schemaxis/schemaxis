// Copyright (C) 2026 David L. F. Gaden.
// Exercise browser ownership with installed Studio and real ParaView bounds.
import assert from 'node:assert/strict';
import {access, mkdir, mkdtemp, readFile, readdir, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import test from 'node:test';

import {delay, launchBrowser, startStudio, stopChild} from './core-harness.mjs';

const PANEL = '.window:not([hidden]) .live-bounds:not([hidden])';
const status = `document.querySelector('${PANEL} [role="status"]')?.textContent`;
const values = `Object.fromEntries([...document.querySelectorAll('${PANEL} dt')]
  .map(term => [term.textContent, term.nextElementSibling.textContent]))`;
const edit = 'studio.windows.active().window.editor';
const pvpython = process.env.STUDIO_LIVE_PV;
const evidence = process.env.STUDIO_LIVE_EVIDENCE;

function tetrahedron(scale) {
  return `<?xml version="1.0"?>
<VTKFile type="UnstructuredGrid" version="1.0" byte_order="LittleEndian">
 <UnstructuredGrid><Piece NumberOfPoints="4" NumberOfCells="1">
  <Points><DataArray type="Float64" NumberOfComponents="3" format="ascii">
   0 0 0 ${scale} 0 0 0 ${scale} 0 0 0 ${scale}
  </DataArray></Points>
  <Cells>
   <DataArray type="Int32" Name="connectivity" format="ascii">0 1 2 3</DataArray>
   <DataArray type="Int32" Name="offsets" format="ascii">4</DataArray>
   <DataArray type="UInt8" Name="types" format="ascii">10</DataArray>
  </Cells>
 </Piece></UnstructuredGrid>
</VTKFile>
`;
}

function template(time) {
  return {version: 'schemaxis.workflow/2', stages: [{id: 'view', document: {
    version: 'schemaxis/1', ...(time === undefined ? {} : {time}), nodes: [
      {id: 'reader', filter: 'readUnstructuredGrid', options: {files: ['mesh.vtu']}},
      {id: 'skin', filter: 'surface', inputs: {input: 'reader'}},
    ], exports: [{id: 'table', format: 'csv', input: 'skin'}],
  }}]};
}

async function open(browser, path) {
  await browser.evaluate(`studio.windows.open('editor', {path: ${JSON.stringify(path)}})`);
  await browser.wait(`${edit}.getValue().length > 0`, 'document text is open');
}

async function select(browser, label, value) {
  await browser.evaluate(`(() => {
    const control = [...document.querySelectorAll('${PANEL} label')]
      .find(label => label.firstChild.textContent === ${JSON.stringify(label)}).lastElementChild;
    control.value = ${JSON.stringify(value)};
    control.dispatchEvent(new Event(control.tagName === 'SELECT' ? 'change' : 'input', {bubbles: true}));
  })()`);
}

async function waitForBounds(browser, button, scale) {
  await browser.wait(`[...document.querySelectorAll('${PANEL} button')].some(
    button => button.textContent === ${JSON.stringify(button)} && !button.disabled)`, `enabled ${button}`);
  await browser.clickButton(button, PANEL);
  await browser.wait(`${values}['Maximum (x, y, z)'] === '[${scale},${scale},${scale}]'`, 'expected exact bounds');
  return browser.evaluate(values);
}

async function launches(log) {
  return (await readFile(log, 'utf8')).trim().split(/\s+/).filter(Boolean).map(Number);
}

async function stopped(pid) {
  const deadline = Date.now() + 8000;
  while (Date.now() < deadline) {
    if (!(await exists(`/proc/${pid}`))) return;
    await delay(50);
  }
  assert.fail(`ParaView ${pid} is still present`);
}

async function exists(path) {
  try {
    await access(path);
    return true;
  } catch (error) {
    if (error.code === 'ENOENT') return false;
    throw error;
  }
}

test('installed Studio discovers dry nodes and owns one real, explicit bounds worker', {
  skip: !process.env.STUDIO_INSTALLED || !pvpython, timeout: 150000,
}, async () => {
  if (evidence) await mkdir(evidence, {recursive: true});
  const root = await mkdtemp(join(evidence || tmpdir(), 'schemaxis-live-'));
  const inputs = join(root, 'inputs');
  const other = join(root, 'other');
  await Promise.all([mkdir(inputs), mkdir(other)]);
  const path = join(inputs, 'geometry.json');
  const pending = join(inputs, 'pending.json');
  const unsupported = join(inputs, 'command.json');
  const prior = join(inputs, 'prior.json');
  const sweep = join(inputs, 'sweep.json');
  const second = join(other, 'second.json');
  const log = join(root, 'pvpython-pids.log');
  const probes = join(root, 'pvpython-probes.log');
  const launcher = join(root, 'pvpython');
  const mesh = join(inputs, 'mesh.vtu');
  const afterOutput = template();
  afterOutput.stages.unshift({id: 'before', document: {
    version: 'schemaxis.command/1', command: ['false'],
    outputs: {mesh: {path: 'mesh.vtu', type: {meaning: 'mesh', encoding: 'vtu'}}},
  }});
  afterOutput.stages[1].document.nodes[0].options.files = [{$artifact: 'before', name: 'mesh'}];
  const swept = template({$analytic: {type: 'values', values: [0, 1]}});
  await Promise.all([
    writeFile(prior, JSON.stringify(afterOutput)), writeFile(sweep, JSON.stringify(swept)),
    writeFile(mesh, tetrahedron(1)), writeFile(join(other, 'mesh.vtu'), tetrahedron(3)),
    writeFile(path, JSON.stringify(template(1))), writeFile(second, JSON.stringify(template(0))),
    writeFile(pending, JSON.stringify(template('all'))), writeFile(log, ''),
    writeFile(unsupported, JSON.stringify({version: 'schemaxis.command/1', command: ['false']})),
    writeFile(probes, ''),
    writeFile(launcher, '#!/bin/sh\nlog="$LIVE_PID_LOG"\ncase "$2" in */identify.py) log="$LIVE_PROBES" ;; esac\n'
      + 'printf "%d\\n" "$$" >> "$log"\nexec "$STUDIO_LIVE_PV" "$@"\n',
      {mode: 0o755}),
  ]);
  const {server, url, errors} = await startStudio({executable: process.env.STUDIO_INSTALLED, cwd: root,
    env: {...process.env, SCHEMAXIS_PARAVIEW: launcher, LIVE_PID_LOG: log, LIVE_PROBES: probes}});
  const browser = await launchBrowser({width: 1440, height: 960});
  try {
    await browser.navigate(url);
    await browser.wait('Boolean(window.studio)', 'Studio starts');
    await open(browser, pending);
    await browser.clickButton('Live Data');
    await browser.wait(`document.querySelector('${PANEL} select:last-child option[value="skin"]') !== null`,
      'declared nodes are available');
    assert.deepEqual(await launches(log), []);
    await browser.clickButton('Load bounds', PANEL);
    await browser.wait(`${status}?.includes('LIVE_DATA_PENDING')`, 'time pending fault');
    await open(browser, sweep);
    await browser.clickButton('Live Data');
    await browser.wait(`document.querySelector('${PANEL} select option[value="skin"]') !== null`, 'swept nodes');
    await browser.clickButton('Load bounds', PANEL);
    await browser.wait(`${status}?.includes('LIVE_DATA_PENDING') && ${status}.includes('workflow state')`,
      'sweep pending fault');
    await open(browser, prior);
    await browser.clickButton('Live Data');
    await browser.wait(`${status}?.includes('LIVE_DATA_UNSUPPORTED')`, 'command has no bounds');
    await select(browser, 'Stage', 'view');
    await browser.wait(`document.querySelector('${PANEL} select option[value="skin"]') !== null`, 'dependent nodes');
    await browser.clickButton('Load bounds', PANEL);
    await browser.wait(`${status}?.includes('LIVE_DATA_PENDING') && ${status}.includes('prior output')`,
      'prior-output pending fault');
    await open(browser, unsupported);
    await browser.clickButton('Live Data');
    await browser.wait(`${status}?.includes('LIVE_DATA_UNSUPPORTED')`, 'unsupported stage fault');
    assert.deepEqual(await launches(log), []);
    assert.deepEqual(await launches(probes), []);
    if (evidence) await browser.screenshot(join(root, 'unsupported.png'));

    await open(browser, path);
    await browser.clickButton('Save');
    await browser.clickButton('Check');
    await browser.evaluate(`${edit}.setValue(${JSON.stringify(JSON.stringify(template(0)))}, {preserveUndo: true})`);
    // Let a user choose the optional state while the real dry reply is in transit.
    await browser.evaluate(`(() => {
      const post = studio.api.post;
      studio.api.post = async function(path, body) {
        const reply = await post.call(this, path, body);
        if (path !== '/api/live/nodes') return reply;
        this.post = post;
        return new Promise(resolve => { window.deliverDryNodes = () => resolve(reply); });
      };
    })()`);
    await browser.clickButton('Live Data');
    await browser.wait('Boolean(window.deliverDryNodes)', 'real dry node reply held');
    await select(browser, 'State (optional, zero-based)', '0');
    await browser.evaluate('window.deliverDryNodes(); true');
    await browser.wait(`document.querySelector('${PANEL} select option[value="skin"]') !== null
      && !document.querySelector('${PANEL} button').disabled`, 'dry discovery completes after State input', 4000);
    assert.equal(await browser.evaluate(`document.querySelector('${PANEL} input').value`), '0');
    await select(browser, 'Node', 'skin');
    assert.deepEqual(await launches(log), []);
    assert.equal((await launches(probes)).length, 1);
    const first = await waitForBounds(browser, 'Load bounds', 1);
    assert.equal(first.Stage, 'view');
    assert.equal(first.Node, 'skin');
    assert.equal(first['State (zero-based)'], '0');
    assert.equal(first['Requested pipeline time'], '0');
    assert.equal(first['Minimum (x, y, z)'], '[0,0,0]');
    assert.equal(first['Nodes built'], 'reader, skin');
    assert.match(first['Worker resident memory'], /^[1-9][\d,.]+ bytes$/);
    assert.ok(first['Measured at']);
    const firstPids = await launches(log);
    assert.equal(firstPids.length, 1);
    assert.equal(await exists(`/proc/${firstPids[0]}`), true);
    assert.equal((await waitForBounds(browser, 'Refresh bounds', 1))['Nodes built'], 'None');
    await writeFile(mesh, tetrahedron(2));
    assert.equal((await waitForBounds(browser, 'Refresh bounds', 2))['Nodes built'], 'reader, skin');
    assert.deepEqual(await launches(log), firstPids);
    if (evidence) await browser.screenshot(join(root, 'bounds.png'));

    // Hold the genuine response after the server has measured it. Then move to a different tab and base.
    await browser.evaluate(`(() => {
      const post = studio.api.post.bind(studio.api);
      studio.api.post = async (path, body) => {
        const reply = await post(path, body);
        if (path === '/api/live/bounds' && !window.finishOldReply) {
          return new Promise(resolve => { window.finishOldReply = () => resolve(reply); });
        }
        return reply;
      };
    })()`);
    await browser.clickButton('Refresh bounds', PANEL);
    await browser.wait('Boolean(window.finishOldReply)', 'real earlier bounds held in transit');
    await open(browser, second);
    await stopped(firstPids[0]);
    await browser.clickButton('Live Data');
    await browser.wait(`document.querySelector('${PANEL} select option[value="skin"]') !== null`, 'second tab nodes');
    await waitForBounds(browser, 'Load bounds', 3);
    const secondPids = await launches(log);
    assert.equal(secondPids.length, 2);
    await browser.evaluate('window.finishOldReply(); true');
    assert.equal((await browser.evaluate(values))['Maximum (x, y, z)'], '[3,3,3]');

    // Deliver the old release after the replacement's bounds, in the same stage.
    await browser.evaluate(`(() => {
      const post = studio.api.post.bind(studio.api);
      studio.api.post = (path, body) => {
        if (path !== '/api/live/release' || window.sendOldRelease) return post(path, body);
        return new Promise(resolve => { window.sendOldRelease = () => resolve(post(path, body)); });
      };
    })()`);
    await select(browser, 'Node', 'skin');
    const selected = await waitForBounds(browser, 'Load bounds', 3);
    assert.equal(selected['Nodes built'], 'reader, skin');
    const selectedPids = await launches(log);
    assert.equal(selectedPids.length, 3);
    await stopped(secondPids[1]);
    await browser.evaluate(`window.sendOldRelease(); true`);
    assert.equal((await waitForBounds(browser, 'Refresh bounds', 3))['Nodes built'], 'None');
    assert.deepEqual(await launches(log), selectedPids);

    // Deliver an old native refresh after its owner released and loaded a replacement.
    await browser.evaluate(`(() => {
      const post = studio.api.post.bind(studio.api);
      studio.api.post = (path, body) => {
        if (path !== '/api/live/bounds' || window.sendOldLoad) return post(path, body);
        return new Promise(resolve => {
          window.sendOldLoad = () => resolve(post(path, body).then(reply => {
            window.delayedLoadFault = reply.problem?.code;
            return reply;
          }));
        });
      };
    })()`);
    await browser.clickButton('Refresh bounds', PANEL);
    await browser.wait('Boolean(window.sendOldLoad)', 'older refresh held before HTTP');
    await browser.clickButton('Release', PANEL);
    await stopped(selectedPids[2]);
    await waitForBounds(browser, 'Load bounds', 3);
    const fourthPids = await launches(log);
    assert.equal(fourthPids.length, 4);
    await browser.evaluate(`window.sendOldLoad(); true`);
    await browser.wait(`window.delayedLoadFault === 'LIVE_DATA_STALE'`, 'server rejects reordered refresh');
    assert.equal((await waitForBounds(browser, 'Refresh bounds', 3))['Nodes built'], 'None');
    assert.deepEqual(await launches(log), fourthPids);
    await browser.clickElement(`document.querySelector('.tab[aria-selected="true"] .tab-close')`, 'close active tab');
    await stopped(fourthPids[3]);

    await open(browser, path);
    await browser.wait(`document.querySelector('${PANEL} select option[value="skin"]') !== null`, 'reactivated first tab');
    assert.deepEqual(await browser.evaluate(values), {});
    await waitForBounds(browser, 'Load bounds', 2);
    const fifthPids = await launches(log);
    assert.equal(fifthPids.length, 5);
    await stopChild(server, 10000);
    assert.equal(server.exitCode, 0);
    await stopped(fifthPids[4]);
    const probePids = await launches(probes);
    assert.equal(probePids.length, 1 + fifthPids.length);
    for (const pid of probePids) await stopped(pid);
    assert.deepEqual((await readdir(inputs)).sort(), ['command.json', 'geometry.json', 'mesh.vtu', 'pending.json', 'prior.json', 'sweep.json']);
    assert.deepEqual((await readdir(other)).sort(), ['mesh.vtu', 'second.json']);
    assert.deepEqual(errors, []);
    assert.deepEqual(browser.exceptions, []);
    console.log(JSON.stringify({first, selected, workerPids: fifthPids, released: fifthPids.length}));
  } finally {
    await browser.close();
    await stopChild(server, 10000);
    if (!evidence) await rm(root, {recursive: true, force: true});
  }
});
