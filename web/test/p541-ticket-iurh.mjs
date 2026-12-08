#!/usr/bin/env node
// Exercise a real 390px remote against a local, paired Noise fixture.
import assert from 'node:assert/strict';
import { writeFileSync } from 'node:fs';
import { webcrypto } from 'node:crypto';
import { rect, tap, shoot, sleep, waitFor } from './browser.mjs';
import * as wire from '../../protocol/wire.js';
import { elevateChallenge } from '../public/js/faceid.js';

process.env.P541_LIBRARY = '1';
const { setup, fake, B, ev, web, OUT, currentCard } = await import('./p541.mjs');

const touch = async (page, selector) => {
  const { x, y } = await rect(page, selector);
  await tap(page, x, y);
};

try {
  const page = await setup(390, 844, 'light', false, false, { localKey: false });
  const old = currentCard();
  await touch(page, '#sheetClose');
  await waitFor(page, 'document.body.dataset.sheet === "0" && !document.getElementById("pending541").hidden');
  assert.equal(fake.log.filter(m => m.t === 'answer' || m.t === 'approval_review').length, 0);
  await fake.askDone(old.id, 'deny');

  async function offer(serial, withPasskey = false) {
    const id = String(serial).padStart(32, '0');
    const details = 'Bash\n{"command":"ffprobe clip.mp4; git push --force origin synthetic"}';
    const envelope = { ...old.envelope, request_id: id, action: 'Bash', details,
      close_intent: true, confirmation_trigger: 'git push --force' };
    const card = { ...old, id, summary: details, envelope,
      envelope_sha256: await wire.approvalEnvelopeDigest(envelope) };
    if (withPasskey) {
      card.fa = wire.b64u(new Uint8Array(16).fill(7));
      card.fa_s = 'local';
      card.fa_ch = wire.b64u(await elevateChallenge(fake.channel, fake.devs.at(-1).id,
        card.id, card.pk_kind, card.id, card.envelope_sha256));
    }
    await fake.ask(card);
    await waitFor(page, 'document.body.dataset.sheet === "1" && document.getElementById("action541").textContent.includes("git push --force")');
    return card;
  }

  const closable = await offer(54102);
  writeFileSync(OUT + '/iurh-390-trigger.png', await shoot(page));
  const beforeClose = fake.log.length;
  await touch(page, '#sheetClose');
  await waitFor(page, 'document.body.dataset.sheet === "0" && !document.getElementById("pending541").hidden');
  await fake.ask(closable);
  await sleep(150);
  assert.equal(await ev(page, 'document.body.dataset.sheet'), '0');
  assert.deepEqual(fake.log.slice(beforeClose).filter(m => ['answer', 'approval_review'].includes(m.t)), []);
  await touch(page, '#pending541');
  await waitFor(page, 'document.body.dataset.sheet === "1"');
  // Exercise the old protocol explicitly, independently of this client's close button.
  const reviews = [];
  fake.st.onApp = async (session, message, send) => {
    if (message.t !== 'approval_review') return false;
    const device = fake.devs.find(item => item.id === session.devId);
    const key = await webcrypto.subtle.importKey('raw', wire.unb64u(device.sk), 'Ed25519', false, ['verify']);
    assert.equal(message.op, 'dismiss');
    assert.equal(message.id, closable.id);
    assert.equal(message.envelope_sha256, closable.envelope_sha256);
    const bytes = wire.approvalReviewMessage(fake.channel, device.id,
      { ...closable, envelope_verified: true }, 'dismiss', message.event_id);
    assert.ok(await webcrypto.subtle.verify('Ed25519', key, wire.unb64u(message.sig), bytes));
    reviews.push(message);
    await send({ t: 'approval_review_result', id: message.id, op: 'dismiss',
      event_id: message.event_id, ok: true, state: 'dismissed' });
    return true;
  };
  await ev(page, `Promise.all([import('./js/api.js'), import('./js/snap.js')]).then(([api, snap]) =>
    api.approvalReview(snap.S.asks.get('${closable.id}'), 'dismiss'))`);
  await waitFor(page, 'document.body.dataset.sheet === "0" && document.getElementById("pending541").hidden');
  await fake.ask(closable);
  await sleep(150);
  assert.equal(await ev(page, 'document.body.dataset.sheet'), '0');
  assert.equal(reviews.length, 1);
  assert.equal(fake.log.filter(m => m.t === 'answer').length, 0);

  const failed = await offer(54103);
  const end = { t: 'ask_done', id: failed.id, result: 'gone', reason: 'verification_failed', why: 'passkey_credential' };
  await fake.send(end);
  await waitFor(page, 'document.body.dataset.sheet === "0" && document.body.innerText.includes("登记的密钥不一致")');
  writeFileSync(OUT + '/iurh-390-verification-failure.png', await shoot(page));
  await fake.send(end);
  await sleep(150);
  assert.equal(await ev(page, 'document.body.dataset.sheet'), '0');

  const browserFailure = await offer(54105, true);
  fake.st.onApp = async (session, message, send) => {
    if (message.t !== 'approval_review') return false;
    assert.equal(message.id, browserFailure.id);
    assert.equal(message.op, 'verify_failed');
    await send({ t: 'approval_review_result', id: 'f'.repeat(32), op: message.op,
      event_id: message.event_id, ok: true, state: 'verification_failed' });
    await sleep(70);  // An ack for a different request must not settle this one.
    assert.equal(await ev(page, 'document.body.dataset.sheet'), '1');
    await send({ t: 'approval_review_result', id: message.id, op: message.op,
      event_id: message.event_id, ok: true, state: 'verification_failed' });
    return true;
  };
  await ev(page, `Object.defineProperty(navigator.credentials, 'get', {
    configurable: true, value: async () => { throw new DOMException('test cancellation', 'NotAllowedError'); }
  })`);
  await waitFor(page, '!document.getElementById("apprAllow").disabled');
  await touch(page, '#apprAllow');
  await waitFor(page, 'document.body.dataset.sheet === "0" && document.body.innerText.includes("未完成通行密钥验证")');
  assert.equal(fake.log.filter(m => m.id === browserFailure.id && m.t === 'answer').length, 0);

  // Administrator card: a signed envelope binds the displayed command; the
  // terminal receipt is enough to explain why its sealed answer failed.
  const id = '54104'.padStart(32, '0');
  const command = 'cp clip.mp4 copy.mp4';
  const envelope = { ...old.envelope, request_id: id, details: command, close_intent: true, confirmation_trigger: command,
    special: { tool: 'AdminCommand' } };
  await fake.send({ t: 'elev', id, kind: 'sudo', n: '1'.repeat(32), epk: wire.b64u(new Uint8Array(32)),
    ttl: 120, cmd: command, why: 'Copy the source video into the test folder', effect: '',
    approval_v: 2, envelope, envelope_sha256: await wire.approvalEnvelopeDigest(envelope), revision: envelope.revision });
  await waitFor(page, 'document.querySelector("#elev .auth-action541")?.textContent.includes("cp clip.mp4 copy.mp4")');
  const beforeAdminClose = fake.log.length;
  await touch(page, '#elev .special-fold541');
  await waitFor(page, 'document.getElementById("elev").hidden && !document.getElementById("pending541").hidden');
  assert.deepEqual(fake.log.slice(beforeAdminClose).filter(m => ['elev_answer', 'approval_review'].includes(m.t)), []);
  await touch(page, '#pending541');
  await waitFor(page, '!document.getElementById("elev").hidden');
  await fake.send({ t: 'elev_done', id, result: 'bad_password', why: 'password_rejected' });
  await waitFor(page, 'document.getElementById("elev").hidden && document.body.innerText.includes("未接受输入的管理员密码")');
  writeFileSync(OUT + '/iurh-390-password-failure.png', await shoot(page));
  await page.dispose();
  console.log('PASS: regular and administrator close both defer, command trigger and terminal failure messages shown');
} finally {
  await B.close();
  await fake.stop();
  await web.stop();
}
