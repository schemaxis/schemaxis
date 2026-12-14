// Copyright (C) 2026 David L. F. Gaden.
// Browser acceptance against Studio, core, public adaptors and the fixture installed as wheels.

import assert from 'node:assert/strict';
import {mkdir, mkdtemp, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import test from 'node:test';

import {launchBrowser, startStudio, stopChild} from './core-harness.mjs';

const ACTIVE = '.window:not([hidden])';
const COVER = 'document.querySelector(\'.operation-search\')';
const SEARCH = `${COVER}?.querySelector('[aria-label="Search operations"]')`;
const SCOPE = `${COVER}?.querySelector('select')`;
const LIST = `${COVER}?.querySelector('.operation-results')`;
const HELP = `document.querySelector('${ACTIVE} .operation-help:not([hidden]) .operation-help-body')`;
const APP = 'studio.windows.active().window.editor';
const PARA = 'schemaxis/1';
const TEST = 'schemaxis.studio-fixture/1';
const CRINKLE = 'Keep whole cells that the plane cuts.';
const ORIGIN_MISTAKE = 'A plane that misses the input produces an empty slice.';
const TRIANGULATE_MISTAKE = 'With crinkle enabled, the intersected cells remain whole.';
const SLICE_DOCS = 'https://docs.paraview.org/en/v5.13.3/UsersGuide/filteringData.html#slice';
const FIXTURE = 'Select the direction of rotation.';
const picture = process.env.STUDIO_OPERATION_SCREENSHOTS;

const view = {
  version: PARA,
  nodes: [
    {id: 'source', filter: 'wavelet'},
    {id: 'cut', filter: 'slice', inputs: {input: 'source'},
      options: {origin: [0, 0, 0], normal: [0, 0, 1], crinkle: 'invalid', triangulate: true}},
    {id: 'sum', filter: 'integrate', inputs: {input: 'cut'}},
  ],
  scenes: [{id: 'view', geometry: ['cut'], legend: true}],
};
const fixture = {
  version: TEST,
  commands: [{id: 'turntable', operation: 'turn', options: {direction: 'left'}}],
};
const template = {
  version: 'schemaxis.workflow/2',
  stages: [{id: 'view', document: view}, {id: 'fixture', document: fixture}],
};

function anyTextAt(selector, match) {
  return `(${selector})?.textContent.includes(${JSON.stringify(match)})`;
}

async function snapshot(browser, name) {
  if (picture) await browser.screenshot(join(picture, `${name}.png`));
}

async function open(browser, path) {
  await browser.evaluate(`studio.windows.open('editor', {path: ${JSON.stringify(path)}})`);
  await browser.wait(`studio.windows.active()?.window.path() === ${JSON.stringify(path)}
    && ${APP}.getValue().length > 0`, `open ${path}`);
}

async function caret(browser, value) {
  const pointer = await browser.evaluate(`(() => {
    const editor = ${APP};
    const offset = editor.getValue().indexOf(${JSON.stringify(value)});
    if (offset < 0) throw Error('Text missing from fixture');
    editor.revealOffset(offset + 2);
    return editor.getCursor().pointer;
  })()`);
  assert.ok(pointer, value);
  return pointer;
}

async function press(browser, label) {
  await browser.clickButton(label, `${ACTIVE} .window-header`);
}

async function find(browser, query, wanted) {
  await browser.evaluate(`${SEARCH}.focus(); ${SEARCH}.select();`);
  await browser.type(query);
  await browser.wait(anyTextAt(LIST, wanted), `${query} finds ${wanted}`);
  return browser.evaluate(`Array.from(${LIST}.querySelectorAll('strong'), (item) => item.textContent)`);
}

async function card(browser, phrase) {
  await browser.wait(anyTextAt(HELP, phrase), `operation help shows ${phrase}`);
  return browser.evaluate(`${HELP}.textContent`);
}

async function optionNames(browser) {
  return browser.evaluate(`Array.from(${HELP}.querySelectorAll('.operation-option > strong'), item => item.textContent)`);
}

async function advice(browser) {
  return browser.evaluate(`Array.from(${HELP}.querySelectorAll('li'), item => item.textContent)`);
}

async function documentation(browser) {
  return browser.evaluate(`Array.from(${HELP}.querySelectorAll('a'), anchor =>
    [anchor.textContent, anchor.href, anchor.target, anchor.rel.split(/\\s+/).sort()])`);
}

async function switchTab(browser, label) {
  await browser.clickElement(`Array.from(document.querySelectorAll('.tab')).find(
    (tab) => tab.querySelector('.label').textContent === ${JSON.stringify(label)})`, label);
}

test('installed Studio finds declarations and explains the current source and problems', {
  skip: process.env.STUDIO_INSTALLED ? false : 'set STUDIO_INSTALLED to a wheel-installed Studio executable',
  timeout: 120000,
}, async (t) => {
  const directory = await mkdtemp(join(tmpdir(), 'schemaxis-studio-operations-'));
  t.after(() => rm(directory, {recursive: true, force: true}));
  if (picture) await mkdir(picture, {recursive: true});
  const templatePath = join(directory, 'workflow.json');
  const fixturePath = join(directory, 'fixture.json');
  const viewPath = join(directory, 'view.json');
  await writeFile(templatePath, JSON.stringify(template, null, 1));
  await writeFile(fixturePath, JSON.stringify(fixture, null, 1));
  await writeFile(viewPath, JSON.stringify(view, null, 1));
  const env = {...process.env, PYTHONNOUSERSITE: '1'};
  delete env.PYTHONPATH;
  delete env.PYTHONHOME;
  const {server, url, errors} = await startStudio({executable: process.env.STUDIO_INSTALLED, cwd: directory, env});
  t.after(() => stopChild(server));
  const browser = await launchBrowser();
  t.after(() => browser.close());
  await browser.navigate(url);
  await browser.wait('!!window.studio', 'Studio starts');
  await open(browser, templatePath);
  assert.equal(await caret(browser, '"crinkle"'), '/stages/0/document/nodes/1/options/crinkle');

  await browser.key('k', {modifiers: 2});
  await browser.wait('document.querySelector(\'[aria-label="Command palette"]\')', 'Ctrl+K command palette');
  await browser.type('Find operation');
  await browser.key('Enter');
  await browser.wait(SEARCH, 'command opens the operation search dialog');
  assert.equal(await browser.evaluate(`${SCOPE}.value`), 'document');
  await browser.wait(anyTextAt(LIST, 'slice'), 'empty query browses the scoped catalogue');
  assert.ok(!(await browser.evaluate(anyTextAt(LIST, 'TurnFixture'))), 'other stages outside default scope');

  const cut = await find(browser, 'cut', 'slice');
  assert.ok(cut.includes('clip'));
  await snapshot(browser, '01-scoped-search');
  assert.ok((await find(browser, 'scalar bar', 'legend')).includes('legend'));
  assert.equal((await find(browser, 'Integrate Variables', 'IntegrateVariables'))[0], 'integrate');
  assert.ok((await find(browser, 'plane cut', 'slice')).includes('slice'));
  await browser.key('Enter');
  const slice = await card(browser, 'Cut the input with a plane');
  assert.ok(slice.includes('UnitsInput coordinate units'));
  assert.deepEqual(await optionNames(browser), ['origin', 'normal', 'crinkle', 'triangulate']);
  assert.deepEqual(await advice(browser), [ORIGIN_MISTAKE, TRIANGULATE_MISTAKE]);
  const sliceLink = [['Application documentation', SLICE_DOCS, '_blank', ['noopener', 'noreferrer']]];
  assert.deepEqual(await documentation(browser), sliceLink);
  assert.equal(await browser.evaluate(`performance.getEntriesByType('resource')
    .some(({name}) => name.startsWith('https://docs.paraview.org/'))`), false);
  assert.equal(await browser.evaluate(`${APP}.getValue()`), JSON.stringify(template, null, 1));

  await press(browser, 'Find operation');
  await browser.wait(SEARCH, 'editor button opens search');
  await browser.type('no_such_operation_here');
  await browser.wait(anyTextAt(COVER, 'No matching operations.'), 'an unmatched query says so');
  assert.equal(await browser.evaluate(`${LIST}.childElementCount`), 0);
  await browser.evaluate(`(${SCOPE}).value = 'all'; ${SCOPE}.dispatchEvent(new Event('change'));`);
  assert.deepEqual(await find(browser, 'rotate specimen', 'turn'), ['turn']);
  await browser.key('ArrowDown');
  await browser.key('Enter');
  const custom = await card(browser, FIXTURE);
  for (const phrase of ['TurnFixture', 'choice', 'Optional', 'Defaultleft', 'Choices["left","right"]',
    'FixtureDirection']) assert.ok(custom.includes(phrase), phrase);
  assert.ok(custom.includes('<strong>fixture units</strong>'));
  assert.deepEqual(await advice(browser), ['<img src="/fixture-image" onerror="window.fixtureExecuted = true">',
    'Keep the fixture steady.']);
  assert.deepEqual(await documentation(browser), []);
  assert.equal(await browser.evaluate(
    `!!${HELP}.querySelector('img') || !!window.fixtureExecuted`), false);
  await snapshot(browser, '02-installed-adaptor');

  await caret(browser, '"slice"');
  await card(browser, 'Cut the input with a plane');
  await caret(browser, '"origin"');
  await press(browser, 'Explain');
  assert.ok((await card(browser, ORIGIN_MISTAKE)).includes('UnitsInput coordinate units'));
  assert.deepEqual(await optionNames(browser), ['origin']);
  assert.deepEqual(await advice(browser), [ORIGIN_MISTAKE]);
  assert.deepEqual(await documentation(browser), sliceLink);
  await caret(browser, '"triangulate"');
  await card(browser, TRIANGULATE_MISTAKE);
  assert.deepEqual(await optionNames(browser), ['triangulate']);
  assert.deepEqual(await advice(browser), [TRIANGULATE_MISTAKE]);
  await caret(browser, '"crinkle"');
  await press(browser, 'Explain');
  const crinkle = await card(browser, CRINKLE);
  for (const phrase of ['Slice', 'Crinkleslice', 'Typeboolean', 'Optional'])
    assert.ok(crinkle.includes(phrase), phrase);
  assert.deepEqual(await advice(browser), []);
  assert.ok(!crinkle.includes('Units') && !crinkle.includes('Common mistakes'));
  await snapshot(browser, '03-caret-option');

  await caret(browser, '"direction"');
  await card(browser, FIXTURE);
  await press(browser, 'Find operation');
  await browser.wait(anyTextAt(LIST, 'TurnFixture'), 'second stage defaults to the fixture catalogue');
  assert.ok(!(await browser.evaluate(anyTextAt(LIST, 'slice'))));
  await browser.key('Escape');

  await press(browser, 'Check');
  await browser.wait('document.querySelector(".panel-row-actions button")', 'Check reports the invalid option');
  await browser.clickButton('Explain', '.panel-row-actions');
  await card(browser, CRINKLE);
  assert.equal(await browser.evaluate(`${APP}.getCursor().pointer`), '/stages/0/document/nodes/1/options/crinkle');
  await snapshot(browser, '04-problem-option');
  await caret(browser, '"integrate"');
  const integrate = await card(browser, 'IntegrateVariables');
  assert.deepEqual(await documentation(browser), []);
  assert.deepEqual(await advice(browser), []);
  assert.ok(!integrate.includes('Units') && !integrate.includes('Common mistakes') && !integrate.includes('Documentation'));

  await open(browser, fixturePath);
  await caret(browser, '"direction"');
  await card(browser, FIXTURE);
  await press(browser, 'Find operation');
  await browser.wait(anyTextAt(LIST, 'TurnFixture'), 'standalone document defaults to its adaptor');
  assert.equal(await browser.evaluate(`${LIST}.childElementCount`), 1);
  await browser.key('Escape');
  await switchTab(browser, 'workflow.json');
  await card(browser, 'IntegrateVariables');

  await open(browser, viewPath);
  await caret(browser, '"legend"');
  await card(browser, 'ScalarBar');
  await press(browser, 'Side by side');
  assert.ok(await browser.evaluate(`(() => {
    const root = document.querySelector('${ACTIVE} .wb-content');
    return root.dataset.inputLayout === 'side-by-side' && root.querySelector('textarea').clientHeight > 100
      && root.querySelector('.studio-viewer-dock').clientWidth > 200;
  })()`));
  await snapshot(browser, '05-side-by-side');
  await press(browser, 'Stacked');
  assert.ok(await browser.evaluate(`(() => {
    const root = document.querySelector('${ACTIVE} .wb-content');
    return root.dataset.inputLayout === 'stacked' && root.querySelector('textarea').clientHeight > 100
      && root.querySelector('.studio-viewer-dock').clientHeight > 100;
  })()`));
  await snapshot(browser, '06-stacked');

  await browser.evaluate(`${APP}.setValue('{"version": "broken",' )`);
  await card(browser, 'No operation declaration at this location.');
  await browser.evaluate(`${APP}.setValue('{"version":"unknown/10","nodes":[{"operation":"cut"}]}')`);
  await caret(browser, '"operation"');
  await card(browser, 'No operation declaration at this location.');
  await press(browser, 'Find operation');
  await browser.wait(anyTextAt(COVER, 'No matching operations.'), 'unknown document version yields no declarations');
  await browser.key('Escape');
  assert.deepEqual(browser.exceptions, []);
  assert.deepEqual(errors, []);
});
