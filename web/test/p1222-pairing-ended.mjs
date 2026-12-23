// vr-cloud-red-popup-tail-1222 · a Same-owner comparison that ends any way leaves no digits on screen (Chromium, Noise fake host).
// `gone` already folded at once (0304 r2, test/p0304-any-signer.test.mjs); a round that timed out (peer_service.py expire_asks →
// result 'timeout') still repainted the ended card with its old six digits for six seconds. An ordinary friend question keeps its result.
import assert from 'node:assert/strict';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitState, waitFor, evaluate, sleep } from './browser.mjs';

const web = await startWebServer(), fake = await startFakeHost(), B = await launch();
const CODE = '482913', id = (n) => String(n).repeat(32);
let pass = 0;
const ask = (n, pq) => ({ id: id(n), tool: 'peer_question', summary: 'Synthetic question', state: 'open', ttl: 600, pq: { friend: 'fixture-peer', name: 'Other host', ...pq } });
try {
  for (const lang of ['zh', 'en']) {
    fake.reset(); fake.st.prefs = { appearance: { language: lang, theme: 'light' } };
    const p = await newPage(B, 390, 844, 'light', { allow: [web.url, fake.relay + '/'] });
    try {
      await navigate(p, fake.newPairing(web.url + '?lang=' + lang)); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
      await evaluate(p, `document.getElementById('a2hs-ok')?.click();document.getElementById('phone-env-dismiss')?.click()`);
      // every painted frame in which #sheet is up although the ask is no longer open is recorded, so a short flash counts as well
      await evaluate(p, `import('./js/snap.js').then(({S})=>{window.__S=S;window.__shown=[];const see=()=>{if(window.__id&&!S.asks.has(window.__id)&&document.body.dataset.sheet==='1')window.__shown.push(document.getElementById('sheet').innerText);requestAnimationFrame(see)};see()})`);
      for (const [n, result] of [[1, 'timeout'], [2, 'deny'], [3, 'gone']]) {
        await evaluate(p, `window.__id='';window.__shown=[]`);
        await fake.ask(ask(n, { pairing: true, same_owner: true, code: CODE, challenge: '0'.repeat(32) }));
        await waitFor(p, `document.body.dataset.sheet==='1'&&document.getElementById('sheet').innerText.replace(/\\s/g,'').includes('${CODE}')`);
        await evaluate(p, `window.__id='${id(n)}'`);
        await fake.askDone(id(n), result);
        await waitFor(p, `!window.__S.asks.has('${id(n)}')`);
        // not quiet: the owner reads once how it ended, instead of the card just vanishing
        const said = { timeout: { zh: '超时了，这条没回', en: 'Timed out; no reply' }, deny: { zh: '这条不回', en: 'No reply to this one' } }[result];
        if (said) await waitFor(p, `document.body.innerText.includes(${JSON.stringify(said[lang])})`);
        await sleep(300);   // a window for a wrong repaint; the frame sampler above sees any
        const s = await evaluate(p, `({sheet:document.body.dataset.sheet,hidden:document.getElementById('sheet').hidden,shown:window.__shown})`);
        assert.deepEqual(s, { sheet: '0', hidden: true, shown: [] }, `${lang} ${result}: the ended comparison is put away at once`); pass++;
      }
      // the rule is about comparisons only: another friend card still shows how it ended
      await evaluate(p, `window.__id=''`); await fake.ask(ask(4, { text: 'Synthetic words' })); await waitFor(p, `document.body.dataset.sheet==='1'`);
      await fake.askDone(id(4), 'timeout');
      await waitFor(p, `document.body.dataset.sheet==='1'&&document.getElementById('sheet').dataset.card==='p|${id(4)}'`); pass++;
      assert.deepEqual(p.problems, []);
    } finally { await p.dispose(); }
  }
  console.log('p1222-pairing-ended: PASS', pass);
} finally { await B.close(); await fake.stop(); await web.stop(); }
