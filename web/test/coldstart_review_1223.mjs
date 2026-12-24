// vr-cloud-coldstart-review-1223 — independent security review of the cold-start self-recovery (PR #68). The whole page against
// the repository's fake computer, with the network and the local store in an attacker's (or a bad day's) hands. Every line says
// what a safe page must do: PASS = it does, FAIL = reproduced. Report: .jarvis/SECURITY-coldstart-review-1223.md.
// Not a *.test.mjs file on purpose: until the findings are fixed the F lines are red.
//   AJ_TEST_WEB_PUBLIC=<public/ of the page under review> node web/test/coldstart_review_1223.mjs [webkit|chromium] [scenario …]
//   AJ_PLAYWRIGHT_MODULE=<node_modules/playwright>
import {createRequire} from 'node:module';
import {startFakeHost} from './fakehost.mjs';
import {startWebServer, PUBLIC_DIR} from './serve.mjs';

const PW = createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE || '/tmp/aj-webmcp-playwright/node_modules/playwright');
const PUB = process.env.AJ_TEST_WEB_PUBLIC || PUBLIC_DIR;
const web = await startWebServer({publicDir: PUB});
const base = web.url.replace('127.0.0.1', 'localhost');
const engine = ['webkit', 'chromium'].includes(process.argv[2]) ? process.argv[2] : 'chromium';
const only = process.argv.slice(2).filter((x) => x !== engine);
const {seatId} = await import('../public/js/seats.js');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** Before the page's own code. window.__f = faults, switched while the page runs (a page starts with addInitScript's `start`). */
function saboteur(start) {
  const f = window.__f = {open: false, putHost: false, delHost: false, keygen: false, ...start}, T = window.__t = {opens: [], sockets: [], keys: 0, hostGets: 0, hostPuts: 0, hostDels: 0};
  window.AudioContext = window.webkitAudioContext = window.Audio = undefined;
  const lost = () => new DOMException('Connection to Indexed Database server lost', 'UnknownError');
  const open = IDBFactory.prototype.open;
  IDBFactory.prototype.open = function (name, v) {
    const main = name.startsWith('agentjarvis');
    if (main) T.opens.push(Math.round(performance.now()));
    if (!main || !f.open || (f.rootOnly && location.pathname !== '/')) return open.call(this, name, v);
    const r = {error: lost()};
    setTimeout(() => r.onerror?.({target: r, preventDefault() {}}), 0); return r;
  };
  const put = IDBObjectStore.prototype.put, del = IDBObjectStore.prototype.delete;
  IDBObjectStore.prototype.put = function (v, k) {
    if (k === 'host') { T.hostPuts++; if (f.putHost) throw lost(); }
    return put.call(this, v, k);
  };
  const get = IDBObjectStore.prototype.get;
  IDBObjectStore.prototype.get = function (k) {
    if (k === 'host') { T.hostGets++; if (f.getHost) throw lost(); }
    return get.call(this, k);
  };
  IDBObjectStore.prototype.delete = function (k) {
    if (k === 'host') { T.hostDels++; if (f.delHost) throw lost(); }
    return del.call(this, k);
  };
  const gen = SubtleCrypto.prototype.generateKey;
  SubtleCrypto.prototype.generateKey = function (alg, ...a) {
    if (alg.name === 'X25519') { T.keys++; if (f.keygen) return Promise.reject(new DOMException('refused', 'OperationError')); }
    return gen.call(this, alg, ...a);
  };
  const WS = window.WebSocket;
  window.WebSocket = class extends WS { constructor(...a) { super(...a); T.sockets.push(Math.round(performance.now())); } };
  let vis = null;
  for (const [k, on] of [['visibilityState', (h) => (h ? 'hidden' : 'visible')], ['hidden', (h) => h]]) {
    const d = Object.getOwnPropertyDescriptor(Document.prototype, k);
    Object.defineProperty(Document.prototype, k, {configurable: true, get() { return vis === null ? d.get.call(this) : on(vis); }});
  }
  window.__vis = (hidden) => { vis = hidden; document.dispatchEvent(new Event('visibilitychange')); };
}
const until = (page, want, ms = 15000) => page.waitForFunction((w) => window.__ajState === w, want, {timeout: ms}).then(() => true, () => false);
const state = (page) => page.evaluate(() => window.__ajState);
const look = (page) => page.evaluate(() => ({state: window.__ajState, view: document.body.dataset.view, path: location.pathname, sockets: window.__t.sockets.length, fail: document.body.dataset.fail || null}));
const set = (page, f) => page.evaluate((x) => Object.assign(window.__f, x), f);
const count = (page) => page.evaluate(() => ({...window.__t, now: Math.round(performance.now())}));
/** The stored pairing, read by a bystander page (never the page under test: its faults would hit the reader too). */
const record = (page, db = 'agentjarvis') => page.evaluate((name) => new Promise((res) => {
  const r = indexedDB.open(name, 1); r.onupgradeneeded = () => r.result.createObjectStore('kv'); r.onerror = () => res('unreadable');
  r.onsuccess = () => { const tx = r.result.transaction('kv', 'readonly'), q = tx.objectStore('kv').get('host'); tx.oncomplete = () => { r.result.close(); res(q.result ? {channel: q.result.channel, approved: q.result.approved, dk: q.result.dk} : 'none'); }; };
}), db);
async function approve(host, page) {
  for (let i = 0; i < 60 && await state(page) === 'awaiting-approval'; i++) { await host.approve(); await sleep(100); }
}

const browser = await PW[engine].launch();
const device = PW.devices[engine === 'webkit' ? 'iPhone 13' : 'Pixel 5'];
let failed = 0;
const check = (ok, name, s = '') => { if (!ok) failed++; console.log(`${ok ? 'PASS' : 'FAIL'} ${engine} ${name}${s === '' ? '' : ' :: ' + JSON.stringify(s)}`); };

/** One browser profile: tab(start faults) opens another tab of it; blank = a page of the same origin without the client. */
async function phone(body) {
  const hosts = [], ctx = await browser.newContext({...device, serviceWorkers: 'block'});
  const x = {
    ctx,
    host: async () => { const h = await startFakeHost(); hosts.push(h); return h; },
    tab: async (start = {}) => { const p = await ctx.newPage(); await p.addInitScript(saboteur, start); return p; },
    reader: async () => { const p = await ctx.newPage(); await p.goto(base + 'robots.txt').catch(() => {}); return p; },
    pair: async (p, h, at = base) => { await p.goto(h.newPairing(at)); await until(p, 'awaiting-approval'); await approve(h, p); return until(p, 'ready'); },
  };
  try { await body(x); } finally { await ctx.close(); for (const h of hosts) await h.stop(); }
}

/** Every frame of the page's sockets through the attacker's hands. onHost / onPage(message, server/page side, nth socket) → the message to pass, or null. */
async function relayInTheMiddle(page, {open, fromHost = (m) => m, fromPage = (m) => m}) {
  let n = 0;
  await page.routeWebSocket(/\/v1\/dev\//, (ws) => {
    const i = n++;
    if (open && open(ws, i) === false) return;
    const server = ws.connectToServer();
    ws.onMessage((m) => { const v = fromPage(m, ws, i); if (v !== null) server.send(v); });
    server.onMessage((m) => { const v = fromHost(m, ws, i); if (v !== null) ws.send(v); });
  });
  return () => n;
}
const bin = (m) => typeof m !== 'string';

const S = {
  // ---------------------------------------------------------------- findings
  /** Item 3. Tab 1 could not delete a dead pairing and keeps asking; tab 2 pairs; tab 1's old delete then lands on the new pairing. */
  F1: () => phone(async (x) => {
    const h = await x.host(), t0 = await x.tab();
    if (!await x.pair(t0, h)) return check(false, 'F1 setup', await look(t0));
    await t0.evaluate(() => new Promise((res) => { const r = indexedDB.open('agentjarvis', 1); r.onsuccess = () => { const tx = r.result.transaction('kv', 'readwrite'); for (const k of ['device', 'device2']) tx.objectStore('kv').delete(k); tx.oncomplete = () => { r.result.close(); res(); }; }; }));
    await t0.close();
    const one = await x.tab({delHost: true}); await one.goto(base);
    await one.waitForFunction(() => window.__t.hostDels > 0); await sleep(500);
    const two = await x.tab(); await two.goto(base); await until(two, 'idle');
    if (!await x.pair(two, h, base + '?two')) return check(false, 'F1 setup: tab 2 pairs', await look(two));
    const rd = await x.reader(), before = await record(rd);
    await sleep(4500); await set(one, {delHost: false}); await sleep(4000);
    const after = await record(rd);
    check(before !== 'none' && JSON.stringify(after) === JSON.stringify(before), 'F1 two tabs: a delete retried in one tab leaves the pairing made in the other alone', {before, after});
    await two.reload(); await sleep(2500);
    check((await look(two)).state === 'ready', 'F1 … and the phone is still paired after a reload', await look(two));
  }),
  /** Items 2 + 3. Saving pairing A is retried; meanwhile the owner pairs computer B in the same page; A's save lands last. */
  F2: () => phone(async (x) => {
    const a = await x.host(), b = await x.host(), p = await x.tab(), rd = await x.reader();
    await p.goto(a.newPairing(base)); await until(p, 'awaiting-approval');
    await set(p, {putHost: true}); await approve2(a, p);
    await p.waitForFunction(() => window.__t.hostPuts > 0);
    await p.evaluate((l) => { location.hash = l; }, b.newPairing('').slice(1));
    const code = await p.waitForFunction((old) => window.__t.sockets.length > 1 && window.__ajState === 'awaiting-approval' && document.getElementById('sas').textContent !== old, a.sas, {timeout: 5000}).then(() => true, () => false);
    await sleep(300); await set(p, {putHost: false});
    await approve2(b, p); await sleep(6000);
    const rec = await record(rd), s = await look(p);
    check(code && rec.channel === b.channel, 'F2 the computer paired last is the one on record', {saved: rec.channel === a.channel ? 'A (left behind)' : rec.channel === b.channel ? 'B' : rec, ...s});
    await p.reload(); await until(p, 'ready', 8000);
    check(b.conns === 1 && a.conns === 0, 'F2 … and after a reload the page talks to that one', {A: a.conns, B: b.conns});
  }),
  /** Item 3. A phone paired on its seat's page opens the root address while the store is busy for a second. */
  F3: () => phone(async (x) => {
    const h = await x.host(), p = await x.tab(), id = await seatId(h.channel);
    if (!await x.pair(p, h, base + id + '/')) return check(false, 'F3 setup', await look(p));
    const root = await x.tab(); await root.goto(base); const control = await until(root, 'ready');
    check(control, 'F3 control: the root address leads to the paired seat', await look(root)); await root.close();
    const busy = await x.tab({open: true, rootOnly: true}); await busy.goto(base); await sleep(1000); await set(busy, {open: false}).catch(() => {}); const ok = await until(busy, 'ready');
    const s = await look(busy);
    check(ok && s.path === `/${id}/`, 'F3 store busy for 1 s at the root address: never the pairing screen of an unpaired phone', s);
  }),
  /** Item 3. The pairing moved from the root page to its seat's page; the root page, store busy, must not take the line itself. */
  F4: () => phone(async (x) => {
    const h = await x.host(), p = await x.tab(), id = await seatId(h.channel);
    if (!await x.pair(p, h)) return check(false, 'F4 setup', await look(p));
    await p.goto(base + id + '/'); if (!await until(p, 'ready')) return check(false, 'F4 setup: moved', await look(p));
    const busy = await x.tab({open: true, rootOnly: true}); await busy.goto(base); await sleep(1000); await set(busy, {open: false}).catch(() => {}); const ok = await until(busy, 'ready');
    const s = await look(busy);
    check(ok && s.path ===`/${id}/`, 'F4 store busy for 1 s: the moved pairing is used from its seat\'s page only', s);
  }),
  /** Item 4. A store that stays broken: does the page ever stop asking, and does it rest while nobody looks at it? */
  F5: () => phone(async (x) => {
    const h = await x.host(), was = await x.tab(); if (!await x.pair(was, h)) return check(false, 'F5 setup', await look(was)); await was.close();
    const p = await x.tab({open: true}); await p.goto(base); await until(p, 'error', 12000); await sleep(9500);
    const a = await count(p); await p.evaluate(() => window.__vis(true)); await sleep(10000);
    const b = await count(p);
    const gaps = a.opens.slice(-3).map((t, i, l) => (i ? t - l[i - 1] : null)).filter(Boolean);
    check(gaps.every((g) => g >= 900), 'item 4: the store is asked with a pause in between', {opens: a.opens});
    check(b.opens.length === a.opens.length, 'F5 a page in the background stops asking the broken store', {frontTotal: a.opens.length, moreIn10sHidden: b.opens.length - a.opens.length});
    check(b.sockets.length === 0, 'item 4: no socket is opened meanwhile');
  }),
  /** Items 2 + 4. The page shows its error; the owner opens a pairing link in it; the start-up behind the error page then resumes. */
  F6: () => phone(async (x) => {
    const old = await x.host(), h = await x.host(), was = await x.tab(); if (!await x.pair(was, old)) return check(false, 'F6 setup', await look(was)); await was.close();
    const p = await x.tab({open: true}); await p.goto(base); if (!await until(p, 'error', 12000)) return check(false, 'F6 setup: error page', await look(p));
    // on a page that gives up nothing asks any more: the link is opened after 4 s either way
    await p.evaluate(() => new Promise((res) => { const n = window.__t.opens.length, i = setInterval(() => { if (window.__t.opens.length > n || performance.now() > t) { clearInterval(i); res(); } }, 5), t = performance.now() + 4000; }));
    await sleep(100); await set(p, {open: false});
    await p.evaluate((l) => { location.hash = l; }, h.newPairing('').slice(1));
    const shown = await until(p, 'awaiting-approval', 2500);
    await sleep(4000);
    check(shown && await state(p) === 'awaiting-approval', 'F6 a pairing begun on the error page is not cut off by the start-up resuming', {shown, ...await look(p)});
  }),
  /** Item 3. Two tabs of a phone never used before, opened together: one identity, or two? */
  F7: () => phone(async (x) => {
    const h = await x.host(); let split = 0, lost = 0; const rounds = 4;
    for (let i = 0; i < rounds; i++) await phone(async (y) => {
      const [a, b] = await Promise.all([y.tab(), y.tab()]);
      await Promise.all([a.goto(base), b.goto(base)]); await Promise.all([until(a, 'idle'), until(b, 'idle')]);
      const pub = (p) => p.evaluate(async () => Array.from((await (await import('/js/store.js')).deviceKey()).pub).join());
      if (await pub(a) !== await pub(b)) split++; else return;
      for (const p of [a, b]) { await p.evaluate((l) => { location.hash = l; }, h.newPairing('').slice(1)); await until(p, 'awaiting-approval', 5000); await approve(h, p); await until(p, 'ready', 5000); await p.reload(); if (!await until(p, 'ready', 4000)) { lost++; break; } }
    });
    check(split === 0, 'F7 two tabs opened together on a new phone share one device key', {rounds, differentKeys: split, pairingLostAfterReload: lost});
  }),

  // ---------------------------------------------------------------- attacks the page must survive
  /** Items 1 + 2. A forged answer: stopped, and nothing (front, network, pageshow) starts it again. */
  A1: () => phone(async (x) => {
    const h = await x.host(), p = await x.tab(); await x.pair(p, h);
    const n = await relayInTheMiddle(p, {fromHost: (m) => { if (!bin(m)) return m; const b = Buffer.from(m); b[b.length - 1] ^= 1; return b; }});
    await p.goto(base + '?forged'); const err = await until(p, 'error');
    await p.evaluate(async () => { for (const h of [true, false, true, false]) { window.__vis(h); await new Promise((r) => setTimeout(r, 200)); } for (const e of ['offline', 'online', 'focus', 'pageshow']) window.dispatchEvent(new Event(e)); document.dispatchEvent(new Event('resume')); });
    await sleep(5000);
    check(err && await state(p) === 'error' && n() === 1, 'item 1: forged answer → stopped; hide/show, online, pageshow, resume start nothing', {sockets: n(), ...await look(p)});
  }),
  /** Items 1 + 2. A forged answer with the socket cut in the same moment: the lost-connection path must not swallow the failed proof. */
  A2: () => phone(async (x) => {
    const h = await x.host(), p = await x.tab(); await x.pair(p, h);
    const n = await relayInTheMiddle(p, {fromHost: (m, ws, i) => { if (!bin(m) || i > 0) return m; const b = Buffer.from(m); b[b.length - 1] ^= 1; ws.send(b); ws.close({code: 1012}); return null; }});
    await p.goto(base + '?forgedcut'); const err = await until(p, 'error', 6000); await sleep(3000);
    check(err && n() === 1, 'item 1: forged answer + reset at once → still an identity failure, no reconnect', {sockets: n(), ...await look(p)});
  }),
  /** Item 2. An answer the real computer gave earlier, played again. */
  A3: () => phone(async (x) => {
    const h = await x.host(), p = await x.tab(); await x.pair(p, h);
    let old = null; const n = await relayInTheMiddle(p, {fromHost: (m, ws, i) => { if (!bin(m) || Buffer.from(m)[0] !== RESP) return m; if (i === 0) { old = Buffer.from(m); return m; } return old; }});
    await p.goto(base + '?first'); await until(p, 'ready'); await p.goto(base + '?replayed');
    const err = await until(p, 'error', 6000); await sleep(3000);
    check(!!old && err && n() === 2, 'item 2: replayed answer → refused, stopped', {sockets: n(), ...await look(p)});
  }),
  /** Item 2. The relay leads the phone to another computer. */
  A4: () => phone(async (x) => {
    const h = await x.host(), evil = await x.host(), p = await x.tab(); await x.pair(p, h);
    const rd = await x.reader(), before = await record(rd); let ready = false;
    evil.trust(h.allowList());                        // it even knows the phone
    await p.routeWebSocket(/\/v1\/dev\//, (ws) => { const s = new WebSocket(evil.relay + '/v1/dev/' + evil.channel); s.binaryType = 'arraybuffer'; s.onmessage = (e) => ws.send(bin(e.data) ? Buffer.from(e.data) : e.data); s.onclose = () => ws.close({code: 1012}); ws.onMessage((m) => s.readyState === 1 && s.send(m)); });
    await p.goto(base + '?other'); for (let i = 0; i < 40; i++) { ready ||= await state(p) === 'ready'; await sleep(200); }
    const after = await record(rd);
    check(!ready && JSON.stringify(before) === JSON.stringify(after), 'item 2: led to another computer → never connected, the record unchanged', await look(p));
  }),
  /** Items 2 + 4 + 6. A relay that cuts a pairing again and again before its first frame. */
  A5: () => phone(async (x) => {
    const h = await x.host(), p = await x.tab(); let inits = 0; const when = [];
    const n = await relayInTheMiddle(p, {open: (ws) => { when.push(Date.now()); setTimeout(() => ws.close({code: 1012}), 5); ws.onMessage((m) => { if (bin(m)) inits++; }); return false; }});
    const t = Date.now(); await p.goto(h.newPairing(base)); const err = await until(p, 'error', 15000), ms = Date.now() - t; await sleep(4000);
    const gaps = when.slice(1).map((v, i) => v - when[i]);
    check(err && n() === 7 && inits === 0 && gaps.every((g, i) => g >= [240, 480, 950, 1900, 1900, 1900][i]), 'item 4: pairing cut before its first frame → 7 sockets in all with growing pauses, then told', {sockets: n(), pairInits: inits, ms, gaps});
  }),
  /** Items 2 + 6. A relay that cuts the pairing right after its first frame: the link is spent, one PAIR_INIT only. */
  A6: () => phone(async (x) => {
    const h = await x.host(), p = await x.tab(); let inits = 0;
    const n = await relayInTheMiddle(p, {fromPage: (m, ws) => { if (bin(m)) { inits++; ws.close({code: 1012}); return null; } return m; }});
    await p.goto(h.newPairing(base)); const err = await until(p, 'error', 5000); await sleep(3000);
    check(err && n() === 1 && inits === 1, 'item 2: pairing cut after its first frame → ends, the link is not offered again', {sockets: n(), pairInits: inits});
  }),
  /** Item 4 + 5. A relay that resets every resume as the answer arrives: reconnects with growing pauses, a new key every time. */
  A7: () => phone(async (x) => {
    const h = await x.host(), p = await x.tab(); await x.pair(p, h); const es = [], when = [];
    const n = await relayInTheMiddle(p, {open: () => { when.push(Date.now()); }, fromPage: (m) => { if (bin(m) && Buffer.from(m)[0] === RESUME) es.push(Buffer.from(m).subarray(1, 33).toString('hex')); return m; }, fromHost: (m, ws) => { if (!bin(m)) return m; ws.send(m); ws.close({code: 1012}); return null; }});
    await p.goto(base + '?cut'); await sleep(15000);
    const gaps = when.slice(1).map((t, i) => t - when[i]);
    check(n() >= 5 && n() <= 20 && gaps.slice(3).every((g) => g >= 900), 'item 4: every resume cut → pauses grow to 1–2 s and stay', {sockets: n(), gaps});
    check(es.length >= 5 && new Set(es).size === es.length, 'item 5: every handshake carries its own key, none used twice', {handshakes: es.length, different: new Set(es).size});
  }),
  /** Item 1 + 4. An engine that never makes a key. */
  A8: () => phone(async (x) => {
    const h = await x.host(), p = await x.tab(); await x.pair(p, h);
    const q = await x.tab({keygen: true}); await q.goto(base); const err = await until(q, 'error', 8000), a = (await count(q)).keys; await sleep(3000); const b = await count(q);
    check(err && a <= 8 && b.keys === a && b.sockets.length === 1, 'item 4: key making refused for good → 8 tries, then the error page', {tries: b.keys, sockets: b.sockets.length});
  }),
  /** Item 6. Used and expired links stop at once and say why. */
  A9: () => phone(async (x) => {
    const h = await x.host(), p = await x.tab(), link = h.newPairing(base); await p.goto(link); await until(p, 'awaiting-approval'); await approve(h, p); await until(p, 'ready');
    await phone(async (y) => {
      const q = await y.tab(); let t = Date.now(); await q.goto(link); const err = await until(q, 'error', 5000), ms = Date.now() - t, words = await q.locator('#error-text').textContent(); await sleep(2500);
      check(err && (await look(q)).sockets === 1 && /过期|expired/i.test(words), 'item 6: a used link → stops at once and says so', {ms, words, ...await look(q)});
      const r = await y.tab(); await r.goto(h.newPairing(base, -5)); await sleep(2500);
      check((await look(r)).sockets === 0 && await r.locator('#pair-error').isVisible(), 'item 6: an expired link → no socket, says so', {words: await r.locator('#pair-error').textContent(), ...await look(r)});
    });
  }),
  /** Item 6. Removed while the page is closed: told at the next opening, also when the relay resets the first tries. */
  A10: () => phone(async (x) => {
    const h = await x.host(), p = await x.tab(); await x.pair(p, h); await p.goto('about:blank');
    for (let i = 0; i < 50 && h.conns; i++) await sleep(100);   // it hears nothing of the removal while it is closed
    await h.revokeAll(); let told = 0;
    const n = await relayInTheMiddle(p, {open: (ws, i) => { if (i < 2) { ws.close({code: 1012}); return false; } }, fromHost: (m) => { if (bin(m) && Buffer.from(m)[0] === KIND.DATA) told++; return m; }});
    await p.goto(base + '?removed'); const ok = await until(p, 'revoked', 12000), at = n(); await sleep(3000);
    check(ok && at === 4 && told === 2 && n() === at, 'item 6: removed → told (2 cut sockets, the word, one confirmation), then no more sockets', {...await look(p), sockets: n(), told});
  }),
  /** Item 3. Paired phone, two tabs, both with a store that comes and goes: the record stays as it was. */
  A11: () => phone(async (x) => {
    const h = await x.host(), p = await x.tab(); await x.pair(p, h); await p.close();
    const rd = await x.reader(), before = await record(rd), tabs = await Promise.all([x.tab({open: true}), x.tab({open: true})]);
    await Promise.all(tabs.map((t) => t.goto(base)));
    for (let i = 0; i < 4; i++) { await sleep(700); await set(tabs[i % 2], {open: i % 3 === 0}); }
    for (const t of tabs) await set(t, {open: false});
    const ok = await Promise.all(tabs.map((t) => until(t, 'ready', 10000)));
    check(ok.every(Boolean) && JSON.stringify(await record(rd)) === JSON.stringify(before), 'item 3: paired phone, two tabs, store coming and going → both connect, the record unchanged', {ok});
  }),
  /** Item 3. Only the pairing record cannot be read for a second (the keys can): unknown, never "not paired". */
  A13: () => phone(async (x) => {
    const h = await x.host(), p = await x.tab(); await x.pair(p, h); await p.close();
    const rd = await x.reader(), before = await record(rd), q = await x.tab({getHost: true}); await q.goto(base);
    await q.waitForFunction(() => window.__t.hostGets > 1); await sleep(900);
    const marked = await q.evaluate(() => !!localStorage.getItem('aj.paired')); await set(q, {getHost: false}); const ok = await until(q, 'ready', 8000);
    check(ok && marked && JSON.stringify(await record(rd)) === JSON.stringify(before), 'item 3: only the pairing record is unreadable for 1 s → not taken for unpaired, connects by itself', {pairedMarkerKept: marked, after: await state(q)});
  }),
  /** Item 4. Into the background in the middle of a pairing's reconnect wait, and back. */
  A12: () => phone(async (x) => {
    const h = await x.host(), p = await x.tab();
    const n = await relayInTheMiddle(p, {open: (ws, i) => { if (i < 3) { ws.close({code: 1012}); return false; } }});
    await p.goto(h.newPairing(base)); for (let i = 0; i < 100 && n() < 2; i++) await sleep(50);   // (a routed socket is not in __t.sockets)
    await p.evaluate(() => window.__vis(true)); await sleep(800); await p.evaluate(() => window.__vis(false));
    const ok = await until(p, 'awaiting-approval', 8000); if (ok) await approve(h, p);
    check(ok && await until(p, 'ready', 5000) && n() === 4, 'item 4: background and back during a pairing\'s reconnect → same link, one socket at a time', {sockets: n()});
  }),
};
const {KIND} = await import('../public/proto/wire.js'), RESP = KIND.HS_RESP, RESUME = KIND.RESUME_INIT;
/** One yes, given when the computer has heard this page (its hello comes a moment after the code is on screen). */
async function approve2(host, page) { for (let i = 0; i < 40; i++) { await host.approve(); if (host.allowList().length) return; await sleep(50); } }

const names = only.length ? only : Object.keys(S);
const started = Date.now();
for (let i = 0; i < names.length; i += 4) await Promise.all(names.slice(i, i + 4).map((k) => S[k]().catch((e) => check(false, `${k} exception`, e.message))));
await browser.close(); await web.stop();
console.log(`${failed ? 'FAILED ' + failed : 'ALL PASS'} (${PUB}, ${Math.round((Date.now() - started) / 1000)} s)`);
process.exit(failed ? 1 : 0);
