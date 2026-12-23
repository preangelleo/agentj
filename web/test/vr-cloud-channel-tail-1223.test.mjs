// vr-cloud-hook-channel-tail-1223: every channel the owner speaks from counts in both places that ask "did the owner say
// something": the split of a running reply card (turnsplit.js: mail was missing) and a reply's one-tap buttons
// (replybtn.js: WeChat was missing).
import { test } from 'node:test';
import assert from 'node:assert/strict';
globalThis.window ||= {};
const { toPage } = await import('../public/js/snap.js');
const { createSplit, pageKey } = await import('../public/js/turnsplit.js');
const { stateOf } = await import('../public/js/replybtn.js');

const CHANNELS = ['phone', 'telegram', 'wechat', 'email'];
// as the host writes them (serve._accept), as it wrote them before roles, and owner_channels.page_for (no role)
const page = (id, k, text, more = {}) => toPage({ id, ts: 1e12 + id, src: { k, name: 'x', text, ...more }, reply: { text: '' }, end: 'open' });
const owner = (id, k, text) => [page(id, k, text, { source_kind: k, source_role: 'owner' }), page(id, k, text)];
const T = (reply, end = 'open') => toPage({ id: 10, ts: 1e12, src: { k: 'phone', text: 'build it' }, reply: { text: reply }, end });

function split(M) {
  const s = createSplit();
  s.note([T('step 1\n'), M]);
  const turns = [T('step 1\nstep 2\n'), M];
  s.note(turns);
  return s.layout(turns);
}

for (const k of CHANNELS) test(`the owner speaks from ${k} during a running turn: its later output goes to a new card below`, () => {
  for (const M of owner(11, k, 'one more thing')) {
    const ps = split(M);
    assert.deepEqual(ps.map(pageKey), ['10', '11', '10~1']);
    assert.deepEqual(ps[0].cont, { id: 10, seg: 1 });
    assert.equal(ps[2].reply, 'step 2\n');
  }
});

for (const k of CHANNELS) test(`the owner answers from ${k}: the buttons close and say so`, () => {
  const ask = T('派不派？', 'done');
  for (const M of owner(11, k, '派')) assert.deepEqual(stateOf(ask, [ask, M], ['派', '先不派']), { on: false, said: '派' });
  for (const M of owner(11, k, '别的事')) {
    const later = page(12, 'phone', '派', { source_kind: 'phone', source_role: 'owner' });
    assert.deepEqual(stateOf(ask, [ask, M, later], ['派', '先不派']), { on: true, said: null }, 'the first owner message was about something else');
  }
});

test('nobody else counts: a mail visitor, a system / Agent / task page', () => {
  const ask = T('派不派？', 'done');
  for (const M of [page(11, 'email', '派', { source_kind: 'email', source_role: 'group' }), page(11, 'sys', '派'), page(11, 'agent', '派', { via: 'hook' }), page(11, 'task', '派')]) {
    assert.deepEqual(split(M).map(pageKey), ['10', '11'], M.source.k);
    assert.deepEqual(stateOf(ask, [ask, M], ['派', '先不派']), { on: true, said: null }, M.source.k);
  }
});
