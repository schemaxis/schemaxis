// Copyright (C) 2026 David L. F. Gaden.
import {h, mount} from '../lib/dom.mjs';
import {WORKFLOW} from './operation-help.mjs';

const page = crypto.randomUUID();
let order = 0;

function options(select, ids, previous, empty) {
  mount(select, ids.length ? ids.map((id) => h('option', {value: id}, id))
    : h('option', {value: ''}, empty));
  if (ids.includes(previous)) select.value = previous;
  select.disabled = !ids.length;
}

function faultText(problem) {
  const location = problem.location ? ` (${problem.location})` : '';
  return `${problem.code}: ${problem.message}${location}`;
}

function details(result) {
  const {stage, node, state, time, bounds, made, memoryBytes, measuredAt} = result;
  const rows = [
    ['Stage', stage],
    ['Node', node],
    ['State (zero-based)', state ?? 'Unspecified'],
    ['Minimum (x, y, z)', JSON.stringify(bounds.min)],
    ['Maximum (x, y, z)', JSON.stringify(bounds.max)],
    ['Nodes built', made.join(', ') || 'None'],
    ['Worker resident memory', `${memoryBytes.toLocaleString()} bytes`],
    ['Measured at', new Date(measuredAt).toLocaleString()],
  ];
  if (time != null) rows.splice(3, 0, ['Requested pipeline time', String(time)]);
  return h('dl', {class: 'live-bounds-values'}, rows.flatMap(([label, value]) => [
    h('dt', {}, label), h('dd', {class: 'mono'}, value),
  ]));
}

function storedDetails(result) {
  const {time, partitions, coverage, warnings, fields} = result;
  return [
    h('p', {}, time == null ? `Coverage: ${coverage}. No stored sample.`
      : `Stored sample ${time} · ${partitions} ${partitions === 1 ? 'partition' : 'partitions'} · ${coverage} coverage`),
    warnings.length ? h('ul', {}, warnings.map((warning) => h('li', {}, warning))) : null,
    h('strong', {}, 'Field header declarations'),
    fields.length ? h('ul', {}, fields.map((field) => h('li', {}, field.name, ' · ', field.class)))
      : h('p', {}, 'None reported.'),
  ];
}

/** The inspection controls belonging to one editor tab. */
export function liveBoundsPanel(ctx, document) {
  let active = false;
  let activation = null;
  let sequence = 0;
  let inspectionSequence = 0;
  let available = null;
  let timer;
  const stage = h('select', {class: 'input', onChange: discover});
  const node = h('select', {class: 'input', onChange: selectionChanged});
  const state = h('input', {class: 'input mono', type: 'number', min: 0, step: 1, onInput: selectionChanged});
  const sample = h('select', {class: 'input', disabled: true, onChange: sampleChanged},
    h('option', {value: ''}, 'Latest'));
  const inspect = h('button', {type: 'button', class: 'button small', disabled: true, onClick: inspectFiles},
    'Inspect files');
  const storedStatus = h('p', {class: 'secondary-text', 'aria-live': 'polite'});
  const storedOutput = h('div', {class: 'live-stored-output', 'aria-live': 'polite'});
  const load = h('button', {type: 'button', class: 'button small primary', disabled: true, onClick: measure},
    'Load bounds');
  const stop = h('button', {type: 'button', class: 'button small', disabled: true, onClick: clearBounds},
    'Release');
  const output = h('div', {class: 'live-bounds-output', 'aria-live': 'polite'});
  const status = h('p', {class: 'secondary-text', role: 'status'});
  const element = h('section', {class: 'live-bounds', hidden: true, 'aria-label': 'Live Data'},
    h('strong', {}, 'Live Data'),
    h('div', {class: 'live-bounds-controls'},
      h('label', {}, 'Stage', stage),
      h('label', {}, 'Node', node),
      h('label', {}, 'State (optional, zero-based)', state),
      load, stop),
    h('div', {class: 'live-bounds-controls'},
      h('label', {}, 'Stored sample', sample), inspect),
    storedStatus, storedOutput, status, output);
  window.addEventListener('pagehide', onPageHide);
  window.addEventListener('pageshow', refresh);

  function snapshot() {
    return {path: document.path(), revision: document.revision(), sequence};
  }

  function current(read) {
    return active && !element.hidden && read.path === document.path() && read.revision === document.revision()
      && read.sequence === sequence;
  }

  function release(beacon = false) {
    if (!activation) return;
    const body = {page, owner: activation, order: ++order};
    activation = null;
    stop.disabled = true;
    load.textContent = 'Load bounds';
    if (beacon && navigator.sendBeacon('api/live/release',
      new Blob([JSON.stringify(body)], {type: 'application/json'}))) return;
    ctx.call(() => ctx.api.post('/api/live/release', body), {title: 'Could not release Live Data'});
  }

  function clearBounds() {
    sequence += 1;
    release();
    mount(output);
    status.textContent = '';
    if (available) {
      available = snapshot();
      load.disabled = !node.value || !state.validity.valid;
    }
  }

  function reset() {
    clearBounds();
    sampleChanged();
    mount(sample, h('option', {value: ''}, 'Latest'));
    sample.disabled = true;
    mount(storedOutput);
  }

  function sampleChanged() {
    inspectionSequence += 1;
    storedStatus.textContent = '';
  }

  function selectionChanged() {
    if (!available || !current(available)) return;
    reset();
    available = snapshot();
    updateActions();
  }

  function updateActions() {
    inspect.disabled = load.disabled = !node.value || !state.validity.valid;
  }

  function refresh() {
    clearTimeout(timer);
    available = null;
    inspect.disabled = load.disabled = true;
    reset();
    if (active && !element.hidden) timer = setTimeout(listStages, 150);
  }

  function listStages() {
    const previous = stage.value;
    let value;
    try {
      value = JSON.parse(document.text());
    } catch {
      options(stage, [], '', 'No stages');
      options(node, [], '', 'No nodes');
      status.textContent = 'Fix the JSON to choose a stage.';
      return;
    }
    const ids = value?.version === WORKFLOW
      ? (Array.isArray(value.stages) ? value.stages.map((item) => item?.id)
        .filter((id) => typeof id === 'string' && id) : [])
      : ['document'];
    options(stage, ids, previous, 'No stages');
    discover();
  }

  async function discover() {
    const previous = node.value;
    available = null;
    reset();
    inspect.disabled = load.disabled = true;
    options(node, [], '', 'No nodes');
    if (!stage.value) return;
    const read = snapshot();
    status.textContent = 'Finding declared nodes…';
    try {
      const reply = await ctx.api.post('/api/live/nodes', {text: document.text(), stage: stage.value});
      if (!current(read)) return;
      if (reply.problem) {
        status.textContent = faultText(reply.problem);
        return;
      }
      options(node, reply.nodes, previous, 'No nodes');
      available = read;
      updateActions();
      status.textContent = node.value ? '' : 'This stage has no declared nodes.';
    } catch (error) {
      if (current(read)) status.textContent = error.message;
    }
  }

  function target() {
    return {text: document.text(), path: document.path(), stage: stage.value, node: node.value,
      state: state.value === '' ? null : state.valueAsNumber};
  }

  async function inspectFiles() {
    if (!available || !current(available) || inspect.disabled) return;
    const body = {...target(), time: sample.value === '' ? null : Number(sample.value)};
    const revision = document.revision();
    const selectedState = state.value;
    const request = ++inspectionSequence;
    function isCurrent() {
      return active && !element.hidden && revision === document.revision() && body.path === document.path()
        && body.stage === stage.value && body.node === node.value && selectedState === state.value
        && request === inspectionSequence;
    }
    storedStatus.textContent = 'Inspecting files…';
    mount(storedOutput);
    try {
      const reply = await ctx.api.post('/api/live/inspect', body);
      if (!isCurrent()) return;
      storedStatus.textContent = reply.problem ? faultText(reply.problem) : '';
      if (!reply.result) return;
      const times = reply.result.times.map(String);
      const previous = sample.value;
      mount(sample, h('option', {value: ''}, 'Latest'), times.map((time) => h('option', {value: time}, time)));
      if (times.includes(previous)) sample.value = previous;
      sample.disabled = !times.length;
      mount(storedOutput, storedDetails(reply.result));
    } catch (error) {
      if (isCurrent()) storedStatus.textContent = error.message;
    }
  }

  async function measure() {
    if (!available || !current(available) || !node.value || !state.validity.valid) return;
    activation ??= crypto.randomUUID();
    const body = {...target(), page, owner: activation, order: ++order};
    sequence += 1;
    const read = available = snapshot();
    load.disabled = true;
    load.textContent = 'Refresh bounds';
    stop.disabled = false;
    mount(output);
    status.textContent = 'Measuring bounds…';
    try {
      const reply = await ctx.api.post('/api/live/bounds', body, {timeout: null});
      if (!current(read)) return;
      status.textContent = reply.problem ? faultText(reply.problem) : '';
      if (reply.result) mount(output, details(reply.result));
    } catch (error) {
      if (current(read)) status.textContent = error.message;
    } finally {
      if (current(read)) load.disabled = false;
    }
  }

  function onPageHide() {
    sequence += 1;
    sampleChanged();
    release(true);
    mount(output);
  }

  return {element, refresh, toggle() {
    element.hidden = !element.hidden;
    refresh();
  }, onShow() {
    active = true;
    refresh();
  }, onHide() {
    active = false;
    refresh();
  }, dispose() {
    window.removeEventListener('pagehide', onPageHide);
    window.removeEventListener('pageshow', refresh);
    active = false;
    refresh();
  }};
}
