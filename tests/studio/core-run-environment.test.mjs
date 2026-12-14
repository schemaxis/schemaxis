// Copyright (C) 2026 David L. F. Gaden.
// A stage run from Studio sees what it sees under the core's command line: the same
// saved workflow, in a folder away from where Studio was started, is run once by the
// command line and once by Studio's Run, and its Python stage records its environment
// and import path. Studio must add nothing to them, such as its own packages.
//
//   node --test tests/studio/core-run-environment.test.mjs

import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {mkdtemp, readFile, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import test from 'node:test';

import {ENVIRONMENT, PYTHON, REPOSITORY, delay, startStudio, stopChild} from './core-harness.mjs';

const RUN_WAIT = 60000;
const SEEN = "import json, os, sys; print(json.dumps({'environment': dict(os.environ), 'path': sys.path}))";

async function seen(folder) {
  const until = Date.now() + RUN_WAIT;
  while (Date.now() < until) {
    try {
      const {status} = JSON.parse(await readFile(join(folder, 'run.json'), 'utf-8'));
      if (status !== 'running') {
        assert.equal(status, 'complete');
        return JSON.parse(await readFile(join(folder, 'outputs', 'show', 'seen.json'), 'utf-8'));
      }
    } catch (error) {
      if (error.code !== 'ENOENT' && !(error instanceof SyntaxError)) throw error;
    }
    await delay(100);
  }
  throw new Error(`run did not end: ${folder}`);
}

function commandLine(flow, folder) {
  const child = spawn(PYTHON, ['-m', 'schemaxis_core', 'run', flow, '--folder', folder],
    {cwd: REPOSITORY, env: ENVIRONMENT, stdio: ['ignore', 'ignore', 'pipe']});
  let errors = '';
  child.stderr.on('data', (data) => { errors += data; });
  return new Promise((resolve, reject) => {
    child.on('error', reject);
    child.on('exit', (code) => (code === 0 ? resolve() : reject(new Error(`core run exited ${code}: ${errors}`))));
  });
}

test('a stage run from Studio sees the environment and path it sees under the command line', async () => {
  const work = await mkdtemp(join(tmpdir(), 'studio-run-environment-'));
  let studio;
  try {
    const flow = join(work, 'show.json');
    await writeFile(flow, JSON.stringify({version: 'schemaxis.workflow/2', stages: [{id: 'show', document: {
      version: 'schemaxis.command/1', command: [PYTHON, '-c', SEEN], stdout: 'seen.json',
      outputs: {text: {path: 'seen.json', type: 'text'}},
    }}]}));
    await commandLine(flow, join(work, 'core-run'));
    const underCore = await seen(join(work, 'core-run'));

    studio = await startStudio();
    const response = await fetch(`${studio.url}api/run`, {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({path: flow}),
    });
    const answer = await response.json();
    assert.ok(answer.folder, JSON.stringify(answer));
    const underStudio = await seen(answer.folder);

    assert.equal(underStudio.environment.PYTHONPATH, ENVIRONMENT.PYTHONPATH);
    assert.deepEqual(underStudio.path, underCore.path);
    assert.deepEqual(underStudio.environment, underCore.environment);
  } finally {
    if (studio) await stopChild(studio.server);
    await rm(work, {recursive: true, force: true});
  }
});
