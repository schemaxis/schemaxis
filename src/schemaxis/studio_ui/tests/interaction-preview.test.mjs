// Copyright (C) 2026 David L. F. Gaden.
import test from 'node:test';
import assert from 'node:assert/strict';
import {canRefreshSlice} from '../windows/workbench/interaction-preview.mjs';

test('automatic geometry refresh admits only literal Slice origin within the same input and time', () => {
  const input = {version: 'schemaxis/1', times: [0, 1], nodes: [
    {id: 'case', filter: 'openfoam', options: {file: '/test/a.foam'}},
    {id: 'cut', filter: 'slice', inputs: {input: 'case'}, options: {origin: [0.07, 0, 0], normal: 'x+'}},
  ]};
  const moved = structuredClone(input);
  moved.nodes[1].options.origin = [0.12, 0, 0];
  assert.ok(canRefreshSlice(input, moved, 'cut'));
  assert.ok(canRefreshSlice(moved, input, 'cut'));
  assert.equal(canRefreshSlice(input, moved, 'case'), false);
  moved.nodes[0].options.file = '/test/b.foam';
  assert.equal(canRefreshSlice(input, moved, 'cut'), false);
  moved.nodes[0].options.file = '/test/a.foam';
  moved.times = [1, 2];
  assert.equal(canRefreshSlice(input, moved, 'cut'), false);
});
