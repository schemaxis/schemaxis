// Copyright (C) 2026 David L. F. Gaden.
// Inspect the current Parameters form, then save and run its overrides on the real core.

import assert from 'node:assert/strict';
import {cp, mkdir, mkdtemp, readFile, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import test from 'node:test';

import {launchBrowser, startStudio, stopChild} from './core-harness.mjs';

const ACTIVE = '.window:not([hidden])';
const FORM = `${ACTIVE} .parameters-form`;
const EDITOR = 'studio.windows.active().window.editor';
const SAVE = `Array.from(document.querySelectorAll('${FORM} button')).find(
  (button) => button.textContent === 'Save parameters as…')`;
const STATUS = `document.querySelector('${FORM} .parameters-status')`;
const row = (section, name) => `${FORM} [data-section="${section}"][data-name="${name}"]`;
const query = (selector) => `document.querySelector(${JSON.stringify(selector)})`;
const control = (section, name) => `${query(row(section, name))}?.querySelector('input, select')`;

const template = {
  version: 'schemaxis.workflow/2',
  dimensions: {base: 4, width: {$expr: 'dimensions.base * 2'}},
  settings: {width: {$expr: 'dimensions.base > 0'}, word: {$expr: 'text(dimensions.base)'},
    untouched: {$expr: 'dimensions.base + 1'}},
  definitions: {point: [1, 2, 3]},
  stages: [{id: 'print', document: {
    version: 'schemaxis.command/1',
    command: ['printf', '%s %s %s %s\n', {$expr: 'text(workflow.dimensions.width)'},
      {$expr: "workflow.settings.width ? 'true' : 'false'"}, {$expr: 'workflow.settings.word'}, {$expr: 'text(workflow.settings.untouched)'}],
    stdout: 'values.txt', outputs: {values: {path: 'values.txt', type: 'text'}},
  }}],
};

function draft(value) {
  return `${JSON.stringify(value, null, 2)}\n`;
}

async function writeDraft(browser, value) {
  await browser.evaluate(`${EDITOR}.setValue(${JSON.stringify(typeof value === 'string' ? value : draft(value))})`);
}

async function open(browser, path) {
  await browser.evaluate(`studio.windows.open('editor', {path: ${JSON.stringify(path)}})`);
  await browser.wait(`studio.windows.active()?.window.path() === ${JSON.stringify(path)}
    && ${EDITOR}.getValue().length > 0`, `open ${path}`);
}

async function switchTab(browser, name) {
  await browser.clickElement(`Array.from(document.querySelectorAll('.tab')).find(
    (tab) => tab.querySelector('.label').textContent.endsWith(${JSON.stringify(name)}))`, name);
}

async function values(browser) {
  return browser.evaluate(`[${control('dimensions', 'width')}.value, ${control('settings', 'width')}.value,
    ${control('settings', 'word')}.value, ${control('definitions', 'point')}.value]`);
}

async function prepareGate(browser) {
  await browser.evaluate(`(() => {
    const fetchRequest = window.fetch;
    window.fetch = async (url, request) => {
      const response = await fetchRequest(url, request);
      if (url === 'api/variables' && JSON.parse(request.body).text.includes('staleOnly')) {
        const held = response.text.bind(response);
        response.text = async () => {
          const result = await held();
          if (!JSON.parse(result).variables.some((row) => row.name === 'staleOnly')) throw Error('Wrong held response');
          await new Promise((resolve) => { window.releaseVariables = resolve; });
          return result;
        };
      }
      return response;
    };
  })()`);
}

async function runResult(browser, name) {
  await browser.wait(`document.querySelector('.run-row[data-status="complete"]')?.dataset.folder`, name);
  const folder = await browser.evaluate(`document.querySelector('.run-row[data-status="complete"]').dataset.folder`);
  return {
    parameters: JSON.parse(await readFile(join(folder, 'run.json'), 'utf-8')).parameters,
    output: await readFile(join(folder, 'outputs', 'print', 'values.txt'), 'utf-8'),
  };
}

test('Studio parameters use the current workflow and save typed overrides for a real run', {timeout: 110000}, async () => {
  const work = await mkdtemp(join(tmpdir(), 'studio-parameters-'));
  const workflow = join(work, 'workflow.json');
  const other = join(work, 'other.json');
  const overrides = join(work, 'overrides.json');
  const evidence = process.env.STUDIO_PARAMETERS_EVIDENCE;
  let studio;
  let browser;
  try {
    await writeFile(workflow, draft(template));
    await writeFile(other, draft({...template, dimensions: {otherOnly: 51}}));
    const executable = process.env.STUDIO_INSTALLED;
    studio = await startStudio(executable ? {executable, cwd: work, env: process.env} : {});
    browser = await launchBrowser();
    await browser.navigate(studio.url);
    await browser.wait('Boolean(window.studio)', 'Studio ready');
    await open(browser, workflow);

    await browser.clickButton('Run', `${ACTIVE} .window-header`);
    const defaults = await runResult(browser, 'default run complete');
    assert.equal(defaults.output, '8 true 4 5\n');
    await browser.clickButton('Parameters', `${ACTIVE} .window-header`);
    await browser.wait(`${SAVE}?.disabled === false`, 'variables from the real endpoint');
    assert.deepEqual(await browser.evaluate(`Array.from(document.querySelectorAll('${FORM} .parameters-row'), (row) =>
      [row.dataset.section, row.dataset.name, row.querySelector('.parameters-default').textContent])`),
    [['dimensions', 'base', '4'], ['dimensions', 'width', '{"$expr":"dimensions.base * 2"}'],
      ['settings', 'width', '{"$expr":"dimensions.base > 0"}'], ['settings', 'word', '{"$expr":"text(dimensions.base)"}'],
      ['settings', 'untouched', '{"$expr":"dimensions.base + 1"}'], ['definitions', 'point', '[1,2,3]']]);
    await browser.clickElement(control('dimensions', 'width'), 'scalar expression override');
    await browser.type('0');
    await browser.clickElement(control('settings', 'width'), 'boolean expression override');
    await browser.key('End');
    await browser.key('Enter');
    await browser.clickElement(control('settings', 'word'), 'string expression override');
    await browser.type('unquoted string');
    await browser.clickElement(control('definitions', 'point'), 'vector JSON');
    await browser.type('[2, 3, 4]');
    const typed = ['0', 'false', 'unquoted string', '[2, 3, 4]'];
    assert.deepEqual(await values(browser), typed);
    await browser.clickButton('Parameters', `${ACTIVE} .window-header`);
    await browser.clickButton('Parameters', `${ACTIVE} .window-header`);
    assert.deepEqual(await values(browser), typed, 'hiding and reopening retains the values');

    await writeDraft(browser, '{');
    await browser.wait(`${STATUS}.textContent.includes('property name') && ${SAVE}.disabled`, 'syntax error');
    await writeDraft(browser, {...template, settings: []});
    await browser.wait(`${STATUS}.textContent !== 'Checking template variables…' && ${SAVE}.disabled`,
      'core structural error');
    await writeDraft(browser, {...template, settings: {...template.settings, broken: {$expr: 'missing'}}});
    await browser.wait(`${query(row('settings', 'broken'))}?.querySelector('.parameters-problem')?.textContent.includes('missing')`,
      'fault on its own row');
    assert.deepEqual(await values(browser), typed, 'current rows recover after malformed drafts');

    await prepareGate(browser);
    await writeDraft(browser, {...template, settings: {...template.settings, staleOnly: 9}});
    await browser.wait('typeof window.releaseVariables === "function"', 'actual old response held');
    const oldForm = await browser.evaluate(`window.previousParameters = ${query(FORM)}; !!window.previousParameters`);
    assert.ok(oldForm);
    await open(browser, other);
    await browser.clickButton('Parameters', `${ACTIVE} .window-header`);
    await browser.wait(query(row('dimensions', 'otherOnly')), 'other file has its own variables');
    await browser.evaluate(`(async () => {
      window.releaseVariables();
      await new Promise(requestAnimationFrame);
      await new Promise(requestAnimationFrame);
    })()`);
    assert.equal(await browser.evaluate(`!!window.previousParameters.querySelector('[data-name="staleOnly"]')`), false,
      'the old response is ignored when its tab is hidden');
    assert.equal(await browser.evaluate(`!!${query(row('settings', 'staleOnly'))}`), false);
    await switchTab(browser, 'workflow.json');
    await writeDraft(browser, template);
    await browser.wait(`${SAVE}?.disabled === false`, 'current revision recovered');
    assert.equal(await browser.evaluate(`!!${query(row('settings', 'staleOnly'))}`), false);
    assert.deepEqual(await values(browser), typed, 'overrides retain their section and name through the switch');

    // Keep the first run independent from the override run's listing.
    await browser.evaluate(`studio.store.set({panelOpen: false})`);
    await browser.clickButton('Save parameters as…', FORM);
    const name = query('.file-dialog [aria-label="File name"]');
    await browser.wait(name, 'save dialog');
    await browser.clickElement(name, 'file name');
    await browser.evaluate(`${name}.select()`);
    await browser.type(overrides);
    await browser.key('Enter');
    await browser.wait(`${STATUS}.textContent === 'Saved overrides.json'`, 'parameter file saved');
    const expected = {version: 'schemaxis.parameters/1', dimensions: {width: 0},
      settings: {width: false, word: 'unquoted string'}, definitions: {point: [2, 3, 4]}};
    assert.deepEqual(JSON.parse(await readFile(overrides, 'utf-8')), expected);
    assert.equal(await readFile(workflow, 'utf-8'), draft(template));
    await browser.clickButton('Run with these parameters', FORM);
    await browser.wait(`document.querySelectorAll('.run-row[data-status="complete"]').length === 2`,
      'override run complete');
    const folders = await browser.evaluate(`Array.from(document.querySelectorAll('.run-row[data-status="complete"]'),
      (row) => row.dataset.folder)`);
    const results = await Promise.all(folders.map(async (folder) => ({
      folder, record: JSON.parse(await readFile(join(folder, 'run.json'), 'utf-8')),
      output: await readFile(join(folder, 'outputs', 'print', 'values.txt'), 'utf-8'),
    })));
    const overridden = results.find((result) => result.output === '0 false unquoted string 5\n');
    assert.ok(overridden, JSON.stringify(results.map(({output}) => output)));
    assert.deepEqual(overridden.record.parameters, expected);
    assert.deepEqual(browser.exceptions, []);
    if (evidence) {
      await mkdir(evidence, {recursive: true});
      await cp(overrides, join(evidence, 'overrides.json'));
      await writeFile(join(evidence, 'results.json'), draft(results));
      await browser.screenshot(join(evidence, 'parameters.png'));
    }
    console.log('Default artifact 8 true 4 5; saved override artifact 0 false unquoted string 5');
  } catch (error) {
    if (evidence && browser) {
      await mkdir(evidence, {recursive: true});
      await browser.screenshot(join(evidence, 'failure.png')).catch(() => {});
      const details = await browser.evaluate(`({
        notices: studio.notify.store.get().log,
        problems: studio.notify.store.get().problems,
      })`).catch(() => null);
      await writeFile(join(evidence, 'failure.json'), draft({details, errors: studio.errors, exceptions: browser.exceptions}));
    }
    throw error;
  } finally {
    await browser?.close();
    if (studio) await stopChild(studio.server);
    await rm(work, {recursive: true, force: true});
  }
});

test('Studio saves exact integer parameters and the command sees their digits', {timeout: 110000}, async () => {
  const work = await mkdtemp(join(tmpdir(), 'studio-exact-parameters-'));
  const workflow = join(work, 'exact-workflow.json');
  const overrides = join(work, 'exact-overrides.json');
  const evidence = process.env.STUDIO_EXACT_PARAMETERS_EVIDENCE;
  const source = `{
    "version": "schemaxis.workflow/2",
    "settings": {"even": 9007199254740993, "odd": 0, "negative": 0},
    "definitions": {"payload": {"seeds": [7, -9007199254740993]}},
    "stages": [{"id": "print", "document": {
      "version": "schemaxis.command/1",
      "command": ["printf", "%s %s %s %s\\n", {"$expr": "text(workflow.settings.even)"},
        {"$expr": "text(workflow.settings.odd)"}, {"$expr": "text(workflow.settings.negative)"},
        {"$expr": "text(workflow.definitions.payload.seeds[1])"}],
      "stdout": "values.txt", "outputs": {"values": {"path": "values.txt", "type": "text"}}
    }}]
  }\n`;
  const typed = [
    ['settings', 'even', '9007199254740992'],
    ['settings', 'odd', '9007199254740993'],
    ['settings', 'negative', '-9007199254740993'],
    ['definitions', 'payload', '{"seeds":[9007199254740993,-9007199254740995]}'],
  ];
  const header = `${ACTIVE} .window-header`;
  const saveButton = 'Save parameters as…';
  const notice = `studio.notify.store.get().problems.at(-1)?.body`;
  let studio;
  let browser;
  try {
    await writeFile(workflow, source);
    const executable = process.env.STUDIO_INSTALLED;
    studio = await startStudio(executable ? {executable, cwd: work, env: process.env} : {});
    browser = await launchBrowser();
    await browser.navigate(studio.url);
    await browser.wait('Boolean(window.studio)', 'Studio ready');
    await open(browser, workflow);
    await browser.clickButton('Parameters', header);
    await browser.wait(`${SAVE}?.disabled === false`, 'exact variable defaults loaded');
    const defaults = await browser.evaluate(`[${control('settings', 'even')}.placeholder,
      ${query(row('definitions', 'payload'))}.querySelector('.parameters-default').textContent]`);
    assert.deepEqual(defaults, ['9007199254740993', '{"seeds":[7,-9007199254740993]}']);

    async function setValue(section, name, value) {
      await browser.evaluate(`(() => {
        const input = ${control(section, name)};
        input.value = ${JSON.stringify(value)};
        input.dispatchEvent(new Event('input', {bubbles: true}));
      })()`);
    }

    await setValue('definitions', 'payload', '{"seeds":[1,1e400]}');
    await browser.clickButton(saveButton, FORM);
    await browser.wait(`${notice}?.includes('finite number')`, 'non-finite nested value refused');
    assert.equal(await browser.evaluate(`Boolean(${query('.file-dialog')})`), false);
    await setValue('definitions', 'payload', '');
    await setValue('settings', 'odd', 'Infinity');
    await browser.clickButton(saveButton, FORM);
    await browser.wait(`${notice}?.startsWith('odd:') && ${notice}?.includes('finite number')`,
      'non-finite scalar refused');
    await setValue('settings', 'odd', '9007199254740993');
    await browser.evaluate('window.originalRawJSON = JSON.rawJSON; JSON.rawJSON = undefined');
    await browser.clickButton(saveButton, FORM);
    await browser.wait(`${notice}?.includes('Use the source editor')`, 'unsupported exact authoring refused');
    assert.equal(await browser.evaluate(`Boolean(${query('.file-dialog')})`), false);
    assert.equal(await browser.evaluate(`JSON.rawJSON = window.originalRawJSON;
      JSON.stringify(JSON.rawJSON('9007199254740993'))`), '9007199254740993');

    for (const value of typed) await setValue(...value);
    await writeDraft(browser, source.replace('"even": 9007199254740993', '"even": 9007199254740995'));
    await browser.wait(`${control('settings', 'even')}.placeholder === '9007199254740995'`,
      'description refresh preserves exact user input');
    for (const [section, name, value] of typed) {
      assert.equal(await browser.evaluate(`${control(section, name)}.value`), value);
    }
    await writeDraft(browser, source);
    await browser.wait(`${control('settings', 'even')}.placeholder === '9007199254740993' && ${SAVE}?.disabled === false`,
      'saved workflow revision restored');
    await browser.clickButton(saveButton, FORM);
    const name = query('.file-dialog [aria-label="File name"]');
    await browser.wait(`Boolean(${name})`, 'save exact parameters');
    await browser.clickElement(name, 'file name');
    await browser.evaluate(`${name}.select()`);
    await browser.type(overrides);
    await browser.key('Enter');
    await browser.wait(`${STATUS}.textContent === 'Saved exact-overrides.json'`, 'exact bytes saved');
    const bytes = await readFile(overrides, 'utf8');
    const expected = `{
 "version": "schemaxis.parameters/1",
 "settings": {
  "even": 9007199254740992,
  "odd": 9007199254740993,
  "negative": -9007199254740993
 },
 "definitions": {
  "payload": {
   "seeds": [
    9007199254740993,
    -9007199254740995
   ]
  }
 }
}\n`;
    assert.equal(bytes, expected);
    await browser.clickButton('Run with these parameters', FORM);
    const result = await runResult(browser, 'exact parameter run complete');
    assert.equal(result.output, '9007199254740992 9007199254740993 -9007199254740993 -9007199254740995\n');
    assert.deepEqual(browser.exceptions, []);
    if (evidence) {
      await mkdir(evidence, {recursive: true});
      await writeFile(join(evidence, 'exact-workflow.json'), source);
      await cp(overrides, join(evidence, 'exact-overrides.json'));
      await writeFile(join(evidence, 'actual-command-output.txt'), result.output);
      const folder = await browser.evaluate(`document.querySelector('.run-row[data-status="complete"]').dataset.folder`);
      await cp(join(folder, 'run.json'), join(evidence, 'run.json'));
      await browser.screenshot(join(evidence, 'parameters.png'));
    }
    console.log('Exact command artifact:', result.output.trim());
  } catch (error) {
    console.error('Exact Parameters diagnostics', await browser?.evaluate(`({
      notices: studio.notify.store.get().log,
      status: ${STATUS}?.textContent,
      path: studio.windows.active()?.window.path(),
      dialogs: [...document.querySelectorAll('[role="dialog"]')].map((item) =>
        [item.className, item.getAttribute('aria-label'), [...item.querySelectorAll('input')].map((input) =>
          input.getAttribute('aria-label'))]),
    })`).catch(() => null), studio?.errors);
    throw error;
  } finally {
    await browser?.close();
    if (studio) await stopChild(studio.server);
    await rm(work, {recursive: true, force: true});
  }
});
