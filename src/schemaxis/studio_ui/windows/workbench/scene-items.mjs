// Copyright (C) 2026 David L. F. Gaden.
import {schemasAt} from '../../editor/schema-core.mjs';
import {atPointer} from '../../editor/fill-data.mjs';
import {escapePointer} from './model.mjs';
import {nextIdentity} from './authoring-defaults.mjs';

function matches(template, value) {
  return (!template.item.operation || template.item.operation === value?.writer)
    && value !== undefined;
}

export function sceneItems(root, catalogue, schema) {
  const result = new Map(), collections = new Map();
  function limits(pointer) {
    if (!schema) return {};
    const collection = pointer.slice(0, pointer.lastIndexOf('/'));
    if (!collections.has(collection)) {
      const specs = schemasAt(schema, root, collection);
      collections.set(collection, specs.find(spec => spec.type === 'array') || {});
    }
    return collections.get(collection);
  }
  for (const item of catalogue || []) {
    if (!item.at.startsWith('/scenes/')) continue;
    const parts = item.at.slice(1).split('/');
    const template = {item, targets: new Map((item.targets || []).map(target => [`{${target.name}}`, target]))};
    function visit(value, pointer, index, parent, key) {
      if (index === parts.length) {
        if (!matches(template, value)) return;
        const label = item.at === '/scenes/-' && typeof value?.id === 'string' ? `Scene · ${value.id}`
          : typeof value?.id === 'string' ? `${item.title} · ${value.id}`
          : item.editTarget ? `${item.title} · ${key}` : item.title;
        const scene = atPointer(root, pointer.split('/').slice(0, 3).join('/'));
        const arrayItem = Array.isArray(parent);
        const bounds = arrayItem ? limits(pointer) : {};
        const isAppearance = item.editTarget && pointer.includes('/visible/');
        const keepsVisibility = (!scene?.images?.length && !scene?.gltf) || Object.keys(parent).length > 1;
        const overrides = Array.isArray(scene?.appearances) ? scene.appearances : [];
        const canDelete = arrayItem ? parent.length > (bounds.minItems || 0)
          : !isAppearance || (keepsVisibility && !overrides.some(override => override && Object.hasOwn(override, key)));
        result.set(pointer, {pointer, label, item, value, canDelete, canDuplicate: arrayItem && parent.length < (bounds.maxItems ?? Infinity),
          detail: typeof value?.node === 'string' ? value.node : item.description});
        return;
      }
      const part = parts[index];
      const target = template.targets.get(part);
      if (part === '-' || target) {
        if (!value || typeof value !== 'object' || (!(target?.identity) && !Array.isArray(value))) return;
        for (const [key, child] of Object.entries(value)) visit(child, `${pointer}/${escapePointer(key)}`, index + 1, value, key);
      } else if (value && Object.hasOwn(value, part)) {
        visit(value[part], `${pointer}/${escapePointer(part)}`, index + 1, value, part);
      }
    }
    visit(root, '', 0);
  }
  return [...result.values()].sort((a, b) => a.pointer.localeCompare(b.pointer, undefined, {numeric: true}));
}

export function owningItem(pointer, entries) {
  let owner = null;
  for (const entry of entries) if ((pointer === entry.pointer || pointer.startsWith(entry.pointer + '/'))
      && (!owner || owner.pointer.length < entry.pointer.length)) owner = entry;
  return owner;
}

export function changeSceneItem(root, pointer, catalogue, deleting, schema) {
  const entry = sceneItems(root, catalogue, schema).find(candidate => candidate.pointer === pointer);
  if (!entry || !(deleting ? entry.canDelete : entry.canDuplicate)) throw Error('This scene item does not support that edit.');
  const split = pointer.lastIndexOf('/');
  const base = pointer.slice(0, split);
  const key = pointer.slice(split + 1).replaceAll('~1', '/').replaceAll('~0', '~');
  const parent = structuredClone(atPointer(root, base));
  if (Array.isArray(parent)) {
    const index = Number(key);
    if (deleting) parent.splice(index, 1);
    else {
      const copy = structuredClone(entry.value);
      if (copy && typeof copy === 'object' && !Array.isArray(copy) && (typeof copy.id === 'string' || entry.item.schema.required?.includes('id'))) {
        const used = new Set(parent.map(value => value?.id).filter(id => typeof id === 'string'));
        copy.id = nextIdentity((typeof copy.id === 'string' ? copy.id : 'item') + 'Copy', used);
      }
      parent.splice(index + 1, 0, copy);
    }
    return {base, value: parent, pointer: deleting ? base : `${base}/${index + 1}`};
  }
  delete parent[key];
  return {base, value: parent, pointer: base};
}
