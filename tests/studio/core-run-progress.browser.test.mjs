// Copyright (C) 2026 David L. F. Gaden.
// The installed Studio runs real held commands and projects only their count.

import assert from 'node:assert/strict';
import {mkdir, mkdtemp, readFile, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import test from 'node:test';

import {launchBrowser, startStudio, stopChild} from './core-harness.mjs';

const HELD = 'p=$1; n=0; until test -f "$p"; do n=$((n+1)); test "$n" -lt 200 || exit 3; sleep .1; done';

test('Runs shows the live job count and omits it for terminal, legacy and damaged records', async () => {
  const work = await mkdtemp(join(tmpdir(), 'studio-run-progress-'));
  const flow = join(work, 'progress.json');
  const release = join(work, 'release');
  const legacy = join(work, 'runs', 'progress-20200101T000000Z');
  const damaged = join(work, 'runs', 'progress-20200102T000000Z');
  let studio, browser;
  try {
    await mkdir(legacy, {recursive: true});
    await mkdir(damaged);
    await writeFile(join(legacy, 'run.json'), JSON.stringify({version: 'schemaxis.run/1',
      status: 'running', written: '2020-01-01T00:00:00Z', jobs: {}, plan: {jobs: []}}));
    await writeFile(join(damaged, 'run.json'), '{');
    await writeFile(flow, JSON.stringify({version: 'schemaxis.workflow/2',
      execution: {maxWorkers: 2, cpus: 2}, stages: ['first', 'second'].map((id) => ({id, document: {
        version: 'schemaxis.command/1', command: ['/bin/sh', '-c', HELD + '; printf %s "$2" > result.txt',
          'held', `${release}-${id}`, id], outputs: {file: {path: 'result.txt', type: 'text'}},
      }}))}));
    studio = await startStudio(process.env.STUDIO_INSTALLED ?
      {executable: process.env.STUDIO_INSTALLED, cwd: work, env: process.env} : {});
    browser = await launchBrowser();
    await browser.navigate(studio.url);
    await browser.clickButton('Open…', '.topbar');
    const name = 'document.querySelector(\'.file-dialog [aria-label="File name"]\')';
    await browser.clickElement(name, 'file name');
    await browser.evaluate(`${name}.select()`);
    await browser.type(flow);
    await browser.key('Enter');
    const editor = 'studio.windows.active()?.window';
    const input = "document.querySelector('.window:not([hidden]) textarea[aria-label=\"JSON editor\"]')";
    const savedText = await readFile(flow, 'utf-8');
    await browser.wait(`${editor}?.path() === ${JSON.stringify(flow)} && ${input}?.readOnly === false
      && ${editor}.editor.getValue() === ${JSON.stringify(savedText)}`, 'saved workflow loaded');
    await browser.clickButton('Run', '.window:not([hidden]) .window-header');
    await browser.clickElement("document.querySelector('.statusbar button:nth-child(2)')", 'Runs');
    const progress = "document.querySelector('.run-row .run-active-jobs')";
    await browser.wait(`${progress}?.textContent === ' · 2 active jobs'`, 'two active jobs shown');
    const folder = await browser.evaluate(`${progress}.closest('.run-row').dataset.folder`);
    const record = JSON.parse(await readFile(join(folder, 'run.json'), 'utf-8'));
    assert.equal(record.activeJobs.length, 2);
    const readRows = async () => {
      const response = await fetch(`${studio.url}api/runs`, {method: 'POST',
        headers: {'Content-Type': 'application/json'}, body: JSON.stringify({paths: [flow]})});
      assert.equal(response.status, 200);
      return (await response.json())[flow].runs;
    };
    const rows = await readRows();
    const byFolder = (entries, path) => entries.find((entry) => entry.folder === path);
    const running = byFolder(rows, folder);
    assert.equal(running.activeJobCount, 2);
    assert.deepEqual(Object.keys(running).sort(),
      ['activeJobCount', 'fault', 'folder', 'name', 'status', 'stoppable', 'written']);
    assert.ok(record.activeJobs.every((id) => !JSON.stringify(rows).includes(id)));
    assert.ok(!Object.hasOwn(byFolder(rows, legacy), 'activeJobCount'));
    assert.equal(byFolder(rows, damaged).status, 'unreadable');
    assert.ok(!Object.hasOwn(byFolder(rows, damaged), 'activeJobCount'));
    await writeFile(`${release}-first`, '');
    await browser.wait(`${progress}?.textContent === ' · 1 active job'`, 'last active job shown');
    const remaining = JSON.parse(await readFile(join(folder, 'run.json'), 'utf-8'));
    assert.equal(remaining.activeJobs.length, 1);
    assert.ok(record.activeJobs.includes(remaining.activeJobs[0]));
    assert.equal(byFolder(await readRows(), folder).activeJobCount, 1);
    await writeFile(`${release}-second`, '');
    await browser.wait("document.querySelector('.run-row[data-status=complete]')", 'complete run row');
    assert.equal(await browser.evaluate(`Boolean(${progress})`), false);
    assert.ok(!Object.hasOwn(byFolder(await readRows(), folder), 'activeJobCount'));
    console.log('Two held command jobs dropped to one, with no count for complete, legacy or unreadable records.');
  } finally {
    await writeFile(`${release}-first`, '');
    await writeFile(`${release}-second`, '');
    if (browser) await browser.close();
    if (studio) await stopChild(studio.server);
    await rm(work, {recursive: true, force: true});
  }
});
