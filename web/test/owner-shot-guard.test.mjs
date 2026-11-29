// 0.30.84 (chairman 11-29 「Fixture 是啥，我不知道」): owner screenshots never show placeholder words. Unit controls for the
// shared guard, real-browser bite tests through both capture paths (CDP shoot() and Playwright), the real web client against
// fakehost.mjs (readable sample names pass, a "Fixture" name fails), and a static check that every known owner-screenshot
// script captures through the guard.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { findPlaceholders, PRODUCT_TEXT, guardPlaywright } from './owner-shot-guard.mjs';
import { launch, newPage, navigate, evaluate, shoot, waitState, waitFor, sleep } from './browser.mjs';

const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const hitsOf = (text) => findPlaceholders([{ text, where: 'x' }]).map((h) => h.word.toLowerCase());

test('placeholder words are found (case-insensitive whole words, example.* as substrings)', () => {
  for (const [text, word] of [['Fixture', 'fixture'], ['fixture channel', 'fixture'], ['fixture-a', 'fixture'], ['Fixtures', 'fixtures'],
    ['FixtureHost', 'fixture'], ['QA_PLACEHOLDER', 'placeholder'], ['qa_placeholder_bot', 'placeholder'], ['Lorem ipsum dolor', 'lorem'], ['placeholder', 'placeholder'], ['Dummy contact', 'dummy'],
    ['foo', 'foo'], ['foo bar', 'foo'], ['bar', 'bar'], ['bar.txt', 'bar'], ['test-host', 'test-host'], ['TEST-HOST 2', 'test-host'],
    ['ops@example.com', 'example.com'], ['https://api.example.org/v1', 'example.org'], ['a.example.net', 'example.net'],
    ['wang@example.test', 'example.test'], ['EXAMPLE.COM', 'example.com'], ['https://example.cn/menu', 'example.cn'],
    ['curl -fsSL https://x.example/i.sh', '.example']]) {
    assert.ok(hitsOf(text).includes(word), `${JSON.stringify(text)} → ${word} (got ${hitsOf(text)})`);
  }
});

test('readable sample names and product wording pass', () => {
  for (const text of ['Telegram', '微信', '王小明', '李华', 'Acme Studio', 'acme-studio.cn', '晨光书店', 'Agent J · 手机遥控器',
    'Collapsed. Nothing was declined; tap the bar above the message box to open it again.',
    'Tap the top-left icon, double-tap blank space (on words a double tap still selects), or pull the bar at the top centre down.',
    'KPI cards, bar/line charts, tables', 'a bar chart', 'Barbara', 'Foodpanda', 'football', 'examples', 'example', 'sidebar', 'test host', 'For example.Then', 'for example, Telegram', 'counterexample.cn',
    ]) {
    assert.deepEqual(hitsOf(text), [], JSON.stringify(text));
  }
  // product input hints are exempt only as the placeholder attribute of an empty field
  for (const text of PRODUCT_TEXT) {
    assert.deepEqual(findPlaceholders([{ text, where: 'input#email[placeholder]' }]), [], text);
    assert.equal(findPlaceholders([{ text, where: 'input#email[value]' }]).length, 1, `${text} typed into a field still fails`);
    assert.equal(findPlaceholders([{ text, where: 'p.sender' }]).length, 1, `${text} as page text still fails`);
  }
  assert.equal(findPlaceholders([{ text: 'Fixture', where: 'a' }, { text: '王小明', where: 'b' }]).length, 1);
});

test('PRODUCT_TEXT only lists real product input hints (web + Dashboard i18n)', () => {
  const values = [];
  const walk = (o) => { if (typeof o === 'string') values.push(o.trim()); else if (o && typeof o === 'object') Object.values(o).forEach(walk); };
  for (const lang of ['en', 'zh']) walk(JSON.parse(readFileSync(new URL(`../i18n/web.${lang}.json`, import.meta.url), 'utf8')));
  const dash = readFileSync(ROOT + 'agentjarvis/dashboard/public/i18n.js', 'utf8');
  for (const m of dash.matchAll(/"[\w.]*_ph":\s*"([^"]*)"/g)) values.push(m[1].trim());
  for (const s of PRODUCT_TEXT) assert.ok(values.includes(s), `PRODUCT_TEXT entry is not a product input hint any more: ${s}`);
});

// ---------------------------------------------------------------- real browser: CDP path (web/test/browser.mjs shoot())
const PAGE = (body, title = '晨光书店') => 'data:text/html;charset=utf-8,' + encodeURIComponent(`<!doctype html><title>${title}</title>
<meta name=viewport content="width=device-width"><style>body{margin:0;font:16px sans-serif}.tall{height:3000px}</style><body>${body}`);
const expectFail = async (p, opts, word) => {
  await assert.rejects(shoot(p, undefined, opts), (e) => e.code === 'OWNER_SHOT_PLACEHOLDER' && e.hits.some((h) => h.word.toLowerCase() === word), `expected a "${word}" failure`);
};

test('CDP shoot(): bites on visible placeholders, passes on readable names, ignores hidden / off-capture text', async () => {
  const B = await launch();
  try {
    const p = await newPage(B, 390, 844, 'light');
    const cases = [
      ['<h1>Telegram · 王小明</h1><p>李华：明天上午十点见</p><input value="Acme Studio"><input placeholder="搜索联系人">', null],
      ['<h1>Fixture channel</h1>', 'fixture'],
      ['<p>发件人 ops@example.com</p>', 'example.com'],
      ['<input value="test-host">', 'test-host'],
      ['<input placeholder="Lorem ipsum">', 'lorem'],
      ['<img alt="dummy avatar" src="/missing.png" width=40 height=40>', 'dummy'],
      ['<select><option>foo</option></select>', 'foo'],
      ['<p>王小明</p><p style="display:none">Fixture</p><p style="visibility:hidden">Fixture</p><p style="opacity:0">Fixture</p>', null],
      ['<template><p>Fixture</p></template><script>/* Fixture */</script><p>李华</p>', null],
      ['<div id=h></div><script>document.getElementById("h").attachShadow({mode:"open"}).innerHTML="<b>Fixture</b>"</script>', 'fixture'],
    ];
    for (const [body, word] of cases) {
      await navigate(p, PAGE(body)); await sleep(100);
      if (word) await expectFail(p, {}, word); else assert.ok((await shoot(p)).length > 1000, body);
    }
    // below the fold: the viewport shot does not show it, the full-page shot does
    await navigate(p, PAGE('<p>王小明</p><div class=tall></div><p>Fixture</p>'));
    assert.ok((await shoot(p)).length > 1000);
    await expectFail(p, { full: true }, 'fixture');
    await evaluate(p, 'scrollTo(0, 99999), true'); await sleep(100);
    await expectFail(p, {}, 'fixture');
    // the page title counts
    await navigate(p, PAGE('<p>王小明</p>', 'Fixture page'));
    await expectFail(p, {}, 'fixture');
    // raw Page.captureScreenshot through the same client is guarded too
    await navigate(p, PAGE('<p>example.test</p>'));
    await assert.rejects(p.send('Page.captureScreenshot', { format: 'png' }), /owner-shot guard/);
    await p.dispose();
  } finally { await B.close(); }
});

// ---------------------------------------------------------------- real web client + fakehost.mjs (the fixtures owners see)
test('real web client: fakehost sample names pass; a "Fixture" name in the chat fails the capture', async () => {
  const { startWebServer } = await import('./serve.mjs');
  const { startFakeHost } = await import('./fakehost.mjs');
  const web = await startWebServer(), fake = await startFakeHost(), B = await launch();
  try {
    for (const lang of ['zh', 'en']) {
      fake.reset(); fake.st.prefs = { appearance: { language: lang, theme: 'light' } }; fake.st.autoReply = false;
      const p = await newPage(B, 390, 844, 'light', { touch: true, allow: [web.url, fake.relay + '/'] });
      await navigate(p, fake.newPairing(web.url + '?lang=' + lang)); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
      await evaluate(p, `(()=>{for(const id of ['phone-env-dismiss','a2hs-ok','confirm-no']){const b=document.getElementById(id);if(b?.offsetParent)b.click()}return true})()`);
      await fake.send({ t: 'status', s: 'idle', name: 'Agent J' });
      const ok = lang === 'zh' ? '王小明在 Telegram 上问：周五的会改到几点？' : 'Wang Xiaoming asked on Telegram: when is the Friday meeting?';
      await fake.say(ok, 'agent'); await waitFor(p, `document.getElementById('words').textContent.includes(${JSON.stringify(ok.slice(0, 6))})`); await sleep(300);
      assert.ok((await shoot(p)).length > 1000, `${lang}: the readable sample passes`);
      await fake.say('Fixture channel: hello from test-host', 'agent'); await waitFor(p, `document.getElementById('words').textContent.includes('Fixture channel')`); await sleep(300);
      await assert.rejects(shoot(p), (e) => e.code === 'OWNER_SHOT_PLACEHOLDER' && e.hits.some((h) => h.word === 'Fixture') && e.hits.some((h) => h.word === 'test-host'));
      await p.dispose();
    }
  } finally { await B.close(); await fake.stop(); await web.stop(); }
});

// ---------------------------------------------------------------- real browser: Playwright path (guardPlaywright)
const PW = process.env.AJ_PLAYWRIGHT_MODULE || '/tmp/aj-webmcp-playwright/node_modules/playwright';
test('Playwright: page / locator / element screenshot() run the same guard', { skip: !existsSync(PW) && `no Playwright at ${PW}` }, async () => {
  const { chromium } = guardPlaywright(createRequire(import.meta.url)(PW));
  const b = await chromium.launch({ executablePath: process.env.CHROMIUM || '/usr/bin/chromium' });
  try {
    const page = await b.newPage({ viewport: { width: 390, height: 844 } });
    await page.setContent('<meta http-equiv="Content-Security-Policy" content="default-src \'none\'"><h1 id=a>Telegram · 王小明</h1><p id=b>Fixture</p><p id=c>李华</p>');
    await assert.rejects(page.screenshot(), /owner-shot guard.*"Fixture"/);
    assert.ok((await page.locator('#a').screenshot()).length > 100, 'element without placeholder passes');
    await assert.rejects(page.locator('#b').screenshot(), /owner-shot guard/);
    await assert.rejects((await page.$('#b')).screenshot(), /owner-shot guard/);
    assert.ok((await page.screenshot({ clip: { x: 0, y: 0, width: 390, height: 40 } })).length > 100, 'clip above the hit passes');
    const ctx = await b.newContext(); const p2 = await ctx.newPage();
    await p2.setContent('<p>see example.com</p>');
    await assert.rejects(p2.screenshot({ fullPage: true }), /example\.com/);
    await p2.setContent('<p>晨光书店 · Acme Studio</p>');
    assert.ok((await p2.screenshot()).length > 100);
  } finally { await b.close(); }
});

// ---------------------------------------------------------------- static: every known owner-screenshot script goes through it
// Owner-screenshot scripts = browser tests and journeys that write PNGs for reports/qa, .jarvis/out/*/shots and the outbox:
// web/test, agentjarvis/tests, agentjarvis/dashboard/test, .jarvis (tickets + out/*/scripts).
export function unguardedCaptures(root = ROOT) {
  const files = execFileSync('git', ['-C', root, 'ls-files', '-co', '--exclude-standard', 'web/test', 'agentjarvis/tests', 'agentjarvis/dashboard/test', '.jarvis'], { encoding: 'utf8' })
    .split('\n').filter((f) => /\.(mjs|js|ts)$/.test(f) && !/owner-shot-guard/.test(f) && existsSync(root + f));
  const bad = [];
  for (const f of files) {
    const s = readFileSync(root + f, 'utf8');
    if (/\.screenshot\(/.test(s) && /playwright/i.test(s) && !/guard(Playwright|Page)\(/.test(s)) bad.push(`${f}: Playwright screenshot() without guardPlaywright()`);
    if (/Page\.captureScreenshot/.test(s) && !/withShotGuard/.test(s) && !/(?:web\/test\/|tests\/lib\/|\.\/|lib\/)browser\.mjs/.test(s)) bad.push(`${f}: own CDP capture without withShotGuard()`);
    if (/Page\.captureScreenshot/.test(s) && /new WebSocket\(/.test(s) && !/withShotGuard/.test(s)) bad.push(`${f}: own CDP client without withShotGuard()`);
    if (/AJ_SHOT_GUARD_AUDIT/.test(s)) bad.push(`${f}: sets the inventory-only audit mode`);
  }
  for (const f of ['web/test/browser.mjs', 'agentjarvis/tests/lib/browser.mjs'])
    if (!/send: withShotGuard\(/.test(readFileSync(root + f, 'utf8'))) bad.push(`${f}: shared CDP helper no longer wraps send with withShotGuard()`);
  return bad;
}
test('static: every owner-screenshot capture path goes through the guard', () => {
  assert.deepEqual(unguardedCaptures(), []);
});
test('static check bites: an unguarded Playwright capture and an unguarded CDP client are reported', async () => {
  const { mkdtempSync, mkdirSync, writeFileSync, rmSync } = await import('node:fs');
  const { join } = await import('node:path');
  const dir = mkdtempSync(join(process.env.TMPDIR || '/tmp', 'shot-guard-'));
  try {
    execFileSync('git', ['init', '-q', dir]);
    for (const d of ['web/test', 'agentjarvis/tests/lib', '.jarvis']) mkdirSync(join(dir, d), { recursive: true });
    writeFileSync(join(dir, 'web/test/browser.mjs'), "send: withShotGuard((m) => m)");
    writeFileSync(join(dir, 'agentjarvis/tests/lib/browser.mjs'), "send: (m) => m");
    writeFileSync(join(dir, '.jarvis/new-journey.mjs'), "const {chromium}=require('playwright'); await page.screenshot({path:'x.png'});");
    writeFileSync(join(dir, 'web/test/own-cdp.mjs'), "const ws=new WebSocket(u); send('Page.captureScreenshot')");
    writeFileSync(join(dir, 'web/test/ok.mjs'), "import {shoot} from './browser.mjs'; p.send('Page.captureScreenshot')");
    const bad = unguardedCaptures(dir + '/');
    assert.ok(bad.some((b) => b.startsWith('.jarvis/new-journey.mjs')), bad.join('\n'));
    assert.ok(bad.some((b) => b.startsWith('web/test/own-cdp.mjs')), bad.join('\n'));
    assert.ok(bad.some((b) => b.startsWith('agentjarvis/tests/lib/browser.mjs')), bad.join('\n'));
    assert.ok(!bad.some((b) => b.startsWith('web/test/ok.mjs')), bad.join('\n'));
  } finally { rmSync(dir, { recursive: true, force: true }); }
});
