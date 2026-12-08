// The paired account page keeps the existing action available until the host finishes reloading.
import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { evaluate, launch, navigate, newPage, shoot, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const out = process.env.ACCT_PENDING_OUT || 'reports/qa/credit-low-fix4-0313/web';
const before = process.env.ACCT_PENDING_BEFORE;
await mkdir(out, { recursive: true });
const web = await startWebServer(before ? { publicDir: before } : undefined);
const fake = await startFakeHost();
const browser = await launch();
const url = web.url.replace('127.0.0.1', 'localhost');
const cases = [
  { width: 390, theme: 'dark', lang: 'zh', primary: false },
  { width: 390, theme: 'light', lang: 'en', primary: true },
  { width: 1440, theme: 'light', lang: 'zh', primary: true },
  { width: 1440, theme: 'dark', lang: 'en', primary: false },
];
const text = {
  zh: { repair: '停用覆盖并重启', pending: '待重启', retry: '重试重启' },
  en: { repair: 'Disable override & restart', pending: 'Restart pending', retry: 'Retry restart' },
};
const group = "document.querySelector('#acct-list [data-kind=claude]')";

try {
  for (const { width, theme, lang, primary } of cases) {
    const id = primary ? 'primary' : 'c1a1c1a1';
    const row = primary ? group : `${group}?.querySelector('[data-id="${id}"]')`;
    const button = `${row}?.querySelector('.acctuse')`;
    const note = `${row}?.querySelector('.acctconflict')`;
    const slot = lang === 'zh' ? '备用' : 'Backup';
    const uses = [];
    let credential, challenge, pending = false, finished = false;
    fake.reset(); fake.setUp(true);
    fake.st.prefs = { appearance: { language: lang, theme } };
    fake.st.onApp = async (_c, msg, send) => {
      if (msg.t === 'auth_get') {
        await send({ t: 'auth_res', r: msg.r, ok: true, view: { harnesses: [] } });
        return true;
      }
      if (msg.t === 'acct_get') {
        challenge = randomBytes(32).toString('base64url');
        const launchd_repair = { challenge, fa: credential };
        const offer = finished ? {} : { launchd_repair };
        const claude = primary ? { active: null, items: [], ...offer }
          : { active: id, items: [{ id, method: 'login', name: slot, ...offer }] };
        await send({ t: 'acct_res', r: msg.r, ok: true, view: {
          claude, codex: { items: [] },
          managed_claude_launchd: pending || finished ? [] : ['ANTHROPIC_API_KEY'],
          claude_launchd_restart_pending: pending,
        } });
        return true;
      }
      if (msg.t === 'acct_use') {
        const { r, fa, ...action } = msg;
        assert.deepEqual(action, { t: 'acct_use', harness: 'claude', id, repair_launchd: true });
        assert.deepEqual(Object.keys(fa).sort(), ['ad', 'cd', 'id', 'sig']);
        assert.equal(fa.id, credential);
        assert.equal(Buffer.from(fa.ad, 'base64url')[32] & 0x05, 0x05);
        assert.equal(JSON.parse(Buffer.from(fa.cd, 'base64url')).challenge, challenge);
        uses.push(challenge);
        pending = true;
        await send({ t: 'acct_res', r, ok: true, restart: 'requested' });
        return true;
      }
      return false;
    };
    const p = await newPage(browser, width, width === 390 ? 844 : 1000, theme,
      { touch: width === 390, allow: [url, fake.relay + '/'] });
    const capture = async (state) => {
      // The fixture label identifies the row for the test, and is omitted from evidence.
      await evaluate(p, `(() => { const label = ${row}?.querySelector('.acctname'); if (label) label.style.visibility = 'hidden'; })()`);
      await evaluate(p, `${row}.scrollIntoView({block: 'center'})`);
      await writeFile(join(out, `${width}-${theme}-${lang}-${state}.png`), await shoot(p));
    };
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
      await evaluate(p, `document.getElementById('phone-env-dismiss')?.click(); document.getElementById('a2hs-ok')?.click(); document.documentElement.dataset.theme='${theme}'`);
      await evaluate(p, "document.getElementById('setBtn').click()");
      await waitFor(p, "!document.getElementById('settings').hidden");
      const open = () => evaluate(p, "document.getElementById('set-accts-nav').click()");
      await open();
      const label = (name) => `${button}?.textContent === ${JSON.stringify(name)} && !${button}.disabled`;
      await waitFor(p, label(text[lang].repair));
      const count = await evaluate(p, `${row}.querySelectorAll('button').length`);
      await evaluate(p, `${button}.click()`);

      if (before) {
        await waitFor(p, `${button}?.disabled && !!document.getElementById('acct-msg').textContent`);
        await capture('before');
        await evaluate(p, "document.getElementById('set-back')?.click()");
        await open();
        await waitFor(p, `!!${row}`);
        await capture('before-reopened');
        continue;
      }

      // No disconnect has occurred. A first request that waits for work still exposes retry.
      await waitFor(p, label(text[lang].retry));
      assert.equal(uses.length, 1);
      assert.match(await evaluate(p, `${note}.textContent`), new RegExp(text[lang].pending));
      const geometry = await evaluate(p, `(() => {
        const b = ${button}, n = ${note}, panel = document.getElementById('set-accts');
        return {
          count: ${row}.querySelectorAll('button').length,
          height: b.getBoundingClientRect().height,
          described: b.getAttribute('aria-describedby') === n.id,
          overflow: panel.scrollWidth > panel.clientWidth + 1,
        };
      })()`);
      assert.equal(geometry.count, count);
      assert.ok(geometry.height >= 44);
      assert.equal(geometry.described, true);
      assert.equal(geometry.overflow, false);
      await capture('pending');

      await evaluate(p, "document.getElementById('set-back')?.click()");
      await waitFor(p, "document.getElementById('set-accts').hidden");
      await open();
      await waitFor(p, label(text[lang].retry));
      await evaluate(p, `window.pendingRetry = ${button}; document.dispatchEvent(new Event('visibilitychange'))`);
      await waitFor(p, `${button} !== window.pendingRetry && ${label(text[lang].retry)}`);
      await evaluate(p, `window.pendingRetry = ${button}`);
      fake.swapHost();
      await waitFor(p, `${button} !== window.pendingRetry && ${label(text[lang].retry)}`);

      await evaluate(p, `${button}.click()`);
      await waitFor(p, label(text[lang].retry));
      assert.equal(uses.length, 2);
      assert.notEqual(uses[0], uses[1], 'retry uses a fresh assertion for the current account offer');
      pending = false; finished = true;
      fake.swapHost();
      await waitFor(p, `!${button} && !${note}`);
      assert.deepEqual(p.problems.filter(x => !/favicon/.test(x)), []);
    } finally {
      await p.dispose();
    }
  }
} finally {
  await browser.close(); await fake.stop(); await web.stop();
}
console.log(`Claude LaunchAgent pending restart: ${cases.length} paired viewport/theme cases passed`);
