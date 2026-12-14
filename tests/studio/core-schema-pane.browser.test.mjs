// Copyright (C) 2026 David L. F. Gaden.
// The generated schema view uses the current editor file and keeps native text state.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {mkdir, mkdtemp, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {dirname, join} from 'node:path';
import test from 'node:test';
import {launchBrowser, startStudio, stopChild} from './core-harness.mjs';

const ACTIVE = '.window:not([hidden])';
const PANE = `${ACTIVE} .schema-pane:not([hidden])`;
const JSON_VIEW = `${PANE} pre:not([hidden])`;
const WINDOW = 'studio.windows.active().window';
const EDITOR = `${WINDOW}.editor`;
const WORKFLOW = 'schemaxis.workflow/2';
const PARAVIEW = 'schemaxis/1';
const PARAMETERS = 'schemaxis.parameters/1';
const UNKNOWN = 'schemaxis.unknown/1';

function installedSchemas(executable) {
  const versions = [WORKFLOW, PARAVIEW, PARAMETERS, UNKNOWN];
  const script = 'import json, sys; from schemaxis_core import schema; print(json.dumps({v: schema(v) for v in sys.argv[1:]}))';
  return JSON.parse(execFileSync(join(dirname(executable), 'python'), ['-I', '-c', script, ...versions],
    {encoding: 'utf8'}));
}

async function open(browser, path) {
  await browser.evaluate(`studio.windows.open('editor', {path: ${JSON.stringify(path)}})`);
  await browser.wait(`studio.windows.active()?.window.path() === ${JSON.stringify(path)}
    && !${EDITOR}.textarea.readOnly`, `open ${path}`);
}

async function switchFile(browser, path) {
  await browser.clickElement(`[...document.querySelectorAll('.tabs [role=tab]')]
    .find(tab => tab.title.endsWith(${JSON.stringify(" — " + path)}))`, path);
  await browser.wait(`${WINDOW}.path() === ${JSON.stringify(path)}`, `switch to ${path}`);
}

async function expectSchema(browser, version, expected) {
  const suffix = expected ? ` · ${version}` : `for ${version}.`;
  await browser.wait(`document.querySelector('${PANE} [role=status]')?.textContent.endsWith(${JSON.stringify(suffix)})
    && Boolean(document.querySelector('${JSON_VIEW}')) === ${Boolean(expected)}`, `loaded schema for ${version}`);
  const result = await browser.evaluate(`document.querySelector('${JSON_VIEW}')?.textContent ?? null`);
  assert.deepEqual(result === null ? null : JSON.parse(result), expected);
}

function sourceState(browser) {
  return browser.evaluate(`(() => {
    const {value, selectionStart, selectionEnd, selectionDirection, scrollTop, scrollLeft} = ${EDITOR}.textarea;
    return {value, selectionStart, selectionEnd, selectionDirection, scrollTop, scrollLeft, dirty: ${WINDOW}.isDirty()};
  })()`);
}

test('installed schema view follows files and preserves source authoring state', {
  skip: !process.env.STUDIO_INSTALLED, timeout: 120000,
}, async (t) => {
  const executable = process.env.STUDIO_INSTALLED;
  const schemas = installedSchemas(executable);
  assert.deepEqual(Object.values(schemas).map((schema) => schema?.properties.version.const ?? null),
    [WORKFLOW, PARAVIEW, PARAMETERS, null]);
  const root = await mkdtemp(join(tmpdir(), 'studio-schema-pane-'));
  t.after(() => rm(root, {recursive: true, force: true}));
  const [workflow, lone, parameters, unknown] = ['workflow', 'lone', 'parameters', 'unknown'].map((name) => join(root, name + '.json'));
  const source = '{\n  "version": "schemaxis/1",\n  "nodes": [],\n  "description": "' + 'x'.repeat(240) + '"'
    + '\n'.repeat(95) + '}\n';
  await Promise.all([writeFile(workflow, JSON.stringify({version: WORKFLOW, stages: []})), writeFile(lone, source),
    writeFile(parameters, JSON.stringify({version: PARAMETERS})), writeFile(unknown, JSON.stringify({version: UNKNOWN}))]);
  const results = join(root, 'results');
  await mkdir(results);
  await writeFile(join(results, 'note.txt'), 'Existing output');
  const {server, url} = await startStudio({executable, cwd: root, env: {...process.env, PYTHONNOUSERSITE: '1'}});
  t.after(() => stopChild(server));
  const browser = await launchBrowser({width: 1200, height: 900});
  t.after(() => browser.close());
  const evidence = process.env.STUDIO_SCHEMA_EVIDENCE;
  if (evidence) await mkdir(evidence, {recursive: true});
  await browser.navigate(url);
  await browser.wait('Boolean(window.studio)', 'Studio starts');

  await browser.evaluate(`(() => {
    const realFetch = window.fetch;
    window.postRoutes = [];
    window.schemaRequests = [];
    window.fetch = async function holdWorkflowSchema(url, options) {
      const route = new URL(url, location.href).pathname.split('/api/').at(-1);
      if (options?.method === 'POST') window.postRoutes.push(route);
      const response = await realFetch(url, options);
      if (route === 'schema') {
        const {documentVersion} = JSON.parse(options.body);
        window.schemaRequests.push(documentVersion);
        if (documentVersion === '${WORKFLOW}') {
          await new Promise((resolve) => { window.releaseWorkflow = resolve; });
        }
      }
      return response;
    };
  })()`);

  await open(browser, parameters);
  await browser.clickButton('Schema', ACTIVE);
  await expectSchema(browser, PARAMETERS, schemas[PARAMETERS]);

  await open(browser, workflow);
  await browser.clickButton('Schema', ACTIVE);
  await browser.wait('Boolean(window.releaseWorkflow)', 'workflow response held');
  await browser.evaluate(`window.heldPane = document.querySelector('${PANE}'); true`);
  await switchFile(browser, parameters);
  await browser.evaluate('window.releaseWorkflow(); true');
  await expectSchema(browser, PARAMETERS, schemas[PARAMETERS]);
  await browser.evaluate(`new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))`);
  assert.equal(await browser.evaluate('window.heldPane.querySelector("pre").textContent'), '');
  await switchFile(browser, workflow);
  await expectSchema(browser, WORKFLOW, schemas[WORKFLOW]);
  assert.equal(await browser.evaluate(`window.schemaRequests.filter(v => v === '${WORKFLOW}').length`), 1);
  console.log('Workflow and parameter views match installed schemas. A late workflow reply left the active parameter view intact.');

  await open(browser, unknown);
  await browser.clickButton('Schema', ACTIVE);
  await browser.wait(`document.querySelector('${PANE} [role=status]')?.textContent ===
    'No generated schema is available for ${UNKNOWN}.'`, 'unknown schema notice');
  await expectSchema(browser, UNKNOWN, null);
  await open(browser, lone);

  const offset = source.indexOf('x'.repeat(10)) + 120;
  await browser.evaluate(`${EDITOR}.revealOffset(${offset}); true`);
  await browser.type('draft');
  const draft = source.slice(0, offset) + 'draft' + source.slice(offset);
  assert.equal((await sourceState(browser)).value, draft);
  await browser.evaluate(`(() => {
    const input = ${EDITOR}.textarea;
    input.setSelectionRange(${offset - 2}, ${offset + 4}, 'backward');
    input.scrollLeft = 330;
    input.scrollTop = 190;
  })()`);
  const before = await sourceState(browser);
  assert.deepEqual({...before, value: undefined}, {value: undefined, selectionStart: offset - 2,
    selectionEnd: offset + 4, selectionDirection: 'backward', scrollTop: 190, scrollLeft: 330, dirty: true});
  await browser.clickButton('Schema', ACTIVE);
  await expectSchema(browser, PARAVIEW, schemas[PARAVIEW]);
  await browser.clickButton('Source', ACTIVE);
  assert.deepEqual(await sourceState(browser), before);
  await browser.key('z', {modifiers: 2});
  assert.equal((await sourceState(browser)).value, source);
  assert.equal((await sourceState(browser)).dirty, false);
  await browser.key('z', {modifiers: 10});
  assert.equal((await sourceState(browser)).value, draft);
  assert.equal((await sourceState(browser)).dirty, true);
  console.log('Lone ParaView schema matches installed schema. Source bytes, backward selection, X/Y scroll, dirty state and native Undo/Redo survived.');

  const result = await browser.evaluate(`fetch('api/viewer', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({folder: ${JSON.stringify(results)}})
  }).then(response => response.json())`);
  assert.ok(result.id);
  await browser.evaluate(`${WINDOW}.showResults(${JSON.stringify(result.id)}); true`);
  for (const layout of ['Side by side', 'Stacked']) {
    await browser.clickButton(layout, ACTIVE);
    await browser.clickElement(`document.querySelector('${ACTIVE} .wb-split-divider')`, 'split divider');
    await browser.key('Home');
    await browser.clickButton('Schema', ACTIVE);
    await expectSchema(browser, PARAVIEW, schemas[PARAVIEW]);
    assert.equal(await browser.evaluate(`(() => {
      const pane = document.querySelector('${PANE}');
      const json = document.querySelector('${JSON_VIEW}');
      const box = pane.getBoundingClientRect();
      const raw = json.getBoundingClientRect();
      return box.width > 160 && raw.height > 30 && raw.right <= box.right
        && json.scrollHeight > json.clientHeight && json.scrollWidth > json.clientWidth;
    })()`), true, layout);
    if (evidence) await browser.screenshot(join(evidence, layout.toLowerCase().replaceAll(' ', '-') + '.png'));
    await browser.clickButton('Source', ACTIVE);
    assert.equal((await sourceState(browser)).value, draft);
  }
  assert.deepEqual(await browser.evaluate('window.schemaRequests'), [PARAMETERS, WORKFLOW, UNKNOWN, PARAVIEW]);
  const routes = await browser.evaluate('window.postRoutes');
  assert.ok(routes.every((route) => ['open', 'schema', 'viewer', 'runs'].includes(route)), routes.join(', '));
  assert.deepEqual(browser.exceptions, []);
  console.log('Both narrow splits keep horizontally and vertically scrollable schema JSON. Observed POST routes:', [...new Set(routes)].join(', '));
});
