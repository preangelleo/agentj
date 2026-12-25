// vr-cloud-pending-cards-1224: the whole way in a real browser. 30 messages, 4 of them ask for something → the icon says 4 →
// the list → one by one, the next opens itself → the newest page and the ordinary icon. A new message on the way does not
// take the screen; the page number ends the walk and keeps the rest.
//   node web/test/vr1224-path.mjs [zh|en] [light|dark] [390|1024]     (no arguments = all eight)
import { world, suite, click, badge, waitBadge, onPage, words, toast, rowsOf, openList, row, answer, pageNumber, settledSays, shot, clean, seen, evaluate, waitFor, sleep, assert } from './vr1224-lib.mjs';
import { readFileSync } from 'node:fs';

const [L, T, V] = process.argv.slice(2), W = await world(), S = suite();
const dict = { zh: JSON.parse(readFileSync(new URL('../i18n/web.zh.json', import.meta.url))), en: JSON.parse(readFileSync(new URL('../i18n/web.en.json', import.meta.url))) };
const ASK = {
  zh: { 4: ['周报今天发出去吗？', '发出', '先不发'], 11: ['出差订哪一班高铁？', '早班', '晚班'], 19: ['旧日志要不要清理？', '清理', '留着'], 26: ['新图标用哪一版？', '第一版', '第二版'] },
  en: { 4: ['Send the weekly report today?', 'Send', 'Not yet'], 11: ['Which train should I book?', 'Morning', 'Evening'], 19: ['Clear the old logs?', 'Clear', 'Keep'], 26: ['Which icon do you want?', 'First', 'Second'] },
};
const line = { zh: (n) => `第 ${n} 条报告：整理完了，没有要你定的。`, en: (n) => `Report ${n}: finished, nothing to decide.` };

async function thirty(lang) {
  const ids = [];
  for (let n = 1; n <= 30; n++) {
    const a = ASK[lang][n];
    const id = await W.add(a ? `${lang === 'zh' ? '都准备好了。' : 'All ready.'}\n\n${a[0]}\n\n[${a[1]}](reply:${a[1]}) · [${a[2]}](reply:${a[2]})` : line[lang](n));
    if (a) ids.push(id);
  }
  return ids;
}

for (const lang of ['zh', 'en']) for (const theme of ['light', 'dark']) for (const width of [390, 1024]) {
  if ((L && L !== lang) || (T && T !== theme) || (V && Number(V) !== width)) continue;
  const tag = `${lang}-${theme}-${width}`, t = (k, v = {}) => dict[lang][k].replace(/\{(\w+)\}/g, (_, x) => v[x]);
  await S.check(`${tag}: 30 messages, 4 waiting, answered one by one`, async () => {
    await W.reset();
    const p = await W.open({ lang, theme, width }), A = ASK[lang], keys = Object.keys(A);
    await onPage(p, '').catch(() => {});
    assert.equal(await badge(p), null, 'nothing waits: the ordinary icon');
    const ids = await thirty(lang);
    await onPage(p, line[lang](30)); await waitBadge(p, 4); await shot(p, `${tag}-1-icon`);
    assert.equal(await evaluate(p, seen('webReportBtn')), false);
    assert.equal(await evaluate(p, `document.getElementById('pendCardsBtn').getAttribute('aria-label')`), t('pend.btn', { n: 4 }));
    // the same place and size as the ordinary icon
    const box = (id) => evaluate(p, `(()=>{const r=document.getElementById(${JSON.stringify(id)}).getBoundingClientRect();return[r.x,r.y,r.width,r.height].map(Math.round)})()`);
    const at = await box('pendCardsBtn');
    await openList(p);
    assert.deepEqual((await rowsOf(p)).map((x) => [x.id, x.title]), ids.map((id, n) => [String(id), A[keys[n]][0]]), 'the longest wait first');
    assert.equal(await evaluate(p, `document.getElementById('pendTitle').textContent`), t('pend.title', { n: 4 }));
    const small = await evaluate(p, `[...document.querySelectorAll('#pendMenu button')].filter(b=>b.getClientRects().length).map(b=>{const r=b.getBoundingClientRect();return[b.className,Math.round(r.width),Math.round(r.height),r.left>=0&&r.right<=innerWidth]}).filter(x=>x[2]<44||x[1]<44||!x[3])`);
    assert.deepEqual(small, [], 'every control is at least 44 px and inside the screen');
    await shot(p, `${tag}-2-list`);
    await row(p, ids[0]);
    await onPage(p, A[4][0]);
    assert.equal(await evaluate(p, `document.getElementById('pendMenu').hidden`), true);
    await shot(p, `${tag}-3-jumped`);
    await answer(p, A[4][1]);
    await onPage(p, A[11][0]); await waitBadge(p, 3);                        // by itself
    await shot(p, `${tag}-4-next`);
    await W.add(line[lang](31)); await W.add(line[lang](32)); await sleep(900);
    assert.ok((await words(p)).includes(A[11][0]), 'a new message does not take the screen');
    await answer(p, A[11][2]); await onPage(p, A[19][0]); await waitBadge(p, 2);
    await answer(p, A[19][1]); await onPage(p, A[26][0]); await waitBadge(p, 1);
    await answer(p, A[26][1]);
    await toast(p, t('pend.allDone')); await waitBadge(p, null);
    assert.equal(await evaluate(p, seen('webReportBtn')), true, 'the ordinary icon again');
    assert.deepEqual(await box('webReportBtn'), at, 'nothing moved');
    await waitFor(p, `document.getElementById('omText').textContent.includes(${JSON.stringify(A[26][1])})`);      // the newest page: his own last answer
    await shot(p, `${tag}-5-done`); await sleep(2300); await shot(p, `${tag}-6-plain`);
    const v = await settledSays(W, 4);
    assert.deepEqual(v.got.map((x) => x.split('\n').at(-1)), [A[4][1], A[11][2], A[19][1], A[26][1]]);
    assert.deepEqual(v.list.items, []);
    assert.deepEqual(W.fake.st.says.map((m) => [m.reply_to, m.text, Object.keys(m).filter((k) => !['t', 'sid', 'ts'].includes(k)).sort().join()]),
      ids.map((id, n) => [id, [A[4][1], A[11][2], A[19][1], A[26][1]][n], 'pend,reply_to,text']), 'the words and the quote are what a tap always sent');
    clean(p);
  });
  await S.check(`${tag}: the page number leaves the walk, the rest stays`, async () => {
    await W.reset();
    const p = await W.open({ lang, theme, width }), A = ASK[lang], ids = await thirty(lang);
    await waitBadge(p, 4); await openList(p); await row(p, ids[0]); await onPage(p, A[4][0]);
    await answer(p, A[4][1]); await onPage(p, A[11][0]);
    await pageNumber(p);
    await waitFor(p, `document.getElementById('omText').textContent.includes(${JSON.stringify(A[4][1])})`);
    await waitBadge(p, 3);
    await W.op('ctl', { req: { op: 'done', ids: [ids[1]] } });                 // settled elsewhere: nothing jumps any more
    await waitBadge(p, 2); await sleep(900);
    assert.ok((await evaluate(p, `document.getElementById('omText').textContent`)).includes(A[4][1]));
    await openList(p); await row(p, ids[2]); await onPage(p, A[19][0]);       // and it can be taken up again
    await answer(p, A[19][1]); await onPage(p, A[26][0]);
    clean(p);
  });
}
await W.stop(); S.end();
