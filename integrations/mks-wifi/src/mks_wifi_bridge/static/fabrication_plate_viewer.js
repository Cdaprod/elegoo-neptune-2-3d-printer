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
