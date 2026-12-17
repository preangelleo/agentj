// vr-input-stuck-1216 (chairman 12-16 21:43, M1 Safari): a sent message — plain, with a reply quote, with an attachment —
// stayed in the field / quote bar / tray although the computer took it and the Agent answered. The computer's event loop
// was stalled 15–25 s, so its say_res came after the page's 30 s wait; the page called that a failure and kept the draft.
// Real product page in Chromium against fakehost.mjs; every input is synthetic and local.
//   node web/test/vr-input-stuck-1216.mjs                       checks the page in this tree
//   VRIS_PUBLIC=<public/ of another tree> node …/vr-input-stuck-1216.mjs   the same checks against that tree (before = red)
// The stalled computer: the say arrives and is taken, its say_res comes late (sayDelay > the page's wait); a re-send under
// the same sid is answered `dup`, exactly as serve.py (sends.used / receipts). The page's 30 s wait is shortened to 1.5 s
// in the page (setTimeout shim) so a case takes seconds.
import assert from 'node:assert/strict';
import {mkdtempSync, writeFileSync, rmSync} from 'node:fs';
import {join} from 'node:path';
import {tmpdir} from 'node:os';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch, newPage, navigate, waitState, waitFor, evaluate, sleep} from './browser.mjs';

const PUB = process.env.VRIS_PUBLIC || '';
const web = await startWebServer(PUB ? {publicDir: PUB, relayCsp: 'ws://127.0.0.1:*'} : {port: 0, relayCsp: 'ws://127.0.0.1:*'});
const fake = await startFakeHost(), browser = await launch();
const dir = mkdtempSync(join(tmpdir(), 'vris-'));
const FILE = join(dir, 'notes.txt');
writeFileSync(FILE, 'synthetic attachment for vr-input-stuck-1216\n');
const J = JSON.stringify, fails = [], passes = [];

const composer = p => evaluate(p, `(()=>({text:document.getElementById('input').value,
  quote:!document.getElementById('qbar').hidden,
  chips:document.querySelectorAll('#tray .chip').length,
  outbox:document.querySelectorAll('#outbox > *').length,
  toast:document.getElementById('toast').textContent}))()`);

async function start(){
  fake.reset(); fake.log.length = 0;
  fake.st.prefs = {appearance: {language: 'zh', theme: 'light'}}; fake.st.autoReply = false;
  const p = await newPage(browser, 390, 844, 'light', {touch: true, allow: [web.url, fake.relay + '/']});
  await p.send('DOM.enable');
  await navigate(p, 'about:blank');
  await navigate(p, fake.newPairing(web.url + '?lang=zh')); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
  await evaluate(p, `(()=>{document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click();return true})()`);
  const prior = await fake.addTurn({k: 'phone', text: '品牌样式定了吗'}, '董事长，v2.2 出来了，请您审：样式、配色、片头都按这一版。', 'done');
  await waitFor(p, `document.getElementById('words')?.textContent.includes('v2.2')`, 10000);
  // the page's 30 s say_res wait → 1.5 s (test only); every other timer untouched
  await evaluate(p, `(()=>{const st=window.setTimeout;window.setTimeout=(f,d,...a)=>st(f,d===30000?1500:d,...a);return true})()`);
  return {p, prior};
}
async function type(p, text){
  await evaluate(p, `(()=>{const i=document.getElementById('input');i.value=${J(text)};i.dispatchEvent(new Event('input',{bubbles:true}));return true})()`);
}
async function quote(p){
  await evaluate(p, `(()=>{document.getElementById('replyBtn').click();return true})()`);
  await waitFor(p, `!document.getElementById('qbar').hidden`, 5000);
}
async function attach(p){
  const {root} = await p.send('DOM.getDocument', {depth: -1});
  const {nodeId} = await p.send('DOM.querySelector', {nodeId: root.nodeId, selector: '#fDoc'});
  await p.send('DOM.setFileInputFiles', {nodeId, files: [FILE]});
  await waitFor(p, `document.querySelectorAll('#tray .chip[data-st="ready"]').length===1`, 15000);
}
async function send(p){
  await waitFor(p, `!document.getElementById('send').disabled`, 5000);
  await evaluate(p, `(()=>{document.getElementById('send').click();return true})()`);
}
async function check(name, fn){
  try { await fn(); passes.push(name); console.log('ok   ' + name); }
  catch (e) { fails.push(name + ': ' + e.message.split('\n')[0]); console.log('FAIL ' + name + '\n     ' + e.message.split('\n').slice(0, 4).join('\n     ')); }
}

const KINDS = {
  plain: {text: '都用这个规范，优先用小刀刀调用 Astra 来做每天的日更', quote: false, file: false},
  quote: {text: '完美，品牌样式就定稿了，长短视频都用这个规范', quote: true, file: false},
  file: {text: '附件是今天的笔记', quote: false, file: true},
};

try {
  for (const [kind, K] of Object.entries(KINDS)) {
    // 1) a healthy computer: say_res at once → everything clears (control; green before and after)
    await check(`${kind}: prompt say_res clears field, quote and tray`, async () => {
      const {p, prior} = await start();
      try {
        await type(p, K.text); if (K.quote) await quote(p); if (K.file) await attach(p);
        await send(p);
        await waitFor(p, `document.getElementById('input').value===''`, 5000).catch(() => {});
        const c = await composer(p);
        assert.equal(c.text, '', 'field empty'); assert.equal(c.quote, false, 'quote bar gone'); assert.equal(c.chips, 0, 'tray empty');
        assert.equal(fake.st.says.length, 1);
        if (K.quote) assert.equal(fake.st.says[0].reply_to, prior.id);
        if (K.file) assert.equal((fake.st.says[0].att || []).length, 1);
      } finally { await p.dispose(); }
    });
    // 2) the chairman's case: the computer takes it but answers after the page's wait → must still clear, ONE turn
    await check(`${kind}: late say_res (stalled computer) clears field, quote and tray; one turn, same sid`, async () => {
      const {p, prior} = await start();
      try {
        fake.st.sayDelay = 4000;                                     // > the page's (shortened) 1.5 s wait
        await type(p, K.text); if (K.quote) await quote(p); if (K.file) await attach(p);
        const turns0 = fake.st.turns.length;
        await send(p);
        const t0 = Date.now(); while (fake.st.says.length < 1 && Date.now() - t0 < 5000) await sleep(20);
        // every re-send of that sid is answered `dup` (serve.py: sends.used / receipts); fakehost's sayWhy is one-shot, re-armed
        let arm = true; const armer = (async () => { while (arm) { if (!fake.st.sayWhy) fake.st.sayWhy = 'dup'; await sleep(10); } })();
        // the stalled computer answers the first say at 4 s; frames are handled in order, so the same-sid retry is answered
        // after it, and the outbox's 5 s backoff may send it once more — wait for the outbox to empty (≤ 20 s)
        await sleep(2500);
        await waitFor(p, `document.querySelectorAll('#outbox > *').length===0`, 20000).catch(() => {});
        arm = false; await armer;
        const c = await composer(p);
        assert.equal(c.text, '', `field still holds the sent words: ${J(c.text)} (toast ${J(c.toast)})`);
        assert.equal(c.quote, false, 'quote bar still shown');
        assert.equal(c.chips, 0, 'tray still holds the attachment');
        assert.equal(c.outbox, 0, 'nothing left waiting in the outbox');
        assert.equal(fake.st.turns.length - turns0, 1, 'the Agent got it once');
        const sids = new Set(fake.st.says.map(s => s.sid));
        assert.equal(sids.size, 1, 'every send carried the sid chosen at send time');
        if (K.quote) assert.equal(fake.st.says[0].reply_to, prior.id);
        if (K.file) assert.equal((fake.st.says[0].att || []).length, 1);
      } finally { await p.dispose(); }
    });
    // 3) a real refusal keeps the draft (the old protection)
    await check(`${kind}: refused say keeps words, quote and attachment`, async () => {
      const {p} = await start();
      try {
        fake.st.sayWhy = 'too_many';
        await type(p, K.text); if (K.quote) await quote(p); if (K.file) await attach(p);
        await send(p);
        await waitFor(p, `document.getElementById('toast').textContent.length>0`, 5000).catch(() => {});
        await sleep(600);
        const c = await composer(p);
        assert.equal(c.text, K.text, 'words kept'); assert.equal(c.quote, K.quote, 'quote kept'); assert.equal(c.chips, K.file ? 1 : 0, 'attachment kept');
        assert.equal(c.outbox, 0, 'a refusal never queues');
      } finally { await p.dispose(); }
    });
  }
} finally {
  await browser.close(); await fake.stop(); await web.stop(); rmSync(dir, {recursive: true, force: true});
}
console.log(fails.length ? `vr-input-stuck-1216: FAIL ${fails.length}/${fails.length + passes.length}\n- ` + fails.join('\n- ')
  : `vr-input-stuck-1216: PASS (${passes.length} cases)`);
process.exit(fails.length ? 1 : 0);
