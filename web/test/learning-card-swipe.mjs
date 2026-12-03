// Learning cards: a sideways swipe on the card (and in its full-screen reader) is previous / next (owner 12-02).
// Chromium touch emulation dispatches real touchstart/move/end. iPhone home-screen app check: see the journey note at the end.
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { evaluate, launch, navigate, newPage, shoot, sleep, swipe, tap, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const json = path => JSON.parse(readFileSync(new URL(path, import.meta.url), 'utf8'));
const tang = json('../../host/agentj/cardpacks/tang-song-learning/card.json');
const english = json('../../docs/examples/learning-card-english/card.json');
// The sample pack fetches its texts; the fixture supplies them (the third with one long unbroken line, see below).
const texts = ['春眠不觉晓，\n处处闻啼鸟。\n夜来风雨声，\n花落知多少。', '床前明月光，\n疑是地上霜。\n举头望明月，\n低头思故乡。',
  '红豆生南国，\n春来发几枝。\n愿君多采撷，\n此物最相思。'];
const poems = json('../../host/agentj/cardpacks/tang-song-learning/sample/lessons.json').lessons.slice(0, 3)
  .map(({ remote, ...lesson }, i) => ({ ...lesson, body: texts[i] }));
const words = json('../../docs/examples/learning-card-english/sample/words.json').lessons.slice(0, 3);
// The last poem carries one long unbroken line: its code block scrolls sideways and must keep that scroll.
const wide = 'WangWei-XiangSi-TangPoetry-'.repeat(10);
poems[2] = { ...poems[2], body: poems[2].body + '\n' + wide };
const byCard = new Map([[tang.id, poems], [english.id, words]]);
const out = resolve(process.env.LEARNING_SWIPE_OUT || 'reports/qa/learning-card-swipe');
mkdirSync(out, { recursive: true });
const q = JSON.stringify;
const web = await startWebServer();
const host = await startFakeHost();
const browser = await launch();
const ops = [];
const states = new Map();
let shot = 0;
const results = [];

function snapshot(id) {
  const s = states.get(id), rows = byCard.get(id), entry = rows[s.position - 1];
  const card = id === tang.id ? tang : english;
  return { ok: true, id, template: 'learning', anchors: [], links: [], actions: [],
    learning: { unit_label: card.unit_label, total: rows.length, position: s.position, completed: 0, today: s.today,
      done: false, reminder: false, due: false, revision: String(s.revision), entry: { subtitle: '', sources: [], ...entry } } };
}

async function phone(width, height, theme, touch = true) {
  host.reset();
  host.st.caps = ['jcards1'];
  host.st.prefs = { appearance: { language: 'zh', theme }, voice: { speak_replies: false, wake_enabled: false } };
  for (const id of byCard.keys()) states.set(id, { position: 1, today: null, revision: 0 });
  host.st.onApp = async (_c, m, send) => {
    const reply = async (t, v) => { await send({ t, r: m.r, ...v }); return true; };
    if (m.t === 'jcard_list') return reply('jcard_items', { cards: [tang, english].map(c => ({ ...c, on: true, official: true, template: 'learning' })) });
    if (m.t === 'jcard_get' && states.has(m.id)) return reply('jcard_get', snapshot(m.id));
    if (m.t !== 'jcard_learning') return false;
    ops.push(m);
    const s = states.get(m.id);
    assert.equal(m.op, 'jump');
    assert.equal(m.revision, String(s.revision));
    s.position = m.number; s.today = m.number; s.revision++;
    return reply(m.t, snapshot(m.id));
  };
  const page = await newPage(browser, width, height, theme, { touch, allow: [web.url, host.relay + '/'],
    permissions: ['clipboardReadWrite', 'clipboardSanitizedWrite'] });
  await navigate(page, host.newPairing(web.url + '?lang=zh'));
  await waitState(page, 'awaiting-approval');
  await host.approve();
  await waitState(page, 'ready');
  await evaluate(page, "document.getElementById('phone-env-dismiss')?.click();if(!document.getElementById('a2hs').hidden)document.getElementById('a2hs-ok').click()");
  await host.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
  await evaluate(page, "import('./js/jcards.js').then(m=>m.refresh())");
  return page;
}

async function openCard(page, id) {
  await evaluate(page, `import('./js/five-pages.js').then(m=>m.openTarget(${q(id)}))`);
  await waitFor(page, `!!document.querySelector('.jc-body[data-card=${q(id)}] .jc-learning h2')`);
  await evaluate(page, 'document.fonts.ready');
}

const title = page => evaluate(page, "document.querySelector('.jc-learning h2 .jc-learning-title')?.textContent");
const readerTitle = page => evaluate(page, "document.querySelector('#rdWords .jc-learning-reader h1')?.firstChild?.textContent");
const center = (page, selector) => evaluate(page, `(() => { const r = document.querySelector(${q(selector)}).getBoundingClientRect();
  return { x: r.x + r.width / 2, y: r.y + (r.height > 120 ? Math.min(r.height * 0.75, 90) : r.height / 2), top: r.top, bottom: r.bottom }; })()`);
async function save(page, name) {
  const file = join(out, `${String(++shot).padStart(2, '0')}-${name}.png`);
  writeFileSync(file, await shoot(page));
  return file;
}
async function settle(page, ms = 260) { await sleep(ms); await evaluate(page, 'new Promise(r=>requestAnimationFrame(()=>r()))'); }
// A positive swipe under heavy machine load: the gesture must turn horizontal within 330 ms of touch-down, and a starved
// emulator can deliver the first move later than that. Retry the same path (at most 3×) and keep the count as evidence.
async function turn(page, [x0, y0, x1, y1], done) {
  for (let attempt = 1; attempt <= 3; attempt++) {
    await swipe(page, x0, y0, x1, y1, 4, 60);
    try { await waitFor(page, done, 2500); if (attempt > 1) results.push({ name: 'swipe retried', attempt }); return; }
    catch (error) { if (attempt === 3) throw error; }
  }
}
async function step(name, fn) {
  try { await fn(); results.push({ name, ok: true }); }
  catch (error) { results.push({ name, ok: false, error: String(error?.stack || error) }); throw error; }
}

try {
  const page = await phone(390, 844, 'light');
  await openCard(page, tang.id);
  assert.equal(await title(page), poems[0].title);
  await save(page, 'poem1-start');

  await step('left swipe on the poem = next, right swipe = previous', async () => {
    const body = await center(page, '.jc-learning-lesson .codeblock');
    await turn(page, [300, body.y, 110, body.y + 6], `document.querySelector('.jc-learning h2 .jc-learning-title')?.textContent === ${q(poems[1].title)}`);
    await save(page, 'poem2-after-left-swipe');
    const again = await center(page, '.jc-learning-lesson .codeblock');
    await turn(page, [110, again.y, 300, again.y - 4], `document.querySelector('.jc-learning h2 .jc-learning-title')?.textContent === ${q(poems[0].title)}`);
    assert.deepEqual(ops.map(o => o.number), [2, 1]);
  });

  await step('first poem: right swipe bounces, never wraps or writes', async () => {
    const before = ops.length;
    const body = await center(page, '.jc-learning-lesson .codeblock');
    await evaluate(page, "window.__bounce = 0; document.querySelector('.jc-learning').getAnimations().forEach(a => a.cancel())");
    await swipe(page, 110, body.y, 300, body.y);
    const bounced = await evaluate(page, "document.querySelector('.jc-learning').getAnimations().length");
    await save(page, 'poem1-edge-bounce');
    await settle(page, 400);
    assert.equal(ops.length, before);
    assert.equal(bounced, 1, 'a short bounce on the first poem');
    assert.equal(await title(page), poems[0].title);
  });

  await step('screen edges, vertical scroll and selected text never turn', async () => {
    const before = ops.length;
    const body = await center(page, '.jc-learning-lesson .codeblock');
    await swipe(page, 8, body.y, 220, body.y);            // left edge: edge-back's gesture (leaves the card), never a turn
    await settle(page);
    const back = await evaluate(page, 'document.body.dataset.fivePage');
    if (back !== 'card') await openCard(page, tang.id);
    const trace = [ops.length, back];
    await swipe(page, 384, body.y, 160, body.y);          // right edge
    await settle(page, 400);
    trace.push(ops.length);
    await swipe(page, 200, 700, 280, 380);                // mostly vertical: a scroll
    await settle(page, 400);
    const scrolled = await evaluate(page, "document.getElementById('five-page').scrollTop");
    trace.push(ops.length);
    if (process.env.SWIPE_DEBUG) console.log('trace', before, trace);
    await evaluate(page, "document.getElementById('five-page').scrollTop = 0");
    const vertical = ops.length;
    // A long press selects text before the finger moves (Chromium's emulation clears a selection on touch down, so the
    // native long-press selection is planted mid-gesture): the drag that follows adjusts the selection, never a turn.
    const again = await center(page, '.jc-learning-lesson .codeblock');
    await page.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: 300, y: again.y }] });
    await sleep(80);
    await evaluate(page, "getSelection().selectAllChildren(document.querySelector('.jc-learning-lesson .codeblock code'))");
    for (let i = 1; i <= 8; i++) await page.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: 300 - i * 25, y: again.y }] });
    await page.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    assert.equal(vertical, before, 'edges and a vertical scroll never turn');
    await evaluate(page, 'getSelection().removeAllRanges()');
    await settle(page);
    assert.equal(ops.length, before);
    assert.equal(await title(page), poems[0].title);
    results.push({ name: 'left-edge swipe went back instead of turning', page: back }, { name: 'vertical swipe scrolled', scrolled });
  });

  await step('full screen: swipe turns in place, bounces at the end, keeps the reader open', async () => {
    await evaluate(page, "document.querySelector('.jc-learning-title').click()");
    await waitFor(page, "!document.getElementById('rd').hidden && !!document.querySelector('#rdWords .jc-learning-reader')", 3000);
    await settle(page);
    assert.equal(await readerTitle(page), poems[0].title);
    await save(page, 'fullscreen-poem1');
    await turn(page, [300, 420, 100, 430], `document.querySelector('#rdWords .jc-learning-reader h1')?.textContent === ${q(poems[1].title)}`);
    await settle(page);
    await save(page, 'fullscreen-poem2-after-left-swipe');
    await turn(page, [300, 420, 100, 410], `document.querySelector('#rdWords .jc-learning-reader h1')?.textContent === ${q(poems[2].title)}`);
    await settle(page);
    const before = ops.length;
    await swipe(page, 300, 300, 100, 300);
    const bounced = await evaluate(page, "document.getElementById('rdScroll').getAnimations().length");
    await save(page, 'fullscreen-poem3-last-bounce');
    await settle(page, 400);
    assert.equal(ops.length, before, 'the last poem does not wrap to the first');
    assert.equal(bounced, 1);
    assert.equal(await evaluate(page, "!document.getElementById('rd').hidden"), true);
    await turn(page, [100, 300, 300, 300], `document.querySelector('#rdWords .jc-learning-reader h1')?.textContent === ${q(poems[1].title)}`);
    await sleep(700);                                     // a turn mutes reader taps briefly, like opening it
    const exit = await center(page, '#rdReadBtn');
    await tap(page, exit.x, exit.y);
    await waitFor(page, "document.getElementById('rd').hidden", 3000);
    // The card underneath followed the reader and shows the new poem from its top.
    assert.equal(await title(page), poems[1].title);
    assert.equal(await evaluate(page, "document.getElementById('five-page').scrollTop"), 0);
    await save(page, 'card-after-fullscreen');
  });

  await step('a code block that scrolls sideways keeps its own scroll', async () => {
    const body = await center(page, '.jc-learning-lesson .codeblock');
    await turn(page, [300, body.y, 110, body.y], `document.querySelector('.jc-learning h2 .jc-learning-title')?.textContent === ${q(poems[2].title)}`);
    const scroller = await evaluate(page, `(() => {
      for (const n of document.querySelectorAll('.jc-learning-lesson .codeblock, .jc-learning-lesson .codeblock *'))
        if (n.scrollWidth > n.clientWidth + 1 && /auto|scroll/.test(getComputedStyle(n).overflowX)) {
          n.dataset.swipeProbe = '1'; return true;
        }
      // Card code blocks wrap today; plant the sideways scroll a long code line gets (CSSOM: the page CSP drops <style>).
      const pre = document.querySelector('.jc-learning-lesson .codeblock pre');
      Object.assign(pre.style, { whiteSpace: 'pre', overflowX: 'auto' });
      pre.querySelector('code').style.whiteSpace = 'pre';
      if (pre.scrollWidth > pre.clientWidth + 1) { pre.dataset.swipeProbe = '1'; return 'planted'; }
      return false;
    })()`);
    await save(page, 'poem3-wide-code');
    if (scroller) {
      // Same finger path twice: on a code line that scrolls sideways it is that line's scroll; once the line fits, a turn.
      const before = ops.length;
      const box = await center(page, '[data-swipe-probe]');
      await swipe(page, 110, box.y, 300, box.y);
      await settle(page, 400);
      assert.equal(ops.length, before, 'swiping a sideways-scrolling code line never turns');
      assert.equal(await title(page), poems[2].title);
      await evaluate(page, "(p => { p.removeAttribute('style'); p.querySelector('code').removeAttribute('style'); delete p.dataset.swipeProbe; })(document.querySelector('[data-swipe-probe]'))");
      await turn(page, [110, box.y, 300, box.y], `document.querySelector('.jc-learning h2 .jc-learning-title')?.textContent === ${q(poems[1].title)}`);
      results.push({ name: 'wide code block keeps the gesture; the same path turns once it fits', how: scroller });
    } else assert.fail('no sideways-scrolling code block to test');
  });

  await step('English word card uses the same component', async () => {
    await openCard(page, english.id);
    assert.equal(await title(page), words[0].title);
    const body = await center(page, '.jc-learning-lesson .codeblock');
    await turn(page, [200, body.y, 40, body.y], `document.querySelector('.jc-learning h2 .jc-learning-title')?.textContent === ${q(words[1].title)}`);           // left of the example's play / copy buttons
    await save(page, 'english-word2-after-left-swipe');
    assert.deepEqual(ops.at(-1), { ...ops.at(-1), id: english.id, op: 'jump', number: 2 });
  });
  assert.deepEqual(page.problems, []);
  await page.dispose();

  await step('desktop mouse: dragging does nothing, buttons still turn', async () => {
    const desk = await phone(1440, 900, 'dark', false);
    await openCard(desk, tang.id);
    const before = ops.length;
    const body = await center(desk, '.jc-learning-lesson .codeblock');
    await desk.send('Input.dispatchMouseEvent', { type: 'mousePressed', button: 'left', clickCount: 1, x: body.x + 200, y: body.y });
    for (let i = 1; i <= 8; i++) await desk.send('Input.dispatchMouseEvent', { type: 'mouseMoved', button: 'left', x: body.x + 200 - i * 40, y: body.y });
    await desk.send('Input.dispatchMouseEvent', { type: 'mouseReleased', button: 'left', clickCount: 1, x: body.x - 120, y: body.y });
    await settle(desk);
    assert.equal(ops.length, before);
    await evaluate(desk, "getSelection().removeAllRanges(); document.querySelector('[data-learn-op=next]').click()");
    await waitFor(desk, `document.querySelector('.jc-learning h2 .jc-learning-title')?.textContent === ${q(poems[1].title)}`, 3000);
    await save(desk, 'desktop-next-button');
    assert.deepEqual(desk.problems, []);
    await desk.dispose();
  });
  console.log('learning-card-swipe: PASS', results.length, 'checks');
} finally {
  writeFileSync(join(out, 'result.json'), JSON.stringify({ results, ops: ops.map(({ id, op, number }) => ({ id, op, number })),
    iphone: 'Manual journey: iPhone home-screen app → 唐诗宋词 → swipe left/right on the poem and in full screen; '
      + 'start from the left edge = back to the menu, never a page turn.' }, null, 2));
  await browser.close();
  await host.stop();
  await web.stop();
}
