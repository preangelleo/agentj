// vr-cloud-context-meter-1224: a real status-line reading, through the real tap and host, painted by the real page.
// The meter message comes from host/tests/test_vr_cloud_context_meter_1224.py --feed (tap command → state file → shared
// agent → serve.Host._meter_msg); the page gets exactly that object from the encrypted fake host.
//   node web/test/vr-cloud-context-meter-1224.mjs            zh/en × light/dark × 390, shots → CTX_OUT
//   CTX_PHASE=before CTX_PUBLIC=<old public/> CTX_HOST=<old host/>       the same walk on the old code, shots only
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { join, resolve } from 'node:path';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitFor, waitState, evaluate, shoot, sleep } from './browser.mjs';

const phase = process.env.CTX_PHASE || 'after', after = phase === 'after';
const out = resolve(process.env.CTX_OUT || fileURLToPath(new URL('../../../reports/qa/vr-cloud-context-meter-1224', import.meta.url)));
const host = resolve(process.env.CTX_HOST || fileURLToPath(new URL('../../host', import.meta.url)));
mkdirSync(out, { recursive: true });
const feed = (...args) => JSON.parse(execFileSync(process.env.PYTHON || 'python3',
  [join(host, 'tests/test_vr_cloud_context_meter_1224.py'), '--feed', ...args.map(String)], { encoding: 'utf8' }).match(/^METER (.*)$/m)[1]);

// [name, status-line used_percentage, context_window_size, tokens] — 63 % is the owner's real reading of 12-24
const READINGS = [['25', 25, 1000000, 100000], ['63', 63, 1000000, 251941], ['90', 90, 1000000, 360000], ['none', null, 1000000]];
const messages = READINGS.map(([name, ...a]) => [name, feed(...a)]);
const old = feed(6, 1000000, 62082);
if (after) {
  assert.deepEqual(messages.map(([, m]) => m.ctx && m.ctx.pct), [25, 63, 90, null]);
  assert.equal(messages[1][1].ctx.window, 399906);
}
const quota = () => { const at = Math.floor(Date.now() / 1000); return { h5: { pct: 34, reset: at + 9000, at }, week: { pct: 41, reset: at + 3 * 86400, at }, source_at: at }; };
const NONE = { zh: '暂时没有读数', en: 'no reading right now' }, POST = { zh: '压缩后待更新', en: 'updating after the compaction' };

const web = await startWebServer(process.env.CTX_PUBLIC ? { publicDir: resolve(process.env.CTX_PUBLIC) } : {}), fake = await startFakeHost(), B = await launch();
try {
  for (const lang of ['zh', 'en']) for (const theme of ['light', 'dark']) {
    fake.reset();
    fake.st.prefs = { appearance: { language: lang }, voice: { speak_replies: false } };
    const p = await newPage(B, 390, 844, theme, { touch: true, allow: [web.url, fake.relay + '/'] });
    await p.send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
    await navigate(p, fake.newPairing(web.url + '?lang=' + lang));
    await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
    await evaluate(p, `document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click()`);
    const status = (s) => fake.send({ t: 'status', s, agent: 'claude', name: 'Agent J' });
    const meter = (m) => { const { shared_follow, ...rest } = m; return fake.send({ ...rest, ...quota() }); };
    const read = () => evaluate(p, `(()=>{const w=document.getElementById('water'),r=w.getBoundingClientRect(),q=document.getElementById('m5h').getBoundingClientRect();
      return {lvl:w.dataset.lvl,css:w.style.getPropertyValue('--lvl'),known:w.dataset.known,title:w.title,aria:w.getAttribute('aria-label'),
        share:r.height/w.parentElement.getBoundingClientRect().height,atFloor:Math.abs(r.top-q.top)<=1.5,waves:[...w.querySelectorAll('.wave')].filter(e=>getComputedStyle(e).display!=='none').length}})()`);
    const dialog = async (name) => {
      await evaluate(p, `document.getElementById('m5h').click()`);
      await waitFor(p, `!document.getElementById('usageDlg').hidden`); await sleep(250);
      if (name) writeFileSync(join(out, `${phase}-${lang}-${theme}-${name}-dialog.png`), await shoot(p));
      const row = await evaluate(p, `[...document.querySelectorAll('#usageList li')].map(li=>[li.children[0].textContent,li.querySelector('b').textContent]).find(x=>['上下文','Context'].includes(x[0]))||null`);
      await evaluate(p, `document.getElementById('usageClose').click()`);
      await waitFor(p, `document.getElementById('usageDlg').hidden`);
      return row && row[1];
    };
    await status('idle');
    for (const [name, m] of messages) {
      await meter(m); await sleep(1900);                 // the level eases for 1.4 s
      const w = await read();
      writeFileSync(join(out, `${phase}-${lang}-${theme}-${name}.png`), await shoot(p));
      const row = await dialog(name === '63' || name === 'none' ? name : null);
      console.log(`${phase} ${lang} ${theme} ${name}: ${JSON.stringify({ ...w, dialog: row })}`);
      if (!after) continue;
      if (name === 'none') {
        assert.equal(w.known, '0'); assert.equal(w.lvl, ''); assert.equal(w.waves, 0, 'no water surface');
        assert.equal(row, NONE[lang]); assert.ok(w.aria.endsWith(NONE[lang])); assert.ok(!/\d/.test(w.title));
      } else {
        assert.equal(w.lvl, name); assert.equal(Number(w.css), Number(name) / 100); assert.equal(row, name + '%'); assert.equal(w.waves, 2);
        if (!w.atFloor) assert.ok(Math.abs(w.share * 100 - Number(name)) < 0.5, 'drawn height ' + w.share);
        const [used, limit] = w.title.split(' / ').map(Number);
        assert.equal(Math.round(100 * used / limit), Number(name), 'used / limit agree with the level: ' + w.title);
      }
    }
    if (after) {
      // a true 0 % still has its surface; an old Claude Code reading is unchanged
      await meter({ ...old, ctx: { ...old.ctx, pct: 0, used: 0 } }); await waitFor(p, `document.getElementById('water').dataset.lvl==='0'`);
      assert.equal((await read()).waves, 2);
      await meter(old); await waitFor(p, `document.getElementById('water').dataset.lvl==='6'`);
      assert.equal((await read()).title, '62082 / 1000000');
      // compaction: 90 % → no old number → the first new reading
      await meter(messages[2][1]); await waitFor(p, `document.getElementById('water').dataset.lvl==='90'`);
      await status('compacting'); await waitFor(p, `document.getElementById('water').dataset.compacting==='1'`);
      await meter(messages[3][1]); await status('idle'); await waitFor(p, `document.getElementById('water').dataset.compacting==='0'`); await sleep(1700);
      const post = await read();
      assert.equal(post.lvl, ''); assert.equal(post.waves, 0); assert.ok(post.atFloor, 'the level fell'); assert.equal(await dialog(), POST[lang]);
      await meter({ ...messages[1][1], ctx: { ...messages[1][1].ctx, pct: 8, used: 32000, window: 400000 } });
      await waitFor(p, `document.getElementById('water').dataset.lvl==='8'`);
      // a percentage that is not 0–100 is no reading, whatever host sent it
      await meter({ ...old, ctx: { pct: 140, used: 5, max: 10 } }); await waitFor(p, `document.getElementById('water').dataset.known==='0'`);
      assert.deepEqual(p.problems, []); assert.deepEqual(p.offsite, []);
    }
    await p.dispose();
  }
  console.log(`${phase}: PASS zh/en × light/dark × 390`);
} finally { await B.close(); await fake.stop(); await web.stop(); }
