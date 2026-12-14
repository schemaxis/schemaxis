// Copyright (C) 2026 David L. F. Gaden.
// Installed Studio and Explorer on a plane with known model coordinates.
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {mkdir, mkdtemp, readFile, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import test from 'node:test';

import {launchBrowser, startStudio, stopChild} from './core-harness.mjs';

const ACTIVE = '.window:not([hidden])';
const FORM = `${ACTIVE} .operation-form`;
const FRAME = `document.querySelector('${ACTIVE} .results-frame')`;
const VIEW = `${FRAME}?.contentWindow.artifactExplorer`;
const EDITOR = 'studio.windows.active().window.editor';
const PICK = `document.querySelector('${FORM} [aria-label="Pick options.origin"]')`;
const STATUS = `document.querySelector('${FORM} .operation-form-status').textContent`;
const ORIGIN = '/stages/0/document/nodes/1/options/origin';
const PLANE_CENTER = [12, 22, 30];

async function plane(folder) {
  await mkdir(folder);
  const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAAL0lEQVR4nGOQDLhDEjLf8owkxDBqwagFoxaMWjBqwagFoxaMWjBqwagFoxYMFQsA18EsW6DgS1YAAAAASUVORK5CYII=', 'base64');
  await writeFile(join(folder, 'plane.png'), png);
  await writeFile(join(folder, 'plane.png.metadata.json'), JSON.stringify({version: 'schemaxis.artifact-metadata/1',
    artifact: {file: 'plane.png', sha256: createHash('sha256').update(png).digest('hex')},
    spatial: {state: 'known', frame: 'model', units: 'm', corners: [[10, 24, 30], [14, 24, 30], [14, 20, 30], [10, 20, 30]]}}));
}

async function open(browser, path) {
  await browser.evaluate(`studio.windows.open('editor', {path: ${JSON.stringify(path)}})`);
  await browser.wait(`studio.windows.active()?.window.path() === ${JSON.stringify(path)}
    && ${EDITOR}.getValue().length > 0`, `open ${path}`);
}

async function edit(browser) {
  await browser.evaluate(`${EDITOR}.revealPointer('${ORIGIN}')`);
  await browser.clickButton('Edit in form', `${ACTIVE} .window-header`);
  await browser.wait(`Boolean(${PICK})`, 'origin pick control');
}

async function begin(browser) {
  await browser.clickElement(PICK, 'Pick options.origin');
  await browser.wait(`Boolean(${VIEW}.spaceState.request)`, 'Explorer accepts pick');
  return browser.evaluate(`${VIEW}.spaceState.request.id`);
}

async function snap(browser, name) {
  const target = process.env.STUDIO_PICK_EVIDENCE;
  if (target) await browser.screenshot(join(target, name + '.png'));
}

async function runInFrame(browser, frameId, expression) {
  const {executionContextId} = await browser.send('Page.createIsolatedWorld', {frameId, worldName: 's4-test'});
  const result = await browser.send('Runtime.evaluate', {contextId: executionContextId, expression});
  assert.equal(result.exceptionDetails, undefined);
}

async function framedMessage(browser, frameId, message, target = 'parent') {
  await runInFrame(browser, frameId, `${target}.postMessage(${JSON.stringify(message)}, parent.location.origin)`);
}

async function settle(browser) {
  await browser.evaluate('new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))');
}

async function layout(browser) {
  await settle(browser);
  return browser.evaluate(`(() => {
    const doc = ${FRAME}.contentDocument;
    const show = selector => doc.defaultView.getComputedStyle(doc.querySelector(selector)).visibility === 'visible';
    return {
      width: doc.querySelector('.center').getBoundingClientRect().width,
      frameWidth: doc.documentElement.clientWidth,
      sidebar: show('.sidebar'), inspector: show('.inspector'),
      preferences: localStorage.getItem('artifact.explorer.preferences'),
    };
  })()`);
}

async function planeTarget(browser) {
  await browser.wait(`Boolean(${VIEW}.view?.renderer?.planes.length)
    && [...${VIEW}.view.renderer.textures.values()].every(texture => texture.ready)`, 'plane rendered');
  await settle(browser);
  return browser.evaluate(`(() => {
    const frame = ${FRAME}.getBoundingClientRect();
    const view = ${VIEW}.view;
    const canvas = view.canvas.getBoundingClientRect();
    const [px, py] = view.renderer.project(${JSON.stringify(PLANE_CENTER)});
    const x = canvas.left + px, y = canvas.top + py;
    if (${FRAME}.contentDocument.elementFromPoint(x, y) !== view.canvas
      || document.elementFromPoint(frame.left + x, frame.top + y) !== ${FRAME}) {
      throw Error('Plane center is covered');
    }
    return [frame.left + x, frame.top + y];
  })()`);
}

test('installed Studio picks a known Explorer point into a guarded draft and applies one undoable edit', {
  skip: !process.env.STUDIO_INSTALLED || !process.env.STUDIO_FORMS_FIXTURES, timeout: 120000,
}, async () => {
  const root = await mkdtemp(join(tmpdir(), 'schemaxis-studio-pick-'));
  const original = await readFile(join(process.env.STUDIO_FORMS_FIXTURES, 'r3.json'), 'utf8');
  const path = join(root, 'document.json');
  const other = join(root, 'other.json');
  const folder = join(root, 'geometry');
  await Promise.all([writeFile(path, original), writeFile(other, original), plane(folder)]);
  const {server, url} = await startStudio({executable: process.env.STUDIO_INSTALLED, cwd: root,
    env: {...process.env, PYTHONNOUSERSITE: '1'}});
  const browser = await launchBrowser({width: Number(process.env.STUDIO_PICK_WIDTH || 1440), height: 960});
  try {
    await browser.navigate(url);
    await browser.wait('Boolean(window.studio)', 'Studio starts');
    await open(browser, path);
    await edit(browser);
    assert.equal(await browser.evaluate(`${PICK}.disabled`), true);
    assert.match(await browser.evaluate(`document.getElementById(${PICK}.getAttribute('aria-describedby')).textContent`),
      /Open run results/);
    assert.deepEqual(await browser.evaluate(`[...document.querySelectorAll('${FORM} button[aria-label^="Pick "]')]
      .map(button => button.getAttribute('aria-label'))`), ['Pick options.origin']);
    assert.equal(await browser.evaluate(`[...document.querySelectorAll('${FORM} .operation-field > div:first-child')]
      .find(label => label.querySelector('strong')?.textContent === 'id').textContent`), 'id · Required');

    const {id} = await browser.evaluate(`fetch('api/viewer', {method:'POST',
      headers:{'Content-Type':'application/json'}, body:JSON.stringify({folder:${JSON.stringify(folder)}})})
      .then(response => response.json())`);
    await browser.evaluate(`studio.windows.active().window.showResults(${JSON.stringify(id)})`);
    await browser.wait(`${VIEW}?.metaPending === 0 && ${VIEW}.collection?.items.some(item => item.spatial)
      && !${PICK}.disabled`, 'verified plane metadata and a ready Pick button');
    const viewerURL = await browser.evaluate(`${FRAME}.contentWindow.location.href`);
    const {frameTree} = await browser.send('Page.getFrameTree');
    const viewerFrame = frameTree.childFrames.find(({frame}) => frame.url === viewerURL).frame.id;
    const prior = await layout(browser);
    assert.deepEqual([prior.sidebar, prior.inspector], [true, true]);
    await snap(browser, '00-before-pick');

    const escaped = await begin(browser);
    const active = await layout(browser);
    console.log(JSON.stringify({viewport: await browser.evaluate('innerWidth'), prior, active}));
    assert.deepEqual([active.sidebar, active.inspector], [false, false]);
    assert.equal(active.frameWidth, prior.frameWidth);
    assert.ok(active.width > prior.width + 400, JSON.stringify({prior, active}));
    assert.equal(active.preferences, prior.preferences);
    await snap(browser, '00-first-pending');
    await browser.key('Escape');
    await browser.wait(`${VIEW}.spaceState.request === null && !${PICK}.disabled`, 'host Escape cancels Explorer');
    assert.deepEqual(await layout(browser), prior);
    assert.equal(await browser.evaluate(`${EDITOR}.getValue()`), original);

    await begin(browser);
    await browser.evaluate(`${VIEW}.view.canvas.focus()`);
    await browser.key('Escape');
    await browser.wait(`${VIEW}.spaceState.request === null && !${PICK}.disabled`, 'viewer Escape cancels Studio');
    assert.deepEqual(await layout(browser), prior);
    assert.equal(await browser.evaluate(`${EDITOR}.getValue()`), original);

    const moved = await begin(browser);
    await browser.evaluate(`${EDITOR}.revealPointer('/stages/0/document/nodes/0/id')`);
    await browser.wait(`${VIEW}.spaceState.request === null && !${PICK}.disabled`, 'source selection cancels Explorer');
    assert.deepEqual(await layout(browser), prior);
    assert.notEqual(moved, escaped);
    assert.equal(await browser.evaluate(`${EDITOR}.getValue()`), original);

    await begin(browser);
    await open(browser, other);
    await browser.wait(`[...document.querySelectorAll('.results-frame')]
      .every(frame => frame.contentWindow.artifactExplorer?.spaceState.request === null)`, 'file switch cancels Explorer');
    assert.equal(await browser.evaluate(`${EDITOR}.getValue()`), original);
    await open(browser, path);
    await edit(browser);
    assert.deepEqual(await layout(browser), prior);

    const pending = await begin(browser);
    await browser.wait(`Boolean(${VIEW}.view?.renderer?.planes.length)
      && [...${VIEW}.view.renderer.textures.values()].every(texture => texture.ready)`, 'plane rendered');
    await browser.evaluate(`window.pickMessages = [];
      addEventListener('message', event => {
        if (event.source === ${FRAME}.contentWindow && event.origin === location.origin) pickMessages.push(event.data);
      });
      const sibling = document.createElement('iframe');
      sibling.hidden = true;
      sibling.src = 'about:blank';
      document.body.append(sibling);`);
    const pages = (await browser.send('Page.getFrameTree')).frameTree.childFrames;
    const sibling = pages.find(({frame}) => frame.url === 'about:blank').frame.id;
    await framedMessage(browser, sibling, {type: 'artifact-pick', id: pending, point: [99, 99, 99]});
    await framedMessage(browser, sibling, {type: 'artifact-pick-cancel', id: pending},
      `parent.document.querySelector('.results-frame').contentWindow`);
    await framedMessage(browser, viewerFrame, {type: 'artifact-pick', id: escaped, point: [99, 99, 99]});
    await framedMessage(browser, viewerFrame, {type: 'artifact-pick-cancel', id: moved});
    await runInFrame(browser, viewerFrame, `parent.postMessage(
      {type: 'artifact-pick', id: ${pending}, point: [99, , 99]}, parent.location.origin)`);
    await browser.wait(`pickMessages.some(message => message.type === 'artifact-pick' && message.id === ${pending}
      && !(1 in message.point))`, 'correlated sparse point reaches the parent');
    await browser.evaluate(`${FRAME}.contentWindow.postMessage({type:'artifact-pick-cancel', id: ${moved}}, location.origin)`);
    await settle(browser);
    assert.equal(await browser.evaluate(`${VIEW}.spaceState.request.id`), pending);
    assert.match(await browser.evaluate(STATUS), /Pick a point/);
    assert.equal(await browser.evaluate(`${EDITOR}.getValue()`), original);
    assert.equal(await browser.evaluate(`document.querySelector('${FORM} input[aria-label="options.origin.1"]:not([hidden])').value`),
      '{"$expr":"position"}');
    await snap(browser, '01-plane-awaiting-point');

    const target = await planeTarget(browser);
    await browser.click(...target);
    await browser.wait(`${STATUS} === 'Point added to the draft.'`, 'genuine viewer reply fills the draft');
    assert.deepEqual(await layout(browser), prior);
    const answer = await browser.evaluate(`pickMessages.find(message => message.type === 'artifact-pick'
      && message.id === ${pending} && message.source?.name === 'plane.png')`);
    assert.equal(answer.source.name, 'plane.png');
    for (let axis = 0; axis < 3; axis += 1) {
      assert.ok(Math.abs(answer.point[axis] - PLANE_CENTER[axis]) < 0.03, JSON.stringify(answer));
    }
    await framedMessage(browser, viewerFrame, {type: 'artifact-pick', id: pending, point: [77, 77, 77]});
    await settle(browser);
    assert.equal(await browser.evaluate(`${EDITOR}.getValue()`), original);
    await snap(browser, '02-point-in-draft');

    await browser.evaluate(`${EDITOR}.revealPointer('/stages/0/document/nodes/2/id')`);
    await browser.clickButton('Edit in form', `${ACTIVE} .window-header`);
    await browser.wait(`${STATUS}.includes('Apply or close this draft')`, 'second Edit preserves dirty draft');
    assert.equal(await browser.evaluate(`document.querySelector('${FORM} header strong').textContent`), 'Edit "cut"');
    await browser.clickButton('Find operation', `${ACTIVE} .window-header`);
    await browser.wait(`Boolean(document.querySelector('.operation-search input'))`, 'operation search opens');
    await browser.type('slice');
    const row = `[...document.querySelectorAll('.operation-result')]
      .find(button => button.querySelector('strong')?.textContent === 'slice')`;
    await browser.wait(`Boolean(${row})`, 'search finds slice');
    await browser.clickElement(row, 'slice search result');
    await browser.clickButton('Add to document', `${ACTIVE} .operation-help`);
    assert.match(await browser.evaluate(STATUS), /Apply or close this draft/);
    assert.equal(await browser.evaluate(`document.querySelector('${FORM} header strong').textContent`), 'Edit "cut"');
    await browser.clickButton('Apply', FORM);
    await browser.wait(`document.querySelector('${FORM}').hidden`, 'one accepted source edit');
    const updated = await browser.evaluate(`${EDITOR}.getValue()`);
    const expected = JSON.parse(original);
    expected.stages[0].document.nodes[1].options.origin = answer.point;
    assert.deepEqual(JSON.parse(updated), expected);
    assert.equal(updated, original.replace('[0, {"$expr": "position"}, 1]', `[${answer.point.join(', ')}]`));
    console.log(JSON.stringify({fixturePlaneCenter: PLANE_CENTER, screen: target, point: answer.point, source: answer.source,
      ignored: ['other frame', 'stale point', 'stale cancellation', 'sparse point', 'duplicate point']}));
    await snap(browser, '03-applied-point');
    assert.equal(await browser.evaluate(`${EDITOR}.undo()`), true);
    assert.equal(await browser.evaluate(`${EDITOR}.getValue()`), original);

    await edit(browser);
    await browser.clickElement(`[...${PICK}.closest('.operation-field').querySelectorAll('button')]
      .find(button => button.textContent === 'Edit whole value')`, 'edit whole origin');
    const reopened = await begin(browser);
    const reopenedTarget = await planeTarget(browser);
    await browser.click(...reopenedTarget);
    await browser.wait(`${STATUS} === 'Point added to the draft.'`, 'a second point is pending in the form');
    const reopenedAnswer = await browser.evaluate(`pickMessages.find(message => message.type === 'artifact-pick'
      && message.id === ${reopened} && message.source?.name === 'plane.png')`);
    for (let axis = 0; axis < 3; axis += 1) {
      assert.ok(Math.abs(reopenedAnswer.point[axis] - PLANE_CENTER[axis]) < 0.03, JSON.stringify(reopenedAnswer));
    }
    assert.deepEqual(await browser.evaluate(`JSON.parse(document.querySelector(
      '${FORM} input[aria-label="options.origin"]').value)`), reopenedAnswer.point);
    console.log(JSON.stringify({reopenedTarget, point: reopenedAnswer.point}));
    await snap(browser, '04-reopened-draft');
    await browser.clickElement(`document.querySelector('${FORM} [aria-label="Close operation form"]')`, 'close draft');
    assert.equal(await browser.evaluate(`${EDITOR}.getValue()`), original);

    await edit(browser);
    await browser.evaluate(`${FRAME}.contentDocument.querySelector('[aria-label="Show this stack"]').click()`);
    await browser.wait(`!${VIEW}.view.pickable()`, 'last geometry hidden');
    await browser.clickElement(PICK, 'Pick with no geometry');
    await browser.wait(`${STATUS}.includes('no slice or model is shown in 3D')`,
      'Explorer reports no pickable geometry');
    assert.deepEqual(await layout(browser), prior);
    assert.equal(await browser.evaluate(`${EDITOR}.getValue()`), original);

    await browser.evaluate(`${FRAME}.contentDocument.querySelector('[aria-label="Show this stack"]').click();
      ${FRAME}.contentDocument.querySelector('[aria-label="Show or hide the sidebar"]').click()`);
    await browser.wait(`${VIEW}.view.pickable()`, 'geometry visible again');
    const chosen = await layout(browser);
    assert.deepEqual([chosen.sidebar, chosen.inspector], [false, true]);
    assert.equal(JSON.parse(chosen.preferences).sidebar, false);

    await begin(browser);
    assert.equal((await layout(browser)).preferences, chosen.preferences);
    await browser.evaluate(`${FRAME}.contentWindow.postMessage(
      {type: 'artifact-pick-request', id: 'unsupported', kind: 'box'}, location.origin)`);
    await browser.wait(`pickMessages.some(message => message.type === 'artifact-pick-cancel'
      && message.id === 'unsupported' && message.reason.includes('not supported'))
      && ${VIEW}.spaceState.tool === null && !${PICK}.disabled`, 'unsupported request restores the prior layout');
    assert.deepEqual(await layout(browser), chosen);

    await begin(browser);
    await browser.evaluate(`${FRAME}.contentDocument.querySelector('nav[aria-label="View"] button[title="Files (1)"]').click()`);
    await browser.wait(`${VIEW}.spaceState.request === null && !${PICK}.disabled`, 'Explorer view switch cancels the request');
    assert.deepEqual(await layout(browser), chosen);

    await begin(browser);
    await browser.clickElement(`document.querySelector('${FORM} [aria-label="Close operation form"]')`, 'close while pending');
    await browser.wait(`document.querySelector('${FORM}').hidden && ${VIEW}.spaceState.request === null`,
      'form close cancels the request');
    assert.deepEqual(await layout(browser), chosen);
    assert.equal(await browser.evaluate(`${EDITOR}.getValue()`), original);
    await snap(browser, '05-custom-layout-restored');
    assert.deepEqual(browser.exceptions, []);
  } finally {
    await browser.close();
    await stopChild(server);
    await rm(root, {recursive:true, force:true});
  }
});
