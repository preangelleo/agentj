// R-0103 (chairman 12-11 11:56 「为啥要用户手动刷新啊……以前也不需要啊」): after two short relay blips the M1 Safari page kept
// showing it was disconnected while its session was ready again (the host received every message the owner sent from it).
// The real page (Playwright WebKit = Safari's engine, and Chromium) talks to the encrypted fake relay + host (fakehost.mjs)
// THROUGH the TCP network simulator (netsim.mjs). Every scenario starts from a ready, paired page and samples what the page
// SHOWS every 50 ms: __ajState, #status[data-state], body[data-conn], body[data-relink], #connDlg[data-state].
//
//   S1 relay-restart   the relay resets every page socket and the host is away for 2 s (relay deploy / DO restart, 11:47)
//   S2 host-blip       the page socket stays; the relay says host down, 1.5 s later up (host ConnectionClosedError, 11:55)
//   S3 incident        the 12-11 11:54–11:56 replay: the path dies silently (probe → `link`), the page climbs the ladder
//                      while the network is down, the network comes back to a relay that still believes in a dead host
//                      (resumes go unanswered), the relay then says host down and the host is back a second later
//   S4 hidden          S1 while the page is in the background; it comes back to the front after the host is up
//   S5 version         a newer web version is served while the page is idle and connected: the page refreshes itself
//                      within ~10 s of idle and keeps the draft · S5b the same while the computer is away
//   S6 replaced        S3, but the host comes back as a REPLACED socket (relay.ts host_replaced: only `up:true`) while the
//                      page's resume is in flight to the dead one
//   S7 replaced-ready  the same while the page is ready (P424 swap) — control
//   S8 long            S3+S6 with messages typed during the outage; nothing on screen may still say "disconnected"
//   S10 refresh        「更新并刷新」 reloads even when the service-worker registry never answers (Safari)
//   S9 late            a superseded session's slow handshake finishes after the new session is ready (it used to paint
//                      「正在重新连接」 over a ready page and park every send in the offline queue)
//
// Acceptance (R-0103): the page SHOWS connected (state ready, #status ready, no relink, no offline card) within 5 s of the
// host being back (S4: of coming back to the front), with no click; S5 reloads by itself and the draft survives.
// Env: R0103_BROWSER=webkit|chromium (default webkit) · R0103_DEVICE='iPhone 13'|'Pixel 7' · R0103_ONLY=S1,S3 · AJ_TEST_WEB_PUBLIC=<old public/> (red run) ·
//      AJ_PLAYWRIGHT_MODULE · R0103_OUTAGE_MS (S3, default 20000) · R0103_SHOTS=<dir> (screenshot sequence per scenario)
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {guardPlaywright} from './owner-shot-guard.mjs';   // owner shots: placeholder words fail the capture
import {mkdirSync, cpSync, writeFileSync, readFileSync} from 'node:fs';
import {join} from 'node:path';
import {startFakeHost} from './fakehost.mjs';
import {startWebServer, PUBLIC_DIR} from './serve.mjs';
import {startNetSim} from './netsim.mjs';

const PW = guardPlaywright(createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE || '/tmp/aj-webmcp-playwright/node_modules/playwright'));
const BROWSER = process.env.R0103_BROWSER || 'webkit';
const ONLY = (process.env.R0103_ONLY || '').split(',').map((x) => x.trim()).filter(Boolean);
const OUTAGE_MS = Number(process.env.R0103_OUTAGE_MS || 20000);
const SHOTS = process.env.R0103_SHOTS || '';
const DEVICE = process.env.R0103_DEVICE || '';   // 'iPhone 13' (iOS home screen / Safari engine) · 'Pixel 7' (Android Chrome)
const SHOWN_MS = 5000;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let failed = 0;
const check = (v, name) => { if (v) console.log('PASS ' + name); else { failed++; console.log('FAIL ' + name); } };

const SAMPLER = () => {
  const P = window.__r0103 = {tl: [], last: ''};
  clearInterval(window.__r0103t);
  const f = () => {
    const d = document.getElementById('connDlg'), st = document.getElementById('status');
    const dlg = d && !d.hidden && d.getClientRects().length ? (d.dataset.state || '?') : '-';
    const row = [window.__ajState, st?.dataset.state || '', document.body.dataset.conn || '', document.body.hasAttribute('data-relink') ? 1 : 0, dlg];
    const k = row.join('|');
    if (k !== P.last) { P.last = k; P.tl.push([Date.now(), ...row]); }
  };
  f(); window.__r0103t = setInterval(f, 50);
};
const SHOWN = () => {
  const d = document.getElementById('connDlg'), st = document.getElementById('status');
  const dlg = d && !d.hidden && d.getClientRects().length ? (d.dataset.state || '?') : '-';
  return window.__ajState === 'ready' && st?.dataset.state === 'ready' && !document.body.hasAttribute('data-relink') && (dlg === '-' || dlg === 'up');
};

async function setup(browser, web, {hidden = false} = {}) {
  const sim = await startNetSim({seed: 7});
  const fake = await startFakeHost({advertise: sim.url});
  sim.setTarget(fake.relay);
  fake.st.heartbeat = true;
  fake.answer('ping', () => ({t: 'pong'}));
  const dev = DEVICE ? {...PW.devices[DEVICE]} : {viewport: {width: 1280, height: 800}};
  if (BROWSER !== 'chromium') delete dev.isMobile;     // WebKit (WPE) takes the iPhone profile without the mobile switch
  const context = await browser.newContext({...dev, serviceWorkers: 'block'});
  await context.addInitScript(() => {
    window.Audio = undefined;                         // WPE has no audio backend (memory: wpe-webkit-harness-stubs)
    for (const m of ['play', 'pause', 'load']) HTMLMediaElement.prototype[m] = m === 'play' ? () => Promise.resolve() : () => {};
    const T = window.__t = {vis: 'visible', slowKeys: 0, swHang: false};
    // S10: a service-worker registry that never answers (Safari can leave getRegistrations()/update() pending)
    const sw = Object.getOwnPropertyDescriptor(Navigator.prototype, 'serviceWorker');
    Object.defineProperty(Navigator.prototype, 'serviceWorker', {configurable: true, get() {
      if (!T.swHang) return sw?.get.call(this);
      return {getRegistrations: () => new Promise(() => {}), register: () => new Promise(() => {}), addEventListener() {}, controller: null};
    }});
    const gen = SubtleCrypto.prototype.generateKey;     // S9: one slow handshake key (Safari's crypto/IndexedDB after a stall)
    SubtleCrypto.prototype.generateKey = function (alg, ...a) {
      const ms = alg && alg.name === 'X25519' ? T.slowKeys : 0;
      if (ms) { T.slowKeys = 0; const p = gen.call(this, alg, ...a); return new Promise((r, j) => setTimeout(() => p.then(r, j), ms)); }
      return gen.call(this, alg, ...a);
    };
    Object.defineProperty(Document.prototype, 'visibilityState', {configurable: true, get: () => T.vis});
    Object.defineProperty(Document.prototype, 'hidden', {configurable: true, get: () => T.vis === 'hidden'});
  });
  const page = await context.newPage();
  page.on('pageerror', (e) => console.log('pageerror ' + String(e).slice(0, 300)));
  await page.goto(fake.newPairing(web.url));
  await page.waitForFunction(() => window.__ajState === 'awaiting-approval', null, {timeout: 20000});
  await fake.approve();
  await page.waitForFunction(() => window.__ajState === 'ready', null, {timeout: 20000});
  await page.evaluate(() => { for (const id of ['phone-env-dismiss', 'a2hs-ok']) { const b = document.getElementById(id); if (b && b.offsetParent) b.click(); } });
  await page.waitForTimeout(1500);
  await page.evaluate(SAMPLER);
  return {sim, fake, context, page, close: async () => { await context.close().catch(() => {}); await fake.stop().catch(() => {}); await sim.close?.().catch?.(() => {}); }};
}
const vis = (page, v) => page.evaluate((v) => {
  window.__t.vis = v; document.dispatchEvent(new Event('visibilitychange'));
  if (v === 'visible') window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: false}));
}, v);
async function shownWithin(page, ms) {
  const t0 = Date.now();
  const ok = await page.waitForFunction(SHOWN, null, {timeout: ms, polling: 50}).then(() => true, () => false);
  return {ok, ms: Date.now() - t0};
}
async function shot(page, id, n) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, {recursive: true});
  await page.screenshot({path: join(SHOTS, `${BROWSER}-${id}-${String(n).padStart(2, '0')}.png`)}).catch(() => {});
}
async function report(page, id) {
  const tl = await page.evaluate(() => window.__r0103.tl);
  const t0 = tl[0]?.[0] || 0;
  console.log(`${id} timeline (ms | state | #status | data-conn | relink | connDlg): ` + tl.map((r) => `${r[0] - t0}:${r.slice(1).join('|')}`).join('  '));
}
// sends one message through the real composer while the page may show anything (the incident: it got through)
async function say(page, text) {
  await page.evaluate((text) => { const i = document.getElementById('input'); i.focus(); i.value = text; i.dispatchEvent(new Event('input')); document.getElementById('send').click(); }, text);
}

const SCEN = {
  async S1(browser, web) {
    const T = await setup(browser, web);
    try {
      await shot(T.page, 'S1', 1);
      T.fake.setUp(false); T.sim.refuse();             // the relay restarts: every page socket reset, the host away
      await sleep(400); T.sim.restore();               // the relay accepts again at once, says host down
      await sleep(1600); await shot(T.page, 'S1', 2);
      T.fake.setUp(true);                              // 2 s: the host is back
      const r = await shownWithin(T.page, SHOWN_MS + 25000);
      await shot(T.page, 'S1', 3);
      await report(T.page, 'S1');
      console.log(`S1 shown connected after ${r.ok ? r.ms + ' ms' : 'NEVER (30 s)'}`);
      check(r.ok && r.ms <= SHOWN_MS, `S1 relay restart 2 s: shows connected within ${SHOWN_MS} ms of the host being back, no click`);
    } finally { await T.close(); }
  },
  async S2(browser, web) {
    const T = await setup(browser, web);
    try {
      T.fake.setUp(false); await sleep(1500); T.fake.setUp(true);
      const r = await shownWithin(T.page, SHOWN_MS + 25000);
      await report(T.page, 'S2');
      console.log(`S2 shown connected after ${r.ok ? r.ms + ' ms' : 'NEVER (30 s)'}`);
      check(r.ok && r.ms <= SHOWN_MS, `S2 host blip 1.5 s: shows connected within ${SHOWN_MS} ms, no click`);
    } finally { await T.close(); }
  },
  async S3(browser, web) {
    const T = await setup(browser, web);
    try {
      await shot(T.page, 'S3', 1);
      T.sim.blackhole({existing: true, fresh: true, forever: true});   // the home network goes: nothing either way
      await sleep(Math.min(OUTAGE_MS, 15000)); await shot(T.page, 'S3', 2);
      await sleep(Math.max(0, OUTAGE_MS - 15000));
      T.fake.muteNextResumes(1000);                    // the relay still believes in the half-open host: resumes vanish
      T.sim.restore();
      await sleep(4000); await shot(T.page, 'S3', 3);
      T.fake.setUp(false);                             // the relay notices the dead host (11:55:45)
      T.fake.st.muteResumes = 0;
      await sleep(1000);
      T.fake.setUp(true);                              // host back (11:55:46)
      const r = await shownWithin(T.page, SHOWN_MS + 40000);
      await shot(T.page, 'S3', 4);
      const said = T.fake.st.says.length;
      await say(T.page, 'r0103 after the blip');
      await sleep(2000);
      await report(T.page, 'S3');
      console.log(`S3 shown connected after ${r.ok ? r.ms + ' ms' : 'NEVER (45 s)'}; says ${said} → ${T.fake.st.says.length}`);
      check(r.ok && r.ms <= SHOWN_MS, `S3 incident replay: shows connected within ${SHOWN_MS} ms of the host being back, no click`);
      check(T.fake.st.says.length > said, 'S3 a message sent afterwards reaches the host');
      check(await T.page.evaluate(SHOWN), 'S3 still shows connected after sending');
    } finally { await T.close(); }
  },
  async S6(browser, web) {
    // the real relay on a host that reconnects before the relay noticed the old socket died: no `up:false`, only `up:true`
    // (relay.ts host_replaced) — while the page's resume went to the dead host socket (phase hs)
    const T = await setup(browser, web);
    try {
      T.sim.blackhole({existing: true, fresh: true, forever: true});
      await sleep(Math.min(OUTAGE_MS, 20000));
      T.fake.muteNextResumes(1000);
      T.sim.restore();
      await sleep(6000);
      T.fake.st.muteResumes = 0;
      const t0 = Date.now();
      T.fake.swapHost();                               // 11:55:46 host_replaced: every device hears up:true
      const r = await shownWithin(T.page, SHOWN_MS + 40000);
      await report(T.page, 'S6');
      console.log(`S6 shown connected after ${r.ok ? (Date.now() - t0) + ' ms' : 'NEVER (45 s)'}`);
      check(r.ok && r.ms <= SHOWN_MS, `S6 host replaced (up:true only) during a resume to the dead host: connected within ${SHOWN_MS} ms`);
    } finally { await T.close(); }
  },
  async S7(browser, web) {
    const T = await setup(browser, web);
    try {
      T.fake.swapHost();
      const r = await shownWithin(T.page, SHOWN_MS + 25000);
      await report(T.page, 'S7');
      check(r.ok && r.ms <= SHOWN_MS, `S7 host replaced while ready: connected within ${SHOWN_MS} ms`);
    } finally { await T.close(); }
  },
  async S8(browser, web) {
    // S3 + S6 at the incident's real length, with two messages typed during the outage; afterwards every visible word
    // that still says "disconnected" is listed (the owner's 11:56:30 「还在断线状态」 while the session was ready)
    const T = await setup(browser, web);
    try {
      T.sim.blackhole({existing: true, fresh: true, forever: true});
      await sleep(8000); await say(T.page, 'r0103 typed during the outage 1');
      await sleep(Math.max(0, OUTAGE_MS - 8000)); await say(T.page, 'r0103 typed during the outage 2');
      T.fake.muteNextResumes(1000);
      T.sim.restore();
      await sleep(6000);
      T.fake.setUp(false); T.fake.st.muteResumes = 0; await sleep(1000);
      T.fake.swapHost(); T.fake.setUp(true);
      const r = await shownWithin(T.page, SHOWN_MS + 40000);
      await sleep(15000);
      const words = await T.page.evaluate(() => {
        const re = /断|离线|重新连接|连不上|没接上|未连接|offline|reconnect/i, out = [];
        for (const n of document.querySelectorAll('body *')) {
          if (n.children.length || !n.getClientRects().length) continue;
          const cs = getComputedStyle(n); if (cs.visibility === 'hidden' || cs.display === 'none' || +cs.opacity === 0) continue;
          const tx = (n.textContent || '').trim(); if (tx && re.test(tx)) out.push((n.id ? '#' + n.id : n.className ? '.' + String(n.className).split(' ')[0] : n.tagName) + ': ' + tx.slice(0, 80));
        }
        return out;
      });
      await shot(T.page, 'S8', 1);
      await report(T.page, 'S8');
      console.log('S8 visible offline words after ready: ' + JSON.stringify(words));
      console.log(`S8 shown connected after ${r.ok ? r.ms + ' ms' : 'NEVER'}; says ${T.fake.st.says.length}`);
      check(r.ok && r.ms <= SHOWN_MS, `S8 long outage replay: connected within ${SHOWN_MS} ms of the host being back`);
      check(words.length === 0, 'S8 nothing on screen still says disconnected once ready');
    } finally { await T.close(); }
  },
  async S9(browser, web) {
    // a superseded session finishing late: the old socket's resume handshake was slow, the path died, a new session got
    // ready — then the old one's handshake finished and painted 「正在恢复连接」 over a ready session (sends still work)
    const T = await setup(browser, web);
    try {
      await T.page.evaluate(() => { window.__t.slowKeys = 15000; });
      T.fake.swapHost();                               // up:true on the ready socket → a resume on it, its key 15 s slow
      await sleep(300);
      T.sim.blackhole({existing: true, fresh: false, forever: true});   // that socket's path dies; new sockets flow
      const t0 = Date.now();
      await T.page.waitForFunction(() => window.__ajState === 'ready', null, {timeout: 30000, polling: 50});
      console.log(`S9 new session ready after ${Date.now() - t0} ms`);
      await sleep(Math.max(0, 15500 - (Date.now() - t0) + 300));   // the old handshake's key has resolved by now
      const r = await shownWithin(T.page, SHOWN_MS);
      await sleep(6000);
      const still = await T.page.evaluate(SHOWN);
      const said = T.fake.st.says.length;
      await say(T.page, 'r0103 after the late handshake');
      await sleep(2000);
      await report(T.page, 'S9');
      check(r.ok && still, `S9 a late handshake of a superseded session never leaves a ready page showing disconnected (${r.ok ? r.ms + ' ms' : 'not shown'})`);
      check(T.fake.st.says.length > said, 'S9 the ready page sends (the session itself was fine)');
    } finally { web.setVersion(web.base); await T.close(); }
  },
  async S5b(browser, web) {
    // the same while the page cannot reach the computer (the offline card offers 「更新并刷新」): an old page that cannot
    // connect must follow the newer web page by itself after 10 s idle, draft kept — never wait for a click
    const T = await setup(browser, web);
    try {
      await T.page.evaluate(() => { window.__sameDocument = 1; });
      const draft = 'r0103 离线草稿 keep me';
      await T.page.fill('#input', draft);
      await T.page.evaluate(() => document.getElementById('input').blur());
      T.fake.setUp(false);                             // the computer is away: the page stays on 「Agent J 主机离线」
      await sleep(7000);
      web.setVersion(web.bump);
      await T.page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
      const reloaded = await T.page.waitForFunction(() => window.__sameDocument !== 1 && document.readyState === 'complete' && !!document.getElementById('input'), null, {timeout: 45000, polling: 250}).then(() => true, () => false);
      await sleep(1500);
      const v = reloaded ? await T.page.inputValue('#input').catch(() => '') : '';
      console.log(`S5b reloaded by itself while offline: ${reloaded}; draft after: ${JSON.stringify(v)}`);
      check(reloaded, 'S5b newer web version while disconnected: the idle page refreshes by itself');
      check(v === draft, 'S5b the draft survives that refresh');
      T.fake.setUp(true);
      const r = await shownWithin(T.page, SHOWN_MS + 10000);
      check(r.ok, 'S5b the refreshed page connects once the computer is back');
    } finally { web.setVersion(web.base); await T.close(); }
  },
  async S10(browser, web) {
    // 「更新并刷新」 always reloads: 12-11 11:56–11:57 the owner pressed it on the M1 and the host saw no new page (same session
    // id before and after) — the button waits for the service-worker registry first, unbounded
    const T = await setup(browser, web);
    try {
      await T.page.evaluate(() => { window.__sameDocument = 1; window.__t.swHang = true; });
      const t0 = Date.now();
      await T.page.evaluate(() => { import('/js/settings.js').then((m) => { m.refreshApp(); }); });
      const reloaded = await T.page.waitForFunction(() => window.__sameDocument !== 1 && !!document.getElementById('input'), null, {timeout: 12000, polling: 100}).then(() => true, () => false);
      console.log(`S10 「更新并刷新」 with a stuck service-worker registry: ${reloaded ? 'reloaded in ' + (Date.now() - t0) + ' ms' : 'no reload in 12 s'}`);
      check(reloaded && Date.now() - t0 <= 8000, 'S10 更新并刷新 reloads even when the service-worker registry never answers');
    } finally { await T.close(); }
  },
  async S4(browser, web) {
    const T = await setup(browser, web);
    try {
      await vis(T.page, 'hidden');
      T.fake.setUp(false); T.sim.refuse(); await sleep(400); T.sim.restore();
      await sleep(1600); T.fake.setUp(true);
      await sleep(8000);                               // still in the background a while after the host came back
      await vis(T.page, 'visible');
      const r = await shownWithin(T.page, SHOWN_MS + 25000);
      await report(T.page, 'S4');
      console.log(`S4 shown connected ${r.ok ? r.ms + ' ms' : 'NEVER (30 s)'} after coming to the front`);
      check(r.ok && r.ms <= SHOWN_MS, `S4 background during the blip: shows connected within ${SHOWN_MS} ms of coming to the front`);
    } finally { await T.close(); }
  },
  async S5(browser, web) {
    const T = await setup(browser, web);
    try {
      await T.page.evaluate(() => { window.__sameDocument = 1; });
      const draft = 'r0103 草稿 keep me';
      await T.page.fill('#input', draft);
      await T.page.evaluate(() => document.getElementById('input').blur());
      web.setVersion(web.bump);                       // the web server now serves a newer version.json
      await T.page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));   // version check on focus
      const reloaded = await T.page.waitForFunction(() => window.__sameDocument !== 1 && window.__ajState === 'ready', null, {timeout: 40000, polling: 250}).then(() => true, () => false);
      const v = reloaded ? await T.page.inputValue('#input').catch(() => '') : '';
      console.log(`S5 reloaded by itself: ${reloaded}; draft after: ${JSON.stringify(v)}`);
      check(reloaded, 'S5 newer web version: the idle, connected page refreshes by itself');
      check(v === draft, 'S5 the draft survives the refresh');
    } finally { await T.close(); }
  },
};

// A web server whose version.json can be bumped (S5): a copy of public/ in a temp dir.
async function versionedWeb() {
  const src = process.env.AJ_TEST_WEB_PUBLIC || PUBLIC_DIR;
  const dir = join(process.env.R0103_TMP || join(process.env.HOME, '.cache/r0103-tmp'), 'public-' + process.pid);
  mkdirSync(dir, {recursive: true});
  cpSync(src, dir, {recursive: true});
  const vj = JSON.parse(readFileSync(join(dir, 'version.json'), 'utf8'));
  const [a, b, c] = vj.version.split('.').map(Number);
  const web = await startWebServer({publicDir: dir});
  web.bump = `${a}.${b}.${c + 1}`; web.base = vj.version;
  web.setVersion = (v) => writeFileSync(join(dir, 'version.json'), JSON.stringify({...vj, version: v}));
  return web;
}

import {existsSync} from 'node:fs';
const CHROMIUM = process.env.CHROMIUM || '/usr/bin/chromium';   // the system Chromium (as p44's owner-shot-guard), not a pinned download
const browser = await PW[BROWSER].launch(BROWSER === 'chromium' && existsSync(CHROMIUM) ? {executablePath: CHROMIUM} : {});
const web = await versionedWeb();
try {
  for (const k of Object.keys(SCEN)) {
    if (ONLY.length && !ONLY.includes(k)) continue;
    console.log(`--- ${BROWSER} ${k}`);
    try { await SCEN[k](browser, web); } catch (e) { failed++; console.log(`FAIL ${k} harness: ${String(e.stack || e).slice(0, 600)}`); }
  }
} finally {
  await browser.close().catch(() => {});
  await web.close?.();
  await web.stop?.();
}
console.log(failed ? `FAIL ${failed}` : 'ALL PASS');
process.exit(failed ? 1 : 0);
