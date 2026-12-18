// Copyright (C) 2026 David L. F. Gaden
import assert from 'node:assert/strict';
import {test} from 'node:test';
import {launch} from './harness.mjs';

test('streamTracer suggests vectors from its selected flow output and preserves manual names', {timeout:120000}, async () => {
  const s = await launch({provider:'paraview'});
  try {
    await s.wait('window.studio?.store.get().server', 'Studio');
    await s.evaluate(`(async () => {
      const metadata = await studio.api.get('/api/studio/adaptor', {id:'paraview',version:'schemaxis/1'});
      const item = metadata.addCatalogue.items.find(item => item.operation === 'streamTracer');
      const {configureOperation} = await import('/windows/workbench/operation-form.mjs');
      const root = {version:'schemaxis/1',nodes:[{id:'flow',filter:'wavelet'},{id:'seeds',filter:'line'}],scenes:[]};
      window.requests = [];
      const post = studio.api.post.bind(studio.api), wait = studio.api.waitForJob.bind(studio.api);
      studio.api.post = async (path, body) => {
        if (path !== '/api/inspect-input') return post(path, body);
        requests.push([body.node,body.port]); return {job:'fields'};
      };
      studio.api.waitForJob = async job => job !== 'fields' ? wait(job) : window.hold
        ? new Promise(resolve => {window.releaseFields = () => resolve({result:{fields:{POINTS:{Stale:{components:3}}}}});})
        : {result:{observation:{fields:{POINTS:{U10:{components:3},U:{components:3},U2:{components:3},p:{components:1},text:{components:3,numeric:false}},CELLS:{cellU:{components:3}}}}}};
      window.pick = (label, value, event) => {
        const input = document.querySelector('[aria-label="streamTracer.'+label+'"]');
        input.value = value; input.dispatchEvent(new Event(event,{bubbles:true}));
      };
      window.names = () => [...document.querySelectorAll('.scene-data-field .reader-choices button')].map(b => b.dataset.name);
      window.getNames = () => document.querySelector('.scene-data-field button').click();
      void configureOperation(studio,item,metadata.addCatalogue.definitions,() => root,undefined,{selected:'flow'})
        .then(result => {window.traceResult = result;});
    })()`);
    await s.wait('document.querySelector(".scene-data-field")', 'Velocity field in Add form');
    assert.deepEqual(await s.evaluate('requests'), []);
    await s.evaluate(`pick('inputs.seed','seeds','change'); getNames()`);
    await s.wait('names().length', 'Inspected names');
    assert.deepEqual(await s.evaluate('names()'), ['U','U2','U10']);
    assert.deepEqual(await s.evaluate('requests'), [['flow',0]]);
    await s.evaluate(`document.querySelector('.scene-data-field .reader-choices').scrollIntoView({block:'center'})`);
    await s.clickSelector('.scene-data-field button[data-name="U2"]');
    assert.equal(await s.evaluate(`document.querySelector('.scene-data-field input').value`), 'U2');
    assert.equal(await s.evaluate(`document.querySelector('.scene-data-field [aria-pressed=true]').textContent`), 'U2');
    await s.evaluate(`pick('options.vectors Variable name','custom','input')`);
    assert.equal(await s.evaluate(`document.querySelectorAll('.scene-data-field [aria-pressed=true]').length`), 0);
    await s.evaluate(`pick('options.vectors Mesh location','CELLS','change')`);
    assert.deepEqual(await s.evaluate('names()'), ['cellU']);
    await s.evaluate(`window.hold = true; getNames()`);
    await s.wait('window.releaseFields', 'Pending inspection');
    await s.evaluate(`const port = document.querySelector('[aria-label="streamTracer.inputs.input output port"]');
      port.closest('details').querySelector('input[type=checkbox]').click(); pick('inputs.input output port','1','input');
      releaseFields(); window.hold = false;`);
    await s.evaluate('new Promise(resolve => requestAnimationFrame(resolve))');
    assert.deepEqual(await s.evaluate('names()'), []);
    await s.evaluate('getNames()');
    await s.wait('names().length', 'New output port inspected');
    assert.deepEqual(await s.evaluate('requests.at(-1)'), ['flow',1]);
    await s.evaluate(`pick('options.vectors Variable name','manualVelocity','input');
      [...document.querySelectorAll('.dialog-footer button')].find(b => b.textContent === 'Add operation').click()`);
    await s.wait('window.traceResult', 'Add streamTracer');
    assert.deepEqual(await s.evaluate('traceResult.inserts.at(-1).values[0].options.vectors'), ['CELLS','manualVelocity']);
    assert.deepEqual(s.exceptions, []);
    assert.deepEqual(s.consoleErrors, []);
  } finally { await s.close(); }
});

test('native ParaView suggests the calculator velocity and traces with the saved selection',
  {timeout:120000,skip:!process.env.SCHEMAXIS_PARAVIEW_ROOTS}, async () => {
    const s = await launch({provider:'paraview'});
    try {
      await s.wait('window.studio?.store.get().server','Studio');
      await s.evaluate(`studio.api.post('/api/setup',{action:'configure',provider:'paraview',role:'admin',
        location:${JSON.stringify(process.env.SCHEMAXIS_PARAVIEW_ROOTS.split(':')[0])}})`);
      await s.evaluate(`(async () => {
        const metadata = await studio.api.get('/api/studio/adaptor',{id:'paraview',version:'schemaxis/1'});
        const item = metadata.addCatalogue.items.find(item => item.operation === 'streamTracer');
        const {configureOperation} = await import('/windows/workbench/operation-form.mjs');
        window.flowDoc = {version:'schemaxis/1',nodes:[{id:'source',filter:'wavelet'},
          {id:'flow',filter:'calculator',inputs:{input:'source'},options:{expression:'iHat',result:'U'}},
          {id:'seeds',filter:'line',options:{start:[-5,-2,0],end:[-5,2,0]}}],scenes:[]};
        void configureOperation(studio,item,metadata.addCatalogue.definitions,() => flowDoc,undefined,{selected:'flow'})
          .then(result => {window.stream = result.inserts.at(-1).values[0];});
      })()`);
      await s.wait('document.querySelector(".scene-data-field button")','velocity picker');
      await s.evaluate(`const seed = document.querySelector('[aria-label="streamTracer.inputs.seed"]');
        seed.value='seeds'; seed.dispatchEvent(new Event('change',{bubbles:true}));
        document.querySelector('.scene-data-field button').click()`);
      await s.wait(`!document.querySelector('.scene-data-field button').disabled`,'ParaView inspection');
      const status = await s.evaluate(`document.querySelector('.scene-data-field [role=status]').textContent`);
      assert.deepEqual(await s.evaluate(`[...document.querySelectorAll('.scene-data-field datalist option')].map(o=>o.value)`),['U'],status);
      await s.evaluate(`document.querySelector('.scene-data-field .reader-choices').scrollIntoView({block:'center'})`);
      await s.clickSelector('.scene-data-field button[data-name="U"]');
      if (process.env.FIELD_PICKER_EVIDENCE) await s.screenshot(process.env.FIELD_PICKER_EVIDENCE);
      await s.evaluate(`[...document.querySelectorAll('.dialog-footer button')].find(b=>b.textContent==='Add operation').click()`);
      await s.wait('window.stream','saved streamTracer');
      assert.deepEqual(await s.evaluate('stream.options.vectors'),['POINTS','U']);
      const traced = await s.evaluate(`(async () => {
        flowDoc.nodes.push(stream);
        const job = await studio.api.post('/api/inspect-input',{provider:'paraview',input:flowDoc,node:stream.id});
        return (await studio.api.waitForJob(job.job)).result.observation;
      })()`);
      assert.ok(traced.cells > 0 && traced.points > 1, JSON.stringify(traced));
      assert.deepEqual(s.exceptions, []);
    } finally { await s.close(); }
  });
