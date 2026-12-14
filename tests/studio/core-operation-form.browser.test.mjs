// Copyright (C) 2026 David L. F. Gaden.
// Installed Studio operation forms with the real core and public adaptor schemas.
import assert from 'node:assert/strict';
import {mkdir, mkdtemp, readFile, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import test from 'node:test';

import {launchBrowser, startStudio, stopChild} from './core-harness.mjs';

const ACTIVE = '.window:not([hidden])';
const FORM = `${ACTIVE} .operation-form:not([hidden])`;
const HEADER = `${ACTIVE} .window-header`;
const HELP = `${ACTIVE} .operation-help:not([hidden])`;
const EDITOR = 'studio.windows.active().window.editor';
const query = (selector) => `document.querySelector(${JSON.stringify(selector)})`;
const ready = `!!${query(`${FORM} .primary:not(:disabled)`)}`;
const closed = `!${query(FORM)}`;
const status = `${query(`${FORM} .operation-form-status`)}?.textContent`;

async function snapshot(browser, name) {
  const folder = process.env.STUDIO_FORMS_EVIDENCE;
  if (!folder) return;
  await mkdir(folder, {recursive: true});
  await browser.screenshot(join(folder, `${name}.png`));
}

async function open(browser, path) {
  await browser.evaluate(`studio.windows.open('editor', {path: ${JSON.stringify(path)}})`);
  await browser.wait(`studio.windows.active()?.window.path() === ${JSON.stringify(path)}
    && ${EDITOR}.getValue().length > 0`, `open ${path}`);
}

async function place(browser, pointer) {
  assert.ok(await browser.evaluate(`${EDITOR}.revealPointer(${JSON.stringify(pointer)})`), pointer);
}

async function edit(browser, pointer) {
  await place(browser, pointer);
  await browser.clickButton('Edit in form', HEADER);
  await browser.wait(ready, `edit ${pointer}`);
}

function input(name) {
  return query(`${FORM} .operation-field [aria-label="${name}"]:not([hidden])`);
}

async function set(browser, name, value) {
  await browser.evaluate(`(() => {
    const control = ${input(name)};
    if (!control) throw Error(${JSON.stringify(`Missing control ${name}`)});
    if (control instanceof HTMLSelectElement) {
      const option = Array.from(control.options).find((entry) => entry.text === ${JSON.stringify(value)});
      if (!option) throw Error('Choice unavailable');
      control.value = option.value;
    } else {
      control.value = ${JSON.stringify(value)};
    }
    control.dispatchEvent(new Event('input', {bubbles: true}));
  })()`);
}

async function setSample(browser, name, value) {
  await browser.evaluate(`(() => {
    function control(path) {
      return [...document.querySelectorAll(${JSON.stringify(FORM + ' input, ' + FORM + ' select')})]
        .find((input) => input.getAttribute('aria-label') === path && input.offsetParent !== null);
    }
    function set(path, value) {
      const input = control(path);
      if (!input && Array.isArray(value)) {
        for (const [index, child] of value.entries()) set(path + '.' + index, child);
        return;
      }
      if (!input) throw Error('Missing sample control ' + path);
      if (input instanceof HTMLSelectElement) {
        const option = [...input.options].find((option) => option.text === String(value));
        if (!option) throw Error('Sample choice unavailable for ' + path);
        input.value = option.value;
      } else {
        input.value = input.dataset.valueFormat === 'json' ? JSON.stringify(value) : String(value);
      }
      input.dispatchEvent(new Event('input', {bubbles: true}));
    }
    const form = document.querySelector(${JSON.stringify(FORM)});
    for (const optional of form.querySelectorAll('details')) optional.open = true;
    set(${JSON.stringify(name)}, ${JSON.stringify(value)});
  })()`);
}

async function add(browser, name, pointer = '/stages/0/document/nodes/0/id') {
  await place(browser, pointer);
  await browser.clickButton('Find operation', HEADER);
  const search = query('.operation-search [aria-label="Search operations"]');
  await browser.wait(`!!${search}`, 'search opens');
  await browser.type(name);
  const result = `[...document.querySelectorAll('.operation-result')].find(
    (button) => button.querySelector('strong')?.textContent === ${JSON.stringify(name)})`;
  await browser.wait(`Boolean(${result})`, `search finds ${name}`);
  await browser.clickElement(result, name);
  await browser.clickButton('Add to document', HELP);
  await browser.wait(ready, `add form for ${name}`);
}

async function apply(browser, label = 'Apply') {
  await browser.clickButton(label, FORM);
  await browser.wait(closed, 'operation form closes after Apply');
}

async function source(browser) {
  return browser.evaluate(`${EDITOR}.getValue()`);
}

async function write(browser, text) {
  await browser.evaluate(`${EDITOR}.setValue(${JSON.stringify(text)})`);
}

async function check(browser, url, text) {
  return browser.evaluate(`fetch(${JSON.stringify(url + 'api/check')}, {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({text: ${JSON.stringify(text)}})
  }).then((response) => response.json())`);
}

async function noOp(browser, pointer, text) {
  await edit(browser, pointer);
  await apply(browser);
  assert.equal(await source(browser), text, pointer);
}

test('installed operation forms write only edited source and check through the real core', {
  skip: !process.env.STUDIO_INSTALLED || !process.env.STUDIO_FORMS_FIXTURES,
  timeout: 180000 * Math.max(1, Number(process.env.STUDIO_TEST_TIMEOUT_SCALE) || 1),
}, async (t) => {
  const temp = await mkdtemp(join(tmpdir(), 'studio-operation-forms-'));
  const fixtureFolder = process.env.STUDIO_FORMS_FIXTURES;
  const r2 = await readFile(join(fixtureFolder, 'r2.json'), 'utf8');
  const r3 = await readFile(join(fixtureFolder, 'r3.json'), 'utf8');
  const path = join(temp, 'R3.json');
  const cad = join(temp, 'R2.json');
  await writeFile(path, r3);
  await writeFile(cad, r2);
  const {server, url} = await startStudio({executable: process.env.STUDIO_INSTALLED, cwd: temp,
    env: {...process.env, PYTHONNOUSERSITE: '1'}});
  const browser = await launchBrowser();
  try {
    await browser.navigate(url);
    await browser.wait('Boolean(window.studio)', 'Studio starts');
    await open(browser, path);

    await t.test('untouched R3 nodes and scene, defaults and expression components', async () => {
      for (const pointer of ['/stages/0/document/nodes/0', '/stages/0/document/nodes/2',
        '/stages/0/document/scenes/0']) await noOp(browser, pointer, r3);
      await edit(browser, '/stages/0/document/nodes/1');
      assert.equal(await browser.evaluate(`${input('options.origin.1')}.value`), '{"$expr":"position"}');
      await snapshot(browser, '01-r3-expression');
      await apply(browser);
      assert.equal(await source(browser), r3);
    });

    await t.test('add a checked slice with node input, single native undo', async () => {
      await add(browser, 'slice');
      assert.equal(await browser.evaluate(`${input('id')}.value`), 'slice1');
      assert.equal(await browser.evaluate(`${input('inputs.input')}.value`), 'case');
      for (const [field, values] of Object.entries({origin: [0, 0.5, 1], normal: [0, 1, 0]})) {
        for (const [index, value] of values.entries()) await set(browser, `options.${field}.${index}`, String(value));
      }
      await snapshot(browser, '02-add-slice');
      await apply(browser);
      const after = await source(browser);
      assert.deepEqual(JSON.parse(after).stages[0].document.nodes.at(-1),
        {id: 'slice1', filter: 'slice', inputs: {input: 'case'}, options: {origin: [0, 0.5, 1], normal: [0, 1, 0]}});
      assert.deepEqual((await check(browser, url, after)).problems, []);
      assert.equal(await browser.evaluate(`${EDITOR}.undo()`), true);
      assert.equal(await source(browser), r3);
    });

    await t.test('one changed vector component and preserved unknown value', async () => {
      const unknown = r3.replace('"normal": [0, 1, 0]', '"normal": [0, 1, 0], "unknown": { "z" : 9 }');
      await write(browser, unknown);
      await edit(browser, '/stages/0/document/nodes/1');
      await set(browser, 'options.origin.0', '4');
      await browser.clickButton('Apply', FORM);
      await browser.wait(`Boolean([...document.querySelectorAll('.operation-form button')]
        .find((item) => item.textContent === 'Apply with problems' && !item.disabled))`, 'core reports unknown option');
      await apply(browser, 'Apply with problems');
      assert.equal(await source(browser), unknown.replace('[0, {"$expr": "position"}, 1]', '[4, {"$expr": "position"}, 1]'));
      assert.equal(await browser.evaluate(`${EDITOR}.undo()`), true);
      assert.equal(await source(browser), unknown);
      await write(browser, r3);
    });

    await t.test('optional values can be written and omitted without materialising defaults', async () => {
      await edit(browser, '/stages/0/document/scenes/0');
      await browser.evaluate(`[...document.querySelectorAll('${FORM} details')].forEach((item) => { item.open = true; })`);
      assert.equal(await browser.evaluate(`${input('parallel')}.value`), '');
      await set(browser, 'parallel', 'true');
      await apply(browser);
      const added = r3.replace('"up": [0, 0, 1]}}', '"up": [0, 0, 1]}, "parallel": true}');
      assert.equal(await source(browser), added);
      await edit(browser, '/stages/0/document/scenes/0');
      await set(browser, 'parallel', 'Default · false');
      await apply(browser);
      assert.equal(await source(browser), added.replace(', "parallel": true', ' '));
      await write(browser, r3);
    });

    await t.test('missing required value creates a named fill and Check refuses it', async () => {
      await add(browser, 'slice');
      for (const [index, value] of [0, 1, 0].entries()) await set(browser, `options.normal.${index}`, String(value));
      await apply(browser);
      const after = await source(browser);
      assert.deepEqual(JSON.parse(after).stages[0].document.nodes.at(-1).options.origin, {$fill: 'options.origin'});
      const result = await check(browser, url, after);
      assert.equal(result.refused, true);
      assert.deepEqual(result.problems.map(({location}) => location), ['/stages/0/document/nodes/3/options/origin']);
      await noOp(browser, '/stages/0/document/nodes/3', after);
      await write(browser, r3);
    });

    await t.test('changed revision and other tab invalidate the pending edit', async () => {
      await edit(browser, '/stages/0/document/nodes/1');
      await set(browser, 'options.origin.0', '9');
      await write(browser, r3 + ' ');
      await browser.wait(`${status}?.includes('Source changed')`, 'revision invalidates form');
      assert.equal(await browser.evaluate(ready), false);
      await open(browser, cad);
      assert.equal(await browser.evaluate(closed), true);
      assert.equal(await source(browser), r2);
      await open(browser, path);
      assert.equal(await browser.evaluate(closed), true);
      assert.equal(await source(browser), r3 + ' ');
    });

    await t.test('R2 FreeCAD and Gmsh reuse the operation controls and preserve marker fields', async () => {
      await open(browser, cad);
      for (const pointer of ['/stages/0/document/nodes/0', '/stages/1/document/nodes/0',
        '/stages/1/document/nodes/1', '/stages/2/document/nodes/0', '/stages/2/document/nodes/1',
        '/stages/2/document/nodes/2', '/stages/2/document/nodes/3', '/stages/2/document/scenes/0']) {
        await noOp(browser, pointer, r2);
      }
      await edit(browser, '/stages/0/document/nodes/0');
      await set(browser, 'options.width', '12');
      await snapshot(browser, '03-freecad');
      await apply(browser);
      assert.equal(await source(browser), r2.replace('"width": 10', '"width": 12'));
      assert.deepEqual((await check(browser, url, await source(browser))).problems, []);
      await edit(browser, '/stages/1/document/nodes/1');
      await set(browser, 'options.boundaryName', 'outer');
      await snapshot(browser, '04-gmsh');
      await apply(browser);
      assert.equal(await source(browser), r2.replace('"width": 10', '"width": 12').replace('"outside"', '"outer"'));
      assert.deepEqual((await check(browser, url, await source(browser))).problems, []);
    });

    await t.test('unknown option types and missing schemas', async () => {
      const fixture = {version: 'schemaxis.studio-fixture/1',
        commands: [{id: 'first', operation: 'turn', options: {profile: {gain: 2}}}]};
      await write(browser, JSON.stringify(fixture));
      await edit(browser, '/commands/0');
      assert.equal(await browser.evaluate(`${input('options.profile')}.value`), '{"gain":2}');
      assert.match(await browser.evaluate(`${query(FORM)}.textContent`), /A profile object with named values/);
      await set(browser, 'options.profile', '{"gain":5}');
      await apply(browser);
      assert.equal(JSON.parse(await source(browser)).commands[0].options.profile.gain, 5);
      const unknown = JSON.stringify({...fixture, version: 'unknown/1'});
      await write(browser, unknown);
      await place(browser, '/commands/0');
      await browser.clickButton('Edit in form', HEADER);
      await browser.wait(`${status}?.includes('Edit the source directly')`, 'visible text fallback');
      assert.equal(await source(browser), unknown);
    });

    await t.test('all declared R3-family operations accept generated required samples', async () => {
      const samples = JSON.parse(await readFile(join(fixtureFolder, 'required.json'), 'utf8'));
      for (const [operation, document] of Object.entries(samples)) {
        const [kind, name] = operation.split('/');
        const collection = {scene: 'scenes', export: 'exports'}[kind] || 'nodes';
        const expected = document[collection].at(-1);
        const start = structuredClone(document);
        start[collection].pop();
        await write(browser, JSON.stringify(start, null, 1));
        await add(browser, name, '/nodes/0/id');
        for (const [key, value] of Object.entries(expected)) {
          if (['filter', 'format'].includes(key)) continue;
          if (['inputs', 'options'].includes(key)) {
            for (const [name, child] of Object.entries(value)) await setSample(browser, `${key}.${name}`, child);
          } else {
            await setSample(browser, key, value);
          }
        }
        await apply(browser);
        const candidate = await source(browser);
        assert.deepEqual(JSON.parse(candidate), document, operation);
        assert.deepEqual((await check(browser, url, candidate)).problems, [], operation);
        await noOp(browser, `/${collection}/${document[collection].length - 1}`, candidate);
      }
      console.log(`Checked add and byte-identical re-apply for ${Object.keys(samples).length} operations`);
    });
    assert.deepEqual(browser.exceptions, []);
  } finally {
    await snapshot(browser, '05-final').catch(() => {});
    await browser.close();
    await stopChild(server);
    await rm(temp, {recursive: true, force: true});
  }
});

test('whole-value JSON edits preserve exact integers and leave sibling source intact', {
  skip: !process.env.STUDIO_INSTALLED || !process.env.STUDIO_FORMS_FIXTURES, timeout: 110000,
}, async () => {
  const temp = await mkdtemp(join(tmpdir(), 'studio-exact-operation-'));
  const r3 = await readFile(join(process.env.STUDIO_FORMS_FIXTURES, 'r3.json'), 'utf8');
  const exactPath = join(temp, 'ExactR3.json');
  const studio = await startStudio({executable: process.env.STUDIO_INSTALLED, cwd: temp, env: process.env});
  let browser;
  try {
    browser = await launchBrowser();
    await browser.navigate(studio.url);
    await browser.wait('Boolean(window.studio)', 'Studio starts');
    const original = r3.replace('[0, {"$expr": "position"}, 1]', '[9007199254740993, -9007199254740993, 1]');
    const pointer = '/stages/0/document/nodes/1';
    await writeFile(exactPath, original);
    await open(browser, exactPath);
    await edit(browser, pointer);
    assert.equal(await browser.evaluate(`${input('options.origin.0')}.value`), '9007199254740993');
    await set(browser, 'options.normal.1', '2');
    await apply(browser);
    const siblingEdited = original.replace('"normal": [0, 1, 0]', '"normal": [0, 2, 0]');
    assert.equal(await source(browser), siblingEdited);
    await edit(browser, pointer);
    await browser.clickElement(`[...document.querySelectorAll('${FORM} .operation-field')]
      .find((field) => field.querySelector('strong')?.textContent === 'options.origin')
      .querySelector('button:not([aria-label])')`, 'Edit whole origin value');
    assert.equal(await browser.evaluate(`${input('options.origin')}.value`), '[9007199254740993,-9007199254740993,1]');
    await set(browser, 'options.origin', '[9007199254740993,1e400,1]');
    await browser.clickButton('Apply', FORM);
    await browser.wait(`${status}?.includes('finite number')`, 'overflow never reaches the operation source');
    assert.equal(await source(browser), siblingEdited);
    await set(browser, 'options.origin', '[9007199254740992,-9007199254740995,1]');
    await apply(browser);
    const after = siblingEdited.replace('[9007199254740993, -9007199254740993, 1]', '[9007199254740992,-9007199254740995,1]');
    assert.equal(await source(browser), after);
    assert.deepEqual((await check(browser, studio.url, after)).problems, []);
    await browser.clickButton('Save', HEADER);
    await browser.wait('!studio.windows.active().window.isDirty()', 'exact operation saved');
    assert.equal(await readFile(exactPath, 'utf8'), after);
    if (process.env.STUDIO_EXACT_PARAMETERS_EVIDENCE) {
      await mkdir(process.env.STUDIO_EXACT_PARAMETERS_EVIDENCE, {recursive: true});
      await writeFile(join(process.env.STUDIO_EXACT_PARAMETERS_EVIDENCE, 'exact-operation-before.json'), original);
      await writeFile(join(process.env.STUDIO_EXACT_PARAMETERS_EVIDENCE, 'exact-operation-saved.json'), after);
    }
  } catch (error) {
    console.error('Exact operation diagnostics', await browser?.evaluate(`({
      status: ${status},
      notices: studio.notify.store.get().log,
    })`).catch(() => null), studio.errors);
    throw error;
  } finally {
    await browser?.close();
    await stopChild(studio.server);
    await rm(temp, {recursive: true, force: true});
  }
});
