// Copyright (C) 2026 David L. F. Gaden.
// Make targeted writes to JSON source using the editor's existing AST.

import {parse, nodeAtPointer, rangeOfPointer, formatPointer} from './json-parse.mjs';

function splice(text, from, to, replacement) {
  return text.slice(0, from) + replacement + text.slice(to);
}

function insertItem(text, container, siblings, value) {
  const last = siblings.at(-1);
  const offset = last?.to ?? container.from + 1;
  return splice(text, offset, offset, last ? `, ${value}` : value);
}

/** Write a value, creating absent object parents and appending at the end of an array. */
export function writeSource(text, path, value) {
  const ast = parse(text);
  const pointer = formatPointer(path);
  const range = rangeOfPointer(ast, pointer);
  if (range && value !== undefined) return splice(text, range.from, range.to, JSON.stringify(value));

  const key = path.at(-1);
  const parentPath = path.slice(0, -1);
  const parent = nodeAtPointer(ast, formatPointer(parentPath));
  if (!parent && value !== undefined) return writeSource(text, parentPath, {[key]: value});
  if (parent?.type === 'array' && Number(key) === parent.items.length && value !== undefined) {
    return insertItem(text, parent, parent.items, JSON.stringify(value));
  }
  if (parent?.type !== 'object') throw Error('The source location cannot be edited in a form.');
  if (!range) {
    return value === undefined ? text
      : insertItem(text, parent, parent.members, `${JSON.stringify(key)}: ${JSON.stringify(value)}`);
  }

  const index = parent.members.findIndex((member) => member.key.from === range.keyFrom);
  const previous = parent.members[index - 1];
  const next = parent.members[index + 1];
  if (parent.members.filter((member) => member.key.value === key).length > 1) {
    throw Error('Remove duplicate keys in the source before omitting this value.');
  }
  const from = range.keyFrom;
  const to = range.to;
  if (next) {
    const comma = to + text.slice(to, next.from).indexOf(',');
    return splice(splice(text, comma, comma + 1, ''), from, to, '');
  }
  if (previous) {
    const comma = previous.to + text.slice(previous.to, from).indexOf(',');
    return splice(splice(text, from, to, ''), comma, comma + 1, '');
  }
  return splice(text, from, to, '');
}

/** Reduce the candidate source to one undoable native edit and select its operation. */
export function sourceEdit(before, after, pointer) {
  let from = 0;
  while (from < Math.min(before.length, after.length) && before[from] === after[from]) from += 1;
  let end = before.length;
  let nextEnd = after.length;
  while (from < Math.min(end, nextEnd) && before[end - 1] === after[nextEnd - 1]) {
    end -= 1;
    nextEnd -= 1;
  }
  const selection = rangeOfPointer(parse(after), pointer);
  return {from, to: end, text: after.slice(from, nextEnd),
    selectFrom: selection?.from ?? from, selectTo: selection?.to ?? nextEnd};
}
