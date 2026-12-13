// st_oxUoy (paid ticket, Jarvis 12-12): a message of this phone's that waits behind a running task says why. The host sends
// `say_state {s: "held", stage, why}` (codes only, again when either changes); the page words them as one line under the row
// of the queue panel: 「排队中 · 等当前任务结束 · 这版 Codex 不支持插话」. An old host sends no held: the row stays as before.
// Node units against a minimal DOM; the real page against fakehost.mjs (Stop keeps the row, before / after shots) is
// test/oxuoy-held.mjs.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

class El {
  constructor(tag){ this.tagName = String(tag).toUpperCase(); this.kids = []; this.attrs = {}; this.dataset = {}; this.hidden = false; this.disabled = false; this.on = {}; this._t = null; this.open = false; this.style = {}; this.className = '';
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
const tr = d => k => { assert.ok(typeof d[k] === 'string', 'missing word ' + k); return d[k]; };
const line = (d, m) => selfheal.heldLine(selfheal.heldOf(m), tr(d));
const H = (stage, why) => ({t: 'say_state', sid: 'a'.repeat(22), s: 'held', stage, why});

test('oxUoy held: the brief\'s example line, both languages', () => {
  assert.equal(line(zh, H('waiting_turn_end', 'unsupported')), '排队中 · 等当前任务结束 · 这版 Codex 不支持插话');
  assert.equal(line(en, H('waiting_turn_end', 'unsupported')), 'Queued · waiting for the current task to finish · this Codex version can\'t take messages mid-task');
});

test('oxUoy held: every stage and every reason the host sends has its words', () => {
  const zhWant = {
    waiting_turn_end: '排队中 · 等当前任务结束', waiting_task: '排队中 · 等定时任务或工作流结束', waiting_queue: '排队中',
    transcribing: '正在转写', delivering: '正在送达', agent_unresponsive: '排队中 · Agent 没有响应'};
  const enWant = {
    waiting_turn_end: 'Queued · waiting for the current task to finish', waiting_task: 'Queued · waiting for a scheduled task or workflow to finish',
    waiting_queue: 'Queued', transcribing: 'Transcribing', delivering: 'Delivering', agent_unresponsive: 'Queued · the Agent isn\'t responding'};
  for (const [stage, w] of Object.entries(zhWant)) assert.equal(line(zh, H(stage, 'other')), w, stage);
  for (const [stage, w] of Object.entries(enWant)) assert.equal(line(en, H(stage, 'other')), w, stage);
  const whyZh = {
    behind_queue: '前面还有你的消息在排', no_turn: '当前任务此刻不能插话', turn_not_owner: '当前任务此刻不能插话',
    not_plain: '语音还在转写，或是命令，暂时不能插话', unsupported: '这版 Codex 不支持插话', refused: 'Codex 这次没接，稍后自动再试',
    gone: 'Codex 这次没接，稍后自动再试', timeout: 'Codex 没有确认收到这次插话', uncertain: 'Codex 没有确认收到这次插话',
    not_tried: '这个 Agent 不支持插话'};
  const whyEn = {
    behind_queue: 'your earlier messages are still ahead of it', no_turn: 'the current task can\'t take a message right now',
    turn_not_owner: 'the current task can\'t take a message right now', not_plain: 'a voice note still being transcribed, or a command, can\'t be added yet',
    unsupported: 'this Codex version can\'t take messages mid-task', refused: 'Codex didn\'t take it this time; it will try again by itself',
    gone: 'Codex didn\'t take it this time; it will try again by itself', timeout: 'Codex didn\'t confirm it got this message',
    uncertain: 'Codex didn\'t confirm it got this message', not_tried: 'this Agent can\'t take messages mid-task'};
  for (const [why, w] of Object.entries(whyZh)) assert.equal(line(zh, H('waiting_queue', why)), '排队中 · ' + w, why);
  for (const [why, w] of Object.entries(whyEn)) assert.equal(line(en, H('waiting_queue', why)), 'Queued · ' + w, why);
  // a stage that is not a wait leads with its own word
  assert.equal(line(zh, H('delivering', 'refused')), '正在送达 · Codex 这次没接，稍后自动再试');
  assert.equal(line(en, H('transcribing', 'not_plain')), 'Transcribing · a voice note still being transcribed, or a command, can\'t be added yet');
});

test('oxUoy held: other / unknown codes only show the stage; nothing known = no line (an old host\'s row unchanged)', () => {
  for (const why of ['other', 'isolation_pending', 'not_say', 'not_main', 'not_owner', 'state', 'no_such_code', '', null, undefined, 7, {}])
    assert.equal(line(zh, H('waiting_turn_end', why)), '排队中 · 等当前任务结束', String(why));
  assert.equal(line(zh, H('brand_new_stage', 'unsupported')), '排队中 · 这版 Codex 不支持插话', 'an unknown stage keeps the reason');
  assert.equal(line(zh, H('brand_new_stage', 'other')), '', 'nothing known: no line');
  for (const m of [null, undefined, {}, {t: 'say_state', s: 'held'}, H(undefined, undefined), H(42, 42), H('<b>x</b>', '<img src=x>')])
    assert.equal(selfheal.heldLine(selfheal.heldOf(m), tr(zh)), '', JSON.stringify(m));
  assert.equal(selfheal.heldLine(null, tr(zh)), '');
  assert.equal(selfheal.heldLine(undefined, tr(en)), '');
  // a held for another state never counts
  assert.equal(selfheal.heldOf({t: 'say_state', s: 'delivered', stage: 'waiting_turn_end', why: 'unsupported'}), null);
  // codes are kept as codes, never the host's free text
  assert.deepEqual(selfheal.heldOf(H('waiting_task', 'behind_queue')), {stage: 'waiting_task', why: 'behind_queue'});
  assert.deepEqual(selfheal.heldOf(H('waiting_task', 'x'.repeat(500))), {stage: 'waiting_task', why: null});
});

test('oxUoy held: the panel row shows the line as text only, under the message; no line = the row as before', () => {
  byId('ownerQueueDialog').open = true;
  const bad = '<img src=x onerror=alert(1)>';
  panel.paintOwnerQueue([
    {turn: 21, drop: false, wait: '', source: 'phone', time: '12:00', text: 'first', held: '排队中 · 等当前任务结束 · ' + bad},
    {turn: 22, drop: false, wait: '', source: 'phone', time: '12:01', text: 'second', held: ''},
    {turn: 23, drop: false, wait: '', source: 'phone', time: '12:02', text: 'third'},
  ], true, false);
  const rows = byId('ownerQueueList').kids;
  assert.equal(rows.length, 3);
  const notes = rows.map(r => r.kids.filter(k => k.className === 'queueHeld'));
  assert.equal(notes[0].length, 1, 'held row: one note');
  assert.equal(notes[0][0].tagName, 'P');
  assert.equal(notes[0][0].textContent, '排队中 · 等当前任务结束 · ' + bad, 'literal text');
  assert.equal(notes[0][0].htmlWrites, 0, 'no innerHTML');
  assert.equal(rows[0].kids.indexOf(notes[0][0]), 2, 'after the head and the message');
  assert.deepEqual(rows[1].kids.map(k => k.tagName), ['HEADER', 'P'], 'empty held: the row is exactly as before');
  assert.deepEqual(rows[2].kids.map(k => k.tagName), ['HEADER', 'P'], 'no held field (old host): the row is exactly as before');
  const src = read('../public/js/owner-queue.js');
  assert.ok(!/queueHeld[\s\S]{0,160}innerHTML/.test(src));
});

test('oxUoy held: the page keeps the host\'s held on this phone\'s queued send and words it into the panel row', () => {
  const relay = read('../public/js/relay.js');
  // held is handled before the "not one of mine" early return (a held that overtook its say_res is kept for it)
  const fn = relay.slice(relay.indexOf('export function onSayState'), relay.indexOf('function syncQueued'));
  assert.ok(fn.indexOf("m.s === 'held'") > 0 && fn.indexOf("m.s === 'held'") < fn.indexOf('if (!q)'), 'held handled before the early return');
  assert.match(fn, /selfheal\.heldOf\(m\)/);
  // held never removes the message from the queue: it is not delivered, cancelled, failed or done
  const heldBranch = fn.slice(fn.indexOf("m.s === 'held'"), fn.indexOf('if (!q)'));
  assert.ok(!/dequeue|withdrawn/.test(heldBranch), 'held never dequeues: ' + heldBranch);
  assert.match(relay, /held: selfheal\.heldLine\(holdOf\(q\), t\)/);
  // Stop (the panel's 「关闭上一条任务」, the menu's /stop) does not touch the queued list: only delivered / taken / cancelled /
  // failed / done (say_state), a settled page, or unpairing take a message off it
  const stop = relay.slice(relay.indexOf('function stopTurn(){'), relay.indexOf('function paintQueued(){'));
  assert.ok(!/queued|dequeue/.test(stop), 'stopTurn leaves the queue alone');
});

test('oxUoy held: words in every source dictionary, zh and en; no trial wording', () => {
  const keys = ['oxuoy.held.queued', 'oxuoy.held.stage.waiting_turn_end', 'oxuoy.held.stage.waiting_task', 'oxuoy.held.stage.transcribing',
    'oxuoy.held.stage.delivering', 'oxuoy.held.stage.agent_unresponsive', 'oxuoy.held.why.behind_queue', 'oxuoy.held.why.no_turn',
    'oxuoy.held.why.not_plain', 'oxuoy.held.why.unsupported', 'oxuoy.held.why.retry', 'oxuoy.held.why.uncertain', 'oxuoy.held.why.not_tried'];
  for (const [file, ref] of [['web.zh.src.json', zh], ['web.zh.json', zh], ['web.zh.override.json', zh], ['web.en.json', en]]) {
    const d = dict(file);
    for (const k of keys) { assert.equal(typeof d[k], 'string', file + ' ' + k); assert.equal(d[k], ref[k], file + ' ' + k); assert.ok(!/试用|trial/i.test(d[k]), k); }
  }
  for (const k of keys) assert.ok(!/[㐀-鿿]/.test(en[k]), 'en only English: ' + k);
  // the host inserts pictures and files now: not_plain = a voice note still being transcribed, or a command
  assert.ok(!/附件|file/i.test(zh['oxuoy.held.why.not_plain'] + en['oxuoy.held.why.not_plain']), 'not_plain never names files');
  const bundle = read('../public/i18n.js');
  for (const k of keys) assert.ok(bundle.includes(JSON.stringify(k)) || bundle.includes(k), 'built into public/i18n.js: ' + k);
});
