// vr-cloud-claude-steer-1222 (PROTOCOL §10.2a): a message handed to a busy shared Claude Code says where it is, in one line:
// 「正在插入当前这一轮…」 → 「已插入当前这一轮」, or why it is not read yet. The real page: test/c1222-insert.mjs.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {insertingOf, ownerQueue} from '../public/js/phone-activity.js';
import {heldOf, heldLine} from '../public/js/selfheal.js';

const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');
const dict = f => JSON.parse(read('../i18n/' + f));
const zh = dict('web.zh.json'), en = dict('web.en.json');
const page = (card, end = 'open') => ({id: 7, end, reply: '', card, source: {k: 'phone', source_kind: 'phone', source_role: 'owner', text: 'x'}});

test('c1222: card.inserting on an open page only; an unknown value reads as wait', () => {
  for (const k of ['wait', 'confirm', 'compact', 'next']) assert.equal(insertingOf(page({inserting: k})), k);
  assert.equal(insertingOf(page({inserting: 'later-version'})), 'wait');
  for (const card of [undefined, {}, {inserting: null}, {inserting: ''}, {inserting: 1}, {inserting: true}, {steered: 3}]) assert.equal(insertingOf(page(card)), null);
  assert.equal(insertingOf(page({inserting: 'wait'}, 'done')), null);
  assert.equal(insertingOf(undefined), null);
});

test('c1222: it is not queued — no queue row, no 「停下上一件」 page', () => {
  assert.equal(ownerQueue(page({inserting: 'wait'})), false);
  assert.equal(ownerQueue(page({queued: true})), true);
});

test('c1222: the words of the plan, both languages', () => {
  const want = {
    wait: ['正在插入当前这一轮…', 'Adding to the current turn…'],
    confirm: ['等你先回答上面的确认，之后就会读到这条', 'Answer the confirmation above first, then this will be read'],
    compact: ['正在整理对话，完成后马上读这条', 'Compacting the conversation. This will be read right after'],
    next: ['当前任务快结束了，下一轮就处理这条', 'The current task is finishing. This is next']};
  for (const [k, [z, e]] of Object.entries(want)) { assert.equal(zh['c1222.insert.' + k], z); assert.equal(en['c1222.insert.' + k], e); }
  for (const f of ['web.zh.src.json', 'web.zh.override.json']) for (const k of Object.keys(want)) assert.equal(dict(f)['c1222.insert.' + k], want[k][0], f);
});

test('c1222: why a Claude Code message is still queued — never Codex words', () => {
  const line = (d, why) => heldLine(heldOf({s: 'held', stage: 'waiting_turn_end', why}), k => { assert.ok(typeof d[k] === 'string', k); return d[k]; });
  assert.equal(line(zh, 'menu'), '排队中 · 等当前任务结束 · 等你先回答上面的确认');
  assert.equal(line(en, 'menu'), 'Queued · waiting for the current task to finish · answer the confirmation above first');
  for (const why of ['menu', 'compacting', 'inbound_hold', 'claude_gone']) for (const d of [zh, en]) assert.doesNotMatch(line(d, why), /Codex/);
});

test('c1222: relay.js — the running turn stays the running turn while a message is being put in', () => {
  const R = read('../public/js/relay.js');
  assert.match(R, /m\.s === "taken"\)\{ if \(!isInserting\(q\.turn\)\) activeTurn = q\.turn;/);
  assert.match(R, /for \(const q of queuedShown\(\)\) if \(!isInserting\(q\.turn\)\) list\.set/);
  assert.match(R, /else if \(absorbed\)[^\n]*\n\s*else if \(inserting\) renderWords\(t\('c1222\.insert\.' \+ inserting\)/);
});
