// Run with node test_charts.cjs; no browser packages or provider calls needed.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const elements = new Map();
function element(id) {
  if (!elements.has(id)) elements.set(id, {value:'', innerHTML:''});
  return elements.get(id);
}
const context = vm.createContext({document:{getElementById:element,querySelectorAll:()=>[]},fetch:()=>new Promise(()=>{})});
vm.runInContext(fs.readFileSync(path.join(__dirname,'static/app.js'),'utf8'),context);
const cases=['Chat','Text Comprehension','Coding','Multi-Agent Coding'];
const rows=[10,20,null,30].map((v,i)=>({name:'A',url:'https://a',case:i===2?'Coding':'Chat',run:i+1,id:i+1,started:`2026-01-0${i+1}T00:00:00Z`,ttft:v,tps:null,rpm:v??0}));
rows.push({...rows[0],url:'https://b',tps:8});
const charts=context.comparisonCharts(rows,cases);
const summary=context.modelSummary(rows);
const aliases=['Provider A','Provider B'].map(benchmarkId=>({...rows[0],benchmarkId}));
for(const markup of [context.modelSummary(aliases),context.comparisonCharts(aliases,cases),context.reportMarkup({results:aliases,cases},'')]){
  assert.ok(markup.includes('Provider A') && markup.includes('Provider B'));
}
assert.equal(context.modelSummary([]),'');
const ranked=context.modelSummary([
  {benchmarkId:'C',ttft:1,tps:null,rpm:6},
  {benchmarkId:'A',ttft:3,tps:10,rpm:null},
  {benchmarkId:'B',ttft:3,tps:0,rpm:0},
  {benchmarkId:'D',ttft:null,tps:5,rpm:10},
]);
assert.deepEqual(ranked.split('<h4>').slice(1).map(panel=>
  [...panel.matchAll(/class="summary-axis-name">([^<]+)/g)].map(match=>match[1])
),[['C','A','B','D'],['A','D','B','C'],['D','C','B','A']]);
assert.equal((summary.match(/class="summary-column"/g)||[]).length,6);
assert.equal((summary.match(/class="summary-axis-name">A<\/span>/g)||[]).length,6);
assert.doesNotMatch(summary,/https?:\/\/|class="legend|>M\d+ ·/);
assert.ok(summary.includes('Time to first token (ms): 20 (n=3)'));
assert.ok(summary.includes('Requests / minute: 15 (n=4)'));
assert.ok(summary.includes('Output tokens / second: — (n=0)'));
assert.ok(summary.includes('Output tokens / second: 8 (n=1)'));
assert.ok(context.modelSummary(rows.filter(r=>r.run===1)).includes('Time to first token (ms): 10 (n=1)'));
assert.equal((charts.match(/class="chart-card"/g)||[]).length,3);
assert.equal((charts.match(/class="chart-group"/g)||[]).length,6);
assert.ok(charts.includes('20 ± 10 (n=3)'));
assert.ok(charts.includes('0 (n=1)'));
context.fixture={results:rows.reverse(),cases};
vm.runInContext('state=fixture',context);
element('historyModel').value=JSON.stringify(['A','https://a']);
element('metric').value='ttft';
context.historyChart();
let html=element('historyPlot').innerHTML;
assert.equal((html.match(/<circle /g)||[]).length,3);
assert.match(html,/<path d="M[\d. ]+L[\d. ]+M[\d. ]+"/);
element('metric').value='tps';
context.historyChart();
assert.match(element('historyPlot').innerHTML,/No measurements/);
element('historyModel').value=JSON.stringify(['A','https://b']);
context.historyChart();
assert.equal((element('historyPlot').innerHTML.match(/<circle /g)||[]).length,1);
console.log('Chart checks passed.');
const comparisonRows=[
  {...rows[0],benchmarkId:'A',case:'Coding',run:1,ttft:10,tps:null,rpm:0},
  {...rows[0],benchmarkId:'A',case:'Coding',run:1,ttft:30,tps:null,rpm:0},
  {...rows[0],benchmarkId:'A',case:'Coding',run:2,ttft:60,tps:null,rpm:0},
  {...rows[0],benchmarkId:'B',case:'Coding',contextSize:'Medium',ttft:90,tps:17},
  {...rows[0],benchmarkId:'<C>',case:'Chat'},
];
element('compareChoices').dataset={};context.fixture.results=comparisonRows;
context.renderComparison(comparisonRows);
const choose=value=>element('compareChoices').onchange({target:{value,checked:true}});
choose('A');assert.match(element('combinedPlots').innerHTML,/at least two/);
choose('B');const combined=element('combinedPlots').innerHTML;
assert.equal((combined.match(/<h4>/g)||[]).length,3);
assert.match(combined,/Coding · Short/);assert.match(combined,/Coding · Medium/);
assert.match(combined,/<strong>40<\/strong><span>n=2/); // (mean(10,30) + 60) / 2
assert.match(combined,/<strong>0<\/strong><span>n=2/);assert.match(combined,/<strong>—<\/strong><span>n=0/);
assert.doesNotMatch(combined,/&lt;C&gt;/);choose('<C>');assert.match(element('combinedPlots').innerHTML,/&lt;C&gt;/);
context.renderComparison(comparisonRows.slice(0,1));assert.match(element('combinedPlots').innerHTML,/fewer than two/);
context.renderComparison(comparisonRows);assert.match(element('combinedPlots').innerHTML,/Coding · Medium/);
context.fixture.results=rows;
const report=context.reportMarkup({results:rows,cases},'2');
assert.match(report,/Llameros logo/);
assert.match(report,/<h1>API Bench<\/h1>/);
assert.match(report,/Run #2 · 1 workload measurements/);
assert.equal((report.match(/class="report-history"/g)||[]).length,2);
assert.equal((report.match(/class="timeline"/g)||[]).length,5); // one model lacks tokens/s
assert.match(report,/Output tokens \/ second: No measurements/);
assert.equal(context.estimatedCalls(cases,3),16);
assert.equal(context.estimatedCalls(['Chat'],2),1);
const mixed=[{...rows[0],case:'Coding',ttft:50},{...rows[0],case:'Coding',contextSize:'Medium',ttft:200}];
const separate=context.comparisonCharts(mixed,cases);
assert.ok(separate.includes('Coding · Short') && separate.includes('Coding · Medium'));
assert.ok(separate.includes('50 (n=1)') && separate.includes('200 (n=1)'));
context.fixture.results=mixed;
element('historyModel').value=JSON.stringify([mixed[0].name,mixed[0].url]);
element('metric').value='ttft';
context.historyChart();
assert.ok(element('historyPlot').innerHTML.includes('Coding · Medium'));
context.fixture.results=rows;

context.fixture.runs=[];
context.updateSetupProgress();
assert.equal(element('setupProgress').hidden,true);
const run={id:99,status:'Running',total:2};
context.fixture.runs.push(run);
context.updateSetupProgress();
assert.equal(element('setupProgress').hidden,false);
assert.equal(element('setupBar').max,2);
assert.equal(element('setupBar').value,0);
context.fixture.results.push({run:99});
context.updateSetupProgress();
assert.match(element('setupStatus').textContent,/1\/2 model workloads finished \(50%\)/);
run.status='Interrupted';
context.updateSetupProgress();
assert.match(element('setupStatus').textContent,/Interrupted.*50%/);
context.fixture.results.push({run:99});
for(const status of ['Complete','Completed with errors']){
  run.status=status;
  context.updateSetupProgress();
  assert.ok(element('setupStatus').textContent.includes(status));
  assert.equal(element('setupBar').value,2);
}
console.log('Run setup progress checks passed.');
element('hours').validity=element('repeats').validity={valid:true};
for(const [batch,status,label,button] of [[null,'Running','Stop benchmark','run'],['sched','Scheduled','Stop schedule','schedule'],['sched','Running','Stop schedule','schedule']]){
  context.fixture.runs=[{batch,status}];context.updateCost();
  assert.equal(element(button).textContent,label);
  assert.equal(element(button).disabled,false);
  assert.equal(element(button==='run'?'schedule':'run').disabled,true);
  context.fixture.runs[0].status='Stopping';context.updateCost();
  assert.equal(element(button).textContent,'Stopping…');assert.equal(element(button).disabled,true);
}
const slot={batch:'fixture',planned:'2026-03-01T10:00:00Z',deadline:'2026-03-01T12:00:00Z',total:1};
context.fixture.runs=[{...slot,id:101,position:2,status:'Scheduled'},{...slot,id:100,position:1,status:'Complete'}];
context.fixture.results=[{run:100}];
context.updateSetupProgress();
assert.equal(element('setupBar').max,2);
assert.equal(element('setupBar').value,1);
assert.match(element('setupStatus').textContent,/Waiting · next start.*1\/2 repetitions finished/);
context.fixture.runs[0].status='Running';context.updateSetupProgress();
assert.match(element('setupStatus').textContent,/Running #101/);
context.fixture.runs[0].status='Missed';context.updateSetupProgress();
assert.match(element('setupStatus').textContent,/Schedule finished.*Missed/);