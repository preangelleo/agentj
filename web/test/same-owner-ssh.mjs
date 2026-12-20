// Paired web client, local Noise fixture and a virtual platform authenticator.
import assert from 'node:assert/strict';
import { randomBytes, createHash } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import { contrast } from '../public/js/palette-color.js';
import { join } from 'node:path';
import { startWebServer } from './serve.mjs';
import { sampleFriends, startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitFor, waitState, evaluate, shoot } from './browser.mjs';
import { ownerConfirmChallenge, verifyBindingAssertion } from '../public/js/ownergrant.js';

const out = process.env.SSH_QA_OUT || 'reports/qa/vr-same-owner-channel-1219/web/';
mkdirSync(out, { recursive: true });
const web = await startWebServer();
web.url = web.url.replace('127.0.0.1', 'localhost');
const fake = await startFakeHost(), browser = await launch();
const fid = 'AJ-0000-0000-0000-0000';
const click = (page, selector) => evaluate(page, `document.querySelector('${selector}').click()`);
const ready = (page, on) => waitFor(page, `document.querySelector('#fr-ssh-keys:enabled')?.checked === ${on}`);
const shot = async (page, name) => {
  await waitFor(page, '!document.querySelector("#toast.on, #notice-fifo.on")', 12000);
  writeFileSync(join(out, name + '.png'), await shoot(page, ''));
};
const results = [];
try {
  for (const width of [390, 1440]) for (const scheme of ['light', 'dark']) {
    const lang = scheme === 'dark' ? 'en' : 'zh', tag = width + '-' + scheme + '-' + lang;
    const page = await newPage(browser, width, width === 390 ? 844 : 1050, scheme,
      { touch: width === 390, allow: [web.url, fake.relay + '/'] });
    const f = { id: fid, name: 'Demo', group: 'default', blocked: false, same_owner: 'none', ssh_local: false,
      ssh_remote: false, ssh_epoch: 1, ssh_relationship: randomBytes(16).toString('hex') };
    fake.st.prefs = { appearance: { language: lang, theme: scheme } };
    fake.friends({ ...sampleFriends(), friends: [f], pending: [] });
    const receipts = [], ratios = [];
    let entry;
    fake.st.onApp = async (c, m, reply) => {
      if (m.t === 'pk_peer_req') {
        await reply({ t: 'pk_peer_res', r: m.r, ok: true, mode: 'direct' });
        await reply({ t: 'pk_offer', n: randomBytes(32).toString('base64url') });
      } else if (m.t === 'pk_reg') {
        entry = { id: m.id, alg: m.alg, spki: m.spki, rp: 'localhost', dev: c.devId, sign_pub: m.roster_sign_pub, bind: m.roster_sig };
        await reply({ t: 'pk_reg_res', ok: true });
      } else if (m.t === 'fr_set') {
        const target = { friend: fid, op: 'owner-confirm-v3', value: createHash('sha256')
          .update(['agentj-ssh-consent-v1', fid, f.ssh_relationship, f.ssh_epoch, f.ssh_local ? 'off' : 'on'].join('\n')).digest('hex').slice(0, 32) };
        const challenge = await ownerConfirmChallenge(target, m.n, fake.channel, c.devId);
        const signed = m.friend === fid && m.op === target.op && m.value === target.value && await fake.verifyControl(c, 'fr_set', m, target);
        const uv = await verifyBindingAssertion(entry, m.fa, challenge, { rp: 'localhost', origin: new URL(web.url).origin });
        const ok = signed && uv && receipts.length !== 0; // first write refused
        receipts.push({ signed, uv, ok });
        if (ok) { f.ssh_local = !f.ssh_local; f.ssh_epoch++; }
        await reply({ t: 'ctl_res', r: m.r, action: 'fr_set', ok });
      } else return false;
      return true;
    };
    await navigate(page, fake.newPairing(web.url + '?lang=' + lang));
    await waitState(page, 'awaiting-approval'); await fake.approve(); await waitState(page, 'ready');
    await page.send('WebAuthn.enable', { enableUI: false });
    await page.send('WebAuthn.addVirtualAuthenticator', { options: { protocol: 'ctap2', transport: 'internal',
      hasResidentKey: true, hasUserVerification: true, isUserVerified: true, automaticPresenceSimulation: true } });
    await evaluate(page, 'PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable=async()=>true');
    await click(page, '#setup-faceid');
    await waitFor(page, '!document.querySelector("#confirm").hidden');
    await click(page, '#confirm-yes');
    await waitFor(page, "import('./js/store.js').then(async s=>(await s.dbGet('host')).pk===true)");
    await fake.send(scheme === 'light'
      ? { t: 'theme', v: 1, id: 'qa-light', colors: { menu: { background: '#faf9f5', panel: '#f0eee6', text: '#141414', accent: '#141414', line: '#e3dacc' } } }
      : { t: 'theme', v: 1, factory: 'robots' });
    const bg = scheme === 'light' ? '#faf9f5' : '#2c2b26';
    await waitFor(page, `getComputedStyle(document.documentElement).getPropertyValue('--menu-bg').trim()==='${bg}'`);
    await evaluate(page, 'document.getElementById("phone-env-dismiss")?.click();document.getElementById("a2hs-ok")?.click()');
    await evaluate(page, `import('./js/friends.js').then(api=>api.open('detail','${fid}'))`);
    await waitFor(page, '!!document.querySelector("#fr-hold-for-owner")');
    assert.equal(await evaluate(page, '!!document.querySelector("#fr-ssh-keys")'), false);
    await shot(page, tag + '-ordinary');
    f.same_owner = 'active';
    await fake.send({ t: 'fr_changed', friend: fid });
    await ready(page, false);
    assert.ok(await evaluate(page, 'document.querySelector("#fr-ssh-keys").closest("label").getBoundingClientRect().height>=44 && document.documentElement.scrollWidth<=innerWidth'));
    await shot(page, tag + '-default');
    for (const action of ['cancel', 'refuse', 'enable', 'disable']) {
      await click(page, '#fr-ssh-keys');
      await waitFor(page, '!document.querySelector("#confirm").hidden');
      const text = await evaluate(page, 'document.querySelector("#confirm-text").textContent');
      assert.ok(text.includes(fid) && text.includes(lang === 'zh' ? '远程登录' : 'remote login'));
      await waitFor(page, 'document.querySelector("#confirm").dataset.popupSystem === "center"');
      const [fg, bg, alpha] = await evaluate(page, `(() => {
        const p = getComputedStyle(document.querySelector('#confirm-text'));
        return [p.color, getComputedStyle(document.querySelector('#confirm .box')).backgroundColor, +p.opacity];
      })()`);
      const rgb = value => value.match(/[0-9]+/g).map(Number);
      const hex = channels => '#' + channels.map(c => Math.round(c).toString(16).padStart(2, '0')).join('');
      const background = rgb(bg);
      assert.equal(background.length, 3);
      const ink = rgb(fg).map((c, i) => alpha * c + (1 - alpha) * background[i]);
      const ratio = contrast(hex(ink), hex(background));
      assert.ok(ratio >= 4.5, tag + ' SSH confirmation contrast: ' + ratio);
      ratios.push(Number(ratio.toFixed(2)));
      if (action === 'enable') await shot(page, tag + '-confirm');
      await click(page, action === 'cancel' ? '#confirm-no' : '#confirm-yes');
      await ready(page, action === 'enable');
      if (action === 'cancel') assert.equal(receipts.length, 0);
      if (action === 'enable') {
        const previous = await evaluate(page, 'document.querySelector("#fr-ssh-state").textContent');
        f.ssh_remote = true;
        await fake.send({ t: 'fr_changed', friend: fid });
        await waitFor(page, `document.querySelector('#fr-ssh-state')?.textContent!==${JSON.stringify(previous)}`);
        await shot(page, tag + '-both');
      }
    }
    assert.deepEqual(receipts, [false, true, true].map(ok => ({ signed: true, uv: true, ok })));
    results.push({ tag, receipts, ratios });
    await page.dispose();
  }
  writeFileSync(join(out, 'checks.json'), JSON.stringify(results, null, 2));
  console.log('SSH consent PASS', results.length, 'layouts');
} finally { await browser.close(); await fake.stop(); await web.stop(); }
