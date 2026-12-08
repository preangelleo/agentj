// 0313 secret run (st_XcsEMvLLmYOyoPb-jidJ7A) · Settings → 安全 → 「自动化外发授权」 also lists the scripts the owner allowed to
// use saved keys (host `agentj secret run`): `{id:'sr-<24 hex>', kind:'secret', target:<script file name>, actions:[variable
// names], to:[], domains:[], expires:null, permanent:true, max_uses:null, uses, created, state}` mixed with the hook / task
// rows. No new UI element: the same row component, the same 「撤销」 → `{t:'automation_grant_revoke', id}`. Variable names are
// cleaned like every other field and must look like an environment variable name; they are never translated as mail actions.
// Node, minimal DOM (same harness as p0304-automation-grants.test.mjs).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

class El {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.kids = []; this.attrs = {}; this.dataset = {}; this.className = ''; this.hidden = false; this.on = {}; this._t = null; }
  append(...ns) { for (const n of ns) this.kids.push(typeof n === 'string' ? text(n) : n); }
  replaceChildren(...ns) { this.kids = []; this._t = null; this.append(...ns); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  addEventListener(ev, fn) { (this.on[ev] ||= []).push(fn); }
  click() { for (const f of this.on.click || []) f({ target: this }); }
  get textContent() { return this._t !== null ? this._t : this.kids.map((k) => k.textContent).join(''); }
  set textContent(v) { this.kids = []; this._t = String(v); }
  get innerHTML() { throw new Error('innerHTML must not be used'); }
  set innerHTML(_) { throw new Error('innerHTML must not be used'); }
  all() { const out = []; const st = [...this.kids]; while (st.length) { const n = st.shift(); if (n instanceof El && n.tagName !== '#TEXT') { out.push(n); st.unshift(...n.kids); } } return out; }
  byTag(t) { return this.all().filter((n) => n.tagName === t.toUpperCase()); }
}
const text = (s) => { const n = new El('#text'); n._t = String(s); return n; };
globalThis.window ??= globalThis;
globalThis.addEventListener ??= () => {};
globalThis.document = { createElement: (t) => new El(t), createTextNode: text, getElementById: () => null, querySelector: () => null, querySelectorAll: () => [],
  addEventListener() {}, documentElement: { dataset: {}, style: { setProperty() {} } }, body: { dataset: {} } };

const P = await import('../public/js/pkassist.js');
const DICT = (await import('../public/i18n.js')).default;
const fmt = (s, v) => (v ? s.replace(/\{(\w+)\}/g, (m, x) => (x in v ? String(v[x]) : m)) : s);
const LANG = (l) => { window.AJLang = { get: () => l, t: (d, k, v) => fmt(d[l][k] ?? k, v), onChange() {} }; };
const readJson = (f) => JSON.parse(readFileSync(new URL('../i18n/' + f, import.meta.url), 'utf8'));
const HTML = readFileSync(new URL('../public/index.html', import.meta.url), 'utf8');

const T0 = 1_800_000_000;
const SR = (n, extra) => ({ id: 'sr-' + String(n).repeat(24).slice(0, 24), kind: 'secret', target: 'tts.py', actions: ['ELEVENLABS_API_KEY'], to: [], domains: [],
  expires: null, permanent: true, max_uses: null, uses: 0, created: T0, state: 'live', ...extra });
const sample = () => ({ t: 'automation_grants', items: [
  { id: 'g1', kind: 'hook', target: 'invoice-in', actions: ['mail'], to: ['billing@example.com'], domains: [], expires: null, permanent: true, max_uses: null, uses: 2, created: T0, state: 'live' },
  SR(1, { actions: ['ELEVENLABS_API_KEY', 'OPENAI_API_KEY'], uses: 7 }),
  SR(2, { target: 'publish.mjs', actions: ['DEMO_TOKEN'], state: 'stale', uses: 3 }),
  SR(3, { target: 'old.sh', actions: ['OLD_KEY'], state: 'revoked', uses: 1 }),
  { id: 'x1', kind: 'shell', target: 'x', actions: ['mail'], state: 'live' },
  { id: 'x2', kind: 'secrets', target: 'x', actions: ['A_KEY'], state: 'live' },
] });
const box = () => ({ row: Object.assign(new El('div'), { hidden: true }), list: new El('ul'), empty: Object.assign(new El('p'), { hidden: false }) });

test('parse: kind secret accepted beside hook / task; any other kind still dropped', () => {
  const items = P.automationGrantItems(sample());
  assert.deepEqual(items.map((x) => x.kind), ['hook', 'secret', 'secret', 'secret']);
  assert.equal(items[1].id, 'sr-111111111111111111111111');
  assert.deepEqual(items[1].actions, ['ELEVENLABS_API_KEY', 'OPENAI_API_KEY']);
  assert.equal(items[1].permanent, true); assert.equal(items[1].max_uses, null); assert.equal(items[1].uses, 7);
  assert.deepEqual(items.map((x) => x.state), ['live', 'live', 'stale', 'revoked']);
});

test('parse: variable names must look like [A-Za-z_][A-Za-z0-9_]{0,127}; to / domains ignored on a secret row', () => {
  const [x] = P.automationGrantItems({ items: [SR(4, {
    actions: ['GOOD_1', '_ok', '1BAD', 'has space', 'A-B', 'a.b', 'X'.repeat(128), 'Y'.repeat(129), 'sk-live=abc', '', 'BI‮DI', 42, null],
    to: ['someone@example.com'], domains: ['example.org'] })] });
  // control / bidi characters are stripped first (same cleaning as every field), then the name rule applies
  assert.deepEqual(x.actions, ['GOOD_1', '_ok', 'X'.repeat(128), 'BIDI']);
  assert.deepEqual(x.to, []); assert.deepEqual(x.domains, []);
  const [none] = P.automationGrantItems({ items: [SR(5, { actions: ['not a name'] })] });
  assert.deepEqual(none.actions, [], 'the row stays (it can still be revoked) but shows no bogus names');
});

test('paint (zh): title, key line, expiry · uses · state, stale hint; revoke on live and stale, none on revoked', () => {
  LANG('zh');
  const b = box(), revoked = [];
  P.paintAutomationGrants(b.row, b.list, b.empty, P.automationGrantItems(sample()), (x) => revoked.push(x.id));
  const rows = b.list.kids;
  assert.equal(rows.length, 4);
  for (const r of rows) { assert.equal(r.className, 'preauth__item'); assert.equal(r.kids[0].className, 'preauth__txt'); }
  const small = (r) => r.byTag('small').map((n) => n.textContent);
  const [mail, live, stale, gone] = rows;
  assert.equal(live.byTag('b')[0].textContent, '脚本「tts.py」使用已存密钥');
  assert.deepEqual(small(live), ['密钥：ELEVENLABS_API_KEY、OPENAI_API_KEY', '长期有效（直到你撤销） · 已用 7 次 · 有效']);
  assert.equal(stale.byTag('b')[0].textContent, '脚本「publish.mjs」使用已存密钥');
  assert.deepEqual(small(stale), ['密钥：DEMO_TOKEN', '长期有效（直到你撤销） · 已用 3 次 · 自动化已修改，需要重新授权',
    '脚本或同目录代码改过了，或授权的遥控器已移除；下次运行会重新请你确认。']);
  assert.ok(!small(stale).includes(DICT.zh['p0304r2.ag.staleHint']), 'a script is asked again on its next run, not via chat');
  assert.ok(gone.textContent.includes('已撤销'));
  // the mail row is unchanged by the new kind
  assert.ok(mail.textContent.startsWith('Webhook：invoice-in'));
  assert.ok(mail.textContent.includes('发邮件') && mail.textContent.includes('收件人：billing@example.com'));
  // never read as mail actions: no 「发邮件」 on a script row
  for (const r of [live, stale, gone]) assert.ok(!r.textContent.includes('发邮件') && !r.textContent.includes('收件人'), r.textContent);
  const btn = (r) => r.byTag('button')[0];
  assert.equal(btn(live).textContent, '撤销'); assert.equal(btn(live).className, 'aj-action aj-action--sm');
  assert.ok(btn(stale)); assert.equal(btn(gone), undefined);
  btn(stale).click(); btn(live).click();
  assert.deepEqual(revoked, ['sr-222222222222222222222222', 'sr-111111111111111111111111']);
  assert.equal(live.dataset.grant, 'sr-111111111111111111111111'); assert.equal(stale.dataset.state, 'stale');
});

test('paint (en): English only, the same lines', () => {
  LANG('en');
  const b = box();
  P.paintAutomationGrants(b.row, b.list, b.empty, P.automationGrantItems(sample()), () => {});
  const [, live, stale] = b.list.kids;
  assert.equal(live.byTag('b')[0].textContent, 'Script “tts.py” uses a saved key');
  assert.equal(live.byTag('small')[0].textContent, 'Keys: ELEVENLABS_API_KEY, OPENAI_API_KEY');
  assert.equal(live.byTag('small')[1].textContent, 'No expiry (until you revoke it) · Used 7 times · Active');
  assert.equal(stale.byTag('small')[2].textContent, 'The script or code next to it changed, or the remote that granted it was removed; the next run will ask you again.');
  assert.ok(!/[㐀-鿿]/.test(b.list.textContent), b.list.textContent);
  LANG('zh');
});

test('a hostile script name stays text; an empty key list shows no key line', () => {
  LANG('zh');
  const b = box();
  P.paintAutomationGrants(b.row, b.list, b.empty, P.automationGrantItems({ items: [SR(6, { target: '<img src=x onerror=alert(1)>.py', actions: ['bad name'] })] }), () => {});
  assert.ok(b.list.textContent.includes('<img src=x onerror=alert(1)>.py'));
  assert.equal(b.list.byTag('img').length, 0);
  const smalls = b.list.byTag('small').map((n) => n.textContent);
  assert.equal(smalls.length, 1); assert.ok(smalls[0].startsWith('长期有效'));
});

test('dictionaries: new keys in zh src / polished / override and en, same placeholders; block note covers scripts in both languages', () => {
  const zs = readJson('web.zh.src.json'), zp = readJson('web.zh.json'), zo = readJson('web.zh.override.json'), en = readJson('web.en.json');
  const ph = (s) => (s.match(/\{\w+\}/g) || []).sort().join();
  for (const k of ['p0313.sr.title', 'p0313.sr.keys', 'p0313.sr.staleHint']) {
    assert.ok(zs[k] && en[k], k); assert.equal(zp[k], zs[k], k); assert.equal(zo[k], zs[k], k);
    assert.equal(DICT.zh[k], zs[k], k); assert.equal(DICT.en[k], en[k], k);
    assert.equal(ph(zs[k]), ph(en[k]), k);
    assert.ok(!/试用|trial/i.test(zs[k] + en[k]), k);
  }
  assert.equal(DICT.zh['p0313.sr.title'], '脚本「{name}」使用已存密钥');
  assert.equal(DICT.zh['p0313.sr.keys'], '密钥：{list}');
  const zn = DICT.zh['p0304.ag.note'], ennote = DICT.en['p0304.ag.note'];
  for (const s of ['Webhook', '定时任务', '发邮件', '脚本', '已存的密钥', 'Agent 看不到密钥本身', '撤销立即生效']) assert.ok(zn.includes(s), s + ' in ' + zn);
  for (const s of ['webhooks', 'scheduled tasks', 'scripts', 'saved keys', 'never sees']) assert.ok(ennote.includes(s), s + ' in ' + ennote);
  assert.ok(!/[㐀-鿿]/.test(ennote));
  // the empty line names both kinds; the stale hint also covers a removed remote (the host marks such a row stale too)
  assert.equal(DICT.zh['p0304.ag.empty'], '还没有授权任何自动化对外发信或使用密钥。');
  assert.ok(/send mail/.test(DICT.en['p0304.ag.empty']) && /keys/.test(DICT.en['p0304.ag.empty']), DICT.en['p0304.ag.empty']);
  assert.ok(DICT.zh['p0313.sr.staleHint'].includes('遥控器已移除') && /remote/.test(DICT.en['p0313.sr.staleHint']));
  assert.ok(HTML.includes(`data-i18n="p0304.ag.empty">${DICT.zh['p0304.ag.empty']}</p>`));
  // the no-JS default in index.html follows the dictionary (build.mjs)
  assert.ok(HTML.includes(`data-i18n="p0304.ag.note">${zn}</p>`));
});
