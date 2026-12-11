#!/usr/bin/env node
// R-0091 web half in headless Chromium against the fake host (offline, no real host): Settings → 安全 「暂停 Agent」 under
// 紧急停止 (shown only once the host sent hold_state), the plain confirm sheet first (Esc / 取消 send nothing), one signed `hold`
// frame verified like the host does (CONTRACT-0316-pause §2), the paused state in the existing 全部停下 banner slot with
// 「排队 N 件」 and its one 「恢复」 (no sheet), the row reading 「恢复」, the composer still enabled, stop-everything winning the
// banner, a refusal toast. 390 × 844 (light / dark, zh / en) plus 1440 × 900 light; P87 button audit on every state shot.
// P0316_BEFORE=1 shoots the base public/ (git HEAD of P0316_BASE, default HEAD) — the Safety section and the chat without the row.
// P0316_RED=1 runs the assertions against that base page (expected to fail). Shots + results: reports/qa/0316-pause/shots/
// (P0316_OUT overrides).
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitFor, waitState, evaluate, sleep } from './browser.mjs';
import { buttonAuditSource } from '../tools/button-audit.mjs';

const ROOT = new URL('../../../', import.meta.url).pathname;
const before = process.env.P0316_BEFORE === '1';
const out = process.env.P0316_OUT || join(ROOT, 'reports/qa/0316-pause/shots');
mkdirSync(out, { recursive: true });
const results = {};
const ok = (name) => { results[name] = 'pass'; console.log('PASS ' + name); };
const W = { zh: { menu: '暂停 Agent', resume: '恢复', pill: '已暂停', queued: '排队 3 件', title: '暂停 Agent？', fail: '没有生效：', stop: '已全部停下' },
  en: { menu: 'Pause Agent', resume: 'Resume', pill: 'Paused', queued: '3 queued', title: 'Pause the Agent?', fail: "Didn't take effect: ", stop: 'Everything is stopped' } };

let publicDir, tmp;
if (before || process.env.P0316_RED === '1') {   // RED: the base page with every assertion on
  tmp = mkdtempSync(join(process.env.TMPDIR || tmpdir(), 'p0316-hold-before-'));
  execFileSync('sh', ['-c', `git -C "${ROOT}" archive ${process.env.P0316_BASE || 'HEAD'} web/public | tar -x -C "${tmp}"`]);
  publicDir = join(tmp, 'web/public');
}
const web = await startWebServer(publicDir ? { publicDir } : {}), fake = await startFakeHost(), B = await launch();
const frames = [];
let answer = { ok: true };
fake.st.onApp = async (c, m, send) => {
  if (m.t !== 'hold') return false;
  frames.push({ on: m.on, sig: await fake.verifyControl(c, 'hold', m, { on: m.on }), keys: Object.keys(m).sort().join(',') });
  await send({ t: 'ctl_res', r: m.r, action: 'hold', ...answer });
  return true;
};
/** Scroll the first selector into view, clip the union of the selectors (viewport-clamped). */
async function shot(p, sels, file) {
  const clip = await evaluate(p, `(()=>{const els=${JSON.stringify(sels)}.map(s=>document.querySelector(s)).filter(e=>e&&e.getClientRects().length);if(!els.length)return null;
    els[0].scrollIntoView({block:'center'});const rs=els.map(e=>e.getBoundingClientRect());const pad=12;
    const x=Math.max(0,Math.min(...rs.map(r=>r.left))-pad),y=Math.max(0,Math.min(...rs.map(r=>r.top))-pad);
    const r=Math.min(innerWidth,Math.max(...rs.map(r=>r.right))+pad),b=Math.min(innerHeight,Math.max(...rs.map(r=>r.bottom))+pad);
    return {x,y,width:r-x,height:b-y,scale:1}})()`);
  assert.ok(clip, 'nothing to shoot: ' + sels.join(', '));
  await sleep(150);
  const { data } = await p.send('Page.captureScreenshot', { format: 'png', clip });
  writeFileSync(join(out, file), Buffer.from(data, 'base64'));
}
async function full(p, file) { await sleep(150); const { data } = await p.send('Page.captureScreenshot', { format: 'png' }); writeFileSync(join(out, file), Buffer.from(data, 'base64')); }
const openSettings = async (p) => { await evaluate(p, `document.getElementById('setBtn').click()`); await waitFor(p, `!document.getElementById('settings').hidden`); await sleep(250); };
const closeSettings = async (p) => { await evaluate(p, `import('./js/settings.js').then(m=>m.close())`); await waitFor(p, `document.getElementById('settings').hidden`); await sleep(250); };
const audit = async (p, tag) => { const a = await evaluate(p, buttonAuditSource); assert.deepEqual(a, [], 'button audit ' + tag + ' ' + JSON.stringify(a)); };
const row = (p) => evaluate(p, `(()=>{const r=document.getElementById('set-hold-row'),b=document.getElementById('set-hold'),n=document.getElementById('set-hold-note'),e=document.getElementById('set-estop');
  if(!r)return {exists:false};const rb=b.getBoundingClientRect(),re=e.getBoundingClientRect(),cs=getComputedStyle(b),ce=getComputedStyle(e);
  return {exists:true,shown:!r.hidden&&r.getClientRects().length>0,label:b.textContent,note:n.hidden?null:n.textContent,afterStop:r.previousElementSibling.contains(e),
    h:Math.round(rb.height),w:Math.round(rb.width),stopW:Math.round(re.width),cls:b.className,font:cs.font===ce.font,radius:cs.borderRadius===ce.borderRadius,bg:cs.backgroundColor===ce.backgroundColor,color:cs.color===ce.color}})()`);
const banner = (p) => evaluate(p, `(()=>{const b=document.getElementById('estop-banner');return {shown:!b.hidden&&b.getClientRects().length>0,text:b.innerText.replace(/\\s+/g,' ').trim(),
  btn:document.getElementById('resume').textContent,inSlot:!!b.closest('#reply-notices'),input:!document.getElementById('input').disabled,ph:document.getElementById('input').placeholder}})()`);
let p;
try {
  for (const lang of ['zh', 'en']) for (const [w, h] of [[390, 844], [1440, 900]]) for (const scheme of ['light', 'dark']) {
    if (w === 1440 && scheme === 'dark') continue;
    const tag = `${lang}-${w}-${scheme}`, x = W[lang], ph = before ? 'before' : 'after';
    fake.reset(); frames.length = 0; answer = { ok: true };
    fake.st.prefs = { appearance: { language: lang, theme: scheme }, voice: { speak_replies: false, wake_enabled: false } };
    p = await newPage(B, w, h, scheme, { touch: w === 390, allow: [web.url, fake.relay + '/'] });
    await navigate(p, fake.newPairing(web.url + '?lang=' + lang));
    await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
    await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
    await evaluate(p, `(async()=>{for(const id of ['phone-env-dismiss','a2hs-ok','confirm-no']){const b=document.getElementById(id);if(b?.offsetParent)b.click()}document.documentElement.dataset.theme='${scheme}';
      const s=document.createElement('style');s.textContent='*,*::before,*::after{animation:none!important;transition:none!important;caret-color:transparent!important}';document.head.append(s);await document.fonts.ready})()`);
    const dev = await evaluate(p, `import('./js/api.js').then(m=>m.myDeviceId())`);
    await fake.addTurn({ k: 'phone', dev, text: lang === 'zh' ? '整理今天的待办' : "Sort out today's to-dos" }, lang === 'zh' ? '好的，待办已经按优先级排好。' : "Done — today's to-dos are sorted by priority.");
    await waitFor(p, `document.getElementById('pg').textContent==='1 / 1'`);

    // an older host (never sends hold_state): no row
    await openSettings(p);
    const old = await row(p);
    if (!before) assert.notEqual(old.shown, true, 'no hold_state yet → no row');
    await shot(p, ['#set-s-safety .setg', '.setrow:has(> #set-estop)', '#set-hold-row', '#set-level-row'], `a-settings-oldhost-${tag}-${ph}.png`);
    await closeSettings(p);
    if (before) { ok('before:' + tag); await p.dispose(); p = null; continue; }

    // (a) the host speaks: 「暂停 Agent」 under 紧急停止, the stop button's own spec
    await fake.send({ t: 'hold_state', on: false, at: 1, by: '', queued: 0 });
    await openSettings(p);
    const a = await row(p);
    assert.deepEqual([a.shown, a.label, a.note, a.afterStop, a.cls], [true, x.menu, null, true, 'aj-action']);
    assert.ok(a.h >= 44, 'touch target ' + a.h); assert.equal(a.w, a.stopW, 'same width as 紧急停止');
    assert.ok(a.font && a.radius && a.bg && a.color, 'same button spec as 紧急停止');
    await audit(p, 'a ' + tag);
    await shot(p, ['#set-s-safety .setg', '.setrow:has(> #set-estop)', '#set-hold-row'], `a-settings-pause-${tag}-after.png`);
    ok('a:' + tag);

    // (b) the confirm sheet: Esc and 取消 send nothing, 确认 sends one signed hold {on:true}
    await evaluate(p, `document.getElementById('set-hold').click(),true`);
    await waitFor(p, `!document.getElementById('confirm').hidden`);
    const sheet = await evaluate(p, `({title:document.getElementById('confirm-title').textContent,yes:document.getElementById('confirm-yes').textContent,text:document.getElementById('confirm-text').textContent})`);
    assert.equal(sheet.title, x.title); assert.equal(sheet.yes, x.menu);
    assert.ok(lang === 'zh' ? /你自己的消息照常交给 Agent/.test(sheet.text) : /Your own messages still reach the Agent/.test(sheet.text));
    await audit(p, 'b ' + tag);
    await full(p, `b-confirm-${tag}-after.png`);
    await p.send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
    await p.send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
    await waitFor(p, `document.getElementById('confirm').hidden`);
    await evaluate(p, `document.getElementById('set-hold').click(),true`);
    await waitFor(p, `!document.getElementById('confirm').hidden`);
    await evaluate(p, `document.getElementById('confirm-no').click(),true`);
    await waitFor(p, `document.getElementById('confirm').hidden`);
    await sleep(300);
    assert.equal(frames.length, 0, 'Esc / 取消 send nothing');
    await evaluate(p, `document.getElementById('set-hold').click(),true`);
    await waitFor(p, `!document.getElementById('confirm').hidden`);
    await evaluate(p, `document.getElementById('confirm-yes').click(),true`);
    await waitFor(p, `document.getElementById('confirm').hidden`);
    for (let i = 0; i < 40 && !frames.length; i++) await sleep(100);
    assert.deepEqual(frames, [{ on: true, sig: true, keys: 'n,on,r,sig,t,ts' }], 'one signed hold frame, contract shape');
    ok('b:' + tag);

    // (c) paused: the host says so → row reads 恢复, the 全部停下 banner slot says 已暂停 · 排队 3 件, composer enabled
    await fake.send({ t: 'hold_state', on: true, at: 2, by: 'iPhone', queued: 3 });
    await waitFor(p, `document.getElementById('set-hold').textContent===${JSON.stringify(x.resume)}`);
    const c = await row(p);
    assert.equal(c.label, x.resume); assert.ok(c.note.startsWith(x.pill) && c.note.endsWith(x.queued), c.note);
    await audit(p, 'c-settings ' + tag);
    await shot(p, ['#set-s-safety .setg', '.setrow:has(> #set-estop)', '#set-hold-row'], `c-settings-resume-${tag}-after.png`);
    await closeSettings(p);
    const bn = await banner(p);
    assert.equal(bn.shown, true); assert.ok(bn.text.startsWith(x.pill), bn.text); assert.ok(bn.text.includes(x.queued), bn.text);
    assert.ok(!bn.text.includes(x.stop), 'not the stop wording'); assert.equal(bn.btn, x.resume);
    assert.equal(bn.inSlot, true, 'the existing reply notice slot'); assert.equal(bn.input, true, 'composer stays enabled');
    assert.ok(!/停下|stopped/i.test(bn.ph), 'composer placeholder is not the stopped one: ' + bn.ph);
    assert.equal(await evaluate(p, `document.documentElement.scrollWidth>innerWidth+1`), false, 'no sideways overflow');
    await audit(p, 'c-chat ' + tag);
    await full(p, `c-chat-paused-${tag}-after.png`);
    ok('c:' + tag);

    // stop everything wins the banner, lifting it shows the pause again
    await fake.send({ t: 'estop_state', on: true, by: 'terminal' });
    await waitFor(p, `document.getElementById('estop-banner').innerText.includes(${JSON.stringify(x.stop)})`);
    await fake.send({ t: 'estop_state', on: false });
    await waitFor(p, `document.getElementById('estop-banner').innerText.startsWith(${JSON.stringify(x.pill)})`);

    // the banner's 恢复: one tap, no sheet, signed hold {on:false}; a refusal says why
    answer = { ok: false, why: 'stale' };
    await evaluate(p, `document.getElementById('resume').click(),true`);
    for (let i = 0; i < 40 && frames.length < 2; i++) await sleep(100);
    assert.equal(await evaluate(p, `document.getElementById('confirm').hidden`), true, 'resume asks nothing');
    assert.deepEqual(frames[1], { on: false, sig: true, keys: 'n,on,r,sig,t,ts' });
    await waitFor(p, `[...document.querySelectorAll('.nt-body')].some(n=>n.textContent.startsWith(${JSON.stringify(x.fail)}))`, 4000);
    answer = { ok: true };
    await evaluate(p, `import('./js/ui.js').then(m=>m.toastOff())`);
    await evaluate(p, `document.getElementById('resume').click(),true`);
    for (let i = 0; i < 40 && frames.length < 3; i++) await sleep(100);
    assert.deepEqual(frames[2], { on: false, sig: true, keys: 'n,on,r,sig,t,ts' });
    await fake.send({ t: 'hold_state', on: false, at: 3, by: 'iPhone', queued: 0 });
    await waitFor(p, `document.getElementById('estop-banner').hidden`);
    await openSettings(p);
    assert.equal((await row(p)).label, x.menu);
    await closeSettings(p);
    ok('resume:' + tag);
    assert.deepEqual(p.problems, []); assert.deepEqual(p.offsite, []);
    await p.dispose(); p = null;
  }
} finally {
  if (p) await p.dispose(); await B.close(); await fake.stop(); await web.stop();
  if (tmp) rmSync(tmp, { recursive: true, force: true });
}
writeFileSync(join(out, before ? 'results-before.json' : 'results.json'), JSON.stringify(results, null, 2) + '\n');
console.log(`p0316-hold web: ${Object.keys(results).length} checks passed`);
