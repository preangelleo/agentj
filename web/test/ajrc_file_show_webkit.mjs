// st_AJrC (0.31.2): `agentj file show` attaches a picture to the OPEN owner page mid-turn (host file_show.attach appends
// `[name](<abs path>)` and the §13 item, then the turn ends). WebKit with an iPhone UA as a home-screen app
// (navigator.standalone): every attached picture — a ~360 KB JPEG and 2560×3933 PNGs below and above the 5 MiB auto-load —
// must end up as a decoded <img> (tap-to-load allowed above 5 MiB). Fixtures: AJRC_FIXTURES dir (photo.jpg, poster*.png).
// Usage: AJRC_FIXTURES=~/.cache/aj-ajrc-fixtures node web/test/ajrc_file_show_webkit.mjs
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
const require = createRequire(import.meta.url);
const pw = require(process.env.AJ_PLAYWRIGHT_MODULE || '/tmp/aj-webmcp-playwright/node_modules/playwright');
const sha = (b) => createHash('sha256').update(b).digest('hex');
const UA = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.6 Mobile/15E148 Mobile/15E148 Safari/604.1';
const DIR = process.env.AJRC_FIXTURES;
const files = readdirSync(DIR).filter((n) => /\.(jpe?g|png)$/.test(n)).sort();
const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*' }), fake = await startFakeHost();
const B = await pw.webkit.launch();
const results = {}; let failed = 0;
const bytes = new Map();
const serveMedia = async (c, m, send) => {
  if (m.t !== 'media_get') return false;
  const b = bytes.get(m.mid);
  if (!b) { await send({ t: 'media_err', mid: m.mid, why: 'gone' }); return true; }
  for (let i = 0; i < 8; i++) {
    const o = m.o + i * 45056; if (o >= b.length) break;
    const d = b.subarray(o, Math.min(b.length, o + 45056));
    await send({ t: 'media_chunk', mid: m.mid, o, d: Buffer.from(d).toString('base64url'), last: o + d.length >= b.length });
  }
  return true;
};
// One fresh paired page per picture: a WPEWebProcess segfault (a developer-box flake) only costs that case, which is retried.
async function one(standalone, name, i) {
  fake.reset(); fake.st.onApp = serveMedia;
  const ctx = await B.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, userAgent: UA });
  try {
    const p = await ctx.newPage();
    p.problems = []; p.on('pageerror', (e) => p.problems.push(String(e)));
    if (standalone) await p.addInitScript(() => Object.defineProperty(navigator, 'standalone', { configurable: true, get: () => true }));
    await p.goto(fake.newPairing(web.url + '?lang=zh'));
    await p.waitForFunction(() => window.__ajState === 'awaiting-approval', null, { timeout: 20000 });
    await fake.approve();
    await p.waitForFunction(() => window.__ajState === 'ready', null, { timeout: 20000 });
    await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
    const b = readFileSync(join(DIR, name));
    const mid = String.fromCharCode(65 + i).repeat(21) + (standalone ? 'a' : 't');
    bytes.set(mid, b);
    const ref = `<~/work/${name}>`;   // the host writes the owner path as ~/… (privacy.owner_text)
    const item = { mid, name, mime: name.endsWith('.png') ? 'image/png' : 'image/jpeg', kind: 'image', bytes: b.length, sha256: sha(b), ref };
    const head = '好的，我把图片附到这一页。';
    const turn = await fake.addTurn({ k: 'phone', dev: null, text: `把 ${name} 发我` }, head, 'open');
    await fake.updateTurn(turn.id, { reply: { text: head + `[${name}](${ref})` }, media: [item], media_skip: [] });
    await fake.updateTurn(turn.id, { reply: { text: head + `[${name}](${ref})` + '\n\n图片已附上。' }, end: 'done' });
    const card = p.locator(`.mcard[data-mid="${mid}"]`);
    await card.waitFor({ timeout: 15000 });
    const tapToLoad = b.length > 5 * 1024 * 1024;
    if (tapToLoad) {
      assert.match(await card.textContent(), /点一下加载/);
      // DOM click, as p183/p196/p483 do: on a developer box's WPE a Playwright touch tap on .mtap crashes WPEWebProcess
      // (environment; the card's gesture handler skips buttons). Real-iPhone tap stays a manual check.
      await p.evaluate((mid) => document.querySelector(`.mcard[data-mid="${mid}"] .mtap`).click(), mid);
    }
    await p.waitForFunction((mid) => { const im = document.querySelector(`.mcard[data-mid="${mid}"] img`); return im && im.complete && im.naturalWidth > 0; }, mid, { timeout: 45000 });
    const size = await p.evaluate((mid) => { const im = document.querySelector(`.mcard[data-mid="${mid}"] img`); return [im.naturalWidth, im.naturalHeight]; }, mid);
    assert.deepEqual(p.problems, []);
    return { size, tapToLoad };
  } finally { await ctx.close().catch(() => {}); }
}
try {
  for (const standalone of [true, false]) {
    for (const [i, name] of files.entries()) {
      const label = `${standalone ? 'app' : 'tab'}:${name}`;
      let last;
      for (let attempt = 1; attempt <= 3; attempt++) {
        try { const r = await one(standalone, name, i); results[label] = { result: 'PASS', attempt, ...r }; console.log('  ✓ ' + label, JSON.stringify(r)); last = null; break; }
        catch (e) { last = e; if (!/crashed|closed/.test(String(e))) break; console.log(`    (attempt ${attempt} WebKit crash: retry)`); }
      }
      if (last) { failed++; results[label] = { result: 'FAIL', error: String(last).slice(0, 300) }; console.log('  ✗ ' + label + ': ' + String(last).slice(0, 300)); }
    }
  }
} finally { await B.close(); await fake.stop(); await web.stop(); }
console.log(JSON.stringify(results));
console.log(failed ? `${failed} FAILED` : 'ALL PASS');
process.exit(failed ? 1 : 0);
