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
  el('changes').textContent = p.changes.join(' · ');
  el('checks').textContent = 'Backup verified · Rollback retained · Candidate verified · USB ' +
    p.printer.state + ' at preparation. Active jobs block deployment.';
  el('status').textContent = p.status === 'ready' ? 'Ready for your approval' : p.status;
  el('events').textContent = p.events.join('\n');
  const enabled = ['ready', 'deferred'].includes(p.status);
  el('approve').disabled = !enabled;
  el('defer').disabled = !enabled;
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
    el('defer').disabled = true;
  }
}
async function action(kind) {
  if (!plan) return;
  el('approve').disabled = true;
  el('defer').disabled = true;
  try {
    const r = await fetch('/api/' + kind, {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({candidate: plan.candidate, nonce: plan.nonce})});
    if (!r.ok) throw Error();
    if (kind === 'approve') followingDeployment = true;
    render(await r.json());
    if (kind === 'defer') closeSoon('Deferred · returning to Observatory');
  } catch { await refresh(); }
}
el('close').onclick = closeView;
el('approve').onclick = () => action('approve');
el('defer').onclick = () => action('defer');
refresh();
setInterval(refresh, 2000);
