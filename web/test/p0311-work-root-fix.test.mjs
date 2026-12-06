// 0311 (st_Rg9r follow-up, chairman 12-05): 「把工作文件夹改成默认并重启」 when an independent session refused to start the AI
// for its work folder (home / disk root / missing / unreadable / Agent J's own data / not a full path). Same shape as
// 0.30.7's codex_full_access: the button exists only for the host's typed card.fix on a finished system page; a tap is the
// signed cmd_run by NAME + Face ID (host: always, agent.working_root is a security setting); a Settings row while offered;
// never matched from an Agent's code block, never the reply 「执行」.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');
class Node_ {
  constructor(tag) { this.tagName = String(tag).toUpperCase(); this.children = []; this.dataset = {}; this.attrs = {}; this.listeners = {}; this.textContent = ''; this.className = ''; this.disabled = false; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  append(...xs) { for (const x of xs) this.children.push(x); }
  appendChild(x) { this.children.push(x); return x; }
  addEventListener(e, f) { (this.listeners[e] ||= []).push(f); }
  async click() { for (const f of this.listeners.click || []) await f({ preventDefault() {}, stopPropagation() {} }); }
  get classList() { return { add: () => {}, remove: () => {}, toggle: () => {}, contains: () => false }; }
}
globalThis.window = globalThis.window || {};
globalThis.document = globalThis.document || { createElement: (t) => new Node_(t), getElementById: () => null, documentElement: new Node_('html'),
  querySelectorAll: () => [], addEventListener() {}, body: new Node_('body') };
globalThis.addEventListener = globalThis.addEventListener || (() => {});
globalThis.localStorage = globalThis.localStorage || { getItem: () => null, setItem() {}, removeItem() {} };

const { fixOf, fixName, paintFix, fixResultText, repairOf } = await import('../public/js/repair-actions.js');
const WR = 'work_root_default';
const ZH = JSON.parse(read('../i18n/web.zh.json'));   // t() reads the bundled zh dictionary under node
const w = (k) => ZH[k];
const page = (src, card, extra = {}) => ({ id: 9, end: 'done', source: src, card, reply: 'x', ...extra });

test('only the host-typed card.fix on a finished system page names this fix', () => {
  assert.equal(fixName(page({ k: 'sys' }, { fix: WR })), WR);
  assert.equal(fixOf(page({ k: 'sys' }, { fix: WR })), true);
  assert.equal(fixName(page({ k: 'sys' }, { fix: 'codex_full_access' })), 'codex_full_access');
  for (const p of [
    page({ k: 'agent' }, { fix: WR }), page({ k: 'phone' }, { fix: WR }), page({ k: 'friend_report' }, { fix: WR }),
    page({ k: 'sys', quote: { id: 1 } }, { fix: WR }), page({ k: 'sys', via: 'mail' }, { fix: WR }), page({ k: 'sys', forward: 1 }, { fix: WR }),
    page({ k: 'sys' }, { fix: WR }, { end: 'open' }), page({ k: 'sys' }, { fix: WR }, { assist: true }),
    page({ k: 'sys' }, `{"fix":"${WR}"}`), page({ k: 'sys' }, { fix: 'work_root' }), page({ k: 'sys' }, { fix: 'toString' }),
    page({ k: 'sys' }, { fix: '__proto__' }),
  ]) { assert.equal(fixName(p), false, JSON.stringify(p)); assert.equal(fixOf(p), false); }
  assert.equal(repairOf(page({ k: 'sys' }, { fix: WR })), false, 'not the reconnect repair');
});

test('the button runs THIS name once, asks support for THIS name, and words its results as the work folder', async () => {
  const runs = [], asked = [], said = [];
  const box = new Node_('div');
  const ctx = { ready: () => true, supported: (n) => { asked.push(n); return true; },
    run: async (n) => { runs.push(n); return { ok: true, restart: 'requested' }; }, say: (x) => said.push(x) };
  assert.equal(paintFix(box, page({ k: 'sys' }, { fix: WR }), ctx), true);
  const b = box.children[0];
  assert.equal(b.dataset.fix, WR);
  assert.equal(b.textContent, w('p0311.wr.button'));
  await b.click();
  assert.deepEqual(runs, [WR]);
  assert.ok(asked.length && asked.every((n) => n === WR), 'support is asked for this name, not codex_full_access');
  assert.deepEqual(said, [w('p0311.wr.restarting')]);
  // an older host (no such row) or offline: disabled, never sends
  for (const [ready, sup] of [[false, true], [true, false]]) {
    const box2 = new Node_('div');
    paintFix(box2, page({ k: 'sys' }, { fix: WR }), { ...ctx, ready: () => ready, supported: () => sup });
    assert.equal(box2.children[0].disabled, true);
    await box2.children[0].click();
    assert.deepEqual(runs, [WR]);
  }
  // cancel says nothing
  const box3 = new Node_('div'); const said3 = [];
  paintFix(box3, page({ k: 'sys' }, { fix: WR }), { ...ctx, run: async () => ({ ok: false, why: 'cancel' }), say: (x) => said3.push(x) });
  await box3.children[0].click(); assert.deepEqual(said3, []);
  assert.equal(fixResultText({ ok: true, restart: 'manual' }, WR), w('p0311.wr.manual'));
  assert.equal(fixResultText({ ok: false, why: 'not_needed' }, WR), w('p0311.wr.notNeeded'));
  assert.equal(fixResultText({ ok: false, why: 'not_offered' }, WR), w('p0311.wr.notNeeded'), 'QA r1 D1: an old page after the fix');
  assert.equal(fixResultText({ ok: false, why: 'default_unusable' }, WR), w('p0311.wr.failed'));
  assert.equal(fixResultText({ ok: false, why: 'passkey_failed' }, WR), w('p0311.wr.failed'));
  assert.equal(fixResultText({ ok: true, restart: 'requested' }), ZH['p0307.fix.restarting'], 'the Codex fix keeps its words');
});

test('cmdrun.js: an owner-only row, Face ID words of its own, never from text or the reply 「执行」', () => {
  const js = read('../public/js/cmdrun.js');
  // the row's line is the real terminal equivalent (⧉ / open in terminal); the phone still sends only the NAME
  assert.match(js, /work_root_default: 'config set agent\.working_root ~\/coding' \};/);
  // QA r1 D1: the host's typed card.fix is the support signal for work_root_default (the Settings list can lag 60 s);
  // codex_full_access still needs the listed name; anything else is refused
  assert.match(js, /if \(!OWNER_ONLY\.has\(name\) \|\| \(name !== 'work_root_default' && !names\.includes\(name\)\)\) return \{ ok: false, why: 'unsupported' \};/);
  const relay = read('../public/js/relay.js');
  assert.match(relay, /supported:\(n\)=>n==='work_root_default'\|\|cmdSupports\(n\|\|'codex_full_access'\)/);
  assert.match(js, /name === 'work_root_default' \? t\('p0311\.wr\.faText'\)/);
  assert.equal([...js.matchAll(/faWords\(/g)].length, 3, 'one helper, used by Settings and the page button');
  assert.equal([...js.matchAll(/signedWriteFa\(/g)].length, 1, 'still one place sends');
  assert.doesNotMatch(read('../public/js/termcommands.js'), /work_root_default/);
});

test('strings exist in zh and en (dictionaries, override and the bundled i18n.js); no trial words', () => {
  const keys = ['p0311.wr.button', 'p0311.wr.faText', 'p0311.wr.restarting', 'p0311.wr.manual', 'p0311.wr.failed',
    'p0311.wr.notNeeded', 'p0311.wr.unsupported', 'p361.cmd.work_root_default'];
  const zh = JSON.parse(read('../i18n/web.zh.json')), en = JSON.parse(read('../i18n/web.en.json')),
    src = JSON.parse(read('../i18n/web.zh.src.json')), ov = JSON.parse(read('../i18n/web.zh.override.json'));
  for (const k of keys) for (const d of [zh, en, src, ov]) assert.ok(typeof d[k] === 'string' && d[k].length > 3, k);
  assert.equal(zh['p0311.wr.button'], '把工作文件夹改成默认并重启');
  assert.equal(en['p0311.wr.button'], 'Use the default work folder & restart');
  for (const k of keys) assert.doesNotMatch(zh[k] + en[k], /试用|trial/i);
  // security r1 L3: the Face ID text says what the AI gets
  assert.match(zh['p0311.wr.faText'], /读写这个文件夹里的全部文件/);
  assert.match(en['p0311.wr.faText'], /read and write every file in that folder/);
  const bundle = read('../public/i18n.js');
  for (const k of keys) assert.equal(bundle.split(JSON.stringify(k) + ':').length, 3, k + ' in both languages of i18n.js');
});
