// Copyright (C) 2026 David L. F. Gaden.
import {h, mount} from '../lib/dom.mjs';
import {openDialog} from '../shell/dialog.mjs';
import {entries, ownerAt, preview} from '../windows/variables/model.mjs';
import {spatialAction, spatialRequest} from '../windows/spatial/host.mjs';
import {literalSpatial} from '../windows/spatial/model.mjs';
import {expressionValue, spatialFieldType, spatialInput} from './spatial-input.mjs';

const OPERATORS = [' + ', ' - ', ' * ', ' / ', ' % ', '(', ')', ' == ', ' != ', ' < ', ' <= ', ' > ', ' >= ', ' && ', ' || ', '!', ' ? ', ' : '];
const EMPTY_CATALOGUE = {variables: [], functions: [], properties: {}, types: new Map()};

/** Map UI field declarations to expression result types. */
export function expressionType(spec) {
  const type = spatialFieldType(spec) || spec?.type;
  if (['integer', 'number'].includes(type)) return 'scalar';
  if (['colour', 'vector', 'vector3'].includes(type)) return 'vector';
  if (['bounds', 'box'].includes(type)) return 'box';
  if (['string', 'text', 'boolean'].includes(type)) return type === 'text' ? 'string' : type;
  return null;
}

/** Classify literals only. Computed values take their type from the host. */
export function literalType(value) {
  if (value === undefined || expressionValue(value)) return 'unknown';
  const spatial = literalSpatial(value);
  if (spatial) return spatial.type;
  if (typeof value === 'string' || typeof value === 'boolean') return typeof value;
  return 'json';
}

function sweepType(entry) {
  const values = entry.value.values;
  if (!values?.length && entry.value.series) return 'scalar';
  if (!Array.isArray(values) || !values.length) return 'unknown';
  const kind = literalType(values[0]);
  return values.every(value => literalType(value) === kind) ? kind : 'unknown';
}

/** The string language can name local or shared entries using canonical names. */
export function qualifiedVariable(entry, scope) {
  if (entry.base !== scope.base && (!entry.workflow || entry.group === 'sweeps')) return null;
  let key = entry.name;
  if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(key)) {
    if (/[`\x00-\x1F\x7F]/.test(key)) return null;
    key = '`' + key + '`';
  }
  const prefix = entry.base !== scope.base ? 'workflow.' : '';
  return `${prefix}${entry.group}.${key}`;
}

/** Fetch the host's inferred types, native functions and property names once per draft. */
export async function loadExpressionCatalogue(api, root, base = '', excludePointer) {
  const scope = ownerAt(root, base);
  let result;
  try { result = await spatialAction(api, 'spatial_list', spatialRequest(root, '', undefined, {includeTypedEntries: true})); }
  catch (fault) { result = {error: fault.message}; }
  const authored = entries(root);
  const types = new Map(), linearSweeps = new Map();
  const records = new Map((result.entries || []).flatMap((record) => record.entry
    ? [[JSON.stringify([record.entry.scope, record.operation, record.entry.section, record.entry.key]), record]] : []));
  for (const entry of authored) {
    const record = records.get(JSON.stringify([entry.workflow ? 'workflow' : 'document', entry.operation, entry.group, entry.name]));
    if (record?.linearSweep) linearSweeps.set(entry.pointer, record.linearSweep);
    let type = record?.type;
    if (!type && entry.group === 'sweeps') type = sweepType(entry);
    if (!type) {
      try { type = literalType(preview(root, entry.value, entry)); }
      catch { type = 'unknown'; }
    }
    types.set(entry.pointer, type);
  }
  const variables = authored.filter(entry => entry.pointer !== excludePointer).flatMap(entry => {
    const expression = qualifiedVariable(entry, scope);
    return expression ? [{...entry, expression, type: types.get(entry.pointer)}] : [];
  });
  return {variables, types, linearSweeps, syncGroups: result.syncGroups || [], functions: result.functions || [], properties: result.properties || {}, error: result.error};
}

/** List exact property paths and their result types, including box corners' vector selectors. */
export function expressionProperties(catalogue, type) {
  return Object.entries(catalogue.properties?.[type] || {}).flatMap(([key, result]) => {
    const nested = result === 'vector' ? Object.entries(catalogue.properties.vector || {}) : [];
    return [{suffix: '.' + key, type: result}, ...nested.map(([child, type]) => ({suffix: `.${key}.${child}`, type}))];
  });
}

function button(label, onClick, props = {}) {
  return h('button', {type: 'button', class: 'button small', onClick, ...props}, label);
}

function selector(label) {
  return h('select', {class: 'select', 'aria-label': label});
}

function field(label, control) {
  return h('label', {class: 'field'}, h('span', {}, label), control);
}

function item(label, value = '') {
  return h('option', {value}, label);
}

function signatures(functionSpec) {
  if (functionSpec.kind === 'catalogue') {
    const args = Object.keys(functionSpec.parameters || {});
    return [{label: args.join(', '), parts: args.map(name => name + ' = ')}];
  }
  return (functionSpec.parameters || []).map(nativeSignature);
}

function nativeSignature(args) {
  return {label: args.join(', '), parts: args.filter(arg => arg !== '…').map(() => '')};
}

function functionChoices(catalogue, type) {
  return catalogue.functions.flatMap(spec => {
    const args = signatures(spec);
    const result = [].concat(spec.result || []).filter(kind => typeof kind === 'string').join(' / ');
    return args.map(signature => ({label: `${spec.name}(${signature.label})${result ? ' · ' + result : ''}`,
      name: spec.name, parts: signature.parts, preferred: [].concat(type || []).some(kind => [].concat(spec.result || []).includes(kind))}));
  }).sort((first, second) => Number(second.preferred) - Number(first.preferred));
}

function methodChoices(catalogue, type) {
  return catalogue.functions.flatMap(fn => {
    if (!fn.method) return [];
    return fn.parameters.filter(([first]) => first === type).map((args) => {
      const {label, parts} = nativeSignature(args.slice(1));
      return {label: `.${fn.name}(${label})`, name: '.' + fn.name, parts};
    });
  });
}

function callText(name, parts) {
  const token = `${name}(${parts.join(', ')})`;
  const caret = parts.length ? name.length + 1 + parts[0].length : token.length;
  return [token, caret];
}

function insertToken(input, token, caret = token.length) {
  const start = input.selectionStart ?? input.value.length;
  const end = input.selectionEnd ?? start;
  input.focus();
  input.setSelectionRange(start, end);
  // Native text insertion keeps the same undo history as typing.
  if (!document.execCommand('insertText', false, token)) {
    input.setRangeText(token, start, end);
    input.dispatchEvent(new Event('input', {bubbles: true}));
  }
  input.setSelectionRange(start + caret, start + caret);
}

/** Calculator tools edit a draft of an existing expression input. */
export function expressionTools({input, label, expected, catalogue = EMPTY_CATALOGUE}) {
  let touched = false;
  input.addEventListener('input', () => { touched = true; });
  input.addEventListener('focus', () => { touched = true; });
  async function open() {
    const draft = h('textarea', {class: 'input mono', rows: 3, 'aria-label': 'Expression text', value: input.value});
    const tools = h('div', {class: 'variables-fields'}, h('p', {class: 'hint'}, 'Loading variables and functions…'));
    const operators = h('div', {class: 'expression-operators', role: 'group', 'aria-label': 'Operators'},
      OPERATORS.map(token => button(token.trim(), () => insertToken(draft, token))));
    const initialSelection = touched ? [input.selectionStart, input.selectionEnd] : [0, input.value.length];
    const value = openDialog({title: `Expression editor · ${label}`, wide: true, enterSubmits: false, initialFocus: '[aria-label="Expression text"]',
      content: h('div', {class: 'variables-fields'}, field('Expression', draft), operators, tools),
      actions: [{label: 'Cancel', run: () => null}, {label: 'Use expression', primary: true, run: () => draft.value}]});
    draft.setSelectionRange(...initialSelection);
    async function loadChoices() {
      try {
        const options = await (typeof catalogue === 'function' ? catalogue() : catalogue);
        if (tools.isConnected) showChoices(tools, draft, options, expected);
      } catch (fault) {
        if (tools.isConnected) mount(tools, h('p', {class: 'error-text'}, fault.message));
      }
    }
    void loadChoices();
    const next = await value;
    if (next !== null && next !== input.value) {
      input.value = next;
      input.dispatchEvent(new Event('input', {bubbles: true}));
      input.dispatchEvent(new Event('change', {bubbles: true}));
    }
  }
  return h('div', {class: 'expression-control'}, input,
    button('Expression editor…', open, {class: 'button small expression-editor-button', 'aria-label': `Expression tools for ${label}`}));
}

function showChoices(tools, draft, catalogue, expected) {
  const {variables, error} = catalogue;
  const search = h('input', {type: 'search', class: 'input', 'aria-label': 'Find variables', placeholder: 'Filter by name or scope'});
  const variable = selector('Variable to insert');
  const property = selector('Variable property or method');
  const insertVariable = button('Insert variable', useVariable);
  const functions = functionChoices(catalogue, expected);
  const call = selector('Function to insert');
  const insertFunction = button('Insert function', useFunction, {disabled: true});
  let properties = [];
  function updateProperties() {
    const entry = variables[variable.value === '' ? -1 : Number(variable.value)];
    const paths = expressionProperties(catalogue, entry?.type).map(p => ({...p, label: `${p.suffix} · ${p.type}`}));
    properties = [...paths, ...methodChoices(catalogue, entry?.type)];
    property.disabled = !properties.length;
    insertVariable.disabled = !entry;
    mount(property, item('Whole value'), properties.map((p, i) => item(p.label, String(i))));
  }
  function updateVariables() {
    const query = search.value.trim().toLowerCase();
    const choices = variables.flatMap((value, i) => `${value.expression} ${value.label}`.toLowerCase().includes(query)
      ? [item(`${value.expression} · ${value.type}`, String(i))] : []);
    mount(variable, item(choices.length ? 'Choose a variable' : 'No matching variables'), choices);
    updateProperties();
  }
  function useVariable() {
    const entry = variables[Number(variable.value)];
    const member = property.value === '' ? null : properties[Number(property.value)];
    if (member?.parts) insertToken(draft, ...callText(entry.expression + member.name, member.parts));
    else insertToken(draft, entry.expression + (member?.suffix || ''));
  }
  function useFunction() {
    const {name, parts} = functions[Number(call.value)];
    insertToken(draft, ...callText(name, parts));
  }
  search.addEventListener('input', updateVariables);
  variable.addEventListener('change', updateProperties);
  call.addEventListener('change', () => { insertFunction.disabled = call.value === ''; });
  updateVariables();
  mount(call, item(functions.length ? 'Choose a function' : 'No available functions'),
    functions.map((fn, i) => item(fn.label, String(i))));
  mount(tools, error && h('p', {class: 'error-text'}, error),
    variables.length > 0 && field('Find variables', search),
    h('div', {class: 'expression-choices'}, field('Variable', variable), field('Property or method', property), insertVariable),
    h('div', {class: 'expression-choices'}, field('Function', call), insertFunction));
}

/** A spatial input and a calculator, with the existing literal and marker encoding. */
export function expressionEditor({label, value, onChange, expected, catalogue, ...props}) {
  const control = spatialInput({label, value, onChange, ...props});
  const input = control.element;
  return {element: expressionTools({input, label, expected, catalogue}),
    input, read: control.read};
}
