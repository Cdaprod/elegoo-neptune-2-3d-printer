/* Run only against an isolated Observatory with an invalid printer host. */
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const crypto=require('node:crypto');
(async()=>{
 const base=process.env.HMI_BASE_URL||'http://127.0.0.1:8000';
 const browser=await chromium.launch({headless:true,args:['--no-sandbox','--enable-unsafe-swiftshader','--use-angle=swiftshader']});
 try{
  const page=await browser.newPage({viewport:{width:1280,height:400},hasTouch:true});
  const status=await (await page.request.get(base+'/api/printer/status')).json();
  assert.ok(String(status.connection?.host||'').endsWith('.invalid'),'Refusing non-isolated printer backend');
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  page.on('dialog',dialog=>dialog.accept());
  await page.goto(base+'/hmi');
  await page.locator('nav [data-go=models]').tap();
  for(const [name,raw,surface] of [
   ['mesh-sample.obj',Buffer.from('v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n'),true],
   ['cad-sample.step',Buffer.from("ISO-10303-21;\nFILE_NAME('sample');\nEND-ISO-10303-21;\n"),false]
  ]){
   await page.locator('#model-upload-file').setInputFiles({name,mimeType:'application/octet-stream',buffer:raw});
   await page.locator('#model-upload-status').filter({hasText:'model candidates registered'}).waitFor();
   const card=page.locator('.model:not([hidden])').filter({hasText:name.split('.')[0]}).first();
   await card.waitFor();
   await card.tap();
   await page.locator('#download-original:not([hidden])').waitFor();
   const href=await page.locator('#download-original').getAttribute('href');
   const response=await page.request.get(base+href);
   assert.equal(crypto.createHash('sha256').update(await response.body()).digest('hex'),
    crypto.createHash('sha256').update(raw).digest('hex'));
   assert.equal(await page.locator('#prepare-package').isHidden(),true);
   assert.equal(await page.locator('#print-again').isHidden(),true);
   if(surface)await page.locator('#model-viewer-host canvas').waitFor();
   else await page.locator('#inspector-status').filter({hasText:'Original archived'}).waitFor();
   await page.locator('#inspector-close').tap();
  }
  await page.locator('#model-backfill').tap();
  await page.locator('#model-upload-status').filter({hasText:'batch scan complete'}).waitFor();
  assert.deepEqual(errors,[]);
  console.log('Isolated Waveshare model upload, preview and original retrieval passed');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
