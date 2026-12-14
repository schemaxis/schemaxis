// Copyright (C) 2026 David L. F. Gaden.
// Map the core's authoring schemas to operation form controls.

import {h} from '../lib/dom.mjs';
import {ExactNumberError, isExactNumber, parseExactJSON} from '../lib/exact-json.mjs';
import {literal} from '../editor/schema-assist.mjs';

const TYPE = 'x-schemaxis-type';

function marker(spec, value) {
  return spec.anyOf?.[1]?.$ref === '#/$defs/marker' && value && typeof value === 'object'
    && Object.keys(value).some((key) => key.startsWith('$'));
}

function object(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value) && !isExactNumber(value);
}

/** Return the candidate's item schema and the discriminator values for a new item. */
export function operationShape(root, collection, descriptor) {
  const list = literal(root, root.properties[collection]);
  const item = literal(root, list.items);
  if (list.type !== 'array') return null;
  const candidates = (item.oneOf || [item]).filter((branch) => branch.properties
    && Object.entries(branch.properties).every(([key, spec]) => !Object.hasOwn(spec, 'const')
      || descriptor[key] === spec.const));
  if (candidates.length !== 1) return null;
  const branch = candidates[0];
  return {branch, constants: Object.fromEntries(Object.entries(branch.properties)
    .filter(([, spec]) => Object.hasOwn(spec, 'const')).map(([key, spec]) => [key, spec.const]))};
}

function placeholder(path) {
  return {$fill: path.join('.')};
}

function seedValue(field, shape, path, options) {
  if (path.length === 1 && path[0] === 'id') return options.name;
  if (field[TYPE] === 'node') return options.nodes[0];
  if (shape.type === 'array' && shape.items?.[TYPE] === 'node' && options.nodes.length) {
    return [options.nodes[0]];
  }
  return undefined;
}

function display(value, json) {
  if (value === undefined) return '';
  return json || isExactNumber(value) ? JSON.stringify(value) : String(value);
}

function inputControl(root, field, path, original, initial, nodes) {
  const shape = literal(root, field);
  const label = path.join('.');
  const choices = shape.enum ?? (shape.type === 'boolean' ? [true, false] : null);
  const string = shape.type === 'string';
  const text = string || shape.type === 'number' || shape.type === 'integer';
  const startJSON = marker(field, initial) || (initial !== undefined
    && (choices ? !choices.some((item) => Object.is(initial, item))
      : text && typeof initial !== (string ? 'string' : 'number') && (string || !isExactNumber(initial))));
  const plain = h('input', {class: 'input', 'aria-label': label, autocomplete: 'off',
    list: field[TYPE] === 'node' ? nodes : undefined,
    placeholder: field.default === undefined ? undefined : display(field.default, false),
    inputmode: !string && text ? 'decimal' : undefined});
  const select = choices && h('select', {class: 'input', 'aria-label': label},
    h('option', {value: ''}, field.default === undefined ? 'Choose…' : `Default · ${field.default}`),
    choices.map((choice, index) => h('option', {value: String(index)}, String(choice))));
  const json = h('input', {class: 'input', 'aria-label': label, spellcheck: 'false', autocomplete: 'off',
    dataset: {valueFormat: 'json'},
    placeholder: field.default === undefined ? 'JSON value' : display(field.default, true)});
  const literalInput = select || (text ? plain : null);
  let jsonMode = startJSON || !literalInput;
  let dirty = false;
  if (select) {
    const index = choices.indexOf(initial);
    select.value = index < 0 ? '' : String(index);
  } else if (literalInput) {
    plain.value = display(startJSON ? undefined : initial, false);
  }
  json.value = display(initial, true);

  const toggle = literalInput && h('button', {type: 'button', class: 'button ghost small', onClick: switchMode});
  function setMode() {
    if (literalInput) {
      literalInput.hidden = jsonMode;
      json.hidden = !jsonMode;
      toggle.textContent = jsonMode ? 'Literal' : 'JSON';
      toggle.setAttribute('aria-label', `${jsonMode ? 'Use literal for' : 'Edit JSON for'} ${label}`);
    }
  }
  function read() {
    if (!jsonMode && select) return select.value === '' ? undefined : choices[Number(select.value)];
    const raw = jsonMode ? json.value : plain.value;
    if (raw === '') return undefined;
    if (!jsonMode && string) return raw;
    try {
      return parseExactJSON(raw);
    } catch (error) {
      if (error instanceof ExactNumberError) throw new ExactNumberError(`${label}: ${error.message}`);
      if (!(error instanceof SyntaxError)) throw error;
      throw Error(`${label} needs a JSON value.`);
    }
  }
  function switchMode() {
    if (!jsonMode) {
      try { json.value = display(read(), true); } catch { json.value = plain.value; }
    } else {
      let value;
      try {
        value = read();
      } catch (error) {
        if (error instanceof ExactNumberError) return;
      }
      if (select) {
        const index = choices.indexOf(value);
        select.value = index < 0 ? '' : String(index);
      } else {
        plain.value = ['number', 'string'].includes(typeof value) || isExactNumber(value) ? display(value, false) : '';
      }
    }
    jsonMode = !jsonMode;
    dirty = true;
    setMode();
    (jsonMode ? json : literalInput).focus();
  }
  function touch() { dirty = true; }
  const controls = h('div', {class: 'operation-controls', onInput: touch, onChange: touch},
    literalInput, json, toggle);
  setMode();
  function setValue(value) {
    json.value = display(value, true);
    if (literalInput) plain.value = display(value, false);
    touch();
  }
  return {controls, read, setValue, touched: () => dirty, changed: () => dirty || original !== initial};
}

function fieldNotes(field, shape) {
  const notes = [field.description, shape.description !== field.description && shape.description,
    field.default !== undefined ? `Default: ${JSON.stringify(field.default)}` : null];
  return notes.filter(Boolean).join(' ');
}

export function operationFields(root, branch, original, options) {
  const fields = [];
  const unknown = [];
  function makeGroup(spec, value, prefix, requiredGroup) {
    const known = spec.properties || {};
    for (const [key, entry] of Object.entries(value || {})) {
      if (!Object.hasOwn(known, key)) unknown.push([prefix.concat(key).join('.'), entry]);
    }
    const required = [];
    const optional = [];
    for (const [key, field] of Object.entries(known)) {
      if (Object.hasOwn(field, 'const')) continue;
      const path = prefix.concat(key);
      const needed = spec.required?.includes(key) ?? false;
      const current = value?.[key];
      const shape = literal(root, field);
      const initial = options.add && (needed || key === options.requested) && requiredGroup
        ? seedValue(field, shape, path, options) : current;
      const node = shape.type === 'object' && shape.properties && !field[TYPE]
          && (current === undefined || object(current) && !marker(field, current))
        ? h('fieldset', {}, h('legend', {}, key), makeGroup(shape, current, path, requiredGroup && needed))
        : makeField(field, shape, path, current, initial, needed, requiredGroup);
      (needed || current !== undefined || key === options.requested ? required : optional).push(node);
    }
    return [required, optional.length ? h('details', {},
      h('summary', {}, 'Optional settings'), optional) : null];
  }

  function makeField(field, shape, path, original, initial, required, requiredGroup) {
    const notes = fieldNotes(field, shape);
    const addRequired = options.add && required && requiredGroup;
    const label = path.join('.');
    const count = shape.minItems;
    const tuple = shape.type === 'array' && Number.isInteger(count) && shape.maxItems === count
      && (initial === undefined || Array.isArray(initial) && initial.length === count);
    const main = inputControl(root, field, path, original, initial, options.listId);
    const components = tuple ? Array.from({length: count}, (_, index) => inputControl(root,
      shape.prefixItems?.[index] || shape.items || {}, path.concat(index), original?.[index],
      initial?.[index], options.listId)) : [];
    const row = h('div', {class: 'operation-field'},
      h('div', {}, h('strong', {}, label), required && h('span', {class: 'secondary-text'}, ' · Required')),
      notes && h('div', {class: 'secondary-text'}, notes));
    if (tuple) {
      const literals = h('div', {class: 'operation-components'}, components.map((item) => item.controls));
      const switcher = h('button', {type: 'button', class: 'button ghost small', onClick: switchTuple}, 'Edit whole value');
      function switchTuple() {
        literals.hidden = !literals.hidden;
        main.controls.hidden = !literals.hidden;
        switcher.textContent = literals.hidden ? 'Edit components' : 'Edit whole value';
      }
      main.controls.hidden = true;
      row.append(literals, main.controls, switcher);
    } else {
      row.append(main.controls);
    }
    let pick;
    if (field['x-schemaxis-pick'] === 'point') {
      const button = h('button', {type: 'button', class: 'button small', 'aria-label': `Pick ${label}`,
        'aria-describedby': `${options.listId}-pick-${fields.length}`, onClick: requestPoint}, 'Pick');
      const hint = h('span', {class: 'secondary-text', id: button.getAttribute('aria-describedby')});
      row.append(h('div', {class: 'operation-controls'}, button, hint));
      function requestPoint() { options.pick(label, setPoint); }
      function setPoint(point) {
        main.setValue(point);
        for (const [index, component] of components.entries()) component.setValue(point[index]);
      }
      pick = (reason) => {
        button.disabled = Boolean(reason);
        hint.textContent = reason;
      };
    }
    const problem = h('div', {class: 'operation-field-problem', role: 'status'});
    row.append(problem);
    fields.push({path, problem, pick, readChanges,
      touched: () => main.touched() || components.some((item) => item.touched())});
    return row;

    function readChanges() {
      if (tuple && main.controls.hidden && components.some((item) => item.changed())) {
        const values = components.map((item) => item.read());
        if (values.every((value) => value === undefined)) {
          return [[path, required ? placeholder(path) : undefined]];
        }
        const complete = values.map((value, index) => value === undefined ? placeholder(path.concat(index)) : value);
        return Array.isArray(original)
          ? complete.map((value, index) => [path.concat(index), value])
            .filter(([, value], index) => JSON.stringify(original[index]) !== JSON.stringify(value))
          : [[path, complete]];
      }
      if (!main.changed() && !addRequired) return [];
      const value = main.read();
      const next = value === undefined && required ? placeholder(path) : value;
      return JSON.stringify(original) === JSON.stringify(next) ? [] : [[path, next]];
    }
  }

  const content = h('div', {}, makeGroup(branch, original, [], true),
    unknown.length ? h('details', {}, h('summary', {}, 'Not declared'),
      unknown.map(([label, value]) => h('p', {}, h('strong', {}, label), ' ', h('code', {}, JSON.stringify(value))))) : null);
  return {content, fields, touched: () => fields.some((field) => field.touched()),
    changes: () => fields.flatMap((field) => field.readChanges())};
}
