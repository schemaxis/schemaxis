// Copyright (C) 2026 David L. F. Gaden.
import {execFileSync} from 'node:child_process';
import assert from 'node:assert/strict';
import {test} from 'node:test';
import {launch} from './harness.mjs';

const currentWindow = '.window:not([hidden])';
const scene = '/scenes/0';
const camera = scene + '/images/0/cameras/0';
let yamlAvailable = true;
try { execFileSync(process.env.STUDIO_PYTHON || 'python3', ['-c', 'import ruamel.yaml'], {stdio: 'ignore'}); }
catch { yamlAvailable = false; }

test('Scene Overview reveals YAML source and opens, duplicates and deletes the selected settings', {timeout: 90000, skip: !yamlAvailable}, async () => {
  const session = await launch({provider: 'paraview'});
  try {
    await session.wait('window.studio?.store.get().server', 'Studio');
    await session.evaluate(`(async () => {
      const record = await studio.api.post('/api/documents', {action: 'new', provider: 'paraview',
        name: 'Scene source', format: 'yaml', source: ${JSON.stringify(`version: schemaxis/1
nodes:
  - id: body
    filter: sphere
scenes:
  - id: view
    visible:
      body: {}
    images:
      - id: screenshot
        cameras:
          - parallelScale: 2
`)}});
      await studio.refresh(); studio.openDocument(record.id);
      window.editor = studio.windows.active().window.editor;
    })()`);
    const row = `${currentWindow} .wb-comprehension [data-pointer="${camera}"]`;
    await session.wait(`document.querySelector('${row}')`, 'camera row');
    // A click selects the camera value in the YAML source.
    await session.clickSelector(row);
    assert.equal(await session.evaluate(`document.querySelector('${row}').getAttribute('aria-current')`), 'true');
    assert.match(await session.evaluate('editor.textarea.value.slice(editor.textarea.selectionStart, editor.textarea.selectionEnd)'), /parallelScale: 2/);
    assert.equal(await session.evaluate(`[...document.querySelectorAll('${currentWindow} .wb-overview-node.selected .wb-node-actions button')]
      .find(button => button.textContent === 'Delete').disabled`), true);
    const settings = `${currentWindow} .wb-editor-tools [data-action="edit-settings"]`;
    await session.clickSelector(settings);
    await session.wait(`document.querySelector('[aria-label="Edit Camera"]')`, 'camera creation settings');
    await session.key('Escape');
    // Moving the caret to the scene name selects the scene row.
    await session.evaluate(`editor.textarea.focus();
      const position = editor.textarea.value.indexOf('id: view') + 5;
      editor.textarea.setSelectionRange(position, position);`);
    await session.wait(`document.querySelector('${currentWindow} .wb-comprehension [data-pointer="${scene}"]').getAttribute('aria-current') === 'true'`, 'source to scene');
    await session.evaluate(`document.querySelector('${row}').click()`);
    assert.equal(await session.evaluate(`document.querySelector('${row}').getAttribute('aria-current')`), 'true');
    const action = text => session.evaluate(`[...document.querySelectorAll('${currentWindow} .wb-overview-node.selected .wb-node-actions button')]
      .find(button => button.textContent === '${text}').click()`);
    await action('Duplicate');
    await session.wait('editor.getDocument().scenes[0].images[0].cameras.length === 2', 'camera duplication');
    assert.equal(await session.evaluate('editor.getDocument().scenes[0].images[0].cameras[1].parallelScale'), 2);
    await action('Delete');
    await session.wait('editor.getDocument().scenes[0].images[0].cameras.length === 1', 'camera deletion');
    const imageRow = `${currentWindow} .wb-comprehension [data-pointer="/scenes/0/images/0"]`;
    if (await session.evaluate(`document.querySelector('${imageRow}').getAttribute('aria-current') !== 'true'`)) {
      await session.clickSelector(imageRow);
    }
    await action('Duplicate');
    await session.wait('editor.getDocument().scenes[0].images.length === 2', 'image duplication');
    const copied = await session.evaluate('editor.getDocument().scenes[0].images[1].id');
    assert.notEqual(copied, 'screenshot');
    await action('Edit');
    await session.wait(`document.querySelector('[aria-label="Image.id"]')`, 'copied image settings');
    await session.evaluate(`const id = document.querySelector('[aria-label="Image.id"]');
      id.value = 'screenshot'; id.dispatchEvent(new Event('input', {bubbles:true}));
      [...id.closest('form').querySelectorAll('button')].find(b => b.textContent === 'Apply changes').click();`);
    await session.wait(`document.querySelector('.operation-wizard > .operation-error')?.textContent.includes('already in use')`, 'duplicate image ID validation');
    await session.key('Escape');
    assert.equal(await session.evaluate('editor.getDocument().scenes[0].images[1].id'), copied);
    assert.equal(await session.evaluate('editor.undo()'), true);
    await session.wait('editor.getDocument().scenes[0].images.length === 1', 'undo copied image');
    assert.deepEqual(session.exceptions, []);
  } finally { await session.close(); }
});

test('read-only Workbench and Designer remain inspectable through role changes', {timeout: 90000}, async () => {
  const session = await launch({provider: 'paraview'});
  try {
    await session.wait('window.studio?.store.get().server', 'Studio');
    await session.evaluate(`(async () => {
      window.workbench = await studio.api.post('/api/documents', {action: 'new', provider: 'paraview', name: 'Input'});
      window.design = await studio.api.post('/api/documents', {action: 'new', provider: 'workflow-design', name: 'Design'});
      const post = studio.api.post.bind(studio.api), get = studio.api.get.bind(studio.api);
      studio.api.get = async (path, params) => {
        const result = await get(path, params);
        return path === '/api/state' ? {...result, busy:false, liveData:{enabled:true, loading:false}} : result;
      };
      window.mutations = [];
      window.residentLists = 0;
      studio.api.post = (path, body) => {
        if (body.action === 'live_data_list') {
          residentLists++;
          return new Promise(resolve => { window.resolveList = () => resolve({nodes:[{id:'one', loaded:true}]}); });
        }
        if (body.action === 'live_data_geometry') { mutations.push({path, body}); throw Error('Unexpected native display'); }
        if (['/api/authoring','/api/design','/api/run','/api/preview'].includes(path)
            && !['project','suggest_ports','validate_source'].includes(body.action)) mutations.push({path, body});
        return post(path, body);
      };
      window.role = async (role) => {
        const settings = await studio.api.post('/api/settings', {action: 'write', values: {role}, role: studio.role()});
        studio.store.set({settings});
      };
      await studio.refresh(); studio.openDocument(workbench.id, {readOnly: true});
    })()`);
    await session.wait('studio.windows.active().window.store?.get().record?.id === workbench.id', 'read-only Workbench');
    assert.equal(await session.evaluate('studio.windows.active().window.editor.textarea.readOnly'), true);
    await session.key('s', {modifiers: 2});
    const three = `${currentWindow} [role=tab][data-tab="3d"]`;
    await session.wait(`document.querySelector('${three}')`, 'Workbench viewer tabs');
    await session.clickSelector(three);
    assert.equal(await session.evaluate('residentLists'), 0);
    await session.evaluate(`(async () => {
      await role('admin'); studio.openDocument(design.id, {readOnly: true});
    })()`);
    await session.wait('studio.designers.get(design.id + ":read-only")?.model.store.get().projection', 'read-only Designer');
    await session.evaluate(`studio.designers.get(design.id + ':read-only').canvas.zoomBy(1.2);
      void studio.designers.get(design.id + ':read-only').actions.compile();`);
    await session.evaluate(`document.querySelector('${currentWindow} .dz-bottom [data-tab="source"]').click()`);
    assert.equal(await session.evaluate(`document.querySelector('${currentWindow} .dz-bottom [data-tab="source"]').getAttribute('aria-selected')`), 'true');
    await session.wait(`document.querySelector('${currentWindow} .dz-source-editor textarea')?.value.includes('workflow')`, 'read-only Designer source');
    assert.equal(await session.evaluate(`document.querySelector('${currentWindow} .dz-source-editor textarea').readOnly`), true);
    await session.evaluate('studio.openDocument(workbench.id)');
    await session.wait('studio.windows.active().window.store?.get().record?.id === workbench.id', 'editable Workbench');
    assert.equal(await session.evaluate('studio.windows.active().window.editor.textarea.readOnly'), false);
    await session.wait('residentLists === 1', 'resident list on Input');
    await session.evaluate("studio.windows.open('start')");
    await session.evaluate('resolveList()');
    await session.evaluate('studio.openDocument(workbench.id)');
    await session.wait('residentLists === 2', 'resident list after returning to Workbench');
    await session.evaluate('role("user")');
    await session.evaluate('resolveList()');
    assert.equal(await session.evaluate('studio.windows.active().window.editor.textarea.readOnly'), true);
    await session.key('s', {modifiers: 2});
    await session.evaluate('studio.openDocument(design.id)');
    await session.wait('studio.designers.get(design.id)?.model.store.get().projection', 'User opens Designer');
    assert.equal(await session.evaluate('studio.windows.active().window.isReadOnly()'), true);
    assert.deepEqual(await session.evaluate('mutations'), []);
    assert.deepEqual(session.exceptions, []);
  } finally { await session.close(); }
});

test('Live Data All and None only change checked nodes, and refresh preserves their choices', {timeout: 90000}, async () => {
  const session = await launch({provider: 'paraview'});
  try {
    await session.wait('window.studio?.store.get().server', 'Studio');
    await session.evaluate(`(async () => {
      const record = await studio.api.post('/api/documents', {action:'new', provider:'paraview', name:'Live selection',
        document:{version:'schemaxis/1', nodes:[{id:'one',filter:'sphere'},{id:'two',filter:'sphere'}],scenes:[]}});
      const post = studio.api.post.bind(studio.api);
      const waitForJob = studio.api.waitForJob.bind(studio.api);
      window.commands = [];
      window.displays = [];
      let displayResult;
      const nodes = [{id:'one', filter:'sphere', loaded:true},{id:'two', filter:'sphere', loaded:false}];
      studio.api.post = async (path, body) => {
        if (path !== '/api/spatial') return post(path, body);
        if (body.action === 'live_data_list') return {supported:true, enabled:true, nodes};
        if (body.action === 'live_data_geometry') {
          displays.push(body.node);
          displayResult = {node:body.node, draft:body.draft, geometry:{revision:1,
            objects:[{id:body.node, label:body.node, faces:[{id:'face', vertices:[[0,0,0],[1,0,0],[0,1,0]],
              triangles:[[0,1,2]]}]}]}};
          return {job:'live-data-display-fixture'};
        }
        commands.push([body.action, body.nodes]);
        if (body.action === 'live_data_load') {
          nodes[1].loaded = true;
          return {job:'live-data-selection-fixture'};
        }
        throw Error('Unexpected Live Data operation');
      };
      studio.api.waitForJob = (id, options) => {
        if (id === 'live-data-selection-fixture') return Promise.resolve({status:'succeeded',result:{}});
        if (id === 'live-data-display-fixture') return Promise.resolve({status:'succeeded',result:displayResult});
        return waitForJob(id, options);
      };
      await studio.refresh(); studio.openDocument(record.id);
    })()`);
    await session.wait(`document.querySelector('${currentWindow} [data-action="live"]')?.hidden === false`, 'Live Data control');
    await session.clickSelector(`${currentWindow} [data-action="live"]`);
    await session.wait(`document.querySelector('[aria-label="Load one"]')?.checked`, 'resident selection');
    const select = text => session.evaluate(`[...document.querySelectorAll('[aria-label="Live Data selection"][role="dialog"] button')]
      .find(button => button.textContent === '${text}').click()`);
    const checked = () => session.evaluate(`[...document.querySelectorAll('.live-data-nodes input:checked')].map(input => input.ariaLabel)`);
    await select('All');
    assert.deepEqual(await checked(), ['Load one','Load two']);
    await select('None');
    assert.deepEqual(await checked(), []);
    assert.deepEqual(await session.evaluate('commands'), []);
    await session.clickSelector('[aria-label="Load two"]');
    await select('Enable selected Live Data');
    await session.wait(`document.querySelector('[aria-label="Load two"]')?.closest('label').textContent.includes('loaded')`, 'refreshed loaded nodes');
    assert.deepEqual(await checked(), ['Load two']);
    await session.wait(`document.querySelector('${currentWindow} .wb-preview-dock .vw-viewer3d[data-state="ready"]')`, 'loaded node preview');
    assert.deepEqual(await session.evaluate('displays'), ['two']);
    assert.deepEqual(await session.evaluate('commands'), [['live_data_load',['two']]]);
    assert.deepEqual(session.exceptions, []);
  } finally { await session.close(); }
});

test('a single-scene adaptor disables scene actions that would break its collection limits', {timeout: 90000}, async () => {
  const session = await launch({provider: 'blender'});
  try {
    await session.wait('window.studio?.store.get().server', 'Studio');
    await session.evaluate(`(async () => {
      const record = await studio.api.post('/api/documents', {action: 'new', provider: 'blender', name: 'One scene',
        source: JSON.stringify({version:'schemaxis.blender/1', nodes:[], scenes:[{id:'still', visible:[], images:[]}]})});
      await studio.refresh(); studio.openDocument(record.id);
    })()`);
    const row = `${currentWindow} .wb-comprehension [data-pointer="/scenes/0"]`;
    await session.wait(`document.querySelector('${row}')`, 'scene overview');
    await session.clickSelector(row);
    assert.deepEqual(await session.evaluate(`[...document.querySelectorAll('${currentWindow} .wb-overview-node.selected .wb-node-actions button')]
      .filter(button => button.textContent !== 'Edit').map(button => [button.textContent, button.disabled])`),
      [['Duplicate', true], ['Delete', true]]);
    assert.deepEqual(session.exceptions, []);
  } finally { await session.close(); }
});
