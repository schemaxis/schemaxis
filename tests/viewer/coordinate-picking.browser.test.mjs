// Copyright (C) 2026 David L. F. Gaden. SPDX-License-Identifier: Apache-2.0
// Coordinate picking and boxes in the Explorer's 3D view, in headless Chromium with
// WebGL, served by the real local viewer server. Expected points come from an
// analytic model of the fixture (a plane and an axis-aligned cube, both far from
// the origin) and the camera's documented pinhole projection, never from the
// viewer's own picking.
import test from 'node:test';
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createHash} from 'node:crypto';
import {mkdtemp, mkdir, readdir, rm, symlink, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {crc32, deflateSync} from 'node:zlib';
import {launch} from '../browser/cdp.mjs';

const SOURCE = fileURLToPath(new URL('../../src/', import.meta.url));
const EXPLORER = join(SOURCE, 'schemaxis_viewer', 'explorer');
const SHOTS = process.env.VIEWER_SCREENSHOTS;
const PLANE = [[1000, 2004, 500], [1004, 2004, 500], [1004, 2000, 500], [1000, 2000, 500]];
const SITE = [[0, 20000, 0.004], [20000, 20000, 0.004], [20000, 0, 0.004], [0, 0, 0.004]];
const CUBE = {low: [1001, 2001, 500.5], high: [1002, 2002, 501.5]};
const CYAN = [64, 217, 242], ORANGE = [255, 179, 51];

const sub = (a, b) => a.map((v, i) => v - b[i]);
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const unit = a => a.map(v => v / Math.hypot(...a));

function png(width, height, pixel) {
  const raw = Buffer.alloc((width * 4 + 1) * height);
  for (let y = 0; y < height; y++) for (let x = 0; x < width; x++) raw.set(pixel(x, y), y * (width * 4 + 1) + 1 + x * 4);
  const chunk = (type, data) => {
    const body = Buffer.concat([Buffer.from(type), data]), head = Buffer.alloc(4), tail = Buffer.alloc(4);
    head.writeUInt32BE(data.length);
    tail.writeUInt32BE(crc32(body));
    return Buffer.concat([head, body, tail]);
  };
  const header = Buffer.from([0, 0, 0, 0, 0, 0, 0, 0, 8, 6, 0, 0, 0]);
  header.writeUInt32BE(width, 0);
  header.writeUInt32BE(height, 4);
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', header), chunk('IDAT', deflateSync(raw)),
    chunk('IEND', Buffer.alloc(0))]);
}

function cubeSTL({low, high}) {
  const c = n => [0, 1, 2].map(i => (n >> i) & 1 ? high[i] : low[i]);
  const faces = [[0, 2, 6, 4], [1, 5, 7, 3], [0, 4, 5, 1], [2, 3, 7, 6], [0, 1, 3, 2], [4, 6, 7, 5]];
  const facet = points => `facet normal 0 0 0\nouter loop\n${points.map(p => `vertex ${c(p).join(' ')}`).join('\n')}\nendloop\nendfacet\n`;
  return `solid cube\n${faces.map(([a, b, d, e]) => facet([a, b, d]) + facet([a, d, e])).join('')}endsolid cube\n`;
}

async function fixture(scratch, {corners, meshFolder, invalidPlane, delayedAssets}) {
  const data = join(scratch, 'data');
  await mkdir(data);
  const image = png(64, 64, (x, y) => x < 32 ? (y < 32 ? [220, 40, 40, 255] : [230, 200, 40, 255]) : (y < 32 ? [40, 170, 60, 255] : [150, 60, 170, 255]));
  await writeFile(join(data, 'plane.png'), image);
  await writeFile(join(data, 'plane.png.metadata.json'), JSON.stringify({version: 'schemaxis.artifact-metadata/1',
    artifact: {file: 'plane.png', sha256: invalidPlane ? '0'.repeat(64) : createHash('sha256').update(image).digest('hex')},
    spatial: {state: 'known', frame: 'model', units: 'm', corners}}));
  if (meshFolder) await mkdir(join(data, meshFolder));
  await writeFile(join(data, meshFolder, 'cube.stl'), cubeSTL(CUBE));
  await writeFile(join(data, 'notes.txt'), 'A file that cannot be placed in 3D.\n');
  if (delayedAssets.includes('notes.txt.metadata.json')) await writeFile(join(data, 'notes.txt.metadata.json'), '{}');
  return data;
}

async function serve(scratch, data, webRoot, embedded) {
  const code = ['import sys', 'from pathlib import Path', 'from schemaxis_viewer.__main__ import make_server',
    'server = make_server([sys.argv[1]], history=Path(sys.argv[2]), web_root=Path(sys.argv[3]))',
    "server.RequestHandlerClass.viewer_embedded = sys.argv[4] == 'embedded'",
    'print(server.viewer_url, flush=True)', 'server.serve_forever()'].join('\n');
  const child = spawn('python3', ['-c', code, data, join(scratch, 'history.json'), webRoot, embedded ? 'embedded' : 'standalone'],
    {env: {...process.env, PYTHONPATH: SOURCE}, stdio: ['ignore', 'pipe', 'inherit']});
  const url = await new Promise((resolve, reject) => {
    let output = '';
    const timer = setTimeout(() => reject(Error('viewer server did not start')), 20000);
    child.stdout.on('data', chunk => {
      output += chunk;
      const match = output.match(/^(http\S+)$/m);
      if (match) {
        clearTimeout(timer);
        resolve(match[1]);
      }
    });
    child.on('exit', status => reject(Error(`viewer server exited ${status}`)));
  });
  return {url, close: () => child.kill()};
}

async function delayAssets(s, url, names) {
  const inventory = await (await fetch(url + 'inventory.json')).json();
  const assets = names.map(name => {
    const asset = inventory.find(record => record.relativePath === name);
    assert.ok(asset, `No fixture asset named ${name}`);
    return [new URL(asset.url, url).pathname, name];
  });
  await s.send('Page.addScriptToEvaluateOnNewDocument', {source: `
    const fixtureFetch = window.fetch.bind(window);
    const fixtureAssets = new Map(${JSON.stringify(assets)});
    const fixtureGates = new Map(${JSON.stringify(names)}.map(name => [name, Promise.withResolvers()]));
    window.releaseAsset = name => fixtureGates.get(name).resolve();
    window.fetch = async function gatedFetch(url, options) {
      const name = fixtureAssets.get(new URL(url, location.href).pathname);
      if (name) await fixtureGates.get(name).promise;
      return fixtureFetch(url, options);
    };
  `});
}

async function session(t, {embedded = false, corners = PLANE, delayedAssets = [], meshFolder = '', invalidPlane = false} = {}) {
  const scratch = await mkdtemp(join(tmpdir(), 'schemaxis-picking-'));
  const data = await fixture(scratch, {corners, meshFolder, invalidPlane, delayedAssets});
  let webRoot = EXPLORER;
  if (embedded) {
    webRoot = join(scratch, 'web');
    await mkdir(webRoot);
    for (const name of await readdir(EXPLORER)) await symlink(join(EXPLORER, name), join(webRoot, name));
    await writeFile(join(webRoot, 'embed.html'), '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Embedding page</title>'
      + '<link rel="stylesheet" href="embed.css"></head><body><iframe id="viewer" src="index.html" title="Explorer"></iframe>'
      + '<script type="module" src="embed.mjs"></script></body></html>');
    await writeFile(join(webRoot, 'embed.css'), 'body { margin: 0; } iframe { display: block; border: 0; width: 100vw; height: 100vh; }');
    await writeFile(join(webRoot, 'embed.mjs'), `const frame = document.getElementById('viewer');
window.received = [];
window.addEventListener('message', event => {
  if (event.source === frame.contentWindow && event.origin === location.origin) window.received.push(event.data);
});
window.send = message => frame.contentWindow.postMessage(message, location.origin);
`);
  }
  const server = await serve(scratch, data, webRoot, embedded);
  const s = await launch({root: scratch, width: 1900, height: 1000});
  t.after(async () => {
    await s.close();
    server.close();
    await rm(scratch, {recursive: true, force: true});
  });
  await s.send('Emulation.setFocusEmulationEnabled', {enabled: true});
  await s.send('Browser.grantPermissions', {origin: new URL(server.url).origin, permissions: ['clipboardReadWrite', 'clipboardSanitizedWrite']});
  if (delayedAssets.length) await delayAssets(s, server.url, delayedAssets);
  await s.send('Page.navigate', {url: server.url + (embedded ? 'embed.html' : '')});
  await s.wait('document.readyState === "complete"', 'page load');
  const W = embedded ? 'document.querySelector("iframe").contentWindow' : 'window';
  const ctx = {s, W, D: `${W}.document`, X: `${W}.artifactExplorer`};
  await s.wait(`${ctx.X}?.collection?.items.length === 3`, 'fixture collection');
  if (!delayedAssets.includes('plane.png.metadata.json')) {
    await s.wait(`${ctx.X}.metaPending === 0 && ${ctx.X}.collection.items.some(item => item.spatial)`, 'verified plane metadata');
  }
  return ctx;
}

const ev = (ctx, expression) => ctx.s.evaluate(expression);
const frames = ctx => ev(ctx, `new Promise(done => ${ctx.W}.requestAnimationFrame(() => ${ctx.W}.requestAnimationFrame(() => done(true))))`);

async function frameOffset(ctx) {
  if (ctx.W === 'window') return [0, 0];
  return ev(ctx, '(() => {const r = document.querySelector("iframe").getBoundingClientRect(); return [r.left, r.top];})()');
}

async function nodeCentre(ctx, finder) {
  const [ox, oy] = await frameOffset(ctx);
  const rect = await ev(ctx, `(() => {const n = (${finder})(${ctx.D}); if (!n) return null; const r = n.getBoundingClientRect();
    return {x: r.left + r.width / 2, y: r.top + r.height / 2, disabled: !!n.disabled, title: n.title};})()`);
  assert.ok(rect, `missing control ${finder}`);
  return {...rect, x: rect.x + ox, y: rect.y + oy};
}

async function mouse(ctx, type, x, y, extra = {}) {
  await ctx.s.send('Input.dispatchMouseEvent', {type, x, y, button: 'left', clickCount: 1, ...extra});
}

async function clickAt(ctx, x, y) {
  await mouse(ctx, 'mouseMoved', x, y, {button: 'none'});
  await mouse(ctx, 'mousePressed', x, y, {buttons: 1});
  await mouse(ctx, 'mouseReleased', x, y);
  await frames(ctx);
}

async function press(ctx, finder) {
  const centre = await nodeCentre(ctx, finder);
  assert.equal(centre.disabled, false, `${finder} is disabled`);
  await clickAt(ctx, centre.x, centre.y);
}

const button = text => `d => [...d.querySelectorAll('button')].find(n => n.textContent.trim() === ${JSON.stringify(text)})`;
const planeVisibility = 'd => d.querySelector(\'[aria-label="Show this stack"]\')';
const meshVisibility = `d => [...d.querySelectorAll('.space-panel label.check')].find(n => n.textContent.includes('cube.stl')).querySelector('input')`;

async function drag(ctx, x, y, dx, dy) {
  await mouse(ctx, 'mouseMoved', x, y, {button: 'none'});
  await mouse(ctx, 'mousePressed', x, y, {buttons: 1});
  for (let step = 1; step <= 6; step++) await mouse(ctx, 'mouseMoved', x + dx * step / 6, y + dy * step / 6, {buttons: 1});
  await mouse(ctx, 'mouseReleased', x + dx, y + dy);
  await frames(ctx);
}

// The camera's own parameters, in the page's coordinates. The target is stored
// relative to the renderer's origin, so the origin is added back here; everything
// else below is computed independently of the renderer.
async function camera(ctx) {
  const [ox, oy] = await frameOffset(ctx);
  const c = await ev(ctx, `(() => {const r = ${ctx.X}.view.renderer, b = r.canvas.getBoundingClientRect();
    return {camera: r.camera, origin: r.origin, up: r.up, rect: {left: b.left, top: b.top, width: b.width, height: b.height}};})()`);
  assert.equal(c.up, 'z');
  const {yaw, pitch, distance} = c.camera;
  const target = c.camera.target.map((v, i) => v + c.origin[i]);
  const eye = target.map((v, i) => v + [Math.cos(pitch) * Math.cos(yaw), Math.cos(pitch) * Math.sin(yaw), Math.sin(pitch)][i] * distance);
  const f = unit(sub(target, eye)), r = unit(cross(f, [0, 0, 1])), u = cross(r, f);
  return {eye, f, r, u, k: Math.tan(0.3), aspect: c.rect.width / c.rect.height,
    rect: {...c.rect, left: c.rect.left + ox, top: c.rect.top + oy}, inner: c.rect};
}

function screen(v, p) {
  const d = sub(p, v.eye), z = dot(d, v.f);
  return [v.rect.left + (dot(d, v.r) / (z * v.k * v.aspect) + 1) / 2 * v.rect.width, v.rect.top + (1 - dot(d, v.u) / (z * v.k)) / 2 * v.rect.height];
}

// What lies under page pixel (x, y): the horizontal plane inside its corners, and
// the cube by the slab method, nearest first.
function under(v, x, y, {cube = true, corners = PLANE} = {}) {
  const nx = ((x - v.rect.left) / v.rect.width * 2 - 1) * v.k * v.aspect, ny = (1 - (y - v.rect.top) / v.rect.height * 2) * v.k;
  const d = unit(v.f.map((f, i) => f + v.r[i] * nx + v.u[i] * ny)), at = t => v.eye.map((e, i) => e + d[i] * t);
  const hits = [];
  const tp = (corners[0][2] - v.eye[2]) / d[2], p = at(tp), inside = i => p[i] >= Math.min(...corners.map(c => c[i]))
    && p[i] <= Math.max(...corners.map(c => c[i]));
  if (tp > 0 && inside(0) && inside(1)) hits.push({name: 'plane.png', t: tp, point: p, normal: [0, 0, 1]});
  if (cube) {
    let near = -Infinity, far = Infinity, normal = null;
    for (let i = 0; i < 3; i++) {
      const a = (CUBE.low[i] - v.eye[i]) / d[i], b = (CUBE.high[i] - v.eye[i]) / d[i];
      if (Math.min(a, b) > near) [near, normal] = [Math.min(a, b), [0, 1, 2].map(k => k === i ? 1 : 0)];
      far = Math.min(far, Math.max(a, b));
    }
    if (near <= far && near > 0) hits.push({name: 'cube.stl', t: near, point: at(near), normal});
  }
  hits.sort((a, b) => a.t - b.t);
  return {hit: hits[0] || null, hits, direction: d};
}

// Two screen pixels of world distance at the hit's depth, widened by the slant of
// the surface to the ray; the fixture's coordinates are exact in float32.
function tolerance(v, hit, direction) {
  return 2 * (2 * hit.t * v.k / v.rect.height) / Math.max(Math.abs(dot(direction, hit.normal)), 0.2);
}

function near(actual, expected, tol, label) {
  for (let i = 0; i < 3; i++) assert.ok(Math.abs(actual[i] - expected[i]) <= tol,
    `${label}: axis ${'XYZ'[i]} ${actual[i]} vs ${expected[i]} (tolerance ${tol.toFixed(5)})`);
}

// A visible pixel over the target point, at whole pixels, with its predicted hit.
async function aim(ctx, v, point, options) {
  const [x, y] = screen(v, point).map(Math.round);
  const prediction = under(v, x, y, options);
  const free = await ev(ctx, `${ctx.D}.elementFromPoint(${x - (v.rect.left - v.inner.left)}, ${y - (v.rect.top - v.inner.top)}) === ${ctx.X}.view.canvas`);
  assert.ok(free, `pixel ${x},${y} for ${point} is covered by a panel`);
  return {x, y, ...prediction};
}

async function readout(ctx) {
  return ev(ctx, `(() => {const n = ${ctx.D}.querySelector('[data-role=picked-point]'); if (!n) return null;
    const cells = [...n.querySelectorAll('td.value')], triple = n.querySelector('[data-role=triple]').textContent;
    return {xyz: cells.slice(0, 3).map(c => Number(c.textContent)), titles: cells.slice(0, 3).map(c => c.title), on: cells[3].textContent,
      triple, full: JSON.parse(triple)};})()`);
}

async function boxes(ctx) {
  return ev(ctx, `[...${ctx.D}.querySelectorAll('[data-role=box]')].map(n => ({label: n.querySelector('button').textContent,
    selected: n.querySelector('button').getAttribute('aria-pressed') === 'true',
    min: JSON.parse(n.querySelector('[data-role=min]').textContent), max: JSON.parse(n.querySelector('[data-role=max]').textContent)}))`);
}

// The 5×5 block of drawn pixels around page pixel (x, y).
async function pixels(ctx, v, x, y) {
  return ev(ctx, `(() => {const c = ${ctx.X}.view.canvas, gl = c.getContext('webgl'), p = new Uint8Array(4), out = [];
    const cx = ${Math.round(x - v.rect.left)}, cy = ${Math.round(y - v.rect.top)};
    for (let dy = -2; dy <= 2; dy++) for (let dx = -2; dx <= 2; dx++) {
      gl.readPixels(cx + dx, c.height - 1 - (cy + dy), 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, p); out.push([...p]);}
    return out;})()`);
}

const has = (block, colour) => block.some(p => colour.every((c, i) => Math.abs(p[i] - c) <= 45));
const hint = ctx => ev(ctx, `${ctx.D}.querySelector('.space-hint').textContent`);

async function open3D(ctx) {
  await press(ctx, `d => [...d.querySelectorAll('.views button')].find(n => n.textContent.includes('3D'))`);
  await ctx.s.wait(`(() => {const r = ${ctx.X}.view?.renderer; return r && r.planes.length === 1 && r.meshes.length === 1
    && r.meshes[0].visible && [...r.textures.values()].every(t => t.ready);})()`, '3D scene with plane texture and cube');
  await press(ctx, button('Fit view'));
}

test('pick points on a translated plane and cube: nearest surface, hidden geometry, miss, copy and Esc', async t => {
  const ctx = await session(t);
  await open3D(ctx);
  let v = await camera(ctx);
  const picks = [];
  const pick = async (target, options, label) => {
    const aimed = await aim(ctx, v, target, options);
    await press(ctx, button('Pick point'));
    assert.match(await hint(ctx), /Click a slice or model to pick a point · Esc cancels/);
    await clickAt(ctx, aimed.x, aimed.y);
    const shown = await readout(ctx);
    near(shown.xyz, aimed.hit.point, tolerance(v, aimed.hit, aimed.direction), label);
    assert.equal(shown.on, aimed.hit.name, `${label}: source`);
    shown.full.forEach((value, i) => {
      assert.ok(Math.abs(shown.xyz[i] - value) <= 1e-9 * Math.max(1, Math.abs(value)), `${label}: readout ${shown.xyz[i]} shortens ${value}`);
      assert.equal(shown.titles[i], String(value), `${label}: the full value is on the readout`);
    });
    assert.ok(shown.xyz[0] > 999 && shown.xyz[1] > 1999, `${label}: data coordinates, not renderer-local`);
    picks.push({label, pixel: [aimed.x, aimed.y], expected: aimed.hit.point, shown: shown.xyz, on: shown.on});
    return {aimed, shown};
  };

  const plane = await pick([1003.2, 2000.6, 500], {}, 'plane');
  assert.equal(plane.aimed.hit.name, 'plane.png');
  await press(ctx, `d => d.querySelector('[aria-label="Copy point"]')`);
  assert.equal(await ev(ctx, 'navigator.clipboard.readText()'), plane.shown.triple, 'Copy carries the shown triple');

  const face = await pick([1001.5, 2001, 501], {}, 'cube front face');
  assert.equal(face.aimed.hit.name, 'cube.stl');
  assert.deepEqual(face.aimed.hit.normal, [0, 1, 0], 'the -Y face faces this camera');
  const behind = face.aimed.hits.find(hit => hit.name === 'plane.png');
  assert.ok(behind && behind.t > face.aimed.hit.t, 'the plane lies farther along the same ray');
  await press(ctx, `d => d.querySelector('[aria-label="Copy point"]')`);
  assert.equal(await ev(ctx, 'navigator.clipboard.readText()'), face.shown.triple);

  const side = await pick([1002, 2001.5, 501], {}, 'cube +X face');
  assert.equal(side.aimed.hit.name, 'cube.stl');
  assert.deepEqual(side.aimed.hit.normal, [1, 0, 0], 'the ray enters the +X face and leaves by a face stored after it');

  await press(ctx, `d => [...d.querySelectorAll('.space-panel label.check')].find(n => n.textContent.includes('cube.stl')).querySelector('input')`);
  assert.equal(await ev(ctx, `${ctx.X}.view.renderer.meshes[0].visible`), false);
  v = await camera(ctx);
  const hidden = await pick([1001.5, 2001, 501], {cube: false}, 'through the hidden cube');
  assert.equal(hidden.aimed.hit.name, 'plane.png');
  near(hidden.shown.xyz, behind.point, tolerance(v, behind, face.aimed.direction), 'hidden cube yields the plane behind it');
  await press(ctx, `d => [...d.querySelectorAll('.space-panel label.check')].find(n => n.textContent.includes('cube.stl')).querySelector('input')`);

  const missX = Math.round(v.rect.left + v.rect.width - 40), missY = Math.round(v.rect.top + 40);
  assert.equal(under(v, missX, missY).hit, null, 'nothing lies under the miss pixel');
  await press(ctx, button('Pick point'));
  await clickAt(ctx, missX, missY);
  assert.deepEqual((await readout(ctx)).xyz, hidden.shown.xyz, 'a miss leaves the last point');
  assert.match(await ev(ctx, `document.querySelector('.toast')?.textContent || ''`), /Nothing to pick there/);
  await ctx.s.key('Escape');
  assert.equal(await ev(ctx, `${ctx.X}.spaceState.tool`), null, 'Esc ends the unfinished pick');
  assert.doesNotMatch(await hint(ctx), /Esc cancels/);
  if (SHOTS) await ctx.s.screenshot(join(SHOTS, 'picking-points.png'));

  const search = await nodeCentre(ctx, `d => d.querySelector('[aria-label="Search"]')`);
  await clickAt(ctx, search.x, search.y);
  await ctx.s.type('notes');
  await ctx.s.wait(`${ctx.D}.querySelector('[data-role=pick-unavailable]') !== null`, 'picking unavailable note');
  const tool = await nodeCentre(ctx, button('Pick point'));
  assert.equal(tool.disabled, true);
  assert.match(tool.title, /Picking is unavailable/);
  assert.deepEqual(ctx.s.exceptions, [], 'no page exceptions');
  console.log('# measured picks', JSON.stringify(picks));
});

test('box from two picked corners: bounds, drawn outline, tracking, selection, Esc keeps it, ordinary selection', async t => {
  const ctx = await session(t);
  await open3D(ctx);
  let v = await camera(ctx);
  await press(ctx, button('Box'));
  const a = await aim(ctx, v, [1003, 2000.5, 500]);
  assert.equal(a.hit.name, 'plane.png');
  await clickAt(ctx, a.x, a.y);
  assert.match(await hint(ctx), /opposite corner/);
  const centre = [v.rect.left + v.rect.width * 0.6, v.rect.top + v.rect.height * 0.75];
  await drag(ctx, centre[0], centre[1], 70, 30);
  assert.match(await hint(ctx), /opposite corner/, 'orbiting between the corners keeps the first');
  v = await camera(ctx);
  const b = await aim(ctx, v, [1001.5, 2001.5, 501.5]);
  assert.equal(b.hit.name, 'cube.stl');
  assert.deepEqual(b.hit.normal, [0, 0, 1], 'second corner on the cube top');
  const low = [0, 1, 2].map(i => Math.min(a.hit.point[i], b.hit.point[i])), high = [0, 1, 2].map(i => Math.max(a.hit.point[i], b.hit.point[i]));
  const edge = [[low[0], low[1], high[2]], [high[0], low[1], high[2]]];
  const middle = screen(v, edge[0].map((value, i) => (value + edge[1][i]) / 2));
  const before = await pixels(ctx, v, ...middle);
  await clickAt(ctx, b.x, b.y);
  const [made] = await boxes(ctx);
  const tol = tolerance(v, b.hit, b.direction) + tolerance(v, a.hit, a.direction);
  near(made.min, low, tol, 'box min');
  near(made.max, high, tol, 'box max');
  assert.ok(made.max.every((value, i) => value - made.min[i] > 0.4), 'a volume on every axis');
  assert.equal(made.selected, false);
  const after = await pixels(ctx, v, ...middle);
  assert.ok(!has(before, CYAN) && has(after, CYAN), `outline drawn at ${middle}: before ${JSON.stringify(before)} after ${JSON.stringify(after)}`);
  if (SHOTS) await ctx.s.screenshot(join(SHOTS, 'picking-box.png'));

  await drag(ctx, centre[0], centre[1], -120, 20);
  await mouse(ctx, 'mouseWheel', centre[0], centre[1], {button: 'none', deltaX: 0, deltaY: -200});
  await frames(ctx);
  v = await camera(ctx);
  const moved = screen(v, edge[0].map((value, i) => (value + edge[1][i]) / 2));
  assert.ok(Math.hypot(moved[0] - middle[0], moved[1] - middle[1]) > 20, 'the camera moved the edge on screen');
  assert.ok(has(await pixels(ctx, v, ...moved), CYAN), 'the outline follows the geometry');
  await clickAt(ctx, Math.round(moved[0]), Math.round(moved[1]));
  assert.equal((await boxes(ctx))[0].selected, true, 'clicking the outline selects the box');
  assert.ok(has(await pixels(ctx, v, ...moved), ORANGE), 'the selected outline is highlighted');
  if (SHOTS) await ctx.s.screenshot(join(SHOTS, 'picking-box-selected.png'));

  await press(ctx, button('Box'));
  const c = await aim(ctx, v, [1000.6, 2003.4, 500]);
  await clickAt(ctx, c.x, c.y);
  assert.match(await hint(ctx), /opposite corner/);
  await ctx.s.key('Escape');
  assert.deepEqual(await boxes(ctx), [{...made, selected: true}], 'Esc leaves the finished box');
  assert.equal(await ev(ctx, `${ctx.X}.spaceState.first`), null);

  const slice = await aim(ctx, v, [1000.5, 2003.5, 500], {cube: false});
  await clickAt(ctx, slice.x, slice.y);
  assert.deepEqual(await ev(ctx, `[...${ctx.X}.selection].map(id => ${ctx.X}.collection.byId.get(id).name)`), ['plane.png'],
    'a click on a slice outside pick mode still selects it');
  assert.equal(await ev(ctx, `${ctx.D}.querySelector('#inspector h2')?.textContent`), 'plane.png');
  assert.deepEqual(ctx.s.exceptions, [], 'no page exceptions');
  console.log('# measured box', JSON.stringify({corners: [a.hit.point, b.hit.point], shown: made, edgePixel: middle, movedPixel: moved}));
});

test('an embedding page requests a point, sees Esc and refusal, sends a labelled box and gets its selection', async t => {
  const ctx = await session(t, {embedded: true});
  const received = type => ev(ctx, `window.received.filter(m => m.type === ${JSON.stringify(type)})`);
  await ctx.s.wait('window.received.some(m => m.type === "artifact-ready")', 'viewer ready message');
  await ev(ctx, `send({type: 'artifact-pick-request', id: 'r1', kind: 'point', label: 'the probe location'})`);
  await ctx.s.wait(`(() => {const r = ${ctx.X}.view?.renderer; return r && r.planes.length === 1 && r.meshes.length === 1
    && [...r.textures.values()].every(t => t.ready);})()`, 'embedded 3D scene');
  assert.match(await hint(ctx), /Pick a point for the probe location · Esc cancels/);
  await press(ctx, button('Fit view'));
  let v = await camera(ctx);
  const face = await aim(ctx, v, [1001.5, 2001, 501]);
  assert.equal(face.hit.name, 'cube.stl');
  await clickAt(ctx, face.x, face.y);
  await ctx.s.wait('window.received.some(m => m.type === "artifact-pick")', 'pick message');
  const [answer] = await received('artifact-pick');
  assert.equal(answer.id, 'r1');
  assert.equal(answer.source.name, 'cube.stl');
  near(answer.point, face.hit.point, tolerance(v, face.hit, face.direction), 'embedded pick');

  await ev(ctx, `send({type: 'artifact-pick-request', id: 'r2', kind: 'point', label: 'a second point'})`);
  await ctx.s.wait(`${ctx.X}.spaceState.request?.id === 'r2'`, 'second request');
  await ctx.s.key('Escape');
  await ctx.s.wait('window.received.some(m => m.type === "artifact-pick-cancel" && m.id === "r2")', 'cancel message');
  await ev(ctx, `send({type: 'artifact-pick-request', id: 'r3', kind: 'box', label: 'a volume'})`);
  await ctx.s.wait('window.received.some(m => m.type === "artifact-pick-cancel" && m.id === "r3")', 'refused request');
  assert.match((await received('artifact-pick-cancel')).find(m => m.id === 'r3').reason, /only a point/);
  assert.equal((await received('artifact-pick')).length, 1, 'cancelled requests send no point');

  v = await camera(ctx);
  await press(ctx, button('Box'));
  for (const corner of [[1003, 2000.5, 500], [1001.5, 2001.5, 501.5]]) {
    const aimed = await aim(ctx, v, corner);
    await clickAt(ctx, aimed.x, aimed.y);
  }
  const [local] = await boxes(ctx);
  assert.equal(local.label, 'Box 1');
  const localEdge = screen(v, [(local.min[0] + local.max[0]) / 2, local.min[1], local.max[2]]).map(Math.round);
  const zone = {id: 'box-1', kind: 'box', label: 'Inlet zone', min: [1003.5, 2003.5, 500], max: [1000.5, 2002.5, 501]};
  const edge = [[1000.5, 2002.5, 501], [1003.5, 2002.5, 501]];
  const middle = screen(v, edge[0].map((value, i) => (value + edge[1][i]) / 2));
  const before = await pixels(ctx, v, ...middle);
  await ev(ctx, `send(${JSON.stringify({type: 'artifact-overlays', overlays: [zone]})})`);
  await ctx.s.wait(`${ctx.D}.querySelectorAll('[data-role=box]').length === 2`, 'host box listed');
  await frames(ctx);
  const hostRow = {label: 'Inlet zone', selected: false, min: [1000.5, 2002.5, 500], max: [1003.5, 2003.5, 501]};
  assert.deepEqual(await boxes(ctx), [local, hostRow]);
  assert.ok(!has(before, CYAN) && has(await pixels(ctx, v, ...middle), CYAN), 'host box outline drawn');
  await clickAt(ctx, Math.round(middle[0]), Math.round(middle[1]));
  await ctx.s.wait('window.received.some(m => m.type === "artifact-overlay-select")', 'selection message');
  assert.deepEqual(await received('artifact-overlay-select'), [{type: 'artifact-overlay-select', id: 'box-1'}]);
  assert.deepEqual((await boxes(ctx)).map(row => row.selected), [false, true], 'only the host box is selected');
  await clickAt(ctx, ...localEdge);
  assert.deepEqual((await boxes(ctx)).map(row => row.selected), [true, false], 'the outline selects the local box alone');
  assert.equal((await received('artifact-overlay-select')).length, 1, 'a local box sends nothing');
  await ev(ctx, `send({type: 'artifact-overlays', overlays: []})`);
  await ctx.s.wait(`${ctx.D}.querySelectorAll('[data-role=box]').length === 1`, 'host box removed');
  assert.deepEqual(await boxes(ctx), [{...local, selected: true}], 'removing the host box keeps the local box and its selection');

  await press(ctx, `d => d.querySelector('[aria-label="Show this stack"]')`);
  await press(ctx, `d => [...d.querySelectorAll('.space-panel label.check')].find(n => n.textContent.includes('cube.stl')).querySelector('input')`);
  assert.equal(await ev(ctx, `${ctx.X}.view.pickable()`), false);
  await ev(ctx, `send({type: 'artifact-pick-request', id: 'r4', kind: 'point'})`);
  await ctx.s.wait('window.received.some(m => m.type === "artifact-pick-cancel" && m.id === "r4")', 'refusal with nothing shown');
  assert.match((await received('artifact-pick-cancel')).find(m => m.id === 'r4').reason, /no slice or model is shown/);
  assert.equal(await ev(ctx, `${ctx.X}.spaceState.request`), null);
  assert.equal((await received('artifact-pick')).length, 1);
  if (SHOTS) await ctx.s.screenshot(join(SHOTS, 'picking-embedded.png'));
  assert.deepEqual(ctx.s.exceptions, [], 'no page exceptions');
  console.log('# embedded messages', JSON.stringify(await ev(ctx, 'window.received')));
});

test('a pending embedded request survives visible geometry loads and cancels once when all geometry is hidden', async t => {
  const ctx = await session(t, {embedded: true, delayedAssets: ['plane.png.metadata.json', 'cube.stl']});
  await ctx.s.wait('window.received.some(m => m.type === "artifact-ready")', 'viewer ready message');
  const state = `${ctx.X}.spaceState`;
  const view = `${ctx.X}.view`;
  const answers = id => ev(ctx, `window.received.filter(m => m.id === ${JSON.stringify(id)})`);
  await ev(ctx, `send({type: 'artifact-pick-request', id: 'hide-all', kind: 'point'})`);
  await ctx.s.wait(`${state}.request?.id === 'hide-all' && ${ctx.X}.metaPending === 1
    && [...${state}.meshes.values()].some(entry => entry.loading)`, 'request waiting on both assets');
  assert.equal(await ev(ctx, `${view}.pickable()`), false);
  assert.deepEqual(await answers('hide-all'), []);

  await ev(ctx, `${ctx.W}.releaseAsset('plane.png.metadata.json')`);
  await ctx.s.wait(`${ctx.X}.metaPending === 0 && ${view}.renderer.planes.length === 1`, 'loaded plane');
  await press(ctx, planeVisibility);
  assert.equal(await ev(ctx, `${view}.pickable()`), false);
  assert.equal(await ev(ctx, `${state}.request?.id`), 'hide-all', 'the visible model can still finish loading');
  await press(ctx, planeVisibility);
  await press(ctx, meshVisibility);
  assert.equal(await ev(ctx, `${view}.pickable()`), true, 'one plane remains');
  assert.equal(await ev(ctx, `${state}.request?.id`), 'hide-all');
  assert.deepEqual(await answers('hide-all'), []);

  await press(ctx, planeVisibility);
  assert.equal(await ev(ctx, `${view}.pickable()`), false);
  assert.equal(await ev(ctx, `${state}.request`), null, 'hiding the final plane ends the request immediately');
  assert.equal(await ev(ctx, `${ctx.D}.activeElement === ${view}.canvas`), true, 'focus returns to the 3D view');
  await ctx.s.wait('window.received.some(m => m.type === "artifact-pick-cancel" && m.id === "hide-all")', 'matching automatic cancellation');
  const [cancel] = await answers('hide-all');
  assert.equal(cancel.type, 'artifact-pick-cancel');
  assert.match(cancel.reason, /no slice or model is shown/);
  assert.doesNotMatch(await hint(ctx), /Esc cancels/);
  assert.equal((await nodeCentre(ctx, button('Pick point'))).disabled, true);

  await ev(ctx, `${ctx.W}.releaseAsset('cube.stl')`);
  await ctx.s.wait(`${view}.renderer.meshes.length === 1`, 'hidden model finishes loading');
  await ctx.s.key('Escape');
  await press(ctx, planeVisibility);
  await ev(ctx, `send({type: 'artifact-pick-request', id: 're-show', kind: 'point'})`);
  await ctx.s.wait(`${state}.request?.id === 're-show'`, 'fresh request on re-shown plane');
  await press(ctx, button('Fit view'));
  const v = await camera(ctx);
  const aimed = await aim(ctx, v, [1003.2, 2000.6, 500], {cube: false});
  await clickAt(ctx, aimed.x, aimed.y);
  await ctx.s.wait('window.received.some(m => m.type === "artifact-pick" && m.id === "re-show")', 'point on re-shown plane');
  assert.deepEqual(await answers('hide-all'), [cancel], 'loading, Escape and re-show emit no duplicate cancellation');
  const [answer] = await answers('re-show');
  assert.equal(answer.source.name, 'plane.png');
  near(answer.point, aimed.hit.point, tolerance(v, aimed.hit, aimed.direction), 'pick on re-shown plane');
  assert.deepEqual(ctx.s.exceptions, [], 'no page exceptions');
});

test('one Escape cancels an embedded request from a visibility checkbox during a model load', async t => {
  const ctx = await session(t, {embedded: true, delayedAssets: ['cube.stl']});
  await ctx.s.wait('window.received.some(m => m.type === "artifact-ready")', 'viewer ready message');
  await ev(ctx, `send({type: 'artifact-pick-request', id: 'escape-from-checkbox', kind: 'point'})`);
  await ctx.s.wait(`${ctx.X}.spaceState.request?.id === 'escape-from-checkbox' && ${ctx.X}.view.renderer.planes.length === 1`, 'point request on visible plane');
  await ev(ctx, `(${planeVisibility})(${ctx.D}).focus()`);
  await ctx.s.key(' ', 0, 'Space');
  assert.equal(await ev(ctx, `${ctx.X}.view.pickable()`), false, 'keyboard hides the plane');
  assert.equal(await ev(ctx, `${ctx.X}.spaceState.request?.id`), 'escape-from-checkbox', 'the visible model is still loading');
  assert.equal(await ev(ctx, `${ctx.D}.activeElement === (${planeVisibility})(${ctx.D})`), true, 'visibility control keeps focus during the load');
  await ctx.s.key('Escape');
  assert.equal(await ev(ctx, `${ctx.X}.spaceState.request`), null, 'one Escape ends the request');
  await ctx.s.wait('window.received.some(m => m.type === "artifact-pick-cancel" && m.id === "escape-from-checkbox")', 'matching Escape cancellation');
  assert.deepEqual(await ev(ctx, 'window.received.filter(m => m.id === "escape-from-checkbox")'),
    [{type: 'artifact-pick-cancel', id: 'escape-from-checkbox'}]);
  await ev(ctx, `${ctx.W}.releaseAsset('cube.stl')`);
  await ctx.s.wait(`${ctx.X}.view.pickable()`, 'visible model finishes loading');
  assert.deepEqual(ctx.s.exceptions, [], 'no page exceptions');
});

test('metadata for an excluded plane does not defer cancellation in the chosen-files view', async t => {
  const ctx = await session(t, {embedded: true, delayedAssets: ['plane.png.metadata.json']});
  const view = `${ctx.X}.view`;
  const state = `${ctx.X}.spaceState`;
  const answers = () => ev(ctx, 'window.received.filter(m => m.id === "chosen-model")');
  await ctx.s.wait('window.received.some(m => m.type === "artifact-ready")', 'viewer ready message');
  await press(ctx, 'd => d.querySelector(\'[data-id][title$="/cube.stl"]\')');
  await press(ctx, 'd => [...d.querySelectorAll(".selection-bar button")].find(b => b.textContent.trim() === "3D")');
  await ctx.s.wait(`${view}.renderer?.meshes.some(mesh => mesh.visible)`, 'chosen model is visible');
  assert.deepEqual(await ev(ctx, `[...${state}.only].map(id => ${ctx.X}.collection.byId.get(id).name)`), ['cube.stl']);

  await ev(ctx, `send({type: 'artifact-pick-request', id: 'chosen-model', kind: 'point'})`);
  await ctx.s.wait(`${state}.request?.id === 'chosen-model'`, 'point request on chosen model');
  await press(ctx, meshVisibility);
  assert.equal(await ev(ctx, `${ctx.X}.metaPending`), 1, 'excluded metadata is still held');
  assert.equal(await ev(ctx, `${view}.pickable()`), false);
  assert.equal(await ev(ctx, `${state}.request`), null, 'the excluded plane cannot make the scene pickable');
  assert.equal(await ev(ctx, `${ctx.D}.activeElement === ${view}.canvas`), true, 'focus returns to the 3D view');
  await ctx.s.wait('window.received.some(m => m.type === "artifact-pick-cancel" && m.id === "chosen-model")', 'matching cancellation');
  const [cancel] = await answers();
  assert.match(cancel.reason, /no slice or model is shown/);

  await ev(ctx, `${ctx.W}.releaseAsset('plane.png.metadata.json')`);
  await ctx.s.wait(`${ctx.X}.metaPending === 0 && ${ctx.X}.collection.items.some(item => item.spatial)`, 'excluded plane metadata completes');
  await frames(ctx);
  assert.equal(await ev(ctx, `${view}.pickable()`), false, 'the excluded plane does not enter the scene');
  assert.deepEqual(await answers(), [cancel], 'the excluded arrival emits no second cancellation');
  assert.deepEqual(ctx.s.exceptions, [], 'no page exceptions');
});

async function startPendingPick(ctx, id) {
  await ctx.s.wait('window.received.some(m => m.type === "artifact-ready")', 'viewer ready message');
  await ev(ctx, `send({type: 'artifact-pick-request', id: ${JSON.stringify(id)}, kind: 'point'})`);
  await ctx.s.wait(`${ctx.X}.spaceState.request?.id === ${JSON.stringify(id)}
    && ${ctx.X}.view.renderer.meshes.some(mesh => mesh.visible)`, 'active point request with visible model');
}

test('a verified plane is available to a pick when the last drawn model is hidden mid-batch', async t => {
  const ctx = await session(t, {embedded: true, delayedAssets: ['plane.png.metadata.json', 'notes.txt.metadata.json']});
  const view = `${ctx.X}.view`;
  await startPendingPick(ctx, 'metadata-batch');
  await ev(ctx, `${ctx.W}.releaseAsset('plane.png.metadata.json')`);
  await ctx.s.wait(`${ctx.X}.metaPending === 1 && ${ctx.X}.collection.items.some(item => item.spatial)`, 'verified plane with notes still loading');
  assert.equal(await ev(ctx, `${view}.renderer.planes.length`), 0, 'normal batching has held the render while the model is visible');
  await press(ctx, meshVisibility);
  assert.equal(await ev(ctx, `${ctx.X}.spaceState.request?.id`), 'metadata-batch', 'the verified plane saves the request');
  assert.equal(await ev(ctx, `${view}.renderer.planes.length`), 1, 'the verified plane is now drawn');
  assert.equal(await ev(ctx, `${ctx.X}.metaPending`), 1);
  await press(ctx, button('Fit view'));
  const v = await camera(ctx);
  const aimed = await aim(ctx, v, [1003.2, 2000.6, 500], {cube: false});
  await clickAt(ctx, aimed.x, aimed.y);
  await ctx.s.wait('window.received.some(m => m.type === "artifact-pick" && m.id === "metadata-batch")', 'point on the newly drawn plane');
  const answers = await ev(ctx, 'window.received.filter(m => m.id === "metadata-batch")');
  assert.equal(answers.length, 1);
  near(answers[0].point, aimed.hit.point, tolerance(v, aimed.hit, aimed.direction), 'pick before unrelated metadata finishes');
  await ev(ctx, `${ctx.W}.releaseAsset('notes.txt.metadata.json')`);
  assert.deepEqual(ctx.s.exceptions, [], 'no page exceptions');
});

test('root metadata does not defer cancellation inside the child models folder', async t => {
  const ctx = await session(t, {embedded: true, meshFolder: 'models', delayedAssets: ['plane.png.metadata.json']});
  await ev(ctx, `${ctx.X}.setFolder(${ctx.X}.collection.items.find(item => item.kind === 'mesh').folder)`);
  await startPendingPick(ctx, 'models-folder');
  await press(ctx, meshVisibility);
  assert.equal(await ev(ctx, `${ctx.X}.metaPending`), 1, 'root image metadata is still loading');
  assert.equal(await ev(ctx, `${ctx.X}.spaceState.request`), null, 'root metadata cannot add geometry inside the child folder');
  await ctx.s.wait('window.received.some(m => m.type === "artifact-pick-cancel" && m.id === "models-folder")', 'matching folder cancellation');
  await ev(ctx, `${ctx.W}.releaseAsset('plane.png.metadata.json')`);
  await ctx.s.wait(`${ctx.X}.metaPending === 0 && ${ctx.X}.collection.items.some(item => item.spatial)`, 'excluded root metadata completes');
  await frames(ctx);
  assert.equal(await ev(ctx, `${ctx.X}.view.pickable()`), false);
  assert.equal(await ev(ctx, 'window.received.filter(m => m.id === "models-folder").length'), 1);
  assert.deepEqual(ctx.s.exceptions, [], 'no page exceptions');
});

test('a pending request settles after relevant metadata fails verification while notes are still loading', async t => {
  const ctx = await session(t, {embedded: true, invalidPlane: true, delayedAssets: ['plane.png.metadata.json', 'notes.txt.metadata.json']});
  await startPendingPick(ctx, 'failed-plane');
  await press(ctx, 'd => d.querySelector(\'[aria-label="Search"]\')');
  await ctx.s.type('plane');
  await ctx.s.wait(`!${ctx.X}.view.pickable()`, 'typed search filters out the only drawn model');
  assert.equal(await ev(ctx, `${ctx.X}.spaceState.request?.id`), 'failed-plane', 'the matching image may still be placed');
  await ev(ctx, `${ctx.W}.releaseAsset('plane.png.metadata.json')`);
  await ctx.s.wait(`${ctx.X}.metaPending === 1`, 'matching metadata has failed verification');
  await frames(ctx);
  assert.equal(await ev(ctx, `${ctx.X}.spaceState.request`), null, 'notes cannot add geometry after verification fails');
  await ctx.s.wait('window.received.some(m => m.type === "artifact-pick-cancel" && m.id === "failed-plane")', 'matching verification-failure cancellation');
  await ev(ctx, `${ctx.W}.releaseAsset('notes.txt.metadata.json')`);
  await ctx.s.wait(`${ctx.X}.metaPending === 0`, 'unrelated metadata completes');
  await frames(ctx);
  assert.equal(await ev(ctx, 'window.received.filter(m => m.id === "failed-plane").length'), 1);
  assert.deepEqual(ctx.s.exceptions, [], 'no page exceptions');
});

test('a 20 km plane at z = 0.004 m keeps its elevation in the readout, copy, host message and box bounds', async t => {
  const ctx = await session(t, {embedded: true, corners: SITE});
  await open3D(ctx);
  const v = await camera(ctx);
  const target = await aim(ctx, v, [15000, 4500, 0.004], {corners: SITE});
  assert.equal(target.hit.name, 'plane.png');
  await ev(ctx, `send({type: 'artifact-pick-request', id: 'site', kind: 'point'})`);
  await ctx.s.wait(`${ctx.X}.spaceState.request?.id === 'site'`, 'site request');
  await clickAt(ctx, target.x, target.y);
  await ctx.s.wait('window.received.some(m => m.type === "artifact-pick")', 'site point');
  const answer = await ev(ctx, 'window.received.find(m => m.type === "artifact-pick")');
  assert.equal(answer.source.name, 'plane.png');
  near(answer.point, target.hit.point, tolerance(v, target.hit, target.direction), 'site pick');
  assert.ok(Math.abs(answer.point[2] - 0.004) <= 1e-6, `elevation ${answer.point[2]} is the plane's 0.004 m`);
  const shown = await readout(ctx);
  assert.deepEqual(shown.full, answer.point, 'the shown triple is the sent point');
  assert.ok(Math.abs(shown.xyz[2] - 0.004) <= 1e-9, `readout Z ${shown.xyz[2]}`);
  await press(ctx, `d => d.querySelector('[aria-label="Copy point"]')`);
  const copied = await ev(ctx, 'navigator.clipboard.readText()');
  assert.equal(copied, shown.triple);
  assert.deepEqual(JSON.parse(copied), answer.point, 'Copy carries the full point');

  await press(ctx, button('Box'));
  const corners = [];
  for (const corner of [[6000, 12000, 0.004], [11000, 7000, 0.004]]) {
    const aimed = await aim(ctx, v, corner, {corners: SITE});
    assert.equal(aimed.hit.name, 'plane.png');
    await clickAt(ctx, aimed.x, aimed.y);
    corners.push(aimed);
  }
  const [made] = await boxes(ctx);
  const tol = corners.reduce((sum, c) => sum + tolerance(v, c.hit, c.direction), 0);
  near(made.min, [0, 1, 2].map(i => Math.min(corners[0].hit.point[i], corners[1].hit.point[i])), tol, 'site box min');
  near(made.max, [0, 1, 2].map(i => Math.max(corners[0].hit.point[i], corners[1].hit.point[i])), tol, 'site box max');
  await press(ctx, `d => d.querySelector('[aria-label="Copy Box 1"]')`);
  const bounds = JSON.parse(await ev(ctx, 'navigator.clipboard.readText()'));
  for (const values of [made.min, made.max, bounds.min, bounds.max]) {
    assert.ok(Math.abs(values[2] - 0.004) <= 1e-6, `box Z ${values[2]} is the plane's 0.004 m`);
  }
  assert.deepEqual(ctx.s.exceptions, [], 'no page exceptions');
  console.log('# measured site', JSON.stringify({expected: target.hit.point, sent: answer.point, shown: shown.xyz, box: made, copied: bounds}));
});
