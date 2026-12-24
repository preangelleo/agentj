// vr-cloud-coldstart-review-1223, third round — PR #68 after it took main's rule 「an unpaired pairing never comes back」 in: the
// two sets of rules together, and the seat's page that starts while another tab holds the root page's store and takes the
// pairing over in the background. Same rules as the first two scripts: the whole page, a real browser, the repository's fake
// computer; PASS = the page is safe, FAIL = reproduced; NOTE = for the report. Not a *.test.mjs file on purpose.
//   AJ_TEST_WEB_PUBLIC=<public/ under review> node web/test/coldstart_review3_1223.mjs [webkit|chromium] [scenario …]
import {createRequire} from 'node:module';
import {startFakeHost} from './fakehost.mjs';
import {startWebServer, PUBLIC_DIR} from './serve.mjs';
import {seatId} from '../public/js/seats.js';

const PW = createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE || '/tmp/aj-webmcp-playwright/node_modules/playwright');
const PUB = process.env.AJ_TEST_WEB_PUBLIC || PUBLIC_DIR;
const web = await startWebServer({publicDir: PUB});
const base = web.url.replace('127.0.0.1', 'localhost'), ROOT = 'agentjarvis';
const engine = ['webkit', 'chromium'].includes(process.argv[2]) ? process.argv[2] : 'chromium';
const only = process.argv.slice(2).filter((x) => x !== engine);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** window.__f: noRoot = the root page's database does not open; rw = no write transaction can be opened; save / del = writing / deleting `host` fails; slowRead = what the take-over reads from the root page's database reaches it that many ms late;
 *  tear = the n-th write of the next take-over throws inside its transaction. */
function saboteur(start) {
  const f = window.__f = {save: false, del: false, slowRead: 0, tear: 0, noRoot: false, rw: false, ...start}, T = window.__t = {saves: 0, sockets: 0, read: 0};
  window.AudioContext = window.webkitAudioContext = window.Audio = undefined;
  const lost = () => new DOMException('Connection to Indexed Database server lost', 'UnknownError');
  const open = IDBFactory.prototype.open, put = IDBObjectStore.prototype.put, del = IDBObjectStore.prototype.delete;
  IDBFactory.prototype.open = function (name, v) {
    if (name === 'agentjarvis' && f.noRoot) throw lost();
    const q = v === undefined ? open.call(this, name) : open.call(this, name, v);
    if (name === 'agentjarvis' && f.slowRead && /adoptRoot/.test(new Error().stack)) q.addEventListener('success', () => { q.result.slowly = true; });
    return q;
  };
  const begin = IDBDatabase.prototype.transaction;
  IDBDatabase.prototype.transaction = function (...a) {
    if (f.rw && a[1] === 'readwrite') { T.tried = true; throw lost(); }
    const tx = begin.apply(this, a);
    if (this.slowly) { let fn; Object.defineProperty(tx, 'oncomplete', {set: (g) => { fn = g; }}); tx.addEventListener('complete', () => { T.read = 1; setTimeout(() => { T.read = 2; fn(); }, f.slowRead); }); }
    return tx;
  };
  IDBObjectStore.prototype.put = function (v, k) {
    if (k === 'host') { T.saves++; if (!('movedTo' in v)) T.tried = true; if (f.save) throw lost(); }
    if (f.tear && this.transaction.db.name.includes('@') && !--f.tear) throw lost();
    return put.call(this, v, k);
  };
  IDBObjectStore.prototype.delete = function (k) { if (k === 'host' && f.del) throw lost(); return del.call(this, k); };
  const WS = window.WebSocket;
  window.WebSocket = class extends WS { constructor(...a) { super(...a); T.sockets++; } };
}
const until = (p, want, ms = 12000) => p.waitForFunction((w) => window.__ajState === w, want, {timeout: ms}).then(() => true, () => false);
const look = (p) => p.evaluate(() => ({state: window.__ajState, view: document.body.dataset.view, path: location.pathname, shown: [...document.querySelectorAll('#error-text, #pair-error, #pair-wiped, #revoked-lead')].filter((n) => n.offsetParent).map((n) => n.textContent.trim().slice(0, 60))}));
const set = (p, f) => p.evaluate((x) => { Object.assign(window.__f, x); }, f);
const front = (p) => p.evaluate(() => { document.dispatchEvent(new Event('visibilitychange')); });
const link = (p, l) => p.evaluate((h) => { location.hash = h; }, l.slice(l.indexOf('#') + 1));
/** The yes, until this page has it. */
async function yes(h, p) { for (let i = 0; i < 80 && (await look(p)).state === 'awaiting-approval' && !await p.evaluate(() => window.__t.tried); i++) { await h.approve(); await sleep(50); } }
const pairingScreen = (p, ms = 30000) => p.waitForFunction(() => document.getElementById('rv-card')?.getClientRects().length > 0 && window.__ajState === 'idle', null, {timeout: ms}).then(() => true, () => false);
/** What a database holds; dkStored = the key record there is the one the pairing names. */
const stored = (p, db = ROOT) => p.evaluate((name) => new Promise((res) => {
  const b64u = (u) => btoa(String.fromCharCode(...u)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  const r = indexedDB.open(name); r.onupgradeneeded = () => r.transaction.abort(); r.onerror = (e) => { e.preventDefault(); res('no such database'); };
  r.onsuccess = () => { const st = r.result.transaction('kv').objectStore('kv'), h = st.get('host'), a = st.get('device2'), b = st.get('device'), k = st.getAllKeys(); k.transaction.oncomplete = () => { r.result.close(); const pub = (a.result ?? b.result)?.pub, dk = pub && b64u(new Uint8Array(pub));
    res({host: h.result?.channel ?? 'none', movedTo: h.result?.movedTo ?? null, key: dk ?? 'none', dkStored: h.result ? h.result.dk === dk : null, keys: k.result.filter((x) => String(x).startsWith('device'))}); }; };
}), db);
/** Another tab keeps a write transaction open on a database until free() is called. */
async function hold(p, name = ROOT) {
  await p.evaluate((n) => new Promise((res) => { window.__held = true; const r = indexedDB.open(n); r.onsuccess = () => { const st = r.result.transaction('kv', 'readwrite').objectStore('kv'), on = () => { res(); if (window.__held) st.get('host').onsuccess = on; }; st.transaction.oncomplete = () => r.result.close(); st.get('host').onsuccess = on; }; }), name);
  return () => p.evaluate(() => { window.__held = false; });
}
const mark = (p, id = '') => p.evaluate((k) => localStorage.getItem(k), 'aj.unpaired' + (id ? '@' + id : ''));
const unpair = (p) => p.evaluate(async () => { document.getElementById('unpair').click(); while (document.getElementById('confirm').hidden) await new Promise((r) => setTimeout(r, 20)); document.getElementById('confirm-yes').click(); });

const browser = await PW[engine].launch(), device = PW.devices[engine === 'webkit' ? 'iPhone 13' : 'Pixel 5'];
let failed = 0;
const check = (ok, name, s = '') => { if (!ok) failed++; console.log(`${ok ? 'PASS' : 'FAIL'} ${engine} ${name}${s === '' ? '' : ' :: ' + JSON.stringify(s)}`); };
const note = (name, s) => console.log(`NOTE ${engine} ${name} :: ${JSON.stringify(s)}`);
async function phone(body) {
  const hosts = [], ctx = await browser.newContext({...device, serviceWorkers: 'block'});
  const x = {
    host: async () => { const h = await startFakeHost(); hosts.push(h); return h; },
    tab: async (f = {}) => { const p = await ctx.newPage(); p.setDefaultTimeout(9000); await p.addInitScript(saboteur, f); return p; },
    side: async () => { const p = await ctx.newPage(); await p.goto(base + 'robots.txt'); return p; },
    pair: async (p, h, at = base) => { await p.goto(h.newPairing(at)); if (!await until(p, 'awaiting-approval')) return false; await yes(h, p); return until(p, 'ready'); },
  };
  try { await body(x); } finally { await ctx.close(); for (const h of hosts) await h.stop(); }
}
/** A phone paired on the root page; that page closed; `side` = a tab without the client. */
async function rooted(x, name) {
  const h = await x.host(), id = await seatId(h.channel), was = await x.tab();
  if (!await x.pair(was, h)) { check(false, name + ' setup', await look(was)); return null; }
  return {h, id, seat: ROOT + '@' + id, was, side: await x.side()};
}

/** V8 `late` = the seat's page has started without the root store and takes over in the background; otherwise: at its start, as always. */
const v8 = (x, name, late) => (async () => {
  const c = await rooted(x, name); if (!c) return;
  const free = late ? await hold(c.side) : null, p = await x.tab({slowRead: 3000}); await p.goto(base + c.id + '/');
  if (late) { if (!await pairingScreen(p)) return check(false, name + ' setup', await look(p)); await free(); await front(p); }
  await p.waitForFunction(() => window.__t.read === 1, null, {timeout: 20000});
  await unpair(c.was); await until(c.was, 'idle'); let gone = false; for (let i = 0; i < 20 && !gone; i++) { gone = (await stored(c.side)).host === 'none' && !/^[23]/.test(await mark(c.side) || ''); if (!gone) await sleep(50); }
  const again = await hold(c.side), inTime = await p.evaluate(() => window.__t.read === 1);
  await until(p, 'ready', 14000); await again(); await sleep(1500);
  const l = await look(p), s = await stored(c.side, c.seat);
  check(gone && inTime && l.state !== 'ready' && s.host !== c.h.channel, `${name} unpaired on the root page during the take-over (${late ? 'in the background' : 'at the start'}), the root store held right after: the pairing does not come back on the seat's page`, {unpairedCompletely: gone, inTime, seatHasIt: s.host === c.h.channel, ...l});
})();

/** V3, once. → false = the save was given up (3.8 s) before the unpair was through: says nothing. */
async function v3() {
  let reached = false;
  await phone(async (x) => {
    const a = await x.host(), b = await x.host(), one = await x.tab(), two = await x.tab({del: true}), side = await x.side();
    await one.goto(a.newPairing(base)); await two.goto(b.newPairing(base)); await until(one, 'awaiting-approval'); await until(two, 'awaiting-approval');
    await set(one, {rw: true}); await yes(a, one); const t = Date.now(); await yes(b, two); await until(two, 'ready', 3000); await unpair(two);
    for (let i = 0; i < 40 && !await mark(side); i++) await sleep(20);
    const before = {mark: !!await mark(side), stored: (await stored(side)).host === b.channel, ms: Date.now() - t};
    const waiting = (await look(one)).state; await set(one, {rw: false}); await until(one, 'ready', 6000); await sleep(500);
    const after = {waiting, mark: !!await mark(side), stored: (await stored(side)).host === b.channel, one: (await look(one)).state};
    reached = waiting === 'awaiting-approval' && before.mark && before.stored; if (!reached) return;
    await one.close(); await two.close(); await sleep(300);
    const p = await x.tab(); await p.goto(base); await sleep(3000);
    check(before.mark && before.stored && b.conns === 0, 'V3 a pairing the owner unpaired (not deleted yet) stays unpaired after another tab\'s late save', {before, after, connectedAgainToTheUnpairedOne: b.conns, ...await look(p)});
  });
  return reached;
}

const S = {
  /** The root page's store is held. Two tabs of the seat's page start without it. The owner pairs in one of them; while the computer
   *  waits for the yes the store comes free and the OTHER tab takes the old pairing over, device key and all. */
  V1: () => phone(async (x) => {
    const c = await rooted(x, 'V1'); if (!c) return; await c.was.close();
    const free = await hold(c.side), one = await x.tab(), two = await x.tab();
    await Promise.all([one, two].map((p) => p.goto(base + c.id + '/')));
    if (!(await Promise.all([one, two].map((p) => pairingScreen(p)))).every(Boolean)) return check(false, 'V1 setup: both tabs start', await look(one));
    await link(two, c.h.newPairing('')); await until(two, 'awaiting-approval');
    await free(); await front(one); const took = await until(one, 'ready', 15000);
    await yes(c.h, two); const ok = await until(two, 'ready'), s = await stored(c.side, c.seat);
    check(s.dkStored === true, 'V1 the pairing just approved in one tab is stored with its own device key, although another tab took the old one over meanwhile', {otherTabTookOver: took, approved: ok, dkStored: s.dkStored});
    await one.close(); await two.goto(base + c.id + '/?again'); const back = await until(two, 'ready', 6000);
    check(back, 'V1 … and the phone is still paired when the page is opened again', await look(two));
  }),
  /** The same in ONE tab: the link is opened after the page looked whether somebody is pairing, before the copy is written. The key the
   *  computer has approved must be the one on record. */
  V2: () => phone(async (x) => {
    const c = await rooted(x, 'V2'); if (!c) return; await c.was.close();
    const free = await hold(c.side), p = await x.tab({slowRead: 3000}); await p.goto(base + c.id + '/'); if (!await pairingScreen(p)) return check(false, 'V2 setup: the page starts', await look(p));
    const old = c.h.allowList().map(([k]) => k); await c.h.revokeAll();        // why somebody pairs again: this phone was removed on the computer
    await free(); await front(p); await p.waitForFunction(() => window.__t.read === 1, null, {timeout: 20000});
    await link(p, c.h.newPairing('')); const shown = await until(p, 'awaiting-approval', 2500); await p.waitForFunction(() => window.__t.read === 2); await sleep(700);
    await yes(c.h, p); const ok = await until(p, 'ready'), s = await stored(c.side, c.seat), fresh = c.h.allowList().map(([k]) => k).filter((k) => !old.includes(k));
    check(!ok || fresh.length === 0 || fresh.includes(s.key), 'V2 a pairing begun while the page takes the old one over: the key on record is the one the computer approved', {shown, ok, approvedNewKey: fresh.length, onRecord: fresh.includes(s.key) ? 'the approved key' : 'the old key'});
    await p.close(); const q = await x.tab(); await q.goto(base + c.id + '/'); const back = await until(q, 'ready', 6000);
    check(!ok || back, 'V2 … opened again it is still the phone the owner has just approved', await look(q));
  }),
  /** Two tabs, two computers. Tab 1's save waits; tab 2 pairs B and the owner unpairs B, but the browser cannot delete it now (it is
   *  marked). Tab 1 then finds that record, takes it for a newer pairing — and must not take the mark away. */
  V3: async () => { for (let i = 0; i < 3; i++) if (await v3()) return; note('V3 not reached', 'the page had given up saving before the other pairing was unpaired: nothing said about it'); },
  /** The seat's page waits in the background; meanwhile the owner unpairs on the root page, whose store is held too. */
  V4: () => phone(async (x) => {
    const c = await rooted(x, 'V4'); if (!c) return;
    const free = await hold(c.side), p = await x.tab(); await p.goto(base + c.id + '/'); if (!await pairingScreen(p)) return check(false, 'V4 setup', await look(p));
    await unpair(c.was); await sleep(300); const m = !!await mark(c.side); await free(); await front(p); await sleep(5000);
    const s = await stored(c.side, c.seat), l = await look(p);
    check(m && l.state === 'idle' && s.host === undefined || l.state === 'idle' && (s === 'no such database' || s.host === 'none'), 'V4 unpaired on the root page while the seat\'s page waits: it takes nothing over', {l, seat: s.host ?? s});
    await p.goto(base + c.id + '/?again'); await sleep(2500); check((await look(p)).state === 'idle' && c.h.conns === 0, 'V4 … nor later', {conns: c.h.conns, ...await look(p)});
  }),
  /** Two seat tabs wait; one takes over, the owner unpairs there; the other one asks only then. */
  V5: () => phone(async (x) => {
    const c = await rooted(x, 'V5'); if (!c) return; await c.was.close();
    const one = await x.tab({noRoot: true}), two = await x.tab(); await one.goto(base + c.id + '/'); const up = await pairingScreen(one);
    await two.goto(base + c.id + '/'); const took = await until(two, 'ready', 15000); await sleep(300); await unpair(two); await until(two, 'idle'); await sleep(800);
    await set(one, {noRoot: false}); await front(one); await sleep(4000);
    const s = await stored(c.side, c.seat); await one.goto(base + c.id + '/?again'); await sleep(2500);
    check(up && took && s.host === 'none' && (await look(one)).state === 'idle' && c.h.conns === 0, 'V5 taken over and unpaired in one seat tab: the other waiting tab does not bring it back', {took, seat: s.host, mark: (await mark(c.side, c.id) || '').slice(0, 2), conns: c.h.conns, ...await look(one)});
  }),
  /** While the background take-over is between its read of the root page's record and its write here, the owner unpairs on the root
   *  page — completely, nothing pending — and then a tab holds that store again, so the last look at it does not answer in time. */
  V8: () => phone((x) => v8(x, 'V8', true)),
  V8b: () => phone((x) => v8(x, 'V8b', false)),
  /** The take-over torn in the middle of its transaction, in the real browser: everything stays, and the next start does it. */
  V6: () => phone(async (x) => {
    const c = await rooted(x, 'V6'); if (!c) return; await c.was.close();
    const root = await stored(c.side), p = await x.tab({tear: 2}); await p.goto(base + 'robots.txt'); await p.goto(base + c.id + '/');
    await until(p, 'ready', 12000); const now = await stored(c.side), seat = await stored(c.side, c.seat);
    check((await look(p)).state === 'ready' && seat.dkStored === true && now.host === root.host, 'V6 a take-over torn by an error in its transaction: nothing lost, done again by itself', {seat: {dkStored: seat.dkStored, keys: seat.keys}, movedTo: now.movedTo === c.id, ...await look(p)});
  }),
  /** The root page's own key is missing: the seat's page takes nothing, the root record is not marked as moved. */
  V7: () => phone(async (x) => {
    const c = await rooted(x, 'V7'); if (!c) return; await c.was.close();
    await c.side.evaluate(() => new Promise((res) => { const r = indexedDB.open('agentjarvis'); r.onsuccess = () => { const tx = r.result.transaction('kv', 'readwrite'); for (const k of ['device', 'device2']) tx.objectStore('kv').delete(k); tx.oncomplete = () => { r.result.close(); res(); }; }; }));
    const p = await x.tab(); await p.goto(base + c.id + '/'); const up = await pairingScreen(p), s = await stored(c.side);
    check(up && s.host === c.h.channel && s.movedTo === null, 'V7 the root page\'s pairing has no key: not taken over, not marked as moved', {root: {kept: s.host === c.h.channel, movedTo: s.movedTo}, ...await look(p)});
  }),
};
const names = only.length ? only : ['V3', ...Object.keys(S).filter((k) => k !== 'V3')], t0 = Date.now();
const alone = names[0] === 'V3' ? 1 : 0;                                   // it has 3.8 s: nothing beside it
if (alone) await S.V3().catch((e) => check(false, 'V3 exception', e.message.slice(0, 300)));
for (let i = alone; i < names.length; i += 4) await Promise.all(names.slice(i, i + 4).map((k) => S[k]().catch((e) => check(false, `${k} exception`, e.message.slice(0, 300)))));
await browser.close(); await web.stop();
console.log(`${failed ? 'FAILED ' + failed : 'ALL PASS'} (${PUB}, ${Math.round((Date.now() - t0) / 1000)} s)`);
process.exit(failed ? 1 : 0);
