// Empty or partial process observations must not erase a dispatch's model and harness.
import assert from 'node:assert/strict';
import {mkdirSync,writeFileSync} from 'node:fs';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch,newPage,navigate,waitFor,waitState,evaluate as ev,shoot,sleep} from './browser.mjs';
const out=join(fileURLToPath(new URL('../../../reports/qa/vr0320-web',import.meta.url)),process.env.TAG||'after');
mkdirSync(out,{recursive:true});
const web=await startWebServer({port:0}),host=await startFakeHost(),browser=await launch(),fail=[];
try {
  for(const w of [390,1440]) for(const theme of ['dark','light']) {
    host.reset();host.st.prefs={appearance:{language:'zh',theme}};
    const p=await newPage(browser,w,844,theme,{touch:w===390,allow:[web.url,host.relay+'/']});
    try {
      await navigate(p,host.newPairing(web.url+'?lang=zh'));await waitState(p,'awaiting-approval');await host.approve();await waitState(p,'ready');
      await ev(p,"for(const id of ['phone-env-dismiss','a2hs-ok','confirm-no']){const b=document.getElementById(id);if(b?.offsetParent)b.click()}");
      const since=Math.floor(Date.now()/1000)-180;
      await host.send({t:'busy',by:'Agent J',task_count:3,tasks:[
        {id:'a',label:'汇总课程反馈',since,c:1,status:'queued',detected:{},reported:{harness:'agy',model:'gemini-4-carbon-medium'}},
        {id:'b',label:'检查网站目录',since,c:2,status:'running',detected:{harness:'grok'},harness:'grok',model:'grok-4'},
        {id:'c',label:'核对配音稿',since,c:3,status:'running',detected:{harness:'claude',model:'claude-opus-5-5',effort:'high'},reported:{harness:'agy',model:'gemini'},conflict:true},
      ]});
      await waitFor(p,"document.querySelectorAll('#busyDots i.rb:not(.bye)').length===3");
      await ev(p,"document.getElementById('busyDots').click()");
      await waitFor(p,"document.querySelectorAll('#busyList li').length===3");
      await sleep(320);
      const rows=await ev(p,`Object.fromEntries([...document.querySelectorAll('#busyList li')].map(el=>[el.dataset.taskId,el.querySelector('small').textContent]))`);
      if(!rows.a.startsWith('排队中 · Antigravity · gemini-4-carbon-medium · 已排队')||!rows.b.startsWith('Grok · grok-4')||!rows.c.startsWith('Claude Code · claude-opus-5-5 · 高档')) fail.push(rows);
      writeFileSync(join(out,`busy-${w}-${theme}.png`),await shoot(p));
    } finally {await p.dispose();}
  }
} finally {await browser.close(); await host.stop(); await web.stop();}
assert.deepEqual(fail,[]);console.log('p0320 identity PASS');
