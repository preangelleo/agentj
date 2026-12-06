import test from 'node:test';import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
globalThis.window={};
const {parseComponent,contract}=await import('../public/js/components.js');
// #443: the generator is located from this file, not from the caller's cwd (repo root, agentjarvis/ or an export tree)
test('P427 registry and generated phone/Agent contracts cannot drift',()=>execFileSync(process.execPath,[fileURLToPath(new URL('../generate-components.mjs',import.meta.url)),'--check']));
for(const c of contract.components.filter(x=>x.schema))test('P427 '+c.name+' schema and adversarial data',()=>{
 const good=JSON.stringify(c.example);assert.deepEqual(parseComponent(good),c.example);
 for(const src of [good.slice(0,-1),good.slice(0,-1)+',"onclick":"run"}',JSON.stringify({...c.example,component:'HTML'}),'null','[]','x'.repeat(contract.maxChars+1)])assert.equal(parseComponent(src),null);
});
test('P427 duplicate/dangling graphs, unsafe forms, non-finite and oversized charts are rejected',()=>{
 const ex=name=>structuredClone(contract.components.find(x=>x.name===name).example);
 let v=ex('flowchart');v.nodes[1].id='a';assert.equal(parseComponent(JSON.stringify(v)),null);
 v=ex('flowchart');v.edges[0].to='missing';assert.equal(parseComponent(JSON.stringify(v)),null);
 for(const field of [{id:'password',label:'Password',type:'text'},{id:'name',label:'Name',type:'password'},{id:'pick',label:'Pick',type:'select'}]){v=ex('form');v.fields=[field];assert.equal(parseComponent(JSON.stringify(v)),null);}
 v=ex('form');v.fields.push(v.fields[0]);assert.equal(parseComponent(JSON.stringify(v)),null);
 v=ex('chart');v.items[0].value=Infinity;assert.equal(parseComponent(JSON.stringify(v)),null);
 v=ex('chart');v.items=Array(31).fill(v.items[0]);assert.equal(parseComponent(JSON.stringify(v)),null);
});

test('P427 legacy table limits stay aligned with the registered contract',async()=>{
 const {RelayMD}=await import('../public/js/md.js');
 const p=contract.components.find(x=>x.name==='table').parameters;
 assert.deepEqual([p.columns,p.rows,p.cells],[RelayMD.LIMITS.MAX_COLS,RelayMD.LIMITS.MAX_ROWS,RelayMD.LIMITS.MAX_CELLS].map(x=>'≤'+x));
});
// 0.31.1 S1 (security audit 12-05): a confirm sends `${title}: ${choice}` as the owner's words, a form drafts its labels —
// their strings refuse md.js's closed HIDDEN set (one hidden character refuses the whole component); display-only components
// (chart / steps / flowchart) keep the bidi / control rule, so NBSP or a ZWJ emoji there still renders.
test('0.31.1 S1: confirm / form strings with hidden characters are refused; display-only components unchanged',()=>{
 const ex=(n)=>structuredClone(contract.components.find(x=>x.name===n).example);
 for(const h of ['\u200b','\u200d','\u2060','\ufeff','\u{e0061}','\u00a0','\u202e','\u070f','\u{13430}','\ufe0f','\ufe0f\ufe0f','\u0353','\u0301\u0301']){
  const v=ex('confirm');v.choices[0]+=h+'x';assert.equal(parseComponent(JSON.stringify(v)),null,JSON.stringify(h));
  const w=ex('confirm');w.title='确认'+h;assert.equal(parseComponent(JSON.stringify(w)),null,JSON.stringify(h));
  const f=ex('form');f.fields[0].label+=h;assert.equal(parseComponent(JSON.stringify(f)),null,'form '+JSON.stringify(h));
 }
 const ok=ex('confirm');ok.message+='\n第二行\t✅ ❤\ufe0f';assert.deepEqual(parseComponent(JSON.stringify(ok)),ok);
 for(const n of ['chart','steps','flowchart']){const d=ex(n);d.title='A\u00a0B \u{1f468}\u200d\u{1f4bb}';assert.deepEqual(parseComponent(JSON.stringify(d)),d,n);
  const b=ex(n);b.title='A\u202eB';assert.equal(parseComponent(JSON.stringify(b)),null,n+' bidi still refused');}
});
