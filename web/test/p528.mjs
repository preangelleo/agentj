// P528 bilingual real Chromium interactions, fake encrypted host, synthetic data only.
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { webcrypto } from 'node:crypto';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, evaluate, navigate, waitFor, waitState, shoot } from './browser.mjs';
import { b64u } from '../../protocol/wire.js';
const out = process.env.P528_OUT || '/tmp/p528-screens';
mkdirSync(out, {recursive:true});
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
const web = await startWebServer({port:0, relayCsp:'ws://127.0.0.1:*'});
const fake = await startFakeHost();
let browser;
try {
  browser = await launch();
  for (const lang of ['zh','en']) {
    fake.reset();
    const p = await newPage(browser, 390, 844, 'light', {touch:true, allow:[web.url, fake.relay + '/']});
    await navigate(p, fake.newPairing(web.url + (lang==='en'?'?lang=en':'')));
    await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p,'ready');
    const kp = await webcrypto.subtle.generateKey({name:'X25519'},true,['deriveBits']);
    const epk = b64u(new Uint8Array(await webcrypto.subtle.exportKey('raw',kp.publicKey)));
    const card = {t:'elev',id:'5'.repeat(32),kind:'sudo',n:'6'.repeat(32),epk,ttl:120,tries:2,bad:1,
      cmd:'synthetic-check',why:lang==='zh'?'检查合成数据':'Check synthetic data',effect:''};
    await fake.send(card);
    await waitFor(p, `document.querySelector('#elev-bad')?.textContent.includes(${JSON.stringify(lang==='zh'?'手动输入':'autofill')})`);
    writeFileSync(`${out}/sudo-auth-${lang}.png`, await shoot(p, 'unused'));
    // Actual click: decline closes the card through a signed answer; never types a real password.
    await evaluate(p, `document.querySelector('#elev-deny').click()`);
    await fake.send({t:'elev_done',id:card.id,result:'denied'});
    await waitFor(p, `document.querySelector('#elev')?.hidden`);
    await fake.send({...card,id:'7'.repeat(32),bad:0});
    await waitFor(p, `!document.querySelector('#elev')?.hidden`);
    await fake.send({t:'elev_done',id:'7'.repeat(32),result:'done',code:1,summary:'synthetic-check: permission denied <email>'});
    await waitFor(p, `document.body.innerText.includes('synthetic-check: permission denied')`);
    const text=await evaluate(p, 'document.body.innerText');
    assert.ok(text.includes(lang==='zh'?'退出码 1':'exit code 1'));
    writeFileSync(`${out}/sudo-command-${lang}.png`, await shoot(p, 'unused'));
    // P585: the source name is data; the client supplies the localized Agent attribution.
    const title = 'Synthetic TB';
    const label = lang==='zh' ? '来自 Agent · Synthetic TB' : 'From Agent · Synthetic TB';
    const task=await fake.addTurn({k:'task',via:'same-owner',name:title,text:lang==='zh'?'检查合成数据服务':'Check the synthetic data service'}, lang==='zh'?'正在办理，敏感步骤会请你批准。':'Working on it. Sensitive steps require your approval.', 'open');
    await waitFor(p, `!document.querySelector('#toast')?.classList.contains('on')`);
    // While it runs, the other device's task is a background record (ADR-P0331; GAP-0394 brings only its finished reply back
    // to the main page, see p585.mjs): who sent it, their own words, the progress line.
    const running=await backgroundRecord(p,task.id,`${out}/task-${lang}.png`);
    assert.equal(running.source,label);
    assert.equal(running.input,lang==='zh'?'检查合成数据服务':'Check the synthetic data service');
    assert.ok(running.reply.endsWith(lang==='zh'?'正在办理，敏感步骤会请你批准。':'Working on it. Sensitive steps require your approval.'),running.reply);
    assert.equal(running.copied,running.reply);
    assert.equal(await evaluate(p,`document.getElementById('pg').textContent`),'0 / 0');
    await fake.updateTurn(task.id,{end:'failed',reply:{text:lang==='zh'?'任务未完成，请在接收设备查看状态。':'The task did not complete. Check the receiving device.'}});
    await waitFor(p,`document.querySelector('#silentList details[data-id="${task.id}"]') !== null`);
    const failed=await backgroundRecord(p,task.id);
    assert.equal(failed.source,label+(lang==='zh'?' · 需检查':' · Needs attention'),'a failed task is marked');
    assert.ok(failed.reply.endsWith(lang==='zh'?'任务未完成，请在接收设备查看状态。':'The task did not complete. Check the receiving device.'),failed.reply);
    assert.equal(p.problems.length,0,p.problems.join('\n'));
    await p.dispose();
  }
  console.log('PASS P528: ZH/EN authentication retry, signed decline, command failure summary; 6 screenshots');
} finally {
  if(browser) await browser.close();
  await fake.stop(); await web.stop();
}
