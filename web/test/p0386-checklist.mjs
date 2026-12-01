// The owner's first Settings visit forwards the real Host response, before any offer or journal exists.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { evaluate, launch, navigate, newPage, rect, tap, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const hostTests = fileURLToPath(new URL('../../host/tests/', import.meta.url));
const fixture = String.raw`
import _hermetic
import asyncio
import json
import sys
import tempfile
from unittest.mock import patch
from agentj import browser, browser_ego, first_run, provenance, serve
from test_l1 import Phone, _host, _state

async def main():
    with tempfile.TemporaryDirectory() as tmp:
        st = _state(tmp)
        sent = []
        host = _host(st, sent)
        phone = Phone(st)
        session = serve.Session(cid=1, state="ready", device=phone.did, name="Phone",
                                pub=phone.pub, p33=True, bprof1=True, provenance=provenance.phone())
        host.sessions[1] = session
        assert not first_run.path(st).exists()
        def ego_cli(executable, js, *args, **kwargs):
            assert "profiles()" in js and "p.name ===" in js
            return "test-profile"

        with (
            patch.object(browser, "system", return_value="macos"),
            patch.object(browser_ego, "_executable", return_value="/tmp/fixture-ego"),
            patch.object(browser_ego, "_running_identity", return_value="fixture-ego-process"),
            patch.object(browser_ego, "_invoke", side_effect=ego_cli),
        ):
            req = json.load(sys.stdin)
            await host._app(session, req)
            print(json.dumps(next(message for _, message in sent if message.get("r") == req["r"])))
asyncio.run(main())
`;

const web = await startWebServer();
const fake = await startFakeHost();
const chrome = await launch();
const page = await newPage(chrome, 390, 844, 'light', { touch: true, allow: [web.url, fake.relay + '/'] });
fake.st.notify = { automations: [], tasks: [] };
fake.st.prefs = { appearance: { language: 'zh', theme: 'light' }, notify: { enabled: true } };
const opens = [];
const requests = [];
const browserRow = '#setup-main [data-id="browser"]';
const browserAction = browserRow + ' #setup-adopt-browser-browser';
async function phoneTap(selector) {
  await evaluate(page, `document.querySelector(${JSON.stringify(selector)}).scrollIntoView({block:'center', behavior:'instant'})`);
  const { x, y } = await rect(page, selector);
  const hit = await evaluate(page, `(() => { const node = document.elementFromPoint(${x}, ${y});
    return { matches: !!node?.closest(${JSON.stringify(selector)}), id: node?.id, parent: node?.parentElement?.id }; })()`);
  assert.ok(hit.matches, `Touch target ${selector} at ${x}, ${y} is covered by ${hit.id || hit.parent || '?'}`);
  await tap(page, x, y);
}
fake.st.onApp = async (session, msg, send) => {
  if (msg.t === 'setup_mark') {
    const { item, choice, rev } = msg;
    const signed = await fake.verifyControl(session, 'setup_mark', msg, { item, choice, rev });
    requests.push({ item, choice, rev, signed });
    await send({ t: 'ctl_res', r: msg.r, action: 'setup_mark', ok: false, why: 'no_passkey' });
    return true;
  }
  if (msg.t !== 'setup_get' || msg.open !== true) return false;
  const reply = JSON.parse(execFileSync(process.env.AJ_TEST_PYTHON || 'python3', ['-c', fixture], {
    cwd: hostTests, input: JSON.stringify(msg), encoding: 'utf8',
  }));
  opens.push(reply.result);
  await send(reply);
  return true;
};

try {
  await navigate(page, fake.newPairing(web.url + '?lang=zh'));
  await waitState(page, 'awaiting-approval');
  await fake.approve();
  await waitState(page, 'ready');
  assert.equal(await evaluate(page, "document.getElementById('setup-banner').hidden"), true);
  await evaluate(page, "document.getElementById('a2hs-ok')?.click(); document.getElementById('phone-env-dismiss')?.click(); document.getElementById('setBtn').click()");
  await waitFor(page, "!document.getElementById('settings').hidden && !document.getElementById('open-setup').closest('[hidden]')");
  await evaluate(page, "document.getElementById('open-setup').click()");
  await waitFor(page, `document.querySelector('#setup-main [data-id="browser"], #setup-main > .setup-note')`);
  await waitFor(page, `document.querySelector('#setup-main [data-id="browser"]') || document.getElementById('setup-main').textContent.includes('还没开始')`);
  const shown = await evaluate(page, `({
    rows: document.querySelectorAll('#setup-main .setup-row').length,
    browser: !!document.querySelector('#setup-main [data-id="browser"] summary'),
    text: document.getElementById('setup-main').textContent
  })`);
  assert.ok(shown.rows > 1 && shown.browser, `First Settings visit must show the existing setup rows; host returned ${opens.join(',')} and rendered ${shown.text.slice(0, 120)}`);
  assert.equal(opens.length, 1);
  assert.deepEqual(requests, [], 'opening Settings never requests browser authorization');

  await phoneTap(browserRow + ' summary');
  const action = `document.querySelector(${JSON.stringify(browserAction)})`;
  await waitFor(page, `${action}?.getClientRects().length > 0`);
  assert.equal(await evaluate(page, `${action}.textContent`), '使用 Ego Lite');
  const revision = await evaluate(page, "Number(document.getElementById('setup-main').dataset.revision)");
  await phoneTap(browserAction);
  await waitFor(page, "document.getElementById('toast').textContent.includes('指纹')");
  assert.deepEqual(requests, [{ item: 'browser', choice: 'request_ego_profile', rev: revision, signed: true }]);
  assert.equal(await evaluate(page, "document.getElementById('confirm').hidden"), true);
  assert.deepEqual(page.problems.filter(problem => !problem.includes('favicon')), []);
  assert.deepEqual(page.offsite, []);
  console.log('PASS first Settings visit renders a fresh host checklist and its existing Ego Lite row sends a signed request');

  await waitFor(page, "!document.getElementById('toast').classList.contains('on')");
  await phoneTap('#setup-close');
  await waitFor(page, "document.getElementById('setup-view').hidden");
  await fake.send(fake.prefsMsg());
  await evaluate(page, "document.getElementById('setBtn').click()");
  await waitFor(page, "!document.getElementById('set-notify-nav').closest('[hidden]')");
  await evaluate(page, "document.getElementById('set-notify-nav').click()");
  await waitFor(page, "!document.getElementById('ntf-register-form').hidden");
  assert.equal(await evaluate(page, "document.getElementById('ntf-autos').children.length"), 0);
  const name = '#ntf-register-name';
  await evaluate(page, `document.querySelector('${name}').value = 'task.forbidden'`);
  await phoneTap('#ntf-register');
  await waitFor(page, "document.getElementById('ntf-msg').textContent.length > 0");
  assert.deepEqual(fake.st.notify.sets || [], [], 'the script form cannot register a task id');
  await evaluate(page, `document.querySelector('${name}').value = 'nightly-report'`);
  await phoneTap('#ntf-register');
  await waitFor(page, "document.querySelector('#ntf-autos .ntfrow')?.dataset.id === 'nightly-report'");
  assert.deepEqual(fake.st.notify.sets, [{ id: 'nightly-report', allow: true }]);
  assert.equal(await evaluate(page, `document.querySelector('${name}').value`), '');
  console.log('PASS the empty automation list can register a script through the existing paired control');

  const reconnectPage = await newPage(chrome, 390, 844, 'light', { touch: true, allow: [web.url, fake.relay + '/'] });
  try {
    await navigate(reconnectPage, fake.newPairing(web.url + '?lang=zh'));
    await waitState(reconnectPage, 'awaiting-approval');
    await fake.approve();
    await waitState(reconnectPage, 'ready');
    await evaluate(reconnectPage, "document.getElementById('a2hs-ok')?.click(); document.getElementById('phone-env-dismiss')?.click()");
    fake.setUp(false);
    fake.kick(1001);
    await waitFor(reconnectPage, "window.__ajState !== 'ready'");
    await evaluate(reconnectPage, "document.getElementById('setBtn').click(); document.getElementById('open-setup').click()");
    await waitFor(reconnectPage, "!document.getElementById('setup-view').hidden && !!document.querySelector('#setup-main > .setup-note')");
    assert.equal(opens.length, 1, 'no checklist request sent while offline');
    fake.setUp(true);
    await evaluate(reconnectPage, "import('./js/session.js').then(m => m.reconnectNow())");
    await waitState(reconnectPage, 'ready');
    await waitFor(reconnectPage, `!!document.querySelector(${JSON.stringify(browserRow)})`);
    assert.equal(opens.length, 2, 'the already open checklist retries on reconnect');
    assert.equal(requests.length, 1, 'reconnect never triggers browser authorization');
    console.log('PASS opening the checklist while disconnected recovers on reconnect');
  } finally {
    await reconnectPage.dispose();
  }
} finally {
  await page.dispose();
  await chrome.close();
  await fake.stop();
  await web.stop();
}
