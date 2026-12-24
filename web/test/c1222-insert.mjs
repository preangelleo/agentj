// vr-cloud-claude-steer-1222: the real phone page against the local fake host (real Noise, own headless Chromium, no account).
// A turn is running; the owner sends a message; the computer puts it into the turn. The page shapes are what serve.msg_inserting /
// serve.msg_steered write. 390 px, 中文 + English: being added · added · waiting for the owner's own answer · unconfirmed · everything stopped.
// Shots → C1222_OUT (default reports/qa/c1222/).
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, evaluate, navigate, waitFor, waitState, shoot, sleep } from './browser.mjs';

const OUT = process.env.C1222_OUT || fileURLToPath(new URL('../../../reports/qa/c1222/', import.meta.url));
const human = JSON.parse(readFileSync(new URL('../../host/agentj/humane.json', import.meta.url), 'utf8'));
const stopped = l => human.lines['steer.stopped'][l];
const unsure = l => human.lines['steer.uncertain_claude'][l];
const W = {
  zh: { task: '把测试全部跑一遍，把失败的修好', s1: '测试在跑，已经过了 120 个。', say: '进度怎么样了？', wait: '正在插入当前这一轮…', added: '已插入当前这一轮',
    confirm: '等你先回答上面的确认，之后就会读到这条', compact: '正在整理对话，完成后马上读这条', next: '当前任务快结束了，下一轮就处理这条', answer: '过了 180 个，还剩 20 个，没有失败。' },
  en: { task: 'Run all the tests and fix what fails', s1: 'Tests are running, 120 passed so far.', say: 'How is it going?', wait: 'Adding to the current turn…', added: 'Added to the current turn',
    confirm: 'Answer the confirmation above first, then this will be read', compact: 'Compacting the conversation. This will be read right after', next: 'The current task is finishing. This is next',
    answer: '180 passed, 20 to go, no failures.' },
};
const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*' });
const fake = await startFakeHost(), B = await launch();
mkdirSync(OUT, { recursive: true });
let checks = 0;
const check = (ok, label) => { assert.ok(ok, label); checks++; };
try {
  for (const [lang, scheme] of [['zh', 'light'], ['en', 'light'], ['zh', 'dark'], ['en', 'dark']]) {
    const X = W[lang], tag = `${lang}-${scheme}-390`;
    fake.reset(); fake.st.extraCaps = ['ss1']; fake.st.sayMode = 'queued';
    const p = await newPage(B, 390, 844, scheme, { allow: [web.url, fake.relay + '/'], touch: true });
    await p.send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
    const snap = async n => writeFileSync(resolve(OUT, `${n}-${tag}.png`), await shoot(p, ''));
    const words = () => evaluate(p, `document.getElementById('words').textContent`);
    const say = text => evaluate(p, `(()=>{const i=document.getElementById('input');i.value=${JSON.stringify(text)};i.dispatchEvent(new Event('input'));document.getElementById('send').click();return true})()`);
    const shows = async (text, label) => { await waitFor(p, `document.getElementById('words').textContent.trim()===${JSON.stringify(text)}`, 6000); check(true, label); };
    const quiet = async label => {
      check(await evaluate(p, `document.body.dataset.pageQueued==='0' && document.getElementById('ownerQueueBtn').hidden`), label + ': not a queued message ' + tag);
      check(await evaluate(p, `document.documentElement.scrollWidth<=390`), label + ': no sideways scroll ' + tag);
    };
    try {
      await navigate(p, fake.newPairing(web.url + (lang === 'en' ? '?lang=en' : '')));
      await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
      await evaluate(p, `(()=>{document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click();return true})()`);
      await sleep(400);
      await fake.send({ t: 'status', s: 'working', agent: 'claude', name: 'Agent J' });
      const T = await fake.addTurn({ k: 'phone', text: X.task }, X.s1, 'open');
      await waitFor(p, `document.getElementById('words').textContent.includes(${JSON.stringify(X.s1)})`, 6000);
      await say(X.say);
      let M; for (let i = 0; i < 60 && !M; i++) { M = fake.st.turns?.find?.(x => x.src?.text === X.say || x.source?.text === X.say); await sleep(50); }
      check(!!M, 'the message has its page ' + tag);
      // handed over (serve.msg_inserting, then say_state delivered)
      await fake.updateTurn(M.id, { end: 'open', card: { inserting: 'wait' } });
      const sid = fake.st.says?.at?.(-1)?.sid;
      if (sid) await fake.send({ t: 'say_state', sid, s: 'delivered' });
      await shows(X.wait, 'being added ' + tag); await sleep(900); await quiet('being added'); await snap('1-inserting');
      check((await evaluate(p, `(()=>{const b=document.getElementById('sayCancel');return b.hidden?'':b.dataset.mode})()`)) !== 'queued', 'cannot be withdrawn any more ' + tag);
      await fake.updateTurn(M.id, { card: { inserting: 'confirm' } });
      await shows(X.confirm, 'waits for the answer ' + tag); await sleep(300); await quiet('confirm'); await snap('3-answer-first');
      await fake.updateTurn(M.id, { card: { inserting: 'compact' } }); await shows(X.compact, 'compacting ' + tag);
      await fake.updateTurn(M.id, { card: { inserting: 'next' } }); await shows(X.next, 'next ' + tag);
      // read in the running turn (serve.msg_steered)
      await fake.updateTurn(M.id, { end: 'done', card: { steered: T.id } });
      await fake.send({ t: 'msg_steered', mid: M.id, turn: T.id });
      await shows(X.added, 'added ' + tag); await sleep(300); await quiet('added'); await snap('2-added');
      // never confirmed (serve.msg_steered uncertain)
      await fake.updateTurn(M.id, { end: 'done', reply: { text: unsure(lang) }, card: { steered: T.id, uncertain: true } });
      await fake.send({ t: 'msg_steered', mid: M.id, turn: T.id, uncertain: true });
      await waitFor(p, `document.getElementById('words').textContent.includes('Claude Code')`, 6000);
      const w = await words();
      check(!w.includes(X.added) && w.includes(unsure(lang).slice(0, 12)), 'unconfirmed says so, not 「added」 ' + tag + ': ' + w);
      await sleep(300); await snap('4-unconfirmed');
      // 「全部停止」 before it was read (serve.msg_halted)
      await fake.updateTurn(M.id, { end: 'stopped', reply: { text: stopped(lang) }, card: {} });
      await waitFor(p, `document.getElementById('words').textContent.includes(${JSON.stringify(stopped(lang))})`, 6000);
      const halted = await words();
      check(!halted.includes(unsure(lang).slice(0, 12)) && !halted.includes(X.added), 'stopped says it was not carried out ' + tag + ': ' + halted);
      await sleep(300); await quiet('stopped'); await snap('5-stopped');
      // the running turn still ends on its own page
      await fake.updateTurn(T.id, { end: 'done', reply: { text: X.s1 + '\n\n' + X.answer } });
      await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
      await waitFor(p, `document.getElementById('words').textContent.includes(${JSON.stringify(X.answer)})`, 6000);
      check(true, 'the answer comes on the running turn ' + tag);
    } catch (e) { await snap('fail').catch(() => {}); throw new Error(tag + ': ' + (e?.message || e) + ' · words: ' + await words().catch(() => '?')); }
  }
  console.log(`c1222-insert: ${checks} checks passed · ${OUT}`);
} finally { await B.close?.(); await fake.stop?.(); await web.stop?.(); }
process.exit(0);
