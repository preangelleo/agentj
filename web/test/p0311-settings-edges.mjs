#!/usr/bin/env node
// 0.31.1 (chairman 12-05 18:58 「现在这个设置界面被改坏了」): Settings layout audit. On the owner's iPhone the heartbeat
// time fields (夜间空闲时整理记忆 / 夜间安静时段 开始·结束) ran past the card's right edge: they sat in the `.sethb-f` grid
// with the generic `width:100%`, and iOS lays a native time control out wider than that grid cell. The daily-wake field
// (fixed width 8.5em) always fitted on the same phone. Desktop engines grow the cell instead, so the overflow itself only
// shows on iOS; what this gate locks is the layout rule that keeps it out, on Safari's engine (iPhone UA) and Chromium:
//   1. every visible control's painted box on the main Settings page stays inside its card's padding box (left and right);
//   2. every time field in Settings has the daily field's width and ends on the same right edge as the select above it.
// Rows the fake host does not advertise (heartbeat, daily, tidy, quiet) are revealed for measurement only.
// Usage: node web/test/p0311-settings-edges.mjs  [P0311_PUBLIC_DIR=<old public dir> for a before run]
//        P0311_SHOTS=<dir> also writes the heartbeat card at 390 / 430 / 1440 × light / dark per engine.
import { createRequire } from 'node:module';
import { mkdirSync } from 'node:fs';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { guardPlaywright } from './owner-shot-guard.mjs';
import { retryWebkitKeygen } from './webkit-keygen.mjs';
const require = createRequire(import.meta.url);
const pw = guardPlaywright(require(process.env.AJ_PLAYWRIGHT_MODULE || '/tmp/aj-webmcp-playwright/node_modules/playwright'));
const UA = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.6 Mobile/15E148 Safari/604.1';
const SHOTS = process.env.P0311_SHOTS || '';
const REVEAL = ['set-hb-row', 'set-hb-daily-row', 'set-hb-time', 'set-tidy-row', 'set-hb-quiet'];
const AUDIT = () => {
  const vis = (e) => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
  // A control's painted box: a field, or a button with its own fill or border. Borderless transparent tap areas (copy icon
  // with negative margins, 「自动／手动」 text labels) and native check boxes widen only the touch target, not the picture.
  const alpha = (c) => { const m = c.match(/rgba?\(([^)]+)\)/); if (!m) return c === 'transparent' ? 0 : 1; const v = m[1].split(/[ ,/]+/).filter(Boolean); return v.length > 3 ? parseFloat(v[3]) : 1; };
  const painted = (e) => {
    if (e.matches('input[type="checkbox"],input[type="radio"]')) return false;
    if (e.matches('input,select,textarea')) return true;
    const cs = getComputedStyle(e);
    return alpha(cs.backgroundColor) > 0 || ['Top', 'Right', 'Bottom', 'Left'].some((k) => parseFloat(cs['border' + k + 'Width']) > 0 && cs['border' + k + 'Style'] !== 'none' && alpha(cs['border' + k + 'Color']) > 0);
  };
  const out = { edges: [], times: [] };
  for (const card of document.querySelectorAll('#set-main .setcard')) {
    if (!vis(card)) continue;
    const cb = card.getBoundingClientRect(), cs = getComputedStyle(card);
    const left = cb.left + parseFloat(cs.borderLeftWidth) + parseFloat(cs.paddingLeft);
    const right = cb.right - parseFloat(cs.borderRightWidth) - parseFloat(cs.paddingRight);
    for (const e of card.querySelectorAll('input,select,textarea,button,[role="switch"]')) {
      if (!vis(e) || !painted(e)) continue;
      const b = e.getBoundingClientRect();
      if (b.right > right + 0.5 || b.left < left - 0.5) out.edges.push({ card: card.id, id: e.id || e.className, left: +b.left.toFixed(1), right: +b.right.toFixed(1), padLeft: +left.toFixed(1), padRight: +right.toFixed(1) });
    }
  }
  const ref = document.getElementById('set-hb-time').getBoundingClientRect();
  const edge = document.getElementById('set-hb-every').getBoundingClientRect().right;
  for (const e of document.querySelectorAll('#settings input[type="time"]')) {
    if (!vis(e)) continue;
    const b = e.getBoundingClientRect();
    if (Math.abs(b.width - ref.width) > 0.5 || Math.abs(b.right - edge) > 0.5) out.times.push({ id: e.id, width: +b.width.toFixed(1), right: +b.right.toFixed(1), refWidth: +ref.width.toFixed(1), refRight: +edge.toFixed(1) });
  }
  return out;
};

const web = await startWebServer(process.env.P0311_PUBLIC_DIR ? { publicDir: process.env.P0311_PUBLIC_DIR } : {});
const fake = await startFakeHost();
const problems = [];
let checked = 0;
try {
  for (const [engine, launch] of [['webkit', () => pw.webkit.launch()], ['chromium', () => pw.chromium.launch({ executablePath: process.env.CHROMIUM || '/usr/bin/chromium' })]]) {
    const b = await launch();
    try {
      for (const width of [390, 430, 1440]) for (const theme of ['light', 'dark']) {
        const tag = `${engine}-${width}-${theme}`, phone = width < 600;
        fake.reset();
        fake.st.prefs = { appearance: { language: 'zh', theme }, voice: { speak_replies: false, wake_enabled: false }, heartbeat: { enabled: true, interval_minutes: 60, daily_at: '08:00' } };
        const ctx = await b.newContext({ viewport: { width, height: 900 }, colorScheme: theme, ...(phone ? { userAgent: UA, hasTouch: true, ...(engine === 'webkit' ? { isMobile: true } : {}) } : {}) });
        if (engine === 'webkit') await retryWebkitKeygen(ctx);
        const p = await ctx.newPage();
        try {
          await p.goto(fake.newPairing(web.url.replace('127.0.0.1', 'localhost') + '?lang=zh'));
          await p.waitForFunction(() => window.__ajState === 'awaiting-approval');
          await fake.approve();
          await p.waitForFunction(() => window.__ajState === 'ready');
          await fake.send(theme === 'light' ? { t: 'theme', v: 1, id: 'qa-light', colors: { menu: { background: '#faf9f5', panel: '#f0eee6', text: '#141414', accent: '#141414', line: '#e3dacc' } } } : { t: 'theme', v: 1, factory: 'robots' });
          await p.waitForFunction((bg) => getComputedStyle(document.documentElement).getPropertyValue('--menu-bg').trim() === bg, theme === 'light' ? '#faf9f5' : '#2c2b26');
          await p.evaluate(async (t) => { for (const id of ['phone-env-dismiss', 'a2hs-ok']) document.getElementById(id)?.click(); document.documentElement.dataset.theme = t; await document.fonts.ready; document.getElementById('setBtn').click(); }, theme);
          await p.waitForFunction(() => !document.getElementById('settings').hidden);
          await p.evaluate((ids) => { for (const id of ids) document.getElementById(id).hidden = false; }, REVEAL);
          await p.waitForTimeout(150);
          const r = await p.evaluate(AUDIT);
          checked++;
          for (const x of r.edges) problems.push(`${tag}: control outside its card padding ${JSON.stringify(x)}`);
          for (const x of r.times) problems.push(`${tag}: time field not the daily field's width / right edge ${JSON.stringify(x)}`);
          if (SHOTS) {
            mkdirSync(SHOTS, { recursive: true });
            const box = await p.evaluate(() => { const row = document.getElementById('set-hb-row'), card = row.closest('.setcard'); row.scrollIntoView({ block: 'start' }); const c = card.getBoundingClientRect(), a = row.getBoundingClientRect(); return { x: Math.max(0, c.left - 8), y: Math.max(0, a.top - 12), width: Math.min(innerWidth, c.right + 8) - Math.max(0, c.left - 8), height: Math.min(innerHeight, a.bottom + 12) - Math.max(0, a.top - 12) }; });
            await p.screenshot({ path: `${SHOTS}/${tag}.png`, clip: box });
          }
        } finally { await ctx.close(); }
      }
    } finally { await b.close(); }
  }
} finally { web.close?.(); fake.close?.(); }
if (checked !== 12) problems.push(`expected 12 layouts, measured ${checked}`);
if (problems.length) { console.error('FAIL p0311-settings-edges\n' + problems.join('\n')); process.exit(1); }
console.log(`PASS p0311-settings-edges: ${checked} layouts (webkit + chromium × 390/430/1440 × light/dark), every control inside its card, time fields aligned`);
process.exit(0);
