'use strict';
const $ = id => document.getElementById(id);
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const stamp = s => new Date(s).toLocaleString();
const fmt = n => n == null ? '—' : n.toLocaleString(undefined,{maximumFractionDigits:2});
const descriptions = ['A conversational planning request','Read a dispatch and reason about its figures','Implement a function and write tests','Plan → implement → review with shared context'];
let state, editing, timer, selected = new Set(), workloads = new Set(), runFilter = '', submitting = false;
let logRequest = 0;
let trackedRun = null;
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
  const hint = {'400':'Check model access and support for the requested token limit and streaming options.',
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
function updateSetupProgress(){
  const run=state.runs.find(r=>r.status==='Running') || state.runs.find(r=>r.id===trackedRun);
  $('setupProgress').hidden=!run;
  if(!run)return;
  trackedRun=run.id;
  const done=state.results.filter(r=>r.run===run.id).length;
  $('setupBar').max=run.total;
  $('setupBar').value=done;
  const text=`Run #${run.id} · ${run.status} · ${done}/${run.total} model workloads finished (${Math.floor(100*done/run.total)}%)`;
  if($('setupStatus').textContent!==text)$('setupStatus').textContent=text;
}
async function refresh(){
  clearTimeout(timer);
  const next = await api('state');
  if (!state) workloads = new Set(next.cases);
  for(const m of next.models) if (!state?.models.some(x=>x.id===m.id)) selected.add(m.id);
  selected = new Set([...selected].filter(id=>next.models.some(m=>m.id===id)));
  state=next;
  if(!state.runs.some(r=>r.id===+runFilter))runFilter='';
  $('inventory').textContent=state.models.length;
  $('archive').textContent=state.runs.length;
  $('models').innerHTML=state.models.map(m=>`<div class="row"><label><input type="checkbox" data-model="${m.id}" ${selected.has(m.id)?'checked':''}><span>${esc(m.name)}<small class="sub">${esc(m.url)}</small></span></label><button data-edit="${m.id}">Edit</button><button aria-label="Remove ${esc(m.name)}" data-remove="${m.id}">×</button></div>`).join('') || '<div class="empty">No model endpoints yet.<br>Add your first model to start benchmarking.</div>';
  $('cases').innerHTML=state.cases.map((c,i)=>`<label class="scenario"><input type="checkbox" data-case="${esc(c)}" ${workloads.has(c)?'checked':''}><span>${esc(c)}<b class="sub">${descriptions[i]}</b></span></label>`).join('');
  $('runFilter').innerHTML='<option value="">All benchmark times</option>'+state.runs.map(r=>`<option value="${r.id}">#${r.id} · ${stamp(r.started)} · ${esc(r.status)}</option>`).join('');
  $('runFilter').value=runFilter;
  const previousLogRun=$('logRun').value;
  $('logRun').innerHTML=state.runs.map(r=>`<option value="${r.id}">#${r.id} · ${stamp(r.started)} · ${esc(r.status)}</option>`).join('');
  if(state.runs.some(r=>r.id===+previousLogRun))$('logRun').value=previousLogRun;
  if(!$('logs').hidden)loadLog();
  const previousModel=$('historyModel').value;
  const models=new Map(state.results.map(r=>[modelKey(r),r]));
  $('historyModel').innerHTML=[...models].map(([key,r])=>`<option value="${esc(key)}">${esc(r.name)} · ${esc(r.url)}</option>`).join('');
  if(models.has(previousModel))$('historyModel').value=previousModel;
  updateCost(); updateSetupProgress(); plot();
  if(state.runs.some(r=>r.status==='Running')) timer=setTimeout(()=>refresh().catch(showError),1100);
}
function plot(){
  const rows=state.results.filter(r=>!runFilter || r.run===+runFilter);
  const run=state.runs.find(r=>r.id===+runFilter)||state.runs.find(r=>r.status==='Running');
  $('progress').textContent=run?`Run #${run.id} · ${run.status} · ${state.results.filter(r=>r.run===run.id).length}/${run.total} workload results · ${run.repeats} repetition(s)`:'';
  $('plot').innerHTML=rows.length?comparisonCharts(rows,state.cases):'<div class="empty">No measurements for this selection yet.</div>';
  historyChart();
  const grouped=new Map();
  for(const row of rows){
    if(!grouped.has(row.run))grouped.set(row.run,[]);
    grouped.get(row.run).push(row);
  }
  const runs=state.runs.filter(r=>!runFilter || r.id===+runFilter);
  $('table').innerHTML=runs.length?'<table><thead><tr><th>STARTED (LOCAL)</th><th>MODEL / CASE</th><th>TTFT (ms)</th><th>TOK/S</th><th>REQ/MIN</th><th>CALLS OK</th></tr></thead>'+runs.map(r=>`<tbody><tr><th colspan="5" scope="rowgroup">Run #${r.id} · ${stamp(r.started)} · ${esc(r.status)}</th><td><button data-delete-run="${r.id}" aria-label="Delete run #${r.id}" ${r.status==='Running'?'disabled':''}>Delete run</button></td></tr>`+(grouped.get(r.id)||[]).map(row=>`<tr><td>${stamp(row.started)}</td><td title="${esc(row.url)}">${esc(row.name)}<br>${esc(row.case)}</td><td>${fmt(row.ttft)}</td><td>${fmt(row.tps)}</td><td>${fmt(row.rpm)}</td><td>${row.ok}/${row.attempts}<br>${esc([...new Set(row.errors)].join('; '))}</td></tr>`).join('')+'</tbody>').join('')+'</table>':'No saved runs.';
}
$('table').onclick=async e=>{
  const button=e.target.closest('button[data-delete-run]');
  if(!button || button.disabled)return;
  const run=state.runs.find(r=>r.id===+button.dataset.deleteRun);
  if(!run || !confirm(`Permanently delete run #${run.id} (${stamp(run.started)}) and all its measurements and logs? This cannot be undone.`))return;
  button.disabled=true;
  try{
    await api('runs/delete',{id:run.id,started:run.started});
    if(trackedRun===run.id)trackedRun=null;
    await refresh();
    $('notice').textContent=`Deleted run #${run.id}.`;
  }catch(err){button.disabled=false;showError(err);}
};
const metricNames={ttft:'Time to first token (ms)',tps:'Output tokens / second',rpm:'Requests / minute'};
const colors=['#bcf48c','#83bfff','#ffbc86','#df9df2'];
const modelKey=r=>JSON.stringify([r.name,r.url]);

function stats(values){
  const n=values.length;
  if(!n)return {n,mean:null,sd:null};
  const mean=values.reduce((sum,v)=>sum+v,0)/n;
  const sd=n>1?Math.sqrt(values.reduce((sum,v)=>sum+(v-mean)**2,0)/(n-1)):null;
  return {n,mean,sd};
}
function comparisonCharts(rows,cases){
  const groups=new Map();
  for(const row of rows){
    const key=modelKey(row);
    if(!groups.has(key))groups.set(key,{name:row.name,url:row.url,cases:new Map()});
    const workloads=groups.get(key).cases;
    if(!workloads.has(row.case))workloads.set(row.case,[]);
    workloads.get(row.case).push(row);
  }
  return Object.entries(metricNames).map(([metric,title])=>{
    let max=0;
    const models=[...groups.values()].map(g=>({group:g,values:cases.map(c=>{
      // Duplicate configurations with the same endpoint/ID still get one vote per run.
      const byRun=new Map();
      for(const row of g.cases.get(c)||[]){
        if(!Number.isFinite(row[metric]))continue;
        if(!byRun.has(row.run))byRun.set(row.run,[]);
        byRun.get(row.run).push(row[metric]);
      }
      const s=stats([...byRun.values()].map(values=>stats(values).mean));
      if(s.n)max=Math.max(max,s.mean+(s.sd??0));
      return s;
    })}));
    const pct=v=>100*v/(max||1);
    const bars=models.map(({group,values})=>`<div class="chart-group"><strong>${esc(group.name)}</strong> <span class="sub">${esc(group.url)}</span>${values.map(({n,mean,sd},i)=>{
      const low=Math.max(0,mean-(sd??0));
      const whisker=sd===null?'':`<span class="whisker" style="left:${pct(low)}%;width:${pct(mean+sd-low)}%"></span>`;
      return `<div class="metric-row"><span>${esc(cases[i])}</span><div class="meter">${n?`<b style="width:${pct(mean)}%;background:${colors[i]}"></b>${whisker}`:''}</div><span class="reading">${n?`${fmt(mean)}${sd===null?'':` ± ${fmt(sd)}`} (n=${n})`:'—'}</span></div>`;
    }).join('')}</div>`).join('');
    return `<section class="chart-card"><h3>${title}</h3><p class="hint">${max?'Scale: 0 – '+fmt(max):'Baseline: 0'} · Mean ± SD (runs)</p>${bars}</section>`;
  }).join('');
}

function historyChart(){
  const target=$('historyPlot'), metric=$('metric').value;
  const rows=state.results.filter(r=>modelKey(r)===$('historyModel').value && Number.isFinite(Date.parse(r.started)))
    .sort((a,b)=>Date.parse(a.started)-Date.parse(b.started)||a.id-b.id);
  if(!rows.some(r=>Number.isFinite(r[metric]))){
    target.innerHTML='<div class="empty">No measurements for this model and metric.</div>';return;
  }
  const t0=Date.parse(rows[0].started),t1=Date.parse(rows[rows.length-1].started);
  const max=rows.reduce((m,r)=>Number.isFinite(r[metric])?Math.max(m,r[metric]):m,0)||1;
  const x=t=>t0===t1?385:75+620*(t-t0)/(t1-t0), y=v=>183-165*v/max;
  let svg='';
  for(let i=0;i<=4;i++){
    const value=max*i/4, py=y(value);
    svg+=`<path d="M75 ${py} H695" stroke="#354339"/><text x="65" y="${py+4}" text-anchor="end">${fmt(value)}</text>`;
  }
  const runOrder=[...new Set(rows.map(r=>r.run))];
  state.cases.forEach((c,i)=>{
    const series=rows.filter(r=>r.case===c), byRun=new Map();
    for(const r of series){if(!byRun.has(r.run))byRun.set(r.run,[]);byRun.get(r.run).push(r);}
    let path='',points='',move=true;
    for(const run of runOrder){
      if(!byRun.has(run)){move=true;continue;}
      for(const r of byRun.get(run)){
        if(!Number.isFinite(r[metric])){move=true;continue;}
        const px=x(Date.parse(r.started)),py=y(r[metric]);
        path+=`${move?'M':'L'}${px} ${py} `;move=false;
        points+=`<circle cx="${px}" cy="${py}" r="4" fill="${colors[i]}"><title>${esc(c)} · #${r.run} · ${esc(stamp(r.started))} · ${fmt(r[metric])}</title></circle>`;
      }
    }
    svg+=`<path d="${path}" fill="none" stroke="${colors[i]}" stroke-width="2"/>${points}`;
  });
  const ticks=t0===t1?[t0]:[t0,(t0+t1)/2,t1];
  for(const t of ticks)svg+=`<text x="${x(t)}" y="207" text-anchor="${t0!==t1&&t===t0?'start':t0!==t1&&t===t1?'end':'middle'}">${esc(stamp(t))}</text>`;
  const legend=state.cases.map((c,i)=>`<span><b style="background:${colors[i]}"></b>${esc(c)}</span>`).join('');
  target.innerHTML=`<section class="chart-card"><h3>${metricNames[metric]}</h3><div class="legend">${legend}</div><div class="time-scroll"><svg class="timeline" viewBox="0 0 720 222" role="img" aria-label="${metricNames[metric]} by workload and benchmark time">${svg}</svg></div><p class="hint">Workload start time · local time</p></section>`;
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
$('historyModel').onchange=historyChart;
$('metric').onchange=historyChart;
$('run').onclick=async()=>{
  submitting=true; updateCost(); $('notice').textContent='';
  try{
    const r=await api('runs',{models:[...selected],cases:[...workloads],repeats:+$('repeats').value});
    trackedRun=r.id;runFilter='';await refresh();$('logRun').value=String(r.id);
  }catch(err){showError(err);}finally{submitting=false;updateCost();}
};
refresh().catch(showError);