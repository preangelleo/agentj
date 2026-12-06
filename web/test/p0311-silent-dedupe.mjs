// 0.31.1 real browser, isolated encrypted fake host: an expanded /background row says each thing once.
// A row with no original words shows no 「这一条的原话没有记录」 box; a one-line reply that is the row's summary is not
// repeated under 「回复：」. Multi-line replies and rows with original words keep both parts. 390 and 1440, light and dark.
// P0311_SHOTS_ONLY=1 only writes the screenshots (the before set is taken on the base relay.js).
import assert from 'node:assert/strict';
import {writeFileSync,mkdirSync} from 'node:fs';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch,newPage,navigate,waitFor,waitState,evaluate,shoot,sleep} from './browser.mjs';
const out=new URL(`../../../reports/qa/p0311-silent-dedupe/${process.env.P0311_SHOTS_TAG||'after'}/`,import.meta.url);mkdirSync(out,{recursive:true});
const SHOTS=process.env.P0311_SHOTS_ONLY==='1';
const ONE='Codex 没有处理这条消息：这一轮 3 秒就结束了，一个字也没回。再发一次试试。';
const TWO='模型服务出错（rate_limit 429）。\n稍等一分钟再发一次。';
const LONG='OpenCode 返回了错误：'+'上游服务暂时不可用，'.repeat(30)+'请稍后再试。';   // one line, > 160 characters: the summary is cut
const ASK='检查一下磁盘',ANS='磁盘还剩 41%，一切正常。';
const results={};const web=await startWebServer(),fake=await startFakeHost(),B=await launch();
try {
 for(const [w,h] of [[390,844],[1440,900]])for(const theme of ['light','dark']){
  const name=`${w}-${theme}`;fake.reset();
  const p=await newPage(B,w,h,theme,{touch:w<600,allow:[web.url,fake.relay+'/']});
  try{
   await navigate(p,fake.newPairing(web.url));await waitState(p,'awaiting-approval');await fake.approve();await waitState(p,'ready');
   await fake.addTurn({k:'host',text:'normal input'},'normal answer');
   await waitFor(p,`document.getElementById('words').textContent.includes('normal answer')`);
   const one=await fake.addTurn({k:'sys',text:''},ONE);
   const two=await fake.addTurn({k:'sys',text:''},TWO);
   const long=await fake.addTurn({k:'sys',text:''},LONG);
   const asked=await fake.addTurn({k:'agent',via:'loop',name:'定时检查',text:ASK},ANS);   // an Agent row: its summary is the reply
   const task=await fake.addTurn({k:'task',text:ASK},ANS);                                 // a task row: its summary is the words
   await sleep(400);
   await evaluate(p,`document.getElementById('slashBtn').click();document.getElementById('backgroundCommandEntry').click()`);
   await waitFor(p,`!document.getElementById('silent').hidden && !!document.querySelector('#silentList details[data-id="${one.id}"]')`);
   await evaluate(p,`document.querySelectorAll('#silentList details').forEach(d=>d.open=true)`);
   await sleep(200);
   writeFileSync(new URL(`${name}.png`,out),await shoot(p,''));
   if(!SHOTS){
    const row=id=>evaluate(p,`(()=>{const r=document.querySelector('#silentList details[data-id="${id}"]');
      return {l:r.querySelector('summary .l').textContent,full:[...r.querySelectorAll('.full')].map(n=>n.textContent),
              rep:[...r.querySelectorAll('.rep:not(.pre)')].map(n=>n.textContent),text:r.textContent}})()`);
    const a=await row(one.id),b=await row(two.id),e=await row(long.id),c=await row(asked.id),d=await row(task.id);
    assert.deepEqual([a.l,a.full,a.rep],[ONE,[],[]],name+' one-line notice: said once, in the summary');
    assert.equal(a.text.split(ONE).length-1,1,name+' one-line notice appears exactly once');
    assert.ok(!/原话没有记录|not recorded/.test(a.text+b.text),name+' no box saying the original words are missing');
    assert.deepEqual([b.full,b.rep.length],[[],1],name+' multi-line reply keeps its 「回复：」 line');
    assert.ok(b.rep[0].includes('稍等一分钟再发一次。'),name+' multi-line reply is complete');
    assert.ok(e.l.endsWith('…')&&e.rep.length===1&&e.rep[0].endsWith(LONG),name+' a cut summary keeps the full reply (security r1 M1)');
    assert.deepEqual([c.l,c.full,c.rep],[ANS,[ASK],[]],name+' an Agent row: words in the box, the one-line reply once (summary)');
    assert.deepEqual([d.l,d.full,d.rep.length],[ASK,[ASK],1],name+' a task row: words summary + box, the reply under 「回复：」');
    assert.ok(d.rep[0].endsWith(ANS),name+' its reply follows');
    assert.deepEqual(p.problems,[]);
   }
   const facts=await evaluate(p,`({dark:matchMedia('(prefers-color-scheme: dark)').matches,theme:document.documentElement.dataset.theme||'',
     body:getComputedStyle(document.body).backgroundColor,card:getComputedStyle(document.querySelector('#silent .menucard')).backgroundColor})`);
   assert.equal(facts.dark,theme==='dark',name+' the page really is in '+theme);
   results[name]={result:'pass',...facts};console.log('PASS p0311-silent-dedupe '+name+' '+JSON.stringify(facts));
  }finally{await p.dispose();}
 }
} finally {await B.close();await fake.stop();await web.stop();}
writeFileSync(new URL('results.json',out),JSON.stringify(results,null,2)+'\n');
if(process.env.AJ_PARITY_OUT)writeFileSync(process.env.AJ_PARITY_OUT,JSON.stringify({suite:'web/test/p0311-silent-dedupe.mjs',results}));
