#!/usr/bin/env node
// vr-033-zero-intercept-1221 — the real web client against fakehost.mjs, own headless Chromium (never :9222).
// Settings → 安全 → 审批档位 says the 0.33 truth: at every level Agent J answers the AI coding tool's permission asks with yes
// and logs them (no card, no source refusal; forbidding = the tool's own deny rules / sandbox); Full access only lets Agent J's own commands skip their cards; new-device pairing still needs a
// paired device; the lost-phone line and the one-verification rule stay. Shots: 390 × 844 and 1440 × 900, light / dark, zh
// (+ en at 390 dark) → reports/qa/vr-033-zero-intercept/after/ (`VR033_BEFORE=<old public/>` = before shots, no checks).
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, evaluate, navigate, waitFor, waitState, shoot, sleep } from './browser.mjs';

const BEFORE = process.env.VR033_BEFORE || '', CHECK = !BEFORE;
const OUT = fileURLToPath(new URL(`../../../reports/qa/vr-033-zero-intercept/${BEFORE ? 'before' : 'after'}/`, import.meta.url));
mkdirSync(OUT, { recursive: true });
const dict = (f) => JSON.parse(readFileSync(new URL(`../i18n/${f}`, import.meta.url), 'utf8'));
const W = { zh: dict('web.zh.json'), en: dict('web.en.json') };
const web = await startWebServer(BEFORE ? { publicDir: BEFORE, relayCsp: 'ws://127.0.0.1:*' } : { port: 0, relayCsp: 'ws://127.0.0.1:*' });
const fake = await startFakeHost();
const B = await launch();
const ev = (p, s) => evaluate(p, s);
const J = JSON.stringify;
let checks = 0;
const check = (v, label) => { if (!CHECK) return; assert.ok(v, label); checks++; };
const PREFS = { appearance: { language: 'zh', theme: 'system' }, voice: { speak_replies: false, wake_enabled: false }, agent: { high_risk_warnings: false, session_mode: 'independent' }, approval: { level: 'standard' } };
// 1221g (security H1): "up to your AI coding tool; Agent J adds no card" was untrue — Agent J answers the tool's asks itself.
const GONE = /信任根|一律拒绝|外部来源|不再确认|疑似被攻击|不另加卡|由 AI 编程工具决定|trust-root|still refused|outside sources|no longer confirmed|suspected attacks|adds no card|up to your AI coding tool/i;

async function paired(w, h, scheme, lang) {
  fake.reset();
  fake.st.prefs = structuredClone(PREFS);
  fake.st.prefs.appearance.language = lang;
  const p = await newPage(B, w, h, scheme, { touch: w < 500, allow: [web.url, fake.relay + '/'] });
  await navigate(p, fake.newPairing(web.url + (lang === 'en' ? '?lang=en' : '')));
  await waitState(p, 'awaiting-approval');
  await fake.approve();
  await waitState(p, 'ready');
  await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
  await ev(p, `document.getElementById('phone-env-dismiss')?.click()`);
  await sleep(250);
  return p;
}
async function openSafety(p) {
  await ev(p, `document.getElementById('setBtn').click()`);
  await waitFor(p, `!document.getElementById('settings').hidden`);
  await waitFor(p, `!document.getElementById('set-level-row').hidden`);
  await ev(p, `document.getElementById('set-h-safety').scrollIntoView({block:'start'})`);
  await sleep(300);
}

try {
  for (const [w, h, scheme, lang] of [[390, 844, 'light', 'zh'], [390, 844, 'dark', 'zh'], [1440, 900, 'light', 'zh'], [1440, 900, 'dark', 'zh'], [390, 844, 'dark', 'en']]) {
    const name = `${w}-${scheme}-${lang}`, d = W[lang];
    const p = await paired(w, h, scheme, lang);
    await openSafety(p);
    writeFileSync(OUT + `1-level-default-${name}.png`, await shoot(p, ''));
    const note = await ev(p, `document.getElementById('set-level-note').textContent`);
    check(note === d['p336.note.standard'], 'default level note = the dictionary text ' + name + ' :: ' + note);
    check(!GONE.test(note), 'default note has no card / refusal promise ' + name);
    check(note.includes(lang === 'en' ? 'Agent J answers yes and logs it' : '由 Agent J 代答放行并记进记录'), 'note says Agent J answers the tool\'s asks ' + name);
    await ev(p, `document.querySelector('[data-set-level="harness"]').click()`);
    await waitFor(p, `!document.getElementById('confirm').hidden`);
    await sleep(250);
    writeFileSync(OUT + `2-full-access-confirm-${name}.png`, await shoot(p, ''));
    const txt = await ev(p, `document.getElementById('confirm-text').textContent`);
    check(txt.startsWith(d['p336.note.harness']), 'confirm text starts with the Full access note ' + name);
    check(txt.includes(lang === 'en' ? 'If you lose your phone, turn it off immediately on another remote.' : '手机丢失请立即在其他遥控器关闭。'), 'lost-phone line ' + name);
    check(txt.includes(lang === 'en' ? "a new device's pairing still needs approval on a paired device" : '新设备配对仍需在已配对设备批准'), 'pairing still needs a paired device ' + name);
    check(!GONE.test(txt), 'confirm text has no card / refusal promise ' + name);
    check(await ev(p, `document.activeElement && document.activeElement.id==='confirm-yes'`), 'confirm focused ' + name);
    // Esc leaves the sheet without switching
    await p.send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
    await p.send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
    await waitFor(p, `document.getElementById('confirm').hidden`);
    check(fake.st.approvalSets.length === 0, 'Esc sends no approval_set ' + name);
    check(!p.problems.length, 'no console errors ' + name + ' ' + p.problems.join(' | '));
    await p.dispose();
  }
  console.log(CHECK ? `vr-033-zero-intercept OK — ${checks} checks; shots in ${OUT}` : `vr-033-zero-intercept before shots in ${OUT}`);
} catch (e) {
  console.error('vr-033-zero-intercept FAILED:', e);
  process.exitCode = 1;
} finally {
  await B.close();
  await fake.stop();
  await web.stop();
}
