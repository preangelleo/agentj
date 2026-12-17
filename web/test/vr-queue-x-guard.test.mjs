// vr-queue-x-guard (chairman 12-11): the queue panel's per-row × and 「清空」 survive R-0104's wait-line rework. Static pins on
// the two conditions that decide whether they show, then the real page in Chromium (test/vr-queue-x-guard.mjs): this phone
// queues 2 → 2 ×, 1 「清空」, R-0104's wait line, and tapping them empties the computer's queue.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync, mkdtempSync, rmSync} from 'node:fs';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {tmpdir} from 'node:os';
import {join} from 'node:path';

const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');

test('queue × / 「清空」: the conditions that show them are unchanged', () => {
  const relay = read('../public/js/relay.js'), panel = read('../public/js/owner-queue.js'), html = read('../public/index.html');
  // a row offers × when the computer answers queue_drop and the page only waits — no source / count condition
  // vr-stale-queue-1216 (chairman approved v2, APPROVAL-vr-stale-queue-1216): a held page keeps its × even with words
  assert.match(relay, /const drop = C\.api\.canQueueDrop\?\.\(\) === true && Number\.isInteger\(q\.turn\) && q\.turn !== activeTurn && !!turn\s+&& \(!visibleReply\(turn\) \|\| turn\.card\?\.held === 'pending'\);/);
  assert.match(relay, /return \{wait, turn: q\.turn, drop, source:/, 'the drop flag reaches the panel');
  assert.match(relay, /what => C\.api\.queueDrop\(what\)\);/, 'the panel gets the dropper');
  // the panel draws × for every offered row and 「清空」 when at least one row is offered
  assert.match(panel, /const offered = dropper \? rows\.filter\(r => r\.drop === true\) : \[\];/);
  assert.match(panel, /clear\.hidden = !offered\.length;/);
  assert.match(panel, /if \(dropper && can === true\) \{/);
  assert.match(panel, /el\('ownerQueueClear'\)\.addEventListener\('click', \(\) => drop\('all'\)\);/);
  assert.match(html, /<button type="button" id="ownerQueueClear" hidden data-i18n="p0319\.clear"/);
});

test('queue × / 「清空」: this phone queues 2 → 2 ×, 1 「清空」, R-0104 line, the computer queue empties (Chromium)', {timeout: 300000}, () => {
  const out = mkdtempSync(join(tmpdir(), 'vr-qx-'));
  try {
    const r = spawnSync(process.execPath, [fileURLToPath(new URL('./vr-queue-x-guard.mjs', import.meta.url))], {encoding: 'utf8', timeout: 270000, env: {...process.env, VR_QX_OUT: out}});
    assert.equal(r.status, 0, r.stdout + '\n' + r.stderr);
    assert.match(r.stdout, /vr-queue-x-guard: PASS \(2 cases, 2 shots\)/);
  } finally { rmSync(out, {recursive: true, force: true}); }
});
