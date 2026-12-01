// Chromium + an isolated paired Noise transport, backed by real host card storage and handlers.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { evaluate, launch, navigate, newPage, rect, shoot, tap, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';
import { DEFAULT_CARD_PALETTE } from '../public/js/jcard-default-palette.js';

const hostDir = fileURLToPath(new URL('../../host/', import.meta.url));
const localPython = join(hostDir, '.venv/bin/python');
const python = process.env.AJ_PYTHON || (existsSync(localPython) ? localPython : 'python3');
const tmp = mkdtempSync(join(tmpdir(), 'agentj-learning-browser-'));
const state = join(tmp, 'state'), cardDir = join(tmp, 'course'), sample = join(cardDir, 'sample');
mkdirSync(state);
mkdirSync(sample, { recursive: true });
const lesson = { title: '公版选读', body: '学而时习之，\n不亦说乎？' };
const payload = Buffer.from(JSON.stringify([lesson]));
const card = {
  schemaVersion: 1, id: 'source-reading', template: 'learning', version: '1',
  name: { zh: '公版选读', en: 'Public readings' }, description: { zh: '读一段公版古文', en: 'Study public-domain texts.' },
  icon: 'book', accent: 'noir', data: { file: 'lessons.json' },
  learningSources: [{
    id: 'reader', repo: 'fixtures/public-reader', commit: '1'.repeat(40), path: 'readings.json',
    sha256: createHash('sha256').update(payload).digest('hex'), items: ['*'],
    fields: { title: 'title', body: 'body' }, credit: '公版选读库', license: 'Public Domain'
  }]
};
writeFileSync(join(cardDir, 'card.json'), JSON.stringify(card));
writeFileSync(join(sample, 'lessons.json'), JSON.stringify({
  schemaVersion: 1, lessons: [{ id: 'first', title: lesson.title, remote: { source: 'reader', index: 0 }, sections: [] }]
}));
writeFileSync(join(tmp, 'readings.json'), payload);

function backend(message, device = '') {
  const source = `
import json, pathlib, sys
from unittest.mock import patch
from agentj import jcards, jcards_learning, jcards_pkg
root, folder, data = map(pathlib.Path, sys.argv[1:4])
m = json.loads(sys.argv[4])
dev = sys.argv[5]
cid, kind, lang = m.get('id'), m['t'], m.get('lang', 'zh')
if kind == 'install':
    local = folder.parent / "local-course"
    (local / "sample").mkdir(parents=True)
    doc = json.loads((folder / "card.json").read_bytes())
    del doc["learningSources"]
    doc.update(id="local-learning", name={"zh": "唐诗选读", "en": "Tang Poems"}, learningScript="t2s")
    (local / "card.json").write_text(json.dumps(doc))
    (local / "sample" / "lessons.json").write_text(json.dumps({"schemaVersion": 1, "lessons": [
        {"id": "spring", "title": "春晓", "body": "春眠不覺曉。",
         "sections": [{"title": "逐字拆解", "text": "覺｜察覺"}]},
        {"id": "night", "title": "静夜思", "body": "疑是地上霜，低頭思故鄉。", "sections": []}
    ]}, ensure_ascii=False))
    result = {"local": jcards.apply(root, local), "imported": jcards.apply(root, folder)}
elif kind == 'jcard_list':
    result = jcards.phone_list(root, lang, include_learning=m.get('learning') is True)
elif kind == 'jcard_get':
    result = jcards.phone_get(root, cid, lang, learning_device=dev)
elif kind == 'jcard_learning':
    result = jcards_learning.change(root, cid, dev, m)
elif kind == 'jcard_perm':
    doc = jcards.find(root, cid)['doc']
    result = {'ok': True, 'id': cid, 'text': jcards_pkg.summary_text(doc, lang, None), 'digest': jcards_pkg.digest(doc)}
elif kind == 'jcard_set':
    with patch('agentj.jcards_learning_sources.fetch', return_value=data.read_bytes()) as fetch:
        ok = jcards.set_on(root, cid, m['on'], seen=m.get('seen'), egress=lambda: True)
    result = {'ok': ok, 'id': cid, 'on': bool(jcards.find(root, cid)['on']), '_fetches': fetch.call_count}
print(json.dumps(result, ensure_ascii=False))
`;
  return JSON.parse(execFileSync(python, [
    '-c', source, state, cardDir, join(tmp, 'readings.json'), JSON.stringify(message), device
  ], {
    cwd: hostDir, env: { ...process.env, PYTHONPATH: hostDir, PYTHONDONTWRITEBYTECODE: '1',
      XDG_CONFIG_HOME: join(tmp, 'config'), XDG_DATA_HOME: join(tmp, 'data'), AGENTJ_STATE_DIR: state },
    encoding: 'utf8'
  }));
}
const q = JSON.stringify;
const click = (p, selector) => evaluate(p, `document.querySelector(${q(selector)}).click()`);
const textIs = (p, selector, value) => waitFor(p, `document.querySelector(${q(selector)})?.textContent===${q(value)}`);
const open = (p, id) => evaluate(p, `import('./js/five-pages.js').then(m=>m.openTarget(${q(id)}))`);

// Additional rows may point to unpacked, verified Host wheels or the exact staged seat overlay.
// Each row supplies { name, host, version, learning }. The integration source is always checked.
function seatCatalogue(seat, request) {
  const fixture = `
import asyncio, json, pathlib, sys
from agentj import __version__, serve
from agentj.state import State

assert pathlib.Path(serve.__file__).resolve().is_relative_to(pathlib.Path.cwd())
st = State(pathlib.Path(sys.argv[1]) / 'state')
st.init(relay='ws://127.0.0.1:1')
host = serve.Host.__new__(serve.Host)
host.st, host.lang = st, 'zh'
session = serve.Session(cid=1, state='ready', p33=True, name='遥控器', device='isolated')
request = json.load(sys.stdin)
result = []

async def respond(current, frame):
    assert current is session and frame['r'] == request['r']
    result.append(frame)
    return True

host.send_app = respond
asyncio.run(host.on_jcard(session, 'jcard_list', request))
assert len(result) == 1 and result[0]['t'] == 'jcard_items'
print(json.dumps({'version': __version__, 'frame': result[0]}, ensure_ascii=False))
`;
  const isolated = mkdtempSync(join(tmp, 'catalogue-'));
  try {
    return JSON.parse(execFileSync(python, ['-c', fixture, isolated], {
      cwd: seat.host, input: q(request), encoding: 'utf8',
      env: { ...process.env, HOME: isolated, XDG_CONFIG_HOME: join(isolated, 'config'),
        XDG_DATA_HOME: join(isolated, 'data'), XDG_STATE_HOME: join(isolated, 'xdg-state'),
        AGENTJ_STATE_DIR: join(isolated, 'state'), AGENTJ_TEST: '1',
        PYTHONPATH: seat.host, PYTHONDONTWRITEBYTECODE: '1' }
    }));
  } finally {
    rmSync(isolated, { recursive: true, force: true });
  }
}

async function settingsCatalogue(browser, web, fake) {
  const matrixPath = process.env.LEARNING_CARD_SEAT_MATRIX;
  const extra = matrixPath ? JSON.parse(readFileSync(matrixPath, 'utf8')) : [];
  const version = readFileSync(join(hostDir, 'agentj/__init__.py'), 'utf8').match(/__version__ = "([^"]+)"/)[1];
  const seats = [...extra, { name: 'candidate-source', host: hostDir, version, learning: true }];
  const out = process.env.LEARNING_CARD_SETTINGS_SHOTS;
  if (out) mkdirSync(out, { recursive: true });
  const learningNames = { 'tang-song-learning': '唐诗宋词', 'english-word-learning': '英语单词' };
  const learningIds = Object.keys(learningNames);
  const menuColors = {
    light: { background: '#faf9f5', panel: '#f0eee6', text: '#141414', accent: '#141414', line: '#e3dacc' },
    dark: { background: '#2c2b26', panel: '#3a3934', text: '#faf9f5', accent: '#faf9f5', line: '#535149' }
  };
  for (const seat of seats) for (const scheme of ['light', 'dark']) {
    assert.match(seat.name, /^[a-z0-9-]+$/);
    assert.equal(typeof seat.learning, 'boolean');
    const expected = seat.learning ? learningIds : [];
    fake.reset();
    fake.st.version = seat.version;
    fake.st.caps = ['jcards1'];
    fake.st.prefs = { appearance: { language: 'zh', theme: scheme }, voice: { speak_replies: false } };
    const requests = [];
    fake.st.onApp = async (_connection, msg, send) => {
      if (msg.t !== 'jcard_list') return false;
      const result = seatCatalogue(seat, msg);
      assert.equal(result.version, seat.version);
      requests.push({ learning: msg.learning, cards: result.frame.cards });
      await send(result.frame);
      return true;
    };
    const page = await newPage(browser, 390, 844, scheme, { allow: [web.url, fake.relay + '/'], touch: true });
    try {
      const phoneTap = async selector => {
        await waitFor(page, `document.querySelector(${q(selector)})?.getClientRects().length > 0`);
        await evaluate(page, `document.querySelector(${q(selector)}).scrollIntoView({block:'center',behavior:'instant'})`);
        const { x, y } = await rect(page, selector);
        assert.ok(await evaluate(page, `!!document.elementFromPoint(${x},${y})?.closest(${q(selector)})`), `${selector} is obscured`);
        await tap(page, x, y);
      };
      await navigate(page, fake.newPairing(web.url + '?lang=zh'));
      await waitState(page, 'awaiting-approval');
      await fake.approve();
      await waitState(page, 'ready');
      await evaluate(page, "document.getElementById('phone-env-dismiss')?.click();if(!document.getElementById('a2hs').hidden)document.getElementById('a2hs-ok').click()");
      await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J', version: seat.version });
      await fake.send({ t: 'theme', v: 1, id: `settings-${scheme}`, colors: { menu: menuColors[scheme] } });
      await waitFor(page, `getComputedStyle(document.documentElement).getPropertyValue('--menu-bg').trim()===${q(menuColors[scheme].background)}`);
      await phoneTap('#setBtn');
      await waitFor(page, `document.querySelector('#set-hostver')?.textContent.includes(${q(seat.version)})`);
      const settingsGap = await evaluate(page, `Math.round(document.querySelector('#set-s-tools').getBoundingClientRect().top -
        document.querySelector('#set-s-rescue').getBoundingClientRect().bottom)`);
      assert.equal(settingsGap, 24, 'approved mobile Settings group spacing');
      const webVersion = await evaluate(page, "document.querySelector('#set-webver').textContent");
      await phoneTap('#set-cards-nav');
      const list = '#set-cards-list';
      await waitFor(page, `document.querySelector('${list} [data-card=notes]')?.getClientRects().length > 0`);
      const painted = await evaluate(page, `(() => {
        const box = document.querySelector('${list}');
        const rows = [...box.children];
        const headings = rows.filter(e => e.matches('h3'));
        const ids = rows.slice(rows.indexOf(headings[0]) + 1, rows.indexOf(headings[1]))
          .filter(e => e.dataset.card && e.getClientRects().length).map(e => e.dataset.card);
        const titles = Object.fromEntries(ids.map(id => [id, box.querySelector('[data-card='+id+'] b').textContent]));
        const canvas = getComputedStyle(document.querySelector('#settings .setbox')).backgroundColor;
        return { heading: headings[0]?.textContent, ids, titles, canvas, all: rows.filter(e => e.dataset.card).map(e => e.dataset.card), width: innerWidth };
      })()`);
      assert.equal(painted.heading, '官方卡片');
      assert.equal(painted.width, 390);
      const channels = painted.canvas.match(/\d+/g).slice(0, 3).map(Number);
      assert.ok(channels.every(n => scheme === 'light' ? n > 200 : n < 80), `${scheme} Settings canvas: ${painted.canvas}`);
      assert.ok(painted.ids.includes('notes'));
      assert.ok(requests.length > 0 && requests.every(r => r.learning === true), 'the preview requests the learning capability');
      const hostOfficial = requests.at(-1).cards.filter(c => c.official).map(c => c.id);
      assert.deepEqual(painted.ids, hostOfficial, 'Settings reflects the official catalogue returned by the host');
      assert.deepEqual(learningIds.filter(id => painted.ids.includes(id)), expected, `${seat.name} ${seat.version} official learning cards`);
      assert.deepEqual(learningIds.filter(id => painted.all.includes(id)), expected);
      for (const id of expected) assert.equal(painted.titles[id], learningNames[id]);
      const iconFills = await evaluate(page, `Object.fromEntries(${q(expected)}.map(id => {
        const rgb = getComputedStyle(document.querySelector('${list} [data-card='+id+'] .jc-dot')).backgroundColor;
        const fill = '#' + rgb.match(/\\d+/g).slice(0, 3)
          .map(value => Number(value).toString(16).padStart(2, '0')).join('');
        return [id, fill];
      }))`);
      assert.ok(Object.values(iconFills).every(fill => DEFAULT_CARD_PALETTE.includes(fill)), `${scheme} learning card swatches are assigned`);
      assert.equal(new Set(Object.values(iconFills)).size, expected.length, `${scheme} learning cards use separate swatches`);
      assert.equal(new Set(painted.all).size, painted.all.length, 'each card has one Settings row');
      assert.deepEqual(page.problems, []);
      assert.deepEqual(page.offsite, []);
      if (out && seat.learning) {
        await evaluate(page, `document.querySelector('${list} [data-card=${learningIds[0]}]').scrollIntoView({block:'center',behavior:'instant'})`);
        await evaluate(page, 'document.fonts.ready.then(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))))');
        assert.ok(await evaluate(page, `${q(learningIds)}.every(id => {
          const r = document.querySelector('${list} [data-card='+id+']').getBoundingClientRect();
          const hit = document.elementFromPoint(r.x+r.width/2, r.y+r.height/2);
          return hit?.closest('[data-card]')?.dataset.card === id;
        })`), 'both learning rows are visible in the screenshot');
        writeFileSync(join(out, `${seat.name}-settings-cards-390-${scheme}.png`), await shoot(page));
      }
      console.log('LEARNING_SETTINGS ' + q({ seat: seat.name, hostVersion: seat.version, webVersion, scheme, settingsGap,
        canvas: painted.canvas, official: painted.ids, iconFills }));
    } finally {
      await page.dispose();
    }
  }
}

let web, fake, browser;
try {
  const installed = backend({ t: 'install' });
  assert.equal(installed.local.ok, true);
  assert.equal(installed.imported.ok, true, JSON.stringify(installed.imported.errors));
  web = await startWebServer({ publicDir: process.env.LEARNING_WEB_PUBLIC_DIR });
  fake = await startFakeHost();
  browser = await launch();
  fake.st.caps = ['jcards1'];
  const downloads = [];
  const replies = { jcard_list: 'jcard_items', jcard_get: 'jcard_get', jcard_learning: 'jcard_learning', jcard_perm: 'jcard_perm', jcard_set: 'jcard_res' };
  fake.st.onApp = async (connection, m, send) => {
    if (!Object.hasOwn(replies, m.t)) return false;
    const { _fetches, ...result } = backend(m, connection.devId);
    if (m.t === 'jcard_set') downloads.push({ seen: m.seen, count: _fetches });
    await send({ t: replies[m.t], r: m.r, ...result });
    return true;
  };
  async function pair() {
    const p = await newPage(browser, 390, 844, 'light', { allow: [web.url, fake.relay + '/'], touch: true });
    await navigate(p, fake.newPairing(web.url + '?lang=zh'));
    await waitState(p, 'awaiting-approval');
    await fake.approve();
    await waitState(p, 'ready');
    await evaluate(p, "document.getElementById('phone-env-dismiss')?.click();if(!document.getElementById('a2hs').hidden)document.getElementById('a2hs-ok').click()");
    await evaluate(p, "import('./js/jcards.js').then(m=>m.refresh())");
    return p;
  }
  const first = await pair();
  await open(first, 'local-learning');
  await textIs(first, '.jc-learning h2', '春晓');
  await textIs(first, '.jc-learning .codeblock code', '春眠不觉晓。');
  await textIs(first, '.jc-learning-breakdown th', '觉');
  await click(first, '[data-learn-op=script]');
  await textIs(first, '.jc-learning .codeblock code', '春眠不覺曉。');
  await textIs(first, '.jc-learning-breakdown th', '覺');
  await click(first, '[data-learn-op=next]');
  await textIs(first, '.jc-learning-today', '今天读到第 2 课');
  await textIs(first, '.jc-learning .codeblock code', '疑是地上霜，低頭思故鄉。');
  await click(first, '[data-learn-op=mark]');
  await waitFor(first, "document.querySelector('[data-learn-op=mark]')?.dataset.done==='true'");
  await first.dispose();

  const second = await pair();
  await open(second, 'local-learning');
  await textIs(second, '.jc-learning h2', '春晓');
  await textIs(second, '.jc-learning .codeblock code', '春眠不觉晓。');
  await textIs(second, '.jc-learning-today', '今天还没记录');
  await evaluate(second, "import('./js/settings.js').then(m=>m.open())");
  await click(second, '#set-cards-nav');
  await evaluate(second, "import('./js/jcards.js').then(m=>m.refresh())");
  const sw = '[data-card=source-reading] [role=switch]';
  await waitFor(second, `!!document.querySelector(${q(sw)})`);
  await evaluate(second, `document.querySelector(${q(sw)}).scrollIntoView({block:'center',behavior:'instant'})`);
  await waitFor(second, `document.querySelector(${q(sw)})?.matches('[aria-checked="false"]:not(:disabled)')`);
  await waitFor(second, `document.querySelector(${q(sw)})?.getAttribute('aria-checked')==='false'`);
  await click(second, sw);
  await waitFor(second, `document.querySelector('[data-card=source-reading] .jc-src')?.textContent.includes('SHA-256:')
    && document.querySelector(${q(sw)})?.matches('[aria-checked="false"]:not(:disabled)')`);
  assert.equal(downloads.length, 0, 'review alone cannot download');
  await click(second, sw);
  await waitFor(second, `document.querySelector(${q(sw)})?.getAttribute('aria-checked')==='true'`);
  assert.equal(await evaluate(second, "document.getElementById('confirm').hidden"), true);
  assert.equal(downloads.length, 1);
  assert.match(downloads[0].seen, /^[0-9a-f]{16}$/);
  assert.equal(downloads[0].count, 1);
  await evaluate(second, "import('./js/settings.js').then(m=>m.close())");
  await open(second, card.id);
  await textIs(second, '.jc-learning .codeblock code', lesson.body);
  assert.ok(await evaluate(second, "!document.querySelector('[data-learn-op=script]')"));
  assert.deepEqual(second.problems, []);
  await second.dispose();
  console.log('PASS paired Chromium + real card handlers: reading scripts, remote isolation, dialog-free download, pinned lesson');
  await settingsCatalogue(browser, web, fake);
} finally {
  if (browser) await browser.close();
  if (fake) await fake.stop();
  if (web) await web.stop();
  rmSync(tmp, { recursive: true, force: true });
}
