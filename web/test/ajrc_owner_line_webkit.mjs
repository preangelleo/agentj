// st_AJrC fix2 return 1 (0.31.4): inspector Chromium replay (INSPECT-vr-ajrc-fix2r-1209, check-063) as a regression.
// The REAL host writes the history (host test OriginalPage.test_line_lands_on_the_original_page with AJRC_HISTORY_OUT): a
// page file the phone never fetched after the turn ended normally. Replayed into the phone page (WebKit, iPhone UA, home-
// screen app), the original conversation must show the plain one-language line once, next to the attachment that is still
// there, and never the raw FILE_SHOW_RESULT envelope (that system row stays under Background activity).
// fix2r2 (INSPECT-vr-ajrc-fix2r-1209-fix1, check-055): /background opens that system row in plain words too — its own
// one-language sentence, never FILE_SHOW_RESULT or the "why" JSON. Runs in WebKit and Chromium (AJRC_ENGINES).
// Usage: node web/test/ajrc_owner_line_webkit.mjs   (AJ_PYTHON = host venv python, AJ_PLAYWRIGHT_MODULE)
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { guardPlaywright } from './owner-shot-guard.mjs';
const require = createRequire(import.meta.url);
const pw = guardPlaywright(require(process.env.AJ_PLAYWRIGHT_MODULE || '/tmp/aj-webmcp-playwright/node_modules/playwright'));
const HOST = resolve(dirname(fileURLToPath(import.meta.url)), '../../host');
const UA = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.6 Mobile/15E148 Safari/604.1';
const LINE = /没有取走刚才附在对话里的文件/g;

const home = mkdtempSync(join(process.env.AJ_TEST_TMP || tmpdir(), 'ajrc-line-'));
const out = join(home, 'history.json');
// The host test's own verdict is printed, not required: the replay below judges what the phone shows.
const gen = spawnSync(process.env.AJ_PYTHON || join(HOST, '.venv/bin/python'),
  ['-m', 'unittest', 'test_file_show_liveness_ajrc_fix2r1.OriginalPage.test_line_lands_on_the_original_page'],
  { cwd: join(HOST, 'tests'), stdio: ['ignore', 'ignore', 'inherit'], env: { ...process.env, HOME: home, TMPDIR: home,
    XDG_CONFIG_HOME: join(home, 'c'), XDG_CACHE_HOME: join(home, 'ca'), XDG_STATE_HOME: join(home, 's'), AJRC_HISTORY_OUT: out } });
console.log('  host history written by the real Host (host test exit ' + gen.status + ')');
const hist = JSON.parse(readFileSync(out, 'utf8'));
const original = hist.find((t) => t.media?.length);
assert.ok(original, 'the host history holds the page with the attachment');
const mid = original.media[0].mid;

const sys = hist.filter((t) => t.src?.k === 'sys');
assert.equal(sys.filter((t) => t.reply.text.includes('"not_downloaded"')).length, 1, 'one FILE_SHOW_RESULT record row');
let code = 0;
for (const engine of (process.env.AJRC_ENGINES || 'webkit,chromium').split(',')) {
const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*' }), fake = await startFakeHost();
const B = await pw[engine].launch();
try {
  const ctx = await B.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, userAgent: UA });
  const p = await ctx.newPage();
  const problems = []; p.on('pageerror', (e) => problems.push(String(e)));
  await p.addInitScript(() => Object.defineProperty(navigator, 'standalone', { configurable: true, get: () => true }));
  // WPE harness stubs (as p0283 / p0284): the send tap would otherwise start audio and abort the WPE WebProcess.
  await p.addInitScript(() => { window.AudioContext = undefined; window.webkitAudioContext = undefined;
    window.Audio = function () { return { play() { return Promise.resolve(); }, pause() {}, addEventListener() {}, removeEventListener() {} }; }; });
  await p.goto(fake.newPairing(web.url + '?lang=zh'));
  await p.waitForFunction(() => window.__ajState === 'awaiting-approval', null, { timeout: 20000 });
  await fake.approve();
  await p.waitForFunction(() => window.__ajState === 'ready', null, { timeout: 20000 });
  await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
  // The original page as the host recorded it (owner's phone input, the Agent's words + the host's appended line, media).
  const turn = await fake.addTurn({ k: 'phone', dev: null, text: '把 photo.png 发我' }, '', 'open');
  await fake.updateTurn(turn.id, { reply: original.reply, media: original.media, media_skip: original.media_skip || [] });
  await fake.updateTurn(turn.id, { end: original.end });
  let rowId = 0;
  for (const row of sys) rowId = (await fake.addTurn(row.src, row.reply.text, row.end)).id;
  await p.locator(`.mcard[data-mid="${mid}"]`).waitFor({ timeout: 15000 });
  const words = await p.waitForFunction(() => { const w = document.querySelector('#words')?.innerText || '';
    return /没有取走刚才附在对话里的文件/.test(w) && w; }, null, { timeout: 15000 }).then((h) => h.jsonValue());
  assert.equal((words.match(LINE) || []).length, 1, 'the line appears once in the original conversation');
  assert.ok(words.includes('文件还留在原对话里'), 'the sentence is whole');
  assert.ok(!words.includes('FILE_SHOW_RESULT') && !words.includes('"why"'), 'no raw status envelope on the page');
  assert.equal(await p.locator(`.mcard[data-mid="${mid}"]`).count(), 1, 'the attachment is still on that page');
  assert.deepEqual(problems, []);
  if (process.env.AJRC_SHOT) await p.screenshot({ path: process.env.AJRC_SHOT.replace(/\.png$/, `-${engine}.png`) });
  console.log(`  ✓ ${engine}: original conversation shows the plain line once, next to the attachment; no FILE_SHOW_RESULT`);
  // The inspector's second look: /background, the record row expanded.
  await p.evaluate(async () => { (await import('/js/relay.js')).insertText('/background'); document.getElementById('send').click(); });
  const row = p.locator(`#silentList details[data-id="${rowId}"]`);
  await row.waitFor({ timeout: 15000 });
  await row.locator('summary').click();
  const bg = await row.innerText();
  assert.equal((bg.match(LINE) || []).length >= 1, true, 'the record row says the plain sentence');
  assert.ok(!bg.includes('FILE_SHOW_RESULT') && !/"why"\s*:/.test(bg) && !bg.includes('not_downloaded'), 'no raw JSON under /background: ' + bg);
  assert.equal(/[A-Za-z]{4,}/.test(bg.replace(/\b\d\d:\d\d\b/g, '')), false, 'one language (zh) under /background: ' + bg);
  assert.deepEqual(problems, []);
  if (process.env.AJRC_SHOT) await p.screenshot({ path: process.env.AJRC_SHOT.replace(/\.png$/, `-${engine}-background.png`) });
  console.log(`  ✓ ${engine}: /background shows the record row in plain words; no FILE_SHOW_RESULT / "why" JSON`);
} catch (e) {
  code = 1;
  console.log(`  ✗ ${engine}: ` + String(e).slice(0, 600));
} finally {
  await B.close().catch(() => {}); await fake.stop(); await web.stop();
}
}
console.log(code ? 'FAIL' : 'ALL PASS');
process.exit(code);
