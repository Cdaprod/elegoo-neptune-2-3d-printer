/* Browser acceptance: native Orca stages, failure recovery and gallery facets at 1280x400.
 * All submission records below are simulated. This test never sends printer writes. */
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const base=process.env.HMI_BASE_URL||'http://127.0.0.1:8000';

(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox','--enable-unsafe-swiftshader','--use-angle=swiftshader']});
 try{
  const page=await browser.newPage({viewport:{width:1280,height:400},hasTouch:true});
  const errors=[],writes=[];
  page.on('pageerror',error=>errors.push(error.message));
  page.on('request',request=>{if(request.url().includes('/api/')&&!['GET','HEAD'].includes(request.method()))writes.push(request.url());});
  const executable='a'.repeat(64),packageSha='b'.repeat(64),legacy='c'.repeat(64);
  const filename='Neptune 2(V010_printed_parts.3mf)_0.2.gcode';
  let failStageRefresh=false, emptyQueue=false, controlsEnabled=false;
  let layerMode='valid', thumbnailRequests=0;
  let preparation=null,preparedStage=null;
  const preparationWrites=[];
  const stages=[
   {id:'1'.repeat(32),sha256:executable,filename,created_at:'2026-12-01T19:00:00Z',status:'staged_requires_compatibility_confirmation',slicer_submission_key:'orca:'+packageSha+':'+executable},
   {id:'2'.repeat(32),sha256:legacy,filename:'Legacy.gcode',created_at:'2026-11-30T19:00:00Z',status:'delivered_octoprint_local'},
  ];
  await page.route('**/api/fabrication/staging/queue',route=>failStageRefresh
   ?route.fulfill({status:503,json:{detail:'Transient read failure'}})
   :route.fulfill({json:{items:[...(emptyQueue?[]:stages),...(preparedStage?[preparedStage]:[])],preparations:preparation?[preparation]:[],usb_delivery_enabled:true}}));
  await page.route('**/api/octoprint/control/capabilities',route=>route.fulfill({json:{enabled:controlsEnabled}}));
  await page.route('**/api/fabrication/inspection/capabilities',route=>route.fulfill({json:{scheduled_pause:false,automatic_parking:false}}));
  await page.route('**/api/fabrication/artifacts/*/layers',route=>layerMode==='stall'?new Promise(resolve=>setTimeout(()=>{route.abort().catch(()=>{}).finally(resolve);},15000)):route.fulfill({json:{layer_count:layerMode==='invalid'?0:366,scheme:'orca'}}));
  await page.route('**/api/fabrication/artifacts/*/thumbnail',route=>{thumbnailRequests++;return route.fulfill({status:404,body:'No preview'});});
  await page.route('**/api/fabrication/library/executables',route=>route.fulfill({json:{items:[
   {sha256:executable,filename,ingested_at:'2026-12-01T19:00:00Z',source_packages:[{source_sha256:packageSha,plate:'1'}]},
   {sha256:legacy,filename:'Legacy.gcode',ingested_at:'2026-11-30T19:00:00Z',source_packages:[]}
  ]}}));
  await page.route('**/api/fabrication/slicer-projects',route=>route.fulfill({json:{items:[
   {sha256:packageSha,preview_sha256:'d'.repeat(64),filename:'V010_printed_parts.gcode.3mf',
    body_count:8,instance_count:11,plate_count:2,executable_count:2,
    processing_state:'complete',registered_at:'2026-12-01T19:00:00Z'}
  ]}}));
  await page.route('**/api/printer/status',route=>route.fulfill({json:{
   stale:false,connection:{connected:true,transport:'OctoPrint API'},
   print_job:{status:'unknown',source:'OctoPrint API telemetry',filename:{status:'unavailable'},
    progress_percent:{status:'unavailable'},elapsed_seconds:{status:'unavailable'}},
   telemetry:{nozzle_temperature:{status:'available',value:25},bed_temperature:{status:'available',value:24}}
  }}));
  await page.goto(base+'/hmi',{waitUntil:'domcontentloaded'});
  await page.locator('nav [data-go="print-bay"]').click();
  const bay=page.frameLocator('#print-bay-frame');
  await bay.locator('#archive-stage-cards .incoming-queue-item').first().waitFor();
  const names=await bay.locator('#archive-stage-cards .incoming-queue-item').allTextContents();
  assert.ok(names[0].includes('V010'),names.join(', '));
  await bay.locator('#bay-mode-incoming[aria-pressed="true"]').waitFor();
  await bay.locator('#incoming-selection:visible').waitFor();
  assert.match(await bay.locator('#incoming-title').innerText(),/V010/);
  assert.match(await bay.locator('#incoming-provenance').innerText(),/Exact submitted 3MF/);
  await bay.locator('#incoming-preview-caption').filter({hasText:/Geometry:|Interactive exact|Gallery source|G-code PNG/}).waitFor({timeout:70000});
  assert.equal(await bay.locator('#incoming-actions button').count(),3);
  const inspectExact=bay.locator('#incoming-actions').getByRole('button',{name:'Inspect exact G-code in 3D',exact:true});
  assert.equal(await inspectExact.count(),1,'Incoming submission exposes its exact archived geometry');
  assert.equal(await inspectExact.isEnabled(),true);
  assert.deepEqual(writes,[],'Geometry inspection availability does not authorize printer writes');
  assert.equal(await bay.locator('#incoming-actions .primary').isDisabled(),false);
  const incomingGeometry=await bay.locator('body').evaluate(()=>{
   const root=document.querySelector('main'),panels=['#archive-stage-cards','.incoming-preview','.incoming-review','#incoming-actions .primary'];
   const container=root.getBoundingClientRect();
   return {scrollWidth:document.documentElement.scrollWidth,clientWidth:innerWidth,scrollHeight:document.documentElement.scrollHeight,clientHeight:innerHeight,
    parts:panels.map(selector=>{const box=document.querySelector(selector).getBoundingClientRect();return {selector,left:box.left,right:box.right,top:box.top,bottom:box.bottom}}),
    root:{top:container.top,bottom:container.bottom,left:container.left,right:container.right}};
  });
  assert.ok(incomingGeometry.scrollWidth<=incomingGeometry.clientWidth+3,'incoming horizontal viewport overflow: '+JSON.stringify(incomingGeometry));
  assert.ok(incomingGeometry.scrollHeight<=incomingGeometry.clientHeight+3,'incoming vertical viewport overflow: '+JSON.stringify(incomingGeometry));
  for(const part of incomingGeometry.parts){
   assert.ok(part.left>=incomingGeometry.root.left-3&&part.right<=incomingGeometry.root.right+3&&part.top>=incomingGeometry.root.top-3&&part.bottom<=incomingGeometry.root.bottom+3,
    'Incoming control clipped: '+JSON.stringify(part));
  }
  const previewCount=thumbnailRequests;
  await page.waitForTimeout(4500);
  assert.equal(thumbnailRequests,previewCount,'Polling must not restart a settled preview');
  layerMode='invalid';
  // Review is an actual in-HMI transition, regardless of OctoPrint control readiness.
  await bay.locator('#incoming-actions .primary').click();
  await bay.locator('#incoming-selection[data-step="review"]').waitFor();
  assert.match(await bay.locator('#review-title').innerText(),/V010/);
  assert.equal(await bay.locator('#review-inspection-enabled').isChecked(),false);
  assert.equal(await bay.locator('[data-review-check]').count(),4);
  const visualChecks=await bay.locator('#review-checks .review-check').evaluateAll(labels=>labels.map(label=>{
   const art=getComputedStyle(label,'::before');
   const style=getComputedStyle(label);
   return {visual:label.dataset.visual,check:label.querySelector('input').dataset.reviewCheck,
    mask:art.maskImage,artHeight:parseFloat(art.height),artRow:art.gridRowStart,
    borderRadius:style.borderRadius,checkRow:getComputedStyle(label.querySelector('input')).gridRowStart};
  }));
  assert.deepEqual(visualChecks.map(item=>item.visual),['plate','filament','settings','supervision']);
  for(const item of visualChecks){
   assert.equal(item.visual,item.check);
   assert.match(item.mask,/data:image/);
   assert.ok(item.artHeight>=38,'Readiness illustration must have visible height');
   assert.equal(item.artRow,'1');
   assert.equal(item.checkRow,'2');
   assert.equal(item.borderRadius,'0px','Readiness region must not become separate cards');
  }
  const firstCheck=bay.locator('[data-review-check="plate"]');
  await firstCheck.check();
  assert.equal(await bay.locator('#review-confirm').isDisabled(),true,'Partial readiness cannot enable execution');
  await firstCheck.uncheck();
  assert.equal(await bay.locator('.incoming-preview').isVisible(),false);
  assert.equal(await bay.locator('#review-confirm').isDisabled(),true);
  assert.equal(await bay.locator('#review-confirm').isDisabled(),true,'Review does not bypass disabled execution controls');
  const reviewGeometry=await bay.locator('body').evaluate(()=>{
   const root=document.querySelector('main').getBoundingClientRect();
   const selectors=['#incoming-review-flow','#review-inspection-enabled','#review-confirm','#review-back'];
   return {viewport:[innerWidth,innerHeight],scroll:[document.documentElement.scrollWidth,document.documentElement.scrollHeight],
    controls:selectors.map(selector=>{const b=document.querySelector(selector).getBoundingClientRect();return {selector,x:b.x,y:b.y,right:b.right,bottom:b.bottom};}),
    root:{left:root.left,top:root.top,right:root.right,bottom:root.bottom}};
  });
  assert.ok(reviewGeometry.scroll[0]<=reviewGeometry.viewport[0]+3,'Review horizontal overflow '+JSON.stringify(reviewGeometry));
  assert.ok(reviewGeometry.scroll[1]<=reviewGeometry.viewport[1]+3,'Review vertical overflow '+JSON.stringify(reviewGeometry));
  for(const control of reviewGeometry.controls)assert.ok(
   control.x>=reviewGeometry.root.left-3&&control.right<=reviewGeometry.root.right+3&&
   control.y>=reviewGeometry.root.top-3&&control.bottom<=reviewGeometry.root.bottom+3,
   'Review control clipped '+JSON.stringify(control));
  assert.equal(await bay.locator('.incoming-head').isVisible(),false,'Review must reclaim queue space');
  assert.equal(await bay.locator('#bay-mode-switch').isVisible(),false,'Review must reclaim navigation space');
  const reviewPanel=await bay.locator('#archive-stage-panel').evaluate(panel=>{
   const outer=panel.getBoundingClientRect(),main=panel.closest('main').getBoundingClientRect();
   return {top:outer.top-main.top,height:outer.height,available:main.height,border:parseFloat(getComputedStyle(panel).borderTopWidth)};
  });
  assert.ok(reviewPanel.top<=8&&reviewPanel.height>=reviewPanel.available-12,'Review must occupy full workspace '+JSON.stringify(reviewPanel));
  assert.ok(reviewPanel.border>0,'Review must preserve parent border');
  await bay.locator('#bay-mode-archive').evaluate(button=>button.click());
  assert.equal(await bay.locator('#incoming-selection').getAttribute('data-step'),'review','Background navigation cannot abandon review');
  await bay.locator('#review-inspection-enabled').check();
  await bay.locator('#review-inspection-status').filter({hasText:'Invalid layer count'}).waitFor();
  assert.deepEqual(writes,[],'Review and inspection selection must not contact the printer');
  await bay.locator('#review-back').click();
  await bay.locator('#incoming-selection[data-step="selection"]').waitFor();
  assert.equal(await bay.locator('#bay-mode-switch').isVisible(),true,'Back restores workspace navigation');
  layerMode='stall';
  await bay.locator('#incoming-actions .primary').click();
  await bay.locator('#review-inspection-enabled').check();
  await bay.locator('#review-inspection-status').filter({hasText:'Timed out after 10 seconds'}).waitFor({timeout:13000});
  assert.equal(await bay.locator('#review-confirm').isDisabled(),true);
  layerMode='valid';
  await bay.locator('#review-diagnostic-retry:enabled').click();
  await bay.locator('#review-inspection-status[data-state="unavailable"]').waitFor();
  assert.equal(await bay.locator('#review-diagnostic-retry').isVisible(),false);
  assert.equal(await bay.locator('#review-confirm').isDisabled(),true);
  await bay.locator('#review-back').click();
  await page.waitForTimeout(750); // allow the parent HMI to restore the iframe size
  if(await bay.locator('#archive-stage-cards .incoming-queue-item').count()<2){
   await bay.locator('#incoming-next').click();
   await bay.locator('#archive-stage-cards .incoming-queue-item').first().click();
  }else await bay.locator('#archive-stage-cards .incoming-queue-item').nth(1).click();
  assert.match(await bay.locator('#incoming-title').innerText(),/Legacy/);
  assert.match(await bay.locator('#incoming-provenance').innerText(),/unverified/i);
  if(await bay.locator('#incoming-prev').isEnabled())await bay.locator('#incoming-prev').click();
  await bay.locator('#archive-stage-cards .incoming-queue-item').first().click();
  assert.match(await bay.locator('#incoming-title').innerText(),/V010/);
  await bay.locator('#bay-mode-archive').click();
  await bay.locator('.candidate-item').first().waitFor();
  assert.match(await bay.locator('.candidate-item').first().innerText(),/Queued in Print Bay/);
  assert.match(await bay.locator('#live-job').innerText(),/Printer connected · no verified active print/);
  const bounds=await bay.locator('body').evaluate(()=>({
   height:document.documentElement.scrollHeight,viewportHeight:innerHeight,
   width:document.documentElement.scrollWidth,viewportWidth:innerWidth
  }));
  assert.ok(bounds.height<=bounds.viewportHeight+3,'Print Bay clips viewport: '+JSON.stringify(bounds));
  assert.ok(bounds.width<=bounds.viewportWidth+3,'Print Bay overflows horizontally: '+JSON.stringify(bounds));
  // Modal regression: scoped archive retains its original grid during selection and dismissal.
  const plateA='d'.repeat(64),plateB='f'.repeat(64),geometryRequests=[];
  const fixtureGeometry=await (await page.request.get(base+'/api/hmi/model-geometry?path=Display-bracket.gcode')).json();
  await page.route('**/api/fabrication/library/executables?package_sha='+packageSha,route=>route.fulfill({json:{items:[
   {sha256:executable,filename,source_packages:[{source_sha256:packageSha,plate:'1'}]},
   {sha256:legacy,filename:'Second plate.gcode',source_packages:[{source_sha256:packageSha,plate:'2'}]}
  ]}}));
  await page.route('**/api/fabrication/slicer-projects/'+packageSha+'/plates',route=>route.fulfill({json:{package_sha:packageSha,plates:[
   {id:'1',name:'Enclosure',sha256:plateA,executables:[{sha256:executable}]},
   {id:'2',name:'Knobs',sha256:plateB,executables:[{sha256:legacy}]}
  ]}}));
  await page.route('**/api/model-registry/artifacts/*/geometry',route=>{
   geometryRequests.push(new URL(route.request().url()).pathname.split('/').at(-2));
   return route.fulfill({json:fixtureGeometry});
  });
  await page.evaluate(sha=>document.querySelector('#print-bay-frame').contentWindow.postMessage({type:'neptune:focus-package',sha256:sha,plate:''},location.origin),packageSha);
  await bay.locator('#browse-build-plates:visible').waitFor();
  const layout=()=>bay.locator('body').evaluate(()=>Object.fromEntries(['main','#candidate-panel','#candidate-list','#candidate-scope'].map(selector=>{
   const el=document.querySelector(selector),r=el.getBoundingClientRect();return [selector,[r.x,r.y,r.width,r.height].map(Math.round)];
  })));
  const archiveBefore=await layout();
  const archiveText=await bay.locator('#candidate-list').innerText();
  await bay.locator('#browse-build-plates').click();
  const modal=bay.locator('dialog.project-plate-dialog[open]');
  await modal.locator('canvas').waitFor();
  assert.equal(await modal.getByRole('button',{name:'Show sliced G-code',exact:true}).isVisible(),true);
  assert.equal(await bay.locator('#archive-plate-navigation').count(),0);
  await modal.getByRole('button',{name:'Plate 2 · Knobs',exact:true}).click();
  await modal.locator('canvas').waitFor();
  assert.equal(await modal.locator('canvas').count(),1);
  assert.ok(geometryRequests.includes(plateA)&&geometryRequests.includes(plateB),'Each selected plate must request its exact geometry');
  await modal.getByRole('button',{name:'Close',exact:true}).click();
  await modal.waitFor({state:'detached'});
  assert.deepEqual(await layout(),archiveBefore,'Closing modal must restore identical archive bounds');
  assert.equal(await bay.locator('#candidate-list').innerText(),archiveText,'Dismissal must not apply selection');
  await bay.locator('#browse-build-plates').click();
  await modal.getByRole('button',{name:'Plate 2 · Knobs',exact:true}).click();
  await modal.getByRole('button',{name:'Show sliced G-code',exact:true}).click();
  await bay.locator('#candidate-scope').filter({hasText:'Plate 2'}).waitFor();
  assert.match(await bay.locator('#candidate-list').innerText(),/Second plate/);
  assert.deepEqual(writes,[],'Plate browsing and selection are read-only');
  await bay.locator('#clear-candidate-filter').click();
  await bay.locator('#browse-build-plates').waitFor({state:'hidden'});
  failStageRefresh=true;
  await bay.locator('#refresh-candidates').click();
  await bay.locator('#bay-mode-incoming').click();
  await bay.locator('#archive-error:not([hidden])').waitFor();
  assert.equal(await bay.locator('#archive-stage-cards .incoming-queue-item').count(),1,'Transient failure discarded visible queue item');
  assert.match(await bay.locator('#incoming-page').innerText(),/1 \/ 2/,'Transient failure discarded queued pages');
  assert.equal(await bay.locator('#incoming-actions .primary').isDisabled(),true);
  failStageRefresh=false;
  controlsEnabled=true;
  await bay.locator('#archive-error').waitFor({state:'hidden',timeout:12000});
  await bay.locator('#incoming-actions .primary:enabled').waitFor({timeout:12000});
  await bay.locator('#incoming-actions .primary').click();
  await bay.locator('#incoming-selection[data-step="review"]').waitFor();
  assert.equal(await bay.locator('#review-inspection-enabled').isChecked(),false);
  assert.equal(await bay.locator('#review-confirm').isDisabled(),true,'Physical readiness is required');
  for(const check of await bay.locator('[data-review-check]').all())await check.check();
  await bay.locator('#review-confirm:enabled').waitFor({timeout:12000});
  if(process.env.HMI_SCREENSHOT_DIR){
   const fs=require('node:fs');fs.mkdirSync(process.env.HMI_SCREENSHOT_DIR,{recursive:true});
   await page.screenshot({path:process.env.HMI_SCREENSHOT_DIR+'/hmi-print-review-1280x400.png'});
  }
  controlsEnabled=false;
  await bay.locator('#review-confirm:disabled').waitFor({timeout:12000});
  assert.deepEqual(writes,[],'Opening review never performs a printer write');
  await bay.locator('#review-back').click();
  await bay.locator('#bay-mode-cad').click();
  assert.equal(await bay.locator('#candidate-panel:visible').count(),0);
  assert.equal(await bay.locator('#archive-stage-panel:visible').count(),0);
  await bay.locator('#bay-mode-incoming').click();
  await bay.locator('#incoming-selection:visible').waitFor();
  emptyQueue=true;
  await bay.locator('#incoming-title').filter({hasText:'No incoming submission'}).waitFor({timeout:12000});
  assert.equal(await bay.locator('#incoming-actions button').count(),0);
  await page.locator('nav [data-go="models"]').click();
  await page.locator('#models .model').first().waitFor();
  assert.equal(await page.locator('#view-models>.models-head').count(),1);
  assert.equal(await page.locator('#gallery-facets').count(),0);
  const toolbar=await page.locator('#view-models .models-head').evaluate(el=>({
   height:el.getBoundingClientRect().height,scrollWidth:el.scrollWidth,clientWidth:el.clientWidth,
   controls:[...el.children].filter(child=>getComputedStyle(child).display!=='none').map(child=>({id:child.id||child.className,left:child.getBoundingClientRect().left,right:child.getBoundingClientRect().right}))
  }));
  assert.ok(toolbar.height<=44,'Gallery toolbar expanded to multiple rows '+JSON.stringify(toolbar));
  assert.ok(toolbar.scrollWidth<=toolbar.clientWidth+3,'Gallery toolbar horizontal overflow '+JSON.stringify(toolbar));
  await page.locator('.gallery-actions summary').click();
  await page.locator('#refresh-files:visible').waitFor();
  await page.locator('.gallery-actions summary').click();
  await page.waitForFunction(()=>document.querySelectorAll('#models .model').length===3);
  await page.locator('#gallery-type').selectOption('project');
  assert.equal(await page.locator('#models .model:visible').count(),1);
  await page.locator('#gallery-type').selectOption('gcode');
  assert.equal(await page.locator('#models .model:visible').count(),2);
  await page.locator('#gallery-source').selectOption('printer');
  assert.equal(await page.locator('#models .model:visible').count(),0);
  await page.locator('#gallery-source').selectOption('archive');
  assert.equal(await page.locator('#models .model:visible').count(),2);
  await page.locator('#gallery-sort').selectOption('name');
  assert.match(await page.locator('#models .model:visible').first().innerText(),/Legacy/);
  assert.deepEqual(writes,[],'Browser tests must not dispatch any printer or archive mutation');
  assert.deepEqual(errors,[]);
  // Real Gallery control -> simulated persistent preparation -> independent incoming modal.
  await page.route('**/api/fabrication/slicer-projects/'+packageSha+'/prepare',route=>{
   preparationWrites.push('prepare');
   preparation={package_sha:packageSha,filename:'V010_printed_parts.gcode.3mf',created_at:'2026-12-17T00:00:00Z'};
   return route.fulfill({json:preparation});
  });
  await page.route('**/api/fabrication/slicer-projects/'+packageSha+'/prepare/*',route=>{
   assert.equal(route.request().url().split('/').at(-1),'2');
   preparationWrites.push('plate:2');
   preparedStage={id:'3'.repeat(32),sha256:legacy,package_sha:packageSha,plate_id:'2',filename:'Second plate.gcode',status:'staged_requires_compatibility_confirmation',created_at:'2026-12-17T00:00:00Z'};
   preparation=null;
   return route.fulfill({json:preparedStage});
  });
  await page.locator('#gallery-source').selectOption('archive');
  await page.locator('#gallery-type').selectOption('project');
  await page.locator('#models .model:visible').first().click();
  await page.locator('#prepare-package:visible').click();
  await page.locator('#inspector-status').filter({hasText:'Sent to Incoming Print Jobs'}).waitFor();
  assert.deepEqual(preparationWrites,['prepare']);
  await page.locator('#prepare-package').click();
  await page.locator('#prepare-package:enabled').waitFor();
  assert.deepEqual(preparationWrites,['prepare','prepare']);
  await page.locator('#inspector-close').click();
  await page.locator('#model-inspector').waitFor({state:'hidden'});
  await page.locator('nav [data-go="print-bay"]').click();
  await bay.locator('#incoming-title').filter({hasText:'V010_printed_parts.gcode.3mf'}).waitFor();
  const incomingBounds=()=>bay.locator('#incoming-selection').evaluate(el=>{const r=el.getBoundingClientRect();return [r.x,r.y,r.width,r.height];});
  assert.equal(await bay.locator('[data-stage-id="prepare:'+packageSha+'"]').count(),1,'Repeated intent must render one queue entry');
  const beforeModal=await incomingBounds();
  await bay.locator('#incoming-actions .primary').click();
  await modal.waitFor();
  await modal.getByRole('button',{name:'Plate 2 · Knobs',exact:true}).click();
  const applyBounds=await modal.getByRole('button',{name:'Prepare selected plate'}).boundingBox();
  assert.ok(applyBounds&&applyBounds.height>=44&&applyBounds.y+applyBounds.height<=400,'Plate action must be visible and touchable');
  if(process.env.HMI_SCREENSHOT_DIR)await page.screenshot({path:process.env.HMI_SCREENSHOT_DIR+'/hmi-plate-selection-1280x400.png'});
  await modal.getByRole('button',{name:'Close',exact:true}).click();
  await modal.waitFor({state:'detached'});
  await page.waitForTimeout(500);
  assert.deepEqual(await incomingBounds(),beforeModal);
  assert.deepEqual(preparationWrites,['prepare','prepare'],'Cancellation must not resolve preparation');
  await bay.locator('#incoming-actions .primary').click();
  await modal.getByRole('button',{name:'Plate 2 · Knobs',exact:true}).click();
  await modal.getByRole('button',{name:'Prepare selected plate',exact:true}).click();
  await bay.locator('#incoming-selection[data-step="review"]').waitFor();
  assert.match(await bay.locator('#review-title').innerText(),/Second plate/);
  assert.match(await bay.locator('#review-artifact').innerText(),new RegExp(legacy.slice(0,20)));
  assert.equal(await bay.locator('#review-confirm').isDisabled(),true);
  assert.deepEqual(preparationWrites,['prepare','prepare','plate:2']);
  assert.equal(await bay.locator('[data-stage-id="prepare:'+packageSha+'"]').count(),0);
  assert.equal(await bay.locator('[data-review-check]:checked').count(),0);
  assert.equal(await bay.locator('#review-inspection-enabled').isChecked(),false);
  assert.ok(writes.every(url=>url.includes('/slicer-projects/'+packageSha+'/prepare')),'Only simulated preparation writes are allowed');
  await bay.locator('#review-back').click();
  assert.match(await bay.locator('#incoming-provenance').innerText(),/Plate 2/);
  preparedStage=null;
  // Positive execution lifecycle uses mocked HTTP responses ONLY; no physical printer is reachable.
  const stageWrites=[];
  await page.route('**/api/fabrication/staging/*/deliver',route=>{
   stageWrites.push('deliver');
   return route.fulfill({json:{stage_id:'1'.repeat(32),sha256:executable,selected:false,print_started:false}});
  });
  await page.route('**/api/fabrication/staging/*/start',route=>{
   stageWrites.push('start');
   return route.fulfill({json:{stage_id:'1'.repeat(32),sha256:executable,accepted:true,print_start_requested:true}});
  });
  emptyQueue=false;controlsEnabled=true;
  await page.locator('nav [data-go="print-bay"]').click();
  await bay.locator('#incoming-title').filter({hasText:'V010'}).waitFor({timeout:12000});
  await bay.locator('#archive-stage-cards .incoming-queue-item').first().waitFor({timeout:12000});
  await bay.locator('#incoming-actions .primary').click();
  await bay.locator('#incoming-selection[data-step="review"]').waitFor();
  assert.equal(await bay.locator('#review-inspection-enabled').isChecked(),false);
  assert.equal(await bay.locator('#review-confirm').isDisabled(),true,'Physical readiness is required');
  for(const check of await bay.locator('[data-review-check]').all())await check.check();
  await bay.locator('#review-confirm:enabled').waitFor({timeout:12000});
  assert.deepEqual(stageWrites,[],'Readiness acknowledgment alone must not start printing');
  await bay.locator('#review-confirm').click();
  await bay.locator('#review-monitor:not([hidden])').waitFor();
  assert.deepEqual(stageWrites,['deliver','start'],'Verified delivery precedes the single explicit start');
  assert.match(await bay.locator('#review-monitor').innerText(),/not yet confirmed/i);
  assert.deepEqual(errors,[]);
  // Separate stand-alone appliance fixture avoids unrelated parent telemetry messages.
  const inspection=await browser.newPage({viewport:{width:1280,height:240},hasTouch:true});
  const inspectionWrites=[],inspectionErrors=[];
  inspection.on('pageerror',error=>inspectionErrors.push(error.message));
  const digest='e'.repeat(40),path='verified-local.gcode';
  let liveState='printing',liveIdentity=true;
  const pagingStages=Array.from({length:8},(_,i)=>({
   id:String(i+1).repeat(32),sha256:String(i+1).repeat(64),filename:'Fixture '+(i+1)+'.gcode',
   created_at:'2026-12-'+String(12-i).padStart(2,'0')+'T00:00:00Z',status:'delivered_octoprint_local'
  }));
  await inspection.route('**/api/fabrication/staging/queue',route=>route.fulfill({json:{items:pagingStages,usb_delivery_enabled:true}}));
  await inspection.route('**/api/fabrication/library/executables',route=>route.fulfill({json:{items:pagingStages.map(item=>({...item,ingested_at:item.created_at,source_packages:[]}))}}));
  await inspection.route('**/api/octoprint/control/capabilities',route=>route.fulfill({json:{enabled:true}}));
  await inspection.route('**/api/printer/status',route=>route.fulfill({json:{
   stale:false,data_age_seconds:0,connection:{connected:true,transport:'OctoPrint API'},
   telemetry:{connection_transport:'usb',printer_state:{value:liveState},print_active:{value:true},
    content_identity:{status:liveIdentity?'available':'unavailable',value:{algorithm:'sha1',origin:'local',path,digest}}},
   print_job:{status:liveState,filename:{status:'available',value:path}}
  }}));
  await inspection.route('**/api/octoprint/control',route=>{
   const body=route.request().postDataJSON();
   inspectionWrites.push(body);
   liveState=body.operation==='cancel'?'idle':body.operation==='pause'?'paused':'printing';
   return route.fulfill({json:{accepted:true,verified_complete:false}});
  });
  await inspection.route('**/api/fabrication/inspection/active',route=>route.fulfill({json:{
   available:true,filename:path,automatic_parking:true,current_layer:12,layer_count:165,
   scheduled_after_layers:[20],service:{filename:path,available_modes:['inspection','cleaning','maintenance'],resume_blocked:false}
  }}));
  await inspection.goto(base+'/print-bay?presentation=hmi');
  const action=inspection.locator('#inspection-action');
  await inspection.locator('#inspection-action:enabled').waitFor();
  assert.equal(await action.innerText(),'Pause');
  assert.deepEqual(inspectionWrites,[]);
  const queue=inspection.locator('#archive-stage-cards');
  await inspection.locator('#incoming-next:enabled').waitFor();
  const firstQueue=await queue.innerText();
  await inspection.locator('#incoming-next').click();
  assert.notEqual(await queue.innerText(),firstQueue);
  await inspection.locator('#incoming-prev').click();
  assert.equal(await queue.innerText(),firstQueue);
  await inspection.locator('#bay-mode-archive').click();
  await inspection.locator('#archive-next:enabled').waitFor();
  const firstArchive=await inspection.locator('#candidate-list').innerText();
  await inspection.locator('#archive-next').click();
  assert.notEqual(await inspection.locator('#candidate-list').innerText(),firstArchive);
  await inspection.locator('#archive-prev').click();
  assert.equal(await inspection.locator('#candidate-list').innerText(),firstArchive);
  const panes=await inspection.locator('#candidate-list').evaluate(el=>({
   width:el.scrollWidth,clientWidth:el.clientWidth,height:el.scrollHeight,clientHeight:el.clientHeight
  }));
  assert.ok(panes.width<=panes.clientWidth+2&&panes.height<=panes.clientHeight+2,JSON.stringify(panes));
  const candidateControls=await inspection.locator('#candidate-list').evaluate(el=>{
   const bounds=el.getBoundingClientRect();
   return [...el.querySelectorAll('.candidate-preview-group>button')].map(button=>{
    const rect=button.getBoundingClientRect();
    return {label:button.textContent,inside:rect.left>=bounds.left-2&&rect.right<=bounds.right+2&&rect.top>=bounds.top-2&&rect.bottom<=bounds.bottom+2,height:rect.height};
   });
  });
  assert.ok(candidateControls.length>0);
  assert.ok(candidateControls.every(control=>control.inside&&control.height>=44),JSON.stringify(candidateControls));
  await inspection.locator('#bay-mode-incoming').click();
  const menu=inspection.locator('#inspection-schedule-menu');
  await menu.waitFor({state:'visible'});
  await menu.locator('summary').click();
  const geometry=await menu.locator('.schedule-options').evaluate(el=>{
   const bounds=node=>{const r=node.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,height:r.height};};
   return {width:innerWidth,height:innerHeight,box:bounds(el),
    scroll:[el.scrollWidth,el.clientWidth,el.scrollHeight,el.clientHeight],
    actions:[...el.querySelectorAll('button,input')].filter(n=>n.getClientRects().length).map(bounds)};
  });
  assert.ok(geometry.box.left>=0&&geometry.box.right<=geometry.width+1&&geometry.box.bottom<=geometry.height+1,JSON.stringify(geometry));
  assert.ok(geometry.scroll[0]<=geometry.scroll[1]+1&&geometry.scroll[2]<=geometry.scroll[3]+1,JSON.stringify(geometry));
  for(const action of geometry.actions)assert.ok(action.height>=43&&action.bottom<=geometry.height+1,JSON.stringify(action));
  await menu.locator('summary').click();
  assert.deepEqual(inspectionWrites,[],'Opening pause options is read-only');
  inspection.once('dialog',dialog=>dialog.dismiss());
  await action.click();
  assert.deepEqual(inspectionWrites,[]);
  await inspection.locator('#inspection-action:enabled').waitFor({timeout:12000});
  inspection.once('dialog',dialog=>dialog.accept());
  await action.click();
  await inspection.locator('#inspection-action[data-operation="resume"]:enabled').waitFor({timeout:12000});
  assert.deepEqual(inspectionWrites[0],{operation:'pause',confirmation:'CONFIRM PAUSE',attended:true,power_switch_reachable:true,expected_job:{path,digest}});
  inspection.once('dialog',dialog=>dialog.accept());
  await action.click();
  await inspection.locator('#inspection-action[data-operation="pause"]:enabled').waitFor({timeout:12000});
  assert.equal(inspectionWrites[1].operation,'resume');
  assert.equal(inspectionWrites.length,2);
  inspection.once('dialog',dialog=>dialog.accept());
  await inspection.locator('#cancel-active-print:enabled').click();
  await inspection.waitForFunction(()=>document.querySelector('#cancel-active-print').hidden,{timeout:12000});
  assert.deepEqual(inspectionWrites[2],{operation:'cancel',confirmation:'CONFIRM CANCEL',attended:true,power_switch_reachable:true,expected_job:{path,digest}});
  assert.equal(inspectionWrites.length,3);
  liveIdentity=false;
  await action.waitFor({state:'hidden',timeout:12000});
  assert.deepEqual(inspectionErrors,[]);
  await inspection.close();
  console.log('Orca review, bounded artwork, mocked start and exact-job pause/resume/cancel passed');
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
