// Real phone UI with an isolated Noise peer. Optionally use a bundled curriculum for the four screenshots.
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { evaluate, key, launch, navigate, newPage, shoot, sleep, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const manifest = {
  id: 'learning-regression', name: { zh: '学习卡测试', en: 'Learning test' },
  accent: 'noir', icon: 'book', data: { file: 'lessons.json' }, unit_label: { zh: '首', en: 'poem' }
};
const fixtures = [
  { id: 'one', title: '第一课', subtitle: '例句', body: '  春眠不覺曉\n```\n<strong>如實複製</strong>\n',
    sections: [{ title: '解读', text: '**照原样显示**\n[注](https://zh.wikisource.org/wiki/唐詩三百首)' },
      { title: '逐字拆解', text: '春｜春天；眠｜睡\n覺｜察覺 <strong>照原样显示</strong>' }],
    sources: [{ title: '底本', url: 'https://zh.wikisource.org/wiki/唐詩三百首' }] },
  { id: 'two', title: '第二课', body: '第二課正文', sections: [{ title: '背景', text: '示例' }] },
  { id: 'three', title: '第三课', body: '第三课正文', sections: [{ title: '字词', text: '示例' }] }
];
const pack = process.env.LEARNING_CARD_PACK;
const card = pack ? JSON.parse(readFileSync(join(pack, 'card.json'), 'utf8')) : manifest;
const lessons = pack ? JSON.parse(readFileSync(process.env.LEARNING_CARD_DATA || join(pack, 'sample', card.data.file), 'utf8')).lessons : fixtures;
const alternate = process.env.LEARNING_CARD_SIMPLIFIED_DATA;
const fixtureScripts = new Map([
  ['one', { body: '  春眠不觉晓\n```\n<strong>如实复制</strong>\n',
    sections: [fixtures[0].sections[0], { title: '逐字拆解', text: '春｜春天；眠｜睡\n觉｜察觉 <strong>照原样显示</strong>' }] }],
  ['two', { body: '第二课正文', sections: fixtures[1].sections }]
]);
const versions = !pack ? fixtureScripts : new Map(alternate
  ? JSON.parse(readFileSync(alternate, 'utf8')).lessons.map(({ id, body, sections }) => [id, { body, sections }]) : []);
assert.ok(lessons.length >= 3, 'The browser workflow requires at least three lessons');
const language = process.env.LEARNING_CARD_LANG === 'en' ? 'en' : 'zh';
const unit = card.unit_label?.[language] || (language === 'en' ? 'lesson' : '课');
const scriptLabels = language === 'en' ? { original: 'Traditional original', simplified: 'Simplified' } : { original: '繁体原文', simplified: '简体' };
const firstVersion = versions.get(lessons[0].id);
const firstBody = firstVersion?.body ?? lessons[0].body;
const out = resolve(process.env.LEARNING_SCREENSHOT_DIR || 'reports/qa/learning-card');
mkdirSync(out, { recursive: true });
const web = await startWebServer({ publicDir: process.env.LEARNING_WEB_PUBLIC_DIR });
const fake = await startFakeHost();
const browser = await launch();
const q = JSON.stringify;
const click = (p, selector) => evaluate(p, `document.querySelector(${q(selector)}).click()`);
const textIs = (p, selector, value) => waitFor(p, `document.querySelector(${q(selector)})?.textContent===${q(value)}`);
const act = (p, op) => click(p, `[data-learn-op=${op}]`);
const ready = (p, lesson) => textIs(p, '.jc-learning h2', lesson.title);
const open = (p, id) => evaluate(p, `import('./js/five-pages.js').then(m=>m.openTarget(${q(id)}))`);

try {
  for (const [width, height] of [[390, 844], [1440, 900]]) for (const scheme of ['light', 'dark']) {
    fake.reset();
    fake.st.caps = ['jcards1'];
    fake.st.prefs = { appearance: { language, theme: scheme }, voice: { speak_replies: false, wake_enabled: false }, agent: { session_mode: 'shared' } };
    const second = { ...manifest, id: 'another-learning', name: { zh: '另一张学习卡', en: 'Other learning card' } };
    const download = { ...manifest, id: 'download-learning', name: { zh: '下载课程', en: 'Download lessons' },
      on: false, official: false, template: 'learning', downloads: true };
    const catalogue = [
      { ...card, on: true, official: !!pack, template: 'learning' },
      { ...second, on: true, official: false, template: 'learning' },
      download
    ];
    const byCard = new Map([[card.id, lessons], [second.id, fixtures]]);
    const states = new Map(catalogue.map(({ id }) => [id, { position: 1, today: null, done: new Set(), reminder: false, revision: 0 }]));
    const operations = [];
    const switches = [];
    const agentTurns = [];
    const review = { ok: true, id: download.id, text: '课程来源：文库（公版）', digest: 'b214759c08b67712' };
    let conflict = false;
    let deferred = null;
    function snapshot(id) {
      const s = states.get(id), rows = byCard.get(id), entry = rows[s.position - 1];
      const simplified = (id === second.id ? fixtureScripts : versions).get(entry.id);
      return {
        ok: true, id, template: 'learning', anchors: [], links: [], actions: [],
        learning: { ...(id !== second.id && { unit_label: card.unit_label }),
          total: rows.length, position: s.position, completed: s.done.size, today: s.today,
          done: s.done.has(entry.id), reminder: s.reminder, due: s.reminder && s.done.size === 0, revision: String(s.revision),
          annotate: id === second.id && entry.id === fixtures[0].id,
          annotationRevision: 'a'.repeat(64),
          ...(simplified && { simplified }),
          entry: { subtitle: '', sources: [], ...entry } }
      };
    }
    fake.st.onApp = async (_connection, m, send) => {
      const reply = async (t, v) => { await send({ t, r: m.r, ...v }); return true; };
      if (m.t === 'jcard_list') {
        if (!process.env.LEARNING_WEB_PUBLIC_DIR) assert.equal(m.learning, true);
        return reply('jcard_items', { cards: catalogue });
      }
      if (m.t === 'jcard_get' && states.has(m.id)) return reply('jcard_get', snapshot(m.id));
      if (m.t === 'jcard_perm' && m.id === download.id) return reply('jcard_perm', review);
      if (m.t === 'jcard_set' && m.id === download.id) {
        switches.push(m);
        const ok = m.on === true && m.seen === review.digest;
        if (ok) download.on = true;
        return reply('jcard_res', { ok, id: download.id, on: download.on });
      }
      if (m.t === 'say') agentTurns.push(m.text);
      if (m.t !== 'jcard_learning') return false;
      operations.push(m);
      const s = states.get(m.id);
      if (conflict) { conflict = false; s.revision++; return reply(m.t, { ok: false, id: m.id, why: 'conflict' }); }
      assert.equal(m.revision, String(s.revision));
      if (m.op === 'jump') { s.position = m.number; s.today = s.position; }
      if (m.op === 'mark') {
        assert.equal(m.entry, byCard.get(m.id)[s.position - 1].id);
        if (m.done) s.done.add(m.entry); else s.done.delete(m.entry);
        s.today = s.position;
      }
      if (m.op === 'reminder') s.reminder = m.enabled;
      s.revision++;
      const result = snapshot(m.id);
      if (!deferred) return reply(m.t, result);
      // Delay delivery without blocking the fake transport's next request.
      const release = deferred;
      deferred = null;
      release.then(() => reply(m.t, result));
      return true;
    };

    const p = await newPage(browser, width, height, scheme, {
      allow: [web.url, fake.relay + '/'], touch: width < 600, permissions: ['clipboardReadWrite', 'clipboardSanitizedWrite']
    });
    try {
      await navigate(p, fake.newPairing(web.url + '?lang=' + language));
      await waitState(p, 'awaiting-approval');
      await fake.approve();
      await waitState(p, 'ready');
      await evaluate(p, "document.getElementById('phone-env-dismiss')?.click();if(!document.getElementById('a2hs').hidden)document.getElementById('a2hs-ok').click()");
      await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
      await evaluate(p, "import('./js/jcards.js').then(m=>m.refresh())");
      await open(p, card.id);
      await waitFor(p, `!!document.querySelector('.jc-body[data-card="${card.id}"]')`);
      await ready(p, lessons[0]);
      await textIs(p, '.jc-learning .codeblock code', firstBody);
      await textIs(p, '.jc-learning-progress p', language === 'en'
        ? `On ${unit} 1 of ${lessons.length} · 0 learned`
        : `第 1 / ${lessons.length} · 已学 0 ${unit}`);
      assert.ok(await evaluate(p, "document.querySelector('[data-learn-op=previous]').disabled"));
      assert.ok(await evaluate(p, "!document.querySelector('[data-learn-op=reminder]').checked"));
      assert.ok(await evaluate(p, `document.documentElement.dataset.theme===${q(scheme)}`));
      await evaluate(p, 'document.fonts.ready.then(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))))');
      const geometry = await evaluate(p, `(() => {
        const el = document.querySelector('.jc-learning'), canvas = document.getElementById('five-page');
        const rect = selector => el.querySelector(selector).getBoundingClientRect();
        const number = rect('input[type=number]'), jump = rect('[data-learn-op=jump]'), mark = rect('[data-learn-op=mark]');
        const top = getComputedStyle(el.closest('.jc-body'));
        return { canvas: getComputedStyle(canvas).backgroundColor, wider: el.scrollWidth > el.clientWidth,
          buttonColors: [...el.querySelectorAll('.fp-action:not(:disabled)')].map(e=>getComputedStyle(e).backgroundColor),
          heights: [...el.querySelectorAll('.fp-action,.copy,.jc-link,.jc-learning-reminder,input[type=number]')].map(e=>e.getBoundingClientRect().height),
          sourceColors: [...el.querySelectorAll('.jc-learning-sources .jc-link')].map(e=>getComputedStyle(e).backgroundColor),
          borderWidths: [top.borderTopWidth,top.borderRightWidth,top.borderBottomWidth,top.borderLeftWidth],
          sameRow: number.top + number.height / 2 === jump.top + jump.height / 2,
          sameColumn: jump.left === rect('[data-learn-op=next]').left && jump.width === rect('[data-learn-op=next]').width,
          codeTop: rect('.codeblock code').top - rect('.codeblock').top,
          codeFits: rect('.codeblock pre').right <= rect('.codeblock .copy').left,
          rows: [...el.querySelectorAll('.jc-learning-breakdown tr')].map(row=>[row.children.length,row.children[0].scope]),
          };
      })()`);
      assert.equal(geometry.canvas, scheme === 'light' ? 'rgb(250, 249, 245)' : 'rgb(44, 43, 38)');
      assert.equal(geometry.wider, false, geometry.wider && JSON.stringify(await evaluate(p, `(() => {
        const el = document.querySelector('.jc-learning');
        return [el.clientWidth, el.scrollWidth, [...el.querySelectorAll('*')]
          .filter(n => n.clientWidth && n.scrollWidth > n.clientWidth)
          .map(n => [n.nodeName, n.className, n.clientWidth, n.scrollWidth])];
      })()`)));
      assert.ok(geometry.buttonColors.every(c => c !== 'rgba(0, 0, 0, 0)'));
      assert.ok(geometry.heights.every(h => h >= 44));
      if (lessons[0].sources?.length || firstVersion) {
        assert.ok(geometry.sourceColors.length && geometry.sourceColors.every(c => c === (scheme === 'light' ? 'rgb(44, 43, 38)' : 'rgb(250, 249, 245)')));
      }
      assert.deepEqual(geometry.borderWidths, ['1px', '1px', '1px', '1px']);
      assert.ok(geometry.sameColumn && geometry.sameRow);
      assert.ok(geometry.codeTop > 0 && geometry.codeTop < 24 && geometry.codeFits);
      if (lessons[0].sections.some(s => s.title === '逐字拆解')) {
        assert.ok(geometry.rows.length > 1 && geometry.rows.every(([cells, scope]) => cells === 2 && scope === 'row'));
      }
      writeFileSync(join(out, `learning-card-${card.id}-${width}-${scheme}.png`), await shoot(p));
      if (pack && width < 600) {
        await evaluate(p, "document.querySelector('.jc-learning-reminder').scrollIntoView({block:'end',behavior:'instant'})");
        writeFileSync(join(out, `learning-card-${card.id}-${width}-${scheme}-detail.png`), await shoot(p));
        await evaluate(p, "document.getElementById('five-page').scrollTo({top:0,behavior:'instant'})");
      }
      if (pack && width === 1440 && scheme === 'dark' && geometry.rows.length && geometry.sourceColors.length) {
        await evaluate(p, `(() => {
          document.querySelector('.jc-learning-sources').scrollIntoView({block:'end',behavior:'instant'});
          document.getElementById('five-page').scrollBy({ top: 44, behavior: 'instant' });
        })()`);
        assert.ok(await evaluate(p, `(() => {
          const table = document.querySelector('.jc-learning-breakdown');
          const start = table.previousElementSibling.getBoundingClientRect().top;
          const end = document.querySelector('.jc-learning-sources').getBoundingClientRect().bottom;
          return start >= 90 && end <= innerHeight;
        })()`), 'The detail frame includes the full glossary and the source links');
        writeFileSync(join(out, `learning-card-${card.id}-${width}-${scheme}-detail.png`), await shoot(p));
        await evaluate(p, "document.getElementById('five-page').scrollTo({top:0,behavior:'instant'})");
      }

      await click(p, '.jc-learning .codeblock .copy');
      await waitFor(p, `navigator.clipboard.readText().then(s=>s===${q(firstBody)})`);
      await evaluate(p, "navigator.clipboard.writeText('clipboard reset')");
      await click(p, '.jc-learning .codeblock code');
      await waitFor(p, `navigator.clipboard.readText().then(s=>s===${q(firstBody)})`);
      const switchSelector = '[data-learn-op=script]';
      if (firstVersion) {
        await textIs(p, switchSelector, scriptLabels.original);
        const gloss = '.jc-learning-breakdown tr:last-child th';
        const originalGloss = lessons[0].sections.find(s => s.title === '逐字拆解');
        const simplifiedGloss = firstVersion.sections.find(s => s.title === '逐字拆解');
        const lastTerm = section => section.text.split(/[；\n]/u).at(-1).split('｜')[0].trim();
        if (simplifiedGloss) await textIs(p, gloss, lastTerm(simplifiedGloss));
        await act(p, 'script');
        await textIs(p, switchSelector, scriptLabels.simplified);
        await textIs(p, '.jc-learning .codeblock code', lessons[0].body);
        if (originalGloss) await textIs(p, gloss, lastTerm(originalGloss));
        if (pack && width === 390 && scheme === 'light') {
          await waitFor(p, "!document.querySelector('#toast.on,#notice-fifo.on')");
          writeFileSync(join(out, `learning-card-${card.id}-390-light-traditional.png`), await shoot(p));
        }
        await click(p, '.jc-learning .codeblock .copy');
        await waitFor(p, `navigator.clipboard.readText().then(s=>s===${q(lessons[0].body)})`);
        assert.equal(operations.length, 0, 'script changes are local display choices');
        await act(p, 'next');
        await ready(p, lessons[1]);
        await textIs(p, '.jc-learning .codeblock code', lessons[1].body);
        await act(p, 'previous');
        await ready(p, lessons[0]);
        await textIs(p, switchSelector, scriptLabels.simplified);
        await act(p, 'script');
        await textIs(p, '.jc-learning .codeblock code', firstBody);
        await act(p, 'script');
        await textIs(p, '.jc-learning .codeblock code', lessons[0].body);
        await evaluate(p, "import('./js/five-pages.js').then(m=>m.clear())");
        await evaluate(p, "import('./js/jcards.js').then(m=>m.refresh())");
        await open(p, card.id);
        await textIs(p, '.jc-learning .codeblock code', firstBody);
        await textIs(p, switchSelector, scriptLabels.original);
      } else {
        assert.ok(await evaluate(p, `!document.querySelector(${q(switchSelector)})`));
      }
      await act(p, 'reminder');
      await waitFor(p, "document.querySelector('.jc-learning-due')?.textContent.trim().length>0");
      assert.equal(operations.at(-1).enabled, true);
      await act(p, 'next');
      await ready(p, lessons[1]);
      assert.equal(operations.at(-1).number, 2);
      await textIs(p, '.jc-learning-today', language === 'en' ? `Today: ${unit} 2` : `今天读到第 2 ${unit}`);
      await act(p, 'previous');
      await ready(p, lessons[0]);
      const beforeInvalid = operations.length;
      await evaluate(p, "document.querySelector('.jc-learning input[type=number]').value='0'");
      await act(p, 'jump');
      assert.equal(operations.length, beforeInvalid);
      await evaluate(p, `document.querySelector('.jc-learning input[type=number]').value=${q(String(lessons.length))}`);
      await act(p, 'jump');
      await ready(p, lessons.at(-1));
      assert.equal(operations.at(-1).number, lessons.length);
      assert.ok(await evaluate(p, "document.querySelector('[data-learn-op=next]').disabled"));
      await act(p, 'mark');
      await waitFor(p, "document.querySelector('[data-learn-op=mark]')?.dataset.done==='true'");
      assert.equal(operations.at(-1).done, true);
      assert.equal(operations.at(-1).entry, lessons.at(-1).id);
      assert.ok(await evaluate(p, "!document.querySelector('.jc-learning-due')?.textContent.trim()"));
      await open(p, second.id);
      await ready(p, fixtures[0]);
      await textIs(p, '.jc-learning-progress p', language === 'en' ? 'On lesson 1 of 3 · 0 learned' : '第 1 / 3 · 已学 0 课');
      assert.ok(await evaluate(p, "!document.querySelector('[data-learn-op=reminder]').checked"));
      await open(p, card.id);
      await ready(p, lessons.at(-1));
      assert.ok(await evaluate(p, "document.querySelector('[data-learn-op=mark]').dataset.done==='true'"));
      await act(p, 'mark');
      await waitFor(p, "document.querySelector('[data-learn-op=mark]')?.dataset.done==='false'");
      assert.equal(operations.at(-1).done, false);

      conflict = true;
      await act(p, 'previous');
      await waitFor(p, "document.querySelector('.jc-learning-status')?.textContent.trim().length>0");
      await act(p, 'previous');
      await ready(p, lessons.at(-2));

      let release;
      deferred = new Promise(r => { release = r; });
      await act(p, 'previous');
      await open(p, second.id);
      await ready(p, fixtures[0]);
      release();
      await sleep(120);
      await ready(p, fixtures[0]);

      if (!pack) {
        const escaped = await evaluate(p, `(() => {
          const section = document.querySelectorAll('.jc-learning-section')[1];
          const code = document.querySelector('.jc-learning .codeblock code');
          return code.childElementCount===0 && section.querySelector('p').textContent===${q(fixtures[0].sections[0].text)} && !section.querySelector('a,strong');
        })()`);
        assert.ok(escaped);
        await click(p, '.jc-learning-sources .jc-link');
        await waitFor(p, `document.getElementById('confirm-text')?.textContent===${q(fixtures[0].sources[0].url)}`);
        await key(p, 'Escape');
        await waitFor(p, "document.getElementById('confirm').hidden");
        const annotation = 'agentj card annotate another-learning one';
        const draft = 'Leave this draft in the composer.';
        await evaluate(p, `(() => { const input = document.getElementById('input'); input.value = ${q(draft)}; input.dispatchEvent(new Event('input')); })()`);
        await waitFor(p, "!!document.querySelector('[data-learn-op=annotate]')");
        await act(p, 'annotate');
        const prompt = `document.getElementById('confirm-text')?.textContent.includes(${q(annotation)})`;
        await waitFor(p, prompt);
        assert.equal(agentTurns.length, 0, 'review comes before asking the Agent');
        await click(p, '#confirm-no');
        await waitFor(p, "document.getElementById('confirm').hidden");
        assert.equal(agentTurns.length, 0);
        await act(p, 'annotate');
        await waitFor(p, prompt);
        const approvedPrompt = await evaluate(p, "document.getElementById('confirm-text').textContent");
        await click(p, '#confirm-yes');
        await waitFor(p, "document.body.dataset.fivePage==='chat'");
        await sleep(150);
        assert.equal(agentTurns.length, 1);
        assert.equal(agentTurns[0], approvedPrompt);
        if (language === 'en') {
          assert.match(approvedPrompt, /For Chinese poetry, in the plain-language explanation, anecdotes and editions, and Word-by-word breakdown, put tone-marked pinyin in parentheses immediately after the first occurrence of each rare or polyphonic character or term\./);
          assert.match(approvedPrompt, /In the breakdown, give every Chinese term tone-marked pinyin in parentheses, one term（pinyin）｜definition per line\./);
          assert.match(approvedPrompt, /Preserve the original text exactly, without adding pinyin/);
        } else {
          assert.match(approvedPrompt, /在「通俗解读」「轶事与版本」「逐字拆解」中，生僻字词和多音字第一次出现时，紧跟括号标注带声调的拼音/);
          assert.match(approvedPrompt, /逐字拆解按原文顺序每行只写一组「字词（带声调的拼音）｜释义」/);
          assert.match(approvedPrompt, /原文保持不变，不在原文里加拼音/);
        }
        assert.ok(approvedPrompt.includes(JSON.stringify({
          title: fixtures[0].title, body: fixtures[0].body, sources: fixtures[0].sources
        })));
        assert.ok(approvedPrompt.includes(`"lessonRevision":"${'a'.repeat(64)}"`));
        assert.equal(await evaluate(p, "document.getElementById('input').value"), draft);

        await evaluate(p, "import('./js/settings.js').then(m=>m.open())");
        await click(p, '#set-cards-nav');
        await evaluate(p, "import('./js/jcards.js').then(m=>m.refresh())");
        const sw = '[data-card=download-learning] [role=switch]';
        await waitFor(p, `!!document.querySelector(${q(sw)})`);
        await evaluate(p, `document.querySelector(${q(sw)}).scrollIntoView({block:'center',behavior:'instant'})`);
        await waitFor(p, `document.querySelector(${q(sw)})?.matches('[aria-checked="false"]:not(:disabled)')`);
        assert.equal(switches.length, 0, 'opening settings alone sends no download request');
        await click(p, sw);
        await waitFor(p, `document.querySelector('[data-card=download-learning] .jc-src')?.textContent.includes(${q(review.text)})
          && document.querySelector(${q(sw)})?.matches('[aria-checked="false"]:not(:disabled)')`);
        assert.equal(switches.length, 0, 'visible terms alone cannot download');
        await click(p, sw);
        await waitFor(p, `document.querySelector(${q(sw)})?.getAttribute('aria-checked')==='true'`);
        assert.equal(await evaluate(p, "document.getElementById('confirm').hidden"), true);
        assert.equal(switches.length, 1);
        assert.equal(switches[0].seen, review.digest);
      }
      assert.deepEqual(p.problems, [], 'browser errors');
      console.log(`PASS ${width} ${scheme}`);
    } finally { await p.dispose(); }
  }
} finally { await browser.close(); await fake.stop(); await web.stop(); }

// Keep the real-touch checks in the existing learning-card-phone gate.
if (!pack && !process.env.LEARNING_WEB_PUBLIC_DIR) await import('./learning-card-autoadvance.mjs');
// Swipe left / right = next / previous on the card and in its full-screen reader (12-02).
if (!pack && !process.env.LEARNING_WEB_PUBLIC_DIR) await import('./learning-card-swipe.mjs');
