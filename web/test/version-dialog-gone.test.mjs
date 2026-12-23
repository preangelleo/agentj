// vr-cloud-red-touch-tail-1222: the 「我升级了 · 刷新」 dialog (#version-notice) had no way to open since 0.30.22 follows the server
// silently. Its node, code, styles, ownership records and capture scene are gone for good; only the module js/version-notice.js
// (which does the following) keeps the name.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';
const web = fileURLToPath(new URL('../', import.meta.url));
const DEAD = ['version-notice', 'version-notice-title', 'version-notice-text', 'version-dismiss', 'version-refresh'];
// the id as a selector, a quoted literal or an id="" value; `./js/version-notice.js` and `p120-version-notice` are not it
const named = new RegExp(`(?:#|["'\`])(?:${DEAD.join('|')})(?![\\w.-])|\\bversion_notice\\b`);

test('the pattern sees the dialog and not the module', () => {
  for (const s of ["getElementById('version-notice')", '#version-notice{', '"id": "version-dismiss"', "'version_notice'", ':not(#version-refresh)']) assert.match(s, named);
  for (const s of ["from './js/version-notice.js'", '"public/js/version-notice.js"', '"id": "p120-version-notice"']) assert.doesNotMatch(s, named);
});

test('no page, script, stylesheet, ownership record or capture scene names the removed version dialog', () => {
  const files = ['public/index.html', 'css-node-owners.json', 'control-ownership-sites.json', 'css-selector-owners.json', 'composition-contracts.json',
    'test/popup-system-baseline.json', 'test/p577/capture.mjs', 'test/p577/scene-manifest.json'];
  for (const [dir, end] of [['public', '.js'], ['public/js', '.js'], ['public', '.css'], ['styles', '.css']])
    files.push(...readdirSync(join(web, dir)).filter((f) => f.endsWith(end)).map((f) => dir + '/' + f));
  assert.ok(files.length > 150, 'the whole page source is read');
  for (const f of files) assert.doesNotMatch(readFileSync(join(web, f), 'utf8'), named, f);
});
