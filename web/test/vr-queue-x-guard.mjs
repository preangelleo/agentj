// vr-queue-x-guard (chairman 12-11 14:55 screenshot): after R-0104 reworded the queue panel's wait line, the per-row × and
// 「清空」 must still be there. Guard scene, the one the chairman sees on 0.31.9: this phone remote sent one request (the
// Agent works on it), then two more that wait in the queue. Real page, Noise and Chromium against fakehost.mjs; every input
// is synthetic and local.
//   node web/test/vr-queue-x-guard.mjs         checks + 390 px zh light/dark shots
//   VR_QX_OUT=<dir> overrides the shot folder (default reports/qa/vr-queue-x-guard-1211)
// When the two controls show (owner-queue.js paintOwnerQueue + relay.js showPage): the computer advertises `queuedrop1`
// (api.canQueueDrop) and the row is a queued page that is not the running turn and has no reply words yet. The source
// (this phone, another remote, the terminal) and the row count (1 is enough) do not matter. 「清空」 shows when ≥ 1 row has ×.
import assert from 'node:assert/strict';
import {mkdirSync, writeFileSync, readFileSync} from 'node:fs';
import {join} from 'node:path';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch, newPage, navigate, waitState, waitFor, evaluate, shoot, sleep, tap} from './browser.mjs';

const out = process.env.VR_QX_OUT || 'reports/qa/vr-queue-x-guard-1211';
mkdirSync(out, {recursive: true});
const web = await startWebServer({port: 0, relayCsp: 'ws://127.0.0.1:*'});
const fake = await startFakeHost(), browser = await launch();
const J = JSON.stringify, results = [], shots = [];
const zh = JSON.parse(readFileSync(new URL('../i18n/web.zh.json', import.meta.url), 'utf8'));
const RUNNING = '整理今天的会议记录', QUEUED = ['列出下周要办的三件事', '查一下周五的航班有没有改时间'];
// R-0104's line for a known running turn the page first saw queued rows for under a minute ago (no host waited_s yet)
const WAIT = zh['r0104.queue.busyLess'].replace('{label}', RUNNING);
const drops = () => fake.log.filter(m => m.t === 'queue_drop');
const stops = () => fake.log.filter(m => m.t === 'slash' && m.cmd === 'stop' || m.t === 'end_turn' || m.t === 'say_cancel');
const panel = p => evaluate(p, `(()=>{const d=document.getElementById('ownerQueueDialog'),c=document.getElementById('ownerQueueClear'),w=document.getElementById('ownerQueueWait');
  const vis=e=>!!e&&!e.hidden&&e.getClientRects().length>0&&getComputedStyle(e).visibility!=='hidden';
  return{open:d.open,rows:[...document.querySelectorAll('#ownerQueueList li')].map(li=>({src:li.querySelector('header span').textContent,text:li.querySelector('p').textContent,
    x:li.querySelector('[data-queue-drop]')?.dataset.queueDrop||null,xShown:vis(li.querySelector('[data-queue-drop]')),xLabel:li.querySelector('[data-queue-drop]')?.getAttribute('aria-label')||null})),
    clear:{shown:vis(c),text:c.textContent,disabled:c.disabled},wait:{shown:vis(w),text:w.textContent},count:document.querySelector('#ownerQueueBtn .queueCount')?.textContent}})()`);
async function click(p, selector){
  await waitFor(p, `(()=>{const e=document.querySelector(${J(selector)});if(!e)return false;const r=e.getBoundingClientRect(),hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);return r.width>0&&r.height>0&&!!hit&&e.contains(hit)})()`);
  const pt = await evaluate(p, `(()=>{const r=document.querySelector(${J(selector)}).getBoundingClientRect();return{x:r.x+r.width/2,y:r.y+r.height/2}})()`);
  await tap(p, pt.x, pt.y);
}
async function send(p, text){
  const before = fake.st.turns.length;
  await evaluate(p, `(()=>{const i=document.getElementById('input');i.value=${J(text)};i.dispatchEvent(new Event('input'));document.getElementById('send').click();return true})()`);
  await waitFor(p, `!document.getElementById('input').value`);
  for (let i = 0; i < 50 && fake.st.turns.length === before; i++) await sleep(100);
  assert.equal(fake.st.turns.length, before + 1, 'the computer took ' + text);
  return fake.st.turns[fake.st.turns.length - 1];
}
/** Host queue as the computer sees it: queued sends still held + pages still waiting. */
const hostQueue = () => ({held: [...fake.st.queued.values()].map(q => q.turn), waiting: fake.st.turns.filter(x => x.end === 'open' && !x.reply?.text && [...fake.st.queued.values()].some(q => q.turn === x.id)).map(x => x.id)});

async function scene(theme){
  fake.reset(); fake.log.length = 0;
  fake.st.prefs = {appearance: {language: 'zh', theme}}; fake.st.extraCaps = ['queuedrop1']; fake.st.queueDrop = true; fake.st.autoReply = false; fake.st.sayMode = 'delivered';
  const p = await newPage(browser, 390, 844, theme, {touch: true, allow: [web.url, fake.relay + '/']});
  try {
    await navigate(p, 'about:blank');
    await navigate(p, fake.newPairing(web.url + '?lang=zh')); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
    await evaluate(p, `(()=>{document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click();return true})()`);
    // this phone's request is delivered (the page's running turn) and the Agent works on it
    const running = await send(p, RUNNING);
    await fake.send({t: 'status', s: 'working', agent: 'claude', name: 'Agent J'});
    // two more from this phone wait behind it in the computer's queue
    fake.st.sayMode = 'queued';
    const q = [];
    for (const text of QUEUED) q.push((await send(p, text)).id);
    const dev = fake.st.turns.find(x => x.id === q[0]).src.dev;
    assert.ok(dev && q.every(id => fake.st.turns.find(x => x.id === id).src.dev === dev) && running.src.dev === dev, 'all three from this phone');
    assert.deepEqual(hostQueue().held, q, 'the computer holds both');
    await waitFor(p, `document.querySelector('#ownerQueueBtn:not([hidden]) .queueCount')?.textContent==='2'`);
    await click(p, '#ownerQueueBtn');
    await waitFor(p, `document.getElementById('ownerQueueDialog').open && document.querySelectorAll('#ownerQueueList li').length===2`);
    await waitFor(p, `document.querySelectorAll('#ownerQueueList [data-queue-drop]').length===2`);
    await sleep(400);
    let s = await panel(p);
    assert.equal(await evaluate(p, `document.documentElement.dataset.theme`), theme, 'the page uses the requested theme');
    // the guard: 2 rows from this phone, 2 ×, 1 「清空」, and R-0104's wait line
    assert.deepEqual(s.rows.map(r => r.text), QUEUED, theme + ' rows in order');
    assert.deepEqual(s.rows.map(r => r.src), [zh['p414.e.flag.app'], zh['p414.e.flag.app']], theme + ' both rows are this phone remote');
    assert.deepEqual(s.rows.map(r => r.x), q.map(String), theme + ' one × per queued row');
    assert.deepEqual(s.rows.map(r => r.xShown), [true, true], theme + ' both × visible');
    assert.deepEqual(s.rows.map(r => r.xLabel), [zh['p0319.drop'], zh['p0319.drop']]);
    assert.equal(await evaluate(p, `document.querySelectorAll('#ownerQueueDialog #ownerQueueClear').length`), 1, 'exactly one 「清空」');
    assert.deepEqual(s.clear, {shown: true, text: zh['p0319.clear'], disabled: false}, theme + ' 「清空」 shown and usable');
    assert.deepEqual(s.wait, {shown: true, text: WAIT}, theme + ' R-0104 wait line');
    assert.equal(s.rows.some(r => r.x === String(running.id)), false, 'the running turn is never offered');
    writeFileSync(join(out, `after-390-${theme}-zh.png`), await shoot(p)); shots.push(`after-390-${theme}-zh.png`);

    if (theme === 'light') {
      // × on the first row: one queue_drop for that page; the computer lets go of it, the other stays queued
      await click(p, `[data-queue-drop="${q[0]}"]`);
      await waitFor(p, `document.querySelectorAll('#ownerQueueDialog[open] #ownerQueueList li').length===1`);
      assert.deepEqual(drops(), [{t: 'queue_drop', turns: [q[0]]}]);
      assert.deepEqual(hostQueue().held, [q[1]], 'the computer no longer holds the removed one');
      s = await panel(p);
      assert.deepEqual(s.rows.map(r => r.x), [String(q[1])]);
      assert.equal(s.clear.shown, true, 'one row left: 「清空」 still shown');
      assert.equal(s.count, '1');
    }
    // 「清空」: one queue_drop {all}; the computer's queue is empty, the running turn keeps going, nothing is stopped
    await click(p, '#ownerQueueClear');
    await waitFor(p, `document.getElementById('ownerQueueBtn').hidden`);
    const sent = drops().at(-1);
    assert.equal(sent.all, true, theme + ' 「清空」 asks for all');
    assert.deepEqual(hostQueue(), {held: [], waiting: []}, theme + ' the computer queue is empty');
    for (const id of q) assert.deepEqual([fake.st.turns.find(x => x.id === id).end, fake.st.turns.find(x => x.id === id).card?.dropped], ['stopped', true], theme + ' page ' + id + ' dropped');
    assert.equal(fake.st.turns.find(x => x.id === running.id).end, 'open', theme + ' the running turn is untouched');
    assert.deepEqual(stops(), [], theme + ' 「清空」 never stops or cancels');
    assert.equal(await evaluate(p, `document.getElementById('ownerQueueDialog').open`), false, theme + ' empty queue closes the panel');
    results.push({theme, queued: q, drops: drops()});
  } finally { await p.dispose(); }
}

try {
  for (const theme of ['light', 'dark']) await scene(theme);
  writeFileSync(join(out, 'result.json'), J({ok: true, results, shots}, null, 2) + '\n');
  console.log(`vr-queue-x-guard: PASS (${results.length} cases, ${shots.length} shots)`);
} finally {
  await browser.close(); await fake.stop(); await web.stop();
}
