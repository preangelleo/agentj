// 0.31.18 code:run-label-inline-0318 (chairman 12-14 14:14 on M1, second miss): a real paired page, the chairman's reply shape.
// The host label ENDS a longer paragraph right above a `bash` block → 「执行」 shows; words after the label → none; a turn that
// quotes the owner → none. The page is fed the raw reply (no host rewrite), so this proves the page rule on its own.
//   node test/p0318-run-label.mjs                                         → this build (expected green), shots
//   AJ_P0318R_PUBLIC=<base public/> P0318R_TAG=before node test/p0318-run-label.mjs → the base build (expected red), shots
import assert from 'node:assert/strict';
import {mkdirSync, writeFileSync} from 'node:fs';
import {join} from 'node:path';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch, newPage, navigate, waitState, waitFor, evaluate, shoot} from './browser.mjs';

const TAG = process.env.P0318R_TAG || 'after';
const OUT = join(process.env.P0318R_OUT || 'reports/qa/p0318-run-label', TAG);
const CMD = 'install -m 644 ~/work/pipeline/launchd/net.acmestudio.bili-weekly.plist ~/Library/LaunchAgents/';
const fence = (c) => '```bash\n' + c + '\n```';
const TEXT = {
  zh: {
    ask: '回收站和待办都处理了吗？',
    shot: '拦截的原因是：往系统里加一个开机常驻的定时任务，算是改动系统的操作，需要您本人同意。要加载的话，在 Agent J 主机上运行：',
    after: '您也可以直接回我「加载」，我再试一次。',
    trailing: '要看日志的话，在 Agent J 主机上运行：然后把输出发给我。',
    quoteAsk: '你上次说的那条命令是什么？',
  },
  en: {
    ask: 'Did you handle the bin and the todo?',
    shot: 'Adding a login-time scheduled task changes the system, so it needs your consent. To load it, run it on the Agent J host:',
    after: 'Or just reply "load" and I will try again.',
    trailing: 'For the log, run it on the Agent J host: then send me the output.',
    quoteAsk: 'What was that command you mentioned?',
  },
};
const web = await startWebServer({port: 0, ...(process.env.AJ_P0318R_PUBLIC ? {publicDir: process.env.AJ_P0318R_PUBLIC} : {})});
const host = await startFakeHost(), browser = await launch();
mkdirSync(OUT, {recursive: true});
const fails = [], cases = [];
try {
  for (const lang of ['zh', 'en']) for (const theme of ['light', 'dark']) {
    const T = TEXT[lang], name = `${lang}-${theme}-390`;
    host.reset();
    host.st.prefs = {appearance: {theme, language: lang}};
    const page = await newPage(browser, 390, 844, theme, {touch: true, allow: [web.url, host.relay + '/']});
    try {
      await navigate(page, host.newPairing(web.url + '?lang=' + lang));
      await waitState(page, 'awaiting-approval');
      await host.approve();
      await waitState(page, 'ready');
      await evaluate(page, "if (!document.getElementById('a2hs').hidden) document.getElementById('a2hs-ok').click(); document.querySelector('#phone-env-dismiss')?.click()");
      await evaluate(page, "import('./js/settings.js').then(m => m.applyThemeLocal(" + JSON.stringify(theme) + "))");
      const blocks = "Array.from(document.querySelectorAll('#words .codeblock'), b => !!b.querySelector('.bar .runbtn'))";
      await host.addTurn({k: 'phone', dev: host.devs[0].id, text: T.ask},
        [T.shot, fence(CMD), T.after, T.trailing, fence('tail -n 50 ~/Library/Logs/acmestudio-weekly.log')].join('\n\n'));
      await waitFor(page, "document.querySelectorAll('#words .codeblock').length === 2");
      await evaluate(page, 'document.fonts.ready.then(() => true)');
      await new Promise((r) => setTimeout(r, 400));
      const rows = await evaluate(page, blocks);
      await evaluate(page, "document.querySelectorAll('.toast,#toast').forEach(n => n.style.visibility = 'hidden'); document.querySelector('#words .codeblock').scrollIntoView({block: 'center'})");
      await new Promise((r) => setTimeout(r, 300));
      writeFileSync(join(OUT, `run-label-${name}.png`), await shoot(page));
      await host.addTurn({k: 'phone', dev: host.devs[0].id, text: T.quoteAsk, quote: {id: host.st.turns.at(-1).id}}, [T.shot, fence(CMD)].join('\n\n'));
      await waitFor(page, "document.querySelectorAll('#words .codeblock').length === 1");
      await new Promise((r) => setTimeout(r, 400));
      rows.push(...await evaluate(page, blocks));
      const want = [true, false, false];
      const ok = JSON.stringify(rows) === JSON.stringify(want);
      if (!ok) fails.push(`${name}: run buttons ${JSON.stringify(rows)} want ${JSON.stringify(want)}`);
      await evaluate(page, "document.querySelectorAll('.toast,#toast').forEach(n => n.style.visibility = 'hidden'); document.querySelector('#words .codeblock').scrollIntoView({block: 'center'})");
      await new Promise((r) => setTimeout(r, 300));
      writeFileSync(join(OUT, `run-label-${name}-quoted.png`), await shoot(page));
      cases.push({name, rows, ok});
    } finally { await page.dispose(); }
  }
} finally {
  await browser.close(); await host.stop(); await web.stop();
}
writeFileSync(join(OUT, 'cases.json'), JSON.stringify(cases, null, 2));
for (const f of fails) console.log('FAIL', f);
console.log(`p0318-run-label ${TAG}: ${cases.length - fails.length}/${cases.length} cases; shots → ${OUT}`);
assert.deepEqual(fails, []);
