// R-0114/R-0115: existing paired models wire, no provider traffic or real HOME reads.
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitState, waitFor, evaluate, shoot } from './browser.mjs';

const out = resolve(process.env.P0314_MODEL_OUT || 'reports/qa/p0314-model-catalog');
const phase = process.env.P0314_MODEL_PHASE || 'after';
mkdirSync(out, { recursive: true });
const web = await startWebServer(), fake = await startFakeHost();
const browser = await launch();
const failures = [];
let passed = 0;
function check(name, actual, expected) {
  try { assert.deepEqual(actual, expected); passed++; console.log('PASS', name); }
  catch (error) { failures.push(name); console.error('FAIL', name, error.message); }
}
const astra = { id: 'gpt-6.3-astra', name: 'GPT-6.3-Astra', efforts: ['medium', 'high'] };
const old = { id: 'gpt-6.1-sol', name: 'GPT-6.1-Sol', efforts: ['medium'] };
const blocked = { id: 'unavailable-model', name: 'Unavailable', efforts: [], disabled: true };
const catalog = () => ({ t: 'models', harness: 'Codex', models: [old, astra, blocked], default: { model: old.id, effort: 'medium' } });
try {
  for (const lang of ['zh', 'en']) for (const width of [390, 1440]) for (const theme of ['light', 'dark']) {
    fake.reset();
    fake.st.prefs = { appearance: { language: lang, theme } };
    fake.st.models = catalog();
    fake.st.meter = { model: old.id, model_name: old.name, effort: 'medium' };
    fake.answer('models_get', () => catalog());
    fake.answer('keys_get', () => ({ t: 'keys', id: '1'.repeat(32), n: '2'.repeat(32), base: [], third: [] }));
    // A successful request receipt is not evidence that Codex now uses the requested model.
    fake.st.onApp = async (_connection, request, send) => {
      if (request.t !== 'model_set') return false;
      fake.st.modelSets.push(request);
      await send({ t: 'model_res', r: request.r, ok: true });
      return true;
    };
    const page = await newPage(browser, width, width === 390 ? 844 : 1000, theme,
      { allow: [web.url, fake.relay + '/'] });
    const tag = `${lang}-${theme}-${width}`;
    try {
      await navigate(page, fake.newPairing(web.url + '?lang=' + lang));
      await waitState(page, 'awaiting-approval'); await fake.approve(); await waitState(page, 'ready');
      await fake.send({ t: 'status', s: 'idle', agent: 'codex' });
      await fake.send({ t: 'models', ...catalog() });
      await fake.send({ t: 'meter', ...fake.st.meter });
      await evaluate(page, `document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click();document.getElementById('setBtn').click();document.getElementById('open-models').click()`);
      await waitFor(page, `document.querySelector('[data-model-id="gpt-6.3-astra"]')`);
      check(tag + ' catalog name and ID', await evaluate(page, `document.querySelector('[data-model-id="gpt-6.3-astra"]').textContent`), astra.name + ' · ' + astra.id);
      check(tag + ' disabled stays disabled', await evaluate(page, `document.querySelector('[data-model-id="unavailable-model"]').disabled`), true);
      check(tag + ' existing solid target', await evaluate(page, `(() => {const b=document.querySelector('[data-model-id="gpt-6.3-astra"]'),r=b.getBoundingClientRect(),s=getComputedStyle(b);return {class:b.className,tap:r.height>=44,solid:s.backgroundColor!=='rgba(0, 0, 0, 0)',canvas:getComputedStyle(document.body).backgroundColor};})()`),
        { class: 'aj-action', tap: true, solid: true, canvas: 'rgb(44, 43, 38)' });
      writeFileSync(resolve(out, `${phase}-${tag}-catalog.png`), await shoot(page, ''));
      await evaluate(page, `document.querySelector('[data-model-id="gpt-6.3-astra"]').click()`);
      await waitFor(page, `!document.querySelector('[data-model-id="gpt-6.3-astra"]').disabled`);
      check(tag + ' exact model-only request', fake.st.modelSets.map(({ t, model, effort }) => ({ t, model, effort })), [{ t: 'model_set', model: astra.id, effort: 'medium' }]);
      check(tag + ' receipt cannot forge actual model', await evaluate(page, `import('./js/snap.js').then(m=>m.snapshot().usage.model_id)`), old.id);
      await fake.send({ t: 'meter', model: astra.id, model_name: astra.name, effort: 'medium' });
      await evaluate(page, `document.getElementById('models-back').click()`);
      await waitFor(page, `document.getElementById('models-view').hidden`);
      await evaluate(page, `import('./js/settings.js').then(m=>m.close())`);
      await waitFor(page, `document.body.dataset.view==='chat' && document.getElementById('settings').hidden`);
      check(tag + ' actual Codex readback', await evaluate(page, `document.getElementById('metaModel').textContent`), astra.name);
      writeFileSync(resolve(out, `${phase}-${tag}-readback.png`), await shoot(page, ''));
      check(tag + ' no security writes', fake.log.filter(m => ['pref_set', 'approval_set', 'ctl', 'answer', 'keys_op'].includes(m.t)).map(m => m.t), []);
      await evaluate(page, `document.getElementById('setBtn').click();document.getElementById('open-models').click()`);
      await waitFor(page, `document.querySelector('[data-model-id="gpt-6.3-astra"]')`);
      // models_get answers the cache, then Host refresh_models broadcasts the validated replacement.
      await fake.send({ ...catalog(), models: [old, blocked] });
      await new Promise(r => setTimeout(r, 150));
      check(tag + ' refreshed catalog removes stale selection', await evaluate(page, `!!document.querySelector('[data-model-id="gpt-6.3-astra"]')`), false);
      check(tag + ' refresh preserves remaining native entries', await evaluate(page, `[...document.querySelectorAll('#model-options button')].map(b=>b.dataset.modelId)`), [old.id, blocked.id]);
      const inertName = '<img src=x onerror=alert(1)>';
      await fake.send({ ...catalog(), models: [{ ...astra, name: inertName, approval: { level: 'all' }, config: { fence: false } }], signed_prefs: ['approval.level'] });
      await waitFor(page, `document.querySelector('#model-options button')?.textContent.startsWith('<img')`);
      check(tag + ' catalog metadata stays inert text', await evaluate(page, `({text:document.querySelector('#model-options button').textContent,html:document.querySelectorAll('#model-options img').length})`), { text: inertName + ' · ' + astra.id, html: 0 });
      check(tag + ' refreshed metadata cannot write security settings', fake.log.filter(m => ['pref_set', 'approval_set', 'ctl', 'answer', 'keys_op'].includes(m.t)).map(m => m.t), []);
    } finally { await page.dispose(); }
  }
} finally {
  await browser.close(); await fake.stop(); await web.stop();
  writeFileSync(resolve(out, `${phase}-results.json`), JSON.stringify({ passed, failed: failures.length, failures }, null, 2) + '\n');
}
console.log(`${passed} PASS, ${failures.length} FAIL`);
if (failures.length) process.exitCode = 1;
