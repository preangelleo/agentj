// 0390 (paid ticket st_XSyV, 0.30.90): Settings → 「停用的 AI」 (agent.disabled_harnesses) and 「出错时的兜底诊断」
// (agent.fallback_skip), next to 「额度告警时自动转交」. The real paired page (fakehost.mjs, st.offAi = a 0.30.90 host that lists
// both keys in `settable`) in Playwright Chromium, 390×844 and 1440×900, light and dark, 中文 and English. For each:
//   rows      both groups shown; one switch per harness (7) and per fallback layer (3), all on by default; tap targets ≥ 44 px
//   in use    status.agent = claude → its switch stays on, disabled, 「正在使用」 / "In use" shown; a tap sends nothing
//   write     tap DeepSeek Harness off → pref_set {key: agent.disabled_harnesses, value: ["dsh"]}; Kimi off too → ["kimi","dsh"]
//             (the allowed-id order, never tap order); DeepSeek fallback layer off → {key: agent.fallback_skip, value: ["deepseek"]}
//   follow    status.agent → codex: Codex locks, Claude may be turned off; an id already off (set at the computer) is not locked
//   contrast  every label / note in the two groups ≥ 4.5:1 against the page (opacity blended)
//   older     a host without the keys in `settable` → both groups hidden
//   theme     the theme is set the product's way (Settings → 外观 [data-set-theme], = applyThemeLocal + pref_set appearance.theme)
//             and proven by pixels: html[data-theme] = the scheme; the chat page (*-chat.png, the idle-green canvas, deepened in dark)
//             has a light canvas (edge luma ≥ 128) in light and a dark one (< 128) in dark, ≥ 25 apart, mean light > dark.
//             Settings itself stays Noir in BOTH themes (P299, owner 2026-10-15 「every page but chat = Noir」, re-confirmed by
//             the chairman 12-02 for Settings → 朗读): its edge luma must stay < 128 in light too (as shared-tts.mjs checks)
//   AJ_PLAYWRIGHT_MODULE=…/playwright/index.mjs node web/test/p0390-off-ai.mjs
//   P0390_OUT=<dir>       screenshots + results.json (default reports/qa/p0390)
//   P0390_PUBLIC=<dir>    serve another public/ (the pre-change build → "before" shots only; nothing asserted)
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {mkdirSync, writeFileSync} from 'node:fs';
import {decodePng} from '../tools/png-evidence.mjs';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {guardPlaywright} from './owner-shot-guard.mjs';

const pw = guardPlaywright(createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE || '/tmp/aj-webmcp-playwright/node_modules/playwright'));
const out = process.env.P0390_OUT || 'reports/qa/p0390';
const before = !!process.env.P0390_PUBLIC;
mkdirSync(out, {recursive: true});
const web = await startWebServer({port: 0, relayCsp: 'ws://127.0.0.1:*', ...(before ? {publicDir: process.env.P0390_PUBLIC} : {})});
const fake = await startFakeHost();
const HARNESS = ['claude', 'codex', 'opencode', 'kimi', 'qwen', 'dsh', 'core'], LAYERS = ['deepseek', 'glm', 'local'];
// mean luma of a whole screenshot, and the median luma of its outer 4 px columns (only the page canvas paints there)
function luma(png) {
  const {width: w, height: h, rgba} = decodePng(png), L = (k) => 0.2126 * rgba[k] + 0.7152 * rgba[k + 1] + 0.0722 * rgba[k + 2];
  let sum = 0; const edge = [];
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) { const v = L((y * w + x) * 4); sum += v; if (x < 4 || x >= w - 4) edge.push(v); }
  return {mean: Math.round(sum / (w * h)), edge: Math.round(edge.sort((a, b) => a - b)[edge.length >> 1])};
}
const LIGHT_MIN_LUMA = 128;
const lumas = {};   // `${w}x${h}-${lang}` → {light: {chat, settings}, dark: {…}}
const TEXT = {zh: {title: '停用的 AI', inUse: '正在使用', fb: '出错时的兜底诊断'}, en: {title: 'Turned-off AIs', inUse: 'In use', fb: 'Fallback diagnosis when the AI fails'}};

// Effective contrast of each visible label / note in the two groups: colour × opacity chain over the first opaque background.
const CONTRAST = () => {
  // rgb()/rgba() in 0–255; color(srgb r g b / a) (color-mix results) in 0–1
  const rgb = (s) => { const v = (s.replace(/^color\(srgb/, '').match(/[\d.]+/g) || []).map(Number); return s.startsWith('color(') ? [...v.slice(0, 3).map((x) => x * 255), ...v.slice(3)] : v; };
  const lum = ([r, g, b]) => { const f = (c) => { c /= 255; return c <= .03928 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4; }; return .2126 * f(r) + .7152 * f(g) + .0722 * f(b); };
  const bgOf = (n) => { for (let a = n; a; a = a.parentElement) { const c = rgb(getComputedStyle(a).backgroundColor); if (c.length >= 3 && (c[3] ?? 1) >= .99) return c.slice(0, 3); } return [255, 255, 255]; };
  const rows = [];
  for (const n of document.querySelectorAll('#set-off-ai .setlab, #set-off-ai .setnote, [data-off-ai] .setlab, [data-off-ai] .setnote, #set-fb-ai .setlab, #set-fb-ai .setnote, [data-fb-ai] .setlab')) {
    if (!n.getClientRects().length) continue;
    let op = 1; for (let a = n; a; a = a.parentElement) op *= Number(getComputedStyle(a).opacity);
    const c = rgb(getComputedStyle(n).color), bg = bgOf(n), a = (c[3] ?? 1) * op;
    const fg = c.slice(0, 3).map((v, i) => v * a + bg[i] * (1 - a));
    const [L1, L2] = [lum(fg), lum(bg)].sort((x, y) => y - x);
    rows.push({text: n.textContent.trim().slice(0, 40), ratio: +((L1 + .05) / (L2 + .05)).toFixed(2)});
  }
  return rows;
};
const STATE = () => {
  const sw = (id) => { const b = document.getElementById(id); const r = b.getBoundingClientRect(); return {on: b.getAttribute('aria-checked') === 'true', disabled: b.disabled, w: r.width, h: r.height, shown: !!b.getClientRects().length}; };
  const H = ['claude', 'codex', 'opencode', 'kimi', 'qwen', 'dsh', 'core'], L = ['deepseek', 'glm', 'local'];
  return {
    head: !document.getElementById('set-off-ai')?.hidden, fbHead: !document.getElementById('set-fb-ai')?.hidden,
    title: document.querySelector('#set-off-ai .setlab')?.textContent, fbTitle: document.querySelector('#set-fb-ai .setlab')?.textContent,
    harness: Object.fromEntries(H.map((k) => [k, {...sw('set-off-' + k), use: !document.getElementById(`set-off-${k}-use`).hidden, useText: document.getElementById(`set-off-${k}-use`).textContent}])),
    layers: Object.fromEntries(L.map((k) => [k, sw('set-fb-' + k)])),
  };
};

const results = [], fails = [];
const check = (tag, ok, what) => { if (!ok) fails.push(`${tag}: ${what}`); console.log(`${ok ? 'ok  ' : 'FAIL'} ${tag} — ${what}`); };
const lastSet = (key) => fake.st.prefSets.filter((m) => m.key === key).at(-1);
const waitSets = async (p, n) => { for (let i = 0; i < 40 && fake.st.prefSets.length < n; i++) await p.waitForTimeout(100); };

try {
  const B = await pw.chromium.launch({executablePath: process.env.CHROMIUM || '/usr/bin/chromium'});
  try {
    for (const lang of ['zh', 'en']) for (const [w, h] of [[390, 844], [1440, 900]]) for (const scheme of ['light', 'dark']) {
      const tag = `${w}x${h}-${scheme}-${lang}`, phone = w === 390;
      const ctx = await B.newContext({viewport: {width: w, height: h}, colorScheme: scheme, locale: lang === 'zh' ? 'zh-CN' : 'en-US', deviceScaleFactor: 2, hasTouch: phone});
      const p = await ctx.newPage(), errors = [];
      p.on('pageerror', (e) => errors.push(e.message));
      fake.reset(); fake.setUp(true);
      fake.st.offAi = true;
      fake.st.prefs = {appearance: {language: lang, theme: scheme}, agent: {disabled_harnesses: [], fallback_skip: []}, quota: {auto_switch: true}};
      await p.goto(fake.newPairing(web.url.replace('127.0.0.1', 'localhost') + '?lang=' + lang));
      await p.waitForFunction(() => window.__ajState === 'awaiting-approval'); await fake.approve();
      await p.waitForFunction(() => window.__ajState === 'ready');
      await fake.send({t: 'status', s: 'idle', agent: 'claude', name: 'Agent J'});
      await p.evaluate(() => { document.getElementById('phone-env-dismiss')?.click(); document.getElementById('a2hs-ok')?.click(); });
      // the theme, the product's way: Settings → 外观 → 浅色 / 深色 (applyThemeLocal + pref_set appearance.theme), then the chat
      // page shows which theme is in force (Settings is Noir in both)
      await p.evaluate(() => import('./js/settings.js').then((m) => m.open()));
      await p.waitForTimeout(400);
      await p.evaluate((sc) => document.querySelector(`[data-set-theme="${sc}"]`).click(), scheme);
      await p.waitForTimeout(300);
      await p.evaluate(() => import('./js/settings.js').then((m) => m.close()));
      await p.evaluate(() => import('./js/ui.js').then((m) => m.toastOff?.())); await p.waitForTimeout(500);
      const themeAttr = await p.evaluate(() => document.documentElement.getAttribute('data-theme'));
      const chatPng = await p.screenshot({path: `${out}/${tag}-chat.png`});
      const L = (lumas[`${w}x${h}-${lang}`] ||= {})[scheme] = {attr: themeAttr, chat: luma(chatPng)};
      await p.evaluate(() => import('./js/settings.js').then((m) => m.open()));
      await p.waitForTimeout(500);
      const into = (sel) => p.evaluate((q) => document.querySelector(q)?.scrollIntoView({block: 'start'}), sel);
      await into(before ? '#set-qswitch' : '#set-off-ai'); await p.waitForTimeout(250);
      L.settings = luma(await p.screenshot({path: `${out}/${tag}-default.png`}));
      console.log(`luma ${tag}: data-theme=${themeAttr} chat mean ${L.chat.mean} edge ${L.chat.edge} · settings mean ${L.settings.mean} edge ${L.settings.edge}`);
      if (before) { await ctx.close(); continue; }
      check(tag, themeAttr === scheme, `html[data-theme] = ${themeAttr}`);
      check(tag, L.settings.edge < LIGHT_MIN_LUMA, `Settings stays Noir (P299) in ${scheme}: edge luma ${L.settings.edge} < ${LIGHT_MIN_LUMA}`);

      // rows + the harness in use
      let s = await p.evaluate(STATE);
      check(tag, s.head && s.fbHead && s.title === TEXT[lang].title && s.fbTitle === TEXT[lang].fb, `both groups shown, titles ${s.title} / ${s.fbTitle}`);
      check(tag, HARNESS.every((k) => s.harness[k].shown && s.harness[k].on) && LAYERS.every((k) => s.layers[k].shown && s.layers[k].on), 'every switch shown and on by default');
      check(tag, [...HARNESS.map((k) => s.harness[k]), ...LAYERS.map((k) => s.layers[k])].every((x) => x.w >= 44 && x.h >= 44), 'tap targets ≥ 44 px');
      check(tag, s.harness.claude.disabled && s.harness.claude.use && s.harness.claude.useText === TEXT[lang].inUse
        && HARNESS.filter((k) => k !== 'claude').every((k) => !s.harness[k].disabled && !s.harness[k].use), 'Claude Code (in use) locked on with 「正在使用」, the rest free');
      const n0 = fake.st.prefSets.length;
      await p.evaluate(() => document.getElementById('set-off-claude').click());
      await p.waitForTimeout(400);
      s = await p.evaluate(STATE);
      check(tag, fake.st.prefSets.length === n0 && s.harness.claude.on, 'a tap on the locked switch sends nothing and it stays on');

      // DeepSeek Harness off → ["dsh"]
      await p.click('#set-off-dsh'); await waitSets(p, n0 + 1); await p.waitForTimeout(300);
      check(tag, JSON.stringify(lastSet('agent.disabled_harnesses')?.value) === '["dsh"]', `pref_set agent.disabled_harnesses ${JSON.stringify(lastSet('agent.disabled_harnesses')?.value)}`);
      // Kimi Code off too → the allowed-id order, not the tap order
      await p.click('#set-off-kimi'); await waitSets(p, n0 + 2); await p.waitForTimeout(300);
      check(tag, JSON.stringify(lastSet('agent.disabled_harnesses')?.value) === '["kimi","dsh"]', `second write is the whole list in order ${JSON.stringify(lastSet('agent.disabled_harnesses')?.value)}`);
      // the DeepSeek fallback layer off → ["deepseek"]
      await into('#set-fb-ai'); await p.click('#set-fb-deepseek'); await waitSets(p, n0 + 3); await p.waitForTimeout(300);
      check(tag, JSON.stringify(lastSet('agent.fallback_skip')?.value) === '["deepseek"]', `pref_set agent.fallback_skip ${JSON.stringify(lastSet('agent.fallback_skip')?.value)}`);
      s = await p.evaluate(STATE);
      check(tag, !s.harness.dsh.on && !s.harness.kimi.on && !s.layers.deepseek.on && s.layers.glm.on && s.layers.local.on, 'the host broadcast keeps the switches where they were tapped');
      check(tag, JSON.stringify(fake.st.prefs.agent.disabled_harnesses) === '["kimi","dsh"]' && JSON.stringify(fake.st.prefs.agent.fallback_skip) === '["deepseek"]', 'host side saved both lists');
      await into('#set-off-ai'); await p.evaluate(() => import('./js/ui.js').then((m) => m.toastOff?.())); await p.waitForTimeout(400);   // the 「已保存」 tick off the picture
      await p.screenshot({path: `${out}/${tag}-off.png`});
      const contrast = await p.evaluate(CONTRAST);
      const low = contrast.filter((r) => r.ratio < 4.5);
      check(tag, contrast.length >= 13 && !low.length, `text contrast ≥ 4.5:1 (min ${Math.min(...contrast.map((r) => r.ratio))}${low.length ? ' low: ' + JSON.stringify(low) : ''})`);

      // the harness in use changes: Codex locks, Claude may be turned off; Kimi (already off) is never locked when in use
      await fake.send({t: 'status', s: 'idle', agent: 'codex', name: 'Agent J'});
      await p.waitForFunction(() => document.getElementById('set-off-codex').disabled, null, {timeout: 3000}).catch(() => {});
      s = await p.evaluate(STATE);
      check(tag, s.harness.codex.disabled && s.harness.codex.use && !s.harness.claude.disabled && !s.harness.claude.use, 'status → codex: Codex locked, Claude free');
      await fake.send({t: 'status', s: 'idle', agent: 'kimi', name: 'Agent J'});
      await p.waitForFunction(() => !document.getElementById('set-off-codex').disabled, null, {timeout: 3000}).catch(() => {});
      s = await p.evaluate(STATE);
      check(tag, !s.harness.kimi.disabled && !s.harness.kimi.use && !s.harness.kimi.on, 'in use but already off (set at the computer): may be turned back on');
      const n1 = fake.st.prefSets.length;
      await into('#set-off-ai'); await p.click('#set-off-kimi'); await waitSets(p, n1 + 1); await p.waitForTimeout(300);
      check(tag, JSON.stringify(lastSet('agent.disabled_harnesses')?.value) === '["dsh"]', 'Kimi back on → ["dsh"]');
      await p.waitForFunction(() => document.getElementById('set-off-kimi').disabled, null, {timeout: 3000}).catch(() => {});
      s = await p.evaluate(STATE);
      check(tag, s.harness.kimi.on && s.harness.kimi.disabled && s.harness.kimi.use, 'now on and in use → locked');
      check(tag, !errors.length, `no page errors ${errors.join(' | ')}`);
      results.push({tag, state: s, contrast});
      await ctx.close();
    }
    // the light capture really is light: the chat page differs by a clear margin (the same context, theme set via Settings)
    if (!before) for (const [k, v] of Object.entries(lumas)) if (v.light && v.dark) {
      check(k, v.light.chat.edge - v.dark.chat.edge >= 25 && v.light.chat.mean > v.dark.chat.mean && v.light.chat.edge >= LIGHT_MIN_LUMA && v.dark.chat.edge < LIGHT_MIN_LUMA,
        `light theme applied: chat mean luma light ${v.light.chat.mean} vs dark ${v.dark.chat.mean}, edge ${v.light.chat.edge} / ${v.dark.chat.edge}`);
    }
    // an older host (keys not in settable): neither group shows
    if (!before) {
      const ctx = await B.newContext({viewport: {width: 390, height: 844}, colorScheme: 'light', locale: 'zh-CN', hasTouch: true});
      const p = await ctx.newPage();
      fake.reset(); fake.setUp(true); fake.st.prefs = {appearance: {language: 'zh', theme: 'light'}};
      await p.goto(fake.newPairing(web.url.replace('127.0.0.1', 'localhost') + '?lang=zh'));
      await p.waitForFunction(() => window.__ajState === 'awaiting-approval'); await fake.approve();
      await p.waitForFunction(() => window.__ajState === 'ready');
      await fake.send({t: 'status', s: 'idle', agent: 'claude', name: 'Agent J'});
      await p.evaluate(() => import('./js/settings.js').then((m) => m.open()));
      await p.waitForTimeout(500);
      const hidden = await p.evaluate(() => [...document.querySelectorAll('#set-off-ai, #set-fb-ai, [data-off-ai].setrow, [data-fb-ai].setrow')].every((n) => n.hidden && !n.getClientRects().length));
      check('older-host', hidden, 'a host without the keys in settable: both groups hidden');
      await ctx.close();
    }
  } finally { await B.close(); }
} finally {
  writeFileSync(`${out}/results.json`, JSON.stringify({before, lumas, results, fails}, null, 2) + '\n');
  await fake.stop?.(); await web.stop?.();
}
if (!before) assert.deepEqual(fails, [], fails.join('\n'));
console.log(before ? 'RECORDED p0390-off-ai (before)' : 'PASS p0390-off-ai');
process.exit(0);
