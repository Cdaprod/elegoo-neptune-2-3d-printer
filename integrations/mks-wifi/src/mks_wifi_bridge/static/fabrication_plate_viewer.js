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
    const response=await fetch('/api/fabrication/artifacts/'+sha+'/geometry',{credentials:'same-origin',signal:current.abort.signal});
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
export function openProjectPlateViewer(project,selectedId,onSelect){
  if(!/^[0-9a-f]{64}$/.test(project.sha)||!Array.isArray(project.plates))throw new Error('Invalid project inventory');
  closePlateViewer();
  const dialog=document.createElement('dialog');
  dialog.setAttribute('aria-label','Project build plates');
  dialog.style.cssText='box-sizing:border-box;width:96vw;height:94vh;max-width:none;max-height:none;margin:auto;padding:8px;background:#101923;color:#e7f6fb;border:1px solid #4b7f9d;border-radius:10px;overflow:hidden';
  const root=document.createElement('div');root.style.cssText='height:100%;display:grid;grid-template-rows:44px minmax(0,1fr) minmax(64px,25%);gap:6px';
  const header=document.createElement('div');header.style.cssText='display:flex;align-items:center;justify-content:space-between;gap:8px';
  const title=document.createElement('strong');title.textContent='BUILD PLATES / '+project.sha.slice(0,12);
  const button=(label,action)=>{const el=document.createElement('button');el.type='button';el.textContent=label;el.style.minHeight='44px';el.onclick=action;return el;};
  header.append(title,button('Close',closePlateViewer));
  const stage=document.createElement('div');stage.style.cssText='display:grid;grid-template-columns:minmax(0,2fr) minmax(150px,1fr);gap:8px;min-height:0';
  const host=document.createElement('div');host.style.cssText='min-height:0;min-width:0;overflow:hidden;background:#0a131c';
  const info=document.createElement('div');info.style.cssText='display:flex;flex-direction:column;gap:5px;min-height:0;overflow:auto';
  const name=document.createElement('strong'),status=document.createElement('span');
  const apply=button('Show sliced G-code',()=>{const id=selected?.id;if(id==null)return;closePlateViewer();onSelect(String(id));});
  info.append(name,status,apply);stage.append(host,info);
  const rail=document.createElement('div');rail.style.cssText='display:flex;gap:6px;overflow-x:auto;min-height:0';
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
    status.textContent=(plate.executables?.length||0)+' registered sliced executable(s)';
    apply.disabled=false;host.textContent='Loading exact plate geometry…';
    if(!plate.sha256){host.textContent='No registered geometry for this plate';return;}
    try{
      const response=await fetch('/api/fabrication/artifacts/'+plate.sha256+'/geometry',{credentials:'same-origin',signal});
      if(!response.ok)throw new Error('Geometry unavailable ('+response.status+')');
      const model=await response.json();const {mountViewer}=await import('/static/hmi_model_viewer.js');
      if(active!==current||signal.aborted||generation!==epoch)return;
      host.replaceChildren();current.viewer=mountViewer(host,model);await current.viewer.ready;
    }catch(error){if(active===current&&!signal.aborted&&generation===epoch){current.viewer?.dispose();current.viewer=null;host.textContent=error.message;}}
  }
  rail.append(button('All plates',()=>{closePlateViewer();onSelect('');}));
  for(const plate of project.plates){
    const card=button('Plate '+plate.id+' · '+(plate.name||''),()=>select(plate));
    card.style.cssText='flex:0 0 140px;min-height:44px;display:flex;flex-direction:column;align-items:center;justify-content:center;overflow:hidden';
    if(plate.sha256){const image=document.createElement('img');image.alt='';image.loading='lazy';image.style.cssText='height:36px;max-width:100%;object-fit:contain';image.src='/api/fabrication/artifacts/'+plate.sha256+'/thumbnail?format=png';image.onerror=()=>image.remove();card.prepend(image);}
    cards.push([plate,card]);rail.append(card);
  }
  dialog.addEventListener('cancel',event=>{event.preventDefault();closePlateViewer();});
  dialog.addEventListener('close',()=>{if(active===current)closePlateViewer();});
  try{dialog.showModal();window.dispatchEvent(new CustomEvent('neptune:plate-viewer',{detail:{open:true}}));const initial=project.plates.find(plate=>String(plate.id)===String(selectedId))||project.plates[0];if(initial)select(initial);else{host.textContent='No registered build plates';apply.disabled=true;}}
  catch(error){closePlateViewer();throw error;}
}
