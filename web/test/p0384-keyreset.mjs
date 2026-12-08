// 0.30.84 M4 (queue #077 / #079, port of f87535d63e): a device key record that is present but unusable (store.js
// StorageError 'device-unusable') turns the error page's one button into 「重置本机密钥」. Only after the owner confirms in the
// shared confirm sheet does store.resetDeviceIdentity() re-check and delete this page's broken key + pairing record; the page
// reloads as an unpaired browser and pairs again through the normal pairing screen.
// Real page (real app.js / store.js / IndexedDB) against fakehost.mjs; every record is synthetic and local. Cases:
//   unusable → reset entry · cancel = no change · confirm = reset, sealed draft + install id kept, marker cleared, pairs again
//   negative controls: open timeout and failed read → the ordinary reload page, nothing deleted; usable key → chat
//   direct calls: usable / absent → refused, nothing deleted · two tabs: the second tab's reset refuses after the first
//   · another seat's database is untouched
//   node web/test/p0384-keyreset.mjs                        checks + after-*.png
//   P0384_BEFORE=<public/ of the base tree> node …/p0384-keyreset.mjs   before-*.png of the same broken record (no checks)
//   P0384_OUT=<dir> overrides the shot folder (default reports/qa/p0384/keyreset)
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, cdp, newPage, navigate, waitState, waitFor, evaluate, shoot, sleep } from './browser.mjs';

const BEFORE = process.env.P0384_BEFORE || '', TAG = BEFORE ? 'before' : 'after';
const out = process.env.P0384_OUT || 'reports/qa/p0384/keyreset';
mkdirSync(out, { recursive: true });
const web = await startWebServer(BEFORE ? { publicDir: BEFORE } : {});
const fake = await startFakeHost(), browser = await launch();
const J = JSON.stringify, results = [], shots = [];
const OTHER_SEAT_DB = 'agentjarvis@abcdefgh';
const WORDS = { zh: { reset: '重置本机密钥', title: '重置本机密钥？', retry: '重试', noStore: '没法在这台设备上保存设备密钥' },
  en: { reset: "Reset this device's key", title: "Reset this device's key?", retry: 'Try again', noStore: "Couldn't save the device key" } };

// Test-only hook, installed before the page's own scripts: localStorage 'aj.test.idb' = 'hang' → the page's database never
// opens (store.js open-timeout); 'fail' → every read of the device key throws (a failed transaction). Unset: untouched.
const HOOK = `(() => {
  let mode = null; try { mode = localStorage.getItem('aj.test.idb'); } catch {}
  const raw = IDBFactory.prototype.open; window.__ajRawOpen = (name, v) => raw.call(indexedDB, name, v);   // the test's own reads
  if (mode === 'hang') { const open = IDBFactory.prototype.open; IDBFactory.prototype.open = function (name, v) {
    return name === 'agentjarvis' ? {} : open.call(this, name, v); }; }
  if (mode === 'fail') { const get = IDBObjectStore.prototype.get; IDBObjectStore.prototype.get = function (k) {
    if (k === 'device' || k === 'device2') throw new DOMException('synthetic read failure', 'DataError'); return get.call(this, k); }; }
  if (mode === 'nosupport') { SubtleCrypto.prototype.unwrapKey = function () { return Promise.reject(new DOMException('synthetic', 'NotSupportedError')); }; }
})()`;
// The records of one database, each as a comparable fingerprint (CryptoKeys by presence, bytes by value).
const SNAP = (db) => `new Promise((res, rej) => { const r = __ajRawOpen(${J(db)}); r.onupgradeneeded = () => r.result.createObjectStore('kv');
  r.onerror = () => rej(r.error); r.onsuccess = () => { const d = r.result, tx = d.transaction('kv', 'readonly'), st = tx.objectStore('kv'), o = {};
  const hex = (v) => (v instanceof ArrayBuffer || ArrayBuffer.isView(v)) ? Array.from(new Uint8Array(v.buffer ?? v, v.byteOffset ?? 0, v.byteLength), b => b.toString(16).padStart(2,'0')).join('') : null;
  const fp = (v) => v === null || typeof v !== 'object' ? J0(v) : J0(Object.keys(v).sort().map(k => [k, v[k] instanceof CryptoKey ? 'key:' + v[k].algorithm.name : hex(v[k]) ?? (typeof v[k] === 'object' ? 'obj' : v[k])]));
  const J0 = JSON.stringify;
  const q = st.openCursor(); q.onsuccess = () => { const c = q.result; if (c) { o[c.key] = fp(c.value); c.continue(); } };
  tx.oncomplete = () => { d.close(); res(o); }; tx.onerror = () => { d.close(); rej(tx.error); }; }; })`;
// Break this page's device key: the stored record stays (same public key), its private half is gone → present, unusable.
const BREAK = (db) => `new Promise((res, rej) => { const r = __ajRawOpen(${J(db)}); r.onupgradeneeded = () => r.result.createObjectStore('kv');
  r.onsuccess = () => { const d = r.result, tx = d.transaction('kv', 'readwrite'), st = tx.objectStore('kv');
    const a = st.get('device'), b = st.get('device2');
    b.onsuccess = () => { const rec = a.result || b.result; const pub = rec ? rec.pub : new Uint8Array(32).fill(9);
      st.delete('device2'); st.put({ pub, broken: true }, 'device'); };
    tx.oncomplete = () => { d.close(); res(true); }; tx.onerror = () => { d.close(); rej(tx.error); }; }; r.onerror = () => rej(r.error); })`;
const errorView = (p) => evaluate(p, `(() => { const v = document.getElementById('error-view'), b = document.getElementById('retry');
  return { shown: !v.hidden && v.getClientRects().length > 0, text: document.getElementById('error-text').textContent, button: b.textContent, action: b.dataset.action }; })()`);
const setFlag = (p, v) => evaluate(p, v ? `localStorage.setItem('aj.test.idb', ${J(v)})` : `localStorage.removeItem('aj.test.idb')`);
async function load(p, url) { await navigate(p, 'about:blank'); await navigate(p, url); }
async function shot(p, name) { await sleep(400); writeFileSync(join(out, name + '.png'), await shoot(p)); shots.push(name + '.png'); }
async function pair(p, lang) {
  await load(p, fake.newPairing(web.url + '?lang=' + lang)); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
  await evaluate(p, `(()=>{for(const id of ['phone-env-dismiss','a2hs-ok','confirm-no']){const b=document.getElementById(id);if(b?.offsetParent)b.click()}return true})()`);
}
async function page(width, theme, lang) {
  fake.reset(); fake.st.prefs = { appearance: { language: lang, theme } };
  const p = await newPage(browser, width, width === 390 ? 844 : 900, theme, { touch: width === 390, allow: [web.url, fake.relay + '/'] });
  await p.send('Page.addScriptToEvaluateOnNewDocument', { source: HOOK });
  return p;
}
/** A second tab in the same browser context (same IndexedDB / localStorage) — a second tab of the same page. */
async function secondTab(p, width, theme) {
  const { targetId } = await browser.browser.send('Target.createTarget', { url: 'about:blank', browserContextId: p.ctx });
  const q = cdp(`ws://127.0.0.1:${browser.port}/devtools/page/${targetId}`); await q.ready;
  q.problems = []; await q.send('Page.enable'); await q.send('Runtime.enable');
  await q.send('Emulation.setDeviceMetricsOverride', { width, height: 844, deviceScaleFactor: 1, mobile: width < 500 });
  await q.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: theme }] });
  await q.send('Page.addScriptToEvaluateOnNewDocument', { source: HOOK });
  q.dispose = async () => { q.close(); await browser.browser.send('Target.closeTarget', { targetId }).catch(() => {}); };
  return q;
}
async function clickYes(p) {
  const reloaded = p.waitFor('Page.loadEventFired', 15000);
  await evaluate(p, `(()=>{document.getElementById('confirm-yes').click();return true})()`);
  await reloaded; await sleep(400);
}
const ok = (name, extra = {}) => { results.push({ case: name, ok: true, ...extra }); console.log('ok', name); };

try {
  // ---------------------------------------------------------------- the broken record, the page, the sheet (390 / 1440 × light / dark)
  for (const [width, theme, lang] of [[390, 'light', 'zh'], [390, 'dark', 'zh'], [1440, 'light', 'zh'], [1440, 'dark', 'zh'], [390, 'dark', 'en']]) {
    const tag = `${width}-${theme}-${lang}`, W = WORDS[lang];
    const p = await page(width, theme, lang);
    try {
      await pair(p, lang);
      await evaluate(p, `import('./js/store.js').then(m => m.putSealed('draft', { text: 'p0384 sealed draft' })).then(() => true)`);
      const paired = await evaluate(p, SNAP('agentjarvis'));
      assert.ok(paired.host && paired.sign && paired.draft && paired.local && paired.iid, `${tag}: a paired page holds its records`);
      await evaluate(p, BREAK('agentjarvis'));
      const broken = await evaluate(p, SNAP('agentjarvis'));
      await load(p, web.url + '?lang=' + lang);
      await waitFor(p, `!document.getElementById('error-view').hidden`, 20000);
      const ev = await errorView(p);
      await shot(p, `${TAG}-error-${tag}`);
      // the page is longer than a phone screen: its bottom too (every scroller that can move), then back to the top
      const SCROLL = (y) => `(()=>{for(const e of [document.scrollingElement, ...document.querySelectorAll('body *')]) if (e && e.scrollHeight > e.clientHeight + 1) e.scrollTop = ${y}; return true})()`;
      if (width === 390) { await evaluate(p, SCROLL(1e6)); await shot(p, `${TAG}-error-${tag}-bottom`); await evaluate(p, SCROLL(0)); }
      if (BEFORE) { results.push({ case: 'before ' + tag, ...ev }); continue; }
      assert.equal(ev.button, W.reset, `${tag}: the error page's button is the reset entry`);
      assert.equal(ev.action, 'keyreset');
      const btn = await evaluate(p, `(()=>{const b=document.getElementById('retry'),r=b.getBoundingClientRect(),c=getComputedStyle(b);return{w:r.width,h:r.height,l:r.left,r:innerWidth-r.right,bg:c.backgroundColor,fg:c.color,rows:document.querySelectorAll('#error-view .ajrow').length,buttons:document.querySelectorAll('#error-view .ajrow button').length}})()`);
      // the error page's own layout is unchanged from 0.30.83 (its button row sits 19 px from a 390 px edge): only the label moves
      assert.ok(btn.h >= 44 && btn.l >= 16 && btn.r >= 16, `${tag}: 44 px target inside the page gutters ${J(btn)}`);
      assert.deepEqual([btn.rows, btn.buttons], [1, 1], `${tag}: no new row or button on the error page`);

      // cancel = nothing changes
      await evaluate(p, `(()=>{document.getElementById('retry').click();return true})()`);
      await waitFor(p, `!document.getElementById('confirm').hidden`);
      assert.equal(await evaluate(p, `document.getElementById('confirm-title').textContent`), W.title);
      const sheet = await evaluate(p, `(()=>{const b=document.querySelector('#confirm>.box').getBoundingClientRect(),y=getComputedStyle(document.getElementById('confirm-yes'));return{w:Math.round(b.width),cx:Math.round(b.left+b.width/2-innerWidth/2),yesBg:y.backgroundColor,yesFg:y.color}})()`);
      if (width >= 1440) assert.ok(sheet.w <= 480 && Math.abs(sheet.cx) <= 2, `${tag}: the sheet is capped and centred ${J(sheet)}`);
      assert.equal(sheet.yesBg, 'rgb(250, 249, 245)', `${tag}: the confirm action is solid Lotion, never red`);
      await shot(p, `${TAG}-confirm-${tag}`);
      await evaluate(p, `(()=>{document.getElementById('confirm-no').click();return true})()`);
      await waitFor(p, `document.getElementById('confirm').hidden`);
      await sleep(300);
      assert.deepEqual(await evaluate(p, SNAP('agentjarvis')), broken, `${tag}: cancel deletes nothing`);
      assert.equal((await errorView(p)).action, 'keyreset', `${tag}: still on the reset page after cancel`);
      ok('cancel = no change ' + tag);

      // confirm = reset, reload, the pairing screen; sealed draft + install id kept; the marker cleared (no "data cleared" note)
      await evaluate(p, `(()=>{document.getElementById('retry').click();return true})()`);
      await waitFor(p, `!document.getElementById('confirm').hidden`);
      await clickYes(p);
      await waitState(p, 'idle', 15000);
      const after = await evaluate(p, SNAP('agentjarvis'));
      assert.equal(after.host, undefined, `${tag}: the pairing record is gone`);
      assert.notEqual(after.device, broken.device, `${tag}: the broken key record is gone (a fresh key replaces it on load)`);
      for (const k of ['draft', 'local', 'iid']) assert.equal(after[k], broken[k], `${tag}: ${k} kept`);
      assert.equal(await evaluate(p, `import('./js/store.js').then(m => m.readSealed('draft')).then(d => d && d.text)`), 'p0384 sealed draft', `${tag}: the sealed draft still opens`);
      assert.equal(await evaluate(p, `document.getElementById('pair-wiped').hidden`), true, `${tag}: no "browser cleared its data" note`);
      assert.equal(await evaluate(p, `localStorage.getItem('aj.paired')`), null, `${tag}: paired marker cleared`);
      ok('confirm = reset to the pairing screen ' + tag);
      if (width === 390 && theme === 'light') await shot(p, `${TAG}-pairing-${tag}`);
      await pair(p, lang);
      ok('pairs again ' + tag);
    } finally { await p.dispose(); }
  }

  if (!BEFORE) {
    // ---------------------------------------------------------------- negative controls: timeout, failed read, usable key
    {
      const p = await page(390, 'light', 'zh');
      try {
        await pair(p, 'zh');
        // usable key: a reload resumes, never the error page
        await load(p, web.url + '?lang=zh'); await waitState(p, 'ready', 15000);
        assert.equal((await errorView(p)).shown, false); ok('usable key → chat, no reset entry');
        const usable = await evaluate(p, SNAP('agentjarvis'));
        await assert.rejects(evaluate(p, `import('./js/store.js').then(m => m.resetDeviceIdentity())`), /reset-refused/);
        assert.deepEqual(await evaluate(p, SNAP('agentjarvis')), usable, 'a direct reset of a usable key deletes nothing');
        ok('direct reset of a usable key refused');

        // security review L1: X25519 unsupported right now ≠ broken key. A real, valid wrapped (device2) record — the form
        // WebKit stores — is planted; with unwrapKey refusing as NotSupportedError the page must show error.noCrypto, never the
        // reset, and delete nothing (before the fix this exact state offered 「重置本机密钥」).
        await evaluate(p, `(async () => { const kp = await crypto.subtle.generateKey({ name: 'X25519' }, true, ['deriveBits']);
          const pub = new Uint8Array(await crypto.subtle.exportKey('raw', kp.publicKey)), iv = crypto.getRandomValues(new Uint8Array(12));
          const kek = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['wrapKey', 'unwrapKey']);
          const ct = new Uint8Array(await crypto.subtle.wrapKey('pkcs8', kp.privateKey, kek, { name: 'AES-GCM', iv }));
          return await new Promise((res, rej) => { const r = __ajRawOpen('agentjarvis'); r.onerror = () => rej(r.error);
            r.onsuccess = () => { const d = r.result, tx = d.transaction('kv', 'readwrite'), st = tx.objectStore('kv');
              st.delete('device'); st.put({ v: 2, pub, iv, ct, kek }, 'device2'); tx.oncomplete = () => { d.close(); res(true); }; }; }); })()`);
        const wrapped = await evaluate(p, SNAP('agentjarvis'));
        await setFlag(p, 'nosupport');
        await load(p, web.url + '?lang=zh');
        await waitFor(p, `!document.getElementById('error-view').hidden`, 30000);
        const ns = await errorView(p);
        assert.notEqual(ns.action, 'keyreset', 'unsupported crypto never offers the reset');
        // ios-camera-pair-0313: error.noCrypto now has per-platform words (this touch page reads as Android) — any of the family
        assert.ok(/不支持(需要|配对要用)的加密算法/.test(ns.text), `unsupported crypto shows error.noCrypto, got ${ns.text}`);
        await assert.rejects(evaluate(p, `import('./js/store.js').then(m => m.resetDeviceIdentity())`), /NotSupported|reset-refused/);
        await setFlag(p, null);
        assert.deepEqual(await evaluate(p, SNAP('agentjarvis')), wrapped, 'unsupported crypto: nothing deleted');
        ok('unsupported crypto → no-crypto page, no reset entry, wrapped key kept');

        await evaluate(p, BREAK('agentjarvis'));
        const broken = await evaluate(p, SNAP('agentjarvis'));
        for (const [mode, want] of [['hang', 'open-timeout'], ['fail', 'failed read']]) {
          await setFlag(p, mode);
          await load(p, web.url + '?lang=zh');
          await waitFor(p, `!document.getElementById('error-view').hidden`, 60000);
          const ev = await errorView(p);
          assert.equal(ev.action, 'reload', `${want}: the ordinary reload page`);
          assert.equal(ev.button, WORDS.zh.retry);
          assert.ok(ev.text.includes(WORDS.zh.noStore), `${want}: the storage line, got ${ev.text}`);
          await assert.rejects(evaluate(p, `import('./js/store.js').then(m => m.resetDeviceIdentity())`), /StorageError|storage:/, `${want}: a direct reset refuses`);
          if (mode === 'hang') await shot(p, `${TAG}-negative-timeout-390-light-zh`);
          await setFlag(p, null);
          assert.deepEqual(await evaluate(p, SNAP('agentjarvis')), broken, `${want}: nothing deleted`);
          ok(`${want} → reload page, no reset entry, nothing deleted`);
        }
        // the record is still the same broken one: without the fault the reset entry is back
        await load(p, web.url + '?lang=zh');
        await waitFor(p, `!document.getElementById('error-view').hidden`, 20000);
        assert.equal((await errorView(p)).action, 'keyreset'); ok('after the faults the reset entry is back');
      } finally { await p.dispose(); }
    }

    // ---------------------------------------------------------------- absent: a fresh browser, direct reset refuses
    {
      const p = await page(390, 'light', 'zh');
      try {
        await load(p, web.url + '?lang=zh'); await waitState(p, 'idle', 15000);
        await evaluate(p, `new Promise(r => { const q = __ajRawOpen('agentjarvis'); q.onsuccess = () => { const d = q.result, tx = d.transaction('kv','readwrite'); tx.objectStore('kv').delete('device'); tx.objectStore('kv').delete('device2'); tx.oncomplete = () => { d.close(); r(true); }; }; })`);
        await assert.rejects(evaluate(p, `import('./js/store.js').then(m => m.resetDeviceIdentity())`), /reset-refused/);
        ok('direct reset with no key record refused');
      } finally { await p.dispose(); }
    }

    // ---------------------------------------------------------------- two tabs + another seat's database
    {
      const p = await page(390, 'dark', 'zh');
      let q;
      try {
        await pair(p, 'zh');
        // another seat's own database (P545: "agentjarvis@<seat id>") with a broken record of its own
        await evaluate(p, `new Promise((res, rej) => { const r = __ajRawOpen(${J(OTHER_SEAT_DB)}, 1); r.onupgradeneeded = () => r.result.createObjectStore('kv');
          r.onsuccess = () => { const d = r.result, tx = d.transaction('kv','readwrite'), st = tx.objectStore('kv');
            st.put({ pub: new Uint8Array(32).fill(7), broken: true }, 'device'); st.put({ relay: 'ws://127.0.0.1:1', channel: 'seat-fixture', approved: true }, 'host'); st.put('seat-iid', 'iid');
            tx.oncomplete = () => { d.close(); res(true); }; }; r.onerror = () => rej(r.error); })`);
        const seatBefore = await evaluate(p, SNAP(OTHER_SEAT_DB));
        await evaluate(p, BREAK('agentjarvis'));
        await load(p, web.url + '?lang=zh');
        await waitFor(p, `!document.getElementById('error-view').hidden`, 20000);
        q = await secondTab(p, 390, 'dark');
        await navigate(q, web.url + '?lang=zh');
        await waitFor(q, `!document.getElementById('error-view').hidden && document.getElementById('retry').dataset.action === 'keyreset'`, 20000);
        // both tabs show the entry; tab 1 resets first, then tab 2 confirms on its stale screen
        await evaluate(q, `(()=>{document.getElementById('retry').click();return true})()`);
        await waitFor(q, `!document.getElementById('confirm').hidden`);
        await evaluate(p, `(()=>{document.getElementById('retry').click();return true})()`);
        await waitFor(p, `!document.getElementById('confirm').hidden`);
        await clickYes(p);
        await waitState(p, 'idle', 15000);
        const fresh = await evaluate(p, SNAP('agentjarvis'));
        assert.ok(fresh.device && !/broken/.test(fresh.device), 'tab 1 made a fresh key after its reset');
        await clickYes(q);                            // refused (the key is usable now): reload shows the truth, deletes nothing
        await waitState(q, 'idle', 15000);
        assert.deepEqual(await evaluate(p, SNAP('agentjarvis')), fresh, "tab 2's late reset deletes nothing of tab 1's fresh key");
        assert.deepEqual(await evaluate(p, SNAP(OTHER_SEAT_DB)), seatBefore, "another seat's database is untouched");
        ok('two tabs: the second reset refuses; other seat untouched');
        await pair(p, 'zh');
        ok('pairs again after the two-tab reset');
      } finally { if (q) await q.dispose(); await p.dispose(); }
    }
  }
} finally {
  writeFileSync(join(out, `${TAG}-results.json`), J({ results, shots }, null, 1) + '\n');
  await browser.close(); await fake.stop(); await web.stop();
}
console.log(`${BEFORE ? 'CAPTURED' : 'PASS'} p0384 keyreset: ${results.length} cases, ${shots.length} shots → ${out}`);
