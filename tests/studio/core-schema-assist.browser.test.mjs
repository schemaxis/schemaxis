// Copyright (C) 2026 David L. F. Gaden.
// Installed Studio schema assistance, driven with Chromium input events.
import assert from 'node:assert/strict';
import {mkdir, mkdtemp, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import test from 'node:test';

import {delay, launchBrowser, startStudio, stopChild} from './core-harness.mjs';

const EDITOR = 'studio.windows.active().window.editor';
const ACTIVE = '.window:not([hidden])';
const POPUP = `${ACTIVE} .sx-ed-popup:not([hidden])`;
const TIP = `${ACTIVE} .sx-ed-tooltip:not([hidden])`;
const SLICE = `{
  "version": "schemaxis/1",
  "nodes": [{"id": "cut", "filter": "slice", "options": {"origin": [0, 0, 0], @}}],
  "scenes": [{"id": "show", "geometry": ["cut"]}]
}`;

function choices(browser) {
  return browser.evaluate(`[...document.querySelectorAll('${POPUP} [role=option]')].map(e => e.textContent)`);
}

async function open(browser, path) {
  await browser.evaluate(`studio.windows.open('editor', {path: ${JSON.stringify(path)}})`);
  await browser.wait(`studio.windows.active()?.window.path() === ${JSON.stringify(path)}
    && !${EDITOR}.textarea.readOnly`, `open ${path}`);
}

async function setCursor(browser, sample) {
  const offset = sample.indexOf('@');
  const text = sample.replace('@', '');
  await browser.evaluate(`${EDITOR}.setValue(${JSON.stringify(text)}); ${EDITOR}.revealOffset(${offset}); true`);
  return text;
}

async function complete(browser) {
  const params = {key: ' ', code: 'Space', modifiers: 2, windowsVirtualKeyCode: 32};
  await browser.send('Input.dispatchKeyEvent', {type: 'keyDown', ...params});
  await browser.send('Input.dispatchKeyEvent', {type: 'keyUp', ...params});
}

async function expectChoices(browser, expected) {
  await complete(browser);
  await browser.wait(`!!document.querySelector('${POPUP}')`, 'Ctrl+Space shows completion');
  assert.deepEqual(await choices(browser), expected);
}

async function hover(browser, text, inside) {
  const [x, y] = await browser.evaluate(`(() => {
    const textarea = ${EDITOR}.textarea;
    const style = getComputedStyle(textarea);
    const box = textarea.getBoundingClientRect();
    const before = textarea.value.split(${JSON.stringify(text)})[0].split('\u005cn');
    const char = textarea.parentNode.querySelector('.sx-ed-probe').getBoundingClientRect().width / 100;
    return [box.left + parseFloat(style.paddingLeft) + (before.at(-1).length + ${inside} + 0.5) * char
      - textarea.scrollLeft, box.top + parseFloat(style.paddingTop)
      + (before.length - 0.5) * parseFloat(style.lineHeight) - textarea.scrollTop];
  })()`);
  await browser.send('Input.dispatchMouseEvent', {type: 'mouseMoved', x, y});
  await browser.wait(`!!document.querySelector('${TIP}')`, 'mouse hover shows schema help');
  return browser.evaluate(`document.querySelector('${TIP}').textContent`);
}

test('installed schema assistance follows source branches and records single native edits', {
  skip: !process.env.STUDIO_INSTALLED, timeout: 120000,
}, async (t) => {
  const temp = await mkdtemp(join(tmpdir(), 'studio-schema-assist-'));
  const lone = join(temp, 'lone.json'), workflow = join(temp, 'workflow.json'), unknown = join(temp, 'unknown.json');
  await Promise.all([writeFile(lone, SLICE.replace(', @', '')), writeFile(workflow, '{}'),
    writeFile(unknown, '{"version":"schemaxis.unknown/1"}')]);
  const {server, url} = await startStudio({executable: process.env.STUDIO_INSTALLED, cwd: temp,
    env: {...process.env, PYTHONNOUSERSITE: '1'}});
  const browser = await launchBrowser({width: 1200, height: 900});
  t.after(async () => {
    await browser.close();
    await stopChild(server);
    await rm(temp, {recursive: true, force: true});
  });
  const evidence = process.env.STUDIO_ASSIST_EVIDENCE;
  if (evidence) await mkdir(evidence, {recursive: true});
  await browser.navigate(url);
  await browser.wait('Boolean(window.studio)', 'Studio starts');
  await open(browser, lone);

  const partial = await setCursor(browser, SLICE.replace('@', '"n@"'));
  await expectChoices(browser, ['normal']);
  if (evidence) await browser.screenshot(join(evidence, '01-partial-property.png'));
  await browser.key('Enter');
  assert.equal(await browser.evaluate(`${EDITOR}.getValue()`), partial.replace('"n"', '"normal": {"$fill":"normal"}'));
  await browser.key('z', {modifiers: 2});
  assert.equal(await browser.evaluate(`${EDITOR}.getValue()`), partial);
  console.log('Partial key completed as a named $fill and one native Undo restored the exact original source.');

  await setCursor(browser, SLICE);
  await expectChoices(browser, ['normal', 'crinkle', 'triangulate']);
  await browser.key('ArrowDown');
  await browser.key('Escape');
  assert.deepEqual(await choices(browser), []);
  assert.equal(await browser.evaluate(`${EDITOR}.getValue()`), SLICE.replace('@', ''));

  const boolean = await setCursor(browser, SLICE.replace('@', '"crinkle": f@'));
  await expectChoices(browser, ['false']);
  await browser.key('Enter');
  assert.equal(await browser.evaluate(`${EDITOR}.getValue()`), boolean.replace('"crinkle": f', '"crinkle": false'));
  assert.equal(await hover(browser, '"crinkle"', 3), 'crinklebooleanKeep whole cells that the plane cuts.');
  if (evidence) await browser.screenshot(join(evidence, '02-boolean-hover.png'));

  const operation = await setCursor(browser, SLICE.replace(', @', '').replace('"slice"', '"sl@"'));
  await expectChoices(browser, ['"slice"']);
  await browser.clickElement(`document.querySelector('${POPUP} [role=option]')`, 'slice operation');
  assert.equal(await browser.evaluate(`${EDITOR}.getValue()`), operation.replace('"sl"', '"slice"'));
  const operationTip = await hover(browser, '"slice"', 3);
  assert.match(operationTip, /^filterstring.*plane/i);

  const enumSample = SLICE.replace(', @', '').replace('"cut"]', '"cut"], "representation": "W@"');
  const enumSource = await setCursor(browser, enumSample);
  await expectChoices(browser, ['"Wireframe"']);
  await browser.key('Enter');
  assert.equal(await browser.evaluate(`${EDITOR}.getValue()`), enumSource.replace('"W"', '"Wireframe"'));
  const defaults = await setCursor(browser, SLICE.replace(', @', '').replace('"cut"]', '"cut"], "si@"'));
  await expectChoices(browser, ['size']);
  await browser.key('Enter');
  assert.equal(await browser.evaluate(`${EDITOR}.getValue()`), defaults.replace('"si"', '"size": [800,600]'));

  // Let the real host answer the first workflow request while another file owns focus.
  await browser.evaluate(`(() => {
    const fetchOriginal = window.fetch;
    window.fetch = async function holdSchema(url, options) {
      const response = await fetchOriginal(url, options);
      if (new URL(url, location.href).pathname.endsWith('/api/schema') && options?.body.includes('schemaxis.workflow/2')) {
        await new Promise((resolve) => { window.releaseSchema = resolve; });
        window.workflowSchemaReleased = true;
      }
      return response;
    };
  })()`);
  await open(browser, workflow);
  const freecad = '{"version":"schemaxis.freecad/1","nodes":[{"id":"box","filter":"box","options":{"length":1, @}}]}';
  const mixed = `{"version":"schemaxis.workflow/2","stages":[{"id":"first","document":${SLICE.replace(', @', '')}},
    {"id":"next","document":${freecad}}]}`;
  await setCursor(browser, mixed);
  await complete(browser);
  await browser.wait('Boolean(window.releaseSchema)', 'workflow schema response held');
  await open(browser, unknown);
  const unknownText = await setCursor(browser, '{"version":"schemaxis.unknown/1", @}');
  await complete(browser);
  await browser.evaluate('window.releaseSchema(); true');
  await browser.wait('window.workflowSchemaReleased', 'workflow response released');
  assert.deepEqual(await choices(browser), []);
  assert.equal(await browser.evaluate(`${EDITOR}.getValue()`), unknownText);
  await browser.type('"data": 1');
  assert.equal(await browser.evaluate(`${EDITOR}.getValue()`), unknownText.replace(', }', ', "data": 1}'));

  await open(browser, workflow);
  assert.deepEqual(await choices(browser), []);
  await setCursor(browser, mixed);
  await expectChoices(browser, ['width', 'height']);
  await browser.key('Escape');
  const nested = mixed.replace('1, @', '1').replace('[0, 0, 0]', '[0, 0, 0], @');
  await setCursor(browser, nested);
  await expectChoices(browser, ['normal', 'crinkle', 'triangulate']);
  await browser.key('Escape');
  console.log('The two workflow stages use distinct branches. A late real workflow schema response stayed off the other tab.');

  await open(browser, lone);
  const results = join(temp, 'results');
  await mkdir(results);
  await writeFile(join(results, 'note.txt'), 'Existing output');
  const {id} = await browser.evaluate(`fetch('api/viewer', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({folder: ${JSON.stringify(results)}})
  }).then(response => response.json())`);
  assert.ok(id);
  await browser.evaluate(`studio.windows.active().window.showResults(${JSON.stringify(id)}); true`);
  await browser.wait(`Boolean(document.querySelector('${ACTIVE} .studio-viewer-dock iframe')?.contentWindow)`,
    'real results viewer opens');
  for (const layout of ['Side by side', 'Stacked']) {
    await browser.clickButton(layout, ACTIVE);
    await browser.clickElement(`document.querySelector('${ACTIVE} .wb-split-divider')`, 'lone split divider');
    await browser.key('Home');
    await setCursor(browser, SLICE);
    await expectChoices(browser, ['normal', 'crinkle', 'triangulate']);
    await delay(150);
    await browser.key('ArrowDown');
    assert.equal(await browser.evaluate(`(() => {
      const option = document.querySelector('${POPUP} [aria-selected="true"]');
      if (option?.textContent !== 'crinkle') return false;
      const popup = option.closest('.sx-ed-popup').getBoundingClientRect();
      const editor = ${EDITOR}.element.getBoundingClientRect();
      return popup.left >= editor.left && popup.right <= editor.right + 1
        && popup.top >= editor.top && popup.bottom <= editor.bottom + 1;
    })()`), true, layout);
    if (evidence) await browser.screenshot(join(evidence, layout.toLowerCase().replaceAll(' ', '-') + '.png'));
    await browser.key('Escape');
  }
  assert.deepEqual(browser.exceptions, []);
});
