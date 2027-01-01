let plan, followingDeployment = false, closing = false;
const el = id => document.getElementById(id);
function closeView() {
  if (window.parent !== window) {
    window.parent.postMessage({type: 'neptune-update-close'}, 'http://localhost:8000');
  } else {
    location.replace('http://localhost:8000/hmi');
  }
}
function closeSoon(message) {
  if (closing) return;
  closing = true;
  el('status').textContent = message;
  setTimeout(closeView, 3000);
}
function render(p) {
  plan = p;
  el('current').textContent = p.status === 'deployed'
    ? p.candidate_version + ' · ' + p.candidate
    : p.current_version + ' · ' + p.current_revision;
  el('candidate').textContent = p.candidate_version + ' · ' + p.candidate;
  if (p.status !== 'deployed' && p.current_source_match) {
    el('current').textContent += ' (source matches ' + p.current_source_match.slice(0,12) + ')';
  }
  el('changes').textContent = (p.changes || ['Change summary not recorded']).join(' · ');
  const checks=el('checks');checks.replaceChildren();
  for (const check of p.qualification || [{name:'Preparation evidence',result:'Not recorded'}]) {
    const row=document.createElement('div');row.textContent=check.name+' · '+check.result;checks.append(row);
  }
  el('status').textContent = p.status === 'ready' ? 'Ready for your approval · '+(p.target||'Observatory') : p.status;
  el('events').textContent = p.events.join('\n');
  const enabled = ['ready', 'deferred'].includes(p.status);
  el('approve').disabled = !enabled || p.approval_available !== true;
  el('reject').disabled = !enabled;
  if (p.status === 'deploying') followingDeployment = true;
  if (p.status === 'deployed') {
    el('status').textContent = 'Deployment verified';
    if (followingDeployment) closeSoon('Deployment verified · returning to Observatory');
  }
}
async function refresh() {
  if (closing) return;
  try {
    const r = await fetch('/api/state');
    if (!r.ok) throw Error();
    render(await r.json());
  } catch {
    el('status').textContent = 'Authenticated update service unavailable';
    el('approve').disabled = true;
    el('reject').disabled = true;
  }
}
async function action(kind) {
  if (!plan) return;
  el('approve').disabled = true;
  el('reject').disabled = true;
  try {
    const r = await fetch('/api/' + kind, {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({candidate: plan.candidate, nonce: plan.nonce})});
    if (!r.ok) throw Error();
    if (kind === 'approve') followingDeployment = true;
    render(await r.json());
    if (kind === 'reject') closeSoon('Candidate rejected · returning to Observatory');
  } catch { el('status').textContent='Action not confirmed · checking deployment state';await refresh(); }
}
el('close').onclick = closeView;
el('approve').onclick = () => action('approve');
el('reject').onclick = () => action('reject');
refresh();
setInterval(refresh, 2000);
