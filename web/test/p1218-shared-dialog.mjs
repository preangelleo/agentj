// Shared Claude read prompt. Long labels must remain readable inside each touch target.
import assert from 'node:assert/strict';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitState, waitFor, evaluate } from './browser.mjs';

const labels = [
  'Yes, and keep allowing any reads outside the working directories',
  'No, and block reads outside the working directories from now on',
  'No, and ask again next time',
  'Yes, but ask again next time',
];
const header = 'Read(/var/folders/example/T/pick/sheet.jpg) · Allow this read outside the working directories?';
const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*' });
const host = await startFakeHost(), browser = await launch();

try {
  for (const width of [390, 1440]) for (const scheme of ['light', 'dark']) {
    host.reset();
    const page = await newPage(browser, width, 844, scheme, { touch: true, allow: [web.url, host.relay + '/'] });
    try {
      await navigate(page, host.newPairing(web.url + '?lang=zh'));
      await waitState(page, 'awaiting-approval');
      await host.approve();
      await waitState(page, 'ready');
      await evaluate(page, "document.getElementById('a2hs-ok')?.click()");
      await host.send({ t: 'status', s: 'waiting', kind: 'question', agent: 'claude', name: 'Agent J' });
      await host.send({ t: 'question', id: '1'.repeat(32), ttl: 180, text_max: 2000,
        qs: [{ q: 'Read outside the working directories', h: header, m: false,
          o: labels.map((l, i) => ({ l, d: i < 2 ? '会改以后设置' : '' })) }] });
      await waitFor(page, "document.body.dataset.sheet==='1' && document.querySelectorAll('#qs .opt').length===4");
      await evaluate(page, 'document.fonts.ready.then(() => true)');
      const view = await evaluate(page, `(() => {
        const buttons = [...document.querySelectorAll('#qs .opt')];
        const texts = [...document.querySelectorAll('#qs h3, #qs .opt, #qs .t > span')];
        return {
          labels: buttons.map(b => b.querySelector('.t > span').textContent),
          overflow: texts.filter(t => t.scrollWidth > t.clientWidth + 1 || t.scrollHeight > t.clientHeight + 1).map(t => t.textContent),
          ready: buttons.every(b => b.offsetHeight >= 56 && b.getAttribute('aria-pressed') !== 'true'),
          disabled: document.getElementById('askSend').disabled
        };
      })()`);
      assert.deepEqual(view.labels, labels);
      assert.deepEqual(view.overflow, [], width + ' ' + scheme);
      assert.ok(view.ready && view.disabled);
    } finally {
      await page.dispose();
    }
  }
  console.log('PASS shared read prompt, 390/1440 light/dark');
} finally {
  await Promise.all([browser.close(), host.stop(), web.stop()]);
}
