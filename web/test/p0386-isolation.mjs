// Real Settings + Noise against a local fixture, using Chromium's virtual CTAP.
import assert from 'node:assert/strict';
import { generateKeyPairSync, randomBytes } from 'node:crypto';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { b64u, canonicalJson, isRid, sha256hex } from '../../protocol/wire.js';
import { dictionaries } from '../build.mjs';
import { elevateChallenge } from '../public/js/faceid.js';
import { verifyBindingAssertion } from '../public/js/ownergrant.js';
import { launch, newPage, navigate, waitState, waitFor, evaluate, shoot, key, rect, tap } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const before = process.argv.includes('--before');
const out = process.env.P0386_ISOLATION_OUT || 'reports/qa/0386-isolation-default-off/web';
const setupCard = JSON.parse(readFileSync(new URL('./fixtures/p115-setup.json', import.meta.url), 'utf8'));
mkdirSync(out, { recursive: true });
const web = await startWebServer({ publicDir: process.env.P0386_ISOLATION_PUBLIC });
web.url = web.url.replace('127.0.0.1', 'localhost');
const fake = await startFakeHost(), browser = await launch();
const checked = "document.getElementById('set-iso').getAttribute('aria-checked')";
const settingNote = "document.querySelector('#set-iso ~ .setnote').textContent";
const confirmHidden = "document.getElementById('confirm').hidden";
const measurements = [];
const words = {
  zh: { next: '下一条消息起生效', applied: '已对主 Agent 生效；已在运行的后台任务沿用启动时的设置', conflict: '以你在设置里的选择为准', prep: '主 Agent 默认' },
  en: { next: 'Takes effect with the next message', applied: 'In effect for the main Agent. Background tasks already running keep the setting they started with', conflict: 'Your choice in Settings takes precedence', prep: 'By default, your main Agent' },
};
// The row's own words come from the shipped dictionaries, so each Host receipt is compared as a whole sentence.
const dict = dictionaries();
const isoNote = "document.getElementById('set-iso-note').textContent";
const isoBusy = "document.getElementById('set-iso').getAttribute('aria-disabled') === 'true'";
const toastOff = "import('./js/ui.js').then(m => m.toastOff())";

async function click(page, selector, mobile = false) {
  await evaluate(page, `document.querySelector(${JSON.stringify(selector)}).scrollIntoView({block:'center', behavior:'instant'})`);
  const { x, y } = await rect(page, selector);
  const hit = await evaluate(page, `!!document.elementFromPoint(${x}, ${y})?.closest(${JSON.stringify(selector)})`);
  assert.equal(hit, true, `click target ${selector} must be visible and unobscured`);
  if (mobile) return tap(page, x, y);
  for (const type of ['mousePressed', 'mouseReleased']) {
    await page.send('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: 1 });
  }
}

async function virtualKey(page) {
  const kp = generateKeyPairSync('ec', { namedCurve: 'P-256' }), id = randomBytes(16);
  await page.send('WebAuthn.enable', { enableUI: false });
  const { authenticatorId } = await page.send('WebAuthn.addVirtualAuthenticator', { options: {
    protocol: 'ctap2', transport: 'internal', hasResidentKey: true, hasUserVerification: true,
    isUserVerified: true, automaticPresenceSimulation: true,
  } });
  await page.send('WebAuthn.addCredential', { authenticatorId, credential: {
    credentialId: id.toString('base64'), rpId: 'localhost', isResidentCredential: true,
    privateKey: kp.privateKey.export({ type: 'pkcs8', format: 'der' }).toString('base64'),
    userHandle: Buffer.from('isolation test remote').toString('base64'), signCount: 0,
  } });
  page.authenticatorId = authenticatorId;
  await evaluate(page, `(() => {
    window.assertionGets = [];
    const orig = navigator.credentials.get.bind(navigator.credentials);
    navigator.credentials.get = args => {
      assertionGets.push({ gesture: navigator.userActivation.isActive, uv: args.publicKey.userVerification });
      return orig(args);
    };
    document.addEventListener('click', event => {
      if (event.target.id === 'confirm-yes') window.verifyButtonEvent = event.isTrusted;
    }, true);
  })()`);
  return { id: b64u(id), alg: -7, rp: 'localhost', spki: b64u(kp.publicKey.export({ type: 'spki', format: 'der' })) };
}

async function run(width, theme, lang) {
  fake.reset();
  fake.st.prefs = { appearance: { theme, language: lang }, agent: { isolation: true, allow_docker: false } };
  const mobile = width === 390;
  const page = await newPage(browser, width, mobile ? 844 : 900, theme, {
    touch: mobile, allow: [web.url, fake.relay + '/'],
  });
  const tag = `${width}-${theme}-${lang}`;
  const capture = async (name) => {
    await evaluate(page, 'new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))');
    writeFileSync(join(out, `${name}-${tag}.png`), await shoot(page));
  };
  try {
    await navigate(page, fake.newPairing(web.url + '?lang=' + lang));
    await waitState(page, 'awaiting-approval');
    await fake.approve();
    await waitState(page, 'ready');
    await fake.send({ t: 'status', s: 'idle', name: 'Agent J' });
    // Settings uses its own host-controlled palette, independent of the browser's preferred scheme.
    await fake.send(theme === 'light' ? { t: 'theme', v: 1, id: 'isolation-lotion', colors: {
      menu: { background: '#faf9f5', panel: '#faf9f5', text: '#2c2b26', accent: '#2c2b26', line: '#e3dacc' },
    } } : { t: 'theme', v: 1, factory: 'robots' });
    await fake.send(fake.prefsMsg());
    await evaluate(page, `(() => {
      document.getElementById('phone-env-dismiss')?.click();
      document.getElementById('a2hs-ok')?.click();
      document.getElementById('setBtn').click();
      document.getElementById('set-iso').scrollIntoView({block:'center', behavior:'instant'});
    })()`);
    await waitFor(page, "!document.getElementById('settings').hidden");
    const expectedMenu = theme === 'light' ? 'rgb(250, 249, 245)' : 'rgb(44, 43, 38)';
    await waitFor(page, `getComputedStyle(document.getElementById('settings')).backgroundColor === ${JSON.stringify(expectedMenu)}`);
    const rendered = await evaluate(page, `(() => {
      const label = document.querySelector('[data-i18n="set.iso"]');
      const card = label.closest('.setcard');
      return { background: getComputedStyle(document.getElementById('settings')).backgroundColor,
        card: getComputedStyle(card).backgroundColor, ink: getComputedStyle(label).color };
    })()`);
    assert.equal(rendered.card, theme === 'light' ? expectedMenu : 'rgb(20, 20, 20)');
    assert.equal(rendered.ink, theme === 'light' ? 'rgb(44, 43, 38)' : 'rgb(250, 249, 245)');
    measurements.push({ width, theme, lang, ...rendered });
    if (before) return await capture('before');
    const d = dict[lang];
    assert.equal(await evaluate(page, "document.getElementById('set-iso').disabled"), true, 'legacy hosts are read-only even if advertising pref_set');
    assert.equal(await evaluate(page, isoBusy), true);
    assert.equal(await evaluate(page, isoNote), `${d['set.isoNote']} ${d['isolation.readOnly']}`, 'an older host: the row says why it cannot be changed here');
    const legacyWrites = [];
    fake.st.onApp = async (c, m) => { if (m.t === 'isolation_set' || (m.t === 'pref_set' && m.key === 'agent.isolation')) legacyWrites.push(m.t); return false; };
    await evaluate(page, "document.getElementById('set-iso').click()");
    await click(page, '#set-iso', mobile);
    await evaluate(page, 'new Promise(done => setTimeout(done, 400))');
    assert.equal(fake.st.prefSets.length, 0);
    assert.deepEqual(legacyWrites, [], 'an older host gets neither the generic write nor the signed control');
    assert.equal(await evaluate(page, confirmHidden), true, 'an older host: no confirmation opens');
    assert.equal(await evaluate(page, checked), 'true');
    await capture('legacy');

    const cred = await virtualKey(page);
    let isolation = { target: false, effective: null, status: 'next_message', revision: 'a'.repeat(64), conflict: false, fresh: true };
    const state = () => {
      fake.st.prefs.agent.isolation = isolation.target;
      const m = fake.prefsMsg();
      m.host.isolation = { ...isolation };
      return m;
    };
    const requests = [], assertions = [];
    let refuseNext = null, loseReceipt = false, reads = 0, readGate = null;
    fake.st.onApp = async (c, m, send) => {
      if (m.t === 'pref_set' && m.key === 'agent.isolation') legacyWrites.push(m.t);
      if (m.t === 'pref_get') {
        assert.equal(isRid(m.r), true, 'preference readback has a valid request id');
        reads++;
        if (readGate) await readGate;
        await send({ ...state(), r: m.r });
        return true;
      }
      if (m.t !== 'isolation_set') return false;
      assert.equal(await fake.verifyControl(c, 'isolation_set', m, m.target), true);
      const digest = await sha256hex(new TextEncoder().encode(canonicalJson(m.target)));
      const challenge = await elevateChallenge(fake.channel, c.devId, m.n, 'isolation_set', m.n, digest);
      const reply = fields => send({ t: 'ctl_res', r: m.r, action: m.t, ...fields });
      if (!m.fa) {
        requests.push({ n: m.n, sig: m.sig, target: m.target });
        if (refuseNext === 'no_passkey') await reply({ ok: false, why: 'no_passkey' });
        else await reply({ ok: false, why: 'passkey_required', fa: cred.id, fa_s: refuseNext === 'borrowed' ? 'borrowed' : 'local', fa_ch: b64u(challenge) });
      } else {
        const request = requests.at(-1);
        assert.equal(m.n, request.n);
        assert.equal(m.sig, request.sig);
        assert.deepEqual(m.target, request.target);
        assert.equal(await verifyBindingAssertion(cred, m.fa, challenge, { rp: 'localhost', origin: new URL(web.url).origin }), true);
        assertions.push(m.target.value);
        if (refuseNext) await reply({ ok: false, why: refuseNext });
        else {
          assert.equal(m.target.revision, isolation.revision);
          isolation = { ...isolation, target: m.target.value, status: 'next_message', revision: (m.target.value ? 'b' : 'c').repeat(64), fresh: false };
          if (!loseReceipt) {
            await reply({ ok: true, isolation });
            await send(state());
          }
        }
      }
      return true;
    };
    await fake.send(state());
    await waitFor(page, `${checked} === 'false' && !document.getElementById('set-iso').disabled`);
    await waitFor(page, `${settingNote}.includes(${JSON.stringify(words[lang].next)})`);
    assert.equal(await evaluate(page, "document.getElementById('set-iso').getAttribute('aria-describedby')"), 'set-iso-note');
    await capture('after');

    await click(page, '#set-iso', mobile);
    await waitFor(page, `!${confirmHidden}`);
    assert.equal(await evaluate(page, checked), 'false', 'no optimistic flip before verification');
    assert.equal(await evaluate(page, 'assertionGets.length'), 0);
    assert.equal(requests.length, 1, 'the first tap prefetches the challenge');
    assert.equal(await evaluate(page, "document.getElementById('confirm-yes').classList.contains('aj-action--primary')"), true);
    const confirmStyle = await evaluate(page, `(() => {
      const button = document.getElementById('confirm-yes');
      const style = getComputedStyle(button);
      const card = button.closest('.box');
      return { background: style.backgroundColor, ink: style.color, height: button.getBoundingClientRect().height,
        card: getComputedStyle(card).backgroundColor, titleInk: getComputedStyle(document.getElementById('confirm-title')).color };
    })()`);
    assert.equal(confirmStyle.background, 'rgb(250, 249, 245)', 'the solid button contrasts the shared Noir UV card');
    assert.equal(confirmStyle.ink, 'rgb(44, 43, 38)');
    assert.ok(confirmStyle.height >= 44);
    assert.equal(confirmStyle.card, 'rgb(44, 43, 38)', 'the verification question is on Noir even above Lotion Settings');
    assert.equal(confirmStyle.titleInk, 'rgb(250, 249, 245)');
    measurements.at(-1).confirmButton = confirmStyle;
    await capture('verify-on');
    await key(page, 'Escape');
    await waitFor(page, `${confirmHidden}`);
    assert.equal(await evaluate(page, checked), 'false');
    assert.deepEqual(assertions, []);

    await click(page, '#set-iso', mobile);
    await waitFor(page, `!${confirmHidden}`);
    await click(page, '#confirm-yes', mobile);
    await waitFor(page, `${checked} === 'true'`);
    assert.equal(await evaluate(page, "window.verifyButtonEvent"), true);
    assert.deepEqual(await evaluate(page, 'assertionGets'), [{ gesture: true, uv: 'required' }]);
    assert.equal(new Set(requests.map(r => r.n)).size, 2, 'a cancelled nonce is not reused');
    assert.deepEqual(assertions, [true]);
    assert.match(await evaluate(page, settingNote), new RegExp(words[lang].next));
    assert.equal(await evaluate(page, "document.getElementById('set-docker').disabled"), true, 'Docker waits for effective isolation');

    isolation = { ...isolation, status: 'applied', effective: true, conflict: true };
    await fake.send(state());
    await waitFor(page, `${settingNote}.includes(${JSON.stringify(words[lang].applied)})`);
    assert.match(await evaluate(page, settingNote), new RegExp(words[lang].conflict));
    assert.equal(await evaluate(page, "document.getElementById('set-docker').disabled"), false);

    refuseNext = 'stale';
    await click(page, '#set-iso', mobile);
    await waitFor(page, `!${confirmHidden}`);
    await click(page, '#confirm-yes', mobile);
    await waitFor(page, "document.getElementById('set-iso').getAttribute('aria-disabled') !== 'true'");
    assert.equal(await evaluate(page, checked), 'true', 'a stale verification leaves the switch unchanged');
    assert.deepEqual(assertions, [true, false]);

    await waitFor(page, "!document.getElementById('toast').classList.contains('on')");
    refuseNext = null;
    await click(page, '#set-iso', mobile);
    await waitFor(page, `!${confirmHidden}`);
    await capture('verify-off');
    await click(page, '#confirm-yes', mobile);
    await waitFor(page, `${checked} === 'false'`);
    assert.deepEqual(assertions, [true, false, false]);
    assert.deepEqual(fake.st.prefSets, []);
    assert.deepEqual(await evaluate(page, 'assertionGets'), Array(3).fill({ gesture: true, uv: 'required' }),
      'turning isolation off opens the system passkey prompt from the button tap, exactly like turning it on');

    // The system passkey prompt itself is refused or dismissed: nothing reaches the Host and the value stays.
    {
      const sent = requests.length, gets = await evaluate(page, 'assertionGets.length');
      await waitFor(page, "!document.getElementById('toast').classList.contains('on')");
      await page.send('WebAuthn.setUserVerified', { authenticatorId: page.authenticatorId, isUserVerified: false });
      await click(page, '#set-iso', mobile);
      await waitFor(page, `!${confirmHidden}`);
      await click(page, '#confirm-yes', mobile);
      await waitFor(page, `${confirmHidden} && !(${isoBusy})`);
      await page.send('WebAuthn.setUserVerified', { authenticatorId: page.authenticatorId, isUserVerified: true });
      assert.equal(await evaluate(page, 'assertionGets.length'), gets + 1, 'the prompt was opened once');
      assert.equal(requests.length, sent + 1, 'only the unsigned-by-passkey prefetch went out');
      assert.deepEqual(assertions, [true, false, false], 'a refused system prompt sends no passkey answer');
      assert.equal(await evaluate(page, checked), 'false', 'a refused system prompt leaves the switch unchanged');
      assert.equal(isolation.target, false);
      await evaluate(page, toastOff);
    }

    // Each Host receipt has its own sentence under the switch. A receipt is display only.
    {
      const sent = requests.length, gets = await evaluate(page, 'assertionGets.length');
      // `override`: the saved choice is on, this launch runs outside isolation on the owner's one-launch approval.
      // `some_later_status`: a value this page does not know reads as 「still checking」, never as in effect.
      const known = ['next_message', 'applied', 'paused', 'shared', 'override'];
      for (const [status, target, effective] of [['next_message', true, false], ['applied', true, true], ['paused', true, false],
        ['override', true, false], ['some_later_status', true, true], ['some_later_status', false, null],
        ['shared', true, null], ['applied', false, false], ['paused', false, null], ['shared', false, null], ['next_message', false, true]]) {
        isolation = { ...isolation, target, effective, status, conflict: false };
        await fake.send(state());
        const want = status === 'shared' ? d['set.isoNote'] : `${d['set.isoNote']} ${d['isolation.' + (known.includes(status) ? status : 'checking')]}`;
        await waitFor(page, `${isoNote} === ${JSON.stringify(want)} && ${checked} === '${target}'`);
        assert.equal(await evaluate(page, "document.getElementById('set-iso-shared').hidden"), status !== 'shared', `${status}: the external-session line`);
        if (status === 'shared') assert.equal(await evaluate(page, "document.getElementById('set-iso-shared').textContent"), d['set.isoShared']);
        assert.equal(await evaluate(page, "document.getElementById('set-iso').getAttribute('aria-describedby')"),
          status === 'shared' ? 'set-iso-note set-iso-shared' : 'set-iso-note');
        assert.equal(await evaluate(page, "document.getElementById('set-iso').disabled || " + isoBusy), false, `${status}: the switch stays usable`);
        const dockerOn = status === 'shared' ? target : effective === true;
        assert.equal(await evaluate(page, "document.getElementById('set-docker').disabled"), !dockerOn, `${status}: Docker follows the running process`);
        if (!dockerOn) assert.equal(await evaluate(page, "document.getElementById('set-docker-off').textContent"),
          d[target ? 'isolation.dockerWaiting' : 'set.dockerOff']);
        if (status !== 'applied') assert.equal((await evaluate(page, isoNote)).includes(d['isolation.applied']), false, `${status}: never reads as in effect`);
        if (target && ['applied', 'paused', 'shared', 'override'].includes(status)) await capture('status-' + status);
      }
      assert.equal(d['isolation.override'], lang === 'zh' ? '隔离未生效，本次按你的确认不隔离运行。' : 'Isolation is not in effect. This run is not isolated, as you confirmed.');
      assert.equal(d['isolation.applied'], lang === 'zh' ? '已对主 Agent 生效；已在运行的后台任务沿用启动时的设置。'
        : 'In effect for the main Agent. Background tasks already running keep the setting they started with.');
      assert.equal(requests.length, sent, 'a Host receipt alone writes nothing');
      assert.equal(await evaluate(page, 'assertionGets.length'), gets, 'a Host receipt alone opens no passkey prompt');
    }

    // Keyboard: the switch is reachable, shows its focus ring, opens the same confirmation and takes focus back on Escape.
    if (!mobile) {
      const sent = requests.length;
      await evaluate(page, "document.getElementById('set-iso').focus()");
      await key(page, 'Tab');
      await key(page, 'Tab', { shift: true });
      const focus = await evaluate(page, `(() => {
        const sw = document.getElementById('set-iso'), style = getComputedStyle(sw);
        return { id: document.activeElement.id, visible: sw.matches(':focus-visible'), outline: style.outlineStyle, width: parseFloat(style.outlineWidth) };
      })()`);
      assert.deepEqual([focus.id, focus.visible], ['set-iso', true], 'keyboard focus lands on the switch');
      assert.ok(focus.outline !== 'none' && focus.width >= 2, 'the focused switch draws its ring');
      await key(page, 'Enter', { text: '\r' });
      await waitFor(page, `!${confirmHidden}`);
      assert.equal(requests.length, sent + 1);
      await key(page, 'Escape');
      await waitFor(page, confirmHidden);
      await waitFor(page, `!(${isoBusy})`);
      assert.equal(await evaluate(page, 'document.activeElement.id'), 'set-iso', 'Escape returns focus to the switch');
      assert.equal(await evaluate(page, checked), 'false');
      measurements.at(-1).focus = focus;
    }
    measurements.at(-1).switchTarget = await evaluate(page, `(() => {
      const sw = document.getElementById('set-iso'), r = sw.getBoundingClientRect();
      const reach = (dx, dy) => document.elementFromPoint(r.x + r.width / 2 + dx, r.y + r.height / 2 + dy) === sw;
      const x = r.width / 2 - 1, y = r.height / 2 - 1;      // the whole box answers the finger, edge to edge
      const open = reach(0, 0) && reach(x, 0) && reach(-x, 0) && reach(0, y) && reach(0, -y);
      return { box: [r.width, r.height], open, role: sw.getAttribute('role'), checked: sw.getAttribute('aria-checked'), label: sw.getAttribute('aria-label') };
    })()`);
    assert.equal(measurements.at(-1).switchTarget.role, 'switch');
    assert.equal(measurements.at(-1).switchTarget.label, d['set.iso']);
    assert.ok(measurements.at(-1).switchTarget.open && Math.min(...measurements.at(-1).switchTarget.box) >= 44,
      'the switch has an unobscured 44 px touch target: ' + JSON.stringify(measurements.at(-1).switchTarget));

    if (width === 390 && lang === 'zh') {
      for (const reason of ['no_passkey', 'borrowed']) {
        const n = await evaluate(page, 'assertionGets.length');
        refuseNext = reason;
        await click(page, '#set-iso', mobile);
        await waitFor(page, `${settingNote}.includes('在这台遥控器上设置通行密钥')`);
        assert.equal(await evaluate(page, confirmHidden), true);
        assert.equal(await evaluate(page, 'assertionGets.length'), n);
        assert.equal(await evaluate(page, checked), 'false');
        await evaluate(page, "import('./js/ui.js').then(m => m.toastOff())");
      }

      loseReceipt = true;
      refuseNext = null;
      const initialReads = reads;
      let release;
      readGate = new Promise(done => { release = done; });
      const gets = await evaluate(page, 'assertionGets.length'), sent = requests.length;
      await click(page, '#set-iso', mobile);
      await waitFor(page, `!${confirmHidden}`);
      await click(page, '#confirm-yes', mobile);
      await waitFor(page, `${isoNote} === ${JSON.stringify(`${d['set.isoNote']} ${d['isolation.checking']}`)}`, 24000);
      assert.equal(await evaluate(page, checked), 'false', 'no receipt yet: the switch does not guess');
      assert.equal(await evaluate(page, isoBusy), true, 'no second change while the result is unknown');
      await click(page, '#set-iso', mobile);
      await evaluate(page, 'new Promise(done => setTimeout(done, 300))');
      assert.equal(await evaluate(page, confirmHidden), true);
      await capture('checking');
      release();
      readGate = null;
      await waitFor(page, `${checked} === 'true'`);
      assert.equal(reads, initialReads + 1, 'a lost acknowledgement causes a single readback');
      assert.deepEqual(assertions, [true, false, false, true], 'a lost acknowledgement never sends UV again');
      assert.equal(await evaluate(page, 'assertionGets.length'), gets + 1, 'a lost acknowledgement opens no second passkey prompt');
      assert.equal(requests.length, sent + 1, 'a lost acknowledgement is not signed again');

      // The connection drops after the Host took the change: the page only waits for the Host's snapshot.
      {
        const before = { gets: await evaluate(page, 'assertionGets.length'), sent: requests.length, reads };
        await click(page, '#set-iso', mobile);
        await waitFor(page, `!${confirmHidden}`);
        await click(page, '#confirm-yes', mobile);
        for (let n = 0; n < 200 && assertions.length < 5; n++) await new Promise(done => setTimeout(done, 25));
        assert.deepEqual(assertions, [true, false, false, true, false]);
        fake.refuseNextResumes(100);
        fake.kick(1001);
        await waitFor(page, `${isoNote} === ${JSON.stringify(`${d['set.isoNote']} ${d['isolation.checking']}`)}`, 12000);
        assert.equal(await evaluate(page, checked), 'true', 'offline: the switch keeps the last value the Host confirmed');
        assert.equal(await evaluate(page, isoBusy), true);
        fake.st.refuseResumes = 0;
        await waitState(page, 'ready', 40000);
        await fake.send(state());
        await waitFor(page, `${checked} === 'false' && !(${isoBusy})`);
        assert.equal(await evaluate(page, isoNote), `${d['set.isoNote']} ${d['isolation.next_message']}`);
        assert.deepEqual(assertions, [true, false, false, true, false], 'a reconnect never replays the passkey answer');
        assert.equal(await evaluate(page, 'assertionGets.length'), before.gets + 1, 'a reconnect opens no passkey prompt');
        assert.equal(requests.length, before.sent + 1, 'a reconnect signs nothing new');
        assert.equal(reads, before.reads, 'offline: the Host snapshot after reconnecting is the readback');
      }
      assert.deepEqual(legacyWrites, [], 'isolation never travels through pref_set');
    }
    isolation = { ...isolation, target: false, status: 'shared', effective: null, conflict: false, fresh: true };
    await fake.send(state());
    await waitFor(page, "!document.getElementById('set-iso-shared').hidden");
    assert.equal(await evaluate(page, "document.getElementById('set-iso').getAttribute('aria-describedby')"), 'set-iso-note set-iso-shared');
    await click(page, '#set-iso', mobile);
    await waitFor(page, `!${confirmHidden}`);
    assert.equal(await evaluate(page, "document.getElementById('confirm-text').textContent === document.getElementById('set-iso-shared').textContent"), true);
    await key(page, 'Escape');
    await waitFor(page, confirmHidden);
    await evaluate(page, `import('./js/settings.js').then(m => m.close())`);
    await fake.send({ t: 'setup_card', show: true, ...structuredClone(setupCard) });
    await waitFor(page, "!document.getElementById('setup-banner').hidden");
    await evaluate(page, "document.getElementById('setup-banner-open').click()");
    await waitFor(page, `document.getElementById('setup-main').textContent.includes(${JSON.stringify(words[lang].prep)})`);
    isolation = { ...isolation, fresh: false, target: true, status: 'applied', effective: true };
    await fake.send(state());
    await waitFor(page, `!document.getElementById('setup-main').textContent.includes(${JSON.stringify(words[lang].prep)})`);
    // The first-run page states the default only on a fresh host. Otherwise it reports what this host reads back.
    const prepKeys = ['prepFresh', 'prepOn', 'prepOff', 'prepPaused'];
    const prepShown = `${JSON.stringify(prepKeys.map(k => d['isolation.' + k]))}.map(line => document.getElementById('setup-main').textContent.includes(line))`;
    // The line is about the whole checklist: once, straight under the page note and above the group card, never under a group title.
    const prepPlace = async () => JSON.parse(await evaluate(page, `(() => {
      const main = document.getElementById('setup-main'), note = document.getElementById('setup-sticky'), lines = ${JSON.stringify(prepKeys.map(k => d['isolation.' + k]))};
      const hits = [...main.querySelectorAll('*')].filter(n => !n.children.length && lines.includes(n.textContent));
      const line = hits[0], kicker = main.querySelector('.setup-kicker'), title = document.getElementById('setup-title');
      const follows = (a, b) => !!a && !!b && !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
      const box = n => n.getBoundingClientRect();
      return JSON.stringify({ count: hits.length, first: !!line && line === main.firstElementChild && line.id === 'setup-isolation',
        underNote: !!line && main.previousElementSibling === note && box(line).top >= box(note).bottom && box(line).top - box(note).bottom < 44,   // nothing fits in between
        aboveGroup: follows(line, kicker) && follows(kicker, title) && box(line).bottom <= box(kicker).top,
        underTitle: !!line && (title.nextElementSibling === line || follows(title, line)), group: kicker.textContent });
    })()`));
    const groupOf = g => d['setup.kicker'].replace('{g}', g).replace('{n}', 6);
    const groupOne = groupOf(1);
    for (const [key, next] of [['prepOn', { fresh: false, target: true, status: 'applied', effective: true }],
      ['prepOff', { fresh: false, target: false, status: 'next_message', effective: true }],
      ['prepOn', { fresh: true, target: true, status: 'next_message', effective: false }],
      ['prepPaused', { fresh: false, target: true, status: 'paused', effective: false }],
      ['prepPaused', { fresh: true, target: false, status: 'paused', effective: null }],
      ['prepOn', { fresh: false, target: true, status: 'override', effective: false }],
      ['prepOn', { fresh: false, target: true, status: 'some_later_status', effective: null }],
      ['prepFresh', { fresh: true, target: false, status: 'applied', effective: false }]]) {
      isolation = { ...isolation, ...next };
      await fake.send(state());
      const want = prepKeys.map(k => k === key);
      await waitFor(page, `JSON.stringify(${prepShown}) === ${JSON.stringify(JSON.stringify(want))}`);
      assert.deepEqual(await prepPlace(), { count: 1, first: true, underNote: true, aboveGroup: true, underTitle: false, group: groupOne }, `${key}: one checklist-level line`);
      if (key === 'prepFresh') await capture('first-run');
    }
    // Moving on to the next group changes the group card only: the line stays where it was, once, and is no part of that group.
    const groupOneTitle = await evaluate(page, "document.getElementById('setup-title').textContent");
    await fake.send({ t: 'setup_card', show: true, ...structuredClone(setupCard), revision: setupCard.revision + 1, current: 'awake', group: 2 });
    await waitFor(page, `document.getElementById('setup-title').textContent !== ${JSON.stringify(groupOneTitle)}`);
    const groupTwo = groupOf(2);
    assert.deepEqual(await prepPlace(), { count: 1, first: true, underNote: true, aboveGroup: true, underTitle: false, group: groupTwo }, 'second group: the same single line');
    assert.equal(await evaluate(page, "document.getElementById('setup-isolation').textContent"), d['isolation.prepFresh']);
    await capture('first-run-group2');
    isolation = { ...isolation, fresh: false, target: true, status: 'applied', effective: true };   // a readback of the current state uses the same place
    await fake.send(state());
    await waitFor(page, `document.getElementById('setup-isolation')?.textContent === ${JSON.stringify(d['isolation.prepOn'])}`);
    assert.deepEqual(await prepPlace(), { count: 1, first: true, underNote: true, aboveGroup: true, underTitle: false, group: groupTwo }, 'second group, current state: the same single line');
    await fake.send(fake.prefsMsg());   // an older host reports nothing, so the page claims nothing
    await waitFor(page, `!${prepShown}.includes(true)`);
    assert.deepEqual(page.problems.filter(p => !/favicon/.test(p)), []);
  } finally {
    await page.dispose();
  }
}

// P0386_ISOLATION_MATRIX=full: every language × theme × width (review screenshots). P0386_ISOLATION_ONLY=390-light-zh: one of them.
const matrix = process.env.P0386_ISOLATION_MATRIX === 'full'
  ? [390, 1440].flatMap(width => ['light', 'dark'].flatMap(theme => ['zh', 'en'].map(lang => [width, theme, lang])))
  : [[390, 'light', 'zh'], [390, 'dark', 'en'], [1440, 'light', 'en'], [1440, 'dark', 'zh']];
const only = process.env.P0386_ISOLATION_ONLY;
try {
  for (const [width, theme, lang] of matrix) {
    if (only && only !== `${width}-${theme}-${lang}`) continue;
    await run(width, theme, lang);
    console.log(`PASS isolation Settings ${before ? 'before screenshots' : 'web journey'} ${width} ${theme} ${lang}`);
  }
  writeFileSync(join(out, `palette-${before ? 'before' : 'after'}.json`), JSON.stringify(measurements, null, 2) + '\n');
} finally {
  await browser.close();
  await fake.stop();
  await web.stop();
}
