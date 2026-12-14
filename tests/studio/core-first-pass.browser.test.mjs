// Copyright (C) 2026 David L. F. Gaden.
// Studio's first pass on the core, through its ordinary controls in a real browser:
// R1 opened, checked and planned; `$fill` drafts refused and filled; a lone document
// corrected and run; two runs at once, one stopped; the other's output read in the
// embedded viewer; a run outliving Studio; a parameters form saved and run. Every
// outcome is also read from the run folders themselves. Then the ordinary file
// cases beside it: a neighbouring `.part` file survives a save, Save as moves the
// tab to the new file, and a run of `case-fine.json` is not shown as `case.json`'s.
//
//   node --test tests/studio/core-first-pass.browser.test.mjs

import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {cp, mkdtemp, readdir, readFile, rm, stat, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {basename, join} from 'node:path';
import test from 'node:test';

import {REPOSITORY, delay, launchBrowser, startStudio, stopChild} from './core-harness.mjs';
import {parametersDocument} from '../../src/schemaxis_studio/web/windows/parameters.mjs';

const R1 = join(REPOSITORY, 'core', 'reference', 'r1');
const ACTIVE = '.window:not([hidden])';
const RUN_WAIT = 60000;      // well inside the fixture's own bound of 120 s

function log(message) {
  console.log(`# ${message}`);
}

async function exists(path) {
  try {
    await stat(path);
    return true;
  } catch {
    return false;
  }
}

async function record(folder) {
  return JSON.parse(await readFile(join(folder, 'run.json'), 'utf-8'));
}

async function runFolders(directory) {
  const runs = join(directory, 'runs');
  if (!await exists(runs)) return [];
  return (await readdir(runs)).sort().map((name) => join(runs, name));
}

async function until(check, description, timeout = RUN_WAIT) {
  const deadline = Date.now() + timeout;
  for (;;) {
    try {
      const value = await check();
      if (value) return value;
    } catch {
      // A record being replaced is read again.
    }
    if (Date.now() > deadline) throw new Error(`Timed out: ${description}`);
    await delay(100);
  }
}

/** box.m4 that holds the make job until `release` exists; a timeout fails the job. */
function heldBox(release) {
  return `syscmd(\`i=0; while [ ! -e ${release} ]; do i=$((i+1)); [ $i -gt 1200 ] && exit 3; sleep 0.1; done')`
    + 'ifelse(sysval, `0\', `\', `m4exit(`1\')\')dnl\nbox height HEIGHT width WIDTH\n';
}

/** Choose a file in Studio's own Open or Save window by typing its full path. */
async function chooseInDialog(s, path) {
  await s.wait('document.querySelector(".file-dialog [aria-label=\\"File name\\"]")', 'file window');
  await s.clickElement('document.querySelector(".file-dialog [aria-label=\\"File name\\"]")', 'file name');
  await s.evaluate('document.querySelector(".file-dialog [aria-label=\\"File name\\"]").select()');
  await s.type(path);
  await s.key('Enter');
  await s.wait('!document.querySelector(".file-dialog")', 'file window closed');
}

async function openFile(s, path) {
  await s.clickButton('Open…', '.topbar');
  await chooseInDialog(s, path);
  await s.wait(`(() => { const a = studio.windows.active(); return a?.type === 'editor'
    && a.window.path() === ${JSON.stringify(path)} && a.window.editor.getValue().length > 0; })()`, `${path} open`);
}

const editorText = (s) => s.evaluate('studio.windows.active().window.editor.getValue()');

async function selectInEditor(s, text, {offset = 0, length = text.length} = {}) {
  const found = await s.evaluate(`(() => { const t = document.querySelector('${ACTIVE} textarea.sx-ed-input');
    const at = t.value.indexOf(${JSON.stringify(text)}); if (at < 0) return false; t.focus();
    t.setSelectionRange(at + ${offset}, at + ${offset + length}); return true; })()`);
  assert.ok(found, `editor holds ${text}`);
}

const problems = (s, path) => s.evaluate(`studio.notify.store.get().problems
  .filter((entry) => entry.source?.path === ${JSON.stringify(path)}).map((entry) => ({code: entry.code,
    location: entry.location, body: entry.body}))`);

async function press(s, label) {
  await s.clickButton(label, `${ACTIVE} .window-header`);
}

async function checkAnswered(s, path, before) {
  await s.wait(`studio.notify.store.get().log.length > ${before}`, `Check answered for ${path}`);
}

const logLength = (s) => s.evaluate('studio.notify.store.get().log.length');

async function save(s) {
  await press(s, 'Save');
  await s.wait(`!studio.windows.active().window.isDirty()`, 'saved');
}

async function check(s, path) {
  const before = await logLength(s);
  await press(s, 'Check');
  await checkAnswered(s, path, before);
  return problems(s, path);
}

async function fillNext(s, value) {
  await s.wait(`document.querySelector('${ACTIVE} .sx-fill-popover:not([hidden]) .sx-fill-value') === document.activeElement`,
    'fill control focused');
  await s.type(value);
  await s.key('Enter');
}

/** Page coordinates of the centre of an element inside the viewer's frame. */
async function inFrame(s, frame, element) {
  return s.evaluate(`(() => { const f = ${frame}.getBoundingClientRect(); const t = ${element};
    t.scrollIntoView({block: 'nearest'}); const r = t.getBoundingClientRect();
    return [f.x + r.x + r.width / 2, f.y + r.y + r.height / 2]; })()`);
}

/** The page expression for a run's row in the Runs view. */
function runRow(folder, rest = '') {
  return `document.querySelector(${JSON.stringify(`.run-row[data-folder="${folder}"]${rest}`)})`;
}

const rows = (s) => s.evaluate(`[...document.querySelectorAll('.run-row')].map((row) => ({folder: row.dataset.folder,
  status: row.dataset.status, written: row.querySelector('.run-written').textContent}))`);

/** What Studio shows of runs: each row's folder and file, the tabs marked as going, the Stop buttons
 * offered and the status bar's count. */
const runsShown = (s) => s.evaluate(`({rows: [...document.querySelectorAll('.run-row')].map((row) =>
  [row.dataset.folder, row.querySelector('.when').textContent]), marked: [...document.querySelectorAll('.tab')]
  .filter((tab) => tab.querySelector('.run-mark')).map((tab) => tab.querySelector('.label').textContent),
  stops: document.querySelectorAll('.run-row .run-stop:not([disabled])').length,
  footer: document.querySelector('.statusbar button:nth-child(2)').textContent.trim()})`);

const editorPaths = (s) => s.evaluate(`[...studio.windows.instances.values()].filter((i) => i.type === 'editor')
  .map((i) => i.window.path()).sort()`);

async function closeTab(s, label) {
  await s.clickElement(`[...document.querySelectorAll('.tab')].find((tab) =>
    tab.querySelector('.label').textContent === ${JSON.stringify(label)})?.querySelector('.tab-close')`, `close ${label}`);
  await s.wait(`![...document.querySelectorAll('.tab .label')].some((l) => l.textContent === ${JSON.stringify(label)})`,
    `${label} closed`);
}

test('parameters keep each variable in its own section', () => {
  assert.deepEqual(parametersDocument([{section: 'dimensions', name: 'cells', value: 80},
    {section: 'settings', name: 'height', value: undefined}, {section: 'definitions', name: 'scale', value: 3}]),
  {version: 'schemaxis.parameters/1', dimensions: {cells: 80}, definitions: {scale: 3}});
});

test('Studio first pass on the core, in the browser', {timeout: 280000}, async () => {
  const work = await mkdtemp(join(tmpdir(), 'studio-b1-'));
  const release = join(work, 'release');
  let studio = null;
  let s = null;
  try {
    const edit = join(work, 'r1-edit');
    const r1 = join(work, 'r1');
    const lone = join(work, 'lone');
    await cp(R1, edit, {recursive: true});
    await cp(R1, r1, {recursive: true});
    await cp(R1, lone, {recursive: true});
    await writeFile(join(r1, 'box.m4'), heldBox(release));
    const original = await readFile(join(R1, 'template.json'));
    const digest = createHash('sha256').update(original).digest('hex');

    studio = await startStudio();
    s = await launchBrowser();
    await s.navigate(studio.url);
    await s.wait('window.studio && document.querySelector(".tab")', 'Studio shell');

    // 1. R1: open, check, plan; two $fill markers saved, reopened, refused, then filled.
    const template = join(edit, 'template.json');
    await openFile(s, template);
    assert.deepEqual(await check(s, template), [], 'R1 checks with no problems');
    assert.equal(await s.evaluate('studio.notify.store.get().log.at(-1).title'), 'Check found no problems');
    await press(s, 'Plan');
    await s.wait('document.querySelector(".plan-summary")', 'plan shown');
    assert.match(await s.evaluate('document.querySelector(".plan-summary strong").textContent'), /^1 state, 5 jobs$/);
    assert.equal(await s.evaluate('document.querySelectorAll(".plan-job").length'), 5);
    log('step 1: R1 opened through the file window, Check shows no problems, Plan shows 1 state and 5 jobs');

    await selectInEditor(s, '"height": 5', {offset: 10, length: 1});
    await s.type('{"$fill": "height"}');
    await selectInEditor(s, '"width": 2', {offset: 9, length: 1});
    await s.type('{"$fill": "width"}');
    await save(s);
    const draft = JSON.parse(await readFile(template, 'utf-8'));
    assert.deepEqual(draft.settings, {height: {$fill: 'height'}, width: {$fill: 'width'}, source: 'box.m4'});
    await s.clickElement(`document.querySelector('.tab[aria-selected="true"] .tab-close')`, 'close tab');
    await s.wait(`![...studio.windows.instances.values()].some((i) => i.params.path === ${JSON.stringify(template)})`,
      'tab closed');
    await openFile(s, template);
    await s.wait(`document.querySelector('${ACTIVE} .sx-fill-badge:not([hidden])')?.textContent === '2 values to fill'`,
      'two values to fill');
    const refused = await check(s, template);
    assert.deepEqual(refused.map((p) => [p.code, p.location]),
      [['UNFILLED_VALUE', '/settings/height'], ['UNFILLED_VALUE', '/settings/width']]);
    assert.equal(await s.evaluate(`document.querySelectorAll('.panel .panel-row').length`), 2,
      'Problems lists both locations');
    const beforeRun = await logLength(s);
    await press(s, 'Run');
    await s.wait(`studio.notify.store.get().log.length > ${beforeRun}`, 'run refused');
    assert.deepEqual((await problems(s, template)).map((p) => p.location), ['/settings/height', '/settings/width']);
    await delay(500);
    assert.equal(await exists(join(edit, 'runs')), false, 'no run was started');
    log('step 1: two $fill markers saved and reopened; Check and Run refused at both places; no run folder');

    await s.clickElement(`document.querySelector('${ACTIVE} .sx-fill-badge')`, 'fill badge');
    await fillNext(s, '5');
    await s.clickButton('Done', `${ACTIVE} .sx-fill-popover`);
    await save(s);
    assert.deepEqual((await check(s, template)).map((p) => p.location), ['/settings/width'], 'the second still blocks');
    await s.clickElement(`document.querySelector('${ACTIVE} .sx-fill-badge')`, 'fill badge');
    await fillNext(s, '2');
    await s.wait(`document.querySelector('${ACTIVE} .sx-fill-badge').hidden`, 'nothing left to fill');
    await save(s);
    assert.deepEqual(await check(s, template), [], 'filled draft checks');
    const filled = JSON.parse(await readFile(template, 'utf-8'));
    assert.equal(filled.settings.height, 5);
    assert.equal(filled.settings.width, 2);
    assert.equal(typeof filled.settings.height, 'number');
    assert.equal(typeof filled.settings.width, 'number');
    assert.deepEqual(await readFile(template), original, 'filled back to the distributed text');
    log('step 1: filled one control, second still refused; filled both, Check passes; saved values are numbers 5 and 2');

    // 2. A lone document: a fault at /stages/0/document/command shown at /command.
    const loneDocument = join(lone, 'echo.json');
    await writeFile(loneDocument, '{\n "version": "schemaxis.command/1",\n "command": [],\n "stdout": "out.txt",\n'
      + ' "outputs": {"text": {"path": "out.txt", "type": "text"}}\n}\n');
    await openFile(s, loneDocument);
    assert.deepEqual(await s.evaluate('[...document.querySelectorAll(".tabs .tab .label")].map((l) => l.textContent)'),
      ['Start', 'template.json', 'echo.json'], 'Start and two files in tabs');
    const fault = await check(s, loneDocument);
    assert.deepEqual(fault.map((p) => [p.code, p.location]), [['INVALID_COMMAND', '/command']]);
    await s.clickButton('Show in input', '.panel');
    const selected = await s.evaluate(`(() => { const t = document.querySelector('${ACTIVE} textarea.sx-ed-input');
      return t.value.slice(t.selectionStart, t.selectionEnd); })()`);
    assert.equal(selected, '[]', 'Show in input selects the command field');
    await s.type('["echo", "lone document"]');
    await save(s);
    assert.deepEqual(await check(s, loneDocument), []);
    await press(s, 'Run');
    const [loneRun] = await until(async () => (await runFolders(lone)).length === 1 && runFolders(lone), 'lone run folder');
    await s.wait(`studio.notify.store.get().log.some((entry) => entry.title === 'Run started' &&
      entry.body === ${JSON.stringify(basename(loneRun))})`, 'Studio answered the lone Run request');
    await until(async () => (await record(loneRun)).status === 'complete', 'lone run complete');
    assert.equal(await readFile(join(loneRun, 'outputs', 'document', 'out.txt'), 'utf-8'), 'lone document\n');
    assert.deepEqual((await readdir(lone)).filter((name) => name.endsWith('.stage.json')), [], 'no stage file left');
    await s.wait(runRow(loneRun, '[data-status="complete"]'), 'lone run row complete');
    log('step 2: lone document fault shown at /command, Show in input selects [], corrected, run, out.txt read');

    // 3. Two runs of the unchanged R1 template at once; A stopped, B released.
    const held = join(r1, 'template.json');
    await openFile(s, held);
    await press(s, 'Run');
    await until(async () => (await runFolders(r1)).length === 1, 'first run folder');
    await press(s, 'Run');
    const [a, b] = await until(async () => {
      const folders = await runFolders(r1);
      return folders.length === 2 && folders;
    }, 'second run folder');
    assert.notEqual(a, b);
    await until(async () => (await record(a)).status === 'running' && (await record(b)).status === 'running',
      'both records running');
    await s.wait(`document.querySelectorAll('.run-row[data-status="running"]').length === 2`, 'two running rows');
    await s.wait(`document.querySelector('.tab[aria-selected="true"] .run-mark')`, 'run mark on the tab');
    for (const folder of [a, b]) {
      await until(async () => {
        const row = (await rows(s)).find((item) => item.folder === folder);
        return row && row.written && row.written === (await record(folder)).written;
      }, `row of ${folder} shows its record's time`);
    }
    log('step 3: two run folders with running records, two running rows with recorded times, run mark on the tab');

    await s.clickElement(runRow(a, ' .run-stop'), 'stop A');
    await until(async () => (await record(a)).status === 'stopped', 'A stopped', 30000);
    assert.equal((await record(b)).status, 'running', 'B still running after A stopped');
    await writeFile(release, '');
    await until(async () => (await record(b)).status === 'complete', 'B complete');
    assert.equal((await record(b)).fault, undefined);
    await s.wait(`${runRow(b, '[data-status="complete"]')} && ${runRow(a, '[data-status="stopped"]')}`,
      'rows show stopped and complete');
    await s.wait(`!document.querySelector('.tab .run-mark')`, 'run mark gone');
    log('step 3: A stopped from its row while B ran; B released and complete');

    // 4. B's results in the embedded standalone viewer; the three layouts.
    await s.clickElement(runRow(b, ' .run-results'), 'B results');
    const frame = `document.querySelector('${ACTIVE} iframe.results-frame')`;
    const inside = (selector) => `${frame}?.contentDocument?.querySelector(${JSON.stringify(selector)})`;
    await s.wait(inside('.tree-row[title$="/outputs"]'), 'the run\'s outputs folder in the viewer');
    if (!await s.evaluate(`Boolean(${inside('.tree-row[title$="/outputs/make"]')})`)) {
      await s.click(...await inFrame(s, frame, inside('.tree-row[title$="/outputs"] .twisty')));
    }
    await s.wait(inside('.tree-row[title$="/outputs/make"]'), 'the make folder in the viewer');
    await s.click(...await inFrame(s, frame, inside('.tree-row[title$="/outputs/make"] .name')));
    await s.wait(inside('.tile[title$="/make/box.txt"]'), 'make publication in the viewer');
    await s.click(...await inFrame(s, frame, inside('.tile[title$="/make/box.txt"]')), {clickCount: 2});
    await s.wait(`${frame}.contentDocument.querySelector('.text-line')`, 'text shown in the viewer');
    const shown = await s.evaluate(`[...${frame}.contentDocument.querySelectorAll('.text-line')]
      .map((line) => line.lastElementChild.textContent)`);
    assert.equal(shown[0], 'box height 5 width 2', 'the viewer shows the make publication of B');
    assert.ok(shown.slice(1).every((line) => line.trim() === ''), 'and nothing else but its final newline');
    assert.equal(await readFile(join(b, 'outputs', 'make', 'box.txt'), 'utf-8'), 'box height 5 width 2\n');

    const geometry = `(() => {
      const pane = document.querySelector('${ACTIVE} .wb-panels > .wb-editor-host');
      const e = pane.getBoundingClientRect();
      const editor = pane.querySelector('.studio-editor-host');
      const body = editor.getBoundingClientRect();
      const controls = pane.querySelector('.schema-pane-controls').getBoundingClientRect();
      const d = document.querySelector('${ACTIVE} .studio-viewer-dock'); const v = d.getBoundingClientRect();
      return {dock: !d.hidden && v.width > 0 && v.height > 0, e: [e.left, e.top, e.right, e.bottom],
        editorFits: getComputedStyle(editor).visibility === 'visible' && body.width > 0 && body.height > 0
          && body.left >= e.left && body.right <= e.right && body.bottom <= e.bottom
          && body.top >= e.top && controls.height > 0 && body.top >= controls.bottom,
        v: [v.left, v.top, v.right, v.bottom]}; })()`;
    let place = await s.evaluate(geometry);
    assert.ok(place.dock && place.e[2] <= place.v[0] + 1 && Math.abs(place.e[1] - place.v[1]) < 2, 'side by side');
    assert.ok(place.editorFits, 'editor fits below Source/Schema controls side by side');
    await s.clickElement(`document.querySelector('${ACTIVE} [data-layout="stacked"]')`, 'stacked');
    place = await s.evaluate(geometry);
    assert.ok(place.dock && place.e[3] <= place.v[1] + 1 && Math.abs(place.e[0] - place.v[0]) < 2, 'stacked');
    assert.ok(place.editorFits, 'editor fits below Source/Schema controls when stacked');
    await s.clickElement(`document.querySelector('${ACTIVE} [data-layout="editor"]')`, 'editor only');
    place = await s.evaluate(geometry);
    assert.ok(!place.dock && place.e[2] - place.e[0] > 1000, 'editor only');
    assert.ok(place.editorFits, 'editor fits below Source/Schema controls with the viewer hidden');
    await s.clickElement(`document.querySelector('${ACTIVE} [data-layout="side-by-side"]')`, 'side by side');
    place = await s.evaluate(geometry);
    assert.ok(place.dock && place.e[2] <= place.v[0] + 1, 'side by side again');
    assert.ok(place.editorFits, 'editor fits below Source/Schema controls side by side again');
    for (const folder of [a, b]) {
      const disk = await record(folder);
      const row = (await rows(s)).find((item) => item.folder === folder);
      assert.deepEqual([row.status, row.written], [disk.status, disk.written], `row of ${folder} agrees with run.json`);
    }
    log('step 4: viewer beside the editor shows "box height 5 width 2"; editor only, side by side and stacked; rows agree with records');

    // Decision 28: a run outlives Studio.
    await rm(release);
    await press(s, 'Run');
    const c = await until(async () => (await runFolders(r1)).find((folder) => folder !== a && folder !== b), 'run C');
    await until(async () => (await record(c)).status === 'running', 'C running');
    await stopChild(studio.server);
    assert.ok(studio.server.exitCode !== null || studio.server.signalCode !== null, 'Studio closed');
    await delay(500);
    assert.equal((await record(c)).status, 'running', 'C still running after Studio closed');
    await writeFile(release, '');
    await until(async () => (await record(c)).status === 'complete', 'C complete after Studio closed');
    log('step 4: Studio closed with run C held; released afterwards, C reached complete');

    // 5. Parameters form: height 8, width 3, saved to a new file and run.
    studio = await startStudio();
    await s.navigate(studio.url);
    await s.wait('window.studio && document.querySelector(".tab")', 'Studio reopened');
    await openFile(s, held);
    await press(s, 'Parameters');
    await s.wait(`document.querySelector('${ACTIVE} .parameters-form:not([hidden]) [data-name="height"] input')`, 'form');
    assert.deepEqual(await s.evaluate(`[...document.querySelectorAll('${ACTIVE} .parameters-row')].map((row) =>
      [row.dataset.section, row.dataset.name, row.querySelector('.parameters-default').textContent])`),
    [['settings', 'height', '5'], ['settings', 'width', '2'], ['settings', 'source', 'box.m4']]);
    await s.clickElement(`document.querySelector('${ACTIVE} [data-name="height"] input')`, 'height');
    await s.type('8');
    await s.clickElement(`document.querySelector('${ACTIVE} [data-name="width"] input')`, 'width');
    await s.type('3');
    await s.clickButton('Save parameters as…', `${ACTIVE} .parameters-form`);
    const parameters = join(r1, 'box-8x3.json');
    await chooseInDialog(s, parameters);
    await s.wait(`document.querySelector('${ACTIVE} .parameters-status').textContent === 'Saved box-8x3.json'`, 'saved');
    const saved = JSON.parse(await readFile(parameters, 'utf-8'));
    assert.deepEqual(saved, {version: 'schemaxis.parameters/1', settings: {height: 8, width: 3}});
    assert.equal(typeof saved.settings.height, 'number');
    await s.clickButton('Run with these parameters', `${ACTIVE} .parameters-form`);
    const d = await until(async () => (await runFolders(r1)).find((folder) => ![a, b, c].includes(folder)), 'run D');
    await until(async () => (await record(d)).status === 'complete', 'D complete');
    assert.deepEqual((await record(d)).parameters, saved, 'the record carries the overrides');
    assert.equal(await readFile(join(d, 'outputs', 'make', 'box.txt'), 'utf-8'), 'box height 8 width 3\n');
    const kept = await readFile(held);
    assert.equal(createHash('sha256').update(kept).digest('hex'), digest, 'template unchanged');
    assert.deepEqual(JSON.parse(kept).settings, {height: 5, width: 2, source: 'box.m4'});
    log('step 5: parameters 8 and 3 saved as numbers, run with them, record carries them, text "box height 8 width 3"');

    assert.deepEqual(s.exceptions, [], 'no page exceptions');
  } finally {
    await writeFile(release, '').catch(() => {});
    await s?.close().catch(() => {});
    if (studio) await stopChild(studio.server);
    await delay(1000);
    await rm(work, {recursive: true, force: true, maxRetries: 20, retryDelay: 200});
  }
});

test('a save keeps its neighbour, Save as moves the tab, a run belongs to its own file', {timeout: 200000}, async () => {
  const work = await mkdtemp(join(tmpdir(), 'studio-b1-files-'));
  const release = join(work, 'release');
  let studio = null;
  let s = null;
  try {
    studio = await startStudio();
    s = await launchBrowser();
    await s.navigate(studio.url);
    await s.wait('window.studio && document.querySelector(".tab")', 'Studio shell');

    // A file named like a save's own working file is the user's, and survives the save.
    const notes = join(work, 'notes.json');
    const neighbour = `${notes}.part`;
    await writeFile(notes, '{"name": "notes"}\n');
    await writeFile(neighbour, 'the user\'s own file\n');
    await openFile(s, notes);
    await selectInEditor(s, '"notes"');
    await s.type('"saved"');
    await save(s);
    assert.equal(await readFile(notes, 'utf-8'), '{"name": "saved"}\n');
    assert.equal(await readFile(neighbour, 'utf-8'), 'the user\'s own file\n', 'the neighbour keeps its bytes');
    assert.deepEqual((await readdir(work)).sort(), ['notes.json', 'notes.json.part'], 'nothing else left beside it');
    log('files: notes.json saved; notes.json.part beside it kept byte for byte; no other file left');

    // Save as moves the tab to the new file; each file then opens in its own tab.
    const a = join(work, 'a.json');
    const b = join(work, 'b.json');
    await writeFile(a, '{"name": "a"}\n');
    await openFile(s, a);
    await press(s, 'Save as…');
    await chooseInDialog(s, b);
    await s.wait(`studio.windows.active().window.path() === ${JSON.stringify(b)}
      && !studio.windows.active().window.isDirty()`, 'saved as b.json');
    assert.equal(await readFile(b, 'utf-8'), '{"name": "a"}\n');
    await openFile(s, a);
    assert.equal(await editorText(s), '{"name": "a"}\n', 'opening a.json shows a.json');
    await openFile(s, b);
    assert.deepEqual(await editorPaths(s), [a, b, notes], 'one editor for each file');
    assert.deepEqual(await s.evaluate('[...document.querySelectorAll(".tabs .tab .label")].map((l) => l.textContent)'),
      ['Start', 'notes.json', 'b.json', 'a.json']);
    await selectInEditor(s, '"a"');
    await s.type('"b"');
    await save(s);
    assert.equal(await readFile(b, 'utf-8'), '{"name": "b"}\n');
    assert.equal(await readFile(a, 'utf-8'), '{"name": "a"}\n', 'editing b.json leaves a.json alone');
    log('files: a.json saved as b.json; opening a.json shows a.json, opening b.json focuses its one tab; edits apart');

    // A run of case-fine.json is that file's alone, also after both are opened again.
    const r1 = join(work, 'r1');
    await cp(R1, r1, {recursive: true});
    await writeFile(join(r1, 'box.m4'), heldBox(release));
    const plain = join(r1, 'case.json');
    const fine = join(r1, 'case-fine.json');
    await cp(join(r1, 'template.json'), plain);
    await cp(join(r1, 'template.json'), fine);
    await openFile(s, plain);
    await openFile(s, fine);
    await press(s, 'Run');
    const [run] = await until(async () => {
      const folders = await runFolders(r1);
      return folders.length === 1 && folders;
    }, 'a run folder');
    assert.match(basename(run), /^case-fine-\d{8}T\d{6}Z$/);
    await until(async () => (await record(run)).status === 'running', 'the run running');
    const going = {rows: [[run, 'case-fine.json']], marked: ['case-fine.json'], stops: 1, footer: '1 running'};
    const shown = `document.querySelector('.run-row[data-status="running"]') && document.querySelector('.tab .run-mark')`;
    await s.wait(shown, 'the run shown');
    assert.deepEqual(await runsShown(s), going, 'one row, one marked tab, one Stop, counted once');
    await closeTab(s, 'case.json');
    await closeTab(s, 'case-fine.json');
    await openFile(s, fine);
    await openFile(s, plain);
    await s.clickElement(`document.querySelector('.statusbar button:nth-child(2)')`, 'runs');
    await s.wait(shown, 'the run shown again');
    assert.deepEqual(await runsShown(s), going, 'the same after opening both again');
    await s.clickElement(runRow(run, ' .run-stop'), 'stop the run');
    await until(async () => (await record(run)).status === 'stopped', 'the run stopped', 30000);
    await s.wait(`${runRow(run, '[data-status="stopped"]')} && !document.querySelector('.tab .run-mark')`, 'shown stopped');
    assert.deepEqual(await runsShown(s), {rows: [[run, 'case-fine.json']], marked: [], stops: 0,
      footer: 'No runs going'}, 'the stopped run is still case-fine.json\'s alone');
    log('files: a run of case-fine.json is one row of case-fine.json, one mark, one Stop, also after reopening');

    assert.deepEqual(s.exceptions, [], 'no page exceptions');
  } finally {
    await writeFile(release, '').catch(() => {});
    await s?.close().catch(() => {});
    if (studio) await stopChild(studio.server);
    await delay(1000);
    await rm(work, {recursive: true, force: true, maxRetries: 20, retryDelay: 200});
  }
});
