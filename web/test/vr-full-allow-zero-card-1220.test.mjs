// vr-full-allow-zero-card-1220 — the Full access confirmation must include recovery instructions.
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';

for (const [lang, verification, recovery] of [
  // vr-full-allow-zero-card-1220c: the chairman's exact risk sentence, one verification to enable, none to close.
  ['zh', /已配对.*Face ID.*开启时验证一次，关闭不用验证/, /^全放行下付款、删除、凭据、信任根都不再确认，新设备配对仍需在已配对设备批准；手机丢失请立即在其他遥控器关闭。/],
  ['en', /paired device with Face ID.*one verification; turning it off needs none/, /^Under Full access, payments, deletions, credentials and trust-root changes are no longer confirmed; a new device's pairing still needs approval on a paired device\. If you lose your phone, turn it off immediately on another remote\./],
]) {
  test(`Full access explains verification and recovery before enabling (${lang})`, () => {
    const words = JSON.parse(readFileSync(new URL(`../i18n/web.${lang}.json`, import.meta.url), 'utf8'));
    assert.match(words['p551.harnessSign'], verification);
    assert.match(words['p551.harnessSign'], recovery);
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
