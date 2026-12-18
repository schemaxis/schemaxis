// Copyright (C) 2026 David L. F. Gaden.
import {h} from '../../lib/dom.mjs';
import {openDialog} from '../../shell/dialog.mjs';
import {spatialRequest} from './host.mjs';
import {scopes} from '../variables/model.mjs';

export const liveDataEvents = new EventTarget();
export const liveDataChanged = (detail) => liveDataEvents.dispatchEvent(new CustomEvent('change', {detail}));
export function memoryLabel(bytes) {
  if (bytes == null) return 'size unavailable';
  const units = ['B','k','M','G','T'];
  let value = bytes, index = 0;
  while (value >= 1000 && index < units.length-1) {value /= 1000; index++;}
  return `${Number(value.toPrecision(3))}${units[index]}`;
}

export async function openLiveData(ctx, snapshot) {
  if (ctx.canAuthor && !ctx.canAuthor()) return;
  if (!snapshot) {
    const active = ctx.windows.active()?.window;
    if (active?.variableContext) snapshot = await active.variableContext();
    else {
      const id = ctx.store.get().server?.activeDocument;
      if (!id) throw Error('Open a document before selecting Live Data.');
      const record = await ctx.api.get('/api/document', {id});
      snapshot = {root:record.document, identity:id};
    }
  }
  const owners = scopes(snapshot.root);
  let base = snapshot.base ?? owners.find(s=>!s.workflow)?.base ?? owners[0].base;
  let busy = false, job, closed = false;
  const choices = new Map();
  let selection = new Set();
  choices.set(base, selection);
  let loaded = new Set(), nodes = [], sequence = 0;
  const initialized = new Set();
  const list = h('div', {class:'live-data-nodes'}), status = h('p', {role:'status','aria-live':'polite'});
  const error = h('p', {class:'error-text',role:'alert'});
  const request = () => spatialRequest(snapshot.root, base, undefined,
    snapshot.identity ? {sessionDocument: snapshot.identity} : {});
  const load = h('button', {class:'button primary',type:'button',onClick:()=>void enable()}, 'Enable selected Live Data');
  const refreshData = h('button', {class:'button',type:'button',onClick:()=>void enable(true)}, 'Refresh from Live Data');
  function controls() {
    none.disabled = busy || !selection.size;
    load.disabled = busy || ![...selection].some(id => !loaded.has(id));
    refreshData.disabled = busy || ![...selection].some(id => loaded.has(id));
    refreshData.title = [...selection].some(id => loaded.has(id)) ? 'Recalculate from selected resident nodes; source files are not reread.' : 'Select a loaded node to refresh.';
    load.title = !selection.size ? 'Select at least one source or node to load.' : load.disabled && !busy ? 'Selected nodes are already loaded. Use Refresh from Live Data to update values.' : 'Load selected nodes and retain them in memory.';
  }
  const unload = h('button', {class:'button',type:'button',onClick:()=>void disable()}, 'Disable all Live Data');
  const cancel = h('button', {class:'button',type:'button',hidden:true,onClick:()=>{if(job)void ctx.api.post('/api/cancel',{job});}}, 'Cancel loading');
  const scope = h('select', {class:'select','aria-label':'Live Data scope',onChange:async e=>{base=e.target.value;
    if (!choices.has(base)) choices.set(base, new Set());
    selection=choices.get(base); nodes=[]; loaded=new Set(); renderNodes(); await refresh();}},
    owners.map(s=>h('option',{value:s.base,selected:s.base===base},s.label)));
  const all = h('button', {class:'button small', type:'button', onClick:() => {
    for (const node of nodes) if (!node.unfilled?.length) selection.add(node.id);
    renderNodes();
  }}, 'All');
  const none = h('button', {class:'button small', type:'button', onClick:() => {
    selection.clear();
    renderNodes();
  }}, 'None');
  function renderNodes() {
    all.disabled = busy || !nodes.some(node => !node.unfilled?.length);
    list.replaceChildren(...nodes.map(node =>
      h('label', {class:'field'}, h('span', {}, h('input', {type:'checkbox', checked:selection.has(node.id),
        disabled:busy || Boolean(node.unfilled?.length), 'aria-label':`Load ${node.id}`,
        onChange:e=>{e.target.checked?selection.add(node.id):selection.delete(node.id);controls();}}),
      ` ${node.id} · ${node.filter} · ${node.unfilled?.length ? 'Fill ' + node.unfilled.join(', ') :
        node.loaded?'loaded':node.observed?'extents cached':node.source?'source':'derived node'}`))));
    controls();
  }
  async function refresh() {
    const token = ++sequence;
    try {
      const result = await ctx.api.post('/api/spatial',{action:'live_data_list',...request()});
      if (closed || token !== sequence) return;
      status.textContent = result.enabled ? `● Live Data enabled · ${memoryLabel(result.bytes)} resident application memory`
        : '○ Live Data disabled. Previously measured extents remain available in this session.';
      nodes = result.supported ? result.nodes || [] : [];
      loaded = new Set(nodes.filter(node => node.loaded).map(node => node.id));
      for (const node of nodes) if (node.unfilled?.length) selection.delete(node.id);
      if (!initialized.has(base)) {
        for (const id of loaded) selection.add(id);
        initialized.add(base);
      }
      renderNodes();
      if (!result.supported) list.replaceChildren(h('p',{},'This scope does not provide spatial extents. Select a supported operation.'));
      unload.disabled = busy || !result.enabled;
    } catch (fault) { if (!closed && token === sequence) error.textContent = fault.message; }
  }
  async function enable(refreshOnly = false){
    if (busy || (ctx.canAuthor && !ctx.canAuthor())) return;
    busy=true;renderNodes();unload.disabled=true;scope.disabled=true;error.textContent='';status.textContent=refreshOnly?'Refreshing from resident data…':'Loading selected data…';cancel.hidden=false;
    try{
      const owner = request(), nodes = [...selection].filter(id=>refreshOnly?loaded.has(id):!loaded.has(id));
      const started=await ctx.api.post('/api/spatial',{action:refreshOnly?'live_data_refresh':'live_data_load',...owner,nodes});job=started.job;
      const completed=await ctx.api.waitForJob(job);
      if(completed.status!=='succeeded')throw Error(completed.fault?.message||'Loading cancelled.');
      liveDataChanged({owner, nodes});await ctx.refresh();
    }catch(fault){if(!closed)error.textContent=fault.message;}
    finally{busy=false;job=undefined;scope.disabled=false;cancel.hidden=true;if(!closed)await refresh();}
  }
  async function disable(){
    if (busy || (ctx.canAuthor && !ctx.canAuthor())) return;
    try{await ctx.api.post('/api/spatial',{action:'live_data_unload'});choices.forEach(choice => choice.clear());liveDataChanged({unloaded:true});await ctx.refresh();await refresh();}
    catch(fault){error.textContent=fault.message;}
  }
  void refresh();
  try{return await openDialog({title:'Live Data selection',content:h('div',{},
    h('p',{},'Choose input sources or derived nodes to keep in memory. Required upstream nodes load with them. Adding selections retains compatible loaded data; use Disable all Live Data to release it.'),
    scope,status,h('div',{class:'dialog-actions',role:'group','aria-label':'Select Live Data nodes'},all,none),list,error,h('div',{class:'dialog-actions'},load,refreshData,unload,cancel)),actions:[{label:'Close',run:()=>true}]});}
  finally{closed=true;}
}
