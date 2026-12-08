// 0.31.3 Claude subscription: drive the existing account action through a local paired client.
import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { evaluate, launch, navigate, newPage, shoot, waitFor, waitState } from './browser.mjs';

const out = process.env.ACCT_REPAIR_OUT || 'reports/qa/credit-low-fix3-0313/web';
mkdirSync(out, { recursive: true });
const web = await startWebServer();
const fake = await startFakeHost();
const browser = await launch();
const url = web.url.replace('127.0.0.1', 'localhost');
const apiKey = 'ANTHROPIC_API_KEY';
const authToken = 'ANTHROPIC_AUTH_TOKEN';
const blocked = { 'launchd environment': [authToken] };
const accounts = '#acct-list [data-kind=claude]';
const group = `document.querySelector('${accounts}')`;
const primaryButton = `${group}.querySelector('.acctuse')`;
const row = id => `document.querySelector('${accounts} [data-id="${id}"]')`;
const button = id => `${row(id)}.querySelector('.acctuse')`;
const note = id => `${row(id)}.querySelector('.acctconflict')`;
const lookup = {
  zh: { repair: '停用覆盖并重启', restarting: 'Agent J 将重启', source: '你在 launchd 设置的环境', makeCurrent: '设为当前' },
  en: { repair: 'Disable override & restart', restarting: 'Agent J will restart', source: 'Your launchd environment', makeCurrent: 'Make current' },
};
const cases = [
  { width: 390, theme: 'dark', lang: 'zh' }, { width: 390, theme: 'light', lang: 'en' },
  { width: 1440, theme: 'light', lang: 'zh' }, { width: 1440, theme: 'dark', lang: 'en' },
];

const errors = [];
try {
  for (const { width, theme, lang } of cases) {
    const text = lookup[lang];
    const tag = `${width}-${theme}-${lang}`;
    fake.reset(); fake.setUp(true);
    fake.st.prefs = { appearance: { language: lang, theme } };
    const first = { id: 'c1a1c1a1', name: lang === 'zh' ? '主用' : 'Primary', method: 'login', quota: null };
    const second = { id: 'c2b2c2b2', name: lang === 'zh' ? '备用' : 'Backup', method: 'token', quota: null };
    let view = {
      claude: { active: first.id, items: [first, second] },
      codex: { active: null, items: [] },
      conflict: [],
      managed_claude_launchd: [apiKey, 'unexpected <b>'],
    };
    const uses = [];
    const challenge = randomBytes(32).toString('base64url');
    let credential;
    let repairAllowed = false;
    fake.st.onApp = async (_c, msg, send) => {
      if (msg.t === 'auth_get') {
        await send({ t: 'auth_res', r: msg.r, ok: true, view: { harnesses: [] } });
        return true;
      }
      if (msg.t === 'acct_get') {
        await send({ t: 'acct_res', r: msg.r, ok: true, view });
        return true;
      }
      if (msg.t === 'acct_use') {
        assert.equal(repairAllowed, true, 'a manual-only conflict must never send acct_use');
        const { r, fa, ...action } = msg;
        assert.deepEqual(Object.keys(fa).sort(), ['ad', 'cd', 'id', 'sig']);
        assert.equal(fa.id, credential);
        const clientData = JSON.parse(Buffer.from(fa.cd, 'base64url').toString());
        assert.equal(clientData.challenge, challenge, 'native assertion signs the offered challenge');
        assert.equal(clientData.type, 'webauthn.get');
        assert.equal(Buffer.from(fa.ad, 'base64url')[32] & 0x05, 0x05, 'native assertion attests presence and verification');
        uses.push(action);
        const active = view.conflict.length || msg.id === 'primary' ? view.claude.active : msg.id;
        view = { ...view, managed_claude_launchd: [], claude: { ...view.claude, active } };
        await send({ t: 'acct_res', r: msg.r, ok: true, restart: 'requested' });
        return true;
      }
      return false;
    };
    const p = await newPage(browser, width, width === 390 ? 844 : 1000, theme,
      { touch: width === 390, allow: [url, fake.relay + '/'] });
    const capture = async (state) => writeFileSync(join(out, tag + '-' + state + '.png'), await shoot(p));
    try {
      await navigate(p, fake.newPairing(url + '?lang=' + lang));
      await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
      await p.send('WebAuthn.enable', { enableUI: false });
      await p.send('WebAuthn.addVirtualAuthenticator', { options: {
        protocol: 'ctap2', transport: 'internal', hasResidentKey: true, hasUserVerification: true,
        isUserVerified: true, automaticPresenceSimulation: true,
      } });
      credential = await evaluate(p, `(async () => {
        const { b64u } = await import('./proto/wire.js');
        const key = await navigator.credentials.create({ publicKey: {
          rp: { id: location.hostname, name: 'Agent J' },
          user: { id: Uint8Array.of(1), name: 'Local', displayName: 'Local' },
          challenge: Uint8Array.of(1),
          pubKeyCredParams: [{ type: 'public-key', alg: -7 }],
          authenticatorSelection: { residentKey: 'required', userVerification: 'required' },
        } });
        return b64u(new Uint8Array(key.rawId));
      })()`);
      const offer = { challenge, fa: credential };
      second.launchd_repair = offer;
      await evaluate(p, `document.getElementById('phone-env-dismiss')?.click(); document.getElementById('a2hs-ok')?.click(); document.documentElement.dataset.theme='${theme}'`);
      await evaluate(p, `document.getElementById('setBtn').click()`);
      await waitFor(p, `!document.getElementById('settings').hidden`);
      await evaluate(p, `document.getElementById('set-accts-nav').click()`);
      await waitFor(p, `!!${row(second.id)}`);
      await evaluate(p, `${row(second.id)}.scrollIntoView({block: 'center'})`);
      await capture('managed');

      const action = await evaluate(p, `(() => {
        const b = ${button(second.id)}, n = ${note(second.id)};
        return { label: b?.textContent, disabled: b?.disabled, description: n?.textContent,
          described: b?.getAttribute('aria-describedby') === n?.id, height: b?.getBoundingClientRect().height,
          count: ${row(second.id)}.querySelectorAll('button').length,
          overflow: document.getElementById('set-accts').scrollWidth > document.getElementById('set-accts').clientWidth + 1 };
      })()`);
      assert.equal(action.label, text.repair, 'the existing account button offers repair for the Agent J plist');
      assert.equal(action.disabled, false);
      assert.equal(action.described, true);
      assert.equal(action.count, 3, 'repair occupies the existing account action slot');
      assert.ok(action.height >= 44);
      assert.equal(action.overflow, false);
      assert.ok(action.description.includes(apiKey));
      assert.ok(!action.description.includes('unexpected <b>'));

      if (width === 390) {
        // A canceled native verification leaves the button usable and emits no request.
        await evaluate(p, `(() => {
          const get = navigator.credentials.get.bind(navigator.credentials);
          navigator.credentials.get = () => {
            navigator.credentials.get = get;
            return Promise.reject(new DOMException('', 'NotAllowedError'));
          };
          ${button(second.id)}.click();
        })()`);
        await waitFor(p, `document.getElementById('acct-msg').classList.contains('ardanger') && !${button(second.id)}.disabled`);
        assert.equal(uses.length, 0);
      }
      repairAllowed = true;
      await evaluate(p, `${button(second.id)}.click()`);
      await waitFor(p, `document.getElementById('acct-msg').textContent.includes(${JSON.stringify(text.restarting)})`);
      assert.deepEqual(uses, [{ t: 'acct_use', harness: 'claude', id: second.id, repair_launchd: true }]);
      assert.equal(await evaluate(p, `${button(second.id)}.disabled`), true, 'do not offer a second repair while restarting');
      await evaluate(p, `${button(second.id)}.click()`);
      assert.equal(uses.length, 1);
      fake.swapHost();
      await waitFor(p, `!!${row(second.id)}.querySelector('.acctcur')`);

      // A key from the owner's own launchd environment stays a manual-only conflict.
      repairAllowed = false;
      view = { ...view, conflict: [authToken], conflict_sources: blocked };
      const reload = () => evaluate(p, `import('./js/accounts.js').then(m => m.load())`);
      await reload();
      await waitFor(p, `!!${note(first.id)}`);
      assert.equal(await evaluate(p, `${button(first.id)}.textContent`), text.makeCurrent);
      assert.equal(await evaluate(p, `${button(first.id)}.disabled`), true);
      const manual = await evaluate(p, `${note(first.id)}.textContent`);
      assert.ok(manual.includes(text.source) && manual.includes('launchctl unsetenv ' + authToken));
      await evaluate(p, `${button(first.id)}.click()`);
      assert.equal(uses.length, 1);
      await evaluate(p, `${row(first.id)}.scrollIntoView({block: 'center'})`);
      await capture('manual');

      // A sole current account still exposes the repair and still names a separate external conflict.
      view = { ...view, claude: { active: first.id, items: [first] }, managed_claude_launchd: [apiKey] };
      await reload();
      await waitFor(p, `!!${button(first.id)}`);
      assert.equal(await evaluate(p, `${button(first.id)}.disabled`), true, 'a device without an offer cannot repair');
      const missing = await evaluate(p, `${note(first.id)}.textContent`);
      assert.ok(missing.includes(apiKey) && missing.includes('agentj doctor --offline'));
      await evaluate(p, `${button(first.id)}.click()`);
      assert.equal(uses.length, 1);

      first.launchd_repair = offer;
      await reload();
      await waitFor(p, `!!${button(first.id)}`);
      assert.equal(await evaluate(p, `${button(first.id)}.textContent`), text.repair);
      assert.equal(await evaluate(p, `${button(first.id)}.disabled`), false);
      const mixed = await evaluate(p, `${note(first.id)}.textContent`);
      assert.ok(mixed.includes(apiKey) && mixed.includes(text.source) && mixed.includes('agentj doctor --offline'));
      repairAllowed = true;
      await evaluate(p, `${button(first.id)}.click()`);
      await waitFor(p, `document.getElementById('acct-msg').textContent.includes(${JSON.stringify(text.restarting)})`);
      assert.deepEqual(uses.at(-1), { t: 'acct_use', harness: 'claude', id: first.id, repair_launchd: true });
      fake.swapHost();
      await waitFor(p, `!!${row(first.id)}.querySelector('.acctcur') && !${button(first.id)} && ${note(first.id)}.textContent.includes(${JSON.stringify(text.source)})`);

      // AI Login Rescue can select the host login without creating a saved account.
      view = { ...view, claude: { active: null, items: [] }, primary: { claude: { state: 'in', use: 'sub' } } };
      await reload();
      await waitFor(p, `!!${group}.querySelector('.acctadd')`);
      const onlyManual = await evaluate(p, `${group}.querySelector('.acctconflict').textContent`);
      assert.ok(onlyManual.includes(text.source) && onlyManual.includes('launchctl unsetenv ' + authToken));
      assert.equal(await evaluate(p, `!!${primaryButton}`), false);
      assert.equal(await evaluate(p, `${group}.querySelectorAll('button').length`), 1);

      view = { ...view, claude: { ...view.claude, launchd_repair: offer }, managed_claude_launchd: [apiKey] };
      const beforePrimary = uses.length;
      await reload();
      await waitFor(p, `!!${primaryButton}`);
      assert.equal(await evaluate(p, `${primaryButton}.textContent`), text.repair);
      assert.equal(await evaluate(p, `${primaryButton}.getAttribute('aria-describedby')`), 'acct-cf-primary');
      assert.equal(await evaluate(p, `${group}.querySelectorAll('button').length`), 1, 'primary repair reuses the empty group action slot');
      await capture('primary');
      await evaluate(p, `${primaryButton}.click()`);
      await waitFor(p, `document.getElementById('acct-msg').textContent.includes(${JSON.stringify(text.restarting)})`);
      assert.equal(uses.length, beforePrimary + 1);
      assert.deepEqual(uses.at(-1), { t: 'acct_use', harness: 'claude', id: 'primary', repair_launchd: true });
      assert.equal(await evaluate(p, `${primaryButton}.disabled`), true);
      fake.swapHost();
      await waitFor(p, `!!${group}.querySelector('.acctadd') && !${primaryButton} && ${group}.querySelector('.acctconflict').textContent.includes(${JSON.stringify(text.source)})`);
      assert.equal(view.claude.active, null, 'primary repair creates no saved selection');
      assert.deepEqual(p.problems.filter(x => !/favicon/.test(x)), []);
    } catch (error) {
      errors.push(new Error(tag, { cause: error }));
    } finally {
      await p.dispose();
    }
  }
} finally {
  await browser.close(); await fake.stop(); await web.stop();
}
if (errors.length) throw new AggregateError(errors, 'Claude LaunchAgent account action');
console.log(`Claude LaunchAgent account action: ${cases.length} paired viewport/theme cases passed`);
