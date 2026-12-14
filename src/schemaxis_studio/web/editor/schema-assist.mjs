// Copyright (C) 2026 David L. F. Gaden.
// Navigate core-generated authoring schemas for source completion and hover.

import {parsePointer, pointerAt} from './json-pointer.mjs';
import {documentValue} from './json-parse.mjs';

const MARKER = '#/$defs/marker';
const TYPE = 'x-schemaxis-type';

/** Unwrap the literal shape of a value and resolve local definitions. */
export function literal(root, field) {
  let spec = field || {};
  if (spec.anyOf?.[1]?.$ref === MARKER) spec = spec.anyOf[0];
  return spec.$ref?.startsWith('#/$defs/') ? literal(root, root.$defs?.[spec.$ref.slice(8)]) : spec;
}

/** Find branches still possible when the named discriminator is being edited. */
function matching(spec, value, editing) {
  return spec.oneOf.filter((candidate) => Object.entries(candidate.properties ?? {}).every(([key, child]) =>
    key === editing || !Object.hasOwn(child, 'const') || value?.[key] === undefined || value[key] === child.const));
}

/** Follow the active operation or stage, using the declared discriminator values. */
function branch(root, field, value) {
  const spec = literal(root, field);
  if (field?.anyOf?.[1]?.$ref === MARKER && value && typeof value === 'object'
      && Object.keys(value).some((key) => key.startsWith('$'))) {
    return {};
  }
  if (!spec.oneOf) return spec;
  const matches = matching(spec, value);
  return matches.length === 1 ? matches[0] : {};
}

function property(spec, key) {
  if (Object.hasOwn(spec.properties ?? {}, key)) return spec.properties[key];
  if (spec.type === 'array') return spec.prefixItems?.[Number(key)] ?? spec.items;
  if (typeof spec.additionalProperties === 'object') return spec.additionalProperties;
  return undefined;
}

/** Find the schema and containing branch at a source pointer. */
function at(root, ast, pointer, completeValue = false) {
  const path = parsePointer(pointer);
  let value = documentValue(ast), field = root, container;
  for (const [index, key] of path.entries()) {
    const spec = literal(root, field);
    if (completeValue && index === path.length - 1 && spec.oneOf) {
      const literals = matching(spec, value, key).map((candidate) => property(candidate, key));
      if (literals.length && literals.every((child) => Object.hasOwn(child ?? {}, 'const'))) {
        return {field: {enum: literals.map((child) => child.const)}};
      }
    }
    container = branch(root, field, value);
    field = property(container, key);
    value = value?.[key];
  }
  return {field, container, shape: branch(root, field, value), name: path.at(-1)};
}

function choices(root, field) {
  const spec = literal(root, field);
  if (Object.hasOwn(spec, 'const')) return [spec.const];
  if (spec.enum) return [...spec.enum];
  if (spec.type === 'boolean') return [true, false];
  return spec.anyOf?.flatMap((option) => choices(root, option)) ?? [];
}

function seed(root, field, name, required) {
  if (Object.hasOwn(field, 'default')) return field.default;
  const [first] = choices(root, field);
  if (first !== undefined) return first;
  if (required && field.anyOf?.[1]?.$ref === MARKER) return {$fill: name};
  const spec = literal(root, field);
  return {object: {}, array: [], string: ''}[spec.type];
}

function item(label, from, to, text) {
  const end = from + text.length;
  return {label, edit: {from, to, text, selectFrom: end, selectTo: end}};
}

/** Prepare one local text edit per suggestion. */
export function completions(root, ast, offset) {
  if (!root) return [];
  const context = pointerAt(ast, offset);
  const {from, to} = context.range;
  if (context.position === 'key' || context.afterMember) {
    const {shape} = at(root, ast, context.parentPointer);
    const prefix = context.keyPrefix ?? '';
    return Object.entries(shape.properties ?? {}).flatMap(([name, field]) => {
      if (!name.startsWith(prefix) || context.existingKeys.includes(name)) return [];
      let text = JSON.stringify(name);
      if (!context.hasColon) {
        const value = seed(root, field, name, shape.required?.includes(name));
        text += ': ' + (value === undefined ? '' : JSON.stringify(value));
        if (context.afterMember) text = ', ' + text;
        if (ast.text.slice(to).trimStart().startsWith('"')) text += ', ';
      }
      return [item(name, from, to, text)];
    });
  }
  if (context.position !== 'value') return [];
  const {field, container, name} = at(root, ast, context.pointer, true);
  if (!field) return [];
  const values = choices(root, field);
  if (Object.hasOwn(field, 'default')) values.push(field.default);
  if (!context.node && !values.length && container?.required?.includes(name) && field.anyOf?.[1]?.$ref === MARKER) {
    values.push({$fill: name});
  }
  return [...new Set(values.map((value) => JSON.stringify(value)))]
    .filter((value) => value.startsWith(context.valuePrefix))
    .map((value) => item(value, from, to, value));
}

/** Describe the schema for the token under the mouse. */
export function hoverDetail(root, ast, offset) {
  if (!root) return null;
  const context = pointerAt(ast, offset);
  if (context.pointer == null || context.position === 'between' || offset >= context.range.to) return null;
  const {field, container, name} = at(root, ast, context.pointer);
  if (!field) return null;
  const spec = literal(root, field);
  const type = field[TYPE] ?? spec.type ?? (Object.hasOwn(spec, 'const') ? typeof spec.const : '');
  const description = field.description ?? spec.description ?? (Object.hasOwn(spec, 'const') ? container?.description : '');
  return type || description ? {name, type: Array.isArray(type) ? type.join(' | ') : type, description} : null;
}
