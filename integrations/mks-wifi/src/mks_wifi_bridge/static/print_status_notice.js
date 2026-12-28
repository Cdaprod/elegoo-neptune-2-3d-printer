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

export function mountPrintStatus(openBay) {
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
  return {update(snapshot){current=printStatusView(snapshot,current);paint();}};
}
