#!/usr/bin/env node
// vr-cloud-notice-layer2-1223. Two promises of a notice, on the real page with an encrypted fake host:
//  1. Popups never cover it: a notice already on screen moves above the first shared popup that opens, above a second one over that,
//     back onto the lower one, and to the middle when none is left. The field being typed in keeps its focus and its text.
//  2. It never blocks the finger: a touch that starts on a short notice scrolls the page under it and taps reach the button under it.
//     A notice too long to show whole scrolls itself, and one with its own button still takes that tap.
// Phone (390×844, touch) and desktop (1440×900, wheel + mouse), Chromium and WebKit (Playwright). Phone swipes are real touches in
// Chromium (CDP Input.dispatchTouchEvent). Playwright's WebKit has native taps but no native swipe: there the same place is wheeled,
// which picks its scroller with the same hit test.
//   node web/test/notice-layer2.mjs
//   NOTICE_LAYER2_ENGINES=chromium            one engine only (default: chromium,webkit)
//   NOTICE_LAYER2_PUBLIC=<another public/>    the same checks against another tree (the pre-fix one → the red run)
//   NOTICE_LAYER2_SHOTS=<dir>                 also save screenshots
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { guardPlaywright } from './owner-shot-guard.mjs';   // owner shots: placeholder words fail the capture
import { retryWebkitKeygen } from './webkit-keygen.mjs';

const pw = guardPlaywright(createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE || 'playwright'));
const engines = (process.env.NOTICE_LAYER2_ENGINES || 'chromium,webkit').split(',');
const publicDir = process.env.NOTICE_LAYER2_PUBLIC, shots = process.env.NOTICE_LAYER2_SHOTS;
if (shots) mkdirSync(shots, { recursive: true });
const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*', ...(publicDir ? { publicDir } : {}) });
const fake = await startFakeHost();
const SIZES = [{ name: 'phone', width: 390, height: 844, touch: true }, { name: 'desktop', width: 1440, height: 900, touch: false }];
const SHORT = '这是一条说明，完整内容显示在居中圆角通知卡内。', LONG = '这条说明很长，一屏放不下，需要在通知里往下滑才能看完。'.repeat(90);
let passed = 0, failed = 0;

async function open(browser, engine, size) {
  fake.reset();
  const context = await browser.newContext({ viewport: { width: size.width, height: size.height }, hasTouch: size.touch,
    isMobile: size.touch && engine === 'chromium',   // mobile WebKit has no wheel, the only native scroll Playwright can send it
    locale: 'zh-CN', deviceScaleFactor: 1 });
  try { return await paired(context, engine, size); } catch (e) { await context.close(); throw e; }
}
async function paired(context, engine, size) {
  if (engine === 'webkit') await retryWebkitKeygen(context);
  await context.addInitScript(() => {   // no sound card in the container
    window.AudioContext = undefined; window.webkitAudioContext = undefined;
    window.Audio = function () { return { play: async () => {}, pause() {}, addEventListener() {}, removeEventListener() {} }; };
  });
  const p = await context.newPage();
  p.setDefaultTimeout(15000);
  p.errors = [];
  p.on('pageerror', (e) => p.errors.push(String(e)));
  await p.goto(fake.newPairing(web.url.replace('127.0.0.1', 'localhost') + '?lang=zh'));   // WebKit: only localhost is a secure context
  await p.waitForFunction(() => window.__ajState === 'awaiting-approval');
  await fake.approve();
  await p.waitForFunction(() => window.__ajState === 'ready');
  await p.evaluate(async () => {
    for (const id of ['phone-env-dismiss', 'a2hs-ok']) document.getElementById(id)?.click();
    document.activeElement?.blur();
    await document.fonts.ready;
  });
  p.cdp = engine === 'chromium' ? await context.newCDPSession(p) : null;
  p.size = size;
  p.end = () => context.close();
  return p;
}
const shot = async (p, name) => { if (shots) await p.screenshot({ path: join(shots, `${p.label}-${name}.png`) }); };
const notify = (p, spec) => p.evaluate(async (s) => { const m = await import('./js/ui.js'); m.toastOff(); m.notify(s); }, spec);
const frames = (p) => p.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))));

/** The notice on screen: is it what the owner sees at its own place, and where does it sit? */
const state = (p) => p.evaluate(async () => {
  const { activeLayer } = await import('./js/layers.js');
  const n = [document.getElementById('toast'), document.getElementById('notice-fifo')].find((x) => x?.classList.contains('on'));
  if (!n) return null;
  const top = activeLayer()?.element(), r = n.getBoundingClientRect(), was = n.style.pointerEvents;
  n.style.pointerEvents = 'auto';   // only for this look: ordinary notices are not hit-testable
  const seen = [0.12, 0.5, 0.88].map((f) => n.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height * f)));
  n.style.pointerEvents = was;
  const field = top?.classList.contains('aj-shared-popup') ? [...top.querySelectorAll('input:not([type=hidden]),textarea,select')].map((e) => e.getBoundingClientRect())
    .filter((q) => q.height && q.top >= 0 && q.top < innerHeight).sort((a, b) => a.top - b.top)[0] : null;
  return { visible: seen.every(Boolean), popup: top?.classList.contains('aj-shared-popup') ? top.id : null, middle: r.top + r.height / 2, bottom: r.bottom,
    fieldTop: field?.top ?? null, mark: n.dataset.popupNotice ?? null, tier: getComputedStyle(n).zIndex, popupTier: top ? getComputedStyle(top).zIndex : null };
});
async function settled(p, popup, what) {
  let s;
  for (let i = 0; i < 40; i++) {
    s = await state(p);
    if (s && s.popup === popup && s.visible && (popup ? s.mark === '1' && Number(s.tier) === Number(s.popupTier) + 1 && (s.fieldTop === null || s.bottom <= s.fieldTop)
      : s.mark === null && Math.abs(s.middle - p.size.height / 2) < 1.5)) return s;
    await sleep(50);
  }
  assert.fail(what + ' ' + JSON.stringify(s));
}
const openName = (p) => p.evaluate(() => import('./js/agentname.js').then((m) => m.open()));
const openMail = (p) => p.evaluate(() => import('./js/mail-servers.js').then((m) => { Object.values(m).find((v) => typeof v === 'function')({ imap: {}, smtp: {} }); }));

// ---- touch ----
/** Drag up from the middle of the notice: a touch on the phone, a wheel turn where no native swipe exists. */
async function drag(p, x, y, dy) {
  if (p.size.touch && p.cdp) {
    const touch = (type, at) => p.cdp.send('Input.dispatchTouchEvent', { type, touchPoints: at === undefined ? [] : [{ x, y: at }] });
    await touch('touchStart', y);
    for (let i = 1; i <= 10; i++) { await touch('touchMove', y - dy * i / 10); await sleep(16); }
    await touch('touchEnd');
  } else { await p.mouse.move(x, y); await p.mouse.wheel(0, dy); }
}
/** A list that still glides after a swipe takes the next tap as "stop here", on a real phone too: wait until it rests. */
const rest = (p, scroller) => p.evaluate(async (s) => {
  const e = document.querySelector(s);
  for (let last = -1, same = 0, i = 0; same < 10 && i < 300; i++) { same = e.scrollTop === last ? same + 1 : 0; last = e.scrollTop; await new Promise(requestAnimationFrame); }
}, scroller);
const press = (p, x, y) => p.size.touch ? p.touchscreen.tap(x, y) : p.mouse.click(x, y);
const noticeBox = (p) => p.evaluate(() => {
  const n = [document.getElementById('toast'), document.getElementById('notice-fifo')].find((x) => x?.classList.contains('on')), r = n.getBoundingClientRect();
  return { x: r.left + r.width / 2, y: r.top + r.height / 2, height: r.height, cls: n.className };
});
/** Where a drag that starts on the notice goes: `page` = the scroller under it, `own` = the notice itself. */
async function dragNotice(p, scroller) {
  const at = await noticeBox(p);
  const read = () => p.evaluate((s) => ({ page: document.querySelector(s).scrollTop, own: Math.max(document.getElementById('toast').scrollTop, document.getElementById('notice-fifo')?.scrollTop || 0) }), scroller);
  await p.evaluate((s) => { document.querySelector(s).scrollTop = 0; }, scroller);
  await frames(p); await frames(p);   // WebKit's scrolling thread picks the scroller from the last painted frame
  await drag(p, at.x, at.y, 120);
  let now;
  for (let i = 0; i < 20; i++) { now = await read(); if (now.page > 40 || now.own > 40) break; await sleep(50); }
  return { ...at, ...now, on: await p.evaluate(() => !!document.querySelector('.toast.on')) };
}
/** Show a notice the way the app does (its own duration and lane), but keep it up: a loaded machine needs longer than 1.8 s to drag. */
const held = (p, how, text) => p.evaluate(async ([h, t]) => {
  const m = await import('./js/ui.js'), real = window.setTimeout;
  m.toastOff();
  window.setTimeout = (f, ms, ...rest) => real(f, ms === 1800 || ms === 2000 ? 60000 : ms, ...rest);
  try { if (h === 'toast') m.toast(t); else m.noticeSheet('', t); } finally { window.setTimeout = real; }
}, [how, text]);
const longReply = async (p) => {
  await fake.addTurn({ k: 'phone', dev: 'x', text: '上一条' }, '上一条回复。');
  await fake.addTurn({ k: 'phone', dev: 'x', text: '写长一点' }, Array.from({ length: 60 }, (_, i) => `第 ${i + 1} 段。这一段用来把消息列表撑长，方便滑动。`).join('\n\n'));
  await p.waitForFunction(() => { const m = document.getElementById('main'); return m.scrollHeight > m.clientHeight + 400; });
};
const mainBox = (p) => p.evaluate(() => { const m = document.getElementById('main'), cs = getComputedStyle(m); return [m.getBoundingClientRect().height, m.scrollHeight, cs.paddingBottom, cs.marginBottom]; });
/** A button of the page exactly under the notice; counts its clicks. */
const under = (p, at) => p.evaluate(({ x, y }) => {
  const b = document.createElement('button');
  b.id = 'under'; b.textContent = '下面的按钮'; b.style.cssText = `position:fixed;left:${x - 40}px;top:${y - 22}px;width:80px;height:44px;z-index:1`;
  window.__under = 0; b.onclick = () => { window.__under++; };
  const open = [...document.querySelectorAll('#settings')].find((n) => !n.hidden); (open || document.body).append(b);
}, at);

const checks = {
  // ---- 1. above every popup ----
  'a notice already up stays visible when the first popup opens': async (p) => {
    await notify(p, { kind: 'info', shape: 'square', text: SHORT, ms: 60000 });
    await settled(p, null, 'before: in the middle');
    await openName(p); await frames(p);
    await shot(p, 'first-popup');
    await settled(p, 'nameDlg', 'popup open: above it and clear of its field');
    await p.locator('#nameCancel').click();
    await settled(p, null, 'popup closed: back in the middle');
  },
  'two popups in a row, then closed one by one': async (p) => {
    await notify(p, { kind: 'info', shape: 'square', text: SHORT, ms: 60000 });
    await settled(p, null, 'before');
    await openName(p); await settled(p, 'nameDlg', 'first popup');
    await openMail(p); await settled(p, 'mail-servers', 'second popup'); await shot(p, 'two-popups');
    await p.locator('#mail-servers button[type=button]').first().click(); await settled(p, 'nameDlg', 'second closed');
    await p.locator('#nameCancel').click(); await settled(p, null, 'both closed');
  },
  'a popup that moves up a tier takes the notice along': async (p) => {
    await openName(p);
    await notify(p, { kind: 'info', shape: 'square', text: SHORT, ms: 60000 });
    const first = await settled(p, 'nameDlg', 'before');
    // what the approval card does when it shows the next request: a new data-card on the same popup, with its rows swapped
    await p.evaluate(() => { const d = document.getElementById('nameDlg'); d.dataset.card = 'a|2'; const row = document.createElement('i'); d.append(row); row.remove(); });
    const next = await settled(p, 'nameDlg', 'after');
    assert.ok(Number(next.tier) > Number(first.tier), JSON.stringify({ first, next }));
  },
  'typing in the popup keeps focus and text while notices come and go': async (p) => {
    await notify(p, { kind: 'info', shape: 'square', text: SHORT, ms: 60000 });
    await settled(p, null, 'before');
    await openName(p);
    const field = p.locator('#nameInput');
    await field.click(); await field.fill('');
    await p.evaluate(() => { window.__blur = 0; document.getElementById('nameInput').addEventListener('blur', () => { window.__blur++; }); });
    await p.keyboard.type('Leo'); await settled(p, 'nameDlg', 'while typing');
    await notify(p, { kind: 'info', shape: 'square', text: '又来了一条说明，同样显示在居中的通知卡里。', ms: 60000 });
    await p.keyboard.type(' de'); await settled(p, 'nameDlg', 'a second notice while typing');
    await p.evaluate(() => import('./js/ui.js').then((m) => m.toastOff()));
    await p.keyboard.type('sk');
    assert.deepEqual(await p.evaluate(() => [document.activeElement.id, document.activeElement.value, window.__blur]), ['nameInput', 'Leo desk', 0]);
  },
  'no notice on screen: page changes cost nothing': async (p) => {
    const count = (on) => p.evaluate(async (show) => {
      const m = await import('./js/ui.js'); m.toastOff();
      if (show) m.notify({ kind: 'info', shape: 'square', text: '说明', ms: 60000 });
      const real = window.queueMicrotask; let n = 0;
      window.queueMicrotask = (f) => { if (f.name === 'followPopup') n++; return real(f); };
      for (let i = 0; i < 20; i++) { const d = document.createElement('i'); d.hidden = true; document.body.append(d); await new Promise((r) => setTimeout(r)); d.remove(); await new Promise((r) => setTimeout(r)); }
      window.queueMicrotask = real; m.toastOff(); return n;
    }, on);
    assert.equal(await count(false), 0, 'idle without a notice');
    assert.ok(await count(true) > 0, 'the counter sees the check while a notice is up');
  },
  // ---- 2. never in the finger's way ----
  'an ordinary notice: the message list scrolls under the finger': async (p) => {
    await longReply(p);
    for (const [what, text] of [['circle', '已发送'], ['square', SHORT]]) {
      await held(p, 'toast', text);
      const r = await dragNotice(p, '#main');
      assert.ok(r.cls.includes(what) && r.on && r.page > 40 && r.own === 0, what + ' ' + JSON.stringify(r));
    }
    await shot(p, 'list-scrolled');
  },
  // 12-23 18:2x acceptance of PR #80: the receipt of a command stands in the reply card, between the text and its bar; a finger on it did nothing
  'a receipt without a button (已发送 /clear): the message list scrolls under the finger, and no line is lost behind it': async (p) => {
    await longReply(p);
    const plain = await mainBox(p);
    await p.evaluate(() => import('./js/ui.js').then((m) => { m.toastOff(); m.executionToast('已发送 /clear', 60000); }));
    const r = await dragNotice(p, '#main');
    await shot(p, 'receipt-drag');
    assert.ok(/\brect\b/.test(r.cls) && !r.cls.includes('over-dlg') && r.on && r.page > 40 && r.own === 0, JSON.stringify(r));
    // read to the very end while it is up: the last line stands above it
    const end = await p.evaluate(() => { const m = document.getElementById('main'); m.scrollTop = m.scrollHeight;
      return { words: document.querySelector('#words > :last-child').getBoundingClientRect().bottom, notice: document.getElementById('toast').getBoundingClientRect().top }; });
    assert.ok(end.words <= end.notice, 'the last line is above the receipt ' + JSON.stringify(end));
    await shot(p, 'receipt-end');
    // relay.js keepPlace() holds the reader's place at the very end, so that room stays until the reader scrolls up
    await p.evaluate(() => import('./js/ui.js').then((m) => m.toastOff())); await frames(p);
    await p.evaluate(() => { document.getElementById('main').scrollTop = 0; }); await frames(p);
    assert.deepEqual(await mainBox(p), plain, 'the list is as it was once the receipt is gone and the reader has scrolled up');
  },
  'a notice in the reply card with a button, a close button or a command: nothing scrolls under it, its button answers': async (p) => {
    await longReply(p);
    const specs = [
      ['.undo', { kind: 'confirm', text: '要现在处理吗？', ms: 60000 }],
      ['.nt-close', { kind: 'info', shape: 'rect', text: '页面刷新没有生效，请稍后再试一次。', close: '关闭', ms: 60000 }],
      ['.cc-btn', { kind: 'info', shape: 'rect', text: '在终端运行 `agentj pair` 再扫码。', ms: 60000 }],
    ];
    for (const [button, spec] of specs) {
      await p.evaluate(async (x) => { const m = await import('./js/ui.js'); window.__did = 0; m.toastOff(); m.notify({ ...x, ...(x.kind === 'confirm' ? { actions: [{ label: '处理', fn: () => { window.__did++; } }] } : {}) }); }, spec);
      const r = await dragNotice(p, '#main');
      assert.ok(/\brect\b/.test(r.cls) && !r.cls.includes('over-dlg') && r.on && r.page === 0, button + ' ' + JSON.stringify(r));
      const b = await p.locator('#toast ' + button).boundingBox(), x = b.x + b.width / 2, y = b.y + b.height / 2;
      assert.equal(await p.evaluate(([s, at]) => !!document.elementFromPoint(at.x, at.y)?.closest('#toast ' + s), [button, { x, y }]), true, button + ' takes the tap');
      if (button === '.cc-btn') continue;
      await press(p, x, y);
      assert.deepEqual(await p.evaluate(() => [window.__did, document.querySelectorAll('#toast.on').length]), [button === '.undo' ? 1 : 0, 0], button + ' answers');
    }
  },
  'an explanation (glance): the list scrolls and the button under it answers': async (p) => {
    await longReply(p);
    await held(p, 'sheet', SHORT);
    const r = await dragNotice(p, '#main');
    await shot(p, 'glance-drag');
    assert.ok(r.cls.includes('glance') && r.on && r.page > 40, JSON.stringify(r));
    await rest(p, '#main');
    await notify(p, { kind: 'info', glance: true, text: SHORT, ms: 60000 });
    await under(p, await noticeBox(p)); const at = await noticeBox(p);
    await press(p, at.x, at.y);
    assert.equal(await p.evaluate(() => window.__under), 1, 'the button under the notice');
  },
  'a result in the middle of Settings: Settings scrolls and its button answers': async (p) => {
    await p.locator('#setBtn').click();
    await p.waitForFunction(() => !document.getElementById('settings').hidden);
    await notify(p, { kind: 'success', shape: 'rect', text: '已保存', ms: 60000 });
    const at = await noticeBox(p);
    assert.ok(at.cls.includes('over-dlg'), at.cls);
    // the scroller the owner drags: the first one under the notice
    const scroller = await p.evaluate(({ x, y }) => {
      const n = document.querySelector('.toast.on'), was = n.style.pointerEvents; n.style.setProperty('pointer-events', 'none', 'important');
      const slot = n.parentElement.style.display; let e = document.elementFromPoint(x, y); n.style.pointerEvents = was; n.parentElement.style.display = slot;
      for (; e; e = e.parentElement) if (e.scrollHeight > e.clientHeight + 100 && /auto|scroll/.test(getComputedStyle(e).overflowY)) { e.dataset.under = '1'; return '[data-under="1"]'; }
      return null;
    }, at);
    assert.ok(scroller, 'Settings scrolls under the notice');
    await under(p, at); await press(p, at.x, at.y);   // before the drag: a tap that lands while the page still glides only stops it
    assert.equal(await p.evaluate(() => window.__under), 1, 'the button under the notice');
    await p.evaluate(() => document.getElementById('under').remove());
    const r = await dragNotice(p, scroller);
    await shot(p, 'settings-drag');
    assert.ok(r.page > 40, JSON.stringify(r));
  },
  'a notice too long for the screen scrolls itself': async (p) => {
    await longReply(p);
    for (const shape of ['square', 'rect']) {
      await notify(p, { kind: 'info', shape, text: LONG, ms: 60000 });
      const r = await dragNotice(p, '#main');
      await shot(p, 'long-' + shape);
      assert.ok(r.own > 40 && r.page === 0, shape + ' ' + JSON.stringify(r));
      await p.evaluate(() => import('./js/ui.js').then((m) => m.toastOff()));
    }
  },
  'a notice with a button: the button answers; a long one still scrolls': async (p) => {
    await longReply(p);
    for (const text of ['要现在处理吗？', LONG]) {
      await p.evaluate(async (t) => { window.__did = 0; const m = await import('./js/ui.js'); m.toastOff(); m.notify({ kind: 'confirm', text: t, actions: [{ label: '处理', fn: () => { window.__did++; } }], ms: 60000 }); }, text);
      if (text === LONG) { const r = await dragNotice(p, '#main'); assert.ok(r.own > 40 && r.page === 0, JSON.stringify(r)); }
      await p.locator('#toast .undo').scrollIntoViewIfNeeded();
      const b = await p.locator('#toast .undo').boundingBox();
      await p.evaluate(() => document.getElementById('input').focus({ preventScroll: true }));
      await press(p, b.x + b.width / 2, b.y + b.height / 2);
      assert.equal(await p.evaluate(() => window.__did), 1, 'its button');
      assert.equal(await p.evaluate(() => document.activeElement?.id), 'input', 'the field keeps its focus');
    }
    await p.evaluate(() => import('./js/ui.js').then((m) => { m.notify({ kind: 'info', shape: 'square', text: '页面刷新没有生效，请稍后再试一次。', close: '关闭', ms: 60000 }); }));
    const x = await p.locator('#toast .nt-close').boundingBox();
    await press(p, x.x + x.width / 2, x.y + x.height / 2);
    assert.equal(await p.locator('#toast.on').count(), 0, 'its close button');
  },
  'right after sending a command: a swipe that starts on the receipt turns the page': async (p) => {
    if (!p.cdp || !p.size.touch) return 'needs native swipes';
    await longReply(p);
    const page = () => p.evaluate(() => document.getElementById('pg').textContent);
    const before = await page();
    await p.evaluate(() => import('./js/ui.js').then((m) => { m.executionToast('已发送 /clear', 60000); }));
    const at = await noticeBox(p);
    const touch = (type, x) => p.cdp.send('Input.dispatchTouchEvent', { type, touchPoints: x === undefined ? [] : [{ x, y: at.y }] });
    await touch('touchStart', 80); for (let i = 1; i <= 10; i++) { await touch('touchMove', 80 + 22 * i); await sleep(12); } await touch('touchEnd');
    await p.waitForFunction((was) => document.getElementById('pg').textContent !== was, before, { timeout: 4000 });
  },
};

const only = process.env.NOTICE_LAYER2_ONLY;
try {
  for (const engine of engines) {
    const browser = await pw[engine].launch(engine === 'chromium' ? { ...(process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {}), args: ['--no-sandbox'] } : {});
    try {
      for (const size of SIZES) for (const [name, run] of Object.entries(checks)) {
        if (only && !name.includes(only)) continue;
        const label = `${engine} ${size.name}: ${name}`;
        let p;
        try {
          p = await open(browser, engine, size); p.label = `${engine}-${size.name}`;
          const skipped = await run(p);
          assert.deepEqual(p.errors, []);
          if (skipped) { console.log(`  – ${label} (${skipped})`); continue; }
          passed++; console.log('  ✓ ' + label);
        } catch (e) { failed++; console.log(`  ✗ ${label}: ${e?.message || e}`); } finally { await p?.end(); }
      }
    } finally { await browser.close(); }
  }
} finally { await fake.stop(); await web.stop(); }
console.log(`notice-layer2: ${passed} passed, ${failed} failed`);
process.exit(failed || !passed ? 1 : 0);
