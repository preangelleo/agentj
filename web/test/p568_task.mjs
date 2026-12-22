// P568 A: replay the old denial, then the delegated task's real signed-card wire format.
import assert from 'node:assert/strict';
import {mkdirSync, writeFileSync} from 'node:fs';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch,newPage,navigate,waitFor,waitState,evaluate,shoot} from './browser.mjs';
const out='reports/qa/p568/appendix-a/screens';mkdirSync(out,{recursive:true});
// ADR-P0331 / P0335 (0.30.21+): system and automation records left the main timeline for 「后台动态」 (command menu →
// /background). Opens that page, expands one record and copies its reply the way an owner does (select + Ctrl+C).
async function backgroundRecord(p,id,shot){
 await evaluate(p,`document.getElementById('slashBtn').click()`);await waitFor(p,`!!document.getElementById('backgroundCommandEntry')`);
 await evaluate(p,`document.getElementById('backgroundCommandEntry').click()`);
 await waitFor(p,`!document.getElementById('silent').hidden && !!document.querySelector('#silentList details[data-id="${id}"]')`);
 const r=await evaluate(p,`(()=>{const d=document.querySelector('#silentList details[data-id="${id}"]');if(!d.open)d.querySelector('summary').click();d.scrollIntoView({block:'nearest'});
  const said=d.querySelector('.rep:not(.pre)')||d.querySelector('.l'),g=document.createRange(),s=getSelection();g.selectNodeContents(said);s.removeAllRanges();s.addRange(g);
  return {title:document.getElementById('silentTitle').textContent,source:d.querySelector('.s').textContent,line:d.querySelector('.l').textContent,input:d.querySelector('.full')?.textContent??'',pre:d.querySelector('.rep.pre')?.textContent??'',reply:said.textContent}})()`);
 for(const type of ['keyDown','keyUp'])await p.send('Input.dispatchKeyEvent',{type,key:'c',code:'KeyC',windowsVirtualKeyCode:67,modifiers:2,...(type==='keyDown'?{commands:['copy']}:{})});
 r.copied=(await evaluate(p,`navigator.clipboard.readText()`)).replace(/\r\n/g,'\n');
 if(shot)writeFileSync(shot,await shoot(p,''));
 await evaluate(p,`document.getElementById('silentClose').click()`);await waitFor(p,`document.getElementById('silent').hidden`);
 return r;
}
const web=await startWebServer(),fake=await startFakeHost(),B=await launch();
try {for(const lang of ['zh','en'])for(const theme of ['light','dark']) {
 fake.reset();fake.setUp(true);
 const p=await newPage(B,390,844,theme,{touch:true,allow:[web.url,fake.relay+'/']});
 try {
  await navigate(p,fake.newPairing(web.url+'?lang='+lang));await waitState(p,'awaiting-approval');await fake.approve();await waitState(p,'ready');
  await evaluate(p,`document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click();document.documentElement.dataset.theme='${theme}';true`);
  // Both notices are plain system messages: records in 「后台动态」, not main pages.
  const denied=lang==='zh'?'后台任务无法执行：rejected by user。':'Background task failed: rejected by user.';
  const old=await backgroundRecord(p,(await fake.addTurn({k:'sys',text:''},denied)).id,`${out}/${lang}-${theme}-before.png`);
  assert.ok(old.reply.endsWith(denied)&&old.copied.endsWith(denied),JSON.stringify(old));
  const id='568a'.padEnd(32,'0');
  await fake.ask({id,tool:'Bash',summary:'git push origin main',task:lang==='zh'?'每日评论草稿':'Daily comment draft',ttl:120,confirm:'hold',passkey_required:false});
  await waitFor(p,`document.body.dataset.sheet==='1'`);
  assert.equal(await evaluate(p,`document.documentElement.scrollWidth<=innerWidth+1`),true);
  writeFileSync(`${out}/${lang}-${theme}-after-card.png`,await shoot(p,''));
  await fake.askDone(id,'gone');
  await evaluate(p,`document.getElementById('sheetClose').click()`);
  await waitFor(p,`document.body.dataset.sheet!=='1'`);
  const reason=lang==='zh'?'未核验来源：不能请求主人批准，没有发卡片；不是主人手动拒绝。':'Unverified source: cannot request owner approval; no card was sent. The owner did not reject this action.';
  const now=await backgroundRecord(p,(await fake.addTurn({k:'sys',text:''},reason)).id,`${out}/${lang}-${theme}-after-reason.png`);
  assert.ok(now.reply.endsWith(reason)&&now.copied.endsWith(reason),JSON.stringify(now));
  assert.equal(await evaluate(p,`document.getElementById('pg').textContent`),'0 / 0');
  assert.deepEqual(p.problems,[]);
 }finally{await p.dispose();}
}}finally{await B.close();await fake.stop();await web.stop();}
writeFileSync(out+'/results.json',JSON.stringify({pass:true,cases:4,kind:'paired fake-host replay; old denial is reconstructed, not a customer screenshot'})+'\n');
console.log('P568 A phone PASS: 4 language/theme cases');
