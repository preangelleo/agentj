// Keep the paired client's composer toolbar at its signed 0.30.85 appearance. Part of web-unit.
// AJ_COMPOSER_PUBLIC can point at archived or frozen public bytes. AJ_COMPOSER_REPORT and
// AJ_COMPOSER_SHOTS are optional evidence paths and do not change the assertions.
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitState, waitFor, evaluate } from './browser.mjs';

import { assertComposerToolbar } from './composer-tools.mjs';

const viewports = [[390, 844], [1440, 900]];

async function shootComposer(page, path) {
  const clip = await evaluate(page, `(() => {
    const box = document.querySelector('.composer').getBoundingClientRect();
    const y = Math.max(0, Math.floor(box.top) - 8);
    return { x: 0, y, width: innerWidth, height: innerHeight - y, scale: 1 };
  })()`);
  const { data } = await page.send('Page.captureScreenshot', { format: 'png', clip });
  writeFileSync(path, Buffer.from(data, 'base64'));
}

test('composer toolbar preserves the signed 0.30.85 control styles', { timeout: 65_000 }, async () => {
  const shots = process.env.AJ_COMPOSER_SHOTS;
  if (shots) mkdirSync(shots, { recursive: true });
  const actual = {};
  const web = await startWebServer({ publicDir: process.env.AJ_COMPOSER_PUBLIC });
  const host = await startFakeHost();
  let browser;
  try {
    browser = await launch();
    const url = web.url.replace('127.0.0.1', 'localhost');
    for (const [width, height] of viewports) for (const theme of ['light', 'dark']) {
      host.reset();
      host.st.prefs = { appearance: { language: 'zh', theme } };
      const page = await newPage(browser, width, height, theme, { touch: width < 500, allow: [url, host.relay + '/'] });
      try {
        await navigate(page, host.newPairing(url + '?lang=zh'));
        await waitState(page, 'awaiting-approval');
        await host.approve();
        await waitState(page, 'ready');
        await evaluate(page, `import('./js/settings.js').then(m=>m.applyThemeLocal(${JSON.stringify(theme)}))`);
        await evaluate(page, `for (const id of ['phone-env-dismiss', 'a2hs-ok']) document.getElementById(id)?.click()`);
        await host.send({ t: 'status', s: 'idle', name: 'Agent J' });
        await waitFor(page, `document.documentElement.dataset.theme === '${theme}' && document.body.dataset.status === 'idle' && document.querySelector('#tools').checkVisibility()`);
        await evaluate(page, 'document.fonts.ready.then(() => true)');

        const label = `${width}-${theme}`;
        if (shots) await shootComposer(page, join(shots, `${label}-composer.png`));
        actual[label] = await assertComposerToolbar(page, width, label);
      } finally {
        await page.dispose();
      }
    }
  } finally {
    if (process.env.AJ_COMPOSER_REPORT) writeFileSync(process.env.AJ_COMPOSER_REPORT, JSON.stringify(actual, null, 2) + '\n');
    await browser?.close();
    await host.stop();
    await web.stop();
  }
});
