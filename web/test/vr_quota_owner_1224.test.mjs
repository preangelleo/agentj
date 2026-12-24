// vr-cloud-quota-owner-1224: the page says which account the main chat runs on and which one new tasks use, calls an idle
// account's number 「上次读到」, and never shows a number from before a reset as this week's.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

globalThis.window ??= {};
globalThis.addEventListener ??= () => {};
globalThis.document ??= { createElement: () => null, addEventListener() {}, getElementById: () => null, querySelector: () => null, querySelectorAll: () => [],
  documentElement: { lang: 'zh', dataset: {}, style: { setProperty() {} } }, body: { dataset: {} }, visibilityState: 'visible' };
const { quotaWindows } = await import('../public/js/dashboard.js');
const { quotaRows, usingNote } = await import('../public/js/usagedlg.js');
const { quotaText } = await import('../public/js/accounts.js');
const text = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');
const at = Math.floor(new Date(2026, 11, 19, 14, 5).getTime() / 1000);
const rows = (w) => {
  const node = (tag) => ({ tag, style: { setProperty() {} }, dataset: {}, setAttribute() {}, kids: [], classList: { add() {} }, append(...k) { this.kids.push(...k); } });
  const had = document.createElement;
  document.createElement = node;
  try { return quotaRows({ window: 'weekly', label: '本周', at, ...w }).map((r) => r.kids.map((k) => k.textContent)); } finally { document.createElement = had; }
};

test('which account the main chat uses and what new tasks use, on a current reading', () => {
  const [w] = quotaWindows({ week_pct: 61, week_at: at, week_account: '主号', week_session: '主号', week_tasks: '备用1' });
  assert.deepEqual(w, { window: 'weekly', pct: 61, at, account: '主号', session: '主号', tasks: '备用1' });
  assert.equal(usingNote(w), '主会话在用「主号」，新任务会用「备用1」');
  const [r] = rows(w);
  assert.ok(r.includes('61%'));
  assert.match(r.at(-1), /^主会话在用「主号」，新任务会用「备用1」 · /);
});

test('the main chat\'s account is not known: said so, with whose number this is', () => {
  const w = { pct: 21, account: '备用1', session: '', tasks: '备用1' };
  assert.equal(usingNote(w), '主会话不知道是哪个账号，新任务会用「备用1」；这是「备用1」的读数');
  assert.equal(usingNote({ pct: 21, account: '备用1' }), '', 'same account: no extra line');
});

test('a week that has reset shows no current number', () => {
  const [w] = quotaWindows({ week_pct: 93, week_at: at, week_stale: true, week_passed: true });
  assert.equal(w.passed, true);
  const out = rows(w);
  assert.equal(out.length, 1);
  assert.deepEqual(out[0].slice(1), ['已重置，等新读数', '上次读到 93%（12-19 14:05）']);
});

test('the account list: an old number is 「上次读到」 whatever the row', () => {
  assert.match(quotaText({ pct: 21, window: 'week', at }, true), /^额度 已用 21%/);
  assert.match(quotaText({ pct: 21, window: 'week', at, old: true }, true), /^上次读到 已用 21%/);
  assert.match(quotaText({ pct: 93, window: 'week', at, old: true, passed: true }, false), /^上次读到 已用 93%.* · 已重置，等新读数$/);
});

test('the fields travel from the host message to the page', () => {
  assert.match(text('../public/js/snap.js'), /week_tasks: label\(m\.week && m\.week\.tasks\), week_passed: over\(m\.week\)/);
  const relay = text('../public/js/relay.js');
  assert.match(relay, /x\.tasks \? \{tasks: x\.tasks\}/);
  assert.match(relay, /x\.passed \? \{passed: true\}/);
});

test('zh and en carry the same keys and placeholders', () => {
  const [zh, en, src, over] = ['zh', 'en', 'zh.src', 'zh.override'].map((n) => JSON.parse(text(`../i18n/web.${n}.json`)));
  for (const k of ['quota.mainOn', 'quota.mainUnknown', 'quota.passed', 'quota.passedWait', 'quota.lastRead', 'acct.onMain', 'acct.onNew', 'acct.mainUnknown']) {
    assert.equal(zh[k], over[k]); assert.equal(src[k], over[k]); assert.ok(en[k], k);
    assert.deepEqual((zh[k].match(/\{\w+\}/g) || []).sort(), (en[k].match(/\{\w+\}/g) || []).sort(), k);
  }
});
