// vr-cloud-recording-loss-1222 · a long recording is deleted only when its owner says so (real Chromium, fake microphone, real
// IndexedDB, Noise fake host). Every case is judged on its own, so a run before the fix says which of them lose a recording:
//   1  the 「恢复录音」 sheet pushed away by another one, closed, or left by navigating: still there, asked again; 「丢弃」 deletes
//   2  two real pages of one browser profile: what one page is recording, has in its tray or has put back is never cleared,
//      offered or discarded from the other; once that page is closed or crashed the other one gets it
//   3  the other places that dropped a recording nobody had discarded (the full list is in the ticket's PR)
//   4  what the owner is told: unpairing with an unsent recording on the phone, a take the system interrupted; and a message
//      still in the computer's queue when the page is reloaded
//   5  sent, then reloaded before the phone has deleted its copy, or before the answer came
// The words come from web/i18n (a copy of public/ with its two language modules written anew), so a dictionary change is tested
// without the built files.
// node p1222-rec-loss.mjs [case name part]
import assert from 'node:assert/strict';
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { startWebServer, PUBLIC_DIR } from './serve.mjs';
import { dictionaries } from '../build.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitFor, waitState, evaluate, key, rect, tap, cdp, sleep } from './browser.mjs';

const only = process.argv[2] || '';
const words = dictionaries(), publicDir = join(mkdtempSync(join(tmpdir(), 'aj-p1222-')), 'public');
cpSync(PUBLIC_DIR, publicDir, { recursive: true });
for (const [, lang, file] of readFileSync(join(publicDir, 'js/locale-assets.js'), 'utf8').matchAll(/^  (zh|en): .* : import\("\.\/([^"]+)"\)/gm))
  writeFileSync(join(publicDir, 'js', file), 'export default ' + JSON.stringify(words[lang]) + ';\n');
const web = await startWebServer({ publicDir }), B = await launch();
const URL_ = web.url + '?lang=zh';
let pass = 0; const failed = [];

const rows = (p, store) => evaluate(p, `new Promise((ok, no) => { const o = indexedDB.open('agentj-rec', 1);
  o.onupgradeneeded = () => { o.result.createObjectStore('takes', {keyPath: 'id'}); o.result.createObjectStore('chunks', {keyPath: ['take', 'seg', 'i']}); };
  o.onerror = () => no(o.error); o.onsuccess = () => { const g = o.result.transaction(['${store}']).objectStore('${store}').getAll();
    g.onsuccess = () => { o.result.close(); ok(g.result.map((x) => ({id: x.id || x.take, seg: x.seg, segs: x.segs}))); }; g.onerror = () => no(g.error); }; })`);
/** The messages with a recording that wait in the computer's queue (their own small database). */
const waiting = (p) => evaluate(p, `new Promise((ok) => { const o = indexedDB.open('agentj-recq', 1); o.onupgradeneeded = () => o.result.createObjectStore('sends', {keyPath: 'sid'});
  o.onsuccess = () => { const g = o.result.transaction(['sends']).objectStore('sends').getAllKeys(); g.onsuccess = () => { o.result.close(); ok(g.result); }; }; o.onerror = () => ok(null); })`);
const ids = async (p) => (await rows(p, 'takes')).map((t) => t.id).sort();
const chunks = async (p, id) => (await rows(p, 'chunks')).filter((c) => c.id === id).length;
const TITLE = '有没发出去的录音';
const asking = `!document.getElementById('confirm').hidden && document.getElementById('confirm-title').textContent === '${TITLE}'`;
const asked = (p, ms = 15000) => waitFor(p, asking, ms);
const click = (p, id) => evaluate(p, `document.getElementById('${id}').click()`);
const chips = (p, n, ms = 15000) => waitFor(p, `document.querySelectorAll('#tray .chip[data-st="ready"]').length === ${n}`, ms);
/** The start-up scan runs 0.8 s after `ready`; long enough after it for a busy machine to have decided. */
const scanned = () => sleep(3000);
const VIS = `(() => { window.__vis = 'visible'; Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => window.__vis});
  Object.defineProperty(document, 'hidden', {configurable: true, get: () => window.__vis !== 'visible'}); })()`;
const setVis = (v) => `(() => { window.__vis = '${v}'; document.dispatchEvent(new Event('visibilitychange')); })()`;
/** An earlier page's recording that was never sent: written by the page's own store, then the page goes away. */
const leave = async (p) => { const id = await evaluate(p, `(async () => { const r = await import('./js/longrec.js'); const id = await r.startTake('audio/webm');
  await r.addChunk(id, 0, 0, new Blob([new Uint8Array(4096)], {type: 'audio/webm'}), 4000); await r.closeSeg(id, 0, 4000); return id; })()`);
  await navigate(p, URL_); await waitState(p, 'ready'); return id; };
// One short tap locks (P341). Only the way into a recording here, so both halves are given to the page in one go: on a busy machine
// real touches can be dealt with over 500 ms apart, which is a hold and ends the take. (p182 and p205_rec tap with real touches.)
async function lock(p) {
  await evaluate(p, `(() => { const m = document.getElementById('mic'), r = m.getBoundingClientRect();
    for (const type of ['pointerdown', 'pointerup']) m.dispatchEvent(new PointerEvent(type, {pointerId: 91, pointerType: 'touch', isPrimary: true, button: 0, bubbles: true, cancelable: true,
      clientX: r.x + r.width / 2, clientY: r.y + r.height / 2})); })()`);
  await waitFor(p, `document.getElementById('mic').classList.contains('lock') && /^\\d+:\\d\\d$/.test(document.getElementById('pttTime').textContent)`, 8000);
}
const recording = (p) => evaluate(p, `!document.getElementById('ptt').hidden && document.getElementById('mic').classList.contains('lock')`);
/** The live take's row, once it has been written. */
async function liveId(p, before = []) { for (let i = 0; i < 100; i++) { const n = (await ids(p)).filter((x) => !before.includes(x)); if (n.length) return n[0]; await sleep(50); } throw new Error('no take row'); }
/** A second page of the SAME profile (cookies, IndexedDB, locks), in its own window as a Home Screen app would be. */
async function secondPage(p) {
  const { targetId } = await B.browser.send('Target.createTarget', { url: 'about:blank', browserContextId: p.ctx, newWindow: true });
  const q = cdp(`ws://127.0.0.1:${B.port}/devtools/page/${targetId}`); await q.ready;
  q.problems = []; q.targetId = targetId;
  await q.send('Page.enable'); await q.send('Runtime.enable');
  await q.send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await q.send('Emulation.setTouchEmulationEnabled', { enabled: true, maxTouchPoints: 5 });
  q.shut = async () => { q.close(); await B.browser.send('Target.closeTarget', { targetId }).catch(() => {}); await sleep(500); };
  return q;
}
const open = async (q) => { await navigate(q, URL_); await waitState(q, 'ready', 20000); };

const cases = [];
const check = (name, fn) => { if (!only || name.includes(only)) cases.push([name, fn]); };
async function run([name, fn]) {
  const fake = await startFakeHost(), opened = [];
  const p = await newPage(B, 390, 844, 'light', { touch: true, allow: [web.url, fake.relay + '/'] });
  try {
    await navigate(p, fake.newPairing(URL_)); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
    await fn(p, fake, async () => { const q = await secondPage(p); opened.push(q); return q; });
    assert.deepEqual(p.problems, []);
    pass++; console.log('ok   ' + name);
  } catch (e) { failed.push(name); console.log('FAIL ' + name + '\n     ' + String(e.message).split('\n').slice(0, 4).join('\n     ')); }
  finally { for (const q of opened) await q.shut().catch(() => {}); await p.dispose(); await fake.stop(); }
}

try {
  // ------------------------------------------------------------------------------------------------ 1. the sheet
  check('1a pushed away by another sheet: kept, and asked again once that one is answered', async (p) => {
    const id = await leave(p); await asked(p);
    await evaluate(p, `import('./js/settings.js').then((s) => { s.open(); document.getElementById('set-estop').click(); })`);   // a real sheet of the product
    await waitFor(p, `!document.getElementById('confirm').hidden && !(${asking})`, 5000);
    await sleep(800);
    assert.deepEqual(await ids(p), [id], 'the recording is still on the phone');
    assert.equal(await chunks(p, id), 1);
    assert.equal(await evaluate(p, asking), false, 'the recording sheet does not push the other one away in turn');
    await click(p, 'confirm-no');
    await asked(p);
    await click(p, 'confirm-yes'); await chips(p, 1);
  });
  check('1b closed with Escape: kept, and asked again after a reconnect and after a reload', async (p, fake) => {
    const id = await leave(p); await asked(p);
    await key(p, 'Escape'); await waitFor(p, `document.getElementById('confirm').hidden`, 5000); await sleep(500);
    assert.deepEqual(await ids(p), [id], 'closing the sheet is not an answer');
    fake.kick(); await asked(p, 25000);
    await key(p, 'Escape'); await waitFor(p, `document.getElementById('confirm').hidden`, 5000);
    await navigate(p, URL_); await waitState(p, 'ready'); await asked(p);
    assert.deepEqual(await ids(p), [id]);
  });
  check('1c the page is left while the sheet is open: kept and asked again', async (p) => {
    const id = await leave(p); await asked(p);
    await navigate(p, 'about:blank'); await navigate(p, URL_); await waitState(p, 'ready'); await asked(p);
    assert.deepEqual(await ids(p), [id]);
  });
  check('1d 「丢弃」 deletes it, for good', async (p) => {
    await leave(p); await asked(p);
    await click(p, 'confirm-no');
    for (let i = 0; i < 100 && (await ids(p)).length; i++) await sleep(50);
    assert.deepEqual([await rows(p, 'takes'), await rows(p, 'chunks')], [[], []]);
    await navigate(p, URL_); await waitState(p, 'ready'); await scanned();
    assert.equal(await evaluate(p, asking), false);
  });

  // ------------------------------------------------------------------------------------------------ 2. two pages, one profile
  check('2a another page opens in the first seconds of a recording: not cleared; the page crashes: recovered elsewhere', async (p, fake, second) => {
    const q = await second(); await open(q); await scanned();              // already open and past its first scan
    await lock(p);
    const id = await liveId(p);
    await navigate(q, URL_); await waitState(q, 'ready', 20000); await scanned();
    assert.equal(await recording(p), true, 'still recording');
    assert.deepEqual(await ids(q), [id], 'the other page left the live recording alone');
    assert.equal(await evaluate(q, asking), false, 'and does not offer it');
    for (let i = 0; i < 300 && await chunks(p, id) < 2; i++) await sleep(50);
    assert.ok(await chunks(p, id) >= 2, 'the recording goes on being stored');
    p.send('Page.crash').catch(() => {}); await sleep(1500);
    await navigate(q, URL_); await waitState(q, 'ready', 20000); await asked(q);
    await click(q, 'confirm-yes'); await chips(q, 1);
  });
  check('2b a recording that is already storing is not offered to (or discarded by) another page; closed: recovered there after a reconnect', async (p, fake, second) => {
    const q = await second();                                              // here the recording page is the one that is closed
    await open(q); await lock(q);
    const id = await liveId(q);
    for (let i = 0; i < 300 && await chunks(q, id) < 1; i++) await sleep(50);
    await navigate(p, URL_); await waitState(p, 'ready', 20000); await scanned();
    assert.equal(await evaluate(p, asking), false, 'the other page does not ask about a recording that is running');
    assert.equal(await recording(q), true); assert.deepEqual(await ids(p), [id]);
    await q.shut();
    fake.kick(); await asked(p, 25000);                                    // the page that stayed open asks at its next connection
    await click(p, 'confirm-yes'); await chips(p, 1);
  });
  check('2c a finished recording waiting in one page\'s tray is not offered to another page', async (p, fake, second) => {
    await evaluate(p, `localStorage.setItem('aj.test.segMs', '3000')`);
    await lock(p); await waitFor(p, `document.querySelectorAll('#tray .chip').length >= 1`, 15000); await sleep(700);
    const r = await rect(p, '#mic'); await tap(p, r.x, r.y);
    await waitFor(p, `document.getElementById('ptt').hidden && document.querySelectorAll('#tray .chip[data-st="ready"]').length >= 2`, 15000);
    const id = await liveId(p);
    const q = await second(); await open(q); await scanned();
    assert.equal(await evaluate(q, asking), false);
    assert.deepEqual(await ids(p), [id]);
  });
  check('2d both pages ask; put back in one, then 「丢弃」 in the other: the one in the tray stays', async (p, fake, second) => {
    const id = await leave(p); await asked(p);
    const q = await second(); await open(q); await asked(q);
    await click(p, 'confirm-yes'); await chips(p, 1);
    await click(q, 'confirm-no'); await sleep(1200);
    assert.deepEqual(await ids(p), [id], 'its stored copy is still there');
    assert.equal(await chunks(p, id), 1);
    await navigate(p, URL_); await waitState(p, 'ready'); await asked(p);
  });

  // ------------------------------------------------------------------------------------------------ 3. the other deletions
  check('3a held to talk, the page goes to the background: kept and asked about', async (p) => {
    await evaluate(p, VIS);
    const r = await rect(p, '#mic');
    await p.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: r.x, y: r.y }] });
    await waitFor(p, `/^0:0[2-9]$/.test(document.getElementById('pttTime').textContent)`, 10000);
    const id = await liveId(p);
    await evaluate(p, setVis('hidden')); await waitFor(p, `document.getElementById('ptt').hidden`, 5000); await sleep(1000);
    await p.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] }).catch(() => {});
    assert.deepEqual(await ids(p), [id], 'nobody cancelled it');
    await navigate(p, URL_); await waitState(p, 'ready'); await asked(p);
  });
  check('3b cancelled by its owner (✕ on the card): gone at once', async (p) => {
    await lock(p); await liveId(p); await sleep(1500);
    await click(p, 'pttCancel'); await waitFor(p, `document.getElementById('ptt').hidden`, 5000);
    for (let i = 0; i < 100 && (await ids(p)).length; i++) await sleep(50);
    assert.deepEqual([await rows(p, 'takes'), await rows(p, 'chunks')], [[], []]);
  });
  check('3c part 1 removed while part 2 has just begun: part 2 can still be recovered', async (p) => {
    const id = await evaluate(p, `(async () => { const r = await import('./js/longrec.js'); const b = () => new Blob([new Uint8Array(4096)], {type: 'audio/webm'});
      const id = await r.startTake('audio/webm'); await r.addChunk(id, 0, 0, b(), 4000); await r.closeSeg(id, 0, 4000);
      await r.dropSeg(id, 0); await r.addChunk(id, 1, 0, b(), 4000); return id; })()`);
    await navigate(p, URL_); await waitState(p, 'ready'); await asked(p);
    assert.deepEqual(await ids(p), [id]);
    await click(p, 'confirm-yes'); await chips(p, 1);
  });
  check('3d a queued message is taken back: its recording is stored again', async (p, fake) => {
    await leave(p); await asked(p); await click(p, 'confirm-yes'); await chips(p, 1);
    fake.st.sayMode = 'queued';
    const s = await rect(p, '#send'); await tap(p, s.x, s.y);
    await waitFor(p, `document.querySelectorAll('#tray .chip').length === 0`, 10000);
    for (let i = 0; i < 100 && (await ids(p)).length; i++) await sleep(50);
    assert.deepEqual(await ids(p), [], 'accepted by the computer: off the phone');
    await waitFor(p, `!document.getElementById('sayCancel').hidden && document.getElementById('sayCancel').dataset.mode === 'queued'`, 8000);
    await click(p, 'sayCancel');
    await chips(p, 1); await sleep(800);
    await navigate(p, URL_); await waitState(p, 'ready'); await asked(p);
    await click(p, 'confirm-yes'); await chips(p, 1);
  });
  check('3e the key cannot be read for a moment while the page looks for leftovers: nothing is purged', async (p) => {
    const id = await leave(p); await asked(p);
    // the very next page load: the store answers everything but the sealing key, once the scan runs
    const { identifier } = await p.send('Page.addScriptToEvaluateOnNewDocument', { source: `(() => { const g = IDBObjectStore.prototype.get;
      IDBObjectStore.prototype.get = function (k) { if (k === 'local') throw new DOMException('busy', 'UnknownError'); return g.call(this, k); }; })()` });
    await navigate(p, URL_); await waitState(p, 'ready'); await scanned();
    assert.deepEqual(await ids(p), [id], 'unreadable now is not empty');
    assert.equal(await chunks(p, id), 1);
    await p.send('Page.removeScriptToEvaluateOnNewDocument', { identifier });
    await navigate(p, URL_); await waitState(p, 'ready'); await asked(p);
    p.problems.length = 0;                                                 // the injected failure is allowed to be logged
  });
  check('3f the transcript does not fit the message box: the recording is kept', async (p) => {
    await evaluate(p, `(() => { const i = document.getElementById('input'); i.value = 'x'.repeat(19998); i.dispatchEvent(new Event('input')); })()`);
    await lock(p); const id = await liveId(p); await sleep(1500);
    await click(p, 'pttEnd');
    await waitFor(p, `document.getElementById('input').value.length === 20000`, 15000); await sleep(800);
    assert.deepEqual(await ids(p), [id]);
  });
  // ------------------------------------------------------------------------------------------------ 4. what the owner is told
  const T = (lang, k) => words[lang][k];
  const both = [['zh', /草稿、发过的话和还没发出去的录音也一起清掉/], ['en', /drafts, what you sent and any recording that has not been sent/]];
  const seeToast = (p, re, ms = 6000) => waitFor(p, `${re}.test([...document.querySelectorAll('#toast,#notice-fifo')].map((x) => x.textContent).join('|'))`, ms);
  const toasts = (p) => evaluate(p, `(() => { window.__said = []; const seen = () => { for (const x of document.querySelectorAll('#toast,#notice-fifo')) { const v = x.textContent.trim(); if (v && !window.__said.includes(v)) window.__said.push(v); } };
    new MutationObserver(seen).observe(document.body, {subtree: true, childList: true, characterData: true, attributes: true}); })()`);
  const said = async (p) => (await evaluate(p, `window.__said`)).join('|');
  const unpairText = async (p) => { await click(p, 'unpair');
    await waitFor(p, `!document.getElementById('confirm').hidden && document.getElementById('confirm-title').textContent === ${JSON.stringify(T('zh', 'menu.unpairTitle'))}`, 5000);
    return evaluate(p, `document.getElementById('confirm-text').textContent`); };
  const plain = (x) => x.replace(/`/g, '');
  check('4a unpairing says that an unsent recording goes too; without one the words are as before', async (p) => {
    assert.equal(plain(await unpairText(p)), plain(T('zh', 'menu.unpairText')), 'no recording: unchanged');
    await click(p, 'confirm-no');
    const id = await leave(p); await asked(p);
    await key(p, 'Escape'); await waitFor(p, `document.getElementById('confirm').hidden`, 5000);
    assert.match(await unpairText(p), both[0][1]);
    await click(p, 'confirm-no'); await sleep(500);
    assert.deepEqual(await ids(p), [id], 'not unpaired: nothing is cleared');
    await unpairText(p); await click(p, 'confirm-yes');
    for (let i = 0; i < 100 && (await ids(p)).length; i++) await sleep(50);
    assert.deepEqual(await ids(p), [], 'unpairing still clears it');
    for (const [l, re] of both) assert.match(T(l, 'menu.unpairTextRec') || '', re, l);
  });
  const hold = async (p) => { const r = await rect(p, '#mic');
    await p.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: r.x, y: r.y }] });
    await waitFor(p, `/^0:0[2-9]$/.test(document.getElementById('pttTime').textContent)`, 10000); return liveId(p); };
  check('4b held to talk, the window loses the press: says it is kept, not 「已取消」', async (p) => {
    await toasts(p); const id = await hold(p);
    await evaluate(p, `window.dispatchEvent(new Event('blur'))`);
    await waitFor(p, `document.getElementById('ptt').hidden`, 5000);
    await seeToast(p, /录音被打断，已经留在这台设备上/);
    assert.ok(!(await said(p)).includes('已取消'), await said(p));
    assert.deepEqual(await ids(p), [id]);
    assert.match(T('en', 'r.ptt.kept') || '', /kept on this device/);
  });
  check('4c held to talk, the page goes to the background: told on coming back', async (p) => {
    await evaluate(p, VIS); await toasts(p); await hold(p);
    await evaluate(p, setVis('hidden')); await waitFor(p, `document.getElementById('ptt').hidden`, 5000); await sleep(3000);
    assert.equal(await said(p), '', 'nobody is looking: it waits');
    await evaluate(p, setVis('visible'));
    await seeToast(p, /录音被打断，已经留在这台设备上/);
  });
  check('4k interrupted on a phone that cannot store it: straight into the tray, and never called kept', async (p) => {
    await evaluate(p, `(() => { const put = IDBObjectStore.prototype.put; IDBObjectStore.prototype.put = function (...a) { if (this.name === 'chunks') throw new DOMException('full', 'QuotaExceededError'); return put.apply(this, a); }; })()`);
    await toasts(p); const r = await rect(p, '#mic');
    await p.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: r.x, y: r.y }] });
    await waitFor(p, `/^0:0[2-9]$/.test(document.getElementById('pttTime').textContent)`, 10000);
    await evaluate(p, `window.dispatchEvent(new Event('blur'))`);
    await chips(p, 1); assert.ok(!(await said(p)).includes('留在这台设备'), await said(p));
    p.problems.length = 0;
  });
  check('4d cancelled by its owner: still 「已取消」', async (p) => {
    await toasts(p); await lock(p); await liveId(p); await sleep(1500);
    await click(p, 'pttCancel'); await seeToast(p, /已取消/); await sleep(800);
    assert.ok(!(await said(p)).includes('留在这台设备'), await said(p));
    assert.deepEqual(await ids(p), []);
  });
  // A message with a recording, accepted by the computer and waiting behind its running turn; then the page is reloaded.
  const queueIt = async (p, fake, note = '') => {
    await leave(p); await asked(p); await click(p, 'confirm-yes'); await chips(p, 1);
    if (note) await evaluate(p, `(() => { const i = document.getElementById('input'); i.value = '${note}'; i.dispatchEvent(new Event('input')); })()`);
    fake.st.sayMode = 'queued';
    const s = await rect(p, '#send'); await tap(p, s.x, s.y);
    await waitFor(p, `document.querySelectorAll('#tray .chip').length === 0`, 10000);
    for (let i = 0; i < 100 && (await ids(p)).length; i++) await sleep(50);
    assert.deepEqual(await ids(p), []); assert.equal(fake.st.queued.size, 1);
  };
  const reload = async (p) => { await navigate(p, URL_); await waitState(p, 'ready', 20000); };
  const CANCEL = `!document.getElementById('sayCancel').hidden && document.getElementById('sayCancel').dataset.mode === 'queued'`;
  check('4e queued, the page is reloaded, then taken back: the recording and the words return, and it can be sent', async (p, fake) => {
    await queueIt(p, fake, '看看这段'); await reload(p);
    await waitFor(p, CANCEL, 10000);
    assert.equal(await evaluate(p, asking), false, 'still queued: not a leftover');
    await click(p, 'sayCancel'); await chips(p, 1);
    assert.equal(await evaluate(p, `document.getElementById('input').value`), '看看这段');
    assert.equal((await ids(p)).length, 1, 'stored again');
    fake.st.sayMode = null;
    const n = fake.st.says.length, s = await rect(p, '#send'); await tap(p, s.x, s.y);
    for (let i = 0; i < 200 && fake.st.says.length === n; i++) await sleep(50);
    assert.equal(fake.st.says.at(-1).att.length, 1);
    await waitFor(p, `document.querySelectorAll('#tray .chip').length === 0`, 10000);
    await reload(p); await scanned();
    assert.equal(await evaluate(p, asking), false);
  });
  check('4f taken back while the page is away (the reload overtook the answer): asked about', async (p, fake) => {
    await queueIt(p, fake);
    await navigate(p, 'about:blank');
    const [[sid, q]] = fake.st.queued; fake.st.queued.delete(sid); for (const b of q.att) fake.st.staged.add(b);
    Object.assign(fake.st.turns.find((x) => x.id === q.turn), { end: 'stopped', card: { withdrawn: true } });
    await reload(p); await asked(p); await click(p, 'confirm-yes'); await chips(p, 1);
  });
  check('4g queued, reloaded, then the computer takes it: nothing is offered and no copy stays', async (p, fake) => {
    await queueIt(p, fake); await reload(p); await waitFor(p, CANCEL, 10000);
    const [[sid, q]] = fake.st.queued; fake.st.queued.delete(sid);
    await fake.updateTurn(q.turn, { end: 'done', reply: { text: '好' } });
    await waitFor(p, `!(${CANCEL})`, 8000); await sleep(800);
    await reload(p); await scanned();
    assert.equal(await evaluate(p, asking), false);
    assert.deepEqual(await waiting(p), []);
  });
  check('4h with a picture beside it: the reload leaves no 「取消」 that would lose the picture; stopped: the recording is asked about', async (p, fake) => {
    await leave(p); await asked(p); await click(p, 'confirm-yes'); await chips(p, 1);
    await evaluate(p, `(() => { const d = new DataTransfer(); d.items.add(new File(['abc'], 'a.txt', {type: 'text/plain'})); const i = document.getElementById('input');
      i.dispatchEvent(new ClipboardEvent('paste', {clipboardData: d, bubbles: true, cancelable: true})); })()`);
    await chips(p, 2);
    fake.st.sayMode = 'queued'; const s = await rect(p, '#send'); await tap(p, s.x, s.y);
    await waitFor(p, `document.querySelectorAll('#tray .chip').length === 0`, 10000); await sleep(800);
    await reload(p); await scanned();
    assert.equal(await evaluate(p, CANCEL), false);
    const [[sid, q]] = fake.st.queued; fake.st.queued.delete(sid);
    await fake.updateTurn(q.turn, { end: 'stopped' });
    await asked(p); await click(p, 'confirm-yes'); await chips(p, 1);
  });
  check('4i two pages: a message queued in one is not touched by the other; that page closed: taken back there', async (p, fake, second) => {
    const q = await second(); await open(q);
    await queueIt(q, fake); await reload(p); await scanned();
    assert.equal(await evaluate(p, CANCEL), false); assert.equal((await waiting(p)).length, 1);
    await q.shut(); await reload(p); await waitFor(p, CANCEL, 10000);
    await click(p, 'sayCancel'); await chips(p, 1);
  });
  check('4j removed from the queue by its owner: gone', async (p, fake) => {
    await queueIt(p, fake); await reload(p); await waitFor(p, CANCEL, 10000);
    const [[sid, q]] = fake.st.queued; fake.st.queued.delete(sid);
    await fake.updateTurn(q.turn, { end: 'stopped', card: { dropped: true } });
    await waitFor(p, `!(${CANCEL})`, 8000); await sleep(800);
    assert.deepEqual([await ids(p), await waiting(p)], [[], []]);
  });
  // ------------------------------------------------------------------------------------------------ 5. sent, and reloaded at once
  // The chip leaves the tray when the computer answers; the stored copy is deleted behind it. Here that deletion takes 5 s to
  // commit, so the reload always comes first and the browser throws the deletion away.
  const SLOW = `(() => { const del = IDBObjectStore.prototype.delete; IDBObjectStore.prototype.delete = function (k) { const s = this, end = performance.now() + 5000;
    if (s.name !== 'chunks' && s.name !== 'takes') return del.call(s, k);
    const spin = () => { if (performance.now() > end) del.call(s, k); else s.get('none').onsuccess = spin; }; if (s.name === 'chunks') { const g = s.get(['none', 0, 0]); g.onsuccess = function again() { if (performance.now() > end) del.call(s, k); else s.get(['none', 0, 0]).onsuccess = again; }; return g; } spin(); return s.get('none'); }; })()`;
  const DEAF = `Object.defineProperty(MessageEvent.prototype, 'data', {configurable: true, get() { return ''; }}); 0`;   // no answer reaches this page any more
  const press = async (p) => { const s = await rect(p, '#send'); await tap(p, s.x, s.y); };
  const said1 = async (fake, n) => { for (let i = 0; i < 400 && fake.st.says.length <= n; i++) await sleep(10); assert.equal(fake.st.says.length, n + 1); };
  const inTray = async (p) => { await leave(p); await asked(p); await click(p, 'confirm-yes'); await chips(p, 1); };
  const settled = async (p, fake, n) => { await reload(p); await scanned();
    assert.equal(await evaluate(p, asking), false, 'a recording that was sent is not asked about');
    assert.equal(await evaluate(p, `document.querySelectorAll('#tray .chip').length`), 0);
    assert.equal(fake.st.says.length, n, 'nor sent twice');
    for (let i = 0; i < 100 && (await ids(p)).length; i++) await sleep(50);
    assert.deepEqual([await rows(p, 'takes'), await rows(p, 'chunks'), await waiting(p)], [[], [], []], 'the deletion is made good'); };
  check('5a sent, and the page is reloaded before the deletion is committed: not asked, not sent again', async (p, fake) => {
    await inTray(p); await evaluate(p, SLOW); await press(p); await said1(fake, 0);
    await waitFor(p, `document.querySelectorAll('#tray .chip').length === 0`, 10000);
    await settled(p, fake, 1);
  });
  check('5b the same for a recording that was just taken back from the queue', async (p, fake) => {
    await queueIt(p, fake); await reload(p); await waitFor(p, CANCEL, 10000);
    await click(p, 'sayCancel'); await chips(p, 1);
    await evaluate(p, SLOW); fake.st.sayMode = null; const n = fake.st.says.length;
    await press(p); await said1(fake, n); await waitFor(p, `document.querySelectorAll('#tray .chip').length === 0`, 10000);
    await settled(p, fake, n + 1);
  });
  check('5c the computer took it, the page is reloaded before the answer: not asked', async (p, fake) => {
    await inTray(p); await evaluate(p, DEAF); await press(p); await said1(fake, 0); await sleep(500);
    p.problems.length = 0; await settled(p, fake, 1);
  });
  check('5d the computer queued it, the page is reloaded before the answer: not asked, and can still be taken back', async (p, fake) => {
    await inTray(p); fake.st.sayMode = 'queued';
    await evaluate(p, DEAF); await press(p); await said1(fake, 0); await sleep(500);
    p.problems.length = 0; await reload(p); await waitFor(p, CANCEL, 10000);
    assert.equal(await evaluate(p, asking), false);
    await click(p, 'sayCancel'); await chips(p, 1);
  });
  check('5e it never reached the computer (the connection is dead), then a reload: kept and asked about', async (p, fake) => {
    await inTray(p); await evaluate(p, `WebSocket.prototype.send = () => {}`); await press(p); await sleep(1500);
    assert.equal(fake.st.says.length, 0);
    await reload(p); await asked(p); await click(p, 'confirm-yes'); await chips(p, 1);
  });
  check('5f the computer refuses it, then a reload: kept and asked about', async (p, fake) => {
    await inTray(p); fake.st.sayWhy = 'no_agent'; await press(p); await said1(fake, 0); await sleep(500);
    assert.equal(await evaluate(p, `document.querySelectorAll('#tray .chip').length`), 1);
    await reload(p); await asked(p); await click(p, 'confirm-yes'); await chips(p, 1);
  });
  check('5h the answer is lost, it is sent again and was already there, waiting: followed in the queue, and can be taken back', async (p, fake) => {
    await inTray(p); fake.st.sayMode = 'queued';
    await evaluate(p, `(() => { const d = Object.getOwnPropertyDescriptor(MessageEvent.prototype, 'data'); window.__hear = () => Object.defineProperty(MessageEvent.prototype, 'data', d); ${DEAF}; })()`);
    await press(p); await said1(fake, 0); await sleep(500);
    await evaluate(p, `window.__hear(); 0`); fake.kick(); p.problems.length = 0;
    await waitFor(p, CANCEL, 30000); assert.equal(await evaluate(p, asking), false);
    assert.equal(fake.st.queued.size, 1); p.problems.length = 0;
    await click(p, 'sayCancel'); await chips(p, 1);
  });
  check('5g 「丢弃」, and a reload before the deletion is committed: not asked again', async (p, fake) => {
    await leave(p); await asked(p); await evaluate(p, SLOW); await click(p, 'confirm-no'); await waitFor(p, `document.getElementById('confirm').hidden`, 5000); await sleep(300);
    await settled(p, fake, 0);
  });
  // each case has its own profile and host, so three at a time do not see each other
  const next = async () => { while (cases.length) await run(cases.shift()); };
  await Promise.all([next(), next(), next()]);
} finally { await B.close(); await web.stop(); rmSync(join(publicDir, '..'), { recursive: true, force: true }); }
console.log(`p1222-rec-loss: ${pass} passed, ${failed.length} failed`);
process.exitCode = failed.length ? 1 : 0;
