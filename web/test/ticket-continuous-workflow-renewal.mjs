// Real paired web client over a local Noise fixture. Run after web/build.mjs.
import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import * as wire from '../../protocol/wire.js';
import { evaluate, launch, navigate, newPage, rect, shoot, sleep, tap, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const copy = {
  zh: '原请求仍在等待。批准新卡后，操作会接着执行。',
  en: 'The original request is still waiting. Approve the new card to resume it.',
};
const screenshots = process.env.RENEWAL_SCREENSHOTS;
const toast = "document.querySelector('#toast.on')";

async function press(page, selector, touch) {
  await waitFor(page, `document.querySelector(${JSON.stringify(selector)})?.checkVisibility()`);
  await sleep(300);
  const { x, y } = await rect(page, selector);
  if (touch) {
    await tap(page, x, y);
  } else {
    await page.send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
    await page.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
  }
}

async function approval(host, id, nonce) {
  const envelope = {
    v: 2, channel: host.channel, session: String(host.st.epoch), request_id: id, revision: 1, nonce,
    title: 'Confirm report render', source: { channel: 'phone', verified: true, text: 'Prepare the weekly delivery report' },
    action: 'Render the weekly delivery report', details: 'Write delivery-chart.png to the project folder', effects: [],
    expires_at: Math.ceil(Date.now() / 1000) + 120,
  };
  return { id, tool: 'Bash', summary: envelope.details, approval_v: 2, envelope, envelope_verified: true,
    envelope_sha256: await wire.approvalEnvelopeDigest(envelope), revision: 1, review_state: 'pending', ttl: 120 };
}

async function waitForCard(page, id) {
  await waitFor(page, `document.querySelector('#sheet').dataset.card.includes('${id}') &&
    import('./js/snap.js').then(m => m.S.asks.get('${id}')?.envelope_verified)`);
}

test('a parked renewal reports that the original call is still waiting', async t => {
  const web = await startWebServer({ publicDir: process.env.RENEWAL_PUBLIC });
  t.after(() => web.stop());
  const browser = await launch();
  t.after(() => browser.close());
  const url = web.url.replace('127.0.0.1', 'localhost');
  for (const [width, theme, lang] of [[390, 'light', 'zh'], [390, 'dark', 'en'], [1440, 'light', 'en'], [1440, 'dark', 'zh']]) {
    const label = `${width}-${theme}-${lang}`;
    await t.test(label, async t => {
      const host = await startFakeHost();
      t.after(() => host.stop());
      const touch = width === 390;
      host.st.prefs = { appearance: { language: lang, theme }, voice: { speak_replies: false } };
      const page = await newPage(browser, width, touch ? 844 : 900, theme, { touch, allow: [url, host.relay + '/'] });
      t.after(() => page.dispose());
      await navigate(page, host.newPairing(url + '?lang=' + lang));
      await waitState(page, 'awaiting-approval');
      await host.approve();
      await waitState(page, 'ready');
      await evaluate(page, `for (const id of ['phone-env-dismiss','a2hs-ok','confirm-no']) {
        const button = document.getElementById(id); if (button?.offsetParent) button.click();
      }`);
      await waitFor(page, "import('./js/api.js').then(m => m.canSign())");

      const old = await approval(host, 'a'.repeat(32), '1'.repeat(32));
      const fresh = await approval(host, 'b'.repeat(32), '2'.repeat(32));
      host.st.holdAnswers = true;
      host.st.onApp = async (_session, message, send) => {
        if (message.t !== 'approval_review') return false;
        await send({ t: 'approval_review_result', id: old.id, op: 'renew', event_id: message.event_id,
          ok: true, state: 'restart_requested', why: 'new_request_required', original_call_waiting: true });
        return true;
      };
      await host.ask(old);
      await waitForCard(page, old.id);
      host.forget(old.id);
      await host.send({ t: 'ask_done', id: old.id, result: 'deny', reason: 'timeout', renewable: true });
      await press(page, '#toast.on button', touch);
      await waitFor(page, `${toast}?.textContent && !${toast}.querySelector('button')`);
      const receipt = await evaluate(page, `${toast}.textContent`);
      if (screenshots) {
        mkdirSync(screenshots, { recursive: true });
        writeFileSync(join(screenshots, label + '.png'), await shoot(page));
      }
      assert.equal(receipt, copy[lang]);

      const reviews = host.log.filter(message => message.t === 'approval_review');
      assert.equal(reviews.length, 1);
      const [review] = reviews;
      assert.equal(review.id, old.id);
      assert.equal(review.op, 'renew');
      const device = host.devs.at(-1);
      const key = await webcrypto.subtle.importKey('raw', wire.unb64u(device.sk), 'Ed25519', false, ['verify']);
      assert.ok(await webcrypto.subtle.verify('Ed25519', key, wire.unb64u(review.sig),
        wire.approvalReviewMessage(host.channel, device.id, old, 'renew', review.event_id)));

      await host.ask(fresh);
      await waitForCard(page, fresh.id);
      await press(page, '#apprAllow', touch);
      const answers = () => host.log.filter(message => message.t === 'answer');
      for (let i = 0; i < 60 && !answers().length; i++) await sleep(50);
      assert.equal(answers().length, 1);
      const [answer] = answers();
      assert.deepEqual([answer.id, answer.ok], [fresh.id, true]);
      assert.ok(await webcrypto.subtle.verify('Ed25519', key, wire.unb64u(answer.sig),
        await wire.approvalV2Message(host.channel, device.id, fresh, 'allow', [])));
      assert.deepEqual(page.offsite, []);
    });
  }
});
