// vr-cloud-webkit-coldstart-1222 — the whole page, in Safari's engine (Playwright WebKit) and Chromium: each thing that can go
// wrong on a cold start is set off on purpose, and the page has to reach `ready` by itself: no tap, no reload, the stored
// pairing untouched. Then the other half: a computer whose identity does not check out, and a phone that was removed, still stop
// and stay stopped. Module-level twins: coldstart-1222.test.mjs. How often it happens unprovoked: coldstart_loop.mjs.
//   node web/test/coldstart_recover.mjs [webkit|chromium]
//   AJ_TEST_WEB_PUBLIC=<old public/> …      the same steps on an older page (the red run)
import {createRequire} from 'node:module';
import {startFakeHost} from './fakehost.mjs';
import {startWebServer, PUBLIC_DIR} from './serve.mjs';

const PW = createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE || '/tmp/aj-webmcp-playwright/node_modules/playwright');
const web = await startWebServer({publicDir: process.env.AJ_TEST_WEB_PUBLIC || PUBLIC_DIR});
const base = web.url.replace('127.0.0.1', 'localhost');

/** Installed before the page's own code. sessionStorage 'plan' (a JSON object) says what goes wrong on the NEXT load; `once`
 *  counters live on window. Everything not named in the plan is the real browser. */
function saboteur() {
  let P = {}; try { P = JSON.parse(sessionStorage.getItem('plan') || '{}'); sessionStorage.removeItem('plan'); } catch { /* about:blank */ }
  if (location.search.includes('plan=')) P = JSON.parse(decodeURIComponent(/plan=([^&#]*)/.exec(location.search)[1]));
  const T = window.__t = {sockets: 0, P, hit: 0};
  window.AudioContext = window.webkitAudioContext = window.Audio = undefined;      // no audio device under WebKit on Linux
  const gen = SubtleCrypto.prototype.generateKey;
  SubtleCrypto.prototype.generateKey = function (alg, extractable, use) {          // P.keygen: storedKey | handshakeKey | approvalKey
    const k = alg.name === 'Ed25519' ? 'approvalKey' : alg.name !== 'X25519' ? '' : T.sockets ? 'handshakeKey' : 'storedKey';
    // the key that is KEPT is made after the throw-away probe (store.js deletes its database last), whether this engine keeps it as
    // it is or wrapped: WebKit does either, by version, so neither the name of the engine nor `extractable` tells the two apart
    if (P.keygen === k && T.hit < (P.times ?? 1) && (k !== 'storedKey' || T.probed)) {
      T.hit++; return Promise.reject(new DOMException('The operation failed for an operation-specific reason', 'OperationError'));
    }
    return gen.call(this, alg, extractable, use);
  };
  const drop = IDBFactory.prototype.deleteDatabase;
  IDBFactory.prototype.deleteDatabase = function (name) { if (name === 'aj-x25519-probe') T.probed = true; return drop.call(this, name); };
  let busyUntil = null;
  const open = IDBFactory.prototype.open;
  IDBFactory.prototype.open = function (name, v) {                                 // P.storeBusyMs: every open is refused for so long from the first one
    if (P.storeBusyMs && name.startsWith('agentjarvis')) busyUntil ??= performance.now() + P.storeBusyMs;
    if (!busyUntil || performance.now() >= busyUntil || !name.startsWith('agentjarvis')) return open.call(this, name, v);
    T.hit++;
    const r = {error: new DOMException('Connection to Indexed Database server lost', 'UnknownError')};
    setTimeout(() => r.onerror?.({target: r, preventDefault() {}}), 0); return r;
  };
  const put = IDBObjectStore.prototype.put;
  IDBObjectStore.prototype.put = function (v, k) {                                 // P.saveFails: saving the pairing fails n times
    if (k === 'host' && v.approved && T.hit < (P.saveFails ?? 0)) { T.hit++; throw new DOMException('synthetic', 'QuotaExceededError'); }
    return put.call(this, v, k);
  };
  if (P.hidden) for (const [k, v] of [['visibilityState', 'hidden'], ['hidden', true]]) Object.defineProperty(Document.prototype, k, {configurable: true, get: () => (T.shown ? (k === 'hidden' ? false : 'visible') : v)});
  const WS = window.WebSocket;
  window.WebSocket = class extends WS {
    constructor(...a) { super(...a); T.sockets++; }
    set onmessage(fn) {
      super.onmessage = (ev) => {
        if (typeof ev.data !== 'string' && P.answer && T.hit < (P.times ?? 1)) {   // the computer's handshake answer
          T.hit++;
          if (P.answer === 'reset') this.close();                                  // the connection is going away as it arrives
          else { const b = new Uint8Array(ev.data.slice(0)); b[b.length - 1] ^= 1; return fn.call(this, {data: b.buffer}); }
        }
        return fn.call(this, ev);
      };
    }
  };
}
const look = (page) => page.evaluate(() => ({state: window.__ajState, view: document.body.dataset.view, status: document.getElementById('status').textContent,
  sockets: window.__t.sockets, hit: window.__t.hit, fail: document.body.dataset.fail || null, same: window.__same === 1}));
const record = (page) => page.evaluate(() => new Promise((res) => { const r = indexedDB.open('agentjarvis', 1); r.onerror = () => res('unreadable'); r.onsuccess = () => {
  const tx = r.result.transaction('kv', 'readonly'), q = tx.objectStore('kv').get('host'); tx.oncomplete = () => { r.result.close(); const h = q.result; res(h ? `${h.channel} ${h.approved} ${h.dk}` : 'none'); }; }; }));
/** The human's yes. The page shows its code a moment before its first message reached the computer: say yes until it is heard. */
async function approve(host, page) {
  for (let i = 0; i < 100 && await page.evaluate(() => window.__ajState) === 'awaiting-approval'; i++) { await host.approve(); await page.waitForTimeout(200); }
  return until(page, 'ready');
}
const until = (page, want, ms = 20000) => page.waitForFunction((w) => window.__ajState === w, want, {timeout: ms}).then(() => true, () => false);

async function run(engine) {
  const browser = await PW[engine].launch();
  const phone = PW.devices[engine === 'webkit' ? 'iPhone 13' : 'Pixel 5'];
  let failed = 0;
  const check = (ok, name, s) => { if (!ok) failed++; console.log(`${ok ? 'PASS' : 'FAIL'} ${engine} ${name}${ok ? '' : ' :: ' + JSON.stringify(s)}`); };
  // the fault was never set off here: nothing was tested. Said so, counted apart, never a PASS
  const notApplicable = (name, s) => { skipped++; console.log(`N/A  ${engine} ${name} :: the fault never came up on this engine ${JSON.stringify(s)}`); };
  /** One phone with its own computer. pairPlan = what goes wrong while pairing. */
  const phoneOf = async (pairPlan, body) => {
    const host = await startFakeHost(), ctx = await browser.newContext({...phone, serviceWorkers: 'block'});
    await ctx.addInitScript(saboteur);
    const page = await ctx.newPage();
    const at = pairPlan ? `${base}?plan=${encodeURIComponent(JSON.stringify(pairPlan))}` : base;
    const pair = async () => { await page.goto(host.newPairing(at)); const a = await until(page, 'awaiting-approval'); return a && await approve(host, page); };
    const reopen = async (plan) => { await page.evaluate((p) => sessionStorage.setItem('plan', JSON.stringify(p)), plan); await page.goto(base + '?again'); await page.evaluate(() => { window.__same = 1; }); };
    try { await body({page, host, pair, reopen}); } catch (e) { check(false, 'exception', e.message); } finally { await ctx.close(); await host.stop(); }
  };
  const pairing = (name, plan, more = async () => {}) => phoneOf(plan, async (x) => {
    const ok = await x.pair(), s = await look(x.page);
    if (ok && !s.hit) return notApplicable(`pairing: ${name}`, s);
    check(ok, `pairing: ${name} → connected`, s);
    if (ok) await more(x);
  });
  const reopening = (name, plan, then) => phoneOf(null, async (x) => {
    if (!await x.pair()) return check(false, name + ' (pairing first)', await look(x.page));
    const before = await record(x.page);
    await x.reopen(plan);
    await then(x, before, name);
  });
  const heals = (ms) => async ({page}, before, name) => {
    const t0 = Date.now(), ok = await until(page, 'ready', ms), s = {...await look(page), waited: Date.now() - t0};
    check(ok && s.hit > 0 && s.same, `reopening: ${name} → connected by itself`, s);
    check(await record(page) === before, `reopening: ${name} → the stored pairing is untouched`);
  };
  await Promise.all([
    pairing('the engine refuses to make the device key once', {keygen: 'storedKey'}),
    pairing('the engine refuses to make the handshake key once', {keygen: 'handshakeKey'}),
    pairing('the engine refuses to make the approval key once', {keygen: 'approvalKey'}, async ({page, host}) => {
      check(await page.evaluate(async () => (await import('/js/api.js')).canSign()) && !!host.devs[0]?.sk, 'pairing: … and the computer has this phone\'s approval key');
    }),
    pairing('saving the pairing fails twice', {saveFails: 2}, async ({page, reopen}) => {
      await reopen({}); check(await until(page, 'ready'), 'pairing: … and it is there after reopening');
    }),
  ]);
  await Promise.all([
    phoneOf(null, async ({page, host}) => {              // the first two sockets are reset before anything is said on them
      let n = 0;
      await page.routeWebSocket(/\/v1\/dev\//, (ws) => { if (n++ < 2) ws.close({code: 1012}); else ws.connectToServer(); });
      await page.goto(host.newPairing(base)); const ok = await until(page, 'awaiting-approval') && await approve(host, page);
      check(ok && n === 3, 'pairing: the connection is reset twice before it starts → connected with the same link', {n, ...await look(page)});
    }),
    reopening('the engine refuses to make the handshake key once', {keygen: 'handshakeKey'}, heals(15000)),
    reopening('the connection is reset as the computer answers', {answer: 'reset'}, heals(15000)),
    reopening('the local store is busy for 1 s', {storeBusyMs: 1000}, heals(15000)),
  ]);
  await Promise.all([
    reopening('the local store is busy for 9 s, past the error page', {storeBusyMs: 9000}, async (x, before, name) => {
      check(await until(x.page, 'error', 20000), 'reopening: … the page says so meanwhile (control)', await look(x.page));
      await heals(15000)(x, before, name);
    }),
    reopening('opened in the background', {hidden: true}, async ({page}, before) => {
      const ok = await until(page, 'ready', 20000);
      check(ok, 'reopening: opened in the background → connected', await look(page));
      await page.evaluate(() => { window.__t.shown = true; document.dispatchEvent(new Event('visibilitychange')); });
      await page.waitForTimeout(1500);
      check((await look(page)).state === 'ready' && await record(page) === before, 'reopening: … and still when it comes to the front', await look(page));
    }),
    // ---------------------------------------------------------------- what must still stop
    reopening('the answer does not prove the computer\'s identity', {answer: 'forged'}, async ({page}, before) => {
      const ok = await until(page, 'error', 15000); await page.waitForTimeout(8000);
      const s = await look(page);
      check(ok && s.state === 'error' && s.view === 'error' && s.sockets === 1, 'identity: an answer that does not check out → stopped, told, no second try in 8 s', s);
      check(await record(page) === before, 'identity: … the stored pairing is not deleted either');
    }),
    phoneOf(null, async ({page, host, pair, reopen}) => {
      await pair(); await host.revokeAll(); const ok = await until(page, 'revoked', 15000);
      check(ok, 'removed by the computer → stopped', await look(page));
      const n = (await look(page)).sockets; await page.waitForTimeout(4000);
      check((await look(page)).sockets === n, 'removed by the computer → no reconnect');
      await reopen({}); await until(page, 'revoked', 15000); const s = await look(page);
      check(s.state === 'revoked' && s.sockets === 0, 'removed by the computer → still stopped after reopening', s);
    }),
  ]);
  await browser.close();
  return failed;
}
let failed = 0, skipped = 0;
try { for (const f of await Promise.all((process.argv[2] ? [process.argv[2]] : ['webkit', 'chromium']).map(run))) failed += f; } finally { await web.stop(); }
console.log((failed ? `FAILED ${failed}` : 'coldstart recover ALL PASS') + (skipped ? ` · NOT APPLICABLE ${skipped}` : ''));
process.exit(failed ? 1 : 0);
