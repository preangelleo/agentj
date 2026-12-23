// vr-cloud-hook-persist-tail-1223: only the owner's own message counts as the owner speaking (the split of a running reply card,
// a reply's one-tap buttons) — a Telegram group member, a forward or a mail visitor does not, the owner in a group does; and a
// webhook revocation the computer could not write to disk is never shown as a finished one.
import { test } from 'node:test';
import assert from 'node:assert/strict';

class El {
  constructor(tag) { this.tagName = tag; this.className = ''; this.dataset = {}; this.kids = []; this._t = ''; this.on = {}; this.style = {}; }
  get classList() { return { add: (c) => { this.className += ' ' + c; }, toggle() {}, remove() {}, contains: (c) => this.className.split(' ').includes(c) }; }
  setAttribute() {} getAttribute() { return null; } removeAttribute() {}
  append(...k) { this.kids.push(...k); }
  replaceChildren(...k) { this.kids = k; }
  addEventListener(k, f) { this.on[k] = f; }
  querySelector() { return null; } querySelectorAll() { return []; }
  set textContent(s) { this._t = String(s); this.kids = []; }
  get textContent() { return this._t + this.kids.map((k) => (typeof k === 'string' ? k : k.textContent)).join(''); }
  find(cls) { return this.kids.flatMap((k) => (typeof k === 'string' ? [] : [...(k.className.split(' ').includes(cls) ? [k] : []), ...k.find(cls)])); }
}
globalThis.window ??= globalThis;
globalThis.addEventListener ??= () => {};
globalThis.document ??= { createElement: (t) => new El(t), createElementNS: (_, t) => new El(t), createTextNode: (s) => { const n = new El('#text'); n.textContent = s; return n; },
  addEventListener() {}, getElementById: () => null, querySelectorAll: () => [], documentElement: { dataset: {}, style: { setProperty() {} } }, body: { dataset: {} }, visibilityState: 'visible' };

const { toPage } = await import('../public/js/snap.js');
const { createSplit, pageKey } = await import('../public/js/turnsplit.js');
const { stateOf } = await import('../public/js/replybtn.js');
const W = await import('../public/js/webhooks.js');
const { sample, HID } = await import('./p366-fixture.mjs');

const page = (id, src) => toPage({ id, ts: 1e12 + id, src: { name: 'x', ...src }, reply: { text: '' }, end: 'open' });
const T = (reply, end = 'open') => toPage({ id: 10, ts: 1e12, src: { k: 'phone', text: 'build it' }, reply: { text: reply }, end });
// as serve._accept writes them: a group message carries the host's source line and, for the owner, owner_id
const HEAD = '【家庭群消息 · 发送者 Telegram 数字 ID 7；本轮回复由 Agent J 转回这个群；不需要回话时最终回复只写 〔静默消息〕】\n';
const role = (kind, source_role) => ({ k: kind, source_kind: kind, source_role });
const group = (words, more = {}) => ({ ...role('telegram', 'group'), dev: 'telegram:-100:7', text: HEAD + words, ...more });
const OWNER = {
  'the owner in a group': (w) => group(w, { owner_id: true }),
  'the owner in the private chat': (w) => ({ ...role('telegram', 'owner'), dev: 'telegram:7:7', text: 'Telegram owner private chat.\n' + w }),
  'the owner in the private chat, an older host': (w) => ({ k: 'telegram', dev: 'telegram:7:7', text: w }),
  'a picture the owner asked for in Telegram': (w) => ({ k: 'telegram', dev: 'telegram:owner', text: w }),
  WeChat: (w) => ({ ...role('wechat', 'owner'), text: w }),
  mail: (w) => ({ ...role('email', 'owner'), text: w }),
  phone: (w) => ({ ...role('phone', 'owner'), text: w }),
};
const OTHERS = {
  'a group member': (w) => group(w),
  'a group member who says they are the owner': (w) => group(w, { owner_id: 'true' }),
  'a group member, an older host': (w) => ({ k: 'telegram', dev: 'telegram:-100:8', text: w }),
  'something forwarded in the private chat': (w) => ({ ...role('telegram', 'forward'), dev: 'telegram:7:7', text: '【Telegram 转发内容】\n' + w }),
  'a Telegram page of unknown origin': (w) => ({ k: 'telegram', source_kind: 'unknown', source_role: 'group', text: w }),
  'a mail visitor': (w) => ({ ...role('email', 'group'), text: w }),
  'a mail visitor with a stray owner_id': (w) => ({ ...role('email', 'group'), owner_id: true, text: w }),
};
function split(M) {
  const s = createSplit();
  s.note([T('step 1\n'), M]);
  const turns = [T('step 1\nstep 2\n'), M];
  s.note(turns);
  return s.layout(turns);
}
const SAYS = ['派', '先不派'];

for (const [who, src] of Object.entries(OWNER)) {
  test(`${who}: cuts the running card`, () => {
    const ps = split(page(11, src('one more thing')));
    assert.deepEqual(ps.map(pageKey), ['10', '11', '10~1']);
    assert.equal(ps[2].reply, 'step 2\n');
  });
  test(`${who}: answers the buttons`, () => {
    const ask = T('派不派？', 'done'), later = page(12, OWNER.phone('派'));
    assert.deepEqual(stateOf(ask, [ask, page(11, src('派'))], SAYS), { on: false, said: '派' });
    assert.deepEqual(stateOf(ask, [ask, page(11, src('别的事')), later], SAYS), { on: true, said: null }, 'the first owner message was about something else');
  });
}
for (const [who, src] of Object.entries(OTHERS)) {
  test(`${who}: does not cut the running card`, () => {
    const ps = split(page(11, src('one more thing')));
    assert.deepEqual(ps.map(pageKey), ['10', '11']);
    assert.equal(ps[0].reply, 'step 1\nstep 2\n');
  });
  test(`${who}: neither answers the buttons nor uses up the owner's answer`, () => {
    const ask = T('派不派？', 'done'), later = page(12, OWNER.phone('派'));
    for (const w of ['派', '别的事']) {
      assert.deepEqual(stateOf(ask, [ask, page(11, src(w))], SAYS), { on: true, said: null });
      assert.deepEqual(stateOf(ask, [ask, page(11, { ...src(w), quote: { id: 10, text: '派不派？' } })], SAYS), { on: true, said: null });
      assert.deepEqual(stateOf(ask, [ask, page(11, src(w)), later], SAYS), { on: false, said: '派' });
    }
  });
}

test('a revocation that is not on disk yet stays in the live list, says so, and can be tried again', async () => {
  const m = sample(), h = m.hooks.find((x) => x.id === HID.stripe), asks = [], toasts = [];
  let full = true;
  W.configure({ ready: () => true, confirm: async () => true, copy: async () => true, toast: (s) => toasts.push(s), ask: async (o) => {
    asks.push(o);
    if (o.t !== 'hook_set') return m;
    Object.assign(h, { state: 'revoked', ended: Math.floor(Date.now() / 1000) - 90000, unsaved: full || undefined });
    return full ? { t: 'hook_list_res', ok: false, why: 'revoke_not_saved' } : m;
  } });
  const root = new El('div'), live = () => root.find('whlist--live')[0].find('whrow').find((r) => r.dataset.id === HID.stripe);
  const press = async () => { live().find('whrevoke')[0].on.click(); for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r)); };
  await W.show(root);
  assert.equal(live().find('whchip').length, 0);
  await press();
  assert.deepEqual(asks.map((o) => o.op || o.t), ['hook_list', 'revoke', 'hook_list']);
  assert.deepEqual(toasts, ['没保存成功：Agent J 主机的磁盘写不进去了']);
  assert.equal(live().find('whchip')[0].textContent, '已撤销 · 没保存成功：Agent J 主机的磁盘写不进去了');
  assert.deepEqual(live().find('aj-action').map((b) => b.textContent), ['撤销'], 'only what is already there');
  full = false;
  await press();
  assert.equal(toasts.at(-1), '已撤销「Stripe 收款」');
  assert.equal(live(), undefined);
  W.close();
});
