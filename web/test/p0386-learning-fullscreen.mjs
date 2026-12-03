// Learning cards on their normal menu route, over an isolated paired Noise session.
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { evaluate, key, launch, navigate, newPage, shoot, sleep, tap, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const json = path => JSON.parse(readFileSync(new URL(path, import.meta.url), 'utf8'));
const tang = json('../../host/agentj/cardpacks/tang-song-learning/card.json');
const english = json('../../docs/examples/learning-card-english/card.json');
const spring = json('../../host/agentj/cardpacks/tang-song-learning/sample/lessons.json').lessons[0];
const notice = json('../../docs/examples/learning-card-english/sample/words.json').lessons[0];
const original = '春眠不覺曉，\n處處聞啼鳥。\n夜來風雨聲，\n花落知多少。';
const simplified = '春眠不觉晓，\n处处闻啼鸟。\n夜来风雨声，\n花落知多少。';
const courses = [
  { card: tang, entry: { ...spring, body: original }, reading: {
    body: simplified, sections: [
      ...spring.sections.slice(0, -1),
      { title: '逐字拆解', text: '春｜春天\n觉｜察觉\n晓｜天亮' },
    ],
  } },
  { card: english, entry: { ...notice, sections: [
    { title: 'Meaning', text: '**Notice** means to *become aware* of something.' },
    ...notice.sections.slice(1),
    { title: 'Word forms', text: 'Use noticed for the past and noticing after a verb such as keep. The noun notice has another meaning in “give two weeks’ notice”.' },
    { title: 'Related words', text: 'Notice can happen without an intention. To observe usually suggests watching something carefully over time. To spot often means finding a person or thing with your eyes.' },
    { title: 'Examples', text: 'Did you notice the sign on the door? Here notice means you became aware of it while walking past. You were already looking for your keys when you noticed them on the table.\n\nTo notice something is different from paying attention to it. You might notice a sound without listening to it closely. Before you continue, [read the first example again](reply:this is lesson text).\n\nFor more examples, see the [dictionary entry](https://www.merriam-webster.com/dictionary/notice).' },
  ] } },
];
const out = resolve(process.env.P0386_LEARNING_OUT || 'reports/qa/p0386-cards-fullscreen/learning');
mkdirSync(out, { recursive: true });
const web = await startWebServer();
const host = await startFakeHost();
const browser = await launch();
const cases = [];
const q = JSON.stringify;
const title = '.jc-learning-lesson h2';
const reader = "!document.getElementById('rd').hidden";
const readWords = '#rdWords';
const readingLines = `${readWords} .jc-learning-reading-body > p`;
const readingCopy = `${readWords} .jc-learning-reading-body > .jc-learning-reading-actions > .copy`;   // 0.30.88 shared-tts: Copy shares a row with the play button
const inlineLink = `${readWords} section p a[role=link]`;
const text = (page, selector) => evaluate(page, `document.querySelector(${q(selector)})?.textContent`);
const query = (page, selector) => evaluate(page, `Boolean(document.querySelector(${q(selector)}))`);
const click = (page, selector) => evaluate(page, `document.querySelector(${q(selector)}).click()`);

async function pointer(page, selector, width, count = 1, offset = 0) {
  const { x, y } = await evaluate(page, `(() => {
    const r = document.querySelector(${q(selector)}).getClientRects()[0];
    return { x:r.x + r.width / 2, y:r.y + (${offset} || r.height / 2) };
  })()`);
  for (let n = 1; n <= count; n++) {
    if (width === 390) await tap(page, x, y);
    else {
      for (const type of ['mousePressed', 'mouseReleased']) {
        await page.send('Input.dispatchMouseEvent', { type, button: 'left', clickCount: n, x, y });
      }
    }
    if (n < count) await sleep(100);
  }
}

async function saveShot(page, name) {
  const path = join(out, `${name}.png`);
  writeFileSync(path, await shoot(page));
  return path;
}

async function pairedPage(width, height, theme, traffic) {
  host.reset();
  host.st.caps = ['jcards1'];
  host.st.prefs = { appearance: { language: 'zh', theme }, voice: { speak_replies: false, wake_enabled: false } };
  host.st.onApp = async (_connection, message, send) => {
    const reply = async (t, fields) => {
      await send({ t, r: message.r, ...fields });
      return true;
    };
    if (message.t === 'jcard_list') return reply('jcard_items', { cards: courses.map(({ card }) => ({ ...card, on: true })) });
    if (message.t === 'jcard_get') {
      const course = courses.find(({ card }) => card.id === message.id);
      if (!course) return false;
      return reply('jcard_get', { ok: true, id: course.card.id, template: 'learning',
        learning: { unit_label: course.card.unit_label, position: 1, total: 3, completed: 0, today: null,
          done: false, reminder: false, due: false, revision: '0', entry: { sources: [], ...course.entry },
          simplified: course.reading } });
    }
    if (['jcard_learning', 'say'].includes(message.t)) traffic.push(message.t);
    return false;
  };
  const page = await newPage(browser, width, height, theme, { touch: width === 390,
    allow: [web.url, host.relay + '/'], permissions: ['clipboardReadWrite', 'clipboardSanitizedWrite'] });
  await navigate(page, host.newPairing(web.url + '?lang=zh'));
  await waitState(page, 'awaiting-approval');
  await host.approve();
  await waitState(page, 'ready');
  await evaluate(page, "document.getElementById('phone-env-dismiss')?.click();if(!document.getElementById('a2hs').hidden)document.getElementById('a2hs-ok').click()");
  await host.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
  await waitFor(page, `document.documentElement.dataset.theme === ${q(theme)}`);
  await evaluate(page, "import('./js/jcards.js').then(m=>m.refresh())");
  return page;
}

async function openCard(page, width, card) {
  const item = `.fp-menu-card[data-card=${q(card.id)}]`;
  await evaluate(page, "import('./js/five-pages.js').then(m=>m.toggleMenu())");
  await waitFor(page, `Boolean(document.querySelector(${q(item)}))`);
  await pointer(page, item, width, 1, 22);
  await waitFor(page, `Boolean(document.querySelector(${q(`.jc-body[data-card=${q(card.id)}] ${title}`)}))`);
  await evaluate(page, 'document.fonts.ready');
}

async function reviewReading(page, title, subtitle, body, hasSources) {
  return evaluate(page, `(() => {
    const article = document.querySelector('#rdWords .jc-learning-reader');
    const heading = article.querySelector(':scope > h1');
    const byline = heading?.nextElementSibling;
    const words = article.querySelector('.jc-learning-reading-body > p,.codeblock code');
    const copy = article.querySelector('.jc-learning-reading-body > .jc-learning-reading-actions > .copy,.codeblock .copy');
    const commentary = [...article.querySelectorAll('section p')].find(p => p !== words);
    const wt = getComputedStyle(words), ct = getComputedStyle(commentary);
    const wordRect = words.getBoundingClientRect(), copyRect = copy.getBoundingClientRect();
    const footer = document.getElementById('rdFt'), scroller = document.getElementById('rdScroll');
    const issues = [];
    const require = (ok, reason) => { if (!ok) issues.push(reason); };
    const solidPair = node => getComputedStyle(node).backgroundColor === 'rgb(250, 249, 245)' &&
      getComputedStyle(node).color === 'rgb(44, 43, 38)';
    require(heading?.textContent === ${q(title)} && byline?.textContent === ${q(subtitle)} &&
      byline?.tagName === 'P' && parseFloat(getComputedStyle(heading).fontSize) > parseFloat(getComputedStyle(byline).fontSize), 'lesson title and byline hierarchy');
    require(words.tagName === 'P' && words.textContent === ${q(body)} && wt.fontFamily === ct.fontFamily &&
      parseFloat(wt.fontSize) >= parseFloat(ct.fontSize) && wt.backgroundColor === 'rgba(0, 0, 0, 0)' &&
      wt.whiteSpace === 'pre-wrap' && !words.closest('.codeblock'), 'literal body uses normal reading typography and line breaks');
    require(copyRect.width >= 44 && copyRect.height >= 44 && Math.abs(copyRect.top - wordRect.top) <= 1 &&
      copyRect.left >= wordRect.right && copy.querySelector('.cc-g0') && !copy.closest('.bar'), 'existing Copy icon is beside the text without its own row');
    require(solidPair(copy), 'Copy uses opaque Lotion with Noir ink');
    require(Math.abs(parseFloat(getComputedStyle(scroller).paddingBottom) - footer.getBoundingClientRect().height) <= 1, 'bottom padding equals the footer height');
    if (${hasSources}) {
      require(article.lastElementChild.matches('.jc-learning-sources') && article.lastElementChild.querySelector('button.jc-link'), 'source buttons stay in the separate final section');
      require([...article.lastElementChild.querySelectorAll('button.jc-link')].every(solidPair), 'source buttons use opaque Lotion with Noir ink');
    } else {
      const link = article.querySelector('p a[role=link]');
      require(link?.textContent === 'dictionary entry' && !link.hasAttribute('href') &&
        getComputedStyle(link).display === 'inline' && getComputedStyle(link).textDecorationLine === 'underline' &&
        getComputedStyle(link).wordBreak === 'normal' && getComputedStyle(link).backgroundColor === 'rgba(0, 0, 0, 0)' &&
        !article.querySelector('p button.jc-link,.lhost'), 'inline text link with word wrapping, confirmed activation and no inline destination label');
      require(article.textContent.includes('read the first example again') && !article.textContent.includes('Course text') &&
        !article.querySelector('[data-say]'), 'unsupported chat link leaves its useful prose without an action');
    }
    return issues;
  })()`);
}

async function checkBottom(page, hasSources) {
  const bottom = await evaluate(page, `(() => {
    const scroll = document.getElementById('rdScroll'), footer = document.getElementById('rdFt');
    scroll.scrollTo({top:scroll.scrollHeight,behavior:'instant'});
    const article = document.querySelector('#rdWords .jc-learning-reader');
    const last = ${hasSources} ? article.querySelector('.jc-learning-sources button:last-child') : article.lastElementChild.querySelector('p:last-of-type');
    const link = ${hasSources} ? last : last.querySelector('a[role=link]');
    const line = document.createRange();
    line.selectNodeContents(${hasSources} ? last.querySelector('span') : last);
    const lineRect = [...line.getClientRects()].at(-1), linkRects = [...link.getClientRects()];
    const visible = (rect, owner) => rect.bottom <= Math.min(scroll.getBoundingClientRect().bottom - 14, footer.getBoundingClientRect().top) &&
      rect.top >= scroll.getBoundingClientRect().top && owner.contains(document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2));
    return { atEnd:Math.abs(scroll.scrollTop - (scroll.scrollHeight - scroll.clientHeight)) <= 1,
      scroll:scroll.scrollTop, finalLine:visible(lineRect,last), link:linkRects.length > 0 && linkRects.every(rect=>visible(rect,link)),
      linkText:link.textContent };
  })()`);
  assert.equal(bottom.atEnd && bottom.finalLine && bottom.link, true, JSON.stringify(bottom));
  assert.ok(bottom.scroll > 0, 'the fixture reached a distinct bottom position');
  assert.ok(bottom.linkText.trim());
  return bottom;
}

async function checkCourse(page, course, width, theme, traffic) {
  const { card, entry, reading } = course;
  const expectedBody = reading?.body ?? entry.body;
  const name = `${card.id}-${width}-${theme}`;
  const record = { card: card.id, width, theme, states: { edit: 'Read-only lesson. Jump, completion and reminder use their existing controls.' } };
  cases.push(record);
  try {
    await openCard(page, width, card);
    assert.equal(await text(page, title), entry.title);
    assert.equal(await text(page, '.jc-learning-lesson .codeblock code'), expectedBody);

    // Tap/click the existing lesson title. The actual reader must open, including on phones.
    await pointer(page, title, width);
    await waitFor(page, reader, 1200);
    const issues = await reviewReading(page, entry.title, entry.subtitle, expectedBody, Boolean(reading));
    assert.deepEqual(issues, [], 'Jarvis review requirements');
    assert.equal(await text(page, '#rdName'), card.name.zh);
    assert.equal(await text(page, readingLines), expectedBody);
    assert.equal(await query(page, '#fsEd:not([hidden])'), false);
    assert.deepEqual(await evaluate(page, `['rdSpeakBtn','rdFwdBtn','rdMailBtn','rdReplyBtn','rdPgBtn','rdUnread']
      .map(id => document.getElementById(id).getBoundingClientRect().width)`), [0, 0, 0, 0, 0, 0]);
    assert.deepEqual(await evaluate(page, `(() => {
      const rd = document.getElementById('rd'), { width, height } = rd.getBoundingClientRect();
      const sc = document.getElementById('rdScroll');
      return { width, height, fill: getComputedStyle(rd).backgroundColor, horizontalScroll: sc.scrollWidth > sc.clientWidth };
    })()`), { width, height: width === 390 ? 844 : 900, fill: 'rgb(44, 43, 38)', horizontalScroll: false });
    if (reading) {
      assert.equal(await text(page, '#rdWords th[scope=row]:nth-child(1)'), '春');
    } else {
      assert.equal(await text(page, '#rdWords strong'), 'Notice');
      assert.equal(await text(page, '#rdWords em'), 'become aware');
      assert.equal(await query(page, '#rdWords [data-say]'), false);
    }
    record.states.read = await saveShot(page, `reader-${name}`);
    record.bottom = await checkBottom(page, Boolean(reading));
    if ((width === 390 && theme === 'light') || (width === 1440 && theme === 'dark')) {
      record.states.bottom = await saveShot(page, `reader-bottom-${name}`);
    }

    // The shared reader discards the compatibility click after a double tap.
    await sleep(350);
    const source = reading ? '#rdWords .jc-learning-sources .jc-link-web:last-child' : inlineLink;
    await pointer(page, source, width);
    const address = reading ? entry.sources.at(-1).url : 'https://www.merriam-webster.com/dictionary/notice';
    await waitFor(page, `document.getElementById('confirm-text').textContent===${q(address)}`);
    await key(page, 'Escape');
    await waitFor(page, "document.getElementById('confirm').hidden");
    assert.equal(await evaluate(page, reader), true, 'cancelling a source open stays in the reader');
    await evaluate(page, "document.getElementById('rdScroll').scrollTo({top:0,behavior:'instant'})");
    await evaluate(page, `(() => {
      const clipboard = navigator.clipboard;
      const write = clipboard.writeText.bind(clipboard);
      window.learningCopyWrites = 0;
      clipboard.writeText = value => { window.learningCopyWrites++; return write(value); };
    })()`);
    await pointer(page, readingCopy, width);
    await waitFor(page, `navigator.clipboard.readText().then(text=>text===${q(expectedBody)})`);
    assert.equal(await evaluate(page, 'window.learningCopyWrites'), 1);
    assert.equal(await evaluate(page, reader), true, 'copying the literal lesson keeps it open');

    // Escape and browser Back each return to this card without sending, editing or updating progress.
    await key(page, 'Escape');
    await waitFor(page, `!(${reader})`);
    assert.equal(await evaluate(page, `document.activeElement.closest(${q(title)}) !== null`), true, 'returns focus to lesson title');
    await sleep(450);
    await key(page, 'Enter', { text: '\r' });
    await waitFor(page, reader, 1200);
    await evaluate(page, 'history.back()');
    await waitFor(page, `!(${reader})`);
    assert.equal(await text(page, title), entry.title);
    assert.equal(await evaluate(page, "document.body.dataset.fivePage"), 'card');
    await sleep(350);
    if (reading) await click(page, '[data-learn-op=script]');
    await pointer(page, '.jc-learning-lesson .jc-learning-subtitle', width, 2);
    await waitFor(page, reader, 1200);
    assert.equal(await text(page, readingLines), entry.body, 'reads the current script from either entry point');
    await sleep(350);
    await pointer(page, '#rdReadBtn', width);
    await waitFor(page, `!(${reader})`);
    assert.deepEqual(traffic, []);
    assert.deepEqual(page.offsite, []);
    assert.deepEqual(page.problems, []);
    record.result = 'PASS';
    console.log(`PASS ${name}`);
  } catch (error) {
    record.result = 'FAIL';
    record.error = error.message;
    console.error(`FAIL ${name}\n${error.stack}`);
  }
}

try {
  for (const [width, height] of [[390, 844], [1440, 900]]) for (const theme of ['light', 'dark']) {
    for (const course of courses) {
      const traffic = [];
      const page = await pairedPage(width, height, theme, traffic);
      try { await checkCourse(page, course, width, theme, traffic); }
      finally { await page.dispose(); }
    }
  }
} finally {
  await browser.close();
  await host.stop();
  await web.stop();
  writeFileSync(join(out, 'learning-matrix.json'), JSON.stringify(cases, null, 2) + '\n');
}
assert.ok(cases.every(x => x.result === 'PASS'), `${cases.filter(x => x.result === 'FAIL').length} of ${cases.length} learning fullscreen cases failed`);
