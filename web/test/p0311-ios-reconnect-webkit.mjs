// 0311 (chairman 12-04 21:52): an iPhone home-screen page stayed on 「连接断了，2 秒后重连…」 after a home network blip until
// the app was killed. Safari's engine (Playwright WebKit, iPhone 13 profile) + fake host, the page driven like iOS does it:
//  A. open → background (hidden) → network down 30 s, and iOS loses the page's IndexedDB for good ("Connection to Indexed
//     Database server lost. Refresh the page to try again") → network back → thaw (resume / visibilitychange / pageshow
//     persisted / online). The page must get back to ready by itself, with new WebSockets, without a reload.
//  B. a resume socket opened before a short hide and silent since is replaced at once on the way back (not after 30 s).
//  C. that fallback copy is refused once the pairing was unpaired in another tab (the paired marker is gone).
// AJ_TEST_WEB_PUBLIC=<old public/> runs the same steps against an older page (the red run).
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {startFakeHost} from './fakehost.mjs';
import {startWebServer} from './serve.mjs';

const {webkit, devices} = createRequire(import.meta.url)(
  process.env.AJ_PLAYWRIGHT_MODULE || '/tmp/aj-webmcp-playwright/node_modules/playwright');
const OUTAGE_MS = Number(process.env.P0311_OUTAGE_MS || 30000);
const web = await startWebServer({publicDir: process.env.AJ_TEST_WEB_PUBLIC}), host = await startFakeHost();
const browser = await webkit.launch();
let failed = 0;
const check = (v, name) => { if (v) console.log('PASS ' + name); else { failed++; console.log('FAIL ' + name); } };
try {
  const context = await browser.newContext({...devices['iPhone 13'], serviceWorkers: 'block', viewport: {width: 390, height: 844}, deviceScaleFactor: 1});
  await context.addInitScript(() => {
    window.Audio = undefined;                         // WPE has no audio backend (memory: wpe-webkit-harness-stubs)
    for (const m of ['play', 'pause', 'load']) HTMLMediaElement.prototype[m] = m === 'play' ? () => Promise.resolve() : () => {};
    // Stand-ins for what iOS does to a home-screen page; each is a switch the test flips.
    const T = window.__t = {vis: 'visible', net: true, idbLost: false, sockets: 0};
    Object.defineProperty(Document.prototype, 'visibilityState', {configurable: true, get: () => T.vis});
    Object.defineProperty(Document.prototype, 'hidden', {configurable: true, get: () => T.vis === 'hidden'});
    const NativeWS = window.WebSocket;
    window.WebSocket = class extends NativeWS {      // no network: the connect is refused (close 1006), like iOS offline
      constructor(url, p) { T.sockets++; super(T.net ? url : 'ws://127.0.0.1:9/', p); }
    };
    const lost = (name) => new DOMException('Connection to Indexed Database server lost. Refresh the page to try again', name);
    const open = IDBFactory.prototype.open;
    IDBFactory.prototype.open = function (...a) {
      if (!T.idbLost) return open.apply(this, a);
      const r = {error: lost('UnknownError'), result: undefined};
      setTimeout(() => r.onerror?.({target: r, preventDefault() {}}), 0);
      return r;
    };
    const tx = IDBDatabase.prototype.transaction;
    IDBDatabase.prototype.transaction = function (...a) { if (T.idbLost) throw lost('InvalidStateError'); return tx.apply(this, a); };
  });
  const page = await context.newPage();
  const state = () => page.evaluate(() => window.__ajState);
  const status = () => page.evaluate(() => document.getElementById('status')?.textContent || '');
  const waitReady = (ms) => page.waitForFunction(() => window.__ajState === 'ready', null, {timeout: ms}).then(() => true, () => false);
  const hide = () => page.evaluate(() => { window.__t.vis = 'hidden'; document.dispatchEvent(new Event('visibilitychange')); });
  const thaw = () => page.evaluate(() => {
    window.__t.vis = 'visible';
    document.dispatchEvent(new Event('resume'));
    document.dispatchEvent(new Event('visibilitychange'));
    window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}));
    window.dispatchEvent(new Event('online'));
  });

  await page.goto(host.newPairing(web.url));
  await page.waitForFunction(() => window.__ajState === 'awaiting-approval');
  await host.approve();
  assert.ok(await waitReady(15000), 'paired');
  await page.reload();                                // opened again from the home screen: a resume that read `host`
  assert.ok(await waitReady(15000), 'resumed after reopening');

  // A. background → outage with IndexedDB lost → network back → thaw
  await page.evaluate(() => { window.__sameDocument = 1; });
  const before = await page.evaluate(() => window.__t.sockets);
  await hide();
  await page.evaluate(() => { window.__t.net = false; window.__t.idbLost = true; window.dispatchEvent(new Event('offline')); });
  host.kick(1001);
  await page.waitForTimeout(OUTAGE_MS);
  const during = await page.evaluate(() => window.__t.sockets) - before;
  await page.evaluate(() => { window.__t.net = true; });
  const helloAt = host.log.length, s0 = await page.evaluate(() => window.__t.sockets);
  await thaw();
  const back = await waitReady(12000);
  const s1 = await page.evaluate(() => window.__t.sockets);
  console.log(`A: new sockets during the ${OUTAGE_MS} ms outage ${during}, after the thaw ${s1 - s0}; state ${await state()} 「${await status()}」`);
  check(during > 0, 'A: failed rungs during the outage still build new WebSockets (none stop at the lost IndexedDB)');
  check(back, 'A: back to ready within 12 s of network back + thaw, IndexedDB still lost');
  check(host.log.slice(helloAt).some((m) => m.t === 'hello'), 'A: a resume reached the host (hello)');
  check(s1 > s0, 'A: a new WebSocket was built after the thaw (the frozen one is not reused)');
  check(await page.evaluate(() => window.__sameDocument === 1), 'A: same document — healed without a reload or killing the app');

  // B. a silent resume socket that lived through a hide is replaced at once on the way back
  await page.evaluate(() => { window.__t.idbLost = false; });
  host.muteNextResumes(1);
  host.kick(1001);
  await page.waitForTimeout(1500);
  check(await state() !== 'ready', 'B: the muted resume is not ready (control)');
  await hide();
  await page.waitForTimeout(3000);
  const t0 = Date.now();
  await thaw();
  const backB = await waitReady(8000);
  console.log(`B: ${backB ? 'ready in ' + (Date.now() - t0) + ' ms' : 'still 「' + await status() + '」 after 8 s'}`);
  check(backB, 'B: back to ready within 8 s of the thaw (was: the 30 s resume watchdog)');

  // C (security review N1): the copy never outlives an unpair. Another tab of this browser unpairs; this page then loses
  // IndexedDB: it must not resume from its in-memory copy, and the paired marker stays cleared.
  const other = await context.newPage();
  await other.goto(web.url + 'robots.txt');
  await other.evaluate(async () => { const m = await import('/js/store.js'); m.markPaired(false); await m.dbDel('host'); });
  await other.close();
  await page.evaluate(() => { window.__t.idbLost = true; });
  const helloC = host.log.length, sC = await page.evaluate(() => window.__t.sockets);
  host.kick(1001);
  await page.waitForTimeout(8000);
  const sC1 = await page.evaluate(() => window.__t.sockets);
  console.log(`C: new sockets after the other tab's unpair ${sC1 - sC}; state ${await state()}`);
  check(sC1 === sC && !host.log.slice(helloC).some((m) => m.t === 'hello'), 'C: no resume from the copy after an unpair in another tab');
  check(await page.evaluate(async () => !(await import('/js/store.js')).wasPaired()), 'C: the paired marker stays cleared');
} finally {
  await browser.close().catch(() => {});
  await host.close?.();
  await web.close?.();
}
console.log(failed ? `FAIL ${failed}` : 'ALL PASS');
process.exit(failed ? 1 : 0);
