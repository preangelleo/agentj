// Paired Chromium → real Host.on_jcard → private host state. Only the relay and clock are fixtures.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { evaluate, launch, navigate, newPage, rect, sleep, tap, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const hostDir = fileURLToPath(new URL('../../host/', import.meta.url));
const FITNESS_ID = 'official-fitness';
const localPython = join(hostDir, '.venv/bin/python');
const python = process.env.AJ_PYTHON || (existsSync(localPython) ? localPython : 'python3');
const tmp = mkdtempSync(join(tmpdir(), 'agentj-fitness-browser-'));
const state = join(tmp, 'state');
mkdirSync(state, { mode: 0o700 });
const source = `
import asyncio
import datetime
import json
import pathlib
import sys
from types import SimpleNamespace
from unittest.mock import patch
from contextlib import nullcontext
from importlib.util import find_spec
from agentj import serve, wire
from agentj.state import State

root, message, device, encoded, p33, negotiated = sys.argv[1:]
m = json.loads(message)
st = State(pathlib.Path(root))
pub = wire.unb64u(encoded)
assert wire.device_id(pub) == device
if not st.is_allowed(pub):
    st.add_device(pub, "Local test remote")

responses = []

async def reply(_session, response):
    responses.append(response)
    return True

session = SimpleNamespace(cid="local-channel", device=device, pub=pub, state="ready", name="Local test remote",
                          fg=True, p33=p33 == "1", fitness_cards=negotiated == "1")
host = SimpleNamespace(st=st, lang="zh", agent_cfg=None, send_app=reply, stopped=lambda: False,
                       sessions={session.cid: session})
clock = patch("agentj.jcards_fitness.local_now", return_value=datetime.datetime(2026, 12, 1, 19, 40))
with clock if find_spec("agentj.jcards_fitness") else nullcontext():
    asyncio.run(serve.Host.on_jcard(host, session, m["t"], m))
assert len(responses) == 1
print(json.dumps({"response": responses[0], "fitnessCards": session.fitness_cards}, ensure_ascii=False))
`;

const q = JSON.stringify;
const testKey = Buffer.alloc(32, 84);
const syntheticPeer = {
  devPub: testKey,
  p33: true,
  devId: createHash('sha256').update('agentjarvis/device/v1').update(testKey)
    .digest().subarray(0, 12).toString('base64url')
};

function backend(message, peer = syntheticPeer) {
  const result = JSON.parse(execFileSync(python, [
    '-c', source, state, JSON.stringify(message), peer.devId, Buffer.from(peer.devPub).toString('base64url'),
    peer.p33 ? '1' : '0', peer.fitnessCards ? '1' : '0'
  ], {
    cwd: hostDir, encoding: 'utf8',
    env: { ...process.env, PYTHONPATH: hostDir, PYTHONDONTWRITEBYTECODE: '1', AGENTJ_STATE_DIR: state,
      XDG_CONFIG_HOME: join(tmp, 'config'), XDG_DATA_HOME: join(tmp, 'data') }
  }));
  peer.fitnessCards = result.fitnessCards;
  return result.response;
}

async function press(page, selector) {
  await waitFor(page, `!!document.querySelector(${q(selector)})?.getClientRects().length`);
  await evaluate(page, `document.querySelector(${q(selector)}).scrollIntoView({block:'center',behavior:'instant'})`);
  const hittable = `(() => {
    const target = document.querySelector(${q(selector)});
    if (!target) return [];
    const bounds = target.getBoundingClientRect();
    const hit = document.elementFromPoint(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2);
    return [!target.disabled && target.contains(hit), bounds.toJSON(), hit?.id || hit?.className, getComputedStyle(target).visibility];
  })()`;
  try {
    await waitFor(page, `${hittable}[0]`);
  } catch (error) {
    const hit = await evaluate(page, hittable);
    throw new Error(`Cannot tap ${selector}: ${JSON.stringify(hit)}`, { cause: error });
  }
  const { x, y } = await rect(page, selector);
  await tap(page, x, y);
}

const op = (key) => `[data-fitness-op="${key}"]`;
const dialog = '#fsEd[data-card-editor]:not([hidden])';
const field = (name) => `${dialog} [name="${name}"]`;
const textContains = (page, selector, value) => waitFor(page,
  `document.querySelector(${q(selector)})?.textContent.includes(${q(value)})`);
const setValue = (page, name, value) => evaluate(page, `(() => {
  const input = document.querySelector(${q(['note', 'template'].includes(name) ? '#fsText' : field(name))});
  input.value = ${q(value)};
  input.dispatchEvent(new Event('input', {bubbles:true}));
  input.dispatchEvent(new Event('change', {bubbles:true}));
})()`);
const visible = (page, selector) => waitFor(page, `!!document.querySelector(${q(selector)})?.getClientRects().length`);

let web, fake, browser;
try {
  for (const capability of [{}, { fitness: 1 }]) {
    const oldClient = backend({ t: 'jcard_list', r: 'legacy', ...capability });
    assert.ok(oldClient.cards.every(({ id }) => id !== FITNESS_ID), 'Legacy catalogue must omit unsupported fitness cards');
  }
  const preP33 = backend({ t: 'jcard_list', r: 'preP33', fitness: true }, { ...syntheticPeer, p33: false });
  assert.ok(preP33.cards.every(({ id }) => id !== FITNESS_ID), 'Fitness requires the paired p33 protocol');
  const newClient = backend({ t: 'jcard_list', r: 'modern', fitness: true });
  const supplied = newClient.cards.find(({ id }) => id === FITNESS_ID);
  assert.equal(supplied?.template, 'fitness', 'Fitness-capable catalogue must offer the bundled fitness card');
  assert.equal(supplied.on, false, 'Fitness is opt-in');
  assert.equal(syntheticPeer.fitnessCards, true, 'The real handler must remember capability negotiation');

  web = await startWebServer();
  fake = await startFakeHost();
  browser = await launch();
  fake.st.caps = ['jcards1'];
  fake.st.prefs = { appearance: { language: 'zh', theme: 'light' },
    voice: { speak_replies: false, wake_enabled: false }, agent: { session_mode: 'shared' } };
  const last = new Map();
  const replies = new Set(['jcard_list', 'jcard_get', 'jcard_fitness', 'jcard_set', 'jcard_perm']);
  fake.st.onApp = async (connection, message, send) => {
    if (!replies.has(message.t)) return false;
    const result = backend(message, connection);
    if (message.t === 'jcard_fitness' || (message.t === 'jcard_get' && message.id === FITNESS_ID)) {
      last.set(message.op || 'get', { device: connection.devId, result });
    }
    await send(result);
    return true;
  };

  async function pair() {
    const page = await newPage(browser, 390, 844, 'light', { allow: [web.url, fake.relay + '/'], touch: true });
    await navigate(page, fake.newPairing(web.url + '?lang=zh'));
    await waitState(page, 'awaiting-approval');
    await fake.approve();
    await waitState(page, 'ready');
    await evaluate(page, "document.getElementById('phone-env-dismiss')?.click();if(!document.getElementById('a2hs').hidden)document.getElementById('a2hs-ok').click()");
    return page;
  }

  async function openFitness(page) {
    await press(page, '#orb');
    // The menu stacks cards. Tap the exposed title above the next card.
    await press(page, `#five-menu .fp-menu-card[data-card="${FITNESS_ID}"] h2`);
    await visible(page, '.jc-fitness');
  }

  async function save(page, operation) {
    last.delete(operation);
    await press(page, `${dialog} #fsSend`);
    await waitFor(page, `!document.querySelector(${q(dialog)})`);
    const response = last.get(operation)?.result;
    assert.equal(response?.ok, true, `Expected a saved ${operation} through Host.on_jcard`);
    return response.fitness;
  }

  const first = await pair();
  await press(first, '#setBtn');
  await press(first, '#set-cards-nav');
  const switchSelector = `[data-card="${FITNESS_ID}"] [role=switch]`;
  await waitFor(first, `document.querySelector(${q(switchSelector)})?.getAttribute('aria-checked')==='false'`);
  await press(first, switchSelector);
  await waitFor(first, `document.querySelector(${q(switchSelector)})?.getAttribute('aria-checked')==='true'`);
  await press(first, '#setBtn');
  await waitFor(first, 'document.querySelector("#settings").hidden');
  await openFitness(first);
  const firstDevice = last.get('get').device;
  const initial = last.get('get').result.fitness;
  assert.equal(initial.plan.confirmed, false);
  assert.deepEqual(initial.records, []);
  assert.deepEqual(initial.scenes.map(({ id }) => id), ['weekday', 'weekend', 'travel']);
  assert.deepEqual(initial.scenes.slice(0, 2).map(({ minutes }) => minutes), [10, 30]);

  await press(first, op('plan'));
  await visible(first, dialog);
  const days = [2, 4, 6];
  await setValue(first, 'goal', '3');
  for (let day = 1; day <= 7; day++) {
    const selector = `${field('days')}[value="${day}"]`;
    const checked = await evaluate(first, `document.querySelector(${q(selector)}).checked`);
    if (checked !== days.includes(day)) await press(first, selector);
  }
  await setValue(first, 'time', '18:43');
  if (!(await evaluate(first, `document.querySelector(${q(field('reminders'))})?.checked`))) {
    await press(first, field('reminders'));
  }
  const planned = await save(first, 'plan');
  assert.deepEqual(planned.plan, { goal: 3, days, time: '18:43', reminders: true, confirmed: true });

  await press(first, op('start'));
  await waitFor(first, `!document.querySelector(${q(op('start'))})`);
  assert.equal(last.get('start')?.result.fitness.current.status, 'started');
  await press(first, op('record'));
  await visible(first, dialog);
  const project = '河边散步';
  const note = '这条只留在本机';
  await setValue(first, 'project', project);
  await setValue(first, 'minutes', '17');
  await setValue(first, 'note', note);
  const trained = await save(first, 'record');
  assert.equal(trained.week.recorded, 1);
  assert.equal(trained.week.minutes, 17);
  assert.equal(trained.records[0].project, project);
  assert.equal(trained.records[0].note, note);
  await textContains(first, '.jc-fitness-history', project);
  await press(first, `.jc-fitness-history ${op('read')}`);
  const reader = '#rd[data-card-reader]:not([hidden])';
  await textContains(first, `${reader} #rdWords`, note);
  await waitFor(first, 'typeof history.state?.ajCardOverlay === "number"');
  // The shared reader suppresses trailing taps for 350 ms on open and close.
  await sleep(350);
  await press(first, `${reader} #rdReadBtn`);
  await waitFor(first, "document.querySelector('#rd').hidden && !document.querySelector('#five-page').hidden").catch(async error => {
    const details = await evaluate(first, `({
      readerClosed: document.querySelector('#rd').hidden,
      cardVisible: !document.querySelector('#five-page').hidden,
      cardOverlayEntry: typeof history.state?.ajCardOverlay === 'number',
      cardMenuEntry: history.state?.ajFive === 1
    })`);
    throw new Error(`Closing the fullscreen reader should return to the fitness card: ${JSON.stringify(details)}`, { cause: error });
  });
  await sleep(350);
  await press(first, '#five-page .fp-header .fp-back:first-child');
  await openFitness(first);
  await textContains(first, '.jc-fitness-history', project);
  assert.equal(last.get('get').result.fitness.week.recorded, 1);

  await press(first, op('template'));
  await press(first, `${dialog} #fsSlash`);
  await waitFor(first, 'navigator.clipboard.readText().then(data => data.includes("schemaVersion"))');
  const share = await evaluate(first, 'navigator.clipboard.readText()');
  const exported = JSON.parse(share);
  assert.deepEqual(exported, trained.publicTemplate);
  assert.deepEqual(Object.keys(exported).sort(), ['goal', 'scenes', 'schemaVersion']);
  for (const scene of exported.scenes) assert.deepEqual(Object.keys(scene).sort(), ['id', 'minutes', 'project']);
  for (const value of [project, note, '18:43', firstDevice]) assert.ok(!share.includes(value));
  assert.equal(exported.goal, 3);
  assert.deepEqual(first.offsite, []);
  assert.deepEqual(first.problems, []);
  await first.dispose();

  const second = await pair();
  await openFitness(second);
  assert.notEqual(last.get('get').device, firstDevice);
  const independent = last.get('get').result.fitness;
  assert.equal(independent.plan.goal, 2);
  assert.deepEqual(independent.records, []);
  assert.equal(independent.week.recorded, 0);
  await press(second, op('template'));
  await setValue(second, 'template', share);
  const imported = await save(second, 'import');
  assert.equal(imported.plan.goal, 3);
  assert.equal(imported.plan.reminders, false);
  assert.equal(imported.plan.confirmed, false);
  assert.deepEqual(imported.records, []);
  assert.deepEqual(second.offsite, []);
  assert.deepEqual(second.problems, []);
  await second.dispose();

  console.log('PASS paired Chromium + real Host.on_jcard: opt-in catalogue, saved plan, free-text check-in, fullscreen reader, persistence, paired-device isolation and private-data-free template import');
} finally {
  if (browser) await browser.close();
  if (fake) await fake.stop();
  if (web) await web.stop();
  rmSync(tmp, { recursive: true, force: true });
}
