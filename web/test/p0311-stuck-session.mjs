#!/usr/bin/env node
// 0311 (chairman 12-04) stuck shared session — the real page in Chromium against fakehost.mjs (real Noise + Ed25519):
//   · not stuck: the reply card's bottom-left slot is today's (分享 / hot key disc), Stop = plain /stop
//   · stuck ({why, s} on `status`): the same disc slot shows 「恢复会话连接」, the hot key / queue / interrupt discs step
//     aside, nothing else on the card moves; a tap sends the signed rescue_do {action:"repair"} (verified like the host)
//     — disabled + turning while it runs, its result as one toast; Stop (the composer's 停止 pill) starts that repair
//     instead of /stop; malformed `stuck` / 全部停下 → today's behaviour.
// Shots: 390 / 1440 × light / dark × normal / stuck (+ running) → reports/qa/0311-compact-busy-stuck/shots/ (P0311_OUT overrides).
import assert from 'node:assert/strict';
import {mkdirSync, writeFileSync} from 'node:fs';
import {join, resolve} from 'node:path';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch, newPage, navigate, evaluate, waitFor, waitState, shoot, sleep} from './browser.mjs';

const out = resolve(process.env.P0311_OUT || 'reports/qa/0311-compact-busy-stuck/shots');
mkdirSync(out, {recursive: true});
const web = await startWebServer(), fake = await startFakeHost(), B = await launch();
const STUCK = {why: 'menu', s: 95};
const REPLY = '我看了一下备份，最近七天都成功了，没有需要处理的项目。';
let checks = 0;
const ok = (c, msg) => { assert.ok(c, msg); checks++; };
const eq = (a, b, msg) => { assert.deepEqual(a, b, msg); checks++; };

// the slot and the card's icon row, measured (only what is rendered)
const GEOM = `(() => { const box = n => { const r = n.getBoundingClientRect(); return [Math.round(r.left*2)/2, Math.round(r.top*2)/2, Math.round(r.width*2)/2, Math.round(r.height*2)/2]; };
  const shown = id => { const n = document.getElementById(id); return !!n && !n.hidden && getComputedStyle(n).display !== 'none' && getComputedStyle(n).visibility !== 'hidden' && n.getClientRects().length > 0; };
  return { slot: ['webReportBtn', 'main-thread-interrupt', 'ownerQueueBtn', 'pending541', 'stuck-recover'].filter(shown),
    disc: shown('stuck-recover') ? box(document.getElementById('stuck-recover')) : shown('webReportBtn') ? box(document.getElementById('webReportBtn')) : null,
    icons: [...document.querySelectorAll('#rmIcons .act')].filter(n => !n.hidden && n.getClientRects().length).map(n => [n.id, ...box(n)]),
    bar: box(document.getElementById('rmbar')), words: box(document.getElementById('words')),
    label: document.getElementById('stuck-recover').getAttribute('aria-label'), overflow: document.documentElement.scrollWidth > innerWidth }; })()`;

const rescueCalls = [];
let hold = null;                      // the test decides when the fake host's repair ends
fake.st.onApp = async (c, m, send) => {
  if (m.t !== 'rescue_do') return false;
  const valid = await fake.verifyControl(c, 'rescue_do', m, {action: m.action});
  rescueCalls.push({action: m.action, valid});
  await send({t: 'reset_step', r: m.r, flow: m.action, step: 1, state: 'run', text: '正在停下卡住的这一轮'});
  await new Promise(r => { hold = r; });
  await send({t: 'reset_done', r: m.r, flow: m.action, ok: true, step: 2, text: '会话已经重启，对话接着原来的。'});
  return true;
};
const slashes = () => fake.st.slashes.filter(s => s.cmd === 'stop').length;
const results = [];
try {
  for (const width of [390, 1440]) for (const theme of ['light', 'dark']) {
    const tag = `${width}-${theme}`, full = width === 390 && theme === 'light';   // behaviour once; geometry + shots everywhere
    fake.reset(); fake.st.prefs = {appearance: {theme, language: 'zh'}}; rescueCalls.length = 0;
    const p = await newPage(B, width, width === 390 ? 844 : 900, theme, {touch: width === 390, allow: [web.url, fake.relay + '/']});
    try {
      await navigate(p, fake.newPairing(web.url + '?lang=zh')); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
      await evaluate(p, `document.getElementById('phone-env-dismiss')?.click();if(!document.getElementById('a2hs').hidden)document.getElementById('a2hs-ok').click()`);
      await fake.addTurn({k: 'phone', text: '帮我看一下备份'}, REPLY);
      await fake.send({t: 'status', s: 'idle', agent: 'claude', name: 'Agent J'});
      await waitFor(p, `document.getElementById('words').textContent.includes(${JSON.stringify(REPLY)})`);
      await sleep(400);
      // ---- normal: the slot is today's
      const normal = await evaluate(p, GEOM);
      eq(normal.slot, ['webReportBtn'], tag + ' not stuck: the hot key disc alone holds the slot');
      ok(!normal.overflow, tag + ' no horizontal overflow');
      writeFileSync(join(out, `${tag}-normal.png`), await shoot(p, ''));
      // ---- stuck
      await fake.send({t: 'status', s: 'idle', agent: 'claude', name: 'Agent J', stuck: STUCK});
      await waitFor(p, `!document.getElementById('stuck-recover').hidden`);
      await sleep(300);
      const stuck = await evaluate(p, GEOM);
      eq(stuck.slot, ['stuck-recover'], tag + ' stuck: 「恢复会话连接」 alone in the slot');
      eq(stuck.disc, normal.disc, tag + ' same disc place and size as the hot key disc');
      ok(stuck.disc[2] >= 44 && stuck.disc[3] >= 44, tag + ' 44 px target');
      eq(stuck.icons, normal.icons, tag + ' the card\'s other buttons did not move');
      eq(stuck.words, normal.words, tag + ' the reply text did not move');
      eq(stuck.label, '恢复会话连接', tag + ' label');
      writeFileSync(join(out, `${tag}-stuck.png`), await shoot(p, ''));
      // the other occupants are hidden while it shows (queue disc + interrupt disc forced on)
      await evaluate(p, `document.getElementById('ownerQueueBtn').hidden=false;document.getElementById('main-thread-interrupt').hidden=false`);
      eq((await evaluate(p, GEOM)).slot, ['stuck-recover'], tag + ' queue / interrupt discs step aside');
      await evaluate(p, `document.getElementById('ownerQueueBtn').hidden=true;document.getElementById('main-thread-interrupt').hidden=true`);

      // ---- tap: the signed repair, running state, result toast
      const before = slashes();
      await evaluate(p, `document.getElementById('stuck-recover').click()`);
      await waitFor(p, `document.getElementById('stuck-recover').dataset.state==='run'`);
      for (let i = 0; i < 40 && !rescueCalls.length; i++) await sleep(50);
      eq(rescueCalls, [{action: 'repair', valid: true}], tag + ' one signed rescue_do repair (paired Ed25519 proof verified)');
      ok(await evaluate(p, `document.getElementById('stuck-recover').disabled`), tag + ' disabled while running');
      await evaluate(p, `document.getElementById('stuck-recover').click()`); await sleep(200);
      eq(rescueCalls.length, 1, tag + ' no second run');
      await sleep(400);
      writeFileSync(join(out, `${tag}-running.png`), await shoot(p, ''));
      hold(); hold = null;
      await waitFor(p, `document.getElementById('toast').textContent.includes('会话已经重启')`);
      eq(slashes(), before, tag + ' the disc never sends /stop');
      // the host's next status: not stuck → slot back to normal
      await fake.send({t: 'status', s: 'idle', agent: 'claude', name: 'Agent J'});
      await waitFor(p, `document.getElementById('stuck-recover').hidden`);
      await sleep(300);
      const back = await evaluate(p, GEOM);
      eq(back.slot, ['webReportBtn'], tag + ' not stuck again: the hot key disc is back');
      eq(back.icons, normal.icons, tag + ' icon row unchanged after');

      if (full) {
        // ---- Stop (the composer's 停止 pill = relay.js stopTurn): stuck → repair, no /stop
        await sleep(2700);                                   // stopTurn's 2.5 s double-tap guard from nothing earlier
        await fake.send({t: 'status', s: 'working', agent: 'claude', name: 'Agent J', stuck: {why: 'no_dequeue', s: 300}});
        await waitFor(p, `!document.getElementById('sayCancel').hidden && document.getElementById('sayCancel').dataset.mode==='turn'`, 12000);
        const s0 = slashes(), r0 = rescueCalls.length;
        await evaluate(p, `document.getElementById('sayCancel').click()`);
        for (let i = 0; i < 40 && rescueCalls.length === r0; i++) await sleep(50);
        eq(rescueCalls.length, r0 + 1, 'stuck Stop: one signed repair'); eq(rescueCalls.at(-1), {action: 'repair', valid: true}, 'stuck Stop: repair, verified');
        await sleep(300); eq(slashes(), s0, 'stuck Stop: no plain /stop');
        ok((await evaluate(p, `document.getElementById('toast').textContent`)).includes('会话卡住了，正在恢复会话连接'), 'stuck Stop: says what it does');
        hold(); hold = null;
        await waitFor(p, `document.getElementById('toast').textContent.includes('会话已经重启')`);
        // ---- not stuck: Stop = plain /stop, no repair
        await sleep(2700);
        await fake.send({t: 'status', s: 'working', agent: 'claude', name: 'Agent J'});
        await waitFor(p, `document.getElementById('stuck-recover').hidden && document.getElementById('sayCancel').dataset.mode==='turn'`);
        const s1 = slashes(), r1 = rescueCalls.length;
        await evaluate(p, `document.getElementById('sayCancel').click()`);
        for (let i = 0; i < 40 && slashes() === s1; i++) await sleep(50);
        eq(slashes(), s1 + 1, 'not stuck Stop: plain /stop'); await sleep(300); eq(rescueCalls.length, r1, 'not stuck Stop: no repair');
        // ---- the ≡ menu row and the keyboard `interrupt` binding share the choke point: api.slash('stop')
        await fake.send({t: 'status', s: 'working', agent: 'claude', name: 'Agent J', stuck: STUCK});
        await waitFor(p, `!document.getElementById('stuck-recover').hidden`);
        const r2 = rescueCalls.length, s2 = slashes();
        eq(await evaluate(p, `import('./js/api.js').then(a => a.slash('stop'))`), 'repair', 'api.slash(stop) while stuck answers "repair"');
        for (let i = 0; i < 40 && rescueCalls.length === r2; i++) await sleep(50);
        eq(rescueCalls.length, r2 + 1, 'choke point: repair'); await sleep(200); eq(slashes(), s2, 'choke point: no /stop');
        hold(); hold = null;
        await waitFor(p, `document.getElementById('toast').textContent.includes('会话已经重启')`);
        // ---- malformed stuck → not stuck
        await fake.send({t: 'status', s: 'working', agent: 'claude', name: 'Agent J', stuck: {why: 'menu', s: '95'}});
        await waitFor(p, `document.getElementById('stuck-recover').hidden`);
        const s3 = slashes(), r3 = rescueCalls.length;
        eq(await evaluate(p, `import('./js/api.js').then(a => a.slash('stop'))`), true, 'malformed stuck: plain Stop');
        for (let i = 0; i < 40 && slashes() === s3; i++) await sleep(50);
        eq(slashes(), s3 + 1, 'malformed: /stop sent'); eq(rescueCalls.length, r3, 'malformed: no repair');
        // ---- 全部停下: not stuck, disc hidden, Stop is today's
        await fake.send({t: 'estop_state', on: true});
        await fake.send({t: 'status', s: 'idle', agent: 'claude', name: 'Agent J', stuck: STUCK});
        await sleep(400);
        eq((await evaluate(p, GEOM)).slot, ['webReportBtn'], 'estop: the slot is today\'s');
        const s4 = slashes(), r4 = rescueCalls.length;
        eq(await evaluate(p, `import('./js/api.js').then(a => a.slash('stop'))`), true, 'estop: plain Stop');
        for (let i = 0; i < 40 && slashes() === s4; i++) await sleep(50);
        eq(slashes(), s4 + 1, 'estop: /stop sent'); eq(rescueCalls.length, r4, 'estop: no repair');
        await fake.send({t: 'estop_state', on: false});
        await waitFor(p, `!document.getElementById('stuck-recover').hidden`);
        checks++;
        // ---- disconnect drops it
        fake.kick();
        await waitFor(p, `document.getElementById('stuck-recover').hidden`, 10000);
        checks++;
      }
      ok((p.offsite || []).length === 0, tag + ' no off-origin requests');
      results.push({tag, normal: normal.disc, stuck: stuck.disc});
      console.log('PASS p0311-stuck-session', tag);
    } finally { await p.dispose(); }
  }
  writeFileSync(join(out, 'result.json'), JSON.stringify({checks, results}, null, 2));
  console.log(`p0311-stuck-session: ${checks} checks, 0 failed → ${out}`);
} finally { if (hold) hold(); await B.close(); await fake.stop(); await web.stop(); }
