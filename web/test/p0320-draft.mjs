// A refused assistant turn must have an independent owner-only terminal draft.
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitState, waitFor, evaluate, shoot, sleep } from './browser.mjs';
const out = join(fileURLToPath(new URL('../../../reports/qa/vr0320-web', import.meta.url)), process.env.TAG || 'after');
mkdirSync(out, {recursive:true});
const web = await startWebServer({port:0}), host = await startFakeHost(), browser = await launch();
const failures = [];
try {
  for (const w of [390,1440]) for (const theme of ['dark','light']) {
    host.reset();
    host.st.prefSet = true;
    host.st.terminal = {mobile:true,os:true,pk:true,me:true,on:false,kind:"desktop"};
    host.st.prefs = {appearance:{theme,language:'zh'}};
    const p = await newPage(browser,w,844,theme,{touch:w===390,allow:[web.url,host.relay+'/']});
    try {
      await navigate(p, host.newPairing(web.url+'?lang=zh'));
      await waitState(p,'awaiting-approval'); await host.approve(); await waitState(p,'ready');
      await evaluate(p, "document.querySelector('#a2hs-ok')?.click();document.querySelector('#phone-env-dismiss')?.click()");
      await evaluate(p, "import('./js/settings.js').then(m=>{m.applyThemeLocal('"+theme+"');m.render()})");
      const src = {k:'phone',dev:host.devs[0].id,text:'查看项目目录'};
      const line = 'ls -l ~/work';
      const fence = s => '在 Agent J 主机上运行：\n\n```sh\n'+s+'\n```';
      await host.addTurn(src, '助理执行被拦截。'+fence(line)+'\n\n'+fence('pwd\nls'));
      await waitFor(p,"document.querySelectorAll('#words .codeblock').length===2");
      // Capture the exact terminal input, just before the real terminal checks its open/enable flow.
      await evaluate(p, `import('./js/termhook.js').then(m=>{
        window.opened=[]; m.register({configure(){}, open(s,i,o){opened.push([s,!!o?.enable]);}});
      })`);
      await sleep(320);
      writeFileSync(join(out,`draft-${w}-${theme}.png`),await shoot(p));
      const click = "document.querySelector('#words .term-draft')?.click()";
      const counts = "[...document.querySelectorAll('#words .codeblock')].map(b=>b.querySelectorAll('.term-draft').length)";
      const rows = await evaluate(p,counts);
      await evaluate(p,click);
      host.st.terminal.on = true; await host.send(host.prefsMsg()); await sleep(250); await evaluate(p,"import('./js/settings.js').then(m=>m.render())");
      await evaluate(p,click);
      if (JSON.stringify(rows)!=='[1,0]') failures.push({w,theme,rows});
      else {
        assert.deepEqual(await evaluate(p,'opened'),[[line,true],[line,false]]);
        assert.equal(host.st.says.length,0);
        assert.equal(host.log.some(m=>['term_line','cmd_run','term_in','term_open'].includes(m.t)),false);
      }
      await host.addTurn({...src,quote:{id:host.st.turns.at(-1).id}},fence(line));
      await waitFor(p,"document.querySelectorAll('#words .codeblock').length===1");
      assert.deepEqual(await evaluate(p,counts),[0]);
    } finally { await p.dispose(); }
  }
} finally { await browser.close();await host.stop();await web.stop(); }
assert.deepEqual(failures,[]);
console.log('p0320 draft PASS');
