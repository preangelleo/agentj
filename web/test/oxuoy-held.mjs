#!/usr/bin/env node
// st_oxUoy (paid ticket, Jarvis 12-12): this phone's messages queued behind a running task say where they wait and why
// (`say_state {s: "held", stage, why}` → one line under each row of the queue panel), and they stay visible after Stop until
// the host says delivered / cancelled. Real page + Noise + Chromium against fakehost.mjs (own headless browser, never :9222);
// every input is synthetic and local.
//   node web/test/oxuoy-held.mjs                        checks + after-*.png
//   OXUOY_BEFORE=<public/ of the base tree> node …/oxuoy-held.mjs  before-*.png (the held is ignored there: no line)
//   OXUOY_BEFORE=… OXUOY_STRICT=1 node …/oxuoy-held.mjs             the base tree against the new checks (red)
//   OXUOY_OUT=<dir> overrides the shot folder (default reports/qa/oxuoy-held)
// zh / en × light / dark × 390 / 1440: held line · after Stop (both rows kept, line kept) · the stage moves to 正在送达 ·
// delivered → the rows leave. Plus an old host (no held) per language: the row is exactly as before.
import assert from 'node:assert/strict';
import {mkdirSync, writeFileSync, readFileSync} from 'node:fs';
import {join} from 'node:path';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch, newPage, navigate, waitState, waitFor, evaluate, shoot, sleep, tap} from './browser.mjs';

const BEFORE = process.env.OXUOY_BEFORE || '', TAG = BEFORE ? 'before' : 'after';
// OXUOY_STRICT=1 with OXUOY_BEFORE: hold the base tree to the new expectations (the red run of this test)
const LAX = BEFORE && process.env.OXUOY_STRICT !== '1';
const out = join(process.env.OXUOY_OUT || 'reports/qa/oxuoy-held', TAG + (BEFORE && !LAX ? '-strict' : ''));
mkdirSync(out, {recursive: true});
const web = await startWebServer(BEFORE ? {publicDir: BEFORE, relayCsp: 'ws://127.0.0.1:*'} : {port: 0, relayCsp: 'ws://127.0.0.1:*'});
const fake = await startFakeHost(), browser = await launch();
const dict = l => JSON.parse(readFileSync(new URL(`../i18n/web.${l}.json`, import.meta.url), 'utf8'));
const D = {zh: dict('zh'), en: dict('en')};
const J = JSON.stringify, results = [];
const WORDS = {
  zh: {running: '整理今天的会议记录', first: '顺便把下周的日程也排一下', second: '再查一下周五的航班有没有改时间',
    held1: '排队中 · 等当前任务结束 · 这版 Codex 不支持插话', held2: '排队中 · 等当前任务结束 · 前面还有你的消息在排',
    moving: '正在送达 · 这版 Codex 不支持插话', notPlain: '正在转写 · 语音还在转写，或是命令，暂时不能插话'},
  en: {running: 'Tidy up the notes from today', first: 'Also plan next week\'s calendar', second: 'And check whether the Friday flight changed',
    held1: 'Queued · waiting for the current task to finish · this Codex version can\'t take messages mid-task',
    held2: 'Queued · waiting for the current task to finish · your earlier messages are still ahead of it',
    moving: 'Delivering · this Codex version can\'t take messages mid-task',
    notPlain: 'Transcribing · a voice note still being transcribed, or a command, can\'t be added yet'},
};
const owner = text => ({k: 'phone', source_kind: 'phone', source_role: 'owner', text});
async function click(p, selector){
  await waitFor(p, `(()=>{const e=document.querySelector(${J(selector)});if(!e)return false;const r=e.getBoundingClientRect(),hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);return r.width>0&&r.height>0&&!!hit&&e.contains(hit)})()`);
  const pt = await evaluate(p, `(()=>{const r=document.querySelector(${J(selector)}).getBoundingClientRect();return{x:r.x+r.width/2,y:r.y+r.height/2}})()`);
  if (p.uiTouch) await tap(p, pt.x, pt.y);
  else for (const type of ['mousePressed', 'mouseReleased']) await p.send('Input.dispatchMouseEvent', {type, button: 'left', clickCount: 1, x: pt.x, y: pt.y});
}
async function open(p, n){
  await waitFor(p, `document.querySelector('#ownerQueueBtn:not([hidden]) .queueCount')?.textContent===${J(String(n))}`);
  if (!await evaluate(p, `document.querySelector('#ownerQueueDialog').open`)) await click(p, '#ownerQueueBtn');
  await waitFor(p, `document.querySelector('#ownerQueueDialog').open && document.querySelectorAll('#ownerQueueList li').length===${n}`);
}
const rows = p => evaluate(p, `Array.from(document.querySelectorAll('#ownerQueueDialog[open] #ownerQueueList li'),li=>{const h=li.querySelector('.queueHeld');
  return {text:li.querySelector('p').textContent,held:h?h.textContent:null,markup:h?h.children.length:0,tags:[...li.children].map(c=>c.tagName),
    fg:h?getComputedStyle(h).color:null,bg:getComputedStyle(document.getElementById('ownerQueueDialog')).backgroundColor,
    fit:h?(()=>{const r=h.getBoundingClientRect(),d=document.getElementById('ownerQueueDialog').getBoundingClientRect();return r.left>=d.left&&r.right<=d.right&&h.scrollWidth<=h.clientWidth+1})():true}})`);
async function shot(p, name){ await sleep(350); writeFileSync(join(out, name + '.png'), await shoot(p)); }
// WCAG relative luminance contrast of two computed rgb() colours
const lum = c => { const [r, g, b] = c.match(/[\d.]+/g).slice(0, 3).map(Number).map(v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
const contrast = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((m, n) => n - m); return (x + 0.05) / (y + 0.05); };

async function start(lang, theme, width){
  fake.reset(); fake.log.length = 0;
  fake.st.prefs = {appearance: {language: lang, theme}}; fake.st.autoReply = false;
  const p = await newPage(browser, width, width === 390 ? 844 : 900, theme, {touch: width === 390, allow: [web.url, fake.relay + '/']});
  p.uiTouch = width === 390;
  await navigate(p, 'about:blank');
  await navigate(p, fake.newPairing(web.url + '?lang=' + lang)); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
  await evaluate(p, `(()=>{document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click();return true})()`);
  const W = WORDS[lang];
  const running = (await fake.addTurn(owner(W.running), '', 'open')).id;        // the task the Agent is on
  await fake.send({t: 'status', s: 'working', agent: 'codex', name: 'Agent J'});
  await waitFor(p, `document.body.dataset.status==='working'`);
  fake.st.sayMode = 'queued';
  for (const text of [W.first, W.second]) {
    const n = fake.st.queued.size;
    await evaluate(p, `(()=>{const i=document.getElementById('input');i.value=${J(text)};i.dispatchEvent(new Event('input'));document.getElementById('send').click();return true})()`);
    for (let i = 0; i < 80 && fake.st.queued.size === n; i++) await sleep(50);
    const why = await evaluate(p, `({input:document.getElementById('input').value,sending:document.body.dataset.sending||'',toast:(document.querySelector('.toast,#toast')||{}).textContent||''})`);
    assert.equal(fake.st.queued.size, n + 1, 'queued on the host: ' + text + ' ' + J(why));
    await waitFor(p, `!document.getElementById('input').value`); await sleep(900);
  }
  await sleep(900);                                                             // past the page's 700 ms quiet time
  return {p, W, running, sids: [...fake.st.queued.keys()]};
}
async function C(name, fn){
  try { const d = await fn(); results.push({name, ok: true, d}); console.log('  ✓ ' + name); }
  catch (e) { results.push({name, ok: false, err: String(e && e.stack || e)}); console.log('  ✗ ' + name + ': ' + (e && e.stack || e)); }
}

try {
  for (const lang of ['zh', 'en']) for (const theme of ['light', 'dark']) for (const width of [390, 1440]) {
    const tag = `${lang}-${theme}-${width}`;
    await C(`held + stop ${tag}`, async () => {
      const {p, W, running, sids} = await start(lang, theme, width);
      try {
        await fake.send({t: 'say_state', sid: sids[0], s: 'held', stage: 'waiting_turn_end', why: 'unsupported'});
        await fake.send({t: 'say_state', sid: sids[1], s: 'held', stage: 'waiting_turn_end', why: 'behind_queue'});
        await open(p, 2);
        await sleep(200);
        let r = await rows(p);
        assert.deepEqual(r.map(x => x.text), [W.first, W.second]);
        if (LAX) assert.deepEqual(r.map(x => x.held), [null, null], 'base tree ignores held');
        else {
          assert.deepEqual(r.map(x => x.held), [W.held1, W.held2]);
          for (const x of r) {
            assert.equal(x.markup, 0, 'text only');
            assert.deepEqual(x.tags, ['HEADER', 'P', 'P']);
            assert.ok(x.fit, 'the line wraps inside the panel');
            assert.ok(contrast(x.fg, x.bg) >= 4.5, `contrast ${contrast(x.fg, x.bg).toFixed(2)} ≥ 4.5`);
          }
        }
        await shot(p, `${tag}-1-held`);
        // a voice note still being transcribed (or a command) — the host's not_plain; then back to the earlier reason
        await fake.send({t: 'say_state', sid: sids[1], s: 'held', stage: 'transcribing', why: 'not_plain'});
        await sleep(300);
        if (!LAX) assert.equal((await rows(p))[1].held, W.notPlain);
        await shot(p, `${tag}-1b-not-plain`);
        await fake.send({t: 'say_state', sid: sids[1], s: 'held', stage: 'waiting_turn_end', why: 'behind_queue'});
        await sleep(300);
        // Stop the running task from the panel (「关闭上一条任务」): the host stops it, the Agent goes idle — both queued
        // messages stay on the host's queue (st_oxUoy) and on this phone until delivered / cancelled
        await click(p, '#ownerQueueStop');
        await waitFor(p, `!document.querySelector('#ownerQueueDialog').open`);
        for (let i = 0; i < 60 && !fake.log.some(m => m.t === 'slash' && m.cmd === 'stop' || m.t === 'end_turn'); i++) await sleep(50);
        assert.ok(fake.log.some(m => m.t === 'slash' && m.cmd === 'stop' || m.t === 'end_turn'), 'Stop reached the host');
        await fake.updateTurn(running, {reply: {text: L(lang, '已停下。', 'Stopped.')}, end: 'stopped'});
        await fake.send({t: 'status', s: 'idle', agent: 'codex', name: 'Agent J'});
        await waitFor(p, `document.body.dataset.status==='idle'`);
        await sleep(1200);
        await open(p, 2);
        r = await rows(p);
        assert.deepEqual(r.map(x => x.text), [W.first, W.second], 'both queued messages still shown after Stop');
        if (!LAX) assert.deepEqual(r.map(x => x.held), [W.held1, W.held2], 'their reasons too');
        await shot(p, `${tag}-2-after-stop`);
        // the host starts handing the first one over: the line follows the new stage, the message is still listed
        await fake.send({t: 'say_state', sid: sids[0], s: 'held', stage: 'delivering', why: 'unsupported'});
        await sleep(300);
        r = await rows(p);
        assert.equal(r.length, 2);
        if (!LAX) assert.equal(r[0].held, W.moving);
        await shot(p, `${tag}-3-delivering`);
        // delivered → the rows leave (and the panel with them)
        await fake.deliverQueued(false);
        await waitFor(p, `document.getElementById('ownerQueueBtn').hidden`, 6000);
        await shot(p, `${tag}-4-delivered`);
        assert.ok(p.problems.length === 0, p.problems.join('\n'));
        return {held: r.map(x => x.held)};
      } finally { await p.dispose(); }
    });
  }
  for (const lang of ['zh', 'en']) {
    const tag = `${lang}-light-390-old-host`;
    await C(`old host, no held ${tag}`, async () => {
      const {p, W} = await start(lang, 'light', 390);
      try {
        await open(p, 2);
        const r = await rows(p);
        assert.deepEqual(r.map(x => x.text), [W.first, W.second]);
        assert.deepEqual(r.map(x => x.held), [null, null], 'no held: no line');
        assert.deepEqual(r.map(x => x.tags), [['HEADER', 'P'], ['HEADER', 'P']], 'the row is exactly as before');
        // a held with nothing the page knows (a newer host's code) changes nothing either
        await fake.send({t: 'say_state', sid: [...fake.st.queued.keys()][0], s: 'held', stage: 'some_new_stage', why: 'some_new_why'});
        await sleep(300);
        assert.deepEqual((await rows(p)).map(x => x.held), [null, null]);
        await shot(p, `${tag}`);
        assert.ok(p.problems.length === 0, p.problems.join('\n'));
        return {};
      } finally { await p.dispose(); }
    });
  }
} finally {
  await browser.close(); await fake.stop(); await web.stop();
}
function L(lang, zh, en){ return lang === 'en' ? en : zh; }
writeFileSync(join(out, 'result.json'), JSON.stringify({tag: TAG, results}, null, 2));
const bad = results.filter(r => !r.ok);
console.log(`${results.length - bad.length}/${results.length} passed → ${out}`);
process.exit(bad.length ? 1 : 0);
