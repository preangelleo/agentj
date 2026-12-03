// 0389 (chairman 2026-12-03 「那又不是按钮」): the real 「转发到邮箱」 dialog — real page + local fake host, own headless
// Chromium (never :9222). Only 取消 / 发送 / 完成 are solid; 发给我自己 / 发给别人 / 不带我的提问, the contact rows, the
// 最近 / 最常用 / A–Z chips and 「新增联系人」 stay transparent with a dashed edge (a ticked one turns its edge solid).
// zh × light / dark at 390×844. Shots → $AJ_P0389_SHOTS (default reports/qa/p0389-mail-rows/, PNGs not tracked).
// AJ_P0389_PUBLIC=<dir> serves another public/ (a pre-fix copy) for before shots; with AJ_P0389_EXPECT_FAIL=1 the run
// passes only if the assertions fail (negative control).
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitFor, waitState, evaluate, shoot, sleep } from './browser.mjs';
import { assertActionButtons, assertNonButtonControls } from './non-button-controls.mjs';

const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const OUT = process.env.AJ_P0389_SHOTS || join(ROOT, 'reports/qa/p0389-mail-rows');
const TAG = process.env.AJ_P0389_TAG || 'after';
const EXPECT_FAIL = process.env.AJ_P0389_EXPECT_FAIL === '1';
const $ = (id) => `document.getElementById('${id}')`;
const OWNER = 'owner@acme-studio.cn';
const CONTACTS = [
  { id: 'c1', name: '王小明', letter: 'W', send_count: 239, emails: [{ v: 'xiaoming@acme-studio.cn' }] },
  { id: 'c2', name: 'Acme Studio', letter: 'A', send_count: 127, emails: [{ v: 'hello@acme-studio.cn' }] },
  { id: 'c3', name: 'Founder', letter: 'F', send_count: 12, emails: [{ v: 'founder@acme-studio.cn' }] },
];
const box = (p, sel) => evaluate(p, `(()=>{const r=document.querySelector(${JSON.stringify(sel)}).getBoundingClientRect();return {l:r.left,t:r.top,w:r.width,h:r.height}})()`);
async function tapEl(p, sel) {
  const r = await box(p, sel), x = r.l + r.w / 2, y = r.t + r.h / 2;
  await p.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] });
  await p.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
}

export async function runP0389MailRows() {
  mkdirSync(OUT, { recursive: true });
  const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*', ...(process.env.AJ_P0389_PUBLIC ? { publicDir: process.env.AJ_P0389_PUBLIC } : {}) });
  const fake = await startFakeHost();
  const B = await launch();
  const failures = [];
  const guard = async (label, f) => { try { await f(); } catch (e) { if (!EXPECT_FAIL) throw e; failures.push(`${label}: ${e.message.split('\n')[0]}`); } };
  try {
    for (const theme of ['dark', 'light']) {
      fake.reset();
      fake.st.caps = ['contacts', 'tgfwd'];
      fake.st.tgfwd = true;
      fake.st.onApp = async (c, m, send) => {
        if (!/^(ct_|mail_fwd)/.test(m.t)) return false;
        if (m.t === 'ct_list') await send({ t: 'ct_res', r: m.r, ok: true, contacts: CONTACTS, count: CONTACTS.length, me: [OWNER], mail: { ready: true } });
        else if (m.t === 'mail_fwd') await send({ t: 'mail_fwd_res', r: m.r, ok: true, sent: m.to.length, files: 0 });
        else await send({ t: 'ct_res', r: m.r, ok: true });
        return true;
      };
      const p = await newPage(B, 390, 844, theme, { touch: true, allow: [web.url, fake.relay + '/'] });
      const save = async (name) => writeFileSync(join(OUT, `${TAG}-${name}-390-${theme}.png`), await shoot(p, ''));
      try {
        await navigate(p, fake.newPairing(web.url + '?lang=zh')); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
        await evaluate(p, `${$('phone-env-dismiss')}?.click()`);
        await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'AgentJ' });
        await fake.addTurn({ k: 'phone', dev: 'other', name: 'iPhone', text: '把这周的竞品动态整理成表' }, '## 本周竞品\n| 公司 | 动态 |\n|---|---|\n| A | 2.0 |');
        await waitFor(p, `!${$('mailBtn')}.hidden && !${$('mailBtn')}.disabled`);
        await tapEl(p, '#mailBtn');
        await waitFor(p, `!${$('ctFwd')}.hidden && !${$('ctFwd-send')}.disabled && !!${$('ctFwd-noinput')}`);
        await sleep(400);
        await save('01-forward');
        await guard(`${theme} forward page`, () => assertNonButtonControls(p, '#ctFwd', `${theme} 转发到邮箱`, { min: 3 }));
        // 0390: the dialog's actions are real buttons — Lotion / Noir solid, ≥ 4.5:1, apart from the dialog, ≥ 44 px
        await guard(`${theme} forward actions`, () => assertActionButtons(p, '#ctFwd', `${theme} 取消 / 发送`, ['#ctFwd-cancel', '#ctFwd-send'], { min: 2 }));
        await tapEl(p, '#ctFwd-noinput');
        await waitFor(p, `${$('ctFwd-noinput')}.getAttribute('aria-checked')==='true'`);
        await guard(`${theme} ticked`, () => assertNonButtonControls(p, '#ctFwd', `${theme} 不带我的提问 ticked`, { min: 3 }));

        await tapEl(p, '#ctFwd-other');
        await waitFor(p, `document.querySelectorAll('#ctFwd .ct-list .ct-person').length===${CONTACTS.length}`);
        await sleep(400);
        await save('02-picker');
        await guard(`${theme} picker`, () => assertNonButtonControls(p, '#ctFwd', `${theme} 选择收件人`, { min: CONTACTS.length + 4 }));
        await tapEl(p, '#ctFwd .ct-list .ct-person');
        await waitFor(p, `document.querySelector('#ctFwd .ct-list .ct-person').getAttribute('aria-checked')==='true'`);
        await sleep(250);
        await save('03-picked');
        await guard(`${theme} picked`, () => assertNonButtonControls(p, '#ctFwd', `${theme} 选中一位`, { min: CONTACTS.length + 4 }));
        await guard(`${theme} picked actions`, () => assertActionButtons(p, '#ctFwd', `${theme} 完成`, ['#ctFwd-send'], { min: 1 }));
      } finally { await p.close?.(); }
    }
  } finally { await B.close(); await fake.stop(); await web.stop(); }
  if (EXPECT_FAIL) {
    assert.ok(failures.length, 'negative control: the pre-fix CSS must fail the non-button assertions');
    console.log('NEGATIVE CONTROL OK —', failures.length, 'failing checks, e.g.', failures[0]);
    for (const f of failures) console.log('  expected red:', f);
  }
  console.log(`p0389-mail-rows ${TAG} OK → ${OUT}`);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) await runP0389MailRows();
