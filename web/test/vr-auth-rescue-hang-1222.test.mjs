// vr-auth-rescue-hang-1222 (chairman 12-22 13:12: 「正在重新登录 Claude Code … 停留了快一分钟了」): the page never spins without an end, a
// failure keeps its reason and 「重试」, a run the restarted service forgot is said, and the earlier switch can go on.
// Drives the live js/authrescue.js with a stand-in DOM and clock.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
globalThis.window ??= {};
const {authOf} = await import('../public/js/authcard.js');
const zh = JSON.parse(readFileSync(new URL('../i18n/web.zh.json', import.meta.url), 'utf8')), en = JSON.parse(readFileSync(new URL('../i18n/web.en.json', import.meta.url), 'utf8'));

function fixture() {
  const nodes = new Map(), sent = [], ticks = [], said = [], clock = {now: 1_800_000_000_000};
  class Node {
    constructor(tag) { this.tag = tag; this.children = []; this.dataset = {}; this.on = {}; this.classList = {toggle() {}}; }
    setAttribute() {} append(...xs) { this.children.push(...xs); } replaceChildren(...xs) { this.children = [...xs]; this.text = ''; }
    addEventListener(k, f) { this.on[k] = f; } getClientRects() { return []; }
    get textContent() { return this.text || this.children.map((x) => x.textContent || '').join(' '); }
    set textContent(x) { this.text = x; }
  }
  for (const id of ['ar-list', 'ar-flow', 'acct-flow', 'ar-msg']) nodes.set(id, new Node('div'));
  class Clock extends Date { static now() { return clock.now; } }
  const ctx = vm.createContext({Date: Clock, URL, document: {createElement: (t) => new Node(t), createTextNode: (s) => { const n = new Node('#text'); n.textContent = s; return n; }, addEventListener() {}},
    localStorage: {getItem: () => ''}, notify() {}, t: (k, v) => k + (v?.h ? ':' + v.h : ''), fillText: (n, s) => { n.textContent = s; }, el: (id) => nodes.get(id), copyable() {}, copyNow() {}, reopenAuth() {}, authOf,
    ask1: async (m) => { sent.push(JSON.parse(JSON.stringify(m))); return {t: 'auth_res', ok: true}; }, isReady: () => true, setInterval: (f) => ticks.push(f), clearInterval: (i) => { if (i) ticks[i - 1] = null; }, clearTimeout() {}, setTimeout: () => 0, loginSheet() {}, relayKeys: {unmount() {}}});
  const source = readFileSync(new URL('../public/js/authrescue.js', import.meta.url), 'utf8').replace(/^import .*;.*$/mg, '').replace(/^export /mg, '');
  vm.runInContext(source + ';globalThis.api={onPush,close,configure,onReady,STALL_MS};', ctx);
  ctx.api.configure({resumeSwitch: (label) => said.push(label)});
  const all = (n, out = []) => { for (const c of n?.children || []) { out.push(c); all(c, out); } return out; };
  const button = (id, label) => all(nodes.get(id)).find((n) => n.tag === 'button' && n.textContent === label);
  return {sent, said, api: ctx.api, push: (flow, extra = {}, row = {}) => ctx.api.onPush({view: {harnesses: [{kind: 'claude', label: 'Claude Code', installed: true, state: 'login', routes: [], ...row}], flow, ...extra}}),
    text: (id) => nodes.get(id).textContent, button, later: (ms) => { clock.now += ms; for (const f of [...ticks]) f?.(); }};
}
const starting = {kind: 'claude', route: 'setup_token', stage: 'starting'};

test('a start that never answers stops spinning: a reason, 重试 (cancel, then the same route) and 取消', async () => {
  const f = fixture(); f.push(starting);
  f.later(f.api.STALL_MS.starting - 1000);
  assert.match(f.text('ar-flow'), /ar\.stStarting/); assert.doesNotMatch(f.text('ar-flow'), /ar\.stalled/);
  f.push(starting);                                     // the 5 s poll repeats the same stage: the clock keeps running
  f.later(1000);
  assert.match(f.text('ar-flow'), /ar\.stalled/); assert.doesNotMatch(f.text('ar-flow'), /ar\.stStarting/);
  assert.ok(f.button('ar-flow', 'ar.cancel'));
  await f.button('ar-flow', 'ar.retry').on.click();
  assert.deepEqual(f.sent.map((m) => [m.t, m.kind, m.route]), [['auth_cancel', undefined, undefined], ['auth_start', 'claude', 'setup_token']]);
});

test('verifying has its own, longer limit; a new stage starts a new count', () => {
  const f = fixture(); f.push(starting); f.later(90000);
  f.push({...starting, stage: 'verifying'}); f.later(90000);
  assert.match(f.text('ar-flow'), /ar\.verifying/);
  f.later(f.api.STALL_MS.verifying);
  assert.match(f.text('ar-flow'), /ar\.stalled/);
});

test('waiting for the owner (url) is not a stall', () => {
  const f = fixture(); f.push({...starting, stage: 'url', url: 'https://claude.ai/oauth/authorize?code=true&client_id=x', expires_at: 2000000000});
  f.later(9e6); assert.doesNotMatch(f.text('ar-flow'), /ar\.stalled/);
});

test('a failed run leaves its reason and 重试 on the row, by the route the host named and no other', () => {
  const f = fixture(); f.push(starting);
  f.push(null, {}, {last: {result: 'failed', why: 'start_failed', route: 'setup_token'}});
  assert.match(f.text('ar-list'), /ar\.lastFail/);
  f.button('ar-list', 'ar.retry').on.click();
  assert.deepEqual([f.sent.at(-1).t, f.sent.at(-1).route], ['auth_start', 'setup_token']);
  for (const last of [{result: 'failed', why: 'start_failed'}, {result: 'failed', why: 'x', route: 'mcp'}, {result: 'recovered', route: 'setup_token'}]) {
    f.push(null, {}, {last}); assert.equal(f.button('ar-list', 'ar.retry'), undefined, JSON.stringify(last));
  }
});

test('a restarted service forgets the run: the page asks again, drops the spinner and says so', () => {
  const f = fixture(); f.push(starting); f.api.onReady();
  assert.equal(f.sent.at(-1).t, 'auth_get');
  f.push(null);
  assert.doesNotMatch(f.text('ar-flow'), /ar\.stStarting/); assert.equal(f.text('ar-msg'), 'ar.interrupted');
  f.push({...starting, route: 'paste', stage: 'paste'}); assert.equal(f.text('ar-msg'), '');   // a newer run: the old notice goes
  const g = fixture(); g.push(null); g.api.onReady(); assert.equal(g.sent.length, 0);   // nothing running: no request
});

test('继续切换 only on the harness the host names; the tap hands over its label', () => {
  const f = fixture(); f.push(null, {resume_switch: 'claude'}, {state: 'ok'});
  f.button('ar-list', 'ar.resumeGo:Claude Code').on.click(); assert.deepEqual(f.said, ['Claude Code']);
  f.push(null, {resume_switch: 'codex'}, {state: 'ok'}); assert.equal(f.button('ar-list', 'ar.resumeGo:Claude Code'), undefined);
});

test('every reason the host can send has its own words in both languages', () => {
  for (const k of ['start_failed', 'start_timeout', 'bad_link', 'verify_timeout', 'internal'].map((x) => 'ar.why.' + x).concat('ar.retry', 'ar.stalled', 'ar.interrupted', 'ar.resumeNote', 'ar.resumeGo', 'ar.resumeSay', 'acct.deletedLeft', 'acct.delKept'))
    for (const d of [zh, en]) assert.ok(d[k]?.trim(), k);
});
