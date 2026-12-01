// The real paired page, encrypted transport, and Chromium WebAuthn with synthetic credentials.
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { evaluate, key, launch, navigate, newPage, rect, shoot, sleep, tap, waitFor, waitState } from './browser.mjs';
import { b64u } from '../../protocol/wire.js';
import { elevateChallenge } from '../public/js/faceid.js';
import { verifyBindingAssertion } from '../public/js/ownergrant.js';

const snapshot = JSON.parse(readFileSync(new URL('./fixtures/p131-setup.json', import.meta.url)));
const action = 'browser_profile_decide';
const confirm = '!document.getElementById("confirm").hidden';
const checklist = '!document.getElementById("setup-view").hidden';
const row = '[data-id="browser"]';
const rowButton = row + ' #setup-adopt-browser-browser';
const out = process.env.AJ_EGOLITE_OUT || 'reports/qa/egolite-consent';
const browser = await launch();
mkdirSync(out, { recursive: true });

async function click(p, selector, touch = false) {
  await evaluate(p, `document.querySelector(${JSON.stringify(selector)}).scrollIntoView({block:'center'})`);
  const { x, y } = await rect(p, selector);
  if (touch) return tap(p, x, y);
  for (const type of ['mousePressed', 'mouseReleased']) {
    await p.send('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: 1 });
  }
}

async function deviceId(p) {
  return evaluate(p, "import('./js/api.js').then(m => m.myDeviceId())");
}

async function pageTargets() {
  const { targetInfos } = await browser.browser.send('Target.getTargets');
  return targetInfos.filter(target => target.type === 'page').map(target => `${target.targetId} ${target.url}`).sort();
}

async function passkey(p) {
  await p.send('WebAuthn.enable');
  await p.send('WebAuthn.addVirtualAuthenticator', { options: { protocol: 'ctap2', transport: 'internal',
    hasResidentKey: true, hasUserVerification: true, isUserVerified: true, automaticPresenceSimulation: true } });
  return evaluate(p, `navigator.credentials.create({publicKey: {
    challenge: crypto.getRandomValues(new Uint8Array(32)), rp: {name: 'Local fixture'},
    user: {id: new Uint8Array([1]), name: 'fixture', displayName: 'Fixture'},
    pubKeyCredParams: [{type: 'public-key', alg: -7}],
    authenticatorSelection: {authenticatorAttachment: 'platform', residentKey: 'required', userVerification: 'required'}
  }}).then(c => ({id:c.id, alg:-7, rp:location.hostname,
    spki: btoa(String.fromCharCode(...new Uint8Array(c.response.getPublicKey()))).replaceAll('+','-').replaceAll('/','_').replace(/=+$/,'')}))`);
}

async function run(theme) {
  const web = await startWebServer();
  web.url = web.url.replace('127.0.0.1', 'localhost');
  const fake = await startFakeHost();
  const pages = [];
  const entries = new Map(), pushes = new Map(), decisions = [], legacy = [];
  fake.st.cards = true;
  fake.st.extraCaps = ['cards1'];
  fake.st.prefs = { appearance: { theme, language: 'zh' }, voice: { speak_replies: false } };
  let offer;
  let revision = 42;
  let delayedOpen;

  function setupCard(r) {
    const snap = structuredClone(snapshot);
    snap.revision = revision;
    snap.browser_source = offer ? { kind: 'offer', backend: 'ego-lite', offer_id: offer.id }
      : { kind: 'own', backend: 'ego-lite' };
    const item = snap.items.find(i => i.id === 'browser');
    Object.assign(item, offer ? {
      choice: 'undecided', state: 'waiting_local', reason: 'ego_profile_offer',
      explain: {
        fact: { zh: '确认使用 Ego Lite 里名为 Agent J 的浏览器资料。', en: 'Confirm the Agent J profile in Ego Lite.' },
        next: ['adopt_browser'],
      },
    } : { choice: 'selected', state: 'verified', reason: null, explain: null });
    return { t: 'setup_card', ...(r ? { r } : {}), show: true, ...snap };
  }

  async function challenge(device, value) {
    return elevateChallenge(fake.channel, device, value.id, action, value.id, value.scope);
  }

  async function card(device) {
    return { t: 'browser_profile_card', ...offer, ttl_ms: 120000, fa: entries.get(device).id,
      fa_ch: b64u(await challenge(device, offer)) };
  }

  fake.st.onApp = async (c, m, send) => {
    if (m.t === 'vis') {
      pushes.set(c.devId, send);
      return false;
    }
    if (m.t === 'setup_get') {
      if (delayedOpen) { delayedOpen = { r: m.r, send }; return true; }
      await send(setupCard(m.r));
      return true;
    }
    if (m.t === 'cards_get') {
      const visible = !!offer && entries.has(c.devId);
      if (visible && !m.have.includes(offer.id)) await send(await card(c.devId));
      await send({ t: 'cards', r: m.r, ok: true, open: visible ? [offer.id] : [] });
      return true;
    }
    if (m.t === 'setup_mark') { legacy.push(m); return false; }
    if (m.t !== action) return false;
    const target = { id: m.id, scope: m.scope, decision: m.decision };
    assert.deepEqual([target.id, target.scope], [offer.id, offer.scope]);
    assert.equal(await fake.verifyControl(c, action, m, target), true);
    if (m.decision === 'allow') {
      const entry = entries.get(c.devId);
      assert.ok(await verifyBindingAssertion(entry, m.fa, await challenge(c.devId, offer),
        { rp: 'localhost', origin: new URL(web.url).origin }));
    } else {
      assert.equal(m.decision, 'deny');
      assert.equal(m.fa, undefined);
    }
    decisions.push([c.devId, m.decision]);
    const id = offer.id;
    offer = null;
    revision++;
    await send({ t: 'ctl_res', r: m.r, action, ok: true });
    await fake.send({ t: 'browser_profile_done', id, result: m.decision === 'allow' ? 'connected' : 'denied' });
    await fake.send(setupCard());
    return true;
  };

  async function pair(width, touch, uv) {
    const page = await newPage(browser, width, touch ? 844 : 900, theme, { touch, allow: [web.url, fake.relay + '/'] });
    pages.push(page);
    if (!uv) await page.send('Page.addScriptToEvaluateOnNewDocument', {
      source: "Object.defineProperty(window, 'PublicKeyCredential', {value:undefined})",
    });
    await navigate(page, fake.newPairing(web.url + '?lang=zh'));
    await waitState(page, 'awaiting-approval');
    await fake.approve();
    await waitState(page, 'ready');
    await evaluate(page, `import('./js/settings.js').then(m => m.applyThemeLocal(${JSON.stringify(theme)}))`);
    await evaluate(page, "document.getElementById('a2hs-ok')?.click()");
    const id = await deviceId(page);
    if (uv) entries.set(id, await passkey(page));
    await evaluate(page, "import('./js/session.js').then(m => m.sendApp({t:'vis',fg:true}))");
    for (let i = 0; i < 40 && !pushes.has(id); i++) await sleep(25);
    assert.ok(pushes.has(id));
    return { page, id };
  }

  try {
    const phone = await pair(390, true, true);
    const desktop = await pair(1440, false, true);
    const noKey = await pair(390, true, false);
    offer = { id: 'ab'.repeat(16), scope: 'fc'.repeat(32) };
    await fake.send({ t: 'status', s: 'idle', name: '工作电脑' });
    await fake.send(setupCard());
    const desktopProof = await card(desktop.id);
    await pushes.get(phone.id)({ ...await card(phone.id), fa_ch: desktopProof.fa_ch });
    await sleep(150);
    assert.equal(await evaluate(phone.page, confirm), false, 'a challenge for another device is ignored');
    const beforeTargets = await pageTargets();
    const beforeMessages = fake.log.length;
    for (const remote of [phone, desktop]) await pushes.get(remote.id)(await card(remote.id));
    for (const [i, remote] of [phone, desktop].entries()) {
      await waitFor(remote.page, confirm, 2500);
      assert.equal(await evaluate(remote.page, 'document.body.dataset.view'), 'chat');
      assert.match(await evaluate(remote.page, 'document.getElementById("confirm-title").textContent'), /Ego Lite/);
      assert.match(await evaluate(remote.page, 'document.getElementById("confirm-text").textContent'),
        /Agent J 正在申请使用本机 Ego Lite 里名为 Agent J 的浏览器资料.*已有网站登录/);
      assert.doesNotMatch(await evaluate(remote.page, 'document.getElementById("confirm").textContent'), /记住这台设备/);
      assert.ok((await rect(remote.page, '#confirm-yes')).h >= 44);
      writeFileSync(join(out, `egolite-fixture-card-${i ? 1440 : 390}-${theme}.png`), await shoot(remote.page));
    }
    assert.deepEqual(await pageTargets(), beforeTargets, 'consent does not open another remote tab or reload the current page');
    const hellos = fake.log.filter(m => m.t === 'hello');
    assert.ok(hellos.length >= 3);
    assert.ok(hellos.slice(0, 2).every(m => m.caps.includes('bprof1')));
    assert.equal(hellos[2].caps.includes('bprof1'), false);
    assert.equal(await evaluate(noKey.page, confirm), false);
    await key(phone.page, 'Escape');
    await waitFor(phone.page, `!(${confirm})`);
    assert.deepEqual(decisions, [], 'Esc only dismisses');

    // The no-journal response crosses an already published current offer.
    delayedOpen = true;
    await evaluate(phone.page, "document.getElementById('setup-banner-open').click()");
    await waitFor(phone.page, checklist);
    for (let i = 0; i < 40 && !delayedOpen.r; i++) await sleep(25);
    assert.ok(delayedOpen.r);
    await fake.send(setupCard());
    await delayedOpen.send({ t: 'setup_card', r: delayedOpen.r, ok: true, result: 'needs_setup' });
    delayedOpen = null;
    await waitFor(phone.page, `!!document.querySelector(${JSON.stringify(row)} + ' summary')`);
    assert.doesNotMatch(await evaluate(phone.page, 'document.getElementById("setup-main").textContent'), /还没开始首次准备/);
    await click(phone.page, row + ' summary', true);
    await waitFor(phone.page, `document.querySelector(${JSON.stringify(row)} + ' details').open`);
    assert.equal(await evaluate(phone.page, `document.querySelector(${JSON.stringify(row)} + ' .setup-st').textContent`), '待确认');
    assert.match(await evaluate(phone.page, `document.querySelector(${JSON.stringify(rowButton)}).textContent`), /Ego Lite/);
    await evaluate(phone.page, `document.querySelector(${JSON.stringify(rowButton)}).scrollIntoView({block:'center'})`);
    writeFileSync(join(out, `egolite-fixture-checklist-390-${theme}.png`), await shoot(phone.page));

    await evaluate(desktop.page, "import('./js/ui.js').then(m => { void m.confirmSheet('系统提示', '请检查连接。', '知道了'); })");
    await waitFor(desktop.page, "document.getElementById('confirm-title').textContent === '系统提示'");
    await key(desktop.page, 'Escape');
    await waitFor(desktop.page, `!(${confirm})`);
    await evaluate(desktop.page, "document.getElementById('setup-banner-open').click()");
    await waitFor(desktop.page, checklist);
    await click(desktop.page, row + ' summary');
    await evaluate(desktop.page, `document.querySelector(${JSON.stringify(rowButton)}).scrollIntoView({block:'center'})`);
    writeFileSync(join(out, `egolite-fixture-checklist-1440-${theme}.png`), await shoot(desktop.page));
    await click(desktop.page, rowButton);
    await waitFor(desktop.page, confirm);

    await evaluate(noKey.page, "document.getElementById('setup-banner-open').click()");
    await waitFor(noKey.page, checklist);
    await click(noKey.page, row + ' summary', true);
    await click(noKey.page, rowButton, true);
    await waitFor(noKey.page, `document.getElementById('toast').textContent.includes('指纹')`);
    assert.equal(await evaluate(noKey.page, confirm), false);
    assert.deepEqual(decisions, []);

    await click(phone.page, rowButton, true);
    await waitFor(phone.page, confirm);
    assert.equal(await evaluate(phone.page, checklist), true, 'fallback keeps the checklist open');
    await click(phone.page, '#confirm-yes', true);
    await waitFor(phone.page, `!(${confirm})`);
    await waitFor(desktop.page, `!(${confirm})`);
    assert.deepEqual(decisions, [[phone.id, 'allow']]);
    assert.deepEqual(legacy, []);
    assert.deepEqual(await pageTargets(), beforeTargets, 'confirmation stays in the same remote tabs');
    assert.equal(fake.log.slice(beforeMessages).some(m => ['pk_reg', 'pk_restore', 'pk_offer_req'].includes(m.t)), false);

    // Absent push is recovered by signed cards_get; explicit denial is separate from dismissal.
    offer = { id: 'cd'.repeat(16), scope: 'a9'.repeat(32) };
    fake.kick();
    await waitFor(desktop.page, confirm);
    await click(desktop.page, '#confirm-no');
    await waitFor(desktop.page, `!(${confirm})`);
    assert.deepEqual(decisions, [[phone.id, 'allow'], [desktop.id, 'deny']]);
    offer = { id: 'ef'.repeat(16), scope: '15'.repeat(32) };
    await evaluate(desktop.page, "import('./js/session.js').then(m => m.sendApp({t:'vis',fg:true}))");
    await sleep(100);
    await pushes.get(desktop.id)({ ...await card(desktop.id), ttl_ms: 1800 });
    await waitFor(desktop.page, confirm);
    await waitFor(desktop.page, `!(${confirm})`);
    assert.equal(decisions.length, 2, 'expiry never submits a decision');
    for (const page of pages) {
      assert.deepEqual(page.offsite, []);
      assert.deepEqual(page.problems.filter(s => !s.includes('favicon')), []);
    }
    console.log(`PASS ${theme}: mobile and desktop cards, UV fallback, no-key hint, stale read, preemption, reconnect, denial and expiry`);
  } finally {
    for (const page of pages) await page.dispose();
    await fake.stop();
    await web.stop();
  }
}

try {
  for (const theme of ['light', 'dark']) await run(theme);
} finally {
  await browser.close();
}
