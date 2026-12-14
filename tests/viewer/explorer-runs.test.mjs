// Copyright (C) 2026 David L. F. Gaden. SPDX-License-Identifier: Apache-2.0
// A run written by the Schemaxis core, read in the browser as when its folder is
// dropped: the same cases as the local service's reading, then filtering by sweep
// values, folder publications and what a reader is told about the run.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {parseRecord, parseExact, recordPublications, present, entrySource, readRunFolder, runRows, describeRun, addRows,
  runSuspicion}
  from '../../src/schemaxis_viewer/explorer/runs.mjs';
import {formatValue, naturalCompare} from '../../src/schemaxis_viewer/explorer/names.mjs';
import {attachMetadata, cornersFor, VERSION} from '../../src/schemaxis_viewer/web/model.mjs';
import {groupTree, inGroupPath} from '../../src/schemaxis_viewer/web/grouping.mjs';
import {matchesProperties, propertyFacets} from '../../src/schemaxis_viewer/web/filename.mjs';
import * as runRules from '../../src/schemaxis_viewer/explorer/runs.mjs';
import {Collection, facets, matchesFilters, groupItems, METADATA_VERIFIED} from '../../src/schemaxis_viewer/explorer/collection.mjs';

const {cases, suspects} = JSON.parse(readFileSync(new URL('../fixtures/viewer-run-records.json', import.meta.url), 'utf8'));

function filters(entries) {
  return new Map(entries.map(([key, values]) => [key, new Set(values.map(value => JSON.stringify(value)))]));
}

function caseText(one) {
  return Object.hasOwn(one, 'text') ? one.text : JSON.stringify(one.record);
}

// A folder as the browser's directory entries give it. `tree` maps names to text
// or a file object (a file), to a tree (a folder), or to {count} (a folder of that many files,
// made only if it is read, which `reads` counts).
function directory(name, tree, reads = {}, parent = '') {
  const fullPath = parent + '/' + name;
  const child = (key, value) => typeof value === 'string' || typeof value.slice === 'function'
    ? {isFile: true, isDirectory: false, name: key, fullPath: fullPath + '/' + key,
       file: ok => ok(typeof value === 'string' ? new File([value], key) : value)}
    : directory(key, value, reads, fullPath);
  const children = () => {
    if (Number.isInteger(tree.count)) {
      reads[fullPath] = (reads[fullPath] || 0) + 1;
      return Array.from({length: tree.count}, (_, index) => child(`work${index}.dat`, 'w'));
    }
    return Object.entries(tree).map(([key, value]) => child(key, value));
  };
  const find = (path, wantDirectory, ok, fail) => {
    let node = {isDirectory: true, children};
    for (const part of path.split('/')) {
      node = node.isDirectory ? node.children().find(entry => entry.name === part) : null;
      if (!node) return fail(Error('NotFoundError'));
    }
    return node.isDirectory === wantDirectory ? ok(node) : fail(Error('TypeMismatchError'));
  };
  return {isFile: false, isDirectory: true, name, fullPath, children,
    getFile: (path, options, ok, fail) => find(path, false, ok, fail),
    getDirectory: (path, options, ok, fail) => find(path, true, ok, fail),
    createReader() {
      let given = false;
      return {readEntries(ok) {
        ok(given ? [] : children());
        given = true;
      }};
    }};
}

function treeOf(files, folders = [], text = null) {
  const tree = {};
  const place = (path, value) => {
    const parts = path.split('/');
    let node = tree;
    for (const part of parts.slice(0, -1)) node = node[part] ??= {};
    node[parts.at(-1)] ??= value;
  };
  for (const folder of folders) place(folder, {});
  for (const file of files) place(file, 'x');
  if (text !== null) tree['run.json'] = text;
  return tree;
}

test('each case gives the state and publications the local service gives', () => {
  for (const one of cases) {
    const files = new Set(one.files), folders = one.folders || [];
    const kind = path => files.has(path) ? 'file' : folders.includes(path)
      || [...files, ...folders].some(other => other.startsWith(path + '/')) ? 'folder' : null;
    const found = parseRecord(caseText(one));
    const read = found && recordPublications(found.record, found.problem);
    assert.deepEqual(read && {state: read.state, publications: present(read.candidates, kind, read.state)}, one.expected, one.name);
  }
});

test('a dropped folder read through its entries gives the same as each case, with the files it publishes', async () => {
  for (const one of cases) {
    const read = await readRunFolder(entrySource(directory('run', treeOf(one.files, one.folders, caseText(one)))));
    const shown = read && {state: read.state,
      publications: read.publications.map(({file, contents, metadataFile, ...entry}) => entry)};
    assert.deepEqual(shown, one.expected, one.name);
  }
  const read = await readRunFolder(entrySource(directory('run', treeOf(cases[0].files, [], caseText(cases[0])))));
  const rows = runRows(read, 'run', 'r', () => 'blob:x');
  const picture = 'outputs/view/picture__n_-2__shape_0.png';
  assert.deepEqual(rows.map(row => [row.relativePath, row.output ?? null, row.kind ?? null, row.describes ?? null, row.files ?? null]),
    [['outputs/mesh/case__height_5', 'case', 'folder', null, 2], [picture, 'picture', null, null, null],
     [picture + '.metadata.json', null, null, picture, null]]);
});

test('a dropped run beside 50,000 working files opens without reading or counting them', async () => {
  const reads = {};
  const record = {...cases[0].record, jobs: {bbbbbbbbbbbb: cases[0].record.jobs.bbbbbbbbbbbb}};
  const tree = {'run.json': JSON.stringify(record), jobs: {'mesh-bbbbbbbbbbbb': {count: 50000}},
    inputs: {abc: {count: 10}}, outputs: {mesh: {'case__height_5': {system: {controlDict: 'x'}}, unlisted: {count: 60000}}}};
  const read = await readRunFolder(entrySource(directory('run', tree, reads)));
  assert.deepEqual(read.publications.map(entry => [entry.publication, entry.contents.length]),
    [['outputs/mesh/case__height_5', 1]]);
  assert.deepEqual(reads, {}, 'jobs/, inputs/ and unlisted outputs are never listed');
});

// A run.json that claims a size it does not have, and must never be read.
function oversized(size) {
  return {size, slice: () => assert.fail('an oversized run.json is never read'),
    text: () => assert.fail('an oversized run.json is never read')};
}

test('a run.json too large to read leaves the folder ordinary, unread', async () => {
  const tree = {'run.json': oversized(2 ** 40), outputs: {'a.txt': 'x'}, jobs: {'a.log': 'x'}};
  assert.equal(await readRunFolder(entrySource(directory('run', tree))), null);
  const record = JSON.stringify(cases[0].record, null, 1);
  assert.equal(await readRunFolder(entrySource(directory('run', {'run.json': record, outputs: {'a.txt': 'x'}})), 16), null);
});

test('a drop holds no more rows than an opened collection, counting each run root and its metadata files', async () => {
  const read = await readRunFolder(entrySource(directory('run', treeOf(cases[0].files, [], caseText(cases[0])))));
  const one = runRows(read, 'run', 'a', () => 'blob:x');
  assert.equal(one.length, 3, 'a folder, a picture and its metadata file');
  const rows = [];
  addRows(rows, one, 6);
  addRows(rows, runRows(read, 'again', 'b', () => 'blob:x'), 6);
  assert.equal(rows.length, 6);
  assert.throws(() => addRows(rows, [{relativePath: 'loose.txt'}], 6), /exceeds 6 files/);
  assert.equal(rows.length, 6, 'nothing is added past the limit');
  assert.throws(() => addRows([], [...one, ...one], 5), /exceeds 5 files/);
});

test('filtering finds an output under each set of sweep values it is the result for, never across sets', () => {
  const records = [
    {id: '0', root: 'r', relativePath: 'outputs/p/out__n_-2__m_-3.txt', output: 'out', properties: {n: -2, m: -3},
     sweepValues: [{n: -2, m: -3}, {n: 2, m: 3}]},
    {id: '1', root: 'r', relativePath: 'outputs/p/out__n_-2__m_3.txt', output: 'out', properties: {n: -2, m: 3},
     sweepValues: [{n: -2, m: 3}, {n: 2, m: -3}]}];
  const collection = new Collection(records, [{root: 'r', label: 'r', folders: [], run: {status: 'complete'}}]);
  const [six, minusSix] = ['m_-3', 'm_3'].map(end => collection.items.find(item => item.name.endsWith(end + '.txt')));
  assert.deepEqual([six.props.n, six.props.m, six.props.output], [[-2, 2], [-3, 3], 'out']);
  assert.ok(matchesFilters(six, filters([['n', [2]]])));
  assert.ok(matchesFilters(six, filters([['n', [2]], ['m', [3]]])));
  assert.ok(!matchesFilters(six, filters([['n', [2]], ['m', [-3]]])), 'n=2 and m=-3 come from different sets');
  assert.ok(matchesFilters(minusSix, filters([['n', [2]], ['m', [-3]]])));
  const offered = facets(collection.items, filters([['n', [2]]])).find(facet => facet.key === 'm');
  assert.deepEqual(offered.values.map(entry => [entry.value, entry.count]), [[-3, 1], [3, 1]]);
});

test('values given only as a position in the name are shown and filtered as given', () => {
  const shape = [[1, 2], [3]];
  const records = [{id: '0', root: 'r', relativePath: 'outputs/p/out__shape_0.txt', output: 'out',
    properties: {shape: 0}, sweepValues: [{shape}]}];
  const [item] = new Collection(records).items;
  assert.deepEqual(item.props.shape, shape);
  assert.ok(matchesFilters(item, filters([['shape', [shape]]])));
  assert.ok(!matchesFilters(item, filters([['shape', [0]]])));
  assert.deepEqual(facets([item], new Map()).find(facet => facet.key === 'shape').values.map(entry => entry.value), [shape]);
});

test('without sweepValues the record properties are the one set, and a whole list is one value', () => {
  const records = [0, 1].map(index => ({id: String(index), root: 'r', relativePath: `outputs/v/integral__d_${index}.csv`,
    output: 'integral', stage: 'view', properties: {time: 1, direction: index ? [1, 1, -0.5] : [0, 1, 0]}, sweepValues: null}));
  const collection = new Collection(records);
  const direction = facets(collection.items, new Map()).find(facet => facet.key === 'direction');
  assert.deepEqual(direction.values.map(entry => entry.value), [[0, 1, 0], [1, 1, -0.5]]);
  assert.equal(collection.items[0].props.stage, 'view');
});

test('a sweep named output or stage keeps its name, and the output and stage keep theirs', () => {
  const records = [{id: '0', root: 'r', relativePath: 'outputs/s/out__output_1.txt', output: 'out', stage: 's',
    properties: {output: 1, stage: 2}, sweepValues: [{output: 1, stage: 2}]}];
  const [item] = new Collection(records).items;
  assert.deepEqual([item.props.output, item.props.stage, item.props['output name'], item.props['stage name']], [1, 2, 'out', 's']);
});

test('a folder publication is one item that is never fetched, played or verified', () => {
  const records = [{id: '0', root: 'r', relativePath: 'outputs/solve/case__time_1', output: 'case', kind: 'folder', files: 40,
    size: 1000, url: '/file/x/0', properties: {time: 1}, sweepValues: [{time: 1}]},
    {id: '1', root: 'r', relativePath: 'outputs/solve/case__time_2', output: 'case', kind: 'folder', files: 40,
     size: 1000, url: '/file/x/1', properties: {time: 2}, sweepValues: [{time: 2}]}];
  const collection = new Collection(records);
  assert.deepEqual(collection.items.map(item => [item.kind, item.url, item.files, item.family]),
    [['folder', '', 40, null], ['folder', '', 40, null]]);
  assert.equal(groupItems(collection.items, ['@sequence']).filter(group => group.sequence).length, 0);
});

test('a run that has published nothing yet is still shown, with its state', () => {
  const collection = new Collection([], [{root: 'live', label: 'live', folders: [], run: {status: 'running'}}]);
  assert.deepEqual([...collection.roots.keys()], ['live']);
  assert.equal(collection.runs.get('live').status, 'running');
});

test('a record that says running and was written long ago still says running, with the time', () => {
  const state = {status: 'running', written: '2026-11-01T08:30:00Z', finished: 1, planned: 3, pending: 1, fault: null, problem: null};
  assert.equal(describeRun(state, Date.parse('2026-11-03T08:30:00Z')),
    'Run running · 1 of 3 jobs finished so far · 1 sweep length not known yet · record last written 2026-11-01 08:30:00 UTC (2 days ago)');
  assert.equal(describeRun({status: 'complete', written: null, finished: 20, planned: 20, pending: 0, fault: null, problem: null}),
    'Run complete · 20 of 20 jobs finished');
  assert.match(describeRun({...state, status: 'failed', fault: 'the solver stopped'}), /^Run failed .* the solver stopped$/);
});

test('each suspect folder is left ordinary and gives the signs the local service gives', async () => {
  for (const one of suspects) {
    const tree = {};
    for (const [path, text] of Object.entries(one.files)) {
      const parts = path.split('/');
      let node = tree;
      for (const part of parts.slice(0, -1)) node = node[part] ??= {};
      node[parts.at(-1)] = text;
    }
    const source = entrySource(directory('folder', tree));
    assert.equal(await readRunFolder(source), null, one.name);
    assert.deepEqual(await runSuspicion(source), one.signs, one.name);
  }
});

test('a run.json that cannot be read leaves a dropped folder ordinary', async () => {
  const locked = {size: 10, slice: () => locked, text: () => Promise.reject(Error('NotReadableError'))};
  assert.equal(await readRunFolder(entrySource(directory('docs', {'run.json': locked, 'notes.txt': 'x'}))), null);
});

test('unsafe run integers keep their digits, numeric ordering and exact filter identity', () => {
  const input = '{"a":9007199254740993,"b":3,"c":1.5,"d":[9007199254740992,-9007199254740993]}';
  assert.equal(JSON.stringify(parseExact(input)), input);
  assert.ok(naturalCompare('sample9007199254740992', 'sample9007199254740993') < 0);
  const reversed = ['9007199254740993', '9007199254740992', '11', '-9007199254740993', '"9007199254740993"'];
  const records = parseExact('[' + reversed.map((token, index) => JSON.stringify({
    id: String(index), root: 'r', name: `out${index}.txt`, relativePath: `outputs/s/out${index}.txt`,
    output: 'out', stage: 's'
  }).slice(0, -1) + `,"sweepValues":[{"seed":${token}}]}`).join(',') + ']');
  const tokens = ['-9007199254740993', '11', '9007199254740992', '9007199254740993', '"9007199254740993"'];
  const items = new Collection(records).items;
  const seed = facets(items, new Map()).find(facet => facet.key === 'seed');
  assert.deepEqual(seed.values.map(entry => entry.token), tokens);
  assert.deepEqual(seed.values.map(entry => formatValue(entry.value)), tokens.map(token => token.replaceAll('"', '')));
  for (const token of tokens) {
    const active = new Map([['seed', new Set([token])]]);
    assert.deepEqual(items.filter(item => matchesFilters(item, active)).map(item => item.id), [String(reversed.indexOf(token))]);
    const missing = facets(items.filter(item => item.id !== String(reversed.indexOf(token))), active)
      .find(facet => facet.key === 'seed').values.find(entry => entry.token === token);
    assert.equal(JSON.stringify(missing.value), token);
  }
  const classic = records.map(item => ({...item, runSets: runRules.publicationSets(item.sweepValues)}));
  assert.deepEqual([...propertyFacets(classic).get('seed').keys()], reversed);
  const groups = groupTree(classic, ['seed'], [], runRules);
  assert.deepEqual(groups.map(node => node.path[0][1]), tokens);
  for (const node of groups) {
    assert.deepEqual(classic.filter(item => inGroupPath(item, node.path)), node.items);
    assert.deepEqual(classic.filter(item => matchesProperties(item, new Map(node.path))), node.items);
  }
});

test('mixed Classic groups consistently sort numeric values before text', () => {
  const tokens = ['-9007199254740993', '2.5', '11', '9007199254740993', '"2"'];
  const items = parseExact('[9007199254740993,"2",11,-9007199254740993,2.5]')
    .map((seed, index) => ({id: String(index), output: 'out', runSets: runRules.publicationSets([{seed}])}));
  for (let offset = 0; offset < items.length; offset++) {
    const rotated = [...items.slice(offset), ...items.slice(0, offset)];
    assert.deepEqual(groupTree(rotated, ['seed'], [], runRules).map(node => node.path[0][1]), tokens);
  }
});

test('verified companion properties preserve exact integer facets', async () => {
  const property = '9007199254740993';
  const bytes = new TextEncoder().encode('output');
  const hash = Buffer.from(await crypto.subtle.digest('SHA-256', bytes)).toString('hex');
  const relativePath = 'outputs/s/data.txt';
  const payload = {id: 'data', root: 'r', name: 'data.txt', relativePath, output: 'out', size: bytes.length,
    bytes: async () => bytes};
  const text = `{"version":"${VERSION}","artifact":{"file":"data.txt","sha256":"${hash}"},"properties":{"seed":${property},"control":11}}`;
  const companion = {root: 'r', name: 'data.metadata.json', describes: relativePath, size: text.length,
    text: async () => text};
  assert.deepEqual(await attachMetadata([payload, companion], parseExact), []);
  assert.equal(payload.metadataStatus, 'SHA-256 matched');
  assert.deepEqual([...propertyFacets([payload]).get('seed').keys()], [property]);
  assert.equal(matchesProperties(payload, new Map([['seed', property]])), true);
  const collection = new Collection([payload]);
  const [item] = collection.items;
  collection.setMetadata(item, payload.metadata, METADATA_VERIFIED);
  assert.deepEqual(facets(collection.items, new Map()).find(facet => facet.key === 'seed').values.map(row => row.token), [property]);
  assert.equal(matchesFilters(item, new Map([['seed', new Set([property])]])), true);
});

test('Classic declared companions preserve numeric geometry and exact sweep values', async () => {
  const corners = [[9007199254740992, 1, 0], [9007199254740996, 1, 0],
    [9007199254740996, 0, 0], [9007199254740992, 0, 0]];
  const bytes = new TextEncoder().encode('output');
  const hash = Buffer.from(await crypto.subtle.digest('SHA-256', bytes)).toString('hex');
  const relativePath = 'outputs/s/picture.png';
  const payload = {root: 'r', name: 'picture.png', relativePath, output: 'picture', size: bytes.length,
    bytes: async () => bytes};
  const text = JSON.stringify({
    version: VERSION, artifact: {file: payload.name, sha256: hash},
    spatial: {state: 'known', mapping: 'pixel-edge-rays-to-slice-plane', corners,
      cornerOrder: ['top-left', 'top-right', 'bottom-right', 'bottom-left']},
    sweepValues: parseExact('[{"seed":9007199254740993}]'),
  });
  const companion = {root: 'r', name: 'picture.png.metadata.json', describes: relativePath, size: text.length,
    text: async () => text};
  assert.deepEqual(await attachMetadata([payload, companion], parseExact), []);
  assert.equal(payload.metadataStatus, 'SHA-256 matched');
  assert.equal(payload.spatialWarning, undefined);
  assert.deepEqual(cornersFor(payload.metadata), corners);
  assert.equal(JSON.stringify(payload.metadata.sweepValues), '[{"seed":9007199254740993}]');
});

test('Explorer Player splits adjacent exact integer seeds and safe seeds into two panes', async () => {
  globalThis.location = new URL('http://localhost/');
  globalThis.window = {};
  globalThis.window.parent = globalThis.window;
  let PlayerView;
  try {
    ({PlayerView} = await import('../../src/schemaxis_viewer/explorer/player.mjs'));
  } finally {
    delete globalThis.location;
    delete globalThis.window;
  }
  for (const [early, late] of [['9007199254740992', '9007199254740993'], ['12', '13']]) {
    const records = [late, early].flatMap(seed => [0, 1].map(frame => ({
      id: `${seed}-${frame}`, root: 'r', relativePath: `outputs/v/${seed}-${frame}.png`, output: 'picture',
      sweepValues: parseExact(`[{"seed":${seed},"frame":${frame}}]`),
    })));
    const groups = groupItems(new Collection(records).items, ['@sequence']);
    assert.deepEqual(groups.map(group => group.items.length), [2, 2]);
    groups.reverse();
    const app = {
      playerState: {panes: [{groupId: groups[0].id, index: 1}], index: 1},
      sequences() { return groups; },
      findSequence(id) { return groups.find(group => group.id === id); },
      toast(message) { assert.fail(message); },
    };
    const player = new PlayerView(app, {classList: new Set()});
    let renders = 0;
    player.render = function countRender() { renders++; };

    player.split('seed');

    assert.equal(renders, 1);
    assert.equal(app.playerState.splitBy, 'seed');
    assert.deepEqual(app.playerState.panes.map(pane => [app.findSequence(pane.groupId).items[0].id, pane.index]),
      [[`${early}-0`, 1], [`${late}-0`, 1]]);
  }
});

test('exact filename and run frames form ordered Explorer sequences', () => {
  const early = '9007199254740992', late = '9007199254740993';
  const named = [late, early].map((value, index) => ({
    id: String(index), root: 'r', relativePath: `00000${index}__frame_${value}.png`,
  }));
  const published = named.map((item, index) => ({
    ...item, output: 'picture', sweepValues: parseExact(`[{"frame":${[late, early][index]}}]`),
  }));
  for (const records of [named, published]) {
    const sequence = groupItems(new Collection(records).items, ['@sequence']);
    assert.equal(sequence.length, 1);
    assert.equal(sequence[0].sequence, true);
    assert.equal(sequence[0].order, 'frame');
    assert.deepEqual(sequence[0].items.map(item => JSON.stringify(item.props.frame)), [early, late]);
  }
});

test('suspect folders are marked by source identity, including a dropped subfolder', () => {
  const broken = {folder: 'same', signs: ['layout']};
  const dropped = {folder: 'bad', path: 'bad', signs: ['part']};
  const collection = new Collection([], [
    {root: 'damaged', label: 'same', suspect: [broken]},
    {root: 'healthy', label: 'same', run: {}},
    {root: 'drop', label: 'Dropped files', suspect: [dropped]}
  ]);
  assert.equal(collection.folders.nodes.get('damaged').suspect, broken);
  assert.equal(collection.folders.nodes.get('healthy').suspect, undefined);
  assert.equal(collection.folders.nodes.get('drop').suspect, undefined);
  assert.equal(collection.folders.nodes.get('drop/bad').suspect, dropped);
});

test('without a plan the values of verified metadata stand in for it, and a whole list is one value', () => {
  const records = [0, 1].map(index => ({id: String(index), root: 'r', relativePath: `outputs/v/picture${index}.png`,
    output: 'picture', stage: 'view', properties: null, sweepValues: null}));
  const collection = new Collection(records);
  collection.items.forEach((item, index) => collection.setMetadata(item,
    {properties: {time: 1, direction: index ? [1, 1, -0.5] : [0, 1, 0]}}, METADATA_VERIFIED));
  const direction = facets(collection.items, new Map()).find(facet => facet.key === 'direction');
  assert.deepEqual(direction.values.map(entry => [entry.value, entry.count]), [[[0, 1, 0], 1], [[1, 1, -0.5], 1]]);
  assert.deepEqual(collection.items.filter(item => matchesFilters(item, filters([['direction', [[0, 1, 0]]]])))
    .map(item => item.id), ['0']);
  assert.equal(collection.items[0].sources.direction, 'meta');
});

test('an output name that more than one stage publishes is shown with its stage', () => {
  const records = [['setup', 'case'], ['solve', 'case'], ['view', 'picture']].map(([stage, output], index) => ({
    id: String(index), root: 'r', relativePath: `outputs/${stage}/${output}`, output, stage, kind: 'folder',
    properties: {}, sweepValues: [{}]}));
  assert.deepEqual(new Collection(records).items.map(item => item.stageShown), [true, true, false]);
});
