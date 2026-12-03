// 0.30.88 English Words card: level + daily count sheet, 「请 Agent 出词」 on the confirm card, words arriving in batches
// while the card is open, 100 words a day, 「再来一组」, learned words kept across levels. Real Chromium + an isolated Noise
// peer, backed by the real host card storage and handlers (jcards_learning / jcards_learning_english) in a temp state dir.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { evaluate, launch, navigate, newPage, rect, shoot, sleep, swipe, tap, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const hostDir = fileURLToPath(new URL('../../host/', import.meta.url));
const localPython = join(hostDir, '.venv/bin/python');
const python = process.env.AJ_PYTHON || (existsSync(localPython) ? localPython : 'python3');
const out = resolve(process.env.ENGLISH_LEVEL_SHOTS || 'reports/qa/p0388-english-level-count');
mkdirSync(out, { recursive: true });
const CID = 'english-word-learning';
const q = JSON.stringify;

// Real CET-6 words for what the screenshots show first; the rest of the 100 are generated stand-ins.
const CET6 = [
  { word: 'ambiguous', phonetic: '/æmˈbɪɡjuəs/', pos: 'adjective', example: 'The contract was ambiguous, so both sides read it differently.',
    meaning: 'Having more than one possible meaning.', zh: '模棱两可的；含糊的', usage: 'Often used for words, rules or results that are unclear.',
    patterns: 'an ambiguous answer · remain ambiguous' },
  { word: 'compensate', phonetic: '/ˈkɑːmpenseɪt/', pos: 'verb', example: 'Nothing can compensate for the time we lost.',
    meaning: 'To make up for a loss or a lack.', zh: '补偿；弥补', usage: 'Use compensate for something, or compensate someone for something.',
    patterns: 'compensate for a loss · compensate workers' },
  { word: 'deteriorate', phonetic: '/dɪˈtɪriəreɪt/', pos: 'verb', example: 'His health began to deteriorate after the winter.',
    meaning: 'To become worse.', zh: '恶化；变坏', usage: 'Usually intransitive: something deteriorates.',
    patterns: 'deteriorate rapidly · relations deteriorate' },
];
const filler = i => ({ word: 'cetsix' + String.fromCharCode(97 + Math.floor(i / 26) % 26, 97 + i % 26), pos: 'noun',
  example: 'This is example sentence ' + (i + 1) + '.', meaning: 'Stand-in meaning ' + (i + 1) + '.', zh: '示例' });
const batches = (list, size = 25) => Array.from({ length: Math.ceil(list.length / size) }, (_, i) => list.slice(i * size, (i + 1) * size));
const hundred = [...CET6, ...Array.from({ length: 97 }, (_, i) => filler(i))];

function backend(state, message, device = '') {
  const source = `
import json, pathlib, sys
from agentj import jcards, jcards_learning, jcards_learning_english as en
root = pathlib.Path(sys.argv[1]); m = json.loads(sys.argv[2]); dev = sys.argv[3]
cid, kind, lang = m.get('id'), m['t'], m.get('lang', 'zh')
if kind == 'install':
    result = {'ok': jcards.set_on(root, en.CARD_ID, True)}
elif kind == 'jcard_list':
    result = jcards.phone_list(root, lang, include_learning=m.get('learning') is True)
elif kind == 'jcard_get':
    result = jcards.phone_get(root, cid, lang, learning_device=dev)
elif kind == 'jcard_learning':
    result = jcards_learning.change(root, cid, dev, m)
elif kind == 'words':                      # what \`agentj card words … --file\` does for the Agent
    result = en.add(root, m['level'], {'words': m['words']})
elif kind == 'learn':                      # the owner marks n words learned on this remote today
    for _ in range(m['n']):
        view = jcards.phone_get(root, en.CARD_ID, learning_device=dev)['learning']
        jcards_learning.change(root, en.CARD_ID, dev, {'op': 'mark', 'entry': view['entry']['id'], 'done': True, 'revision': view['revision']})
        view = jcards.phone_get(root, en.CARD_ID, learning_device=dev)['learning']
        if view['english']['remaining']:
            first = en.first_open(jcards_learning._dataset(root, jcards.find(root, en.CARD_ID))[1], jcards_learning._read_progress(root, f"{en.CARD_ID}.{dev}.json")['completed'])
            ids = [x['id'] for x in jcards_learning._dataset(root, jcards.find(root, en.CARD_ID))[1]]
            jcards_learning.change(root, en.CARD_ID, dev, {'op': 'jump', 'number': ids.index(first) + 1, 'revision': view['revision']})
    result = jcards.phone_get(root, en.CARD_ID, learning_device=dev)['learning']['english']
print(json.dumps(result, ensure_ascii=False))
`;
  return JSON.parse(execFileSync(python, ['-c', source, state, q(message), device], {
    cwd: hostDir, encoding: 'utf8',
    env: { ...process.env, PYTHONPATH: hostDir, PYTHONDONTWRITEBYTECODE: '1', HOME: join(state, '..'),
      XDG_CONFIG_HOME: join(state, '../config'), XDG_DATA_HOME: join(state, '../data'), AGENTJ_STATE_DIR: state },
  }));
}

const click = (p, selector) => evaluate(p, `document.querySelector(${q(selector)}).click()`);
const text = (p, selector) => evaluate(p, `document.querySelector(${q(selector)})?.textContent ?? null`);
const textHas = (p, selector, part, ms) => waitFor(p, `(document.querySelector(${q(selector)})?.textContent||'').includes(${q(part)})`, ms);
const open = (p, id) => evaluate(p, `import('./js/five-pages.js').then(m=>m.openTarget(${q(id)}))`);
const results = [];
// Jarvis 12-03 review: the entry is not on the card face — 「水平与每日词数」 sits in the card's shared 「更多」 sheet.
const faceHasNoEntry = p => evaluate(p, `(() => { const card = document.querySelector('.jc-learning');
  return !!card && !card.querySelector('.jc-english-settings,[data-learn-op=settings]') && !card.textContent.includes('水平与每日词数'); })()`);
// Every button on a sheet (but the × it keeps) is a solid fill: opaque, not the sheet's own colour, no text-only/outline look.
const solidButtons = (p, sheet) => evaluate(p, `(() => { const d = document.querySelector(${q(sheet)}), bg = getComputedStyle(d).backgroundColor;
  const opaque = c => { const m = c.match(/[0-9.]+/g) || []; return m.length === 3 || (m.length === 4 && Number(m[3]) === 1); };
  return [...d.querySelectorAll('button:not(.jc-dialog-close)')].map(b => { const s = getComputedStyle(b);
    return { text: b.textContent, bg: s.backgroundColor, solid: opaque(s.backgroundColor) && s.backgroundColor !== bg, underline: s.textDecorationLine.includes('underline') }; }); })()`);

let web, fake, browser;
try {
  web = await startWebServer({ publicDir: process.env.LEARNING_WEB_PUBLIC_DIR });
  fake = await startFakeHost();
  browser = await launch();
  for (const scheme of ['light', 'dark']) {
    const tmp = mkdtempSync(join(tmpdir(), 'agentj-english-level-'));
    const state = join(tmp, 'state');
    mkdirSync(state);
    try {
      assert.equal(backend(state, { t: 'install' }).ok, true);
      fake.reset();
      fake.st.caps = ['jcards1'];
      fake.st.prefs = { appearance: { language: 'zh', theme: scheme }, voice: { speak_replies: false, wake_enabled: false }, agent: { session_mode: 'shared' } };
      const turns = [];
      let device = '';
      const replies = { jcard_list: 'jcard_items', jcard_get: 'jcard_get', jcard_learning: 'jcard_learning' };
      fake.st.onApp = async (connection, m, send) => {
        if (m.t === 'say') { turns.push(m.text); return false; }
        if (!Object.hasOwn(replies, m.t)) return false;
        device = connection.devId;
        await send({ t: replies[m.t], r: m.r, ...backend(state, m, connection.devId) });
        return true;
      };
      const p = await newPage(browser, 390, 844, scheme, { allow: [web.url, fake.relay + '/'], touch: true });
      const shot = async name => writeFileSync(join(out, `${name}-390-${scheme}.png`), await shoot(p));
      const phoneTap = async selector => {
        await waitFor(p, `document.querySelector(${q(selector)})?.getClientRects().length > 0`);
        await evaluate(p, `document.querySelector(${q(selector)}).scrollIntoView({block:'center',behavior:'instant'})`);
        const { x, y } = await rect(p, selector);
        assert.ok(await evaluate(p, `!!document.elementFromPoint(${x},${y})?.closest(${q(selector)})`), `${selector} is obscured`);
        await tap(p, x, y);
      };
      try {
        await navigate(p, fake.newPairing(web.url + '?lang=zh'));
        await waitState(p, 'awaiting-approval');
        await fake.approve();
        await waitState(p, 'ready');
        await evaluate(p, "document.getElementById('phone-env-dismiss')?.click();if(!document.getElementById('a2hs').hidden)document.getElementById('a2hs-ok').click()");
        await evaluate(p, "import('./js/jcards.js').then(m=>m.refresh())");
        await sleep(300);

        // 1. Unchanged default: the bundled five words, today's goal line, the settings entry in the card's settings row.
        await open(p, CID);
        await waitFor(p, "document.querySelector('.jc-learning h2')?.textContent.startsWith('Notice')");
        assert.equal(await text(p, '.jc-learning-goal'), '今天已学 0 词（目标 5）· 日常常用词');
        assert.ok(await evaluate(p, "!document.querySelector('.jc-english-panel')"), 'no extra button while today\'s words are there');
        assert.ok(await evaluate(p, "!!document.querySelector('.jc-english-row .jc-learning-reminder') && !!document.querySelector('.jc-english-row .jc-actions [data-learn-op=menu][data-more]')"));
        assert.equal(await text(p, '[data-learn-op=menu]'), '更多');
        assert.ok(await faceHasNoEntry(p), 'no 「水平与每日词数」 entry on the card face');
        await shot('01-default');

        // 2. The settings sheet: 9 levels, presets 5/10/20/50/100 and a custom count; pick CET-6 and 100.
        await phoneTap('[data-learn-op=menu]');
        await waitFor(p, "!!document.querySelector('.jc-more-dialog[open]')");
        assert.deepEqual(await evaluate(p, "[...document.querySelectorAll('.jc-more-dialog .jc-more-act')].map(b=>b.textContent)"), ['水平与每日词数']);
        for (const b of await solidButtons(p, '.jc-more-dialog')) assert.ok(b.solid && !b.underline, `「更多」 sheet button ${b.text} is solid (${b.bg})`);
        await shot('02a-more-sheet');
        await phoneTap('.jc-more-dialog [data-act=english-settings]');
        await waitFor(p, "!!document.querySelector('.jc-english-dialog[open]') && !document.querySelector('.jc-more-dialog')");
        const levels = await evaluate(p, "[...document.querySelectorAll('.jc-english-levels [role=radio]')].map(b=>b.textContent)");
        assert.deepEqual(levels, ['日常常用词', '初中', '高中', '大学英语四级（CET-4）', '大学英语六级（CET-6）', '考研英语', '托福（TOEFL）', '雅思（IELTS）', 'GRE']);
        assert.deepEqual(await evaluate(p, "[...document.querySelectorAll('.jc-english-counts [role=radio]')].map(b=>b.textContent)"), ['5', '10', '20', '50', '100']);
        await phoneTap('[data-level=cet6]');
        await phoneTap('[data-daily="100"]');
        assert.equal(await evaluate(p, "document.querySelector('[data-level=cet6]').getAttribute('aria-checked')"), 'true');
        const sheet = await evaluate(p, `(() => { const d = document.querySelector('.jc-english-dialog'), r = d.getBoundingClientRect(), s = getComputedStyle(d);
          return { left: r.left, right: innerWidth - r.right, bg: s.backgroundColor, radius: s.borderRadius }; })()`);
        assert.equal(sheet.bg, 'rgb(44, 43, 38)', 'P299 Noir sheet (shared popup system)');
        assert.equal(sheet.radius, '28px');
        assert.ok(Math.abs(sheet.left - sheet.right) <= 1, 'sheet centred');
        // CONTROLS.md non-button-controls (0389, Jarvis 12-03): the 9 level and 5 count options are choices —
        // transparent with a dashed border, the picked one a solid border and bold; only 「取消」「保存」 are solid buttons.
        const choices = await evaluate(p, `[...document.querySelectorAll('.jc-english-dialog .jc-english-choice')].map(b => { const s = getComputedStyle(b);
          return { text: b.textContent, bg: s.backgroundColor, style: s.borderTopStyle, weight: Number(s.fontWeight), checked: b.getAttribute('aria-checked') === 'true' }; })`);
        assert.equal(choices.length, 9 + 5);
        for (const c of choices) {
          assert.equal(c.bg, 'rgba(0, 0, 0, 0)', `choice ${c.text} has a transparent background`);
          assert.equal(c.style, c.checked ? 'solid' : 'dashed', `choice ${c.text} border is ${c.checked ? 'solid when picked' : 'dashed'}`);
          if (c.checked) assert.ok(c.weight >= 600, `picked choice ${c.text} is bold`);
        }
        assert.equal(choices.filter(c => c.checked).length, 2, 'exactly the picked level and the picked count');
        const buttons = (await solidButtons(p, '.jc-english-dialog')).filter(b => !choices.some(c => c.text === b.text));
        assert.deepEqual(buttons.map(b => b.text), ['取消', '保存']);
        for (const b of buttons) assert.ok(b.solid && !b.underline, `settings sheet button ${b.text} is solid (${b.bg})`);
        const pair = await evaluate(p, `(() => { const c = document.querySelector('.jc-english-dialog [data-learn-op=cancel]'), s = document.querySelector('.jc-english-dialog [data-learn-op=save]');
          const a = c.getBoundingClientRect(), b = s.getBoundingClientRect(); return { cancel: getComputedStyle(c).backgroundColor, save: getComputedStyle(s).backgroundColor, text: c.textContent, gap: b.left - a.right, row: Math.abs(a.top - b.top) }; })()`);
        assert.equal(pair.text, '取消');
        assert.equal(pair.cancel, 'rgb(250, 249, 245)', '「取消」 Lotion solid');
        assert.equal(pair.save, 'rgb(250, 249, 245)', '「保存」 Lotion solid');
        assert.ok(pair.gap >= 16 && pair.row <= 1, `「取消」 to 「保存」 gap ${pair.gap}px`);
        await shot('02-settings');

        // 3. Saving asks for today's 100 CET-6 words on the official confirm card; nothing is sent before the tap.
        await phoneTap('.jc-english-dialog [data-learn-op=save]');
        await waitFor(p, "document.getElementById('confirm')?.hidden===false");
        const prompt = await text(p, '#confirm-text');
        assert.match(prompt, /请为我的英语单词卡出 100 个「大学英语六级（CET-6）」水平的新词/);
        assert.ok(prompt.includes('`agentj card words english-word-learning --level cet6`'));
        assert.ok(prompt.includes('每批最多 25 个'));
        assert.equal(turns.length, 0);
        await shot('03-confirm-words');
        const draft = 'Leave this draft in the composer.';
        await evaluate(p, `(() => { const input = document.getElementById('input'); input.value = ${q(draft)}; input.dispatchEvent(new Event('input')); })()`);
        await click(p, '#confirm-yes');
        await waitFor(p, "document.body.dataset.fivePage==='chat'");
        await waitFor(p, `${q(turns.length)}>=0 && true`);
        for (let i = 0; i < 40 && !turns.length; i++) await sleep(50);
        assert.deepEqual(turns, [prompt], 'exactly the reviewed request reaches the Agent');
        assert.equal(await evaluate(p, "document.getElementById('input').value"), draft, 'the owner\'s draft stays');

        // 4. Back on the card while the Agent works: no word yet, the waiting note; words appear batch by batch by themselves.
        await open(p, CID);
        await textHas(p, '.jc-english-note', '已请 Agent 出 100 个词');
        assert.equal(await text(p, '.jc-learning-progress p'), '这个水平还没有词 · 已学 0 词');
        await sleep(2600);                                   // the 「已发给 Agent」 toast has gone
        await shot('04-waiting');
        const [b1, b2, b3, b4] = batches(hundred);
        assert.equal(backend(state, { t: 'words', level: 'cet6', words: b1 }).added, 25);
        await waitFor(p, "document.querySelector('.jc-learning h2')?.textContent.startsWith('Ambiguous')", 15000);
        await textHas(p, '.jc-english-note', '已请 Agent 出 75 个词');
        for (const b of [b2, b3, b4]) assert.equal(backend(state, { t: 'words', level: 'cet6', words: b }).added, 25);
        await waitFor(p, "!document.querySelector('.jc-english-panel')", 15000);
        assert.equal(await text(p, '.jc-learning-progress p'), '第 1 / 100 · 已学 0 词');
        assert.equal(await text(p, '.jc-learning-goal'), '今天已学 0 词（目标 100）· 大学英语六级（CET-6）');
        assert.ok((await text(p, '.jc-learning-lesson')).includes('模棱两可的'));
        await shot('05-cet6-word');
        // The learning-card swipe works on this card too: left = next word, right = previous.
        const turn = async (x0, x1, word) => {        // as learning-card-swipe.mjs: retry a starved emulator ≤ 3×
          for (let attempt = 1; ; attempt++) {
            const body = await rect(p, '.jc-learning-lesson .codeblock');
            await swipe(p, x0, body.y, x1, body.y + 4, 4, 60);
            try { return await waitFor(p, `document.querySelector('.jc-learning h2')?.textContent.startsWith(${q(word)})`, 2500); }
            catch (error) { if (attempt === 3) throw error; }
          }
        };
        await turn(300, 110, 'Compensate');
        await turn(110, 300, 'Ambiguous');

        // 5. 100 words in a day, then 「再来一组」 asks for the next 100.
        await phoneTap('[data-learn-op=mark]');
        await waitFor(p, "document.querySelector('.jc-learning h2')?.textContent.startsWith('Compensate')");
        assert.equal((backend(state, { t: 'learn', n: 99 }, device)).doneToday, 100);
        await open(p, CID);
        await textHas(p, '.jc-english-note', '今天的 100 个词学完了');
        assert.equal(await text(p, '.jc-learning-goal'), '今天已学 100 词（目标 100）· 大学英语六级（CET-6）');
        assert.ok(await faceHasNoEntry(p), 'no 「水平与每日词数」 entry on the card face (goal met)');
        await shot('06-done-more');
        await phoneTap('[data-learn-op=more]');
        await waitFor(p, "document.getElementById('confirm')?.hidden===false");
        assert.match(await text(p, '#confirm-text'), /出 100 个「大学英语六级（CET-6）」水平的新词/);
        await click(p, '#confirm-no');
        await waitFor(p, "document.getElementById('confirm').hidden");
        await textHas(p, '.jc-learning-goal', '今天已学 100 词（目标 200）');

        // 6. Switch level: GRE words are requested next, learned words stay learned; a custom count is kept.
        await phoneTap('[data-learn-op=menu]');
        await waitFor(p, "!!document.querySelector('.jc-more-dialog[open]')");
        await phoneTap('.jc-more-dialog [data-act=english-settings]');
        await waitFor(p, "!!document.querySelector('.jc-english-dialog[open]')");
        await phoneTap('[data-level=gre]');
        await evaluate(p, "(() => { const i = document.querySelector('.jc-english-custom'); i.value = '37'; i.dispatchEvent(new Event('input')); })()");
        assert.ok(await evaluate(p, "![...document.querySelectorAll('.jc-english-counts [role=radio]')].some(b => b.getAttribute('aria-checked')==='true')"));
        await phoneTap('.jc-english-dialog [data-learn-op=save]');
        await waitFor(p, "!document.querySelector('.jc-english-dialog')");
        assert.equal(await text(p, '.jc-learning-progress p'), '这个水平还没有词 · 已学 100 词');
        await textHas(p, '.jc-english-note', '今天的 37 个词学完了');
        assert.equal(await text(p, '.jc-learning-goal'), '今天已学 100 词（目标 37）· GRE');
        assert.equal(await evaluate(p, "document.getElementById('confirm').hidden"), true, 'goal already met: no request by itself');
        assert.ok(await faceHasNoEntry(p), 'no 「水平与每日词数」 entry on a level without words');
        await shot('07-gre-level');
        await phoneTap('[data-learn-op=more]');
        await waitFor(p, "document.getElementById('confirm')?.hidden===false");
        assert.match(await text(p, '#confirm-text'), /出 37 个「GRE」水平的新词/);
        await click(p, '#confirm-no');
        await waitFor(p, "document.getElementById('confirm').hidden");
        await textHas(p, '.jc-english-note', '「GRE」还没有词，请 Agent 出今天的 37 个。');
        assert.deepEqual(p.problems, []);
        results.push({ scheme, ok: true });
      } finally {
        await p.dispose();
      }
    } finally {
      rmSync(tmp, { recursive: true, force: true });
    }
  }
  console.log('PASS p0388 English level + daily count ' + q(results) + ' shots ' + out);
} finally {
  if (browser) await browser.close();
  if (fake) await fake.stop();
  if (web) await web.stop();
}
