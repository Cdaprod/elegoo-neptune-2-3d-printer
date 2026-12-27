// Shared pause overlay. Only fresh backend telemetry changes its observed state.
const available = field => field?.status === 'available' ? field.value : null;
const fresh = s => s?.connection?.connected === true && !s.stale &&
  Number.isFinite(s.data_age_seconds) && s.data_age_seconds <= 5;
function paused(s) {
  return fresh(s) && (available(s.telemetry?.printer_state) === 'paused' ||
    s.print_job?.status === 'paused');
}
function identity(s) {
  const i=s?.telemetry?.content_identity, v=i?.value;
  return fresh(s) && available(s.telemetry?.printer_state)==='paused' &&
    s.telemetry?.connection_transport==='usb' && i?.status==='available' &&
    v?.origin==='local' && v.algorithm==='sha1' && /^[a-f0-9]{40}$/.test(v.digest||'') &&
    typeof v.path==='string' && v.path ? {path:v.path,digest:v.digest} : null;
}
function duration(seconds) {
  if (!Number.isFinite(seconds)||seconds<0) return 'Not reported';
  const s=Math.floor(seconds);
  return Math.floor(s/3600)+'h '+String(Math.floor(s%3600/60)).padStart(2,'0')+'m '+String(s%60).padStart(2,'0')+'s';
}
export function mountPauseNotice(badgeHost) {
  if (!document.querySelector('link[data-pause-style]')) {
    const css=document.createElement('link');css.rel='stylesheet';css.href='/static/pause_notice.css';
    css.dataset.pauseStyle='true';document.head.append(css);
  }
  const badge=document.createElement('button');badge.type='button';badge.className='pause-badge';
  badge.textContent='Print paused';badge.hidden=true;badgeHost.append(badge);
  const dialog=document.createElement('dialog');dialog.className='pause-overlay';
  dialog.setAttribute('aria-label','Print paused');
  dialog.innerHTML=`<header><div><small>NEPTUNE / PRINT CONTROL</small><strong>Print paused</strong></div>
    <button type="button" data-close>Close</button></header>
    <p data-file class="pause-file"></p><dl>
    <div><dt>Pause reason</dt><dd data-reason></dd></div>
    <div><dt>Layer</dt><dd data-layer></dd></div>
    <div><dt>Elapsed time</dt><dd data-time></dd></div>
    <div><dt>Printer state</dt><dd data-state></dd></div></dl>
    <p data-message role="status"></p>
    <label data-attest><input type="checkbox"> I am at the printer, the power switch is reachable and travel is clear.</label>
    <footer><button type="button" data-cancel>Cancel print</button>
    <button type="button" data-action>Resume print</button></footer>`;
  document.body.append(dialog);
  const q=selector=>dialog.querySelector(selector);
  let snapshot=null, notice=null, key='', dismissed='', attempt='', mode='resume', busy=false, lastPaused=false;
  let diagnosticKey='', diagnosticAt=0, requestGeneration=0, capabilities=null;
  const jobKey=s=> {
    const v=s?.telemetry?.content_identity?.value;
    return v?.digest || available(s?.telemetry?.current_file) || s?.print_job?.filename?.value || 'unknown';
  };
  function paint() {
    const isPaused=paused(snapshot), id=identity(snapshot);
    badge.hidden=!(isPaused||(!fresh(snapshot)&&lastPaused));
    badge.textContent=!fresh(snapshot)&&lastPaused?'Print paused · state stale':'Print paused';
    q('[data-file]').textContent=(snapshot?.print_job?.status==='paused'?
      snapshot.print_job?.filename?.value:null) || available(snapshot?.telemetry?.current_file) ||
      'Filename not reported';
    const reason=notice?.pause_reason;
    q('[data-reason]').textContent=reason==='after_layer'?'Scheduled layer inspection':
      reason==='manual'?'Manual pause':reason||'Not reported (manual or external possible)';
    const layer=notice?.current_layer, total=notice?.layer_count;
    q('[data-layer]').textContent=Number.isInteger(layer)&&layer>0 ?
      layer+(Number.isInteger(total)&&total>0?' / '+total:'')+' (completed)':
      Number.isInteger(total)&&total>0?'Total '+total+' · current not reported':'Not reported';
    const elapsed=available(snapshot?.telemetry?.elapsed_seconds) ?? snapshot?.print_job?.elapsed_seconds?.value;
    q('[data-time]').textContent=duration(elapsed);
    const state=snapshot?.telemetry?.printer_state;
    q('[data-state]').textContent=fresh(snapshot)?(state?.raw_value||state?.value||'Paused'):'Telemetry stale';
    const ready=isPaused&&!!id&&capabilities?.enabled===true&&!busy&&attempt!==key;
    q('[data-attest]').hidden=mode!=='resume';
    q('[data-action]').textContent=mode==='resume'?'Resume print':'Confirm cancel';
    q('[data-cancel]').textContent=mode==='resume'?'Cancel print':'Back';
    q('[data-action]').disabled=!ready||(mode==='resume'&&!q('input').checked);
    q('[data-cancel]').disabled=busy||attempt===key||!ready;
  }
  function open() {
    if (!paused(snapshot)||dialog.open) return;
    dismissed=key;mode='resume';q('input').checked=false;
    q('[data-message]').textContent=attempt===key?'A request was sent. Inspect printer state before further action.':
      'Wait for motion to stop before inspecting. Closing this window leaves the print paused.';
    dialog.showModal();paint();
  }
  async function diagnostics() {
    if (!key || (diagnosticKey===key && Date.now()-diagnosticAt<10000)) return;
    const generation=++requestGeneration, wanted=key;diagnosticKey=key;diagnosticAt=Date.now();
    try {
      const [a,c]=await Promise.all([
        fetch('/api/fabrication/inspection/active',{credentials:'same-origin',cache:'no-store'}),
        fetch('/api/octoprint/control/capabilities',{credentials:'same-origin',cache:'no-store'})
      ]);
      const info=a.ok?await a.json():null, caps=c.ok?await c.json():null;
      if(generation!==requestGeneration||key!==wanted)return;
      const id=identity(snapshot);
      notice=info?.available===true&&id&&info.filename===id.path?info:null;
      capabilities=caps;paint();
    } catch { if(generation===requestGeneration){notice=null;capabilities=null;paint();} }
  }
  async function send() {
    if(q('[data-action]').disabled)return;
    const expected=identity(snapshot), wanted=key, operation=mode==='resume'?'resume':'cancel';
    busy=true;paint();
    try {
      const r=await fetch('/api/printer/status',{credentials:'same-origin',cache:'no-store'});
      if(!r.ok)throw Error('Fresh printer status unavailable');
      const current=await r.json(), actual=identity(current);
      if(!actual||!expected||actual.path!==expected.path||actual.digest!==expected.digest||jobKey(current)!==wanted)
        throw Error('Printer state or job changed');
      attempt=wanted;
      const response=await fetch('/api/octoprint/control',{method:'POST',credentials:'same-origin',
        headers:{'Content-Type':'application/json'},body:JSON.stringify({operation,
          confirmation:'CONFIRM '+operation.toUpperCase(),attended:true,power_switch_reachable:true,
          expected_job:expected})});
      const result=await response.json().catch(()=>({}));
      if(!response.ok||result.accepted!==true)throw Error(result.detail||'Control not confirmed');
      q('[data-message]').textContent='Request accepted · waiting for printer telemetry.';
    } catch(error) {
      q('[data-message]').textContent=error.message+' · inspect printer state before further action.';
    } finally {busy=false;paint();}
  }
  badge.onclick=open;q('[data-close]').onclick=()=>dialog.close();
  q('input').onchange=paint;
  q('[data-cancel]').onclick=()=>{
    mode=mode==='resume'?'cancel':'resume';q('input').checked=false;
    q('[data-message]').textContent=mode==='cancel'?'Cancel this print? This cannot be resumed.':'Wait for motion to stop before inspecting.';
    paint();
  };
  q('[data-action]').onclick=send;
  return {update(s) {
    snapshot=s;
    if(fresh(s))lastPaused=paused(s);
    if(paused(s)) {
      const next=jobKey(s);
      if(next!==key){key=next;notice=null;capabilities=null;diagnosticKey='';++requestGeneration;open();}
      else if(dismissed!==key)open();
      diagnostics();paint();
    } else if(fresh(s)) {
      key='';dismissed='';attempt='';notice=null;capabilities=null;diagnosticKey='';++requestGeneration;
      if(dialog.open)dialog.close();paint();
    } else {capabilities=null;paint();}
  }};
}

export {fresh as isFreshPauseTelemetry, paused as isReportedPaused, identity as verifiedPausedIdentity, duration as formatPauseDuration};
