// vr-cloud-send-fast-1224: the phone's side of "how long did this message take", and old / new page with old / new computer.
import { test, mock } from 'node:test';
import assert from 'node:assert/strict';
mock.timers.enable({ apis: ['setTimeout'] });
const api = await import('../public/js/api.js');
const { SayTimes } = await import('../public/js/saytime.js');

const SID = 'YOGMh4cCGwo-XYca4lAQPA';
const clock = () => { const c = { t: 1000 }; c.now = () => c.t; return c; };

test('the steps of a message, in ms from the tap; no words', () => {
  const c = clock(), x = new SayTimes(c.now);
  x.start(SID); c.t += 4; x.mark(SID, 'sent');
  c.t += 36; assert.equal(x.heard({ t: 'say_state', sid: SID, s: 'recv' }), null);
  c.t += 860;
  assert.deepEqual(x.heard({ t: 'say_res', sid: SID, ok: true, state: 'queued', turn: 7, ms: { wait: 0, recorded: 800 } }),
    { t: 'say_time', sid: SID, sent: 4, recv: 40, res: 900 });
  assert.equal(x.heard({ t: 'say_res', sid: SID, ok: true, ms: {} }), null, 'told once');
});

test('new page, older computer: no `ms` in the answer = it is sent nothing it does not know', () => {
  const x = new SayTimes(clock().now);
  x.start(SID);
  assert.equal(x.heard({ t: 'say_res', sid: SID, ok: true, state: 'queued', turn: 7 }), null);
  x.start(SID);
  assert.equal(x.heard({ t: 'say_res', sid: SID, ok: false, why: 'other', ms: {} }), null);
  assert.equal(x.heard({ t: 'say_res', sid: 'another', ok: true, ms: {} }), null);
  assert.equal(x.heard({ t: 'hist_turn' }), null);
});

test('older page, new computer: an answer with `ms` ends the wait like any other', async () => {
  const w = api.awaitSay(SID, { live: true });
  assert.equal(api.route({ t: 'say_res', sid: SID, ok: true, state: 'queued', turn: 7, ms: { wait: 0, recorded: 9 } }), true);
  const r = await w.res;
  assert.equal(r.ok, true); assert.equal(r.state, 'queued');
  w.off();
});

test('messages whose answer never comes are not kept forever', () => {
  const x = new SayTimes(clock().now);
  for (let i = 0; i < 100; i++) x.start('s' + i);
  assert.equal(x.m.size, 32);
});
