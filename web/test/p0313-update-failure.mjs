// Real web client with a paired local fake host. Guide clicks are captured in-page.
import assert from 'node:assert/strict';
import {mkdirSync, writeFileSync} from 'node:fs';
import {evaluate, launch, navigate, newPage, shoot, waitFor, waitState} from './browser.mjs';
import {startFakeHost} from './fakehost.mjs';
import {startWebServer} from './serve.mjs';

const GUIDE = 'https://agentj.app/docs/install/#upgrade-failed';
const OUT = process.env.UPDATE_FAILURE_SHOTS || 'reports/qa/mac-update-download-0313/phone-after';
const baseline = process.argv.includes('--baseline');
const copy = {
  zh: {
    download: '自动升级未完成，因为找不到准备升级所需的文件或工具。Agent J 主机仍是 0.31.2，照常可用。',
    launch: '主机找不到启动升级所需的文件或工具。请查看升级修复步骤。',
    legacyDownload: '自动升级未完成，原因：download_failed；Agent J 主机仍是 0.31.2，照常可用。',
    legacyLaunch: '主机未能启动升级。 主机重新连上后，在这台遥控器发 /update。',
    label: '查看升级修复步骤',
  },
  en: {
    download: 'Automatic update did not complete because a file or tool needed to prepare the upgrade was missing. The host is still on 0.31.2.',
    launch: 'The host could not find a file or tool needed to start the upgrade. See the host upgrade repair guide.',
    legacyDownload: 'Automatic update did not complete (download_failed); still on 0.31.2, working as before.',
    legacyLaunch: 'The host could not start the upgrade. Once the host reconnects, send /update.',
    label: 'How to repair a host update',
  },
};

mkdirSync(OUT, {recursive: true});
const web = await startWebServer(), fake = await startFakeHost(), browser = await launch();
let checks = 0;
try {
  for (const width of [390, 1440]) for (const theme of ['light', 'dark']) {
    const lang = width === 390 ? 'zh' : 'en';
    fake.reset();
    fake.st.prefs = {appearance: {theme, language: lang}};
    fake.st.runCmds = ['reconnect'];
    const p = await newPage(browser, width, 844, theme, {allow: [web.url, fake.relay + '/']});
    try {
      await navigate(p, fake.newPairing(web.url + '?lang=' + lang));
      await waitState(p, 'awaiting-approval');
      await fake.approve();
      await waitState(p, 'ready');
      await evaluate(p, `document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click();
        window.open = (...args) => { window.guideOpened = args; return null; };`);
      for (const state of ['download', 'launch']) {
        const repair = baseline ? 'reconnect' : 'upgrade_guide';
        const src = state === 'download' ? {k: 'sys', repair} : {k: 'cmd', text: '/update'};
        const card = state === 'launch' ? {kind: 'error', cmd: 'update', repair} : null;
        const msg = baseline ? copy[lang][state === 'download' ? 'legacyDownload' : 'legacyLaunch'] : copy[lang][state];
        const wireText = !baseline && state === 'launch'
          ? msg.replace(lang === 'zh' ? '查看升级修复步骤' : 'the host upgrade repair guide', label => '[' + label + '](' + GUIDE + ')')
          : msg;
        await fake.addTurn(src, wireText, 'done', card);
        await waitFor(p, `document.getElementById('words').textContent.includes(${JSON.stringify(msg)})`);
        const button = '#cmdx button[data-repair=' + repair + ']';
        assert.equal(await evaluate(p, `document.querySelectorAll(${JSON.stringify(button)}).length`), 1);
        if (!baseline) {
          const control = await evaluate(p, `(() => {
            const b = document.querySelector(${JSON.stringify(button)});
            return {label: b.textContent, height: b.getBoundingClientRect().height, disabled: b.disabled,
                    count: document.getElementById('cmdx').children.length,
                    details: document.querySelector('#cmdx details code')?.textContent,
                    visibleGuideLinks: Array.from(document.querySelectorAll('#words a')).filter(a => a.href === ${JSON.stringify(GUIDE)}).length};
          })()`);
          assert.equal(control.label, copy[lang].label);
          assert.ok(control.height >= 44);
          assert.equal(control.disabled, false);
          assert.equal(control.count, 2);
          assert.equal(control.details, 'agentj update check');
          assert.equal(control.visibleGuideLinks, 0);
          await evaluate(p, `document.querySelector(${JSON.stringify(button)}).click()`);
          assert.deepEqual(await evaluate(p, 'window.guideOpened'), [GUIDE, '_blank', 'noopener,noreferrer']);
        }
        writeFileSync(OUT + '/' + width + '-' + theme + '-' + state + '.png', await shoot(p));
        checks++;
      }
    } finally {
      await p.dispose();
    }
  }
} finally {
  await browser.close();
  await fake.stop();
  await web.stop();
}
console.log('PASS ' + checks + ' upgrade failure receipts ' + (baseline ? '(baseline)' : '(candidate)'));
