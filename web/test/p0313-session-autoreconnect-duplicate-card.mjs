import assert from 'node:assert/strict';
import {readFileSync,writeFileSync} from 'node:fs';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {evaluate,launch,navigate,newPage,shoot,waitFor,waitState} from './browser.mjs';

const line = readFileSync(process.argv[2],'utf8').split('\n').find(line => line.includes('"phase": "duplicate"'));
const frame = JSON.parse(line.slice(line.indexOf('{')));
assert.equal(new Set(frame.live_ids).size, 1);
const web = await startWebServer();
const host = await startFakeHost();
const browser = await launch();
const page = await newPage(browser,390,844,'dark',{allow:[web.url,host.relay+'/']});
try {
  host.setUp(true);
  host.st.runCmds = ['doctor','reconnect'];
  await navigate(page,host.newPairing(web.url+'?lang=zh'));
  await waitState(page,'awaiting-approval');
  await host.approve();
  await waitState(page,'ready');
  await evaluate(page,"import('./js/settings.js').then(m => m.applyThemeLocal('dark'))");
  await host.send({t:'status',agent:'claude',s:'none',session_help:false});
  await waitFor(page,"document.body.dataset.agent === 'none'");
  await host.send({t:'status',agent:'claude',s:frame.status,session_help:frame.session_help});
  await waitFor(page, `document.body.dataset.agent === ${JSON.stringify(frame.status)}`);
  const card = await evaluate(page,"({visible: !document.getElementById('session-help').hidden, reason: document.getElementById('session-help-text').textContent})");
  if (process.argv[3]) writeFileSync(process.argv[3], await shoot(page));
  console.log(JSON.stringify(card));
  assert.equal(card.visible, false, 'same live PID and same SID should not show a repair card');
  assert.equal(frame.attached, true);
  assert.equal(frame.status, 'idle');
  assert.deepEqual(page.problems, []);
} finally {
  await page.dispose();
  await browser.close();
  await host.stop();
  await web.stop();
}
