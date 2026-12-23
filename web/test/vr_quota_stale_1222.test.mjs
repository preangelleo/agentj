// vr-cloud-claude-quota-stale-1222: an old weekly reading says whose it is, when it was read, and which account the open
// conversation still runs on — in the bar's label and the usage dialog's line, no new element.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

globalThis.window ??= {};
globalThis.addEventListener ??= () => {};
if (typeof globalThis.document === 'undefined') globalThis.document = { getElementById: () => null };
const { quotaWindows } = await import('../public/js/dashboard.js');
const { accountNote, quotaRows } = await import('../public/js/usagedlg.js');
const read = (p) => JSON.parse(readFileSync(new URL(p, import.meta.url), 'utf8'));
const at = Math.floor(new Date(2026, 11, 19, 14, 5).getTime() / 1000);

test('the account and the session travel only with a stale weekly reading', () => {
  const u = { week_pct: 2, week_at: at, week_stale: true, week_account: '乙号', week_session: '甲号' };
  assert.deepEqual(quotaWindows(u), [{ window: 'weekly', pct: 2, at, stale: true, account: '乙号', session: '甲号' }]);
  assert.deepEqual(quotaWindows({ ...u, week_stale: false }), [{ window: 'weekly', pct: 2, at }]);
  assert.deepEqual(quotaWindows({ ...u, week_account: null, week_session: null }), [{ window: 'weekly', pct: 2, at, stale: true }]);
});

test('the note names the account, the day and time, and the account of the conversation', () => {
  assert.equal(accountNote({ account: '乙号', session: '甲号', at }), '这是账号「乙号」12-19 14:05 的读数，之后没有新读数，可能过期；当前会话仍在用账号「甲号」');
  assert.match(accountNote({ account: '乙号', session: '', at }), /；当前会话仍在用另一个账号$/);
  assert.match(accountNote({ account: '乙号', at }), /可能过期$/);
});

test('the dialog line replaces the limit wording; a plain stale reading keeps it', () => {
  const node = (tag) => ({ tag, style: { setProperty() {} }, dataset: {}, setAttribute() {}, kids: [], classList: { add() {} }, append(...k) { this.kids.push(...k); } });
  const had = document.createElement;
  document.createElement = node;
  try {
    const small = (w) => quotaRows({ window: 'weekly', pct: 2, label: '本周', at, stale: true, ...w })[0].kids.find((k) => k.tag === 'small').textContent;
    assert.match(small({ account: '乙号', session: '甲号' }), /^这是账号「乙号」/);
    assert.doesNotMatch(small({ account: '乙号' }), /额度用完/);
    assert.match(small({}), /AI 已确认额度用完/);
  } finally { document.createElement = had; }
});

test('zh and en carry the same keys and placeholders', () => {
  const [zh, en, src, over] = ['zh', 'en', 'zh.src', 'zh.override'].map((n) => read(`../i18n/web.${n}.json`));
  for (const k of ['quota.staleAcct', 'quota.staleSession', 'quota.staleSessionOther']) {
    assert.equal(zh[k], over[k]); assert.equal(src[k], over[k]); assert.ok(en[k]);
    assert.deepEqual((zh[k].match(/\{\w+\}/g) || []).sort(), (en[k].match(/\{\w+\}/g) || []).sort(), k);
  }
});

test('the age of the numbers is in minutes, hours and days, never a count of seconds (vr-0333-integ1-1223)', async () => {
  const { ageText } = await import('../public/js/usagedlg.js');
  const had = window.AJLang;
  const at = (l) => { window.AJLang = { get: () => l, t: (d, k, v = {}) => d[l][k].replace(/\{(\w+)\}/g, (m, n) => v[n] ?? m) }; return [5, 59, 60, 1100, 7500, 241923].map(ageText); };
  assert.deepEqual(at('zh'), ['不到 1 分钟前的数据', '不到 1 分钟前的数据', '1 分钟前的数据', '18 分钟前的数据', '2 小时 5 分前的数据', '2 天 19 小时前的数据']);
  assert.deepEqual(at('en'), ['Data from under a minute ago', 'Data from under a minute ago', 'Data from 1 min ago', 'Data from 18 min ago', 'Data from 2 h 5 min ago', 'Data from 2 d 19 h ago']);
  // vr-0333-integ2-1223: a computer that sends no usable number gets no line, not 「NaN 分钟前」
  for (const bad of [undefined, null, NaN, Infinity, '', '300', {}, [5]]) assert.equal(ageText(bad), '', String(bad));
  window.AJLang = had;
});
