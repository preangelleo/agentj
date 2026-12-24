// vr-cloud-quota-owner-1224 · the real page in Chromium against the fake host, phone width, zh + en: the usage dialog and the
// account list when the main chat runs on another account than new tasks use, when the main chat's account is not known, and
// when the kept number's week has reset. Screenshots (2x) → $SHOTS. Run by hand: CHROMIUM=… node test/vr_quota_owner_1224.mjs
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitState, waitFor, evaluate, shoot, sleep } from './browser.mjs';

const out = process.env.SHOTS || 'reports/qa/vr-cloud-quota-owner-1224';
mkdirSync(out, { recursive: true });
const NOW = Math.floor(Date.now() / 1000), DAY = 86400;
const L = {
  zh: { main: '主号', b1: '备用1', b2: '备用2', split: '主会话在用「主号」，新任务会用「备用1」', unknown: '主会话不知道是哪个账号，新任务会用「备用1」；这是「备用1」的读数',
    chips: ['主会话在用', '新任务用', ''], last: '上次读到', wait: '已重置，等新读数', none: '主会话不知道是哪个账号' },
  en: { main: 'Main', b1: 'Backup 1', b2: 'Backup 2', split: 'Main chat uses “Main”; new tasks use “Backup 1”', unknown: "The main chat's account is not known; new tasks use “Backup 1”. This number is from “Backup 1”",
    chips: ['Main chat', 'New tasks', ''], last: 'Last read', wait: 'Reset since; waiting for a new reading', none: "The main chat's account is not known" },
};
const web = await startWebServer(), fake = await startFakeHost(), B = await launch();
let n = 0;
try {
  for (const lang of ['zh', 'en']) {
    const s = L[lang];
    const item = (id, name, method, quota) => ({ id, name, method, added: NOW - 9 * DAY, quota: { window: 'week', ...quota } });
    const accounts = (main) => ({ claude: { active: 'b1b1b1b1', main, items: [
      item('a0a0a0a0', s.main, 'login', { pct: 61, at: NOW - 60, ...(main ? {} : { old: true }) }),
      item('b1b1b1b1', s.b1, 'token', { pct: 21, at: NOW - 3000, old: true }),
      item('b2b2b2b2', s.b2, 'token', { pct: 93, at: NOW - 6 * DAY, old: true, passed: true })] }, codex: { active: null, items: [] }, conflict: [] });
    let view = accounts('a0a0a0a0');
    fake.reset(); fake.setUp(true);
    fake.st.onApp = async (c, m, send) => {
      if (String(m.t).startsWith('acct_')) { await send({ t: 'acct_res', r: m.r, ok: true, view }); return true; }
      if (String(m.t).startsWith('auth_')) { await send({ t: 'auth_res', r: m.r, ok: true, view: { dot: false, flow: null, harnesses: [] } }); return true; }
      return false;
    };
    const p = await newPage(B, 390, 844, 'light', { touch: true, allow: [web.url, fake.relay + '/'] });
    await p.send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
    const save = async (name) => { await sleep(300); writeFileSync(resolve(out, `${lang}-${name}.png`), await shoot(p, '')); n++; };
    const usage = async (week, name, words, { bar } = {}) => {
      await fake.send({ t: 'meter', model: 'claude-synthetic', ctx: { pct: 34 }, h5: { pct: 33, reset: NOW + 9000, at: NOW - 60 }, week, source_at: NOW - 60 });
      await sleep(300);
      assert.ok((await evaluate(p, `document.getElementById('mWeek').getAttribute('aria-label')`)).includes(words[0]), name);
      if (bar) assert.match(await evaluate(p, `document.querySelector('#mWeek .lab').textContent`), bar);
      await evaluate(p, `document.getElementById('mWeek').click()`);
      await waitFor(p, `!document.getElementById('usageDlg').hidden`);
      const text = await evaluate(p, `document.getElementById('usageList').textContent`);
      for (const w of words) assert.ok(text.includes(w), `${name}: ${w} — ${text}`);
      assert.ok(await evaluate(p, `document.getElementById('usageList').scrollWidth<=document.getElementById('usageList').clientWidth+1`), 'no sideways overflow');
      await save(name);
      await evaluate(p, `document.getElementById('usageDlg').querySelector('button').click()`);
      await waitFor(p, `document.getElementById('usageDlg').hidden`);
    };
    const list = async (chips, name) => {
      await evaluate(p, `import('./js/accounts.js').then(m=>m.load())`);
      await sleep(400);
      const rows = await evaluate(p, `[...document.querySelectorAll('#acct-list .acctrow')].map(r=>({chips:[...r.querySelectorAll('.acctcur')].map(x=>x.textContent).join(),meta:[...r.querySelectorAll('.acctmeta')].map(x=>x.textContent).join('|')}))`);
      assert.deepEqual(rows.map((r) => r.chips), chips);
      assert.ok(rows[1].meta.includes(s.last) && rows[2].meta.includes(s.last) && rows[2].meta.includes(s.wait), JSON.stringify(rows));
      assert.equal(await evaluate(p, `(()=>{const e=document.getElementById('set-accts');return e.scrollWidth>e.clientWidth+1})()`), false);
      await evaluate(p, `document.querySelector('#acct-list .acctrow').scrollIntoView({block:'start'})`);
      await save(name);
      return rows;
    };
    try {
      await navigate(p, fake.newPairing(web.url + '?lang=' + lang)); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
      await evaluate(p, `document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click()`);
      await usage({ pct: 61, reset: NOW + 1.1 * DAY, at: NOW - 60, account: s.main, session: s.main, tasks: s.b1 }, 'usage-split', [s.split]);
      await usage({ pct: 21, reset: NOW + 5.2 * DAY, at: NOW - 60, account: s.b1, session: '', tasks: s.b1 }, 'usage-unknown', [s.unknown]);
      await usage({ pct: 93, reset: NOW - DAY, at: NOW - 6 * DAY, stale: true, passed: true }, 'usage-reset', [s.wait, s.last], { bar: lang === 'zh' ? /已重置$/ : /reset$/ });
      await evaluate(p, `document.getElementById('setBtn').click()`); await waitFor(p, `!document.getElementById('settings').hidden`);
      await evaluate(p, `document.getElementById('set-accts-nav').click()`);
      await waitFor(p, `document.querySelectorAll('#acct-list .acctrow').length===3`);
      await list(s.chips, 'accounts-split');
      view = accounts('');
      assert.ok((await list(['', s.chips[1], ''], 'accounts-unknown'))[1].meta.includes(s.none));
      assert.deepEqual(p.problems.filter((x) => !/favicon/.test(x)), [], 'console');
    } finally { await p.dispose(); }
  }
} finally { await B.close(); await fake.stop(); await web.stop(); }
console.log(`vr-1224: ${n} screenshots → ${out}`);
