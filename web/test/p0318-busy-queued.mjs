// 0.31.18 busy list: a queued native dispatch (host status "queued", no pid) reads 「排队中」 / "Queued" in its row's status slot
// and 「已排队 …」 / "Queued for …"; the running row beside it is unchanged; opening the queued row's card says the same.
// Real client against the local fake host, made-up tasks only. 390 × 844 and 1440 × 900, light / dark, zh / en.
// `P0318_BEFORE=<public/ of the base tree>` = shots only into busy-before/.
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitState, waitFor, evaluate, shoot, sleep } from './browser.mjs';

const BEFORE = process.env.P0318_BEFORE || '', CHECK = !BEFORE;
const out = (process.env.P0318_OUT || new URL('../../../reports/qa/vr0318-ui/', import.meta.url).pathname) + (BEFORE ? 'busy-before/' : 'busy-after/');
mkdirSync(out, { recursive: true });
const web = await startWebServer(BEFORE ? { publicDir: BEFORE.replace(/\/?$/, '/') } : {});
const fake = await startFakeHost(), B = await launch(), results = [];
const NOW = () => Math.floor(Date.now() / 1000);
const L = (lang, zh, en) => (lang === 'zh' ? zh : en);
const msg = (lang) => ({ t: 'busy', by: 'Agent J', tasks: [
  { id: 'run-a', who: null, kind: 'temp', label: L(lang, '检查依赖版本，列出要升级的包', 'Check dependency versions, list upgrades'), since: NOW() - 754, c: 1, harness: 'codex', model: 'gpt-5.5', lk: 'dispatch', status: 'running' },
  { id: 'queue-b', who: null, kind: 'temp', label: L(lang, '整理上周的发票并汇总成表', 'Sort last week’s invoices into a sheet'), since: NOW() - 185, c: 2, harness: 'codex', model: 'gpt-5.5', lk: 'dispatch', status: 'queued' },
], task_count: 2 });
try {
  for (const [w, h] of [[390, 844], [1440, 900]]) for (const scheme of ['light', 'dark']) for (const lang of ['zh', 'en']) {
    fake.reset(); fake.st.prefs = { appearance: { theme: scheme, language: lang }, voice: { speak_replies: false } };
    fake.st.busyget = true;
    fake.st.onApp = async (_c, m, send) => { if (m.t !== 'busy_get') return false; await send({ t: 'busy_info', r: m.r, id: m.id, item: { id: m.id, src: 'unit', since: NOW() - 185 } }); return true; };
    const p = await newPage(B, w, h, scheme, { allow: [web.url, fake.relay + '/'], touch: w < 500 });
    try {
      await navigate(p, fake.newPairing(web.url + '?lang=' + lang)); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
      await evaluate(p, `document.getElementById('phone-env-dismiss')?.click();document.getElementById('confirm-no')?.click();document.getElementById('a2hs-ok')?.click();`);
      await fake.send({ t: 'status', s: 'working', agent: 'codex', name: 'Agent J' });
      await fake.send(msg(lang));
      await waitFor(p, `document.getElementById('busyDots').querySelectorAll('i.rb:not(.bye)').length===2`);
      await evaluate(p, `document.getElementById('busyDots').click()`);
      await waitFor(p, `!document.getElementById('busyDlg').hidden&&document.querySelectorAll('#busyList li').length===2`); await sleep(300);
      await evaluate(p, `document.getAnimations().forEach(a=>{a.pause();a.currentTime=600})`);
      const rows = await evaluate(p, `[...document.querySelectorAll('#busyList li')].map(li=>({id:li.dataset.taskId,text:li.querySelector('.busy-identity small').textContent}))`);
      const q = rows.find((r) => r.id === 'queue-b'), r = rows.find((r) => r.id === 'run-a');
      if (CHECK) {
        assert.match(q.text, lang === 'zh' ? /^排队中 · .*已排队 3 分钟/ : /^Queued · .*Queued for 3 min/, q.text);
        assert.doesNotMatch(q.text, lang === 'zh' ? /已运行/ : /Running for/);
        assert.doesNotMatch(r.text, lang === 'zh' ? /排队中|已排队/ : /Queued/);
        assert.match(r.text, lang === 'zh' ? /已运行 12 分钟/ : /Running for 12 min/);
        assert.equal(await evaluate(p, `document.querySelector('#busyDlg .sq, #busyDlg').scrollWidth<=innerWidth`), true);
      }
      writeFileSync(`${out}busy-list-${lang}-${w}-${scheme}.png`, await shoot(p, ''));
      await evaluate(p, `[...document.querySelectorAll('#busyList li')].find(li=>li.dataset.taskId==='queue-b').click()`);
      await waitFor(p, `!document.getElementById('busyOne').hidden&&!!document.querySelector('#busyOne .bo-meta')`); await sleep(250);
      const card = await evaluate(p, `({prov:document.querySelector('#busyOne .busy-provenance')?.textContent||'',meta:document.querySelector('#busyOne .bo-meta').textContent})`);
      if (CHECK) {
        assert.match(card.prov, lang === 'zh' ? /^排队中/ : /^Queued/, card.prov);
        assert.match(card.meta, lang === 'zh' ? /已排队 3 分钟/ : /Queued for 3 min/, card.meta);
      }
      writeFileSync(`${out}busy-card-${lang}-${w}-${scheme}.png`, await shoot(p, ''));
      results.push({ lang, w, scheme, rows, card });
      console.log('PASS p0318-busy-queued', lang, w, scheme);
    } finally { await p.dispose(); }
  }
} finally {
  writeFileSync(out + 'results.json', JSON.stringify({ mode: BEFORE ? 'before' : 'after', rows: results }, null, 2));
  await B.close(); await fake.stop(); await web.stop();
}
console.log(JSON.stringify({ passed: true, cases: results.length, out }));
