// vr-claude56-1222: Opus 5.6 / Sonnet 5.6 on the phone's model label and `/model` card, with the lists the host sends for
// Claude Code before 2.1.354 (`opus` still means 5.5, so 5.6 is offered by full id) and from it on (5.5 by full id).
// Real web client + encrypted fake host + Chromium.
import assert from 'node:assert/strict';
import {mkdirSync, writeFileSync} from 'node:fs';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch, newPage, evaluate, navigate, waitFor, waitState, sleep, tap, rect} from './browser.mjs';

const OUT = 'reports/qa/vr-claude56-1222/'; mkdirSync(OUT, {recursive: true});
const row = ([id, name]) => ({id, name, efforts: ['low', 'medium', 'high', 'xhigh', 'max']});
const rest = [['fable', 'Fable 5.2'], ['haiku', 'Haiku 5.5']];
const LISTS = {
  old: [['opus', 'Opus 5.5'], ['sonnet', 'Sonnet 5.5'], ...rest, ['claude-opus-5-6', 'Opus 5.6'], ['claude-sonnet-5-6', 'Sonnet 5.6']].map(row),
  new: [['opus', 'Opus 5.6'], ['sonnet', 'Sonnet 5.6'], ...rest, ['claude-opus-5-5', 'Opus 5.5'], ['claude-sonnet-5-5', 'Sonnet 5.5']].map(row),
};
// Pictures for people: two device pixels per CSS pixel.
const shoot = async (p, w, h) => Buffer.from((await p.send('Page.captureScreenshot', {format: 'png', clip: {x: 0, y: 0, width: w, height: h, scale: 2}})).data, 'base64');
const now = () => Math.floor(Date.now() / 1000);
let web, fake, B;
try {
  web = await startWebServer({port: 0, relayCsp: 'ws://127.0.0.1:*'}); fake = await startFakeHost(); B = await launch();
  for (const version of (process.env.VR56_ONLY || 'old,new').split(',')) for (const scheme of ['light', 'dark']) for (const width of [390, 1440]) {
    fake.reset();
    const models = LISTS[version], start = models[0];
    fake.st.models = {t: 'models', harness: 'Claude Code', models, effort: 'medium', default: {model: null, effort: null}};
    fake.st.meter = {model: start.id, model_name: start.name, effort: 'medium', ctx: null, h5: null, week: null, at: now()};
    const p = await newPage(B, width, width === 390 ? 844 : 900, scheme, {allow: [web.url, fake.relay + '/'], touch: true});
    try {
      await navigate(p, fake.newPairing(web.url + '?lang=zh')); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
      await evaluate(p, `document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click()`);
      await fake.send({t: 'status', s: 'idle', agent: 'claude'}); await fake.send(fake.st.models); await fake.send({t: 'meter', ...fake.st.meter});
      const label = `document.getElementById('metaModel').textContent`;
      await waitFor(p, `${label}===${JSON.stringify(start.name)}`);
      const tapModel = async () => {
        const before = await evaluate(p, label);
        const r = await rect(p, '#metaModel'); await tap(p, r.x, r.y);
        await waitFor(p, `${label}!==${JSON.stringify(before)}`);
        return evaluate(p, label);
      };
      // One round of taps shows every model once — both versions of both families — and ends where it began.
      const seen = [];
      for (let n = 0; n < models.length; n++) seen.push(await tapModel());
      assert.deepEqual(seen, [...models.slice(1), models[0]].map(m => m.name));
      // Stop on 5.6: the id that goes out is the host list's own, the full one wherever the alias means the other version.
      for (const [name, id] of [['Opus 5.6', version === 'old' ? 'claude-opus-5-6' : 'opus'], ['Sonnet 5.6', version === 'old' ? 'claude-sonnet-5-6' : 'sonnet']]) {
        const n = fake.st.modelSets.length;
        if (await evaluate(p, label) !== name || await evaluate(p, `!!document.getElementById('meta').dataset.sw`)) while (await tapModel() !== name);
        if (version === 'old' || name !== start.name) {
          for (const end = Date.now() + 30000; Date.now() < end && fake.st.modelSets.length === n;) await sleep(20);
          assert.equal(fake.st.modelSets.at(-1)?.model, id);
        }
        await waitFor(p, `!document.getElementById('meta').dataset.sw && ${label}===${JSON.stringify(name)}`, 30000);
        if (name === 'Opus 5.6') writeFileSync(OUT + `pill-${version}-${scheme}-${width}.png`, await shoot(p, width, width === 390 ? 844 : 900));
      }
      // The /model card: one button per model; a tap sends /model with that id.
      const cur = models.find(m => m.name === 'Sonnet 5.6').id;
      await fake.addTurn({k: 'cmd', text: '/model'}, `Claude Code · 当前模型：${cur}。点一个切换（之后的对话都用它）：`, 'done',
        {cmd: 'model', ok: true, kind: 'info', models: models.map(m => ({id: m.id, name: m.name, desc: '', cur: m.id === cur}))});
      await waitFor(p, `document.querySelectorAll('button.cmdmodel').length===${models.length}`);
      assert.deepEqual(await evaluate(p, `[...document.querySelectorAll('button.cmdmodel')].map(b=>b.dataset.model)`), models.map(m => m.id));
      assert.equal(await evaluate(p, `document.documentElement.scrollWidth<=innerWidth`), true, 'no sideways scrolling');
      await waitFor(p, `document.querySelectorAll('button.cmdmodel').length && document.getAnimations().every(a=>a.playState!=='running'||a.effect?.getTiming().iterations===Infinity)`);
      writeFileSync(OUT + `card-${version}-${scheme}-${width}.png`, await shoot(p, width, width === 390 ? 844 : 900));
      const other = models.at(-2).id;                              // the full id of the version the alias does not mean
      await evaluate(p, `document.querySelector('button.cmdmodel[data-model="${other}"]').click()`);
      const hit = () => fake.log.some(m => m.cmd === 'model' && m.arg === other);
      for (const end = Date.now() + 20000; Date.now() < end && !hit();) await sleep(20);
      assert.ok(hit(), 'the card sends /model ' + other);
      console.log('PASS', version, scheme, width);
    } finally { await p.dispose(); }
  }
} finally { await B?.close(); await fake?.stop(); await web?.stop(); }
