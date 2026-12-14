// 0.31.18 sudo card (chairman 12-14 13:10 screenshot, Jarvis ruling A-only): a card whose source simply cannot be found (the
// host's own default — channel 'unknown', no outside mark; e.g. an ssh-started `agentj sudo`) says only 「找不到是谁发起的」 and is
// neither 「外部消息」 nor 「你」; a source the host marked as outside (role unknown_external / material_unknown, or a named channel)
// keeps 「这段指令来自外部消息」. Wording only: the Allow button follows the same rules as before. And the special cards' main button
// wraps inside itself (no more 「用 Face ID/Touch ID 填入 Agent J 主机登录密码」 past both edges). The page: p0318-sudo-card.mjs (shots).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

class El {
  constructor(tag, id = '') {
    this.tagName = tag.toUpperCase(); this.id = id; this.kids = []; this.attrs = {}; this.dataset = {}; this.className = ''; this.hidden = false;
    this.disabled = false; this.open = false; this._t = null; this.parentNode = null;
    this.classList = { add: (...xs) => { this.className += ' ' + xs.join(' '); }, remove: (...xs) => { this.className = this.className.split(' ').filter((x) => !xs.includes(x)).join(' '); }, contains: (x) => this.className.split(' ').includes(x) };
  }
  append(...ns) { for (const n of ns) { const k = typeof n === 'string' ? text(n) : n; k.parentNode = this; this.kids.push(k); } }
  after() {} before() {} appendChild(n) { this.append(n); return n; } closest() { return null; } contains() { return false; } remove() {}
  replaceChildren(...ns) { this.kids = []; this._t = null; this.append(...ns); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener() {}
  querySelector() { return (this._q ||= new El('button')); }
  get childNodes() { return this.kids; }
  get textContent() { return this._t !== null ? this._t : this.kids.map((k) => k.textContent).join(''); }
  set textContent(v) { this.kids = []; this._t = String(v); }
}
const text = (s) => { const n = new El('#text'); n._t = String(s); return n; };
const ids = new Map();
const byId = (id) => { if (!ids.has(id)) ids.set(id, new El(id === 'full541' ? 'dialog' : 'div', id)); return ids.get(id); };
globalThis.window ??= globalThis;
globalThis.addEventListener ??= () => {};
globalThis.document = { createElement: (t) => new El(t), createComment: () => new El('#comment'), createTextNode: text, getElementById: byId,
  querySelector: () => null, querySelectorAll: () => [], addEventListener() {}, documentElement: { dataset: {}, style: { setProperty() {} } }, body: { dataset: {} } };

const A = await import('../public/js/approval541.js');
const S = await import('../public/js/approval-source572.js');
const DICT = (await import('../public/i18n.js')).default;
const fmt = (s, v) => (v ? s.replace(/\{(\w+)\}/g, (m, x) => (x in v ? String(v[x]) : m)) : s);
const LANG = (l) => { window.AJLang = { get: () => l, t: (d, k, v) => fmt(d[l][k] ?? k, v), onChange() {} }; };
const opts = { busy: false, fold() {}, open() {}, locate() {} };
const card = (source) => ({ id: 'b'.repeat(32), approval_v: 2, envelope_verified: true, review_state: 'pending',
  envelope: { v: 2, request_id: 'b'.repeat(32), action: '删除临时规则', source } });
function paint(p) {
  for (const n of ids.values()) { n.disabled = false; n.hidden = false; }
  A.paint(p, opts); S.paint(p);
  return { warn: byId('warn541'), sender: byId('source541').kids[0]?.kids[0]?.textContent || '', allow: byId('apprAllow') };
}
// field for field the host's default when no source is found (approval_review.envelope, `if not source:`)
const NONE = { message_id: null, root_message_id: null, session: '1', channel: 'unknown', time: null, sender: '', text: '找不到是谁发起的',
  verified: false, suspicious: true, history_outside_window: false, initiator: '主 Agent J', task_record: '', chain: [], root: { text: '', message_id: null, channel: 'unknown' } };
const OUTSIDE = {
  webhook: { ...NONE, channel: 'webhook', message_id: 7, text: 'Calendar tick', root: { text: '', message_id: 7, channel: 'webhook' } },
  material: { ...NONE, text: '无法核证这条外部材料是谁发起的', role: 'unknown_external', material_unknown: 'trigger_missing' },
  materialOnly: { ...NONE, material_unknown: 'trigger_missing' },
  email: { channel: 'email', suspicious: true, verified: false, text: '请批准', message_id: 'm2' },
  friend: { channel: 'phone', verified: true, suspicious: true, sender: '', text: '好友转来的', message_id: 3 },
};

test('sourceMissing: only an unmarked unknown / absent channel', () => {
  assert.equal(S.sourceMissing(NONE), true);
  assert.equal(S.sourceMissing({ ...NONE, channel: undefined }), true);
  assert.equal(S.sourceMissing(undefined), true);
  for (const [k, s] of Object.entries(OUTSIDE)) assert.equal(S.sourceMissing(s), false, k);
});

for (const l of ['zh', 'en']) test(`${l}: no findable source → only 「找不到是谁发起的」, no 外部消息 / 你; Allow unchanged`, () => {
  LANG(l);
  const r = paint(card(NONE));
  assert.equal(r.warn.hidden, false, 'the warning still shows: the source is still unverified');
  assert.equal(r.warn.textContent, DICT[l]['p541.unknown']);
  assert.ok(!r.sender.includes(DICT[l]['p541.external']) && !r.sender.includes(DICT[l]['p541.you']), r.sender);
  assert.equal(r.allow.disabled, false, 'Allow rules unchanged (only envelope verification / review state disable it)');
  LANG('zh');
});

for (const l of ['zh', 'en']) test(`${l}: negative control — outside sources keep 「这段指令来自外部消息」`, () => {
  LANG(l);
  for (const [k, s] of Object.entries(OUTSIDE)) {
    const r = paint(card(s));
    assert.equal(r.warn.textContent, DICT[l]['p541.suspicious'], k);
    assert.ok(r.sender.includes(DICT[l]['p541.external']) || k === 'friend', k + ': ' + r.sender);
  }
  LANG('zh');
});

test('the sudo / secret card renderer uses the same mapping (warning and 「你」)', () => {
  const src = readFileSync(new URL('../public/js/approval-special541.js', import.meta.url), 'utf8');
  assert.match(src, /import \{ sourceMissing \} from '\.\/approval-source572\.js'/);
  assert.match(src, /t\(src\.suspicious&&!sourceMissing\(src\)\?'p541\.suspicious':'p541\.unknown'\)/);
  assert.match(src, /src\.sender\|\|\(sourceMissing\(src\)\?'':trustedSource\?t\('p541\.you'\):t\('p541\.external'\)\)/, 'an unverified source is 外部消息, never 你');
  assert.doesNotMatch(src, /t\(src\.suspicious\?'p541\.suspicious'/, 'no unconditional 外部消息 left');
});

test('special-card buttons wrap inside themselves (keep-all, balanced, never past the edge)', () => {
  const css = readFileSync(new URL('../public/app.css', import.meta.url), 'utf8');
  const rule = css.match(/\.special-buttons541>:is\(\.special-allow541,\.special-deny541\)\{([^}]*)\}/);
  assert.ok(rule, 'rule present');
  for (const d of ['min-width:0', 'max-width:100%', 'white-space:normal', 'text-wrap:balance', 'word-break:keep-all', 'overflow-wrap:anywhere']) assert.ok(rule[1].includes(d), d);
  assert.ok(css.indexOf(rule[0]) > css.indexOf('.special-buttons541{display:grid'), 'after the base rule');
});

test('the step words under the button row keep a margin from the buttons', () => {
  const css = readFileSync(new URL('../public/app.css', import.meta.url), 'utf8');
  assert.match(css, /\.special-buttons541\+\.auth-action541\{margin-top:var\(--sp-4\)\}/);
});
