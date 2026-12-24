// vr-cloud-form-submit-1224 (PROTOCOL §29.4): the phone's half of a form submitted from a reply. The table is shared with the
// host (host/tests/test_form_submit_1224.py); the real page is tested in form-submit-1224.mjs.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

globalThis.window ??= {};
const { parseComponent, salvage, speakComponent } = await import('../public/js/components.js');
const F = await import('../public/js/formwire.js');
const { Outbox, verdict } = await import('../public/js/outbox.js');
const { RelayMD } = await import('../public/js/md.js');
const V = JSON.parse(readFileSync(new URL('../../protocol/vectors/reply-cards.json', import.meta.url), 'utf8'));

for (const g of V.good) test('the same words as the host: ' + g.name, () => {
  const v = parseComponent(JSON.stringify(g.card));
  assert.deepEqual(v, g.card);
  const spec = F.cardSpec(v), qs = F.questions(spec);
  if (g.defaults) assert.deepEqual(Object.fromEntries(qs.filter((q) => 'default' in q).map((q) => [q.id, q.default])), g.defaults);
  const { why, clean } = F.check(spec, g.answers);
  assert.equal(why, 'ok');
  const rows = F.cardRows(v, spec, clean);
  assert.equal(F.cardSay(spec, rows), g.message);
  assert.deepEqual(F.rowsOf(spec, g.message), rows, 'an older computer: the rows are read back from the message');
});
for (const b of V.broken) test('a broken card becomes words: ' + (b.name || b.why), () => {
  const src = typeof b.src === 'string' ? b.src : JSON.stringify(b.src);
  assert.equal(parseComponent(src), null);
  const words = salvage(src);
  assert.ok(words.trim());
  assert.doesNotMatch(words, /[{}]|"component"|"fields"/);
  if (b.kept) assert.ok(words.includes(b.kept), words);
  assert.equal(speakComponent(src), '', 'not read aloud');
});
test('what is missing, out of range or too long is named on its own field', () => {
  const v = V.good[0].card, spec = F.cardSpec(v), full = V.good[0].answers;
  const errs = (a) => Object.fromEntries(Object.entries(F.check(spec, a).errs).map(([k, e]) => [k, e.k]));
  assert.deepEqual(errs(full), {});
  assert.equal(errs({ ...full, city: undefined }).city, 'form.err.required');
  assert.equal(errs({ ...full, budget: 50001 }).budget, 'form.err.range');
  assert.equal(errs({ ...full, budget: NaN }).budget, 'form.err.number');
  assert.equal(errs({ ...full, city: 'x'.repeat(501) }).city, 'form.err.long');
  assert.equal(errs({ ...full, why: 'x'.repeat(2001) }).why, 'form.err.long');
});
test('a form still being written shows one line, not its source', () => {
  const tree = JSON.stringify(RelayMD.parse('好\n\n```agentj\n{"component":"form","title":"出差', undefined, true));
  assert.doesNotMatch(tree, /出差/);
});
test('outbox: the card goes with its message, a card already answered leaves the queue, a damaged record is dropped', async () => {
  assert.equal(verdict({ ok: false, why: 'card_answered' }), 'sent');
  assert.equal(verdict({ ok: false, why: 'card_required' }), 'drop');
  const sid = 'A'.repeat(22), card = { turn: 7, title: '出差', n: 0, answers: { city: '苏州' } };
  let rec = null;
  const io = { load: async () => rec, save: async (v) => { rec = structuredClone(v); }, del: async () => { rec = null; }, hostKey: async () => 'c:h' };
  const a = new Outbox(io); await a.open();
  a.add({ sid, text: '出差：城市 苏州', ts: 1, rt: null, att: null, card }); await a.wq;
  const got = [];
  const b = new Outbox(io, { live: () => true, hostNow: () => 'c:h', say: async (e) => { got.push(e); return { ok: true }; } });
  await b.open(); await b.drain();
  assert.deepEqual([got.length, got[0].sid, got[0].card], [1, sid, card]);
  rec = { v: 1, host: 'c:h', items: [{ sid, text: 'x', ts: 1, card: { turn: 'x' } }] };
  const c = new Outbox(io); await c.open();
  assert.equal(c.items.length, 0);
});
