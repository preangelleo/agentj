// P551 static half (web-unit). Browser behaviour: test/p551.mjs (gate p551-phone).
//  #316 #318 confirmation cards are ONE tier above every other layer and the first layer Esc reaches;
//  #320 the 4th approval level (P556: 「全放行」) in the same picker, always behind Face ID on the host;
//  #318 ③ unbinding ANOTHER remote / WeChat asks Face ID (passkey_required → the same signed object + fa; no_passkey said plainly).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync as rawContractRead } from 'node:fs';
import {resolveDefaults} from '../tools/css-defaults.mjs';
// #577: preserve this legacy contract's exact appearance/markup assertions; ownership is audited separately.
const readFileSync = (...args) => { const value=rawContractRead(...args), path=String(args[0]); if(typeof value!=='string') return value; return path.endsWith('.css') ? resolveDefaults(value) : path.endsWith('.html') ? value.replace(/ data-aj-(?:owner|action-context)="[^"]+"/g,'') : value; };

const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');
const css = Object.fromEntries(['app.css', 'menu.css', 'five-pages.css', 'terminal.css', 'cards.css', 'controls.css'].map((f) => [f, read('../public/' + f)]));
const js = (f) => read('../public/js/' + f);
const app = read('../public/app.js'), html = read('../public/index.html');
const zh = JSON.parse(read('../i18n/web.zh.json')), en = JSON.parse(read('../i18n/web.en.json'));
const rules = (s) => [...s.replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/([^{}]+)\{([^{}]*)\}/g)].map((m) => ({ sel: m[1].trim().replace(/\s+/g, ' '), body: m[2] }));

test('confirmation cards use the one tier, never an ad-hoc number', () => {
  const tier = rules(css['app.css']).filter((r) => /z-index:\s*calc\(var\(--z-confirm\)/.test(r.body)).map((r) => r.sel).join(' | ');
  for (const sel of ['.ajconfirm', '.ajmodal.elev', '.ajmodal.lqr', '.ajmodal.sout', '.auth-approval.scrim', '.auth-approval.sheet', '.scrim.ontop-float', '.sheet.ontop-float']) {
    assert.ok(tier.split(' | ').some((s) => s.split(',').map((x) => x.trim()).includes(sel)), `${sel} on --z-confirm (have: ${tier})`);
  }
  assert.match(css['app.css'], /:root\{--z-confirm:150;--z-notice-top:250;--z-chrome:300\}/);
  assert.match(css['app.css'], /body\[data-ontop="1"\] :is\(#toast,#notice-fifo\[data-aj-owner="aj-notice"\]\)\{z-index:var\(--z-notice-top\)!important\}/);
});

test('no other layer reaches the confirmation tier (150)', () => {
  const ALLOWED = new Set(['#iosdiag']);            // the on-device layout diagnostic (opt-in, never in normal use)
  for (const [f, s] of Object.entries(css)) {
    for (const r of rules(s)) {
      const z = /z-index:\s*(-?\d+)/.exec(r.body);
      if (z && Number(z[1]) >= 150) assert.ok(ALLOWED.has(r.sel), `${f}: ${r.sel} z-index ${z[1]} is at/above the confirmation tier`);
    }
  }
});

test('Esc / Back reach a card first: TOP_RANK on every card layer', () => {
  assert.match(js('layers.js'), /export const TOP_RANK=1000;/);
  assert.match(app, /layer\('confirm', closeConfirm, 'setBtn', TOP_RANK\)/);
  assert.match(js('relay.js'), /registerLayer\(\{element:\(\)=>el\('sheet'\),open:\(\)=>document\.body\.dataset\.sheet==='1',close:foldApprovalSheet,fallback:\(\)=>el\('pendTag'\),rank:TOP_RANK\}\)/);
  const fold = js('relay.js').match(/function foldApprovalSheet\(\) \{[\s\S]*?\n\}/)?.[0];
  assert.ok(fold && !/C\.api|approvalReview|apprPost/.test(fold), 'IUrh: Esc only folds the card, it never closes the request');
  for (const f of ['elevate.js', 'logincard.js', 'secretout.js']) assert.match(js(f), /registerLayer\(\{ element: \(\) => root, open: \(\) => !!root && !root\.hidden, rank: TOP_RANK,/, f);
  assert.match(js('auth-overlay.js'), /rank:TOP_RANK\}\)/);
  assert.match(js('mail-servers.js'), /rank: TOP_RANK,/);
});

test('ontop.js: started right after layers.js, moves the card above a modal dialog, restores focus', () => {
  const o = js('ontop.js');
  assert.match(app, /initLayers\(\{onEscape:relay\.resetEscape\}\);\n  initOntop\(\);/);
  assert.match(o, /const SURFACES = '#confirm, \.ajmodal\.elev, \.ajmodal\.lqr, \.ajmodal\.sout, \.ajmodal\.pkp';/);   // P561: + 「另一台批准」
  assert.match(o, /d\.matches\(':modal'\)/);
  assert.match(o, /focusDraft\(prev, \{ preventScroll: true \}\)/);           // the composer: never pops the keyboard on touch
  assert.match(js('relay.js'), /el\("sheet"\)\.dataset\.card = shows;/);
  assert.match(js('relay.js'), /\(dialogOpen\(\) && topCard\(\) !== el\("sheet"\)\)/);   // ⌘↩ works for the card in front
});

test('「全放行」: the 3rd button of the same picker (P552: merged; P556: renamed 全放行), a red confirm, no_passkey in plain words', () => {
  const s = js('settings.js');
  assert.match(s, /const LEVELS = \['safe', 'standard', 'harness'\];/);
  assert.equal((html.match(/data-set-level="/g) || []).length, 3);
  assert.match(html, /<button class="setsegment" type="button" data-set-level="harness" aria-pressed="false" data-i18n="p336\.harness">全放行<\/button><\/div>/);
  assert.match(s, /const full = \(jev && \(value === 'off' \|\| cheap\)\) \|\| harness, goal = key === 'approval\.goal_nocard';/);    // red
  assert.match(s, /harness \? t\('p336\.note\.harness'\) \+ ' ' \+ t\('p551\.harnessSign'\)/);
  // P550: no passkey → the plain words + 「在本机设置 Face ID（需另一台批准）」 (P551 待拍板 3: every widening is ③)
  assert.match(s, /if \(m\.why === 'no_passkey'\) toastAction\(t\('p551\.noPasskey'\), t\('pkp\.setupHere'\), \(\) => \{ close\(\); H\.setupFaceId\?\.\(\); \}, 10000\);/);
  assert.match(read('../public/menu.css'), /#settings #set-level-row>\.segrow\{display:grid;grid-template-columns:repeat\(3,minmax\(0,1fr\)\);/);
});

test('texts: both languages, the owner\'s words; full access now says Face ID', () => {
  for (const k of ['p336.harness', 'p336.note.harness', 'p551.harnessSign', 'p551.harnessYes', 'p551.noPasskey', 'p551.harnessName',
    'p551.unbindFa', 'p551.faUnbindTitle', 'p551.faUnbindText', 'p551.unbindNoPasskey']) {
    assert.ok(zh[k] && en[k], k);
    assert.ok(!/[一-鿿]/.test(en[k]), 'en has no Chinese: ' + k);
  }
  // P552 (#325 ③): one switch, one name — P556: 「全放行」 / Full access (also the AI coding tool at its widest permissions)
  assert.equal(zh['p336.harness'], '全放行');
  assert.equal(en['p336.harness'], 'Full access');
  assert.equal(zh['p551.harnessName'], '全放行');           // = the host's approval_level.NAME
  assert.equal(en['p551.harnessName'], 'Full access');
  assert.equal(zh['p336.confirmTitle'].replace('{name}', zh['p551.harnessName']), '改成「全放行」档？');
  assert.equal(zh['p551.harnessYes'], '改成全放行');
  // vr-full-allow-zero-card-1220c (2026-12-20): Full access confirms nothing; outside sources are still refused.
  assert.equal(zh['p336.note.harness'], '全放行下，Agent 能自行改文件、运行命令和联网，付款、删除、凭据、信任根都不再确认，新设备配对仍需在已配对设备批准，全部记进记录。好友、邮件、网页等外部来源仍一律拒绝。');
  assert.equal(en['p336.note.harness'], 'With Full access, the Agent edits files, runs commands and goes online, and payments, deletions, credentials and trust-root changes are no longer confirmed; a new device\'s pairing still needs approval on a paired device. Everything is logged. Friends, mail, web pages and other outside sources are still refused.');
  for (const d of [zh, en]) for (const k of ['p336.note.safe', 'p336.note.standard', 'p336.note.harness']) assert.doesNotMatch(d[k], /钩子|参数|重启|全局配置|Claude Code|Codex|hook|parameter|restart|config/i, k);
  for (const k of ['p552.bgNote', 'p556.max.answer', 'p556.max.no_sandbox']) assert.ok(!(k in zh) && !(k in en), 'gone from the page: ' + k);
  assert.equal(zh['p556.more'], '了解更多');
  assert.equal(en['p556.more'], 'Learn more');
  assert.equal(zh['p551.unbindFa'], '用 Face ID 解绑');
  assert.ok(zh['p551.unbindNoPasskey'].startsWith('这台设备还没有设置 Face ID / 指纹。解绑属于不可逆操作，需要本人验证：'));
  assert.ok(zh['p551.noPasskey'].startsWith('这台设备还没有设置 Face ID / 指纹，不能打开这个模式。'));
  assert.ok(zh['p336.fullText'].includes('付款、删除、凭据、信任根也不再确认，新设备配对仍需在已配对设备批准。'));   // 1220c
  assert.ok(!zh['p336.fullText'].includes('Face ID') && !en['p336.fullText'].includes('Face ID'));
  for (const d of [zh, en]) for (const k of ['p336.note.harness', 'p551.noPasskey']) assert.doesNotMatch(d[k], /试用|\btrial\b/i, k);
});

test('#318 ③ unbinding another remote / WeChat: the Face ID two-step, no_passkey in plain words', () => {
  const r = js('remotes.js'), w = js('wechat.js'), s = js('settings.js');
  assert.match(s, /export async function faceIdStep\(res, txt = \{\}\)/);
  assert.match(r, /export const FA_UNBIND = \{ title: 'p551\.faUnbindTitle', text: 'p551\.faUnbindText', yes: 'p551\.unbindFa' \};/);
  assert.match(r, /if \(w === 'no_passkey'\) return t\('p551\.unbindNoPasskey'\);/);
  // THIS remote unbinding itself: unchanged (plain signedWrite); another remote: signedWriteFa + 「用 Face ID 解绑」
  // 0304 r2 (QA scene 2): the two steps read differently — 「解绑」 (says Face ID comes next), then 「最后一步：用 Face ID 确认」
  assert.match(r, /const res = self \? await signedWrite\('dev_unbind', \{ device: d\.id \}, \{ t: 'dev_unbind', device: d\.id \}\)\n\s+: await signedWriteFa\('dev_unbind', \{ device: d\.id \}, \{ t: 'dev_unbind', device: d\.id \}, faceIdUnbindOther\(nm\)\);/);
  assert.match(r, /t\(self \? 'rm\.unbindSelfText' : 'p0304r2\.rm\.unbindText'\), t\('rm\.unbind'\), true\);/);
  assert.match(r, /titleText: t\('p0304r2\.rm\.faTitle'\), textText: t\('p0304r2\.rm\.faText', \{ name: nm \}\), yes: 'p336\.faYes'/);
  // WeChat: only `unbind` goes through Face ID; setup / verify stay plain signed writes
  assert.match(w, /const r = op === 'unbind' \? await signedWriteFa\('wechat', target, \{t:'wechat', \.\.\.target\}, faceIdUnbind\)\n\s+: await signedWrite\('wechat', target, \{t:'wechat', \.\.\.target\}\);/);
});
