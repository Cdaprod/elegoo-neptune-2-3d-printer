// Shared, on-demand archived geometry inspector. One live viewer per document.
let active = null;
export function closePlateViewer(){
  if(!active)return;
  const current = active;
  active = null;
  current.abort.abort();
  try {
    current.viewer?.dispose();
  } finally {
    current.dialog.remove();
    current.trigger?.focus?.();
    window.dispatchEvent(new CustomEvent('neptune:plate-viewer', { detail: { open: false } }));
  }
}
export async function openPlateViewer(sha,label){
  if(!/^[0-9a-f]{64}$/.test(sha))throw new Error('Invalid geometry identity');
  closePlateViewer();
  const dialog=document.createElement('dialog');
  dialog.style.cssText='width:min(90vw,900px);max-height:90vh;background:#0a1928;color:white;border:1px solid #4b7f9d;padding:12px';
  const title=document.createElement('strong');title.textContent=label;
  const close=document.createElement('button');close.textContent='Close';close.onclick=closePlateViewer;
  const host=document.createElement('div');host.style.cssText='height:min(62vh,480px);width:100%';host.textContent='Loading exact geometry…';
  dialog.append(title,close,host);document.body.append(dialog);
  const current={dialog,abort:new AbortController(),viewer:null,trigger:document.activeElement};active=current;
  dialog.addEventListener('cancel',e=>{e.preventDefault();closePlateViewer();});
  dialog.addEventListener('close',()=>{if(active===current)closePlateViewer();});
  try{
    dialog.showModal();
    window.dispatchEvent(new CustomEvent("neptune:plate-viewer",{detail:{open:true}}));
    let response;
    const deadline=performance.now()+45000;
    for(let attempt=0;;attempt++){
      response=await fetch('/api/fabrication/artifacts/'+sha+'/geometry',{credentials:'same-origin',signal:current.abort.signal});
      if(response.status!==503||performance.now()>=deadline)break;
      await new Promise((resolve,reject)=>{
        const abort=()=>{clearTimeout(timer);reject(new DOMException('Preview closed','AbortError'));};
        const timer=setTimeout(()=>{current.abort.signal.removeEventListener('abort',abort);resolve();},Math.min(4000,500*2**attempt));
        current.abort.signal.addEventListener('abort',abort,{once:true});
      });
    }
    if(!response.ok)throw new Error('Geometry unavailable ('+response.status+')');
    const model=await response.json();
    if(active!==current||current.abort.signal.aborted)return;
    const {mountViewer}=await import('/static/hmi_model_viewer.js');
    if (active !== current || current.abort.signal.aborted) return;
    current.viewer=mountViewer(host,model);
    await current.viewer.ready;
  }catch(error){
    if(active===current){current.viewer?.dispose();current.viewer=null;host.textContent=error.message;}
  }
}
document.addEventListener('visibilitychange',()=>{if(document.hidden)closePlateViewer();});
window.addEventListener('pagehide',closePlateViewer);
window.addEventListener('message',event=>{
  if(event.origin===location.origin&&event.source===window.parent&&event.data?.type==='neptune:presentation'&&event.data.active===false)closePlateViewer();
});

/* Project selection is a separate top-layer workspace, never an archive grid row. */
export function openProjectPlateViewer(project,selectedId,onSelect,options={}){
  if(typeof onSelect!=='function')throw new Error('Plate selection handler required');
  if(!/^[0-9a-f]{64}$/.test(project.sha)||!Array.isArray(project.plates))throw new Error('Invalid project inventory');
  const ids=new Set();
  for(const plate of project.plates){
    const id=String(plate.id);
    if(!/^[1-9][0-9]*$/.test(id)||Number(id)>100||ids.has(id)||plate.package_sha&&plate.package_sha!==project.sha)throw new Error('Invalid plate inventory identity');
    if(plate.sha256&&!/^[0-9a-f]{64}$/.test(plate.sha256))throw new Error('Invalid plate geometry identity');
    ids.add(id);
  }
  closePlateViewer();
  const dialog=document.createElement('dialog');
  dialog.setAttribute('aria-label','Project build plates');
  dialog.className='project-plate-dialog';
  const style=document.createElement('style');
  style.textContent=`
.project-plate-dialog::backdrop{background:#05090de0}
.project-plate-dialog button{background:#192733;color:#e6f2fa;border:1px solid #435c6d;border-radius:7px;padding:5px 10px;font:inherit;cursor:pointer}
.project-plate-dialog button[aria-pressed="true"]{border:2px solid #8bd1e7;background:#233c49}
.project-plate-dialog button:disabled{opacity:.5;cursor:default}
.project-plate-dialog button:focus-visible{outline:2px solid #b8e7f5;outline-offset:-3px}
.project-plate-dialog .plate-apply{background:#a9d6e5;color:#10212c;font-weight:700;margin:0;flex:none}
.project-plate-dialog .plate-meta{font-size:11px;color:#a9c1d0;line-height:1.35}
.project-plate-dialog .plate-name{font-size:16px;overflow-wrap:anywhere}
.project-plate-dialog .plate-rail button{font-size:11px;line-height:1.2}
`;
  dialog.append(style);
  dialog.style.cssText='box-sizing:border-box;width:96vw;height:94vh;max-width:none;max-height:none;margin:auto;padding:8px;background:#101923;color:#e7f6fb;border:1px solid #4b7f9d;border-radius:10px;overflow:hidden';
  const root=document.createElement('div');root.style.cssText='height:100%;display:grid;grid-template-rows:44px minmax(0,1fr) minmax(64px,25%);gap:6px';
  const header=document.createElement('div');header.style.cssText='display:flex;align-items:center;justify-content:space-between;gap:8px';
  const title=document.createElement('strong');title.textContent='BUILD PLATES / '+(project.name||project.source_name||project.sha.slice(0,12));title.style.cssText='flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap';
  const button=(label,action)=>{const el=document.createElement('button');el.type='button';el.textContent=label;el.style.minHeight='44px';el.onclick=action;return el;};
  const stage=document.createElement('div');stage.style.cssText='display:grid;grid-template-columns:minmax(0,2fr) minmax(150px,1fr);gap:8px;min-height:0';
  const host=document.createElement('div');host.style.cssText='min-height:0;min-width:0;overflow:hidden;background:#0a131c';
  const info=document.createElement('div');info.style.cssText='display:flex;flex-direction:column;gap:5px;min-height:0;overflow:auto';
  const name=document.createElement('strong'),status=document.createElement('span'),meta=document.createElement('span');name.className='plate-name';meta.className='plate-meta';status.setAttribute('role','status');
  const apply=button(options.applyLabel||'Show sliced G-code',()=>{const id=selected?.id;if(id==null)return;closePlateViewer();onSelect(String(id));});
  apply.className='plate-apply';header.append(title,apply,button('Close',closePlateViewer));info.append(name,status,meta);stage.append(host,info);
  const rail=document.createElement('div');rail.className='plate-rail';rail.setAttribute('role','group');rail.setAttribute('aria-label','Select build plate');rail.style.cssText='display:flex;gap:6px;overflow-x:auto;min-height:0';
  root.append(header,stage,rail);dialog.append(root);document.body.append(dialog);
  const current={dialog,abort:new AbortController(),viewer:null,trigger:document.activeElement};active=current;
  let selected=null,epoch=0;
  const cards=[];
  async function select(plate){
    selected=plate;const generation=++epoch;
    current.abort.abort();current.abort=new AbortController();
    const signal=current.abort.signal;
    current.viewer?.dispose();current.viewer=null;
    for(const [item,card] of cards)card.setAttribute('aria-pressed',String(item===plate));
    name.textContent=plate.name||'Plate '+plate.id;
    const count=plate.executables?.length||0;
    status.textContent=count?(options.requireUniqueExecutable&&count>1?'Multiple executables · choose the exact G-code in Archived prints':count+' registered sliced executable(s)'):'Requires slicing in OrcaSlicer';
    status.style.color=count?'#76d8ad':'#efc38c';
    const instances=plate.instance_count??plate.build_indices?.length;
    meta.textContent=(project.standalone?'Executable':'Plate '+plate.id)+(Number.isInteger(instances)?' · '+instances+' placed instances':'')+(plate.sha256?' · '+(project.standalone?'SHA-256 ':'Geometry ')+plate.sha256.slice(0,12):' · Geometry unavailable');
    apply.disabled=!count||(options.requireUniqueExecutable&&count!==1)||(options.lockedPlateId!=null&&String(plate.id)!==String(options.lockedPlateId));host.textContent='Loading exact plate geometry…';
    if(!plate.sha256){host.textContent='No registered geometry for this plate';return;}
    try{
      const response=plate.geometry?null:await fetch((plate.executableGeometry?'/api/fabrication/artifacts/':'/api/model-registry/artifacts/')+plate.sha256+'/geometry',{credentials:'same-origin',signal});
      if(response&&!response.ok)throw new Error('Geometry unavailable ('+response.status+')');
      const model=plate.geometry||await response.json();const {mountViewer}=await import('/static/hmi_model_viewer.js');
      if(active!==current||signal.aborted||generation!==epoch)return;
      host.replaceChildren();current.viewer=mountViewer(host,model);await current.viewer.ready;
    }catch(error){if(active===current&&!signal.aborted&&generation===epoch){current.viewer?.dispose();current.viewer=null;host.textContent=error.message;}}
  }
  if(!options.requirePlate)rail.append(button('All plates',()=>{closePlateViewer();onSelect('');}));
  for(const plate of project.plates){
    const card=button(project.standalone?'G-code · Single executable':'Plate '+plate.id+' · '+(plate.name||''),()=>select(plate));
    card.style.cssText='flex:1 0 140px;max-width:240px;min-height:44px;display:flex;flex-direction:column;align-items:center;justify-content:center;overflow:hidden';
    if(plate.sha256){const image=document.createElement('img');image.alt='';image.loading='lazy';image.style.cssText='height:36px;max-width:100%;object-fit:contain';image.src=(plate.executableGeometry?'/api/fabrication/artifacts/':'/api/model-registry/artifacts/')+plate.sha256+'/thumbnail';image.onerror=()=>image.remove();card.prepend(image);}
    cards.push([plate,card]);rail.append(card);
  }
  dialog.addEventListener('cancel',event=>{event.preventDefault();closePlateViewer();});
  dialog.addEventListener('close',()=>{if(active===current)closePlateViewer();});
  try{dialog.showModal();window.dispatchEvent(new CustomEvent('neptune:plate-viewer',{detail:{open:true}}));const initial=project.plates.find(plate=>String(plate.id)===String(selectedId))||project.plates[0];if(initial)select(initial);else{host.textContent='No registered build plates';apply.disabled=true;}}
  catch(error){closePlateViewer();throw error;}
}
