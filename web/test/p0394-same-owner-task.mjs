// 0394 (reply lost, REPORT-0394-replaced-reply-lost-1204 §2): a task sent by the same owner's other device (source
// k=task, via=same-owner) is answered by the main Agent. Its finished reply stays in the main chat like an
// agent/same-owner reply (ADR-P0331) — without the task wording, with no new page element; a task from anyone else, a
// silent one or one without a reply stays in Background activity only.
// zh × dark / light at 390×844. Env: AJ_P0394_SHOTS (default reports/qa/p0394/) / AJ_P0394_TAG / AJ_P0394_PUBLIC /
// AJ_P0394_EXPECT_FAIL=1 (negative control on the pre-fix public).
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitFor, waitState, evaluate, shoot, sleep } from './browser.mjs';

const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const OUT = process.env.AJ_P0394_SHOTS || join(ROOT, 'reports/qa/p0394');
const TAG = process.env.AJ_P0394_TAG || 'after';
const EXPECT_FAIL = process.env.AJ_P0394_EXPECT_FAIL === '1';
const TASK = '把书房电脑上的周报草稿整理成三点';
const REPLY = '周报整理好了：一、官网改版上线；二、客服回复时间缩短到两小时内；三、下周开始做订阅页。';
const OTHER = '朋友的主机派来的任务已经处理。';
const QUIET = '这条是静默回合的内部说明。';

export async function runP0394SameOwnerTask() {
  mkdirSync(OUT, { recursive: true });
  const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*', ...(process.env.AJ_P0394_PUBLIC ? { publicDir: process.env.AJ_P0394_PUBLIC } : {}) });
  const fake = await startFakeHost();
  const B = await launch();
  const url = web.url.replace('127.0.0.1', 'localhost');
  const failures = [];
  try {
    for (const theme of ['dark', 'light']) {
      fake.reset();
      fake.st.prefs = { appearance: { language: 'zh', theme }, voice: { speak_replies: false, wake_enabled: false }, agent: { session_mode: 'shared' } };
      const p = await newPage(B, 390, 844, theme, { touch: true, allow: [url, fake.relay + '/'] });
      try {
        await navigate(p, fake.newPairing(url + '?lang=zh')); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
        await evaluate(p, "for(const id of ['phone-env-dismiss','a2hs-ok','confirm-no']){const b=document.getElementById(id);if(b?.offsetParent)b.click()}");
        await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
        await fake.addTurn({ k: 'phone', dev: fake.devs.at(-1).id, name: '你', text: '今天先看一下周报' }, '好的，周报我来跟。');
        await fake.addTurn({ k: 'task', text: '别处派来的任务' }, OTHER);                                  // not same-owner
        await fake.addTurn({ k: 'task', via: 'same-owner', text: '静默任务' }, '', 'done', null, { silentReply: QUIET });   // silent
        await fake.addTurn({ k: 'task', via: 'same-owner', text: '没有回复的任务' }, '');                      // no reply
        await fake.addTurn({ k: 'task', via: 'same-owner', text: TASK }, REPLY);                            // the one that must show
        await sleep(1200);
        const seen = await evaluate(p, `(()=>{const w=document.getElementById('words').textContent,all=document.getElementById('rm')?.textContent||'';return {reply:w.includes(${JSON.stringify(REPLY.slice(0, 12))}),task:all.includes(${JSON.stringify(TASK)}),other:all.includes(${JSON.stringify(OTHER)}),quiet:all.includes(${JSON.stringify(QUIET)})}})()`);
        writeFileSync(join(OUT, `${TAG}-13-same-owner-task-reply-390-${theme}.png`), await shoot(p, ''));
        try {
          assert.equal(seen.reply, true, `${theme}: the same-owner task's finished reply is the page in the main chat`);
          assert.equal(seen.task, false, `${theme}: the task wording is not shown with it`);
        } catch (e) { if (!EXPECT_FAIL) throw e; failures.push(e.message.split('\n')[0]); }
        assert.equal(seen.other, false, `${theme}: a task that is not same-owner stays out of the main chat`);
        assert.equal(seen.quiet, false, `${theme}: a silent same-owner task stays out of the main chat`);
      } finally { await p.dispose(); }
    }
  } finally { await B.close(); await fake.stop(); await web.stop(); }
  if (EXPECT_FAIL) {
    assert.ok(failures.length, 'negative control: the pre-fix public must not show the reply');
    console.log('NEGATIVE CONTROL OK —', failures.length, 'failing views, e.g.', failures[0]);
  }
  console.log(`p0394-same-owner-task ${TAG} OK → ${OUT}`);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) await runP0394SameOwnerTask();
