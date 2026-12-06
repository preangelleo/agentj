#!/usr/bin/env node
// 0.31.1 (chairman 12-05 20:50 「上次让添加 sector 之间的 margin，手机上现在看着正常了，电脑宽屏看起来就糟糕了」): on a wide
// screen the two Settings columns showed ~235 px holes between sections (1830 px Mac Chrome). Cause: 0.30.86 (af74eb3b80)
// set the section gap to max(--space-section, --settings-inset), and --settings-inset is the page's centring whitespace
// ((100vw − 1360px) / 2) once the window is wider than the page. This gate locks the vertical rhythm of the main Settings page:
//   for every pair of vertically adjacent sections in the same column, --space-section ≤ gap ≤ 1.5 × the set margin,
//   where the set margin = max(--space-section, --gutter) — the chairman's 12-01 rule (gap ≥ the page's left/right margin),
//   measured from the tokens themselves, not from the gap variable under test.
// Section combinations: all ten sections; each section hidden alone; the unpaired set (data-paired sections hidden).
// Widths 390 / 430 / 1024 / 1440 / 1920 × light / dark (chromium; the bug is engine-independent CSS arithmetic).
// Usage: node web/test/p0311-settings-wide-gap.mjs  [P0311_PUBLIC_DIR=<old public dir> for a before run]
//        P0311_SHOTS=<dir> also writes the whole main Settings page per width × theme (all sections shown).
import { createRequire } from 'node:module';
import { mkdirSync } from 'node:fs';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { guardPlaywright } from './owner-shot-guard.mjs';
const require = createRequire(import.meta.url);
const pw = guardPlaywright(require(process.env.AJ_PLAYWRIGHT_MODULE || '/tmp/aj-webmcp-playwright/node_modules/playwright'));
const SHOTS = process.env.P0311_SHOTS || '';
const WIDTHS = [390, 430, 1024, 1440, 1920];

// Runs in the page: show exactly the sections in `show` (ids), then measure same-column neighbours.
const MEASURE = (show) => {
  const list = document.querySelector('#set-main .setcards');
  const cards = [...list.querySelectorAll(':scope > section.setcard')];
  for (const c of cards) c.hidden = !show.includes(c.id);
  const px = (v) => { const d = document.createElement('div'); d.style.cssText = `position:absolute;visibility:hidden;width:${v}`; list.appendChild(d); const w = d.getBoundingClientRect().width; d.remove(); return w; };
  const section = px('var(--space-section)'), margin = Math.max(section, px('var(--gutter)'));
  const boxes = cards.filter((c) => c.getClientRects().length).map((c) => ({ id: c.id, r: c.getBoundingClientRect() }));
  const cols = new Map();
  for (const b of boxes) { const k = Math.round(b.r.left); if (!cols.has(k)) cols.set(k, []); cols.get(k).push(b); }
  const gaps = [];
  for (const col of cols.values()) {
    col.sort((a, b) => a.r.top - b.r.top);
    for (let i = 1; i < col.length; i++) gaps.push({ above: col[i - 1].id, below: col[i].id, gap: +(col[i].r.top - col[i - 1].r.bottom).toFixed(1) });
  }
  return { section: +section.toFixed(1), margin: +margin.toFixed(1), columns: cols.size, shown: boxes.length, gaps };
};

const web = await startWebServer(process.env.P0311_PUBLIC_DIR ? { publicDir: process.env.P0311_PUBLIC_DIR } : {});
const fake = await startFakeHost();
const problems = [];
let layouts = 0, pairs = 0;
const worst = {}, cols = {};
try {
  const b = await pw.chromium.launch({ executablePath: process.env.CHROMIUM || '/usr/bin/chromium' });
  try {
    for (const width of WIDTHS) for (const theme of ['light', 'dark']) {
      const tag = `${width}-${theme}`;
      fake.reset();
      fake.st.prefs = { appearance: { language: 'zh', theme }, voice: { speak_replies: false, wake_enabled: false } };
      const ctx = await b.newContext({ viewport: { width, height: 900 }, colorScheme: theme, deviceScaleFactor: 1 });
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
        await p.waitForTimeout(150);
        const ids = await p.evaluate(() => [...document.querySelectorAll('#set-main .setcards > section.setcard')].map((c) => c.id));
        const paired = await p.evaluate(() => [...document.querySelectorAll('#set-main .setcards > section.setcard[data-paired]')].map((c) => c.id));
        if (ids.length !== 10 || ids.some((x) => !x)) problems.push(`${tag}: expected 10 named main sections, found ${JSON.stringify(ids)}`);
        const combos = [['all', ids], ...ids.map((x) => [`without ${x}`, ids.filter((y) => y !== x)]), ['unpaired', ids.filter((x) => !paired.includes(x))]];
        for (const [name, show] of combos) {
          const r = await p.evaluate(MEASURE, show);
          layouts++;
          if (name === 'all') cols[tag] = r.columns;
          const limit = 1.5 * r.margin;
          for (const g of r.gaps) {
            pairs++;
            worst[tag] = Math.max(worst[tag] ?? 0, g.gap);
            if (g.gap > limit + 0.5) problems.push(`${tag} [${name}]: ${g.above} → ${g.below} gap ${g.gap}px > 1.5 × margin ${r.margin}px (${limit.toFixed(1)}px)`);
            if (g.gap < r.section - 0.5) problems.push(`${tag} [${name}]: ${g.above} → ${g.below} gap ${g.gap}px < --space-section ${r.section}px`);
          }
        }
        if (SHOTS) {
          mkdirSync(SHOTS, { recursive: true });
          await p.evaluate(MEASURE, ids);
          // .setmain scrolls on its own: grow the viewport to the whole page so one shot shows every section.
          const h = await p.evaluate(() => { const m = document.getElementById('set-main'); return Math.ceil(m.getBoundingClientRect().top + m.scrollHeight + 8); });
          await p.setViewportSize({ width, height: Math.max(900, h) });
          await p.waitForTimeout(150);
          await p.screenshot({ path: `${SHOTS}/settings-${tag}.png` });
        }
      } finally { await ctx.close(); }
    }
  } finally { await b.close(); }
} finally { web.close?.(); fake.close?.(); }
const want = WIDTHS.length * 2 * 12;
if (layouts !== want) problems.push(`expected ${want} layouts, measured ${layouts}`);
const summary = Object.entries(worst).map(([k, v]) => `${k}:${v}px/${cols[k]}col`).join(' ');
if (problems.length) { console.error('FAIL p0311-settings-wide-gap\n' + problems.join('\n') + `\nworst gap per layout: ${summary}`); process.exit(1); }
console.log(`PASS p0311-settings-wide-gap: ${layouts} layouts (${WIDTHS.join('/')} × light/dark × 12 section sets), ${pairs} same-column gaps within [--space-section, 1.5 × margin]; worst ${summary}`);
process.exit(0);
