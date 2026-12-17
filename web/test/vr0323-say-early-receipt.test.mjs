// vr-0323 (2026-12-16, follow-up of vr-0322): a stalled computer took 22–42 s to answer say_res although it had the
// message; the page waited 30 s and treated it as lost. The host now answers `{"t":"say_state","sid","s":"recv"}` the
// moment it has a valid say (before its durable receipt and the Agent), and the page stretches THAT send's wait to
// SAY_RECV_MAX_MS from the start — still sending, never failed. No receipt (an older host) = exactly the 30 s of before
// (`timeout` → the outbox, same sid). An older page routes the receipt to relay.js onSayState, which ignores it.
import { test, mock } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1797408511000 });
const api = await import('../public/js/api.js');

const SID = 'YOGMh4cCGwo-XYca4lAQPA', OTHER = 'aLCDq0-wTnKzP2b8xYcV1w';
const gen = () => ({ live: true });                 // a live session generation (session.js onGenEnd only reads .live / .ends)
const flush = () => new Promise((r) => setImmediate(r));
async function settled(p) { let v = null; p.then((x) => { v = x; }); await flush(); await flush(); return v; }
const recv = (sid) => api.route({ t: 'say_state', sid, s: 'recv' });

test('vr-0323: the wait bounds — 30 s without a receipt, at most 120 s with one', () => {
  assert.equal(api.SAY_WAIT_MS, 30000);
  assert.equal(api.SAY_RECV_MAX_MS, 120000);
});

test('vr-0323: an older host (no receipt) — 30 s, then `timeout` exactly as before', async () => {
  const w = api.awaitSay(SID, gen());
  mock.timers.tick(29999);
  assert.equal(await settled(w.res), null);
  mock.timers.tick(1);
  assert.deepEqual(await settled(w.res), { ok: false, why: 'timeout' });
  w.off();
});

test('vr-0323: a receipt keeps the send waiting past 30 s; the final say_res behaves as today', async () => {
  const w = api.awaitSay(SID, gen());
  mock.timers.tick(5000);
  assert.equal(recv(SID), true, 'the receipt is consumed by the send layer');
  mock.timers.tick(60000);                                    // 65 s: the old page would have given up at 30 s
  assert.equal(await settled(w.res), null, 'still sending');
  assert.equal(api.route({ t: 'say_res', sid: SID, ok: true, state: 'queued', turn: 18874 }), true);
  assert.deepEqual(await settled(w.res), { t: 'say_res', sid: SID, ok: true, state: 'queued', turn: 18874 });
  mock.timers.tick(120000);                                   // the stretched timer must not touch a later wait
  const again = api.awaitSay(SID, gen());
  mock.timers.tick(29999);
  assert.equal(await settled(again.res), null);
  mock.timers.tick(1);
  assert.deepEqual(await settled(again.res), { ok: false, why: 'timeout' }, 'a new wait starts at 30 s again');
  w.off(); again.off();
});

test('vr-0323: a host that never answers after its receipt — `timeout` at 120 s from the start (bounded)', async () => {
  const w = api.awaitSay(SID, gen());
  mock.timers.tick(20000); recv(SID);
  mock.timers.tick(50000); recv(SID);                         // a second receipt never extends past the bound
  mock.timers.tick(49999);
  assert.equal(await settled(w.res), null);
  mock.timers.tick(1);
  assert.deepEqual(await settled(w.res), { ok: false, why: 'timeout' }, '→ outbox, same sid (vr-0322 requeueable)');
  w.off();
});

test('vr-0323: a receipt only stretches its own sid; late / unknown receipts are harmless', async () => {
  const a = api.awaitSay(SID, gen()), b = api.awaitSay(OTHER, gen());
  recv(SID);
  mock.timers.tick(30000);
  assert.deepEqual(await settled(b.res), { ok: false, why: 'timeout' }, 'the other send still has 30 s');
  assert.equal(await settled(a.res), null);
  assert.equal(recv(OTHER), true, 'a receipt after the timeout changes nothing');
  assert.equal(recv('nobodyXXXXXXXXXXXXXXXX'), true);
  mock.timers.tick(90000);
  assert.deepEqual(await settled(a.res), { ok: false, why: 'timeout' });
  a.off(); b.off();
});

test('vr-0323: the session ending still ends a stretched wait as `lost` (P0391)', async () => {
  const g = gen();
  const w = api.awaitSay(SID, g);
  recv(SID);
  mock.timers.tick(40000);
  g.live = false; for (const fn of g.ends || []) fn();
  assert.deepEqual(await settled(w.res), { ok: false, why: 'lost' });
  w.off();
});

test('vr-0323: receipts never reach relay.js; an older page`s onSayState ignores `recv`', () => {
  const seen = [];
  api.onState((m) => seen.push(m));
  recv(SID);
  assert.deepEqual(seen, [], 'this page keeps the receipt in the send layer');
  api.route({ t: 'say_state', sid: SID, s: 'held', stage: null, why: null });
  assert.equal(seen.length, 1, 'other states still go to relay.js');
  // relay.js onSayState (what an older page runs for every say_state): `recv` touches nothing, queued or not.
  const src = readFileSync(new URL('../public/js/relay.js', import.meta.url), 'utf8');
  const start = src.indexOf('export function onSayState(m){');
  const body = src.slice(src.indexOf('{', start) + 1, src.indexOf('\n}\n', start));
  const calls = [];
  const stub = (n) => (...a) => { calls.push(n); return null; };
  const run = new Function('queued', 'early', 'holds', 'selfheal', 'asrRouteNotice', 'paintQueued', 'dequeue', 'withdrawn',
    'sawDelivered', 'toast', 't', 'm', 'let activeTurn = null;\n' + body);
  for (const queued of [[], [{ sid: SID, turn: 7 }]]) {
    const early = new Map(), holds = new Map();
    run(queued, early, holds, { heldOf: stub('heldOf') }, stub('asr'), stub('paint'), stub('dequeue'), stub('withdrawn'),
      stub('sawDelivered'), stub('toast'), stub('t'), { t: 'say_state', sid: SID, s: 'recv' });
    assert.deepEqual([calls, early.size, holds.size, queued.length], [[], 0, 0, queued.length]);
  }
});

test('vr-0323: say() waits through awaitSay', () => {
  const src = readFileSync(new URL('../public/js/api.js', import.meta.url), 'utf8');
  const at = src.indexOf('export async function say(');
  const say = src.slice(at, src.indexOf('\n}\n', at));
  assert.match(say, /const w = awaitSay\(sid, g\);/);
  assert.doesNotMatch(say, /setTimeout\(/, 'the only say timer lives in awaitSay');
});
