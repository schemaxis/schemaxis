// Copyright (C) 2026 David L. F. Gaden.
import {h, mount} from '../lib/dom.mjs';

const titles = {'workflow-template': 'Workflow template', 'case-parameters': 'Case parameters',
  'workflow-input': 'Workflow input'};

export const fileInspectionWindow = {
  type: 'file-inspection',
  title: 'File inspection',
  icon: 'file',
  create(ctx, params, host) {
    let disposed = false;
    const view = h('div', {class: 'window-body', style: {display: 'flex', flexDirection: 'column'}},
      h('p', {class: 'wb-help'}, 'Reading saved input…'));
    const load = async () => {
      const record = await ctx.call(() => params.document
        ? ctx.api.get('/api/document', {id: params.document})
        : ctx.api.post('/api/documents', {action: 'inspect-file', file: params.file}),
      {title: 'Could not inspect the input'});
      if (disposed) return;
      if (!record?.source || (!params.document && record.view !== 'file-inspection')) {
        mount(view, h('p', {class: 'wb-help'}, 'Open the file again to inspect its current type.'));
        return;
      }
      const kind = titles[record.kind] || 'Workflow input';
      const title = record.title || record.name;
      host.setTitle(title, kind);
      const rows = [['File', record.file], ['Version', record.version || record.document?.version],
        [record.kind === 'case-parameters' ? 'Template' : 'ID', params.document ? undefined : record.id],
        ['Revision', record.revision], ['Digest', record.digest], ['Workflow', record.workflow],
        ['Parameters', record.keys?.join(', ')]].filter(([, value]) => value !== undefined && value !== null);
      mount(view, h('header', {class: 'window-header'}, h('div', {class: 'titles'}, h('h2', {}, title),
        h('div', {class: 'subtitle'}, kind)), h('span', {class: 'badge'}, 'Read-only')),
      h('div', {class: 'document-source-wrap'},
        h('dl', {class: 'kv'}, rows.flatMap(([label, value]) => [h('dt', {}, label), h('dd', {}, value)])),
        h('h3', {}, 'Source'), h('pre', {class: 'document-source mono'}, record.source)));
    };
    void load();
    return {element: view, isReadOnly: () => true, dispose: () => { disposed = true; }};
  },
};
