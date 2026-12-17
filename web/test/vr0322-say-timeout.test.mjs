// vr-0322 (2026-12-16): a live say whose say_res did not come within 30 s (`timeout`) — the computer's event loop was
// stalled 20–30 s and took the message late — used to leave the words in the field with 「没发出去」; a second tap then
// sent them again under a NEW sid and the Agent got the same message three times. Now a timeout waits in the outbox
// under the SAME sid, exactly like a lost connection (P0391): the computer answers `dup` if it already took it.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

if (!globalThis.indexedDB) globalThis.indexedDB = { open() { throw new Error('unused'); } };
const { Outbox, requeueable, verdict } = await import('../public/js/outbox.js');

const SID = 'YOGMh4cCGwo-XYca4lAQPA';

test('vr-0322: timeout / lost / offline are requeued under the same sid; real refusals and successes are not', () => {
  for (const why of ['timeout', 'lost', 'offline']) assert.equal(requeueable({ ok: false, why }), true, why);
  for (const r of [{ ok: true, state: 'queued' }, { ok: false, why: 'dup' }, { ok: false, why: 'too_long' },
    { ok: false, why: 'stopped' }, { ok: false, why: 'shape' }, null, undefined]) assert.equal(requeueable(r), false, JSON.stringify(r));
  assert.equal(verdict({ ok: false, why: 'timeout' }), 'later', 'the outbox itself retries a timeout with the same sid');
  assert.equal(verdict({ ok: false, why: 'dup' }), 'sent', 'dup = it had already arrived');
});

test('vr-0322: a timed-out say retried from the outbox keeps its sid; the host`s dup ends it as sent (no second turn)', async () => {
  const sent = [], done = [];
  const answers = [{ ok: false, why: 'timeout' }, { ok: false, why: 'dup' }];
  const ob = new Outbox({ hostKey: async () => 'H', load: async () => null, save: async () => {}, del: async () => {} },
    { live: () => true, hostNow: () => 'H', say: async (e) => { sent.push(e.sid); return answers.shift(); },
      done: (e, r, k) => done.push([e.sid, r.why, k]) });
  await ob.open();
  assert.equal(ob.add({ sid: SID, text: 'same words', ts: 1797408511000, rt: null, att: null }), 'ok');
  assert.equal(await ob.drain(), 'later');
  clearTimeout(ob.timer);
  assert.equal(await ob.drain(), 'empty');
  assert.deepEqual(sent, [SID, SID], 'every retry carries the sid chosen when the owner pressed send');
  assert.deepEqual(done, [[SID, 'dup', 'sent']]);
  assert.equal(ob.items.length, 0);
});

test('vr-0322: the live composer sends a timed-out say to the outbox (same sid), not back to the field', () => {
  const src = readFileSync(new URL('../public/js/relay.js', import.meta.url), 'utf8');
  assert.match(src, /import \{[^}]*\brequeueable\b[^}]*\} from '\.\/outbox\.js'/);
  assert.match(src, /if \(!r\.ok && !S\.delivered && requeueable\(r\) && S\.sid && requeueLost\(text, rt, live, S\.sid\)\) return;/);
  assert.doesNotMatch(src, /\(r\.why === "lost" \|\| r\.why === "offline"\) && S\.sid && requeueLost/, 'the old lost/offline-only test is gone');
});
