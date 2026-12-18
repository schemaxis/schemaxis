// Copyright (C) 2026 David L. F. Gaden.
import {spatialAction, spatialRequest} from '../spatial/host.mjs';
import {spatialInput, spatialField, readSpatialInput, expressionValue, spatialFieldType, reportSpatialCheck, reportSpatialFault} from '../../editor/spatial-input.mjs';
import {expressionTools, expressionType, loadExpressionCatalogue} from '../../editor/expression-editor.mjs';
// Recursive literal schema forms. Unknown/free JSON remains editable; required
// blanks become durable fill markers rather than plausible invented values.
import {conceptHelp, nativeBinding, correctionHelp, sameExplanation} from './concept-help.mjs';
import {createViewer3d} from '../../viewers/viewer3d.mjs';
import {presentationControl} from './presentation-controls.mjs';
import {subsetChips} from './subset-chips.mjs';
import {editVolume} from '../spatial/volume-editor.mjs';
import {quotedName} from '../spatial/volume-model.mjs';
import {readerSelection} from './reader-selection.mjs';
import {inputBrowser} from './input-browser.mjs';
import {selectLine} from './line-selector.mjs';
import {initialOperation, identityPool, nextIdentity, pipelineChoices} from './authoring-defaults.mjs';
import {dependentNodes} from './pipeline-edit.mjs';
import {referenceControl} from './pipeline-picker.mjs';
import {h, mount} from '../../lib/dom.mjs';
import {openDialog} from '../../shell/dialog.mjs';
import {validate} from '../../editor/schema-validate.mjs';
import {atPointer, replacing} from '../../editor/fill-data.mjs';
import {escapeSegment} from '../../editor/json-pointer.mjs';
import {chooseValue, manageVariables} from '../variables/panel.mjs';
import {GROUPS, scopes, ownerAt, equal, inspectionInput} from '../variables/model.mjs';
import {markers} from '../../editor/insert-fields.mjs';
import {isFill} from '../../editor/fill-data.mjs';
import {multiMode} from './multi-mode.mjs';
import {suggestedName, applyRows} from './element-authoring.mjs';
import {entryName} from './authoring-defaults.mjs';
import {contextTopic, decodePage} from '../help/model.mjs';
import {renderPage} from '../help/render.mjs';

export function resolve(spec, definitions) {
  if (!spec?.$ref) return spec || {};
  const key = spec.$ref.replace('#/$defs/', '').replaceAll('~1', '/').replaceAll('~0', '~');
  const result = {...definitions[key], ...Object.fromEntries(Object.entries(spec).filter(([key]) => key !== '$ref'))};
  if (!spec['x-studio-guide']?.explanation && definitions[key]?.['x-studio-guide']?.explanation) {
    result['x-studio-guide'] = definitions[key]['x-studio-guide'];
  }
  return result;
}
export function marker(spec, label) {
  let type = spec.enum ? 'enum' : spatialFieldType(spec) || (['string', 'boolean'].includes(spec.type) ? spec.type : 'json');
  if (type === 'string') {
    if (/\.(id|name)$/.test(label)) type = 'id';
    else if (label.includes('.inputs.') || /\.(node|source|geometry)(\[\d+\])?$/.test(label)) type = 'nodeRef';
    else if (/\.(file|FileName|FileNames|Filename)(\[\d+\])?$/.test(label)) type = 'path';
  }
  return {$fill: label.replace(/[^A-Za-z0-9_-]/g, '_'), label, type, required: true,
    ...(spec.enum ? {values: spec.enum} : {}),
    ...(Object.hasOwn(spec, 'default') ? {default: spec.default} : {}),
    ...Object.fromEntries(['minimum', 'maximum', 'minLength', 'maxLength', 'pattern'].filter(key => Object.hasOwn(spec, key))
      .map(key => [key, spec[key]]))};
}
export function requiredTemplate(raw, definitions, label = 'value') {
  const spec = resolve(raw, definitions);
  if (Object.hasOwn(spec, 'const')) return spec.const;
  if (spec.enum?.length === 1) return spec.enum[0];
  const branches = spec.oneOf || spec.anyOf;
  if (branches) return requiredTemplate(branches[0], definitions, label);
  if (spec.type === 'object' && spec.properties) return Object.fromEntries(
    Object.entries(spec.properties).filter(([key, value]) => spec.required?.includes(key) || Object.hasOwn(value, 'const'))
      .map(([key, value]) => [key, requiredTemplate(value, definitions, `${label}.${key}`)]));
  return marker(spec, label);
}

function control(raw, definitions, label, documentValue, seed, depth = 0, ctx = null, path = '') {
  // Preserve authored links and placeholders even when their literal schema is
  // an object/union. Opening a guided form must never flatten a runtime value.
  if ((expressionValue(seed) || isFill(seed)) && !spatialField(resolve(raw, definitions))) {
    let nested;
    const slot = h('div');
    const input = h('textarea', {class: 'input mono', 'aria-label': `${label} linked value`, value: JSON.stringify(seed)});
    const element = h('div', {class: 'operation-field'}, h('strong', {}, label.split('.').at(-1)),
      h('p', {class: 'wb-help'}, 'Linked value or placeholder · preserved until explicitly changed.'), input,
      h('button', {class: 'button small', type: 'button', onClick: () => {
        nested = control(raw, definitions, label, documentValue, undefined, depth, ctx, path);
        input.hidden = true; mount(slot, nested.element);
      }}, 'Replace using controls'), slot);
    return {element, read: () => nested ? nested.read() : JSON.parse(input.value)};
  }
  const result = literalControl(raw, definitions, label, documentValue, seed, depth, ctx, path);
  const spec = resolve(raw, definitions);
  if (!ctx?.pickValue || !path || Object.hasOwn(spec, 'const') || /\/(id|filter|version)$/.test(path)
      || !(spatialField(spec) || spec['x-studio-control']?.kind === 'camera' || spec.oneOf || spec.anyOf || ['string', 'number', 'integer', 'boolean', 'array'].includes(spec.type))) return result;
  let override;
  const status = h('code', {class: 'variables-preview', hidden: true});
  const reset = h('button', {type: 'button', class: 'button small', hidden: true, onClick: () => {
    override = undefined; status.hidden = reset.hidden = true;
  }}, 'Use typed value');
  result.element.append(h('button', {type: 'button', class: 'button small', 'aria-label': `Value or expression for ${label}`,
    onClick: () => ctx.call(async () => {
      const value = await ctx.pickValue(path);
      if (!value) return;
      override = value.value; status.textContent = JSON.stringify(override); status.hidden = reset.hidden = false;
    })}, spec['x-studio-control']?.kind === 'frame' ? 'Choose Spatial box or expression…' : 'Value or expression…'), status, reset);
  return {...result, read: () => override === undefined ? result.read() : override};
}

function literalControl(raw, definitions, label, documentValue, seed, depth = 0, ctx = null, path = '') {
  const spec = resolve(raw, definitions);
  const constraints = [];
  if (spec.type) constraints.push(`Value type: ${[].concat(spec.type).join(' or ')}.`);
  if (spec.enum) constraints.push(`Allowed values: ${spec.enum.map(value => JSON.stringify(value)).join(', ')}.`);
  if (Object.hasOwn(spec, 'default')) constraints.push(`Default when omitted: ${JSON.stringify(spec.default)}.`);
  for (const [key, wording] of [['minimum', 'At least'], ['maximum', 'At most'],
    ['exclusiveMinimum', 'Greater than'], ['exclusiveMaximum', 'Less than'],
    ['minItems', 'Minimum number of items:'], ['maxItems', 'Maximum number of items:'],
    ['minLength', 'Minimum text length:'], ['maxLength', 'Maximum text length:']]) {
    if (Object.hasOwn(spec, key)) constraints.push(`${wording} ${spec[key]}.`);
  }
  if (spec.pattern) constraints.push(`Text must match ${spec.pattern}.`);
  const help = h('div', {class: 'operation-field-help', hidden: true},
    conceptHelp(spec['x-studio-guide'], label, ctx, {shown: spec.description}),
    h('details', {}, h('summary', {}, 'Schema details'), constraints.map(text => h('p', {}, text)),
      h('pre', {}, JSON.stringify(spec, null, 2))));
  const body = h('div', {class: 'operation-control'});
  const element = h('div', {class: 'operation-field'}, h('div', {class: 'operation-field-label'},
    h('strong', {}, spec.title || label.split('.').at(-1)), h('button', {class: 'button quiet small', type: 'button',
      'aria-label': `Help for ${label}`, onClick: () => { help.hidden = !help.hidden; element.classList.toggle('help-open', !help.hidden); }}, '?'),
    ctx?.feedbackAt !== path ? correctionHelp(spec['x-studio-guide'], label, ctx, {path, provider: ctx?.guidanceProvider}) : null), spec['x-studio-control']?.kind === 'data-field' ? null : nativeBinding(spec['x-studio-guide']), spec.description && spec['x-studio-guide']?.status !== 'pending' ? h('p', {class: 'operation-field-description'}, spec.description) : null, help, body);
  if (Object.hasOwn(spec, 'const') || spec.enum?.length === 1) {
    const value = Object.hasOwn(spec, 'const') ? spec.const : spec.enum[0];
    body.append(h('code', {}, JSON.stringify(value)));
    return {element, read: () => value};
  }
  let initial = seed === undefined ? spec.default : seed;
  if (label.endsWith('.id') && spec.type === 'string' && initial === undefined && ctx?.usedNames) {
    initial = nextIdentity(label.split('.').at(-2).replace(/\[\d+\]/g, '') || 'item', ctx.usedNames);
  }
  if (label.endsWith('.id') && spec.type === 'string') {
    element.querySelector('strong').textContent = 'Name';
    const description = element.querySelector('.operation-field-description');
    const note = ctx?.existing ? 'Existing Name. If you rename it, update any references to it as well.'
      : 'Assigned automatically. Rename it if useful.';
    if (description) description.textContent = note;
    else element.insertBefore(h('p', {class: 'operation-field-description'}, note), help);
  }
  const presentation = presentationControl({spec, definitions, label, documentValue, initial, ctx, path,
    render: (schema, title, value, context = ctx, pointer = path) => control(schema, definitions, title, documentValue, value, depth + 1, context, pointer)});
  if (presentation) {
    element.classList.add('operation-presentation-' + spec['x-studio-control'].kind);
    if (spec['x-studio-control'].kind === 'sections') {
      element.querySelector('.operation-field-label').hidden = true;
      element.querySelector('.operation-field-description')?.remove();
    }
    body.append(presentation.element); return {element, read: presentation.read};
  }
  if (spec['x-studio-reference']?.multiple && !JSON.stringify(spec).includes('"port"')) {
    const picker = subsetChips({label, initial: Array.isArray(initial) ? initial : [],
      choices: pipelineChoices(ctx?.inputChoices ?? documentValue, spec['x-studio-reference'].kind, ctx?.operationKinds).map(node => ({id: node.id, label: `${node.id} · ${node.filter || 'Object'}`}))});
    body.append(picker.element); return {element, read: picker.read};
  }
  if (spec['x-studio-control']?.kind === 'reader-selection') {
    const picker = readerSelection({initial, label, field: spec['x-studio-control'].field, inspect: live => ctx.inspectReader(live),
      names: ctx.caseNames, fallback: spec.default});
    body.append(picker.element); return {element, read: picker.read};
  }
  if (spec['x-studio-reference']) {
    const reference = spec['x-studio-reference'];
    const target = referenceControl({documentValue: ctx?.inputChoices ?? documentValue, reference, initial, label, kinds: ctx?.operationKinds,
      allowPort: JSON.stringify(spec).includes('"port"') || JSON.stringify(spec).includes('dataReference'),
      onChange: () => ctx?.inputListeners?.forEach(listener => listener())});
    if (reference.port) ctx?.inputReaders?.set(reference.port, target.read);
    body.append(target.element);
    return {element, read: () => target.read() ?? marker(spec, label)};
  }
  if (spec['x-studio-control']?.kind === 'blocks') {
    const getInput = () => ctx?.inputReaders?.get(spec['x-studio-control'].input)?.();
    const inspect = async () => {
      const reference = getInput();
      if (!reference || !ctx?.inspectNode) throw Error('Choose the pipeline input first.');
      const result = await ctx.inspectNode(reference, true);
      const blocks = (result.assemblies?.Hierarchy || []).filter(block => block.depth > 0);
      const parents = new Set(blocks.map(block => block.parent));
      const data = {available: true, regions: blocks.filter(block => !parents.has(block.selector)).map(block => block.label),
        scope: `Blocks reported by the application for ${typeof reference === 'string' ? reference : reference.node}.`};
      ctx.blockChoices?.set(reference, data);
      return data;
    };
    // Case-header hints stay available in every instance; native choices are
    // shared only by controls selecting the same pipeline input.
    const names = ctx?.blockChoices ? {
      get: () => ctx.blockChoices.get(getInput()) || ctx.caseNames?.get() || null,
      subscribe: listener => {
        const update = () => listener(names.get());
        const unsubscribe = ctx.caseNames?.subscribe(update);
        const unwatch = ctx.blockChoices.subscribe(reference => {
          if (JSON.stringify(reference) === JSON.stringify(getInput())) update();
        });
        return () => { unsubscribe?.(); unwatch(); };
      },
      load: async live => {
        const data = ctx.caseNames ? await ctx.caseNames.load(live) : await inspect();
        return ctx.blockChoices.get(getInput()) || data;
      },
    } : ctx?.caseNames;
    const picker = readerSelection({initial: isFill(initial) ? undefined : initial, label, field: 'regions', blocks: true, names,
      compact: Boolean(ctx?.draftSelection),
      required: () => ctx?.draftSelection ? [] : marker(spec, label), inspect});
    let inputIdentity = JSON.stringify(getInput());
    ctx?.inputListeners?.push(() => {
      const next = JSON.stringify(getInput());
      if (next !== inputIdentity) { inputIdentity = next; picker.invalidate(ctx.blockChoices?.get(getInput())); }
    });
    body.append(picker.element); return {element, read: picker.read};
  }
  const branches = spec.oneOf || spec.anyOf;
  if (branches && depth < 12) {
    const choice = h('select', {class: 'input', 'aria-label': `${label} value kind`}, branches.map((branch, index) => {
      const value = resolve(branch, definitions);
      return h('option', {value: String(index)}, value.title || value.properties?.type?.const || value.properties?.type?.enum?.join(', ')
        || value.properties?.writer?.const || value.properties?.filter?.const || value.type || (value.enum ? 'Listed value' : `Alternative ${index + 1}`));
    }));
    const index = initial === undefined ? 0 : branches.findIndex((branch) => !validate(
      {...resolve(branch, definitions), $defs: definitions}, initial).length);
    choice.value = String(Math.max(0, index));
    const slot = h('div', {}); let nested;
    const refresh = () => {
      nested = control(branches[Number(choice.value)], definitions, label, documentValue, initial, depth + 1,
        spec['x-studio-guide'] ? {...ctx, feedbackAt: path} : ctx, path);
      mount(slot, nested.element);
    };
    choice.addEventListener('change', refresh); refresh(); body.append(choice, slot);
    return {element, read: () => nested.read()};
  }
  if (spatialField(spec)) {
    const input = spatialInput({label, value: isFill(initial) ? undefined : initial, 'data-spatial-path': path});
    body.append(ctx?.expressionCatalogue ? expressionTools({input: input.element, label,
      expected: expressionType(spec), catalogue: ctx.expressionCatalogue}) : input.element);
    return {element, read: () => input.element.value === '' ? marker(spec, label) : input.read()};
  }
  if (spec.type === 'object' && spec.properties && depth < 12) {
    if (/\.(inputs|options)$/.test(label)) {
      element.querySelector('.operation-field-description')?.remove();
      element.querySelector('.operation-field-label').hidden = true;
    }
    const controls = Object.entries(spec.properties).map(([key, value]) => {
      const required = spec.required?.includes(key) || Object.hasOwn(value, 'const');
      const enabled = h('input', {type: 'checkbox', checked: required || Object.hasOwn(initial || {}, key)
        || ['reader-selection', 'blocks', 'line'].includes(resolve(value, definitions)['x-studio-control']?.kind),
        disabled: required, 'aria-label': `Include ${label}.${key}`});
      const fieldLabel = `${label}.${key}`, fieldPath = `${path}/${escapeSegment(key)}`;
      const fieldSchema = resolve(value, definitions);
      const correction = required ? null : correctionHelp(fieldSchema['x-studio-guide'], fieldLabel, ctx,
        {path: fieldPath, provider: ctx?.guidanceProvider});
      const nested = control(value, definitions, fieldLabel, documentValue, initial?.[key], depth + 1,
        correction ? {...ctx, feedbackAt: fieldPath} : ctx, fieldPath);
      nested.element.hidden = !enabled.checked;
      enabled.addEventListener('change', () => { nested.element.hidden = !enabled.checked; });
      return {key, enabled, nested, row: h('div', {class: 'operation-option'},
        required ? null : h('div', {class: 'operation-field-label'},
          h('label', {}, enabled, ` Include ${fieldSchema.title || key}${Object.hasOwn(fieldSchema, 'default')
            ? ` (default: ${JSON.stringify(fieldSchema.default)})` : ''}`), correction), nested.element)};
    });
    if (depth === 0) {
      element.querySelector('.operation-field-label').hidden = true;
      for (const row of controls) {
        if (row.key === 'filter' && Object.hasOwn(spec.properties.filter, 'const')) row.row.hidden = true;
        if ((row.key === 'id' || (row.key === 'name' && initial?.name)) && initial?.[row.key]) {
          row.row.classList.add('operation-identity');
        }
      }
    }
    const identity = controls.filter(({enabled, key}) => enabled.disabled && ['id', 'name'].includes(key));
    body.append(...(depth === 0 ? identity : []).map(({row}) => row));
    body.append(...controls.filter(({enabled, key}) => enabled.disabled && key !== 'id' && key !== 'name').map(({row}) => row));
    body.append(...(depth === 0 ? [] : identity).map(({row}) => row));
    const optional = controls.filter(({enabled}) => !enabled.disabled);
    if (optional.length) body.append(h('details', {class: 'operation-optional',
      open: optional.some(({nested}) => nested.element.querySelector('.reader-selection'))},
      h('summary', {}, `Optional settings (${optional.length})`), optional.map(({row}) => row)));
    const widget = spec['x-studio-control'];
    if (widget?.kind === 'line') body.prepend(h('button', {class: 'button small', type: 'button', onClick: async () => {
      const start = controls.find(row => row.key === widget.start), end = controls.find(row => row.key === widget.end);
      const read = row => { try { return row.nested.read(); } catch { return undefined; } };
      const selected = await selectLine({start: read(start), end: read(end), getContext: ctx?.getSpatialContext});
      if (!selected || !body.isConnected) return;
      for (const [row, value] of [[start, selected.start], [end, selected.end]]) {
        const next = control(spec.properties[row.key], definitions, `${label}.${row.key}`, documentValue, value, depth + 1, ctx, `${path}/${escapeSegment(row.key)}`);
        row.nested.element.replaceWith(next.element); row.nested = next; row.enabled.checked = true;
      }
    }}, 'Place line endpoints…'));
    return {element, read: () => Object.fromEntries(controls.filter(({enabled}) => enabled.checked)
      .map(({key, nested}) => [key, nested.read()]).filter(([, value]) => value !== undefined))};
  }
  if (spec.type === 'array' && spec.items && depth < 12) {
    const rows = []; const list = h('div', {});
    const add = (seed) => {
      const nested = control(spec.items, definitions, `${label}[${rows.length}]`, documentValue, seed, depth + 1, ctx, `${path}/${rows.length}`);
      const row = {nested}; rows.push(row);
      const element = h('div', {class: 'operation-array-item'}, nested.element,
        h('button', {class: 'button quiet small', type: 'button', onClick: () => {
          // Rebuild survivors with their current index so value/expression
          // pickers cannot bind to a removed row's destination.
          try {
            const retained = rows.filter(item => item !== row).map(item => item.nested.read());
            rows.length = 0; mount(list); retained.forEach(add);
          } catch (fault) { ctx?.notify?.error?.(fault.message); }
        }}, spec['x-studio-item-label'] ? `Remove ${spec['x-studio-item-label']}` : 'Remove'));
      list.append(element);
    };
    if (Array.isArray(initial)) initial.forEach(add);
    else for (let i = 0; i < (spec.minItems || 0); i++) add();
    body.append(list, h('button', {class: 'button small', type: 'button', onClick: () => add()}, spec['x-studio-item-label'] ? `Add ${spec['x-studio-item-label']}` : `Add ${label} item`));
    return {element, read: () => rows.map(({nested}) => nested.read())};
  }
  if (spec.enum || spec.type === 'boolean') {
    const values = spec.enum || [true, false];
    const input = h('select', {class: 'input', 'aria-label': label}, h('option', {value: ''}, 'Fill later…'),
      values.map((value, index) => h('option', {value: String(index)}, JSON.stringify(value))));
    input.value = initial === undefined ? '' : String(values.findIndex((value) => JSON.stringify(value) === JSON.stringify(initial)));
    body.append(input);
    return {element, read: () => input.value === '' ? marker(spec, label) : values[Number(input.value)]};
  }
  const text = spec.type === 'string';
  const numeric = ['number', 'integer'].includes(spec.type);
  const input = h(text || numeric ? 'input' : 'textarea', {class: 'input', 'aria-label': label,
    ...(numeric ? {type: 'number', step: spec.type === 'integer' ? '1' : 'any'} : {}),
    value: initial === undefined ? '' : text ? initial : JSON.stringify(initial),
    placeholder: text ? 'Fill later or enter text' : numeric ? 'Fill later or enter a number' : 'JSON value (or fill later)'});
  // Reference suggestions retain arbitrary authored IDs and explicit port objects.
  if (text && (label.includes('.inputs.') || /\.(node|geometry|source)$/.test(label))) {
    const id = 'operation-refs-' + Math.random().toString(36).slice(2);
    input.setAttribute('list', id);
    body.append(h('datalist', {id}, (documentValue?.nodes || []).map((node) => h('option', {value: node.id}))));
  }
  body.append(input);
  if (text && spec['x-studio-file'] && ctx) {
    body.append(inputBrowser(ctx, input, label, spec['x-studio-file'].extensions));
  }
  return {element, read: () => input.value === '' ? marker(spec, label)
    : text ? input.value : JSON.parse(input.value)};
}

export async function configureOperation(ctx, item, definitions, getDocument, getSpatialContext, options = {}) {
  const documentValue = structuredClone(getDocument());
  const base = options.variableSnapshot?.base || '';
  const originalRoot = options.variableSnapshot?.root || documentValue;
  let stagedRoot = structuredClone(originalRoot);
  const localDocument = () => atPointer(stagedRoot, base);
  // The picker stages metadata in any scope; the synthetic operation only exists
  // for destination-schema checking until the Add form is committed.
  const copyMetadata = root => {
    for (const scope of scopes(stagedRoot)) {
      const source = atPointer(root, scope.base), target = atPointer(stagedRoot, scope.base);
      for (const key of [...GROUPS, 'sweeps']) {
        if (Object.hasOwn(source, key)) target[key] = structuredClone(source[key]);
        else delete target[key];
      }
    }
    if (Object.hasOwn(root, 'parameters')) stagedRoot.parameters = structuredClone(root.parameters);
  };
  const existing = options.existing || null;
  const guidanceProvider = ctx.store.get().adaptors.find(adaptor => adaptor.routes.includes(documentValue?.version))?.id;
  const seed = existing ? structuredClone(existing.value) : initialOperation(item, documentValue, options.selected, options.operationKinds);
  const withNode = node => existing ? replacing(documentValue, existing.pointer, node)
    : {...documentValue, nodes: [...(documentValue.nodes || []), node]};
  let caseData = null;
  const nameListeners = new Set();
  const blockSnapshots = new Map(), blockListeners = new Set();
  const blockChoices = options.blockChoices || {
    get: reference => blockSnapshots.get(JSON.stringify(reference)),
    set(reference, data) {
      blockSnapshots.set(JSON.stringify(reference), data);
      blockListeners.forEach(listener => listener(reference));
    },
    subscribe(listener) { blockListeners.add(listener); return () => blockListeners.delete(listener); },
  };
  const blocked = /^\/nodes\/\d+$/.test(existing?.pointer) ? dependentNodes(documentValue, existing.value.id) : null;
  const inputChoices = blocked ? {...documentValue, nodes: documentValue.nodes.filter(node => !blocked.has(node?.id))} : documentValue;
  ctx = {...ctx, inputChoices, guidanceProvider, getSpatialContext, operationKinds: options.operationKinds, existing: Boolean(existing),
    expressionCatalogue: () => loadExpressionCatalogue(ctx.api, stagedRoot, base),
    usedNames: identityPool(documentValue), visibilityListeners: new Set(), inputReaders: new Map(), inputListeners: [], blockChoices};
  const reader = Boolean(item.schema['x-studio-prepare']);
  const shared = reader ? null : options.caseData || null;
  if (reader || shared) ctx.caseNames = {
    get: () => caseData || shared?.get() || null,
    subscribe: listener => { nameListeners.add(listener); return () => nameListeners.delete(listener); },
    load: async live => {
      caseData = reader ? await ctx.inspectReader(live) : await shared.load(live);
      if (!caseData) throw Error('No names could be read. Add an OpenFOAM reader with its case file first.');
      nameListeners.forEach(listener => listener(caseData));
      return caseData;
    }};
  const expert = ctx.setting?.('help.expert') === true;
  ctx.pickValue = async path => {
    const value = form.read(), at = existing ? existing.pointer : fillPath(item.at);
    if (at.includes('{')) throw Error('Choose the target scene or input first.');
    const parent = at.slice(0, at.lastIndexOf('/'));
    const pointer = at.endsWith('/-') ? `${parent}/${(atPointer(localDocument(), parent) || []).length}` : at;
    let root = structuredClone(localDocument());
    if (at.endsWith('/-')) root = replacing(root, parent, [...(atPointer(root, parent) || []), value]);
    else root = replacing(root, pointer, value);
    root = replacing(stagedRoot, base, root);
    const chosen = await chooseValue(ctx, {root, pointer: base + pointer + path});
    if (chosen) {
      copyMetadata(chosen.document);
    }
    return chosen;
  };
  ctx.createVolume = async () => {
    const result = await editVolume(ctx, {root: stagedRoot, base});
    if (!result) return null;
    copyMetadata(result.root);
    return {$expr: `${result.group}.${quotedName(result.name)}`};
  };
  ctx.sceneVisible = pointer => {
    try { const visible = atPointer(form.read(), (pointer || '') + '/visible'); if (visible) return visible; }
    catch { /* The form is still being constructed, or has an unfinished field. */ }
    const target = (existing?.pointer || fillPath(item.at)).split('/appearances')[0].split('/visible')[0];
    return atPointer(documentValue, target + (pointer || '') + '/visible') || {};
  };
  if (seed?.id) ctx.usedNames.add(seed.id);
  ctx.inspectReader = async live => {
    const node = form.read();
    const provider = ctx.store.get().adaptors.find(a => a.routes.includes(documentValue.version))?.id;
    const input = inspectionInput(stagedRoot, withNode(node), base);
    if (!live) return ctx.api.post('/api/peek-input', {provider, input, node: node.id});
    if (ctx.canAuthor && !ctx.canAuthor()) throw Error('This input is read-only.');
    const request = await ctx.api.post('/api/inspect-input', {provider, input, node: node.id, prepare: true});
    return (await ctx.api.waitForJob(request.job)).result;
  };
  let inspection = Promise.resolve(); const cache = new Map();
  ctx.inspectNode = async (reference, refresh = false) => {
    const node = typeof reference === 'string' ? reference : reference.node, port = reference.port || 0;
    const key = JSON.stringify([node, port]);
    if (JSON.stringify(getDocument()) !== JSON.stringify(documentValue)) throw Error('The pipeline changed. Reopen this form to inspect the current input.');
    if (refresh) cache.delete(key);
    if (!cache.has(key)) {
      const result = inspection.catch(() => {}).then(async () => {
        if (ctx.canAuthor && !ctx.canAuthor()) throw Error('This input is read-only.');
        const provider = ctx.store.get().adaptors.find(adaptor => adaptor.routes.includes(documentValue?.version))?.id;
        const request = await ctx.api.post('/api/inspect-input', {provider, input: inspectionInput(stagedRoot, documentValue, base), node, port});
        return (await ctx.api.waitForJob(request.job)).result;
      });
      inspection = result; cache.set(key, result); result.catch(() => cache.delete(key));
    }
    return cache.get(key);
  };
  let form;
  const targets = h('div', {}); const selections = {};
  const error = h('p', {role: 'alert', class: 'operation-error'});
  let preparing = false;
  const fillPath = (path) => path.replace(/\{([^}]+)\}/g, (_, key) => selections[key] === undefined ? '{' + key + '}' : String(selections[key]).replaceAll('~', '~0').replaceAll('/', '~1'));
  const selectors = [];
  const refresh = (start = 0) => {
    for (let i = start; i < selectors.length; i++) {
      const {target, select} = selectors[i];
      let values = atPointer(documentValue, fillPath(target.collection)) || [];
      if (target.kind) values = values.filter(node => pipelineChoices(documentValue, target.kind, ctx.operationKinds).includes(node));
      mount(select, values.map((value, index) => h('option', {value: target.identity ? value.id : String(index)}, value.id || String(index))));
      selections[target.name] = select.value;
    }
  };
  for (const target of item.targets || []) {
    const select = h('select', {class: 'input', 'aria-label': target.label});
    const index = selectors.length;
    select.addEventListener('change', () => {
      selections[target.name] = select.value; refresh(index + 1);
      if (item.editTarget && form) {
        const next = makeForm(); form.element.replaceWith(next.element); form = next;
      }
    });
    selectors.push({target, select}); targets.append(h('label', {}, target.label, select));
  }
  refresh();
  const makeForm = () => control(item.schema, definitions, item.operation || item.title, documentValue,
    item.editTarget ? existing?.value ?? atPointer(documentValue, fillPath(item.at)) ?? {} : existing || Object.keys(seed).length ? seed : undefined,
    0, {...ctx, ...(item.editTarget ? {appearanceNode: existing?.pointer.split('/').at(-1).replaceAll('~1','/').replaceAll('~0','~') || selections.node} : {})});
  form = makeForm();
  const referenceBody = h('div', {class: 'operation-reference'});
  const reference = item.operation ? h('details', {class: 'operation-about'}, h('summary', {}, '? Operation reference'), referenceBody) : null;
  let referenceLoaded = false, referenceId;
  async function showReference(id) {
    referenceBody.textContent = 'Loading operation reference…';
    try {
      const page = await decodePage(await ctx.api.get(`/help/${id}.json`));
      if (reference?.isConnected) mount(referenceBody, renderPage(page, (target) => showReference(target.id), ctx.notify,
        {omitParagraphs: id === referenceId ? [item.description, item.guidance?.explanation] : []}));
    } catch (fault) { referenceBody.textContent = fault.message; }
  }
  reference?.addEventListener('toggle', async () => {
    if (!reference.open || referenceLoaded) return;
    referenceLoaded = true;
    const provider = ctx.store.get().adaptors.find((a) => a.routes.includes(documentValue?.version))?.id;
    try {
      const index = await ctx.api.get('/help/index.json');
      const topic = contextTopic(index, {provider, operation: item.operation});
      referenceId = topic?.id;
      await showReference(topic?.id || index.home);
    } catch (fault) { referenceBody.textContent = fault.message; referenceLoaded = false; }
  });
  const required = () => {
    const value = requiredTemplate(item.schema, definitions, item.operation || item.title);
    if (!Object.keys(seed).length) return value;
    return {...value, ...seed, ...(seed.inputs ? {inputs: {...value.inputs, ...seed.inputs}} : {})};
  };
  // The node's own description repeats the operation explanation shown above it.
  for (const paragraph of form.element.querySelectorAll('.operation-field-description')) {
    if (sameExplanation(paragraph.textContent, item.description)) { paragraph.remove(); break; }
  }
  let previewViewer;
  const previewHost = h('div', {class: 'reader-preview-3d', hidden: true});
  const previewState = h('p', {class: 'wb-help', role: 'status'});
  const describeNames = data => !data ? (reader ? 'Choose the file, then press Load names to pick regions and arrays from a list.'
    : 'Press Load names to list the regions and arrays of the case in this pipeline.')
    : data.available === false ? data.reason || data.message || 'No names could be read from this case.'
      : [`${data.regions?.length || 0} regions`, `${data.cellArrays?.length || 0} cell arrays`,
        `${data.availableTimes?.length || 0} times`, data.caseType].filter(Boolean).join(' · ');
  const loadNames = live => ctx.call(async () => {
    previewState.textContent = live ? 'Asking the application…' : 'Reading case headers…';
    try { await ctx.caseNames.load(live); }
    catch (fault) { previewState.textContent = fault.message; }
  });
  const caseTools = ctx.caseNames ? h('div', {class: 'operation-case-tools', role: 'toolbar', 'aria-label': 'Case data'},
      h('button', {class: 'button small', type: 'button', dataset: {action: 'load-case'},
        title: 'Read the case headers for region, array and time names. No mesh is loaded.',
        onClick: () => loadNames(false)}, 'Load names'),
      reader ? h('button', {class: 'button small', type: 'button', title: 'Load this reader in the application and show its geometry.',
        onClick: () => ctx.call(async () => {
          previewState.textContent = 'Loading selected reader data…';
          try {
            if (ctx.canAuthor && !ctx.canAuthor()) throw Error('This input is read-only.');
            const node = form.read(), input = inspectionInput(stagedRoot, withNode(node), base);
            const provider = ctx.store.get().adaptors.find(a => a.routes.includes(documentValue.version))?.id;
            const request = await ctx.api.post('/api/inspect-input', {provider, input, node: node.id, geometry: true});
            const result = (await ctx.api.waitForJob(request.job)).result;
            if (!previewHost.isConnected) return;
            previewState.textContent = result.scope;
            if (result.geometry) { previewHost.hidden = false; previewViewer ||= createViewer3d(previewHost); await previewViewer.load(result.geometry); }
          } catch (fault) { previewState.textContent = fault.message; }
        })}, 'Live data preview') : null) : null;
  const readerPreview = ctx.caseNames ? h('div', {class: 'reader-preview'}, previewState, previewHost) : null;
  ctx.caseNames?.subscribe(data => { previewState.textContent = describeNames(data); });
  previewState.textContent = describeNames(ctx.caseNames?.get() || null);
  const root = item.operation || item.title;
  const nameInput = form.element.querySelector(`[aria-label="${CSS.escape(root + '.id')}"]`);
  const fileInput = form.element.querySelector(`[aria-label="${CSS.escape(root + '.options.file')}"]`);
  let assigned = nameInput?.value;
  let userNamed = options.userNamed ?? Boolean(existing);
  if (options.lockName && nameInput) {
    nameInput.readOnly = true;
    const note = 'Saved instance Names are fixed in multi-mode to preserve their identity and any references.';
    nameInput.title = note;
    nameInput.closest('.operation-field').querySelector('.operation-field-description').textContent = note;
  }
  nameInput?.addEventListener('input', () => { userNamed = true; });
  const suggest = () => {
    if (userNamed || !nameInput) return;
    try {
      ctx.usedNames.delete(assigned);
      const next = suggestedName(item, form.read(), ctx.usedNames)
        || (item.authoring?.naming && !ctx.usedNames.has(seed.id) ? seed.id : null);
      if (next) nameInput.value = assigned = next;
      ctx.usedNames.add(assigned);
    } catch { /* Keep the previous suggestion while a field is incomplete. */ }
  };
  for (const event of ['input', 'change', 'click']) form.element.addEventListener(event, suggest);
  suggest();
  const fileChanged = () => {
    if (ctx.caseNames && fileInput.value.trim()) ctx.caseNames.load(false).catch(() => {});
    if (userNamed || !nameInput) return;
    ctx.usedNames.delete(assigned);
    const next = entryName(fileInput.value, ctx.usedNames);
    if (next) nameInput.value = assigned = next;
    ctx.usedNames.add(assigned);
  };
  fileInput?.addEventListener('change', fileChanged);
  if (existing && ctx.caseNames && fileInput?.value.trim()) ctx.caseNames.load(false).catch(() => {});

  // Final values: everything Settings left as a placeholder, answered in place.
  const answers = new Map();
  const answered = value => {
    if (Array.isArray(value)) return value.map(answered);
    if (isFill(value)) return answers.has(value.$fill) ? structuredClone(answers.get(value.$fill)) : value;
    if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).map(([key, child]) => [key, answered(child)]));
    return value;
  };
  const pending = () => {
    const seen = new Set();
    return markers(multi?.active ? multi.draft() : form.read()).filter(({marker}) => !seen.has(marker.$fill) && seen.add(marker.$fill));
  };
  const finalBody = h('div', {class: 'operation-final'});
  const finalField = ({pointer, marker: field}) => {
    const current = answers.get(field.$fill);
    const choices = field.type === 'enum' ? field.values : field.type === 'boolean' ? [true, false]
      : field.type === 'nodeRef' ? (documentValue.nodes || []).map(node => node?.id).filter(id => typeof id === 'string') : null;
    const numeric = ['number', 'integer'].includes(field.type);
    const state = h('small', {class: 'operation-error'});
    const names = !choices && !numeric && field.type !== 'json' && caseData?.available !== false
      ? [...(caseData?.cellArrays || []), ...(caseData?.regions || [])] : [];
    const list = names.length ? h('datalist', {id: 'final-names-' + Math.random().toString(36).slice(2)},
      names.map(name => h('option', {value: name}))) : null;
    const input = choices ? h('select', {class: 'input', 'aria-label': field.label || field.$fill},
      h('option', {value: ''}, 'Fill later…'), choices.map((choice, index) => h('option', {value: String(index),
        selected: JSON.stringify(choice) === JSON.stringify(current)}, typeof choice === 'string' ? choice : JSON.stringify(choice))))
      : spatialField(field) ? spatialInput({label: field.label || field.$fill, value: current, 'data-spatial-path': pointer}).element
      : h(field.type === 'json' ? 'textarea' : 'input', {class: ['input', field.type === 'json' && 'mono'], 'aria-label': field.label || field.$fill,
        ...(numeric ? {type: 'text'} : {}), ...(list ? {list: list.id} : {}),
        value: current === undefined ? '' : field.type === 'json' ? JSON.stringify(current) : String(current),
        placeholder: field.type === 'json' ? 'A JSON value, or leave to fill later' : 'Leave empty to fill later'});
    const update = () => {
      state.textContent = '';
      if (input.value === '') { answers.delete(field.$fill); return; }
      try {
        answers.set(field.$fill, choices ? choices[Number(input.value)] : spatialField(field) ? readSpatialInput(input.value)
          : field.type === 'json' ? JSON.parse(input.value) : input.value);
      } catch { answers.delete(field.$fill); state.textContent = 'Not a complete JSON value yet.'; }
    };
    input.addEventListener('input', update);
    input.addEventListener('change', update);
    const control = !choices && spatialField(field) ? expressionTools({input, label: field.label || field.$fill,
      expected: expressionType(field), catalogue: ctx.expressionCatalogue}) : input;
    return h('div', {class: 'operation-final-field'}, h('strong', {}, field.label || field.$fill),
      h('small', {class: 'wb-help mono'}, pointer), control, list,
      field.type === 'path' ? inputBrowser(ctx, input, field.label || field.$fill) : null, state);
  };
  const multiPolicy = item.authoring?.multiMode;
  const multi = multiPolicy && item.at === '/nodes/-' && !options.disableMultiMode ? multiMode({item, documentValue, existing,
    existingGroup: options.existingGroup, groupStartingValue: options.groupStartingValue,
    readShared: () => answered(form.read()), isUserNamed: () => userNamed,
    onActivate: () => {
      wizard.classList.add('multi-mode-active');
      const dialog = wizard.closest('.operation-dialog');
      dialog.classList.add('multi-mode-active');
      const title = `${item.title} · Multi-mode`;
      dialog.querySelector('.dialog-header h3').textContent = title;
      dialog.setAttribute('aria-label', title);
      dialog.querySelector('.dialog-footer .primary').textContent = 'Apply instances';
      [...dialog.querySelectorAll('.dialog-footer button')].find(button => button.textContent === 'Insert required placeholders')?.setAttribute('hidden', '');
      // The ordinary form is retained only as a local snapshot. It no longer
      // participates in focus, layout or editing after the mode switch.
      for (const child of settingsStep.children) if (child !== multi.element) child.hidden = true;
      finalStep.hidden = true;
    },
    selectionControl: (value, label, row) => {
      const option = multiPolicy.path.split('/').at(-1);
      const schema = resolve(item.schema.properties.options, definitions).properties[option];
      const rowContext = {...ctx, pickValue: null, draftSelection: true, inputListeners: [], inputReaders: new Map(Object.entries(row.inputs || {})
        .map(([port, reference]) => [port, () => reference]))};
      return control(schema, definitions, label, documentValue, value, 1, rowContext, multiPolicy.path);
    },
    rowProperties: async (value, state) => {
      const original = state.original && (options.existingGroup?.find(member => member.value.id === value.id) || existing);
      const pointer = original ? original.pointer : `/nodes/${(localDocument().nodes || []).length}`;
      const snapshot = original ? replacing(localDocument(), pointer, value)
        : {...localDocument(), nodes: [...(localDocument().nodes || []), value]};
      const root = replacing(stagedRoot, base, snapshot);
      const configured = await configureOperation(ctx, item, definitions, () => snapshot, getSpatialContext, {
        existing: {pointer, value}, variableSnapshot: {base, root}, caseData: ctx.caseNames,
        operationKinds: options.operationKinds, blockChoices, disableMultiMode: true,
        userNamed: state.userNamed, lockName: state.original, returnAuthoringState: true, returnToMultiMode: true,
      });
      if (!configured) return null;
      let updated = configured.variableRoot || root;
      for (const addition of configured.inserts || []) {
        if ([...GROUPS, 'sweeps'].some(group => addition.at === '/' + group))
          updated = replacing(updated, base + addition.at, addition.values[0]);
      }
      copyMetadata(updated);
      return {value: configured.replace.value, userNamed: configured.authoringState.userNamed};
    }}) : null;
  multi?.element.classList.add('operation-multi-view');
  const steps = [['settings', 'Settings'], ['final', 'Final values']];
  const navigation = () => h('nav', {class: 'wb-segmented operation-steps', 'aria-label': 'Screens'},
    steps.map(([id, label], index) => h('button', {type: 'button', dataset: {step: id}, onClick: () => showStep(id)},
      `${index + 1} · ${label}`)));
  const navigations = [navigation(), navigation()];
  const settingsStep = h('div', {class: 'operation-form operation-step'});
  const finalStep = h('div', {class: 'operation-step', hidden: true},
    h('p', {class: 'wb-help'}, 'Values that Settings left open. Anything left empty here stays a placeholder in the input and can be filled from the editor later.'),
    finalBody);
  const countPending = () => {
    let count = '';
    try { count = pending().filter(({marker}) => !answers.has(marker.$fill)).length; } catch { count = ''; }
    navigations.forEach(nav => { nav.lastChild.textContent = `2 · Final values${count === '' ? '' : ` (${count})`}`; });
  };
  function showStep(id) {
    if (id === 'final') {
      error.textContent = '';
      try {
        const fields = pending();
        mount(finalBody, fields.length ? fields.map(finalField) : h('p', {}, 'Nothing is left to fill. Every required value is set.'));
      } catch (fault) { error.textContent = fault.message; return; }
    }
    settingsStep.hidden = id !== 'settings';
    finalStep.hidden = id !== 'final';
    navigations.forEach(nav => [...nav.children].forEach(button => button.setAttribute('aria-current', String(button.dataset.step === id))));
    countPending();
    requestAnimationFrame(() => {
      const body = navigations[1].closest('.dialog-body');
      navigations[1].hidden = false;
      if (body) navigations[1].hidden = body.scrollHeight - navigations[1].offsetHeight <= body.clientHeight;
    });
  }
  let counting = 0;
  const recount = () => { clearTimeout(counting); counting = setTimeout(countPending, 250); };
  for (const type of ['input', 'change', 'click']) settingsStep.addEventListener(type, recount);
  finalStep.addEventListener('input', recount);
  mount(settingsStep, h('div', {class: 'operation-field-label'},
    h('p', {class: 'operation-intro'}, item.description),
    correctionHelp(item.guidance, item.title, ctx, {provider: guidanceProvider})),
    h('button', {type: 'button', class: 'button small', onClick: () => ctx.call(() => manageVariables(ctx, {
      root: stagedRoot, base, label: base ? 'Workflow values · shared changes save together with the new operation.'
        : 'This adaptor input · changes are added with the operation.', commit: async value => { stagedRoot = value; },
    }))}, 'Variables & expressions'),
    item.schema['x-studio-prepare'] ? h('p', {class: 'wb-help operation-intro'}, item.schema['x-studio-prepare']) : null,
    item.coverage?.qualification ? h('p', {class: 'wb-help operation-intro'}, `Native qualification: ${item.coverage.qualification}. ${item.coverage.defaults || ''}`) : null,
    item.coverage?.gaps && Object.keys(item.coverage.gaps).length ? h('details', {class: 'operation-about'}, h('summary', {}, 'Known coverage gaps'),
      h('pre', {}, JSON.stringify(item.coverage.gaps, null, 2))) : null,
    targets, form.element, multi?.element,
    h('details', {class: 'operation-about'}, h('summary', {}, 'About this operation'),
      item.nativeDescription && !sameExplanation(item.nativeDescription, item.description)
        ? h('p', {class: 'wb-help'}, 'Application documentation: ', item.nativeDescription) : null,
      conceptHelp(item.guidance, item.title, ctx, {shown: item.description}),
      item.requirements?.length ? h('details', {}, h('summary', {}, 'Application conventions and prerequisites'),
        h('ul', {}, item.requirements.map(text => h('li', {}, text)))) : null),
    reference);
  const wizard = h('div', {class: ['operation-wizard', expert && 'expert']},
    h('div', {class: 'operation-top'}, navigations[0], caseTools,
      expert ? h('button', {class: 'button quiet small', type: 'button', 'aria-label': 'Show or hide the help text',
        title: 'Expert mode hides the help text. Show or hide it here; each setting has its own ? as well.',
        onClick: () => wizard.classList.toggle('help-open')}, '?') : null),
    readerPreview, settingsStep, finalStep, error, navigations[1]);
  showStep('settings');
  if (existing) targets.hidden = true;
  const title = options.returnToMultiMode ? `Properties · ${seed.id}`
    : `${existing ? `Edit ${seed?.id || item.title}` : `Add ${item.title}`}${multi ? ' · Single instance' : ''}`;
  const dialogResult = openDialog({title, wide: true,
    enterSubmits: false, className: 'operation-dialog',
    content: wizard,
    actions: [{label: 'Cancel', run: () => null},
      ...(existing ? [] : [{label: 'Insert required placeholders', run: async () => {
        try { return await finish(required(), multi?.active ? multi.read() : null); }
        catch (fault) { error.textContent = fault.message; return false; }
      }}]),
      {label: existing ? 'Apply changes' : 'Add operation', primary: true,
        hint: options.returnToMultiMode ? 'Return to multi-mode' : undefined, run: async () => {
        if (preparing) return false;
        preparing = true;
        try {
          const multiple = multi?.active ? multi.read() : null;
          const value = answered(multiple ? multiple[0] : form.read());
          let metadata;
          const inspected = inspectionInput(stagedRoot, withNode(value), base);
          if (!existing && item.schema['x-studio-prepare'] && typeof inspected.nodes.find(node => node.id === value.id)?.options?.file === 'string') {
            const provider = ctx.store.get().adaptors.find(a => a.routes.includes(documentValue.version))?.id;
            try {
              metadata = await ctx.api.post('/api/peek-input', {provider, input: inspected, node: value.id});
              if (!value.options.caseType && metadata.caseType) value.options.caseType = metadata.caseType;
            } catch { /* Header preview is optional; explicit authored choices remain available. */ }
          }
          const candidate = await finish(value, multiple);
          if (candidate && !existing && metadata?.availableTimes?.length && !Object.hasOwn(documentValue, 'times')) candidate.inserts.push({at: '/times', values: [[metadata.availableTimes[0]]]});
          return candidate;
        } catch (fault) { error.textContent = fault.message; return false; }
        finally { preparing = false; }
      }}]});
  if (options.existingGroup) multi?.activate();
  const answer = await dialogResult;
  previewViewer?.destroy();
  return answer && options.returnAuthoringState ? {...answer, authoringState: {userNamed}} : answer;
  async function finish(value, multiple = null) {
    const values = multiple ? multiple.map(answered) : [value];
    if (getDocument() !== documentValue && JSON.stringify(getDocument()) !== JSON.stringify(documentValue)) {
      error.textContent = 'The input changed while configuring this operation. Reopen it to select current targets.'; return false;
    }
    if (!existing && selectors.some(({select}) => !select.value)) {
      error.textContent = 'Add the target scene, image or node first.'; return false;
    }
    if (!multiple && item.at === '/nodes/-' && typeof value.id === 'string') {
      const used = identityPool(documentValue);
      if (existing) used.delete(existing.value.id);
      if (used.has(value.id)) { error.textContent = `Name ${value.id} is already in use. Choose another Name.`; return false; }
    }
    const at = existing ? existing.pointer : fillPath(item.at);
    const parent = at.slice(0, at.lastIndexOf('/'));
    const siblings = atPointer(localDocument(), parent);
    if (parent.startsWith('/scenes') && Array.isArray(siblings) && typeof value?.id === 'string'
        && siblings.some((sibling, index) => sibling?.id === value.id && existing?.pointer !== `${parent}/${index}`)) {
      error.textContent = `Name ${value.id} is already in use here. Choose another Name.`;
      return false;
    }
    let target = at.endsWith('/-') ? `${parent}/${(atPointer(localDocument(), parent) || []).length}` : at;
    let draft = localDocument();
    draft = at.endsWith('/-') ? replacing(draft, parent, [...(atPointer(draft, parent) || []), value]) : replacing(draft, target, value);
    if (multiple) draft = applyRows(localDocument(), values, existing, options.existingGroup);
    const authored = replacing(stagedRoot, base, draft);
    async function checked(value, path = '') {
      if (expressionValue(value)) {
        if (typeof value.$expr === 'string') {
          const response = await spatialAction(ctx.api, 'spatial_check', spatialRequest(authored, base, undefined,
            {expression: value.$expr, destination: target + path}));
          if (!response.ok) {
            const fields = [...wizard.querySelectorAll('[data-spatial-path]')].filter(input =>
              !input.closest('[hidden]') && (path === input.dataset.spatialPath || path.startsWith(input.dataset.spatialPath + '/')));
            if (fields.length === 1) reportSpatialCheck(fields[0], response);
            else reportSpatialFault(wizard, response.fault);
            throw Error(response.fault?.message || 'Expression refused');
          }
        }
        return {$fill: 'runtimeValue'};
      }
      if (!value || typeof value !== 'object') return value;
      const result = Array.isArray(value) ? [] : {};
      for (const [key, child] of Object.entries(value)) result[key] = await checked(child, `${path}/${escapeSegment(key)}`);
      return result;
    }
    let literal;
    const originalTarget = target;
    for (const [index, row] of values.entries()) {
      target = options.existingGroup?.[index]?.pointer || (index === 0 ? originalTarget
        : `/nodes/${(localDocument().nodes || []).length + index - (options.existingGroup?.length || (existing ? 1 : 0))}`);
      try { literal = await checked(row); }
      catch (fault) { error.textContent = fault.message; return false; }
      const diagnostics = validate({...item.schema, $defs: definitions}, literal);
      if (diagnostics.length) {
        error.textContent = diagnostics.map((item) => `${multiple ? `Element ${index + 1} ` : ''}${item.pointer || '/'}: ${item.message}`).join('\n');
        return false;
      }
    }
    const fields = Object.fromEntries(markers(values).map(({marker}) => [marker.$fill,
      Object.fromEntries(Object.entries(marker).filter(([key]) => key !== '$fill'))]));
    const staged = localDocument();
    const additions = [...GROUPS, 'sweeps'].filter(group => JSON.stringify(staged[group]) !== JSON.stringify(documentValue[group])
      && staged[group] !== undefined).map(group => ({at: '/' + group, values: [staged[group]]}));
    const outsideChanged = !equal(replacing(stagedRoot, base, documentValue), originalRoot);
    const removed = [...GROUPS, 'sweeps'].some(group => documentValue[group] !== undefined && staged[group] === undefined);
    const authoringGroup = multiple ? {authoringGroup: multi.provenance()} : {};
    if (existing) return {id: item.id, title: item.title, fields, ...authoringGroup, replace: multiple ? {pointer: '/nodes', value: draft.nodes} : {pointer: existing.pointer, value},
      inserts: additions, ...(outsideChanged || removed ? {variableRoot: stagedRoot} : {})};
    return {id: item.id, title: item.title, fields, ...authoringGroup, inserts: [...additions, {at: fillPath(item.at), values}],
      ...(outsideChanged || removed ? {variableRoot: stagedRoot} : {})};
  }
}
