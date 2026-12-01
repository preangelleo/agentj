// P356: every Esc / focus-trap layer that relay.js registers is real code, not text inside a trailing comment.
// (P344 appended its comment to the 'keys' entry and the 'silent' entry ended up after the //: Esc no longer closed 静默记录.)
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = readFileSync(new URL('../public/js/relay.js', import.meta.url), 'utf8');

test('the six chat layers and independently configured reader are outside comments', () => {
  const at = src.indexOf('for(const [id,close,fallback,rank,trap] of [');
  assert.ok(at > 0, 'the layer table');
  const table = src.slice(at, src.indexOf('])registerLayer(', at));
  const code = table.split('\n').map((l) => l.replace(/\/\/.*$/, '')).join('\n');
  const ids = [...code.matchAll(/\['(\w+)',/g)].map((m) => m[1]);
  assert.deepEqual(ids, ['cam', 'keys', 'silent', 'menu', 'sug', 'qbar']);
  assert.match(src, /^  registerLayer\(\{element:\(\)=>el\('rd'\),open:rdOpen,close:closeReader,trigger:\(\)=>cardReading\(\)\?\.trigger,fallback:\(\)=>el\('readBtn'\),rank:45\}\);$/m);
});
