// vr-cloud-web-cache-1224 measurement, not a gate: first and second open of two web/ trees, the real worker.ts over HTTP/2, headless
// Chromium as a phone (412 × 915, touch, CPU ÷ 4). Every round is a new browser profile that pairs once, empties the cache, opens the
// page (first) and opens it again in a new tab (second). The trees take turns on one machine. Run `node pack.mjs` in both first.
//   node …-perf.mjs <before web/> <after web/> <out.json> [rounds] [4g|weak|4g,weak]
// first = first contentful paint · ready = the page's code runs and its buttons answer · chat = the newest reply is on the screen (ms)
import { createRequire } from 'node:module';
import { writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { startFakeHost } from './fakehost.mjs';
import { secureSite, TRUST } from './vr-cloud-web-cache-1224-lib.mjs';
import { fromDir } from './vr-cloud-web-fast-1224-assets.mjs';

const [, , beforeDir, afterDir, out, rounds = '5', only = '4g,weak'] = process.argv;
const NETS = { '4g': { mbps: 8.1, latency: 165 }, weak: { mbps: 1.44, latency: 563 } };
const pw = createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE || 'playwright');
const probe = () => {
  const t = window.__perf = {}, frame = () => {
    t.first ??= performance.getEntriesByName('first-contentful-paint')[0]?.startTime;
    if (window.__ajState !== undefined) t.ready ??= performance.now();
    if (/PERF-REPLY/.test(document.getElementById('words')?.textContent || '')) { t.chat ??= performance.now(); if (t.first && t.ready) return; }
    requestAnimationFrame(frame);
  };
  requestAnimationFrame(frame);
};
async function round(site, net) {
  const browser = await pw.chromium.launch({ args: [TRUST], ...(process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {}) }), fake = await startFakeHost();
  try {
    const context = await browser.newContext({ viewport: { width: 412, height: 915 }, isMobile: true, hasTouch: true, locale: 'zh-CN', colorScheme: 'light' });
    const pair = await context.newPage(); await pair.goto(fake.newPairing(site.url)); await pair.waitForFunction(() => window.__ajState === 'awaiting-approval'); await fake.approve(); await pair.waitForFunction(() => window.__ajState === 'ready');
    await fake.addTurn({ k: 'phone', dev: 'other', name: 'iPhone', text: '问题' }, '## PERF-REPLY\n' + '这是一段回答。\n'.repeat(20)); await pair.goto('about:blank');
    const result = {};
    for (const visit of ['first', 'second']) {
      const page = await context.newPage(), cdp = await context.newCDPSession(page); await cdp.send('Network.enable');
      if (visit === 'first') await cdp.send('Network.clearBrowserCache');
      await cdp.send('Emulation.setCPUThrottlingRate', { rate: 4 });
      await cdp.send('Network.emulateNetworkConditions', { offline: false, latency: net.latency, downloadThroughput: net.mbps * 1e6 / 8, uploadThroughput: net.mbps * 1e6 / 8 });
      await page.addInitScript(probe); site.log.length = 0; await page.goto(site.url, { timeout: 120000, waitUntil: 'commit' });
      await page.waitForFunction(() => window.__perf?.chat && window.__perf.first, null, { timeout: 120000 }); await page.waitForTimeout(1500);
      result[visit] = { ...await page.evaluate(() => ({ ...window.__perf })), requests: site.log.length, bytes: site.log.reduce((n, x) => n + x.bytes, 0) };
      await page.goto('about:blank'); await page.close();
    }
    return result;
  } finally { await browser.close(); await fake.stop?.(); }
}
const sites = {}, rows = [];
for (const [side, dir] of [['before', beforeDir], ['after', afterDir]]) { const { handle } = await import(pathToFileURL(resolve(dir, 'worker.ts'))); sites[side] = await secureSite({ handle, read: fromDir(resolve(dir, 'public')) }); }
for (const net of only.split(',')) for (let i = 0; i < Number(rounds); i++) for (const side of i % 2 ? ['after', 'before'] : ['before', 'after']) {
  rows.push({ net, side, i, ...await round(sites[side], NETS[net]) }); console.log(JSON.stringify(rows.at(-1))); writeFileSync(out, JSON.stringify(rows, null, 1));
}
const med = (v) => [...v].sort((a, b) => a - b)[Math.floor(v.length / 2)];
for (const net of only.split(',')) for (const visit of ['first', 'second']) for (const k of ['requests', 'bytes', 'first', 'ready', 'chat'])
  console.log(net, visit, k, ...['before', 'after'].map((s) => { const v = rows.filter((r) => r.net === net && r.side === s).map((r) => r[visit][k]); return `${s} median ${Math.round(med(v))} (${Math.round(Math.min(...v))}–${Math.round(Math.max(...v))})`; }));
process.exit(0);
