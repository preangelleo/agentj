#!/usr/bin/env node
// vr-0334-integ1-1224 (#62): a message handed to the busy Claude Code and not read yet (card.inserting) — 「正在插入」 and 「等你先回答」 —
// keeps the task's own Stop, and it is the same stop as while the task runs: one signed `/stop`, nothing else (no withdrawal of the
// message). What serve sends in these states: claude_steer.show() → card.inserting = wait | confirm on the message's page, and the session's
// status, which is `waiting` as long as Claude Code asks the owner something.
// The real phone page against the local fake host (real Noise, own headless Chromium, no account). 390 px, 中文 + English.
//   node web/test/c1222-insert-stop.mjs            (C1222_OUT=<dir> also writes screenshots)
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, evaluate, navigate, waitFor, waitState, shoot, sleep } from './browser.mjs';

const OUT = process.env.C1222_OUT || '';
if (OUT) mkdirSync(OUT, { recursive: true });
const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*' });
const fake = await startFakeHost(), B = await launch();
let failed = 0;
const pill = `(()=>{const b=document.getElementById('sayCancel');return b.hidden||!b.getClientRects().length?'none':b.dataset.mode})()`;
const word = `document.querySelector('#sayCancel [data-i18n]').textContent`;

/** A task runs; the owner's message is handed over and waits in `kind`. */
async function begin(lang, scheme, kind) {
  fake.reset(); fake.st.extraCaps = ['ss1']; fake.st.sayMode = 'queued';
  const p = await newPage(B, 390, 844, scheme, { allow: [web.url, fake.relay + '/'], touch: true });
  await navigate(p, fake.newPairing(web.url + '?lang=' + lang));
  await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
  await evaluate(p, `(()=>{document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click();return true})()`);
  await sleep(400);
  const status = (s, more = {}) => fake.send({ t: 'status', s, agent: 'claude', name: 'Agent J', ...more });
  await status('working');
  await fake.addTurn({ k: 'phone', text: lang === 'zh' ? '把测试全部跑一遍' : 'Run all the tests' }, lang === 'zh' ? '测试在跑。' : 'Running.', 'open');
  // what the pill is while a task simply runs: the one the two states have to match
  await waitFor(p, `${pill}==='turn'`, 6000);
  const plain = await evaluate(p, word);
  const text = lang === 'zh' ? '进度怎么样了？' : 'How is it going?';
  await evaluate(p, `(()=>{const i=document.getElementById('input');i.value=${JSON.stringify(text)};i.dispatchEvent(new Event('input'));document.getElementById('send').click();return true})()`);
  let M; for (let i = 0; i < 60 && !M; i++) { M = fake.st.turns.find((x) => x.source?.text === text || x.src?.text === text); await sleep(50); }
  assert.ok(M, 'the message has its page');
  await fake.updateTurn(M.id, { end: 'open', card: { inserting: kind } });
  for (const [sid] of [...fake.st.queued]) { fake.st.queued.delete(sid); await fake.send({ t: 'say_state', sid, s: 'delivered' }); }
  if (kind === 'confirm') await status('waiting', { kind: 'question' });
  const said = await evaluate(p, `import('./js/t.js').then((m)=>m.t('c1222.insert.${kind}'))`);
  await waitFor(p, `document.getElementById('words').textContent.trim()===${JSON.stringify(said)}`, 6000);
  return { p, plain, status, M };
}
try {
  for (const [lang, scheme] of [['zh', 'light'], ['en', 'dark']]) for (const kind of ['wait', 'confirm']) {
    const name = `${kind} ${lang}-${scheme}`;
    let x;
    try {
      x = await begin(lang, scheme, kind);
      const { p, plain, status, M } = x;
      // 「已送达」 for its 2.2 s first (P398: a thumb on its way to 「取消」 never stops the task), then the task's own Stop
      const at = Date.now(), seen = await waitFor(p, `${pill}==='turn'`, 4000).then(() => true, () => false);
      if (OUT) writeFileSync(join(OUT, `stop-${kind}-${lang}-${scheme}-390.png`), await shoot(p, ''));
      assert.ok(seen, 'no Stop: the pill is ' + await evaluate(p, pill));
      assert.equal(await evaluate(p, word), plain, 'the same word as while a task runs');
      assert.equal(fake.st.slashes.length, 0);
      await evaluate(p, `(()=>{document.getElementById('sayCancel').click();return true})()`);
      for (let i = 0; i < 60 && !fake.st.slashes.length; i++) await sleep(50);
      assert.deepEqual(fake.st.slashes.map((m) => [m.cmd, m.arg || '']), [['stop', '']], 'one /stop');
      assert.deepEqual(fake.st.cancels, [], 'the message is not withdrawn');
      // stopped: the page of the message ends, the session is idle → no Stop left over
      await fake.updateTurn(M.id, { end: 'stopped', reply: { text: 'stopped' }, card: {} });
      await status('idle');
      await waitFor(p, `${pill}==='none'`, 4000);
      console.log(`PASS ${name}: Stop after ${Date.now() - at} ms`);
    } catch (e) { failed++; console.log(`FAIL ${name}: ${e?.message || e}`); } finally { await x?.p.dispose(); }
  }
  // a question of a task nobody has written into: the pill stays away, as before
  fake.reset();
  const p = await newPage(B, 390, 844, 'light', { allow: [web.url, fake.relay + '/'], touch: true });
  try {
    await navigate(p, fake.newPairing(web.url)); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
    await fake.addTurn({ k: 'phone', text: '跑测试' }, '在跑。', 'open');
    await fake.send({ t: 'status', s: 'waiting', kind: 'question', agent: 'claude', name: 'Agent J' }); await sleep(3000);
    assert.equal(await evaluate(p, pill), 'none');
    console.log('PASS a plain question: no Stop, as before');
  } catch (e) { failed++; console.log(`FAIL a plain question: ${e?.message || e}`); } finally { await p.dispose(); }
} finally { await B.close(); await fake.stop(); await web.stop(); }
console.log(failed ? `FAILED ${failed}` : 'c1222-insert-stop ALL PASS');
process.exit(failed ? 1 : 0);
