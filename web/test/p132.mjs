// P132: every main page has a header, including ordinary proactive reports without the owner's input.
// 0332/0335 route completed loop/task replies through the existing /background history; silent ones add no chat page,
// light no unread and never leave the history dialog, ordinary completed ones are read in chat and in /background under
// their original turn id (0.30.84 M2, from 2d4d24dd83). Main pages
// keep the source card's place and size, its page capsule, both corner double-taps and the new-message flash; on the newest
// page a new page takes the owner there, while paging history only the capsule flashes. Real page + local fake host.
import assert from 'node:assert/strict';
import {mkdirSync,writeFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {parityRecorder} from '../../parity/lib.mjs';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch,newPage,navigate,waitFor,waitState,evaluate,shoot,sleep} from './browser.mjs';
const $ = id => `document.getElementById('${id}')`;
const pg = p => evaluate(p,`${$('pg')}.textContent`);
const box = (p,id) => evaluate(p,`(()=>{const r=${$(id)}.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height}})()`);
async function touch(p,id,count=1){
 const r=await evaluate(p,`(()=>{const r=${$(id)}.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()`);
 for(let i=0;i<count;i++){
  await p.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[r]});
  await p.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
  if(i+1<count)await sleep(70);
 }
}
// Existing /background journey's real pointer activation closes its parent menu too.
async function click(p,selector){
 const point=await evaluate(p,`(()=>{const e=document.querySelector(${JSON.stringify(selector)});e.scrollIntoView({block:'center'});const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()`);
 await p.send('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...point});
 await p.send('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...point});
}
async function openHistoryTurn(p,entry,id,reply){
 const row=`#silentList details[data-id="${id}"]`;
 await click(p,'#slashBtn');
 await waitFor(p,`!${$('menu')}.hidden && ${$(entry)}`);
 await click(p,`#${entry}`);
 await waitFor(p,`!${$('silent')}.hidden && document.querySelector('${row}')?.textContent.includes(${JSON.stringify(reply)})`);
 return row;
}
async function checkHistoryReply(p,row,reply,via,once=false){
 if(!await evaluate(p,`document.querySelector('${row}').open`))await click(p,`${row} summary`);
 assert.equal(await evaluate(p,`document.querySelector('${row}').open`),true,via+' exact turn expanded');
 if(once){                   // 0.31.1: a one-line reply that is the row's summary reads once — no empty original-words box, no 「回复：」 repeat
  assert.deepEqual(await evaluate(p,`(()=>{const r=document.querySelector('${row}'),l=r.querySelector('summary .l');return [l.textContent,l.getClientRects().length>0,getComputedStyle(l).whiteSpace,r.querySelectorAll('.full,.rep:not(.pre)').length]})()`),[reply,true,'normal',0],via+' reply reads once, in full');
  return closeHistory(p);
 }
 const body=`document.querySelector('${row} .rep:not(.pre)')`;
 assert.equal(await evaluate(p,`${body}.getClientRects().length>0`),true,via+' reply visible');
 assert.ok(await evaluate(p,`${body}.textContent.includes(${JSON.stringify(reply)})`),via+' reply matches under its original turn id');
 await closeHistory(p);
}
async function closeHistory(p){
 await evaluate(p,`document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))`);
 await waitFor(p,`${$('silent')}.hidden`);
 if(!await evaluate(p,`${$('menu')}.hidden`))await click(p,'#menuClose');
 await waitFor(p,`${$('menu')}.hidden`);
}
// Silent words exist only inside the history dialog: nowhere else in the DOM (text or attributes), nor the tab title.
const leaksOutsideHistory=(p,text)=>evaluate(p,`(()=>{const T=${JSON.stringify(text)},b=document.body.cloneNode(true);b.querySelector('#silent')?.remove();
 return b.textContent.includes(T)||b.innerHTML.includes(T)||document.title.includes(T)})()`);
const L={
 zh:{ask:i=>`帮我看一下第 ${i} 件事。`,ans:i=>`第 ${i} 件事已经处理好了。`,loop:'定时检查：服务都正常，没有新的告警。',task:'后台任务跑完了：日志已整理到报告里。',
     doneLoop:'定时巡检完成：磁盘还剩 41%，一切正常。',doneTask:'后台整理完成：周报草稿放在文档里了。',
     report:'早上好，昨晚的三件事都做完了。',late:'又一条：备份也完成了。',labels:['定时检查','后台任务完成','Agent J - Wren 主动汇报'],none:'Agent J 主机提示',flash:/有新消息/},
 en:{ask:i=>`Please check item ${i}.`,ans:i=>`Item ${i} is done.`,loop:'Scheduled check: all services are fine, no new alerts.',task:'The background task finished: logs are in the report.',
     doneLoop:'Scheduled sweep finished: disk is at 41% free, all fine.',doneTask:'Background cleanup finished: the weekly draft is in the docs.',
     report:'Good morning — all three things from last night are done.',late:'One more: the backup finished too.',labels:['Scheduled check','Background task finished','Agent J - Wren reporting in'],none:'Agent J host notice',flash:/New message/},
};
export const CASES={a:'a) every page has a header card with page number and corner gestures',b:'b) on the newest page a new page takes the owner there',
 c:'c) paging history only flashes the capsule',d:'d) page numbers continuous across pages with and without input'};
export async function runP132({B,web,fake,out='reports/qa/p132',rec=parityRecorder('web/test/p132.mjs')}){
 mkdirSync(out,{recursive:true});
 const results={};
 const step=async(c,f)=>{try{await f();rec.record(CASES[c],true);}catch(e){rec.record(CASES[c],false);throw e;}};
 for(const lang of ['zh','en'])for(const theme of ['light','dark']){
  const s=L[lang];fake.reset();
  const p=await newPage(B,390,844,theme,{touch:true,allow:[web.url,fake.relay+'/']});
  const save=async name=>writeFileSync(resolve(out,`${lang}-${theme}-${name}.png`),await shoot(p,''));
  try{
   await navigate(p,fake.newPairing(web.url+'?lang='+lang));await waitState(p,'awaiting-approval');await fake.approve();await waitState(p,'ready');
   await evaluate(p,`if(!${$('a2hs')}.hidden)${$('a2hs-ok')}.click()`);
   await fake.send({t:'status',s:'idle',agent:'claude',name:'Wren'});
   const dev=await evaluate(p,`import('./js/api.js').then(api=>api.myDeviceId())`);
   let inputCard,seen;
   await step('d',async()=>{
   // 0332/0335: completed loop/task replies belong to the existing /background history.
   // Keep ordinary proactive reports on main pages, mixed with real owner-input pages.
   for(let i=1;i<=2;i++)await fake.addTurn({k:'phone',dev,text:s.ask(i)},s.ans(i));
   await waitFor(p,`${$('pg')}.textContent==='2 / 2'`);
   inputCard=await box(p,'om');
   for(const [via,reply] of [['loop',s.loop],['task',s.task]]){
    // Match Host history projection: only the legacy marker goes in reply.text for a silent turn.
    const t=await fake.addTurn({k:'agent',text:'',via},'','done',null,{silentReply:reply});
    await click(p,'#slashBtn');
    await waitFor(p,`!${$('menu')}.hidden && document.getElementById('backgroundCommandEntry')`);
    await click(p,'#backgroundCommandEntry');
    await waitFor(p,`!${$('silent')}.hidden && document.querySelector('#silentList details[data-id="${t.id}"]')?.textContent.includes(${JSON.stringify(reply)})`);
    assert.equal(await pg(p),'2 / 2',via+' reply does not add a main page');
    assert.equal(await evaluate(p,`${$('pgCorner')}.dataset.unread`),'0',via+' reply does not flash the main capsule');
    await click(p,`#silentList details[data-id="${t.id}"] summary`);
    assert.equal(await evaluate(p,`document.querySelector('#silentList details[data-id="${t.id}"]').open`),true,via+' exact turn expanded');
    assert.equal(await evaluate(p,`document.querySelector('#silentList details[data-id="${t.id}"] .rep').getClientRects().length>0`),true,via+' reply visible');
    assert.ok(await evaluate(p,`document.querySelector('#silentList details[data-id="${t.id}"] .rep:not(.pre)').textContent.includes(${JSON.stringify(reply)})`),via+' silent reply readable under its own turn id');
    await closeHistory(p);
    // M2: the silent words stay inside the history dialog; the chat page and its capsule never carry them
    assert.equal(await leaksOutsideHistory(p,reply),false,via+' silent reply never shows up in chat');
    assert.equal(await pg(p),'2 / 2',via+' still no main page after closing history');
    assert.equal(await evaluate(p,`${$('pgCorner')}.dataset.unread`),'0',via+' still no unread after closing history');
    // the silent history (🔕) lists the same turn under the same id
    await checkHistoryReply(p,await openHistoryTurn(p,'silentEntry',t.id,reply),reply,via+' silent history');
    assert.equal(await leaksOutsideHistory(p,reply),false,via+' silent reply stays inside history after 🔕');
   }
   await fake.addTurn({k:'agent',text:''},s.report);
   await waitFor(p,`${$('pg')}.textContent==='3 / 3'`);
   await fake.addTurn({k:'phone',dev,text:s.ask(3)},s.ans(3));
   await waitFor(p,`${$('pg')}.textContent==='4 / 4'`);
   await fake.addTurn({k:'agent',text:''},s.report);
   await waitFor(p,`${$('pg')}.textContent==='5 / 5'`);
   await sleep(150);await save('header-newest');
   seen=[];
   for(let n=5;n>=1;n--){
    if(n<5){await evaluate(p,`${$('pgPrev')}.click()`);await waitFor(p,`${$('pg')}.textContent==='${n} / 5'`);}
    for(const r of [s.loop,s.task])assert.equal(await leaksOutsideHistory(p,r),false,'silent reply absent from chat page '+n);
    seen.push(await evaluate(p,`({pg:${$('pg')}.textContent,hidden:${$('om')}.hidden,header:${$('om')}.dataset.header,sourceDetail:${$('om')}.dataset.sourceDetail,label:${$('omLabel')}.textContent,text:${$('omText')}.textContent,more:getComputedStyle(${$('omMore')}).visibility})`));
   }
   assert.deepEqual(seen.map(x=>x.pg),['5 / 5','4 / 5','3 / 5','2 / 5','1 / 5'],'page numbers are continuous across pages with and without input');
   for(const x of seen)assert.equal(x.hidden,false,'every page has its header card: '+x.pg);
   assert.deepEqual([seen[0],seen[2]].map(x=>x.label),[s.labels[2],s.labels[2]],'ordinary proactive reports keep their source labels');
   for(const x of [seen[0],seen[2]]){assert.equal(x.header,'1');assert.equal(x.text,s.none);assert.equal(x.more,x.sourceDetail==='1'?'visible':'hidden');}
   for(const x of [seen[1],seen[3],seen[4]]){assert.equal(x.header,'0');assert.equal(x.more,'visible');}
   });
   await step('a',async()=>{
   // a) the header card is the input card's place and size; both corner gestures work on it
   for(const n of [2,3]){await evaluate(p,`${$('pgNext')}.click()`);await waitFor(p,`${$('pg')}.textContent==='${n} / 5'`);}
   assert.deepEqual(await box(p,'om'),inputCard,'header card = same place and size as an input card');
   for(const id of ['omFirst','pgLatest']){const b=await box(p,id);assert.ok(b.w>=44&&b.h>=44,id+' keeps a 44px target');}
   await touch(p,'omFirst',2);await waitFor(p,`${$('pg')}.textContent==='1 / 5'`);
   for(const n of [2,3]){await evaluate(p,`${$('pgNext')}.click()`);await waitFor(p,`${$('pg')}.textContent==='${n} / 5'`);}
   await touch(p,'pgLatest',2);await waitFor(p,`${$('pg')}.textContent==='5 / 5'`);
   await touch(p,'omFirst',2);await waitFor(p,`${$('pg')}.textContent==='1 / 5'`);
   for(const n of [2,3]){await evaluate(p,`${$('pgNext')}.click()`);await waitFor(p,`${$('pg')}.textContent==='${n} / 5'`);}
   });
   await step('c',async()=>{
   // c) paging history: a new page without input does not move him; the capsule flashes on a header page
   await fake.addTurn({k:'agent',text:''},s.late);
   await waitFor(p,`${$('pgCorner')}.dataset.unread==='1' && ${$('pg')}.textContent==='3 / 6'`);
   assert.equal(await evaluate(p,`${$('om')}.dataset.header`),'1');
   assert.match(await evaluate(p,`${$('pgLatest')}.getAttribute('aria-label')`),s.flash);
   assert.equal(await evaluate(p,`getComputedStyle(${$('pg')}).animationName`),'aj-source-new-message-pulse');
   assert.equal(await evaluate(p,`getComputedStyle(${$('pg')}).borderTopColor`),'rgba(250, 249, 245, 0.6)','P150 (P154 追加 7: .45 → .6): the flashing capsule ring is a light Lotion veil, not near-black');
   await sleep(150);await save('header-unread');
   await touch(p,'pgLatest');                                       // a single tap on the flashing capsule = to the newest
   await waitFor(p,`${$('pg')}.textContent==='6 / 6' && ${$('pgCorner')}.dataset.unread==='0'`);
   assert.equal(await evaluate(p,`${$('words')}.textContent.trim()`),s.late);
   });
   await step('b',async()=>{
   // b) on the newest page with a long reply scrolled half way: the next page still takes him there (P87 kept him behind)
   await fake.addTurn({k:'agent',text:''},Array.from({length:60},(_,i)=>`${s.report} ${i+1}`).join('\n\n'));
   await waitFor(p,`${$('pg')}.textContent==='7 / 7'`);
   await evaluate(p,`(()=>{const m=document.querySelector('#rm main');m.scrollTop=Math.floor((m.scrollHeight-m.clientHeight)/2);m.dispatchEvent(new Event('scroll'))})()`);
   await sleep(100);
   assert.ok(await evaluate(p,`(()=>{const m=document.querySelector('#rm main');return m.scrollHeight-m.scrollTop-m.clientHeight>100})()`),'mid-way through the reply');
   await fake.addTurn({k:'agent',text:''},s.task);
   await waitFor(p,`${$('pg')}.textContent==='8 / 8' && ${$('pgCorner')}.dataset.unread==='0'`);
   // b) a pending desktop input stays behind the reply, and its reply, when it lands, takes him there (no stuck page)
   const t=await fake.addTurn({k:'host',name:'Agent J 主机',text:s.ask(9)},'','open');
   await sleep(300);
   assert.equal(await pg(p),'8 / 9','pending input does not cover the reply');
   await fake.updateTurn(t.id,{reply:{text:s.ans(9)},end:'done'});
   await waitFor(p,`${$('pg')}.textContent==='9 / 9' && ${$('pgCorner')}.dataset.unread==='0'`);
   assert.equal(await evaluate(p,`${$('omLabel')}.textContent`),lang==='zh'?'Agent J 主机上的输入':'Typed on the Agent J host');
   // silent turns stay silent: no page, no flash, no move
   await fake.addTurn({k:'agent',text:'',via:'loop'},'〔不回群〕');await sleep(300);
   assert.equal(await pg(p),'9 / 9');assert.equal(await evaluate(p,`${$('pgCorner')}.dataset.unread`),'0');
   // M2: an ordinary completed loop reply and background-task receipt are each a chat page AND a /background row
   // under the same original turn id; they are not silent, so the 🔕 silent history does not list them.
   for(const [via,reply,page] of [['loop',s.doneLoop,10],['task',s.doneTask,11]]){
    const t=await fake.addTurn({k:'agent',text:'',via},reply);
    await waitFor(p,`${$('pg')}.textContent==='${page} / ${page}' && ${$('words')}.textContent.trim()===${JSON.stringify(reply)}`);
    assert.equal(await evaluate(p,`${$('pgCorner')}.dataset.unread`),'0',via+' on the newest page: taken there, no stale unread');
    assert.equal(await evaluate(p,`${$('om')}.hidden`),false,via+' chat page has its header card');
    await checkHistoryReply(p,await openHistoryTurn(p,'backgroundCommandEntry',t.id,reply),reply,via+' /background',true);
    assert.equal(await pg(p),`${page} / ${page}`,via+' opening /background leaves the chat page');
    assert.equal(await evaluate(p,`${$('words')}.textContent.trim()`),reply,via+' chat still reads the reply after /background');
    await click(p,'#slashBtn');await waitFor(p,`!${$('menu')}.hidden && ${$('silentEntry')}`);await click(p,'#silentEntry');
    await waitFor(p,`!${$('silent')}.hidden`);
    assert.equal(await evaluate(p,`!!document.querySelector('#silentList details[data-id="${t.id}"]')`),false,via+' ordinary report is not in the silent history');
    await closeHistory(p);
   }
   });
   assert.deepEqual(p.problems,[]);assert.deepEqual(p.offsite,[]);
   results[lang+'-'+theme]={result:'pass',pages:seen};console.log('PASS P132 '+lang+'-'+theme);
  }finally{await p.dispose();}
 }
 writeFileSync(resolve(out,'results.json'),JSON.stringify(results,null,2)+'\n');
 console.log('parity results → '+rec.write());
 return results;
}
if(process.argv[1]===fileURLToPath(import.meta.url)){
 const web=await startWebServer(),fake=await startFakeHost(),B=await launch();
 try{await runP132({B,web,fake});}finally{await B.close();await fake.stop();await web.stop();}
}
