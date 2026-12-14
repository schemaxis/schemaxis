// Copyright (C) 2026 David L. F. Gaden. SPDX-License-Identifier: Apache-2.0
// Access to the local read-only host (standalone server or Studio). Files are
// read in place from the local disk; nothing is uploaded anywhere.

import {addRows, entrySource, parseExact, readRunFolder, runRows, runSuspicion} from './runs.mjs';

const params = new URL(location.href).searchParams;
const token = params.get('token');
let browserRoots = 0;

export const embedded = window.parent !== window;
export const suppliedTheme = params.get('theme');
export const suppliedCollection = params.get('collection');

export function localURL(value) {
  const url = new URL(value, location.href);
  if (token && url.origin === location.origin && !url.protocol.startsWith('blob')) url.searchParams.set('token', token);
  return url.href;
}

export async function api(route, body, signal) {
  const response = await fetch(localURL('api/' + route), {method: body ? 'POST' : 'GET', cache: 'no-store',
    headers: body ? {'Content-Type': 'application/json'} : {}, body: body ? JSON.stringify(body) : undefined, signal});
  if (!response.ok) {
    let message = '';
    try {
      message = (await response.json()).fault?.message || '';
    } catch {
      message = '';
    }
    throw Error(message || `The local viewer service answered HTTP ${response.status}`);
  }
  return parseExact(await response.text());
}

export function hasActiveRun(sources) {
  return sources.some(({run}) => run && !['complete', 'failed', 'stopped'].includes(run.status));
}

// The inventory read advances the host snapshot reported by the library.
export async function collectionSnapshot(id, signal, fallbackLabel) {
  const route = 'inventory?id=' + encodeURIComponent(id);
  let records = await api(route, null, signal);
  let entry;
  try {
    const listing = await api('library', null, signal);
    entry = listing.collections?.find(row => row.id === id);
    if (!entry) throw Error('This local collection is unavailable');
  } catch (error) {
    if (fallbackLabel === undefined) throw error;
    return {records, sources: [], label: fallbackLabel, id};
  }
  const sources = entry.sources || [];
  // Another reader may have committed the terminal inventory between the two
  // requests. Once the runs are terminal, read their settled snapshot.
  if (sources.some(source => source.run) && !hasActiveRun(sources)) records = await api(route, null, signal);
  return {records, sources, label: entry.label || fallbackLabel, id};
}

export async function initialCollection() {
  if (suppliedCollection) return collectionSnapshot(suppliedCollection, undefined, 'Results');
  const entry = await initialSource();
  if (entry?.sources?.some(source => source.run)) return collectionSnapshot(entry.id, undefined, entry.label || 'Results');
  try {
    const response = await fetch(localURL('inventory.json'), {cache: 'no-store'});
    if (!response.ok) return null;
    const records = parseExact(await response.text());
    if (!Array.isArray(records)) return null;
    const sources = entry?.sources || [];
    if (!records.length) return null;
    const roots = [...new Set([...records.map(record => record.rootLabel || record.root),
      ...sources.map(source => source.label)])];
    return {records, sources, label: roots.join(', ')};
  } catch {
    return null;
  }
}

// The folders given on the command line, with the state of each run among them.
async function initialSource() {
  try {
    const listing = await api('library');
    return listing.collections?.find(row => row.id === listing.initial);
  } catch {
    return null;
  }
}

export async function openPaths(paths) {
  const result = await api('open', {paths});
  return {records: result.records, sources: result.sources || [], label: paths.map(path => path.split('/').filter(Boolean).at(-1)).join(', '), id: result.id};
}

export async function library() {
  return api('library');
}

export async function browse(directory) {
  return api('browse' + (directory ? '?directory=' + encodeURIComponent(directory) : ''));
}

export async function reopen(row) {
  if (row.kind === 'run') return collectionSnapshot(row.id, undefined, row.label || 'Results');
  return openPaths(row.paths);
}

export function browserRecords(entries, label = 'Selected files') {
  const root = `browser-${++browserRoots}`;
  return {records: entries.map(function record(entry, index) {
    return {id: `${root}-${index}`, relativePath: entry.path, root, rootLabel: label, size: entry.file.size,
      url: URL.createObjectURL(entry.file), file: entry.file};
  }), sources: [], label};
}

// What was dropped. Each dropped folder holding a run written by the Schemaxis
// core shows what the run published, as opening it does, read through its record
// alone, so its working folders are never read or counted. Everything else shows
// every file. Together it is at most 50,000 rows, as when opened. Entries are
// taken before the first wait, while the drop event still holds them.
export async function droppedCollection(dataTransfer, label = 'Dropped files') {
  const tops = [...dataTransfer.items].map(item => item.webkitGetAsEntry?.()).filter(Boolean);
  if (!tops.length) return browserRecords([...dataTransfer.files].map(file => ({file, path: file.name})), label);
  const records = [], sources = [], names = [], others = [], suspect = [];
  for (const top of tops) {
    const run = top.isDirectory ? await readRunFolder(entrySource(top)) : null;
    if (!run) {
      const signs = top.isDirectory ? await runSuspicion(entrySource(top)) : [];
      if (signs.length) suspect.push({folder: top.name, path: top.name, signs});
      others.push(top);
      continue;
    }
    const root = `browser-${++browserRoots}-${top.name}`;
    addRows(records, runRows(run, top.name, root, file => URL.createObjectURL(file)));
    sources.push({root, label: top.name, folders: [], run: run.state});
    names.push(top.name);
  }
  if (others.length) {
    const more = browserRecords(await droppedFiles(others), label).records;
    addRows(records, more);
    if (suspect.length && more.length) sources.push({root: more[0].root, label, folders: [], suspect});
    names.push(label);
  }
  return {records, sources, label: names.join(', ')};
}

async function droppedFiles(pending) {
  const entries = [];
  while (pending.length) {
    const entry = pending.shift();
    if (entry.isFile) {
      const file = await new Promise((resolve, reject) => entry.file(resolve, reject));
      entries.push({file, path: entry.fullPath.replace(/^\//, '')});
    } else if (entry.isDirectory && entry.name !== '.output-index') {
      const reader = entry.createReader();
      for (;;) {
        const batch = await new Promise((resolve, reject) => reader.readEntries(resolve, reject));
        if (!batch.length) break;
        pending.push(...batch);
      }
    }
    if (entries.length > 50000) throw Error('More than 50,000 files were dropped; choose a smaller folder');
  }
  return entries;
}

export async function readText(item, limit = 32 * 1024 * 1024) {
  const response = await fetch(item.file ? item.url : localURL(item.url), {cache: 'no-store'});
  if (!response.ok) throw Error(`Could not read ${item.name} (HTTP ${response.status})`);
  const blob = await response.blob();
  const truncated = blob.size > limit;
  return {text: await (truncated ? blob.slice(0, limit) : blob).text(), truncated, size: blob.size};
}

export async function readBytes(item) {
  const response = await fetch(item.file ? item.url : localURL(item.url), {cache: 'no-store'});
  if (!response.ok) throw Error(`Could not read ${item.name} (HTTP ${response.status})`);
  return response.arrayBuffer();
}

export async function sha256(item) {
  if (!globalThis.crypto?.subtle) throw Error('this browser cannot compute SHA-256 here');
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', await readBytes(item)));
  return Array.from(digest, byte => byte.toString(16).padStart(2, '0')).join('');
}

export async function readCompanion(companion) {
  if (!companion || companion.size > 2 * 1024 * 1024) return null;
  const response = await fetch(companion.file ? companion.url : localURL(companion.url), {cache: 'no-store'});
  if (!response.ok) return null;
  return parseExact(await response.text());
}

export function mediaURL(item) {
  return item.file ? item.url : localURL(item.url);
}

export function notifyParent(message) {
  if (embedded) window.parent.postMessage(message, location.origin);
}
