// Copyright (C) 2026 David L. F. Gaden.
// One collection viewer, shared with the standalone application: its Explorer, same origin.
import {h} from '../lib/dom.mjs';
import {setSetting} from '../shell/preferences.mjs';

function viewerAddress(collection,theme) {
  const query=new URLSearchParams({...(collection?{collection}:{}),theme});
  return `viewer/index.html?${query}`;
}

export function createResultsFrame(ctx,collection,{onClose=()=>{},onAvailability=()=>{}}={}) {
  const frame=h('iframe',{class:'results-frame',title:'Local results viewer',src:viewerAddress(collection,ctx.setting('theme')||'system')});
  let placeholder=null,scrollPositions=[];
  let ready=false, pending=null, nextId=0;
  function expand(value) {
    if(value&&!placeholder){scrollPositions=[];for(let node=frame.parentElement;node;node=node.parentElement)scrollPositions.push([node,node.scrollTop,node.scrollLeft]);placeholder=h('div',{'aria-hidden':'true'});placeholder.style.height=frame.getBoundingClientRect().height+'px';frame.before(placeholder);}
    frame.classList.toggle('results-frame-expanded',value);
    if(!value){placeholder?.remove();placeholder=null;for(const [node,top,left] of scrollPositions){node.scrollTop=top;node.scrollLeft=left;}scrollPositions=[];}
  }
  const theme=()=>frame.contentWindow?.postMessage({type:'artifact-theme',theme:ctx.setting('theme')||'system'},location.origin);
  function cancel(request) {
    if (!request || request !== pending) return;
    pending = null;
    frame.contentWindow?.postMessage({type: 'artifact-pick-cancel', id: request.id}, location.origin);
  }
  function receive(event) {
    if (event.origin !== location.origin || event.source !== frame.contentWindow) return;
    const message = event.data;
    if (message?.type === 'artifact-ready') {
      ready = true;
      theme();
      onAvailability();
    }
    if (message?.type === 'artifact-expand') expand(message.expanded === true);
    if (message?.type === 'artifact-close') onClose();
    if (message?.type === 'artifact-theme-preference' && ['light', 'dark', 'system'].includes(message.theme)) {
      setSetting(ctx, {theme: message.theme});
    }
    if (!pending || message?.id !== pending.id) return;
    const point = message.point;
    if (message.type !== 'artifact-pick-cancel' && (message.type !== 'artifact-pick'
        || !Array.isArray(point) || point.length !== 3 || !Array.from(point).every(Number.isFinite))) return;
    const request = pending;
    pending = null;
    request.reply(message.type === 'artifact-pick' ? point : null,
      typeof message.reason === 'string' ? message.reason : '');
  }
  document.addEventListener('themechange',theme);window.addEventListener('message',receive);
  return {element: frame, ready: () => ready,
    pick(label, reply) {
      if (!ready || pending) return null;
      const request = {id: ++nextId, reply};
      pending = request;
      frame.contentWindow.postMessage({type: 'artifact-pick-request', id: request.id, kind: 'point', label}, location.origin);
      return () => cancel(request);
    },
    open(identity) {
      cancel(pending);
      ready = false;
      expand(false);
      frame.src = viewerAddress(identity, ctx.setting('theme') || 'system');
      onAvailability();
    },
    dispose() {
      cancel(pending);
      expand(false);
      document.removeEventListener('themechange', theme);
      window.removeEventListener('message', receive);
      frame.remove();
    }};
}
