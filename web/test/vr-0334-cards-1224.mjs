#!/usr/bin/env node
// vr-0334-integ1-1224, the real page + fake host in headless Chromium, zh + en, 390 px:
//   two keys (#47)   a key card with two fields: saved with only the second one filled → the line names the FIRST key, its field gets the
//                    focus, the second value stays and nothing is sent; the connection drops with only the second one typed → both are
//                    wiped, so the line names both
//   pickup (#106)    the host did not recognise the fingerprint → the words name the button that is on this card, not 「同意」
//   node web/test/vr-0334-cards-1224.mjs          (OUT=<dir> also writes screenshots, never with a value in a field)
import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, evaluate, navigate, waitFor, waitState, shoot, sleep } from './browser.mjs';
import { approvalEnvelopeDigest, b64u } from '../../protocol/wire.js';

const OUT = process.env.OUT || '';
if (OUT) mkdirSync(OUT, { recursive: true });
const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*' });
const base = web.url.replace('127.0.0.1', 'localhost');            // WebAuthn refuses an IP address
const fake = await startFakeHost(), B = await launch();
const hex = (n) => Buffer.from(webcrypto.getRandomValues(new Uint8Array(n))).toString('hex');
const NAMES = ['SERVICE_CLIENT_ID', 'SERVICE_CLIENT_SECRET'];
const fields = `[...document.querySelectorAll('#elev .elev-input')]`;
const line = `(()=>{const e=document.getElementById('elev-empty');return e.hidden||!e.getClientRects().length?'':e.textContent})()`;
let failed = 0;
const C = async (name, fn) => { try { await fn(); console.log('PASS ' + name); } catch (e) { failed++; console.log('FAIL ' + name + ': ' + (e.message || e)); } };
const snap = async (p, name) => { if (OUT) writeFileSync(`${OUT}/${name}.png`, await shoot(p)); };

async function paired(lang) {
  fake.reset();
  const p = await newPage(B, 390, 844, 'light', { touch: true, allow: [web.url, base, fake.relay + '/'] });
  await navigate(p, fake.newPairing(base + '?lang=' + lang));
  await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
  await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
  return p;
}
async function twoKeys(p) {
  const pair = await webcrypto.subtle.generateKey({ name: 'X25519' }, true, ['deriveBits']);
  const m = { t: 'elev', id: hex(16), kind: 'secret', n: hex(16), epk: b64u(new Uint8Array(await webcrypto.subtle.exportKey('raw', pair.publicKey))), ttl: 300, tries: 3,
    name: NAMES.join(', '), names: NAMES, purpose: 'calendar', dest: 'env:~/.config/acme/calendar.env', verify: '', button_only: true, passkey_required: false };
  await fake.send(m);
  await waitFor(p, `document.getElementById('elev')?.hidden===false&&${fields}.length===2`);
  await waitFor(p, `document.activeElement===${fields}[0]`);   // the card focuses its first field 60 ms after it shows; typing before that lands there
  await evaluate(p, `(()=>{${fields}[1].focus();return true})()`);
  await p.send('Input.insertText', { text: 'only-the-second-one' });
  return m;
}
const asks = (p, name) => evaluate(p, `import('./js/t.js').then((m)=>m.t('elev.secret.empty',{name:${JSON.stringify(name)}}))`);

try {
  for (const lang of ['zh', 'en']) {
    await C(`${lang}: only the second key filled, saved → the line names the first key`, async () => {
      const p = await paired(lang), m = await twoKeys(p);
      await evaluate(p, `(()=>{document.getElementById('elev-allow').click();return true})()`); await sleep(300);
      const said = await evaluate(p, line);
      assert.equal(said, await asks(p, NAMES[0]));
      assert.ok(said.includes(NAMES[0]) && !said.includes(NAMES[1]), said);
      assert.deepEqual(await evaluate(p, `${fields}.map((i)=>[i.value.length>0,document.activeElement===i])`), [[false, true], [true, false]], 'the first field has the focus, the second keeps its value');
      assert.equal(fake.log.filter((x) => x.t === 'elev_answer' && x.id === m.id).length, 0, 'nothing sent');
      await p.dispose();
    });
    await C(`${lang}: only the second key typed, the connection drops → both are gone, the line names both`, async () => {
      const p = await paired(lang), m = await twoKeys(p);
      fake.kick(1006);
      await waitFor(p, `window.__ajState!=='ready'`); await waitState(p, 'ready', 20000);
      await fake.send(m); await sleep(500);
      assert.deepEqual(await evaluate(p, `${fields}.map((i)=>i.value.length)`), [0, 0], 'both fields are empty');
      assert.equal(await evaluate(p, line), await asks(p, NAMES.join(', ')));
      await snap(p, `two-keys-drop-${lang}`);
      await p.dispose();
    });
    await C(`${lang}: the fingerprint was not recognised → the words name this card's button`, async () => {
      const p = await paired(lang);
      const envelope = { v: 2, channel: fake.channel, session: String(fake.st.epoch), request_id: hex(16), revision: 1, nonce: 'nonce-1', title: '', action: 'link', details: 'DEMO_LINK\nlink', effects: ['credentials'], plan: null,
        source: { message_id: null, root_message_id: null, channel: 'unknown', time: null, sender: '', text: '', verified: false, suspicious: true, history_outside_window: false, initiator: 'Agent J', task_record: '', chain: [] },
        expires_at: Math.floor(Date.now() / 1000) + 600 };
      const m = { t: 'secret_out', id: envelope.request_id, n: hex(16), kind: 'text', name: 'DEMO_LINK', purpose: 'link', filename: '', size: 12, ttl: 600, fa: b64u(new Uint8Array(16).fill(5)), fa_s: 'local',
        approval_v: 2, envelope, envelope_sha256: await approvalEnvelopeDigest(envelope), revision: 1, review_state: 'pending' };
      await fake.send(m);
      await waitFor(p, `document.querySelector('#sout-open')?.getClientRects().length>0`);
      const button = (await evaluate(p, `document.querySelector('#sout-open').textContent`)).trim();
      await fake.send({ t: 'secret_out_err', id: m.id, why: 'passkey' });
      await waitFor(p, `[...document.querySelectorAll('.toast.on')].length>0`, 5000);
      const said = await evaluate(p, `document.querySelector('.toast.on').textContent`);
      await snap(p, `pickup-refused-${lang}`);
      assert.ok(button && said.includes(lang === 'zh' ? `「${button}」` : `“${button}”`), `button ${button} · said ${said}`);
      assert.doesNotMatch(said, /同意|Approve/);
      await p.dispose();
    });
  }
} finally { await B.close(); await fake.stop(); await web.stop(); }
console.log(failed ? `FAILED ${failed}` : 'vr-0334-cards ALL PASS');
process.exit(failed ? 1 : 0);
