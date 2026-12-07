// 0.31.2 hotfix st_pvmk: a remote OAuth MCP server's sign-in, from the phone, on the real page against fakehost.mjs.
// ① the host's system notice with `login: {agent:"claude", health, mcp}` → the reply button reads 「授权「linear」」 and opens
//    AI 登录救援 with the existing notice route (auth_start {kind, notice, health}; the name never leaves the phone);
// ② the rescue flow `route:"mcp"` shows 「MCP「linear」授权」, both steps, the host-named open button, 「填写」, countdown, cancel;
// ③ the secret card whose `auth.kind` is "mcp" names the authorization server's host on its open button.
// 390 / 1440 × light / dark (zh) + 390 light en → reports/qa/p0312-mcp/{after,before}/ (`P0312_MCP_PUBLIC=<old public/>` =
// before shots: the same steps against the old page, observations only — the old page has no mcp variant to assert).
import assert from 'node:assert/strict';
import { generateKeyPairSync, randomBytes } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { evaluate, key, launch, navigate, newPage, shoot, sleep, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const base = process.env.P0312_MCP_PUBLIC;
const before = !!base;
const out = process.env.P0312_MCP_OUT || fileURLToPath(new URL(`../../../reports/qa/p0312-mcp/${before ? 'before' : 'after'}/`, import.meta.url));
mkdirSync(out, { recursive: true });
const web = await startWebServer(base ? { publicDir: base } : {});
const fake = await startFakeHost();
const browser = await launch();
const hex = (n) => randomBytes(n).toString('hex');
const epk = () => generateKeyPairSync('x25519').publicKey.export({ format: 'jwk' }).x;
const tag = hex(8);
const URL_ = 'https://mcp.linear.app/authorize?response_type=code&client_id=fixture&state=fixture';
const HOST = 'mcp.linear.app';
const bad = [], seen = [];
const L = (lang, zh, en) => (lang === 'en' ? en : zh);

try {
  for (const [width, height, theme, lang] of [[390, 844, 'light', 'zh'], [390, 844, 'dark', 'zh'], [1440, 900, 'light', 'zh'], [1440, 900, 'dark', 'zh'], [390, 844, 'light', 'en']]) {
    fake.reset();
    const id = `${width}-${theme}-${lang}`;
    const p = await newPage(browser, width, height, theme, { touch: width < 500, allow: [web.url, fake.relay + '/'] });
    const save = async (name) => writeFileSync(join(out, `${id}-${name}.png`), await shoot(p, ''));
    const expires = Math.floor(Date.now() / 1000) + 600;
    const flow = { kind: 'claude', route: 'mcp', mcp: 'linear', stage: 'url', url: URL_, expires_at: expires, round: 1, rounds: 1 };
    let view = { harnesses: [{ kind: 'claude', label: 'Claude Code', installed: true, state: 'ok' }], flow: null, dot: false };
    let started = null;
    try {
      fake.st.onApp = async (conn, m, send) => {
        if (m.t === 'auth_get') { await send({ t: 'auth_res', r: m.r, ok: true, view }); return true; }
        if (m.t === 'auth_cancel') { view = { ...view, flow: null }; await send({ t: 'auth_res', r: m.r, ok: true, view }); return true; }
        if (m.t !== 'auth_start') return false;
        started = JSON.parse(JSON.stringify(m)); delete started.r;
        view = { ...view, flow };
        await send({ t: 'auth_res', r: m.r, ok: true, view });
        return true;
      };
      await navigate(p, fake.newPairing(web.url + '?lang=' + lang));
      await waitState(p, 'awaiting-approval');
      await fake.approve();
      await waitState(p, 'ready');
      await evaluate(p, `document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click();import('./js/settings.js').then(s=>s.applyThemeLocal('${theme}'))`);
      await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });

      // ① the notice and its button
      const notice = await fake.addTurn({ k: 'sys' }, L(lang, 'MCP 服务器「linear」需要授权才能使用。', 'The MCP server linear needs authorization.'), 'done');
      await fake.updateTurn(notice.id, { login: { agent: 'claude', why: 'not_logged_in', health: tag, mcp: 'linear' } });
      await waitFor(p, '!!document.querySelector("#cmdx [data-login-btn=claude]")');
      await sleep(350);
      await save('1-notice');
      const btn = await evaluate(p, `(() => { const b = document.querySelector('#cmdx [data-login-btn=claude]'); const r = b.getBoundingClientRect();
        return { text: b.textContent, mcp: b.dataset.loginMcp || null, h: r.height, w: r.width, owner: b.getAttribute('data-aj-owner') }; })()`);
      seen.push({ id, step: 'notice', ...btn });
      if (!before) {
        if (btn.text !== L(lang, '授权「linear」', 'Authorize linear')) bad.push(`${id}: notice button reads ${JSON.stringify(btn.text)}`);
        if (btn.mcp !== 'linear' || btn.owner !== 'aj-recovery') bad.push(`${id}: notice button hooks ${JSON.stringify(btn)}`);
        if (btn.h < 44) bad.push(`${id}: notice button ${btn.h}px tall < 44`);
      }
      await evaluate(p, 'document.querySelector("#cmdx [data-login-btn=claude]").click()');

      // ② the rescue flow box
      await waitFor(p, '!document.getElementById("set-auth").hidden');
      for (let i = 0; i < 80 && !started; i++) await sleep(100);
      await waitFor(p, `!document.getElementById("ar-flow").hidden`);
      const sent = started;
      if (JSON.stringify(sent) !== JSON.stringify({ t: 'auth_start', kind: 'claude', notice: notice.id, health: tag })) bad.push(`${id}: auth_start ${JSON.stringify(sent)}`);
      await evaluate(p, 'document.getElementById("ar-flow").scrollIntoView({block:"start"})');
      await sleep(400);
      await save('2-flow');
      const box = await evaluate(p, `(() => { const f = document.getElementById('ar-flow'); const a = f.querySelector('a');
        return { title: f.querySelector('h3')?.textContent, text: f.textContent, href: a?.getAttribute('href') || null, link: a?.textContent || null,
          buttons: [...f.querySelectorAll('button')].map((b) => b.textContent) }; })()`);
      seen.push({ id, step: 'flow', title: box.title, link: box.link, href: box.href === URL_, buttons: box.buttons });
      if (!before) {
        if (box.title !== L(lang, 'MCP「linear」授权', 'Authorize MCP linear')) bad.push(`${id}: flow title ${JSON.stringify(box.title)}`);
        if (box.href !== URL_) bad.push(`${id}: flow link href ${JSON.stringify(box.href)}`);
        if (box.link !== L(lang, `打开 ${HOST} 的授权页`, `Open the sign-in page at ${HOST}`)) bad.push(`${id}: flow link ${JSON.stringify(box.link)}`);
        if (!box.text.includes(L(lang, `在 ${HOST} 的授权页登录并同意`, `sign-in page at ${HOST}.`))) bad.push(`${id}: step 1 without the host`);
        if (!box.text.includes('localhost')) bad.push(`${id}: step 2 missing`);
        for (const want of [L(lang, '填写', 'Fill in'), L(lang, '取消', 'Cancel')]) if (!box.buttons.some((b) => b.includes(want))) bad.push(`${id}: no ${want} button ${JSON.stringify(box.buttons)}`);
      }

      // ③ the secret card with the mcp authorization
      await evaluate(p, `import('./js/settings.js').then(m=>m.close())`);
      await waitFor(p, 'document.getElementById("settings").hidden');
      await fake.send({ t: 'elev', id: hex(16), kind: 'secret', n: hex(16), epk: epk(), ttl: 600, tries: 3, name: 'MCP_LINEAR_CALLBACK',
        purpose: L(lang, 'MCP 服务器「linear」的授权回跳网址', 'The linear MCP server\'s authorization redirect URL'), dest: L(lang, '只交给 Claude Code', 'Claude Code only'), verify: '',
        auth: { kind: 'mcp', name: 'linear', url: URL_, expires_at: expires, round: 1, rounds: 1 } });
      await waitFor(p, '!!document.getElementById("elev") && !document.getElementById("elev").hidden', 6000).catch(() => {});
      await sleep(400);
      await save('3-card');
      const card = await evaluate(p, `(() => { const e = document.getElementById('elev'); const a = document.querySelector('#elev-auth a');
        return { shown: !!e && !e.hidden, link: a?.textContent || null, href: a?.getAttribute('href') || null, text: document.getElementById('elev-auth')?.textContent || '' }; })()`);
      seen.push({ id, step: 'card', shown: card.shown, link: card.link, href: card.href === URL_ });
      if (!before) {
        if (!card.shown) bad.push(`${id}: secret card with an mcp authorization was refused`);
        else {
          if (card.link !== L(lang, `打开 ${HOST} 的授权页`, `Open the sign-in page at ${HOST}`) || card.href !== URL_) bad.push(`${id}: card link ${JSON.stringify(card)}`);
          if (!card.text.includes('localhost')) bad.push(`${id}: card step missing`);
        }
      }
      if (card.shown) { await key(p, 'Escape'); await waitFor(p, 'document.getElementById("elev").hidden', 4000).catch(() => bad.push(`${id}: Esc did not close the card`)); }
      console.log(`${id}: ${before ? 'before (observed)' : 'notice → flow → card'}`);
    } finally {
      await p.dispose();
    }
  }
  writeFileSync(join(out, 'observations.json'), JSON.stringify({ before, seen, bad }, null, 1) + '\n');
  assert.deepEqual(bad, [], bad.join('\n'));
  console.log(`p0312-mcp ${before ? 'before' : 'after'}: ${seen.length} observations → ${out}`);
} finally {
  await browser.close();
  await fake.stop();
  await web.stop();
}
