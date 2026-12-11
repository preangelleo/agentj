// R-0071 (chairman 12-09, todo t368): turning on a card that needs third-party data shows ONE small line (「需要下载开源诗词数据
// （约 0.3 MB）」), then plain words — never the host's raw terms (raw.githubusercontent.com addresses, SHA-256 values, the data
// file name, 「没有按钮」, 「卡片拿不到密钥…」) in the visible text. Those terms stay whole inside the row's closed 「详情」 fold, and
// the host still gets the reviewed digest on every enabling tap. Four states on the real web client against fakehost.mjs:
// not installed → (review) → installing → failed (one plain reason + 「重试」, solid Lotion/Noir, never red) → installed.
// 390 px, light + dark, zh and en. Shots (optional): AJ_R0071_SHOTS=<dir>.
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { evaluate, launch, navigate, newPage, rect, shoot, tap, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const q = JSON.stringify;
const json = path => JSON.parse(readFileSync(new URL(path, import.meta.url), 'utf8'));
const dict = { zh: json('../i18n/web.zh.json'), en: json('../i18n/web.en.json') };
const tang = json('../../host/agentj/cardpacks/tang-song-learning/card.json');
const english = json('../../host/agentj/cardpacks/english-word-learning/card.json');
const obsidian = json('../../host/agentj/cardpacks/obsidian/card.json');
const plaza = { id: 'plaza-checklist', name: { zh: '广场清单', en: 'Plaza Checklist' },
  description: { zh: '记录清单进度。', en: 'Track checklist progress.' }, icon: 'checklist', accent: 'windstorm', template: 'checklist' };
// A Plaza learning course with a pinned source: no size known on the phone → the generic one-line note.
const course = { id: 'plaza-course', name: { zh: '广场课程', en: 'Plaza Course' }, description: { zh: '每天一段短文。', en: 'A short text a day.' },
  icon: 'book', accent: 'magic-carpet', template: 'learning', learningSources: [{}] };
const courseTerms = '来自广场：plaza-course v1.0.0（社群 · 待审核）\n学习数据由主机下载并校验 SHA-256：「demo」 (MIT) · raw.githubusercontent.com/demo/texts/' + 'a'.repeat(40) + '/t.json\nSHA-256: ' + 'b'.repeat(64);
// The host's summary_text for the poetry card (jcards_pkg.summary_text), as the phone receives it today.
const terms = {
  zh: ['数据：主机上这张卡自己的文件 lessons.json',
    ...tang.learningSources.map(({ credit, license, repo, commit, path, sha256 }) =>
      `学习数据由主机下载并校验 SHA-256：「${credit}」 (${license}) · raw.githubusercontent.com/${repo}/${commit}/${path}\nSHA-256: ${sha256}`),
    '空白解读可以由你的 Agent 补充并存在主机上。', '学习进度和每日提醒设置存在主机上，只供这台遥控器使用。', '没有按钮',
    '卡片拿不到密钥，按钮只会变成你确认后才发的消息，或调用上面列出的本机服务。'].join('\n'),
  en: ["Data: the card's own file on the host, lessons.json",
    ...tang.learningSources.map(({ credit, license, repo, commit, path, sha256 }) =>
      `The host downloads and verifies the SHA-256 of “${credit}” (${license}) · raw.githubusercontent.com/${repo}/${commit}/${path}\nSHA-256: ${sha256}`),
    'No buttons', 'The card cannot get your keys; a button only becomes a message you confirm, or calls the service listed above.'].join('\n'),
};
const plazaTerms = { zh: '来自广场：plaza-checklist v1.0.0（社群 · 待审核）\n数据：主机上这张卡自己的文件 items.json\n没有按钮',
  en: 'From the plaza: plaza-checklist v1.0.0 (community · pending review)\nData: the card\'s own file on the host, items.json\nNo buttons' };
const DIGEST = '0123456789abcd00', PLAZA_DIGEST = '0123456789abcdef', COURSE_DIGEST = '0123456789abcd11';
// What the visible review must never show (the chairman's screenshot): addresses, hex pins, SHA, the data file, developer lines.
const RAW = [/raw\.githubusercontent/i, /https?:\/\//i, /\b[0-9a-f]{40,64}\b/i, /SHA-?256/i, /lessons\.json/, /items\.json/,
  /没有按钮/, /No buttons/, /拿不到密钥/, /cannot get your keys/i];
const out = process.env.AJ_R0071_SHOTS;
if (out) mkdirSync(out, { recursive: true });
const switchFor = id => `#set-cards-list [data-card=${q(id)}] [role=switch]`;
const rowOf = id => `#set-cards-list [data-card=${q(id)}]`;
let checks = 0;
const ok = (cond, msg) => { assert.ok(cond, msg); checks++; };

async function click(page, selector) {
  await waitFor(page, `document.querySelector(${q(selector)})?.getClientRects().length > 0`);
  await evaluate(page, `document.querySelector(${q(selector)}).scrollIntoView({block:'center',behavior:'instant'})`);
  await waitFor(page, `(() => { const e = document.querySelector(${q(selector)}); if (!e) return false;
    const r = e.getBoundingClientRect(); return e.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)); })()`);
  const { x, y } = await rect(page, selector);
  await tap(page, x, y);
}
const visible = (page, sel) => evaluate(page, `document.querySelector(${q(sel)})?.innerText ?? ''`);
const allText = (page, sel) => evaluate(page, `document.querySelector(${q(sel)})?.textContent ?? ''`);
const clean = (s, what) => { for (const re of RAW) ok(!re.test(s), `${what}: visible text shows ${re} — ${JSON.stringify(s)}`); };
// sRGB relative luminance (WCAG) of a computed rgb()/rgba() string
const lum = c => { const [r, g, b] = c.match(/[\d.]+/g).slice(0, 3).map(Number).map(v => v / 255)
  .map(v => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((m, n) => n - m); return (x + 0.05) / (y + 0.05); };

const web = await startWebServer({ publicDir: process.env.AJ_R0071_PUBLIC });
const host = await startFakeHost();
const browser = await launch();
try {
  for (const language of ['zh', 'en']) {
    const T = dict[language];
    for (const theme of ['light', 'dark']) {
      host.reset();
      host.st.caps = ['jcards1'];
      host.st.prefs = { appearance: { theme, language }, approval: { level: 'standard' } };
      const cards = [tang, english, obsidian, plaza, course].map(card => ({
        id: card.id, name: card.name, desc: card.description, icon: card.icon, accent: card.accent, template: card.template,
        official: card !== plaza && card !== course, on: false, ...(card === plaza || card === course ? { src: 'plaza' } : {}), ...(card.learningSources ? { downloads: true } : {}) }));
      const sets = [];
      let hold = null;            // a pending jcard_set answer (the host still downloading)
      host.st.onApp = async (_c, message, send) => {
        const { t, r, id, on, seen } = message;
        if (t === 'jcard_list') await send({ t: 'jcard_items', r, cards });
        else if (t === 'jcard_perm') {
          const text = id === tang.id ? terms[language] : id === plaza.id ? plazaTerms[language] : id === course.id ? courseTerms : null;
          const digest = id === tang.id ? DIGEST : id === plaza.id ? PLAZA_DIGEST : COURSE_DIGEST;
          await send({ t, r, id, ok: !!text, ...(text ? { text, digest } : {}) });
        } else if (t === 'jcard_set') {
          sets.push({ id, on, seen });
          const answer = good => { const card = cards.find(x => x.id === id); if (good) card.on = on; return send({ t: 'jcard_res', r, id, ok: good, on: card.on }); };
          if (hold) { const h = hold; hold = null; h.resolve(answer); } else await answer(true);
        } else return false;
        return true;
      };
      const page = await newPage(browser, 390, 844, theme, { touch: true, allow: [web.url, host.relay + '/'] });
      const tag = `${language}-${theme}`;
      const snap = async (name, sel) => {
        if (!out) return;
        if (sel) await evaluate(page, `document.querySelector(${q(sel)})?.scrollIntoView({block:'center',behavior:'instant'})`);
        writeFileSync(join(out, `390-${tag}-${name}.png`), await shoot(page));
      };
      try {
        await navigate(page, host.newPairing(web.url + '?lang=' + language));
        await waitState(page, 'awaiting-approval');
        await host.approve();
        await waitState(page, 'ready');
        await evaluate(page, "document.getElementById('phone-env-dismiss')?.click(); if(!document.getElementById('a2hs').hidden) document.getElementById('a2hs-ok').click()");
        await host.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
        await waitFor(page, `document.documentElement.dataset.theme === ${q(theme)}`);
        await click(page, '#setBtn');
        await click(page, '#set-cards-nav');
        await waitFor(page, `document.querySelectorAll('#set-cards-list [role=switch]').length === ${cards.length}`);
        const dialog = "Array.from(document.querySelectorAll('[aria-modal=true],dialog[open]')).some(e=>e.id!=='settings' && e.getClientRects().length)";
        const row = rowOf(tang.id), sw = switchFor(tang.id), src = row + ' .jc-src';

        // 1 · not installed: one small line under the description, nothing else; cards without downloads have none.
        await evaluate(page, `document.querySelector(${q(row)}).scrollIntoView({block:'center',behavior:'instant'})`);
        ok(await visible(page, row + ' .jc-need') === T['r0071.needPoetry'], `${tag}: the poetry row says ${T['r0071.needPoetry']}`);
        ok(await evaluate(page, `document.querySelectorAll(${q(row + ' .jc-need')}).length`) === 1, `${tag}: exactly one note line`);
        for (const id of [english.id, obsidian.id, plaza.id])
          ok(!await evaluate(page, `!!document.querySelector(${q(rowOf(id) + ' .jc-need')})`), `${tag}: ${id} has no download note`);
        clean(await visible(page, row), `${tag} not installed`);
        await snap('1-not-installed', row);

        // 2 · first tap: plain words + a closed 「详情」 holding the host's full terms; nothing enabled, no dialog.
        await click(page, sw);
        await waitFor(page, `(document.querySelector(${q(src)})?.innerText || '').includes(${q(T['r0071.leadDl'])})
          && document.querySelector(${q(sw)})?.matches('[aria-checked="false"]:not(:disabled)')`);
        ok(sets.length === 0, `${tag}: the review alone writes nothing`);
        ok(!await evaluate(page, dialog), `${tag}: no dialog`);
        clean(await visible(page, src), `${tag} review`);
        ok((await allText(page, src + ' details')).includes(terms[language]), `${tag}: the full host terms stay in 详情`);
        ok(await evaluate(page, `document.querySelector(${q(src + ' details')})?.open === false`), `${tag}: 详情 starts closed`);
        ok(await visible(page, src + ' details summary') === T['p332.details'], `${tag}: the fold is labelled ${T['p332.details']}`);
        ok(await evaluate(page, `document.querySelector(${q(src + ' details summary')}).getBoundingClientRect().height >= 44`), `${tag}: 详情 ≥ 44 px`);
        await snap('2-review', row);
        await click(page, src + ' details summary');
        await waitFor(page, `document.querySelector(${q(src + ' details')})?.open === true`);
        ok((await visible(page, src + ' details')).includes('raw.githubusercontent.com/'), `${tag}: an opened 详情 shows the addresses`);
        await snap('2b-details', src + ' details');
        await click(page, src + ' details summary');
        await waitFor(page, `document.querySelector(${q(src + ' details')})?.open === false`);

        // 3 · second tap: installing (the host is still downloading); the switch is busy, the words say so.
        hold = Promise.withResolvers();
        const pending = hold.promise;
        await click(page, sw);
        const answer = await pending;
        await waitFor(page, `(document.querySelector(${q(src)})?.innerText || '').includes(${q(T['r0071.installing'])})
          && document.querySelector(${q(sw)})?.disabled`);
        ok(sets.length === 1 && sets[0].seen === DIGEST && sets[0].on === true, `${tag}: the enabling tap carries the reviewed digest`);
        clean(await visible(page, src), `${tag} installing`);
        await snap('3-installing', row);

        // 4 · failed: one plain reason + 「重试」, solid Lotion / Noir fill (never red), no toast.
        await answer(false);
        const retry = src + ' .jc-src-retry';
        await waitFor(page, `(document.querySelector(${q(src)})?.innerText || '').includes(${q(T['r0071.failed'])})
          && !!document.querySelector(${q(retry)}) && document.querySelector(${q(sw)})?.matches('[aria-checked="false"]:not(:disabled)')`);
        ok(await visible(page, retry) === T['p295.ct.retry'], `${tag}: the button says ${T['p295.ct.retry']}`);
        clean(await visible(page, src), `${tag} failed`);
        ok((await allText(page, src + ' details')).includes(terms[language]), `${tag}: terms still in 详情 after a failure`);
        const paint = await evaluate(page, `(() => { const s = getComputedStyle(document.querySelector(${q(retry)}));
          const r = document.querySelector(${q(retry)}).getBoundingClientRect(); return { bg: s.backgroundColor, fg: s.color, h: r.height }; })()`);
        const [br, bg, bb, ba = 1] = paint.bg.match(/[\d.]+/g).map(Number);
        ok(Number(ba) === 1, `${tag}: retry is a solid fill (${paint.bg})`);
        ok(Math.max(br, bg, bb) - Math.min(br, bg, bb) <= 16, `${tag}: retry fill is Lotion / Noir, not a colour (${paint.bg})`);
        ok(ratio(paint.bg, paint.fg) >= 4.5, `${tag}: retry text contrast ${ratio(paint.bg, paint.fg).toFixed(2)} ≥ 4.5`);
        ok(paint.h >= 44, `${tag}: retry ≥ 44 px (${paint.h})`);
        ok(!await evaluate(page, "!!document.querySelector('#toast.on')"), `${tag}: no toast on top of the inline reason`);
        await snap('4-failed', row);

        // 5 · 「重试」 = the same reviewed tap again → installed: switch on, note and review gone.
        await click(page, retry);
        await waitFor(page, `document.querySelector(${q(sw)})?.matches('[aria-checked="true"]:not(:disabled)')`);
        ok(sets.length === 2 && sets[1].seen === DIGEST && sets[1].on === true, `${tag}: 重试 sends the reviewed digest again`);
        await waitFor(page, `!document.querySelector(${q(row + ' .jc-need')}) && !document.querySelector(${q(src)})`);
        await snap('5-installed', row);

        // Plaza card without downloads: plain words too; its capability summary lives in 详情.
        const pSrc = rowOf(plaza.id) + ' .jc-src';
        await click(page, switchFor(plaza.id));
        await waitFor(page, `(document.querySelector(${q(pSrc)})?.innerText || '').includes(${q(T['r0071.leadPlaza'])})`);
        clean(await visible(page, pSrc), `${tag} plaza review`);
        ok((await allText(page, pSrc + ' details')).includes(plazaTerms[language]), `${tag}: plaza terms in 详情`);
        await snap('6-plaza-review', rowOf(plaza.id));
        await click(page, switchFor(plaza.id));
        await waitFor(page, `document.querySelector(${q(switchFor(plaza.id))})?.matches('[aria-checked="true"]:not(:disabled)')`);
        ok(sets.at(-1).id === plaza.id && sets.at(-1).seen === PLAZA_DIGEST, `${tag}: plaza enable carries its digest`);
        ok(!await evaluate(page, dialog), `${tag}: still no dialog`);

        // Plaza course with a download: the generic note (no size) and the Plaza + download words.
        const cRow = rowOf(course.id), cSrc = cRow + ' .jc-src';
        await evaluate(page, `document.querySelector(${q(cRow)}).scrollIntoView({block:'center',behavior:'instant'})`);
        ok(await visible(page, cRow + ' .jc-need') === T['r0071.need'], `${tag}: the course row says ${T['r0071.need']}`);
        await click(page, switchFor(course.id));
        await waitFor(page, `(document.querySelector(${q(cSrc)})?.innerText || '').includes(${q(T['r0071.leadPlazaDl'])})`);
        clean(await visible(page, cSrc), `${tag} plaza course review`);
        ok((await allText(page, cSrc + ' details')).includes(courseTerms), `${tag}: course terms in 详情`);
        await snap('7-plaza-course-review', cRow);
        await click(page, switchFor(course.id));
        await waitFor(page, `document.querySelector(${q(switchFor(course.id))})?.matches('[aria-checked="true"]:not(:disabled)')`);
        ok(sets.at(-1).id === course.id && sets.at(-1).seen === COURSE_DIGEST, `${tag}: course enable carries its digest`);
        assert.deepEqual(page.problems, []);
        console.log(`PASS ${tag}: one-line note, plain review, terms in 详情, installing, failed + 重试, installed`);
      } finally {
        await page.dispose();
      }
    }
  }
  console.log(`R0071 PASS ${checks} checks: 390 px zh/en × light/dark`);
} finally {
  await browser.close();
  await host.stop();
  await web.stop();
}
