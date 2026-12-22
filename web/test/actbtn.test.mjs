// Settings buttons inside a reply — the registry, what a locator may unlock, what a result may claim. Real page: actbtn-e2e.mjs.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { BUTTON_REGISTRY as R } from '../public/js/button-registry.gen.js';

globalThis.window ??= globalThis;
const { actionFor, outcome } = await import('../public/js/actbtn.js');

const src = JSON.parse(readFileSync(new URL('../button-registry.json', import.meta.url), 'utf8'));
const host = JSON.parse(readFileSync(new URL('../../host/agentj/button_registry.json', import.meta.url), 'utf8'));
const IDS = ['restart-agent', 'repair', 'reset-link', 'fix-link', 'resume', 'hold', 'hostupg', 'refresh', 'theme', 'speak', 'updates'];

test('one registry: eleven ids, bilingual, frozen, tap = go; restart-agent stays off', () => {
  assert.deepEqual(Object.keys(R), IDS); assert.deepEqual(src.map((x) => x.id), IDS);
  assert.deepEqual((Array.isArray(host) ? host : host.buttons || Object.values(host)).map((x) => x.id), IDS, 'the host lists the same buttons');
  assert.deepEqual(IDS.filter((id) => !R[id].enabled), ['restart-agent']);
  for (const row of Object.values(R)) {
    assert.equal(row.confirm, 'direct');
    assert.ok(Object.isFrozen(R) && Object.isFrozen(row) && Object.isFrozen(row.faces));
    assert.deepEqual(Object.keys(row.faces), row.values.length ? [...row.values] : ['']);
    for (const face of Object.values(row.faces)) for (const k of ['label', 'busy', 'done']) assert.ok(face[k].zh && face[k].en && Object.isFrozen(face[k]));
  }
});
test('only an exact registered id and value unlock a button', () => {
  for (const row of Object.values(R)) for (const v of Object.keys(row.faces)) assert.equal(!!actionFor('do/' + row.id + (v && '=' + v)), row.enabled, row.id + v);
  for (const x of ['do/restart-agent', 'do/theme', 'do/theme=purple', 'do/theme=dark\n', 'do/theme=dark ', 'do/speak=on/', 'do/repair=now', 'do/repair=', 'do/REPAIR', 'do/__proto__', 'do/constructor', 'do/theme=__proto__', 'xdo/repair', 'https://example.test', '', null, {}]) assert.equal(actionFor(x), null, String(x));
});
test('a result never claims more than is known', () => {
  assert.equal(outcome({ ok: true }, true).state, 'success');
  assert.equal(outcome({ ok: false, why: 'cancel' }, false).state, 'cancel');
  assert.equal(outcome({ ok: false, why: 'passkey_failed', err: 'NotAllowedError' }, false).state, 'cancel');
  assert.equal(outcome({ ok: false, why: 'offline' }, false).state, 'offline');
  assert.equal(outcome({ ok: false, why: 'offline' }, true).state, 'unknown', 'sent, no answer');
  assert.equal(outcome({ ok: false, why: 'timeout' }, true).state, 'unknown');
  assert.equal(outcome({ ok: false, why: 'unsupported' }, true).state, 'unsupported');
  assert.equal(outcome({ ok: false, why: 'bad_signature' }, true).state, 'failed');
  assert.equal(outcome(null, true).state, 'failed');
});
test('a voice reads a button by its name, a chooser by its questions and options, a step card by its states', async () => {
  const { speakText } = await import('../public/js/speak.js');
  const card = (v) => '```agentj\n' + JSON.stringify(v) + '\n```';
  const said = speakText('好了。[随便](settings:do/repair)\n\n' + card({ component: 'choose', title: '京都周末', questions: [{ label: '哪天走', type: 'single', options: ['周五晚', '周六早'] }] }) + '\n\n'
    + card({ component: 'steps', title: '周报视频', items: [{ label: '写稿', status: 'done' }, { label: '选封面', status: 'waiting', note: '两张' }] }) + '\n\n```sh\nls\n```\n\n' + card({ component: 'steps', title: '坏的' }));
  for (const w of ['好了。一键修复', '京都周末', '哪天走', '周五晚、周六早', '写稿', '选封面', '两张']) assert.ok(said.includes(w), w + ' | ' + said);
  for (const w of ['随便', 'component', 'settings', 'ls', '坏的']) assert.ok(!said.includes(w), w);
});
