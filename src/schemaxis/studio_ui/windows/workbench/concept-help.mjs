// Copyright (C) 2026 David L F Gaden
// Shared conceptual-help rendering. Pending entries stay explicit and exportable.
import {h, icon} from '../../lib/dom.mjs';
import {openDialog} from '../../shell/dialog.mjs';
export function nativeBinding(guide) {
  const binding = guide?.binding;
  return binding ? h('small', {class: 'wb-help operation-native'},
    `${binding.operation}.${binding.property} · JSON: ${binding.key}${binding.constructor ? ' · set at creation' : ''}`) : null;
}
export const sameExplanation = (a, b) => Boolean(a && b && a.replace(/\s+/g, ' ').trim() === b.replace(/\s+/g, ' ').trim());

export function conceptHelp(guide, label, ctx, {shown = ''} = {}) {
  if (!guide) return null;
  const pending = guide.status === 'pending';
  return h('div', {class: 'operation-concept-help'},
    nativeBinding(guide),
    h('small', {class: 'wb-help'}, pending ? 'Conceptual explanation needed' : guide.status === 'reference' ? 'From adaptor references · editorial review available' : 'Conceptual guidance'),
    guide.explanation && !sameExplanation(guide.explanation, shown) ? h('p', {}, guide.explanation) : null,
    pending ? h('p', {class: 'wb-help'}, guide.question || `Explain ${label}: what it controls, when to use it, units, an example and common mistakes.`) : null,
    guide.units ? h('p', {}, 'Units: ', guide.units) : null,
    guide.defaultMeaning ? h('p', {}, 'When omitted: ', guide.defaultMeaning) : null,
    guide.pitfalls?.length ? h('details', {}, h('summary', {}, 'Assumptions and common mistakes'),
      h('ul', {}, guide.pitfalls.map(text => h('li', {}, text)))) : null,
    guide.examples?.length ? h('details', {}, h('summary', {}, 'Examples'),
      guide.examples.map(example => h('pre', {class: 'mono'}, typeof example === 'string' ? example : JSON.stringify(example, null, 2)))) : null);
}

export function correctionHelp(guide, label, ctx, {path, provider} = {}) {
  if (!guide) return null;
  return h('button', {class: 'button quiet small icon-only', type: 'button',
    title: 'Suggest a correction', 'aria-label': `Suggest a correction for ${label}`,
    onClick: () => {
      const binding = guide.binding;
      const context = [
        ['Guidance', label], ['Adaptor', provider], ['Field', path], ['Status', guide.status],
        ['Native binding', binding && `${binding.operation}.${binding.property} (${binding.key})`],
        ['Current explanation', guide.explanation || guide.question],
        ['Sources', guide.sources?.join(', ')],
      ].filter(([, value]) => value).map(([name, value]) => `${name}: ${value}`).join('\n');
      const suggestion = h('textarea', {class: 'input', rows: 4, required: true, 'aria-label': 'Suggested correction'});
      const source = h('input', {class: 'input', 'aria-label': 'Supporting reference'});
      const error = h('p', {class: 'error-text', role: 'alert'});
      const draft = () => {
        const correction = suggestion.value.trim();
        if (!correction) {
          error.textContent = 'Enter a suggested correction.';
          suggestion.focus();
          return null;
        }
        error.textContent = '';
        const reference = source.value.trim();
        return `${context}\n\nSuggested correction:\n${correction}${reference ? '\n\nSupporting reference:\n' + reference : ''}`;
      };
      void openDialog({title: 'Suggest a correction', wide: true, content: h('div', {},
        h('pre', {class: 'document-source mono'}, context),
        h('label', {class: 'field'}, 'Suggested correction', suggestion),
        h('label', {class: 'field'}, 'Supporting reference (optional)', source), error),
      actions: [{label: 'Cancel', value: null},
        {label: 'Copy draft', run: async () => {
          const body = draft();
          if (body) await ctx.call(async () => {
            await navigator.clipboard.writeText(body);
            ctx.notify.ok('Correction draft copied');
          }, {title: 'Could not copy the correction draft'});
          return false;
        }},
        {label: 'Open email draft', primary: true, run: () => {
          const body = draft();
          if (!body) return false;
          const subject = encodeURIComponent(`Schemaxis guidance correction: ${label}`);
          h('a', {href: `mailto:docs@schemaxis.io?subject=${subject}&body=${encodeURIComponent(body)}`}).click();
          return false;
        }}]});
    }}, icon('alert'));
}
