import assert from 'node:assert/strict';
import { test } from 'node:test';

globalThis.window = {};
const { legacyUpgradeWords, repairOf, upgradeGuideWords } = await import('../public/js/repair-actions.js');
const { toPage } = await import('../public/js/snap.js');

const oldDownload = '自动升级未完成，原因：download_failed；Agent J 主机仍是 0.31.2，照常可用。';
const oldLaunch = 'The host could not start the upgrade. Once the host reconnects, send /update.';
const guideCard = { cmd: 'update', kind: 'error', repair: 'upgrade_guide' };

function wirePage(src, card = null, text = 'The host could not start the background upgrade job.', end = 'done') {
  return toPage({ id: 1, src, reply: { text }, end, card });
}

test('upgrade guide metadata survives trusted system and final update turns', () => {
  const notice = wirePage({ k: 'sys', repair: 'upgrade_guide' });
  const command = wirePage({ k: 'cmd' }, guideCard);
  assert.equal(repairOf(notice), true);
  assert.equal(notice.source.repair, 'upgrade_guide');
  assert.equal(repairOf(command), true);
  assert.equal(command.card.repair, 'upgrade_guide');
});

test('only the Host can attach the upgrade guide action', () => {
  const negative = [
    wirePage({ k: 'phone', repair: 'upgrade_guide' }, guideCard),
    wirePage({ k: 'agent', repair: 'upgrade_guide' }),
    wirePage({ k: 'bogus', repair: 'upgrade_guide' }),
    wirePage({ k: 'sys', repair: 'https://example.invalid/' }),
    wirePage({ k: 'sys', repair: 'upgrade_guide', via: 'hook' }),
    wirePage({ k: 'sys', repair: 'upgrade_guide', quote: { id: 2 } }),
    wirePage({ k: 'cmd', forward: { id: 2 } }, guideCard),
    wirePage({ k: 'cmd' }, { ...guideCard, cmd: 'help' }),
    wirePage({ k: 'cmd' }, { ...guideCard, kind: 'ok' }),
    wirePage({ k: 'cmd' }, guideCard, 'Not finished', 'open'),
    wirePage({ k: 'sys' }, null, oldDownload),
  ];
  for (const page of negative) {
    assert.equal(repairOf(page), false, JSON.stringify(page));
    assert.equal(legacyUpgradeWords(page), null);
  }
});

test('recognizes known historical failures without rewriting other reconnect receipts', () => {
  const auto = wirePage({ k: 'sys', repair: 'reconnect' }, null, oldDownload);
  const manual = wirePage({ k: 'cmd' }, { ...guideCard, repair: 'reconnect' }, oldLaunch);
  const health = wirePage({ k: 'cmd' }, { ...guideCard, kind: 'ok', repair: 'reconnect' }, 'Upgrade complete.');
  assert.equal(legacyUpgradeWords(auto), '自动升级未完成，主机未能准备升级安装包；Agent J 主机仍是 0.31.2，照常可用。');
  assert.equal(legacyUpgradeWords(manual), 'The host could not start the background upgrade job. Try /update again in a moment.');
  assert.equal(repairOf(health), true);
  assert.equal(legacyUpgradeWords(health), null);
});

test('the fixed upgrade guide appears once even when the receipt includes the URL', () => {
  const guide = 'https://agentj.app/docs/install/#upgrade-failed';
  const manual = wirePage({ k: 'cmd' }, guideCard, 'Follow the [host upgrade repair guide](' + guide + ').');
  const auto = wirePage({ k: 'sys', repair: 'upgrade_guide' }, null, '请查看升级修复步骤：' + guide);
  assert.equal(upgradeGuideWords(manual), 'Follow the host upgrade repair guide.');
  assert.equal(upgradeGuideWords(auto), '请查看升级修复步骤。');
  assert.match(manual.reply, /https:\/\/agentj\.app\//);
  assert.equal(upgradeGuideWords(wirePage({ k: 'sys' }, null, 'Guide: ' + guide)), null);
});
