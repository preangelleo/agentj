// vr-cloud-context-meter-1224: the water is the percentage the harness reports; `window` (the limit it is measured
// against) replaces the whole window beside the used tokens; a missing or broken reading is said in words, never 0 %.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

globalThis.window ??= {};
globalThis.addEventListener ??= () => {};
if (typeof globalThis.document === 'undefined') globalThis.document = { getElementById: () => null };
const snap = await import('../public/js/snap.js');
const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');
const usage = (ctx) => { snap.setMeter({ t: 'meter', ctx }); const u = snap.snapshot().usage; return [u.context_pct, u.context_used, u.context_limit]; };

test('new and old Claude Code readings, and readings without a percentage', () => {
  assert.deepEqual(usage({ pct: 63, used: 251941, max: 1000000, window: 399906 }), [63, 251941, 399906]);
  assert.deepEqual(usage({ pct: 6, used: 62082, max: 1000000, window: 1000000 }), [6, 62082, 1000000]);
  assert.deepEqual(usage({ used: 32000, max: 128000 }), [25, 32000, 128000]);
  assert.deepEqual(usage({ pct: 0 }), [0, undefined, undefined]);
  assert.deepEqual(usage({ pct: 100 }), [100, undefined, undefined]);
});

test('a percentage outside 0–100 is no reading, not a full or an empty window', () => {
  for (const pct of [101, 140, -1, NaN, '63', true]) assert.equal(usage({ pct, used: 5, max: 10 })[0], null, String(pct));
  assert.equal(usage(null)[0], null);
});

test('no reading: words in both languages, and no water surface on the floor', () => {
  for (const [l, words] of [['zh', '暂时没有读数'], ['zh.src', '暂时没有读数'], ['zh.override', '暂时没有读数'], ['en', 'no reading right now']])
    assert.equal(JSON.parse(read(`../i18n/web.${l}.json`))['p207set.usage.ctxNone'], words);
  assert.match(read('../public/app.css'), /\.water:is\(\[data-known="0"\],\[data-post="1"\]\):not\(\[data-compacting="1"\]\) \.wave\{display:none\}/);
  assert.match(read('../public/js/relay.js'), /t\(postCompact \? 'p207set\.usage\.ctxPost' : 'p207set\.usage\.ctxNone'\)/);
});
