// Copyright (C) 2026 David L. F. Gaden.
// Exact numeric tokens for the authoring forms.

export class ExactNumberError extends Error {}

function preserveNumber(value, source) {
  if (!Number.isFinite(value)) throw new ExactNumberError('Enter a finite number.');
  if (!Number.isInteger(value) || Number.isSafeInteger(value)) return value;
  if (source !== undefined && typeof JSON.rawJSON === 'function') return JSON.rawJSON(source);
  if (source === JSON.stringify(value)) return value;
  throw new ExactNumberError('Use the source editor to keep the exact digits of this number.');
}

function reviveNumber(key, value, context) {
  return typeof value === 'number' ? preserveNumber(value, context?.source) : value;
}

/** Parse form JSON without silently rounding a large integer. */
export function parseExactJSON(text) {
  return JSON.parse(text, reviveNumber);
}

/** Preserve decimal digits while accepting the scalar field's ordinary number syntax. */
export function parseScalar(text) {
  const value = Number(text);
  const decimal = /^([+-]?)(\d+)$/.exec(text.trim());
  const source = decimal && `${decimal[1] === '-' ? '-' : ''}${decimal[2].replace(/^0+(?=\d)/, '')}`;
  return preserveNumber(value, source ?? undefined);
}

/** True for a large number represented by its JSON token. */
export function isExactNumber(value) {
  return JSON.isRawJSON?.(value) ?? false;
}
