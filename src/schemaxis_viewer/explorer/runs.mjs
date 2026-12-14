// Copyright (C) 2026 David L. F. Gaden. SPDX-License-Identifier: Apache-2.0
// Layer 4, access: the viewer reading the record of a run (design 5.7), a run
// folder written by the Schemaxis core, read in the browser from its run.json: what the record's jobs published under outputs/, a folder being one
// publication, with the sweep values it is the result for, and the run's state.
// The rules are those of src/schemaxis_viewer/runs.py, and both are tested on
// the same cases. Only run.json and the publications it names are opened, so
// jobs/, inputs/ and anything else in the folder are never read or counted.
// Explorer imports this module; the classic interface loads it when it meets a
// run, from the same file.

export const RECORD = 'schemaxis.run/1';
export const STATUSES = ['running', 'complete', 'failed', 'stopped'];
export const LIMIT = 256 * 1024 * 1024;
export const MAX_ROWS = 50000;
const COMPANION = '.metadata.json';
const NO_JOBS = 'the record lists no jobs, so no publication can be shown';
const PREFIX = 4096;
export const SIGNS = {part: 'run.json.part lies in the folder: the core stopped while writing its record',
  named: 'its run.json names a Schemaxis run record that this viewer cannot read',
  layout: 'jobs/ and outputs/ lie beside run.json, as in a run folder'};

function plain(value) {
  return !!value && typeof value === 'object' && !Array.isArray(value);
}

// Preserve the digits and the JSON number type of an unsafe integer.
export function exactInteger(text) {
  return JSON.rawJSON ? JSON.rawJSON(text) : text;
}

export function parseExact(text) {
  return JSON.parse(text, (key, value, context) => typeof value === 'number' && !Number.isSafeInteger(value)
    && /^-?\d+$/.test(context?.source ?? '') ? exactInteger(context.source) : value);
}

export function isNumericValue(value) {
  return Number.isFinite(value) || !!JSON.isRawJSON?.(value);
}

// Numbers precede the remaining property types, whose ordering is left to the caller.
export function compareNumericValues(a, b) {
  const left = isNumericValue(a), right = isNumericValue(b);
  if (!left) return right ? 1 : null;
  if (!right) return -1;
  const x = JSON.isRawJSON?.(a) ? BigInt(a.rawJSON) : a;
  const y = JSON.isRawJSON?.(b) ? BigInt(b.rawJSON) : b;
  return x < y ? -1 : x > y ? 1 : 0;
}

// The record as {record, problem}, or null where the text is not a run's record.
export function parseRecord(text) {
  let value;
  try {
    value = parseExact(text);
  } catch {
    return null;
  }
  if (!plain(value) || value.version !== RECORD) return null;
  return {record: value, problem: null};
}

function publishedPath(value) {
  if (typeof value !== 'string' || value.includes('\\')) return null;
  const parts = value.split('/');
  if (parts.length < 3 || parts[0] !== 'outputs' || parts.some(part => ['', '.', '..'].includes(part))) return null;
  return value;
}

export function sweepSets(value) {
  return Array.isArray(value) && value.length && value.every(plain) ? value : null;
}

function runState(record, problem) {
  const plan = plain(record.plan) ? record.plan : {};
  const jobs = Array.isArray(plan.jobs) ? plan.jobs : [];
  const sweeps = Array.isArray(plan.sweeps) ? plan.sweeps : [];
  const fault = plain(record.fault) ? record.fault : {};
  return {status: STATUSES.includes(record.status) ? record.status : null,
    written: typeof record.written === 'string' ? record.written : null,
    finished: plain(record.jobs) ? Object.keys(record.jobs).length : null,
    planned: jobs.length || null,
    pending: sweeps.filter(sweep => plain(sweep) && Object.hasOwn(sweep, 'length') && sweep.length === null).length,
    fault: typeof fault.message === 'string' ? fault.message : null,
    problem};
}

function codeOrder(a, b) {
  return a < b ? -1 : a > b ? 1 : 0;
}

// The run's state and what its record says its jobs published, sorted by path,
// before anything is looked for on disk. Without a usable map of jobs there is
// nothing to show, and the state says why.
export function recordPublications(record, problem) {
  const problems = problem ? [problem] : [];
  const found = new Map();
  if (!plain(record.jobs)) {
    if (!problem) problems.push(NO_JOBS);
    return {state: runState(record, problems.join('; ')), candidates: []};
  }
  const planned = new Map();
  const jobs = plain(record.plan) && Array.isArray(record.plan.jobs) ? record.plan.jobs : [];
  for (const job of jobs) if (plain(job) && typeof job.id === 'string') planned.set(job.id, job);
  let skipped = 0;
  for (const [identity, job] of Object.entries(record.jobs)) {
    const outputs = plain(job) ? job.outputs : null;
    if (!plain(outputs)) {
      skipped++;
      continue;
    }
    const known = planned.get(identity) || {};
    for (const [name, output] of Object.entries(outputs)) {
      const path = plain(output) ? publishedPath(output.published) : null;
      if (path === null) {
        skipped++;
        continue;
      }
      const stage = Object.hasOwn(job, 'stage') ? job.stage : known.stage;
      if (!found.has(path)) found.set(path, {publication: path, output: name,
        stage: typeof stage === 'string' ? stage : null,
        properties: plain(known.properties) ? known.properties : null, sweepValues: sweepSets(known.sweepValues),
        metadata: output.metadata === path + COMPANION ? output.metadata : null});
    }
  }
  if (!planned.size) problems.push('the record has no plan, so sweep values come from metadata files');
  if (skipped) problems.push(`${skipped} job output(s) in the record could not be read`);
  return {state: runState(record, problems.join('; ') || null),
    candidates: [...found.keys()].sort(codeOrder).map(path => found.get(path))};
}

// The publications that are there: `kind(path)` gives 'file', 'folder' or null.
// Keep available metadata and report lost publications in the run state.
export function present(candidates, kind, state) {
  const result = [], missing = [];
  for (const candidate of candidates) {
    const found = kind(candidate.publication);
    if (found !== 'file' && found !== 'folder') {
      missing.push(candidate.publication);
      continue;
    }
    result.push({...candidate, folder: found === 'folder',
      metadata: candidate.metadata && kind(candidate.metadata) === 'file' ? candidate.metadata : null});
  }
  if (missing.length && state) {
    const more = missing.length > 1 ? ` and ${missing.length - 1} more` : '';
    state.problem = [state.problem, `Missing publication ${missing[0]}${more}`].filter(Boolean).join(' · ');
  }
  return result;
}

// Every set of sweep values a publication is the result for: the record's, else
// those of its verified metadata, else the one set its properties give. `values`
// shows each sweep's value, or its values where the sets differ, and the keys
// outside the sets that the properties add.
export function publicationSets(recordSets, companionSets, properties) {
  const fromCompanion = sweepSets(companionSets);
  const sets = sweepSets(recordSets) || fromCompanion || (plain(properties) ? [properties] : null);
  const source = sweepSets(recordSets) || !fromCompanion ? 'run' : 'meta';
  const values = {}, setKeys = [];
  for (const set of sets || []) for (const key of Object.keys(set)) if (!setKeys.includes(key)) setKeys.push(key);
  for (const key of setKeys) {
    const distinct = new Map();
    for (const set of sets) if (Object.hasOwn(set, key)) distinct.set(JSON.stringify(set[key]), set[key]);
    values[key] = distinct.size === 1 ? [...distinct.values()][0] : [...distinct.values()];
  }
  for (const [key, value] of Object.entries(plain(properties) ? properties : {})) {
    if (!Object.hasOwn(values, key)) values[key] = value;
  }
  return {sets, setKeys, values, source};
}

// A folder in the browser, read through its directory entry: only the paths
// asked for are opened.
export function entrySource(directory) {
  const open = (method, path) => new Promise(resolve => directory[method](path, {}, resolve, () => resolve(null)));
  const fileOf = entry => new Promise((resolve, reject) => entry.file(resolve, reject));
  return {
    async kind(path) {
      if (await open('getFile', path)) return 'file';
      return await open('getDirectory', path) ? 'folder' : null;
    },
    async file(path) {
      return fileOf(await open('getFile', path));
    },
    async files(path) {
      const found = [], pending = [await open('getDirectory', path)];
      while (pending.length) {
        const reader = pending.shift().createReader();
        for (;;) {
          const batch = await new Promise((resolve, reject) => reader.readEntries(resolve, reject));
          if (!batch.length) break;
          for (const entry of batch) {
            if (entry.isDirectory) pending.push(entry);
            else found.push(await fileOf(entry));
          }
        }
      }
      return found;
    }
  };
}

// The run in a folder `source` gives, with the files it publishes, or null where
// the folder is not a run. A run.json that cannot be read, is larger than `limit`
// or is not a run's record leaves the folder an ordinary one.
export async function readRunFolder(source, limit = LIMIT) {
  if (await source.kind('run.json') !== 'file') return null;
  let found = null;
  try {
    const record = await source.file('run.json');
    found = record.size <= limit ? parseRecord(await record.text()) : null;
  } catch {
    return null;
  }
  if (!found) return null;
  const {state, candidates} = recordPublications(found.record, found.problem);
  const kinds = new Map();
  for (const candidate of candidates) {
    for (const path of [candidate.publication, candidate.metadata].filter(Boolean)) kinds.set(path, await source.kind(path));
  }
  const publications = present(candidates, path => kinds.get(path) ?? null, state);
  for (const publication of publications) {
    if (publication.folder) publication.contents = await source.files(publication.publication);
    else publication.file = await source.file(publication.publication);
    if (publication.metadata) publication.metadataFile = await source.file(publication.metadata);
  }
  return {state, publications};
}

async function head(source, path) {
  try {
    return await source.kind(path) === 'file' ? await (await source.file(path)).slice(0, PREFIX).text() : '';
  } catch {
    return '';
  }
}

// For a folder whose run.json cannot be read as a run record (readRunFolder gave
// null): the signs that it is a run of the core that went wrong (keys of SIGNS),
// [] where there are none. The folder is listed whole either way.
export async function runSuspicion(source) {
  const record = await source.kind('run.json'), part = await source.kind('run.json.part');
  if (!record && !part) return [];
  const signs = part ? ['part'] : [];
  if ((await head(source, 'run.json') + await head(source, 'run.json.part')).includes('schemaxis.run/')) signs.push('named');
  if (record && await source.kind('jobs') === 'folder' && await source.kind('outputs') === 'folder') signs.push('layout');
  return signs;
}

// The rows the viewer shows for a run read in the browser, in the shape the
// local service gives for an opened one. `publish(file)` gives a file's address.
export function runRows(run, name, root, publish) {
  const rows = [];
  const row = fields => ({id: `${root}-${rows.length}`, root, rootLabel: name, ...fields});
  for (const entry of run.publications) {
    const about = {relativePath: entry.publication, output: entry.output, stage: entry.stage,
      publication: entry.publication, properties: entry.properties, sweepValues: entry.sweepValues};
    if (entry.folder) {
      rows.push(row({...about, kind: 'folder', files: entry.contents.length,
        size: entry.contents.reduce((total, file) => total + file.size, 0)}));
    } else {
      rows.push(row({...about, size: entry.file.size, url: publish(entry.file), file: entry.file}));
    }
    if (entry.metadata) {
      rows.push(row({relativePath: entry.metadata, size: entry.metadataFile.size, url: publish(entry.metadataFile),
        file: entry.metadataFile, describes: entry.publication}));
    }
  }
  return rows;
}

// Rows added to what a drop shows, which holds no more than an opened collection.
export function addRows(rows, more, limit = MAX_ROWS) {
  if (rows.length + more.length > limit) throw Error(`Collection exceeds ${limit} files; select a smaller folder`);
  rows.push(...more);
}

function age(seconds) {
  if (seconds < 90) return `${Math.max(0, Math.round(seconds))} s ago`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min ago`;
  if (seconds < 172800) return `${Math.round(seconds / 3600)} h ago`;
  return `${Math.round(seconds / 86400)} days ago`;
}

// One line about a run for its reader: its status as the record gives it, how
// far it has got, and when the record was last written. A record that says
// running stays running however long ago it was written; the time says that.
export function describeRun(state, now = Date.now()) {
  const parts = [state.status ? `Run ${state.status}` : 'Run, status not recorded'];
  if (Number.isInteger(state.finished) && state.planned) {
    parts.push(`${state.finished} of ${state.planned} jobs finished${state.status === 'running' ? ' so far' : ''}`);
  }
  if (state.pending) parts.push(`${state.pending} sweep length${state.pending > 1 ? 's' : ''} not known yet`);
  if (state.written) {
    const moment = Date.parse(state.written);
    const shown = /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(state.written)
      ? state.written.replace('T', ' ').replace('Z', ' UTC') : state.written;
    parts.push(`record last written ${shown}${Number.isFinite(moment) ? ` (${age((now - moment) / 1000)})` : ''}`);
  }
  if (state.fault) parts.push(state.fault);
  if (state.problem) parts.push(state.problem);
  return parts.join(' · ');
}
