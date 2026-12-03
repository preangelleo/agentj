// 0389 items 2 + 3 (chairman 12-02): Settings locators and in-place Settings over the chat — the real paired page in
// Playwright WebKit (iPhone UA at 390, Mac Safari at 1440) against fakehost.mjs.
//   R  every registered locator's selector matches exactly one element of the live page (after its page is shown)
//   L  the Agent's [label](settings:loc) links become buttons; a section link opens Settings there (side list marked)
//   I  a row / switch link shows that very row over the chat (#settings[data-inline]): only it is visible; toggling it
//      there is the full page's state (same element, same data); 「打开全部设置」 → the full page at the row, highlighted;
//      Esc closes; /stop-all's 「去设置」 shows the emergency-stop button in place
//   AJ_PLAYWRIGHT_MODULE=…/playwright node web/test/settings-locate-0389-webkit.mjs   (SETLOC0389_OUT=<dir>)
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {mkdirSync, writeFileSync} from 'node:fs';
import {join} from 'node:path';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import { guardPlaywright } from './owner-shot-guard.mjs';
import { LOCATORS } from '../public/js/setloc-registry.js';

const pw = guardPlaywright(createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE || '/tmp/aj-webmcp-playwright/node_modules/playwright'));
const out = process.env.SETLOC0389_OUT || 'reports/qa/settings-locate-0389';
mkdirSync(out, {recursive: true});
const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Mobile/15E148 Safari/604.1';
const MAC = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Safari/605.1.15';
const only = process.env.SETLOC0389_ONLY ? new RegExp(process.env.SETLOC0389_ONLY) : null;
const web = await startWebServer({port: 0, relayCsp: 'ws://127.0.0.1:*'}), fake = await startFakeHost();
const B = await pw.webkit.launch();
const rows = [], shots = [];
const stubs = () => {   // headless WPE: no audio sink, no MediaRecorder (not under test)
  window.Audio = undefined;
  window.AudioContext = window.webkitAudioContext = class { resume() { return Promise.resolve(); } close() { return Promise.resolve(); } createMediaStreamSource() { throw Error('x'); } };
};
const REPLY = '可以直接在这里改，不用进设置页：\n\n- [「变绿」提示音](settings:cue-idle)\n- [Face ID](settings:pk-row)\n- [朗读服务商密钥](settings:tts-keys)\n- [安全设置](settings:s-safety)\n- [不存在的一项](settings:no-such-thing)';

async function ctxFor(width, scheme) {
  const ctx = await B.newContext({viewport: {width, height: 844}, colorScheme: scheme, isMobile: width === 390, hasTouch: width === 390, userAgent: width === 390 ? IPHONE : MAC, deviceScaleFactor: width === 390 ? 2 : 1, locale: 'zh-CN'});
  await ctx.addInitScript(stubs);
  const p = await ctx.newPage(), errors = [];
  p.on('pageerror', (e) => errors.push(e.message));
  fake.reset(); fake.setUp(true); fake.st.prefs = {appearance: {language: 'zh', theme: scheme}};
  await p.goto(fake.newPairing(web.url.replace('127.0.0.1', 'localhost') + '?lang=zh'));
  await p.waitForFunction(() => window.__ajState === 'awaiting-approval'); await fake.approve();
  await p.waitForFunction(() => window.__ajState === 'ready');
  await fake.send({t: 'status', s: 'idle', agent: 'claude', name: 'Agent J'});
  await p.evaluate(() => { document.getElementById('phone-env-dismiss')?.click(); document.getElementById('a2hs-ok')?.click(); });
  await p.waitForTimeout(300);
  return {ctx, p, errors};
}
const shot = async (p, name) => { await p.waitForTimeout(500); const f = join(out, name + '.png'); await p.screenshot({path: f}); shots.push(f); };
let curPage = null;
const check = async (tag, name, fn) => {
  if (only && !only.test(tag + ' ' + name)) return;
  try { await fn(); rows.push({tag, name, pass: true}); console.log('PASS', tag, name); }
  catch (e) { rows.push({tag, name, pass: false, error: String(e.message).split('\n')[0]}); console.log('FAIL', tag, name, String(e.message).split('\n')[0]);
    if (curPage) await curPage.evaluate(() => { for (let i = 0; i < 3 && !document.getElementById('settings').hidden; i++) document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true})); }).catch(() => {}); }
};
const inlineState = (p) => p.evaluate(() => {
  const s = document.getElementById('settings'), vis = (n) => n.getClientRects().length > 0;
  const shownRows = [...s.querySelectorAll('.setrow, .setnav, .setid')].filter(vis).filter(r => !r.parentElement.closest('.setrow'));   // a row inside a row is part of it
  return {open: !s.hidden, inline: s.dataset.inline === '1', rows: shownRows.length, rowText: shownRows.map(r => r.textContent.trim().slice(0, 30)),
    acts: vis(document.getElementById('set-inline-acts')), cards: [...s.querySelectorAll('.setcard')].filter(vis).length};
});
const closeSettings = async (p) => { await p.keyboard.press('Escape'); await p.waitForFunction(() => document.getElementById('settings').hidden); };

try {
  // R: the live page resolves every locator to exactly one element (390, after each page is shown)
  {
    const {ctx, p, errors} = await ctxFor(390, 'dark');
    await check('390-dark', `R every registered locator (${Object.keys(LOCATORS).length}) matches exactly one live element`, async () => {
      const bad = await p.evaluate(async (L) => {
        const out = [];
        for (const [loc, e] of Object.entries(L)) {
          const n = document.querySelectorAll(e.sel).length;
          if (n !== 1) out.push(`${loc}: ${n}`);
        }
        return out;
      }, LOCATORS);
      assert.deepEqual(bad, [], bad.join(' ; '));
    });
    assert.deepEqual(errors, []);
    await ctx.close();
  }
  for (const width of [390, 1440]) for (const scheme of ['light', 'dark']) {
    const tag = `${width}-${scheme}`;
    const {ctx, p, errors} = await ctxFor(width, scheme); curPage = p;
    await check(tag, 'L the Agent reply\'s settings: links are buttons; an unknown locator stays words', async () => {
      await fake.say(REPLY, 'agent');
      await p.waitForFunction(() => document.querySelectorAll('#words button[data-loc]').length === 4, null, {timeout: 8000})
        .catch(async (e) => { throw Error(e.message.split('\n')[0] + ' words=' + JSON.stringify(await p.evaluate(() => ({w: document.getElementById('words')?.innerHTML.slice(0, 600), n: document.querySelectorAll('[data-loc]').length})))); });
      const t = await p.evaluate(() => [...document.querySelectorAll('#words button[data-loc]')].map(b => b.dataset.loc + '|' + b.textContent));
      assert.deepEqual(t, ['cue-idle|「变绿」提示音', 'pk-row|Face ID', 'tts-keys|朗读服务商密钥', 's-safety|安全设置']);
      assert.match(await p.evaluate(() => document.getElementById('words').textContent), /不存在的一项/);
      await shot(p, `item2-${tag}-reply-links`);
    });
    await check(tag, 'L a section link opens Settings at 安全 (the side list marks it on wide screens)', async () => {
      await p.locator('#words button[data-loc="s-safety"]').click();
      await p.waitForFunction(() => !document.getElementById('settings').hidden && document.getElementById('settings').dataset.inline !== '1');
      await p.waitForTimeout(700);
      const g = await p.evaluate(() => { const s = document.getElementById('set-s-safety').getBoundingClientRect(), h = document.querySelector('#settings .sethead').getBoundingClientRect(); return {top: s.top - h.bottom, cur: document.querySelector('[data-set-jump="set-s-safety"]')?.getAttribute('aria-current')}; });
      assert.ok(g.top >= -40 && g.top < 120, 'section right under the header: ' + JSON.stringify(g));
      if (width === 1440) assert.equal(g.cur, 'true');
      await shot(p, `item2-${tag}-section-located`);
      await closeSettings(p);
    });
    await check(tag, 'I a switch link shows that one row over the chat; toggling it there is the full page\'s state', async () => {
      const before = await p.evaluate(() => document.getElementById('set-cue-idle').getAttribute('aria-checked'));
      await p.locator('#words button[data-loc="cue-idle"]').click();
      await p.waitForFunction(() => document.getElementById('settings').dataset.inline === '1');
      const s = await inlineState(p);
      assert.equal(s.rows, 1, JSON.stringify(s)); assert.equal(s.cards, 1); assert.ok(s.acts);
      assert.equal(await p.evaluate(() => document.activeElement?.id), 'set-cue-idle', 'the switch has the focus');
      await shot(p, `item3-${tag}-inline-switch`);
      // REVIEW-0388-round2-ui: both pop-up buttons are solid (same fill as 「完成」, not the card's), with a gap between them
      const acts = await p.evaluate(() => { const card = getComputedStyle(document.querySelector('#settings .setbox')).backgroundColor;
        const [a, d] = ['set-inline-all', 'set-inline-done'].map(id => document.getElementById(id));
        const sa = getComputedStyle(a), sd = getComputedStyle(d);
        return { card, all: sa.backgroundColor + '|' + sa.color, done: sd.backgroundColor + '|' + sd.color, gap: d.getBoundingClientRect().left - a.getBoundingClientRect().right }; });
      assert.equal(acts.all, acts.done, JSON.stringify(acts)); assert.notEqual(acts.all.split('|')[0], acts.card, JSON.stringify(acts));
      assert.ok(acts.gap >= 8, JSON.stringify(acts));
      await p.locator('#set-cue-idle').click();
      const after = await p.evaluate(() => document.getElementById('set-cue-idle').getAttribute('aria-checked'));
      assert.notEqual(after, before, 'the switch did not change');
      assert.equal(await p.evaluate(() => (localStorage.getItem(Object.keys(localStorage).find(k => k.startsWith('aj.cueOff')) || '') || '').includes('idle')), after === 'false');
      await shot(p, `item3-${tag}-inline-switch-toggled`);
      await p.locator('#set-inline-all').click();
      await p.waitForFunction(() => document.getElementById('settings').dataset.inline !== '1');
      const full = await inlineState(p);
      assert.ok(full.rows > 10, 'the full page is back: ' + full.rows);
      assert.equal(await p.evaluate(() => document.getElementById('set-cue-idle').getAttribute('aria-checked')), after, 'same state on the full page');
      assert.ok(await p.evaluate(() => !!document.querySelector('#set-main .set-found')), 'the row is highlighted');
      await p.waitForTimeout(150);
      await shot(p, `item2-${tag}-row-located`);
      await p.locator('#set-cue-idle').click();   // put it back
      await closeSettings(p);
    });
    await check(tag, 'I a sub-page row (朗读 → 服务商密钥) in place; Esc closes the popup and the chat is back', async () => {
      await p.locator('#words button[data-loc="tts-keys"]').click();
      const r = await p.waitForFunction(() => { const s = document.getElementById('settings'); return s.dataset.inline === '1' || /没有这一项/.test(document.querySelector('#settings [role="status"]:not([hidden])')?.textContent || '') ? (s.dataset.inline === '1' ? 'inline' : 'missing') : false; }, null, {timeout: 4000}).then(h => h.jsonValue());
      if (r === 'inline') { const s = await inlineState(p); assert.equal(s.rows, 1, JSON.stringify(s)); await shot(p, `item3-${tag}-inline-subpage`); }
      else rows.push({tag, name: 'tts-keys row hidden on this fake host → 「没有这一项」', pass: true, note: 'missing'});
      await closeSettings(p);
      assert.equal(await p.evaluate(() => document.body.dataset.view), 'chat');
    });
    await check(tag, 'I /stop-all → 「去设置」 → the emergency-stop button in place', async () => {
      await p.locator('#input').fill('/stop-all'); await p.locator('#input').press('Enter');
      await p.waitForFunction(() => /紧急停止/.test(document.getElementById('toast')?.textContent || '') && document.querySelector('#toast button.undo'));
      await shot(p, `item2-${tag}-stopall-notice`);
      await p.locator('#toast button.undo', {hasText: '去设置'}).click();
      await p.waitForFunction(() => document.getElementById('settings').dataset.inline === '1');
      const s = await inlineState(p);
      assert.equal(s.rows, 1); assert.match(s.rowText[0], /紧急停止/);
      await shot(p, `item3-${tag}-inline-estop`);
      await closeSettings(p);
    });
    assert.deepEqual(errors, []);
    await ctx.close();
  }
} finally {
  writeFileSync(join(out, 'result.json'), JSON.stringify({engine: 'WebKit ' + B.version(), physical: false, rows, shots}, null, 2));
  await B.close(); await fake.stop(); await web.stop();
}
const bad = rows.filter(r => !r.pass);
console.log(`${bad.length ? 'FAIL' : 'PASS'} settings-locate-0389 WebKit ${rows.length - bad.length}/${rows.length}`);
if (bad.length) process.exit(1);
