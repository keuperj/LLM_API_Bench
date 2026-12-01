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