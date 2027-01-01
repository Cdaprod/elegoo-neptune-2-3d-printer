// Read-only print status. A lost observation never implies that a print stopped.
const available = field => field?.status === 'available' ? field.value : null;

export function printStatusView(snapshot, previous = null) {
  const fresh = snapshot?.connection?.connected === true && snapshot.stale === false;
  const job = snapshot?.print_job || {};
  if (fresh && ['printing', 'paused'].includes(job.status) && job.active === true) {
    const progress = available(job.progress_percent);
    return {state:job.status, filename:available(job.filename),
      progress:Number.isFinite(progress) && progress >= 0 && progress <= 100 ? progress : null,
      elapsed:available(job.elapsed_seconds), observedAt:job.observed_at || snapshot.observed_at};
  }
  if (fresh && job.status === 'idle' && job.active === false) return null;
  if (fresh && job.physical_activity?.status === 'available' &&
      job.physical_activity?.state === 'idle') return null;
  if (!previous) return null;
  return {...previous,state:'unverified'};
}

export function mountPrintStatus(openBay, openHistory) {
  const badge=document.createElement('button');badge.type='button';badge.className='print-status-badge';
  badge.hidden=true;badge.setAttribute('aria-label','Return to print status');
  const dialog=document.createElement('dialog');dialog.className='print-status-dialog';
  dialog.setAttribute('aria-label','Live print status');
  dialog.innerHTML=`<header><div><small>NEPTUNE / PRINT STATUS</small><strong data-title>Print status</strong></div>
    <button type="button" data-close>Close</button></header>
    <p data-file></p><progress max="100" hidden></progress><dl>
    <div><dt>Progress</dt><dd data-progress></dd></div><div><dt>Elapsed</dt><dd data-time></dd></div></dl>
    <p data-note role="status"></p><footer><button type="button" data-bay>Open Print Bay</button>
    <button type="button" data-dismiss hidden>Dismiss unverified status</button></footer>`;
  document.body.append(badge,dialog);
  const completion=mountCompletionNotice(openHistory || openBay);
  const q=s=>dialog.querySelector(s);let current=null;
  function paint() {
    badge.hidden=!current;
    if (!current) {if(dialog.open)dialog.close();return;}
    const label=current.state==='unverified'?'Status unverified':current.state==='paused'?'Print paused':'Printing';
    const percent=current.progress===null?'':Math.round(current.progress)+'%';
    badge.textContent=label+(percent?' · '+percent:'');badge.dataset.state=current.state;
    q('[data-title]').textContent=label;
    q('[data-file]').textContent=current.filename||'Filename not reported';
    q('[data-progress]').textContent=current.progress===null?'Not reported':current.progress.toFixed(1)+'%';
    const elapsed=current.elapsed;
    q('[data-time]').textContent=Number.isFinite(elapsed)&&elapsed>=0?Math.floor(elapsed/3600)+'h '+
      Math.floor(elapsed%3600/60)+'m '+Math.floor(elapsed%60)+'s':'Not reported';
    const bar=q('progress');bar.hidden=current.progress===null;if(!bar.hidden)bar.value=current.progress;
    q('[data-note]').textContent=current.state==='unverified'?
      'Telemetry is unavailable or inconclusive. Values are from the last verified observation; check the printer directly.':
      'Live printer telemetry · closing this window leaves the print unchanged.';
    q('[data-dismiss]').hidden=current.state!=='unverified';
  }
  badge.onclick=()=>{window.dispatchEvent(new CustomEvent('hmi:escape'));if(current&&!dialog.open)dialog.showModal();};
  q('[data-close]').onclick=()=>dialog.close();
  q('[data-bay]').onclick=()=>{dialog.close();openBay();};
  q('[data-dismiss]').onclick=()=>{current=null;dialog.close();paint();};
  return {update(snapshot){current=printStatusView(snapshot,current);paint();completion.update(snapshot);}};
}

// Notify only for a job observed running and subsequently reported completed
// by the history provider. An idle or stale snapshot alone is not completion.
function mountCompletionNotice(openHistory) {
  const key='neptune:completed-notices:v1';
  let saved=null;
  try {saved=JSON.parse(localStorage.getItem(key));} catch {}
  if(!saved || !Array.isArray(saved.seen) || !saved.observed) saved=null;
  const persist=()=>{try {localStorage.setItem(key,JSON.stringify(saved));} catch {}};
  const dialog=document.createElement('dialog');dialog.className='print-status-dialog';
  dialog.setAttribute('aria-label','Print completion');
  dialog.innerHTML=`<header><div><small>NEPTUNE / PRINT COMPLETE</small><strong>Print completed</strong></div>
    <button type="button" data-close>Close</button></header><p data-file></p>
    <p>OctoPrint reported completion. Check the finished part and bed before the next print.</p>
    <footer><button type="button" data-history>View print history</button>
    <button type="button" data-done>Done</button></footer>`;
  document.body.append(dialog);
  let shown=null;
  const close=()=>dialog.close();
  dialog.querySelector('[data-close]').onclick=close;
  dialog.querySelector('[data-done]').onclick=close;
  dialog.querySelector('[data-history]').onclick=()=>{close();openHistory();};
  dialog.addEventListener('close',()=>{
    if(shown && saved){saved.seen=[...new Set([...saved.seen,shown.id])].slice(-300);
      delete saved.observed[shown.filename];persist();}shown=null;
  });
  function update(snapshot) {
    if(!snapshot || snapshot.stale || !snapshot.connection?.connected) return;
    const timeline=snapshot.timeline;
    if(!timeline || timeline.recording==='degraded' || !Array.isArray(timeline.sessions)) return;
    const completed=timeline.sessions.filter(s=>s?.state==='completed' && typeof s.id==='string' && typeof s.filename==='string');
    if(!saved){saved={seen:completed.map(s=>s.id).slice(-300),observed:{}};}
    const job=snapshot.print_job || {};
    const active=['printing','paused','heating'].includes(job.status) && job.active===true;
    const filename=active ? available(job.filename) : null;
    if(typeof filename==='string' && filename) saved.observed[filename]=Date.now();
    for(const [name,at] of Object.entries(saved.observed)) {
      if(!Number.isFinite(at) || Date.now()-at>86400000) delete saved.observed[name];
    }
    persist();
    if(dialog.open || document.querySelector('dialog[open],#login.visible')) return;
    const next=completed.find(s=>!saved.seen.includes(s.id) && saved.observed[s.filename] && s.filename!==filename);
    if(!next) return;
    shown=next;
    dialog.querySelector('[data-file]').textContent=next.display_filename || next.filename;
    window.dispatchEvent(new CustomEvent('hmi:escape'));
    dialog.showModal();
  }
  return {update};
}
