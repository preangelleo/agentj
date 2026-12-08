// 0313 secret run (st_XcsEMvLLmYOyoPb-jidJ7A): Settings → 安全 → 「自动化外发授权」 on the real page against fakehost.mjs.
// The host answers `{t:'automation_grants'}` with a mail row (Webhook), a live script-key row and a stale one (fake names,
// real-looking variable names only — no key value, address or account). After: both script rows render with their title, key line,
// expiry · uses · state, the stale hint, a 「撤销」 each; 「撤销」 on the stale row sends `{t:'automation_grant_revoke', id}`
// and the host's fresh list (revoked) brings 「已撤销这项授权」 and removes the button.
// 390 / 1440 × light / dark (zh) + 390 light en → reports/qa/0313-secret-run-web/{after,before}/ (`P0313_SR_PUBLIC=<old public/>`
// = before shots: the old page drops kind 'secret' rows; observations only).
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { evaluate, launch, navigate, newPage, shoot, sleep, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const base = process.env.P0313_SR_PUBLIC;
const before = !!base;
const out = process.env.P0313_SR_OUT || fileURLToPath(new URL(`../../../reports/qa/0313-secret-run-web/${before ? 'before' : 'after'}/`, import.meta.url));
mkdirSync(out, { recursive: true });
const web = await startWebServer(base ? { publicDir: base } : {});
const fake = await startFakeHost();
const browser = await launch();
const bad = [], seen = [];
const L = (lang, zh, en) => (lang === 'en' ? en : zh);
const T0 = Math.floor(Date.now() / 1000) - 86400 * 3;
const LIVE = 'sr-' + 'a1'.repeat(12), STALE = 'sr-' + 'b2'.repeat(12);
const rows = (staleState) => [
  { id: 'hk1', kind: 'hook', target: 'invoice-in', actions: ['mail'], to: ['billing@acme-studio.com'], domains: [], expires: null, permanent: true, max_uses: null, uses: 4, created: T0, state: 'live' },
  { id: LIVE, kind: 'secret', target: 'tts.py', actions: ['ELEVENLABS_API_KEY', 'OPENAI_API_KEY'], to: [], domains: [], expires: null, permanent: true, max_uses: null, uses: 12, created: T0, state: 'live' },
  { id: STALE, kind: 'secret', target: 'publish.mjs', actions: ['UPLOAD_TOKEN'], to: [], domains: [], expires: null, permanent: true, max_uses: null, uses: 3, created: T0, state: staleState },
];

try {
  for (const [width, height, theme, lang] of [[390, 844, 'light', 'zh'], [390, 844, 'dark', 'zh'], [1440, 900, 'light', 'zh'], [1440, 900, 'dark', 'zh'], [390, 844, 'light', 'en']]) {
    fake.reset();
    const id = `${width}-${theme}-${lang}`;
    const p = await newPage(browser, width, height, theme, { touch: width < 500, allow: [web.url, fake.relay + '/'] });
    const save = async (name) => writeFileSync(join(out, `${id}-${name}.png`), await shoot(p, ''));
    let state = 'stale', revokes = [];
    try {
      fake.st.onApp = async (conn, m, send) => {
        if (m.t === 'automation_grants') { await send({ t: 'automation_grants', items: rows(state) }); return true; }
        if (m.t === 'automation_grant_revoke') { revokes.push(JSON.parse(JSON.stringify(m))); if (m.id === STALE) state = 'revoked'; await send({ t: 'automation_grants', items: rows(state) }); return true; }
        return false;
      };
      await navigate(p, fake.newPairing(web.url + '?lang=' + lang));
      await waitState(p, 'awaiting-approval');
      await fake.approve();
      await waitState(p, 'ready');
      await evaluate(p, `document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click();import('./js/settings.js').then(s=>s.applyThemeLocal('${theme}'))`);
      await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
      await evaluate(p, `import('./js/settings.js').then(s=>s.open())`);
      await waitFor(p, '!document.getElementById("set-autogrant-row").hidden');
      await sleep(300);
      await evaluate(p, 'document.getElementById("set-autogrant-row").scrollIntoView({block:"start"})');
      await sleep(400);
      await save('1-list');
      const look = await evaluate(p, `(() => {
        const row = document.getElementById('set-autogrant-row');
        const items = [...row.querySelectorAll('li.preauth__item')].map((li) => {
          const b = li.querySelector('button'), r = b?.getBoundingClientRect();
          const sm = li.querySelector('small'), cs = sm && getComputedStyle(sm);
          return { id: li.dataset.grant, state: li.dataset.state, title: li.querySelector('b')?.textContent, lines: [...li.querySelectorAll('small')].map((s) => s.textContent),
            button: b ? { text: b.textContent, w: Math.round(r.width), h: Math.round(r.height) } : null, small: cs ? { color: cs.color, size: cs.fontSize } : null };
        });
        const bgOf = (n) => { for (; n; n = n.parentElement) { const c = getComputedStyle(n).backgroundColor; if (c && c !== 'rgba(0, 0, 0, 0)' && c !== 'transparent') return c; } return null; };
        return { note: row.querySelector('[data-i18n="p0304.ag.note"]')?.textContent, items, bg: bgOf(row.querySelector('small') || row),
          overflowX: document.getElementById('set-main')?.scrollWidth > document.getElementById('set-main')?.clientWidth };
      })()`);
      seen.push({ id, step: 'list', ...look });
      if (!before) {
        const by = Object.fromEntries(look.items.map((x) => [x.id, x]));
        const live = by[LIVE], stale = by[STALE];
        if (!live || !stale) bad.push(`${id}: script rows missing ${JSON.stringify(look.items.map((x) => x.id))}`);
        else {
          if (live.title !== L(lang, '脚本「tts.py」使用已存密钥', 'Script “tts.py” uses a saved key')) bad.push(`${id}: live title ${JSON.stringify(live.title)}`);
          if (live.lines[0] !== L(lang, '密钥：ELEVENLABS_API_KEY、OPENAI_API_KEY', 'Keys: ELEVENLABS_API_KEY, OPENAI_API_KEY')) bad.push(`${id}: key line ${JSON.stringify(live.lines)}`);
          if (!live.button || !stale.button) bad.push(`${id}: live / stale rows need a revoke button`);
          if (stale.lines.length !== 3 || !stale.lines[2].includes(L(lang, '或授权的遥控器已移除；下次运行会重新请你确认', 'or the remote that granted it was removed; the next run will ask you again'))) bad.push(`${id}: stale hint ${JSON.stringify(stale.lines)}`);
        }
        if (!by.hk1?.lines[0]?.includes(L(lang, '发邮件', 'Send mail'))) bad.push(`${id}: mail row changed ${JSON.stringify(by.hk1)}`);
        if (!look.note?.includes(L(lang, '脚本使用已存的密钥', 'scripts use saved keys'))) bad.push(`${id}: note ${JSON.stringify(look.note)}`);
        if (look.overflowX) bad.push(`${id}: settings scroll sideways`);
      }

      // 撤销 on the stale script row → the plain revoke message, then the host's fresh list shows it revoked
      if (!before) {
        await evaluate(p, `document.querySelector('#set-autogrant-list li[data-grant="${STALE}"] button').click()`);
        await waitFor(p, `document.querySelector('#set-autogrant-list li[data-grant="${STALE}"]')?.dataset.state === 'revoked'`, 6000)
          .catch(() => bad.push(`${id}: the revoked state never showed`));
        const after = await evaluate(p, `(() => { const li = document.querySelector('#set-autogrant-list li[data-grant="${STALE}"]');
          return { button: !!li?.querySelector('button'), text: li?.textContent || '', toast: document.getElementById('toast')?.textContent || '' }; })()`);
        const sent = revokes.map((m) => { const o = { ...m }; delete o.r; return o; });
        seen.push({ id, step: 'revoke', sent, ...after });
        if (JSON.stringify(sent) !== JSON.stringify([{ t: 'automation_grant_revoke', id: STALE }])) bad.push(`${id}: revoke sent ${JSON.stringify(sent)}`);
        if (after.button) bad.push(`${id}: a revoked script row still has a button`);
        if (!after.text.includes(L(lang, '已撤销', 'Revoked'))) bad.push(`${id}: revoked row text ${JSON.stringify(after.text)}`);
        await sleep(250);
        await save('2-revoked');
      }
      console.log(`${id}: ${before ? 'before (observed)' : 'list → revoke'}`);
    } finally {
      await p.dispose();
    }
  }
  writeFileSync(join(out, 'observations.json'), JSON.stringify({ before, seen, bad }, null, 1) + '\n');
  assert.deepEqual(bad, [], bad.join('\n'));
  console.log(`p0313-secret-run-grants ${before ? 'before' : 'after'}: ${seen.length} observations → ${out}`);
} finally {
  await browser.close();
  await fake.stop();
  await web.stop();
}
