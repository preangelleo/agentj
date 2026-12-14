// 0.31.18 (Jarvis 12-13 ⑤, after 0.31.17 code:busy-list-dispatch-status-0317): a queued native dispatch (host `status:"queued"`,
// no pid yet) says 「排队中」 / "Queued" in the row's existing status slot, and its time reads 「已排队 …」 instead of 「已运行 …」.
// Running and unknown rows are unchanged. Node, minimal globals; the page itself: p0318-busy-queued.mjs (shots).
import test from 'node:test';
import assert from 'node:assert/strict';
globalThis.window ??= globalThis;
globalThis.addEventListener ??= () => {};
globalThis.document ??= { documentElement: { lang: 'zh', dataset: {} }, addEventListener() {}, getElementById() { return null; } };
const fmt = (s, v) => String(s).replace(/\{(\w+)\}/g, (m, k) => (v && k in v ? String(v[k]) : m));
const LANG = (l) => { window.AJLang = { get: () => l, t: (d, k, v) => fmt(d[l][k] ?? k, v), onChange() {} }; };
LANG('zh');
const busy = await import('../public/js/busy.js');
const T = await import('../public/js/t.js');
T.setTextOs('other');
const wire = { tasks: [
  { id: 'q1', who: null, kind: 'temp', label: '整理上周的发票', since: 1765650000, c: 1, harness: 'codex', model: 'gpt-5.5', status: 'queued' },
  { id: 'r1', who: null, kind: 'temp', label: '检查依赖版本', since: 1765650000, c: 2, harness: 'codex', model: 'gpt-5.5', status: 'running' },
  { id: 'u1', who: null, kind: 'temp', label: '审一遍改动', since: 1765650000, c: 3, harness: 'claude', status: 'unknown' },
  { id: 's1', who: null, kind: 'temp', label: '停滞的派单', since: 1765650000, c: 4, harness: 'codex', status: 'stalled' },
] };

test('queued survives sanitize; every other status keeps its old meaning', () => {
  const [q, r, u, s] = busy.sanitize(wire);
  assert.equal(q.status, 'queued');
  assert.equal(r.status, 'running');
  assert.equal(u.status, 'unknown');
  assert.equal(s.status, 'running', 'stalled still shows as before');
  assert.equal(busy.sanitize({ tasks: [{ id: 'x', label: 'y', status: 'QUEUED' }] })[0].status, 'running', 'only the exact host value');
});

test('the status slot says 排队中 / Queued for a queued row only', () => {
  const [q, r, u] = busy.sanitize(wire);
  LANG('zh');
  assert.match(busy.identityText(q), /^排队中 · /);
  assert.doesNotMatch(busy.identityText(r), /排队中|状态未知/);
  assert.match(busy.identityText(u), /^状态未知/);
  assert.equal(T.t('p0318.busy.queuedFor', { d: '3 分钟' }), '已排队 3 分钟');
  LANG('en');
  assert.match(busy.identityText(q), /^Queued · /);
  assert.doesNotMatch(busy.identityText(r), /Queued|Status unknown/);
  assert.equal(T.t('p0318.busy.queuedFor', { d: '3 min' }), 'Queued for 3 min');
  LANG('zh');
});
