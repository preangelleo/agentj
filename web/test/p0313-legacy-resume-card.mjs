// Replay status frames emitted by the replacement Host after check-051.
import assert from 'node:assert/strict';
import {readFileSync, writeFileSync} from 'node:fs';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {evaluate, launch, navigate, newPage, shoot, waitFor, waitState} from './browser.mjs';

const results = readFileSync(process.argv[2], 'utf8').split('\n')
  .filter(line => line.startsWith('{"entry":'))
  .map(line => JSON.parse(line))
  .filter(result => ['after_idle', 'owned_pty'].includes(result.scenario));
assert.equal(new Set(results.map(result => result.entry + '/' + result.scenario)).size, 4);

const web = await startWebServer();
const host = await startFakeHost();
const browser = await launch();
const page = await newPage(browser, 390, 844, 'dark', {allow: [web.url, host.relay + '/'], permissions: []});
try {
  host.setUp(true);
  host.st.runCmds = ['doctor', 'reconnect'];
  const requests = [];
  host.st.onApp = async (_conn, message) => {
    if (message.t === 'cmd_run') requests.push(message.cmd);
    return false;
  };
  await navigate(page, host.newPairing(web.url + '?lang=zh'));
  await waitState(page, 'awaiting-approval');
  await host.approve();
  await waitState(page, 'ready');
  await evaluate(page, `(() => {
    const card = document.getElementById('session-help');
    window.sessionHelpFlashes = 0;
    new MutationObserver(changes => {
      if (!card.hidden || changes.some(change => change.oldValue === null)) window.sessionHelpFlashes++;
    }).observe(card, {attributes: true, attributeFilter: ['hidden'], attributeOldValue: true});
  })()`);
  for (const result of results) {
    assert.notEqual(result.old_pid, result.new_pid);
    host.setUp(false);
    await waitState(page, 'waiting-host');
    host.setUp(true);
    await waitState(page, 'ready');
    for (const frame of result.frames) {
      assert.equal(frame.session_help, false);
      await host.send({t: 'status', agent: 'claude', ...frame});
      await waitFor(page, `document.body.dataset.agent === ${JSON.stringify(frame.s)}`);
      assert.equal(await evaluate(page, "document.getElementById('session-help').hidden"), true);
    }
    console.log(`PASS ${result.entry}/${result.scenario}: same session resumed with a new PID and no repair card`);
  }
  assert.equal(await evaluate(page, 'window.sessionHelpFlashes'), 0);
  assert.deepEqual(requests, []);
  assert.deepEqual(page.problems, []);
  if (process.argv[3]) writeFileSync(process.argv[3], await shoot(page));
} finally {
  await page.dispose();
  await browser.close();
  await host.stop();
  await web.stop();
}
