// R0114 price-only increment: real paired page, current cost text area, no provider calls.
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitState, waitFor, evaluate, shoot } from './browser.mjs';
const out = resolve(process.env.P0314_PRICE_OUT || 'reports/qa/p0314-usage-price');
const phase = process.env.P0314_PRICE_PHASE || 'after';
mkdirSync(out, {recursive:true});
const web = await startWebServer(), fake = await startFakeHost(), browser = await launch();
let passed = 0; const failures = [];
function check(name, actual, expected) {try { assert.deepEqual(actual, expected); passed++; console.log('PASS',name); } catch(e) { failures.push(name); console.error('FAIL',name,e.message); }}
try {
 for(const lang of ['zh','en']) for(const width of [390,1440]) for(const theme of ['light','dark']) {
  fake.reset(); fake.st.prefs={appearance:{language:lang,theme}};
  const page=await newPage(browser,width,width===390?844:1000,theme,{allow:[web.url,fake.relay+'/']});
  const tag=`${lang}-${theme}-${width}`;
  try {
   await navigate(page,fake.newPairing(web.url+'?lang='+lang)); await waitState(page,'awaiting-approval'); await fake.approve(); await waitState(page,'ready');
   const rows=[
    ['estimate',{s:2,i:12,o:3,usd_est:0.012},'· 2.0 s · ≈$0.01'],
    ['paid',{s:2,i:12,o:3,usd:0.03,usd_est:0.012},'· 2.0 s · $0.03'],
    ['unknown',{s:2,i:12,o:3},'· 2.0 s · '+(lang==='zh'?'未知价':'Unknown price')],
    ['subscription',{s:2,i:12,o:3,b:'sub',usd_est:0.012},'· 2.0 s · '+(lang==='zh'?'订阅':'subscription')],
    ['time-only',{s:2},'· 2.0 s'],
    ['no-usage',null,'']
   ];
   for(const [name,use,want] of rows) {
    const text=lang==='zh'?'已完成本轮检查。':'This check is complete.';
    const turn=await fake.addTurn({k:'phone',dev:'other',text:lang==='zh'?'核对结果':'Check the result'},text);
    await fake.updateTurn(turn.id,{use});
    await waitFor(page,`document.getElementById('words').textContent.includes(${JSON.stringify(text)})`);
    await waitFor(page,`import('./js/snap.js').then(m=>m.snapshot().history.last_id===${turn.id})`);
    await new Promise(r=>setTimeout(r,150));
    check(tag+' '+name,await evaluate(page,`document.getElementById('rmUse').textContent`),want);
    if(name==='unknown'||name==='estimate')writeFileSync(resolve(out,`${phase}-${tag}-${name}.png`),await shoot(page,''));
   }
   check(tag+' no setting or approval writes',fake.log.filter(m=>['pref_set','approval_set','answer','ctl'].includes(m.t)).map(m=>m.t),[]);
  } finally {await page.dispose();}
 }
} finally {await browser.close();await fake.stop();await web.stop();writeFileSync(resolve(out,phase+'-results.json'),JSON.stringify({passed,failed:failures.length,failures},null,2)+'\n');}
console.log(`${passed} PASS, ${failures.length} FAIL`); if(failures.length)process.exitCode=1;
