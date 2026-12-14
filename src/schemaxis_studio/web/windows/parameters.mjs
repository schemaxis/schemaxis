// Copyright (C) 2026 David L. F. Gaden.
// Parameter overrides of a workflow's declared variables.

import {ExactNumberError, parseExactJSON, parseScalar} from '../lib/exact-json.mjs';

export const VERSION = 'schemaxis.parameters/1';

/** The value typed for a variable: undefined where nothing is typed (the default holds). */
export function override(variable, text) {
  if (variable.type === 'boolean') {
    if (text === '') return undefined;
    if (text !== 'true' && text !== 'false') throw Error(`${variable.name} is a boolean`);
    return text === 'true';
  }
  if (text.trim() === '') return undefined;
  if (variable.type === 'string') return text;
  try {
    return variable.type === 'scalar' ? parseScalar(text) : parseExactJSON(text);
  } catch (error) {
    if (error instanceof ExactNumberError) throw Error(`${variable.name}: ${error.message}`);
    if (!(error instanceof SyntaxError)) throw error;
    throw Error(`${variable.name} takes a JSON value, such as 5, "text" or [1, 2]`);
  }
}

/** The parameters document for the values given, each under its own section. */
export function parametersDocument(values) {
  const document = {version: VERSION};
  for (const {section, name, value} of values) {
    if (value === undefined) continue;
    document[section] = {...document[section], [name]: value};
  }
  return document;
}
