// vr-full-allow-zero-card-1220 — the Full access confirmation must include recovery instructions.
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';

for (const [lang, verification, recovery, pairing] of [
  // vr-full-allow-zero-card-1220c: one verification to enable, none to close. vr-033-zero-intercept-1221 (chairman 12-21):
  // payments / deletions / credentials are never Agent J's card at any level, so the risk sentence is gone; the lost-phone
  // recovery leads the sign text and the new-device pairing check sits in the level note shown above it.
  ['zh', /已配对.*Face ID.*开启时验证一次，关闭不用验证/, /^手机丢失请立即在其他遥控器关闭。/, /新设备配对仍需在已配对设备批准/],
  ['en', /paired device with Face ID.*one verification; turning it off needs none/, /^If you lose your phone, turn it off immediately on another remote\./, /a new device's pairing still needs approval on a paired device/],
]) {
  test(`Full access explains verification and recovery before enabling (${lang})`, () => {
    const words = JSON.parse(readFileSync(new URL(`../i18n/web.${lang}.json`, import.meta.url), 'utf8'));
    assert.match(words['p551.harnessSign'], verification);
    assert.match(words['p551.harnessSign'], recovery);
    assert.match(words['p336.note.harness'], pairing);
    assert.doesNotMatch(words['p336.note.harness'] + words['p551.harnessSign'], /信任根|不再确认|一律拒绝|trust-root|no longer confirmed|still refused/i);
  });
}

test('Only an explicit downgrade skips the extra sheet and still signs approval_set', () => {
  const settings = readFileSync(new URL('../public/js/settings.js', import.meta.url), 'utf8');
  assert.match(settings, /const closeFull = key === 'approval.level' && curLevel\(\) === 'harness' && \(value === 'standard' \|\| value === 'safe'\);/);
  assert.match(settings, /if \(!closeFull && !await confirmSheet[\s\S]*?await signedWriteFa\('approval_set'/);
  for (const [lang, label] of [['zh', '默认'], ['en', 'Default']]) {
    const words = JSON.parse(readFileSync(new URL(`../i18n/web.${lang}.json`, import.meta.url)));
    assert.equal(words['p336.standard'], label);
  }
});
