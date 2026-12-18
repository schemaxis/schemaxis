// Copyright (C) 2026 David L. F. Gaden.
import {expressionValue, reportSpatialCheck, reportSpatialFault, spatialInputText} from '../../editor/spatial-input.mjs';
import {expressionEditor, expressionProperties, expressionType, literalType, loadExpressionCatalogue} from '../../editor/expression-editor.mjs';
import {previewSpatial, renameSpatial, spatialAction, spatialRequest} from '../spatial/host.mjs';
import {h, mount} from '../../lib/dom.mjs';
import {openDialog} from '../../shell/dialog.mjs';
import {atPointer} from '../../editor/fill-data.mjs';
import {escapeSegment} from '../../editor/json-pointer.mjs';
import {createExpressionForm} from '../../editor/fill-expressions.mjs';
import {expressionKinds, expressionNodes, checkSchemaValue} from '../../editor/fill-schema.mjs';
import {VALUE_LABELS, valueLabel} from '../../editor/value-labels.mjs';
import {entries, valueCandidates, scopes, ownerAt, reference, saveEntry, preview} from './model.mjs';

export const button = (label, run, props = {}) => h('button', {type: 'button', class: 'button small', onClick: run, ...props}, label);
export const field = (label, input) => input.type === 'checkbox'
  ? h('label', {class: 'checkbox'}, input, h('span', {}, label))
  : h('label', {class: 'field'}, h('span', {}, label), input);
export const input = (label, value = '') => h('input', {class: 'input', 'aria-label': label, value});
const select = (label, pairs) => h('select', {class: 'select', 'aria-label': label},
  pairs.map(([value, text]) => h('option', {value}, text)));

export async function schemaContext(ctx, root, pointer) {
  const scope = ownerAt(root, pointer), value = atPointer(root, scope.base);
  if (!value?.version) throw Error('Choose a registered document with valid JSON or YAML syntax before editing values.');
  const schema = await ctx.api.get('/api/schema', {version: value.version});
  return {scope, value, schema, pointer: pointer.slice(scope.base.length)};
}

const editorField = (label, control) => h('div', {class: 'field'}, h('span', {}, label), control);
const numericOrMarker = value => Number.isFinite(value) || expressionValue(value);
const coordinatesOf = (value, length) => Array.isArray(value) && value.length === length && value.every(numericOrMarker);
const cornerBox = value => value && typeof value === 'object' && Object.keys(value).length === 2
  && [value.min, value.max].every(corner => coordinatesOf(corner, 3) || expressionValue(corner));
const hasWholeCorner = value => cornerBox(value) && [value.min, value.max].some(expressionValue);
const compoundShape = value => coordinatesOf(value, 6) || cornerBox(value) ? 'box' : coordinatesOf(value, 3) ? 'vector' : null;
const compoundDefault = kind => kind === 'box' ? {min: [0, 0, 0], max: [1, 1, 1]} : [0, 0, 0];
const typeLabels = {number: 'Number', integer: 'Integer', text: 'Text', boolean: 'Boolean', vector: 'Vector', box: 'Bounding box', JSON: 'JSON'};

function kindOfLiteral(value, inferred) {
  if (expressionValue(value) || value === undefined) return {scalar: 'number', string: 'text'}[inferred] || inferred || 'number';
  return compoundShape(value) || (typeof value === 'string' ? 'text' : typeof value === 'boolean' ? 'boolean'
    : typeof value === 'object' ? 'JSON' : 'number');
}

function typedLiteral(value, type) {
  if (expressionValue(value)) return value;
  if (type === 'number' && !Number.isFinite(value)) throw Error('Enter a finite number or a scalar expression.');
  if (type === 'integer' && !Number.isInteger(value)) throw Error('Enter an integer or a scalar expression.');
  if (type === 'boolean' && typeof value !== 'boolean') throw Error('Enter true or false.');
  if (type === 'vector' && compoundShape(value) !== type) throw Error('Enter a vector of three numbers or an expression returning a vector.');
  if (type === 'box' && compoundShape(value) !== type) throw Error('Enter a bounding box with min and max vectors, six bounds, or an expression returning a box.');
  return value;
}

function savedValues(root, candidates, catalogue, scope) {
  const choices = candidates.map(entry => {
    let type = catalogue?.types.get(entry.pointer);
    if (!type) {
      try { type = literalType(root ? preview(root, entry.value, entry) : entry.value); }
      catch { type = 'unknown'; }
    }
    return {...entry, type, binding: reference(entry, scope)};
  });
  const names = new Set(choices.filter(entry => entry.type !== 'unknown').map(entry => `${entry.base}/${entry.group}/${entry.name}`));
  for (const entry of catalogue?.variables || []) {
    if (entry.group === 'sweeps') continue;
    for (const {suffix, type} of expressionProperties(catalogue, entry.type)) {
      if (/[.][XYZ]$/.test(suffix)) continue;
      const name = entry.name + suffix;
      if (names.has(`${entry.base}/${entry.group}/${name}`)) continue;
      choices.push({...entry, name, type, binding: {$expr: entry.expression + suffix}});
    }
  }
  return choices;
}

function choicePairs(choices) {
  return choices.map((entry, i) => [String(i), `${entry.name} · ${entry.label} · ${entry.type}`]);
}

function updateInput(control, value, text = false) {
  control.input.value = text && typeof value === 'string' ? value : spatialInputText(value);
}

/** Edit numeric and compound values through the same typed expression control. */
export function literalEditor(initial, candidates = [], scope, {catalogue, root, expectedType} = {}) {
  const choices = savedValues(root, candidates, catalogue, scope);
  const scalars = choices.filter(entry => entry.type === 'scalar' && entry.group !== 'sweeps');
  const type = select('Value type', Object.entries(typeLabels));
  const initialKind = kindOfLiteral(initial, expectedType);
  type.value = Object.hasOwn(typeLabels, initialKind) ? initialKind : 'number';
  const representation = select('Value entry mode', [['whole', 'Whole value'], ['components', 'By component']]);
  const representationField = field('Entry mode', representation);
  const controls = h('div', {class: 'variables-fields'});
  const element = h('div', {class: 'variables-fields'}, field('Type', type), representationField, controls);
  let read, expected;

  function component(label, seed) {
    const source = select(`${label} source`, [['literal', 'Typed value / expression'], ...choicePairs(scalars)]);
    const control = expressionEditor({label, value: seed, expected: 'scalar', catalogue});
    function updateSource() { control.element.hidden = source.value !== 'literal'; }
    function write(value) {
      const existing = scalars.findIndex(entry => JSON.stringify(entry.binding) === JSON.stringify(value));
      source.value = existing === -1 ? 'literal' : String(existing);
      updateInput(control, value);
      updateSource();
    }
    source.addEventListener('change', updateSource);
    write(seed);
    return {element: editorField(label, h('div', {class: 'variables-fields'}, source, control.element)), write,
      read: () => source.value === 'literal' ? typedLiteral(control.read(), 'number') : scalars[Number(source.value)].binding};
  }

  function refresh() {
    const kind = type.value;
    const compound = ['vector', 'box'].includes(kind);
    const seed = kind === initialKind && initial !== undefined ? initial : compound ? compoundDefault(kind)
      : {text: '', boolean: false, JSON: {}}[kind] ?? 0;
    const whole = expressionEditor({label: 'Value', value: seed, expected: expressionType({type: kind}), catalogue});
    updateInput(whole, seed, kind === 'text');
    const wholeField = editorField('Value', ['text', 'JSON'].includes(kind) ? whole.input : whole.element);
    const coordinates = h('div', {class: 'variables-fields'});
    representationField.hidden = !compound;
    // Keep an authored component list editable, even when one or more components is an expression.
    let activeMode = compoundShape(initial) === kind && compound && !hasWholeCorner(initial) ? 'components' : 'whole';
    representation.value = activeMode;
    let flatBox = kind === 'box' && coordinatesOf(seed, 6);
    const box = flatBox ? {min: [seed[0], seed[2], seed[4]], max: [seed[1], seed[3], seed[5]]} : seed;
    const vector = coordinatesOf(seed, 3) ? seed : compoundDefault('vector');
    const bounds = cornerBox(box) && !hasWholeCorner(box) ? box : compoundDefault('box');
    const components = kind === 'vector' ? [...'XYZ'].map((axis, i) => component(axis, vector[i])) : kind === 'box'
      ? ['min', 'max'].flatMap(key => [...'XYZ'].map((axis, i) => component(`${key === 'min' ? 'Minimum' : 'Maximum'} ${axis}`, bounds[key][i]))) : [];
    const representationError = h('p', {class: 'error-text', role: 'status', hidden: true});
    coordinates.append(...components.map(item => item.element));
    function readComponents() {
      const values = components.map(item => item.read());
      if (kind === 'vector') return values;
      if (flatBox) return [0, 1, 2].flatMap(i => [values[i], values[i + 3]]);
      return {min: values.slice(0, 3), max: values.slice(3)};
    }
    function writeComponents(value) {
      if (compoundShape(value) !== kind || hasWholeCorner(value)) {
        throw Error(kind === 'vector' ? 'Enter a three-coordinate array before switching to component entry.'
          : 'Enter min and max coordinates or six bounds before switching to component entry.');
      }
      flatBox = kind === 'box' && Array.isArray(value);
      const parts = kind === 'vector' ? value : flatBox ? [...value.filter((_, i) => i % 2 === 0), ...value.filter((_, i) => i % 2 === 1)]
        : [...value.min, ...value.max];
      components.forEach((item, i) => item.write(parts[i]));
    }
    function displayMode() {
      wholeField.hidden = compound && activeMode === 'components';
      coordinates.hidden = !compound || activeMode !== 'components';
    }
    function updateRepresentation() {
      if (!compound || representation.value === activeMode) return;
      try {
        if (representation.value === 'components') writeComponents(whole.read());
        else updateInput(whole, readComponents());
        activeMode = representation.value;
        representationError.hidden = true;
        displayMode();
      } catch (fault) {
        representation.value = activeMode;
        representationError.textContent = fault.message;
        representationError.hidden = false;
      }
    }
    representation.onchange = updateRepresentation;
    displayMode();
    mount(controls, representationError, wholeField, coordinates);
    controls.oninput = () => { representationError.hidden = true; };
    expected = expressionType({type: kind});
    read = () => {
      if (compound && activeMode === 'components') return readComponents();
      if (kind === 'text') return whole.input.value;
      if (kind === 'JSON') return JSON.parse(whole.input.value);
      return typedLiteral(whole.read(), kind);
    };
  }
  type.addEventListener('change', refresh);
  refresh();
  return {element, read: () => read(), expected: () => expected};
}

function checkResultType(actual, expected, expression) {
  if (actual && actual !== 'unknown' && expected?.length && !expected.includes(actual)) {
    const fault = Error(`This value takes ${expected.join(' or ')}. The expression returns ${actual}.`);
    if (expression) fault.hostFault = {observed: {expression, position: 0, length: [...expression].length}};
    throw fault;
  }
}

async function checkTypedValue(ctx, root, base, destination, value, expected) {
  if (typeof value?.$expr === 'string') {
    const checked = await spatialAction(ctx.api, 'spatial_check', spatialRequest(root, base, undefined,
      {expression: value.$expr, destination}));
    if (!checked.ok) throw Object.assign(Error(checked.fault?.message || 'Expression refused'), {hostFault: checked.fault});
    checkResultType(checked.type, expected, value.$expr);
    return checked;
  }
  if (expressionValue(value) && expected?.length) {
    try { checkResultType(literalType(await previewSpatial(ctx.api, root, value, base, {destination})), expected); }
    catch (fault) {
      checkResultType(fault.type, expected);
      if (!['needs-data', 'needs-state', 'awaits-producer'].includes(fault.code)) throw fault;
    }
  }
  const kind = compoundShape(value);
  if (kind === 'box' && !Array.isArray(value)) {
    return Promise.all(['min', 'max'].map(key => checkTypedValue(ctx, root, base, `${destination}/${key}`, value[key], ['vector'])));
  }
  if (kind) return Promise.all(value.map((item, i) => checkTypedValue(ctx, root, base, `${destination}/${i}`, item, ['scalar'])));
  return null;
}

/** One value editor for the manager, field picker, and operation forms. */
export async function valueEditor(ctx, {root, pointer, initial, onChange = () => {}}) {
  const context = await schemaContext(ctx, root, pointer);
  const kinds = expressionKinds(context.schema, context.value, context.pointer);
  const nodes = expressionNodes(context.schema, context.value, context.pointer);
  if (nodes.some(node => node.properties?.$artifact)) kinds.push('$artifact');
  const mode = select('Value source', [['literal', 'Type a value'],
    ...(kinds.includes('$document') ? [['saved', 'Use a saved value']] : []),
    ...kinds.map(key => [key, valueLabel(key)]),
    ...(nodes.some(node => node.properties?.$value && node.properties?.path) && scopes(root).some(s => s.workflow)
      ? [['$result', valueLabel('$result')]] : [])]);
  const body = h('div', {class: 'variables-fields'}), explanation = h('p', {class: 'hint'});
  let read = () => initial;
  let expected;
  const destinationTypes = [...new Set(nodes.filter(node => !Object.keys(node.properties || {}).some(key => key.startsWith('$')))
    .map(expressionType).filter(Boolean))];
  const [catalogue, native] = await Promise.all([ctx.api.get('/api/functions'),
    loadExpressionCatalogue(ctx.api, root, context.scope.base, pointer)]);
  function fits(entry) {
    return !destinationTypes.length || destinationTypes.includes(entry.type);
  }
  const candidates = valueCandidates(root).filter(entry => entry.pointer !== pointer && !entry.pointer.startsWith(pointer + '/')
    && (entry.group !== 'sweeps' || entry.base === context.scope.base));
  const choices = savedValues(root, candidates, native, context.scope);
  const saved = choices.filter(entry => fits(entry)
    && (entry.group === 'sweeps' ? kinds.includes('$sweep') : !entry.binding.$expr || kinds.includes('$expr')));
  const scalars = choices.filter(entry => entry.type === 'scalar' && entry.group !== 'sweeps');

  function operand(label) {
    const source = select(`${label} source`, [['literal', 'Number'], ...choicePairs(scalars)]);
    const number = expressionEditor({label, value: 2, expected: 'scalar', catalogue: native});
    source.addEventListener('change', () => { number.element.hidden = source.value !== 'literal'; });
    return {element: editorField(label, h('div', {class: 'variables-fields'}, source, number.element)), read: () => source.value === 'literal'
      ? typedLiteral(number.read(), 'number') : scalars[Number(source.value)].binding};
  }
  function render() {
    expected = () => destinationTypes;
    explanation.textContent = VALUE_LABELS[mode.value]?.[1] || (mode.value === 'saved'
      ? 'Choose a named value. Scope is shown so local and shared values are distinct.' : 'Enter a value with its JSON type.');
    if (mode.value === 'literal') {
      const seed = expressionValue(initial) ? undefined : initial;
      const literal = literalEditor(seed, candidates, context.scope, {catalogue: native, root,
        expectedType: destinationTypes.length === 1 ? destinationTypes[0] : undefined});
      mount(body, literal.element); read = literal.read;
      expected = () => destinationTypes.length ? destinationTypes : [].concat(literal.expected() || []);
    } else if (mode.value === 'saved') {
      const selected = select('Saved value', choicePairs(saved));
      mount(body, field('Saved value', selected));
      read = () => {
        const entry = saved[Number(selected.value)];
        if (!entry) throw Error('No saved value matches this field.');
        return entry.binding;
      };
    } else if (mode.value === '$expr') {
      if (typeof initial?.$expr === 'string' || !initial?.$expr) {
        const shared = expressionEditor({label: 'Expression', value: typeof initial?.$expr === 'string' ? initial : {$expr: ''},
          expected: destinationTypes, catalogue: native});
        mount(body, shared.element); read = shared.read; onChange(); return;
      }
      const operation = select('Calculation', ['add', 'subtract', 'multiply', 'divide'].map(op => [op, op]));
      const left = operand('Left argument'), right = operand('Right argument');
      const advanced = h('input', {type: 'checkbox', 'aria-label': 'Structured expression'});
      const json = h('textarea', {class: 'input mono', 'aria-label': 'Expression JSON', hidden: true,
        value: JSON.stringify(initial.$expr, null, 2)});
      advanced.checked = true;
      const arithmetic = h('div', {class: 'variables-fields'}, field('Calculation', operation), left.element, right.element);
      const toggle = () => { json.hidden = !advanced.checked; arithmetic.hidden = advanced.checked; };
      advanced.addEventListener('change', toggle); toggle();
      mount(body, arithmetic, field('Structured expression / existing formula', advanced), json);
      read = () => ({$expr: advanced.checked ? JSON.parse(json.value) : {op: operation.value, args: [left.read(), right.read()]}});
    } else if (mode.value === '$sweep') {
      const axes = saved.filter(entry => entry.group === 'sweeps');
      const selected = select('Named sweep', axes.map(entry => [entry.name, entry.name]));
      mount(body, field('Named sweep', selected), h('p', {class: 'hint'},
        'To add a sweep, create a named value with the group “Named sweeps”.'));
      read = () => {
        if (!selected.value) throw Error('Create a named sweep first.');
        return {$sweep: selected.value};
      };
    } else if (mode.value === '$result' || mode.value === '$artifact') {
      const owners = scopes(root), consumer = owners.findIndex(s => s.base === context.scope.base);
      const operations = owners.filter((s, index) => s.operation && s.base !== context.scope.base
        && (!context.scope.operation || index < consumer));
      const producer = select('Producer operation', operations.map(s => [s.operation, s.operation]));
      const path = input('Result pointer', ''), index = input('Artifact index', '0');
      mount(body, field('Producer operation', producer), mode.value === '$result' ? field('JSON result pointer', path) : field('Artifact index', index));
      read = () => {
        if (!producer.value) throw Error('Add an earlier producer operation first.');
        return mode.value === '$result' ? {$value: producer.value, path: path.value} : {$artifact: producer.value, index: Number(index.value)};
      };
    } else {
      const form = createExpressionForm({schema: context.schema, value: context.value, pointer: context.pointer,
        kind: mode.value, catalogue, expressionCatalogue: native, onChange});
      mount(body, form.element);
      read = () => form.read().value;
    }
    onChange();
  }
  if (initial && typeof initial === 'object') {
    const key = Object.keys(initial).find(k => kinds.includes(k));
    if (key && key === '$expr') mode.value = key;
    // Keep exact existing expressions editable without rebuilding their arguments.
    else if (Object.keys(initial).some(k => k.startsWith('$'))) {
      const exact = h('option', {value: 'exact'}, 'Edit existing expression (JSON)'); mode.append(exact); mode.value = 'exact';
    }
  }
  const draw = async () => {
    if (mode.value === 'exact') {
      const json = h('textarea', {class: 'input mono', 'aria-label': 'Expression JSON', value: JSON.stringify(initial, null, 2)});
      explanation.textContent = 'The existing expression is preserved exactly until you apply a change.';
      expected = () => destinationTypes;
      mount(body, json); read = () => JSON.parse(json.value); onChange();
    } else render();
  };
  mode.addEventListener('change', () => ctx.call(draw));
  const checkResult = h('output', {class: 'hint', 'aria-live': 'polite'});
  async function validate(draft = root, destination = context.pointer, value = read(), types = expected()) {
    return checkTypedValue(ctx, draft, context.scope.base, destination, value, types);
  }
  let checkTicket = 0;
  const check = button('Check expression', () => ctx.call(async () => {
    const ticket = ++checkTicket;
    try {
      const result = await validate();
      if (ticket !== checkTicket) return;
      const text = body.querySelector('[aria-label="Expression"]');
      if (text && result?.ok) reportSpatialCheck(text, result);
      checkResult.textContent = result?.phase ? `${result.type} · ${result.phase}` : 'Value checked.';
    } catch (fault) {
      if (ticket !== checkTicket) return;
      reportSpatialFault(body, fault.hostFault);
      checkResult.textContent = fault.message;
    }
  }));
  const element = h('div', {class: 'variables-fields'}, field('Value source', mode), explanation, body, check, checkResult);
  let notifyQueued = false;
  function changed() {
    checkTicket++;
    checkResult.textContent = '';
    if (notifyQueued) return;
    notifyQueued = true;
    queueMicrotask(() => {
      notifyQueued = false;
      onChange();
    });
  }
  element.addEventListener('input', changed); element.addEventListener('change', changed);
  await draw();
  return {element, context, catalogue: native, validate, expected: () => expected(), read: () => {
    const value = read(), fault = checkSchemaValue(context.schema, context.value, context.pointer, value);
    if (fault) throw Error(fault);
    return value;
  }};
}

function checkSeries(start, end, count) {
  if (!Number.isFinite(start) || !Number.isFinite(end) || !Number.isInteger(count)
    || count < 1 || count > 10000 || count === 1 && start !== end) {
    throw Error('Use finite scalar endpoints and 1–10000 samples. A single sample needs equal endpoints.');
  }
}

function sweepArgument(value) {
  if (typeof value?.$expr === 'string') return value.$expr;
  if (Number.isFinite(value)) return String(value);
  if (Array.isArray(value) && value.length === 3 && value.every(Number.isFinite)) return `vector(${value.join(', ')})`;
  throw Error('Enter a number, a three-coordinate point, or a named value or expression.');
}

function sweepEditor(ctx, root, base, previous, catalogue, saved, createSweep) {
  const original = previous?.group === 'sweeps' ? previous.value : null;
  const modes = [['values', 'Explicit values'], ['series', 'Regular sequence (fixed scalar axis)'], ['custom', 'Advanced sweep JSON']];
  const mode = select('Sweep sampling', [...(original ? [] : [['linear', 'Linear sweep (numbers or points)']]), ...(saved ? [] : modes)]);
  const parts = ['start', 'end', 'count'];
  mode.value = saved || createSweep ? 'linear' : 'values';
  if (original?.series) mode.value = Object.keys(original.series).some(key => !parts.includes(key)) ? 'custom' : 'series';
  const values = input('Sweep values (JSON)', JSON.stringify(original?.values || [0, 1, 2]));
  const json = h('textarea', {class: 'input mono', 'aria-label': 'Sweep JSON', value: JSON.stringify(original || {values: [0, 1]}, null, 2)});
  const fields = parts.map((part, i) => expressionEditor({label: 'Sweep ' + part,
    value: saved ? {$expr: saved[part]} : original?.series?.[part] ?? [0, 10, 3][i],
    expected: part === 'count' ? 'scalar' : ['scalar', 'vector'], catalogue}));
  const linear = h('div', {class: 'variables-fields'}, fields.map((control, i) => {
    if (saved) control.input.value = saved[parts[i]];
    const id = 'sweep-options-' + crypto.randomUUID();
    const choices = catalogue.variables.filter(entry => entry.type === 'scalar' || i < 2 && entry.type === 'vector');
    control.input.setAttribute('list', id);
    return editorField(['Start', 'End', 'Count'][i], [control.element,
      h('datalist', {id}, choices.map(entry => h('option', {value: entry.expression}, entry.name)))]);
  }));
  const sync = input('Sync group', saved?.sync || '');
  const listId = 'sync-groups-' + crypto.randomUUID();
  sync.setAttribute('list', listId);
  sync.placeholder = 'Independent, or choose or enter a group';
  const syncField = h('div', {}, field('Sync group (optional)', sync),
    h('datalist', {id: listId}, catalogue.syncGroups.map(value => h('option', {value}))),
    h('p', {class: 'hint'}, 'Sweeps in the same group advance together and use the same count.'));
  const guidance = h('p', {class: 'hint'}, original
    ? 'For synchronized or data-dependent endpoints, use Create sweep… in Variables & expressions.'
    : 'Choose Linear sweep to set a sync group or use points from Live Data.');
  function updateMode() {
    guidance.hidden = mode.value === 'linear';
    values.parentElement.hidden = mode.value !== 'values';
    linear.hidden = !['series', 'linear'].includes(mode.value);
    syncField.hidden = mode.value !== 'linear';
    json.hidden = mode.value !== 'custom';
  }
  const element = h('div', {class: 'variables-fields'}, field('Sampling', mode), field('Values', values), linear, syncField, json, guidance);
  mode.addEventListener('change', updateMode);
  updateMode();
  function read() {
    if (mode.value === 'linear') {
      const args = fields.map(control => sweepArgument(control.read()));
      const group = sync.value.trim();
      if (group) {
        const quote = group.includes("'") ? '"' : "'";
        if (group.includes(quote) || /[\x00-\x1f\x7f]/.test(group)) throw Error('Use a sync name without control characters or a mixture of both quote styles.');
        args.push(quote + group + quote);
      }
      return {$expr: `sweep(${args.join(', ')})`};
    }
    if (mode.value === 'custom') return JSON.parse(json.value);
    if (mode.value === 'values') return {values: JSON.parse(values.value)};
    const series = Object.fromEntries(parts.map((part, i) => [part, typedLiteral(fields[i].read(), part === 'count' ? 'integer' : 'number')]));
    if (!Object.values(series).some(expressionValue)) checkSeries(series.start, series.end, series.count);
    return {series};
  }
  async function validate(draft, pointer, value) {
    if (mode.value === 'linear') {
      await checkTypedValue(ctx, draft, base, pointer, value, ['scalar', 'vector']);
      if (sync.value.trim() && catalogue.syncGroups.includes(sync.value.trim())) {
        const listed = await spatialAction(ctx.api, 'spatial_list', spatialRequest(draft, base));
        const conflict = listed.entries.find(entry => entry.fault?.code === 'ANALYTIC_LENGTH_MISMATCH'
          && entry.fault.observed?.sync === sync.value.trim());
        if (conflict) {
          const {expected, actual} = conflict.fault.observed;
          throw Error(`${conflict.fault.message}. The two counts are ${expected} and ${actual}.`);
        }
      }
      return;
    }
    if (!value.series || Object.keys(value.series).length !== parts.length
      || !parts.every(part => Object.hasOwn(value.series, part)) || !Object.values(value.series).some(expressionValue)) return;
    const [start, end, count] = await Promise.all(parts.map(async part => {
      const item = value.series[part];
      if (!expressionValue(item)) return item;
      const destination = `${pointer}/series/${part}`;
      if (typeof item.$expr === 'string') await checkTypedValue(ctx, draft, base, destination, item, ['scalar']);
      return previewSpatial(ctx.api, draft, item, base, {destination});
    }));
    checkSeries(start, end, count);
  }
  return {element, read, validate};
}

export async function editEntry(ctx, root, {base = scopes(root)[0].base, previous, createSweep = false} = {}) {
  const name = input('Variable name', previous?.name || '');
  const owner = select('Value scope', scopes(root).map(s => [s.base, s.label])); owner.value = previous?.base ?? base;
  const group = select('Value group', [['dimensions', 'Dimensions'], ['settings', 'Settings'], ['definitions', 'Reusable values'], ['sweeps', 'Named sweeps']]);
  const existingCatalogue = typeof previous?.value?.$expr === 'string' && previous.value.$expr.includes('sweep')
    ? await loadExpressionCatalogue(ctx.api, root, owner.value, previous.pointer) : null;
  const savedSweep = existingCatalogue?.linearSweeps.get(previous?.pointer);
  group.value = createSweep || savedSweep ? 'sweeps' : previous?.group || 'dimensions';
  name.placeholder = 'e.g. distance';
  const slot = h('div'), error = h('p', {role: 'alert', class: 'error-text'}), result = h('output', {class: 'variables-preview'});
  const parameter = h('input', {type: 'checkbox', 'aria-label': 'Expose in Case Runner'});
  const units = input('Units'), help = input('Parameter help');
  const parameterDetails = h('div', {class: 'variable-identity', hidden: true}, field('Units (label only)', units), field('Parameter help', help));
  const parameterFields = h('div', {class: 'variables-fields'}, field('Expose in Case Runner', parameter), parameterDetails);
  parameter.addEventListener('change', () => { parameterDetails.hidden = !parameter.checked; });
  const oldParameter = Object.values(root.parameters || {}).find(p => previous?.workflow && p.target?.scope === 'workflow'
    && p.target.pointer === previous.pointer.slice(previous.base.length));
  if (oldParameter) { parameter.checked = true; parameter.disabled = true; parameterDetails.hidden = false; units.value = oldParameter.units || ''; help.value = oldParameter.help || ''; }
  let editor, sweep, ticket = 0, loading = false, currentValue = previous?.value;
  let previewTicket = 0;
  const updatePreview = async () => {
    const current = ++previewTicket;
    try {
      if (group.value === 'sweeps') { result.textContent = 'A sweep schedules one visit per sample.'; return; }
      const value = editor.read();
      const draft = saveEntry(root, {base: owner.value, group: group.value, name: name.value, value}, previous);
      const resolved = await previewSpatial(ctx.api, draft, value, owner.value);
      checkResultType(literalType(resolved), editor.expected());
      if (current === previewTicket) result.textContent = `Preview: ${JSON.stringify(resolved)}`;
    } catch (fault) { if (current === previewTicket) result.textContent = `Preview: ${fault.message}`; }
  };
  const refresh = async () => {
    const sequence = ++ticket;
    if (editor) { try { currentValue = editor.read(); } catch { /* Keep the last complete value. */ } }
    loading = true;
    parameterFields.hidden = root.version !== 'schemaxis.workflow-design/2' || !scopes(root).find(s => s.base === owner.value)?.workflow || group.value === 'sweeps';
    if (group.value === 'sweeps') {
      const cached = editor?.context.scope.base === owner.value ? editor.catalogue
        : owner.value === previous?.base ? existingCatalogue : null;
      const catalogue = cached || await loadExpressionCatalogue(ctx.api, root, owner.value, previous?.pointer);
      if (sequence !== ticket) return;
      sweep = sweepEditor(ctx, root, owner.value, previous, catalogue, savedSweep, createSweep);
      mount(slot, sweep.element);
    } else {
      mount(slot, h('p', {class: 'hint'}, 'Loading value choices…'));
      const next = await valueEditor(ctx, {root, pointer: `${owner.value}/${group.value}/${escapeSegment(previous?.name || 'newValue')}`, initial: currentValue, onChange: updatePreview});
      if (sequence !== ticket) return;
      editor = next; mount(slot, next.element);
    }
    loading = false;
    updatePreview();
  };
  name.addEventListener('input', updatePreview);
  owner.addEventListener('change', () => ctx.call(refresh)); group.addEventListener('change', () => ctx.call(refresh));
  await refresh();
  return openDialog({title: previous ? `Edit ${previous.name}` : createSweep ? 'Create a sweep' : 'Create a named value', wide: true,
    content: h('div', {class: 'variables-fields'}, h('div', {class: 'variable-identity'}, field('Name', name), field('Scope', owner), field('Group', group)),
      slot, parameterFields, result, error),
    actions: [{label: 'Cancel', run: () => null}, {label: previous ? 'Apply value' : 'Create value', primary: true, run: async () => {
      if (loading) { error.textContent = 'Wait for the value choices to load.'; return false; }
      try {
        const isSweep = group.value === 'sweeps';
        const value = isSweep ? sweep.read() : editor.read(), expected = isSweep ? [] : editor.expected();
        const validate = isSweep ? sweep.validate : editor.validate;
        const targetGroup = isSweep && value.$expr ? (savedSweep ? previous.group : 'definitions') : group.value;
        const rename = previous && targetGroup !== 'sweeps' && previous.base === owner.value && previous.group === targetGroup
          && previous.name !== name.value;
        let document = saveEntry(root, {base: owner.value, name: rename ? previous.name : name.value, group: targetGroup, value,
          parameter: !parameterFields.hidden && parameter.checked, units: units.value, help: help.value}, previous);
        if (rename) document = await renameSpatial(ctx.api, document, previous, name.value);
        const entry = entries(document).find(e => e.base === owner.value && e.group === targetGroup && e.name === name.value);
        const context = await schemaContext(ctx, document, entry.pointer);
        const problem = checkSchemaValue(context.schema, context.value, context.pointer, entry.value);
        if (problem) throw Error(problem);
        await validate(document, context.pointer, entry.value, expected);
        return {document, entry};
      } catch (fault) {
        reportSpatialFault(slot, fault.hostFault);
        error.textContent = fault.message;
        return false;
      }
    }}]});
}
