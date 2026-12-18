// Copyright (C) 2026 David L. F. Gaden.
import assert from 'node:assert/strict';
import {test} from 'node:test';
import {launch} from './harness.mjs';

function clickButton(session, selector, label) {
  return session.evaluate(`(() => {
    const button = [...document.querySelectorAll(${JSON.stringify(selector)} + ' button')]
      .find(candidate => candidate.textContent === ${JSON.stringify(label)} && !candidate.disabled);
    if (!button) throw Error('Missing enabled button ' + ${JSON.stringify(label)});
    button.click();
  })()`);
}

async function clipboard(session, fragment) {
  await session.wait(`navigator.clipboard.readText().then(text => text.includes(${JSON.stringify(fragment)}))`, 'copied text');
  return session.evaluate('navigator.clipboard.readText()');
}

test('Problems, Jobs and Log expose copy, clear, filters and log export', {timeout: 90000}, async () => {
  const session = await launch({provider: 'paraview', width: 640});
  try {
    await session.wait('window.studio?.store.get().server', 'Studio ready');
    await session.send('Browser.grantPermissions', {origin: new URL(session.url).origin,
      permissions: ['clipboardReadWrite', 'clipboardSanitizedWrite']});
    await session.evaluate(`(() => {
      studio.notify.error({fault: {message: 'Version exited', code: 'INTERPRETER_UNUSABLE',
        location: '/apps/pvbatch', observed: {output: 'MPI could not create its temporary directory'}}}, {title: 'Launch failed'});
      studio.notify.group([{message: 'Invalid vector', code: 'INVALID_VALUE', pointer: '/nodes/0', line: 4},
        {message: 'Invalid scalar', code: 'INVALID_VALUE', pointer: '/nodes/1', line: 8,
          observed: {output: 'Native scalar diagnostic'}}],
      {actions: () => [{label: 'Show in input', run() { window.revealedProblem = true; }}]});
      return true;
    })()`);
    await clickButton(session, '.toast[data-problem]', 'Copy');
    assert.match(await clipboard(session, 'MPI could not create'), /INTERPRETER_UNUSABLE at \/apps\/pvbatch/);
    await clickButton(session, '.toast[data-group]', 'Copy all');
    assert.match(await clipboard(session, 'Invalid scalar'), /Invalid vector/);
    await clickButton(session, '.toast[data-group]', 'Show Problems');
    await clickButton(session, '.panel-actions', 'Copy all');
    assert.match(await clipboard(session, 'Invalid vector'), /Launch failed/);
    await clickButton(session, '.panel-row:first-child', 'Show in input');
    assert.equal(await session.evaluate('window.revealedProblem'), true);
    await clickButton(session, '.panel-row:first-child', 'Copy');
    const problem = await clipboard(session, 'line 8');
    assert.match(problem, /Native scalar diagnostic/);
    assert.doesNotMatch(problem, /Invalid vector/);
    await clickButton(session, '.panel-row:first-child', 'Clear');
    assert.equal(await session.evaluate('studio.notify.store.get().problems.length'), 2);
    await clickButton(session, '.panel-actions', 'Clear all');
    assert.equal(await session.evaluate('studio.notify.store.get().problems.length'), 0);
    assert.equal(await session.evaluate('studio.notify.store.get().log.length'), 3);

    await session.evaluate(`(() => {
      studio.notify.group([{message: 'Another problem', pointer: '/nodes/0'}]);
      const server = {...studio.store.get().server, jobs: [
        {id: 'success-full-id', label: 'Inspect', status: 'succeeded'},
        {id: 'failure-full-id', label: 'Preview', status: 'failed', message: 'Native failure'},
        {id: 'running-full-id', label: 'Build', status: 'running'}]};
      const get = studio.api.get.bind(studio.api);
      studio.api.get = (path, ...args) => path === '/api/state' ? Promise.resolve(server) : get(path, ...args);
      studio.store.set({server});
      return true;
    })()`);
    await clickButton(session, '.toast[data-group]', 'Clear all');
    assert.equal(await session.evaluate('studio.notify.store.get().problems.length'), 0);
    await clickButton(session, '.panel-tabs', 'Jobs');
    assert.equal(await session.evaluate('document.querySelectorAll(".panel-body .panel-row").length'), 3);
    await session.evaluate(`document.querySelector('.panel-job-filters input').click()`);
    assert.equal(await session.evaluate('document.querySelectorAll(".panel-body .panel-row").length'), 1);
    await clickButton(session, '.panel-row:first-child', 'Copy');
    assert.match(await clipboard(session, 'failure-full-id'), /Native failure/);
    await session.evaluate(`document.querySelectorAll('.panel-job-filters input')[1].click()`);
    await clickButton(session, '.panel-actions', 'Copy all');
    assert.doesNotMatch(await clipboard(session, 'success-full-id'), /running-full-id/);
    assert.equal(await session.evaluate(`document.querySelector('.panel-header').scrollWidth <= document.querySelector('.panel-header').clientWidth`), true);

    await clickButton(session, '.panel-tabs', 'Log');
    await clickButton(session, '.panel-row:first-child', 'Copy');
    assert.doesNotMatch(await clipboard(session, 'Another problem'), /Invalid vector/);
    await clickButton(session, '.panel-actions', 'Copy all');
    const log = await clipboard(session, 'Invalid vector');
    await session.evaluate(`window.showSaveFilePicker = async function (options) {
      window.savedLog = {filename: options.suggestedName};
      return {async createWritable() {
        return {async write(text) { window.savedLog.text = text; }, async close() { window.savedLog.closed = true; }};
      }};
    }; true`);
    await clickButton(session, '.panel-actions', 'Save as');
    await session.wait('window.savedLog?.closed', 'log saved');
    assert.deepEqual(await session.evaluate('window.savedLog'), {filename: 'schemaxis-studio.log', text: log, closed: true});
    assert.deepEqual(session.exceptions, []);
    assert.deepEqual(session.consoleErrors, []);
  } finally {
    await session.close();
  }
});
