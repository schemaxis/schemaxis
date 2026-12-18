// Copyright (C) 2026 David L. F. Gaden.
import assert from 'node:assert/strict';
import {test} from 'node:test';
import {launch} from './harness.mjs';

const dialog = '[...document.querySelectorAll(".dialog")].at(-1)';

async function setField(session, label, value) {
  await session.evaluate(`(() => {
    const field = ${dialog}.querySelector('[aria-label=' + JSON.stringify(${JSON.stringify(label)}) + ']');
    field.value = ${JSON.stringify(value)};
    field.dispatchEvent(new Event('input', {bubbles: true}));
    field.dispatchEvent(new Event('change', {bubbles: true}));
  })()`);
}

async function selectChoice(session, label, text) {
  await session.evaluate(`(() => {
    const field = ${dialog}.querySelector('[aria-label=' + JSON.stringify(${JSON.stringify(label)}) + ']');
    const option = [...field.options].find(item => item.textContent.startsWith(${JSON.stringify(text)}));
    if (!option) throw Error('Missing choice ' + ${JSON.stringify(text)});
    field.value = option.value;
    field.dispatchEvent(new Event('change', {bubbles: true}));
  })()`);
}

async function clickButton(session, label) {
  await session.evaluate(`[...${dialog}.querySelectorAll('button')].find(button =>
    button.textContent === ${JSON.stringify(label)} || button.getAttribute('aria-label') === ${JSON.stringify(label)}).click()`);
}

async function openEditor(session, name) {
  await session.evaluate(`window.editResult = null; void window.editNamedValue(studio, window.authored,
    {}).then(result => {
      window.editResult = result;
      if (result) window.authored = result.document;
    });`);
  await session.wait('document.querySelector(\'[aria-label="Variable name"]\')', 'named value form');
  if (name) await setField(session, 'Variable name', name);
}

async function insertVariable(session, input, name, property) {
  await clickButton(session, 'Expression tools for ' + input);
  await session.wait('document.querySelector(\'[aria-label="Variable to insert"]\')', 'expression catalogue');
  await setField(session, 'Find variables', name);
  await selectChoice(session, 'Variable to insert', name + ' ·');
  if (property) await selectChoice(session, 'Variable property or method', property + ' ·');
  await clickButton(session, 'Insert variable');
  await clickButton(session, 'Use expression');
}

test('author whole vectors and boxes, validate scalar components, and build a regular sweep', {timeout: 120000}, async () => {
  const session = await launch({provider: 'paraview'});
  try {
    await session.wait('window.studio?.store.get().server', 'Studio');
    await session.evaluate(`(async () => {
      const {editEntry} = await import('/windows/variables/forms.mjs');
      window.editNamedValue = editEntry;
      window.authored = {version:'schemaxis/1', nodes: [], dimensions:{ samples: 3 },
        definitions:{ 'model-wake':{$expr:'box(vector(0, 1, 2), vector(3, 4, 5))'},
          shouldExport:{$expr:'definitions.\`model-wake\`.volume > 0'}, status:{$expr:"'ready'"} }};

    })()`);
    const types = await session.evaluate(`(async () => {
      const {loadExpressionCatalogue} = await import('/editor/expression-editor.mjs');
      const catalogue = await loadExpressionCatalogue(studio.api, authored);
      return [catalogue.types.get('/definitions/shouldExport'), catalogue.types.get('/definitions/status')];
    })()`);
    assert.deepEqual(types, ['boolean', 'string']);

    const corners = {min: {$expr: 'definitions.\`model-wake\`.min'}, max: {$expr: 'definitions.\`model-wake\`.max'}};
    const authoredBox = await session.evaluate(`(async () => {
      const {literalEditor} = await import('/windows/variables/forms.mjs');
      const editor = literalEditor(${JSON.stringify(corners)});
      return {type: editor.element.querySelector('[aria-label="Value type"]').value,
        mode: editor.element.querySelector('[aria-label="Value entry mode"]').value, value: editor.read()};
    })()`);
    assert.deepEqual(authoredBox, {type: 'box', mode: 'whole', value: corners});

    await openEditor(session, 'sweepStart');
    await setField(session, 'Value type', 'vector');
    assert.equal(await session.evaluate(`${dialog}.querySelector('[aria-label="Value entry mode"]').value`), 'whole');
    await insertVariable(session, 'Value', 'definitions.`model-wake`', '.min');
    await session.wait(`${dialog}.querySelector('.variables-preview').textContent === 'Preview: [0,1,2]'`, 'whole vector preview');
    await setField(session, 'Value entry mode', 'components');
    assert.equal(await session.evaluate(`${dialog}.querySelector('[aria-label="Value entry mode"]').value`), 'whole');
    assert.match(await session.evaluate(`${dialog}.querySelector('[role="status"]').textContent`), /before switching to component entry/);
    await clickButton(session, 'Create value');
    await session.wait('window.editResult', 'whole vector saved');
    assert.deepEqual(await session.evaluate('authored.dimensions.sweepStart'), {$expr: 'definitions.`model-wake`.min'});

    await openEditor(session, 'sweepVolume');
    await setField(session, 'Value type', 'box');
    await clickButton(session, 'Expression tools for Value');
    await session.wait('document.querySelector(\'[aria-label="Function to insert"]\')', 'native expression functions');
    await selectChoice(session, 'Function to insert', 'union(box, …)');
    await clickButton(session, 'Insert function');
    assert.equal(await session.evaluate(`${dialog}.querySelector('[aria-label="Expression text"]').value`), 'union()');
    await setField(session, 'Find variables', 'model-wake');
    await selectChoice(session, 'Variable to insert', 'definitions.`model-wake` ·');
    await clickButton(session, 'Insert variable');
    await clickButton(session, 'Use expression');
    await clickButton(session, 'Create value');
    await session.wait('window.editResult', 'whole box saved');
    assert.deepEqual(await session.evaluate('authored.dimensions.sweepVolume'), {$expr: 'union(definitions.`model-wake`)'});

    await openEditor(session, 'byComponent');
    await setField(session, 'Value type', 'vector');
    await setField(session, 'Value entry mode', 'components');
    const choices = await session.evaluate(`[...${dialog}.querySelector('[aria-label="X source"]').options].map(option => option.textContent)`);
    assert.ok(choices.includes('model-wake.min.x · This document · scalar'));
    assert.ok(!choices.some(text => text.startsWith('model-wake ·') || text.startsWith('model-wake.min ·')));
    await setField(session, 'X', 'definitions.`model-wake`.min');
    await clickButton(session, 'Create value');
    await session.wait(`${dialog}.querySelector('[role="alert"]').textContent.includes('returns vector')`, 'scalar coordinate rejects vector');
    await selectChoice(session, 'X source', 'model-wake.min.x ·');
    await setField(session, 'Y', 'definitions.`model-wake`.min.Y');
    await setField(session, 'Value entry mode', 'whole');
    assert.deepEqual(JSON.parse(await session.evaluate(`${dialog}.querySelector('[aria-label="Value"]').value`)),
      [{$expr: 'definitions.`model-wake`.min.x'}, {$expr: 'definitions.`model-wake`.min.Y'}, 0]);
    await setField(session, 'Value entry mode', 'components');
    await clickButton(session, 'Create value');
    await session.wait('window.editResult', 'typed components saved');
    assert.deepEqual(await session.evaluate('authored.dimensions.byComponent'),
      [{$expr: 'definitions.`model-wake`.min.x'}, {$expr: 'definitions.`model-wake`.min.Y'}, 0]);

    await openEditor(session, 'sweepAcross');
    await setField(session, 'Value group', 'sweeps');
    await setField(session, 'Sweep sampling', 'series');
    await insertVariable(session, 'Sweep start', 'dimensions.sweepStart', '.y');
    await insertVariable(session, 'Sweep end', 'dimensions.sweepVolume', '.max.y');
    await insertVariable(session, 'Sweep count', 'dimensions.samples');
    await clickButton(session, 'Create value');
    await session.wait('window.editResult', 'regular sweep saved');
    assert.deepEqual(await session.evaluate('authored.sweeps'), [{name: 'sweepAcross', series: {
      start: {$expr: 'dimensions.sweepStart.y'}, end: {$expr: 'dimensions.sweepVolume.max.y'}, count: {$expr: 'dimensions.samples'}
    }}]);
    await session.evaluate(`(async () => {
      const {expressionEditor} = await import('/editor/expression-editor.mjs');
      const catalogue = new Promise(() => {});
      const control = expressionEditor({label: 'Delayed', value: 4, catalogue});
      document.body.append(control.element);
      control.element.querySelector('button').click();
    })()`);
    await clickButton(session, '+');
    assert.equal(await session.evaluate(`${dialog}.querySelector('[aria-label="Expression text"]').value`), ' + ');
    await session.key('z', {modifiers: 2});
    assert.equal(await session.evaluate(`${dialog}.querySelector('[aria-label="Expression text"]').value`), '4');
    await setField(session, 'Expression text', '4 + 2');
    await clickButton(session, 'Use expression');
    assert.equal(await session.evaluate(`document.querySelector('[aria-label="Delayed"]').value`), '4 + 2');
    assert.deepEqual(session.exceptions, []);
    assert.deepEqual(session.consoleErrors, []);
  } finally { await session.close(); }
});

test('create, group, reopen and bind observed point sweeps in Variables', {timeout: 120000}, async () => {
  const session = await launch({provider: 'paraview'});
  try {
    await session.wait('window.studio?.store.get().server', 'Studio');
    await session.evaluate(`(async () => {
      const {manageVariables, chooseValue} = await import('/windows/variables/panel.mjs');
      window.authored = {version: 'schemaxis/1', nodes: [{id:'mesh',filter:'wavelet'}, {id:'lineResult',filter:'line',
        options:{start:[0,0,0], end:[0,0,1]}}], dimensions:{
          front:{$expr:'extents(mesh)'}, samples:20,
          left:[{$expr:'front.min.x'}, {$expr:'front.min.y'}, {$expr:'front.min.z'}],
          right:[{$document:'/dimensions/left/0'}, {$expr:'front.max.y'}, {$document:'/dimensions/left/2'}],
          upperLeft:[{$document:'/dimensions/left/0'}, {$document:'/dimensions/left/1'}, {$expr:'front.max.z'}],
          upperRight:[{$document:'/dimensions/left/0'}, {$document:'/dimensions/right/1'}, {$document:'/dimensions/upperLeft/2'}]
        }};
      window.bindPoint = key => chooseValue(studio, {root:authored, pointer:'/nodes/1/options/'+key})
        .then(result => {if (result) window.authored = result.document;});
      void manageVariables(studio, {root:authored, commit:value => {window.authored=value;}});
    })()`);
    for (const [name, start, end] of [['bottomSweepo','left','right'], ['topSweepo','upperLeft','upperRight']]) {
      await clickButton(session, 'Create sweep…');
      await session.wait(`document.querySelector('[aria-label="Sync group"]')`, 'sweep fields');
      await setField(session, 'Variable name', name);
      await setField(session, 'Sweep start', 'dimensions.' + start);
      await setField(session, 'Sweep end', 'dimensions.' + end);
      await setField(session, 'Sync group', 'frontLine');
      if (name === 'topSweepo') {
        assert.deepEqual(await session.evaluate(`[...${dialog}.querySelector('[aria-label="Sync group"]').list.options].map(o=>o.value)`), ['frontLine']);
        await setField(session, 'Sweep count', '19');
        await clickButton(session, 'Create value');
        await session.wait(`${dialog}.querySelector('[role="alert"]').textContent.includes('same count')`, 'mismatched count refused');
      }
      await setField(session, 'Sweep count', 'dimensions.samples');
      await clickButton(session, 'Create value');
      await session.wait(`document.querySelector('[aria-label="Edit ${name}"]')`, 'sweep saved');
    }
    await clickButton(session, 'Edit topSweepo');
    await session.wait(`document.querySelector('[aria-label="Sync group"]')?.value === 'frontLine'`, 'group reopened');
    assert.equal(await session.evaluate(`${dialog}.querySelector('[aria-label="Sweep start"]').value`), 'dimensions.upperLeft');
    await clickButton(session, 'Apply value');
    await session.wait(`!document.querySelector('[aria-label="Sync group"]')`, 'edit applied');
    await clickButton(session, 'Apply changes');
    for (const [field, name] of [['start','bottomSweepo'], ['end','topSweepo']]) {
      await session.evaluate(`void bindPoint('${field}')`);
      const selector = `button[data-pointer="/definitions/${name}"]:enabled`;
      await session.wait(`document.querySelector('${selector}')?.textContent.includes('vector')`, 'vector binding available without data');
      await session.evaluate(`document.querySelector('${selector}').scrollIntoView({block:'center'})`);
      await session.clickSelector(selector);
      await clickButton(session, 'Use value');
      await session.wait(`authored.nodes[1].options.${field}.$document === '/definitions/${name}'`, 'point bound');
    }
    const listed = await session.evaluate(`studio.api.post('/api/spatial', {action:'spatial_list',input:authored})`);
    assert.equal(listed.states, 20);
    assert.deepEqual(listed.sweeps.map(axis => axis.id), ['sync:frontLine']);
    assert.deepEqual(session.exceptions, []);
    assert.deepEqual(session.consoleErrors, []);
  } finally { await session.close(); }
});
