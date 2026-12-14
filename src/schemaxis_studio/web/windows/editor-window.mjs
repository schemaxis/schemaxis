// Copyright (C) 2026 David L. F. Gaden.
// An open file: the editor with its fill controls, Check, Plan and Run through the
// core, the template's parameters, and a run's results in the viewer beside it.
import {h, mount} from '../lib/dom.mjs';
import {parseExactJSON} from '../lib/exact-json.mjs';
import {createJsonEditor} from '../editor/editor.mjs';
import {confirmDialog} from '../shell/dialog.mjs';
import {chooseFile} from './input-browser.mjs';
import {liveBoundsPanel} from './live-bounds.mjs';
import {createResultsFrame} from './results.mjs';
import {INPUT_LAYOUTS, createViewerSplit} from './viewer-split.mjs';
import {override, parametersDocument} from './parameters.mjs';
import {operationForm} from './operation-form.mjs';
import {createOperationHelp, operationContext, WORKFLOW} from './operation-help.mjs';
import {schemaPane} from './schema-pane.mjs';

function fileName(path) {
  return path.split('/').at(-1);
}

/** The parameters form of a template: its variables with their defaults. */
function parametersForm(ctx, owner) {
  let saved = null;
  let active = false;
  let request = 0;
  let timer;
  let describedRevision = null;
  let inputRevision = 0;
  let entries = [];
  const inputs = new Map();
  const status = h('p', {class: 'secondary-text parameters-status', role: 'status'});
  const fields = h('div', {class: 'parameters-fields'});
  const saveButton = h('button', {type: 'button', class: 'button small primary', disabled: true,
    onClick: () => ctx.call(saveAs, {title: 'Could not save the parameters'})}, 'Save parameters as…');
  const runButton = h('button', {type: 'button', class: 'button small', disabled: true,
    onClick: () => { if (describedRevision === owner.revision()) owner.run(saved); }}, 'Run with these parameters');
  const element = h('section', {class: 'parameters-form', hidden: true, 'aria-label': 'Parameters'},
    h('div', {class: 'parameters-head'}, h('strong', {}, 'Parameters'),
      h('span', {class: 'secondary-text'}, 'Leave a value empty to keep the template\'s default.')),
    fields,
    h('div', {class: 'parameters-actions'}, saveButton, runButton),
    status);

  function invalidate() {
    clearTimeout(timer);
    request += 1;
  }

  function render(variables) {
    entries = variables.map((variable) => {
      const key = JSON.stringify([variable.section, variable.name]);
      const value = inputs.get(key) ?? '';
      const shown = typeof variable.default === 'object' ? JSON.stringify(variable.default) : String(variable.default);
      function changed(event) {
        inputs.set(key, event.target.value);
        inputRevision += 1;
        saved = null;
        runButton.disabled = true;
        if (describedRevision === owner.revision()) status.textContent = '';
      }
      const input = variable.type === 'boolean'
        ? h('select', {class: 'input', onChange: changed}, h('option', {value: ''}, 'Default'),
          h('option', {value: 'true'}, 'true'), h('option', {value: 'false'}, 'false'),
          value && value !== 'true' && value !== 'false' ? h('option', {value}, value) : null)
        : h('input', {class: ['input', variable.type !== 'string' && 'mono'], onInput: changed,
          placeholder: ['scalar', 'string'].includes(variable.type) ? shown : 'A JSON value'});
      input.value = value;
      return {variable, input, row: h('label', {class: 'parameters-row', dataset: {section: variable.section,
        name: variable.name}},
      h('span', {class: 'parameters-name'}, variable.name, h('small', {}, variable.section)),
      input,
      h('span', {class: 'parameters-default mono', title: 'The template\'s value'}, shown),
      variable.problem && h('small', {class: 'parameters-problem'}, variable.problem.message))};
    });
    mount(fields, entries.length ? entries.map((entry) => entry.row)
      : h('p', {class: 'secondary-text'}, 'This template has no variables.'));
  }

  async function describe(id, revision) {
    function current() {
      return id === request && revision === owner.revision();
    }
    if (!current()) return;
    try {
      const result = await ctx.api.post('/api/variables', {text: owner.text()}, {parse: parseExactJSON});
      if (!current()) return;
      if (result.problem) {
        status.textContent = result.problem.message;
        return;
      }
      render(result.variables);
      describedRevision = revision;
      saveButton.disabled = false;
      status.textContent = '';
    } catch (error) {
      if (current()) status.textContent = error.message;
    }
  }

  function refresh() {
    invalidate();
    const revision = owner.revision();
    if (describedRevision === revision) return;
    saved = null;
    saveButton.disabled = true;
    runButton.disabled = true;
    if (!active || element.hidden) return;
    status.textContent = 'Checking template variables…';
    const id = request;
    timer = setTimeout(() => describe(id, revision), 150);
  }

  async function saveAs() {
    const pathAtOpen = owner.path();
    const revision = describedRevision;
    const inputAtOpen = inputRevision;
    function current() {
      return active && pathAtOpen === owner.path() && revision === owner.revision() && inputAtOpen === inputRevision;
    }
    if (!current()) return;
    const values = entries.map(({variable, input}) => ({...variable, value: override(variable, input.value)}));
    const path = await chooseFile(ctx, {label: 'parameters.json', extensions: ['json'], save: true,
      current: pathAtOpen.replace(/[^/]*$/, 'parameters.json')});
    if (!path || !current()) return;
    await ctx.api.post('/api/save', {path, text: `${JSON.stringify(parametersDocument(values), null, 1)}\n`});
    if (!current()) return;
    saved = path;
    runButton.disabled = false;
    status.textContent = `Saved ${fileName(path)}`;
  }

  return {element, refresh, toggle() {
    element.hidden = !element.hidden;
    refresh();
  }, onShow() {
    active = true;
    refresh();
  }, onHide() {
    active = false;
    invalidate();
  }, move() {
    inputs.clear();
    describedRevision = null;
    render([]);
    refresh();
  }};

}

export const editorWindow = {
  type: 'editor',
  title: 'File',
  icon: 'file',
  create(ctx, params, host) {
    let path = params.path;
    let savedText = null;
    let lone = false;
    let viewer = null;
    let layout = 'editor';
    let active = false;
    const editorHost = h('div', {class: 'wb-editor-host studio-editor-host'});
    function loadSchema(version) {
      return ctx.api.post('/api/schema', {documentVersion: version});
    }
    const editor = createJsonEditor(editorHost, {value: '', loadSchema});
    const schema = schemaPane(editorHost, editor, () => path);
    editor.setReadOnly(true);
    const operations = operationForm(ctx, editor, report, {unavailable: pickUnavailable, pick: requestPoint});
    const help = createOperationHelp(ctx, editor, operations);
    const owner = {path: () => path, revision: () => editor.getTextVersion(), text: () => editor.getValue(),
      run: (parameters) => ctx.call(() => run(parameters), {title: 'Could not run'})};
    const form = parametersForm(ctx, owner);
    const live = liveBoundsPanel(ctx, owner);
    const panels = h('div', {class: 'wb-panels'}, form.element, live.element, schema.element, operations.element, help.element);
    const dock = h('div', {class: 'wb-preview-dock studio-viewer-dock', 'aria-label': 'Viewer'});
    const split = createViewerSplit(panels, dock, () => {});
    const layoutButtons = Object.entries(INPUT_LAYOUTS).map(([value, label]) => h('button', {type: 'button',
      class: 'button ghost small', dataset: {layout: value}, 'aria-pressed': String(value === layout),
      onClick: () => setLayout(value)}, label));
    const parametersButton = h('button', {type: 'button', class: 'button small', hidden: true,
      onClick: () => form.toggle()}, 'Parameters');
    const header = h('div', {class: 'window-header'},
      h('div', {class: 'titles'}, h('h2', {}, fileName(path)), h('div', {class: 'subtitle'}, path)),
      h('div', {class: 'actions'},
        h('button', {type: 'button', class: 'button small', onClick: () => ctx.call(save, {title: 'Could not save'})}, 'Save'),
        h('button', {type: 'button', class: 'button small', onClick: () => ctx.call(saveAs, {title: 'Could not save'})},
          'Save as…'),
        h('button', {type: 'button', class: 'button small', onClick: () => ctx.call(check, {title: 'Could not check'})}, 'Check'),
        h('button', {type: 'button', class: 'button small', onClick: () => ctx.call(plan, {title: 'Could not plan'})}, 'Plan'),
        h('button', {type: 'button', class: 'button small primary', onClick: () => owner.run()}, 'Run'),
        parametersButton,
        h('button', {type: 'button', class: 'button small', onClick: live.toggle}, 'Live Data'),
        h('button', {type: 'button', class: 'button small', onClick: findOperation}, 'Find operation'),
        h('button', {type: 'button', class: 'button small',
          onClick: () => ctx.call(editOperation, {title: 'Could not open operation form'})}, 'Edit in form'),
        help.button,
        h('span', {class: 'layout-buttons', role: 'group', 'aria-label': 'Layout'}, layoutButtons)));
    const element = h('div', {class: 'window-body studio-editor-window'}, header, split.element);
    split.show(layout);

    function setLayout(value) {
      layout = value;
      if (layout === 'editor') operations.cancelPick();
      split.show(value);
      for (const button of layoutButtons) button.setAttribute('aria-pressed', String(button.dataset.layout === value));
      operations.refreshPick();
    }

    function pickUnavailable() {
      if (!viewer) return 'Open run results to pick a point.';
      if (!active || layout === 'editor') return 'Show the results viewer to pick a point.';
      return viewer.ready() ? '' : 'Waiting for the results viewer.';
    }

    function requestPoint(label, reply) {
      const identity = path;
      return viewer.pick(label, (point, reason) => {
        if (active && path === identity) reply(point, reason);
      });
    }

    function editOperation() {
      schema.showSource();
      return operations.open(operationContext(editor.getDocument(), editor.getCursor().pointer));
    }

    function findOperation() {
      schema.showSource();
      help.find();
    }

    function dirty() {
      return savedText !== null && editor.getValue() !== savedText;
    }

    function retitle() {
      host.setTitle(`${dirty() ? '● ' : ''}${fileName(path)}`, path);
      mount(header.querySelector('.titles'), h('h2', {}, fileName(path)), h('div', {class: 'subtitle'}, path));
    }

    function understand() {
      try {
        const document = JSON.parse(editor.getValue());
        lone = !(document && document.version === WORKFLOW);
        parametersButton.hidden = lone;
      } catch {
        // Keep the previous document controls available while the draft is malformed.
      }
      form.refresh();
    }

    function report(problems, title) {
      ctx.reportProblems(path, problems, title, editor.getTextVersion());
      editor.setDiagnostics(problems.map((problem) => ({pointer: problem.location, message: problem.message,
        code: problem.code, severity: 'error'})));
    }

    async function save() {
      await ctx.api.post('/api/save', {path, text: editor.getValue()});
      savedText = editor.getValue();
      retitle();
    }

    async function saveAs() {
      const chosen = await chooseFile(ctx, {label: fileName(path), extensions: ['json'], save: true, current: path});
      if (!chosen) return;
      if (chosen !== path && ctx.editors().some((instance) => instance.window.path() === chosen)) {
        throw Error(`${fileName(chosen)} is open in another tab. Close it there, then save as it again.`);
      }
      await ctx.api.post('/api/save', {path: chosen, text: editor.getValue()});
      if (path !== chosen) {
        path = chosen;
        schema.refresh();
        form.move();
        live.refresh();
        operations.close();
      }
      host.moveTo({path: chosen});
      savedText = editor.getValue();
      retitle();
    }

    async function check() {
      const revision = editor.getTextVersion();
      const result = await ctx.api.post('/api/check', {text: editor.getValue()});
      if (revision !== editor.getTextVersion()) return;
      report(result.problems, result.refused ? 'Values remain to be filled' : 'Check found a problem');
      if (result.warnings?.length) ctx.notify.warn('Check warnings', {body: result.warnings.join(' ')});
      else if (!result.problems.length) ctx.notify.ok('Check found no problems', {body: fileName(path)});
      return result;
    }

    async function plan() {
      const revision = editor.getTextVersion();
      const result = await ctx.api.post('/api/plan', {text: editor.getValue()});
      if (revision !== editor.getTextVersion()) return;
      if (result.problems) {
        report(result.problems, result.refused ? 'Values remain to be filled' : 'Plan found a problem');
        return;
      }
      report([], '');
      if (result.plan.warnings?.length) ctx.notify.warn('Plan warnings', {body: result.plan.warnings.join(' ')});
      ctx.store.set({plan: {path, plan: result.plan}, panelOpen: true, panelTab: 'plan'});
    }

    async function run(parameters) {
      if (dirty()) {
        ctx.notify.warn('Save before running', {body: 'A run starts from the saved file.'});
        return;
      }
      const revision = editor.getTextVersion();
      const result = await ctx.api.post('/api/run', {path, ...(parameters ? {parameters} : {})});
      if (result.problems) {
        if (revision === editor.getTextVersion()) {
          report(result.problems, result.refused ? 'Values remain to be filled' : 'The run did not start');
        }
        return;
      }
      ctx.notify.info('Run started', {body: result.name});
      ctx.store.set({panelOpen: true, panelTab: 'runs'});
      await ctx.refreshRuns();
    }

    editor.onChange(() => {
      retitle();
      understand();
      help.refresh();
      live.refresh();
      schema.refresh();
    });

    ctx.call(async () => {
      const opened = await ctx.api.post('/api/open', {path});
      savedText = opened.text;
      editor.setValue(opened.text);
      editor.setReadOnly(false);
      understand();
      schema.refresh();
      retitle();
    }, {title: `Could not open ${fileName(path)}`});

    return {
      element,
      title: fileName(path),
      subtitle: path,
      editor,
      path: () => path,
      isDirty: dirty,
      going: () => Boolean(ctx.store.get().runs?.[path]?.going),
      save, saveAs,
      reveal(location) {
        schema.showSource();
        return editor.revealPointer(location);
      },
      findOperation,
      explain: help.explain,
      onShow() {
        active = true;
        schema.setActive(true);
        operations.refreshPick();
        form.onShow();
        live.onShow();
        help.onShow();
      },
      onHide() {
        active = false;
        schema.setActive(false);
        form.onHide();
        live.onHide();
        help.onHide();
        operations.close();
      },
      showResults(collection) {
        operations.cancelPick();
        if (!viewer) {
          viewer = createResultsFrame(ctx, collection, {onClose: () => setLayout('editor'),
            onAvailability: operations.refreshPick});
          dock.append(viewer.element);
        } else {
          viewer.open(collection);
        }
        if (layout === 'editor') setLayout('side-by-side');
        operations.refreshPick();
      },
      canClose: () => !dirty() || confirmDialog('Close without saving?',
        `${fileName(path)} has changes that are not saved.`, {confirm: 'Close without saving', danger: true}),
      dispose() {
        schema.setActive(false);
        form.onHide();
        live.dispose();
        operations.dispose();
        viewer?.dispose();
        help.dispose();
        editor.destroy();
      },
    };
  },
};
