// vr-hanging-punct-1212 (0.31.15): the chairman's iPhone showed the owner input card as 「只有附件）」— the opening 「（」
// was gone. Safari is the only engine that implements `hanging-punctuation`; the global `html { hanging-punctuation:
// first last }` hung every line-leading opening bracket outside its box, and the card's overflow clip cut it off.
// This replays the phone page in WebKit at iPhone size and checks that the first glyph of each sampled text starts
// inside its own content box (a hung glyph starts left of it), for the attachment-only owner card and for other text
// that opens with 「（」「「」「《」「“」「〔」.
// Usage: node web/test/hanging-punct-webkit.mjs   (AJ_PLAYWRIGHT_MODULE; HP_SHOT_DIR = optional screenshots)
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';
import { mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { guardPlaywright } from './owner-shot-guard.mjs';
const require = createRequire(import.meta.url);
const pw = guardPlaywright(require(process.env.AJ_PLAYWRIGHT_MODULE || '/tmp/aj-webmcp-playwright/node_modules/playwright'));
const UA = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.6 Mobile/15E148 Safari/604.1';
const SHOTS = process.env.HP_SHOT_DIR || '';
if (SHOTS) mkdirSync(SHOTS, { recursive: true });

// The first non-space glyph of `sel`'s text, measured against that element's content box. Negative gap = hung outside.
const measure = (sel) => {
  const el = document.querySelector(sel);
  if (!el) return null;
  const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  let n; while ((n = w.nextNode()) && !n.data.trim());
  if (!n) return null;
  const i = n.data.search(/\S/), r = document.createRange();
  r.setStart(n, i); r.setEnd(n, i + 1);
  const g = r.getBoundingClientRect(), b = el.getBoundingClientRect(), cs = getComputedStyle(el);
  const contentLeft = b.left + el.clientLeft + parseFloat(cs.paddingLeft);
  return { text: el.textContent.trim().slice(0, 24), ch: n.data[i], gap: +(g.left - contentLeft).toFixed(2),
    hanging: cs.hangingPunctuation || '' };
};

let code = 0;
const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*' }), fake = await startFakeHost();
const B = await pw.webkit.launch();
try {
  const ctx = await B.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 3, isMobile: true, hasTouch: true, userAgent: UA });
  const p = await ctx.newPage();
  const problems = []; p.on('pageerror', (e) => problems.push(String(e)));
  await p.addInitScript(() => Object.defineProperty(navigator, 'standalone', { configurable: true, get: () => true }));
  // WPE harness stubs (as p0283 / p0284 / ajrc): audio would abort the WPE WebProcess.
  await p.addInitScript(() => { window.AudioContext = undefined; window.webkitAudioContext = undefined;
    window.Audio = function () { return { play() { return Promise.resolve(); }, pause() {}, addEventListener() {}, removeEventListener() {} }; }; });
  await p.goto(fake.newPairing(web.url + '?lang=zh'));
  await p.waitForFunction(() => window.__ajState === 'awaiting-approval', null, { timeout: 20000 });
  await fake.approve();
  await p.waitForFunction(() => window.__ajState === 'ready', null, { timeout: 20000 });
  await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });

  const att = [{ name: 'photo.png', mime: 'image/png', bytes: 1024, kind: 'image' }];
  const cases = [
    // [label, owner input, agent reply, element, expected text start]
    ['owner card, attachments only (the chairman\'s screenshot)', { k: 'phone', dev: null, text: '', att }, '收到图片。', '#omText', '（只有附件）'],
    ['owner card opening with 「', { k: 'phone', dev: null, text: '「测试」这一段先看', att: [] }, '好。', '#omText', '「测试」'],
    ['owner card opening with “', { k: 'phone', dev: null, text: '“引号”开头的话', att: [] }, '好。', '#omText', '“引号”'],
    ['reply opening with 《', { k: 'phone', dev: null, text: '书名', att: [] }, '《三体》读完了，结论在下面。', '#words', '《三体》'],
    ['reply opening with 〔', { k: 'phone', dev: null, text: '系统', att: [] }, '〔Agent J 系统提示〕这是一条说明。', '#words', '〔Agent J'],
    ['reply opening with （', { k: 'phone', dev: null, text: '补充', att: [] }, '（补充）这一步已经做完。', '#words', '（补充）'],
  ];
  const rows = [];
  for (const [label, src, reply, sel, start] of cases) {
    await fake.addTurn(src, reply, 'done');
    await p.waitForFunction(([s, t]) => (document.querySelector(s)?.textContent || '').trim().startsWith(t), [sel, start], { timeout: 15000 });
    await p.waitForTimeout(150);
    const m = await p.evaluate(measure, sel);
    rows.push({ label, sel, ...m });
    if (SHOTS && sel === '#omText' && start === '（只有附件）') await p.screenshot({ path: join(SHOTS, 'owner-card-att-only.png') });
    const ok = m && m.gap >= -0.5;
    console.log(`  ${ok ? '✓' : '✗'} ${label}: ${sel} 「${m?.text}」 first glyph ${m?.ch} gap ${m?.gap}px (hanging-punctuation: ${m?.hanging || 'unsupported'})`);
    if (!ok) code = 1;
  }
  // The property itself must be off on the page root, so text this list does not sample cannot hang either.
  const rootHanging = await p.evaluate(() => getComputedStyle(document.documentElement).hangingPunctuation || '');
  console.log(`  ${rootHanging === '' || rootHanging === 'none' ? '✓' : '✗'} html hanging-punctuation: ${rootHanging || 'unsupported'}`);
  if (!(rootHanging === '' || rootHanging === 'none')) code = 1;
  assert.deepEqual(problems, []);
} catch (e) {
  code = 1;
  console.log('  ✗ webkit: ' + String(e).slice(0, 600));
} finally {
  await B.close().catch(() => {}); await fake.stop(); await web.stop();
}
console.log(code ? 'FAIL' : 'ALL PASS');
process.exit(code);
