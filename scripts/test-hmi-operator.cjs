/* Full HMI user journey, isolated fixtures and no printer writes. */
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');
(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox','--enable-unsafe-swiftshader','--use-angle=swiftshader']});
 try{
  const page=await browser.newPage({viewport:{width:1280,height:400},hasTouch:true});
  const errors=[],writes=[];
  page.on('pageerror',e=>errors.push(e.message));
  page.on('request',r=>{if(r.url().includes('/api/')&&!['GET','HEAD'].includes(r.method()))writes.push(r.method()+' '+r.url());});
  await page.goto((process.env.HMI_BASE_URL||'http://127.0.0.1:8000')+'/hmi',{waitUntil:'domcontentloaded'});
  await page.locator('#hmi-ambience[data-renderer=ready] canvas').waitFor();
  for(const name of ['overview','print-bay','models','observations','controls','settings']){
   if(!(await page.locator('nav [data-go='+name+']').isVisible()))await page.locator('.operations-back').click();
   await page.locator('nav [data-go='+name+']').click();
   await page.locator('#view-'+name+'.active').waitFor();
   assert.equal(await page.locator('#view-'+name).isVisible(),true);
   if(name==='controls')assert.equal(await page.locator('main').evaluate(e=>getComputedStyle(e).touchAction),'pan-x pan-y','Controls allow iframe scrolling');
  }
  await page.locator('#hmi-profile').selectOption('low');
  await page.locator('#hmi-mode').selectOption('thermodynamics');
  await page.locator('#hmi-idle-timeout').selectOption('30');
  await page.locator('#hmi-idle-enabled').uncheck();
  await page.locator('#hmi-telemetry-effects').uncheck();
  await page.locator('#hmi-adaptive-quality').uncheck();
  const p=await page.evaluate(()=>JSON.parse(localStorage.getItem('neptune-hmi-preferences-v1')));
  assert.deepEqual(p,{enabled:false,idleSeconds:30,profile:'low',mode:'thermodynamics',telemetryEffects:false,adaptiveQuality:false});
  await page.reload();
  await page.locator('#hmi-ambience[data-renderer=ready] canvas').waitFor();
  await page.locator('nav [data-go=settings]').click();
  assert.equal(await page.locator('#hmi-profile').inputValue(),'low');
  assert.equal(await page.locator('#hmi-mode').inputValue(),'thermodynamics');
  assert.equal(await page.locator('#hmi-idle-enabled').isChecked(),false);
  await page.locator('#settings-preview').click();
  await page.locator('body[data-idle-phase=cinematic]').waitFor({timeout:7000});
  assert.equal(await page.locator('#app').evaluate(e=>e.inert),true);
  assert.equal(await page.locator('#hmi-ambience').getAttribute('data-profile'),'low');
  if(process.env.HMI_SCREENSHOT_DIR){fs.mkdirSync(process.env.HMI_SCREENSHOT_DIR,{recursive:true});await page.screenshot({path:process.env.HMI_SCREENSHOT_DIR+'/hmi-operator-studio-1280x400.png'});}
  await page.touchscreen.tap(80,360);
  await page.locator('body[data-idle-phase=active]').waitFor({timeout:7000});
  assert.equal(await page.locator('#view-settings.active').count(),1);
  await page.locator('#settings-reset').click();
  assert.equal(await page.locator('#hmi-profile').inputValue(),'balanced');
  await page.locator('nav [data-go=overview]').click();
  await page.locator('#home-cinema').click();
  await page.locator('body[data-idle-phase=cinematic]').waitFor({timeout:7000});
  await page.touchscreen.tap(80,360);
  await page.locator('body[data-idle-phase=active]').waitFor({timeout:7000});
  await page.locator('nav [data-go=models]').click();
  await page.locator('#gallery-quick').selectOption('advanced');
  await page.locator('#storage-provider').selectOption('all');
  await page.locator('.model').first().waitFor();
  const total=await page.locator('.model').count();assert.ok(total>=5);
  await page.locator('#model-filter').fill('Saddle');
  assert.equal(await page.locator('.model:visible').count(),1);
  await page.locator('#model-filter').fill('');
  assert.equal(await page.locator('.model:visible').count(),total);
  await page.locator('nav [data-go=observations]').click();
  await page.waitForFunction(()=>document.getElementById('diag-fps')?.textContent!=='—');
  assert.ok(await page.locator('#diag-draw').textContent());
  assert.deepEqual(writes,[]);
  assert.deepEqual(errors,[]);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollHeight>innerHeight||document.documentElement.scrollWidth>innerWidth),false);
  // Backend-specific regression: OctoPrint mode must expose the shared guarded catalog.
  const ops=await browser.newPage({viewport:{width:1280,height:280},hasTouch:true});
  const opsWrites=[];ops.on('request',r=>{if(r.url().includes('/api/')&&!['GET','HEAD'].includes(r.method()))opsWrites.push(new URL(r.url()).pathname);});
  await ops.route('**/api/printer/status',async route=>{
   const response=await route.fetch(),data=await response.json();data.printer_backend='octoprint';
   await route.fulfill({response,json:data});
  });
  await ops.route('**/api/control/catalog',async route=>{
   const response=await route.fetch(),data=await response.json();data.printer_backend='octoprint';
   data.control.configured=true;data.control.session_armed=true;
   await route.fulfill({response,json:data});
  });
  await ops.route('**/api/control/execute',route=>route.fulfill({status:202,json:{id:'fixture-operation',macro_id:'motors_enable',state:'transport_acknowledged',commands:['M17'],command_results:[],physical_completion_confirmed:false}}));
  await ops.route('**/api/control/operations/fixture-operation',route=>route.fulfill({json:{id:'fixture-operation',macro_id:'motors_enable',state:'transport_acknowledged',commands:['M17']}}));
  await ops.route('**/api/printer/sdcard?refresh=true',route=>route.fulfill({json:{status:'available',entries:[{name:'reviewed-test.gcode',kind:'file',size_bytes:100}],local_index:{files:[]}}}));
  const savedOperations=[1,2,3].map(n=>({id:'saved-'+n,macro_id:'home_x',state:'transport_acknowledged',commands:['G28 X'],created_at:`2026-11-28T0${n}:00:00Z`}));
  await ops.route('**/api/control/state',route=>route.fulfill({json:{operations:savedOperations}}));
  await ops.route('**/api/control/audit',route=>route.fulfill({json:{operations:savedOperations,entries:[]}}));
  await ops.goto((process.env.HMI_BASE_URL||'http://127.0.0.1:8000')+'/?presentation=hmi-operations&view=machine');
  const motor=ops.locator('[data-macro-id=motors_enable] button').first();await motor.waitFor();
  await ops.waitForFunction(()=>document.querySelectorAll('#operation-history>article').length===3);
  assert.deepEqual(await ops.locator('#operation-history>article').evaluateAll(nodes=>nodes.map(n=>n.id)),['operation-log-saved-3','operation-log-saved-2','operation-log-saved-1'],'Merged existing history stays newest first');
  assert.deepEqual(await ops.locator('#control-cards > article').evaluateAll(nodes=>nodes.slice(0,4).map(n=>n.dataset.macroId)),['home_axes','home_x','home_y','home_z'],'Homing comes before jog setup');
  assert.equal(await ops.locator('#control-cards [data-jog-distance]').evaluate(e=>getComputedStyle(e).backgroundColor),'rgb(17, 42, 61)','Jog fields use navy HMI theme');
  assert.equal(await ops.locator('#motion-jog-controls').count(),1,'Concurrent catalog loading must not duplicate Motion');
  assert.equal(await ops.locator('#control-cards .axis-controller').count(),3,'One controller per axis');
  assert.equal(await ops.locator('#control-cards .axis-direction').count(),6,'Directions remain separate targets');
  assert.equal(await ops.locator('.action-tile[data-macro-id^=jog_]').count(),0);
  const jogRequests=[];
  await ops.route('**/api/control/execute',route=>{
   jogRequests.push(route.request().postDataJSON());
   return route.fulfill({status:202,json:{id:'fixture-operation',macro_id:route.request().postDataJSON().macro_id,state:'transport_acknowledged',commands:['M17'],created_at:'2026-11-29T12:00:00Z'}});
  });
  for(const axis of ['x','y','z'])for(const direction of ['negative','positive']){
   const request=ops.waitForRequest(r=>r.url().endsWith('/api/control/execute'));

   await ops.locator(`#control-cards .axis-direction[data-macro-id="jog_${axis}_${direction}"]`).click();
   const payload=(await request).postDataJSON();assert.equal(payload.macro_id,`jog_${axis}_${direction}`);

   assert.equal(Number(payload.parameters.distance_mm),direction==='negative'?-1:1);
   assert.ok(payload.parameters.feed_mm_min<=120,'Shared feed respects Z bounds');
  }
  opsWrites.length=0;
  await ops.route('**/api/control/execute',route=>route.fulfill({status:202,json:{id:'fixture-operation',macro_id:'motors_enable',state:'transport_acknowledged',commands:['M17'],command_results:[],physical_completion_confirmed:false}}));

  assert.equal(await ops.locator('#control-cards').isVisible(),true);
  assert.equal(await ops.locator('#control-arm').isVisible(),false);
  assert.equal(await ops.locator('#arm-dialog').count(),0);
  // Swipe a non-interactive header: scrolling must work without history navigation.
  const swipeLane=ops.locator('#control-cards');await swipeLane.evaluate(e=>e.scrollLeft=0);
  const laneBox=await swipeLane.boundingBox(),gesture=await ops.context().newCDPSession(ops),swipeUrl=ops.url();
  async function touchSwipe(dx){
   const x=Math.round(laneBox.x+Math.min(500,laneBox.width-30)),y=Math.round(laneBox.y+12);
   await gesture.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x,y}]});
   for(let step=1;step<=12;step++){
    await gesture.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x:x+dx*step/12,y}]});
    await ops.evaluate(()=>new Promise(resolve=>requestAnimationFrame(resolve)));
   }
   await gesture.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
  }
  await touchSwipe(-300);
  await ops.waitForFunction(()=>document.getElementById('control-cards').scrollLeft>0,null,{timeout:5000});
  for(const direction of [500,-500]){
   await swipeLane.evaluate((e,d)=>e.scrollLeft=d>0?0:e.scrollWidth,direction);
   await touchSwipe(direction);
   assert.equal(ops.url(),swipeUrl,'Boundary swipe must not navigate history');
  }
  await gesture.detach();
  const card=ops.locator('[data-macro-id=motors_enable]');

  // The catalog can recreate its tiles between separate Playwright calls.
  // Observe geometry atomically in the browser after the new tile is laid out.
  async function motorGeometry(){
   const handle=await ops.waitForFunction(()=>{
    const tile=document.querySelector('[data-macro-id=motors_enable]');
    const primary=tile?.querySelector('.operation-primary');
    const secondary=tile?.querySelector('.operation-secondary');
    if(!tile||!primary||!secondary)return false;
    const bounds=[tile,primary,secondary].map(element=>element.getBoundingClientRect());
    if(bounds.some(rect=>rect.width<=0||rect.height<=0))return false;
    return {height:bounds[0].height,primary:bounds[1].height,secondary:bounds[2].height};
   },null,{timeout:15000});
   const geometry=await handle.jsonValue();await handle.dispose();return geometry;
  }
  const initialGeometry=await motorGeometry(),cardHeight=initialGeometry.height;
  assert.ok(initialGeometry.primary > cardHeight * .5,'Primary action dominates tile');
  assert.ok(initialGeometry.secondary >= 44,'Secondary touch target');
  await motor.tap();
  await ops.waitForFunction(()=>document.getElementById('operation-history')?.textContent.includes('M17'));
  assert.equal(await card.locator('pre,details,[data-operation-status]').count(),0,'Command output belongs in Console, not the action card');
  // The catalog may briefly rebuild tiles after an acknowledged action.
  // Assert the original tile returns, rather than sampling a transient hidden state.
  const afterHeight=(await motorGeometry()).height;
  assert.ok(Math.abs(afterHeight-cardHeight)<1,'Execution must not resize cards');

  await card.getByText('Preview operation',{exact:true}).click();
  await ops.locator('#execute-dialog[open]').waitFor();
  assert.equal(await ops.locator('#execute-dialog input[type=checkbox]').count(),0);
  assert.ok((await ops.locator('#execute-commands').textContent()).includes('M17'));
  await ops.locator('#cancel-execute').click();
  await ops.locator('[data-machine-panel=calibration]').click();
  await ops.locator('#calibration-cards button').first().click();
  await ops.locator('#macro-dialog[open]').waitFor();
  assert.equal(await ops.locator('#parameter-filename').inputValue(),'reviewed-test.gcode');

  assert.deepEqual(opsWrites,['/api/control/execute','/api/control/preview'],'Mocked explicit action and separate optional preview');
  await ops.locator('#cancel-macro').click();
  for(const panel of ['control','macros','calibration']){
   await ops.locator('[data-machine-panel='+panel+']').tap();
   const first=ops.locator('#machine-panel-'+panel+' .operation-card').first();
   const bounds=await first.boundingBox();assert.ok(bounds.y>=0&&bounds.y+bounds.height<=280,'Whole card must fit embedded display: '+panel);
   for(const button of await first.locator(':scope > button').all()){
    const box=await button.boundingBox();assert.ok(box.y>=0&&box.y+box.height<=280,'Action must stay in view: '+panel);
   }
   const last=ops.locator('#machine-panel-'+panel+' .operation-card').last();await last.scrollIntoViewIfNeeded();
   const box=await last.boundingBox();assert.ok(box.y>=0&&box.y+box.height<=280,'Horizontal scrolling must not clip cards');
  }
  await ops.locator('#machine-panel-calibration .operation-secondary').first().click();
  await ops.locator('#operation-instructions[open]').waitFor();await ops.getByRole('button',{name:'Close instructions'}).click();
  await ops.locator('.nav [data-view=console]').tap();
  assert.ok((await ops.locator('#operation-history').textContent()).includes('M17'));

  await ops.close();
  console.log('Six HMI routes, persistent settings, manual preview, safe wake, gallery filtering and diagnostics passed');
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
