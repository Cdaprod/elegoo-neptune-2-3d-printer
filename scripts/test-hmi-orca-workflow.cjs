/* Browser acceptance: native Orca stages, failure recovery and gallery facets at 1280x400.
 * All submission records below are simulated. This test never sends printer writes. */
const {chromium}=require('playwright');
const assert=require('node:assert/strict');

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
  const stages=[
   {id:'1'.repeat(32),sha256:executable,filename,created_at:'2026-12-01T19:00:00Z',status:'staged_requires_compatibility_confirmation',slicer_submission_key:'orca:'+packageSha+':'+executable},
   {id:'2'.repeat(32),sha256:legacy,filename:'Legacy.gcode',created_at:'2026-11-30T19:00:00Z',status:'delivered_octoprint_local'},
  ];
  await page.route('**/api/fabrication/staging/queue',route=>failStageRefresh
   ?route.fulfill({status:503,json:{detail:'Transient read failure'}})
   :route.fulfill({json:{items:emptyQueue?[]:stages,usb_delivery_enabled:true}}));
  await page.route('**/api/octoprint/control/capabilities',route=>route.fulfill({json:{enabled:controlsEnabled}}));
  await page.route('**/api/fabrication/artifacts/*/thumbnail',route=>route.fulfill({status:404,body:'No preview'}));
  await page.route('**/api/fabrication/library/executables',route=>route.fulfill({json:{items:[
   {sha256:executable,filename,ingested_at:'2026-12-01T19:00:00Z',source_packages:[{source_sha256:packageSha,plate:'1'}]},
   {sha256:legacy,filename:'Legacy.gcode',ingested_at:'2026-11-30T19:00:00Z',source_packages:[]}
  ]}}));
  await page.route('**/api/fabrication/slicer-projects',route=>route.fulfill({json:{items:[
   {sha256:packageSha,preview_sha256:'d'.repeat(64),filename:'V010_printed_parts.gcode.3mf',
    body_count:8,instance_count:11,plate_count:1,executable_count:1,
    processing_state:'complete',registered_at:'2026-12-01T19:00:00Z'}
  ]}}));
  await page.route('**/api/printer/status',route=>route.fulfill({json:{
   stale:false,connection:{connected:true,transport:'OctoPrint API'},
   print_job:{status:'unknown',source:'OctoPrint API telemetry',filename:{status:'unavailable'},
    progress_percent:{status:'unavailable'},elapsed_seconds:{status:'unavailable'}},
   telemetry:{nozzle_temperature:{status:'available',value:25},bed_temperature:{status:'available',value:24}}
  }}));
  await page.goto('http://127.0.0.1:8000/hmi',{waitUntil:'domcontentloaded'});
  await page.locator('nav [data-go="print-bay"]').click();
  const bay=page.frameLocator('#print-bay-frame');
  await bay.locator('#archive-stage-cards .incoming-queue-item').first().waitFor();
  const names=await bay.locator('#archive-stage-cards .incoming-queue-item').allTextContents();
  assert.ok(names[0].includes('V010'),names.join(', '));
  await bay.locator('#bay-mode-incoming[aria-pressed="true"]').waitFor();
  await bay.locator('#incoming-selection:visible').waitFor();
  assert.match(await bay.locator('#incoming-title').innerText(),/V010/);
  assert.match(await bay.locator('#incoming-provenance').innerText(),/Exact submitted 3MF/);
  await bay.locator('#incoming-preview-caption').filter({hasText:'Preview unavailable'}).waitFor();
  assert.equal(await bay.locator('#incoming-actions button').count(),2);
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
  // Review is an actual in-HMI transition, regardless of OctoPrint control readiness.
  await bay.locator('#incoming-actions .primary').click();
  await bay.locator('#incoming-selection[data-step="review"]').waitFor();
  assert.match(await bay.locator('#review-title').innerText(),/V010/);
  assert.equal(await bay.locator('[data-review-check]').count(),4);
  assert.equal(await bay.locator('#review-confirm').isDisabled(),true);
  for(const check of await bay.locator('[data-review-check]').all())await check.check();
  assert.equal(await bay.locator('#review-confirm').isDisabled(),true,'Review does not bypass disabled execution controls');
  const reviewGeometry=await bay.locator('body').evaluate(()=>{
   const root=document.querySelector('main').getBoundingClientRect();
   const selectors=['#incoming-review-flow','#review-checks','#review-confirm','#review-back'];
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
  const cards=await bay.locator('.review-check').evaluateAll(labels=>labels.map(label=>{
   const rect=element=>{const b=element.getBoundingClientRect();return {left:b.left,right:b.right,top:b.top,bottom:b.bottom,width:b.width,height:b.height};};
   return {card:rect(label),children:[...label.querySelectorAll('input,strong,small')].map(rect)};
  }));
  for(const {card,children} of cards){
   assert.ok(card.height>=44,'Readiness touch target too short '+JSON.stringify(card));
   for(const child of children)assert.ok(child.top>=card.top-1&&child.bottom<=card.bottom+1&&child.left>=card.left-1&&child.right<=card.right+1,'Readiness content escapes card '+JSON.stringify({card,child}));
  }
  for(let i=0;i<cards.length;i++)for(let j=i+1;j<cards.length;j++){
   const a=cards[i].card,b=cards[j].card;
   assert.ok(a.right<=b.left+1||b.right<=a.left+1||a.bottom<=b.top+1||b.bottom<=a.top+1,'Readiness cards overlap');
  }
  assert.equal(await bay.locator('.incoming-head').isVisible(),false,'Review must reclaim queue space');
  if(process.env.HMI_SCREENSHOT_DIR){
   const fs=require('node:fs');fs.mkdirSync(process.env.HMI_SCREENSHOT_DIR,{recursive:true});
   await page.screenshot({path:process.env.HMI_SCREENSHOT_DIR+'/hmi-print-review-1280x400.png'});
  }
  assert.deepEqual(writes,[],'Review and readiness checkboxes must not contact the printer');
  await bay.locator('#review-back').click();
  await bay.locator('#incoming-selection[data-step="selection"]').waitFor();
  await bay.locator('#archive-stage-cards .incoming-queue-item').nth(1).click();
  assert.match(await bay.locator('#incoming-title').innerText(),/Legacy/);
  assert.match(await bay.locator('#incoming-provenance').innerText(),/unverified/i);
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
  failStageRefresh=true;
  await bay.locator('#refresh-candidates').click();
  await bay.locator('#bay-mode-incoming').click();
  await bay.locator('#archive-error:not([hidden])').waitFor();
  assert.equal(await bay.locator('#archive-stage-cards .incoming-queue-item').count(),2,'Transient failure discarded queue');
  assert.equal(await bay.locator('#incoming-actions .primary').isDisabled(),true);
  failStageRefresh=false;
  controlsEnabled=true;
  await bay.locator('#archive-error').waitFor({state:'hidden',timeout:12000});
  await bay.locator('#incoming-actions .primary:enabled').waitFor({timeout:12000});
  await bay.locator('#incoming-actions .primary').click();
  await bay.locator('#incoming-selection[data-step="review"]').waitFor();
  for(const check of await bay.locator('[data-review-check]').all())await check.check();
  await bay.locator('#review-confirm:enabled').waitFor({timeout:12000});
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
  // Positive execution lifecycle uses mocked HTTP responses ONLY; no physical printer is reachable.
  const stageWrites=[];
  await page.route('**/api/fabrication/staging/*/deliver',route=>{
   stageWrites.push('deliver');
   return route.fulfill({json:{selected:false,print_started:false,delivered:true}});
  });
  await page.route('**/api/fabrication/staging/*/start',route=>{
   stageWrites.push('start');
   return route.fulfill({json:{accepted:true}});
  });
  emptyQueue=false;controlsEnabled=true;
  await page.locator('nav [data-go="print-bay"]').click();
  await bay.locator('#archive-stage-cards .incoming-queue-item').first().waitFor({timeout:12000});
  await bay.locator('#incoming-actions .primary').click();
  await bay.locator('#incoming-selection[data-step="review"]').waitFor();
  for(const check of await bay.locator('[data-review-check]').all())await check.check();
  await bay.locator('#review-confirm:enabled').waitFor({timeout:12000});
  assert.deepEqual(stageWrites,[],'Readiness acknowledgment alone must not start printing');
  page.once('dialog',dialog=>dialog.accept());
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
  await inspection.route('**/api/fabrication/staging/queue',route=>route.fulfill({json:{items:[],usb_delivery_enabled:true}}));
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
   liveState=body.operation==='pause'?'paused':'printing';
   return route.fulfill({json:{accepted:true,verified_complete:false}});
  });
  await inspection.goto('http://127.0.0.1:8000/print-bay?presentation=hmi');
  const action=inspection.locator('#inspection-action');
  await inspection.locator('#inspection-action:enabled').waitFor();
  assert.match(await action.innerText(),/Pause for inspection/);
  assert.deepEqual(inspectionWrites,[]);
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
  liveIdentity=false;
  await action.waitFor({state:'hidden',timeout:12000});
  assert.deepEqual(inspectionErrors,[]);
  await inspection.close();
  console.log('Orca review, bounded artwork, mocked start and exact-job pause/resume passed');
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
