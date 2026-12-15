// Browser-owned passkey prompts must end with their card, including a decision on a different device.
import assert from 'node:assert/strict';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitState, waitFor, evaluate, sleep, rect, tap } from './browser.mjs';
const web = await startWebServer({port:0}), host = await startFakeHost(), browser = await launch();
try {
  const p = await newPage(browser,1440,900,'dark',{allow:[web.url,host.relay+'/']});
  await navigate(p, host.newPairing(web.url+'?lang=zh'));
  await waitState(p,'awaiting-approval'); await host.approve(); await waitState(p,'ready');
  await evaluate(p,`document.querySelector('#a2hs-ok')?.click();document.querySelector('#phone-env-dismiss')?.click();
    window.pending=[]; navigator.credentials.get=({signal,publicKey})=>new Promise((resolve,reject)=>{
      pending.push({signal,publicKey,resolve});
      signal?.addEventListener('abort',()=>reject(new DOMException('closed','AbortError')));
    });true`);
  for (const [i,result] of ['allow','deny'].entries()) {
    const id = String(i+1).repeat(32);
    await host.ask({id,tool:'Bash',summary:'ls -l ~/work',ttl:120,passkey_required:true,fa:'Y3JlZC0x',fa_s:'local',fa_ch:Buffer.alloc(32,5).toString('base64url')});
    await waitFor(p,"document.body.dataset.sheet==='1' && document.querySelector('#apprAllow')?.offsetWidth>0");
    await sleep(350); const b = await rect(p,"#apprAllow"); await tap(p,b.x,b.y);
    await waitFor(p,'pending.length==='+ (i+1));
    await host.askDone('f'.repeat(32),'deny'); await sleep(120);
    assert.equal(await evaluate(p,'!!pending.at(-1).signal?.aborted'),false);
    assert.equal(await evaluate(p,'pending.at(-1).publicKey.userVerification'),'required');
    await host.askDone(id,result); await sleep(350);
    assert.equal(await evaluate(p,'!!pending.at(-1).signal?.aborted'),true,'close system prompt on '+result);
    assert.equal(await evaluate(p,"document.body.dataset.sheet==='1'"),false,'close confirmation card');
    assert.equal(host.log.some(m=>['answer','approval_review'].includes(m.t)),false);
  }
  // Some providers finish the assertion even after an abort. Drop it in the browser.
  for (const [kind,event] of [['elev','elev_progress'], ['elev','elev_done'], ['sout','secret_out_done'], ['peer','pk_peer_close']]) {
    const id = '3'.repeat(32);
    await evaluate(p, `(async()=>{
      const f = await import('./js/faceid.js'), v = await import('./js/vault.js');
      navigator.credentials.get=({signal})=>new Promise(resolve=>pending.push({signal,resolve}));
      const key='${kind}:${id}', args=[f.forCard(new Uint8Array(32),key),'Y3JlZC0x'];
      const req='${kind}'==='elev' ? v.assertPrf(...args,new Uint8Array(32),null) : f.approve(...args);
      window.result=req.then(()=>'stale',e=>e.name);
    })()`);
    await host.askDone(id,'deny'); await sleep(120);
    assert.equal(await evaluate(p,'pending.at(-1).signal.aborted'),false);
    await host.send({t:event,id,state:'running',phase:'started',result:'denied'});
    await waitFor(p,'pending.at(-1).signal.aborted');
    assert.equal(await evaluate(p,'pending.at(-1).resolve({});window.result'),'CardEnded');
  }
  await p.dispose();
} finally { await browser.close(); await host.stop(); await web.stop(); }
console.log('p0320 settled PASS');
