// Paired Chromium over Noise. The native waiter is exercised separately by the Host regression.
import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import * as wire from '../../protocol/wire.js';
import { elevateChallenge } from '../public/js/faceid.js';
import { evaluate, launch, navigate, newPage, rect, shoot, sleep, tap, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const sheet = "document.body.dataset.sheet";
const command = 'printf delivered >> delivery-check.txt';
const shots = process.env.APPROVAL_SCREENSHOTS;

async function press(page, selector, touch) {
  await waitFor(page, `document.querySelector(${JSON.stringify(selector)})?.checkVisibility()`);
  await sleep(260);
  const { x, y } = await rect(page, selector);
  if (touch) return tap(page, x, y);
  for (const type of ['mousePressed', 'mouseReleased'])
    await page.send('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: 1 });
}

async function shot(page, path) {
  if (!shots) return;
  await sleep(320);  // Capture after the card's entrance animation.
  mkdirSync(shots, { recursive: true });
  writeFileSync(join(shots, path + '.png'), await shoot(page));
}

async function card(host, serial, { child = false, credential = null } = {}) {
  const id = serial.toString(16).padStart(32, '0');
  const zh = host.st.prefs.appearance.language === 'zh';
  const action = zh ? '记录交付检查结果' : 'Record delivery check';
  const details = `${command}\n— ${action}`;
  const source = { channel: 'phone', verified: true, sender: zh ? '主人' : 'Owner', message_id: 1,
    text: zh ? '整理这周的交付报告' : 'Prepare the weekly delivery report',
    ...(child ? { chain: ['Claude', zh ? '交付助手' : 'Delivery assistant'] } : {}) };
  const envelope = { v: 2, channel: host.channel, session: String(host.st.epoch), request_id: id, revision: 1,
    nonce: id, title: action, source, action, details, effects: [],
    reason: '把交付检查结果追加到报告目录。', reason_en: 'Append the result to the delivery report folder.',
    close_intent: true, expires_at: Math.ceil(Date.now() / 1000) + 120 };
  const digest = await wire.approvalEnvelopeDigest(envelope);
  const item = { id, tool: 'Bash', summary: details, approval_v: 2, envelope,
    envelope_sha256: digest, revision: 1, review_state: 'pending', ttl: 120 };
  if (credential) {
    const device = host.devs.at(-1).id;
    Object.assign(item, { passkey_required: true, fa: credential, fa_s: 'local', pk_kind: 'sandbox',
      envelope_fa_ch: wire.b64u(await elevateChallenge(host.channel, device, id, 'sandbox', id, digest)) });
  }
  return item;
}

async function virtualPasskey(page) {
  await page.send('WebAuthn.enable');
  await page.send('WebAuthn.addVirtualAuthenticator', { options: { protocol: 'ctap2', transport: 'internal',
    hasResidentKey: true, hasUserVerification: true, isUserVerified: true, automaticPresenceSimulation: true } });
  return evaluate(page, `navigator.credentials.create({publicKey: {
    challenge: crypto.getRandomValues(new Uint8Array(32)), rp: {name: 'Agent J'}, timeout: 5000,
    user: {id: new Uint8Array([1]), name: 'owner', displayName: 'Owner'},
    pubKeyCredParams: [{type: 'public-key', alg: -7}],
    authenticatorSelection: {authenticatorAttachment: 'platform', residentKey: 'required', userVerification: 'required'}
  }}).then(c => c.id)`);
}

test('command approval lifecycle on a paired narrow-screen remote', async t => {
  const web = await startWebServer({ publicDir: process.env.APPROVAL_PUBLIC });
  t.after(() => web.stop());
  const browser = await launch();
  t.after(() => browser.close());
  const url = web.url.replace('127.0.0.1', 'localhost');
  for (const [lang, theme, touch] of [['zh', 'light', true], ['en', 'dark', false]]) {
    await t.test(lang, async t => {
      const host = await startFakeHost();
      t.after(() => host.stop());
      host.st.prefs = { appearance: { language: lang, theme }, voice: { speak_replies: false } };
      const page = await newPage(browser, 390, 844, theme, { touch, allow: [url, host.relay + '/'],
        ua: touch ? undefined : 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36' });
      t.after(() => page.dispose());
      await navigate(page, host.newPairing(url + '?lang=' + lang));
      await waitState(page, 'awaiting-approval');
      await host.approve();
      await waitState(page, 'ready');
      await evaluate(page, `for (const id of ['phone-env-dismiss','a2hs-ok','confirm-no']) {
        const button = document.getElementById(id); if (button?.offsetParent) button.click();
      }`);
      await waitFor(page, "import('./js/api.js').then(m => m.canSign())");
      const pressHere = selector => press(page, selector, touch);
      const closed = () => waitFor(page, sheet + ' === "0"');
      const actionFrames = id => host.log.filter(m => m.id === id && ['answer', 'approval_review'].includes(m.t));
      const open = async item => {
        await host.ask(item);
        await waitFor(page, `document.querySelector('#sheet').dataset.card.includes('${item.id}') &&
          import('./js/snap.js').then(m => m.S.asks.get('${item.id}')?.envelope_verified)`);
      };
      const received = [];
      const route = async (session, message, send) => {
        // An old browser's terminal dismissal is modeled so it fails on the emitted frame.
        if (message.t === 'approval_review' && message.op === 'dismiss') {
          await send({t: 'approval_review_result', id: message.id, op: message.op,
            event_id: message.event_id, ok: true, state: 'dismissed'});
          return true;
        }
        if (message.t !== 'answer') return false;
        const item = host.st.asksOpen.get(message.id);
        const device = host.devs.find(d => d.id === session.devId);
        assert.ok(item && device, 'only a paired device can answer an open request');
        const key = await webcrypto.subtle.importKey('raw', wire.unb64u(device.sk), 'Ed25519', false, ['verify']);
        const payload = await wire.approvalV2Message(host.channel, device.id, {...item, envelope_verified: true},
          message.ok ? 'allow' : 'deny', []);
        assert.ok(await webcrypto.subtle.verify('Ed25519', key, wire.unb64u(message.sig), payload));
        received.push(message);
        if (!host.st.holdAnswers) await host.askDone(item.id, message.ok ? 'allow' : 'deny');
        return true;
      };
      host.st.onApp = route;
      const waitAnswer = async item => {
        for (let i = 0; i < 60 && !received.some(m => m.id === item.id); i++) await sleep(50);
        assert.equal(received.filter(m => m.id === item.id).length, 1, 'one signed answer for the request');
        return received.find(m => m.id === item.id);
      };
      const approve = async item => {
        await pressHere('#apprAllow');
        const answer = await waitAnswer(item);
        assert.equal(answer.ok, true);
        await closed();
        return answer;
      };

      await t.test('child approves once and ignores a queued copy after the receipt', async t => {
        const child = await card(host, 1, { child: true });
        t.after(() => host.askDone(child.id, 'allow'));
        await open(child);
        await shot(page, lang + '-child');
        await approve(child);
        await shot(page, lang + '-approved');
        await host.send({ t: 'ask', ...child });
        await sleep(330);
        assert.equal(await evaluate(page, sheet), '0', 'the host already settled this request');
        await waitAnswer(child);
      });

      await t.test('later terminal receipts cannot revive an already approved child card', async t => {
        const child = await card(host, 8, { child: true });
        t.after(() => host.askDone(child.id, 'allow'));
        await open(child);
        await approve(child);
        for (let serial = 100; serial < 356; serial++) {
          await host.send({ t: 'ask_done', id: serial.toString(16).padStart(32, '0'), result: 'allow' });
        }
        await host.send({ t: 'ask', ...child });
        // These encrypted frames are ordered. A subsequent card must render
        // only after the browser has processed the delayed copy above.
        const next = await card(host, 9, { child: true });
        t.after(() => host.askDone(next.id, 'deny'));
        await host.ask(next);
        await waitFor(page, `import('./js/snap.js').then(m => m.S.asks.get('${next.id}')?.envelope_verified)`);
        assert.equal(await evaluate(page, `import('./js/snap.js').then(m => m.S.asks.has('${child.id}'))`),
          false, 'the settled child request must never re-enter the pending queue');
        assert.deepEqual(actionFrames(child.id).map(m => m.t), ['answer']);
      });

      await t.test('close defers the child and the same pending card can reopen', async t => {
        const child = await card(host, 2, { child: true });
        t.after(() => host.askDone(child.id, 'deny'));
        await open(child);
        await pressHere('#sheetClose');
        await closed();
        assert.deepEqual(actionFrames(child.id).map(m => m.op || m.t), [], 'close emits no approval or refusal');
        await shot(page, lang + '-deferred');
        await pressHere('#pending541');
        await waitFor(page, sheet + ' === "1"');
        await approve(child);
      });

      await t.test('expired child renews and approves a fresh card only', async () => {
        const old = await card(host, 3, { child: true });
        const fresh = await card(host, 4, { child: true });
        await open(old);
        host.forget(old.id);
        host.st.onApp = async (session, message, send) => {
          if (message.t !== 'approval_review' || message.op !== 'renew') return route(session, message, send);
          assert.equal(message.id, old.id);
          await send({t: 'approval_review_result', id: old.id, op: 'renew', event_id: message.event_id,
            ok: true, state: 'restart_requested', original_call_waiting: true});
          return true;
        };
        await host.send({t: 'ask_done', id: old.id, result: 'deny', reason: 'timeout', renewable: true});
        await pressHere('#toast.on button');
        const line = lang === 'zh' ? '原请求仍在等待。批准新卡后，操作会接着执行。'
          : 'The original request is still waiting. Approve the new card to resume it.';
        await waitFor(page, `document.querySelector('#toast.on')?.textContent === ${JSON.stringify(line)}`);
        await shot(page, lang + '-renew');
        assert.deepEqual(actionFrames(old.id).map(m => m.op || m.t), ['renew']);
        await open(fresh);
        await approve(fresh);
      });

      await t.test('main-thread explicit deny still works after folding', async t => {
        const main = await card(host, 5);
        t.after(() => host.askDone(main.id, 'deny'));
        await open(main);
        await pressHere('#sheetClose');
        await closed();
        assert.deepEqual(actionFrames(main.id), []);
        await pressHere('#pending541');
        await pressHere('#apprDeny');
        assert.equal((await waitAnswer(main)).ok, false);
        await closed();
      });

      await t.test('main-thread approval follows the same one-answer path', async () => {
        const main = await card(host, 7);
        await open(main);
        await approve(main);
        assert.deepEqual(actionFrames(main.id).map(m => m.t), ['answer']);
      });

      await t.test('fingerprint close stays pending and approval uses one verified ceremony', async () => {
        const proof = await virtualPasskey(page);
        const uv = await card(host, 6, { credential: proof });
        await open(uv);
        await shot(page, lang + '-fingerprint');
        await pressHere('#sheetClose');
        await closed();
        assert.deepEqual(actionFrames(uv.id), []);
        await pressHere('#pending541');
        host.st.holdAnswers = true;
        await pressHere('#apprAllow');
        const response = await waitAnswer(uv);
        assert.equal(response.ok, true);
        assert.equal(response.fa.id, proof);
        await closed();  // While the Host receipt is deliberately delayed.
        await host.askDone(uv.id, 'allow');
        await host.send({t: 'ask', ...uv});
        await sleep(330);
        assert.equal(await evaluate(page, sheet), '0');
        await waitAnswer(uv);
      });
      assert.deepEqual(page.offsite, []);
    });
  }
});
