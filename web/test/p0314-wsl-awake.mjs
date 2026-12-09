// First-run checklist on the real web client, using a local encrypted fake host.
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { webcrypto } from 'node:crypto';
import { test } from 'node:test';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { evaluate, launch, navigate, newPage, rect, shoot, waitFor, waitState } from './browser.mjs';
import * as wire from '../../protocol/wire.js';

const fixture = JSON.parse(readFileSync(new URL('./fixtures/p115-setup.json', import.meta.url)));
const out = resolve(process.env.AJ_WSL_AWAKE_SHOTS || 'reports/qa/0314-wsl-awake/web');
const confirmChoice = 'confirm_windows_awake';
const confirm = '#setup-confirm-windows-awake';
const awakeRow = '.setup-row[data-id="awake"]';
const buttons = '#setup-main > .setup-actions';
const words = {
  zh: { button: '我已在 Windows 侧设置好', readback: '已核对 Windows 设置', owner: '已由主人确认' },
  en: { button: 'I’ve set this up in Windows', readback: 'Windows settings checked', owner: 'Owner confirmed' },
};

function awakeSnapshot(reason, revision) {
  const snap = structuredClone(fixture);
  const awake = snap.items.find(i => i.id === 'awake');
  const windows = reason !== 'sleep_enabled';
  const source = ['host_readback', 'owner_confirmed'].includes(reason) ? reason : null;
  const unavailable = reason === 'windows_readback_unavailable';
  const where = { zh: '请在 Windows 里设置插电时不休眠。', en: 'Turn off sleep while plugged in, in Windows.' };
  const label = (key) => ({ zh: words.zh[key], en: words.en[key] });
  Object.assign(awake, {
    state: source ? 'verified' : 'waiting_local', reason,
    ...(source ? { source, source_label: label(source === 'host_readback' ? 'readback' : 'owner') } : {}),
    ...(windows ? { hint: where } : {}),
    explain: source ? null : { fact: where, next: unavailable ? ['check', confirmChoice] : ['check'],
      ...(unavailable ? { confirm_label: label('button') } : {}) },
  });
  return { ...snap, revision, current: source ? 'exit' : 'awake', blocking: source ? ['exit'] : ['awake', 'exit'] };
}

for (const [width, height] of [[390, 844], [1440, 900]]) for (const theme of ['light', 'dark']) {
  const lang = theme === 'light' ? 'zh' : 'en';
  const tag = `${lang}-${width}-${theme}`;
  test(`WSL awake checklist on ${tag}`, async () => {
    mkdirSync(out, { recursive: true });
    const web = await startWebServer({ publicDir: process.env.AJ_WSL_AWAKE_PUBLIC });
    const fake = await startFakeHost();
    const B = await launch();
    try {
      let snap = awakeSnapshot('windows_readback_unavailable', fixture.revision);
      const checks = [];
      const marks = [];
      fake.st.prefs = { appearance: { language: lang, theme } };
      fake.st.onApp = async (c, m, send) => {
        if (m.t === 'setup_get') {
          if (m.check) checks.push(m.item);
          await send({ t: 'setup_card', r: m.r, show: false, ...snap });
          return true;
        }
        if (m.t !== 'setup_mark') return false;
        const signed = { item: m.item, choice: m.choice, rev: m.rev };
        const msg = await wire.controlMessage(fake.channel, c.devId, 'setup_mark', m.n, m.ts, signed);
        const dev = fake.devs.find(d => d.id === c.devId);
        const key = await webcrypto.subtle.importKey('raw', wire.unb64u(dev.sk), { name: 'Ed25519' }, false, ['verify']);
        const ok = await webcrypto.subtle.verify({ name: 'Ed25519' }, key, wire.unb64u(m.sig), msg) &&
          m.item === 'awake' && m.choice === confirmChoice && m.rev === snap.revision;
        marks.push({ ...signed, ok });
        await send({ t: 'ctl_res', r: m.r, action: 'setup_mark', ok });
        if (ok) {
          snap = awakeSnapshot('owner_confirmed', snap.revision + 1);
          await send({ t: 'setup_card', show: true, ...snap });
        }
        return true;
      };
      const p = await newPage(B, width, height, theme, { touch: width < 600, allow: [web.url, fake.relay + '/'] });
      try {
        const query = sel => `document.querySelector(${JSON.stringify(sel)})`;
        const click = sel => evaluate(p, `${query(sel)}.click()`);
        const state = sel => evaluate(p, `${query(sel)}?.textContent ?? null`);
        const screenshot = async stage => writeFileSync(resolve(out, `${tag}-${stage}.png`), await shoot(p, ''));
        const revision = () => waitFor(p, `${query('#setup-main')}.dataset.revision === '${snap.revision}'`);
        const onScreen = sel => evaluate(p, `${query(sel)}.scrollIntoView({ block: 'center' })`);

        await navigate(p, fake.newPairing(web.url + '?lang=' + lang));
        await waitState(p, 'awaiting-approval');
        await fake.approve();
        await waitState(p, 'ready');
        await evaluate(p, `if (!${query('#a2hs')}.hidden) ${query('#a2hs-ok')}.click()`);
        await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
        await fake.send({ t: 'setup_card', show: true, ...snap });
        await waitFor(p, `!${query('#setup-banner')}.hidden`);
        await click('#setup-banner-open');
        await waitFor(p, `!${query('#setup-view')}.hidden && ${query(`${buttons} #setup-check`)}?.disabled === false`);
        await onScreen(buttons);
        await screenshot('fallback');
        assert.equal(await state(`${buttons} ${confirm}`), words[lang].button);
        assert.equal(await state('#setup-main > .setup-step'), null);
        const size = await rect(p, confirm);
        assert.ok(size.w >= 44 && size.h >= 56, 'confirmation is a full-size tap target');
        assert.equal(await evaluate(p, 'document.documentElement.scrollWidth > innerWidth'), false);
        await click(`${awakeRow} summary`);
        assert.equal(await state(`${awakeRow} ${confirm}-awake`), words[lang].button);
        await click(`${buttons} #setup-check`);
        await waitFor(p, `${query(`${buttons} #setup-check`)}?.disabled === false`);
        assert.deepEqual(checks, ['awake']);
        assert.deepEqual(marks, []);
        await click(`${awakeRow} ${confirm}-awake`);
        await revision();
        await waitFor(p, `!!${query(`${buttons} #setup-exit`)}`);
        assert.deepEqual(marks, [{ item: 'awake', choice: confirmChoice, rev: fixture.revision, ok: true }]);
        assert.equal(await state(`${awakeRow} .setup-st`), words[lang].owner);
        assert.equal(await state(confirm), null);
        await onScreen(awakeRow);
        await screenshot('owner');

        snap = awakeSnapshot('host_readback', snap.revision + 1);
        await fake.send({ t: 'setup_card', show: true, ...snap });
        await revision();
        assert.equal(await state(`${awakeRow} .setup-st`), words[lang].readback);
        assert.equal(await state(confirm), null);
        await onScreen(awakeRow);
        await screenshot('readback');

        snap = awakeSnapshot('windows_sleep_enabled', snap.revision + 1);
        await fake.send({ t: 'setup_card', show: true, ...snap });
        await revision();
        assert.equal(await state(confirm), null);
        assert.equal(await state('#setup-main > .setup-step'), null);

        snap = awakeSnapshot('sleep_enabled', snap.revision + 1);
        await fake.send({ t: 'setup_card', show: true, ...snap });
        await revision();
        assert.equal(await state(confirm), null);
        assert.match(await state('#setup-main > .setup-step'), /密码卡|password card/);
        assert.deepEqual(p.problems.filter(x => !/favicon/.test(x)), []);
      } finally {
        await p.dispose();
      }
    } finally {
      await B.close();
      await fake.stop();
      await web.stop();
    }
  });
}
