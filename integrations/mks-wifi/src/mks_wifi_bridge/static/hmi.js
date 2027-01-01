"use strict";
(() => {
 const $ = id => document.getElementById(id);
 const state = {view:"overview",selected:null,loading:false,login:false,interval:null};
 const number = v => Number.isFinite(Number(v)) && v !== null && v !== "" ? Number(v) : null;
 const value = reading => reading?.status === "available" && number(reading.value) !== null ? number(reading.value).toFixed(1)+"°" : "—";
 const text = (id,val) => { const el=$(id); if(el) el.textContent=String(val ?? "—"); };
 async function api(path,options={}) {
   const res=await fetch(path,{credentials:"same-origin",...options,headers:{"Accept":"application/json",...(options.headers||{})}});
   if(res.status===401){$("login").classList.add("visible");state.login=true;throw new Error("Authentication required");}
   if(!res.ok){let body=await res.json().catch(()=>({}));const error=new Error(body.detail||"Request failed: "+res.status);error.status=res.status;throw error;}
   return res.json();
 }
 const loadedRevision=document.querySelector('meta[name="display-revision"]')?.content;
 if(loadedRevision){
  const reload=document.createElement('button');
  reload.id='display-update';reload.type='button';reload.hidden=true;
  reload.textContent='Display update · Reload';
  reload.title='Reload the touchscreen interface. Unsaved form entries will be discarded.';
  reload.onclick=()=>location.reload();
  document.querySelector('header .topdata a').before(reload);
  const checkDisplay=async()=>{
   try{
    const response=await fetch('/api/hmi/display-revision',{credentials:'same-origin',cache:'no-store'});
    if(!response.ok)return;
    const {revision}=await response.json();
    reload.hidden=!revision||revision===loadedRevision;
   }catch{/* The normal connection indicator reports service availability. */}
  };
  checkDisplay();setInterval(checkDisplay,30000);
 }
 async function previewApi(path,signal){
  const deadline=performance.now()+45000;
  for(let attempt=0;;attempt++){
   try{return await api(path,{signal});}
   catch(error){
    if(error.status!==503||performance.now()>=deadline||signal.aborted)throw error;
    await new Promise((resolve,reject)=>{
     const abort=()=>{clearTimeout(timer);reject(new DOMException('Preview closed','AbortError'));};
     const timer=setTimeout(()=>{signal.removeEventListener('abort',abort);resolve();},Math.min(5000,1000*2**attempt,Math.max(0,deadline-performance.now())));
     signal.addEventListener('abort',abort,{once:true});
    });
   }
  }
 }
 let pauseNotice=null,lastPauseSnapshot=null;
 let printStatus=null,lastPrintSnapshot=null;
 import('/static/print_status_notice.js').then(({mountPrintStatus})=>{
  printStatus=mountPrintStatus(()=>route('print-bay'),()=>{
   route('controls');
   selectOperation('history');
   $('operations-frame').src='/?presentation=hmi-operations&view=history';
  });
  if(lastPrintSnapshot)printStatus.update(lastPrintSnapshot);
 }).catch(()=>{});
 import('/static/pause_notice.js').then(({mountPauseNotice})=>{
  const host=document.createElement('span');document.querySelector('header .topdata a').before(host);
  pauseNotice=mountPauseNotice(host);if(lastPauseSnapshot)pauseNotice.update(lastPauseSnapshot);
 }).catch(()=>{});
 let routeAnimation=null,leaveAnimation=null,departingPanel=null;
 function finishDeparture(){if(departingPanel){for(const key of ['display','position','inset','zIndex','pointerEvents'])departingPanel.style[key]='';departingPanel.inert=false;departingPanel=null;}}
 function updateEmbeddedRendering(){const frame=$("print-bay-frame");frame?.contentWindow?.postMessage({type:"neptune:presentation",active:state.view==="print-bay"&&!$("model-inspector")?.open},location.origin);}
 window.addEventListener("message",event=>{
  if(event.origin!==location.origin||event.source!==$("print-bay-frame").contentWindow||typeof event.data?.active!=="boolean")return;
  if(event.data.type==="neptune:print-review")$("app").dataset.printReview=String(event.data.active);
  if(event.data.type==="neptune:print-modal")$("app").dataset.printModal=String(event.data.active);
 });
 $("print-bay-frame").addEventListener("load",()=>{$("app").dataset.printReview="false";$("app").dataset.printModal="false";updateEmbeddedRendering();});
 window.addEventListener("hmi:inspector",updateEmbeddedRendering);
 window.addEventListener("pagehide",()=>closeInspector());
 function route(view){if(!["overview","print-bay","models","observations","controls","settings"].includes(view))return;leaveAnimation?.cancel();finishDeparture();const prior=state.view,oldPanel=$('view-'+prior),oldDisplay=getComputedStyle(oldPanel).display;state.view=view;$('app').classList.toggle('operations-menu',view==='controls');document.querySelectorAll(".view").forEach(el=>el.classList.toggle("active",el.id==="view-"+view));document.querySelectorAll("[data-go]").forEach(el=>{if(el.tagName==="BUTTON"){if(el.dataset.go===view)el.setAttribute("aria-current","page");else el.removeAttribute("aria-current");}});if(prior!==view&&!matchMedia('(prefers-reduced-motion: reduce)').matches){routeAnimation?.cancel();const panel=$('view-'+view);const order=['overview','print-bay','models','observations','controls'];const direction=order.indexOf(view)>order.indexOf(prior)?1:-1;departingPanel=oldPanel;Object.assign(oldPanel.style,{display:oldDisplay,position:'absolute',inset:'0',zIndex:'2',pointerEvents:'none'});oldPanel.inert=true;leaveAnimation=oldPanel.animate([{opacity:1,transform:'translate3d(0,0,0)'},{opacity:0,transform:`translate3d(${-direction*22}px,-4px,0) scale(.985)`}],{duration:230,easing:'cubic-bezier(.4,0,1,1)'});leaveAnimation.finished.then(finishDeparture,()=>{});routeAnimation=panel.animate([{opacity:0,transform:`translate3d(${direction*34}px,8px,0) scale(.975)`,filter:'blur(3px)'},{opacity:1,transform:'translate3d(0,0,0) scale(1)',filter:'blur(0)'}],{duration:480,easing:'cubic-bezier(.16,1,.3,1)'});}window.dispatchEvent(new CustomEvent('hmi:view',{detail:{view}}));updateEmbeddedRendering();if(view==="models")loadFiles();if(view==="controls"&&!$("operations-frame").getAttribute("src"))$("operations-frame").src="/?presentation=hmi-operations&view=machine";}
 document.querySelectorAll("[data-go]").forEach(b=>b.addEventListener("click",()=>route(b.dataset.go)));
 const operationsViews=[['machine','Machine'],['macros','Macros'],['calibration','Calibration'],['motion','Motion'],['nozzle-cleaning','Nozzle Cleaning'],['history','Print history'],['sdcard','SD card'],['console','Console']];
 const navigation=document.querySelector('#app>nav');
 const back=document.createElement('button');back.className='operations-context operations-back';back.textContent='‹ Main menu';back.onclick=()=>$('app').classList.remove('operations-menu');navigation.append(back);
 const operationButtons=new Map();let operationView='machine';
 function operationMessage(view){return {type:'neptune:operations-view',view:['macros','calibration'].includes(view)?'machine':view==='nozzle-cleaning'?'motion':view,panel:view==='nozzle-cleaning'?'nozzle-cleaning':view==='macros'?'macros':view==='calibration'?'calibration':'control'};}
 function selectOperation(view){if(!operationsViews.some(v=>v[0]===view))return;operationView=view;for(const [key,button] of operationButtons){if(key===view)button.setAttribute('aria-current','page');else button.removeAttribute('aria-current');}}
 for(const [view,label] of operationsViews){const button=document.createElement('button');button.className='operations-context';button.dataset.operationView=view;button.textContent=label;button.onclick=()=>{selectOperation(view);$('operations-frame').contentWindow?.postMessage(operationMessage(view),location.origin);};operationButtons.set(view,button);navigation.append(button);}
 selectOperation('machine');
 $('operations-frame').addEventListener('load',()=>$('operations-frame').contentWindow?.postMessage(operationMessage(operationView),location.origin));
 window.addEventListener('message',event=>{if(event.origin===location.origin&&event.source===$('operations-frame').contentWindow&&event.data?.type==='neptune:operations-view')selectOperation((event.data.view==='machine'&&['macros','calibration'].includes(event.data.panel))||(event.data.view==='motion'&&event.data.panel==='nozzle-cleaning')?event.data.panel:event.data.view);});

 let gesture=null;
 document.querySelector("main").addEventListener("pointercancel",()=>{gesture=null;});
 document.querySelector("main").addEventListener("pointerdown",e=>{if(e.pointerType==="touch"&&!e.target.closest("#models,button,a,input,canvas,dialog,iframe"))gesture={x:e.clientX,y:e.clientY};});
 document.querySelector("main").addEventListener("pointerup",e=>{if(!gesture)return;const dx=e.clientX-gesture.x,dy=e.clientY-gesture.y;gesture=null;if(Math.abs(dx)>90&&Math.abs(dx)>Math.abs(dy)*1.6){const views=["overview","print-bay","models","observations","controls","settings"];route(views[Math.max(0,Math.min(4,views.indexOf(state.view)+(dx<0?1:-1)))]);}});
 let previouslyLive=false,previouslyError=false;
 function renderStatus(s){
  lastPrintSnapshot=s;printStatus?.update(s);
  lastPauseSnapshot=s;pauseNotice?.update(s);
  window.dispatchEvent(new CustomEvent('hmi:telemetry',{detail:s}));
  $('print-bay-frame')?.contentWindow?.postMessage({type:'neptune:printer-snapshot',snapshot:s},location.origin);
  const online=Boolean(s.connection?.connected)&&!s.stale;
  const machineError=/error|fault/i.test(s.telemetry?.printer_state?.value||'');if((previouslyLive&&!online)||(machineError&&!previouslyError))window.dispatchEvent(new CustomEvent('hmi:interrupt'));previouslyLive=online;previouslyError=machineError;
  const cinema=$('cinema-telemetry');if(cinema)cinema.textContent=(online?'Live':'Telemetry '+(s.stale?'stale':'unavailable'))+' · Nozzle '+value(s.telemetry?.nozzle_temperature)+' · Bed '+value(s.telemetry?.bed_temperature);
  const stateName=online?"live":s.stale?"stale":"offline";
  $("health").dataset.state=stateName;
  text("health","● "+(online?"Connected":s.stale?"Stale / unavailable":"Offline"));
  text("age",s.data_age_seconds==null?"No observation":Math.round(s.data_age_seconds)+"s old");
  const t=s.telemetry||{};
  text("nozzle",value(t.nozzle_temperature));text("bed",value(t.bed_temperature));
  text("nozzle-large",value(t.nozzle_temperature));text("bed-large",value(t.bed_temperature));
  const job=s.print_job||{};
  text("job-state",job.status==="unknown"?"Print status unknown":job.status||"Awaiting job status");
  text("job-file",job.filename?.status==="available"?job.filename.value:"No verified printer SD job");
  const percent=job.progress_percent?.status==="available"?number(job.progress_percent.value):null;
  $("progress").hidden=percent===null;
  $("progress").value=percent===null?0:Math.max(0,Math.min(100,percent));
  text("job-meta",percent===null?"Progress not reported":percent.toFixed(1)+"% reported");
  text("printer-state",online?(t.printer_state?.value??job.status??"Connected"):"Unverified");
  text("printer-source",s.printer_backend==="octoprint"?"OctoPrint backend":"MKS backend");
  text("observed",s.observed_at?"Observed "+new Date(s.observed_at).toLocaleTimeString():"No observation");
  text("integrity",online?"Live":s.stale?"Stale":"Offline");
  text("observations-note",s.last_error||"Read-only telemetry · no synthetic samples");
 }
 function renderChart(data){
  const svg=$("chart");svg.replaceChildren();
  const ns="http://www.w3.org/2000/svg";
  const node=(tag,attrs)=>{const el=document.createElementNS(ns,tag);Object.entries(attrs).forEach(([k,v])=>el.setAttribute(k,String(v)));svg.append(el);return el;};
  const samples=(data.history||[]).slice(-180);
  const available=samples.filter(p=>number(p.nozzle_c)!==null||number(p.bed_c)!==null);
  if(available.length<2){const label=node("text",{x:28,y:118,fill:"#abc1d2"});label.textContent="Not enough observed temperature samples";return;}
  const maximum=Math.max(50,...available.flatMap(p=>[number(p.nozzle_c),number(p.bed_c)].filter(v=>v!==null)));const ceiling=Math.ceil(maximum/25)*25;
  for(let i=0;i<=4;i++){let y=15+i*48;node("line",{x1:38,y1:y,x2:690,y2:y,stroke:"#2e455c","stroke-dasharray":"4 5"});const label=node("text",{x:2,y:y+5,fill:"#9eb5c7","font-size":13});label.textContent=Math.round(ceiling*(4-i)/4);}
  for(const [key,color] of [["nozzle_c","#7bd1ff"],["bed_c","#f8b879"]]){
   let points=[];let segments=[];
   samples.forEach((sample,i)=>{const v=number(sample[key]);if(v===null){if(points.length>1)segments.push(points);points=[];return;}points.push((38+i/Math.max(1,samples.length-1)*652).toFixed(1)+","+(207-v/ceiling*192).toFixed(1));});if(points.length>1)segments.push(points);
   segments.forEach(segment=>node("polyline",{points:segment.join(" "),fill:"none",stroke:color,"stroke-width":3,"stroke-linejoin":"round","stroke-linecap":"round"}));
  }
 }

 let factoryUsb={available:false,selection_enabled:false};
 async function refreshIngestionStatus(){
  try{const result=await api('/api/fabrication/ingestion/status');const adapter=result.adapters.find(item=>item.provider==='lilbitdrop');
   text('ingestion-status','LilBitDrop · '+(adapter?.state||'unavailable')+' · '+(adapter?.ingested||0)+' archived · '+(adapter?.pending||0)+' pending'+(adapter?.errors?.length?' · '+adapter.errors.at(-1).error:''));
  }catch(error){text('ingestion-status','File handoff status unavailable: '+error.message);}
 }
 refreshIngestionStatus();setInterval(()=>{if(!document.hidden&&state.view==='settings')refreshIngestionStatus();},5000);
 api("/api/factory-usb").then(value=>{factoryUsb=value;}).catch(()=>{});
 let inspectorViewer=null;
 let inspectorRequest=null;
 let inspectorEpoch=0;
 const galleryGeometryCache=new Map();
 let inspected=null;
 const geometrySource=source=>["local","native_cache","archive"].includes(source);
 const hasGeometry=(file,source)=>geometrySource(source)&&file.source_present!==false&&(source!=="native_cache"||file.geometry_available===true);
 const modelUrl=(file,view="iso")=>file.engineering?"/api/model-registry/artifacts/"+(file.preview_sha||file.sha256)+"/thumbnail":file.archive?"/api/fabrication/artifacts/"+file.sha256+"/thumbnail?format=png":file.provider==="printer_sd"&&file.sha256?"/api/native-sd/assets/"+file.sha256+"/thumbnail":"/api/hmi/model-preview?path="+encodeURIComponent(file.relative_path)+"&view="+encodeURIComponent(view)+"&format=png";
 const legacyPreview=(file,source)=>source==="local"
   ?"/api/printer/sdcard/local-preview?path="+encodeURIComponent(file.relative_path)
   :"/api/printer/sdcard/preview/"+encodeURIComponent(file.name);
 // Keep requests below the server's preview capacity and retain decoded
 // previews across gallery refreshes. Evict by size and least recent use.
 const thumbnailQueue=[], thumbnailCache=new Map();
 const thumbnailLimit=128, thumbnailByteLimit=32*1024*1024;
 let thumbnailBytes=0;
 let thumbnailBusy=false;
 function cachedThumbnail(url){
  const entry=thumbnailCache.get(url);
  if(entry){thumbnailCache.delete(url);thumbnailCache.set(url,entry);}
  return entry;
 }
 function storeThumbnail(url,blob){
  if(blob.size>thumbnailByteLimit)throw Error('Thumbnail exceeds cache budget');
  const entry={objectUrl:URL.createObjectURL(blob),size:blob.size};
  thumbnailCache.set(url,entry);thumbnailBytes+=entry.size;
  while(thumbnailCache.size>thumbnailLimit||thumbnailBytes>thumbnailByteLimit){
   const [key,old]=thumbnailCache.entries().next().value;
   thumbnailCache.delete(key);thumbnailBytes-=old.size;
   URL.revokeObjectURL(old.objectUrl);
  }
  return entry.objectUrl;
 }
 function enqueueThumbnail(img){
  if(!img.isConnected||img.getAttribute('src')||img.dataset.thumbnailQueued||
     Number(img.dataset.thumbnailRetryAt||0)>Date.now())return;
  thumbnailObserver?.unobserve(img);
  img.dataset.thumbnailQueued='true';
  thumbnailQueue.push({img,url:img.dataset.thumbnailUrl});
 }
 async function drainThumbnails(){
  if(thumbnailBusy||state.view!=='models')return;
  thumbnailBusy=true;
  try{
   while(thumbnailQueue.length){
    if($('model-inspector').open||state.view!=='models')break;
    const {img,url}=thumbnailQueue.shift();
    delete img.dataset.thumbnailQueued;
    if(!img.isConnected)continue;
    const cached=cachedThumbnail(url);
    if(cached){img.src=cached.objectUrl;continue;}
    try{
     let response;
     for(let attempt=0;attempt<4;attempt++){
      response=await fetch(url,{credentials:'same-origin',signal:AbortSignal.timeout(20000)});
      if(response.status!==503||attempt===3)break;
      await new Promise(resolve=>setTimeout(resolve,600*2**attempt));
     }
     if(!response.ok){
      const error=Error('Thumbnail unavailable');error.status=response.status;throw error;
     }
     const blob=await response.blob();
     const objectUrl=storeThumbnail(url,blob);
     if(img.isConnected)img.src=objectUrl;
    }catch(error){
     if(!img.isConnected)continue;
     const transient=!error.status||error.status===503||error.status===429||error.status>=500;
     const retries=Number(img.dataset.thumbnailRetries||0);
     if(transient&&retries<3){
      img.dataset.thumbnailRetries=String(retries+1);
      const delay=15000*2**retries;
      img.dataset.thumbnailRetryAt=String(Date.now()+delay);
      setTimeout(()=>{delete img.dataset.thumbnailRetryAt;enqueueThumbnail(img);drainThumbnails();},delay);
     }else img.onerror?.();
    }
   }
  }finally{thumbnailBusy=false;}
 }
 const thumbnailObserver=typeof IntersectionObserver==='undefined'?null:new IntersectionObserver(entries=>{
  for(const entry of entries){
   if(!entry.isIntersecting)continue;
   enqueueThumbnail(entry.target);
  }
  drainThumbnails();
 },{rootMargin:'800px'});
 function queueThumbnail(img,url){
  img.dataset.thumbnailUrl=url;
  const cached=cachedThumbnail(url);
  if(cached)img.src=cached.objectUrl;
  else if(thumbnailObserver)thumbnailObserver.observe(img);
  else queueMicrotask(()=>{enqueueThumbnail(img);drainThumbnails();});
 }
 function prefetchGallery(){
  // Warm the first page before scrolling; the observer handles later cards.
  const images=$('models').querySelectorAll('.model:not([hidden]) img[data-thumbnail-url]');
  for(const img of Array.from(images).slice(0,24))enqueueThumbnail(img);
  drainThumbnails();
 }
 function setPreviewImage(img,file,source){
   img.loading="eager";
   img.alt="Shaded extrusion geometry for "+(file.filename||file.name);
   if(hasGeometry(file,source)) {
     img.onerror=()=>{
       img.onerror=null;
       if(file.preview_available)img.src=legacyPreview(file,source);
       else img.replaceWith(Object.assign(document.createElement("div"),{className:"model-placeholder",textContent:"▧"}));
     };
     queueThumbnail(img,modelUrl(file));
   }else if(file.preview_available){
     img.src=legacyPreview(file,source);
     img.onerror=()=>img.replaceWith(Object.assign(document.createElement("div"),{className:"model-placeholder",textContent:"▧"}));
   }else{
     img.replaceWith(Object.assign(document.createElement("div"),{className:"model-placeholder",textContent:"▧"}));
   }
 }
 function closeInspector(){
   inspectorEpoch++;
   inspectorRequest?.abort();inspectorRequest=null;
   if(inspectorViewer){inspectorViewer.dispose();inspectorViewer=null;}
   galleryGeometryCache.clear();
   $("inspector-image").removeAttribute("src");
   $("model-viewer-host").replaceChildren();$("geometry-presentation").hidden=true;
   $("model-viewer-host").hidden=true;
   $("inspector-image").hidden=false;
   const dialog=$("model-inspector");
   if(dialog.open)dialog.close();
   window.dispatchEvent(new CustomEvent("hmi:inspector",{detail:{open:false}}));
   drainThumbnails();
 }
 $("inspector-close").addEventListener("click",closeInspector);
 $("inspector-exit").addEventListener("click",()=>{
   closeInspector();window.dispatchEvent(new CustomEvent("hmi:escape"));
 });
 $("inspector-reset").addEventListener("click",()=>inspectorViewer?.setView("iso"));
 function viewportDiagnostic(){
   const v=window.visualViewport;
   window.neptuneInspection={viewport:{scale:v?.scale||1,width:v?.width||innerWidth,height:v?.height||innerHeight},
     mode:document.querySelector('.view.active')?.id,idle:document.body.dataset.idlePhase,
     camera:inspectorViewer?.snapshot?.()||null};
   // Anchor rescue controls within the visible viewport even in a zoomed desktop tab.
   const rescue=document.querySelector('.inspector-rescue');
   rescue.style.left=`${(v?.offsetLeft||0)+24}px`;rescue.style.top=`${(v?.offsetTop||0)+18}px`;
 }
 window.visualViewport?.addEventListener('resize',viewportDiagnostic);
 window.visualViewport?.addEventListener('scroll',viewportDiagnostic);
 window.addEventListener('hmi:camera',viewportDiagnostic);
 window.addEventListener('hmi:inspector',viewportDiagnostic);
 $("model-inspector").addEventListener("cancel",e=>{e.preventDefault();closeInspector();});
 document.querySelectorAll("[data-view-angle]").forEach(button=>button.addEventListener("click",()=>{
   const view=button.dataset.viewAngle;
   if(inspectorViewer)inspectorViewer.setView(view);
   else if(geometrySource(inspected?.source)&&inspected.file.source_present!==false) $("inspector-image").src=modelUrl(inspected.file,view);
 }));
 function evidenceDate(value,nanoseconds=false){
  if(value===undefined||value===null||value==='')return 'Unavailable';
  const date=new Date(nanoseconds?Number(value)/1e6:value);return Number.isFinite(date.getTime())?date.toISOString():'Unavailable';
 }
 async function populateProvenance(file,epoch){
  $('artifact-provenance').hidden=!file.sha256;$('artifact-provenance').open=false;
  text('artifact-origin-summary',file.sha256?'Reading origin evidence…':'Metadata only · original bytes and origin unverified');
  text('artifact-design-origin','Design origin: unclassified');text('artifact-authority','Design authority: unresolved');
  const host=$('artifact-provenance-content');host.replaceChildren();if(!file.sha256)return;
  try{
   const item=await api('/api/model-registry/artifacts/'+file.sha256+'/metadata',{signal:inspectorRequest.signal});if(epoch!==inspectorEpoch)return;
   text('artifact-origin-summary',(item.derivation==='generated_derivative'?'Generated derivative':'Archived original')+' · source evidence available');
   const add=(label,value)=>{const p=document.createElement('p'),strong=document.createElement('strong');strong.textContent=label+': ';p.append(strong,document.createTextNode(String(value)));host.append(p);};
   const readable=value=>{try{return decodeURIComponent(value);}catch{return String(value);}};
   add('Exact artifact',item.filename+' · SHA-256 '+item.sha256);add('Archived',evidenceDate(item.ingested_at));
   add('Print history',item.executions?.length?item.executions.length+' recorded attempts':'No recorded executions · earlier history unknown');
   for(const source of item.provenance||[]){
    const uri=source.source_uri||'';
    add('Original / intake',source.filename+' · '+source.provider+' · '+(uri.startsWith('printbay-gateway:v1:')?'Print Bay Gateway':uri.startsWith('printbay-gateway:source:')?'MacBook gateway':readable(uri)));
   }
   for(const claim of item.metadata?.gateway_slice_claims||[]){
    add('Gateway source',claim.original_filename);add('Slicer',claim.orca_version);
    for(const [kind,name] of Object.entries(claim.profiles||{}))add('Profile · '+kind,name);
    for(const [kind,value] of Object.entries(claim.estimates||{}))add(kind.replaceAll('_',' '),value);
    for(const warning of claim.warnings||[])add('Slicing warning',warning);
   }
   for(const source of item.source_observations||[]){const meta=source.metadata||{};add('Source location',source.source_host+' · '+source.path);
    if(meta.submission_adapter)add('Publication adapter',meta.submission_adapter+' · intake tags do not establish designer or slicer identity');add('File modified',evidenceDate(meta.mtime_ns,true));add('Created on source filesystem',evidenceDate(meta.birthtime_ns,true));add('Filesystem metadata changed',evidenceDate(meta.ctime_ns,true));
    const git=meta.git_context;if(git)add('Observed Git context',JSON.stringify(Object.fromEntries(Object.entries(git).filter(([key])=>['root','repository','repository_root','head','commit','branch','dirty','available'].includes(key))))+' · not proof these bytes were committed');
   }
   if(!item.source_observations?.length)add('Original filesystem dates','Unavailable · archive time is not an engineering creation date');
   for(const body of item.source_bodies||[])add('Extracted body',body.resource+' #'+body.object_id+' · parent 3MF '+body.source_sha256.slice(0,12));
   for(const plate of item.associated_plates||[])add('Build plate',plate.name+' #'+plate.id+' · '+plate.source_sha256.slice(0,12));
   for(const rel of item.relationships||[])add('Verified file relationship',rel.parent_filename+' '+rel.relationship.replaceAll('_',' ')+' '+rel.child_filename);
   for(const rep of item.related_representations||[])add('Revision representation',rep.filename+' · '+rep.role+' · '+rep.model_name+' (identity reviewed separately)');
   for(const candidate of item.model_representations||[])add('Model / revision',candidate.name+' · '+candidate.label+' · '+candidate.role);
   const description=item.metadata?.model_intake?.description;
   if(description)for(const [key,value] of Object.entries(description))add('Source '+key.replaceAll('_',' '),value);
   for(const parent of item.metadata?.source_3mf_candidates||[]){const link=document.createElement('a');link.href='/api/fabrication/artifacts/'+parent+'/original';link.textContent='Download original parent 3MF · '+parent.slice(0,12);link.style.display='block';host.append(link);}
   const declaration=item.printer_declaration;if(declaration)add('Printer declaration',(declaration.printer_model||declaration.printer_settings_id||'Unspecified')+' · '+declaration.compatibility.replaceAll('_',' ')+' · execution requires runtime validation');
  }catch(error){if(epoch===inspectorEpoch&&error.name!=='AbortError')text('artifact-origin-summary','Origin evidence unavailable: '+error.message);}
 }
 async function openInspector(file,source){
   closeInspector();
   const epoch=++inspectorEpoch;
   inspectorRequest=new AbortController();
   populateProvenance(file,epoch);
   inspected={file,source};
   text("inspector-title",file.display_name||file.filename||file.name);$("manage-model").hidden=!!file.engineering;
   const original=file.source_project_sha||file.metadata?.source_3mf||file.sha256;
   const download=$('download-original');
   download.hidden=!(file.archive&&file.bytes_available&&/^[a-f0-9]{64}$/.test(original||''));
   if(!download.hidden)download.href='/api/fabrication/artifacts/'+original+'/original';
   text('lifecycle-details',file.identity_state==='candidate'?'Candidate body observation · logical identity and authority unapproved':file.lifecycle?Object.entries(file.lifecycle).filter(([key,value])=>typeof value==='string').map(([key,value])=>key.replaceAll('_',' ')+': '+value.replaceAll('_',' ')).join(' · '):'Discovery and byte availability do not establish print outcome.');
   $('artifact-completeness')?.remove();
   if(file.archive&&file.sha256){
    const detail=document.createElement('details'),summary=document.createElement('summary'),body=document.createElement('div');
    detail.id='artifact-completeness';summary.textContent='Artifact completeness · checking';
    detail.append(summary,body);$('lifecycle-details').after(detail);
    const parts=file.gateway_job?[file.gateway_job.source,file.gateway_job.gcode]:[file];
    Promise.all(parts.map(part=>api('/api/fabrication/reconciliation/'+part.sha256,{signal:inspectorRequest.signal})))
     .then(items=>{
      if(epoch!==inspectorEpoch)return;
      let missing=0,applicable=0,review=0;
      for(const item of items){
       const row=document.createElement('p'),states=['original archived'];
       if(item.registered)states.push('model registered');
       if(item.project_processing){states.push('3MF: '+item.project_processing.replaceAll('_',' '));if(item.project_processing!=='registered')review++;}
       if(item.preview){states.push(item.preview.replaceAll('_',' '));review++;}
       if(item.source_link){states.push('source link: '+item.source_link);if(item.source_link!=='recorded')review++;}
       if(item.plates){
        const archived=item.plates.filter(plate=>plate.archived).length;
        states.push('plate geometry: '+archived+'/'+item.plates.length+' archived');
        if(archived<item.plates.length)review++;
       }
       for(const [kind,info] of Object.entries(item.derivatives||{})){
        applicable++;if(!info.resident)missing++;
        states.push(kind.replaceAll('_',' ')+': '+(info.resident?'available':info.state.replaceAll('_',' ')));
       }
       row.textContent=item.filename+' · '+states.join(' · ');body.append(row);
      }
      summary.textContent='Artifact completeness · '+(missing?missing+' display derivatives pending or unavailable':applicable?'display derivatives available':'no applicable display derivatives')+(review?' · '+review+' require review':'');
     }).catch(error=>{if(epoch===inspectorEpoch&&error.name!=='AbortError')summary.textContent='Artifact completeness unavailable · '+error.message;});
   }
   const gatewayDetail=$('gateway-job-detail');gatewayDetail.replaceChildren();gatewayDetail.hidden=!file.gateway_job;
   if(file.gateway_job){
    const job=file.gateway_job;
    const line=(label,value,parent=gatewayDetail)=>{const p=document.createElement('p');p.textContent=label+' · '+value;parent.append(p);};
    const choices=file.gateway_candidates||[];
    if(choices.length>1){
     const label=document.createElement('label');label.textContent='Slicing candidate';label.style.display='block';
     const select=document.createElement('select');select.setAttribute('aria-label','Slicing candidate');
     select.style.cssText='display:block;width:100%;min-width:0;max-width:100%;min-height:36px';
     const placeholder=new Option('Select a candidate for review','');placeholder.disabled=true;select.add(placeholder);
     for(const choice of choices){
      const process=choice.profiles.process||'';
      const snug=process.match(/snug\s+([\d.]+\s*mm)/i);
      let name=/normal snug/i.test(process)?'Snug'+(snug?' · '+snug[1]:''):/\btree\b/i.test(process)?'Tree':/standard/i.test(process)?'Standard':process||choice.gcode.filename;
      if(new Set(choices.map(c=>c.source.sha256)).size>1)name=(choice.source.revision_label||choice.source.filename)+' · '+name;
      const option=new Option(name,choice.id);option.title=choice.gcode.filename;select.add(option);
     }
     select.value=file.gateway_candidate_selected?job.id:'';
     select.onchange=()=>{
      const choice=choices.find(c=>c.id===select.value);
      if(choice)openInspector(gatewayFile(choice,choice.gcode,choices,true),'archive');
     };
     label.append(select);gatewayDetail.append(label);
    }
    const sourceButton=document.createElement('button');sourceButton.type='button';
    sourceButton.textContent='Inspect source · '+job.source.filename;
    sourceButton.onclick=()=>openInspector(gatewayFile(job,job.source,choices,file.gateway_candidate_selected),'archive');
    gatewayDetail.append(sourceButton);
    line('Print Bay',job.state==='archived_review_required'?'Archived · slicing warning requires review':'Archived · operator review required');
    if(job.qualification_audit?.status==='incorrectly_classified'){
     const audit=job.qualification_audit;
     line('Stale derivative','Requested '+audit.requested_height+' mm Arachne · actual '+
       audit.observed.layer_height+' mm '+audit.observed.wall_generator+' · regenerate before use');
    }
    if(job.qualification){
     const q=job.qualification;
     line('Candidate',q.candidate+' · '+q.layers+' support layers · '+q.interface_layers+' interface layers');
     if(q.precision){
      line('Precision Labels','Lettering requires inspection of the extrusion paths.');
      const contact=q.precision.contact;
      line('Support contact',contact.status==='projection_only'
       ?contact.near_support+' / '+contact.target_samples+' sampled target points near support · '+contact.near_interface+' near interface'
       :'Source contact analysis '+contact.status.replaceAll('_',' '));
      line('Contact limits','Proximity is not proof of contact or removability.');
      const surface=q.precision.surface;
      if(surface?.status==='forward_relief_candidate')
       line('Source surface','Possible forward relief · '+surface.offset_mm+' mm; verify recess direction against CAD.');
      else if(surface)line('Source surface',surface.status.replaceAll('_',' '));
      line('Process',job.profiles.process+' · '+(q.settings.layer_height||'unknown')+' mm');
     }
     line('Support Z',q.min_z===null?'No support extrusion':q.min_z+'–'+q.max_z+' mm');
     if(q.volume_mm3!==null)line('Support volume',q.volume_mm3+' mm³');
     line('Contact review',q.model_origin_candidates+' possible model origins · '+q.underside_candidates+' possible underside layers');
     for(const a of q.alternatives)if(a.state==='failed')line(a.name+' failed',a.error||'See gateway log');
     const settings=document.createElement('details'),heading=document.createElement('summary');
     heading.textContent=q.precision?'Effective Orca precision and support settings':'Effective Orca support settings';settings.append(heading);
     for(const [key,value] of Object.entries(q.settings)){
      const entry=document.createElement('div');entry.textContent=key.replaceAll('_',' ')+': '+value;
      settings.append(entry);
     }
     gatewayDetail.append(settings);
     const inspect=document.createElement('button');inspect.type='button';inspect.textContent='Inspect support layers';
     const layers=document.createElement('select');layers.hidden=true;layers.setAttribute('aria-label','Support extrusion layer');
     inspect.onclick=async()=>{
      inspect.disabled=true;
      try{
       const report=await api('/api/fabrication/artifacts/'+job.gcode.sha256+'/support-analysis',{signal:inspectorRequest.signal});
       layers.replaceChildren(new Option('Choose support layer',''),...report.layers.map(r=>new Option(
        'Z '+r.z+' mm · '+(r.volume_mm3??'unknown')+' mm³ · '+r.origin.replaceAll('_',' '),String(r.z))));
       layers.hidden=false;
       layers.onchange=()=>{
        if(!layers.value||!inspectorViewer)return;
        $('geometry-mode').value='singlelayer';
        $('geometry-range').value=String(inspectorViewer.layerFraction(Number(layers.value))*100);
        updateGeometryPresentation();
       };
       inspect.textContent='Support layers · projected contacts only';
      }catch(error){inspect.textContent='Support inspection unavailable · '+error.message;inspect.disabled=false;}
     };
     gatewayDetail.append(inspect,layers);
    }
    if(job.support&&Number.isFinite(job.support.orca_support_mm3))line('Support volume',job.support.orca_support_mm3+' mm³');
    for(const [kind,value] of Object.entries(job.estimates))line(kind.replaceAll('_',' '),value);
    for(const warning of job.warnings)line('Slicing warning',warning);
    if(file.sha256===job.gcode.sha256){
     const colors=document.createElement('button');colors.type='button';colors.textContent='Toolpath colors';
     colors.onclick=()=>{
      $('geometry-mode').value='toolpath';$('geometry-mode').dispatchEvent(new Event('change'));
      $('geometry-presentation').scrollIntoView({block:'nearest'});
     };
     gatewayDetail.append(colors);
    }
    const details=document.createElement('details'),summary=document.createElement('summary');
    summary.textContent='Profile and artifact details';details.append(summary);gatewayDetail.append(details);
    line('Intake',evidenceDate(job.intake_at),details);line('OrcaSlicer',job.orca_version,details);
    for(const [kind,name] of Object.entries(job.profiles))line(kind,name,details);
    if(job.support){
     line('Support strategy',job.support.selected+' · '+(job.support.generated?'support paths generated':'no support paths detected'),details);
     if(!Number.isFinite(job.support.orca_support_mm3))line('Support volume','Not recorded',details);
     line('Profile version',job.support.version+' · '+job.support.standard_hash.slice(0,12)+' / '+job.support.autosupport_hash.slice(0,12),details);
     if(job.support.verification)line('Support verification',job.support.verification.replaceAll('_',' '),details);
     for(const [kind,count] of Object.entries(job.support.path_counts||{}))line('Extrusion moves · '+kind.replaceAll('_',' '),count,details);
     for(const warning of job.support.original_warnings)line('Standard warning',warning,details);
     for(const [kind,value] of Object.entries(job.support.standard_estimates))line('Standard '+kind.replaceAll('_',' '),value,details);
    }
    const target=file.sha256===job.gcode.sha256?job.source:job.gcode;
    const link=document.createElement('button');link.type='button';link.textContent=(target===job.gcode?'Inspect generated G-code':'Inspect source model')+' · '+target.filename;
    link.onclick=()=>openInspector(gatewayFile(job,target,choices,file.gateway_candidate_selected), 'archive');details.append(link);
   }
   text("inspector-details","G-code deposited filament · geometry approximation, not a CAD solid.");
   text("inspector-status",hasGeometry(file,source)?"Loading 3D extrusion…":source==="native_cache"?(file.geometry_error||"Verified bytes · no supported deposited-filament geometry"):"No local G-code geometry available; showing cached slicer preview.");
   $('execution-quality').hidden=!(file.archive&&(file.started_at||file.archive_collection==='history'));
   text('execution-record','');
   $('execution-identity').hidden=!(file.archive_collection==='history'&&!file.sha256);
   if(!$('execution-identity').hidden)api('/api/fabrication/library/executables').then(result=>{if(epoch!==inspectorEpoch)return;$('execution-artifact').replaceChildren(Object.assign(document.createElement('option'),{value:'',textContent:'Select archived original G-code'}),...result.items.map(item=>Object.assign(document.createElement('option'),{value:item.sha256,textContent:item.filename+' · '+item.sha256.slice(0,10)})));}).catch(error=>text('execution-record',error.message));

   if(file.archive&&(file.started_at||file.archive_collection==='history'))api('/api/fabrication/executions/'+encodeURIComponent(file.id)+'/detail',{signal:inspectorRequest.signal}).then(record=>{
    if(epoch!==inspectorEpoch)return;
    $('observation-list').replaceChildren(...(record.attachments||[]).map(item=>{const link=document.createElement('a');link.href='/api/fabrication/artifacts/'+item.sha256+'/observation';link.textContent=item.kind+' · '+(item.filename||item.sha256.slice(0,12));link.style.display='block';return link;}));
    const plateSources=record.plate_sources||[];
    if(plateSources.length)text('inspector-details',plateSources.map(p=>'Exact source plate '+p.plate_id+' · '+p.package_sha.slice(0,16)).join(' · '));
    const latest=record.quality_assessments?.[0];$('quality-result').value=latest?.result||'unassessed';$('quality-notes').value=latest?.notes||'';
    text('execution-record','Observed events: '+(record.events||[]).slice(-8).map(event=>event.observed_at+' '+(event.payload?.state||event.event_type)).join(' · '));
   }).catch(error=>{if(epoch===inspectorEpoch&&error.name!=='AbortError')text('execution-record','Execution detail unavailable: '+error.message);});
   const preview=$("inspector-image"),empty=$('inspector-empty');
   preview.hidden=true;empty.hidden=false;preview.onerror=null;preview.removeAttribute('src');
   text('inspector-empty-title',hasGeometry(file,source)?'Preparing geometry':'Original bytes unavailable');
   text('inspector-empty-note',hasGeometry(file,source)?'Reading verified source geometry…':'This directory entry has no acquired G-code. Archive an original through upload, LilBitDrop or an external SD reader. USB selection does not download its contents.');
   const showPreview=url=>{preview.onerror=()=>{preview.hidden=true;empty.hidden=false;text('inspector-empty-title','Preview unavailable');};preview.onload=()=>{if(epoch!==inspectorEpoch)return;preview.hidden=false;empty.hidden=true;};preview.src=url;};
   // Interactive geometry and its still image share the server's bounded
   // renderer. Request the still only if interactive reconstruction fails.
   if(!hasGeometry(file,source)){
    if(file.thumbnail_available)showPreview('/api/model-registry/artifacts/'+file.sha256+'/thumbnail');
    else if(file.preview_available)showPreview(legacyPreview(file,source));
   }
   $('archive-original').hidden=hasGeometry(file,source);
   document.querySelector('.inspector-actions').style.display=hasGeometry(file,source)?'flex':'none';$('geometry-guide').hidden=!hasGeometry(file,source);
   document.querySelectorAll('[data-view-angle]').forEach(button=>button.disabled=!hasGeometry(file,source));
   if(!hasGeometry(file,source)){text('inspector-status',file.bytes_available?'Original archived · no interactive preview':'Metadata only · no reconstructed model');text('inspector-details',file.bytes_available?'Unsliced source or archived artifact · slice in OrcaSlicer before printing':'Directory or history observation · original bytes not acquired');}
   const executableFile=file.archive&&file.bytes_available&&/\.(gcode|gco|gc|g)$/i.test(file.filename||file.name||"");
   $("print-again").hidden=!executableFile||!!file.source_project_sha||
     file.gateway_job?.qualification_audit?.status==='incorrectly_classified'||
     ((file.gateway_candidates?.length||0)>1&&!file.gateway_candidate_selected);
   $("print-again").textContent="Send to Print Bay";
   const packageSha=file.source_project_sha||file.metadata?.source_3mf||
     (/\.gcode\.3mf$/i.test(file.filename||"")?file.sha256:null);
   $("prepare-package").hidden=true;
   $("prepare-package").dataset.packageSha=packageSha||"";
   $("prepare-package").dataset.plate=file.selected_plate||"";

   if(file.archive)text("inspector-details",[file.state||"No recorded executions",file.started_at||file.ingested_at,file.ended_at||"Outcome not recorded",file.source||"Archived bytes"].join(" · "));
   $("factory-select-file").hidden=!["printer","printer_native"].includes(source);
   $("factory-select-file").disabled=!(factoryUsb.available&&factoryUsb.selection_enabled);
   $("retrieve-sd").hidden=source!=="printer_native"||!file.retrievable;
   $("cancel-sd").hidden=true;
   $("copy-sd-local").hidden=source!=="native_cache";
   text("native-sd-status",source==="printer_native"?"Retrieve actual SD bytes before reconstruction.":"");
   $('slicer-detail').hidden=!(file.source_project_sha||file.metadata?.source_3mf);
   $('slicer-metadata').replaceChildren();
   const sourceProject=file.source_project_sha||file.metadata?.source_3mf;
   if(sourceProject)api('/api/fabrication/slicer-projects/'+sourceProject,{signal:inspectorRequest.signal}).then(project=>{
    if(epoch!==inspectorEpoch)return;
    const root=$('slicer-metadata');const description=document.createElement('p');description.textContent=project.bodies.length+' extracted bodies · '+project.plates.length+' plates · '+project.units+' · Original 3MF archived; model identity/authority unresolved';root.append(description);
    api('/api/fabrication/slicer-projects/'+sourceProject+'/plates',{signal:inspectorRequest.signal}).then(inventory=>{
     if(epoch!==inspectorEpoch||inventory.package_sha!==sourceProject)return;
     if(!inventory.plates.some(plate=>plate.executables?.length)){
      description.textContent+=' · Unsliced · open the original in OrcaSlicer';return;
     }
     $('prepare-package').hidden=false;
     const browse=document.createElement('button');browse.type='button';browse.textContent='Browse build plates';browse.onclick=()=>browsePackagePlates();root.append(browse);
    }).catch(()=>{});
    const link=document.createElement('a');link.href='/api/fabrication/artifacts/'+sourceProject+'/original';link.textContent='Download original 3MF';root.append(link);
    const settings=document.createElement('pre');settings.style.cssText='font-size:10px;white-space:pre-wrap;overflow-wrap:anywhere';settings.textContent=JSON.stringify(project.settings,null,2);root.append(settings);
   }).catch(error=>{if(error.name!=='AbortError')text('slicer-metadata',error.message);});
   $('model-tools').hidden=!(file.sha256||file.model_id);$('model-tools').open=false;
   if(file.sha256||file.model_id)populateRegistry(file);
   $("model-inspector").showModal();
   window.dispatchEvent(new CustomEvent("hmi:inspector",{detail:{open:true}}));
   if(!hasGeometry(file,source))return;
   try{
     if(file.gateway_job&&/\.3mf$/i.test(file.filename||'')){
      const project=await api('/api/fabrication/slicer-projects/'+file.sha256,{signal:inspectorRequest.signal});
      if(epoch!==inspectorEpoch)return;
      const plates=(project.plates||[]).filter(plate=>/^[0-9a-f]{64}$/.test(plate.sha256||''));
      if(!plates.length)throw Error('No verified build plate geometry is available');
      if(plates.length>1){
       const label=document.createElement('label'),select=document.createElement('select');
       label.textContent='Inspect build plate';select.add(new Option('Select a plate',''));
       for(const plate of plates)select.add(new Option(plate.name||'Plate '+plate.id,plate.sha256));
       select.value=plates.some(p=>p.sha256===file.preview_sha)?file.preview_sha:'';
       select.onchange=()=>{if(select.value)openInspector({...file,preview_sha:select.value},source);};
       label.append(select);gatewayDetail.append(label);
       if(!select.value){text('inspector-empty-title','Select a build plate');return;}
      }else file.preview_sha=plates[0].sha256;
     }
     const geometry=await previewApi(file.engineering?"/api/model-registry/artifacts/"+(file.preview_sha||file.sha256)+"/geometry":source==="archive"?"/api/fabrication/artifacts/"+file.sha256+"/geometry":source==="native_cache"&&file.sha256?"/api/native-sd/assets/"+file.sha256+"/geometry":"/api/hmi/model-geometry?path="+encodeURIComponent(file.relative_path),inspectorRequest.signal);
     if(epoch!==inspectorEpoch)return;
     const module=await import("/static/hmi_model_viewer.js");
     if(epoch!==inspectorEpoch)return;
     const host=$("model-viewer-host");
     host.hidden=false;
     if(/^[0-9a-f]{64}$/.test(file.sha256||'')){galleryGeometryCache.clear();galleryGeometryCache.set(file.sha256,{geometry,exact:source==='archive'&&!file.engineering});}
     const viewer=inspectorViewer=module.mountViewer(host,geometry);
     const ready=await viewer.ready;
     if(epoch!==inspectorEpoch||!ready)return;
     preview.hidden=true;empty.hidden=true;
     document.querySelector('[data-view-angle=all]').hidden=!!file.engineering;$('geometry-presentation').hidden=!!file.engineering;$('geometry-mode').value='shaded';$('geometry-range').value='100';
     document.querySelectorAll('[data-feature]').forEach(el=>el.checked=true);viewer.setPresentation('shaded',1);
     const stats=geometry.stats||{};
     const bounds=geometry.display_bounds||geometry.bounds||[[0,0,0],[0,0,0]];
     const dims=bounds[1].map((v,i)=>(v-bounds[0][i]).toFixed(1)).join(" × ");
     if(geometry.surface_vertices){
      text('inspector-details',dims+(geometry.units==='mm'?' mm · 3MF-declared units; not physical measurement':' source coordinate units · units unverified'));
     text('inspector-status',(geometry.source==='derived_3mf_surface'?'3MF body surface':geometry.source==='original_obj_surface'?'Original OBJ surface':'Original STL surface')+' · '+geometry.stats.rendered_triangles+' triangles · fingerprint verified'+(geometry.display?.method==='vertex_clustering'?' · optimized display mesh':''));
     }else{
     text("inspector-details",dims+" mm · "+(stats.rendered_segments||0)+" connected extrusion spans");
     text("inspector-status","Interactive 3D · "+(stats.extrusion_segments||0)+" original extrusion moves"+(stats.simplification?" · connected paths · ≤"+stats.max_deviation_mm.toFixed(3)+" mm display deviation":"")+
       (stats.arcs_represented_as_chords?" · "+stats.arcs_represented_as_chords+" arcs approximated":""));
     }
   }catch(err){
     if(epoch!==inspectorEpoch)return;
     $("model-viewer-host").hidden=true;
     preview.hidden=!(preview.complete&&preview.naturalWidth);empty.hidden=!preview.hidden;
     text('inspector-empty-title','Geometry unavailable');text('inspector-empty-note',err.message);
     if(err.name!=='AbortError'&&hasGeometry(file,source)&&(!/\.3mf$/i.test(file.filename||'')||file.preview_sha))showPreview(modelUrl(file));
     text("inspector-status","3D inspector unavailable: "+err.message+" · still-image fallback");
   }
 }
 function bindTouchActivation(target,callback){
  let touch=null,lastTouchActivation=-Infinity;
  const activate=()=>{
   callback();
  };
  target.addEventListener("pointerdown",e=>{
   if(e.pointerType==="touch")touch={id:e.pointerId,x:e.clientX,y:e.clientY};
  });
  target.addEventListener("pointercancel",()=>{touch=null;});
  target.addEventListener("pointerup",e=>{
   const start=touch;touch=null;
   if(start&&e.pointerType==="touch"&&start.id===e.pointerId&&
      Math.hypot(e.clientX-start.x,e.clientY-start.y)<12){lastTouchActivation=performance.now();activate();}
  });
  target.addEventListener("click",e=>{
   // Suppress only a touch's compatibility click, never a distinct second tap.
   const touchClick=e.pointerType==='touch'||e.sourceCapabilities?.firesTouchEvents||(!e.pointerType&&e.detail>0);
   if(touchClick&&performance.now()-lastTouchActivation<500)return;
   activate();
  });
  return activate;
 }
 let galleryCardSequence=0;
 function gatewayFile(job,part,choices=[],selected=false){
   const surface=part===job.source&&/\.(stl|obj|3mf)$/i.test(part.filename);
   const gcode=part===job.gcode;
   return {...part,gateway_job:job,gateway_candidates:choices,gateway_candidate_selected:!!selected,
     archive:true,engineering:surface,source_present:surface||gcode,
     bytes_available:true,geometry_available:surface||gcode,display_name:part.filename,
     registered_at:job.intake_at,artifact_kind:gcode?'execution_gcode':'manufacturing_geometry'};
 }
 function card(file,source){
   const button=document.createElement("div");
   button.className="model";button.dataset.execution=file.state||"unknown";button.dataset.provider=file.archive?$("storage-provider").value:source==="printer_native"||source==="printer"?"printer_sd":source;
   button.dataset.kind=file.is_plate?'project':file.artifact_kind==='execution_gcode'||/\.(gcode|gco|gc|g)$/i.test(file.filename||'')?'gcode':file.model_id||/\.(stl|obj|step|stp|fcstd|3mf)$/i.test(file.filename||'')?'model':'sd';
   button.dataset.source=file.archive?'archive':source==='local'?'octoprint':source==='printer'||source==='printer_native'||source==='native_cache'?'printer':'archive';
   button.dataset.manufacturing=file.started_at||file.archive_collection==='history'?'history':button.dataset.kind==='gcode'&&file.bytes_available?'ready':file.is_plate&&!file.executable_count?'needs_gcode':'unknown';
   button.dataset.stamp=String(file.registered_at||file.ingested_at||file.started_at||file.source_modified_at||file.observed_at||'');
   button.dataset.order=String(++galleryCardSequence);
   button.tabIndex=0;button.setAttribute("role","button");
   button.setAttribute("aria-label","Inspect 3D print "+(file.filename||file.name));
   const image=document.createElement("img");
   const name=document.createElement("strong");name.textContent=file.display_name||file.filename||file.name;
   const info=document.createElement("small");
   const meta=file.metadata||file.print_metadata||file.local_metadata?.metadata||{};
   info.textContent=file.archive?[file.archive_collection==="discovered"?"History unknown":file.started_at?"Reported "+(file.state||"unknown"):"No recorded executions",file.started_at?'Started '+file.started_at:file.ingested_at?'Archived '+file.ingested_at:'Date unavailable',file.bytes_available?"Archived original":"Bytes unavailable"].join(" · "):(source==="native_cache"?"Verified SD cache · SHA-256 "+file.sha256.slice(0,10):source==="local"?"OctoPrint / local G-code":"Printer SD · "+(file.retrievable?"retrievable bytes":"bytes unavailable"))+
     (meta.estimated_print_time?" · "+meta.estimated_print_time:"")+
     (Number.isFinite(file.size_bytes??file.size)?" · "+Number(file.size_bytes??file.size).toLocaleString()+" B":"")+
     (file.source_present===false?" · cached/offline":"");
   if(file.archive_collection)info.textContent=file.archive_collection==='history'?(file.state||'Unknown'):file.archive_collection==='discovered'?'Metadata only':file.bytes_available?'Archived':'Source only';
   if(file.is_plate)info.textContent=[
    file.body_count+' unique bodies',
    file.instance_count!=null?file.instance_count+' placed instances':file.plate_count+' plates',
    file.processing_state==='complete'&&file.executable_count?file.executable_count+' archived executable(s)':'G-code not confirmed',
    'Original preserved',
   ].join(' · ');
   else if(file.gateway_job){const job=file.gateway_job;info.textContent=(file.gateway_candidates?.length>1?file.gateway_candidates.length+' candidates · ':'')+(job.profiles.process||job.support?.selected||'AirDrop · MacBook · OrcaSlicer')+' · '+(job.estimates.print_time||'')+' · '+(job.estimates.filament_grams||'')+' g · '+(job.warnings.length?'Warning: '+job.warnings.join('; '):'Archived · review required');}
   else if(file.gateway_slices?.length)info.textContent='Gateway slice archived · operator review required';
   else if(file.model_id)info.textContent=(file.artifact_kind==='execution_gcode'?'Executable G-code · ':file.source_project_sha?'3MF body · ':'Unsliced model · ')+(file.identity_state==='candidate'?'Candidate · ':'')+($('storage-provider').value==='models_source'?'File modified '+evidenceDate(file.source_modified_at):'Registered '+evidenceDate(file.registered_at));
   else if(file.artifact_kind)info.textContent=file.artifact_kind.replaceAll('_',' ')+' · '+(file.bytes_available?'Archived':'Not archived');
   button.append(image,name,info);
   setPreviewImage(image,file,source);
   if(hasGeometry(file,source)){
     const pill=document.createElement("span");pill.className="render-pill";pill.textContent=file.is_plate?"3MF PLATE":file.source_project_sha||file.metadata?.source_3mf?"3MF BODY":file.engineering?"SOURCE STL":"3D G-CODE";button.append(pill);
   }
   const select=()=>{
     document.querySelectorAll(".model").forEach(el=>el.classList.remove("selected"));
     button.classList.add("selected");
     state.selected=file;
     if(file.archive_collection)localStorage.setItem("neptune.archive.selection",file.archive_collection+":"+file.id);
     text("selected-file",(file.relative_path||file.name)+" · read-only model inspection");
     openInspector(file,source);
   };
   const activate=bindTouchActivation(button,select);
   button.addEventListener("keydown",e=>{
     if(e.key==="Enter"||e.key===" "){e.preventDefault();activate();}
   });
   return button;
 }
 function filterModels(){
  const q=($('model-filter')?.value||'').trim().toLowerCase();
  const kind=$('gallery-type')?.value||'any';
  const source=$('gallery-source')?.value||'any';
  const status=$('gallery-status')?.value||'any';
  const sort=$('gallery-sort')?.value||'recent';
  const host=$('models');
  const selectedCollection=$('storage-provider').value;
  const staleCollection=!!host.dataset.collection&&host.dataset.collection!==selectedCollection;
  const sourceOnly=['printer_sd','native_cache','local'].includes(selectedCollection);
  const models=Array.from(host.querySelectorAll('.model'));
  let shown=0;
  for(const item of models){
   item.hidden=staleCollection||
    (sourceOnly&&item.dataset.provider!==selectedCollection)||
    (!!q&&!item.textContent.toLowerCase().includes(q))||
    (kind!=='any'&&item.dataset.kind!==kind)||
    (source!=='any'&&item.dataset.source!==source)||
    (status!=='any'&&item.dataset.manufacturing!==status);
   if(!item.hidden)shown++;
  }
  // Chronological lanes own their independent paging and must never be flattened.
  if(!host.querySelector('.archive-lane')&&models.every(item=>item.parentElement===host)){
   const sorted=[...models].sort((a,b)=>{
    if(sort==='name')return a.querySelector('strong').textContent.localeCompare(b.querySelector('strong').textContent);
    const aTime=a.dataset.stamp,bTime=b.dataset.stamp;
    if(aTime&&bTime&&aTime!==bTime)return sort==='oldest'?aTime.localeCompare(bTime):bTime.localeCompare(aTime);
    return Number(a.dataset.order)-Number(b.dataset.order);
   });
   if(sorted.some((item,index)=>item!==models[index]))
    for(const item of sorted)host.append(item);
  }
  let empty=host.querySelector('#gallery-no-match');
  if(models.length&&shown===0){
   if(!empty){empty=document.createElement('div');empty.id='gallery-no-match';empty.className='tile';host.append(empty);}
   empty.textContent='No artifacts match these filters. Change type, source or status to see more files.';
  }else empty?.remove();
  if(models.length)text('model-count',shown+' of '+models.length+' files');
  if(state.view==='models')prefetchGallery();
 }
 window.addEventListener('hmi:filter-models',filterModels);
 for(const id of ['gallery-type','gallery-sort','gallery-source','gallery-status'])$(id).addEventListener('change',filterModels);
 const qualificationButton=document.createElement('button');
 qualificationButton.type='button';qualificationButton.textContent='Asset qualification';
 document.querySelector('.gallery-action-menu').append(qualificationButton);
 qualificationButton.onclick=async()=>{
  const dialog=document.createElement('dialog');
  dialog.style.cssText='width:min(900px,94vw);max-height:90vh;overflow:auto;background:#102333;color:#e1f4ff;border:1px solid #5285a0;padding:14px';
  const close=document.createElement('button');close.textContent='Close';close.onclick=()=>dialog.close();
  const title=document.createElement('h2');title.textContent='Asset qualification';
  const status=document.createElement('p');status.textContent='Reading inventory…';
  const filter=document.createElement('select');
  for(const state of ['all','complete','incomplete','blocked','stale','processing']){
   const option=document.createElement('option');option.value=state;option.textContent=state;filter.append(option);
  }
  const list=document.createElement('div');list.style.cssText='display:grid;gap:6px;overflow-wrap:anywhere';
  const next=document.createElement('button');next.textContent='Next page';next.hidden=true;
  dialog.append(close,title,status,filter,list,next);
  dialog.addEventListener('close',()=>dialog.remove());document.body.append(dialog);dialog.showModal();
  let cursor='',generation=0;
  const draw=items=>{
   list.replaceChildren();
   for(const item of items){
    const row=document.createElement('div');
    row.textContent=item.filename+' · '+item.classification+' · '+item.sha256.slice(0,16)+
      (item.blockers.length?' · '+item.blockers.join('; '):'')+
      (item.slice_qualification?' · settings '+item.slice_qualification.status:'');
    list.append(row);
   }
  };
  const load=async()=>{
   const current=++generation;
   const query=new URLSearchParams({limit:'100'});
   if(cursor)query.set('after',cursor);
   if(filter.value!=='all')query.set('classification',filter.value);
   next.disabled=true;
   try{
    const page=await api('/api/fabrication/reconciliation?'+query);
    if(current!==generation||!dialog.isConnected)return;
    cursor=page.next||'';next.hidden=!cursor;draw(page.items);
   }catch(error){status.textContent=error.message;}finally{if(current===generation)next.disabled=false;}
  };
  filter.onchange=()=>{cursor='';load();};
  next.onclick=load;
  try{
   const summary=await api('/api/fabrication/reconciliation/status');
   status.textContent=summary.assets+' assets · '+Object.entries(summary.classifications).map(([k,v])=>k+' '+v).join(' · ')+
    ' · worker '+summary.worker.state.replaceAll('_',' ');
   await load();
  }catch(error){status.textContent=error.message;}
 };
 const provider=$('storage-provider'),quick=$('gallery-quick');
 provider.addEventListener('change',()=>{
  localStorage.setItem('neptune.gallery.provider',provider.value);
  if(quick.value!=='advanced'&&[...quick.options].some(option=>option.value===provider.value))quick.value=provider.value;
  filterModels();loadFiles();
 });
 const savedPreference=localStorage.getItem('neptune.gallery.provider')||'printbay';
 const savedProvider=['printbay','recent','slicer_projects','models','history'].includes(savedPreference)?savedPreference:'printbay';
 provider.value=[...provider.options].some(option=>option.value===savedProvider)?savedProvider:'recent';
 if([...quick.options].some(option=>option.value===provider.value))quick.value=provider.value;
 else{quick.value='advanced';provider.hidden=false;}
 quick.addEventListener('change',()=>{
  const advanced=quick.value==='advanced';
  provider.hidden=!advanced;
  if(!advanced){provider.value=quick.value;provider.dispatchEvent(new Event('change'));}
 });
 async function registryAction(operation,data={}){return api('/api/model-registry/actions',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({operation,...data})});}
 let registryEpoch=0;
 async function populateRegistry(file){
  const epoch=++registryEpoch;
  try{const data=await api('/api/model-registry/models');if(epoch!==registryEpoch)return;
   $('registry-model').replaceChildren(Object.assign(document.createElement('option'),{value:'',textContent:'Select logical model'}),...data.items.map(model=>{const option=document.createElement('option');option.value=model.id;option.textContent=model.name;return option;}));
   if(file.model_id)$('registry-model').value=file.model_id;
   const role=/\.(gcode|gco|gc|g)$/i.test(file.filename||'')?'executable_gcode':/\.3mf$/i.test(file.filename||'')?'slicer_configuration':/\.(stl|step|stp|obj)$/i.test(file.filename||'')?'manufacturing_geometry':'native_design';$('registry-role').value=role;
   for(const id of ['registry-attach','registry-candidate','registry-approve'])$(id).disabled=!file.sha256;
   $('registry-model').onchange=()=>loadRegistryRevisions(file);
   await loadRegistryRevisions(file);
  }catch(error){text('registry-detail',error.message);}
 }
 async function loadRegistryRevisions(file){
  const identity=$('registry-model').value;for(const id of ['registry-rename','registry-resolve','registry-origin'])$(id).disabled=!identity;if(!identity){$('registry-revision').replaceChildren();$('registry-authorities').replaceChildren();text('registry-detail','Create a logical model to reconcile this artifact. No model identity is inferred from its filename.');return;}
  const epoch=++registryEpoch;
  try{const data=await api('/api/model-registry/models/'+identity);if(epoch!==registryEpoch)return;
   $('registry-revision').replaceChildren(...data.revisions.map(item=>{const option=document.createElement('option');option.value=item.revision.id;option.textContent=item.revision.label;return option;}));
   if(file.revision_id)$('registry-revision').value=file.revision_id;
   text('artifact-design-origin','Design origin: '+(data.design_origin?.classification||'unclassified').replaceAll('_',' ')+(data.design_origin?.source?' · operator declaration: '+data.design_origin.evidence:''));
   const show=()=>{const selected=data.revisions.find(item=>item.revision.id===$('registry-revision').value);$('registry-authorities').replaceChildren();if(!selected)return;
    text('artifact-authority','Approved authority scopes: '+(selected.authorities.filter(a=>a.state==='approved').map(a=>a.role).join(', ')||'Unresolved'));
    text('registry-detail','Revision '+selected.revision.id+' · '+selected.representations.length+' representations · '+selected.components.length+' components · '+selected.parents.length+' parent revisions. '+(file.locations||[]).map(item=>item.path).join(' · '));
    for(const authority of selected.authorities){const row=document.createElement('p');row.textContent=authority.role+' · '+authority.state+' · '+authority.sha256.slice(0,12);if(authority.state!=='superseded'){const button=document.createElement('button');button.textContent='Retire declaration';button.onclick=async()=>{try{await registryAction('retire_authority',{identity:authority.id});await loadRegistryRevisions(file);}catch(error){text('registry-detail',error.message);}};row.append(button);}$('registry-authorities').append(row);}
   };$('registry-revision').onchange=show;show();
  }catch(error){text('registry-detail',error.message);}
 }
 $('new-model').addEventListener('click',async()=>{const name=prompt('Logical model name (independent of filename or directory):');if(!name)return;const label=prompt('Initial design revision label:','Working revision');if(!label)return;
  try{const model=await registryAction('create_model',{name});await registryAction('create_revision',{model_id:model.id,label});$('storage-provider').value='models';loadFiles();}catch(error){text('model-count',error.message);}
 });
 async function representCurrent(approve){
  if(!inspected?.file?.sha256)return;const revision_id=$('registry-revision').value;const role=$('registry-role').value;if(!revision_id)throw new Error('Select a model revision first');
  const args={revision_id,sha:inspected.file.sha256,role};
  if(approve===true&&!confirm('Approve this exact fingerprint for '+role+' in the selected model revision? Other responsibilities and revisions are unchanged.'))return;
  await registryAction('representation',{...args,active:true});
  if(approve!==null)await registryAction('authority',{...args,approve});
  await loadRegistryRevisions(inspected.file);
 }
 for(const [id,value] of [['registry-attach',null],['registry-candidate',false],['registry-approve',true]])$(id).addEventListener('click',()=>representCurrent(value).catch(error=>text('registry-detail',error.message)));
 $('registry-rename').onclick=async()=>{const model_id=$('registry-model').value;if(!model_id)return;const name=prompt('Human-readable model name (original files stay unchanged):');if(!name)return;try{await registryAction('rename_model',{model_id,name});if(inspected?.file?.model_id===model_id){inspected.file.display_name=name;text('inspector-title',name);const label=document.querySelector('.model.selected strong');if(label)label.textContent=name;}if(inspected?.file)await populateRegistry({...inspected.file,model_id});}catch(error){text('registry-detail',error.message);}};
 $('registry-resolve').onclick=async()=>{const model_id=$('registry-model').value;if(!model_id||!confirm('Confirm this logical model identity? This does not approve authority or merge other models.'))return;try{await registryAction('resolve_identity',{model_id,confirmation:'RESOLVE '+model_id});text('registry-detail','Identity confirmed by operator; authority remains separately scoped');}catch(error){text('registry-detail',error.message);}};
 $('registry-origin').onclick=async()=>{const model_id=$('registry-model').value;if(!model_id)return;const classification=prompt('Design origin: self_designed, third_party, or unclassified','unclassified');if(!classification)return;const evidence=prompt('Evidence or explicit operator statement (no filename inference):');if(!evidence)return;try{await registryAction('declare_origin',{model_id,classification,evidence});await loadRegistryRevisions(inspected.file);}catch(error){text('registry-detail',error.message);}};
 $('registry-detach').onclick=async()=>{if(!inspected?.file?.sha256)return;try{await registryAction('representation',{revision_id:$('registry-revision').value,sha:inspected.file.sha256,role:$('registry-role').value,active:false});await loadRegistryRevisions(inspected.file);}catch(error){text('registry-detail',error.message);}};
 $('registry-hydrate').onclick=async()=>{const file=inspected?.file;if(!file?.sha256||!confirm('Archive a verified copy of this exact source? The original is unchanged; no staging or printing.'))return;try{await api('/api/model-registry/artifacts/'+file.sha256+'/hydrate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({confirmation:'ARCHIVE '+file.sha256})});text('registry-detail','Original bytes archived and verified. Source unchanged.');}catch(error){text('registry-detail',error.message);}};
 $('registry-component').onclick=async()=>{const component=prompt('Exact component revision ID (from its model revision):');if(!component)return;const label=prompt('Component role or label:');if(!label)return;try{await registryAction('component',{assembly:$('registry-revision').value,component,label});await loadRegistryRevisions(inspected.file);}catch(error){text('registry-detail',error.message);}};
 $('registry-revision-new').onclick=async()=>{const label=prompt('New branch revision label:');if(!label)return;try{await registryAction('create_revision',{model_id:$('registry-model').value,label,parents:[$('registry-revision').value]});await loadRegistryRevisions(inspected.file);}catch(error){text('registry-detail',error.message);}};
 $('registry-baseline').onclick=async()=>{if(!confirm('Approve an immutable baseline of the selected revision and exact authority/component references?'))return;try{const result=await registryAction('approve_baseline',{revision_id:$('registry-revision').value});if(inspected?.file)inspected.file.baseline_id=result.id;text('registry-detail','Approved baseline '+result.id);}catch(error){text('registry-detail',error.message);}};
 $('registry-manifest').onclick=async()=>{try{const data=await api('/api/model-registry/revisions/'+$('registry-revision').value+'/manifest');const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));const link=document.createElement('a');link.href=url;link.download=data.revision.id+'.model.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}catch(error){text('registry-detail',error.message);}};
 $('registry-manifest-import').onclick=()=>$('registry-manifest-file').click();
 $('registry-manifest-file').onchange=async()=>{const file=$('registry-manifest-file').files[0];if(!file)return;try{if(file.size>65536)throw Error('Manifest exceeds declaration limit');const result=await registryAction('import_manifest',{manifest:JSON.parse(await file.text()),approve:false});await populateRegistry({...inspected.file,model_id:result.model_id,revision_id:result.revision_id});text('registry-detail','Declarations imported as candidates; no authority approved or original file changed');}catch(error){text('registry-detail',error.message);}finally{$('registry-manifest-file').value='';}};
 const registryPages={models:{before:null,previous:[]},models_source:{before:null,previous:[]},unassigned:{before:null,previous:[]}};
 const registryPager=document.createElement('span');registryPager.hidden=true;registryPager.style.cssText='display:none;gap:3px;flex:none';
 const registryPrevious=document.createElement('button'),registryNext=document.createElement('button');
 for(const [button,label,text] of [[registryPrevious,'Previous registry page','←'],[registryNext,'Next registry page','→']]){button.textContent=text;button.setAttribute('aria-label',label);registryPager.append(button);}
 document.querySelector('.gallery-actions').before(registryPager);
 let registrySearchTimer;
 $('model-filter').addEventListener('input',()=>{if(!registryPages[$('storage-provider').value])return;clearTimeout(registrySearchTimer);registrySearchTimer=setTimeout(()=>{for(const page of Object.values(registryPages)){page.before=null;page.previous=[];}loadFiles();},200);});
 const archivePages=Object.fromEntries(['history','unprinted','discovered'].map(kind=>[kind,{before:null,previous:[],scroll:0} ]));
 async function renderArchiveLane(kind,lane){
  const page=archivePages[kind];
  lane.querySelectorAll(".archive-pages button").forEach(button=>button.disabled=true);
  const response=await api('/api/fabrication/'+kind+'?limit=20'+(page.before?'&before='+encodeURIComponent(page.before):''));
  const track=lane.querySelector('.archive-track');track.replaceChildren();
  for(const item of response.items){const node=card({...item,archive:true,filename:item.filename||item.archived_filename||'Unknown artifact',archive_collection:kind,source_present:item.bytes_available},'archive');
   if(localStorage.getItem('neptune.archive.selection')===kind+':'+item.id)node.classList.add('selected');
   track.append(node);
  }
  if(!response.items.length)track.textContent=kind==='history'?'No observed executions yet. Outcomes are never invented.':kind==='unprinted'?'No unprinted archived artifacts yet.':'No printer SD observations yet.';
  const [previous,next]=lane.querySelectorAll('.archive-pages button');
  previous.disabled=!page.previous.length;next.disabled=!response.next;
  track.scrollLeft=page.scroll||0;
  previous.onclick=async()=>{page.scroll=0;page.before=page.previous.pop();await renderArchiveLane(kind,lane);};
  next.onclick=async()=>{page.scroll=0;page.previous.push(page.before);page.before=response.next;await renderArchiveLane(kind,lane);};
 }
 async function renderChronology(host){
  host.dataset.layout='chronology';host.replaceChildren();const pending=[];
  for(const [kind,title] of [['history','Print history'],['unprinted','No recorded executions'],['discovered','SD discovery']]){
   const lane=document.createElement('section');lane.className='archive-lane';lane.dataset.collection=kind;
   const heading=document.createElement('h3');heading.textContent=title;
   const track=document.createElement('div');track.className='archive-track';track.setAttribute('aria-label',title+' chronological previews');track.addEventListener('scroll',()=>{archivePages[kind].scroll=track.scrollLeft;},{passive:true});
   const pages=document.createElement('div');pages.className='archive-pages';
   for(const [label,symbol] of [['Previous page','←'],['Next page','→']]){const button=document.createElement('button');button.textContent=symbol;button.setAttribute('aria-label',title+' '+label);pages.append(button);}
   lane.append(heading,track,pages);host.append(lane);pending.push(renderArchiveLane(kind,lane));
  }
  await Promise.all(pending);
 }
 let recentGalleryKey='';
 let lastGalleryRender='';
 async function loadFiles(){
  if(state.loading)return;state.loading=true;const host=$("models");const requestedProvider=$("storage-provider").value,requestedFilter=$("model-filter").value;
  try{
   const collection=$('storage-provider').value;registryPager.hidden=!registryPages[collection];registryPager.style.display=registryPages[collection]?'inline-flex':'none';$('archive-files').hidden=!!registryPages[collection];
   $('new-model').hidden=!['models','models_source','unassigned'].includes(collection);
   if(!['printbay','models','models_source','unassigned'].includes(collection))lastGalleryRender='';
   if(collection==='printbay'){
    const result=await api('/api/printbay/jobs?'+new URLSearchParams({q:requestedFilter,limit:'200'}));
    const renderKey=JSON.stringify([collection,requestedFilter,result]);
    if(host.dataset.collection===collection&&lastGalleryRender===renderKey)return;
    lastGalleryRender=renderKey;
    delete host.dataset.layout;host.replaceChildren();host.dataset.collection=collection;
    const groups=new Map();
    for(const job of result.items){
     const key=job.source.model_id||job.source.sha256;
     if(!groups.has(key))groups.set(key,[]);
     const group=groups.get(key);
     if(!group.some(c=>c.id===job.id))group.push(job);
    }
    for(const choices of groups.values()){
     const job=choices.find(c=>c.profiles.process==='Print Bay Standard')||choices[0];
     const file=gatewayFile(job,job.gcode,choices);
     file.display_name=job.source.model_name||job.source.filename;
     host.append(card(file,'archive'));
    }
    if(!groups.size)host.textContent='No linked Print Bay jobs match. Check the Mac gateway queue or change the filter.';
    text('model-count',groups.size+' Print Bay jobs · newest intake first');return;
   }
   if(['models','models_source','unassigned'].includes(collection)){
    delete host.dataset.layout;
    const pagination=registryPages[collection];
    const query=new URLSearchParams({limit:'24',q:requestedFilter});if(collection==='models_source')query.set('date_basis','source_modified');if(collection==='unassigned')query.set('unassigned','true');if(pagination.before)query.set('before',pagination.before);
    const result=await api('/api/model-registry/'+(collection!=='unassigned'?'models':'artifacts')+'?'+query);
    const renderKey=JSON.stringify([collection,requestedFilter,pagination.before,result]);
    if(host.dataset.collection===collection&&lastGalleryRender===renderKey)return;
    lastGalleryRender=renderKey;
    host.replaceChildren();host.dataset.collection=collection;
    registryPrevious.disabled=!pagination.previous.length;registryNext.disabled=!result.next;
    registryPrevious.onclick=()=>{pagination.before=pagination.previous.pop();loadFiles();};registryNext.onclick=()=>{pagination.previous.push(pagination.before);pagination.before=result.next;loadFiles();};
    for(const row of result.items){
     const file=collection!=='unassigned'?{...row.preview,gateway_slices:row.gateway_slices,source_modified_at:row.source_modified_at,registered_at:row.created_at,model_id:row.id,identity_state:row.identity_state,display_name:row.name,filename:row.preview?.filename||row.name,sha256:row.preview?.sha256}:row;
     const surface=/\.(stl|obj)$/i.test(file.filename||'')&&file.archived===1;const gcode=/\.(gcode|gco|gc|g)$/i.test(file.filename||'')&&file.archived===1;
     const thumbnail=file.metadata?.model_intake?.description?.preview==='embedded_thumbnail';
     host.append(card({...file,archive:true,engineering:surface||thumbnail,thumbnail_available:thumbnail,source_present:surface||gcode,bytes_available:!!file.archived,geometry_available:surface||gcode},'archive'));
    }
    if(!result.items.length)host.textContent=collection!=='unassigned'?'No declared models yet. Review unassigned files and create a logical model.':'No fingerprinted engineering inventory loaded. Source files remain untouched.';
    return;
   }

   if(collection==='recent'){
    delete host.dataset.layout;
    const [slicer,executable]=await Promise.all([
     api('/api/fabrication/slicer-projects'),
     api('/api/fabrication/library/executables'),
    ]);
    const candidates=[
     ...(slicer.items||[]).map(row=>({
      stamp:row.registered_at||'',type:'project',row,
     })),
     ...(executable.items||[]).map(row=>({
      stamp:row.ingested_at||'',type:'executable',row,
     })),
    ].sort((a,b)=>b.stamp.localeCompare(a.stamp));
    const nextKey=JSON.stringify(candidates.map(entry=>[entry.type,entry.row.sha256,entry.stamp]));
    if(host.dataset.collection==='recent'&&recentGalleryKey===nextKey&&host.querySelector('.model'))return;
    recentGalleryKey=nextKey;
    const cards=document.createDocumentFragment();
    for(const entry of candidates.slice(0,60)){
     const row=entry.row;
     if(entry.type==='project')cards.append(card({
      filename:row.filename,display_name:row.filename,sha256:row.preview_sha256,
      source_project_sha:row.sha256,is_plate:true,body_count:row.body_count,registered_at:row.registered_at,
      plate_count:row.plate_count,instance_count:row.instance_count,
      executable_count:row.executable_count,processing_state:row.processing_state,
      engineering:true,archive:true,source_present:!!row.preview_sha256,
      bytes_available:true,metadata:{source_3mf:row.sha256},identity_state:'candidate',
     },'archive'));
     else cards.append(card({
      filename:row.filename,display_name:row.filename,sha256:row.sha256,
      archive:true,source_present:true,bytes_available:true,
      artifact_kind:'execution_gcode',ingested_at:row.ingested_at,
      metadata:{slicer_package_sources:row.source_packages||[]},
     },'archive'));
    }
    host.replaceChildren(cards);host.dataset.collection='recent';
    if(!candidates.length)host.textContent='No received manufacturing artifacts. Upload a sliced 3MF or G-code file from OrcaSlicer.';
    text('model-count',Math.min(candidates.length,60)+' of '+candidates.length+' recent artifacts');
    return;
   }
   if(collection==='slicer_projects'){
    delete host.dataset.layout;const result=await api('/api/fabrication/slicer-projects');
    host.replaceChildren();host.dataset.collection=collection;
    for(const row of result.items)host.append(card({filename:row.filename,display_name:row.filename,sha256:row.preview_sha256,source_project_sha:row.sha256,is_plate:true,body_count:row.body_count,plate_count:row.plate_count,instance_count:row.instance_count,executable_count:row.executable_count,processing_state:row.processing_state,engineering:true,archive:true,source_present:!!row.preview_sha256,bytes_available:true,metadata:{source_3mf:row.sha256},print_metadata:{},identity_state:'candidate'},'archive'));
    if(!result.items.length)host.textContent='No processed 3MF projects yet. Published originals remain archived independently of geometry.';
    return;
   }
   if(collection==='archive'){await renderChronology(host);host.dataset.collection=collection;return;}
   delete host.dataset.layout;

   if(['history','unprinted','discovered'].includes(collection)){
    const page=await api('/api/fabrication/'+collection);
    host.replaceChildren();host.dataset.collection=collection;
    for(const item of page.items)host.append(card({...item,archive:true,filename:item.filename||item.archived_filename||'Unknown artifact',source_present:item.bytes_available},'archive'));
    if(!page.items.length)host.textContent=collection==='history'?'No observed executions yet. Unknown past results are never invented.':'No archived artifacts without recorded executions. Preserve local files to retain their original bytes.';
    text('model-count',page.items.length+' archived records');return;
   }
   const listing=await api("/api/printer/sdcard");
   const native=await api("/api/native-sd").catch(()=>({entries:[],assets:[]}));
   const local=listing.local_index?.files||[];const printer=(listing.entries||[]).filter(e=>e.kind==="file");
   host.replaceChildren();host.dataset.collection=collection;const seen=new Set();
   for(const item of local){const key=item.relative_path;if(!key||seen.has(key))continue;seen.add(key);host.append(card(item,"local"));}
   for(const item of printer){if(!item.name)continue;if((native.entries||[]).some(x=>x.name===item.name))continue;host.append(card(item,"printer"));}
   for(const item of native.entries||[])host.append(card({...item,filename:item.original_filename||item.name},"printer_native"));
   for(const asset of native.assets||[])if(asset.cache_available)host.append(card({...asset,name:asset.original_filename,source_present:true},"native_cache"));
   text("model-count",host.childElementCount+" files · "+(listing.local_index?.status||listing.status||"unknown"));
   if(!host.childElementCount){const empty=document.createElement("div");empty.className="tile";empty.textContent=listing.local_index?.error||listing.error||"No indexed G-code available. Configure a read-only source volume or refresh the printer SD listing.";host.append(empty);}
  }catch(e){if(e.message!=="Authentication required"){
   if(!host.querySelector('.model')){host.replaceChildren();const error=document.createElement("div");error.className="tile";error.textContent="File listing unavailable: "+e.message;host.append(error);}
   text("model-count","Refresh unavailable · showing last valid gallery");
  }}
  finally{state.loading=false;filterModels();if(requestedProvider!==$("storage-provider").value||(registryPages[requestedProvider]&&requestedFilter!==$("model-filter").value))loadFiles();}
 }
 $('refresh-native-sd').onclick=async()=>{
  if(!confirm('Read the native SD directory through OctoPrint? Confirm you are at the printer and it is idle.'))return;
  const button=$('refresh-native-sd');button.disabled=true;
  text('native-refresh-status','Reading native SD directory…');
  try{
   const result=await api('/api/native-sd/refresh',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({confirmation:'REFRESH NATIVE SD',attended:true,printer_idle_confirmed:true})});
   text('native-refresh-status',result.entries.length+' native SD entries observed');await loadFiles();
  }catch(error){text('native-refresh-status',error.message+' · inspect status before retrying');}
  finally{button.disabled=false;}
 };
 // Refresh when visible so new Orca submissions are promoted automatically;
 // never replace a model currently being inspected.
 setInterval(()=>{if(!document.hidden&&state.view==='models'&&!state.loading&&!$('model-inspector').open)loadFiles();},15000);
 $('archive-original').onclick=()=>$('archive-original-file').click();
 let backfillCursor='';
 $('model-backfill').onclick=async()=>{
  if(!confirm('Register the next batch of archived model originals as candidates? No authority or print action is created.'))return;
  const button=$('model-backfill'),status=$('model-upload-status');button.disabled=true;
  try{
   const result=await api('/api/model-registry/intake/backfill?after='+encodeURIComponent(backfillCursor),{
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({confirmation:'REGISTER ARCHIVED MODELS'})});
   backfillCursor=result.next||'';
   const failed=result.items.filter(item=>item.state==='failed').length;
   status.textContent='Processed '+result.items.length+' originals · '+failed+' failed'+(backfillCursor?' · more available':' · batch scan complete');
   quick.value='models';quick.dispatchEvent(new Event('change'));
  }catch(error){status.textContent='Registration failed: '+error.message;}
  finally{button.disabled=false;}
 };
 $('model-upload').onclick=()=>$('model-upload-file').click();
 $('model-upload-file').onchange=async()=>{
  const input=$('model-upload-file'),file=input.files[0];if(!file)return;
  const status=$('model-upload-status');$('model-upload').disabled=true;status.textContent='Archiving and registering…';
  try{
   if(file.size>50*1024*1024||!/\.(stl|obj|step|stp|3mf|fcstd)$/i.test(file.name))throw Error('Choose a supported model up to 50 MiB');
   const result=await api('/api/fabrication/ingest?filename='+encodeURIComponent(file.name),{
    method:'POST',headers:{'Content-Type':'application/octet-stream','X-Artifact-Source':'hmi:model-upload'},body:file});
   status.textContent=result.gallery==='models_registered'?'Archived · model candidates registered':
    'Archived · '+(result.model_processing?.reason||result.project_processing?.reason||'registration not confirmed');
   quick.value='models';quick.dispatchEvent(new Event('change'));
  }catch(error){status.textContent='Model upload failed: '+error.message;}
  finally{input.value='';$('model-upload').disabled=false;}
 };
 $('archive-original-file').onchange=async()=>{const file=$('archive-original-file').files[0];if(!file)return;try{
  if(file.size>50*1024*1024)throw Error('G-code exceeds 50 MiB archive limit');
  const result=await api('/api/fabrication/ingest?filename='+encodeURIComponent(file.name),{method:'POST',headers:{'Content-Type':'application/octet-stream','X-Artifact-Source':'hmi:original-upload'},body:file});
  await openInspector({filename:file.name,sha256:result.sha256,archive:true,bytes_available:true,source_present:true,lifecycle:{archive:'archived',discovery:'uploaded_original',identity:'SD relationship unverified',execution:'not_started'}},'archive');
 }catch(error){text('inspector-status','Archival failed: '+error.message);}finally{$('archive-original-file').value='';}};
 $('associate-execution').onclick=async()=>{const sha=$('execution-artifact').value;const file=inspected?.file;if(!sha||!file||!confirm('Record your association with this exact archived G-code? This is operator supplied, not hardware-verified identity.'))return;try{await api('/api/fabrication/executions/'+encodeURIComponent(file.id)+'/identity',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({sha256:sha,transport:$('execution-transport').value})});openInspector({...file,sha256:sha,source_present:true,bytes_available:true,lifecycle:{...file.lifecycle,archive:'archived',identity:'operator_supplied'}},'archive');}catch(error){text('execution-record',error.message);}};
 $('add-observation').onclick=()=>$('observation-file').click();
 $('observation-file').onchange=async()=>{const file=$('observation-file').files[0];if(!file||!inspected?.file?.id)return;const execution=inspected.file;
  try{if(file.size>50*1024*1024)throw Error('Observation exceeds 50 MiB');const uploaded=await api('/api/fabrication/ingest?artifact_kind=observation&filename='+encodeURIComponent(file.name),{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file});const kind=/\.(mp4|webm)$/i.test(file.name)?'timelapse':/\.json$/i.test(file.name)?'telemetry':'photo';await api('/api/fabrication/executions/'+encodeURIComponent(execution.id)+'/attachments',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({sha256:uploaded.sha256,kind})});text('execution-record','Observation archived and attached; physical quality remains separately assessed');}catch(error){text('execution-record',error.message);}finally{$('observation-file').value='';}
 };
 $('save-quality').addEventListener('click',async()=>{if(!(inspected?.file?.started_at||inspected?.file?.archive_collection==='history'))return;try{const result=await api('/api/fabrication/executions/'+encodeURIComponent(inspected.file.id)+'/quality',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({result:$('quality-result').value,notes:$('quality-notes').value})});text('execution-record','Physical quality '+result.result+' · operator supplied; machine outcome unchanged');}catch(error){text('execution-record',error.message);}});
 $('archive-files').addEventListener('click',async()=>{try{const result=await api('/api/fabrication/reconcile',{method:'POST'});text('model-count',result.archived+' immutable artifacts preserved');}catch(error){text('model-count',error.message);}});
 async function browsePackagePlates(){
  const sha=$('prepare-package').dataset.packageSha;
  const plate=$('prepare-package').dataset.plate;
  const original=inspected,epoch=inspectorEpoch,disclosure=$('slicer-detail').open;
  const trigger=$('prepare-package');trigger.disabled=true;
  try{
   const {plateSelection,focusMessage,fetchPlateInventory}=await import('/static/fabrication_plate_state.js');
   const selection=plateSelection(sha,plate);if(!selection)return;
   const inventory=await fetchPlateInventory(selection,inspectorRequest?.signal);
   const {openProjectPlateViewer}=await import('/static/fabrication_plate_viewer.js');
   if(epoch!==inspectorEpoch||!$('model-inspector').open)return;
   // Release the inspector WebGL context before opening the independent workspace.
   closeInspector();
   let applied=false;
   const restore=event=>{
    if(event.detail.open)return;
    window.removeEventListener('neptune:plate-viewer',restore);
    queueMicrotask(async()=>{if(!applied&&!document.hidden&&state.view==='models'&&original){await openInspector(original.file,original.source);$('slicer-detail').open=disclosure;}});
   };
   window.addEventListener('neptune:plate-viewer',restore);
   try{
    openProjectPlateViewer({sha,plates:inventory.plates,name:original?.file?.display_name||original?.file?.filename},plate,id=>{
     applied=true;
     const chosen=plateSelection(sha,id);if(!chosen)return;
     route('print-bay');
     const frame=$('print-bay-frame');
     const focus=()=>frame.contentWindow?.postMessage(focusMessage(chosen),location.origin);
     if(frame.contentDocument?.readyState==='complete')focus();
     else frame.addEventListener('load',focus,{once:true});
    });
   }catch(error){window.removeEventListener('neptune:plate-viewer',restore);if(original)await openInspector(original.file,original.source);throw error;}
  }catch(error){if(error.name!=='AbortError')text('inspector-status',error.message);}
  finally{trigger.disabled=false;}
 }
 function focusIncoming(target){
  const sourceSha=target.sourceSha||target.sha256;
  const visual=galleryGeometryCache.get(sourceSha);
  if(visual&&sourceSha!==target.sha256)target={...target,visual:{...visual,exact:false}};
  if(visual&&!target.visual)target={...target,visual};
  closeInspector();route('print-bay');
  const frame=$('print-bay-frame');
  const send=()=>{updateEmbeddedRendering();frame.contentWindow?.postMessage({type:'neptune:focus-incoming',...target},location.origin);};
  if(frame.contentDocument?.readyState==='complete')send();else frame.addEventListener('load',send,{once:true});
 }
 $('prepare-package').addEventListener('click',async()=>{
  const trigger=$('prepare-package'),sha=trigger.dataset.packageSha,epoch=inspectorEpoch;
  trigger.disabled=true;
  try{
   await api('/api/fabrication/slicer-projects/'+encodeURIComponent(sha)+'/prepare',{method:'POST'});
   if(epoch===inspectorEpoch)focusIncoming({sha256:sha,preparation:true});
  }catch(error){if(epoch===inspectorEpoch)text('inspector-status',error.message);}
  finally{trigger.disabled=false;}
 });
 $('print-again').addEventListener('click',async()=>{if(!inspected?.file?.archive)return;
  const trigger=$('print-again'),file=inspected.file,epoch=inspectorEpoch;trigger.disabled=true;
  try{
   const endpoint=(file.started_at||file.archive_collection==='history')?'/api/fabrication/executions/'+encodeURIComponent(file.id)+'/stage':'/api/fabrication/artifacts/'+file.sha256+'/stage';
   const result=await api(endpoint+(file.baseline_id&&!file.started_at?'?baseline_id='+file.baseline_id:''),{method:'POST'});
   if(!result.id||result.sha256!==file.sha256)throw Error('Staged executable identity could not be confirmed');
   if(epoch===inspectorEpoch)focusIncoming({stageId:result.id,sha256:result.sha256});
  }catch(error){if(epoch===inspectorEpoch)text('inspector-status',error.message);}
  finally{trigger.disabled=false;}
 });

 const updateGeometryPresentation=()=>{
  inspectorViewer?.setPresentation($('geometry-mode').value,Number($('geometry-range').value)/100);
  text('geometry-layer-status',$('model-viewer-host').dataset.viewerLayer?'Layer '+$('model-viewer-host').dataset.viewerLayer:'');
 };
 $('geometry-mode').addEventListener('change',updateGeometryPresentation);$('geometry-range').addEventListener('input',updateGeometryPresentation);
 document.querySelectorAll('[data-feature]').forEach(el=>el.addEventListener('change',()=>{
  inspectorViewer?.setFeatures([...document.querySelectorAll('[data-feature]:checked')].map(e=>Number(e.dataset.feature)));
 }));
 let nativeTransfer=null;
 $("retrieve-sd").addEventListener("click",async()=>{
  if(!inspected||nativeTransfer)return;
  const selected=inspected,epoch=inspectorEpoch;
  try{
   const job=await api('/api/native-sd/transfers',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({filename:selected.file.name})});
   nativeTransfer=job.id;$("retrieve-sd").hidden=true;$("cancel-sd").hidden=false;
   while(nativeTransfer){
    const progress=await api('/api/native-sd/transfers/'+job.id);
    text('native-sd-status',progress.status+' · '+progress.received+' / '+(progress.size??'—')+' bytes');
    if(['complete','failed','cancelled'].includes(progress.status)){
     nativeTransfer=null;$("cancel-sd").hidden=true;
     if(progress.status==='complete'&&epoch===inspectorEpoch)await openInspector({...progress.asset,name:selected.file.name,source_present:true},'native_cache');
     else if(progress.error)text('native-sd-status',progress.error);
     break;
    }
    await new Promise(resolve=>setTimeout(resolve,500));
   }
  }catch(error){nativeTransfer=null;text('native-sd-status',error.message);$("cancel-sd").hidden=true;}
 });
 $("cancel-sd").addEventListener('click',async()=>{if(nativeTransfer)try{await api('/api/native-sd/transfers/'+nativeTransfer,{method:'DELETE'});}catch(error){text('native-sd-status',error.message);}});
 $("copy-sd-local").addEventListener('click',async()=>{
  if(inspected?.source!=='native_cache')return;
  try{const result=await api('/api/native-sd/assets/'+inspected.file.sha256+'/import-local',{method:'POST'});text('native-sd-status',result.status+' · '+result.filename+' · no print selected');}
  catch(error){text('native-sd-status',error.message);}
 });
 $("factory-select-file").addEventListener('click',async()=>{
  const filename=inspected?.file.name;if(!filename||!confirm('I am beside an idle printer. Select '+filename+' only, without starting a print?'))return;
  try{const result=await api('/api/factory-usb/query',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({operation:'select',filename,confirmation:'SELECT '+filename,attended:true,printer_idle_confirmed:true})});text('native-sd-status','Selected '+result.data.filename+' · '+result.data.size_bytes+' bytes · no print requested');}
  catch(error){text('native-sd-status',error.message);}
 });
 function openManagedFiles(){
  $("operations-frame").src="/?presentation=hmi-operations&view=sdcard";
  route("controls");
  closeInspector();
 }
 bindTouchActivation($("manage-model"),openManagedFiles);
 $("refresh-files").addEventListener("click",loadFiles);
 let hmiImportEnabled=false,uploading=false;
 async function checkImportStatus(){
  try{
   const result=await api('/api/hmi/import-status');
   hmiImportEnabled=Boolean(result.available);
   text('sd-import-status',hmiImportEnabled?'Import available':'Import disabled');
   $('import-gcode').title=result.note||'Import local G-code without printing';
  }catch(error){
   hmiImportEnabled=false;
   if(error.message!=='Authentication required')text('sd-import-status','Import status unavailable');
  }
 }
 $('import-gcode').addEventListener('click',()=>{
  if(uploading)return;
  if(!hmiImportEnabled){
   text('sd-import-status','Enable NEPTUNE_HMI_IMPORT_ENABLED=true, redeploy');
   return;
  }
  $('import-gcode-files').click();
 });
 $('import-gcode-files').addEventListener('change',async()=>{
  if(uploading)return;
  uploading=true;$('import-gcode').disabled=true;
  const input=$('import-gcode-files'),files=[...input.files].slice(0,30);
  let imported=0,skipped=0;
  try{
   for(const file of files){
    if(!/\.(?:gcode|gco|gc|g)$/i.test(file.name)||file.size<1||file.size>50*1024*1024){
     skipped++;text('sd-import-status','Skipped invalid or oversized: '+file.name);continue;
    }
    text('sd-import-status','Importing '+file.name+'…');
    try{
     const result=await api('/api/hmi/import-gcode?filename='+encodeURIComponent(file.name),{
      method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file
     });
     if(result.status==='imported')imported++;else skipped++;
    }catch(error){
     skipped++;
     if(error.message==='Authentication required')break;
     text('sd-import-status','Import failed: '+error.message);break;
    }
   }
  }finally{
   input.value='';uploading=false;$('import-gcode').disabled=false;
   text('sd-import-status','Imported '+imported+(skipped?' · '+skipped+' skipped':'')+' · no printing');
   if(imported)await loadFiles();
  }
 });
 checkImportStatus();
 $("login-form").addEventListener("submit",async e=>{e.preventDefault();text("login-error","");try{const res=await fetch("/api/auth/session",{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json"},body:JSON.stringify({token:$("token").value})});if(!res.ok)throw new Error("Access token rejected");$("token").value="";$("login").classList.remove("visible");state.login=false;await refresh();await checkImportStatus();}catch(err){text("login-error",err.message);}});
 async function refresh(){
  if(document.hidden||state.login)return;
  try{const s=await api("/api/printer/status");renderStatus(s);}catch(err){lastPrintSnapshot=null;printStatus?.update(null);if(err.message!=="Authentication required"){text("health","● API unavailable");$("health").dataset.state="offline";text("integrity","Unavailable");text("observations-note",err.message);}}
  try{const temperatures=await api("/api/printer/temperatures");renderChart(temperatures);window.dispatchEvent(new CustomEvent('hmi:temperatures',{detail:temperatures}));}catch(err){if(err.message!=="Authentication required")text("observations-note","Temperature history unavailable: "+err.message);}
 }
 document.addEventListener("visibilitychange",()=>{if(!document.hidden)refresh();});
 refresh();state.interval=setInterval(refresh,5000);
})();
