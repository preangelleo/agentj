// Paired phone regression for host restarts and the existing session repair dialog.
import assert from 'node:assert/strict';
import {mkdirSync, writeFileSync} from 'node:fs';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {evaluate, key, launch, navigate, newPage, shoot, waitFor, waitState} from './browser.mjs';

const evidence = 'reports/qa/session-autoreconnect-0313/web';
mkdirSync(evidence, {recursive: true});
const publicDir = process.env.AJ_SESSION_TEST_PUBLIC;
const web = await startWebServer(publicDir ? {publicDir} : {});
const host = await startFakeHost();
const browser = await launch();
const dialog = "document.getElementById('session-help')";
const copy = "document.getElementById('session-help-text').textContent";
const reasons = {
  session_changed: {zh: '会话已更换', en: 'session has changed'},
  credentials_invalid: {zh: '登录凭据已失效', en: 'sign-in is no longer valid'},
  new_device: {zh: '刚完成配对', en: 'was just paired'},
};
const combinations = process.env.AJ_SESSION_TEST_QUICK ? [['zh', 'dark', 390]]
  : ['zh', 'en'].flatMap(lang => ['dark', 'light'].flatMap(theme => [390, 1440].map(width => [lang, theme, width])));

try {
  for (const [lang, theme, width] of combinations) {
    host.reset();
    host.setUp(true);
    host.st.runCmds = ['doctor', 'reconnect'];
    host.st.prefs = {};
    const requests = [];
    host.st.onApp = async (conn, message, send) => {
      if (message.t === 'auth_get') {
        await send({t: 'auth_res', r: message.r, ok: true, view: {harnesses: [], flow: null}});
        return true;
      }
      if (message.t !== 'cmd_run') return false;
      const signed = await host.verifyControl(conn, 'cmd_run', message, {cmd: message.cmd});
      requests.push({cmd: message.cmd, signed});
      await send({t: 'ctl_res', r: message.r, action: 'cmd_run', cmd: message.cmd, ok: false, why: 'no_passkey'});
      return true;
    };
    const page = await newPage(browser, width, 844, theme, {allow: [web.url, host.relay + '/']});
    const update = (s, extra = {}) => host.send({t: 'status', s, agent: 'claude', ...extra});
    try {
      await navigate(page, host.newPairing(web.url + '?lang=' + lang));
      await waitState(page, 'awaiting-approval');
      await update('down', {session_help: 'new_device'});
      assert.equal(await evaluate(page, dialog + '.hidden'), true, 'unpaired phone sees no session reason');
      await host.approve();
      await waitState(page, 'ready');
      await evaluate(page, `import('./js/settings.js').then(m => m.applyThemeLocal('${theme}'))`);
      await evaluate(page, `(() => {
        const card = ${dialog};
        window.sessionHelpFlashes = 0;
        const observer = new MutationObserver(changes => {
          if (!card.hidden || changes.some(change => change.oldValue === null)) window.sessionHelpFlashes++;
        });
        observer.observe(card, {attributes: true, attributeFilter: ['hidden'], attributeOldValue: true});
        window.stopSessionHelpTrace = () => observer.disconnect();
      })()`);

      for (const active of ['idle', 'working']) {
        await update(active);
        await waitFor(page, `document.body.dataset.agent === '${active}'`);
        await update('down', {session_help: false});
        await waitFor(page, "document.body.dataset.agent === 'down'");
        assert.equal(await evaluate(page, dialog + '.hidden'), true, 'same session restarts without owner verification');
        host.setUp(false);
        await waitState(page, 'waiting-host');
        host.setUp(true);
        await waitState(page, 'ready');
        assert.equal(await evaluate(page, dialog + '.hidden'), true, 'no stale status dialog before the new host snapshot');
        await update('none', {session_help: false});
        await waitFor(page, "document.body.dataset.agent === 'none'");
        assert.equal(await evaluate(page, dialog + '.hidden'), true, 'start-up attaching stays quiet');
        await update(active);
        await waitFor(page, `document.body.dataset.agent === '${active}'`);
        assert.equal(await evaluate(page, dialog + '.hidden'), true, 'same session is attached again');
      }
      assert.equal(await evaluate(page, 'window.sessionHelpFlashes'), 0);
      await evaluate(page, 'window.stopSessionHelpTrace()');
      assert.deepEqual(requests, [], 'no repair command is sent during automatic reattachment');
      writeFileSync(`${evidence}/${lang}-${theme}-${width}-reconnected.png`, await shoot(page));

      for (const [reason, localized] of Object.entries(reasons)) {
        await update(reason === 'new_device' ? 'working' : 'down', {session_help: reason});
        await waitFor(page, `!${dialog}.hidden && ${copy}.includes(${JSON.stringify(localized[lang])})`);
        if (reason === 'credentials_invalid') {
          await evaluate(page, "document.getElementById('session-repair').click()");
          await waitFor(page, "!document.getElementById('set-auth').hidden");
          assert.deepEqual(requests, [], 'credentials action only opens existing login recovery');
          await evaluate(page, "import('./js/settings.js').then(m => m.close())");
        }
        if (reason === 'session_changed') {
          const fit = await evaluate(page, `(() => {
            const card = ${dialog}.querySelector('.sq');
            const area = card.getBoundingClientRect();
            return area.left >= 0 && area.right <= innerWidth && card.scrollWidth <= card.clientWidth && card.scrollHeight <= card.clientHeight;
          })()`);
          assert.ok(fit, 'the original dialog fits the viewport and the new text fits inside it');
          writeFileSync(`${evidence}/${lang}-${theme}-${width}-verification.png`, await shoot(page));
        }
      }
      await evaluate(page, "document.getElementById('session-repair').click()");
      await waitFor(page, "!document.getElementById('rs-cmd-out').hidden");
      assert.deepEqual(requests, [{cmd: 'reconnect', signed: true}], 'verification still uses the existing signed reconnect and passkey flow');
      await key(page, 'Escape');
      await update('idle');
      await waitFor(page, "document.body.dataset.agent === 'idle'");
      await update('down');
      await waitFor(page, `!${dialog}.hidden`);
      assert.ok(await evaluate(page, `${copy}.includes(${JSON.stringify(lang === 'zh' ? '主机仍在线' : 'host is online')})`), 'older Host without reason retains the existing help');
      await key(page, 'Escape');
      await waitFor(page, dialog + '.hidden');
      assert.deepEqual(page.problems, []);
      assert.deepEqual(page.offsite, []);
      console.log(`PASS ${lang}/${theme}/${width}: idle and busy reconnect are silent, three reasons, signed repair and older host`);
    } finally {
      await page.dispose();
    }
  }
} finally {
  await browser.close();
  await host.stop();
  await web.stop();
}
