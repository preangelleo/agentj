import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { evaluate, launch, navigate, newPage, shoot, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const baseline = process.env.TRIGGER_BASELINE_PUBLIC;
const out = process.env.TRIGGER_TEST_OUT || join(process.env.OLARES_RUN_OUT || 'reports/qa/r0075', baseline ? 'before' : 'after');
const fake = await startFakeHost();
const web = await startWebServer(baseline ? { publicDir: baseline } : {});
const browser = await launch();
const hookA = 'a'.repeat(22), hookB = 'b'.repeat(22);
const heartbeatPrompt = 'Read the private calendar checklist';
const webhookBody = 'Webhook body says calendar details';
const trigger = (kind, ref, reason) => ({ kind, ref, reason });
const displays = [
  { kind: 'heartbeat', source: { k: 'agent', via: 'heartbeat', text: heartbeatPrompt, trigger: { kind: 'heartbeat', reasons: ['daily_schedule', 'todo_due', heartbeatPrompt] } }, reply: 'Calendar reviewed' },
  { kind: 'native', source: { k: 'sys', trigger: trigger('scheduled_task', 'calendar-morning', 'native') }, reply: 'Calendar import complete' },
  { kind: 'scheduled', source: { k: 'task', name: 'Calendar import', trigger: trigger('scheduled_task', 'calendar-evening', 'catch_up') }, reply: 'Evening calendar complete' },
  { kind: 'hook', source: { k: 'agent', via: 'hook', name: 'Calendar update', text: webhookBody, trigger: { ...trigger('webhook', hookB, 'event'), url: 'https://invalid.test/url-token' } }, reply: 'New calendar event' },
  { kind: 'removed', source: { k: 'agent', via: 'hook', name: 'Former calendar hook', trigger: trigger('webhook', 'c'.repeat(22), 'event') }, reply: 'Calendar now has another route' },
  { kind: 'old', source: { k: 'agent', via: 'hook', name: 'Previous calendar hook' }, reply: 'Earlier update' },
];
const hook = (id, name) => ({ id, name, preset: 'callback', life: 'resident', auth: 'token', state: 'active', enabled: true, target: 'main', ttl: 0 });
const task = (id, title) => ({ id, title: { zh: title, en: title }, schedule: '0 8 * * *', enabled: true, mode: 'normal' });
const result = (field, row) => `document.querySelector('#silentList > details[data-id="${row}"] ${field}')`;
const why = '.notification-trigger';
const whyOpen = (id) => `document.querySelector('#silentList > details[data-id="${id}"]').open=true;${result(why + ' > summary', id)}?.click()`;
const openBackground = "document.getElementById('slashBtn').click();document.getElementById('backgroundCommandEntry').click()";
const closeSettings = "import('./js/settings.js').then(m => m.close())";
const errors = [];
mkdirSync(out, { recursive: true });

try {
  for (const width of [390, 1440]) for (const theme of ['light', 'dark']) {
    const label = `${width}-${theme}`;
    const language = theme === 'light' ? 'zh' : 'en';
    fake.reset();
    fake.st.extraCaps = ['hooks1'];
    fake.st.prefs = { appearance: { language, theme }, heartbeat: { enabled: true } };
    let hookName = 'Calendar update';
    fake.st.onApp = async (_conn, m, send) => {
      if (m.t === 'hook_list') {
        await send({ t: 'hook_list_res', r: m.r, ok: true, hooks: [hook(hookA, 'Calendar update'), hook(hookB, hookName)], recent: [] });
        return true;
      }
      if (m.t === 'task_list') {
        await send({ t: 'tasks', r: m.r, items: [task('calendar-evening', 'Calendar import'), task('calendar-morning', 'Calendar import')], more: false });
        return true;
      }
      return false;
    };
    const p = await newPage(browser, width, 844, theme, { touch: width === 390, allow: [web.url, fake.relay + '/'] });
    try {
      await navigate(p, fake.newPairing(web.url + '?lang=' + language));
      await waitState(p, 'awaiting-approval');
      await fake.approve();
      await waitState(p, 'ready');
      await evaluate(p, "document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click()");
      await waitFor(p, `document.documentElement.dataset.theme === '${theme}'`);
      const light = theme === 'light';
      await fake.send(light ? { t: 'theme', v: 1, id: 'qa-light', colors: { menu: {
        background: '#faf9f5', panel: '#f0eee6', text: '#141414', accent: '#141414', line: '#e3dacc',
      } } } : { t: 'theme', v: 1, factory: 'robots' });
      await waitFor(p, `getComputedStyle(document.documentElement).getPropertyValue('--menu-bg').trim() === '${light ? '#faf9f5' : '#2c2b26'}'`);
      const ids = {};
      for (const item of displays) ids[item.kind] = (await fake.addTurn(item.source, item.reply)).id;
      const owner = await fake.addTurn({ k: 'phone', text: 'Check my calendar', via: 'hook', trigger: trigger('webhook', hookB, 'event') }, 'I will check');
      await waitFor(p, "document.getElementById('words').textContent.includes('I will check')");
      assert.equal(await evaluate(p, `document.querySelector('#omSourceDetail ${why}') === null`), true, 'owner messages cannot acquire a trigger');
      await evaluate(p, openBackground);
      await waitFor(p, `!!${result('summary', ids.native)}`);
      assert.equal(await evaluate(p, `document.querySelector('#silentList > details[data-id="${owner.id}"]') === null`), true);
      for (const kind of ['heartbeat', 'native', 'scheduled', 'hook', 'old', 'removed']) {
        const row = ids[kind];
        await evaluate(p, whyOpen(row));
        const words = await evaluate(p, `${result(why + ' > p', row)}?.textContent || ''`);
        assert.ok(words.length, `${kind}: shows the stored trigger reason`);
        const details = await evaluate(p, `${result(why, row)}.textContent`);
        assert.doesNotMatch(details, /https?:|url-token|todo_due|daily_schedule|catch_up/);
        for (const content of [heartbeatPrompt, webhookBody]) {
          assert.ok(!details.includes(content), `${kind}: only the existing transcript can contain the original message`);
        }
      }
      assert.equal(await evaluate(p, `!${result(why + ' > button', ids.old)}`), true, 'legacy rows cannot jump to a guessed rule');
      assert.equal(await evaluate(p, `${result('.full', ids.hook)}.textContent`), webhookBody, 'existing transcript still carries its received message');
      const panel = await evaluate(p, "getComputedStyle(document.querySelector('#silent .menucard')).backgroundColor");
      assert.equal(panel, light ? 'rgb(240, 238, 230)' : 'rgb(20, 20, 20)', 'screenshot uses the requested effective panel color');
      writeFileSync(join(out, `${label}-trigger-details.png`), await shoot(p));

      // Heartbeat opens its existing daily trigger setting.
      await evaluate(p, `${result(why + ' > button', ids.heartbeat)}.click()`);
      await waitFor(p, "document.activeElement.id === 'set-hb-daily'");
      await evaluate(p, closeSettings);

      // A native timer and an Agent J schedule both navigate by exact id.
      for (const [kind, ref] of [['native', 'calendar-morning'], ['scheduled', 'calendar-evening']]) {
        await evaluate(p, openBackground + ';' + whyOpen(ids[kind]));
        await evaluate(p, `${result(why + ' > button', ids[kind])}.click()`);
        await waitFor(p, `document.activeElement.closest('#tasks-list') && document.activeElement.dataset.id === '${ref}'`);
        await evaluate(p, "import('./js/controls.js').then(m => m.openPanel('chat'))");
      }

      // The other identically named hook is not selected. A removed hook does not select anything.
      for (const kind of ['hook', 'renamed', 'removed']) {
        if (kind === 'renamed') hookName = 'Renamed calendar update';
        const id = ids[kind === 'removed' ? 'removed' : 'hook'];
        await evaluate(p, openBackground + ';' + whyOpen(id));
        await evaluate(p, `${result(why + ' > button', id)}.click()`);
        if (kind !== 'removed') {
          await waitFor(p, `document.activeElement.closest('#hooks-box') && document.activeElement.dataset.id === '${hookB}'`);
          assert.equal(await evaluate(p, "document.activeElement.querySelector('.whname').textContent"), hookName);
          if (kind === 'hook') writeFileSync(join(out, `${label}-hook-rule.png`), await shoot(p));
        } else {
          await waitFor(p, `document.getElementById('toast').textContent.includes(${JSON.stringify(language === 'zh' ? '列表里找不到' : 'rule is missing')})`);
          assert.equal(await evaluate(p, "document.activeElement.matches('#hooks-box [data-id]')"), false);
        }
        await evaluate(p, closeSettings);
      }
      // The ordinary Settings entry still reloads the unfiltered list and leaves focus on the page controls.
      hookName = 'Calendar sync';
      await evaluate(p, "document.getElementById('setBtn').click();document.getElementById('set-hooks-nav').click()");
      const allHooks = "document.querySelectorAll('#hooks-box .whlist--live .whrow')";
      await waitFor(p, `Array.from(${allHooks}).some(row => row.querySelector('.whname').textContent === 'Calendar sync')`);
      assert.deepEqual(await evaluate(p, `Array.from(${allHooks}, row => row.dataset.id).sort()`), [hookA, hookB]);
      assert.equal(await evaluate(p, "document.activeElement.id"), 'set-back');
      assert.ok(fake.log.every(m => !['pref_set', 'task_set', 'hook_set'].includes(m.t)), 'navigation only reads management pages');
      console.log(`PASS ${label} ${panel}`);
    } catch (e) {
      errors.push(label);
      console.error(`FAIL ${label}: ${e.message}`);
    } finally { await p.dispose(); }
  }
} finally {
  await browser.close();
  await fake.stop();
  await web.stop();
}
assert.deepEqual(errors, []);
