// 0388 (chairman 12-02, iPhone Air home-screen app): 「重新允许」 after a refused microphone / camera — the real paired page in
// Playwright WebKit (iPhone UA, touch, home-screen standalone) against fakehost.mjs.
// Two halves:
//  M  the iOS permission behaviour played by a model of WebKit's own rules (UserMediaPermissionRequestManagerProxy):
//     a refusal is cached per document and answers every later request WITHOUT a user gesture at once; a request from a
//     gesture passes the cache and reaches the prompt; a new document (reload) empties the cache
//     (WebPageProxy::didChangeMainDocument → resetAccess). The system setting 「拒绝」 answers no at once, always.
//     Variant `doc`: the browser shell also remembers the no for the document even in a gesture → the reload path.
//     Prompt answers take ≥ 1 s (a person). Nothing is recorded: MediaRecorder constructions are counted.
//  R  the real WebKit API (Playwright's mock capture devices, permission off → on): real NotAllowedError → notice →
//     「重新允许」 → real getUserMedia granted → tracks stopped.
// Not emulated: the physical iOS prompt sheet, iOS Settings, a real iPhone (owner check on the seat preview).
//   AJ_PLAYWRIGHT_MODULE=…/playwright/index.mjs node web/test/perm-regrant-0388-webkit.mjs
//   PERM0388_OUT=<dir> (default reports/qa/perm-regrant-0388)
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {mkdirSync, writeFileSync} from 'node:fs';
import {join} from 'node:path';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import { guardPlaywright } from './owner-shot-guard.mjs';

const pw = guardPlaywright(createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE || '/tmp/aj-webmcp-playwright/node_modules/playwright'));
const out = process.env.PERM0388_OUT || 'reports/qa/perm-regrant-0388';
mkdirSync(out, {recursive: true});
const MAC_SAFARI = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Safari/605.1.15';
const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Mobile/15E148 Safari/604.1';
const web = await startWebServer({port: 0, relayCsp: 'ws://127.0.0.1:*'}), fake = await startFakeHost();
const B = await pw.webkit.launch();
const rows = [], shots = [];
const only = process.env.PERM0388_ONLY ? new RegExp(process.env.PERM0388_ONLY) : null;   // e.g. '390-light' or 'R|M4'

// The model. sessionStorage survives the reload (like the tab / app process); the per-document cache does not.
const model = () => {
  window.__recs = 0;
  // headless WPE has no audio sink (a real AudioContext / <audio> aborts the web process): the meter and cues are not under test
  window.Audio = undefined;
  window.AudioContext = window.webkitAudioContext = class { resume() { return Promise.resolve(); } close() { return Promise.resolve(); } createMediaStreamSource() { throw Error('meter unavailable'); } };
  // this WPE build has no MediaRecorder: a counting stand-in (a grant must never construct one)
  window.MediaRecorder = class { static isTypeSupported() { return true; } constructor(s) { window.__recs++; this.stream = s; this.state = 'inactive'; this.mimeType = 'audio/mp4'; } start() { this.state = 'recording'; } requestData() {} stop() { this.state = 'inactive'; setTimeout(() => this.onstop?.(), 20); } };
  if (/iPhone/.test(navigator.userAgent)) Object.defineProperty(navigator, 'standalone', {configurable: true, get: () => true});
  if (sessionStorage.getItem('__model') === 'off') return;
  let cached = false;
  window.__prompts = []; window.__asks = []; window.__stops = 0;
  const source = (c) => {
    const tracks = [Object.assign(new EventTarget(), {kind: c.video ? 'video' : 'audio', enabled: true, readyState: 'live', stop() { if (this.readyState !== 'ended') window.__stops++; this.enabled = false; this.readyState = 'ended'; }, getSettings: () => ({})})];
    return {getTracks: () => tracks, getAudioTracks: () => c.video ? [] : tracks, getVideoTracks: () => c.video ? tracks : []};
  };
  const no = () => new DOMException('The request is not allowed by the user agent or the platform in the current context.', 'NotAllowedError');
  Object.defineProperty(navigator, 'mediaDevices', {configurable: true, value: {getUserMedia: (c) => {
    const gesture = navigator.userActivation?.isActive === true && !window.__touchPress, setting = sessionStorage.getItem('__setting') || 'ask';
    const variant = sessionStorage.getItem('__variant') || 'webkit';
    window.__asks.push({gesture, setting, cached});
    if (setting === 'deny') return Promise.reject(no());
    if (cached && (!gesture || variant === 'doc')) return Promise.reject(no());
    return new Promise((resolve, reject) => window.__prompts.push({c, allow: () => resolve(source(c)), deny: () => { cached = true; reject(no()); }}));
  }}});
};

const ctxFor = async (width, scheme, {modelOn = true, ua = IPHONE} = {}) => {
  const ctx = await B.newContext({viewport: {width, height: 844}, colorScheme: scheme, isMobile: width === 390, hasTouch: width === 390, userAgent: ua, deviceScaleFactor: width === 390 ? 2 : 1, locale: 'zh-CN'});
  if (!modelOn) await ctx.addInitScript(() => sessionStorage.setItem('__model', 'off'));
  await ctx.addInitScript(model);
  const p = await ctx.newPage(), errors = [];
  p.on('pageerror', (e) => errors.push(e.message));
  fake.reset(); fake.setUp(true); fake.st.prefs = {appearance: {language: 'zh', theme: scheme}};
  await p.goto(fake.newPairing(web.url.replace('127.0.0.1', 'localhost') + '?lang=zh'));
  await p.waitForFunction(() => window.__ajState === 'awaiting-approval'); await fake.approve();
  await p.waitForFunction(() => window.__ajState === 'ready');
  await fake.send({t: 'status', s: 'idle', agent: 'claude', name: 'Agent J'});
  await p.evaluate(() => { document.getElementById('phone-env-dismiss')?.click(); document.getElementById('a2hs-ok')?.click(); });
  await p.waitForTimeout(300);
  return {ctx, p, errors};
};
// iOS: a touch pointerdown is not a gesture-privileged request in WebKit (only touchend/click are), so the press is marked
// non-gesture for the model — the reason a second press is refused at once (the chairman's screenshot).
const press = async (p) => { await p.evaluate(() => { window.__touchPress = true; }); await p.locator('#mic').dispatchEvent('pointerdown', {pointerId: 1, pointerType: 'touch', button: 0, isPrimary: true, clientX: 100, clientY: 760}); await p.evaluate(() => { window.__touchPress = false; }); };
const release = (p) => p.locator('#mic').dispatchEvent('pointerup', {pointerId: 1, pointerType: 'touch', button: 0, isPrimary: true, clientX: 100, clientY: 760});
const prompt = async (p, answer) => { await p.waitForFunction(() => window.__prompts.length > 0); await p.waitForTimeout(1100); await p.evaluate((a) => window.__prompts.shift()[a](), answer); };
const notice = (p) => p.evaluate(() => { const n = document.getElementById('toast'); return n && n.classList.contains('on') ? {text: n.querySelector('.nt-body')?.textContent || '', buttons: [...n.querySelectorAll('button.undo')].map(b => b.textContent)} : null; });
const waitNotice = (p, re) => p.waitForFunction((src) => { const n = document.getElementById('toast'); return n && n.classList.contains('on') && new RegExp(src).test(n.textContent); }, re.source, {timeout: 8000})
  .catch(async (e) => { throw Error(e.message.split('\n')[0] + ' | toast=' + JSON.stringify(await p.evaluate(() => { const n = document.getElementById('toast'); return n ? n.className + ' :: ' + n.textContent : null; })) + ' asks=' + JSON.stringify(await p.evaluate(() => window.__asks))); });
const tapButton = (p, label) => p.locator('#toast button.undo', {hasText: label}).click();
const shot = async (p, name) => { await p.waitForTimeout(600); const f = join(out, name + '.png'); await p.screenshot({path: f}); shots.push(f); };
const settings = (p, k, v) => p.evaluate(([k, v]) => sessionStorage.setItem(k, v), [k, v]);
const check = async (tag, name, fn) => {
  if (only && !only.test(tag + ' ' + name)) return;
  try { await fn(); rows.push({tag, name, pass: true}); console.log('PASS', tag, name); }
  catch (e) { rows.push({tag, name, pass: false, error: String(e.message).split('\n')[0]}); console.log('FAIL', tag, name, e.message.split('\n')[0]); }
};

try {
  for (const width of [390, 1440]) for (const scheme of ['light', 'dark']) {
    const tag = `${width}-${scheme}`, full = tag === '390-light';
    // ① the chairman's case: refused once; the press asks again with no prompt; 「重新允许」's tap reaches the prompt
    {
      const {ctx, p, errors} = await ctxFor(width, scheme);
      await check(tag, 'M1 mic refused → 「重新允许」 notice (home-screen copy); a second press is refused at once (cached), same notice', async () => {
        await press(p); await release(p); await prompt(p, 'deny');
        await waitNotice(p, /重新允许/);
        const n = await notice(p);
        assert.match(n.text, /麦克风权限被拒绝了/); assert.match(n.text, /Agent J 会自动重新打开/); assert.doesNotMatch(n.text, /设置 →/);
        assert.deepEqual(n.buttons, ['重新允许']);
        // REVIEW-0388-round2-ui (chairman 12-02 15:29): the text sits as far from the top as from the sides (≥ 20px),
        // the icon is centred on the text, the button row keeps ≥ 16px from the text
        const g = await p.evaluate(() => { const box = document.getElementById('toast'), b = box.getBoundingClientRect(), s = getComputedStyle(box);
          const tx = box.querySelector('.nt-text').getBoundingClientRect(), ic = box.querySelector('.nt-ico')?.getBoundingClientRect(), bt = box.querySelector('.nt-acts').getBoundingClientRect();
          return { top: tx.top - b.top, left: tx.left - b.left - (ic ? ic.width + parseFloat(s.columnGap) : 0) - parseFloat(s.borderLeftWidth), right: b.right - Math.max(tx.right, bt.right),
            bottom: b.bottom - Math.max(tx.bottom, bt.bottom), icoMid: ic ? ic.top + ic.height / 2 - (tx.top + tx.height / 2) : 0, textToBtn: bt.top >= tx.bottom - 1 ? bt.top - tx.bottom : bt.left - tx.right }; });
        for (const k of ['top', 'left', 'right', 'bottom']) assert.ok(g[k] >= 19.5, `${tag}: notice ${k} padding ${JSON.stringify(g)}`);
        assert.ok(Math.abs(g.icoMid) <= 2, `${tag}: icon not centred on the text ${JSON.stringify(g)}`);
        assert.ok(g.textToBtn >= 15.5, `${tag}: button too close to the text ${JSON.stringify(g)}`);
        await shot(p, `item1-${tag}-denied`);
        if (full) {
          await p.evaluate(() => document.getElementById('toast').classList.remove('on'));
          await press(p); await release(p);
          await waitNotice(p, /重新允许/);
          assert.equal(await p.evaluate(() => window.__asks.at(-1).cached && !window.__asks.at(-1).gesture), true);
        }
      });
      await check(tag, 'M1 「重新允许」 asks inside the tap → prompt → allow → 「已允许麦克风」, no reload, nothing recorded, tracks stopped', async () => {
        const nav0 = await p.evaluate(() => performance.getEntriesByType('navigation')[0]?.startTime ?? 0);
        const recs0 = await p.evaluate(() => window.__recs);
        await tapButton(p, '重新允许');
        assert.equal(await p.evaluate(() => window.__asks.at(-1).gesture), true, 'the button tap is a gesture');
        await prompt(p, 'allow');
        await waitNotice(p, /已允许麦克风/);
        assert.equal(await p.evaluate(() => window.__recs), recs0, 'a grant started a recording');
        assert.equal(await p.evaluate(() => window.__stops), 1, 'the probe stream was not stopped');
        assert.equal(await p.evaluate(() => performance.getEntriesByType('navigation')[0]?.startTime ?? 0), nav0);
        await shot(p, `item1-${tag}-granted`);
      });
      assert.deepEqual(errors, []);
      await ctx.close();
    }
    // ② the shell also keeps the no for the document → fast refusal in the tap → reload → asked at once on load
    if (full || tag === '1440-dark') {
      const {ctx, p, errors} = await ctxFor(width, scheme);
      await check(tag, 'M2 refused for the document even in a gesture → reload → asked at load → allow → granted line', async () => {
        await settings(p, '__variant', 'doc');
        await press(p); await release(p); await prompt(p, 'deny');
        await waitNotice(p, /重新允许/);
        const nav = p.waitForEvent('framenavigated');
        await tapButton(p, '重新允许');
        await nav;
        await p.waitForFunction(() => window.__ajState === 'ready', null, {timeout: 15000}); await fake.send({t: 'status', s: 'idle', agent: 'claude', name: 'Agent J'});
        await prompt(p, 'allow');
        await waitNotice(p, /已允许麦克风/);
        assert.equal(await p.evaluate(() => window.__asks.length), 1, 'asked exactly once after the reload: ' + JSON.stringify(await p.evaluate(() => window.__asks)));
        assert.equal(await p.evaluate(() => window.__asks[0].cached), false, 'the load-time ask met the old refusal (no new document)');
        assert.equal(await p.evaluate(() => Object.keys(sessionStorage).filter(k => k.startsWith('aj.permRegrant')).length), 0, 'mark left behind');
        assert.equal(await p.evaluate(() => window.__recs), 0, 'recorder constructed');
        await shot(p, `item1-${tag}-granted-after-reload`);
        await p.reload(); await p.waitForFunction(() => window.__ajState === 'ready', null, {timeout: 15000}); await fake.send({t: 'status', s: 'idle', agent: 'claude', name: 'Agent J'}); await p.waitForTimeout(500);
        assert.equal(await p.evaluate(() => window.__asks.length), 0, 'a later load asked again (loop)');
      });
      assert.deepEqual(errors, []);
      await ctx.close();
    }
    // ③ iOS Settings say 「拒绝」: tap → no at once → reload → no at once → 「允许麦克风」 → no → the iOS 18 path, no button
    {
      const {ctx, p, errors} = await ctxFor(width, scheme);
      await check(tag, 'M3 setting 拒绝 → reload once → one more tap → 「设置 → App → Safari浏览器 → 麦克风」, no loop', async () => {
        await settings(p, '__setting', 'deny');
        await press(p); await release(p);
        await waitNotice(p, /重新允许/);
        const nav = p.waitForEvent('framenavigated');
        await tapButton(p, '重新允许');
        await nav;
        await p.waitForFunction(() => window.__ajState === 'ready', null, {timeout: 15000}); await fake.send({t: 'status', s: 'idle', agent: 'claude', name: 'Agent J'});
        await waitNotice(p, /允许麦克风/);
        await tapButton(p, '允许麦克风');
        await waitNotice(p, /设置 → App → Safari浏览器 → 麦克风/);
        const n = await notice(p);
        assert.deepEqual(n.buttons, []);
        await shot(p, `item1-${tag}-settings-path`);
        await p.reload(); await p.waitForFunction(() => window.__ajState === 'ready', null, {timeout: 15000}); await fake.send({t: 'status', s: 'idle', agent: 'claude', name: 'Agent J'}); await p.waitForTimeout(500);
        assert.equal(await p.evaluate(() => window.__asks.length), 0, 'a later load asked again (loop)');
      });
      assert.deepEqual(errors, []);
      await ctx.close();
    }
  }
  // ④ the camera sheet (desktop: the phone's camera button opens the system camera, which needs no permission): Mac Safari
  {
    const {ctx, p, errors} = await ctxFor(1440, 'dark', {ua: MAC_SAFARI});
    await check('1440-dark', 'M4 Mac Safari camera sheet refused → 「相机权限被拒绝了」 + 重新允许 → allow → 「已允许相机」', async () => {
      await p.locator('#tCamera').click();
      await prompt(p, 'deny');
      await waitNotice(p, /相机权限被拒绝了/);
      await shot(p, 'item1-1440-dark-mac-camera-denied');
      await tapButton(p, '重新允许');
      await prompt(p, 'allow');
      await waitNotice(p, /已允许相机/);
    });
    await check('1440-dark', 'M5 Mac Safari setting refuses → the Safari menu path (no iPhone words)', async () => {
      await settings(p, '__setting', 'deny');
      await p.evaluate(() => document.getElementById('toast').classList.remove('on'));
      await p.locator('#mic').dispatchEvent('pointerdown', {pointerId: 1, pointerType: 'mouse', button: 0, isPrimary: true, clientX: 100, clientY: 760});
      await p.locator('#mic').dispatchEvent('pointerup', {pointerId: 1, pointerType: 'mouse', button: 0, isPrimary: true, clientX: 100, clientY: 760});
      await waitNotice(p, /麦克风权限被拒绝了.*页面会自动刷新/);
      const nav = p.waitForEvent('framenavigated');
      await tapButton(p, '重新允许');
      await nav;
      await p.waitForFunction(() => window.__ajState === 'ready', null, {timeout: 15000}); await fake.send({t: 'status', s: 'idle', agent: 'claude', name: 'Agent J'});
      await waitNotice(p, /允许麦克风/);
      await tapButton(p, '允许麦克风');
      await waitNotice(p, /Safari浏览器 → 设置 → 网站 → 麦克风/);
      await shot(p, 'item1-1440-dark-mac-settings-path');
    });
    assert.deepEqual(errors, []);
    await ctx.close();
  }
  // R: real WebKit getUserMedia (Playwright mock devices) — permission off → refusal → on → 「重新允许」 → granted
  {
    const {ctx, p, errors} = await ctxFor(390, 'dark', {modelOn: false});
    await check('390-dark', 'R real WebKit: NotAllowedError → 「重新允许」 → permission on → real getUserMedia granted, tracks stopped', async () => {
      await press(p); await release(p);
      await waitNotice(p, /重新允许/);
      await ctx.grantPermissions(['microphone']);
      await tapButton(p, '重新允许');
      await waitNotice(p, /已允许麦克风/);
      assert.equal(await p.evaluate(() => window.__recs), 0);
    });
    assert.deepEqual(errors, []);
    await ctx.close();
  }
} finally {
  writeFileSync(join(out, 'result.json'), JSON.stringify({engine: 'WebKit ' + B.version(), physical: false, rows, shots}, null, 2));
  await B.close(); await fake.stop(); await web.stop();
}
const bad = rows.filter(r => !r.pass);
console.log(`${bad.length ? 'FAIL' : 'PASS'} perm-regrant-0388 WebKit ${rows.length - bad.length}/${rows.length}; no physical iPhone claim`);
if (bad.length) process.exit(1);
