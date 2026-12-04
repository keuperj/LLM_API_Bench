'use strict';
const $ = id => document.getElementById(id);
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const stamp = s => new Date(s).toLocaleString();
const fmt = n => n == null ? '—' : n.toLocaleString(undefined,{maximumFractionDigits:2});
const descriptions = ['A conversational planning request','Read a dispatch and reason about its figures','Implement a function and write tests','Plan → implement → review with shared context'];
let state, editing, timer, selected = new Set(), workloads = new Set(), runFilter = '', submitting = false;
let logRequest = 0;
let trackedRun = null;
const activeRun=r=>['Running','Scheduled','Stopping'].includes(r.status);
const sizes = new Set(['Short']);
const sizeOrder = ['Short','Medium','Long'];
function estimatedCalls(cases, count){
  return [...cases].reduce((n,c)=>n+(c==='Chat'?1:count*(c==='Multi-Agent Coding'?3:1)),0);
}
// Only qualify series labels when multiple context sizes need distinguishing.
function chartSeries(rows, cases){
  if(!rows.some(r=>r.contextSize && r.contextSize!=='Short'))return {rows,cases};
  const series=[];
  for(const c of cases)for(const size of sizeOrder){
    if(rows.some(r=>r.case===c && (r.contextSize||'Short')===size))series.push(`${c} · ${size}`);
  }
  return {cases:series,rows:rows.map(r=>({...r,case:`${r.case} · ${r.contextSize||'Short'}`}))};
}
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
  const needsSize=[...workloads].some(c=>c!=='Chat');
  $('contextSizes').disabled=!needsSize;
  const n = selected.size * estimatedCalls(workloads,sizes.size) * Number($('repeats').value);
  $('cost').textContent = `Up to ${n} API call${n===1?'':'s'} · Provider charges may apply.`;
  const active=state.runs.find(activeRun);
  const stopping=active?.status==='Stopping';
  $('run').textContent=stopping?'Stopping…':active&&!active.batch?'Stop benchmark':'Run benchmark →';
  $('schedule').textContent=stopping&&active.batch?'Stopping…':active?.batch?'Stop schedule':'Schedule Benchmark';
  if(active){
    $('run').disabled=submitting||stopping||!!active.batch;
    $('schedule').disabled=submitting||stopping||!active.batch;
  }else{
    $('run').disabled=submitting||!n||(needsSize&&!sizes.size)||!$('repeats').validity.valid;
    $('schedule').disabled=$('run').disabled||!$('hours').validity.valid;
  }
}
function updateSetupProgress(){
  const run=state.runs.find(activeRun) || state.runs.find(r=>r.id===trackedRun);
  $('setupProgress').hidden=!run;
  if(!run)return;
  trackedRun=run.id;
  if(run.batch){
    const slots=state.runs.filter(r=>r.batch===run.batch).sort((a,b)=>a.position-b.position);
    const current=slots.find(activeRun),ids=new Set(slots.map(r=>r.id));
    const total=slots.reduce((n,r)=>n+r.total,0), done=state.results.filter(r=>ids.has(r.run)).length;
    $('setupBar').max=total;$('setupBar').value=done;
    const phase=current?(current.status==='Scheduled'?`Waiting · next start ${stamp(current.planned)}`:`${current.status} #${current.id}`):'Schedule finished';
    const completed=slots.filter(r=>!activeRun(r)).length;
    const issues=slots.filter(r=>!activeRun(r)&&r.status!=='Complete').map(r=>`#${r.id}: ${r.status}`);
    const text=`${phase} · ${completed}/${slots.length} repetitions finished · ${done}/${total} workloads · window ends ${stamp(slots[0].deadline)}${issues.length?' · '+issues.join(', '):''}`;
    if($('setupStatus').textContent!==text)$('setupStatus').textContent=text;
    return;
  }
  const done=state.results.filter(r=>r.run===run.id).length;
  $('setupBar').max=run.total;
  $('setupBar').value=done;
  const text=`Run #${run.id} · ${run.status} · ${done}/${run.total} model workloads finished (${Math.floor(100*done/run.total)}%)`;
  if($('setupStatus').textContent!==text)$('setupStatus').textContent=text;
}
function endpointActions(m){
  const icons=[['edit','Edit','M3 21l5-1 13-13-4-4L4 16z M14 6l4 4'],['clone','Clone','M8 8h13v13H8z M5 16H3V3h13v2'],['remove','Delete','M3 6h18 M9 6V3h6v3 M6 6l1 15h10l1-15 M10 10v7 M14 10v7']];
  return icons.map(([action,label,path])=>`<button type="button" data-${action}="${m.id}" title="${label} endpoint" aria-label="${label} ${esc(modelLabel(m))}"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="${path}"/></svg></button>`).join('');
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
  $('models').innerHTML=state.models.map(m=>`<div class="row"><label><input type="checkbox" data-model="${m.id}" ${selected.has(m.id)?'checked':''}><span>${esc(modelLabel(m))}<small class="sub">${esc(m.name)} · ${esc(m.url)}</small></span></label>${endpointActions(m)}</div>`).join('') || '<div class="empty">No model endpoints yet.<br>Add your first model to start benchmarking.</div>';
  $('cases').innerHTML=state.cases.map((c,i)=>`<label class="scenario"><input type="checkbox" data-case="${esc(c)}" ${workloads.has(c)?'checked':''}><span>${esc(c)}<b class="sub">${descriptions[i]}</b></span></label>`).join('');
  $('runFilter').innerHTML='<option value="">All benchmark times</option>'+state.runs.map(r=>`<option value="${r.id}">#${r.id} · ${stamp(r.started)} · ${esc(r.status)}</option>`).join('');
  $('runFilter').value=runFilter;
  const previousLogRun=$('logRun').value;
  $('logRun').innerHTML=state.runs.map(r=>`<option value="${r.id}">#${r.id} · ${stamp(r.started)} · ${esc(r.status)}</option>`).join('');
  if(state.runs.some(r=>r.id===+previousLogRun))$('logRun').value=previousLogRun;
  if(!$('logs').hidden)loadLog();
  const previousModel=$('historyModel').value;
  const models=new Map(state.results.map(r=>[modelKey(r),r]));
  $('historyModel').innerHTML=[...models].map(([key,r])=>`<option value="${esc(key)}">${esc(modelLabel(r))}</option>`).join('');
  if(models.has(previousModel))$('historyModel').value=previousModel;
  updateCost(); updateSetupProgress(); plot();
  if(state.runs.some(activeRun)) timer=setTimeout(()=>refresh().catch(showError),state.runs.some(r=>r.status==='Running')?1100:5000);
}
function plot(){
  const rows=state.results.filter(r=>!runFilter || r.run===+runFilter);
  $('modelSummary').innerHTML=modelSummary(rows);
  renderComparison(rows);
  $('pdfReport').disabled=!state.results.length;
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
  $('table').innerHTML=runs.length?'<table><thead><tr><th>STARTED (LOCAL)</th><th>MODEL / CASE</th><th>TTFT (ms)</th><th>TOK/S</th><th>REQ/MIN</th><th>CALLS OK</th></tr></thead>'+runs.map(r=>`<tbody><tr><th colspan="5" scope="rowgroup">Run #${r.id} · ${stamp(r.started)} · ${esc(r.status)}</th><td><button data-delete-run="${r.id}" aria-label="Delete run #${r.id}" ${r.status==='Running'?'disabled':''}>Delete run</button></td></tr>`+(grouped.get(r.id)||[]).map(row=>`<tr><td>${stamp(row.started)}</td><td title="${esc(row.url)}">${esc(modelLabel(row))}<br>${esc(row.case)} · ${esc(row.contextSize||'Short')}${row.initialChars?`<br>${fmt(row.initialChars)} input chars (first prompt)`:''}</td><td>${fmt(row.ttft)}</td><td>${fmt(row.tps)}</td><td>${fmt(row.rpm)}</td><td>${row.ok}/${row.attempts}<br>${esc([...new Set(row.errors)].join('; '))}</td></tr>`).join('')+'</tbody>').join('')+'</table>':'No saved runs.';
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
const colors=['#bcf48c','#83bfff','#ffbc86','#df9df2','#f8df76','#75ddd4','#ff989b','#a2a3ff','#e1b99c','#c3ced1'];
const modelLabel=r=>r.benchmarkId??r.name;
const modelKey=r=>r.benchmarkId??JSON.stringify([r.name,r.url]);

function stats(values){
  const n=values.length;
  if(!n)return {n,mean:null,sd:null};
  const mean=values.reduce((sum,v)=>sum+v,0)/n;
  const sd=n>1?Math.sqrt(values.reduce((sum,v)=>sum+(v-mean)**2,0)/(n-1)):null;
  return {n,mean,sd};
}
function modelSummary(rows){
  if(!rows.length)return '';
  const groups=new Map();
  for(const row of rows){
    const key=modelKey(row);
    if(!groups.has(key))groups.set(key,{name:modelLabel(row),url:row.url,values:{}});
    const values=groups.get(key).values;
    for(const metric of Object.keys(metricNames)){
      if(!values[metric])values[metric]={sum:0,n:0};
      if(Number.isFinite(row[metric])){values[metric].sum+=row[metric];values[metric].n++;}
    }
  }
  const models=[...groups.values()].sort((a,b)=>a.name.localeCompare(b.name)||a.url.localeCompare(b.url));
  const panels=Object.entries(metricNames).map(([metric,title])=>{
    const ranked=models.map((m,i)=>{
      const {sum,n}=m.values[metric];
      return {m,i,n,mean:n?sum/n:null};
    }).sort((a,b)=>{
      if(!a.n||!b.n)return Number(!a.n)-Number(!b.n);
      return metric==='ttft'?a.mean-b.mean:b.mean-a.mean;
    });
    const max=ranked.reduce((peak,{mean})=>Math.max(peak,mean??0),0);
    const bars=ranked.map(({m,i,n,mean})=>{
      return `<div class="summary-column" title="${esc(m.name)} · ${title}: ${fmt(mean)} (n=${n})"><div class="summary-track"><b style="height:${max?100*(mean??0)/max:0}%;background:${colors[i%colors.length]}"></b></div><span class="summary-axis-name">${esc(m.name)}</span><strong>${fmt(mean)}</strong><span>n=${n}</span></div>`;
    }).join('');
    return `<section><h4>${title}</h4><p class="hint">Best first · ${metric==='ttft'?'Lower':'Higher'} is better · ${max?'Scale: 0 – '+fmt(max):'Baseline: 0'}</p><div class="summary-columns">${bars}</div></section>`;
  }).join('');
  return `<section class="chart-card"><h3>Model summary</h3><p class="hint">One mean per model and metric across all workload and context-size measurements in the selected runs. Each metric has its own scale; n counts available measurements.</p><div class="summary-panels">${panels}</div></section>`;
}
const compared=new Set();
function renderComparison(rows){
  const options=[...new Map(rows.map(r=>[modelKey(r),r]))].sort(([a],[b])=>a.localeCompare(b));
  const label=r=>r.benchmarkId??`${r.name} · ${r.url}`;
  const choices=options.map(([key,r])=>`<label><input type="checkbox" value="${esc(key)}" ${compared.has(key)?'checked':''}> ${esc(label(r))}</label>`).join('');
  const chooser=$('compareChoices');
  if(chooser.dataset.markup!==choices){chooser.innerHTML=choices;chooser.dataset.markup=choices;}
  updateCombinedPlots(rows);
}
$('compareChoices').onchange=e=>{
  const {value,checked}=e.target;
  if(checked)compared.add(value);else compared.delete(value);
  // The browser has already updated the checkbox; keep its keyboard focus.
  const rows=state.results.filter(r=>!runFilter||r.run===+runFilter);
  updateCombinedPlots(rows);
};
function updateCombinedPlots(rows){
  const selectedRows=rows.filter(r=>compared.has(modelKey(r)));
  $('combinedPlots').innerHTML=new Set(rows.map(modelKey)).size<2?'<p class="hint">This run filter contains results for fewer than two models. Try All benchmark times.</p>':
    new Set(selectedRows.map(modelKey)).size<2?'<p class="hint">Choose at least two models to display the plots.</p>':combinedCharts(selectedRows,state.cases);
}
function runStats(rows,metric){
  const byRun=new Map();
  for(const row of rows){
    if(!Number.isFinite(row[metric]))continue;
    if(!byRun.has(row.run))byRun.set(row.run,[]);
    byRun.get(row.run).push(row[metric]);
  }
  return stats([...byRun.values()].map(values=>stats(values).mean));
}
function combinedCharts(rows,cases){
  ({rows,cases}=chartSeries(rows,cases));
  const models=new Map();
  for(const row of rows){
    const key=modelKey(row);
    if(!models.has(key))models.set(key,{label:row.benchmarkId??`${row.name} · ${row.url}`,groups:new Map()});
    const groups=models.get(key).groups;
    if(!groups.has(row.case))groups.set(row.case,[]);
    groups.get(row.case).push(row);
  }
  const ordered=[...models.values()].sort((a,b)=>a.label.localeCompare(b.label));
  return Object.entries(metricNames).map(([metric,title])=>{
    let max=0;
    const groups=cases.filter(c=>ordered.some(m=>m.groups.has(c))).map(c=>({name:c,bars:ordered.map(m=>{
      const {mean,n}=runStats(m.groups.get(c)||[],metric);max=Math.max(max,mean??0);return {label:m.label,mean,n};
    })}));
    const chart=groups.map(g=>`<section class="combined-group"><h5>${esc(g.name)}</h5><div class="combined-bars">${g.bars.map(({label,mean,n},i)=>`<div class="summary-column"><div class="summary-track"><b style="height:${max?100*(mean??0)/max:0}%;background:${colors[i%colors.length]}"></b></div><span class="summary-axis-name">${esc(label)}</span><strong>${fmt(mean)}</strong><span>n=${n}</span></div>`).join('')}</div></section>`).join('');
    return `<section><h4>${title}</h4><p class="hint">${metric==='ttft'?'Lower':'Higher'} is better · Scale: 0 – ${fmt(max)} · Mean across runs (n) · — means no measurement</p><div class="combined-groups">${chart}</div></section>`;
  }).join('');
}
function comparisonCharts(rows,cases){
  ({rows,cases}=chartSeries(rows,cases));
  const groups=new Map();
  for(const row of rows){
    const key=modelKey(row);
    if(!groups.has(key))groups.set(key,{name:modelLabel(row),url:row.url,cases:new Map()});
    const workloads=groups.get(key).cases;
    if(!workloads.has(row.case))workloads.set(row.case,[]);
    workloads.get(row.case).push(row);
  }
  return Object.entries(metricNames).map(([metric,title])=>{
    let max=0;
    const models=[...groups.values()].map(g=>({group:g,values:cases.map(c=>{
      // Duplicate configurations with the same endpoint/ID still get one vote per run.
      const s=runStats(g.cases.get(c)||[],metric);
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
  $('historyPlot').innerHTML=historyMarkup(state.results.filter(r=>modelKey(r)===$('historyModel').value),state.cases,$('metric').value);
}
function historyMarkup(modelRows,workloads,metric){
  const {rows,cases}=chartSeries(modelRows.filter(r=>Number.isFinite(Date.parse(r.started)))
    .sort((a,b)=>Date.parse(a.started)-Date.parse(b.started)||a.id-b.id),workloads);
  if(!rows.some(r=>Number.isFinite(r[metric]))){
    return `<div class="empty">${metricNames[metric]}: No measurements for this model and metric.</div>`;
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
  cases.forEach((c,i)=>{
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
  const legend=cases.map((c,i)=>`<span><b style="background:${colors[i]}"></b>${esc(c)}</span>`).join('');
  return `<section class="chart-card"><h3>${metricNames[metric]}</h3><div class="legend">${legend}</div><div class="time-scroll"><svg class="timeline" viewBox="0 0 720 222" role="img" aria-label="${metricNames[metric]} by workload and benchmark time">${svg}</svg></div><p class="hint">Workload start time · local time</p></section>`;
}
function reportMarkup(snapshot,filter){
  const rows=snapshot.results.filter(r=>!filter||r.run===+filter);
  const histories=new Map();
  for(const row of snapshot.results){
    const key=modelKey(row);
    if(!histories.has(key))histories.set(key,[]);
    histories.get(key).push(row);
  }
  const history=[...histories.values()].map(group=>`<section class="report-history"><h2>Model history: ${esc(modelLabel(group[0]))}</h2><p>${esc(group[0].url)} · All saved runs</p>${Object.keys(metricNames).map(metric=>historyMarkup(group,snapshot.cases,metric)).join('')}</section>`).join('');
  return `<div class="report-brand"><img src="/logo.svg" width="64" height="64" alt="Llameros logo"><div>Llameros<h1>API Bench</h1></div></div><h2>Performance comparison</h2><p>Generated ${esc(stamp(Date.now()))} (local time) · ${filter?'Run #'+esc(filter):'All benchmark times'} · ${rows.length} workload measurements.</p>${rows.length?modelSummary(rows)+comparisonCharts(rows,snapshot.cases):'<p>No measurements in the selected run.</p>'}${history}`;
}
$('pdfReport').onclick=async()=>{
  const report=$('printReport');
  try{
    report.innerHTML=reportMarkup(state,runFilter);
    await report.querySelector('img').decode();
    window.print();
  }catch(err){showError(err);}
};
function showError(e){$('notice').textContent=e.message;}
function editor(m){
  resetProbe();$('searchTools').hidden=$('testModel').hidden=$('testHint').hidden=!!m;
  editing=m; $('form').reset(); $('formError').textContent='';
  $('formTitle').textContent=m?'Edit model':'Add model';
  $('name').value=m?.name||''; $('url').value=m?.url||'';
  $('benchmarkId').value=m?modelLabel(m):''; $('benchmarkId').readOnly=!!m;
  $('removeCertRow').hidden=!m?.hasCert; $('certFile').disabled=false;
  $('retainRow').hidden=!m?.hasKey; $('retain').checked=!!m?.hasKey; $('key').disabled=$('retain').checked;
  $('modal').showModal();
}
$('retain').onchange=()=>{$('key').disabled=$('retain').checked;};
$('removeCert').onchange=()=>{$('certFile').disabled=$('removeCert').checked;};
$('add').onclick=()=>editor(null); $('cancel').onclick=()=>$('modal').close();
$('modal').onclose=()=>{$('key').value='';};
async function draftModel(){
    const file=$('certFile').files[0], remove=$('removeCert').checked;
    if(!remove && file && (!file.size || file.size>65536))throw Error('Choose a nonempty PEM file up to 64 KiB.');
    const model={id:editing?.id,benchmarkId:$('benchmarkId').value,name:$('name').value,url:$('url').value,key:$('key').value,keepKey:$('retain').checked};
    if(remove)model.trustedCert='';else if(file)model.trustedCert=await file.text();
    return model;
}
function bindProbe({modal,name,url,search,test,list,row,status,error,draft}){
  let version=0;
  function reset(clearList=true){
    ++version;$(status).textContent=$(error).textContent='';$(test).disabled=$(search).disabled=false;
    if(clearList){$(list).replaceChildren();$(row).hidden=true;}
  }
  async function run(discover){
    if((url&&!$(url).reportValidity())||(!discover&&!$(name).reportValidity()))return;
    reset(discover);const request=version;
    $(test).disabled=$(search).disabled=true;
    $(status).textContent=discover?'Searching for models…':'Testing streaming response…';
    try{
      const result=await api('models/'+(discover?'search':'test'),await draft());
      if(request!==version||!$(modal).open)return;
      if(url)$(url).value=result.url;
      if(discover){
        $(list).add(new Option('Choose a model…',''));
        for(const id of result.models)$(list).add(new Option(id,id));
        $(row).hidden=!result.models.length;
        $(status).textContent=result.models.length?'Select an available model or type its name below.':'No models returned. You can still enter a name manually.';
      }else $(status).textContent='Test passed: the model returned a streaming response.';
    }catch(err){if(request===version){$(status).textContent='';$(error).textContent=err.message;}}
    finally{if(request===version)$(test).disabled=$(search).disabled=false;}
  }
  $(list).onchange=e=>{if(e.target.value)$(name).value=e.target.value;};
  $(search).onclick=()=>run(true);$(test).onclick=()=>run(false);
  return reset;
}
const resetProbe=bindProbe({modal:'modal',name:'name',url:'url',search:'searchModels',test:'testModel',list:'availableModels',row:'availableRow',status:'probeStatus',error:'formError',draft:draftModel});
const resetCloneProbe=bindProbe({modal:'cloneModal',name:'cloneName',search:'cloneSearch',test:'cloneTest',list:'cloneAvailable',row:'cloneAvailableRow',status:'cloneStatus',error:'cloneError',draft:()=>({source:+$('cloneForm').dataset.source,name:$('cloneName').value})});
$('form').oninput=e=>resetProbe(['url','key','certFile'].includes(e.target.id));
$('cloneForm').oninput=()=>resetCloneProbe(false);
$('form').onsubmit=async e=>{
  e.preventDefault();
  try{
    await api('models',await draftModel());
    $('modal').close(); await refresh();
  }catch(err){$('formError').textContent=err.message;}
};
$('cloneCancel').onclick=()=>$('cloneModal').close();
$('cloneForm').onsubmit=async e=>{
  e.preventDefault();
  try{
    await api('models/clone',{source:+$('cloneForm').dataset.source,benchmarkId:$('cloneId').value,name:$('cloneName').value});
    $('cloneModal').close();await refresh();
  }catch(err){$('cloneError').textContent=err.message;}
};
$('models').onclick=async e=>{
  const d=e.target.closest('button')?.dataset;
  if(!d)return;
  if(d.clone){
    const m=state.models.find(m=>m.id===+d.clone);
    $('cloneForm').reset();$('cloneForm').dataset.source=m.id;resetCloneProbe();
    $('cloneSource').textContent=`Copy the URL, saved certificate and API key from ${modelLabel(m)}. The original endpoint will not change.`;
    $('cloneModal').showModal();
  }
  if(d.edit) editor(state.models.find(m=>m.id===+d.edit));
  if(d.remove && confirm('Remove this endpoint? Historical results will be kept.')){
    try{await api('remove',{id:+d.remove});await refresh();}catch(err){showError(err);}
  }
};
function toggle(set,key,checked){if(checked)set.add(key);else set.delete(key);updateCost();}
$('models').onchange=e=>toggle(selected,+e.target.dataset.model,e.target.checked);
$('cases').onchange=e=>toggle(workloads,e.target.dataset.case,e.target.checked);
$('contextSizes').onchange=e=>toggle(sizes,e.target.value,e.target.checked);
$('repeats').oninput=updateCost;
$('hours').oninput=updateCost;
$('runFilter').onchange=e=>{runFilter=e.target.value;plot();};
$('historyModel').onchange=historyChart;
$('metric').onchange=historyChart;
async function startBenchmark(scheduled){
  submitting=true; updateCost(); $('notice').textContent='';
  try{
    const r=await api('runs',{models:[...selected],cases:[...workloads],contextSizes:[...sizes],repeats:+$('repeats').value,...(scheduled?{hours:+$('hours').value}:{})});
    trackedRun=r.id;runFilter='';await refresh();$('logRun').value=String(r.id);
  }catch(err){showError(err);}finally{submitting=false;updateCost();}
}
async function benchmarkAction(scheduled){
  const active=state?.runs.find(activeRun);
  if(!active)return startBenchmark(scheduled);
  if(submitting||active.status==='Stopping'||!!active.batch!==scheduled)return;
  if(!confirm(active.batch?'Stop this schedule and skip all remaining repetitions? Completed results will be kept.':`Stop benchmark #${active.id}? Completed results will be kept.`))return;
  submitting=true;updateCost();
  try{
    await api('runs/stop',{id:active.id,started:active.started,batch:active.batch});
    trackedRun=active.id;await refresh();
  }catch(err){showError(err);}finally{submitting=false;updateCost();}
}
$('run').onclick=()=>benchmarkAction(false);
$('schedule').onclick=()=>benchmarkAction(true);
refresh().catch(showError);