// vr-0335-integ1-1225: going through the waiting messages, 「已发送」 of one answer never lies over the buttons of the next one.
//   node web/test/vr0335-sent-toast.mjs     (pictures: $VR1224_OUT)
import { world, suite, waitBadge, onPage, toast, openList, row, answer, shot, clean, evaluate, waitFor, sleep, assert } from './vr1224-lib.mjs';
import { readFileSync } from 'node:fs';

const W = await world(), S = suite();
const dict = (l) => JSON.parse(readFileSync(new URL(`../i18n/web.${l}.json`, import.meta.url)));
const Q = { zh: [['周报今天发出去吗？', '发出', '先不发'], ['出差订哪一班高铁？', '早班', '晚班']], en: [['Send the weekly report today?', 'Send', 'Not yet'], ['Which train should I book?', 'Morning', 'Evening']] };
const ask = (q) => W.add(`${q[0]}\n\n[${q[1]}](reply:${q[1]}) · [${q[2]}](reply:${q[2]})`);
/** The notices that are up, and the answer buttons each of them lies over. */
const up = (p) => evaluate(p, `['toast','notice-fifo'].map(i=>document.getElementById(i)).filter(n=>n&&n.classList.contains('on')).map(n=>{const a=n.getBoundingClientRect();
  return{text:n.querySelector('.nt-body')?.textContent,over:[...document.querySelectorAll('#words button.rbtn')].filter(b=>{const r=b.getBoundingClientRect();return r.width&&r.left<a.right&&r.right>a.left&&r.top<a.bottom&&r.bottom>a.top}).map(b=>b.textContent)}})`);

for (const [lang, theme, width] of [['zh', 'light', 390], ['en', 'dark', 390], ['zh', 'dark', 1024], ['en', 'light', 1024]]) {
  const tag = `${lang}-${theme}-${width}`, d = dict(lang), [one, two] = Q[lang], sent = d['p368.sent'].replace('{say}', one[1]);
  await S.check(`${tag}: the next message opens with nothing over it`, async () => {
    await W.reset();
    const p = await W.open({ lang, theme, width }), first = await ask(one); await ask(two); await W.add('…');
    await waitBadge(p, 2); await openList(p); await row(p, first); await onPage(p, one[0]);
    await answer(p, one[1]);
    await toast(p, sent);                                                    // he is told
    await onPage(p, two[0]); await sleep(350);                               // the notice's own fade
    const now = await up(p); await shot(p, `sent-${tag}`);
    assert.deepEqual(now, []);
    clean(p);
  });
}
await S.check('an answer outside the walk keeps its notice, and a notice about something else stays through the walk', async () => {
  await W.reset();
  const p = await W.open({ lang: 'zh' }), [one, two] = Q.zh, first = await ask(one); await ask(two);
  await waitBadge(p, 2); await answer(p, two[1]); await sleep(900);
  assert.equal((await up(p)).length, 1);
  await sleep(2200); await ask(two); await waitBadge(p, 2);
  await openList(p); await row(p, first); await onPage(p, one[0]);
  await answer(p, one[1]); await waitFor(p, `document.querySelector('#toast').classList.contains('on')&&document.querySelector('#toast .nt-body')?.textContent.includes('已发送')`);   // up now, not left over from the first answer
  await evaluate(p, `import(performance.getEntriesByType('resource').map(e=>e.name).find(n=>/\\/js\\/ui\\.js/.test(n))||'/js/ui.js').then(m=>{m.toast('另一件事',6000,'warn');return true})`);
  await toast(p, '另一件事');
  await onPage(p, two[0]); await sleep(350);
  assert.deepEqual((await up(p)).map((n) => n.text), ['另一件事']);
});
await W.stop(); S.end();
