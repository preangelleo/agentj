// vr-stale-queue-1216 ② (chairman 12-16): every queued row gets a way out. A held row (already handed to the main
// session) that already shows words — the 19:43 / 19:50 rows — still gets the per-row ×; the × is a small lotion
// glyph on no fill (chairman: 「改为 lotion color X icon」), 44 px tap target kept.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');

test('vr-stale-queue-1216 a held row with words keeps its remove control', () => {
  const relay = read('../public/js/relay.js');
  assert.match(relay, /const drop = C\.api\.canQueueDrop\?\.\(\) === true && Number\.isInteger\(q\.turn\) && q\.turn !== activeTurn && !!turn\s*&& \(!visibleReply\(turn\) \|\| turn\.card\?\.held === 'pending'\);/);
});

test('vr-stale-queue-1216 the row × is a lotion glyph on no fill, 44 px target', () => {
  const css = read('../public/app.css');
  const rule = css.match(/#ownerQueueList \[data-queue-drop\]\{[^}]*\}/)[0];
  assert.match(rule, /width:44px;height:44px/);
  assert.match(rule, /background:transparent/);
  assert.match(rule, /color:var\(--lotion\)/);
  assert.doesNotMatch(rule, /#[0-9a-f]{3,8}\b|\bred\b|rgb\(/i);
  assert.match(read('../public/js/owner-queue.js'), /\['width', '18'\], \['height', '18'\]/);
});
