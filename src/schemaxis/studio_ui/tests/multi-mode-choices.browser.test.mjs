// Copyright (C) 2026 David L. F. Gaden.
import assert from 'node:assert/strict';
import test from 'node:test';
import {launch} from './harness.mjs';

test('rows-only mode retains input choices and always adds instances from the starting settings', {timeout:120000}, async () => {
  const s = await launch({provider:'paraview'});
  const click = (text, scope='.operation-dialog') => s.evaluate(`[...document.querySelectorAll(${JSON.stringify(scope+' button')})]
    .find(button=>button.textContent===${JSON.stringify(text)}).click()`);
  const names = scope => s.evaluate(`[...document.querySelectorAll(${JSON.stringify(scope+' .wb-case-name')})].map(button=>button.textContent)`);
  try {
    await s.wait('window.studio?.store.get().server','Studio');
    await s.evaluate(`(async () => {
      const meta=await studio.api.get('/api/studio/adaptor',{id:'paraview',version:'schemaxis/1'});
      const item=meta.addCatalogue.items.find(item=>item.operation==='extractBlock');
      const {configureOperation}=await import('/windows/workbench/operation-form.mjs');
      window.root={version:'schemaxis/1',nodes:[{id:'sourceA',filter:'sphere'},{id:'sourceB',filter:'sphere'}],scenes:[]};
      const headers={available:true,regions:['internalMesh','Inlet']};
      const shared={get:()=>headers,subscribe:()=>()=>{},load:async()=>headers};
      const post=studio.api.post.bind(studio.api),wait=studio.api.waitForJob.bind(studio.api);
      studio.api.post=async(path,body)=>path==='/api/inspect-input'?{job:'choices_'+body.node}:post(path,body);
      studio.api.waitForJob=async id=>id.startsWith('choices_')?{result:{assemblies:{Hierarchy:[
        {depth:1,label:'native_'+id.slice(8),parent:'/Root',selector:'/Root/native'}]}}}:wait(id);
      void configureOperation(studio,item,meta.addCatalogue.definitions,()=>root,undefined,
        {selected:'sourceA',caseData:shared}).then(result=>window.result=result);
    })()`);
    await s.wait('document.querySelector(".operation-dialog")','settings');
    assert.deepEqual(await names('.operation-form > .operation-field'),['Inlet','internalMesh']);
    await click('Select All','.operation-form > .operation-field');
    assert.equal(await s.evaluate(`document.querySelectorAll('.operation-form > .operation-field .reader-choices [aria-pressed=true]').length`),2);
    await click('Deselect All','.operation-form > .operation-field');
    // Activate with nothing selected, exactly as reported by the user.
    assert.match(await s.evaluate('document.querySelector(".dialog-header h3").textContent'),/Single instance/);
    await click('Switch to multi-mode');
    assert.equal(await s.evaluate('document.querySelectorAll(".multi-mode-row").length'),1);
    assert.match(await s.evaluate('document.querySelector(".dialog-header h3").textContent'),/Multi-mode/);
    assert.equal(await s.evaluate('document.querySelector(".operation-form > .operation-field").hidden'),true);
    assert.equal(await s.evaluate('getComputedStyle(document.querySelector(".operation-top")).display'),'none');
    assert.ok(!await s.evaluate('document.querySelector(".operation-dialog").innerText.toLowerCase().includes("master")'));
    assert.equal(await s.evaluate('document.querySelector(".multi-mode-row-editor").hidden'),false);
    assert.deepEqual(await names('.multi-mode-row'),['Inlet','internalMesh']);
    assert.match(await s.evaluate('document.querySelector(".multi-mode-summary-items").textContent'),/No blocks selected/);
    await click('Select All','.multi-mode-row');
    assert.match(await s.evaluate('document.querySelector(".multi-mode-summary-items").textContent'),/Inlet.*internalMesh/);
    await click('Deselect All','.multi-mode-row');
    assert.match(await s.evaluate('document.querySelector(".multi-mode-summary-items").textContent'),/No blocks selected/);
    await click('internalMesh','.multi-mode-row');
    assert.match(await s.evaluate('document.querySelector(".multi-mode-summary-items").textContent'),/internalMesh/);
    await click('Ask the application','.multi-mode-row');
    await s.wait(`document.querySelector('.multi-mode-row .wb-case-name')?.textContent==='native_sourceA'`,'native choices');
    assert.deepEqual(await names('.multi-mode-row'),['native_sourceA']);
    await click('Load names','.multi-mode-row');
    assert.deepEqual(await names('.multi-mode-row'),['native_sourceA'],'header reload keeps native input choices');
    await click('Add instance');
    assert.deepEqual(await names('.multi-mode-row:nth-child(2)'),['native_sourceA']);
    await click('native_sourceA','.multi-mode-row:nth-child(2)');
    // Full properties stage only this instance; changing its input seeds the
    // appropriate choices and applying returns to the same live quick row.
    await click('Properties…','.multi-mode-row:nth-child(2)');
    await s.wait('document.querySelectorAll(".operation-dialog").length===2','instance properties');
    const properties='.dialog-backdrop:last-child';
    assert.equal(await s.evaluate(`document.querySelector(${JSON.stringify(properties+' .dialog-action small')}).textContent`),'Return to multi-mode');
    await s.evaluate(`(() => {const dialog=document.querySelector(${JSON.stringify(properties)});
      const name=dialog.querySelector('[aria-label="extractBlock.id"]');name.value='secondExtract';
      name.dispatchEvent(new Event('input',{bubbles:true}));
      const input=dialog.querySelector('[aria-label="extractBlock.inputs.input"]');input.value='sourceB';
      input.dispatchEvent(new Event('change',{bubbles:true}));})()`);
    assert.ok(!(await names(properties)).includes('native_sourceA'),'old input choices cleared');
    await click('Ask the application',properties);
    await s.wait(`document.querySelector('.dialog-backdrop:last-child .wb-case-name')?.textContent==='native_sourceB'`,'second input choices');
    await click('Delete',properties+' .reader-entry');
    await click('native_sourceB',properties);
    await click('Apply changes',properties+' .dialog-footer');
    await s.wait('document.querySelectorAll(".operation-dialog").length===1','applied instance properties');
    assert.equal(await s.evaluate('document.querySelectorAll(".multi-mode-summary-name")[1].textContent'),'secondExtract');
    assert.deepEqual(await names('.multi-mode-row:nth-child(2)'),['native_sourceB']);
    assert.deepEqual(await names('.multi-mode-row:nth-child(1)'),['native_sourceA']);
    assert.equal(await s.evaluate('root.nodes.length'),2,'properties are local until the outer batch applies');
    // Changing one instance never changes the defaults of a later addition.
    await click('Add instance');
    assert.deepEqual(await names('.multi-mode-row:nth-child(3)'),['native_sourceA']);
    await click('native_sourceA','.multi-mode-row:nth-child(3)');
    await click('Properties…','.multi-mode-row:nth-child(3)');
    await s.wait('document.querySelectorAll(".operation-dialog").length===2','new instance properties');
    assert.equal(await s.evaluate(`document.querySelector(${JSON.stringify(properties+' [aria-label="extractBlock.inputs.input"]')}).value`),'sourceA');
    await click('Cancel',properties+' .dialog-footer');
    await s.wait('document.querySelectorAll(".operation-dialog").length===1','return to rows');
    await click('Apply instances');
    await s.wait('window.result','saved batch');
    const saved=await s.evaluate('result.inserts.at(-1).values');
    assert.deepEqual(saved.map(node=>node.inputs.input),['sourceA','sourceB','sourceA']);
    assert.deepEqual(saved.map(node=>node.options.selectors),[['//internalMesh'],['//native_sourceB'],['//native_sourceA']]);
    assert.equal(saved[1].id,'secondExtract');
    assert.deepEqual(s.exceptions,[]);
    assert.deepEqual(s.consoleErrors,[]);
  } finally {await s.close();}
});

test('multi-mode gives the available names a generous viewport without trapping the form controls', {timeout:120000}, async () => {
  const s=await launch({provider:'paraview',width:1440,height:960});
  try {
    await s.wait('window.studio?.store.get().server','Studio');
    await s.evaluate(`(async()=>{
      const meta=await studio.api.get('/api/studio/adaptor',{id:'paraview',version:'schemaxis/1'});
      const item=meta.addCatalogue.items.find(item=>item.operation==='extractBlock');
      const {configureOperation}=await import('/windows/workbench/operation-form.mjs');
      const headers={available:true,regions:Array.from({length:29},(_,i)=>'wheels_'+i+'_AMI_slider_slave')};
      const shared={get:()=>headers,subscribe:()=>()=>{},load:async()=>headers};
      void configureOperation(studio,item,meta.addCatalogue.definitions,
        ()=>({version:'schemaxis/1',nodes:[{id:'source',filter:'sphere'}],scenes:[]}),undefined,
        {selected:'source',caseData:shared});
    })()`);
    await s.wait('document.querySelector(".operation-dialog")','settings');
    await s.evaluate(`[...document.querySelectorAll('.operation-dialog button')].find(b=>b.textContent==='Switch to multi-mode').click();
      [...document.querySelectorAll('.operation-dialog button')].find(b=>b.textContent==='Add instance').click()`);
    const layout=()=>s.evaluate(`(()=>{
      const row=document.querySelector('.multi-mode-row.expanded'),names=row.querySelector('.reader-choices');
      const panel=row.querySelector('.reader-available'),list=document.querySelector('.multi-mode-rows');
      const rect=names.getBoundingClientRect(),edge=list.getBoundingClientRect();
      return {height:names.clientHeight,contentHeight:names.scrollHeight,panelHeight:panel.clientHeight,
        rowHeight:row.clientHeight,listHeight:list.clientHeight,visible:Math.min(rect.bottom,edge.bottom)-Math.max(rect.top,edge.top),
        count:names.querySelectorAll('.wb-case-name').length,
        footer:document.querySelector('.operation-dialog > .dialog-footer').getBoundingClientRect().bottom};
    })()`);
    await s.evaluate(`document.querySelector('.multi-mode-row.expanded .reader-available').scrollIntoView({block:'center'})`);
    const roomy=await layout();
    assert.equal(roomy.count,29);
    assert.ok(roomy.height>=200 || roomy.height>=roomy.contentHeight,'show every name when the set fits; otherwise reserve a generous viewport');
    assert.ok(roomy.visible>=Math.min(200,roomy.contentHeight),JSON.stringify(roomy));
    assert.ok(roomy.panelHeight>roomy.height+70,'headings do not consume the names viewport');
    assert.ok(roomy.footer<960,'Apply stays inside the viewport');
    if(process.env.SCHEMAXIS_BLOCK_SPACE_SCREENSHOT) await s.screenshot(process.env.SCHEMAXIS_BLOCK_SPACE_SCREENSHOT);
    await s.send('Emulation.setDeviceMetricsOverride',{width:600,height:700,deviceScaleFactor:1,mobile:false});
    await s.evaluate(`document.querySelector('.multi-mode-row.expanded .reader-available').scrollIntoView({block:'center'})`);
    const narrow=await layout();
    assert.ok(narrow.height>=180,JSON.stringify(narrow));
    assert.ok(narrow.visible>=180,JSON.stringify(narrow));
    assert.ok(narrow.contentHeight>narrow.height,'larger sets scroll within the names viewport');
    assert.ok(narrow.footer<700,'Apply remains visible on a shorter screen');
    await s.evaluate(`(()=>{const names=document.querySelector('.multi-mode-row.expanded .reader-choices');names.scrollTop=names.scrollHeight;})()`);
    const last='.multi-mode-row.expanded .reader-choices .wb-case-name:last-child';
    await s.evaluate(`document.querySelector(${JSON.stringify(last)}).scrollIntoView({block:'nearest'})`);
    await s.clickSelector(last);
    assert.equal(await s.evaluate(`document.querySelector(${JSON.stringify(last)}).getAttribute('aria-pressed')`),'true');
    await s.clickSelector('.operation-dialog > .dialog-footer button:first-child');
    await s.wait('!document.querySelector(".operation-dialog")','Cancel remains accessible');
    assert.deepEqual(s.exceptions,[]);
    assert.deepEqual(s.consoleErrors,[]);
  } finally {await s.close();}
});
