// vr-cloud-web-fast-1224 measurement, not a gate: two web/ trees in turn on one machine, the real worker.ts over HTTP/2, headless
// Chromium as a phone (412 × 915, touch, CPU ÷ 4). Every round pairs once, empties the browser cache and opens the page again.
// Run `node pack.mjs` in the after tree first (a deploy does): without .packed/ it measures unpacked files.
//   AJ_PLAYWRIGHT_MODULE=<playwright> OPENSSL=openssl node …-perf.mjs <before web/> <after web/> <out.json> [rounds] [net,net]
// first = first contentful paint · ready = the page's code runs and its buttons answer · chat = the newest reply is on the screen
// settings = click → the frame that shows Settings · type = the slowest of 24 keys, key down → the frame that shows it (all in ms)
// typeMid = the middle one of the same keys
import { createSecureServer } from 'node:http2';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { startFakeHost } from './fakehost.mjs';
import { assetServer, envFor, fromDir } from './vr-cloud-web-fast-1224-assets.mjs';

const [, , beforeDir, afterDir, out, rounds = '5', only = '4g,weak'] = process.argv;
const NETS = { '4g': { mbps: 8.1, latency: 165 }, weak: { mbps: 1.44, latency: 563 }, none: null };
const pw = createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE || 'playwright');
const tmp = mkdtempSync(join(tmpdir(), 'aj-perf-'));
execFileSync(process.env.OPENSSL || 'openssl', ['req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:P-256', '-nodes', '-days', '2', '-subj', '/CN=127.0.0.1', '-addext', 'subjectAltName=IP:127.0.0.1', '-keyout', join(tmp, 'k'), '-out', join(tmp, 'c')], { stdio: 'ignore' });
const tls = { key: readFileSync(join(tmp, 'k')), cert: readFileSync(join(tmp, 'c')) };

async function serve(web) {
  const { handle } = await import(pathToFileURL(resolve(web, 'worker.ts')));
  const env = envFor(assetServer(fromDir(resolve(web, 'public'))), { WEB_HOST: '127.0.0.1' }), log = [];
  const server = createSecureServer({ ...tls, allowHTTP1: true }, async (req, res) => {
    const chunks = []; for await (const c of req) chunks.push(c);
    const headers = new Headers(); for (const [k, v] of Object.entries(req.headers)) if (!k.startsWith(':')) headers.set(k, String(v));
    const r = await handle(new Request(`https://127.0.0.1:${server.address().port}${req.url}`, { method: req.method, headers, body: req.method === 'POST' ? Buffer.concat(chunks) : undefined }), env);
    const h = Object.fromEntries(r.headers);
    if (h['content-security-policy']) h['content-security-policy'] = h['content-security-policy'].replace('connect-src ', 'connect-src ws://127.0.0.1:* ');
    const body = Buffer.from(await r.arrayBuffer()); log.push(body.length);
    res.writeHead(r.status, h); res.end(body);
  });
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  return { url: `https://127.0.0.1:${server.address().port}/`, log, server };
}
const probe = () => {
  const t = window.__perf = {}, frame = () => {
    t.first ??= performance.getEntriesByName('first-contentful-paint')[0]?.startTime;
    if (window.__ajState !== undefined) t.ready ??= performance.now();
    if (/PERF-REPLY-12/.test(document.getElementById('words')?.textContent || '')) { t.chat ??= performance.now(); if (t.first && t.ready) return; }
    requestAnimationFrame(frame);
  };
  requestAnimationFrame(frame);
};
const metrics = async (cdp) => Object.fromEntries((await cdp.send('Performance.getMetrics')).metrics.map((m) => [m.name, m.value]));
const diff = (a, b) => ({ styles: b.RecalcStyleCount - a.RecalcStyleCount, styleMs: Math.round((b.RecalcStyleDuration - a.RecalcStyleDuration) * 1000), layouts: b.LayoutCount - a.LayoutCount, layoutMs: Math.round((b.LayoutDuration - a.LayoutDuration) * 1000), scriptMs: Math.round((b.ScriptDuration - a.ScriptDuration) * 1000) });

async function round(browser, site, net) {
  const fake = await startFakeHost(), context = await browser.newContext({ viewport: { width: 412, height: 915 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true, locale: 'zh-CN', colorScheme: 'light', ignoreHTTPSErrors: true, serviceWorkers: 'block' });
  try {
    const page = await context.newPage(), cdp = await context.newCDPSession(page);
    await page.goto(fake.newPairing(site.url));
    await page.waitForFunction(() => window.__ajState === 'awaiting-approval', null, { timeout: 30000 });
    await fake.approve();
    await page.waitForFunction(() => window.__ajState === 'ready', null, { timeout: 30000 });
    for (let i = 1; i <= 12; i++) await fake.addTurn({ k: 'phone', dev: 'other', name: 'iPhone', text: `第 ${i} 个问题` }, `## PERF-REPLY-${i}\n` + '这是一段回答，里面有列表和代码。\n'.repeat(12) + '\n- 一\n- 二\n\n```js\nconst a = 1;\n```\n');
    await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
    await cdp.send('Network.enable'); await cdp.send('Performance.enable'); await cdp.send('Network.clearBrowserCache');
    await cdp.send('Emulation.setCPUThrottlingRate', { rate: 4 });
    if (net) await cdp.send('Network.emulateNetworkConditions', { offline: false, latency: net.latency, downloadThroughput: net.mbps * 1e6 / 8, uploadThroughput: net.mbps * 1e6 / 8 });
    await page.addInitScript(probe);
    await page.goto('about:blank'); site.log.length = 0;
    await page.goto(site.url, { timeout: 120000, waitUntil: 'commit' });
    await page.waitForFunction(() => window.__perf?.chat && window.__perf.first, null, { timeout: 120000 });
    const r = await page.evaluate(() => ({ ...window.__perf }));
    r.bytes = site.log.reduce((a, b) => a + b, 0); r.requests = site.log.length;
    await cdp.send('Network.emulateNetworkConditions', { offline: false, latency: 0, downloadThroughput: -1, uploadThroughput: -1 });
    await page.evaluate(() => document.getElementById('phone-env-dismiss')?.click());
    await page.waitForTimeout(1500);
    let m0 = await metrics(cdp);
    r.settings = await page.evaluate(() => new Promise((done) => { const t = performance.now(); document.getElementById('setBtn').click(); requestAnimationFrame(() => requestAnimationFrame(() => done(document.getElementById('settings').hidden ? NaN : performance.now() - t))); }));
    r.settingsWork = diff(m0, await metrics(cdp));
    await page.keyboard.press('Escape'); await page.waitForTimeout(800);
    await page.evaluate(() => {
      document.getElementById('input').focus(); window.__keys = [];
      document.addEventListener('keydown', () => { const t = performance.now(); requestAnimationFrame(() => { const c = new MessageChannel(); c.port1.onmessage = () => window.__keys.push(performance.now() - t); c.port2.postMessage(0); }); }, true);
    });
    m0 = await metrics(cdp);
    for (const c of 'typing with no popup now') { await page.keyboard.press(c === ' ' ? 'Space' : c); await page.waitForTimeout(40); }
    await page.waitForTimeout(300);
    r.typeWork = diff(m0, await metrics(cdp));
    r.type = await page.evaluate(() => { if (document.getElementById('input').value.length < 20) return NaN; return Math.max(...window.__keys); });
    r.typeMid = await page.evaluate(() => [...window.__keys].sort((a, b) => a - b)[Math.floor(window.__keys.length / 2)] ?? NaN);
    return r;
  } finally { await context.close(); await fake.stop?.(); }
}
const sites = { before: await serve(beforeDir), after: await serve(afterDir) }, rows = [];
const browser = await pw.chromium.launch(process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {});
try {
  for (const net of only.split(',')) for (let i = 0; i < Number(rounds); i++) for (const side of i % 2 ? ['after', 'before'] : ['before', 'after']) {
    const r = await round(browser, sites[side], NETS[net]);
    rows.push({ net, side, i, ...r }); console.log(JSON.stringify(rows.at(-1))); writeFileSync(out, JSON.stringify(rows, null, 1));
  }
} finally { await browser.close(); for (const s of Object.values(sites)) s.server.close(); rmSync(tmp, { recursive: true, force: true }); }
const med = (v) => [...v].sort((a, b) => a - b)[Math.floor(v.length / 2)];
for (const net of only.split(',')) for (const k of ['first', 'ready', 'chat', 'settings', 'type', 'typeMid', 'bytes']) console.log(net, k, ...['before', 'after'].map((s) => { const v = rows.filter((r) => r.net === net && r.side === s).map((r) => r[k]); return `${s} median ${Math.round(med(v))} worst ${Math.round(Math.max(...v))}`; }));
process.exit(0);
