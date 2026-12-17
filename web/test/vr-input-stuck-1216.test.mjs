// vr-input-stuck-1216 (chairman 12-16 21:43): a message the computer took late (say_res after the page's 30 s wait) must
// still leave the field, the reply quote and the tray — plain, quoted and with a file — and go out once under its sid;
// a real refusal keeps the draft. The real page in Chromium against fakehost.mjs is test/vr-input-stuck-1216.mjs.
import test from 'node:test';
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';

test('vr-input-stuck-1216: real page — late say_res clears field / quote / tray; refusal keeps them (9 cases)', {timeout: 300000}, () => {
  const r = spawnSync(process.execPath, [fileURLToPath(new URL('./vr-input-stuck-1216.mjs', import.meta.url))],
    {encoding: 'utf8', timeout: 290000, env: {...process.env, VRIS_PUBLIC: ''}});
  assert.equal(r.status, 0, r.stdout + '\n' + r.stderr);
  assert.match(r.stdout, /vr-input-stuck-1216: PASS \(9 cases\)/);
});
