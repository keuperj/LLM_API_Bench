'use strict';
const $ = id => document.getElementById(id);
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const stamp = s => new Date(s).toLocaleString();
const fmt = n => n == null ? '—' : n.toLocaleString(undefined,{maximumFractionDigits:2});
const descriptions = ['A conversational planning request','Read a dispatch and reason about its figures','Implement a function and write tests','Plan → implement → review with shared context'];
let state, editing, timer, selected = new Set(), workloads = new Set(), runFilter = '', caseFilter = '', submitting = false;
let logRequest = 0;
async function api(path, body) {
  const res = await fetch('/api/'+path, body ? {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)} : {});
  const data = await res.json();
  if (!res.ok) throw Error(data.error || 'Request failed');
  return data;
}
function tab(id) {
  for (const b of document.querySelectorAll('[data-tab]')) {
    $(b.dataset.tab).hidden = b.dataset.tab !== id;
    b.classList.toggle('active', b.dataset.tab === id);
  }
  if (id === 'logs') loadLog();
}
function troubleshooting(message){
  const code = message.match(/Provider HTTP (\d{3})\b/)?.[1];
  const hint = {'400':'Check the model ID and support for streaming, max_tokens and stream_options.',
    '401':'Check the saved API key.', '403':'Check key permissions and model access.',
    '404':'Check the full chat-completions URL and model ID.', '429':'Check quota and rate limits.'}[code];
  return hint ? ` ${hint}` : '';
}
async function loadLog(){
  const request = ++logRequest;
  const run = state?.runs.find(r=>r.id===+$('logRun').value);
  if (!run){$('logStatus').textContent='No benchmark runs yet.';$('logOutput').textContent='';return;}
  $('logStatus').textContent=`Run #${run.id} · ${run.status}`;
  try {
    const entries = await api(`logs/${run.id}`);
    if(request!==logRequest)return;
    const lines = entries.map(e=>`${stamp(e.at)}  ${e.level}  ${e.context}\n  ${e.message}${troubleshooting(e.message)}`);
    if(!entries.length){
      for(const row of state.results.filter(r=>r.run===run.id).reverse()){
        lines.push(`${stamp(row.started)}  ${row.name} · ${row.case}: ${row.ok}/${row.attempts} calls succeeded`);
        for(const msg of row.errors) lines.push(`  ERROR  ${msg}${troubleshooting(msg)}`);
      }
      if(lines.length) lines.unshift('Saved workload summaries only; request-level logging was not available.');
      else lines.push(run.status==='Running'?'Waiting for the first event…':'No diagnostic details were recorded for this run.');
    }
    $('logOutput').textContent=lines.join('\n');
  }catch(err){if(request===logRequest)$('logOutput').textContent=`Could not load log: ${err.message}`;}
}
$('logRun').onchange=()=>{$('logOutput').textContent='Loading…';loadLog();};
document.querySelectorAll('[data-tab]').forEach(b=>b.onclick=()=>tab(b.dataset.tab));
function updateCost(){
  const n = selected.size * [...workloads].reduce((a,c)=>a+(c==='Multi-Agent Coding'?3:1),0) * Number($('repeats').value);
  $('cost').textContent = `Up to ${n} API call${n===1?'':'s'} · Provider charges may apply.`;
  $('run').disabled = submitting || !n || !$('repeats').validity.valid || state.runs.some(r=>r.status==='Running');
}
async function refresh(){
  clearTimeout(timer);
  const next = await api('state');
  if (!state) workloads = new Set(next.cases);
  for(const m of next.models) if (!state?.models.some(x=>x.id===m.id)) selected.add(m.id);
  selected = new Set([...selected].filter(id=>next.models.some(m=>m.id===id)));
  state=next;
  $('inventory').textContent=state.models.length;
  $('archive').textContent=state.runs.length;
  $('models').innerHTML=state.models.map(m=>`<div class="row"><label><input type="checkbox" data-model="${m.id}" ${selected.has(m.id)?'checked':''}><span>${esc(m.name)}<small class="sub">${esc(m.url)}</small></span></label><button data-edit="${m.id}">Edit</button><button aria-label="Remove ${esc(m.name)}" data-remove="${m.id}">×</button></div>`).join('') || '<div class="empty">No model endpoints yet.<br>Add your first model to start benchmarking.</div>';
  $('cases').innerHTML=state.cases.map((c,i)=>`<label class="scenario"><input type="checkbox" data-case="${esc(c)}" ${workloads.has(c)?'checked':''}><span>${esc(c)}<b class="sub">${descriptions[i]}</b></span></label>`).join('');
  $('runFilter').innerHTML='<option value="">All benchmark times</option>'+state.runs.map(r=>`<option value="${r.id}">#${r.id} · ${stamp(r.started)} · ${esc(r.status)}</option>`).join('');
  $('runFilter').value=runFilter;
  const previousLogRun=$('logRun').value;
  $('logRun').innerHTML=state.runs.map(r=>`<option value="${r.id}">#${r.id} · ${stamp(r.started)} · ${esc(r.status)}</option>`).join('');
  if(previousLogRun)$('logRun').value=previousLogRun;
  if(!$('logs').hidden)loadLog();
  $('caseFilter').innerHTML='<option value="">All workloads</option>'+state.cases.map(c=>`<option>${esc(c)}</option>`).join('');
  $('caseFilter').value=caseFilter;
  updateCost(); plot();
  if(state.runs.some(r=>r.status==='Running')) timer=setTimeout(()=>refresh().catch(showError),1100);
}
function plot(){
  const rows=state.results.filter(r=>(!runFilter || r.run===+runFilter)&&(!caseFilter || r.case===caseFilter));
  const metric=$('metric').value, max=Math.max(0,...rows.map(r=>r[metric]||0));
  const run=state.runs.find(r=>r.id===+runFilter)||state.runs.find(r=>r.status==='Running');
  $('progress').textContent=run?`Run #${run.id} · ${run.status} · ${state.results.filter(r=>r.run===run.id).length}/${run.total} workload results · ${run.repeats} repetition(s)`:'';
  $('plot').innerHTML=rows.map(r=>`<div class="barrow"><span>#${r.run} · ${esc(r.name)}<b class="sub">${esc(r.case)}</b></span><div class="track"><div class="bar" style="width:${max?100*r[metric]/max:0}%"></div></div><b>${fmt(r[metric])}</b></div>`).join('')||'<div class="empty">No measurements for this selection yet.</div>';
  $('table').innerHTML=rows.length?'<table><thead><tr><th>STARTED (LOCAL)</th><th>MODEL / CASE</th><th>TTFT (ms)</th><th>TOK/S</th><th>REQ/MIN</th><th>CALLS OK</th></tr></thead><tbody>'+rows.map(r=>`<tr><td>#${r.run}<br>${stamp(r.started)}</td><td title="${esc(r.url)}">${esc(r.name)}<br>${esc(r.case)}</td><td>${fmt(r.ttft)}</td><td>${fmt(r.tps)}</td><td>${fmt(r.rpm)}</td><td>${r.ok}/${r.attempts}<br>${esc([...new Set(r.errors)].join('; '))}</td></tr>`).join('')+'</tbody></table>':'';
}
function showError(e){$('notice').textContent=e.message;}
function editor(m){
  editing=m; $('form').reset(); $('formError').textContent='';
  $('formTitle').textContent=m?'Edit model':'Add model';
  $('name').value=m?.name||''; $('url').value=m?.url||'';
  $('retainRow').hidden=!m?.hasKey; $('retain').checked=!!m?.hasKey; $('key').disabled=$('retain').checked;
  $('modal').showModal();
}
$('retain').onchange=()=>{$('key').disabled=$('retain').checked;};
$('add').onclick=()=>editor(null); $('cancel').onclick=()=>$('modal').close();
$('modal').onclose=()=>{$('key').value='';};
$('form').onsubmit=async e=>{
  e.preventDefault();
  try{
    await api('models',{id:editing?.id,name:$('name').value,url:$('url').value,key:$('key').value,keepKey:$('retain').checked});
    $('modal').close(); await refresh();
  }catch(err){$('formError').textContent=err.message;}
};
$('models').onclick=async e=>{
  const d=e.target.dataset;
  if(d.edit) editor(state.models.find(m=>m.id===+d.edit));
  if(d.remove && confirm('Remove this endpoint? Historical results will be kept.')){
    try{await api('remove',{id:+d.remove});await refresh();}catch(err){showError(err);}
  }
};
function toggle(set,key,checked){if(checked)set.add(key);else set.delete(key);updateCost();}
$('models').onchange=e=>toggle(selected,+e.target.dataset.model,e.target.checked);
$('cases').onchange=e=>toggle(workloads,e.target.dataset.case,e.target.checked);
$('repeats').oninput=updateCost;
$('runFilter').onchange=e=>{runFilter=e.target.value;plot();};
$('caseFilter').onchange=e=>{caseFilter=e.target.value;plot();};
$('metric').onchange=plot;
$('run').onclick=async()=>{
  submitting=true; updateCost(); $('notice').textContent='';
  try{
    const r=await api('runs',{models:[...selected],cases:[...workloads],repeats:+$('repeats').value});
    runFilter=String(r.id);caseFilter='';await refresh();$('logRun').value=runFilter;tab('results');
  }catch(err){showError(err);}finally{submitting=false;updateCost();}
};
refresh().catch(showError);