// vr-hanging-punct-1212 (0.31.15): `hanging-punctuation` (Safari-only) hung line-leading 「（」「「」「《」「“」 outside
// clipped boxes, so iPhone showed 「只有附件）」. No shipped stylesheet may turn it on again; the WebKit replay is
// hanging-punct-webkit.mjs.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';

const aj = new URL('../../', import.meta.url).pathname;
const roots = ['brand', 'web/styles', 'web/public', 'site/public', 'dashboard/public', 'host/agentj/admin'];
const css = (dir) => readdirSync(dir).flatMap((n) => {
  const p = join(dir, n);
  if (n === 'node_modules' || n === 'vendor') return [];
  return statSync(p).isDirectory() ? css(p) : /\.css$/.test(n) ? [p] : [];
});

test('no shipped stylesheet turns on hanging-punctuation', () => {
  const files = roots.flatMap((r) => css(join(aj, r)));
  assert.ok(files.some((f) => f.endsWith('web/public/brand/base.css')), 'the phone page base.css is scanned');
  const hits = files.filter((f) => /hanging-punctuation\s*:\s*(?!none\b)[a-z]/i.test(readFileSync(f, 'utf8')))
    .map((f) => f.slice(aj.length));
  assert.deepEqual(hits, []);
});
