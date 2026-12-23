// 0.30.8 (chairman 11-11 09:2x, Oppo, Android home-screen app): one tap on the microphone used to open the recording card;
// now the card opens and closes at once, three or four taps until it stays. The real paired page in Chromium with Android
// emulation (Pixel UA, touch, display-mode standalone) and a controlled getUserMedia: the native permission prompt is played
// as the event orders Android Chrome can deliver around it — the press taken away (pointercancel / lost capture) before the
// window blur, the page hidden and shown again by a system dialog, then focus back — before the grant / denial settles.
// The prompt itself, ColorOS and a real Oppo are not emulated (GAP, see the report).
//   node web/test/p0308-mic-android.mjs              → the working tree
//   node web/test/p0308-mic-android.mjs --baseline   → ffd7ca9b9d (0.30.7 cand) public/, expected red
// Screens (390 / 1440 × dark / light × zh / en): idle · permission pending · recording · denied → reports/qa/p0308-mic/<after|before>/
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {execFileSync} from 'node:child_process';
import {mkdirSync, mkdtempSync, rmSync, writeFileSync} from 'node:fs';
import {homedir} from 'node:os';
import {join} from 'node:path';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import { guardPlaywright } from './owner-shot-guard.mjs';   // owner shots: placeholder words fail the capture

const pw = guardPlaywright(createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE || '/tmp/aj-webmcp-playwright/node_modules/playwright'));
const baseline = process.argv.includes('--baseline'), BASE = process.env.P0308_BASE || 'ffd7ca9b9d';
const out = join(process.env.OLARES_RUN_OUT || 'reports/qa/p0308-mic', baseline ? 'before' : 'after');
mkdirSync(out, {recursive: true});
let temp = null;
if (baseline) {
  mkdirSync(join(homedir(), '.cache'), {recursive: true});
  temp = mkdtempSync(join(homedir(), '.cache', 'p0308-base-'));
  execFileSync('tar', ['-x', '-C', temp], {input: execFileSync('git', ['archive', BASE, 'web/public'], {maxBuffer: 200e6})});
}
const web = await startWebServer(baseline ? {publicDir: temp + '/web/public'} : {}), fake = await startFakeHost();
const browser = await pw.chromium.launch(process.env.CHROMIUM ? {executablePath: process.env.CHROMIUM} : {});
const ANDROID_UA = 'Mozilla/5.0 (Linux; Android 14; PHB110 Build/UP1A.231005.007) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36';
const rows = [], shots = [];

const stubs = () => {
  window.Audio = undefined;
  window.AudioContext = window.webkitAudioContext = class { resume() { return Promise.resolve(); } close() { return Promise.resolve(); } createMediaStreamSource() { throw Error('meter unavailable'); } };
  window.__vis = 'visible';
  Object.defineProperty(document, 'visibilityState', {get: () => window.__vis, configurable: true});
  Object.defineProperty(document, 'hidden', {get: () => window.__vis !== 'visible', configurable: true});
  const mm = window.matchMedia.bind(window);   // the Android home-screen app (WebAPK): display-mode standalone
  window.matchMedia = (q) => /display-mode:\s*standalone/.test(q) ? mm('(min-width:0px)') : mm(q);
  window.__requests = []; window.__tracks = []; window.__recs = [];
  Object.defineProperty(navigator, 'mediaDevices', {configurable: true, value: {getUserMedia: (c) => new Promise((resolve, reject) => window.__requests.push({c, resolve, reject}))}});
  window.__source = () => {
    const tracks = [Object.assign(new EventTarget(), {enabled: true, readyState: 'live', stop() { this.enabled = false; this.readyState = 'ended'; }, getSettings: () => ({noiseSuppression: false})})];
    window.__tracks.push(tracks);
    return {getTracks: () => tracks, getAudioTracks: () => tracks, getVideoTracks: () => []};
  };
  window.MediaRecorder = class { static isTypeSupported() { return true; } constructor(s) { this.stream = s; this.state = 'inactive'; this.mimeType = 'audio/webm'; window.__recs.push(this); } start() { this.state = 'recording'; } requestData() {} stop() { this.state = 'inactive'; setTimeout(() => this.onstop?.(), 20); } };
};

try {
  for (const width of [390, 1440]) for (const scheme of ['dark', 'light']) for (const lang of ['zh', 'en']) {
    const ctx = await browser.newContext({viewport: {width, height: 844}, colorScheme: scheme, isMobile: width === 390, hasTouch: true, userAgent: ANDROID_UA, deviceScaleFactor: width === 390 ? 2 : 1, serviceWorkers: 'block', locale: lang === 'zh' ? 'zh-CN' : 'en-US'});
    await ctx.addInitScript(stubs);
    const p = await ctx.newPage(), errors = [];
    p.on('pageerror', (e) => errors.push(e.message));
    fake.reset(); fake.setUp(true);
    await p.goto(fake.newPairing(web.url + '?lang=' + lang));
    await p.waitForFunction(() => window.__ajState === 'awaiting-approval').catch(async (e) => { console.error(JSON.stringify({phase: 'pairing', state: await p.evaluate(() => window.__ajState), view: await p.evaluate(() => document.body.dataset.view), errors})); throw e; });
    await fake.approve();
    await p.waitForFunction(() => window.__ajState === 'ready');
    await p.evaluate(() => { document.getElementById('phone-env-dismiss')?.click(); document.getElementById('a2hs-ok')?.click(); });
    await p.waitForTimeout(300);
    const tag = `${width}-${scheme}-${lang}`;
    const shot = async (state) => { const f = `${out}/${tag}-${state}.png`; await p.screenshot({path: f}); shots.push(f); };
    const ev = (type, extra = {}) => p.locator('#mic').dispatchEvent(type, {pointerId: 1, pointerType: 'touch', button: 0, isPrimary: true, clientX: 100, clientY: 760, ...extra});
    const begin = async () => { const n = await p.evaluate(() => window.__requests.length); await ev('pointerdown'); await p.waitForFunction((n) => window.__requests.length === n + 1, n); };
    const up = () => ev('pointerup');
    const blur = () => p.evaluate(() => dispatchEvent(new Event('blur')));
    const focus = () => p.evaluate(() => dispatchEvent(new Event('focus')));
    // One system gesture arrives as events a few ms apart, and the product decides within 160 ms (PROMPT_WAIT_MS) and 500 ms
    // (PTT_MIN_MS). Sent one driver round trip each, a full CPU stretched them past those windows. So a burst runs inside the
    // page, back to back in one task: a name is an event, a number is a pause in ms.
    const burst = (...steps) => p.evaluate(async (steps) => {
      const mic = document.getElementById('mic');
      for (const s of steps) {
        if (typeof s === 'number') { await new Promise((r) => setTimeout(r, s)); continue; }
        if (s === 'blur' || s === 'focus') dispatchEvent(new Event(s));
        else if (s === 'hidden' || s === 'visible') { window.__vis = s; document.dispatchEvent(new Event('visibilitychange')); }
        else mic.dispatchEvent(new PointerEvent(s, {bubbles: true, cancelable: true, composed: true, pointerId: 1, pointerType: 'touch', button: 0, isPrimary: true, clientX: 100, clientY: 760}));
      }
    }, steps);
    const tap = async () => { const n = await p.evaluate(() => window.__requests.length); await burst('pointerdown', 'pointerup'); await p.waitForFunction((n) => window.__requests.length === n + 1, n); };
    const until = async (fn, what, ms = 15000) => { for (const t0 = Date.now(); !(await fn());) { if (Date.now() - t0 > ms) assert.fail(what); await p.waitForTimeout(25); } };
    const closed = async () => !(await card());
    const vis = (v) => p.evaluate((v) => { window.__vis = v; document.dispatchEvent(new Event('visibilitychange')); }, v);
    const grant = () => p.evaluate(() => window.__requests.at(-1).resolve(window.__source()));
    const deny = () => p.evaluate(() => window.__requests.at(-1).reject(new DOMException('Permission denied', 'NotAllowedError')));
    const card = () => p.evaluate(() => !document.getElementById('ptt').hidden);
    const recording = () => p.evaluate(() => !document.getElementById('ptt').hidden && window.__recs.at(-1)?.state === 'recording' && window.__recs.at(-1).stream.getTracks().every((t) => t.enabled && t.readyState === 'live'));
    const stopped = () => p.evaluate(() => window.__tracks.every((ts) => ts.every((t) => !t.enabled && t.readyState === 'ended')));
    const settle = async () => {   // no take left over for the next case
      await p.evaluate(() => { const c = document.getElementById('pttCancel'); if (!document.getElementById('ptt').hidden && c && c.getClientRects().length) c.click(); });
      await p.evaluate(() => dispatchEvent(new Event('pagehide')));
      await p.waitForTimeout(460);
    };
    const check = async (name, fn) => {
      try { await fn(); rows.push({tag, name, pass: true}); }
      catch (e) { rows.push({tag, name, pass: false, error: e.message.split('\n')[0]}); }
      await settle();
    };
    const first = tag === '390-dark-zh';   // the event-order matrix once per run; every combination gets the four screens

    await shot('idle');
    // ① Android Chrome permission prompt: the press is taken away (pointercancel + lostpointercapture) before the blur
    await check('android prompt: pointercancel before blur, granted → the card stays and records', async () => {
      await begin(); await burst('pointercancel', 'lostpointercapture', 'blur');
      await p.waitForTimeout(150);
      assert.ok(await card(), 'the recording card closed while the permission prompt was up (闪退)');
      await shot('pending');
      await grant(); await focus();
      await p.waitForFunction(() => window.__recs.at(-1)?.state === 'recording', null, {timeout: 2000}).catch(() => {});
      assert.ok(await recording(), 'the granted microphone did not start recording on the first tap');
      await shot('recording');
      assert.ok(await p.locator('#pttCancel').isVisible(), 'cancel reachable');
      await p.locator('#pttCancel').click(); assert.ok(await stopped(), 'cancel stops every track');
    });
    // the owner reads the prompt for as long as they like, and it may swallow the release without any cancel event: the 500 ms
    // release grace of an open microphone (relay.js MIC_BLUR_RELEASE_MS) must not end a take that is still waiting for it
    for (const [how, lose] of [['no release event', async () => {}], ['pointercancel after the blur', () => ev('pointercancel')]])
      await check(`android prompt: read for 1.2 s, ${how} → still there, granted → records`, async () => {
        await begin(); await blur(); await lose();
        const t0 = Date.now(); while (Date.now() - t0 < 1200) { assert.ok(await card(), `the card closed ${Date.now() - t0} ms into the prompt`); await p.waitForTimeout(50); }
        await grant(); await focus();
        await p.waitForFunction(() => window.__recs.at(-1)?.state === 'recording', null, {timeout: 5000}).catch(() => {});
        assert.ok(await recording(), 'the grant did not start the recording');
        await p.locator('#pttCancel').click(); assert.ok(await stopped(), 'cancel stops every track');
      });
    if (first) {
      await check('android prompt: lost capture only (no pointercancel), then blur, granted → records', async () => {
        await begin(); await burst('lostpointercapture', 120, 'blur'); await grant(); await focus();
        await p.waitForFunction(() => window.__recs.at(-1)?.state === 'recording', null, {timeout: 2000}).catch(() => {});
        assert.ok(await recording(), 'closed on a lost capture while the microphone was opening');
      });
      // ② a system dialog hides the page for a moment (blur → hidden → visible → focus), the grant lands after the return
      await check('system dialog: blur → hidden → visible → focus, granted after return → records', async () => {
        await begin(); await burst('pointercancel', 'blur', 'hidden', 'visible', 'focus');
        await p.waitForTimeout(100);
        assert.ok(await card(), 'the card closed during the system permission dialog');
        await grant();
        await p.waitForFunction(() => window.__recs.at(-1)?.state === 'recording', null, {timeout: 2000}).catch(() => {});
        assert.ok(await recording(), 'the grant after the dialog did not record');
      });
      await check('system dialog after a normal pointerup: hidden → visible, granted → records', async () => {
        await tap(); await burst('blur', 'hidden', 'visible', 'focus'); await grant();
        await p.waitForFunction(() => window.__recs.at(-1)?.state === 'recording', null, {timeout: 2000}).catch(() => {});
        assert.ok(await recording(), 'a locked first tap was ended by the dialog');
      });
      // privacy boundary (P496) unchanged: nothing is captured while hidden, return never asks again
      await check('P496: a grant landing while hidden is stopped; return asks nothing', async () => {
        await begin(); await burst('pointercancel', 'blur', 'hidden'); await grant();
        await until(stopped, 'a hidden page kept a live microphone');
        const n = await p.evaluate(() => window.__requests.length);
        await vis('visible'); await focus(); await p.waitForTimeout(80);
        assert.equal(await p.evaluate(() => window.__requests.length), n, 'coming back asked for the microphone');
        assert.equal(await card(), false, 'the aborted take left a card');
        assert.equal(await p.evaluate(() => !document.getElementById('toast').hidden && /麦克风|microphone/i.test(document.getElementById('toast').textContent)), false, 'an abort (not a refusal) said 「no microphone」');
      });
      // security r1 L3: the wait is bounded (PROMPT_HIDE_MAX_MS = 3 s) — a long hide, then the grant answered on return,
      // must not start a locked recording without another tap; a short hide (the Android prompt switch) still records
      const noMicToast = () => p.evaluate(() => !document.getElementById('toast').hidden && /麦克风|microphone/i.test(document.getElementById('toast').textContent));
      await check('L3: hidden 5 s while opening → visible → grant → closed quietly, no MediaRecorder, nothing live', async () => {
        await begin(); await burst('pointercancel', 'blur', 'hidden');
        await p.waitForTimeout(5000);
        await vis('visible'); await focus(); await p.waitForTimeout(80);
        assert.equal(await card(), false, 'the take survived a 5 s hide');
        const recs = await p.evaluate(() => window.__recs.length);
        await grant(); await p.waitForTimeout(300);
        assert.equal(await p.evaluate(() => window.__recs.length), recs, 'a MediaRecorder was created after the return');
        assert.ok(await stopped(), 'the late grant was kept live');
        assert.equal(await card(), false, 'the card came back');
        assert.equal(await noMicToast(), false, 'closing after a long hide said 「no microphone」');
      });
      await check('L3: hidden 0.5 s while opening → visible → grant → the take continues locked and records', async () => {
        await begin(); await burst('pointercancel', 'blur', 'hidden');
        await p.waitForTimeout(500);
        await vis('visible'); await focus(); await p.waitForTimeout(80);
        assert.ok(await card(), 'a short prompt hide closed the take (the Android fix regressed)');
        await grant();
        await p.waitForFunction(() => window.__recs.at(-1)?.state === 'recording', null, {timeout: 2000}).catch(() => {});
        assert.ok(await recording(), 'the grant after a short hide did not record');
        assert.ok(await p.locator('#pttCancel').isVisible(), 'locked: cancel on screen');
      });
      await check('P496: pagehide while the prompt is up ends the take and stops a late grant', async () => {
        await begin(); await burst('pointercancel', 'blur'); await p.evaluate(() => dispatchEvent(new Event('pagehide'))); await grant();
        await until(stopped, 'the late grant was kept'); await until(closed, 'the card stayed');
      });
      await check('recording hidden mid-take still ends as an interruption (P182/P496)', async () => {
        await tap(); await grant();
        await p.waitForFunction(() => window.__recs.at(-1)?.state === 'recording');
        await vis('hidden'); await until(stopped, 'tracks live while hidden');
        await vis('visible');
      });
      // unchanged contracts
      await check('ordinary first tap (no prompt) locks and records', async () => {
        await tap(); await grant();
        await p.waitForFunction(() => window.__recs.at(-1)?.state === 'recording');
        assert.ok(await recording());
      });
      await check('slide out to cancel while opening still cancels on pointercancel', async () => {
        await begin(); await ev('pointermove', {clientX: 100, clientY: 400}); await ev('pointercancel'); await grant();
        await until(closed, 'a cancelled press was locked'); await until(stopped, 'the late grant was kept');
      });
      await check('a plain touch cancel while opening (no prompt, no blur) still cancels — never locks (P272)', async () => {
        await begin(); await ev('pointercancel'); await until(closed, 'a cancelled press was locked');
        await grant(); await until(stopped, 'the late grant was kept');
      });
      await check('a hold already recording still cancels on pointercancel (P181)', async () => {
        await begin(); await grant(); await p.waitForFunction(() => window.__recs.at(-1)?.state === 'recording');
        await ev('pointercancel');
        await until(closed, 'the hold went on'); await until(stopped, 'tracks live after a cancel');
      });
      await check('explicit cancel while the prompt is up stops the late grant', async () => {
        await begin(); await burst('pointercancel', 'blur'); await p.locator('#pttCancel').click(); await grant();
        await until(stopped, 'the late grant was kept'); await until(closed, 'the card stayed');
      });
      // 举一反三: the QR scanner is the same class (camera prompt behind a system dialog that hides the page)
      const scanGrant = () => p.evaluate(() => { const c = document.createElement('canvas'); c.width = 64; c.height = 64; c.getContext('2d').fillRect(0, 0, 64, 64); const s = c.captureStream(5); window.__scanStream = s; window.__requests.at(-1).resolve(s); });
      const scanOpen = async () => { const n = await p.evaluate(() => window.__requests.length); await p.evaluate(() => document.getElementById('scanBtn').click()); await p.waitForFunction((n) => window.__requests.length === n + 1 && !!window.__requests.at(-1).c?.video, n); };
      const scanLeave = () => p.evaluate(() => { if (document.body.dataset.view === 'scan') history.back(); });
      await check('QR scan: a system camera dialog (hidden → visible) keeps the scanner, the grant shows the camera', async () => {
        await scanOpen(); await blur(); await vis('hidden'); await vis('visible'); await focus();
        assert.equal(await p.evaluate(() => document.body.dataset.view), 'scan', 'the scanner closed while the camera was being asked for');
        await scanGrant();
        await p.waitForFunction(() => !document.getElementById('scan-box').hidden, null, {timeout: 2000}).catch(() => {});
        assert.ok(await p.evaluate(() => !document.getElementById('scan-box').hidden && window.__scanStream.getTracks().every((t) => t.readyState === 'live')), 'granted camera not shown');
        await vis('hidden'); await p.waitForTimeout(50);
        assert.ok(await p.evaluate(() => window.__scanStream.getTracks().every((t) => t.readyState === 'ended')), 'a live scan kept the camera while hidden');
        await vis('visible'); await scanLeave(); await p.waitForTimeout(150);
      });
      await check('QR scan: a camera grant landing while hidden is stopped', async () => {
        await scanOpen(); await vis('hidden'); await scanGrant(); await p.waitForTimeout(80);
        assert.ok(await p.evaluate(() => window.__scanStream.getTracks().every((t) => t.readyState === 'ended')), 'hidden page kept the camera');
        await vis('visible'); await scanLeave(); await p.waitForTimeout(150);
      });
      await check('L3 QR scan: hidden 5 s while asking → visible → the scanner closes; the late grant is stopped', async () => {
        await scanOpen(); await blur(); await vis('hidden');
        await p.waitForTimeout(5000);
        await vis('visible'); await focus(); await p.waitForTimeout(80);
        assert.notEqual(await p.evaluate(() => document.body.dataset.view), 'scan', 'the scanner survived a 5 s hide');
        await scanGrant(); await p.waitForTimeout(150);
        assert.ok(await p.evaluate(() => window.__scanStream.getTracks().every((t) => t.readyState === 'ended')), 'the late camera grant was kept');
        assert.ok(await p.evaluate(() => document.getElementById('scan-box').hidden), 'the camera view came back');
      });
      await check('L3 QR scan: hidden 0.5 s while asking → visible → grant shows the camera', async () => {
        await scanOpen(); await blur(); await vis('hidden');
        await p.waitForTimeout(500);
        await vis('visible'); await focus();
        assert.equal(await p.evaluate(() => document.body.dataset.view), 'scan', 'a short hide closed the scanner');
        await scanGrant();
        await p.waitForFunction(() => !document.getElementById('scan-box').hidden, null, {timeout: 2000}).catch(() => {});
        assert.ok(await p.evaluate(() => !document.getElementById('scan-box').hidden && window.__scanStream.getTracks().every((t) => t.readyState === 'live')), 'granted camera not shown');
        await scanLeave(); await p.waitForTimeout(150);
      });
    }
    // ③ denied in the prompt: the card closes and says so (the error state)
    await check('android prompt: denied → the card closes with the no-microphone notice', async () => {
      await begin(); await burst('pointercancel', 'blur'); await deny(); await focus();
      await until(closed, 'the card stayed after a denial');
      await until(() => p.evaluate(() => !document.getElementById('toast').hidden && document.getElementById('toast').textContent.trim().length > 0), 'no notice after a denial');
      await shot('denied');
      assert.ok(await stopped());
    });
    if (errors.length) rows.push({tag, name: 'no page errors', pass: false, error: errors.join(' | ').slice(0, 300)});
    await ctx.close();
  }
  // Desktop: the browser's own prompt takes the window focus for as long as the owner reads it, whatever started the take. A mouse
  // press used to be cancelled 500 ms into the prompt and a key take at once (micOpening asked for a touch). Real mouse and keys;
  // the prompt is the blur pair Chromium sends (the focused element, then the window) with document.activeElement unchanged.
  {
    const ctx = await browser.newContext({viewport: {width: 1440, height: 900}, colorScheme: 'light', hasTouch: true, isMobile: false, serviceWorkers: 'block', locale: 'zh-CN'});
    await ctx.addInitScript(stubs);
    const p = await ctx.newPage(), errors = [], tag = '1440-light-zh-desktop';
    p.on('pageerror', (e) => errors.push(e.message));
    fake.reset(); fake.setUp(true);
    await p.goto(fake.newPairing(web.url + '?lang=zh'));
    await p.waitForFunction(() => window.__ajState === 'awaiting-approval'); await fake.approve();
    await p.waitForFunction(() => window.__ajState === 'ready');
    await p.evaluate(() => { document.getElementById('phone-env-dismiss')?.click(); document.getElementById('a2hs-ok')?.click(); });
    const until = (fn, what, ms = 15000) => p.waitForFunction(fn, null, {timeout: ms, polling: 25}).catch(() => assert.fail(what));
    const CLOSED = () => document.getElementById('ptt').hidden, OPEN = () => !document.getElementById('ptt').hidden;
    const REC = () => !document.getElementById('ptt').hidden && window.__recs.at(-1)?.state === 'recording';
    const STOPPED = () => window.__tracks.every((ts) => ts.every((t) => t.readyState === 'ended'));
    // the notice in sight (ui.js: #toast or a node of its queue wears .on)
    const NOTICE = () => [document.getElementById('toast'), ...document.querySelectorAll('#notice-fifo > *')].some((n) => n && !n.hidden && n.getClientRects().length && /麦克风/.test(n.textContent));
    const QUIET = () => [document.getElementById('toast'), ...document.querySelectorAll('#notice-fifo > *')].every((n) => !n || n.hidden || !n.getClientRects().length || !/麦克风/.test(n.textContent));
    const grant = () => p.evaluate(() => window.__requests.at(-1).resolve(window.__source()));
    const touch = (type) => p.locator('#mic').dispatchEvent(type, {pointerId: 7, pointerType: 'touch', button: 0, isPrimary: true, clientX: 700, clientY: 800});
    const over = async () => { const b = await p.locator('#mic').boundingBox(); await p.mouse.move(b.x + b.width / 2, b.y + b.height / 2); };
    const ways = {
      mouse: {down: async () => { await over(); await p.mouse.down(); }, up: () => p.mouse.up()},
      touch: {down: () => touch('pointerdown'), up: () => touch('pointerup')},
      'key on the button': {down: async () => { await p.locator('#mic').focus(); await p.keyboard.down('Enter'); }, up: () => p.keyboard.up('Enter')},
      'held M key': {down: async () => { await p.evaluate(() => document.activeElement?.blur()); await p.keyboard.down('m'); }, up: () => p.keyboard.up('m')},
    };
    // the blur of the whole window; resolves with the ms after it at which the card closed, or null when it was still open after `ms`
    const lose = (ms) => p.evaluate((ms) => new Promise((done) => {
      const card = document.getElementById('ptt'), t0 = performance.now();
      const mo = new MutationObserver(() => { if (card.hidden) { mo.disconnect(); done(performance.now() - t0); } });
      mo.observe(card, {attributes: true, attributeFilter: ['hidden']});
      if (document.activeElement !== document.body) document.activeElement.dispatchEvent(new FocusEvent('blur'));
      dispatchEvent(new Event('blur'));
      setTimeout(() => { mo.disconnect(); done(card.hidden ? performance.now() - t0 : null); }, ms);
    }), ms);
    const start = async (w) => { const n = await p.evaluate(() => window.__requests.length); await w.down(); await p.waitForFunction((n) => window.__requests.length === n + 1, n); await until(OPEN, 'no recording card'); };
    const check = async (name, w, fn) => {
      try { await fn(); rows.push({tag, name, pass: true}); }
      catch (e) { rows.push({tag, name, pass: false, error: e.message.split('\n')[0]}); }
      await w.up().catch(() => {});
      await p.evaluate(() => { const c = document.getElementById('pttCancel'); if (!document.getElementById('ptt').hidden && c?.getClientRects().length) c.click(); dispatchEvent(new Event('pagehide')); });
      await until(CLOSED, 'a take was left over'); await p.waitForTimeout(460);   // LOCK_REARM_MS / DTAP_MS: the next press is a first press again
    };
    for (const [how, w] of Object.entries(ways)) {
      await check(`desktop prompt, ${how}: focus lost for 1.2 s, granted → records, cancel stops it`, w, async () => {
        await start(w);
        const at = await lose(1200); assert.equal(at, null, `the card closed ${Math.round(at)} ms into the permission prompt`);
        await grant(); await p.evaluate(() => dispatchEvent(new Event('focus')));
        await until(REC, 'the grant did not start the recording');
        assert.ok(await p.locator('#pttCancel').isVisible(), 'cancel reachable');
        await p.locator('#pttCancel').click(); await until(STOPPED, 'cancel left a live track');
      });
      await check(`desktop prompt, ${how}: denied → the card closes with the notice`, w, async () => {
        await p.keyboard.press('Escape'); await until(QUIET, 'an earlier notice stayed');
        await start(w); assert.equal(await lose(700), null, 'the card closed before the answer');
        await p.evaluate(() => window.__requests.at(-1).reject(new DOMException('Permission denied', 'NotAllowedError')));
        await until(CLOSED, 'the card stayed after a denial');
        await until(NOTICE, 'no microphone notice after a denial');
      });
    }
    for (const how of ['mouse', 'touch']) await check(`desktop, ${how}: already recording, focus lost → still the 500 ms grace, then cancelled`, ways[how], async () => {
      await start(ways[how]); await grant(); await until(REC, 'did not record');
      const at = await lose(5000); assert.ok(at !== null, 'the open microphone outlived the blur');
      assert.ok(at >= 499, `cancelled after ${at} ms, before the 500 ms grace`); await until(STOPPED, 'tracks live after the grace');
    });
    // 0.33.1 (DOTS-vr-0331-1221 item 1) gave the 500 ms to a press only and kept the keyboard rule of #508: losing the focus ends it at once
    for (const how of ['key on the button', 'held M key']) await check(`desktop, ${how}: already recording, focus lost → cancelled at once`, ways[how], async () => {
      await start(ways[how]); await grant(); await until(REC, 'did not record');
      const at = await lose(1500); assert.ok(at !== null && at < 400, `cancelled after ${at} ms`); await until(STOPPED, 'a live track was left');
    });
    await check('desktop: Tab away from the button while a key take is opening still cancels', ways['key on the button'], async () => {
      await start(ways['key on the button']); await p.evaluate(() => document.getElementById('input').focus());
      await until(CLOSED, 'the take survived leaving the button'); await grant(); await until(STOPPED, 'the late grant was kept');
    });
    if (errors.length) rows.push({tag, name: 'no page errors', pass: false, error: errors.join(' | ').slice(0, 300)});
    await ctx.close();
  }
  // security r1 L3, camera sheet (desktop only: no touch, fine pointer — the tool row's camera opens the in-page sheet)
  {
    const ctx = await browser.newContext({viewport: {width: 1440, height: 900}, colorScheme: 'dark', hasTouch: false, isMobile: false, serviceWorkers: 'block', locale: 'zh-CN'});
    await ctx.addInitScript(stubs);
    const p = await ctx.newPage(), errors = [], tag = '1440-dark-zh-desktop';
    p.on('pageerror', (e) => errors.push(e.message));
    fake.reset(); fake.setUp(true);
    await p.goto(fake.newPairing(web.url + '?lang=zh'));
    await p.waitForFunction(() => window.__ajState === 'awaiting-approval');
    await fake.approve();
    await p.waitForFunction(() => window.__ajState === 'ready');
    await p.evaluate(() => { document.getElementById('phone-env-dismiss')?.click(); document.getElementById('a2hs-ok')?.click(); });
    await p.waitForTimeout(300);
    const vis = (v) => p.evaluate((v) => { window.__vis = v; document.dispatchEvent(new Event('visibilitychange')); }, v);
    const camOpen = async () => { const n = await p.evaluate(() => window.__requests.length); await p.evaluate(() => document.getElementById('tCamera').click()); await p.waitForFunction((n) => window.__requests.length === n + 1 && !!window.__requests.at(-1).c?.video, n); };
    const camGrant = () => p.evaluate(() => { const c = document.createElement('canvas'); c.width = 64; c.height = 64; c.getContext('2d').fillRect(0, 0, 64, 64); const s = c.captureStream(5); window.__camStream = s; window.__requests.at(-1).resolve(s); });
    const sheet = () => p.evaluate(() => !document.getElementById('cam').hidden);
    const check = async (name, fn) => {
      try { await fn(); rows.push({tag, name, pass: true}); }
      catch (e) { rows.push({tag, name, pass: false, error: e.message.split('\n')[0]}); }
      await p.evaluate(() => { window.__vis = 'visible'; dispatchEvent(new Event('pagehide')); }); await p.waitForTimeout(200);
    };
    await check('L3 camera sheet: hidden 5 s while asking → visible → the sheet closes; the late grant is stopped', async () => {
      await camOpen(); await vis('hidden'); await p.waitForTimeout(5000); await vis('visible'); await p.waitForTimeout(80);
      assert.equal(await sheet(), false, 'the camera sheet survived a 5 s hide');
      await camGrant(); await p.waitForTimeout(200);
      assert.ok(await p.evaluate(() => window.__camStream.getTracks().every((t) => t.readyState === 'ended')), 'the late camera grant was kept');
      assert.equal(await sheet(), false, 'the sheet came back');
    });
    await check('L3 camera sheet: hidden 0.5 s while asking → visible → grant goes live', async () => {
      await camOpen(); await vis('hidden'); await p.waitForTimeout(500); await vis('visible');
      assert.ok(await sheet(), 'a short hide closed the camera sheet');
      await camGrant();
      await p.waitForFunction(() => document.getElementById('cam').dataset.mode === 'live', null, {timeout: 2000}).catch(() => {});
      assert.ok(await p.evaluate(() => document.getElementById('cam').dataset.mode === 'live' && window.__camStream.getTracks().every((t) => t.readyState === 'live')), 'granted camera not live');
    });
    await check('camera sheet: a live camera still closes when the page hides', async () => {
      await camOpen(); await camGrant();
      await p.waitForFunction(() => document.getElementById('cam').dataset.mode === 'live', null, {timeout: 2000});
      await vis('hidden'); await p.waitForTimeout(80);
      assert.equal(await sheet(), false); assert.ok(await p.evaluate(() => window.__camStream.getTracks().every((t) => t.readyState === 'ended')));
    });
    if (errors.length) rows.push({tag, name: 'no page errors', pass: false, error: errors.join(' | ').slice(0, 300)});
    await ctx.close();
  }
} finally {
  await browser.close(); await fake.stop(); await web.stop();
  if (temp) rmSync(temp, {recursive: true, force: true});
  writeFileSync(`${out}/results.json`, JSON.stringify({baseline, base: baseline ? BASE : 'worktree', rows, shots}, null, 2) + '\n');
}
for (const r of rows) console.log(`${r.pass ? 'PASS' : 'FAIL'} ${r.tag} ${r.name}${r.error ? ' — ' + r.error : ''}`);
console.log(`${rows.filter((r) => r.pass).length}/${rows.length} pass · ${shots.length} screens → ${out}`);
assert.ok(rows.every((r) => r.pass), '0.30.8 Android microphone first-tap assertions failed');
