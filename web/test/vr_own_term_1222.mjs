// vr-cloud-model-switch-own-term-1222: the model label at the top of the phone. A refusal shows the host's own sentence, not
// "something went wrong"; while a switch is queued the label names the model that still answers.
// Real web client + encrypted fake host + Chromium.
import assert from 'node:assert/strict';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch, newPage, evaluate, navigate, waitFor, waitState, tap, rect} from './browser.mjs';

const models = [['opus', 'Opus 5.6'], ['sonnet', 'Sonnet 5.6']].map(([id, name]) => ({id, name, efforts: ['low', 'medium', 'high']}));
const now = () => Math.floor(Date.now() / 1000);
const SAY = '没切成：这个会话开在电脑上你自己的终端里，手机按不到它的键。到那个窗口里输入 /model 就能切换。';
let web, fake, B, p;
try {
  web = await startWebServer({port: 0, relayCsp: 'ws://127.0.0.1:*'}); fake = await startFakeHost(); B = await launch();
  fake.st.models = {t: 'models', harness: 'Claude Code', models, effort: 'medium', default: {model: null, effort: null}};
  fake.st.meter = {model: 'opus', model_name: 'Opus 5.6', effort: 'medium', ctx: null, h5: null, week: null, at: now()};
  p = await newPage(B, 390, 844, 'light', {allow: [web.url, fake.relay + '/'], touch: true});
  await navigate(p, fake.newPairing(web.url + '?lang=zh')); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
  await evaluate(p, `document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click()`);
  await fake.send({t: 'status', s: 'idle', agent: 'claude'}); await fake.send(fake.st.models); await fake.send({t: 'meter', ...fake.st.meter});
  const label = `document.getElementById('metaModel').textContent`, sw = `(document.getElementById('meta').dataset.sw||'')`, note = `document.getElementById('toast').textContent`;
  await waitFor(p, `${label}==='Opus 5.6'`);
  const pick = async () => { const r = await rect(p, '#metaModel'); await tap(p, r.x, r.y); await waitFor(p, `${label}==='Sonnet 5.6'`); };

  fake.st.modelWhy = 'no_herdr'; fake.st.modelSay = SAY;
  await pick();
  await waitFor(p, `${note}.includes(${JSON.stringify(SAY)})`, 20000);
  assert.equal(await evaluate(p, `${note}.includes('出错了')`), false);
  assert.equal(await evaluate(p, label), 'Opus 5.6');
  console.log('PASS the host\'s sentence');

  fake.st.modelSay = null; fake.st.modelQueued = true;
  await pick();
  await waitFor(p, `${sw}==='queued'`, 20000);
  assert.equal(await evaluate(p, label), 'Opus 5.6', 'queued: messages still run on the old model');
  await fake.send({t: 'meter', ...fake.st.meter, at: now()});
  assert.deepEqual([await evaluate(p, label), await evaluate(p, sw)], ['Opus 5.6', 'queued']);
  await fake.send({t: 'meter', ...fake.st.meter, model: 'sonnet', model_name: 'Sonnet 5.6', at: now()});
  await waitFor(p, `${label}==='Sonnet 5.6' && !(${sw})`);
  console.log('PASS queued: the running model until the switch is made');
} finally { await p?.dispose(); await B?.close(); await fake?.stop(); await web?.stop(); }
