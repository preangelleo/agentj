// vr-cloud-coldstart-review-1223, second round — the rework of PR #68 (F1–F7) looked at for problems of its own. Same rules as
// coldstart_review_1223.mjs: the whole page, a real browser, the repository's fake computer; every line says what a safe page
// must do, PASS = it does, FAIL = reproduced; NOTE = what the owner sees, for the report. Not a *.test.mjs file on purpose.
//   AJ_TEST_WEB_PUBLIC=<public/ under review> node web/test/coldstart_review2_1223.mjs [webkit|chromium] [scenario …]
import {createRequire} from 'node:module';
import {startFakeHost} from './fakehost.mjs';
import {startWebServer, PUBLIC_DIR} from './serve.mjs';
import {seatId} from '../public/js/seats.js';

const PW = createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE || '/tmp/aj-webmcp-playwright/node_modules/playwright');
const PUB = process.env.AJ_TEST_WEB_PUBLIC || PUBLIC_DIR;
const web = await startWebServer({publicDir: PUB});
const base = web.url.replace('127.0.0.1', 'localhost');
const engine = ['webkit', 'chromium'].includes(process.argv[2]) ? process.argv[2] : 'chromium';
const only = process.argv.slice(2).filter((x) => x !== engine);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** window.__f: open = every open of the page's store is refused; probe = the X25519 probe database is; save = writing `host` is.
 *  __t counts: opens, reads of `host`, sockets. */
function saboteur(start) {
  const f = window.__f = {open: false, probe: false, save: false, ...start}, T = window.__t = {opens: 0, hostGets: 0, saves: 0, sockets: 0};
  window.AudioContext = window.webkitAudioContext = window.Audio = undefined;
  const lost = () => new DOMException('Connection to Indexed Database server lost', 'UnknownError');
  const open = IDBFactory.prototype.open, put = IDBObjectStore.prototype.put, get = IDBObjectStore.prototype.get;
  IDBFactory.prototype.open = function (name, v) {
    const main = name.startsWith('agentjarvis');
    if (main) T.opens++;
    if (!(main ? f.open : f.probe)) return open.call(this, name, v);
    const r = {error: lost()}; setTimeout(() => r.onerror?.({target: r, preventDefault() {}}), 0); return r;
  };
  IDBObjectStore.prototype.put = function (v, k) { if (k === 'host') { T.saves++; if (f.save) throw lost(); } return put.call(this, v, k); };
  IDBObjectStore.prototype.get = function (k) { if (k === 'host') T.hostGets++; return get.call(this, k); };
  const WS = window.WebSocket;
  // forge: the first binary answer arrives with its last byte changed, on a socket the page already sees as closed
  window.WebSocket = class extends WS {
    #dead = false;
    constructor(...a) { super(...a); T.sockets++; }
    get readyState() { return this.#dead ? 3 : super.readyState; }
    set onmessage(fn) { super.onmessage = (ev) => { if (!f.forge || typeof ev.data === 'string') return fn(ev); this.#dead = true; const b = new Uint8Array(ev.data.slice(0)); b[b.length - 1] ^= 1; fn({data: b.buffer}); }; }
  };
}
const until = (p, want, ms = 12000) => p.waitForFunction((w) => window.__ajState === w, want, {timeout: ms}).then(() => true, () => false);
const look = (p) => p.evaluate(() => {
  const shown = [...document.querySelectorAll('#error-text, #pair-error, #pair-wiped')].filter((n) => n.offsetParent).map((n) => n.textContent.trim().slice(0, 90));
  return {state: window.__ajState, view: document.body.dataset.view, path: location.pathname, shown};
});
const set = (p, f) => p.evaluate((x) => { Object.assign(window.__f, x); }, f);
const count = (p) => p.evaluate(() => ({...window.__t}));
const link = (p, l) => p.evaluate((h) => { location.hash = h; }, l.slice(l.indexOf('#') + 1));
async function yes(h, p) { for (let i = 0; i < 60 && !h.allowList().length; i++) { await h.approve(); await sleep(50); } return p; }
/** What a database holds: the pairing's channel and which device-key records are there. */
const stored = (p, db = 'agentjarvis') => p.evaluate((name) => new Promise((res) => {
  const r = indexedDB.open(name); r.onupgradeneeded = () => r.transaction.abort(); r.onerror = (e) => { e.preventDefault(); res('no such database'); };
  r.onsuccess = () => { const tx = r.result.transaction('kv'), st = tx.objectStore('kv'), h = st.get('host'), k = st.getAllKeys(); tx.oncomplete = () => { r.result.close(); res({host: h.result?.channel ?? 'none', movedTo: h.result?.movedTo, keys: k.result.filter((x) => String(x).startsWith('device'))}); }; };
}), db);

const browser = await PW[engine].launch(), device = PW.devices[engine === 'webkit' ? 'iPhone 13' : 'Pixel 5'];
let failed = 0;
const check = (ok, name, s = '') => { if (!ok) failed++; console.log(`${ok ? 'PASS' : 'FAIL'} ${engine} ${name}${s === '' ? '' : ' :: ' + JSON.stringify(s)}`); };
const note = (name, s) => console.log(`NOTE ${engine} ${name} :: ${JSON.stringify(s)}`);
async function phone(body) {
  const hosts = [], ctx = await browser.newContext({...device, serviceWorkers: 'block'});
  const x = {
    host: async () => { const h = await startFakeHost(); hosts.push(h); return h; },
    tab: async (f = {}) => { const p = await ctx.newPage(); p.setDefaultTimeout(9000); await p.addInitScript(saboteur, f); return p; },
    pair: async (p, h, at = base) => { await p.goto(h.newPairing(at)); if (!await until(p, 'awaiting-approval')) return false; await yes(h, p); return until(p, 'ready'); },
  };
  try { await body(x); } finally { await ctx.close(); for (const h of hosts) await h.stop(); }
}

const S = {
  /** Identity: a forged answer on a socket that is closed by the time it is looked at. A failed proof, never a lost connection. */
  I1: () => phone(async (x) => {
    const h = await x.host(), was = await x.tab(); if (!await x.pair(was, h)) return check(false, 'I1 setup', await look(was)); await was.close();
    const p = await x.tab({forge: true}); await p.goto(base); const err = await until(p, 'error', 6000); await sleep(2500);
    check(err && (await count(p)).sockets === 1 && await p.evaluate(() => window.__ajState) === 'error', 'I1 a forged answer on a socket already closed → identity failure, stopped, no reconnect', {sockets: (await count(p)).sockets, ...await look(p)});
  }),
  /** Two device-key records, the pairing made with the first (device2), which no longer opens; the second (device) does. The page
   *  must come to an answer (any), not ask the store for ever without a pause. */
  R1: () => phone(async (x) => {
    const h = await x.host(), was = await x.tab(); if (!await x.pair(was, h)) return check(false, 'R1 setup', await look(was));
    const made = await was.evaluate(async () => {
      const {b64u} = await import('/proto/wire.js');
      const good = await crypto.subtle.generateKey({name: 'X25519'}, false, ['deriveBits']), kek = await crypto.subtle.generateKey({name: 'AES-GCM', length: 256}, false, ['wrapKey', 'unwrapKey']);
      const raw = async (k) => new Uint8Array(await crypto.subtle.exportKey('raw', k.publicKey)), dead = crypto.getRandomValues(new Uint8Array(32));
      const pub = await raw(good);
      return new Promise((res) => { const r = indexedDB.open('agentjarvis', 1); r.onsuccess = () => {
        const tx = r.result.transaction('kv', 'readwrite'), st = tx.objectStore('kv'), q = st.get('host');
        q.onsuccess = () => { st.put({...q.result, dk: b64u(dead)}, 'host'); st.put({v: 2, kek, ct: new Uint8Array(64), iv: new Uint8Array(12), pub: dead}, 'device2'); st.put({priv: good.privateKey, pub}, 'device'); };
        tx.oncomplete = () => { r.result.close(); res('ok'); }; tx.onabort = () => res('no: ' + tx.error?.name); }; });
    }).catch((e) => 'no: ' + e.message);
    await was.close();
    const rd = await x.tab({}), kept = made === 'ok' && (await rd.goto(base + 'robots.txt').catch(() => {}), await rd.evaluate(() => new Promise((res) => { const r = indexedDB.open('agentjarvis', 1); r.onsuccess = () => { const q = r.result.transaction('kv').objectStore('kv').get('device'); q.onsuccess = () => { r.result.close(); res(!!q.result?.priv); }; }; })));
    await rd.close();
    if (!kept) return note('R1 does not arise here: this engine cannot keep such a key record at all', made);
    const p = await x.tab(); await p.goto(base); await sleep(3000); const a = await count(p); await sleep(3000); const b = await count(p), s = await look(p);
    check(['idle', 'ready', 'error', 'revoked'].includes(s.state) && s.view !== undefined && b.hostGets - a.hostGets < 10, 'R1 a pairing whose own key record is broken beside another one: the page comes to an answer, no endless loop', {readsOfThePairingIn3s: b.hostGets - a.hostGets, ...s});
  }),
  /** The seat's page could not read the store for 1 s, makes its own key, then takes the root page's pairing. The probe (which
   *  decides the KIND of key record) stays in trouble a second longer: the seat then holds two records. */
  R2: () => phone(async (x) => {
    const h = await x.host(), id = await seatId(h.channel), was = await x.tab(); if (!await x.pair(was, h)) return check(false, 'R2 setup', await look(was));
    const root = await stored(was); await was.close();
    const p = await x.tab({open: true, probe: true}); await p.goto(base + id + '/'); await sleep(1000); await set(p, {open: false}); await sleep(1000); await set(p, {probe: false});
    const ok = await until(p, 'ready', 9000), s = await look(p), seat = await stored(p, 'agentjarvis@' + id), rootNow = await stored(p);
    check(ok, 'R2 store in trouble for 1 s, key probe for 2 s, on the seat\'s page: the pairing it takes over works', {...s, rootBefore: root, seat, rootNow: {host: rootNow.host === h.channel ? 'kept' : rootNow.host, movedTo: rootNow.movedTo}});
    const again = await x.tab(); await again.goto(base); const back = await until(again, 'ready', 6000);
    check(back, 'R2 … and a later start of the root address, nothing in trouble any more, is connected', await look(again));
    await again.goto(base + id + '/'); note('R2 … and the seat\'s page opened once more', {ready: await until(again, 'ready', 5000), ...await look(again), seat: await stored(again, 'agentjarvis@' + id)});
  }),
  /** The same, the easier way in: only the first start is in trouble, then a plain reload. (Control for the version before.) */
  R2b: () => phone(async (x) => {
    const h = await x.host(), id = await seatId(h.channel), was = await x.tab(); if (!await x.pair(was, h)) return check(false, 'R2b setup', await look(was)); await was.close();
    const p = await x.tab({open: true}); await p.goto(base + id + '/'); await sleep(1000); await set(p, {open: false}); await sleep(3000);
    const first = await look(p); await p.close();
    const q = await x.tab(); await q.goto(base + id + '/');
    check(await until(q, 'ready', 6000), 'R2b store alone in trouble for 1 s, then opened again: connected', {first, now: await look(q), seat: await stored(q, 'agentjarvis@' + id)});
  }),
  /** A browser that refuses IndexedDB for good, with the seat list 0.33.2 left in it (it remembered seats also on the memory-only
   *  page). It could pair for the length of a visit before; since PR #68 it stops at the page that says why: with a seat list the
   *  page expects records, and a pairing that cannot be kept would replace one it cannot see. Ruled twice, PAUSED-for-0331-1222.md
   *  12-23 07:5x (「R3 低，我接受，不改」) and 12-23 19:4x (「R3 场景断言改成『停在说明页』」). */
  R3: () => phone(async (x) => {
    const h = await x.host(), id = await seatId(h.channel), p = await x.tab({open: true, probe: true});
    const first = await x.pair(p, h, base + id + '/'), list = await p.evaluate(() => localStorage.getItem('aj.seats') || window.AJSeat?.root?.getItem('aj.seats') || null);
    note('R3 no IndexedDB at all, first visit', {paired: first, seatListLeft: list ? 'yes' : 'no'});
    await p.evaluate((i) => (window.AJSeat?.root || localStorage).setItem('aj.seats', JSON.stringify([{s: i, n: '', t: Date.now()}])), id); await p.close();
    const h2 = await x.host(), id2 = await seatId(h2.channel), q = await x.tab({open: true, probe: true}); await q.goto(h2.newPairing(base + id2 + '/'));
    const told = await until(q, 'error', 9000), says = await q.evaluate(async () => (await import('/js/t.js')).t('error.noStore').slice(0, 90)); await sleep(2000);
    const s = await look(q), {sockets} = await count(q);
    check(told && s.state === 'error' && s.view === 'error' && s.shown.includes(says) && sockets === 0, 'R3 no IndexedDB at all, a seat list from the version before: stops at the page that says why, no pairing started', {sockets, ...s});
  }),
  /** Approved by A, the save waits; the owner goes on to B. What the page says, and what is left when B then refuses. */
  R4: () => phone(async (x) => {
    const a = await x.host(), b = await x.host(), p = await x.tab();
    await p.goto(a.newPairing(base)); await until(p, 'awaiting-approval'); await set(p, {save: true}); await yes(a, p); await p.waitForFunction(() => window.__t.saves > 0);
    await link(p, b.newPairing('')); await p.waitForFunction(() => window.__t.sockets > 1); const code = await until(p, 'awaiting-approval'); await sleep(4500); await set(p, {save: false});
    const s = await look(p), rec = await stored(p);
    check(code && s.state === 'awaiting-approval' && rec.host === 'none' && !s.shown.length, 'R4 the first computer\'s late save is given up quietly, the second one\'s code stays on screen', {...s, rec});
    await yes(b, p); const ok = await until(p, 'ready'), after = await stored(p);
    check(ok && after.host === b.channel, 'R4 … and the second pairing is saved and connected', {ok, saved: after.host === b.channel});
    note('R4 the first computer still lists this phone (it approved it)', {A: a.allowList().length, B: b.allowList().length});
  }),
  /** Two tabs, two computers; tab 1 saves late and finds a newer pairing. Which computer does tab 1 say it is on, now and after a cut? */
  R5: () => phone(async (x) => {
    const a = await x.host(), b = await x.host(), one = await x.tab({save: true}), two = await x.tab();
    await one.goto(a.newPairing(base)); await two.goto(b.newPairing(base)); await until(one, 'awaiting-approval'); await until(two, 'awaiting-approval');
    await yes(a, one); await one.waitForFunction(() => window.__t.saves > 0); await yes(b, two); await until(two, 'ready', 3300); await set(one, {save: false});
    const ok = await until(one, 'ready', 6000), rec = await stored(two), toast = await one.evaluate(() => document.getElementById('toast')?.textContent || '');
    check(rec.host === b.channel, 'R5 two tabs: the computer paired last stays on record', {});
    note('R5 the first tab after its save found a newer pairing', {ready: ok, onA: a.conns, onB: b.conns, toast});
    await one.reload(); await until(one, 'ready', 6000); note('R5 … and after a reload', {onA: a.conns, onB: b.conns});
  }),
  /** A pairing on the error page that fails: the start-up behind it still brings the old pairing back. */
  R6: () => phone(async (x) => {
    const old = await x.host(), h = await x.host(), was = await x.tab(); if (!await x.pair(was, old)) return check(false, 'R6 setup', await look(was)); await was.close();
    const p = await x.tab({open: true}); await p.routeWebSocket(new RegExp('/v1/dev/' + h.channel), (ws) => { ws.close({code: 4010}); });
    await p.goto(base); await until(p, 'error'); await link(p, h.newPairing('')); await sleep(800); const s = await look(p); await set(p, {open: false});
    await p.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    check(await until(p, 'ready', 8000) && old.conns === 1, 'R6 a pairing refused on the error page: the stored pairing comes back once the store does', {meanwhile: s.shown, now: await look(p)});
  }),
  /** Front / back over and over with a store that stays broken: one question at a time, no pile-up; still told what is wrong. */
  R7: () => phone(async (x) => {
    const h = await x.host(), was = await x.tab(); if (!await x.pair(was, h)) return check(false, 'R7 setup', await look(was)); await was.close();
    const p = await x.tab({open: true}); await p.goto(base); await until(p, 'error'); const a = await count(p);
    for (let i = 0; i < 10; i++) { await p.evaluate(() => document.dispatchEvent(new Event('visibilitychange'))); await sleep(60); }
    const b = await count(p); await sleep(2500); const c = await count(p); await set(p, {open: false});
    await p.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    check(b.opens - a.opens <= 11 && c.opens - b.opens <= 1 && c.sockets === 0 && await until(p, 'ready', 4000), 'R7 ten returns to the front: at most one question each, then quiet; back at once when the store is', {duringReturns: b.opens - a.opens, after: c.opens - b.opens});
  }),
  /** Five tabs of a new phone at once: one key; the pairing survives a reload of each. */
  R8: () => phone(async (x) => {
    const h = await x.host(), tabs = await Promise.all([1, 2, 3, 4, 5].map(() => x.tab())); await Promise.all(tabs.map((t) => t.goto(base))); await Promise.all(tabs.map((t) => until(t, 'idle')));
    const pubs = await Promise.all(tabs.map((t) => t.evaluate(async () => Array.from((await (await import('/js/store.js')).deviceKey()).pub).join())));
    const s = await stored(tabs[0]); await link(tabs[4], h.newPairing('')); await until(tabs[4], 'awaiting-approval'); await yes(h, tabs[4]); await until(tabs[4], 'ready'); await tabs[0].reload();
    check(new Set(pubs).size === 1 && s.keys.length === 1 && await until(tabs[0], 'ready', 6000), 'R8 five tabs opened together share one key; a pairing made in one works in another', {different: new Set(pubs).size, records: s.keys});
  }),
};
const names = only.length ? only : Object.keys(S), t0 = Date.now();
for (let i = 0; i < names.length; i += 3) await Promise.all(names.slice(i, i + 3).map((k) => S[k]().catch((e) => check(false, `${k} exception`, e.message))));
await browser.close(); await web.stop();
console.log(`${failed ? 'FAILED ' + failed : 'ALL PASS'} (${PUB}, ${Math.round((Date.now() - t0) / 1000)} s)`);
process.exit(failed ? 1 : 0);
