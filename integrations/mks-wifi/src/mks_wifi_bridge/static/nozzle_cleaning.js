// Operator actions only. Opening this panel never sends printer commands.
const panel = document.getElementById('nozzle-cleaning');
if (panel) {
  const $ = id => document.getElementById(id);
  const buttons = [...panel.querySelectorAll('[data-clean]')];
  const points = [...panel.querySelectorAll('[data-point]')];
  let state = null, sample = null, captures = {}, preview = null, busy = false, timer = null;
  const message = text => { $('cleaning-message').textContent = text; };
  const xyz = p => ['x','y','z'].map(a => a.toUpperCase()+' '+Number(p[a]).toFixed(3)).join(' · ')+' mm';
  async function api(path='', method='GET', body) {
    const response = await fetch('/api/nozzle-cleaning'+path, {
      method, credentials:'same-origin', cache:'no-store',
      ...(body === undefined ? {} : {headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)})
    });
    const data = await response.json();
    if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : 'Request rejected');
    return data;
  }
  function render() {
    const run = state?.run || {};
    const active = ['starting','running'].includes(run.status);
    $('cleaning-identity').textContent = state?.unavailable || (state?.printer_id
      ? state.printer_id+' · calibration v'+state.version+' · '+(state.execution_enabled ? 'execution enabled' : 'execution locked')+
        ' · '+(state.reference_status || 'reference unavailable')+' · '+(state.machine_status || '')+
        (state.limits ? ' · X limit '+state.limits.x+' mm · Z limit '+state.limits.z+' mm' : '')
      : 'Printer unavailable');
    if (run.id) {
      $('cleaning-identity').textContent += ' · last run: '+run.status+
        (run.total ? ' ('+(run.step || 0)+'/'+run.total+')' : '')+(run.error ? ' · '+run.error : '');
    }
    buttons.forEach(b => {
      const action = b.dataset.clean;
      b.disabled = busy || (
        action === 'cancel' ? !active :
        action === 'approve' ? !(run.awaiting_physical_confirmation && $('clean-observed').checked) :
        action === 'qualify' ? !(run.status === 'completed' && !run.clearance && !run.physically_qualified_at && $('clean-observed').checked) :
        action === 'export' ? !run.physically_qualified_at :
        action === 'modes' ? (!state?.execution_enabled || !state?.query_enabled || !$('clean-reference').checked ||
          $('clean-mode-confirm').value !== 'SET MODES') :
        active || !state?.printer_id ||
        (action === 'position' && !state.query_enabled) ||
        (action === 'preview' && (!sample || !state.version)) ||
        (action === 'start' && (!state.execution_enabled || !preview || !$('clean-reference').checked ||
          !$('clean-clear').checked || !$('clean-idle').checked ||
          $('clean-confirm').value !== ($('clean-mode').value === 'clearance' ? 'CLEARANCE TEST' : 'WIPE')))
      );
    });
    points.forEach(b => { b.disabled = busy || active || !state?.query_enabled; });
  }
  function invalidate() {
    preview = null;
    $('clean-clear').checked = false;
    $('clean-idle').checked = false;
    $('clean-confirm').value = '';
    $('clean-gcode').textContent = 'No trajectory reviewed.';
    $('clean-plot').replaceChildren();
    render();
  }
  function form(config) {
    captures = {};
    for (const el of panel.querySelectorAll('[data-value]')) {
      const p = config?.points?.[el.dataset.value];
      el.textContent = p ? xyz(p) : 'Not captured';
    }
    $('clean-passes').value = config?.passes ?? 2;
    $('clean-wipe').value = config?.wipe_mm_s ?? 5;
    $('clean-travel').value = config?.travel_mm_s ?? 15;
    $('clean-temp').value = config?.temperature_c ?? '';
    $('clean-reference').checked = false;
    sample = null;
    $('cleaning-position').textContent = 'No position sample';
    invalidate();
  }
  async function refresh(reset=false) {
    state = await api();
    if (reset) form(state.config);
    render();
  }
  function plot(moves) {
    const svg = $('clean-plot'), ns = 'http://www.w3.org/2000/svg';
    svg.replaceChildren();
    const xs = moves.map(m => m.point.x), ys = moves.map(m => m.point.y);
    const minX = Math.min(...xs), minY = Math.min(...ys);
    const scale = Math.min(300/Math.max(1,Math.max(...xs)-minX), 125/Math.max(1,Math.max(...ys)-minY));
    const pos = p => [25+(p.x-minX)*scale, 150-(p.y-minY)*scale];
    function node(tag, attrs, text) {
      const e = document.createElementNS(ns,tag);
      Object.entries(attrs).forEach(([k,v]) => e.setAttribute(k,String(v)));
      if (text) e.textContent=text;
      svg.append(e);
    }
    const colors = {lift:'#b3a1ff', approach:'#5ed7e9', align:'#5ed7e9', contact:'#ffbf61', wipe:'#ffbf61', exit:'#5ed7e9'};
    moves.forEach((m,i) => {
      const [x,y] = pos(m.point);
      if (i) {
        const [a,b] = pos(moves[i-1].point);
        node('line',{x1:a,y1:b,x2:x,y2:y,stroke:colors[m.kind] || '#fff','stroke-width':2});
      }
      node('circle',{cx:x,cy:y,r:2,fill:colors[m.kind] || '#fff'});
    });
    const zs = moves.map(m => m.point.z);
    node('text',{x:12,y:16,fill:'#dbeaf3','font-size':11},
      'XY top view · amber = wipe · Z '+Math.min(...zs).toFixed(2)+'–'+Math.max(...zs).toFixed(2)+' mm');
  }
  async function act(action, point) {
    if (busy) return;
    busy = true; render(); message('Working…');
    try {
      if (point || action === 'position') {
        const p = await api('/position','POST');
        sample = p.sample;
        $('cleaning-position').textContent = xyz(p.coords)+' · '+new Date(p.observed_at).toLocaleTimeString()+' · reference unverified';
        invalidate();
        if (point) {
          captures[point] = p.sample;
          panel.querySelector('[data-value="'+point+'"]').textContent = xyz(p.coords)+' · unsaved';
        }
        message(point ? 'Waypoint captured. Save to retain it.' : 'Position read from firmware.');
      } else if (action === 'reload') {
        await refresh(true); message('Calibration reloaded.');
      } else if (action === 'modes') {
        await api('/modes','POST',{extrusion_mode:$('clean-extrusion-mode').value,
          reference_confirmed:$('clean-reference').checked,confirmation:$('clean-mode-confirm').value});
        $('clean-mode-confirm').value = ''; invalidate();
        message('Modes acknowledged. Read a fresh position before previewing.');
      } else if (action === 'save') {
        const temp = $('clean-temp').value;
        const result = await api('/config','PUT',{
          version:state.version, captures, passes:Number($('clean-passes').value),
          wipe_mm_s:Number($('clean-wipe').value), travel_mm_s:Number($('clean-travel').value),
          temperature_c:temp === '' ? null : Number(temp), reference_confirmed:$('clean-reference').checked
        });
        state.version = result.version; state.config = result.config;
        captures = {};
        for (const el of panel.querySelectorAll('[data-value]')) el.textContent = xyz(result.config.points[el.dataset.value]);
        $('clean-reference').checked = false;
        invalidate(); message('Saved calibration v'+result.version+'. Clearance must be qualified again.');
      } else if (action === 'preview') {
        const result = await api('/preview','POST',{version:state.version,sample,clearance:$('clean-mode').value === 'clearance'});
        preview = result.token; $('clean-gcode').textContent = result.gcode.join('\n'); plot(result.moves);
        $('clean-clear').checked = false; $('clean-idle').checked = false; $('clean-confirm').value = '';
        message('Review the trajectory and G-code. Preview expires after 60 seconds.');
      } else if (action === 'start') {
        await api('/start','POST',{version:state.version,preview_token:preview,clearance:$('clean-mode').value === 'clearance',
          reference_confirmed:$('clean-reference').checked,clearance_confirmed:$('clean-clear').checked,
          idle_confirmed:$('clean-idle').checked,
          confirmation:$('clean-confirm').value});
        invalidate(); $('clean-observed').checked = false; $('clean-reference').checked = false;
        await refresh(); message('Action requested. Watch the printer.');
      } else if (action === 'cancel') {
        await api('/cancel','POST'); await refresh(); message('Cancellation requested; stops after current move.');
      } else if (action === 'approve') {
        await api('/confirm-clearance','POST',{run_id:state.run.id,physically_observed:$('clean-observed').checked});
        $('clean-observed').checked = false; await refresh(); message('Clearance test confirmed for this calibration and reference.');
      } else if (action === 'qualify') {
        await api('/confirm-wipe','POST',{run_id:state.run.id,physically_observed:$('clean-observed').checked});
        $('clean-observed').checked = false; await refresh(); message('Observed wipe qualified for this version.');
      } else if (action === 'export') {
        const result = await api('/preflight?extrusion_mode=M82');
        $('clean-gcode').textContent = result.preconditions+'\nVersion '+result.version+' · '+result.config_sha256+
          '\nAssumes G90 / M82\n'+result.gcode.join('\n');
        message('Review only. No OrcaSlicer profile was changed.');
      }
    } catch (e) { message(e.message); }
    finally { busy = false; render(); }
  }
  const dialog = $('clean-action-dialog');
  buttons.forEach(b => b.addEventListener('click',() => {
    if (b.dataset.clean !== 'start') return act(b.dataset.clean);
    $('clean-action-description').textContent = $('clean-mode').value === 'clearance'
      ? 'Run the reviewed slow clearance traversal above the brush? Observe the printer throughout.'
      : 'Run the reviewed brush contact wipe? Observe the printer throughout.';
    dialog.showModal();
  }));
  $('clean-action-close').addEventListener('click',() => dialog.close());
  $('clean-action-approve').addEventListener('click',() => {
    dialog.close();
    if (!busy && !buttons.find(b => b.dataset.clean === 'start').disabled) act('start');
  });
  points.forEach(b => b.addEventListener('click',() => act('',b.dataset.point)));
  for (const id of ['clean-passes','clean-wipe','clean-travel','clean-temp','clean-mode'])
    $(id).addEventListener('change',invalidate);
  for (const id of ['clean-reference','clean-clear','clean-idle','clean-confirm','clean-observed','clean-mode-confirm'])
    $(id).addEventListener('input',render);
  panel.addEventListener('toggle',async () => {
    clearInterval(timer); timer = null;
    if (!panel.open) return;
    try { await refresh(true); } catch (e) { message(e.message); }
    if (panel.open) timer = setInterval(() => { if (!busy) refresh().catch(e => message(e.message)); },5000);
  });
  render();
}
