// vr-cloud-webkit-coldstart-1222, third review — a late save, a take-over by the seat's page and an unpair crossing each other, in
// the whole page and a real browser, with the repository's fake computer. V1, V2, V3, V8, V8b are the review's findings; the others
// are the same rules at moments its script does not reach:
//   an unpair is final on every address at every moment · a save that gave way leaves the other pairing's mark alone · nobody
//   replaces the device key of a pairing in progress, and a pairing never starts with a key that was replaced
//   AJ_TEST_WEB_PUBLIC=<public/> node web/test/coldstart_unpair.mjs [webkit|chromium] [scenario …]
import {createRequire} from 'node:module';
import {startFakeHost} from './fakehost.mjs';
import {startWebServer, PUBLIC_DIR} from './serve.mjs';
import {seatId} from '../public/js/seats.js';

const PW = createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE || '/tmp/aj-webmcp-playwright/node_modules/playwright');
const web = await startWebServer({publicDir: process.env.AJ_TEST_WEB_PUBLIC || PUBLIC_DIR});
const base = web.url.replace('127.0.0.1', 'localhost'), ROOT = 'agentjarvis';
const engine = ['webkit', 'chromium'].includes(process.argv[2]) ? process.argv[2] : 'chromium', only = process.argv.slice(2).filter((x) => x !== engine);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** window.__f: rw = no write transaction opens; del = deleting `host` fails; mark = writing movedTo into the root record fails;
 *  noRoot = the root page's database does not open; gate = what the take-over has read reaches it only once this is false (__t.read: it has read); note = the same for noting
 *  the take-over in the root record, the copy being written (__t.noting);
 *  late = the write of the copy lands, but the page is never told; own = the page's own
 *  records, once copied, are read only when this is false (__t.reads: it is reading). */
function saboteur(start) {
  const f = window.__f = {rw: false, del: false, mark: false, gate: false, note: false, late: false, own: false, noRoot: false, ...start}, T = window.__t = {tried: false, read: false, noting: false, copied: false, reads: false, newer: 0};
  window.AudioContext = window.webkitAudioContext = window.Audio = undefined;
  // WebKit refuses a new key now and then; the pairing screen then has no QR card (js/rvpair.js, not this unit's), which screen() waits for
  const make = SubtleCrypto.prototype.generateKey; SubtleCrypto.prototype.generateKey = async function (...a) { for (let i = 0; ; i++) try { return await make.apply(this, a); } catch (e) { if (e.name !== 'OperationError' || i > 5) throw e; } };
  const lost = () => new DOMException('Connection to Indexed Database server lost', 'UnknownError');
  const open = IDBFactory.prototype.open, begin = IDBDatabase.prototype.transaction, put = IDBObjectStore.prototype.put, del = IDBObjectStore.prototype.delete;
  IDBFactory.prototype.open = function (name, v) {
    if (name === 'agentjarvis' && f.noRoot) throw lost();
    const q = v === undefined ? open.call(this, name) : open.call(this, name, v);
    if (name === 'agentjarvis' && f.gate && /adoptRoot/.test(new Error().stack)) q.addEventListener('success', () => { q.result.gated = true; });
    if (name === 'agentjarvis' && f.note && /markMoved/.test(new Error().stack)) { let fn; Object.defineProperty(q, 'onsuccess', {set: (g) => { fn = g; }}); q.addEventListener('success', (e) => { T.noting = true; const go = () => (f.note ? setTimeout(go, 20) : fn.call(q, e)); go(); }); }
    return q;
  };
  IDBDatabase.prototype.transaction = function (...a) {
    if (f.rw && a[1] === 'readwrite') { T.tried = true; throw lost(); }
    const tx = begin.apply(this, a);
    if (this.gated) { let fn; Object.defineProperty(tx, 'oncomplete', {set: (g) => { fn = g; }}); tx.addEventListener('complete', () => { T.read = true; const go = () => (f.gate ? setTimeout(go, 20) : fn()); go(); }); }
    if (f.own && T.copied && this.name.includes('@') && a[1] !== 'readwrite') { let fn; T.reads = true; Object.defineProperty(tx, 'oncomplete', {set: (g) => { fn = g; }}); tx.addEventListener('complete', () => { const go = () => (f.own ? setTimeout(go, 20) : fn?.()); go(); }); }
    if (f.late && this.name.includes('@') && a[1] === 'readwrite') { let fn; Object.defineProperty(tx, 'oncomplete', {set: (g) => { fn = g; }}); tx.addEventListener('complete', () => { if (!tx.copied) fn?.(); }); }
    return tx;
  };
  IDBObjectStore.prototype.put = function (v, k) { if (k === 'host') this.transaction.copied = T.copied = true; if (k === 'host' && f.mark && v.movedTo) throw new DOMException('full', 'QuotaExceededError'); return put.call(this, v, k); };
  IDBObjectStore.prototype.delete = function (k) { if (k === 'host' && f.del) throw lost(); return del.call(this, k); };
}
const until = (p, want, ms = 12000) => p.waitForFunction((w) => window.__ajState === w, want, {timeout: ms}).then(() => true, () => false);
const look = (p) => p.evaluate(() => ({state: window.__ajState, view: document.body.dataset.view, path: location.pathname}));
const set = (p, f) => p.evaluate((x) => { Object.assign(window.__f, x); }, f);
const front = (p) => p.evaluate(() => { document.dispatchEvent(new Event('visibilitychange')); });
const link = (p, h) => p.evaluate((l) => { location.hash = l; }, h.newPairing('').slice(1));
const screen = (p) => p.waitForFunction(() => document.getElementById('rv-card')?.getClientRects().length > 0 && window.__ajState === 'idle', null, {timeout: 30000}).then(() => true, () => false);
const read = (p) => p.waitForFunction(() => window.__t.read, null, {timeout: 20000});
async function yes(h, p) { for (let i = 0; i < 80 && (await look(p)).state === 'awaiting-approval' && !await p.evaluate(() => window.__t.tried); i++) { await h.approve(); await sleep(50); } }
/** What a database holds; own = the device key stored there is the one its pairing was made with. */
const stored = (p, db = ROOT) => p.evaluate((name) => new Promise((res) => {
  const b64u = (u) => btoa(String.fromCharCode(...u)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  const r = indexedDB.open(name); r.onupgradeneeded = () => r.transaction.abort(); r.onerror = (e) => { e.preventDefault(); res({host: 'none'}); };
  r.onsuccess = () => { const st = r.result.transaction('kv').objectStore('kv'), h = st.get('host'), a = st.get('device2'), b = st.get('device'); st.transaction.oncomplete = () => { r.result.close(); const pub = (a.result ?? b.result)?.pub, key = pub && b64u(new Uint8Array(pub));
    res({host: h.result?.channel ?? 'none', pn: h.result?.pn, movedTo: h.result?.movedTo, key, own: h.result?.dk === key}); }; };
}), db);
/** Another tab keeps a write transaction open on the root page's database until the returned function is called. */
async function hold(p) {
  await p.evaluate(() => new Promise((res) => { window.__held = true; const r = indexedDB.open('agentjarvis'); r.onsuccess = () => { const st = r.result.transaction('kv', 'readwrite').objectStore('kv'), on = () => { res(); if (window.__held) st.get('host').onsuccess = on; }; st.transaction.oncomplete = () => r.result.close(); st.get('host').onsuccess = on; }; }));
  return () => p.evaluate(() => { window.__held = false; });
}
const mark = (p, id = '') => p.evaluate((k) => localStorage.getItem(k) || '', 'aj.unpaired' + (id && '@' + id));
const unpair = (p) => p.evaluate(async () => { document.getElementById('unpair').click(); while (document.getElementById('confirm').hidden) await new Promise((r) => setTimeout(r, 20)); document.getElementById('confirm-yes').click(); });
/** Unpaired on the root page, completely: no record, nothing pending. */
async function unpaired(p, side) { await unpair(p); for (let i = 0; i < 60; i++) { if ((await stored(side)).host === 'none' && !/^[23]/.test(await mark(side))) return true; await sleep(50); } return false; }

const browser = await PW[engine].launch(), device = PW.devices[engine === 'webkit' ? 'iPhone 13' : 'Pixel 5'];
let failed = 0;
const check = (ok, name, s = '') => { if (!ok) failed++; console.log(`${ok ? 'PASS' : 'FAIL'} ${engine} ${name}${ok ? '' : ' :: ' + JSON.stringify(s)}`); };
async function phone(name, body) {
  const hosts = [], ctx = await browser.newContext({...device, serviceWorkers: 'block'});
  const x = {
    host: async () => { const h = await startFakeHost(); hosts.push(h); return h; },
    tab: async (f = {}) => { const p = await ctx.newPage(); p.setDefaultTimeout(20000); await p.addInitScript(saboteur, f); return p; },
    side: async () => { const p = await ctx.newPage(); await p.goto(base + 'robots.txt'); return p; },
    pair: async (p, h, at = base) => { await p.goto(h.newPairing(at)); if (!await until(p, 'awaiting-approval')) return false; await yes(h, p); return until(p, 'ready'); },
    /** A phone paired on the root page (`was`), a tab without the client (`side`). */
    rooted: async () => { const h = await x.host(), id = await seatId(h.channel), was = await x.tab(); if (!await x.pair(was, h)) throw new Error('setup: ' + JSON.stringify(await look(was))); return {h, id, seat: ROOT + '@' + id, at: base + id + '/', was, side: await x.side()}; },
  };
  try { await body(x); } catch (e) { check(false, name + ' (exception)', e.message.slice(0, 300)); } finally { await ctx.close(); for (const h of hosts) await h.stop(); }
}

/** Two tabs, two computers: A approved first and its save waits, B paired meanwhile. `then` = what happens to B before A's save goes on. */
const lateSave = (name, then) => phone(name, async (x) => {
  const a = await x.host(), b = await x.host(), one = await x.tab(), two = await x.tab({del: true}), side = await x.side();
  await one.goto(a.newPairing(base)); await two.goto(b.newPairing(base)); await until(one, 'awaiting-approval'); await until(two, 'awaiting-approval');
  await set(one, {rw: true}); await yes(a, one); await yes(b, two); await until(two, 'ready', 3000);
  await then({a, b, one, two, side});
});
/** The owner unpairs on the root page between the take-over's read and its write, and the root store is held right after. */
const during = (name, late) => phone(name, async (x) => {
  const c = await x.rooted(), free = late ? await hold(c.side) : null, p = await x.tab({gate: true}); await p.goto(c.at);
  if (late) { if (!await screen(p)) return check(false, name + ' (setup)', await look(p)); await free(); await front(p); }
  await read(p); const gone = await unpaired(c.was, c.side), again = await hold(c.side); await set(p, {gate: false}); await sleep(8000); await again(); await sleep(800);
  const s = await stored(c.side, c.seat), l = await look(p); await p.goto(c.at + '?again'); await screen(p);
  check(gone && l.state !== 'ready' && s.host === 'none' && c.h.conns === 0 && (await look(p)).state === 'idle', name, {gone, seat: s.host, conns: c.h.conns, l, ...await look(p)});
});
const S = {
  V1: () => phone('V1', async (x) => {
    const c = await x.rooted(); await c.was.close();
    const free = await hold(c.side), one = await x.tab(), two = await x.tab(); await Promise.all([one, two].map((p) => p.goto(c.at))); await Promise.all([one, two].map(screen));
    await link(two, c.h); await until(two, 'awaiting-approval'); const before = await stored(c.side, c.seat);
    await free(); await front(one); await sleep(4000); const mid = await stored(c.side, c.seat);
    await yes(c.h, two); const ok = await until(two, 'ready'), s = await stored(c.side, c.seat); await one.close(); await two.goto(c.at + '?again');
    check(before.key && mid.key === before.key && mid.host === 'none' && ok && s.own && await until(two, 'ready'), 'V1 one tab is pairing, another one would take the root page\'s pairing over: the key stays, the new pairing works after a reload', {same: mid.key === before.key, mid: mid.host, ok, own: s.own, ...await look(two)});
  }),
  V1b: () => phone('V1b', async (x) => {
    const c = await x.rooted(); await c.was.close();
    const free = await hold(c.side), one = await x.tab(), two = await x.tab({noRoot: true}); await Promise.all([one, two].map((p) => p.goto(c.at))); await Promise.all([one, two].map(screen));
    await free(); await front(one); const took = await until(one, 'ready', 15000); await one.close();
    await c.h.revokeAll(); await link(two, c.h); await until(two, 'awaiting-approval'); await yes(c.h, two); const ok = await until(two, 'ready'), s = await stored(c.side, c.seat); await two.goto(c.at + '?again');
    check(took && ok && s.own && await until(two, 'ready'), 'V1b a pairing started in a tab whose key another tab has replaced: made with the key that is stored', {took, ok, own: s.own, ...await look(two)});
  }),
  V2: () => phone('V2', async (x) => {
    const c = await x.rooted(); await c.was.close();
    const free = await hold(c.side), p = await x.tab({gate: true}); await p.goto(c.at); await screen(p); await c.h.revokeAll(); await free(); await front(p); await read(p);
    await link(p, c.h); await until(p, 'awaiting-approval'); const before = await stored(c.side, c.seat); await set(p, {gate: false}); await sleep(1000); const mid = await stored(c.side, c.seat);
    await yes(c.h, p); const ok = await until(p, 'ready'), s = await stored(c.side, c.seat); await p.goto(c.at + '?again');
    check(before.key && mid.key === before.key && ok && s.own && await until(p, 'ready'), 'V2 a pairing begun in the middle of this page\'s own take-over keeps its key', {same: mid.key === before.key, ok, own: s.own, ...await look(p)});
  }),
  V3: () => lateSave('V3', async ({a, b, one, two, side}) => {
    await unpair(two); for (let i = 0; i < 40 && !await mark(side); i++) await sleep(20);
    const m = await mark(side); if ((await look(one)).state !== 'awaiting-approval') return check(false, 'V3 (setup: too slow)', await look(one));
    await set(one, {rw: false}); const ok = await until(one, 'ready'), s = await stored(side); await one.close(); await two.close(); await sleep(300);
    const p = await one.context().newPage(); await p.goto(base); const back = await until(p, 'ready');
    check(/^2\./.test(m) && ok && s.host === a.channel && back && b.conns === 0 && a.conns === 1, 'V3 a late save finds a pairing the owner has unpaired: it takes its place, the unpaired one is not connected again', {m: m.slice(0, 2), ok, saved: s.host === a.channel, back, a: a.conns, b: b.conns});
  }),
  V3b: () => lateSave('V3b', async ({b, one, two, side}) => {
    // the save finds B in order and gives way; before the page goes on, B is unpaired: its mark is there when the page does
    await one.evaluate(() => { const get = IDBObjectStore.prototype.get; IDBObjectStore.prototype.get = function (k) { const q = get.call(this, k); if (k === 'host' && this.transaction.mode === 'readwrite' && !window.__t.newer++) { const h = {}; q.addEventListener('success', () => { h.pn = q.result?.pn; }); this.transaction.addEventListener('complete', () => { if (h.pn) localStorage.setItem('aj.unpaired', '2.' + h.pn + '~' + q.result.channel.slice(0, 12)); }, {once: true}); } return q; }; });
    await set(one, {rw: false}); const ok = await until(one, 'ready'), m = await mark(side); await one.close(); await two.close(); await sleep(300);
    const p = await one.context().newPage(); await p.goto(base); await sleep(2500);
    check(ok && /^2\./.test(m) && b.conns === 0 && (await look(p)).state === 'idle', 'V3b a late save that gives way to a newer pairing leaves that one\'s 「unpaired」 mark alone', {ok, m: m.slice(0, 2), b: b.conns, ...await look(p)});
  }),
  V8: () => during('V8 unpaired on the root page during a take-over in the background, the root store held right after: it does not come back', true),
  V8b: () => during('V8b the same during a take-over at the page\'s start', false),
  V8e: () => phone('V8e', async (x) => {
    const c = await x.rooted(), p = await x.tab({note: true}); await p.goto(c.at); await p.waitForFunction(() => window.__t.noting, null, {timeout: 20000}); const mid = await stored(c.side, c.seat);
    const gone = await unpaired(c.was, c.side), again = await hold(c.side); await set(p, {note: false}); const out = await screen(p), s = await stored(c.side, c.seat); await again();
    check(mid.host === c.h.channel && gone && out && s.host === 'none' && c.h.conns === 0, 'V8e unpaired on the root page when the copy was just written, the root store held right after: the copy goes again', {mid: mid.host, gone, seat: s.host, conns: c.h.conns, ...await look(p)});
  }),
  V8f: () => phone('V8f', async (x) => {
    const c = await x.rooted(), p = await x.tab({late: true}); await p.goto(c.at); let mid; for (let i = 0; i < 100 && (mid = await stored(c.side, c.seat)).host !== c.h.channel; i++) await sleep(50);
    const gone = await unpaired(c.was, c.side), out = await screen(p); await sleep(500); const s = await stored(c.side, c.seat), l = await look(p);
    check(mid.host === c.h.channel && gone && out && s.host === 'none' && !await mark(c.side, c.id) && c.h.conns === 0, 'V8f unpaired on the root page while the page takes the copy just written for a failed write: not connected with, and nothing of it stays', {mid: mid.host, gone, seat: s.host, conns: c.h.conns, ...l});
  }),
  V8g: () => phone('V8g', async (x) => {
    const c = await x.rooted(), p = await x.tab({own: true}); await p.goto(c.at); await p.waitForFunction(() => window.__t.reads, null, {timeout: 20000}); const mid = await stored(c.side, c.seat);
    const gone = await unpaired(c.was, c.side); await set(p, {own: false}); const out = await screen(p); await sleep(500); const s = await stored(c.side, c.seat), l = await look(p);
    check(mid.host === c.h.channel && gone && out && s.host === 'none' && !await mark(c.side, c.id) && c.h.conns === 0, 'V8g unpaired on the root page right after the take-over, before the page reads its own records: not connected with, and nothing of it stays', {mid: mid.host, gone, seat: s.host, conns: c.h.conns, ...l});
  }),
  V8c: () => phone('V8c', async (x) => {
    // the mark movedTo could not be written: the root page still has the pairing too. Unpaired there, the seat's page ends as well
    const c = await x.rooted(), p = await x.tab({mark: true}); await p.goto(c.at); const took = await until(p, 'ready', 15000), s0 = await stored(c.side);
    const gone = await unpaired(c.was, c.side), n = c.h.conns; await p.goto(c.at + '?again'); await screen(p); const l = await look(p), s = await stored(c.side, c.seat);
    check(took && !s0.movedTo && gone && l.state === 'idle' && s.host === 'none', 'V8c unpaired on the root page after the take-over, which could not be noted there: over on the seat\'s page too', {took, movedTo: s0.movedTo, gone, n, seat: s.host, ...l});
    if (!await x.pair(c.was, c.h)) return check(false, 'V8c (setup: paired again)', await look(c.was));
    await set(p, {mark: false}); await p.goto(c.at + '?new'); check(await until(p, 'ready', 9000), 'V8c … and a new pairing of the root page is taken over as always', await look(p));
  }),
  V8d: () => phone('V8d', async (x) => {
    // … and paired anew on the root page before the take-over writes: the old pairing's mark is gone from there, but not forgotten
    const c = await x.rooted(), next = await x.host(), p = await x.tab({gate: true}); await p.goto(c.at); await read(p);
    const gone = await unpaired(c.was, c.side); await link(c.was, next); await until(c.was, 'awaiting-approval'); await yes(next, c.was); const ok = await until(c.was, 'ready');
    const again = await hold(c.side); await set(p, {gate: false}); await sleep(8000); await again(); await sleep(500); const s = await stored(c.side, c.seat);
    check(gone && ok && s.host === 'none' && (await look(p)).state !== 'ready' && c.h.conns === 0 && next.conns === 1, 'V8d unpaired and paired with another computer during the take-over: the old one does not come back', {gone, ok, seat: s.host, old: c.h.conns, next: next.conns, ...await look(p)});
  }),
};
for (const k of ['V3', 'V3b']) if (!only.length || only.includes(k)) await S[k]();         // against the clock (3.8 s): nothing beside them
const rest = (only.length ? only : Object.keys(S)).filter((k) => !['V3', 'V3b'].includes(k));
for (let i = 0; i < rest.length; i += 4) await Promise.all(rest.slice(i, i + 4).map((k) => S[k]()));
await browser.close(); await web.stop();
console.log(failed ? `FAILED ${failed}` : 'coldstart unpair ALL PASS');
process.exit(failed ? 1 : 0);
