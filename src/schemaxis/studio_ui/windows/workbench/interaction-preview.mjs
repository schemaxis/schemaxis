// Copyright (C) 2026 David L. F. Gaden.
import {h, mount} from '../../lib/dom.mjs';
import {liveDataEvents} from '../spatial/live-data.mjs';
import {equal} from '../variables/model.mjs';
import {sha256} from './provenance.mjs';

const EDIT_DELAY = 220;
const queues = new WeakMap();

function residentAvailability(server) {
  if (!server?.liveData?.enabled) return 'off';
  return server.busy || server.liveData.loading ? 'busy' : 'ready';
}

function queueResident(api, run) {
  const next = (queues.get(api) || Promise.resolve()).then(run);
  queues.set(api, next.catch(() => {}));
  return next;
}

function sliceOrigin(input, node) {
  const item = Array.isArray(input?.nodes) && input.nodes.find(item => item?.id === node && item.filter === 'slice');
  return item?.options?.origin;
}

/** Admit direct Slice origin changes with the rest of the pipeline held fixed. */
export function canRefreshSlice(previous, next, node) {
  const before = sliceOrigin(previous, node), after = sliceOrigin(next, node);
  if (![before, after].every(origin => Array.isArray(origin) && origin.length === 3 && origin.every(Number.isFinite))) return false;
  const comparable = structuredClone(next);
  comparable.nodes.find(item => item?.id === node).options.origin = before;
  return equal(previous, comparable);
}

function imageChoices(input) {
  return input?.operation === 'raster' && Array.isArray(input.images) ? input.images.filter(item =>
    typeof item?.id === 'string' && typeof item.source === 'string' && /^(?:\/|[A-Za-z]:[\\/]|\\\\)/.test(item.source)
    && /\.png$/i.test(item.source)) : [];
}

async function boundedPng(response) {
  if (!response.ok) {
    const result = await response.json().catch(() => null);
    throw Error(result?.fault?.message || `Unable to read source image (HTTP ${response.status}).`);
  }
  const bytes = await response.arrayBuffer();
  const data = new DataView(bytes);
  if (bytes.byteLength < 24 || data.getUint32(0) !== 0x89504e47 || data.getUint32(4) !== 0x0d0a1a0a
      || data.getUint32(12) !== 0x49484452) throw Error('The source is not a PNG image.');
  const width = data.getUint32(16), height = data.getUint32(20);
  if (bytes.byteLength > 8 * 1024 * 1024 || !width || !height || width > 4096 || height > 4096
      || width * height > 1048576) throw Error('Source preview requires a PNG within 8 MiB and 1,048,576 pixels.');
  return bytes;
}

function geometryContext(node, time, observation) {
  const fields = observation?.fields;
  const names = fields ? Object.entries(fields).flatMap(([association, arrays]) =>
    Object.keys(arrays).map(name => `${name} (${association})`)) : [];
  const context = [`Live Data · ${node}`];
  if (Number.isFinite(time)) context.push(`time ${time}`);
  if (Number.isFinite(observation?.cells)) context.push(`${observation.cells.toLocaleString()} cells`);
  if (names.length) context.push(names.length <= 3 ? names.join(', ') : `${names.length} fields`);
  return {label: context.join(' · '), title: names.join(', ')};
}

/** Own the active Workbench preview and native refresh requests for its draft. */
export function createInteractionPreview({ctx, get, load, clear, setProvenance, draftContext, draftOwner,
  onObservation, onPreviewChange, writable}) {
  let target, kind, frame, node, active = false, disposed = false, automatic = true;
  let serial = 0, timer, fileRequest, discoveryNeeded = true, residentMayHaveChanged = false, preferred = [];
  let pendingDraft, pendingImage;
  const residentReady = () => residentAvailability(ctx.store.get().server) === 'ready';

  function invalidate() {
    clearTimeout(timer);
    fileRequest?.abort();
    pendingDraft = null;
    return ++serial;
  }

  function current(token, request) {
    return !disposed && active && token === serial && writable() && equal(request.draft, draftOwner());
  }

  function status(message, {refreshable = true, unavailable} = {}) {
    target.label.textContent = frame ? `${frame.label}${message ? ' · ' + message : ''}` : message;
    target.label.title = frame?.title || '';
    target.notice.hidden = !unavailable;
    target.notice.textContent = unavailable?.message || '';
    target.notice.title = unavailable?.title || '';
    target.refresh.disabled = !refreshable;
  }

  function remove() {
    invalidate();
    if (target) {
      clear(target);
      setProvenance(target, null);
      target.interaction.hidden = true;
      target.notice.hidden = true;
      target.source.hidden = true;
      mount(target.source);
      if (target.parts) parts();
    }
    target = frame = kind = node = null;
    pendingImage = null;
    residentMayHaveChanged = false;
    preferred = [];
    onPreviewChange(null);
  }

  function activate(next) {
    if (kind === next) return;
    kind = next;
    target = get(kind);
    target.interaction.hidden = false;
    target.auto.checked = automatic;
    onPreviewChange(kind);
  }

  function choices(items, label) {
    target.source.setAttribute('aria-label', label);
    target.source.hidden = items.length < 2;
    mount(target.source, items.map(value => h('option', {value, selected: value === node}, value)));
  }

  function selectedPart(id) {
    if (!target?.parts) return;
    target.viewer.selectObject(id, {keepElement: true});
    target.parts.value = id || '';
  }

  function parts(objects = []) {
    target.parts.hidden = objects.length < 2;
    const counts = new Map();
    for (const {label} of objects) counts.set(label, (counts.get(label) || 0) + 1);
    mount(target.parts, h('option', {value: ''}, 'Select geometry part'),
      objects.map(({id, label, block}) => h('option', {value: id},
        counts.get(label) > 1 ? `${label} · block ${block}` : label)));
  }

  function commit(request, identity, summary, provenance) {
    frame = {...summary, request, node: identity};
    setProvenance(target, provenance);
    status('', {refreshable: true});
  }

  async function geometry(request, token, mode) {
    const {input, draft, sessionDocument, operation} = request;
    const nativeRequest = {input, draft, sessionDocument, ...(operation ? {operation} : {})};
    let ids, chosen = node, refresh = false;
    if (mode === 'discover') {
      const state = await ctx.api.post('/api/spatial', {action: 'live_data_list', ...nativeRequest});
      if (!current(token, request)) return;
      ids = (state.nodes || []).filter(item => item.loaded).map(item => item.id);
      if (!ids.length) {
        if (target && !state.enabled) remove();
        else if (target) status('Earlier draft · choose Live Data to load a compatible source.', {refreshable: false});
        return;
      }
      const priorities = preferred.filter(id => ids.includes(id));
      chosen = priorities.at(-1) ?? (ids.includes(chosen) ? chosen : ids[0]);
      preferred = [];
    } else if (mode === 'edit' || mode === 'refresh') {
      if (!frame || !chosen) return;
      if (!equal(frame.request.input, request.input)) {
        refresh = canRefreshSlice(frame.request.input, request.input, chosen);
        if (!refresh) {
          status('Earlier draft · choose Live Data to load the changed input.', {refreshable: false});
          return;
        }
      } else if (mode === 'edit' && !residentMayHaveChanged && frame.node === chosen) {
        commit(request, chosen, frame, {...target.provenance, draftRevision: request.draft.revision});
        return;
      } else if (residentMayHaveChanged) {
        refresh = Boolean(sliceOrigin(request.input, chosen));
      }
    }
    if (!current(token, request)) return;
    activate('3d');
    node = chosen;
    if (ids) choices(ids, 'Resident object');
    status(frame ? `Updating preview of ${node}… · earlier frame` : `Loading resident object ${node}…`, {refreshable: false});
    const candidates = ids && !frame ? [chosen, ...ids.filter(id => id !== chosen)] : [chosen];
    for (const candidate of candidates) {
      if (!current(token, request)) return;
      const started = await ctx.api.post('/api/spatial', {action: 'live_data_geometry', ...nativeRequest, node: candidate,
        ...(refresh ? {refresh: true} : {})});
      // A superseded request can still change the resident pipeline.
      if (refresh) residentMayHaveChanged = true;
      const job = await ctx.api.waitForJob(started.job, {interval: 160});
      if (!current(token, request)) return;
      if (job.status !== 'succeeded') throw Error(job.fault?.message || 'Display did not complete.');
      const result = job.result;
      if (!equal(result.draft, request.draft) || result.node !== candidate) throw Error('Display returned a different draft or object.');
      const details = geometryContext(candidate, result.time, result.observation);
      if (!result.geometry) {
        const reason = result.geometryUnavailable?.message || 'No drawable geometry';
        status(frame ? 'Displaying earlier frame' : '', {refreshable: false, unavailable: {title: details.title,
          message: `${details.label} · preview unavailable. ${reason}. Choose a smaller resident object or load a derived node.`}});
        continue;
      }
      const preserveView = frame?.node === candidate && (refresh || equal(frame.request.input, request.input));
      const provenance = {origin: 'live-data', document: request.draft.identity, draftRevision: request.draft.revision,
        resource: `live:${request.draft.identity}:${request.operation || ''}:${candidate}`,
        digest: result.frame || result.geometry.documentDigest};
      const selected = preserveView && provenance.digest === target.provenance?.digest ? target.parts.value : '';
      const data = {...result.geometry, document: provenance.resource, revision: request.draft.revision};
      if (!await load(target, data, {preserveView, current: () => current(token, request)})) return;
      if (!current(token, request)) return;
      node = candidate;
      target.source.value = node;
      parts(data.objects);
      target.parts.title = `Select a part of the displayed ${node} geometry`;
      if (selected && target.viewer.selectObject(selected)) target.parts.value = selected;
      commit(request, node, details, provenance);
      residentMayHaveChanged = false;
      discoveryNeeded = false;
      onObservation(data.observations || {});
      return;
    }
    discoveryNeeded = false;
  }

  async function image(request, token, mode) {
    const items = imageChoices(request.value);
    const item = items.find(item => item.id === node) || items[0];
    if (!current(token, request)) return;
    activate('image');
    if (!item) {
      choices([], 'Source image');
      status(`${frame ? 'Displaying earlier frame · ' : ''}Choose a literal PNG source in the raster input.`, {refreshable: false});
      return;
    }
    node = item.id;
    choices(items.map(item => item.id), 'Source image');
    if (item.crop === null) throw Error('Crop needs integer coordinates and must lie inside the source image.');
    const name = item.source.split(/[\\/]/).at(-1);
    const summary = {label: `Source image · ${item.id} · ${name}`, source: item.source};
    if (frame?.node === node && frame.source === item.source && mode !== 'open') {
      if (!target.viewer.setRegion(item.crop)) return;
      commit(request, node, summary, {...target.provenance, draftRevision: request.draft.revision});
      return;
    }
    if ((mode === 'edit' || mode === 'refresh') && (pendingImage?.node !== node || pendingImage.source !== item.source)) {
      status('Earlier source · load the current source preview.', {refreshable: false});
      return;
    }
    pendingImage = {node, source: item.source};
    status(frame ? 'Loading source image… · earlier frame' : 'Loading source image…', {refreshable: false});
    fileRequest = new AbortController();
    const response = await fetch(ctx.api.url('/api/file', {path: item.source}), {signal: fileRequest.signal,
      cache: 'no-store', referrerPolicy: 'no-referrer'});
    const bytes = await boundedPng(response), digest = await sha256(bytes);
    if (!current(token, request)) return;
    if (!await load(target, {bytes, type: 'image/png', digest, name, region: item.crop},
      {current: () => current(token, request)})) return;
    if (!current(token, request)) return;
    commit(request, node, summary, {origin: 'source-image', document: request.draft.identity, draftRevision: request.draft.revision,
      resource: `source:${item.source}`, digest});
    pendingImage = null;
  }

  function schedule(mode, delay = 0) {
    const token = invalidate();
    if (!active || !writable()) return;
    if (mode === 'edit' && target) {
      if (frame && equal(frame.request.draft, draftOwner()) && !residentMayHaveChanged) {
        status('');
        return;
      }
      status(automatic ? 'Updating preview… · earlier frame' : 'Earlier draft · edits pending.');
      if (!automatic) return;
    }
    timer = setTimeout(() => {
      const request = draftContext();
      if (!request) {
        if (target) status('Earlier draft · complete the current input.');
        return;
      }
      let task;
      pendingDraft = request.draft;
      if (request.geometry) task = queueResident(ctx.api, () => {
        if (current(token, request)) return geometry(request, token, mode === 'edit' && !frame ? 'discover' : mode);
      });
      else if (request.image && (target || mode === 'open')) task = image(request, token, mode);
      if (!task) pendingDraft = null;
      else task.catch(error => {
        if (current(token, request) && target) status(frame ? `Earlier frame · ${error.message}` : error.message);
      }).finally(() => { if (token === serial) pendingDraft = null; });
    }, delay);
  }

  function liveChanged(event) {
    if (event.detail?.unloaded) {
      if (kind === '3d') remove();
      discoveryNeeded = true;
      return;
    }
    const request = draftContext(), owner = event.detail?.owner;
    if (!request?.geometry || (owner && (owner.sessionDocument !== request.sessionDocument
        || owner.operation !== request.operation))) return;
    preferred = event.detail?.nodes || [];
    discoveryNeeded = true;
    if (active) schedule('discover');
  }

  function resumeGeometry() {
    if (!active || pendingDraft || !draftContext()?.geometry) return;
    if (discoveryNeeded || !frame) schedule('discover');
    else if (residentMayHaveChanged || !equal(frame.request.draft, draftOwner())) schedule('edit', EDIT_DELAY);
  }

  liveDataEvents.addEventListener('change', liveChanged);
  const stopStatus = ctx.store.watch(state => residentAvailability(state.server), availability => {
    if (availability === 'off' && kind === '3d') liveChanged({detail: {unloaded: true}});
    else if (availability === 'ready') resumeGeometry();
  });

  return {
    attach(item, viewerKind) {
      if (!['3d', 'image'].includes(viewerKind)) return;
      item.source = h('select', {class: 'select', hidden: true, onChange: () => {
        node = item.source.value;
        schedule('choose');
      }});
      item.auto = h('input', {type: 'checkbox', checked: automatic, onChange: () => {
        automatic = item.auto.checked;
        if (frame) schedule('edit', EDIT_DELAY);
      }});
      item.refresh = h('button', {class: 'button small', type: 'button', onClick: () => schedule('refresh')}, 'Refresh preview');
      if (viewerKind === '3d') {
        item.parts = h('select', {class: 'select', 'aria-label': 'Geometry part', hidden: true,
          onChange: () => item.viewer.selectObject(item.parts.value)});
        item.viewer.on('pick', reference => { if (target === item && frame) selectedPart(reference?.object); });
        item.viewer.on('selection', reference => { if (target === item && frame) selectedPart(reference?.object); });
        item.viewer.on('spatial-selection', () => { if (target === item && frame) item.parts.value = ''; });
      }
      item.interaction = h('div', {class: 'wb-interaction-controls', hidden: true}, item.source, item.parts,
        h('label', {class: 'checkbox'}, item.auto, 'Live update'), item.refresh);
      item.notice = h('p', {class: 'wb-help wb-interaction-notice', role: 'status', hidden: true});
      item.panel.prepend(item.interaction);
      item.panel.querySelector('.wb-viewer-tools').append(item.notice);
    },
    detach(item) { if (item === target) remove(); },
    openImage() {
      if (!active || !writable()) return;
      activate('image');
      schedule('open');
    },
    changed() {
      if (pendingDraft && equal(pendingDraft, draftOwner())) return;
      if (target) schedule('edit', EDIT_DELAY);
      else if (active && discoveryNeeded && residentReady() && draftContext()?.geometry) schedule('discover');
    },
    onTab(next) {
      if (!next) {
        active = false;
        invalidate();
        return;
      }
      const reopening = !active;
      active = true;
      if (reopening) {
        if (residentReady()) resumeGeometry();
        if (target && draftContext()?.image && (pendingImage || !equal(frame?.request.draft, draftOwner()))) {
          schedule('edit', EDIT_DELAY);
        }
      }
    },
    availability() {
      if (!writable() && target) remove();
      else if (writable() && active && residentReady() && draftContext()?.geometry) schedule('discover');
    },
    destroy() {
      disposed = true;
      invalidate();
      stopStatus();
      liveDataEvents.removeEventListener('change', liveChanged);
    },
  };
}
