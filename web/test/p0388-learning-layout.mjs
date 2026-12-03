// P0388 learning-card layout (chairman 12-02): 「上一首｜标记已学｜下一首」 with Mark learned centred on the card,
// and 「请 Agent 生成解读」 as wide as the body code block. Real phone UI, isolated fake host, 390 × light/dark,
// Tang–Song pack plus the English-word card (same component). P0388_BEFORE=1 with LEARNING_WEB_PUBLIC_DIR=<old public>
// records the old layout and requires both checks to fail there (negative control).
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { evaluate, launch, navigate, newPage, shoot, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const packs = resolve('host/agentj/cardpacks');
const before = process.env.P0388_BEFORE === '1';
const out = resolve(process.env.P0388_OUT || 'reports/qa/p0388-learning-layout', before ? 'before' : 'after');
mkdirSync(out, { recursive: true });
const load = id => {
  const card = JSON.parse(readFileSync(join(packs, id, 'card.json'), 'utf8'));
  return { card, lessons: JSON.parse(readFileSync(join(packs, id, 'sample', card.data.file), 'utf8')).lessons };
};
const cards = [load('tang-song-learning'), load('english-word-learning')];
const q = JSON.stringify;
const web = await startWebServer({ publicDir: process.env.LEARNING_WEB_PUBLIC_DIR });
const fake = await startFakeHost();
const browser = await launch();
const results = [];

try {
  for (const scheme of ['light', 'dark']) for (const { card, lessons } of cards) {
    fake.reset();
    fake.st.caps = ['jcards1'];
    fake.st.prefs = { appearance: { language: 'zh', theme: scheme }, voice: { speak_replies: false, wake_enabled: false }, agent: { session_mode: 'shared' } };
    // Middle of the course so both neighbours are enabled, as in the chairman's screenshot.
    // Pack samples fetch remote poem bodies at install time; stand in the 静夜思 text so the code block has content.
    const position = 2, entry = { body: '床前明月光，\n疑是地上霜。\n举头望明月，\n低头思故乡。', ...lessons[position - 1] };
    fake.st.onApp = async (_c, m, send) => {
      const reply = (t, v) => send({ t, r: m.r, ...v }).then(() => true);
      if (m.t === 'jcard_list') return reply('jcard_items', { cards: [{ ...card, on: true, official: true, template: 'learning' }] });
      if (m.t === 'jcard_get' && m.id === card.id) return reply('jcard_get', {
        ok: true, id: card.id, template: 'learning', anchors: [], links: [], actions: [],
        learning: { unit_label: card.unit_label, total: lessons.length, position, completed: 1, today: position,
          done: false, reminder: false, due: false, revision: '1', annotate: true, annotationRevision: 'a'.repeat(64),
          entry: { subtitle: '', sources: [], ...entry } }
      });
      return false;
    };
    const p = await newPage(browser, 390, 844, scheme, { allow: [web.url, fake.relay + '/'], touch: true });
    try {
      await navigate(p, fake.newPairing(web.url + '?lang=zh'));
      await waitState(p, 'awaiting-approval');
      await fake.approve();
      await waitState(p, 'ready');
      await evaluate(p, "document.getElementById('phone-env-dismiss')?.click();if(!document.getElementById('a2hs').hidden)document.getElementById('a2hs-ok').click()");
      await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
      await evaluate(p, "import('./js/jcards.js').then(m=>m.refresh())");
      await evaluate(p, `import('./js/five-pages.js').then(m=>m.openTarget(${q(card.id)}))`);
      await waitFor(p, `document.querySelector('.jc-learning h2')?.textContent===${q(entry.title)}`);
      await waitFor(p, "!!document.querySelector('[data-learn-op=annotate]')");
      await evaluate(p, 'document.fonts.ready.then(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))))');
      const g = await evaluate(p, `(() => {
        const r = n => n.getBoundingClientRect();
        const el = document.querySelector('.jc-learning'), body = r(el.closest('.jc-body'));
        const nav = [...el.querySelector('.jc-learning-nav').children];
        const mark = r(el.querySelector('[data-learn-op=mark]'));
        const annotate = r(el.querySelector('[data-learn-op=annotate]')), code = r(el.querySelector('.jc-learning-lesson .codeblock'));
        return { order: nav.map(b => b.dataset.learnOp), labels: nav.map(b => b.textContent),
          markOffset: Math.abs((mark.left + mark.width / 2) - (body.left + body.width / 2)),
          markBg: getComputedStyle(el.querySelector('[data-learn-op=mark]')).backgroundColor,
          otherBg: getComputedStyle(el.querySelector('[data-learn-op=next]')).backgroundColor,
          annotate: [annotate.left, annotate.width], code: [code.left, code.width],
          annotateBelowCode: annotate.top >= code.bottom, wider: el.scrollWidth > el.clientWidth };
      })()`);
      // Frame the controls through the annotation button (the region the chairman pointed at).
      await evaluate(p, `(() => { const s = document.getElementById('five-page'), top = document.querySelector('.jc-learning').closest('.jc-body').getBoundingClientRect().top;
        s.scrollBy({ top: top - 130, behavior: 'instant' }); })()`);
      writeFileSync(join(out, `${card.id}-390-${scheme}.png`), await shoot(p));
      const centred = g.markOffset <= 2 && g.order.join() === 'previous,mark,next';
      const fullWidth = Math.abs(g.annotate[0] - g.code[0]) <= 0.5 && Math.abs(g.annotate[1] - g.code[1]) <= 0.5;
      results.push({ card: card.id, scheme, ...g, centred, fullWidth });
      if (before) {
        assert.ok(!centred && !fullWidth, 'negative control: the old layout must fail both checks');
      } else {
        assert.deepEqual(g.order, ['previous', 'mark', 'next']);
        assert.ok(g.markOffset <= 2, `Mark learned centre is ${g.markOffset}px from the card centre`);
        assert.notEqual(g.markBg, g.otherBg, 'Mark learned keeps its solid highlight');
        assert.ok(fullWidth, `annotation ${g.annotate} vs code block ${g.code}`);
        assert.ok(g.annotateBelowCode && !g.wider);
        assert.deepEqual(p.problems, []);
      }
    } finally {
      await p.send('Page.close').catch(() => {});
    }
  }
  writeFileSync(join(out, 'result.json'), JSON.stringify({ before, results }, null, 2) + '\n');
  console.log(`p0388 learning layout ${before ? 'before (negative control)' : 'after'}: ${results.length} cases OK → ${out}`);
} finally {
  await browser.close(); await fake.stop(); await web.stop();
}
