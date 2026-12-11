#!/usr/bin/env node
// R-0086 item 1: 「保存二维码到相册」 on the sign-in QR card in headless Chromium against the fake host (offline, no real host).
// 390 × 844 and 1440 × 900, light and dark, zh and en: the action is the card's existing secondary aj-action (≥ 56 px, full width,
// P87 button audit clean, no overflow, the whole card reachable), the share sheet receives the exact PNG, the no-share path
// downloads it, nothing reaches the host. P0316_BEFORE=1 shoots the base public/ (git HEAD of P0316_BASE, default HEAD) for before/after.
// Shots + results: reports/qa/0316-login/shots/ (P0316_OUT overrides).
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { deflateSync } from 'node:zlib';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitFor, waitState, evaluate, shoot, sleep } from './browser.mjs';
import { buttonAuditSource } from '../tools/button-audit.mjs';

const ROOT = new URL('../../../', import.meta.url).pathname;
const before = process.env.P0316_BEFORE === '1';
const out = process.env.P0316_OUT || join(ROOT, 'reports/qa/0316-login/shots');
mkdirSync(out, { recursive: true });
const results = {};
const ok = (name) => { results[name] = 'pass'; console.log('PASS ' + name); };

function png(n = 29) {   // a QR-looking test pattern (not a real code)
  const px = 8, w = n * px, rows = [];
  for (let y = 0; y < w; y++) { const r = [0]; for (let x = 0; x < w; x++) { const on = ((Math.floor(x / px) * 7 + Math.floor(y / px) * 3) % 5) < 2; r.push(on ? 0 : 255); } rows.push(Buffer.from(r)); }
  const crc = (b) => { let c = ~0; for (const x of b) { c ^= x; for (let k = 0; k < 8; k++) c = (c >>> 1) ^ (0xedb88320 & -(c & 1)); } return ~c >>> 0; };
  const chunk = (t, d) => { const l = Buffer.alloc(4); l.writeUInt32BE(d.length); const td = Buffer.concat([Buffer.from(t), d]); const c = Buffer.alloc(4); c.writeUInt32BE(crc(td)); return Buffer.concat([l, td, c]); };
  const ih = Buffer.alloc(13); ih.writeUInt32BE(w, 0); ih.writeUInt32BE(w, 4); ih[8] = 8; ih[9] = 0;
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', ih), chunk('IDAT', deflateSync(Buffer.concat(rows))), chunk('IEND', Buffer.alloc(0))]).toString('base64');
}
const IMG = png();
const NAME = /^agentj-login-mp-weixin-\d{4}\.png$/;
const card = (id, lang) => ({ t: 'login_qr', id, n: 'b'.repeat(32), site: 'mp-weixin', title: lang === 'en' ? 'WeChat Official Accounts' : '微信公众号',
  img: IMG, ttl: 120, bind: 'c'.repeat(64), tg: 'text', channel: 'Telegram' });

let publicDir, tmp;
if (before) {
  tmp = mkdtempSync(join(process.env.TMPDIR || tmpdir(), 'p0316-before-'));
  execFileSync('sh', ['-c', `git -C "${ROOT}" archive ${process.env.P0316_BASE || 'HEAD'} web/public | tar -x -C "${tmp}"`]);
  publicDir = join(tmp, 'web/public');
}
const web = await startWebServer(publicDir ? { publicDir } : {}), fake = await startFakeHost(), B = await launch();
const got = [];
fake.st.onApp = async (c, m) => { if (String(m.t).startsWith('login_qr')) { got.push(m); return true; } return false; };
const shown = `!!document.getElementById('lqr') && !document.getElementById('lqr').hidden`;
let p;
try {
  for (const lang of ['zh', 'en']) for (const [w, h] of [[390, 844], [1440, 900]]) for (const scheme of ['light', 'dark']) {
    const tag = `${before ? 'before' : 'after'}-${lang}-${w}-${scheme}`;
    p = await newPage(B, w, h, scheme, { touch: w === 390, allow: [web.url, fake.relay + '/'] });
    fake.reset?.();
    fake.st.prefs = { appearance: { language: lang, theme: scheme }, voice: { speak_replies: false, wake_enabled: false } };
    await navigate(p, fake.newPairing(web.url + (lang === 'en' ? '?lang=en' : '')));
    await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
    await evaluate(p, "for(const id of ['phone-env-dismiss','a2hs-ok','confirm-no']){const b=document.getElementById(id);if(b?.offsetParent)b.click()}");
    const id = (lang === 'zh' ? 'a' : 'd') + (w === 390 ? '3' : '1') + (scheme === 'light' ? '0' : 'f') + 'e'.repeat(29);
    await fake.send(card(id, lang));
    await waitFor(p, shown, 8000);
    await sleep(150);
    await waitFor(p, `[...document.querySelectorAll('#lqr .lqr-acts .aj-action')].filter(b => !b.hidden).every(b => b.getBoundingClientRect().height >= 56)`, 5000).catch(() => {});
    await evaluate(p, 'document.fonts.ready.then(()=>true)');
    writeFileSync(join(out, `card-${tag}.png`), await shoot(p, ''));
    if (before) { ok(`before:${tag}`); await p.dispose(); p = null; continue; }
    const lay = await evaluate(p, `(() => {
      const b = document.getElementById('lqr-save'), r = b.getBoundingClientRect(), cs = getComputedStyle(b), box = document.querySelector('#lqr > .box');
      const later = document.getElementById('lqr-later'), check = document.getElementById('lqr-check'), cc = getComputedStyle(check);
      return { text: b.textContent, cls: b.className, inActs: b.parentElement.classList.contains('lqr-acts'), beforeCheck: b.nextElementSibling === check,
        h: Math.round(r.height), w: Math.round(r.width), checkW: Math.round(check.getBoundingClientRect().width), gap: Math.round(check.getBoundingClientRect().top - r.bottom),
        over: document.documentElement.scrollWidth > innerWidth + 1, scrolls: box.scrollHeight > box.clientHeight + 1,
        font: cs.fontSize + ' ' + cs.fontWeight, radius: cs.borderRadius, color: cs.color, bg: cs.backgroundColor, border: cs.borderTopColor,
        checkFont: cc.fontSize, checkRadius: cc.borderRadius, laterVisible: !later.hidden && later.getBoundingClientRect().height >= 44,
        img: document.getElementById('lqr-img').draggable, callout: getComputedStyle(document.getElementById('lqr-img')).webkitTouchCallout };
    })()`);
    results[`style:${tag}`] = { font: lay.font, radius: lay.radius, color: lay.color, bg: lay.bg, border: lay.border, h: lay.h, w: lay.w, gap: lay.gap };
    assert.equal(lay.text, lang === 'zh' ? '保存二维码到相册' : 'Save QR to Photos');
    assert.equal(lay.cls, 'aj-action'); assert.ok(lay.inActs && lay.beforeCheck, 'secondary action right above 我扫好了: the check → later decision block keeps its height');
    assert.ok(lay.h >= 56, 'touch target ≥ 56 px'); assert.equal(lay.w, lay.checkW, 'same width as the primary action');
    assert.ok(lay.gap >= 8, 'spacing between the actions'); assert.equal(lay.radius, lay.checkRadius); assert.equal(lay.font.split(' ')[0], lay.checkFont);
    assert.equal(lay.over, false); assert.ok(lay.laterVisible);
    assert.equal(lay.img, true, 'long-press save on the picture still allowed');
    assert.deepEqual(await evaluate(p, buttonAuditSource), []);
    ok(`layout:${tag}`);
    if (w === 390) {
      // share path (iOS): a stub share sheet records the File; nothing goes to the host
      got.length = 0;
      await evaluate(p, `(() => { window.__shared = []; Object.defineProperty(navigator, 'canShare', { configurable: true, value: d => Array.isArray(d?.files) });
        Object.defineProperty(navigator, 'share', { configurable: true, value: async d => { const f = d.files[0]; window.__shared.push({ name: f.name, type: f.type, size: f.size, head: [...new Uint8Array(await f.arrayBuffer()).slice(0, 8)] }); } }); return true; })()`);
      await evaluate(p, `document.getElementById('lqr-save').click(), true`);
      await waitFor(p, `window.__shared.length === 1`, 3000);
      const s = await evaluate(p, `window.__shared[0]`);
      assert.match(s.name, NAME); assert.deepEqual([s.type, s.size, s.head], ['image/png', Buffer.from(IMG, 'base64').length, [137, 80, 78, 71, 13, 10, 26, 10]]);
      await sleep(400);
      if (scheme === 'light') writeFileSync(join(out, `saved-${tag}.png`), await shoot(p, ''));
      ok(`share:${tag}`);
      // no file sharing → <a download> of a PNG blob
      await evaluate(p, `(() => { delete navigator.canShare; Object.defineProperty(navigator, 'canShare', { configurable: true, value: undefined }); window.__dl = []; window.__blobs = {};
        const make = URL.createObjectURL; URL.createObjectURL = b => { const u = make.call(URL, b); window.__blobs[u] = b; return u; };
        const click = HTMLAnchorElement.prototype.click; HTMLAnchorElement.prototype.click = function () { if (this.download) { window.__dl.push({ name: this.download, href: this.href.slice(0, 5), inBody: this.isConnected }); const b = window.__blobs[this.href]; Object.assign(window.__dl.at(-1), { type: b?.type, size: b?.size }); return; } return click.call(this); }; return true; })()`);
      await evaluate(p, `document.getElementById('lqr-save').click(), true`);
      await waitFor(p, `window.__dl.length === 1 && window.__dl[0].size > 0`, 3000);
      const d = await evaluate(p, `window.__dl[0]`);
      assert.match(d.name, NAME); assert.deepEqual([d.href, d.inBody, d.type, d.size], ['blob:', true, 'image/png', Buffer.from(IMG, 'base64').length]);
      assert.equal(await evaluate(p, `document.querySelectorAll('a[download]').length`), 0, 'the link is removed again');
      assert.deepEqual(got, [], 'saving sends nothing to the host');
      ok(`download:${tag}`);
    }
    assert.deepEqual(p.problems, []); assert.deepEqual(p.offsite, []);
    await p.dispose(); p = null;
  }
} finally {
  if (p) await p.dispose(); await B.close(); await fake.stop(); await web.stop();
  if (tmp) rmSync(tmp, { recursive: true, force: true });
}
writeFileSync(join(out, before ? 'results-before.json' : 'results.json'), JSON.stringify(results, null, 2) + '\n');
console.log(`p0316 web: ${Object.keys(results).length} checks passed`);
