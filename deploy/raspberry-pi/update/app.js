let plan;
const el=id=>document.getElementById(id);
function render(p){
 plan=p;el('current').textContent=p.current_version+' · '+p.current_revision;
 el('candidate').textContent=p.candidate_version+' · '+p.candidate;
 if(p.current_source_match)el('current').textContent+=' (source matches '+p.current_source_match.slice(0,12)+')';
 el('changes').textContent=p.changes.join(' · ');
 el('checks').textContent='Backup verified · Rollback retained · Candidate verified · USB '+p.printer.state+' at preparation. Active jobs block deployment.';
 el('status').textContent=p.status==='ready'?'Ready for your approval':p.status;
 el('events').textContent=p.events.join('\n');
 const enabled=['ready','deferred'].includes(p.status);
 el('approve').disabled=!enabled;el('defer').disabled=!enabled;
}
async function refresh(){
 try{const r=await fetch('/api/state');if(!r.ok)throw Error();render(await r.json());}
 catch{el('status').textContent='Authenticated update service unavailable';el('approve').disabled=true;el('defer').disabled=true;}
}
async function action(kind){
 if(!plan)return;
 el('approve').disabled=true;el('defer').disabled=true;
 try{const r=await fetch('/api/'+kind,{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({candidate:plan.candidate,nonce:plan.nonce})});
  if(!r.ok)throw Error();render(await r.json());
 }catch{await refresh();}
}
el('approve').onclick=()=>action('approve');el('defer').onclick=()=>action('defer');
refresh();setInterval(refresh,4000);
