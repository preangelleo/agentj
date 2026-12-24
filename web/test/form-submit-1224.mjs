// vr-cloud-form-submit-1224 (PROTOCOL §29.4): forms and choosers submitted from a reply, on the real page in Chromium against
// the encrypted fake host. The host half (restart, two devices, the four text channels) is host/tests/test_form_submit_1224.py.
//   node test/form-submit-1224.mjs [part …]     parts: still offline checks cut tap5 two shots, and the four pairs of versions:
//   newpage-newhost newpage-oldhost oldpage-newhost oldpage-oldhost
// Env: PUBLIC (serve this public/ folder: the pages before this change make every part red) · CHROMIUM · ROUNDS (20) · PICK (still, offline: choosers only) · OUT (screenshots; none without it)
// The old page is the public/ folder of the commit this change started from, read from git; without that commit its parts fail.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitState, waitFor, evaluate, sleep, key } from './browser.mjs';

const ROUNDS = Number(process.env.ROUNDS || 20), OUT = process.env.OUT;
const only = process.argv.slice(2);
const BEFORE = '70dfb6f8b23ae4d6cc2dbd21c155199e8af8c072';
let oldDir = null;
function oldPublic() {
  if (oldDir) return join(oldDir, 'web/public');
  const dir = mkdtempSync(join(tmpdir(), 'aj-old-')), root = execFileSync('git', ['rev-parse', '--show-toplevel'], { cwd: new URL('.', import.meta.url), encoding: 'utf8' }).trim();
  oldDir = dir;
  execFileSync('tar', ['-x', '-C', dir], { input: execFileSync('git', ['archive', BEFORE, 'web/public'], { cwd: root, maxBuffer: 1 << 30 }) });
  return join(dir, 'web/public');
}
const V = JSON.parse(readFileSync(new URL('../../protocol/vectors/reply-cards.json', import.meta.url), 'utf8'));
const TRIP = {
  zh: { ask: '下周二去苏州，帮我填出差申请', reply: '我知道的先填好了，剩下的你补上就行。', submit: '提交', done: '已提交', saved: '已保存，联网后自动送出',
    card: { component: 'form', title: '出差申请', fields: [
      { id: 'city', label: '目的地', type: 'text', value: '苏州' }, { id: 'budget', label: '预算', type: 'number', unit: '元', min: 0, max: 50000 },
      { id: 'go', label: '出发日期', type: 'date' }, { id: 'back', label: '返回日期', type: 'date' },
      { id: 'ride', label: '交通', type: 'select', options: ['高铁', '飞机', '自驾'] }, { id: 'why', label: '事由', type: 'longtext' }] },
    fill: { budget: '3200', go: '2026-12-29', back: '2026-12-31', ride: '高铁', why: '拜访两家新供应商，看打样' },
    words: '出差申请：目的地 苏州；预算 3200 元；出发日期 2026-12-29；返回日期 2026-12-31；交通 高铁；事由 拜访两家新供应商，看打样' },
  en: { ask: "I'm going to Suzhou next Tuesday. Fill in the trip request", reply: 'I filled in what I know. Please add the rest.', submit: 'Submit', done: 'Submitted', saved: 'Saved. Will send when you are back online',
    card: { component: 'form', title: 'Trip request', fields: [
      { id: 'city', label: 'Destination', type: 'text', value: 'Suzhou' }, { id: 'budget', label: 'Budget', type: 'number', unit: 'yuan', min: 0, max: 50000 },
      { id: 'go', label: 'Leaving', type: 'date' }, { id: 'back', label: 'Returning', type: 'date' },
      { id: 'ride', label: 'Travel by', type: 'select', options: ['Train', 'Flight', 'Car'] }, { id: 'why', label: 'Purpose', type: 'longtext' }] },
    fill: { budget: '3200', go: '2026-12-29', back: '2026-12-31', ride: 'Train', why: 'Visit two new suppliers and check samples' },
    words: 'Trip request: Destination Suzhou; Budget 3200 yuan; Leaving 2026-12-29; Returning 2026-12-31; Travel by Train; Purpose Visit two new suppliers and check samples' },
};
const OLD_DRAFT = '〔来自回复卡片〕 出差申请\n目的地: 苏州\n出发日期: 2026-12-29\n交通: 飞机';          // what that page has always put into the message box
const PICK = { component: 'choose', title: '纸箱报价', questions: [{ label: '选哪家', type: 'single', options: ['云杉纸品', '北岸包装', '澄光印务'] }] };
const TALL = { ...PICK, questions: [1, 2, 3, 4, 5].map((i) => ({ ...PICK.questions[0], label: '第' + i + '项' })) };      // longer than the screen
const fence = (v) => '```agentj\n' + (typeof v === 'string' ? v : JSON.stringify(v)) + '\n```';

/** One fake host + one web server: rounds do not share them, so parts can run side by side. */
async function world({ publicDir = process.env.PUBLIC, caps = ['cardform1', 'ss1'], lang = 'zh', theme = 'light' } = {}) {
  const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*', ...(publicDir ? { publicDir } : {}) }), fake = await startFakeHost();
  const w = { web, fake, lang, theme, pages: [], delivered: [] };
  fake.st.caps = caps; fake.st.autoReply = false;
  fake.st.prefs = { appearance: { language: lang, theme }, voice: { speak_replies: false, wake_enabled: false } };
  // the host's rule for `say.card` (serve._admit_card + reply_cards.take): the first message fills the card in, the page says so
  fake.st.onApp = async (c, m, send) => {
    if (m.t !== 'say' || !m.card || !caps.includes('cardform1')) return false;
    const page = fake.st.turns.find((t) => t.id === m.card.turn), cards = page.cards || [];
    const had = cards.find((x) => x.title === m.card.title && x.n === m.card.n);
    if (had && had.sid !== m.sid) { w.refused = (w.refused || 0) + 1; await send({ t: 'say_res', sid: m.sid, ok: false, why: 'card_answered' }); return true; }
    if (!had) {
      w.delivered.push(m.text);
      const zh = lang === 'zh', body = m.text.slice(m.card.title.length + (zh ? 1 : 2));
      const labels = [...(TRIP[lang].card.fields), ...PICK.questions, ...TALL.questions].map((f) => f.label);
      const rows = body.split(zh ? '；' : '; ').map((s) => { const l = labels.find((x) => s.startsWith(x + ' ')); return [l, s.slice(l.length + 1)]; });
      page.cards = [...cards, { title: m.card.title, n: m.card.n, at: Date.now(), rows, sid: m.sid, dev: 'phone' }];
      if (!w.quiet) await fake.updateTurn(page.id, {});
    }
    return false;
  };
  w.open = async (width = 390, height = 900) => {
    const p = await newPage(B, width, height, theme, { touch: width < 700, allow: [web.url, fake.relay + '/'] });
    w.pages.push(p);
    await navigate(p, fake.newPairing(web.url + '?lang=' + lang)); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
    await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
    await evaluate(p, `(()=>{for(const id of ['confirm-no','a2hs-ok','phone-env-dismiss']){const e=document.getElementById(id);if(e&&e.getBoundingClientRect().height)e.click();}})()`);
    return p;
  };
  w.talk = (card, reply = TRIP[lang].reply) => fake.addTurn({ k: 'phone', dev: 'x', text: TRIP[lang].ask }, reply + '\n\n' + [].concat(card).map(fence).join('\n\n'));
  w.stop = async () => {
    if (process.env.DEBUG) for (const p of w.pages) console.log('page:', await evaluate(p, `JSON.stringify([document.getElementById('words').innerText,document.getElementById('pgLatest').textContent,window.__ajState,document.querySelector('${BOX} .rc-choose-status')?.textContent,document.getElementById('toast')?.textContent,[...document.querySelectorAll('${BOX} .fin')].map(x=>x.value.slice(0,30))])`).catch(String), 'got', JSON.stringify(w.delivered), 'says', w.fake.st.says.length, p.problems);
    for (const p of w.pages) await p.dispose(); await fake.stop(); await web.stop(); };
  return w;
}
const BOX = '#words .reply-component';
const text = (p) => evaluate(p, `document.querySelector('${BOX}')?.innerText || ''`);
const status = (p) => evaluate(p, `document.querySelector('${BOX} .rc-choose-status')?.textContent || ''`);
/** The newest page, with its card ready to be filled in. */
async function boxed(p) {
  for (let i = 0; i < 60; i++) {
    if (await evaluate(p, `(()=>{const b=document.querySelector('${BOX}'),[a,n]=document.getElementById('pgLatest')?.textContent.match(/\\d+/g)||[];return !!b&&a===n&&!!b.querySelector('.rc-submit')&&!b.querySelector('.rc-submit').hidden&&!!b.querySelector('input:not(:disabled)');})()`)) return;
    await evaluate(p, `(()=>{const c=document.getElementById('pgLatest');c.click();c.dispatchEvent(new MouseEvent('dblclick',{bubbles:true}));document.getElementById('pgNext')?.click();})()`); await sleep(120);
  }
  throw new Error('no open card on the newest page: ' + await evaluate(p, `document.getElementById('words').innerText.slice(0,300)+' | '+document.querySelector('${BOX} .rc-choose-status')?.textContent`));
}
/** A real press on the control (trusted events). */
async function press(p, expr, { button = 'left', hold = 0, times = 1 } = {}) {
  let r = null, was;                                     // a field that just got the keyboard may still be scrolling into view
  do { was = r; r = await evaluate(p, `(()=>{const n=${expr};if(!n)return null;n.scrollIntoView({block:'center'});const b=n.getBoundingClientRect();return {x:b.x+b.width/2,y:b.y+b.height/2};})()`); assert.ok(r, 'on the page: ' + expr); await sleep(60); } while (r.y !== was?.y);
  const at = { x: r.x, y: r.y, button };
  for (let i = 1; i <= times; i++) {
    const down = p.send('Input.dispatchMouseEvent', { type: 'mousePressed', ...at, clickCount: i });
    if (hold) { await down; await sleep(hold); }
    const up = p.send('Input.dispatchMouseEvent', { type: 'mouseReleased', ...at, clickCount: i });
    if (times === 1) { await down; await up; }
  }
  await sleep(60);
}
const VIEW = `document.querySelector('main').getBoundingClientRect()`, WAITS = [0, 100, 200, 500, 2500];
/** Where a finger would go now, and a tap there later, wherever the control is by then. */
async function aim(p, expr, block = 'center') {
  const at = await evaluate(p, `(()=>{const n=${expr},m=document.querySelector('main');if('${block}'==='max')m.scrollTop=m.scrollHeight;else n.scrollIntoView({block:'${block}'});const b=n.getBoundingClientRect();return {x:b.x+b.width/2,y:b.y+b.height/2};})()`);
  await sleep(120); return at;
}
async function tapAt(p, { x, y }) { for (const type of ['mousePressed', 'mouseReleased']) await p.send('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: 1 }); await sleep(60); }
const field = (id) => `document.querySelector('${BOX} [data-q="${id}"] .fin')`;
const option = (words) => `[...document.querySelectorAll('${BOX} .rc-option')].find(x=>x.textContent===${JSON.stringify(words)})`;
const SUBMIT = `document.querySelector('${BOX} .rc-submit')`;
async function type(p, id, words) { await evaluate(p, `${field(id)}.select()`); await evaluate(p, `${field(id)}.focus()`); await p.send('Input.insertText', { text: words }); }
async function fill(p, lang, but = {}) {
  const f = { ...TRIP[lang].fill, ...but };
  for (const [id, v] of Object.entries(f)) {
    if (v === undefined) continue;
    if (id === 'ride') await press(p, option(v));
    else if (id === 'go' || id === 'back') await evaluate(p, `(()=>{const i=${field(id)};i.value=${JSON.stringify(v)};i.dispatchEvent(new Event('input',{bubbles:true}));})()`);   // the date is picked in the system's own sheet
    else await type(p, id, v);
  }
}
const net = async (p, off) => { await p.send('Network.emulateNetworkConditions', { offline: off, latency: 0, downloadThroughput: -1, uploadThroughput: -1 }); };
const backTo = async (p) => { for (let i = 0; i < 60 &&!await evaluate(p, `!!document.querySelector('${BOX}')`); i++) { await evaluate(p, `document.getElementById('pgPrev').click()`); await sleep(120); } };
async function shot(p, name) {
  if (!OUT) return;
  mkdirSync(OUT, { recursive: true });
  const { data } = await p.send('Page.captureScreenshot', { format: 'webp', quality: 82 });
  writeFileSync(join(OUT, name + '.webp'), Buffer.from(data, 'base64'));
}
const noCode = (s, what) => assert.doesNotMatch(s, /"component"|```|[{}]/, what);
async function until(fn, what, ms = 15000) { for (let t = 0; t < ms; t += 50) { if (await fn()) return; await sleep(50); } throw new Error('timeout: ' + what); }

const parts = {
  /** Submitted from the card, seen the same after paging, a reload and on another phone; never a second time. */
  async 'newpage-newhost'() {
    for (const lang of ['zh', 'en']) {
      const T = TRIP[lang], w = await world({ lang });
      try {
        const p = await w.open(), turn = await w.talk(T.card);
        await boxed(p); await fill(p, lang);
        assert.equal(await evaluate(p, `document.getElementById('input').value`), '', 'the message box is not used');
        await press(p, SUBMIT);
        await until(() => w.delivered.length === 1, 'sent');
        assert.equal(w.delivered[0], T.words);
        const say = w.fake.st.says.at(-1);
        assert.deepEqual([say.card.turn, say.card.title, say.card.n, say.card.answers.budget], [turn.id, T.card.title, 0, 3200]);
        assert.equal(say.reply_to, undefined);
        const check = async (q, what) => {
          await backTo(q); await waitFor(q, `document.querySelector('${BOX} .rc-choose-status').textContent===${JSON.stringify(T.done)}`);
          const seen = await text(q);
          for (const x of ['3200', '2026-12-29', T.fill.ride, T.fill.why]) assert.ok(seen.includes(x), what + ': ' + x);
          assert.equal(await evaluate(q, `[...document.querySelectorAll('${BOX} :is(button,input,textarea)')].some(x=>x.getBoundingClientRect().height>0)`), false, what + ': nothing left to press');
        };
        await check(p, 'paged back');
        await p.send('Page.reload'); await waitState(p, 'ready'); await check(p, 'reloaded');
        const q = await w.open(1024, 1100); await check(q, 'another phone');
        await w.fake.updateTurn(turn.id, { cards: [] });                        // withdrawn on the host: open again
        await waitFor(p, `document.querySelector('${BOX} .rc-submit')?.getBoundingClientRect().height>0`);
        await press(p, SUBMIT, { hold: 750 });
        const held = await evaluate(p, `document.getElementById('input').value`);
        assert.ok(held.includes(T.words), 'held: in the message box: ' + held + ' | ' + await text(p) + await evaluate(p, `JSON.stringify([...document.querySelectorAll('${BOX} .fin')].map(x=>x.value))`));
        assert.equal(w.delivered.length, 1, 'held: not sent');
        assert.deepEqual([p.problems, p.offsite], [[], []]);
      } finally { await w.stop(); }
    }
    // the Agent is busy: accepted, queued on the host as any message, and the card says so
    const w = await world(); w.fake.st.sayMode = 'queued';
    try {
      const p = await w.open(); await w.talk(TRIP.zh.card); await boxed(p); await fill(p, 'zh'); await press(p, SUBMIT);
      await until(() => w.fake.st.queued.size === 1, 'queued');
      await until(async () => { await backTo(p); return await status(p) === '已提交'; }, 'submitted');
      await w.fake.deliverQueued(); assert.equal(w.delivered.length, 1);
    } finally { await w.stop(); }
  },
  /** Missing, out of range, too long: said on the field; nothing typed is lost, across a repaint and a reload. */
  async checks() {
    const w = await world();
    try {
      const p = await w.open(), turn = await w.talk(TRIP.zh.card); await boxed(p);
      const err = (id) => evaluate(p, `document.querySelector('${BOX} [data-q="${id}"] .ferr').textContent`);
      await press(p, SUBMIT);
      assert.equal(await err('budget'), '这一题必填'); assert.equal(await status(p), '还差 5 项必填');
      const long = '长'.repeat(2001);
      await fill(p, 'zh', { budget: '50001', why: long });
      assert.equal(await err('budget'), '要在 0 到 50000 之间'); assert.equal(await err('why'), '最多 2000 个字');
      await press(p, SUBMIT); assert.equal(await status(p), '有一题要改一下');
      assert.equal(await evaluate(p, `${field('why')}.value.length`), 2001, 'never cut');
      await shot(p, 'checks.zh.390.light');
      await w.fake.updateTurn(turn.id, {}); await w.fake.addTurn({ k: 'host', text: '另一页' }, '好'); await waitFor(p, `!document.querySelector('${BOX}')`); await backTo(p);
      assert.equal(await evaluate(p, `${field('budget')}.value+${field('why')}.value`), '50001' + long, 'kept after paging');
      await sleep(1200); await p.send('Page.reload'); await waitState(p, 'ready'); await backTo(p);
      await waitFor(p, `${field('budget')}?.value==='50001'`);
      assert.equal(await evaluate(p, `${field('why')}.value`), long, 'kept after a reload');
      assert.equal(w.fake.st.says.length, 0);
      await type(p, 'budget', '3200'); await type(p, 'why', '拜访'); await press(p, SUBMIT);
      await until(() => w.delivered.length === 1, 'sent'); assert.match(w.delivered[0], /预算 3200 元.*事由 拜访$/);
    } finally { await w.stop(); }
    // what the Agent wrote wrongly is words on the page, never source
    const b = await world();
    try {
      const p = await b.open(); await b.talk(V.broken.map((x) => (typeof x.src === 'string' ? x.src : JSON.stringify(x.src)))); await waitFor(p, `document.querySelectorAll('#words .rc-plain').length>=8`);
      noCode(await evaluate(p, `document.getElementById('words').innerText`), 'broken cards');
      await b.fake.addTurn({ k: 'phone', dev: 'x', text: 'x' }, '好\n\n```agentj\n{"component":"form","title":"出差申请","fields":[{"id"', 'open');
      await waitFor(p, `document.getElementById('words').innerText.includes('正在准备表单')`);
      noCode(await evaluate(p, `document.getElementById('words').innerText`), 'half written');
    } finally { await b.stop(); }
  },
  /** The network goes, comes back, goes, 「已保存…」 shows, comes back: the card in view and its button stay where they are, the same nodes. */
  async still() {
    const bad = [];
    await Promise.all((process.env.PICK ? ['choose'] : ['form', 'choose']).flatMap((kind) => ['center', 'nearest', 'max'].map(async (block) => {
      const w = await world();
      try {
        const p = await w.open(); await w.talk(kind === 'form' ? TRIP.zh.card : TALL, TRIP.zh.reply.repeat(12)); await boxed(p);
        if (kind === 'form') await fill(p, 'zh'); else for (let i = 0; i < 5; i++) await press(p, `document.querySelectorAll('#words .rc-options')[${i}].children[1]`);
        await sleep(400);
        const at = await aim(p, SUBMIT, block);
        await evaluate(p, `(()=>{const b=${SUBMIT},c=b.closest('.reply-component'),r=x=>Math.round(x.getBoundingClientRect().y);window.__was={b,c,by:r(b),cy:r(c)};window.__moves=[];window.__on=true;let last='';
          (function f(){if(!window.__on)return;const c=document.querySelector('${BOX}'),b=c&&c.querySelector('.rc-submit'),s=window.__was,k=[c===s.c&&b===s.b?'same':'rebuilt',c?r(c)-s.cy:'gone',b&&b.getBoundingClientRect().height?r(b)-s.by:0].join(' ');if(k!==last){last=k;window.__moves.push(k);}requestAnimationFrame(f);})();})()`);
        const seen = async (what) => { const m = await evaluate(p, `window.__moves.splice(0).filter(x=>x!=='same 0 0')`); if (m.length) bad.push(`${kind} ${block}, ${what}: ${m.join(' | ')}`); };
        const back = async () => { await net(p, false); await evaluate(p, `dispatchEvent(new Event('online'))`); await waitState(p, 'ready', 30000); await sleep(1500); };
        await net(p, true); w.fake.kick(); await sleep(6000); await seen('offline for 6 s');          // past the quiet 5 s: the offline lines are up
        await back(); await seen('back online');
        await net(p, true); w.fake.kick(); await sleep(200); await tapAt(p, at);
        await until(async () => await status(p) === TRIP.zh.saved, `${kind} ${block}: saved line`);
        await sleep(300);
        if (kind === 'form' && await evaluate(p, `window.__was.cy<${VIEW}.top`)) {                    // folded into its answers: only a card whose top was above the screen may come down, and then it is all in view
          const [top, bottom] = await evaluate(p, `(()=>{window.__moves.length=0;const c=document.querySelector('${BOX}').getBoundingClientRect(),m=${VIEW};return [c.top-m.top,m.bottom-c.bottom];})()`);
          if (bottom < -1 || top + 40 < 0 && await evaluate(p, `document.querySelector('${BOX} .rc-choose-status').getBoundingClientRect().top<${VIEW}.top`)) bad.push(`${kind} ${block}: the saved card is out of view ${top} ${bottom}`);
        } else await seen('saved');
        await evaluate(p, `window.__on=false`); await back(); await until(() => w.fake.st.says.length > 0, 'sent');
        assert.equal(w.fake.st.says.length, 1);
      } catch (e) { bad.push(`${kind} ${block}: ${e.message}`); } finally { await w.stop(); }
    })));
    assert.deepEqual(bad, []);
  },
  /** Submitted with no network, tapped at once or later: 「已保存…」, sent once when it is back, word for word. */
  async offline() {
    const w = await world();
    try {
      const p = await w.open();
      for (let i = 0; i < ROUNDS; i++) {
        const pick = process.env.PICK ? 1 : i % 2, T = TRIP.zh; w.delivered = [];
        await w.talk(pick ? PICK : T.card); await boxed(p); await waitFor(p, `document.querySelector('${BOX}').dataset.component==='${pick ? 'choose' : 'form'}'`);
        if (pick) await press(p, option('北岸包装')); else await fill(p, 'zh');
        const at = await aim(p, SUBMIT), wait = WAITS[(i >> 1) % WAITS.length];      // the finger is over the button before the network goes
        await net(p, true); w.fake.kick(); await sleep(wait); await tapAt(p, at);
        await until(async () => await status(p) === T.saved, `saved line, tapped ${wait} ms after the drop`);
        if (i === 0) await shot(p, 'offline-saved.zh.390.light');
        if (i === 1) await shot(p, 'offline-choose.zh.390.light');
        if (i % 5 === 4) {                                                   // the app was closed meanwhile
          await sleep(200); await net(p, false); await p.send('Page.reload'); await waitState(p, 'ready');
        } else { await net(p, false); await evaluate(p, `dispatchEvent(new Event('online'))`); }
        await until(() => w.delivered.length > 0, 'sent once back', 30000); await sleep(250);
        assert.deepEqual(w.delivered, [pick ? '纸箱报价：选哪家 北岸包装' : T.words], 'round ' + i);
        assert.equal(await evaluate(p, `document.getElementById('input').value`), '');
      }
    } finally { await w.stop(); }
  },
  /** The connection goes after the host took it and before the phone heard so. */
  async cut() {
    const w = await world(); w.quiet = true;
    try {
      const p = await w.open();
      for (let i = 0; i < ROUNDS; i++) {
        w.delivered = []; await w.talk(TRIP.zh.card); await boxed(p); await fill(p, 'zh');
        w.fake.dropNextSayAck(); await press(p, SUBMIT);
        await until(() => w.delivered.length > 0, 'taken'); await sleep(150); w.fake.setUp(true);
        await waitState(p, 'ready', 30000);
        await until(async () => { await backTo(p); return await status(p) === '已提交'; }, 'submitted');   // the resync may turn the page meanwhile
        assert.deepEqual(w.delivered, [TRIP.zh.words], 'round ' + i);
      }
    } finally { await w.stop(); }
  },
  async tap5() {
    const w = await world();
    try {
      const p = await w.open();
      for (let i = 0; i < ROUNDS; i++) {
        w.delivered = []; w.fake.st.says = []; await w.talk(TRIP.zh.card); await boxed(p); await fill(p, 'zh');
        await press(p, SUBMIT, { times: 5 }); await until(() => w.delivered.length > 0, 'sent'); await sleep(200);
        assert.deepEqual([w.delivered, w.fake.st.says.length], [[TRIP.zh.words], 1], 'round ' + i);
        assert.equal(await evaluate(p, `document.getElementById('rd').getBoundingClientRect().height`), 0, 'the other taps open nothing');
      }
    } finally { await w.stop(); }
  },
  async two() {
    const w = await world();
    try {
      const a = await w.open(), b = await w.open();
      for (let i = 0; i < ROUNDS; i++) {
        w.delivered = []; await w.talk(TRIP.zh.card);
        for (const p of [a, b]) { await boxed(p); await fill(p, 'zh', { why: p === a ? '甲写的' : '乙写的' }); }
        await Promise.all([press(a, SUBMIT), press(b, SUBMIT)]); await until(() => w.delivered.length > 0, 'sent'); await sleep(250);
        assert.equal(w.delivered.length, 1, 'round ' + i);
        const why = w.delivered[0].slice(-3);
        for (const p of [a, b]) {
          await backTo(p); await waitFor(p, `document.querySelector('${BOX} .rc-choose-status').textContent==='已提交'`);
          assert.ok((await text(p)).includes(why), 'both show the answer that counted');
        }
      }
      assert.equal(typeof w.refused === 'number' ? w.refused <= ROUNDS : true, true);
    } finally { await w.stop(); }
  },
  /** New page, a computer without `cardform1`: the words, quoting the reply; 「已提交」 is read back from the conversation. */
  async 'newpage-oldhost'() {
    const w = await world({ caps: ['ss1'] });
    try {
      const p = await w.open(), turn = await w.talk([TRIP.zh.card, PICK]); await boxed(p); await fill(p, 'zh'); await press(p, SUBMIT);
      await until(() => w.fake.st.says.length === 1, 'sent');
      const say = w.fake.st.says[0]; assert.deepEqual([say.text, say.card, say.reply_to], [TRIP.zh.words, undefined, turn.id]);
      await w.fake.updateTurn(w.fake.st.turns.at(-1).id, { reply: { text: '收到' }, end: 'done' });
      const check = async (q) => { await backTo(q); await waitFor(q, `document.querySelector('${BOX} .rc-choose-status').textContent==='已提交'`); assert.ok((await text(q)).includes('拜访两家新供应商，看打样')); };
      await check(p); await p.send('Page.reload'); await waitState(p, 'ready'); await check(p); await check(await w.open());
      assert.equal(w.fake.st.says.length, 1);
    } finally { await w.stop(); }
  },
  /** A page from before this change with this host: it gets the form as words (host reply_cards.display). */
  async 'oldpage-newhost'() {
    const words = execFileSync('python3', ['-c', 'import sys,json\nfrom agentj import reply_cards\nprint(reply_cards.display(json.load(sys.stdin), "zh", False), end="")'],
      { cwd: new URL('../../host/', import.meta.url), input: JSON.stringify(TRIP.zh.reply + '\n\n' + fence(TRIP.zh.card) + '\n\n' + fence(PICK)), encoding: 'utf8' });
    const w = await world({ publicDir: oldPublic() });
    try {
      const p = await w.open(); await w.fake.addTurn({ k: 'phone', dev: 'x', text: TRIP.zh.ask }, words);
      await waitFor(p, `document.getElementById('words').innerText.includes('出差申请')`);
      const seen = await evaluate(p, `document.getElementById('words').innerText`); noCode(seen, 'an older page');
      for (const x of ['目的地', '高铁', '事由', '纸箱报价']) assert.ok(seen.includes(x), x);
      await shot(p, 'old-page.zh.390.light');
      // its own chooser still works as before
      await waitFor(p, `!!document.querySelector('${BOX}[data-component=choose]')`); await press(p, option('北岸包装')); await press(p, SUBMIT);
      await until(() => w.fake.st.says.length === 1, 'sent'); assert.equal(w.fake.st.says[0].text, '纸箱报价：选哪家 北岸包装');
    } finally { await w.stop(); }
  },
  /** Neither side knows this change: the form still only drafts into the message box, the chooser still sends its words, once. */
  async 'oldpage-oldhost'() {
    const w = await world({ publicDir: oldPublic(), caps: ['ss1'] });
    try {
      const p = await w.open(), old = { component: 'form', title: '出差申请', fields: [{ id: 'city', label: '目的地', type: 'text' }, { id: 'go', label: '出发日期', type: 'date' }, { id: 'ride', label: '交通', type: 'select', options: ['高铁', '飞机'] }] };
      const form = `#words [data-component=form]`, pick = `#words [data-component=choose]`;
      const turn = await w.talk([old, PICK]); await waitFor(p, `document.querySelector('${form} .rc-draft')?.disabled===false`);
      await evaluate(p, `(()=>{const s=(e,v)=>{e.value=v;e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));};s(document.querySelector('${form} input[type=text]'),'苏州');s(document.querySelector('${form} input[type=date]'),'2026-12-29');s(document.querySelector('${form} select'),'飞机');})()`);
      await press(p, `document.querySelector('${form} .rc-draft')`);
      assert.equal(await evaluate(p, `document.getElementById('input').value.trim()`), OLD_DRAFT, 'the form drafts');
      assert.equal(w.fake.st.says.length, 0, 'the form sends nothing');
      assert.equal(await evaluate(p, `document.querySelector('${form} .rc-draft').disabled`), false, 'and stays open');
      await evaluate(p, `(()=>{const i=document.getElementById('input');i.value='';i.dispatchEvent(new Event('input',{bubbles:true}));})()`);
      await press(p, option('北岸包装')); await press(p, `document.querySelector('${pick} .rc-submit')`);
      await until(() => w.fake.st.says.length === 1, 'sent'); await sleep(500);
      const say = w.fake.st.says; assert.deepEqual([say.length, say[0].text, say[0].card, say[0].reply_to], [1, '纸箱报价：选哪家 北岸包装', undefined, undefined]);
      await backTo(p); assert.equal(await evaluate(p, `document.querySelector('${pick} .rc-submit').disabled`), true, 'the chooser is done'); void turn;
      assert.deepEqual([p.problems, p.offsite], [[], []]);
    } finally { await w.stop(); }
  },
  /** zh / en × light / dark × 390 / 1024, filled in and submitted: compared by eye with the approved design. */
  async shots() {
    if (!OUT) return 'skipped';
    await Promise.all(['zh', 'en'].map(async (lang) => {
      for (const theme of ['light', 'dark']) for (const [width, height] of [[390, 1247], [1024, 1100]]) {
        const w = await world({ lang, theme });
        try {
          const p = await w.open(width, height); await w.talk(TRIP[lang].card); await boxed(p); await fill(p, lang); await evaluate(p, `document.querySelector('${BOX}').scrollIntoView({block:'nearest'})`);
          await p.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 2, mobile: width < 500 }); await sleep(300);
          await shot(p, `trip.${lang}.${width}.${theme}`);
          await press(p, SUBMIT); await until(() => w.delivered.length === 1, 'sent'); await sleep(300); await backTo(p);
          await waitFor(p, `document.querySelector('${BOX} .rc-choose-status').textContent===${JSON.stringify(TRIP[lang].done)}`); await sleep(500);
          await shot(p, `trip-submitted.${lang}.${width}.${theme}`);
        } finally { await w.stop(); }
      }
    }));
  },
};
void key;
const B = await launch();
let bad = 0;
try {
  for (const name of only.length ? only : Object.keys(parts)) {
    const t0 = Date.now();
    try { const r = await parts[name](); console.log(`${r === 'skipped' ? 'SKIP' : 'ok'} ${name} ${((Date.now() - t0) / 1000).toFixed(1)}s`); } catch (e) { bad++; console.log(`FAIL ${name}: ${e.stack}`); }
  }
} finally { await B.close(); if (oldDir) rmSync(oldDir, { recursive: true, force: true }); }
process.exit(bad ? 1 : 0);
