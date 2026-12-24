// vr-0334-integ1-1224 — two pairings unpaired one after the other in two tabs: neither comes back. Scenarios W9 and W11 of the
// independent review of PR #68 (.jarvis/SECURITY-coldstart-review-1223.md, finding X1: each address kept ONE unpaired mark, so the
// second unpair overwrote the first and the pairing unpaired first connected again), kept as a regression with the review's own
// helpers. The whole page, a real browser, the repository's fake computer. Not a *.test.mjs file: it needs the engine named below.
//   AJ_TEST_WEB_PUBLIC=<public/> node web/test/coldstart_unpair_two_1224.mjs [webkit|chromium] [scenario …]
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

/** window.__f.del = deleting `host` fails; __t.tried = the page has written its pairing. */
function saboteur(start) {
  const f = window.__f = {del: false, ...start}, T = window.__t = {tried: false};
  window.AudioContext = window.webkitAudioContext = window.Audio = undefined;
  const put = IDBObjectStore.prototype.put, del = IDBObjectStore.prototype.delete;
  IDBObjectStore.prototype.put = function (v, k) { if (k === 'host' && !('movedTo' in v)) T.tried = true; return put.call(this, v, k); };
  IDBObjectStore.prototype.delete = function (k) { if (k === 'host' && f.del) throw new DOMException('Connection to Indexed Database server lost', 'UnknownError'); return del.call(this, k); };
}
const until = (p, want, ms = 12000) => p.waitForFunction((w) => window.__ajState === w, want, {timeout: ms}).then(() => true, () => false);
const look = (p) => p.evaluate(() => ({state: window.__ajState, view: document.body.dataset.view, path: location.pathname, shown: [...document.querySelectorAll('#error-text, #pair-error, #pair-wiped, #revoked-lead')].filter((n) => n.offsetParent).map((n) => n.textContent.trim().slice(0, 60))}));
const set = (p, f) => p.evaluate((x) => { Object.assign(window.__f, x); }, f);
const link = (p, l) => p.evaluate((h) => { window.__t.tried = false; location.hash = h; }, l.slice(l.indexOf('#') + 1));
/** The yes, until this page has it. */
async function yes(h, p) { for (let i = 0; i < 80 && (await look(p)).state === 'awaiting-approval' && !await p.evaluate(() => window.__t.tried); i++) { await h.approve(); await sleep(50); } }
const pairingScreen = (p, ms = 30000) => p.waitForFunction(() => document.getElementById('rv-card')?.getClientRects().length > 0 && window.__ajState === 'idle', null, {timeout: ms}).then(() => true, () => false);
const mark = (p, id = '') => p.evaluate((k) => localStorage.getItem(k), 'aj.unpaired' + (id ? '@' + id : ''));
const unpair = (p) => p.evaluate(async () => { document.getElementById('unpair').click(); while (document.getElementById('confirm').hidden) await new Promise((r) => setTimeout(r, 20)); document.getElementById('confirm-yes').click(); });

const browser = await PW[engine].launch(), device = PW.devices[engine === 'webkit' ? 'iPhone 13' : 'Pixel 5'];
let failed = 0;
const check = (ok, name, s = '') => { if (!ok) failed++; console.log(`${ok ? 'PASS' : 'FAIL'} ${engine} ${name}${s === '' ? '' : ' :: ' + JSON.stringify(s)}`); };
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
  return {h, id, was, side: await x.side()};
}

const ready = async (p, at) => { await p.goto(at); return until(p, 'ready', 9000); };

const S = {
  /** Two root tabs: A shown in one, B paired later in the other and unpaired there without the delete working. Then A is unpaired. */
  W9: () => phone(async (x) => {
    const a = await x.host(), b = await x.host(), one = await x.tab(), two = await x.tab({del: true}), side = await x.side();
    await two.goto(base); await pairingScreen(two); if (!await x.pair(one, a)) return check(false, 'W9 setup', await look(one));
    await link(two, b.newPairing('')); await until(two, 'awaiting-approval'); await yes(b, two); if (!await until(two, 'ready')) return check(false, 'W9 setup: second', await look(two));
    await unpair(two); await until(two, 'idle'); await sleep(500); const m = await mark(side); await set(one, {del: true}); await unpair(one); await until(one, 'idle'); await sleep(800); const m2 = await mark(side);
    await one.close(); await two.close(); const p = await x.tab(); await p.goto(base); await sleep(3000);
    check(b.conns === 0 && (await look(p)).state === 'idle', 'W9 both tabs unpaired, one after the other: neither comes back', {first: (m || 'none').slice(0, 2), then: (m2 || 'none').slice(0, 2), b: b.conns, ...await look(p)});
  }),
  /** Two root tabs, Z shown in one, X paired later in the other and taken over by X's seat page. X is unpaired in its root tab (done, nothing
   *  pending), then Z in the other one. The mark of X is the only trace of its unpair. */
  W11: () => phone(async (x) => {
    const z = await x.host(), two = await x.tab(); if (!await x.pair(two, z)) return check(false, 'W11 setup', await look(two));
    const c = await rooted(x, 'W11'); if (!c) return; const p = await x.tab(), at = base + c.id + '/'; if (!await ready(p, at)) return check(false, 'W11 setup: seat', await look(p)); await p.close();
    await unpair(c.was); await until(c.was, 'idle'); await sleep(600); const m = await mark(c.side); await unpair(two); await until(two, 'idle'); await sleep(600); const m2 = await mark(c.side), n = c.h.conns;
    const q = await x.tab(); await q.goto(at); await sleep(3000); check((await look(q)).state === 'idle' && c.h.conns === n, 'W11 X unpaired on the root page, then Z in another root tab: X does not connect on its seat\'s page', {first: (m || 'none').slice(0, 2), sameMark: m === m2, ...await look(q)});
  }),
};
const names = only.length ? only : Object.keys(S), t0 = Date.now();
for (let i = 0; i < names.length; i += 4) await Promise.all(names.slice(i, i + 4).map((k) => S[k]().catch((e) => check(false, `${k} exception`, e.message.slice(0, 300)))));
await browser.close(); await web.stop();
console.log(`${failed ? 'FAILED ' + failed : 'coldstart unpair two ALL PASS'} (${PUB}, ${Math.round((Date.now() - t0) / 1000)} s)`);
process.exit(failed ? 1 : 0);
