// Copyright (C) 2026 David L F Gaden
import assert from 'node:assert/strict';
import {test} from 'node:test';
import {launch} from './harness.mjs';

test('a non-graph adaptor shows existing concepts and prepares a scoped correction email', {timeout: 120000}, async () => {
  const session = await launch({provider: 'octave'});
  try {
    await session.wait('window.studio?.store.get().server', 'Studio');
    await session.evaluate(`(async () => {
      const ctx = window.studio;
      const record = await ctx.api.post('/api/documents', {action:'new', provider:'octave',name:'Numerical help'});
      await ctx.refresh();ctx.windows.open('workbench',{document:record.id});
      const click = HTMLAnchorElement.prototype.click;
      HTMLAnchorElement.prototype.click = function() {
        if (this.protocol === 'mailto:') window.correctionMail = this.href;
        else click.call(this);
      };
    })()`);
    await session.wait(`document.querySelector('[data-add=all]')`, 'complete Add menu');
    await session.clickSelector('[data-add=all]');
    await session.evaluate(`(() => {const e=document.querySelector('[aria-label="Search Add anything…"]');e.value='integral';e.dispatchEvent(new Event('input',{bubbles:true}));})()`);
    await session.wait(`document.querySelector('[data-library="operation:integral"]')`, 'integral');
    await session.clickSelector('[data-library="operation:integral"]');
    await session.wait(`document.querySelector('.operation-form')`, 'form');
    assert.match(await session.evaluate(`document.querySelector('.operation-form').textContent`), /trapezoidal integral/);
    assert.match(await session.evaluate(`document.querySelector('.operation-form').textContent`), /strictly increasing/);
    assert.equal(await session.evaluate(`document.querySelectorAll('.operation-form summary').length > 0
      && ![...document.querySelectorAll('.operation-form summary')].some(e => e.textContent === 'Suggest a correction')`), true);
    async function clickInForm(label) {
      const selector = `.operation-form [aria-label="${label}"]`;
      await session.evaluate(`(() => {
        const button = document.querySelector(${JSON.stringify(selector)});
        for (let section = button.closest('details'); section; section = section.parentElement.closest('details')) section.open = true;
        button.scrollIntoView({block:'center'});
        const rect = button.getBoundingClientRect();
        if (!button.contains(document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2)))
          throw Error('Form control is not reachable: ' + button.getAttribute('aria-label'));
      })()`);
      await session.clickSelector(selector);
    }
    await clickInForm('Include integral.options');
    await clickInForm('Suggest a correction for integral.options.initial');
    const dialog = '[aria-label="Suggest a correction"][role="dialog"]';
    await session.wait(`document.querySelector('${dialog}')`, 'correction dialog');
    assert.match(await session.evaluate(`document.querySelector('${dialog}').textContent`), /integral\.options\.initial/);
    assert.match(await session.evaluate(`document.querySelector('${dialog}').textContent`), /octave/);
    const email = () => session.evaluate(`[...document.querySelectorAll('${dialog} button')]
      .find(button => button.textContent === 'Open email draft').click()`);
    await email();
    assert.equal(await session.evaluate('window.correctionMail'), undefined);
    await session.evaluate(`document.querySelector('[aria-label="Suggested correction"]').value='Describe the first sample & initial value';
      document.querySelector('[aria-label="Supporting reference"]').value='https://example.com/reference?q=initial';`);
    await email();
    const mail = new URL(await session.evaluate('window.correctionMail'));
    assert.equal(mail.pathname, 'docs@schemaxis.io');
    assert.match(mail.searchParams.get('subject'), /integral\.options\.initial/);
    assert.match(mail.searchParams.get('body'), /Describe the first sample & initial value/);
    assert.match(mail.searchParams.get('body'), /https:\/\/example\.com\/reference\?q=initial/);
    await session.key('Escape');
    await clickInForm('Include integral.options.initial');
    await clickInForm('Help for integral.options.initial');
    const help = await session.evaluate(`document.querySelector('.operation-form').textContent`);
    assert.match(help, /Value of the running integral at the first x/);
    assert.doesNotMatch(help, /Conceptual explanation needed/);
    assert.deepEqual(session.exceptions, []); assert.deepEqual(session.consoleErrors, []);
  } finally { await session.close(); }
});
