// Replay real paired history pushes through the default chat, without opening activity.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { writeFileSync } from 'node:fs';
import { delimiter, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { evaluate, launch, navigate, newPage, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const host = process.env.TCC_HOST || fileURLToPath(new URL('../../host', import.meta.url));
const capture = fileURLToPath(new URL('./tcc-chat-host.py', import.meta.url));
const [waiting, cleared] = JSON.parse(execFileSync(process.env.PYTHON || 'python3', ['-B', capture], {
  cwd: host, env: {...process.env, PYTHONPATH: [host, join(host, 'tests')].join(delimiter)}
}));
const text = waiting.turn.reply.text;
assert.match(text, /请在电脑上确认允许 Agent J 访问「下载」文件夹/);
const web = await startWebServer(), fake = await startFakeHost(), browser = await launch();
try {
  for (const width of [390, 1440]) for (const theme of ['light', 'dark']) {
    fake.reset();
    fake.st.epoch = waiting.epoch;
    fake.st.platform = 'darwin';
    fake.st.prefs = {appearance: {theme, language: 'zh'}};
    const p = await newPage(browser, width, 844, theme, {allow: [web.url, fake.relay + '/'], touch: width === 390});
    try {
      await navigate(p, fake.newPairing(web.url + '?lang=zh'));
      await waitState(p, 'awaiting-approval');
      await fake.approve();
      await waitState(p, 'ready');
      fake.st.turns = [waiting.turn];
      await fake.send(waiting);
      await waitFor(p, `import('./js/snap.js').then(s => s.S.hist.last === ${waiting.turn.id})`);
      const state = await evaluate(p, `(async () => {
        await document.fonts.ready;
        await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
        const words = document.querySelector('#chat-view #words');
        const range = document.createRange();
        range.selectNodeContents(words);
        const lines = [...range.getClientRects()].filter(r => r.width && r.height);
        return {view: document.body.dataset.view, activityHidden: document.querySelector('#silent').hidden,
          text: words.innerText.trim(), visible: words.checkVisibility({opacityProperty:true,visibilityProperty:true})
            && lines.length > 0 && lines.every(r => r.top >= 0 && r.bottom <= innerHeight && r.left >= 0 &&
              r.right <= innerWidth && words.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)))};
      })()`);
      if (process.env.TCC_SHOTS) {
        const {data} = await p.send('Page.captureScreenshot', {format:'png'});
        writeFileSync(join(process.env.TCC_SHOTS, `chat-${width}-${theme}.json`),
          JSON.stringify({width, theme, ...state, pngBase64:data}) + '\n', {mode:0o600});
      }
      assert.deepEqual(state, {view:'chat', activityHidden:true, text, visible:true});
      assert.equal(cleared.turn.id, waiting.turn.id);
      assert.deepEqual(cleared.turn.card, {});
      assert.doesNotMatch(cleared.turn.reply.text, /允许|已授权/);
      fake.st.turns = [cleared.turn];
      await fake.send(cleared);
      await waitFor(p, `!document.querySelector('#words').innerText.includes(${JSON.stringify(text)})`);
      console.log('PASS tcc-chat', width, theme, 'visible while waiting, cleared on return');
    } finally { await p.dispose(); }
  }
} finally {
  await browser.close();
  await fake.stop();
  await web.stop();
}
