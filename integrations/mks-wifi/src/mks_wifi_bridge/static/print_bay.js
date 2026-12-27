import * as THREE from 'three';
import {plateSelection,matchingSources,fetchPlateInventory} from '/static/fabrication_plate_state.js';
import {closePlateViewer} from '/static/fabrication_plate_viewer.js';
import {preparationState} from '/static/print_bay_state.js';
import {OrbitControls} from '/static/vendor/OrbitControls.js';
const $ = id => document.getElementById(id);
const text = (tag, value) => {const e=document.createElement(tag);e.textContent=value;return e;};
let projects=[], artifacts=[], selectedPlate=null, views=[], generation=0, worker={online:false}, jobs=[], renderKey=null, refreshing=false, deliveryInFlight=false;
let packageFilter='',plateFilter='';
const hmiMode=document.body.classList.contains('hmi');
const pages={incoming:0,archive:0,cad:0};
if(hmiMode)$('bay-mode-switch').insertBefore($('message'),$('inspection-action'));
function pageSize(kind){
 if(kind==='incoming')return Math.max(1,Math.floor((innerHeight-152)/54));
 if(kind==='archive')return Math.max(2,Math.min(4,Math.floor((innerWidth-30)/250)));
 return Math.max(1,Math.min(3,Math.floor((innerWidth-550)/210)));
}
function pageItems(kind,items){
 if(!hmiMode)return items;
 const size=pageSize(kind),count=Math.max(1,Math.ceil(items.length/size));
 pages[kind]=Math.min(Math.max(0,pages[kind]),count-1);
 $(kind+'-pager').hidden=count<=1;
 $(kind+'-page').textContent=(pages[kind]+1)+' / '+count;
 $(kind+'-prev').disabled=pages[kind]===0;
 $(kind+'-next').disabled=pages[kind]===count-1;
 return items.slice(pages[kind]*size,(pages[kind]+1)*size);
}
for(const kind of Object.keys(pages))for(const [suffix,delta] of [['prev',-1],['next',1]]){
 $(kind+'-'+suffix).onclick=()=>{
  pages[kind]+=delta;
  if(kind==='incoming'&&stageSnapshot){archiveStageKey='';renderArchiveStages(stageSnapshot,stageCapabilities);}
  if(kind==='archive'){candidateKey='';renderCachedCandidates();}
  if(kind==='cad'){renderKey=null;renderPlates();}
 };
}
function renderCachedCandidates(){
 if(candidateRows!==null)paintCandidates(candidateRows);
}
window.addEventListener('resize',()=>{
 if(!hmiMode)return;
 if(document.body.dataset.workspace==='incoming'&&stageSnapshot){archiveStageKey='';renderArchiveStages(stageSnapshot,stageCapabilities);}
 if(document.body.dataset.workspace==='archive'){candidateKey='';renderCachedCandidates();}
 if(document.body.dataset.workspace==='cad'){renderKey=null;renderPlates();}
});
let presentationActive=window.parent===window||new URLSearchParams(location.search).get('presentation')!=='hmi';
function setBayMode(mode){
 if(!document.body.classList.contains('hmi'))return;
 if(stageActionInFlight||mode!=='incoming'&&$('incoming-selection').dataset.step==='review')return;
 document.body.dataset.workspace=mode==='cad'?'cad':mode==='incoming'?'incoming':'archive';
 syncInlineGeometry();
 $('bay-mode-archive').setAttribute('aria-pressed',String(mode==='archive'));
 $('bay-mode-incoming').setAttribute('aria-pressed',String(mode==='incoming'));
 $('bay-mode-cad').setAttribute('aria-pressed',String(mode==='cad'));
 if(mode==='cad'){inspectionSnapshot=null;paintInspection();}
 if(mode!=='incoming'){++preparationGeneration;pendingPreparedStage=null;closePlateViewer();resetReviewSession();}
 if(mode==='cad'){closePlateViewer();renderKey=null;renderPlates();refresh();}else{dispose();refreshArchiveStages();if(mode==='archive')refreshExecutableCandidates();}
}
window.addEventListener('message',event=>{
 if(event.origin!==location.origin||event.source!==window.parent)return;
 if(event.data?.type==='neptune:focus-incoming'){
  const target=event.data;
  if(stageActionInFlight||$('incoming-selection').dataset.step==='review')return;
  if(!/^[0-9a-f]{64}$/.test(target.sha256||'')&&!target.stageId)return;
  incomingFocus={sha256:target.sha256,stageId:target.stageId,preparation:target.preparation===true};
  if(target.visual?.geometry&&/^[0-9a-f]{64}$/.test(target.sha256||'')){incomingVisualCache.clear();incomingVisualCache.set(target.sha256,target.visual);}
  setBayMode('incoming');refreshArchiveStages({fresh:true});return;
 }
 if(event.data?.type==='neptune:focus-package'){
  if($('incoming-selection').dataset.step==='review')return;
  const sha=event.data.sha256;
  if(typeof sha==='string'&&/^[0-9a-f]{64}$/.test(sha)){
   const selection=plateSelection(sha,event.data.plate);if(!selection)return;
   packageFilter=selection.packageSha;plateFilter=selection.plateId;candidateRows=null;candidateProject=null;pages.archive=0;candidateKey='';setBayMode('archive');refreshExecutableCandidates();
  }
  return;
 }
 if(event.data?.type==='neptune:open-pause'){openPauseNotice(true);return;}
 if(event.data?.type==='neptune:printer-snapshot'){
  lastParentTelemetry=Date.now();
  paintLiveJob(event.data.snapshot);
  return;
 }
 if(event.data?.type!=='neptune:presentation')return;
 const changed=presentationActive!==(event.data.active===true);presentationActive=event.data.active===true;document.body.dataset.rendering=presentationActive?'active':'suspended';
 syncInlineGeometry();
 if(presentationActive)publishReviewPresentation($('incoming-selection').dataset.step==='review');
 if(changed){renderKey=null;if(!presentationActive||document.body.dataset.workspace!=='cad'){if(previewFrame)cancelAnimationFrame(previewFrame);previewFrame=0;dispose();}else {renderPlates();schedulePreviewFrame();}if(presentationActive)refreshWorkspace();}
});
async function api(path, body) {
  const r=await fetch('/api/manufacturing'+path, body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  if(!r.ok){let j;try{j=await r.json();}catch{}const error=Error(j?.detail||`Request failed (${r.status})`);error.status=r.status;throw error;}return r.json();
}
function message(value){$('message').textContent=value;$('message').title=value;}
function project(){return projects.find(p=>p.name===$('projects').value);}
function fileUrl(a,name){return `/api/manufacturing/artifacts/${a.id}/files/${encodeURIComponent(name)}`;}
function mesh(buffer){
  const data=new DataView(buffer), values=[];
  if(buffer.byteLength>=84 && 84+data.getUint32(80,true)*50===buffer.byteLength){
    for(let i=84;i<buffer.byteLength;i+=50)for(let j=12;j<48;j+=4)values.push(data.getFloat32(i+j,true));
  }else{
    const src=new TextDecoder().decode(buffer), re=/\bvertex\s+(\S+)\s+(\S+)\s+(\S+)/g;
    for(const match of src.matchAll(re))values.push(...match.slice(1).map(Number));
  }
  if(!values.length||values.some(v=>!Number.isFinite(v)))throw Error('Invalid preview mesh');
  const g=new THREE.BufferGeometry();g.setAttribute('position',new THREE.Float32BufferAttribute(values,3));g.computeVertexNormals();return g;
}
async function preview(canvas, plate, artifact){
  if(!presentationActive)return;
  const currentGeneration=generation;
  if(!artifact&&!project()?.geometryAvailable){canvas.replaceWith(text('p','No exported geometry yet'));return;}
  let renderer;
  try{
    renderer=new THREE.WebGLRenderer({canvas,antialias:true,alpha:true});renderer.setPixelRatio(Math.min(devicePixelRatio,2));
    const scene=new THREE.Scene(), camera=new THREE.PerspectiveCamera(35,1,.1,10000);
    scene.add(new THREE.HemisphereLight(0xc1efff,0x203040,3));const light=new THREE.DirectionalLight(0xffffff,3);light.position.set(80,140,90);scene.add(light);
    const group=new THREE.Group();scene.add(group);
    const geometries=await Promise.all(plate.objects.map(async obj=>{
      const r=await fetch(artifact?fileUrl(artifact,obj.export):`/api/manufacturing/projects/${encodeURIComponent(project().name)}/geometry/${encodeURIComponent(obj.export)}`);if(!r.ok)throw Error('Preview unavailable');return mesh(await r.arrayBuffer());
    }));
    if(currentGeneration!==generation){geometries.forEach(g=>g.dispose());renderer.dispose();renderer.forceContextLoss();return;}
    for(const g of geometries)group.add(new THREE.Mesh(g,new THREE.MeshStandardMaterial({color:0x69bbcc,roughness:.55,metalness:.15})));
    // CAD uses Z-up. Apply one assembly rotation, preserving relative object positions.
    group.rotation.x=-Math.PI/2;const box=new THREE.Box3().setFromObject(group), center=box.getCenter(new THREE.Vector3());group.position.sub(center);
    const size=box.getSize(new THREE.Vector3()).length();camera.position.set(size*.85,size*.65,size);camera.lookAt(0,0,0);
    const controls=new OrbitControls(camera,canvas);controls.enableDamping=true;controls.enablePan=false;
    const view={renderer,controls,scene,camera};views.push(view);document.body.dataset.previewContexts=String(views.length);schedulePreviewFrame();
  }catch(e){renderer?.dispose();renderer?.forceContextLoss();canvas.replaceWith(text('p',e.message));}
}
function dispose(){generation++;for(const v of views){v.controls.dispose();v.scene.traverse(o=>{o.geometry?.dispose();o.material?.dispose();});v.renderer.dispose();v.renderer.forceContextLoss();v.renderer.domElement.width=1;v.renderer.domElement.height=1;}views=[];document.body.dataset.previewContexts='0';}
function stateFor(plate){return preparationState(project(),plate,artifacts,jobs,worker);}
function selected(){return project()?.plates.find(p=>p.name===selectedPlate);}
function renderPlates(){
  const p=project();$('empty').hidden=!!p;$('selected').hidden=!p;$('build-details').hidden=!p;
  if(!p){dispose();$('plates').replaceChildren();$('selected').hidden=true;$('cad-pager').hidden=true;renderKey=null;return;}
  $('project-name').textContent=p.name;$('repository').textContent=p.repository;
  const key=JSON.stringify([p.name,p.source,selectedPlate,artifacts.map(a=>[a.id,a.fresh,a.staged])]);
  if(key!==renderKey){
    renderKey=key;dispose();$('plates').replaceChildren();
    const visible=pageItems('cad',p.plates);$('plates').style.setProperty('--page-columns',String(Math.max(1,visible.length)));
    for(const plate of visible){
      const state=stateFor(plate),a=state.artifact||artifacts.find(a=>a.project===p.name&&a.plate===plate.name);
      const card=text('div','');card.className='plate'+(plate.name===selectedPlate?' selected':'');card.tabIndex=0;card.setAttribute('role','button');card.setAttribute('aria-label','Select '+plate.name);card.dataset.plate=plate.name;
      const canvas=document.createElement('canvas');canvas.setAttribute('aria-label',plate.name+' interactive 3D preview');card.append(canvas,text('h3',plate.name));
      const status=text('span',state.label);status.className='badge';card.append(status);
      let down=null;card.onpointerdown=e=>{down=[e.clientX,e.clientY];};card.onclick=e=>{if(down&&Math.hypot(e.clientX-down[0],e.clientY-down[1])>8)return;if(selectedPlate!==plate.name){selectedPlate=plate.name;renderPlates();}};card.onkeydown=e=>{if(e.key==='Enter')card.click();};$('plates').append(card);preview(canvas,plate,a);
    }
  }
  for(const card of $('plates').children){const plate=p.plates.find(x=>x.name===card.dataset.plate);card.querySelector('.badge').textContent=stateFor(plate).label;}
  renderSelected();
}
function renderSelected(){
  const plate=selected();if(!plate)return;
  const state=stateFor(plate), a=state.artifact;
  $('plate-name').textContent=plate.name;$('output').textContent=plate.output;$('revision').textContent=a?.revision||'';
  $('state').textContent=state.label;$('readiness-dot').className='status-dot '+state.kind;$('preparation-detail').textContent=state.detail;
  $('delivery-actions').hidden=!a;$('retry').hidden=state.kind!=='failed';$('retry').disabled=!worker.online;
  $('deploy').disabled=deliveryInFlight||!worker.delivery?.upload_enabled;$('deploy').title=worker.delivery?.upload_enabled?'Upload this prepared revision without starting a print':'Configure and enable the OctoPrint upload connection';
  $('export-sd').disabled=deliveryInFlight||!worker.delivery?.sd_mounted;$('export-sd').title=worker.delivery?.sd_mounted?'Export this prepared revision':'Insert the configured SD card';
  $('delivery-note').textContent=a?'Uploading does not start a print. SD export preserves existing files.':'Building, validation, slicing, previews and staging run in the background.';
  $('automation-status').textContent=(state.automatic?'Automatic build, slice and stage enabled.':'This project has manual preparation policies.')+' '+(worker.online?'Build worker connected.':'Build worker offline.');
}
async function artifactAction(action){
  const a=stateFor(selected()).artifact;if(!a||deliveryInFlight)return;
  const operation=action==='deploy'?'UPLOAD':'EXPORT';
  if(!confirm(`${operation} ${a.revision} · ${a.plate}?\n${action==='deploy'?'Uploads to OctoPrint without starting a print.':'Writes to the mounted SD card; existing files are preserved.'}`))return;
  deliveryInFlight=true;renderSelected();
  try{
    const result=await api(`/artifacts/${a.id}/${action}`,{confirmation:`${operation} ${a.id}`});
    message(action==='deploy'?'Uploaded to OctoPrint. No print was started.':`SD export ${result.status==='already_present'?'already verified':'complete'}: ${result.filename}`);
  }catch(e){message(e.message);}finally{deliveryInFlight=false;await refresh();}
}
function renderArtifacts(){
  const table=document.createElement('table'),head=document.createElement('tr');['Revision / Plate','State','Files'].forEach(x=>head.append(text('th',x)));table.append(head);
  for(const a of artifacts.filter(a=>a.project===project()?.name)){
    const tr=document.createElement('tr'),info=document.createElement('td');info.append(text('strong',`${a.revision} · ${a.plate}`),document.createElement('br'),text('code',a.checksum));
    const preview=a.receipt.previews;if(preview){info.append(document.createElement('br'),text('small',`${preview.embedded?'PNG/JPEG preview':'No embedded preview'} · TFT: ${preview.tft}`));}
    tr.append(info,text('td',a.fresh?(a.staged?'Prepared':'Not staged'):'Superseded'));
    const files=document.createElement('td'),link=text('a','Download G-code');link.href=fileUrl(a,a.receipt.output);link.download=a.receipt.output;files.append(link);tr.append(files);table.append(tr);
  }
  $('artifacts').replaceChildren(table);if(!artifacts.length)$('artifacts').append(text('p','No prepared revisions yet.'));
}
async function refresh(){
  if(!presentationActive||document.hidden||(document.body.classList.contains('hmi')&&document.body.dataset.workspace!=='cad')||refreshing)return;refreshing=true;
  try{
    const [ps,as,js,ws]=await Promise.all([api('/projects'),api('/artifacts'),api('/jobs'),api('/worker')]);projects=ps.filter(p=>!p.error);artifacts=as;jobs=js;worker=ws;$('login').hidden=true;
    const prior=$('projects').value;$('projects').replaceChildren(...projects.map(p=>{const o=text('option',p.name);o.value=p.name;return o;}));if(projects.some(p=>p.name===prior))$('projects').value=prior;
    if(!selectedPlate||!project()?.plates.some(p=>p.name===selectedPlate))selectedPlate=project()?.plates[0]?.name;
    if(!document.body.classList.contains('hmi')||document.body.dataset.workspace==='cad'){
      renderPlates();renderArtifacts();
    }
    $('jobs').replaceChildren(...js.map(j=>{let r={};try{r=JSON.parse(j.result||'{}');}catch{}return text('p',`${j.plate} · ${r.phase||j.status}${r.error?' — '+r.error:''}`);}));
    if(!js.length)$('jobs').append(text('p','No preparation jobs recorded.'));
    const invalid=ps.filter(p=>p.error);if(invalid.length)message(invalid.map(p=>p.name+': '+p.error).join('\n'));
  }catch(e){if(e.status===401){$('login').hidden=false;message('Operator authentication required for automated manufacturing projects. Archived print candidates remain available after sign-in.');}else message(e.message);}finally{refreshing=false;}
}
async function queue(action){
  try{await api(`/projects/${encodeURIComponent(project().name)}/jobs`,{plate:selectedPlate,action});message('Preparation queued. This plate will become ready automatically.');await refresh();}catch(e){message(e.message);}
}
$('login').onsubmit=async e=>{e.preventDefault();try{const r=await fetch('/api/auth/session',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token:$('token').value})});if(!r.ok)throw Error('Sign-in failed');$('token').value='';$('login').hidden=true;message('Signed in');refreshWorkspace();}catch(e){message(e.message);}};
$('projects').onchange=()=>{pages.cad=0;selectedPlate=project()?.plates[0]?.name;renderPlates();renderArtifacts();};$('refresh').onclick=refresh;
$('retry').onclick=()=>queue('build-slice-stage');$('deploy').onclick=()=>artifactAction('deploy');$('export-sd').onclick=()=>artifactAction('export-sd');
for(const button of document.querySelectorAll('[data-action]'))button.onclick=()=>queue(button.dataset.action);
$('inventory-panel').addEventListener('toggle',async e=>{if(e.target.open)try{const rows=await api('/inventory');$('inventory').replaceChildren(...rows.map(r=>text('p',`${r.root}/${r.file} · ${r.status}`)));if(!rows.length)$('inventory').textContent='No inventory roots configured or no candidate files found.';}catch(err){message(err.message);}});
let lastRender=0,previewFrame=0;
function previewCanRender(){return presentationActive&&!document.hidden&&views.length>0&&(!hmiMode||document.body.dataset.workspace==='cad');}
function schedulePreviewFrame(){if(!previewFrame&&previewCanRender())previewFrame=requestAnimationFrame(animate);}
function animate(now){
 previewFrame=0;
 if(!previewCanRender())return;
 schedulePreviewFrame();
 if(!previewCanRender()||now-lastRender<1000/30)return;
 lastRender=now;
 for(const v of views){
  const w=v.renderer.domElement.clientWidth,h=v.renderer.domElement.clientHeight;if(!w||!h)continue;
  const ratio=Math.min(devicePixelRatio,2),resized=v.renderer.domElement.width!==Math.floor(w*ratio)||v.renderer.domElement.height!==Math.floor(h*ratio);
  if(resized){v.renderer.setSize(w,h,false);v.camera.aspect=w/h;v.camera.updateProjectionMatrix();}
  const changed=v.controls.update();
  if(v.drawn&&!resized&&!changed)continue;
  v.renderer.render(v.scene,v.camera);v.drawn=true;
 }
}schedulePreviewFrame();
window.addEventListener('neptune:plate-viewer',event=>{
 if(hmiMode&&window.parent!==window)window.parent.postMessage({type:'neptune:print-modal',active:event.detail.open},location.origin);
 inlineModalOpen=event.detail.open;syncInlineGeometry();
 if(event.detail.open){if(previewFrame)cancelAnimationFrame(previewFrame);previewFrame=0;dispose();renderKey=null;}
 else if(previewCanRender()||presentationActive&&document.body.dataset.workspace==='cad'){renderKey=null;renderPlates();}
});
window.addEventListener('pagehide',()=>{stopInlineGeometry();closePlateViewer();if(previewFrame)cancelAnimationFrame(previewFrame);previewFrame=0;dispose();});
document.addEventListener('visibilitychange',()=>{syncInlineGeometry();if(document.hidden){if(previewFrame)cancelAnimationFrame(previewFrame);previewFrame=0;dispose();renderKey=null;}else if(presentationActive&&document.body.dataset.workspace==='cad')renderPlates();schedulePreviewFrame();});

let archiveStageKey='';
let executableCandidates=[], candidateKey='', selectedExecutable='';
let pendingStages=[],incomingFocus=null;
const incomingVisualCache=new Map();
let selectedStageId='', stageSnapshot=null, stageCapabilities=null, stageCapabilityError='', stageActionInFlight=false;
let preparationGeneration=0,pendingPreparedStage=null;
const preparedPlateChoices=new Map();
let reviewStageId='',reviewStageSha='',reviewStep='selection',reviewError='';
let inspectionCapability=null,reviewLayerMetadata=null,reviewLayerError='';
let lastParentTelemetry=0;
let inspectionSnapshot=null,inspectionReceivedAt=0,inspectionBusy=false;
let activeCheckpoint=null,activeCheckpointAt=0,activeCheckpointLoading=false;
function paintCheckpoint(){
 const menu=$('inspection-schedule-menu'),job=inspectionJob(inspectionSnapshot);
 const live=$('live-job');
 const active=job&&activeCheckpoint?.available===true&&
   activeCheckpoint.filename===job.path&&activeCheckpoint.automatic_parking===true;
 const service=job&&activeCheckpoint?.service?.filename===job.path?activeCheckpoint.service:null;
 const modes=service?.available_modes||[];
 const selectable=job?.operation==='pause'&&modes.length>0;
 menu.hidden=!(job?.operation==='pause'&&(active||selectable));
 if(menu.hidden)menu.open=false;
 $('inspection-layer-actions').hidden=!active;
 $('inspection-service-actions').hidden=!selectable;
 for(const button of document.querySelectorAll('[data-pause-mode]')){
  button.disabled=inspectionBusy||!modes.includes(button.dataset.pauseMode);
 }
 if(job?.operation==='resume'&&service?.resume_blocked){
  $('inspection-action').disabled=true;
  $('inspection-action').textContent='Resume blocked';
  $('inspection-action').title='Parking/restoration unverified; cancel or recover locally';
 }
 if(active){
  const next=activeCheckpoint.scheduled_after_layers?.join(', ')||'none';
  live.textContent=(live.dataset.base||live.textContent)+' · layer '+activeCheckpoint.current_layer+'/'+activeCheckpoint.layer_count+
   ' · checkpoint '+next+(activeCheckpoint.pause_reason?' · '+activeCheckpoint.pause_reason.replaceAll('_',' '):'');
  $('inspection-specific-layer').max=String(activeCheckpoint.layer_count-1);
 }else if(live.dataset.base)live.textContent=live.dataset.base;
}
async function refreshCheckpoint(){
 if(activeCheckpointLoading||Date.now()-activeCheckpointAt<8000)return;
 const job=inspectionJob(inspectionSnapshot);
 if(!job){activeCheckpoint=null;paintCheckpoint();return;}
 activeCheckpointLoading=true;activeCheckpointAt=Date.now();
 try{const response=await fetch('/api/fabrication/inspection/active',{credentials:'same-origin',cache:'no-store'});
  activeCheckpoint=response.ok?await response.json():null;
 }catch{activeCheckpoint=null;}finally{activeCheckpointLoading=false;paintCheckpoint();}
}
function inspectionJob(snapshot){
 const telemetry=snapshot?.telemetry||{}, identity=telemetry.content_identity;
 const file=identity?.value, state=telemetry.printer_state?.value;
 if(snapshot?.connection?.transport!=='OctoPrint API'||snapshot.stale||
    snapshot.connection.connected!==true||telemetry.connection_transport!=='usb'||
    telemetry.print_active?.value!==true||!['printing','paused'].includes(state)||
    identity?.status!=='available'||file?.origin!=='local'||file.algorithm!=='sha1'||
    !/^[a-f0-9]{40}$/.test(file.digest||'')||typeof file.path!=='string'||!file.path||
    !Number.isFinite(snapshot.data_age_seconds)||snapshot.data_age_seconds>5)return null;
 return {operation:state==='paused'?'resume':'pause',path:file.path,digest:file.digest};
}
function paintInspection(){
 const button=$('inspection-action'),job=inspectionJob(inspectionSnapshot);
 button.hidden=!job;
 const cancel=$('cancel-active-print'),monitorPause=$('monitor-pause'),monitorCancel=$('monitor-cancel');
 cancel.hidden=!job;
 const controlReady=!!job&&!inspectionBusy&&stageCapabilities?.enabled===true&&
   inspectionSnapshot.data_age_seconds+(Date.now()-inspectionReceivedAt)/1000<=5;
 const expected=reviewStage()?.execution_sha1;
 const identity=inspectionSnapshot?.telemetry?.content_identity?.value;
 const monitorMatches=reviewStep==='monitoring'&&!!expected&&identity?.origin==='local'&&
   identity?.algorithm==='sha1'&&identity.digest===expected;
 cancel.disabled=!controlReady;monitorCancel.disabled=!controlReady||!monitorMatches;
 monitorPause.disabled=true;
 if(!job){button.disabled=true;$('inspection-schedule-menu').hidden=true;$('inspection-schedule-menu').open=false;return;}
 button.dataset.operation=job.operation;
 const service=activeCheckpoint?.service?.filename===job.path?activeCheckpoint.service:null;
 button.textContent=job.operation==='resume'?'Resume':'Pause';
 if(service?.resume_blocked&&job.operation==='resume')button.textContent='Resume blocked';
 button.title=job.path+' · manual control of the verified local print';
 button.disabled=inspectionBusy||stageCapabilities?.enabled!==true||
   inspectionSnapshot.data_age_seconds+(Date.now()-inspectionReceivedAt)/1000>5||
   (job.operation==='resume'&&service?.resume_blocked===true);
 monitorPause.textContent=button.textContent;monitorPause.disabled=button.disabled||!monitorMatches;
 refreshCheckpoint();
}
async function editCheckpoint(command,afterLayer){
 const active=activeCheckpoint,job=inspectionJob(inspectionSnapshot);
 if(!active?.available||!job||active.filename!==job.path||inspectionBusy)return;
 if(command==='schedule'&&(!Number.isInteger(afterLayer)||
    afterLayer<=active.current_layer||afterLayer>=active.layer_count)){
  message('Choose a layer after the current one and before the final layer');return;
 }
 inspectionBusy=true;paintInspection();
 try{
  const response=await fetch('/api/fabrication/inspection/active',{method:'POST',credentials:'same-origin',
   headers:{'Content-Type':'application/json'},body:JSON.stringify({command,stage_id:active.stage_id,after_layer:afterLayer})});
  const result=await response.json().catch(()=>({}));if(!response.ok)throw Error(result.detail||'Checkpoint update failed');
  message(command==='clear'?'Scheduled pause cleared':'Pause scheduled after layer '+afterLayer);
  activeCheckpointAt=0;await refreshCheckpoint();$('inspection-schedule-menu').open=false;
 }catch(error){message(error.message);}finally{inspectionBusy=false;paintInspection();}
}
$('inspection-next-layer').onclick=()=>editCheckpoint('schedule',(activeCheckpoint?.current_layer||0)+1);
$('inspection-set-layer').onclick=()=>editCheckpoint('schedule',Number($('inspection-specific-layer').value));
$('inspection-clear').onclick=()=>editCheckpoint('clear');
async function inspectPrint(mode=null,cancel=false,confirmed=false){
 const displayed=inspectionJob(inspectionSnapshot);
 if(!displayed||inspectionBusy||(cancel?$('cancel-active-print').disabled:$('inspection-action').disabled))return;
 inspectionBusy=true;paintInspection();
 try{
  const response=await fetch('/api/printer/status',{credentials:'same-origin',cache:'no-store'});
  if(!response.ok)throw Error('Fresh printer status is unavailable');
  const fresh=inspectionJob(await response.json());
  if(!fresh||fresh.path!==displayed.path||fresh.digest!==displayed.digest||fresh.operation!==displayed.operation)
   throw Error('Active job or printer state changed; review telemetry again');
  const operation=cancel?'cancel':fresh.operation;
  const action=operation.toUpperCase();
  if(mode&&fresh.operation!=='pause')throw Error('Service mode requires a running print');
  if(!confirmed&&!confirm(action+(mode?' · '+mode:'')+' current verified print: '+fresh.path+'? Confirm you are attending the printer and the power switch is reachable.'+(action==='RESUME'?' Confirm inspection is complete and travel is clear.':' Wait for motion to stop before inspection.')))return;
  const result=await fetch('/api/octoprint/control',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({operation,confirmation:'CONFIRM '+action,attended:true,power_switch_reachable:true,expected_job:{path:fresh.path,digest:fresh.digest},...(mode?{pause_mode:mode}:{})})});
  const data=await result.json().catch(()=>({}));
  if(!result.ok||data.accepted!==true)throw Error(data.detail||'Inspection control not confirmed');
  message(action+' request accepted · wait for observed printer state');
  return true;
 }catch(error){message(error.message+' · inspect printer state before retrying');return false;}
 finally{inspectionBusy=false;inspectionSnapshot=null;paintInspection();refreshLiveJob();}
}
// A pause is announced only from fresh, exact local-job telemetry. Dismissal
// never resumes the printer; actions require a fresh identity check.
let pauseNoticeKey='',pauseNoticeMode='resume',pauseNoticeSent=false,pauseAttemptKey='';
function openPauseNotice(force=false){
 const job=inspectionJob(inspectionSnapshot),dialog=$('pause-notice');
 if(!job||job.operation!=='resume'||(!force&&(!presentationActive||dialog.open)))return;
 if(!force&&pauseNoticeKey===job.digest)return;
 pauseNoticeKey=job.digest;
 if(dialog.open)return;
 pauseNoticeMode='resume';pauseNoticeSent=pauseAttemptKey===job.digest;$('pause-notice-check').checked=false;
 $('pause-notice-file').textContent=job.path;
 $('pause-notice-detail').textContent=pauseNoticeSent?'A control request was already sent. Inspect printer state before further action.':'Printer reports paused. Wait for motion to stop before inspecting.';
 if(!dialog.open)dialog.showModal();
 paintPauseNotice();
}
function paintPauseNotice(){
 const dialog=$('pause-notice');if(!dialog?.open)return;
 const job=inspectionJob(inspectionSnapshot);
 if(job&&job.operation!=='resume'){dialog.close();return;}
 const ready=!!job&&job.operation==='resume'&&!inspectionBusy&&!pauseNoticeSent&&stageCapabilities?.enabled===true&&
  inspectionSnapshot.data_age_seconds+(Date.now()-inspectionReceivedAt)/1000<=5;
 $('pause-notice-attestation').hidden=pauseNoticeMode!=='resume';
 $('pause-notice-resume').textContent=pauseNoticeMode==='resume'?'Resume print':'Confirm cancel';
 $('pause-notice-cancel').textContent=pauseNoticeMode==='resume'?'Cancel print':'Back';
 $('pause-notice-resume').disabled=!ready||(pauseNoticeMode==='resume'&&!$('pause-notice-check').checked);
 $('pause-notice-cancel').disabled=pauseNoticeSent||inspectionBusy;
}
$('pause-notice-close').onclick=()=>$('pause-notice').close();
$('pause-notice-check').onchange=paintPauseNotice;
$('pause-notice-cancel').onclick=()=>{
 pauseNoticeMode=pauseNoticeMode==='resume'?'cancel':'resume';$('pause-notice-check').checked=false;
 $('pause-notice-detail').textContent=pauseNoticeMode==='cancel'?'Cancel this print? The current job cannot be resumed.':'Printer reports paused. Wait for motion to stop before inspecting.';
 paintPauseNotice();
};
$('pause-notice-resume').onclick=async()=>{
 if($('pause-notice-resume').disabled)return;
 const cancel=pauseNoticeMode==='cancel';
 pauseNoticeSent=true;pauseAttemptKey=inspectionJob(inspectionSnapshot)?.digest||'';paintPauseNotice();
 const accepted=await inspectPrint(null,cancel,true);
 $('pause-notice-detail').textContent=accepted?'Request accepted · waiting for printer telemetry':'Request not confirmed. Inspect printer state before any further action.';
 paintPauseNotice();
};
$('inspection-action').onclick=()=>inspectPrint();
$('cancel-active-print').onclick=()=>inspectPrint(null,true);
$('monitor-pause').onclick=()=>inspectPrint();
$('monitor-cancel').onclick=()=>inspectPrint(null,true);
for(const button of document.querySelectorAll('[data-pause-mode]')){
 button.onclick=()=>{ $('inspection-schedule-menu').open=false;inspectPrint(button.dataset.pauseMode); };
}
let candidatesRefreshing=false, telemetryRefreshing=false;
let stageRefreshPromise=null,stageRefreshGeneration=0,stageRefreshHealthy=false;

const DIAGNOSTIC_TIMEOUT_MS=10000;
let reviewDiagnosticGeneration=0,reviewCapabilityError='',reviewDiagnosticsPending=false;
let previewIdentity='',previewTimer=null;
let inlineGeometry=null,inlineModalOpen=false;
function stopInlineGeometry(){
 const current=inlineGeometry;inlineGeometry=null;
 if(current){current.abort.abort();current.viewer?.dispose();if(current.objectUrl)URL.revokeObjectURL(current.objectUrl);}
 const host=$('incoming-geometry');host.hidden=true;host.replaceChildren();
 const image=$('incoming-thumbnail');image.hidden=true;image.removeAttribute('src');
}
function syncInlineGeometry(){
 const host=$('incoming-geometry'),image=$('incoming-thumbnail'),caption=$('incoming-preview-caption');
 const sha=previewIdentity.split(':').at(-1);
 const eligible=presentationActive&&!document.hidden&&!inlineModalOpen&&(!hmiMode||document.body.dataset.workspace==='incoming')&&$('incoming-selection').dataset.step!=='review'&&/^[0-9a-f]{64}$/.test(sha);
 if(!eligible){if(inlineGeometry)stopInlineGeometry();return;}
 if(inlineGeometry?.identity===previewIdentity)return;
 stopInlineGeometry();
 const current={identity:previewIdentity,abort:new AbortController(),viewer:null,objectUrl:null};inlineGeometry=current;
 const live=()=>inlineGeometry===current&&!current.abort.signal.aborted;
 async function request(suffix,decode){
  const controller=new AbortController();
  const cancel=()=>controller.abort();
  current.abort.signal.addEventListener('abort',cancel,{once:true});
  const timer=setTimeout(cancel,60000);
  try{
   const response=await fetch('/api/fabrication/artifacts/'+sha+suffix,{credentials:'same-origin',signal:controller.signal});
   if(!response.ok)throw Error('HTTP '+response.status);
   return await decode(response);
  }catch(error){throw Error(controller.signal.aborted?'Request timed out or cancelled':error.message);}
  finally{clearTimeout(timer);current.abort.signal.removeEventListener('abort',cancel);}
 }
 function retry(detail){
  if(!live())return;
  caption.textContent=detail+' · original retained';
  const button=document.createElement('button');button.type='button';button.textContent='Retry preview';button.style.cssText='margin-left:8px;min-height:44px';
  button.onclick=()=>{stopInlineGeometry();syncInlineGeometry();};caption.append(button);
 }
 (async()=>{
  caption.textContent='Loading asset geometry…';
  let reason;
  try{
   const cached=incomingVisualCache.get(sha);
   const selected=stageSnapshot?.items?.find(item=>item.id===selectedStageId);
   const packageSha=selected?.package_sha;
   const sourceSha=/^[0-9a-f]{64}$/.test(packageSha||'')&&packageSha!==sha?packageSha:null;
   let sourceVisual=!!cached&&!cached.exact;
   let model=cached?.geometry;
   if(!model&&sourceSha){
    try{
     const response=await fetch('/api/fabrication/artifacts/'+sourceSha+'/geometry',{credentials:'same-origin',signal:current.abort.signal});
     if(response.ok){model=await response.json();sourceVisual=true;}
    }catch(error){if(!live())return;}
   }
   if(!model)model=await request('/geometry',r=>r.json());
   const {mountViewer}=await import('/static/hmi_model_viewer.js');
   if(!live())return;
   host.hidden=false;
   current.viewer=mountViewer(host,model);
   await current.viewer.ready;
   if(live())caption.textContent=sourceVisual?'Gallery source geometry · not executable verification':'Interactive exact G-code deposition approximation';
   return;
  }catch(error){
   if(!live())return;
   reason=error.message;current.viewer?.dispose();current.viewer=null;host.hidden=true;host.replaceChildren();
  }
  caption.textContent='Geometry: '+reason+' · loading PNG fallback…';
  try{
   const blob=await request('/thumbnail?format=png',r=>r.blob());
   if(!live())return;
   current.objectUrl=URL.createObjectURL(blob);
   image.src=current.objectUrl;
   await image.decode();
   if(!live())return;
   image.hidden=false;caption.textContent='G-code PNG approximation · 3D unavailable: '+reason;
  }catch(error){if(live()){image.hidden=true;retry('Geometry: '+reason+' · PNG: '+error.message);}}
 })();
}

async function boundedDiagnostic(url,timeout=DIAGNOSTIC_TIMEOUT_MS){
 const controller=new AbortController();
 let timer;
 try{
  return await Promise.race([
   (async()=>{
    const response=await fetch(url,{credentials:'same-origin',cache:'no-store',signal:controller.signal});
    if(!response.ok)throw Error('HTTP '+response.status);
    return await response.json();
   })(),
   new Promise((_,reject)=>{timer=setTimeout(()=>{reject(Error('Timed out after '+timeout/1000+' seconds'));controller.abort();},timeout);})
  ]);
 }finally{clearTimeout(timer);}
}
function reviewStage(){
 return stageSnapshot?.items?.find(item=>item.id===reviewStageId&&item.sha256===reviewStageSha);
}
function resetReviewChecks(){
 for(const checkbox of document.querySelectorAll('[data-review-check]'))checkbox.checked=false;
}
function resetReviewSession(){
 ++reviewDiagnosticGeneration;
 reviewStageId='';reviewStageSha='';reviewStep='selection';reviewError='';
 inspectionCapability=null;reviewLayerMetadata=null;reviewLayerError='';reviewCapabilityError='';reviewDiagnosticsPending=false;
 resetReviewChecks();
 archiveStageKey='';
}
function publishReviewPresentation(active){if(hmiMode&&window.parent!==window)window.parent.postMessage({type:'neptune:print-review',active},location.origin);}
function paintReview(){
 const item=reviewStage();
 const active=!!item&&selectedStageId===reviewStageId;
 const host=$('incoming-selection');
 host.dataset.step=active?'review':'selection';
 syncInlineGeometry();
 publishReviewPresentation(active);
 $('incoming-review-flow').hidden=!active;
 if(!active){closeLayerPad();return;}
 if($('review-layer-keypad').open){if(layerPadIdentity!==layerPadCurrent()||stageActionInFlight)closeLayerPad();else paintLayerPad();}
 $('review-title').textContent=item.filename;
 $('review-title').title=item.filename;
 $('review-artifact').textContent='Exact G-code · SHA-256 '+item.sha256.slice(0,20)+' · '+item.status.replaceAll('_',' ');
 const wantsInspection=$('review-inspection-enabled').checked;
 $('review-inspection-mode').hidden=!wantsInspection;
 $('review-inspection-layer').hidden=!wantsInspection||$('review-inspection-mode').value!=='specified';
 const layer=Number($('review-inspection-mode').value==='first'?1:$('review-inspection-layer').value);
 const validLayer=!!reviewLayerMetadata&&Number.isInteger(layer)&&layer>=1&&layer<reviewLayerMetadata.layer_count;
 const inspectionReady=!reviewDiagnosticsPending&&inspectionCapability?.scheduled_pause===true&&inspectionCapability?.automatic_parking===true&&validLayer;
 $('review-inspection-status').textContent=!wantsInspection
  ?reviewLayerMetadata?.layer_count===1?'Single layer · finish normally':'Uninterrupted print'
  :reviewCapabilityError||(inspectionCapability&&(!inspectionCapability.scheduled_pause||!inspectionCapability.automatic_parking)?inspectionCapability.reason||'Inspection unavailable on this host':'')||reviewLayerError||
  (!reviewLayerMetadata?'Checking layers…':!validLayer?'Choose a completed layer before the final layer':
   !inspectionCapability?'Checking inspection capability…':!inspectionReady?(inspectionCapability.reason|| (reviewDiagnosticsPending?'Checking inspection diagnostics…':inspectionCapability.scheduled_pause!==true?'Scheduled pause unavailable':inspectionCapability.automatic_parking!==true?'Automatic parking unavailable':'Inspection unavailable on this host')):'Layer '+layer+' of '+reviewLayerMetadata.layer_count);
 $('review-inspection-status').dataset.tone=!wantsInspection?'neutral':inspectionReady?'ready':'warning';
 const monitoring=reviewStep==='monitoring';
 const retry=$('review-diagnostic-retry');
 retry.hidden=monitoring||!(reviewLayerError||reviewCapabilityError);
 retry.disabled=stageActionInFlight||reviewDiagnosticsPending;
 $('review-inspection-status').dataset.state=reviewDiagnosticsPending?'loading':reviewLayerError||reviewCapabilityError?'failed':inspectionReady?'ready':'unavailable';
 $('review-checks').hidden=monitoring;
 const checks=[...document.querySelectorAll('[data-review-check]')];
 const checked=checks.length===4&&checks.every(input=>input.checked);
 $('review-monitor').hidden=!monitoring;
 $('review-confirm').hidden=monitoring;
 $('review-back').textContent=monitoring?'Back to queue':'Back to selection';
 $('review-back').disabled=stageActionInFlight;
 for(const control of [...checks,$('review-inspection-enabled'),$('review-inspection-mode'),$('review-inspection-layer')])control.disabled=stageActionInFlight;
 const controlsAvailable=stageCapabilities?.enabled===true&&!(stageCapabilities?.print_blockers||[]).length;
 const deliveryAvailable=item.status==='delivered_octoprint_local'||stageSnapshot?.usb_delivery_enabled===true;
 const validStatus=['staged_requires_compatibility_confirmation','delivered_octoprint_local'].includes(item.status);
 const authorized=stageRefreshHealthy&&controlsAvailable&&deliveryAvailable&&validStatus;
 $('review-no-inspection').hidden=monitoring||!wantsInspection||inspectionReady;
 $('review-no-inspection').disabled=stageActionInFlight;
 $('review-confirm').disabled=monitoring||stageActionInFlight||!checked||!authorized||(wantsInspection&&!inspectionReady);
 $('review-readiness').dataset.tone=authorized&&checked&&!reviewError&&(!wantsInspection||inspectionReady)&&!monitoring?'ready':'warning';
 $('review-confirm').textContent=wantsInspection&&inspectionReady?'Start · inspect after layer '+layer:'Confirm & Start Print';
 $('review-readiness').textContent=monitoring
  ?'Start requested · verify live printer telemetry'
  :reviewError||(!stageRefreshHealthy?'Queue refresh unavailable · waiting for current inventory':!controlsAvailable
    ?(stageCapabilities?.print_blockers||[]).join(' · ')||stageCapabilityError||'OctoPrint operator controls are unavailable'
    :!deliveryAvailable?'OctoPrint delivery is unavailable'
    :!validStatus?'Stage is no longer eligible for starting'
    :wantsInspection&&!inspectionReady?'Inspection blocked: '+$('review-inspection-status').textContent+' · turn off Pause for layer inspection to print uninterrupted'
    :!checked?'Confirm all four physical readiness checks'
    :'Ready for explicit physical start confirmation');
}
function openReview(item){
 if(!item||!['staged_requires_compatibility_confirmation','delivered_octoprint_local'].includes(item.status))return;
 reviewStageId=item.id;reviewStageSha=item.sha256;reviewStep='review';reviewError='';
 inspectionCapability=null;reviewLayerMetadata=null;reviewLayerError='';reviewCapabilityError='';
 $('review-inspection-enabled').checked=false;$('review-inspection-mode').value='first';$('review-inspection-layer').value='1';
 selectedStageId=item.id;resetReviewChecks();
 archiveStageKey='';
 renderArchiveStages(stageSnapshot,stageCapabilities);
}
function loadReviewDiagnostics(item){
 const generation=++reviewDiagnosticGeneration;
 const current=()=>generation===reviewDiagnosticGeneration&&reviewStageId===item.id&&reviewStageSha===item.sha256;
 reviewDiagnosticsPending=true;inspectionCapability=null;reviewLayerMetadata=null;reviewLayerError='';reviewCapabilityError='';paintReview();
 const capabilityRequest=boundedDiagnostic('/api/fabrication/inspection/capabilities').then(cap=>{
  if(current()){if(!cap||typeof cap.scheduled_pause!=='boolean'||typeof cap.automatic_parking!=='boolean')throw Error('Invalid inspection capability');inspectionCapability=cap;paintReview();}
 }).catch(error=>{if(current()){inspectionCapability=null;reviewCapabilityError='Inspection capability: '+error.message;paintReview();}});
 const layerRequest=boundedDiagnostic('/api/fabrication/artifacts/'+encodeURIComponent(item.sha256)+'/layers?summary=true',60000).then(meta=>{
  if(!current())return;
  if(!Number.isInteger(meta.layer_count)||meta.layer_count<1)throw Error('Invalid layer count');
  reviewLayerMetadata=meta;
  if(meta.layer_count===1)$('review-inspection-enabled').checked=false;
  $('review-inspection-layer').max=String(Math.max(1,meta.layer_count-1));paintReview();
 }).catch(error=>{if(current()){reviewLayerError='Layer metadata: '+error.message;paintReview();}});
 Promise.allSettled([capabilityRequest,layerRequest]).then(()=>{if(current()){reviewDiagnosticsPending=false;paintReview();}});
}
function closeReview(){
 if(stageActionInFlight)return;
 resetReviewSession();
 if(stageSnapshot)renderArchiveStages(stageSnapshot,stageCapabilities);
 else{$('incoming-review-flow').hidden=true;$('incoming-selection').dataset.step='selection';publishReviewPresentation(false);}
}
async function postStageAction(stageId,operation,payload){
 const response=await fetch('/api/fabrication/staging/'+encodeURIComponent(stageId)+'/'+operation,{
  method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)
 });
 const body=await response.json().catch(()=>({}));
 if(!response.ok)throw Error(body.detail||operation+' rejected ('+response.status+')');
 return body;
}
async function submitReviewedPrint(){
 const item=reviewStage();
 if(!item||stageActionInFlight||$('review-confirm').disabled)return;
 const stageId=item.id,sha=item.sha256,status=item.status;
 const enabled=$('review-inspection-enabled').checked;
 const afterLayer=enabled?Number($('review-inspection-mode').value==='first'?1:$('review-inspection-layer').value):null;
 if(stageActionInFlight||$('review-confirm').disabled||reviewStage()?.id!==stageId||reviewStage()?.sha256!==sha||$('review-inspection-enabled').checked!==enabled||(enabled&&Number($('review-inspection-mode').value==='first'?1:$('review-inspection-layer').value)!==afterLayer))return;
 // Capture the selected stage before any asynchronous operation. Polling must never retarget it.
 stageActionInFlight=true;reviewError='';paintReview();
 try{
  if(!reviewStage()||reviewStage().id!==stageId||reviewStage().sha256!==sha)throw Error('Submission changed during review');
  if(status==='staged_requires_compatibility_confirmation'){
   const delivered=await postStageAction(stageId,'deliver',{confirmation:'DELIVER '+stageId,compatibility_acknowledged:true});
   if(delivered.stage_id!==stageId||delivered.sha256!==sha||delivered.selected!==false||delivered.print_started!==false)throw Error('Delivery acknowledgement unverified; inspect printer state before retrying');
  }else if(status!=='delivered_octoprint_local')throw Error('Submission no longer eligible for physical start');
  if(!stageRefreshHealthy||!reviewStage()||reviewStage().id!==stageId||reviewStage().sha256!==sha)throw Error('Submission changed before start');
  const started=await postStageAction(stageId,'start',{confirmation:'START '+stageId,
   inspection:{enabled,after_layer:afterLayer}});
  if(started.stage_id!==stageId||started.sha256!==sha||started.accepted!==true||started.print_start_requested!==true)throw Error('Start acknowledgement unverified; inspect printer and OctoPrint before retrying');
  reviewStep='monitoring';
  message('Start request accepted. Physical print activity is not yet verified; supervise the first layer.');
 }catch(error){
  reviewStep='review';reviewError='Start not confirmed: '+error.message+' · Check the current stage before retrying';
  resetReviewChecks();message(reviewError);
 }finally{
  stageActionInFlight=false;archiveStageKey='';
  paintReview();
  await refreshArchiveStages({fresh:true});
 }
}
$('review-no-inspection').onclick=()=>{
 if(stageActionInFlight)return;
 $('review-inspection-enabled').checked=false;
 $('review-inspection-enabled').dispatchEvent(new Event('change'));
};
$('review-diagnostic-retry').onclick=()=>{const item=reviewStage();if(item&&!stageActionInFlight&&!reviewDiagnosticsPending)loadReviewDiagnostics(item);};
$('review-back').onclick=closeReview;
$('review-confirm').onclick=submitReviewedPrint;
for(const checkbox of document.querySelectorAll('[data-review-check]'))checkbox.addEventListener('change',()=>{reviewError='';paintReview();});
for(const control of ['review-inspection-enabled','review-inspection-mode','review-inspection-layer'])
 $(''+control).addEventListener('change',()=>{
  reviewError='';
  if(control==='review-inspection-enabled'){
   if($(control).checked){const item=reviewStage();if(item)loadReviewDiagnostics(item);}
   else{++reviewDiagnosticGeneration;reviewDiagnosticsPending=false;reviewLayerError='';reviewCapabilityError='';}
  }
  paintReview();
 });
// Contextual touchscreen input; only Apply mutates the existing inspection field.
const layerField=$('review-inspection-layer'),layerPad=$('review-layer-keypad');
let layerDraft='',layerPadIdentity='',layerDraftFresh=false;
function layerPadMaximum(){return Math.max(0,(reviewLayerMetadata?.layer_count||0)-1);}
function layerPadCurrent(){return reviewStageId+':'+reviewStageSha;}
function paintLayerPad(){
 const max=layerPadMaximum(),value=Number(layerDraft);
 $('review-layer-draft').textContent=layerDraft||'—';
 $('review-layer-range').textContent=max?'Completed layers 1–'+max:'Layer count pending · entry allowed; preflight still requires verification';
 layerPad.querySelector('[data-key="apply"]').disabled=!Number.isSafeInteger(value)||value<1||(max>0&&value>max)||stageActionInFlight||layerPadIdentity!==layerPadCurrent();
}
function closeLayerPad(){if(layerPad.open)layerPad.close();}
if(hmiMode){
 layerField.type='text';layerField.readOnly=true;layerField.inputMode='none';layerField.setAttribute('role','button');layerField.setAttribute('aria-haspopup','dialog');
 layerField.addEventListener('click',()=>{
  if(layerField.disabled||layerField.hidden||layerPad.open)return;
  layerDraft=String(layerField.value);layerDraftFresh=true;layerPadIdentity=layerPadCurrent();paintLayerPad();layerPad.showModal();
 });
 layerField.addEventListener('keydown',event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();layerField.click();}});
 layerPad.addEventListener('click',event=>{
  const key=event.target.closest('button[data-key]')?.dataset.key;if(!key)return;
  if(key==='cancel'){closeLayerPad();return;}
  if(key==='apply'){
   paintLayerPad();if(layerPad.querySelector('[data-key="apply"]').disabled)return;
   layerField.value=String(Number(layerDraft));closeLayerPad();layerField.dispatchEvent(new Event('change',{bubbles:true}));return;
  }
  if(layerDraftFresh&&/^\d$/.test(key))layerDraft='';
  layerDraftFresh=false;
  if(key==='clear')layerDraft='';
  else if(key==='backspace')layerDraft=layerDraft.slice(0,-1);
  else if(key==='minus'||key==='plus')layerDraft=String(Math.max(1,Math.min(layerPadMaximum()||999999,Number(layerDraft||0)+(key==='plus'?1:-1))));
  else if(/^\d$/.test(key))layerDraft=(layerDraft+key).replace(/^0+(?=\d)/,'').slice(0,Math.max(1,String(layerPadMaximum()||999999).length));
  paintLayerPad();
 });
 layerPad.addEventListener('cancel',event=>{event.preventDefault();closeLayerPad();});
 window.addEventListener('pagehide',closeLayerPad);
 document.addEventListener('visibilitychange',()=>{if(document.hidden)closeLayerPad();});
 window.addEventListener('message',event=>{if(event.origin===location.origin&&event.source===window.parent&&event.data?.type==='neptune:presentation'&&event.data.active===false)closeLayerPad();});
}
function archiveActive(){return presentationActive&&!document.hidden&&(!document.body.classList.contains('hmi')||document.body.dataset.workspace!=='cad');}
let candidateRows=null, candidateProject=null;
async function refreshExecutableCandidates(){
 if(!archiveActive()||candidatesRefreshing||(document.body.classList.contains('hmi')&&document.body.dataset.workspace!=='archive'))return;
 candidatesRefreshing=true;
 try{
  const scope=packageFilter;
  const response=await fetch('/api/fabrication/library/executables'+(scope?'?package_sha='+encodeURIComponent(scope):''),{credentials:'same-origin'});
  if(response.status===401){$('login').hidden=false;message('Operator authentication required to browse archived prints.');return;}
  if(!response.ok)throw Error('Archived executable inventory unavailable ('+response.status+')');
  $('login').hidden=true;
  const data=await response.json(), rows=data.items||[];
  if(!archiveActive()||(hmiMode&&document.body.dataset.workspace!=='archive'))return;
  if(scope!==packageFilter)return;
  if(scope){
   const project=await fetchPlateInventory(plateSelection(scope)).catch(()=>null);
   if(scope!==packageFilter||!archiveActive())return;
   candidateProject=project?{sha:scope,plates:project.plates||[]}:null;
  }
  candidateRows=rows;paintCandidates(rows);
 }catch(error){message('Archived candidates unavailable: '+error.message);}finally{candidatesRefreshing=false;}
}
function paintCandidates(rows){
  const query=($('candidate-query').value||'').trim().toLowerCase();
  if(!archiveActive()||(document.body.classList.contains('hmi')&&document.body.dataset.workspace!=='archive'))return;
  const nextKey=JSON.stringify([rows,candidateProject,packageFilter,plateFilter,query,pages.archive,pendingStages.map(stage=>[stage.sha256,stage.status])]);
  if(nextKey===candidateKey)return;
  candidateKey=nextKey;
  const selection=plateSelection(packageFilter,plateFilter);
  const scoped=rows.filter(item=>!selection||matchingSources(item,selection).length);
  const pendingSha=new Set(pendingStages.filter(stage=>stage.status==='staged_requires_compatibility_confirmation').map(stage=>stage.sha256));
  const matched=scoped.filter(item=>!query||String(item.filename).toLowerCase().includes(query)||item.sha256.includes(query));
  matched.sort((a,b)=>Number(pendingSha.has(b.sha256))-Number(pendingSha.has(a.sha256))||String(b.ingested_at||'').localeCompare(String(a.ingested_at||'')));
  $('candidate-scope').textContent=packageFilter
   ?'Exact 3MF package '+packageFilter.slice(0,12)+(plateFilter?' · Plate '+plateFilter:' · All plates')+' · '+matched.length+' executable(s)'
   :matched.length+' archived executable(s) · newest first';
  $('clear-candidate-filter').hidden=!packageFilter;
  const host=$('candidate-list');host.replaceChildren();
  let browse=$('browse-build-plates');
  if(!browse){
   browse=document.createElement('button');browse.id='browse-build-plates';browse.type='button';browse.textContent='Browse build plates';
   $('clear-candidate-filter').before(browse);
  }
  browse.hidden=!packageFilter||candidateProject?.sha!==packageFilter;
  browse.onclick=async()=>{
   const scope=packageFilter,project=candidateProject;
   if(!project||project.sha!==scope)return;
   try{
    const {openProjectPlateViewer}=await import('/static/fabrication_plate_viewer.js');
    if(scope!==packageFilter||!archiveActive())return;
    openProjectPlateViewer(project,plateFilter,id=>{
     if(scope!==packageFilter||!archiveActive())return;
     plateFilter=id;pages.archive=0;candidateKey='';paintCandidates(candidateRows||[]);
    });
   }catch(error){message(error.message);}
  };
  const visible=pageItems('archive',hmiMode?matched:matched.slice(0,60));host.style.setProperty('--page-columns',String(Math.max(1,visible.length)));
  if(!matched.length){
   host.append(text('p',packageFilter
    ?'No executable G-code is registered for this exact 3MF package. Upload the sliced .gcode.3mf from OrcaSlicer, then refresh.'
    :'No matching archived executable G-code. Upload a sliced plate from OrcaSlicer or clear the search.'));
   return;
  }
  for(const item of visible){
   const card=document.createElement('button');card.type='button';card.className='candidate-item';
   const label=text('span','');label.className='candidate-identity';
   const sources=matchingSources(item,selection);
   const source=sources.length===1?sources[0]:null;
   const image=document.createElement('img');image.loading='lazy';image.alt='Archived G-code extrusion preview';image.style.cssText='width:100%;max-height:100px;object-fit:contain';image.src='/api/fabrication/artifacts/'+item.sha256+'/thumbnail?format=png';image.onerror=()=>image.remove();card.append(image);
   label.append(
    text('strong',item.filename),
    text('small','SHA-256 '+item.sha256.slice(0,16)+(source?' · 3MF plate '+source.plate:' · archived G-code'))
   );
   const alreadyQueued=pendingStages.some(stage=>stage.status==='staged_requires_compatibility_confirmation'&&stage.sha256===item.sha256&&(!selection||(source&&stage.package_sha===source.source_sha256&&String(stage.plate_id)===String(source.plate))));
   const ambiguous=Boolean(selection&&!source);
   const action=text('span',alreadyQueued?'Queued in Print Bay':ambiguous?'Choose a source plate':'Prepare print');
   action.className='candidate-action';
   card.disabled=alreadyQueued||ambiguous||!/^[0-9a-f]{64}$/.test(item.sha256);
   card.title=alreadyQueued?'Already staged in incoming jobs':'Stage this exact archived G-code without starting a print';
   card.onclick=async()=>{
    if(!confirm('Stage this exact archived G-code? Verify printer compatibility, filament, orientation and supports before copying to OctoPrint. No heating, selection or printing will occur.'))return;
    card.disabled=true;
    try{
     const params=new URLSearchParams();if(selection&&!source)throw Error('Select an unambiguous source plate before staging');if(selection&&source){params.set('package_sha',source.source_sha256);params.set('plate_id',source.plate);}
     const result=await fetch('/api/fabrication/artifacts/'+item.sha256+'/stage?'+params,{method:'POST',credentials:'same-origin'});
     const body=await result.json().catch(()=>({}));
     if(!result.ok)throw Error(body.detail||'Staging rejected ('+result.status+')');
     message('Exact artifact staged. Review compatibility before delivery; no print started.');
     archiveStageKey='';await refreshArchiveStages();
    }catch(error){message(error.message);}finally{card.disabled=false;}
   };
   card.append(label,action);
   const wrapper=document.createElement('div');wrapper.className='candidate-preview-group';wrapper.append(card);
   const inspect=document.createElement('button');inspect.type='button';inspect.textContent='Inspect 3D';inspect.onclick=()=>import('/static/fabrication_plate_viewer.js').then(m=>m.openPlateViewer(item.sha256,item.filename+(source?' · Plate '+source.plate:''))).catch(e=>message(e.message));wrapper.append(inspect);host.append(wrapper);
  }
  if(!hmiMode&&matched.length>60)host.append(text('p','Showing 60 of '+matched.length+' matches. Refine the search to find an older exact artifact.'));
}
function refreshArchiveStages({fresh=false}={}){
 if(!archiveActive())return Promise.resolve();
 if(stageRefreshPromise&&!fresh)return stageRefreshPromise;
 const generation=++stageRefreshGeneration;
 const current=()=>generation===stageRefreshGeneration&&archiveActive();
 const task=readArchiveStages(current);
 stageRefreshPromise=task;
 return task.finally(()=>{if(stageRefreshPromise===task)stageRefreshPromise=null;});
}
async function readArchiveStages(current){
 try{const response=await fetch('/api/fabrication/staging/queue');if(response.status===401){if(current())$('login').hidden=false;throw Error('Operator authentication required');}if(!response.ok)throw Error('Stage inventory unavailable ('+response.status+')');
  const data=await response.json();
  if(!current())return;
  $('login').hidden=true;
  const items=[...(data.items||[])].sort((a,b)=>Number(b.status==='staged_requires_compatibility_confirmation')-Number(a.status==='staged_requires_compatibility_confirmation')||String(b.created_at||'').localeCompare(String(a.created_at||'')));
  let capabilities=null;
  try{
   const response=await fetch('/api/octoprint/control/capabilities',{credentials:'same-origin',cache:'no-store'});
   if(!response.ok)throw Error('HTTP '+response.status);
   capabilities=await response.json();stageCapabilityError='';
  }catch(error){stageCapabilityError='OctoPrint control check failed: '+error.message;}
  if(!current())return;
  pendingStages=items;
  const error=$('archive-error');error.hidden=true;error.textContent='';
  stageRefreshHealthy=true;
  stageSnapshot={...data,items};stageCapabilities=capabilities;paintInspection();
  renderArchiveStages(stageSnapshot,stageCapabilities);
 }catch(error){
  if(!current())return;
  const health=$('archive-error');health.hidden=false;
  health.textContent='Unable to refresh pending submissions: '+error.message+' · Retrying automatically';
  archiveStageKey='';stageRefreshHealthy=false;stageCapabilities=null;paintInspection();
  $('archive-stage-panel').hidden=false;
  paintReview();
  for(const button of document.querySelectorAll('#incoming-actions button,#archive-stage-cards .plate button'))button.disabled=true;
 }
}
async function chooseStagedPlate(item){
 // A standalone G-code has one executable, not a proven source plate number.
 if(!stageRefreshHealthy||selectedStageId!==item.id)return;
 const identity=item.id,sha=item.sha256;
 try{
  const {openProjectPlateViewer}=await import('/static/fabrication_plate_viewer.js');
  let project={sha,name:item.filename,standalone:true,plates:[{id:'1',name:'Standalone G-code',sha256:sha,
   executableGeometry:true,executables:[{sha256:sha}]}]};
  let plateId='1';
  if(/^[0-9a-f]{64}$/.test(item.package_sha||'')&&String(item.plate_id||'')){
   const inventory=await fetchPlateInventory(plateSelection(item.package_sha));
   const plate=inventory.plates.find(p=>String(p.id)===String(item.plate_id));
   if(!plate||!plate.executables?.some(e=>e.sha256===sha))throw Error('Exact source plate relationship unavailable');
   project={sha:item.package_sha,name:item.filename,plates:inventory.plates};
   plateId=String(item.plate_id);
  }
  if(!stageRefreshHealthy||selectedStageId!==identity)return;
  openProjectPlateViewer(project,plateId,async id=>{
   if(!stageRefreshHealthy||selectedStageId!==identity||stageActionInFlight)return;
   if(id===plateId){
    const current=stageSnapshot?.items?.find(x=>x.id===identity&&x.sha256===sha);
    if(current)openReview(current);
    return;
   }
   const plate=project.plates.find(p=>String(p.id)===id);
   if(!item.package_sha||plate?.executables?.length!==1)return;
   const executable=plate.executables[0].sha256;
   if(!/^[0-9a-f]{64}$/.test(executable||''))return;
   stageActionInFlight=true;
   try{
    const query=new URLSearchParams({package_sha:item.package_sha,plate_id:id});
    const response=await fetch('/api/fabrication/artifacts/'+executable+'/stage?'+query,{method:'POST',credentials:'same-origin'});
    const body=await response.json();
    if(!response.ok||!body.id||body.sha256!==executable)throw Error(body.detail||'Exact plate staging failed');
    pendingPreparedStage={id:body.id,sha256:executable,packageSha:item.package_sha,plateId:id};
    selectedStageId=body.id;archiveStageKey='';await refreshArchiveStages({fresh:true});
   }catch(error){message(error.message);}
   finally{stageActionInFlight=false;archiveStageKey='';if(stageSnapshot&&stageRefreshHealthy)renderArchiveStages(stageSnapshot,stageCapabilities);}
  },{requirePlate:true,requireUniqueExecutable:true,applyLabel:'Review selected G-code'});
 }catch(error){message(error.message);}
}
async function choosePreparedPlate(item){
 const sha=item.package_sha,identity=item.id;
 const generation=++preparationGeneration;
 const current=()=>generation===preparationGeneration&&selectedStageId===identity&&archiveActive()&&(!hmiMode||document.body.dataset.workspace==='incoming');
 try{
  const inventory=await fetchPlateInventory(plateSelection(sha));
  const {openProjectPlateViewer}=await import('/static/fabrication_plate_viewer.js');
  if(!current())return;
  openProjectPlateViewer({sha,name:item.filename,plates:inventory.plates},preparedPlateChoices.get(sha)||'',async id=>{
   if(!current()||stageActionInFlight||!stageRefreshHealthy||!stageSnapshot?.preparations?.some(p=>p.package_sha===sha))return;
   const selection=plateSelection(sha,id);if(!selection?.plateId)return;
   preparedPlateChoices.set(sha,selection.plateId);
   stageActionInFlight=true;
   try{
    const response=await fetch('/api/fabrication/slicer-projects/'+sha+'/prepare/'+encodeURIComponent(selection.plateId),{method:'POST',credentials:'same-origin'});
    const body=await response.json();
    if(!response.ok)throw Error(body.detail||'Plate preparation rejected');
    if(!body.id||!/^[0-9a-f]{64}$/.test(body.sha256))throw Error('Invalid prepared stage identity');
    pendingPreparedStage={id:body.id,sha256:body.sha256,packageSha:sha,plateId:selection.plateId};
    closePlateViewer();
    selectedStageId=body.id;archiveStageKey='';
    await refreshArchiveStages({fresh:true});
    if(pendingPreparedStage)message('Plate prepared · waiting for exact stage inventory');
   }catch(error){message(error.message);}
   finally{stageActionInFlight=false;archiveStageKey='';if(stageSnapshot&&stageRefreshHealthy)renderArchiveStages(stageSnapshot,stageCapabilities);else paintReview();}
  },{requirePlate:true,applyLabel:'Prepare selected plate'});
 }catch(error){message(error.message);}
}
function renderArchiveStages(data,capabilities){
  const preparations=(data.preparations||[]).map(p=>({...p,id:'prepare:'+p.package_sha,sha256:p.package_sha,status:'package_preparation'}));
  const items=[...preparations,...(data.items||[])];
  if(incomingFocus){
   const target=incomingFocus;
   const match=items.find(item=>target.preparation?item.status==='package_preparation'&&item.package_sha===target.sha256:target.stageId?item.id===target.stageId&&(!target.sha256||item.sha256===target.sha256):item.status!=='package_preparation'&&item.sha256===target.sha256);
   if(match){if(target.sha256&&match.sha256&&incomingVisualCache.has(target.sha256)&&match.sha256!==target.sha256){incomingVisualCache.set(match.sha256,{...incomingVisualCache.get(target.sha256),exact:false});}selectedStageId=match.id;incomingFocus=null;pendingPreparedStage=null;archiveStageKey='';}
  }
  if(pendingPreparedStage&&selectedStageId===pendingPreparedStage.id){
   const expected=pendingPreparedStage;
   const exact=items.find(item=>item.id===expected.id&&item.sha256===expected.sha256&&item.package_sha===expected.packageSha&&String(item.plate_id)===String(expected.plateId));
   if(exact&&stageRefreshHealthy&&!stageActionInFlight){pendingPreparedStage=null;openReview(exact);return;}
  }else if(!items.some(item=>item.id===selectedStageId))selectedStageId=items[0]?.id||'';
  if(reviewStageId&&!items.some(item=>item.id===reviewStageId&&item.sha256===reviewStageSha))resetReviewSession();
  const key=JSON.stringify([data,capabilities?.enabled===true,selectedStageId,stageActionInFlight,reviewStageId,reviewStep]);
  if(key===archiveStageKey){paintReview();return;}archiveStageKey=key;
  $('archive-stage-panel').hidden=!items.length&&!document.body.classList.contains('hmi');document.body.classList.toggle('has-archive-stages',!!items.length);$('archive-stage-cards').replaceChildren();
  refreshExecutableCandidates();
  if(!items.length)$('archive-stage-cards').append(text('p','No incoming submissions. Send a sliced plate from OrcaSlicer.'));
  const selectedHost=$('incoming-selection');
  const selectedImage=$('incoming-thumbnail');
  const selectedTitle=$('incoming-title'),selectedStatus=$('incoming-status'),selectedProvenance=$('incoming-provenance');
  const selectedActions=$('incoming-actions');selectedActions.replaceChildren();
  const selected=items.find(item=>item.id===selectedStageId);
  selectedHost.hidden=false;
  const caption=$('incoming-preview-caption');
  const nextPreviewIdentity=selected?(selected.status==='package_preparation'?(incomingVisualCache.has(selected.package_sha)?selected.id+':'+selected.package_sha:''):selected.id+':'+selected.sha256):'';
  const previewChanged=nextPreviewIdentity!==previewIdentity;
  if(previewChanged||!nextPreviewIdentity){
   clearTimeout(previewTimer);selectedImage.onload=null;selectedImage.onerror=null;
   selectedImage.hidden=true;selectedImage.removeAttribute('src');previewIdentity=nextPreviewIdentity;stopInlineGeometry();
  }
  selectedTitle.textContent=selected?.filename||(pendingPreparedStage?'Waiting for prepared plate':'No incoming submission');
  selectedTitle.title=selected?.filename||'';
  selectedStatus.textContent=selected?selected.status.replaceAll('_',' ')+' · G-code '+selected.sha256.slice(0,12):'Send a sliced plate from OrcaSlicer';
  selectedProvenance.textContent='Source 3MF relationship unverified';
  selectedProvenance.title='';
  if(previewChanged||!nextPreviewIdentity)caption.textContent='Waiting for an executable preview';
  if(selected?.status==='package_preparation'){
   selectedStatus.textContent='Incoming preparation · build plate not selected';
   selectedProvenance.textContent='Exact 3MF · '+selected.package_sha.slice(0,16);
   caption.textContent='Select a printable build plate before executable review';
  }else if(selected&&/^[0-9a-f]{64}$/.test(selected.sha256)){
   // The server constructs the submission key after validating the exact package/executable relationship.
   const match=/^orca:([0-9a-f]{64}):([0-9a-f]{64})$/.exec(selected.slicer_submission_key||'');
   const packageSha=selected.package_sha||(match&&match[2]===selected.sha256&&match[1]!==selected.sha256?match[1]:null);
   selectedProvenance.textContent=packageSha?'Exact submitted 3MF · '+packageSha.slice(0,16)+(selected.plate_id?' · Plate '+selected.plate_id:''):'Source 3MF relationship unverified';
   selectedProvenance.title=packageSha||'No verified source package for this submission';
   const inspect=document.createElement('button');inspect.type='button';inspect.textContent='Inspect exact G-code in 3D';inspect.onclick=()=>import('/static/fabrication_plate_viewer.js').then(m=>m.openPlateViewer(selected.sha256,selected.filename)).catch(e=>message(e.message));selectedActions.append(inspect);
  }
  // Keep the selected job's review actions available even when its queue page changes.
  const visible=pageItems('incoming',items);
  const visibleIds=new Set(visible.map(item=>item.id));
  for(const item of items){if(hmiMode&&!visibleIds.has(item.id)&&item.id!==selectedStageId)continue;const card=text('article','');card.className='plate';
   const image=document.createElement('img');if(item.status!=='package_preparation'&&!document.body.classList.contains('hmi'))image.src='/api/fabrication/artifacts/'+item.sha256+'/thumbnail';image.loading='lazy';image.alt='Archived deposited-filament approximation';image.style.cssText='width:100%;height:95px;object-fit:contain';image.onerror=()=>image.replaceWith(text('p','Preview unavailable · original retained'));
   const button=text('button','Copy to OctoPrint local');button.disabled=!data.usb_delivery_enabled||item.status!=='staged_requires_compatibility_confirmation';
   button.onclick=async()=>{if(!confirm('Confirm this artifact is suitable for the configured printer. Check its material, temperatures and slicer settings. Copy to OctoPrint local storage? No print will start.'))return;
    button.disabled=true;try{const result=await fetch('/api/fabrication/staging/'+item.id+'/deliver',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({confirmation:'DELIVER '+item.id,compatibility_acknowledged:true})});const body=await result.json();if(!result.ok)throw Error(body.detail||'Delivery rejected');message('Verified archived copy delivered to OctoPrint local storage. No print selected or started.');}catch(error){message(error.message);}finally{archiveStageKey='';refreshArchiveStages();}};
   card.append(image,text('h3',item.filename),text('p',item.status.replaceAll('_',' ')));
   if(['print_start_pending','print_start_unknown','print_start_requested'].includes(item.status)&&!item.execution_id){
    const reconcile=text('button','Reconcile after inspection');reconcile.type='button';
    reconcile.onclick=async()=>{
     if(!confirm('Inspect the physical printer and OctoPrint first. Confirm there is no active or queued print and record this attempt as reconciled? No printer command will be sent.'))return;
     try{
      await postStageAction(item.id,'reconcile',{confirmation:'RECONCILE '+item.id,inspected:true});
      message('Start outcome reconciled by operator; this attempt cannot be restarted.');
      archiveStageKey='';await refreshArchiveStages({fresh:true});
     }catch(error){message(error.message);}
    };card.append(reconcile);
   }
   if(item.status==='package_preparation'){
    const review=text('button','Review & Print');review.className='primary';review.type='button';
    review.onclick=()=>choosePreparedPlate(item);card.append(review);
   }
   if(['staged_requires_compatibility_confirmation','delivered_octoprint_local'].includes(item.status)){
    const review=text('button','Review & Print');review.className='primary';review.type='button';
    review.title='Open the exact-submission preflight screen; no physical printer commands';
    review.onclick=()=>chooseStagedPlate(item);
    card.append(review);
    if(item.status==='staged_requires_compatibility_confirmation')card.append(button);
   }
   if(document.body.classList.contains('hmi')){
    const entry=text('button','');entry.append(text('strong',item.filename),text('small',item.status.replaceAll('_',' ')));entry.type='button';entry.className='incoming-queue-item';entry.dataset.stageId=item.id;
    entry.setAttribute('aria-pressed',String(item.id===selectedStageId));
    entry.title=item.status.replaceAll('_',' ')+' · '+item.filename;
    entry.onclick=()=>{if(!stageSnapshot||stageActionInFlight)return;++preparationGeneration;pendingPreparedStage=null;closePlateViewer();resetReviewSession();selectedStageId=item.id;renderArchiveStages(stageSnapshot,stageCapabilities);};
    if(visibleIds.has(item.id))$('archive-stage-cards').append(entry);
    if(item.id===selectedStageId)selectedActions.append(...Array.from(card.querySelectorAll('button')).sort((a,b)=>Number(b.classList.contains('primary'))-Number(a.classList.contains('primary'))));
   }else $('archive-stage-cards').append(card);
  }
  paintReview();
  for(const button of document.querySelectorAll('#incoming-actions button,#archive-stage-cards .plate button')){
   const handler=button.onclick;
   button.disabled=button.disabled||stageActionInFlight;
   button.onclick=async()=>{if(stageActionInFlight||!stageSnapshot||!stageRefreshHealthy)return;await handler();};
  }
}
function paintLiveJob(snapshot){
 inspectionSnapshot=snapshot;inspectionReceivedAt=Date.now();paintInspection();
 const paused=inspectionJob(snapshot);
 if(paused?.operation==='resume')openPauseNotice();
 else if(paused||(!snapshot?.stale&&snapshot?.telemetry?.print_active?.value===false)){
  pauseNoticeKey='';pauseAttemptKey='';if($('pause-notice').open)$('pause-notice').close();
 }
 paintPauseNotice();
 const job=snapshot?.print_job||{};
 const fresh=!!snapshot?.connection?.connected&&!snapshot?.stale;
 const state=job.status||'unknown';
 const filename=job.filename?.status==='available'?job.filename.value:null;
 const progress=job.progress_percent?.status==='available'?Number(job.progress_percent.value):null;
 const elapsed=job.elapsed_seconds?.status==='available'?Math.max(0,Number(job.elapsed_seconds.value)):null;
 const progressText=Number.isFinite(progress)?progress.toFixed(1)+'%':'progress not reported';
 const elapsedText=Number.isFinite(elapsed)?Math.floor(elapsed/60)+'m elapsed':'elapsed not reported';
 $('live-job').textContent=!fresh
  ?'Printer telemetry stale or disconnected · do not assume idle'
  :state==='unknown'||state==='unavailable'
  ?'Printer connected · no verified active print · '+(job.source||'read-only telemetry')
  :'Printer '+state+' · '+(filename||'No verified file')+' · '+progressText+' · '+elapsedText;
 $('live-job').dataset.base=$('live-job').textContent;
 if(reviewStep==='monitoring'){
  const item=reviewStage();
  const identity=snapshot?.telemetry?.content_identity?.value;
  const exact=fresh&&identity?.origin==='local'&&identity?.algorithm==='sha1'&&
   !!item?.execution_sha1&&identity.digest===item.execution_sha1;
  const ended=!!item?.execution_ended_at;
  $('review-monitor-title').textContent=ended?'Recorded outcome · '+(item.execution_state||'unknown'):
   exact?'Verified job · '+state:'Start request submitted';
  $('review-monitor-status').textContent=!fresh?'Telemetry stale · physical state unknown':
   (exact?'Verified executable · ':'Printer telemetry · ')+$('live-job').textContent;
 }
 paintCheckpoint();
}
async function refreshLiveJob(){
 if(!archiveActive()||telemetryRefreshing||Date.now()-lastParentTelemetry<8000)return;
 telemetryRefreshing=true;
 try{
  const response=await fetch('/api/printer/status',{credentials:'same-origin'});
  if(!response.ok)throw Error(response.status===401?'Operator authentication required':'Printer telemetry unavailable');
  if(archiveActive())paintLiveJob(await response.json());
 }catch(error){if(!lastParentTelemetry)$('live-job').textContent='Live printer telemetry unavailable · '+error.message;}finally{telemetryRefreshing=false;}
}
$('refresh-candidates').onclick=()=>{candidateKey='';refreshExecutableCandidates();refreshArchiveStages();};
$('candidate-query').oninput=()=>{pages.archive=0;candidateKey='';renderCachedCandidates();refreshExecutableCandidates();};
$('clear-candidate-filter').onclick=()=>{packageFilter='';plateFilter='';candidateRows=null;candidateProject=null;closePlateViewer();pages.archive=0;candidateKey='';$('candidate-list').replaceChildren();refreshExecutableCandidates();};
$('bay-mode-incoming').onclick=()=>setBayMode('incoming');
$('bay-mode-archive').onclick=()=>setBayMode('archive');
$('bay-mode-cad').onclick=()=>setBayMode('cad');
setBayMode('incoming');
function refreshWorkspace(){if(!presentationActive||document.hidden)return;paintInspection();if(!document.body.classList.contains('hmi')||document.body.dataset.workspace==='cad')refresh();if(!document.body.classList.contains('hmi')||document.body.dataset.workspace!=='cad')refreshArchiveStages();if(!document.body.classList.contains('hmi')||document.body.dataset.workspace==='archive')refreshExecutableCandidates();if(!document.body.classList.contains('hmi')||document.body.dataset.workspace!=='cad')refreshLiveJob();}
refreshWorkspace();setInterval(refreshWorkspace,4000);
document.addEventListener('visibilitychange',refreshWorkspace);
