// 0.31.19 unlock-self card source display regression:
// Owner-initiated `agentj unlock-self` from local terminal (source_type='owner_terminal', source_trust='owner',
// channel='host', suspicious=false, message_id=null) must NOT show 「找不到是谁发起的」, 「来源未经确认」,
// 「Message ID · —」, or duplicate 「主人消息 · 本机终端」 on two lines. Unverified / unknown / suspicious sources keep warnings.
import { test } from 'node:test';
import assert from 'node:assert/strict';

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

const OWNER_TERMINAL = {
  message_id: null, root_message_id: null, session: '1', channel: 'host', time: null,
  sender: '主人消息 · 本机终端', text: '主人消息 · 本机终端', verified: false, suspicious: false,
  history_outside_window: false, initiator: '主人消息 · 本机终端', task_record: '', chain: [],
  source_type: 'owner_terminal', source_trust: 'owner',
  source_label: '主人消息 · 本机终端', source_label_en: 'Owner message · local terminal',
  root: { text: '', message_id: null, channel: 'host' },
};

const card = (source) => ({
  id: 'c'.repeat(32), approval_v: 2, envelope_verified: true, review_state: 'pending',
  tool: 'agentj unlock-self',
  envelope: { v: 2, request_id: 'c'.repeat(32), action: 'agentj unlock-self', source },
});

function paint(p) {
  for (const n of ids.values()) { n.disabled = false; n.hidden = false; }
  A.paint(p, opts); S.paint(p);
  return {
    warn: byId('warn541'),
    source: byId('source541'),
    source572: byId('approvalSource572'),
    allow: byId('apprAllow'),
  };
}

for (const l of ['zh', 'en']) {
  test(`${l}: owner_terminal unlock-self card hides false warnings, duplicate label, and Message ID —`, () => {
    LANG(l);
    const r = paint(card(OWNER_TERMINAL));
    assert.equal(r.warn.hidden, true, 'warn541 must be hidden for host-verified owner_terminal');
    assert.equal(r.source572.hidden, true, 'approvalSource572 must not show 来源未经确认');
    assert.ok(!r.source572.textContent.includes(DICT[l]['p572source.external']));
    const expectedLabel = l === 'en' ? OWNER_TERMINAL.source_label_en : OWNER_TERMINAL.source_label;
    assert.equal(r.source.kids.length, 1, 'only the header meta row should render (no duplicate srctext541 or Message ID —)');
    assert.equal(r.source.kids[0].kids[0].textContent, expectedLabel);
    assert.ok(!r.source.kids.some((k) => k.className.includes('srcid541')));
    assert.ok(!r.source.kids.some((k) => k.className.includes('srctext541')));
    assert.equal(r.allow.disabled, false);
    LANG('zh');
  });
}

test('negative control: suspicious owner_terminal or unknown source still shows warnings', () => {
  LANG('zh');
  const sus = paint(card({ ...OWNER_TERMINAL, suspicious: true }));
  assert.equal(sus.warn.hidden, false);
  assert.equal(sus.source572.hidden, false);
  assert.ok(sus.source572.textContent.includes(DICT.zh['p572source.external']));

  const spoofChannel = paint(card({ ...OWNER_TERMINAL, channel: 'unknown' }));
  assert.equal(spoofChannel.warn.hidden, false);
  assert.equal(spoofChannel.source572.hidden, false);

  const unverifiedEnv = paint({ ...card(OWNER_TERMINAL), envelope_verified: false });
  assert.equal(unverifiedEnv.warn.hidden, false);
  assert.equal(unverifiedEnv.source572.hidden, false);
});
