// R-0104 (chairman 12-11): the queue panel's wait line says WHY messages wait — 「主对话正在做「…」，已等 N 分钟」 — when the
// page knows the turn the Agent is on, keeps 「上一件还在做…」 when it does not, and shows while the Agent works even before the
// host sent a waited_s (counted from when the page first saw the queued row). Node units against a minimal DOM; the real page
// against fakehost.mjs with before / after shots is reports/qa/r0104/web/r0104-queue-shots.mjs.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

class El {
  constructor(tag){ this.tagName = String(tag).toUpperCase(); this.kids = []; this.attrs = {}; this.dataset = {}; this.hidden = false; this.disabled = false; this.on = {}; this._t = null; this.open = false; this.style = {};
    this.classList = {add(){}, remove(){}, toggle(){}, contains(){ return false; }}; this.htmlWrites = 0; }
  append(...n){ this.kids.push(...n); } appendChild(n){ this.kids.push(n); return n; } replaceChildren(...n){ this.kids = n; this._t = null; }
  setAttribute(k, v){ this.attrs[k] = String(v); } getAttribute(k){ return k in this.attrs ? this.attrs[k] : null; } removeAttribute(k){ delete this.attrs[k]; }
  addEventListener(e, f){ (this.on[e] ||= []).push(f); } removeEventListener(){}
  get textContent(){ return this._t !== null ? this._t : this.kids.map(k => k.textContent).join(''); } set textContent(v){ this.kids = []; this._t = String(v); }
  set innerHTML(v){ this.htmlWrites++; this._t = String(v); } get innerHTML(){ return this._t ?? ''; }
  insertAdjacentHTML(){ this.htmlWrites++; }
  querySelector(){ return (this._q ||= new El('span')); } querySelectorAll(){ return []; }
  closest(){ return null; } showModal(){ this.open = true; } close(){ this.open = false; }
  getBoundingClientRect(){ return {left: 0, right: 0, top: 0, bottom: 0}; }
}
const ids = new Map();
const byId = id => { if (!ids.has(id)) ids.set(id, new El('div')); return ids.get(id); };
globalThis.addEventListener = () => {}; globalThis.removeEventListener = () => {}; globalThis.window = globalThis;
globalThis.document = {getElementById: byId, createElement: t => new El(t), createElementNS: (ns, t) => Object.assign(new El(t), {ns}), addEventListener(){}, removeEventListener(){},
  documentElement: new El('html'), body: new El('body'), querySelector: () => null, querySelectorAll: () => [], visibilityState: 'visible'};

const selfheal = await import('../public/js/selfheal.js');
const panel = await import('../public/js/owner-queue.js');
const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');
const dict = f => JSON.parse(read('../i18n/' + f));
const zh = dict('web.zh.json'), en = dict('web.en.json');
const say = (d, [key, vars]) => d[key].replace(/\{(\w+)\}/g, (m, k) => (k in vars ? String(vars[k]) : m));
const turn = source => ({id: 41, end: 'open', source});
const LONG = '帮我把这个仓库\n\n  从头到尾   重构一遍，顺便把所有测试都跑一遍再告诉我结果';

test('R-0104 label: the running turn\'s words, whitespace collapsed, cut to 24 characters with …', () => {
  const label = selfheal.runningLabel(turn({k: 'phone', text: LONG}), '附件');
  assert.equal(Array.from(label).length, 24);
  assert.ok(label.endsWith('…'));
  assert.ok(!/\s{2}|\n/.test(label), 'whitespace collapsed');
  assert.equal(label, '帮我把这个仓库 从头到尾 重构一遍，顺便把所有…');
  assert.equal(selfheal.runningLabel(turn({text: '  整理  会议记录 '})), '整理 会议记录', 'short words stay whole');
  assert.equal(selfheal.runningLabel(turn({text: '😀'.repeat(30)})).length, 23 * 2 + 1, 'never splits a surrogate pair');
  // attachment name, then the attachment word; nothing known → ''
  assert.equal(selfheal.runningLabel(turn({text: '', att: [{name: 'report  2026.pdf'}]}), '附件'), 'report 2026.pdf');
  assert.equal(selfheal.runningLabel(turn({att: [{mime: 'image/png'}]}), '附件'), '附件');
  for (const p of [null, undefined, {id: 1}, turn(null), turn({k: 'phone'}), turn({text: '   '}), turn({att: []})]) assert.equal(selfheal.runningLabel(p, '附件'), '', JSON.stringify(p));
});

test('R-0104 line: known running turn names it; unknown keeps the old wording exactly', () => {
  const now = 1_000_000_000;
  const label = selfheal.runningLabel(turn({text: LONG}));
  const known = selfheal.queueWait({id: 7, q: {waited: 300, stuck: false}, at: 0, working: true, label}, now);
  assert.equal(say(zh, known), `主对话正在做「${label}」，已等 5 分钟`);
  assert.equal(say(en, known), `Main conversation is working on “${label}” · waiting 5 min`);
  const less = selfheal.queueWait({id: 8, q: {waited: 20, stuck: false}, at: 0, working: true, label}, now);
  assert.equal(say(zh, less), `主对话正在做「${label}」，已等不到 1 分钟`);
  assert.equal(say(en, less), `Main conversation is working on “${label}” · waiting under a minute`);
  const unknown = selfheal.queueWait({id: 9, q: {waited: 180, stuck: false}, at: 0, working: true, label: ''}, now);
  assert.deepEqual(unknown, selfheal.prevText(180));
  assert.equal(say(zh, unknown), '上一件还在做，已等 3 分钟');
  assert.equal(say(en, unknown), 'Previous task still running · waiting 3 min');
  assert.equal(say(zh, selfheal.queueWait({id: 10, q: {waited: 5}, working: false, label: ''}, now)), '上一件还在做，已等不到 1 分钟');
});

test('R-0104 line: shows while the Agent works even without the host\'s waited_s (counted from first sight of the row)', () => {
  const now = 2_000_000_000;
  const at = now - 125_000;
  assert.equal(say(zh, selfheal.queueWait({id: 11, q: null, at, working: true, label: '整理会议记录'}, now)), '主对话正在做「整理会议记录」，已等 2 分钟');
  assert.equal(say(zh, selfheal.queueWait({id: 11, q: null, at, working: true, label: ''}, now)), '上一件还在做，已等 2 分钟');
  assert.equal(say(en, selfheal.queueWait({id: 11, q: null, at: now - 1000, working: true, label: 'x'}, now)), 'Main conversation is working on “x” · waiting under a minute');
  // not working and no host count → no line (today's behaviour)
  assert.equal(selfheal.queueWait({id: 11, q: null, at, working: false, label: 'x'}, now), null);
  assert.equal(selfheal.queueWait({id: 11, q: null, at: undefined, working: true, label: 'x'}, now), null);
  // the host's count wins over the page's first sight
  assert.equal(say(zh, selfheal.queueWait({id: 12, q: {waited: 600}, at: now - 5000, working: true, label: 'x'}, now)), '主对话正在做「x」，已等 10 分钟');
  // the page wires it: the running turn = activeTurn while open, the clock = the row's first-seen time
  const relay = read('../public/js/relay.js');
  assert.match(relay, /hist\.turns\.find\(x => x\.id === activeTurn && x\.end === "open"\)/);
  assert.match(relay, /selfheal\.queueWait\(\{\.\.\.busy, id: turn\?\.id \?\? q\.turn, q: watchdog, at: q\.at\}\)/);
});

test('R-0104 panel: the owner\'s words go in as text only, never markup', () => {
  const label = selfheal.runningLabel(turn({text: '<img src=x onerror=alert(1)> 把 <b>这个</b> 改了'}));
  const line = say(zh, selfheal.queueWait({id: 13, q: {waited: 90}, working: true, label}, 3_000_000_000));
  byId('ownerQueueDialog').open = true;
  panel.paintOwnerQueue([{turn: 14, drop: false, wait: line, source: 'phone', time: '12:00', text: 'next'}], true, false);
  const w = byId('ownerQueueWait');
  assert.equal(w.hidden, false);
  assert.equal(w.textContent, line);
  assert.ok(w.textContent.includes('<img src=x'), 'the angle brackets stay literal text');
  assert.equal(w.kids.length, 0);
  assert.equal(w.htmlWrites, 0, 'no innerHTML / insertAdjacentHTML');
  const src = read('../public/js/owner-queue.js');
  assert.ok(!/ownerQueueWait[\s\S]{0,120}innerHTML/.test(src));
});

test('R-0104 words: both languages in every source dictionary; no trial wording', () => {
  const want = {
    zh: {'r0104.queue.busy': '主对话正在做「{label}」，已等 {n} 分钟', 'r0104.queue.busyLess': '主对话正在做「{label}」，已等不到 1 分钟'},
    en: {'r0104.queue.busy': 'Main conversation is working on “{label}” · waiting {n} min', 'r0104.queue.busyLess': 'Main conversation is working on “{label}” · waiting under a minute'},
  };
  for (const [file, lang] of [['web.zh.src.json', 'zh'], ['web.zh.json', 'zh'], ['web.zh.override.json', 'zh'], ['web.en.json', 'en']]) {
    const d = dict(file);
    for (const [k, v] of Object.entries(want[lang])) { assert.equal(d[k], v, file + ' ' + k); assert.ok(!/试用|trial/i.test(v)); }
  }
  assert.equal(zh['p0269.queue.prevWaited'], '上一件还在做，已等 {n} 分钟', 'the old line is unchanged');
  assert.equal(en['p0269.queue.prevWaited'], 'Previous task still running · waiting {n} min');
});
