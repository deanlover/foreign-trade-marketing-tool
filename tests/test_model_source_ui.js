// Synthetic controls only; does not open a browser or save model preferences.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync(path.join(__dirname,'../static/app.js'),'utf8');
const start=source.indexOf('function syncImportModelSource(){'),end=source.indexOf('async function viewImports(',start);
const nodes={'#llmSource':{value:'local'},'#lm':{value:'qwen3:14b',disabled:false},'#localModelLabel':{textContent:''},'#networkSettings':{open:false}};
const runtime={$:id=>nodes[id]};vm.createContext(runtime);vm.runInContext(source.slice(start,end),runtime);
runtime.syncImportModelSource();assert.equal(nodes['#lm'].disabled,false);assert.equal(nodes['#localModelLabel'].textContent,'本地模型');
nodes['#llmSource'].value='network';runtime.syncImportModelSource();assert.equal(nodes['#lm'].disabled,true);assert.equal(nodes['#localModelLabel'].textContent,'本地模型（保留）');assert.equal(nodes['#networkSettings'].open,true);assert.equal(nodes['#lm'].value,'qwen3:14b');
nodes['#llmSource'].value='local';runtime.syncImportModelSource();assert.equal(nodes['#lm'].disabled,false);assert.equal(nodes['#lm'].value,'qwen3:14b');
assert.match(source,/<span id="localModelLabel">/);assert.match(source,/\$\("#llmSource"\)\.onchange=syncImportModelSource;syncImportModelSource\(\)/);
console.log('marketing model source: 3 checks passed');
