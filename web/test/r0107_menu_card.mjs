// R-0107: Claude Code's value-row menu (`/auto-mode-setup` "Also scan your other repos  false · Continue") as the phone shows
// it — before: the keypad card with the screen cut under the ❯ row; after: one button per row (切换 / 继续 / 取消), the ❯ row
// marked, the refreshed card after a toggle, and the 「可能停在开关行」 hint on both card kinds. Cards come from
// fixtures/r0107-cards.json, which host/tests/test_0311_r0107_toggle_menu.py pins to the host's output. No new element
// kind: the screen block (pre.qscreen) or the h3 header, then the ordinary option buttons. Real web client + fake host +
// Chromium, 390 wide, zh/en, light/dark. OUT=<dir> for the shots (default reports/qa/r0107/).
import assert from 'node:assert/strict';
import {mkdirSync,writeFileSync,readFileSync} from 'node:fs';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch,newPage,evaluate,navigate,waitFor,waitState,shoot} from './browser.mjs';
const OUT=(process.env.OUT||'reports/qa/r0107').replace(/\/?$/,'/');mkdirSync(OUT,{recursive:true});
const CARDS=JSON.parse(readFileSync(new URL('./fixtures/r0107-cards.json',import.meta.url),'utf8'));
let web,fake,B,count=0;
try{
 web=await startWebServer({port:0,relayCsp:'ws://127.0.0.1:*'});fake=await startFakeHost();B=await launch();
 for(const language of ['zh','en'])for(const scheme of ['light','dark']){
  fake.reset();const p=await newPage(B,390,844,scheme,{allow:[web.url,fake.relay+'/']});
  try{
   await navigate(p,fake.newPairing(web.url+'?lang='+language));await waitState(p,'awaiting-approval');await fake.approve();await waitState(p,'ready');
   await evaluate(p,`document.getElementById('a2hs-ok')?.click()`);
   for(const name of ['before','after','toggled','stuck','keypad_stuck']){
    const qs=CARDS[name][language];
    const id=String(++count).padStart(32,'0');
    await fake.send({t:'status',s:'waiting',kind:'question',agent:'claude',name:'Agent J'});
    await waitFor(p,`!document.getElementById('toast').classList.contains('on')`,8000);   // the previous card's result toast has gone
    await fake.send({t:'question',id,qs,text_max:2000,ttl:180});
    await waitFor(p,`document.body.dataset.sheet==='1' && document.querySelectorAll('#qs .opt').length===${qs[0].o.length}`);
    const view=await evaluate(p,`(()=>{const pre=document.querySelector('#qs pre.qscreen'),h=document.querySelector('#qs h3');
      return {title:document.getElementById('sheetTitle').textContent,labels:[...document.querySelectorAll('#qs .opt .t > span:first-child')].map(x=>x.textContent),
       h:h?h.textContent:null,pre:pre?pre.textContent:null,
       over:[...document.querySelectorAll('#qs .opt .t > span:first-child')].filter(x=>x.scrollWidth>x.clientWidth+1).map(x=>x.textContent)}})()`);
    assert.equal(view.title,qs[0].q);assert.deepEqual(view.labels,qs[0].o.map(o=>o.l));
    if(qs[0].h.includes('\n')){assert.equal(view.pre,qs[0].h.replace(/\n+$/,''));assert.equal(view.h,null);}
    else{assert.equal(view.pre,null);assert.equal(view.h,qs[0].h);}
    if(name==='after'||name==='toggled'||name==='stuck'){
     assert.ok(view.labels[view.labels.length-1].startsWith(language==='zh'?'取消':'Cancel'));
     assert.ok(view.labels.some(l=>l.startsWith('❯ ')),'the ❯ row is marked');
     assert.deepEqual(view.over,[],'every button label fits its one line at 390');
    }
    writeFileSync(OUT+`${name}-${language}-${scheme}-390.png`,await shoot(p));
    await fake.send({t:'question_done',id,result:'answered'});
    await fake.send({t:'status',s:'idle',agent:'claude',name:'Agent J'});
    await waitFor(p,`!document.querySelector('#qs .opt:not([disabled])')`);
    await evaluate(p,`document.getElementById('sheetClose')?.click()`);
   }
  }finally{await p.dispose();}
 }
 console.log('R-0107 menu cards PASS',count,'cards, zh/en light/dark 390');
}finally{
 const clean=await Promise.allSettled([B?.close(),fake?.stop(),web?.stop()]);
 for(const x of clean)if(x.status==='rejected')throw x.reason;
}
