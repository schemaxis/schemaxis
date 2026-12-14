// Copyright (C) 2026 David L. F. Gaden.
// SPDX-License-Identifier: Apache-2.0
// Filename hints are descriptive data, never spatial evidence.
const number=/^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:e-?[0-9]+)?$/;
function scalar(raw) {
  if(raw==='list')throw Error('Reserved list marker');
  if(number.test(raw)){const value=Number(raw);if(!Number.isFinite(value))throw Error('Nonfinite number');return value;}
  if(raw==='true')return true;if(raw==='false')return false;if(raw==='null')return null;
  if(raw==='.empty.')return '';
  const bytes=[];
  for(let i=0;i<raw.length;){
    const escape=/^\.x([0-9A-F]{2})\./.exec(raw.slice(i));
    if(escape){bytes.push(parseInt(escape[1],16));i+=5;}
    else if(/[A-Za-z0-9-]/.test(raw[i]))bytes.push(raw.charCodeAt(i++));
    else throw Error('Invalid filename text');
  }
  if(!bytes.length)throw Error('Empty token');
  return new TextDecoder('utf-8',{fatal:true}).decode(new Uint8Array(bytes));
}
export function parseFilename(name) {
  const file=name.split('/').at(-1);
  if(/\.(?:metadata\.json|scxmeta(?:\.json)?|METADATA)$/i.test(file))return null;
  const match=/^([0-9]{6})(?:\.([0-9]+))?((?:__.*)?)\.([A-Za-z][A-Za-z0-9]*)$/.exec(file);
  if(!match)return null;
  const properties=Object.create(null);
  try {
    for(const field of match[3]?match[3].slice(2).split('__'):[]) {
      const parts=field.split('_'),key=parts.shift();
      if(!/^[A-Za-z][A-Za-z0-9]*$/.test(key)||Object.hasOwn(properties,key)||!parts.length) return null;
      if(parts[0]==='list')properties[key]=parts.slice(1).map(scalar);
      else {if(parts.length!==1)return null;properties[key]=scalar(parts[0]);}
    }
  }catch{return null;}
  // Keep worker identifiers as strings: .2 and .20 must never become decimals.
  return {index:Number(match[1]),worker:match[2]??null,properties,extension:match[4].toLowerCase()};
}
// What an item's file name says, or null for a publication of a run written by the
// Schemaxis core, whose record says what it is: its name is never read for properties.
export function namedParts(item) {
  return typeof item.output==='string'?null:(item.filename||parseFilename(item.name));
}
// Checked companion properties override descriptive filename hints.
export function itemProperties(item) {
  const p=Object.assign(Object.create(null),namedParts(item)?.properties);
  // A publication of a run written by the Schemaxis core: its output, its stage and
  // the values of every set of sweep values it is the result for (item.runSets,
  // given when the run is read), never the positions its file name may show.
  const sets=item.runSets;
  if(sets){
    Object.assign(p,sets.values);
    p[Object.hasOwn(sets.values,'output')?'output name':'output']=item.output;
    if(typeof item.stage==='string')p[Object.hasOwn(sets.values,'stage')?'stage name':'stage']=item.stage;
  }
  const metadata=item.metadata;
  if(metadata?.properties && typeof metadata.properties==='object' && !Array.isArray(metadata.properties))
    for(const [key,value] of Object.entries(metadata.properties))
      if(!sets?.setKeys.includes(key)&&(Array.isArray(value)?value:[value]).every(v=>v===null||['string','boolean'].includes(typeof v)||Number.isFinite(v)||JSON.isRawJSON?.(v)))p[key]=value;
  if(typeof metadata?.group==='string')p.group=metadata.group;
  if(typeof metadata?.spatial?.frame==='string')p.frameName=metadata.spatial.frame;
  if(typeof metadata?.identity?.scene==='string')p.scene=metadata.identity.scene;
  Object.assign(p,item.derivedProperties);
  return p;
}
// A facet value's label; a nested list keeps its brackets so [[1,2],[3]] and [[1],[2,3]] differ.
export function facetLabel(value) {
  if(JSON.isRawJSON?.(value))return value.rawJSON;
  if(Array.isArray(value))return value.some(Array.isArray)?JSON.stringify(value):value.map(facetLabel).join(',');
  return String(value);
}
export function propertyFacets(items) {
  const facets=new Map();
  for(const item of items) {
    if(item.isMetadata)continue;
    for(const [key,value] of Object.entries(itemProperties(item)))for(const member of setMembers(item,key)??(Array.isArray(value)?value:[value])) {
      if(!facets.has(key))facets.set(key,new Map());
      const values=facets.get(key),token=JSON.stringify(member);
      if(!values.has(token))values.set(token,{value:member,ids:new Set()});
      values.get(token).ids.add(item.id??item.name);
    }
  }
  return facets;
}
// A sweep's values for a run publication, each a whole value; null for other keys.
function setMembers(item,key) {
  if(!item.runSets?.setKeys.includes(key))return null;
  return [...new Map(item.runSets.sets.filter(set=>Object.hasOwn(set,key)).map(set=>[JSON.stringify(set[key]),set[key]])).values()];
}
const allows=(value,member)=>value instanceof Set?value.has(JSON.stringify(member)):JSON.stringify(member)===value;
// Filters on sweeps must all hold within one set of a run publication's sweep values.
export function matchesProperties(item,filters) {
  const properties=itemProperties(item),swept=[];
  for(const [key,value] of filters){
    if(item.runSets?.setKeys.includes(key)){swept.push([key,value]);continue;}
    if(!properties||!Object.hasOwn(properties,key)||!(Array.isArray(properties[key])?properties[key]:[properties[key]]).some(v=>allows(value,v)))return false;
  }
  return !swept.length||item.runSets.sets.some(set=>swept.every(([key,value])=>Object.hasOwn(set,key)&&allows(value,set[key])));
}
export function filenameSequence(parsed) {
  const p=parsed.properties;
  const spatial=p.kind==='slice'&&typeof p.axis==='string'&&/^[XYZ]$/i.test(p.axis)&&typeof p.pos==='number';
  const axis=spatial?p.axis.toLowerCase():typeof p.frame==='number'?'index':typeof p.time==='number'?'time':null;
  if(!axis)return null; // An artifact ordinal never defines an animation.
  const value=spatial?p.pos:axis==='time'?p.time:p.frame;
  const ignored=new Set(['axis','pos','frame','time',...(spatial?['scene']:[])]);
  const entries=Object.entries(p).filter(([key])=>!ignored.has(key)).sort(([a],[b])=>a.localeCompare(b));
  const id=JSON.stringify(entries),label=entries.map(([key,value])=>`${key}=${typeof value==='string'?value:JSON.stringify(value)}`).join(' · ');
  return {axis,value,id,label,units:typeof p.units==='string'?p.units:'',inferred:true};
}
