import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitState, waitFor, evaluate, shoot, sleep } from './browser.mjs';

const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*' });
const host = await startFakeHost(), browser = await launch();
const dir = process.env.DIRECTORY_SHOTS;
if (dir) mkdirSync(dir, { recursive: true });
try {
  for (const width of [390, 1440]) for (const scheme of ['light', 'dark']) {
    host.reset();
    const page = await newPage(browser, width, 844, scheme, { touch: true, allow: [web.url, host.relay + '/'] });
    const language = width === 390 ? 'zh' : 'en';
    const send = directory_defaults => host.send({ t: 'preferences', value: { appearance: { language, theme: scheme } },
      host: { directory_defaults, settable: [], devices: [] } });
    try {
      await page.send('Page.addScriptToEvaluateOnNewDocument', {source: `localStorage.setItem('aj.theme','${scheme}')`});
      await navigate(page, host.newPairing(web.url + '?lang=' + language));
      await waitState(page, 'awaiting-approval');
      await host.approve();
      await waitState(page, 'ready');
      await host.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
      await evaluate(page, "document.querySelector('#a2hs-ok')?.click();document.querySelector('#phone-env-dismiss')?.click();document.querySelector('#setBtn').click()");
      await waitFor(page, "!document.querySelector('#settings').hidden");
      assert.ok(await evaluate(page, "document.querySelector('#set-dirs-row').hidden"));
      await send('on');
      await waitFor(page, "document.querySelector('#set-dirs-revoke').offsetHeight > 0");
      assert.equal(await evaluate(page, 'document.documentElement.dataset.theme'), scheme);
      await evaluate(page, "document.querySelector('#set-dirs-row').scrollIntoView({block:'center'})");
      await sleep(300);
      const layout = await evaluate(page, `(() => {
        const b = document.querySelector('#set-dirs-revoke'), row = b.closest('.setrow');
        return [b.offsetHeight, row.scrollWidth - row.clientWidth, row.innerText, b.offsetWidth, getComputedStyle(b).minHeight];
      })()`);
      // WORKFLOW §④: Settings inherits the existing settings action height. 56px is the main composer.
      assert.ok(layout[0] >= 44 && layout[3] >= 44 && layout[1] <= 1, JSON.stringify(layout));
      assert.equal(layout[0], parseFloat(layout[4]));
      assert.match(layout[2], /Claude Code/);
      assert.match(layout[2], /Codex/);
      if (dir) writeFileSync(dir + '/settings-' + width + '-' + scheme + '.png', await shoot(page));
      const sent = () => host.log.filter(m => m.t === 'directory_defaults_revoke');
      const before = sent().length;
      await evaluate(page, "document.querySelector('#set-dirs-revoke').click()");
      for (let i = 0; i < 50 && sent().length === before; i++) await sleep(20);
      assert.equal(sent().length, before + 1);
      assert.deepEqual(Object.keys(sent().at(-1)).sort(), ['r', 't']);
      await host.send({ t: 'directory_defaults_res', r: sent().at(-1).r, ok: true });
      await send('partial');
      await waitFor(page, "/部分|Some settings/.test(document.querySelector('#set-dirs-note').innerText)");
      await send('off');
      await waitFor(page, "document.querySelector('#set-dirs-revoke').hidden");
    } finally { await page.dispose(); }
  }
  console.log('PASS settings on/partial/off, older host, revoke-only request, 390/1440 light/dark');
} finally { await Promise.all([browser.close(), host.stop(), web.stop()]); }
