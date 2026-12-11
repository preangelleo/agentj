// R-0100: an in-progress row shows its running time and the host's report-progress line in the existing summary text.
// Usage: node test/r0100-busy-progress.mjs [shots dir] [tag]   (tag "before" skips the progress assertion)
import assert from 'node:assert/strict';
import {mkdirSync,writeFileSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch,newPage,navigate,waitState,waitFor,evaluate,shoot} from './browser.mjs';
const out=process.argv[2]||fileURLToPath(new URL('../../../reports/qa/r0100/screens/',import.meta.url)),tag=process.argv[3]||'after';
mkdirSync(out,{recursive:true});
const web=await startWebServer({port:0,relayCsp:'ws://127.0.0.1:*'}),fake=await startFakeHost(),B=await launch();
let checks=0;
try{
 for(const lang of ['zh','en'])for(const scheme of ['light','dark']){
  fake.reset();
  const p=await newPage(B,390,844,scheme,{touch:true,allow:[web.url,fake.relay+'/']});
  try{
   await navigate(p,fake.newPairing(web.url+'?lang='+lang));await waitState(p,'awaiting-approval');await fake.approve();await waitState(p,'ready');
   await evaluate(p,`document.getElementById('phone-env-dismiss')?.click()`);
   const now=Math.floor(Date.now()/1000),progress=lang==='zh'?'步骤 2：已处理 30/100':'Step 2: 30/100 processed';
   const tasks=[{id:'cli:job1',who:'Relay',kind:'ceo',label:lang==='zh'?'夜间数据回填':'Nightly data backfill',since:now-754,c:0,progress},
                {id:'cli:job2',who:null,kind:'temp',label:lang==='zh'?'没有报告的后台活':'Background job without a report',since:now-125,c:1}];
   await fake.send({t:'busy',by:'Agent J',tasks,task_count:2,live_process_count:2});
   await waitFor(p,`document.getElementById('busyDots').dataset.n==='2'`);
   await evaluate(p,`document.getElementById('busyDots').click()`);await waitFor(p,`document.querySelectorAll('#busyList li').length===2`);
   const rows=await evaluate(p,`[...document.querySelectorAll('#busyList .busy-identity')].map(e=>e.textContent)`);
   assert.ok(rows[0].includes(lang==='zh'?'12 分钟':'12 min')||/12/.test(rows[0]),'running time on row 1: '+rows[0]);checks++;
   if(tag!=='before'){assert.ok(rows[0].includes(progress),'progress on row 1: '+rows[0]);checks++;
     assert.ok(!rows[1].includes('·  ·')&&!rows[1].endsWith(' · '),'no empty progress segment');checks++;
     assert.equal(await evaluate(p,`document.querySelectorAll('#busyList li:first-child small').length`),1,'no new element kind');checks++;}
   assert.ok(await evaluate(p,`document.documentElement.scrollWidth<=innerWidth`),'no horizontal overflow');checks++;
   writeFileSync(`${out}/${tag}-${lang}-${scheme}-390.png`,await shoot(p,''));
  }finally{await p.dispose();}
 }
 console.log(`R-0100 phone ${tag} PASS ${checks} checks; 390 × zh/en × light/dark`);
}finally{await B.close();await fake.stop();await web.stop();}
