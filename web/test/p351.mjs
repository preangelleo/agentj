// P351 real browser, isolated encrypted fake host: a silent turn's process notes (reply.pre) stay out of the main flow
// and show only inside the expandable 「静默回合」 entry. A loop turn is a background record from its first word (ADR-P0331):
// its running notes are read in 「后台动态」. (This test used to expect them on the main page until the turn ended.)
import assert from 'node:assert/strict';
import {writeFileSync,mkdirSync} from 'node:fs';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch,newPage,navigate,waitFor,waitState,evaluate,shoot,sleep} from './browser.mjs';
const out=new URL('../../../reports/qa/p351/web/',import.meta.url);mkdirSync(out,{recursive:true});
const M='〔不回群〕',NOTE='我检查一下是否有新的后台结果或未完成事项。';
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
const results={};const web=await startWebServer(),fake=await startFakeHost(),B=await launch();
try {
 const p=await newPage(B,390,844,'light',{touch:true,allow:[web.url,fake.relay+'/']});
 await navigate(p,fake.newPairing(web.url));await waitState(p,'awaiting-approval');await fake.approve();await waitState(p,'ready');
 await fake.addTurn({k:'host',text:'normal input'},'normal answer');
 await waitFor(p,`document.getElementById('words').textContent.includes('normal answer')`);
 const t=await fake.addTurn({k:'agent',via:'loop'},NOTE,'open');
 const running=await backgroundRecord(p,t.id);
 assert.equal(running.title,'后台动态');assert.ok(running.reply.endsWith(NOTE)&&running.copied.endsWith(NOTE),'the running notes are readable and copyable there '+JSON.stringify(running));
 assert.equal(await evaluate(p,`document.getElementById('words').textContent.trim()`),'normal answer','a running loop turn never replaces the main page');
 assert.equal(await evaluate(p,`document.getElementById('pg').textContent`),'1 / 1');
 await fake.updateTurn(t.id,{reply:{text:M,pre:NOTE},end:'done'});await sleep(500);
 const words=await evaluate(p,`document.getElementById('words').textContent`);
 assert.ok(!words.includes(NOTE)&&!words.includes(M),'the folded notes leave the main flow');
 assert.ok(words.includes('normal answer'),'the last real page is still shown');
 assert.equal(await evaluate(p,`document.getElementById('pg').textContent`),'1 / 1','the quiet turn adds no page');
 await evaluate(p,`document.getElementById('slashBtn').click();document.getElementById('silentEntry').click()`);
 await waitFor(p,`!!document.querySelector('#silentList details summary')`);
 await evaluate(p,`document.querySelector('#silentList summary').click()`);
 assert.equal(await evaluate(p,`document.querySelector('#silentList .rep.pre')?.textContent`),'过程说明：'+NOTE);
 // #551: the quiet marker itself is never shown to the owner, here either (feedback551-silent.mjs).
 assert.equal(await evaluate(p,`document.querySelector('#silentList .rep:not(.pre)').textContent`),'回复：');
 writeFileSync(new URL('silent-notes.png',out),await shoot(p,''));
 assert.deepEqual(p.problems,[]);results['p351-silent-notes']='pass';console.log('PASS p351-silent-notes');
} finally {await B.close();await fake.stop();await web.stop();}
writeFileSync(new URL('results.json',out),JSON.stringify(results,null,2)+'\n');
if(process.env.AJ_PARITY_OUT)writeFileSync(process.env.AJ_PARITY_OUT,JSON.stringify({suite:'web/test/p351.mjs',results}));
