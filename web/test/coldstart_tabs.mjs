// vr-cloud-webkit-coldstart-1222, after security review 1223 — the cases around a store that comes back late which
// coldstart_review_1223.mjs (F1–F7) leaves out: a store broken for longer than the first tries, a pairing that is between two
// sockets when the start-up resumes, a delete tried again after another tab has paired, two tabs pairing two computers, and a seat's page that has yet to take the root page's pairing.
// The retries behind the error page come ever more slowly, so a test that only waits may see none of them and pass for nothing:
// here the page is brought "back to the front", which makes it ask at once, and each case checks that it did.
//   node web/test/coldstart_tabs.mjs [webkit|chromium]        AJ_TEST_WEB_PUBLIC=<old public/> … = the red run
import {createRequire} from 'node:module';
import {startFakeHost} from './fakehost.mjs';
import {startWebServer, PUBLIC_DIR} from './serve.mjs';
import {seatId} from '../public/js/seats.js';

const PW = createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE || '/tmp/aj-webmcp-playwright/node_modules/playwright');
const web = await startWebServer({publicDir: process.env.AJ_TEST_WEB_PUBLIC || PUBLIC_DIR});
const base = web.url.replace('127.0.0.1', 'localhost'), sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** window.__f = {open: every open of the page's store is refused, save: saving a pairing is}; __seen = every screen shown so far. */
function saboteur(start) {
  const f = window.__f = {open: false, save: false, ...start}; window.__saves = window.__dels = window.__opens = 0; window.__seen = [];
  window.AudioContext = window.webkitAudioContext = window.Audio = undefined;
  Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => (f.hidden ? 'hidden' : 'visible')});
  if (f.at && f.at !== location.pathname) f.open = false;
  document.addEventListener('DOMContentLoaded', () => new MutationObserver(() => { const v = document.getElementById('pair-view').hidden ? window.__ajState : 'PAIRING SCREEN'; if (window.__seen.at(-1) !== v) window.__seen.push(v); }).observe(document.body, {attributes: true, childList: true, subtree: true}));
  const lost = () => new DOMException('Connection to Indexed Database server lost', 'UnknownError');
  const open = IDBFactory.prototype.open, put = IDBObjectStore.prototype.put, del = IDBObjectStore.prototype.delete;
  IDBFactory.prototype.open = function (name, v) {
    if (name.startsWith('agentjarvis')) window.__opens++;
    if (!f.open || !name.startsWith('agentjarvis')) return open.call(this, name, v);
    const r = {error: lost()}; setTimeout(() => r.onerror?.({target: r, preventDefault() {}}), 0); return r;
  };
  IDBObjectStore.prototype.put = function (v, k) { if (k === 'host') { window.__saves++; if (f.save) throw lost(); } return put.call(this, v, k); };
  IDBObjectStore.prototype.delete = function (k) { if (k === 'host') { window.__dels++; if (f.del) throw lost(); } return del.call(this, k); };
}
const until = (p, want, ms = 15000) => p.waitForFunction((w) => window.__ajState === w, want, {timeout: ms}).then(() => true, () => false);
const look = (p) => p.evaluate(() => ({state: window.__ajState, view: document.body.dataset.view, path: location.pathname, seen: window.__seen}));
const set = (p, f) => p.evaluate((x) => { Object.assign(window.__f, x); }, f);
/** The fault is over and the page comes back to the front, in one step (nothing it does by itself fits in between) → how often
 *  the store was opened because of it. */
const lift = (p, f) => p.evaluate(async (x) => { const n = window.__opens; Object.assign(window.__f, x); document.dispatchEvent(new Event('visibilitychange')); await new Promise((r) => setTimeout(r, 400)); return window.__opens - n; }, f);
const go = (p, h) => p.evaluate((l) => { location.hash = l; }, h.newPairing('').slice(1));
/** The yes, repeated until the computer has heard this page. */
async function approve(h, p) { for (let i = 0; i < 60 && !h.allowList().length; i++) { await h.approve(); await sleep(50); } return p; }
const saved = (p) => p.evaluate(() => new Promise((res) => { const r = indexedDB.open('agentjarvis', 1); r.onsuccess = () => { const q = r.result.transaction('kv').objectStore('kv').get('host'); q.onsuccess = () => { r.result.close(); res(q.result?.channel ?? 'none'); }; }; }));

async function run(engine) {
  const browser = await PW[engine].launch(), device = PW.devices[engine === 'webkit' ? 'iPhone 13' : 'Pixel 5'];
  let failed = 0;
  const check = (ok, name, s = '') => { if (!ok) failed++; console.log(`${ok ? 'PASS' : 'FAIL'} ${engine} ${name}${ok ? '' : ' :: ' + JSON.stringify(s)}`); };
  const phone = async (name, body) => {
    const hosts = [], ctx = await browser.newContext({...device, serviceWorkers: 'block'});
    const x = {host: async () => { const h = await startFakeHost(); hosts.push(h); return h; },
      tab: async (f = {}) => { const p = await ctx.newPage(); await p.addInitScript(saboteur, f); return p; },
      pair: async (p, h, at = base) => { await p.goto(h.newPairing(at)); if (!await until(p, 'awaiting-approval')) return false; await approve(h, p); return until(p, 'ready'); }};
    try { await body(x); } catch (e) { check(false, name + ' (exception)', e.message); } finally { await ctx.close(); for (const h of hosts) await h.stop(); }
  };
  /** The root page with a store broken for 7 s, past the first tries: the error page meanwhile, never the pairing screen. */
  const longOutage = (name, prepare) => phone(name, async (x) => {
    const h = await x.host(), id = await seatId(h.channel), was = await x.tab();
    if (!await prepare(x, was, h, id)) return check(false, name + ' (setup)', await look(was));
    await was.close();
    const p = await x.tab({open: true, at: '/'}); await p.goto(base); await p.waitForFunction(() => window.__ajState !== 'idle' || window.__seen.includes('PAIRING SCREEN')); const early = await look(p); await sleep(7000);
    const mid = await look(p); await set(p, {open: false});
    check(early.state === 'connecting' && mid.state === 'error' && !mid.seen.includes('PAIRING SCREEN'), `${name}: the error page meanwhile, never the pairing screen`, {early, mid});
    await p.waitForURL(`**/${id}/**`, {timeout: 12000}).catch(() => {});
    const ok = await until(p, 'ready'), s = await look(p);
    check(ok && s.path === `/${id}/`, `${name}: then the seat's page, connected`, s);
  });
  await Promise.all([
    longOutage('root address, paired on its seat\'s page, store broken for 7 s', (x, p, h, id) => x.pair(p, h, base + id + '/')),
    longOutage('root address, pairing moved to its seat\'s page, store broken for 7 s', async (x, p, h, id) => await x.pair(p, h) && (await p.goto(base + id + '/'), until(p, 'ready'))),
    phone('seat page', async (x) => {
      const h = await x.host(), id = await seatId(h.channel), was = await x.tab();
      if (!await x.pair(was, h)) return check(false, 'seat page (setup)', await look(was));
      await was.close();
      const p = await x.tab({open: true}); await p.goto(base + id + '/'); await sleep(1000); await set(p, {open: false});
      const ok = await until(p, 'ready');
      check(ok, 'a seat\'s page about to take the root page\'s pairing, store busy for 1 s: takes it, no pairing screen', await look(p));
      const r = await x.tab(); await r.goto(base); await r.waitForURL(`**/${id}/**`, {timeout: 8000}).catch(() => {});
      check((await look(r)).path === `/${id}/`, '… and the root address leads there from then on', await look(r));
    }),
  ]);
  await Promise.all([
    phone('between sockets', async (x) => {
      const old = await x.host(), h = await x.host(), was = await x.tab();
      if (!await x.pair(was, old)) return check(false, 'between sockets (setup)', await look(was));
      await was.close();
      const p = await x.tab({open: true}); let n = 0;
      await p.routeWebSocket(new RegExp('/v1/dev/' + h.channel), (ws) => { if (n++ < 4) ws.close({code: 1012}); else ws.connectToServer(); });
      await p.goto(base); if (!await until(p, 'error', 12000)) return check(false, 'between sockets (error page)', await look(p));
      await go(p, h);
      for (let i = 0; i < 200 && n < 4; i++) await sleep(20);       // the fourth socket is cut: a two-second wait with no session at all
      await sleep(100);
      const asked = await lift(p, {open: false});
      const ok = await until(p, 'awaiting-approval', 8000); await sleep(1500);
      check(asked > 0 && ok && n === 5 && old.conns === 0 && await p.evaluate(() => window.__ajState) === 'awaiting-approval', 'a pairing between two sockets is not cut off by the start-up resuming', {asked, n, old: old.conns, ...await look(p)});
    }),
    phone('pairing on the error page', async (x) => {
      const old = await x.host(), h = await x.host(), was = await x.tab();
      if (!await x.pair(was, old)) return check(false, 'pairing on the error page (setup)', await look(was));
      await was.close();
      const p = await x.tab({open: true}); await p.goto(base); if (!await until(p, 'error', 12000)) return check(false, 'pairing on the error page (error page)', await look(p));
      await go(p, h);
      const asked = await lift(p, {open: false}), ok = await until(p, 'awaiting-approval', 5000); await sleep(1500);
      const s = await look(p); await approve(h, p);
      check(asked > 0 && ok && s.state === 'awaiting-approval' && await until(p, 'ready') && old.conns === 0 && h.conns === 1, 'a pairing begun on the error page goes through although the start-up resumes', {asked, old: old.conns, ...s});
    }),
    phone('root store held', async (x) => {
      const h = await x.host(), id = await seatId(h.channel), was = await x.tab();
      if (!await x.pair(was, h)) return check(false, 'root store held (setup)', await look(was));
      await was.evaluate(() => new Promise((res) => { const r = indexedDB.open('agentjarvis', 1); r.onsuccess = () => {   // a write transaction kept open
        const st = r.result.transaction('kv', 'readwrite').objectStore('kv'), on = () => { if (!window.__free) st.get('host').onsuccess = on; }; on(); res(); }; }));
      const p = await x.tab(); await p.goto(base + id + '/');
      const up = await p.waitForFunction(() => document.getElementById('rv-card')?.getClientRects().length > 0 && window.__ajState === 'idle', null, {timeout: 25000}).then(() => true, () => false), mid = await look(p);
      await was.evaluate(() => { window.__free = true; });
      check(up && !mid.seen.includes('error') && await until(p, 'ready', 20000), 'another tab holds the root page\'s store: the seat\'s page starts without it, and takes the pairing over once it can', {mid, ...await look(p)});
    }),
    phone('moved while open', async (x) => {
      const h = await x.host(), id = await seatId(h.channel), one = await x.tab(); let cut = () => {};
      await one.routeWebSocket(/\/v1\/dev\//, (ws) => { ws.connectToServer(); cut = () => ws.close({code: 1012}); });
      if (!await x.pair(one, h)) return check(false, 'moved while open (setup)', await look(one));
      const two = await x.tab(); await two.goto(base + id + '/'); if (!await until(two, 'ready')) return check(false, 'moved while open (setup: the seat\'s page)', await look(two));
      const stayed = (await look(one)).path === '/'; await cut();
      await one.waitForURL(`**/${id}/**`, {timeout: 8000}).catch(() => {});
      check(stayed && (await look(one)).path === `/${id}/` && await until(one, 'ready'), 'the root page was open when its pairing moved: its next reconnect goes to the seat\'s page, not to the computer', {stayed, ...await look(one)});
    }),
    phone('waiting for the computer', async (x) => {
      const old = await x.host(), h = await x.host(), was = await x.tab();
      if (!await x.pair(was, old)) return check(false, 'waiting for the computer (setup)', await look(was));
      await was.close();
      const p = await x.tab({open: true}); let held = [], server = null, page = null;       // the relay is reached, the computer is not up yet
      await p.routeWebSocket(new RegExp('/v1/dev/' + h.channel), (ws) => { page = ws; server = ws.connectToServer(); server.onMessage((m) => { if (held) held.push(m); else ws.send(m); }); });
      await p.goto(base); await p.waitForFunction(() => window.__ajState === 'connecting'); await go(p, h);
      await p.waitForFunction(() => window.__ajState === 'waiting-host'); const n = await p.evaluate(() => window.__opens); await sleep(6000);
      const mid = await look(p), asked = await p.evaluate(() => window.__opens) - n;
      await lift(p, {open: false}); for (const m of held.splice(0)) page.send(m); held = null;
      const ok = await until(p, 'awaiting-approval', 8000); await approve(h, p);
      check(asked > 1 && mid.state === 'waiting-host' && !mid.seen.includes('error') && ok && await until(p, 'ready') && h.conns === 1, 'a pairing waiting for its computer is not replaced by the error page when the store stays broken', {asked, ok, mid, ...await look(p)});
    }),
    phone('late delete', async (x) => {
      const h = await x.host(), was = await x.tab();
      if (!await x.pair(was, h)) return check(false, 'late delete (setup)', await look(was));
      await was.evaluate(() => new Promise((res) => { const r = indexedDB.open('agentjarvis', 1); r.onsuccess = () => { const tx = r.result.transaction('kv', 'readwrite'); for (const k of ['device', 'device2']) tx.objectStore('kv').delete(k); tx.oncomplete = () => { r.result.close(); res(); }; }; }));
      await was.close();
      const one = await x.tab({del: true}); await one.goto(base); if (!await until(one, 'error', 12000)) return check(false, 'late delete (error page)', await look(one));
      // in the background from here on (no tries there): its next one comes after the other tab has paired, not halfway through that
      await lift(one, {hidden: true});
      const two = await x.tab(); await two.goto(base + '?two'); await two.waitForFunction(() => window.__seen.includes('PAIRING SCREEN'));   // its own start-up is over
      await two.evaluate((l) => { location.hash = l; }, h.newPairing('').slice(1));
      await until(two, 'awaiting-approval'); for (let i = 0; i < 100 && (await look(two)).state === 'awaiting-approval'; i++) { await h.approve(); await sleep(100); }
      const ok = await until(two, 'ready'), s2 = await look(two); await two.close();
      if (!ok) return check(false, 'late delete (setup: the other tab pairs)', s2);
      const asked = await lift(one, {del: false, hidden: false}), back = await until(one, 'ready', 8000), rec = await saved(one);
      check(ok && asked > 0 && rec === h.channel && back, 'a delete tried again after another tab has paired: the new pairing stays, and this tab uses it', {ok, asked, rec: rec === h.channel, ...await look(one)});
    }),
  ]);
  await Promise.all([                                                    // alone: everything has to fit between two tries of the first tab
    phone('two tabs, two computers', async (x) => {
      const a = await x.host(), b = await x.host(), one = await x.tab({save: true}), two = await x.tab();
      await one.goto(a.newPairing(base)); await two.goto(b.newPairing(base));
      if (!await until(one, 'awaiting-approval') || !await until(two, 'awaiting-approval')) return check(false, 'two tabs (setup)', await look(two));
      await approve(a, one); await one.waitForFunction(() => window.__saves > 0);
      await approve(b, two); const ok = await until(two, 'ready', 3300);
      await set(one, {save: false}); await sleep(4500);
      const s = await saved(two);
      check(ok && s === b.channel, 'two tabs pair two computers, the first one\'s save is late: the one paired last stays on record', {ok, saved: s === a.channel ? 'the first' : s});
    }),
  ]);
  await browser.close();
  return failed;
}
let failed = 0;
try { for (const f of await Promise.all((process.argv[2] ? [process.argv[2]] : ['webkit', 'chromium']).map(run))) failed += f; } finally { await web.stop(); }
console.log(failed ? `FAILED ${failed}` : 'coldstart tabs ALL PASS');
process.exit(failed ? 1 : 0);
