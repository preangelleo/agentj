// 0.31.2 hotfix st_pvmk (paid customer): a remote OAuth MCP server that the hosted Claude Code session reports as
// "needs authentication" is signed in to from the phone. The host's notice carries `login: {agent, health, mcp}`; the reply
// button reads 「授权「{name}」」 and goes the existing notice route (auth_start {notice, health}, never the name); the rescue
// flow `route: "mcp"` and the secret card's `auth.kind: "mcp"` show the authorization server's host by name.
// Security boundary (R-0051 W8): only the explicit `mcp` branch of authOf takes a third-party https host; the official-host
// lists of claude / codex / kimi stay exactly as they were.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
globalThis.window ??= {};
const { authOf, MCP_NAME } = await import('../public/js/authcard.js');
const SH = await import('../public/js/selfheal.js');

const exp = 2000000000;
const mcpAuth = (over = {}) => ({ kind: 'mcp', name: 'linear', url: 'https://mcp.linear.app/authorize?response_type=code&client_id=x&state=s', expires_at: exp, round: 1, rounds: 1, ...over });
const src = (p) => readFileSync(new URL(p, import.meta.url), 'utf8').replace(/^import .*;.*$/mg, '').replace(/^export /mg, '');
const fmt = (k, v) => (v ? k + JSON.stringify(v) : k);

class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.dataset = {}; this.attrs = {}; this.on = {}; }
  setAttribute(k, v) { this.attrs[k] = v; }
  append(...xs) { this.children.push(...xs); }
  prepend(...xs) { this.children.unshift(...xs); }
  replaceChildren(...xs) { this.children = [...xs]; }
  addEventListener(e, fn) { this.on[e] = fn; }
  cloneNode() { const n = new Node(this.tag); n.className = this.className; n.attrs = { ...this.attrs }; return n; }
  getClientRects() { return []; }
  get textContent() { return this.text ?? this.children.map((x) => x.textContent || '').join(' '); }
  set textContent(x) { this.text = x; }
}
const walk = (n, out = []) => { if (n) { out.push(n); for (const c of n.children || []) walk(c, out); } return out; };
const anchors = (root) => walk(root).filter((n) => n.tag === 'a');
const doc = { createElement: (t) => new Node(t), createTextNode: (s) => { const n = new Node('#text'); n.textContent = s; return n; }, addEventListener() {} };

test('authOf mcp: any https host passes, the parsed host is returned with the name, frozen', () => {
  const a = authOf(mcpAuth());
  assert.deepEqual({ ...a }, { kind: 'mcp', name: 'linear', host: 'mcp.linear.app', url: mcpAuth().url, code: '', expires_at: exp, round: 1, rounds: 1 });
  assert.ok(Object.isFrozen(a));
  for (const [url, host] of [['https://auth.example.com/oauth/authorize?x=1', 'auth.example.com'], ['https://login.example.org:8443/authorize', 'login.example.org:8443'],
    ['https://例子.example/authorize', 'xn--fsqu00a.example'], ['https://AUTH.Example.COM/a', 'auth.example.com'], ['https://203.0.113.7/authorize', '203.0.113.7']]) {
    const r = authOf(mcpAuth({ url }));
    assert.ok(r, url); assert.equal(r.host, host, url); assert.equal(r.url, url, 'the signed url is kept byte for byte');
  }
  for (const name of ['a', 'Linear', 'my-server_2.prod', '9', 'a'.repeat(64)]) assert.ok(authOf(mcpAuth({ name })), name);
  assert.ok(authOf(mcpAuth({ code: '' })), 'an explicit empty code is the same as none');
  assert.ok(authOf(mcpAuth({ url: 'https://a.example/' + 'x'.repeat(8192 - 'https://a.example/'.length) })), 'exactly 8192 chars');
});

test('authOf mcp: http, userinfo, fragments, control chars, bad names, long URLs and bad rounds are refused', () => {
  const badUrls = ['http://mcp.linear.app/authorize', 'javascript:alert(1)', 'data:text/html,x', 'ftp://mcp.linear.app/a', '//mcp.linear.app/a', '/relative', '',
    'https://user@mcp.linear.app/a', 'https://user:pw@mcp.linear.app/a', 'https://:pw@mcp.linear.app/a', 'https://mcp.linear.app/a#frag', 'https://mcp.linear.app/a#',
    'https://mcp.linear.app/a b', ' https://mcp.linear.app/a', 'https://mcp.linear.app/a\n', 'https://mcp.linear.app/a\t', 'https://mcp.linear.app/\x00a',
    'https://mcp.linear.app/\x7fa', 'https://mcp.linear.app/\x85a', 'https://mcp.linear.app/ a', 'https://a.example/' + 'x'.repeat(8193 - 'https://a.example/'.length), 'https://', 'not a url'];
  for (const url of badUrls) assert.equal(authOf(mcpAuth({ url })), null, JSON.stringify(url));
  assert.equal(authOf(mcpAuth({ url: 42 })), null);
  for (const name of ['', '-x', '.x', '_x', 'a b', 'a/b', '../x', 'ä', 'a'.repeat(65), 'x\n', undefined, 7, null, ['a']]) assert.equal(authOf(mcpAuth({ name })), null, JSON.stringify(name));
  for (const change of [{ code: 'ABCD' }, { code: 7 }, { expires_at: undefined }, { expires_at: '2000000000' }, { expires_at: 0 }, { round: 0 }, { round: 2 }, { rounds: 4 }, { round: 1.5 }, { rounds: undefined }])
    assert.equal(authOf(mcpAuth(change)), null, JSON.stringify(change));
  assert.equal(MCP_NAME.test('linear'), true);
});

test('claude / codex / kimi keep their official-host allowlists: a third-party MCP host never passes as a harness login', () => {
  const third = ['https://mcp.linear.app/authorize', 'https://auth.example.com/oauth/authorize', 'https://mcp.linear.app/oauth/authorize'];
  const base = { code: '', expires_at: exp, round: 1, rounds: 1 };
  for (const kind of ['claude', 'codex', 'kimi']) for (const url of third) assert.equal(authOf({ ...base, kind, url }), null, kind + ' ' + url);
  // positive controls: the official hosts still pass, with no `name` / `host` added to their result
  const c = authOf({ ...base, kind: 'claude', url: 'https://claude.ai/oauth/authorize?code=true' });
  assert.deepEqual(Object.keys(c), ['kind', 'url', 'code', 'expires_at', 'round', 'rounds']);
  assert.ok(authOf({ ...base, kind: 'codex', url: 'https://auth.openai.com/codex/device', code: 'ABCD-1234' }));
  assert.ok(authOf({ ...base, kind: 'kimi', url: 'https://www.kimi.com/code/authorize' }));
  // an unknown kind, or 'MCP' spelled differently, is not the mcp branch
  for (const kind of ['MCP', 'mcp ', 'oauth', undefined]) assert.equal(authOf({ ...mcpAuth(), kind }), null, String(kind));
});

test('loginOf / carry: a valid `mcp` name rides along; an invalid one is ignored and the old shape stays byte-identical', () => {
  const hex = 'ab'.repeat(8);
  assert.deepEqual(SH.loginOf({ login: { agent: 'claude', why: 'not_logged_in', health: hex, mcp: 'linear' } }), { agent: 'claude', why: 'not_logged_in', health: hex, mcp: 'linear' });
  assert.deepEqual(SH.loginOf({ card: { login: { agent: 'claude', health: 'mcp', mcp: 'my-server_2.prod' } } }), { agent: 'claude', why: 'not_logged_in', health: 'mcp', mcp: 'my-server_2.prod' });
  for (const mcp of ['', '-x', 'a b', 'a'.repeat(65), 7, null, ['x']]) {
    assert.deepEqual(SH.loginOf({ login: { agent: 'claude', why: 'expired', health: hex, mcp } }), { agent: 'claude', why: 'expired', health: hex }, JSON.stringify(mcp));
    // the literal tag "mcp" is only a tag together with a valid name: otherwise the plain sheet route (no health) as before
    assert.deepEqual(SH.loginOf({ login: { agent: 'claude', why: 'expired', health: 'mcp', mcp } }), { agent: 'claude', why: 'expired' }, JSON.stringify(mcp));
  }
  assert.deepEqual(SH.loginOf({ login: { agent: 'claude', why: 'expired', mcp: 'linear' } }), { agent: 'claude', why: 'expired' }, 'no tag → no notice route, no name');
  assert.deepEqual(SH.carry({ login: { agent: 'claude', why: 'expired', health: 'mcp', mcp: 'linear' } }), { login: { agent: 'claude', why: 'expired', health: 'mcp', mcp: 'linear' } });
  assert.deepEqual(SH.carry({ login: { agent: 'claude', why: 'expired', health: hex, mcp: 'bad name' } }), { login: { agent: 'claude', why: 'expired', health: hex } });
});

function chatheal() {
  const opened = [], sheets = [];
  const ctx = vm.createContext({ document: doc, t: fmt, loginOf: SH.loginOf, termhook: { isOpen: () => false }, ownerInput: () => false,
    openNotice: (...a) => opened.push(a), openLogin: (...a) => sheets.push(a), onChange() {}, queueOf: () => null, flowState: () => ({ st: 'idle' }) });
  vm.runInContext(src('../public/js/chatheal.js') + ';globalThis.api={paint};', ctx);
  return { opened, sheets, paint: (p) => { const box = new Node('div'); const H = { pages: () => [p], repaint() {}, live: () => true }; const drew = ctx.api.paint(box, p, H); return { drew, box, btn: walk(box).find((n) => n.tag === 'button') }; } };
}

test('chatheal: an mcp hint reads 「授权「{name}」」 and opens the same notice route with notice id + tag only', () => {
  const C = chatheal(), hex = 'cd'.repeat(8);
  const r = C.paint({ id: 41, card: { login: { agent: 'claude', why: 'not_logged_in', health: hex, mcp: 'linear' } } });
  assert.equal(r.drew, true); assert.equal(r.btn.textContent, 'p0312.mcp.btn{"name":"linear"}');
  assert.equal(r.btn.dataset.loginBtn, 'claude'); assert.equal(r.btn.dataset.loginMcp, 'linear'); assert.equal(r.btn.attrs['data-aj-owner'], 'aj-recovery');
  r.btn.on.click();
  assert.deepEqual(C.opened, [['claude', 41, hex]]); assert.deepEqual(C.sheets, []);
  const r2 = C.paint({ id: 42, login: { agent: 'claude', health: 'mcp', mcp: 'notion' } });
  assert.equal(r2.btn.textContent, 'p0312.mcp.btn{"name":"notion"}'); r2.btn.on.click();
  assert.deepEqual(C.opened.at(-1), ['claude', 42, 'mcp']);
  // invalid name → the plain button, unchanged behaviour
  const r3 = C.paint({ id: 43, login: { agent: 'claude', health: hex, mcp: '../etc' } });
  assert.equal(r3.btn.textContent, 'p0269.login.btn'); assert.equal(r3.btn.dataset.loginMcp, undefined);
  r3.btn.on.click(); assert.deepEqual(C.opened.at(-1), ['claude', 43, hex]);
  const r4 = C.paint({ id: 44, login: { agent: 'claude', why: 'expired' } });
  assert.equal(r4.btn.textContent, 'p0269.login.btn'); r4.btn.on.click(); assert.deepEqual(C.sheets, [['claude', 'expired']]);
});

function rescue() {
  const nodes = new Map(), sent = [], reopened = [];
  for (const id of ['ar-list', 'ar-flow', 'acct-flow', 'ar-msg']) { const n = new Node('div'); n.id = id; nodes.set(id, n); }
  const ctx = vm.createContext({ Date, URL, document: doc, localStorage: { getItem: () => '' }, notify() {}, t: fmt, fillText: (n, s) => { n.textContent = s; }, el: (id) => nodes.get(id),
    copyable() {}, copyNow() {}, reopenAuth: () => reopened.push(1), authOf, MCP_NAME, ask1: async (m) => { sent.push(m); return { t: 'auth_res', ok: true }; }, isReady: () => true,
    setInterval: () => 0, clearInterval() {}, clearTimeout() {}, setTimeout: () => 0, loginSheet() {}, relayKeys: { unmount() {}, loadRelay: async () => {} } });
  vm.runInContext(src('../public/js/authrescue.js') + ';globalThis.api={onPush};', ctx);
  const box = () => nodes.get('ar-flow');
  return { sent, reopened, box, push: (flow) => ctx.api.onPush({ view: { harnesses: [{ kind: 'claude', label: 'Claude Code', installed: true, state: 'ok' }], flow } }),
    text: () => box().textContent, anchors: () => anchors(box()), buttons: () => walk(box()).filter((n) => n.tag === 'button') };
}
const mcpFlow = (over = {}) => ({ kind: 'claude', route: 'mcp', mcp: 'linear', stage: 'url', url: mcpAuth().url, expires_at: exp, round: 1, rounds: 1, ...over });

test('authrescue: route mcp shows its own title, both steps with the host, the host-named link, 「填写」, countdown and cancel', () => {
  const R = rescue(); R.push(mcpFlow());
  const text = R.text();
  assert.match(text, /p0312\.mcp\.flowTitle\{"name":"linear"\}/);
  assert.match(text, /p0312\.mcp\.step1\{"host":"mcp\.linear\.app"\}/);
  assert.match(text, /p0312\.mcp\.step2/);
  assert.doesNotMatch(text, /ar\.flowTitle|ar\.urlStep1|ar\.urlStep2|ar\.openCard|ar\.openLink/);
  const [a] = R.anchors();
  assert.equal(R.anchors().length, 1); assert.equal(a.href, mcpAuth().url); assert.equal(a.textContent, 'p0312.mcp.open{"host":"mcp.linear.app"}');
  assert.equal(a.target, '_blank'); assert.equal(a.rel, 'noopener noreferrer');
  const labels = R.buttons().map((b) => b.textContent);
  assert.deepEqual(labels, ['ar.copy', 'p0312.mcp.fill', 'ar.cancel']);
  R.buttons().find((b) => b.textContent === 'p0312.mcp.fill').on.click(); assert.equal(R.reopened.length, 1);
  R.buttons().find((b) => b.textContent === 'ar.cancel').on.click(); assert.equal(JSON.stringify(R.sent.at(-1)), '{"t":"auth_cancel"}');
  assert.match(text, /ar\.urlLeft/, 'countdown line');
  // a third-party host on a non-mcp claude flow is still refused (R-0051 W8)
  const W = rescue(); W.push({ ...mcpFlow(), route: undefined }); assert.deepEqual(W.anchors(), []);
  const W2 = rescue(); W2.push({ ...mcpFlow(), route: 'setup_token' }); assert.deepEqual(W2.anchors(), []);
});

test('authrescue: route mcp with a bad url or name never draws a link; starting shows the name; the url is read once', () => {
  for (const over of [{ url: 'http://mcp.linear.app/a' }, { url: 'https://u@mcp.linear.app/a' }, { url: 'https://mcp.linear.app/a#x' }, { url: 'javascript:alert(1)' },
    { mcp: 'bad name' }, { mcp: undefined }, { url: 'https://mcp.linear.app/' + 'x'.repeat(8200) }]) {
    const R = rescue(); R.push(mcpFlow(over));
    assert.deepEqual(R.anchors(), [], JSON.stringify(over)); assert.doesNotMatch(R.text(), /p0312\.mcp\.open|p0312\.mcp\.fill/);
  }
  const bad = rescue(); bad.push(mcpFlow({ mcp: 'bad name' })); assert.doesNotMatch(bad.text(), /p0312\.mcp\.flowTitle/);
  const S = rescue(); S.push({ kind: 'claude', route: 'mcp', mcp: 'linear', stage: 'starting' });
  assert.match(S.text(), /p0312\.mcp\.flowTitle\{"name":"linear"\}/); assert.match(S.text(), /ar\.stStarting/); assert.match(S.text(), /ar\.cancel/);
  // the anchor carries the vetted URL even if the flow object changes it after the check
  const R = rescue(); const f = mcpFlow(); let reads = 0; const url = f.url;
  Object.defineProperty(f, 'url', { get: () => (++reads > 1 ? 'javascript:alert(1)' : url), enumerable: true });
  R.push(f); assert.ok(R.anchors().length === 1 && R.anchors().every((a) => a.href === url));
});

test('secret card: paintAuth draws the mcp variant (host-named link, mcp steps); the claude card is unchanged', () => {
  const ctx = vm.createContext({ document: doc, URL, t: fmt, copyNow: async () => true });
  vm.runInContext(src('../public/js/authcard.js') + ';globalThis.api={authOf,paintAuth};', ctx);
  const box = new Node('section');
  ctx.api.paintAuth(box, ctx.api.authOf(mcpAuth()));
  assert.equal(box.hidden, false);
  const text = box.textContent;
  assert.match(text, /p0312\.mcp\.step1\{"host":"mcp\.linear\.app"\}/); assert.match(text, /p0312\.mcp\.cardStep/);
  assert.doesNotMatch(text, /ar\.urlStep1|ar\.cardStep|ar\.openLink/);
  const [a] = anchors(box); assert.equal(a.href, mcpAuth().url); assert.equal(a.textContent, 'p0312.mcp.open{"host":"mcp.linear.app"}');
  assert.equal(a.attrs['data-aj-owner'], 'aj-action'); assert.equal(a.className, 'aj-action aj-action--primary');
  assert.equal(walk(box).filter((n) => n.className === 'arcode').length, 0, 'no code row');
  const c = new Node('section');
  ctx.api.paintAuth(c, ctx.api.authOf({ kind: 'claude', url: 'https://claude.ai/oauth/authorize?x=1', code: '', expires_at: exp, round: 1, rounds: 3 }));
  assert.match(c.textContent, /ar\.urlStep1/); assert.match(c.textContent, /ar\.cardStep/); assert.equal(anchors(c)[0].textContent, 'ar.openLink');
  const none = new Node('section'); ctx.api.paintAuth(none, ctx.api.authOf(mcpAuth({ url: 'http://x.example/' }))); assert.equal(none.hidden, true);
});

test('both dictionaries carry the p0312.mcp keys with the same placeholders; zh source = polished = override', () => {
  const read = (f) => JSON.parse(readFileSync(new URL('../i18n/' + f, import.meta.url), 'utf8'));
  const zh = read('web.zh.json'), en = read('web.en.json'), srcZh = read('web.zh.src.json'), ov = read('web.zh.override.json');
  const keys = ['btn', 'flowTitle', 'step1', 'step2', 'open', 'fill', 'cardStep'].map((k) => 'p0312.mcp.' + k);
  const ph = (s) => (s.match(/\{\w+\}/g) || []).sort().join();
  for (const k of keys) {
    assert.ok(zh[k] && en[k], k); assert.equal(ph(zh[k]), ph(en[k]), k); assert.equal(srcZh[k], zh[k], k); assert.equal(ov[k], zh[k], k);
    assert.doesNotMatch(zh[k] + en[k], /试用|trial/i, k);
  }
  assert.equal(zh['p0312.mcp.btn'], '授权「{name}」'); assert.equal(en['p0312.mcp.btn'], 'Authorize {name}');
  assert.equal(en['p0312.mcp.open'], 'Open the sign-in page at {host}');
  // 「填写」 in step 2 is the real label of the flow box's button
  assert.ok(zh['p0312.mcp.step2'].includes('「' + zh['p0312.mcp.fill'] + '」')); assert.ok(en['p0312.mcp.step2'].includes('“' + en['p0312.mcp.fill'] + '”'));
});
