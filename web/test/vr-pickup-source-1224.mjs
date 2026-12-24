#!/usr/bin/env node
// vr-cloud-pickup-source-1224, real page + fake host in headless Chromium with a CDP virtual authenticator:
//   pickup    a card whose source is unknown has no source block and no warning; its name and purpose show; one real
//             WebAuthn assertion (user verified) opens it and the value shows; the signed fields are the card's own
//   source    a card whose original message is known still shows that message
//   refusals  every reason the host can give says its own words, in Chinese and in English
//   node web/test/vr-pickup-source-1224.mjs          (OUT=<dir> also writes screenshots)
import assert from 'node:assert/strict';
import { createHash, webcrypto } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, evaluate, navigate, waitFor, waitState, shoot, sleep } from './browser.mjs';
import * as wire from '../../protocol/wire.js';
import { elevateChallenge, secretOutDigest, secretOutFields } from '../public/js/faceid.js';

const OUT = process.env.OUT || '';
if (OUT) mkdirSync(OUT, { recursive: true });
const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*' });
const base = web.url.replace('127.0.0.1', 'localhost');            // WebAuthn refuses an IP address as rp id
const fake = await startFakeHost();
const B = await launch();
const hex = (n) => Buffer.from(webcrypto.getRandomValues(new Uint8Array(n))).toString('hex');
const text = (p, sel) => evaluate(p, `document.querySelector(${JSON.stringify(sel)})?.textContent || ''`);
const shown = (sel) => `(() => { const e = document.querySelector(${JSON.stringify(sel)}); return !!e && e.getClientRects().length > 0; })()`;
const VALUE = 'synthetic-value-1224';
const UNKNOWN = { message_id: null, root_message_id: null, channel: 'unknown', time: null, sender: '', text: '', verified: false, suspicious: true,
  history_outside_window: false, initiator: '主 Agent J', task_record: '', chain: [] };
const PLACEHOLDERS = ['找不到是谁发起的', '无法核证这条外部材料是谁发起的'];      // what an earlier host still puts in the envelope
let failed = 0;
const C = async (name, fn) => { try { await fn(); console.log('PASS ' + name); } catch (e) { failed++; console.log('FAIL ' + name + ': ' + (e.stack || e)); } };

async function paired(lang) {
  fake.reset();
  const p = await newPage(B, 390, 844, 'light', { touch: true, allow: [web.url, base, fake.relay + '/'] });
  await navigate(p, fake.newPairing(base + '?lang=' + lang));
  await waitState(p, 'awaiting-approval');
  await fake.approve();
  await waitState(p, 'ready');
  await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
  await p.send('WebAuthn.enable', { enableUI: false });
  const { authenticatorId } = await p.send('WebAuthn.addVirtualAuthenticator', { options: { protocol: 'ctap2', transport: 'internal',
    hasResidentKey: true, hasUserVerification: true, isUserVerified: true, automaticPresenceSimulation: true } });
  const made = await evaluate(p, `navigator.credentials.create({ publicKey: { rp: { id: 'localhost', name: 'Agent J' }, challenge: new Uint8Array(32),
    user: { id: new Uint8Array(16), name: 'owner', displayName: 'owner' }, pubKeyCredParams: [{ type: 'public-key', alg: -7 }],
    authenticatorSelection: { authenticatorAttachment: 'platform', userVerification: 'required' } } }).then((c) => {
      const b = (u) => btoa(String.fromCharCode(...new Uint8Array(u))).replace(/\\+/g, '-').replace(/\\//g, '_').replace(/=+$/, '');
      return { id: b(c.rawId), spki: b(c.response.getPublicKey()) }; })`);
  return { p, made, authenticatorId };
}
async function card(cred, source, over = {}) {
  const id = hex(16);
  const envelope = { v: 2, channel: fake.channel, session: String(fake.st.epoch), request_id: id, revision: 1, nonce: 'nonce-1', title: '', source,
    action: '把连接链接交给主人', details: 'DEMO_LINK\n把连接链接交给主人', effects: ['credentials'], plan: null, expires_at: Math.floor(Date.now() / 1000) + 600 };
  return { t: 'secret_out', id, n: hex(16), kind: 'text', name: 'DEMO_LINK', purpose: '把连接链接交给主人', filename: '', size: VALUE.length, ttl: 600,
    fa: cred, fa_s: 'local', approval_v: 2, envelope, envelope_sha256: await wire.approvalEnvelopeDigest(envelope), revision: 1, review_state: 'pending', ...over };
}
const b64 = (s) => Buffer.from(s, 'base64url');
/** The host's own check of the assertion: this card's challenge, user presence + verification, and the real signature. */
async function verified(m, open, spki) {
  const challenge = await elevateChallenge(fake.channel, fake.devs.at(-1).id, m.id, 'secret_out', m.n, await secretOutDigest(secretOutFields(m)));
  const client = JSON.parse(b64(open.fa.cd));
  assert.equal(client.challenge, Buffer.from(challenge).toString('base64url'), 'the assertion is bound to this card');
  const auth = b64(open.fa.ad);
  assert.equal(auth[32] & 5, 5, 'user present and verified');
  const key = await webcrypto.subtle.importKey('spki', b64(spki), { name: 'ECDSA', namedCurve: 'P-256' }, false, ['verify']);
  const der = b64(open.fa.sig), raw = Buffer.alloc(64);
  for (let i = 0, at = 2; i < 2; i++) { const n = der[at + 1], int = der.subarray(at + 2, at + 2 + n); const v = int.subarray(Math.max(0, n - 32)); v.copy(raw, 32 * i + 32 - v.length); at += 2 + n; }
  assert.ok(await webcrypto.subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, key, raw,
    Buffer.concat([auth, createHash('sha256').update(b64(open.fa.cd)).digest()])), 'the authenticator signature verifies');
}
const cardReady = (p) => waitFor(p, `${shown('#sout-open')} && !document.querySelector('#sout-open').disabled`);

try {
  for (const lang of ['zh', 'en']) {
    const { p, made } = await paired(lang);
    await C(`${lang}: a card with an unknown source opens with one fingerprint and shows no source alarm`, async () => {
      const m = await card(made.id, UNKNOWN);
      await fake.send(m); await cardReady(p); await sleep(300);
      assert.equal(await evaluate(p, shown('#sout .auth-warn541')), false, 'no warning');
      assert.equal(await evaluate(p, shown('#sout .auth-source541')), false, 'no source block');
      assert.ok((await text(p, '#sout-title')).includes('把连接链接交给主人'));
      assert.ok((await text(p, '#sout')).includes('把连接链接交给主人'));
      if (OUT) writeFileSync(`${OUT}/pickup-${lang}.png`, await shoot(p));
      const at = fake.log.length;
      await p.send('Runtime.evaluate', { expression: `document.querySelector('#sout-open').click()`, userGesture: true });
      let open; for (let i = 0; i < 100 && !open; i++) { open = fake.log.slice(at).find((x) => x.t === 'secret_out_open'); if (!open) await sleep(50); }
      assert.ok(open, 'the page sent the open request');
      assert.deepEqual([open.id, open.n], [m.id, m.n]);
      await verified(m, open, made.spki);
      await fake.send({ t: 'secret_out_val', id: m.id, kind: 'text', filename: '', value: VALUE });
      await fake.send({ t: 'secret_out_done', id: m.id, result: 'picked', at: Date.now() });
      await waitFor(p, `document.querySelector('#sout-value')?.textContent.includes(${JSON.stringify(VALUE)})`, 5000);
      await evaluate(p, `document.querySelector('#sout-done').click()`);
      await waitFor(p, `document.querySelector('#sout').hidden`);
    });
    await C(`${lang}: an earlier host's placeholder text is not shown either; a known message still is`, async () => {
      for (const placeholder of PLACEHOLDERS) {
        const m = await card(made.id, { ...UNKNOWN, text: placeholder, role: 'unknown_external', material_unknown: 'unverified_tool_material' });
        await fake.send(m); await cardReady(p); await sleep(200);
        assert.equal(await evaluate(p, shown('#sout .auth-source541') + '||' + shown('#sout .auth-warn541')), false);
        assert.ok(!(await evaluate(p, `document.querySelector('#sout').innerText`)).includes(placeholder));
        await fake.send({ t: 'secret_out_done', id: m.id, result: 'declined' }); await sleep(100);
      }
      const known = { ...UNKNOWN, channel: 'phone', sender: '你', text: '把链接发给我', message_id: 7, time: Date.now(), role: 'unknown_external', material_unknown: 'unverified_tool_material' };
      const m = await card(made.id, known);
      await fake.send(m); await cardReady(p); await sleep(200);
      assert.ok(await evaluate(p, shown('#sout .auth-source541')));
      assert.ok((await text(p, '#sout .auth-text541')).includes('把链接发给我'));
      assert.equal(await evaluate(p, shown('#sout .auth-warn541')), false);
      if (OUT) writeFileSync(`${OUT}/pickup-known-${lang}.png`, await shoot(p));
      await fake.send({ t: 'secret_out_done', id: m.id, result: 'declined' }); await sleep(100);
    });
    await C(`${lang}: each refusal says its own reason; a finished card leaves, the others stay`, async () => {
      const reasons = await evaluate(p, `Promise.all([import('./js/secretout.js'), import('./js/t.js'), import('./js/pkassist.js')]).then(([s, m]) => Object.fromEntries(Object.entries(s.REFUSED).map(([why, key]) => [why, m.t(key)])))`);
      const words = [];
      for (const [why, expected] of Object.entries(reasons)) {
        const m = await card(made.id, UNKNOWN);
        await fake.send(m); await cardReady(p);
        await fake.send({ t: 'secret_out_err', id: m.id, why });
        await waitFor(p, `[...document.querySelectorAll('.toast,#toast')].some((n) => n.textContent.includes(${JSON.stringify(expected)}))`, 5000);
        words.push(expected);
        assert.equal(await evaluate(p, shown('#sout')), !['expired', 'gone', 'pairing'].includes(why), why);
        await fake.send({ t: 'secret_out_done', id: m.id, result: 'declined' }); await sleep(100);
      }
      assert.equal(new Set(words).size, 9);
    });
    await p.dispose();
  }
} finally { await B.close(); await fake.stop(); await web.stop(); }
console.log(failed ? `FAILED ${failed}` : 'ALL PASS');
process.exit(failed ? 1 : 0);
