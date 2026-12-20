// Chromium clicks → paired test transport → real Host.on_tts → isolated PCM command.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { evaluate, launch, navigate, newPage, rect, shoot, tap, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const out = process.env.CARD_TTS_SHOTS || 'reports/qa/vr-card-tts-1219';
mkdirSync(out, { recursive: true });
const host = fileURLToPath(new URL('../../host/', import.meta.url));
function request(message, hints, fail) {
  const code = `
import asyncio, json, sys
from test_card_tts import CardSpeech, shared_tts
async def handle():
    m, hints, fail = json.load(sys.stdin)
    test = CardSpeech()
    try:
        await test.asyncSetUp()
        ctx = test.host.preferences['voice']['tts']
        if hints is not None:
            ctx['voice_hints'] = hints
        if fail:
            ctx.update(shared_provider='elevenlabs', command=[sys.executable, '-c', 'raise SystemExit(2)', '{output}'])
        result = {'view': shared_tts.view(test.host)}
        if m:
            await test.host.on_tts(test.session, m)
            result['frames'] = [c.args[1] for c in test.host.send_app.call_args_list]
            if test.events.exists():
                result['env'] = json.loads(test.events.read_text())[1]
        test.cloud.assert_not_called()
        print(json.dumps(result))
    finally:
        test.doCleanups()
asyncio.run(handle())
`;
  return JSON.parse(execFileSync(process.env.AJ_PYTHON || join(host, '.venv/bin/python'), ['-c', code], {
    cwd: join(host, 'tests'), input: JSON.stringify([message, hints, fail]),
    env: { PYTHONPATH: '..', AGENTJ_TEST: '1', PATH: process.env.PATH }
  }));
}

const cards = ['tang-song-learning', 'english-word-learning'].map(id => {
  const root = join(host, 'agentj/cardpacks', id);
  const card = JSON.parse(readFileSync(join(root, 'card.json')));
  const entry = JSON.parse(readFileSync(join(root, 'sample', card.data.file))).lessons[0];
  if (id === 'tang-song-learning') entry.body = '春眠不觉晓，处处闻啼鸟。';
  return { ...card, entry, on: true, official: true };
});
const { view } = request(null);
assert.equal(view.provider, 'phone');
assert.equal(view.command, true);
const web = await startWebServer();
const fake = await startFakeHost();
const browser = await launch();
const calls = [];
let fail = false;
try {
  fake.st.caps = ['jcards1'];
  fake.st.prefs = { appearance: { language: 'zh' }, voice: { speak_replies: false }, tts: view };
  const preferences = () => fake.send({ t: 'preferences', value: fake.st.prefs,
    host: { version: '0.31.23', settable: ['voice.tts.voice_hints'] } });
  fake.st.onApp = async (_c, m, send) => {
    const answer = (t, values) => send({ t, r: m.r, ...values });
    if (m.t === 'jcard_list') await answer('jcard_items', { cards: cards.map(({ entry, ...c }) => c) });
    else if (m.t === 'jcard_get') await answer('jcard_get', { ok: true, id: m.id, template: 'learning', links: [], actions: [],
      learning: { entry: cards.find(c => c.id === m.id).entry, position: 1, total: 1, completed: 0, today: null, revision: '0' } });
    else if (m.t === 'tts_status') await answer('tts_status_res', { ok: true, view });
    else if (m.t === 'pref_set' && m.key === 'voice.tts.voice_hints') {
      view.voice_hints = m.value;
      await answer('pref_res', { ok: true, key: m.key });
      await preferences();
    } else if (m.t === 'tts_get') {
      assert.equal(m.shared, true);
      assert.equal(m.command, true);
      assert.equal('text' in m, m.card_kind !== 'reply');
      assert.equal('id' in m, m.card_kind === 'reply');
      const { frames, env } = request(m, view.voice_hints, fail);
      calls.push(env || { why: frames.at(-1).why });
      for (const frame of frames) await send(frame);
    } else return false;
    return true;
  };
  const page = await newPage(browser, 390, 844, 'dark', { touch: true, allow: [web.url, fake.relay + '/'] });
  const run = expr => evaluate(page, expr);
  const click = async sel => {
    await waitFor(page, `document.querySelector('${sel}')?.getClientRects().length`);
    await run(`document.querySelector('${sel}').scrollIntoView({block:'center',behavior:'instant'})`);
    const { x, y } = await rect(page, sel);
    await tap(page, x, y);
  };
  const check = async (n, kind, hint, trigger = 'manual') => {
    await waitFor(page, 'window.starts >= ' + n, 15000);
    assert.deepEqual(calls[n - 1], { AGENTJ_TTS_CARD_KIND: kind, AGENTJ_TTS_TRIGGER: trigger,
      ...(hint && { AGENTJ_TTS_VOICE_HINT: hint }) });
  };
  await navigate(page, fake.newPairing(web.url + '?lang=zh'));
  await waitState(page, 'awaiting-approval');
  await fake.approve();
  await waitState(page, 'ready');
  await run(`document.getElementById('phone-env-dismiss')?.click();
    if (!document.getElementById('a2hs').hidden) document.getElementById('a2hs-ok').click();
    window.starts = 0;
    const play = HTMLMediaElement.prototype.play;
    HTMLMediaElement.prototype.play = function() {
      if (!this.muted && this.src.startsWith('blob:')) starts++;
      return play.call(this);
    }; void 0`);
  await preferences();
  await fake.addTurn({ k: 'phone', text: 'Read it' }, 'A reply');
  await waitFor(page, "document.body.innerText.includes('A reply')");
  await click('#speakBtn');
  await check(1, 'reply', 'warm');
  fake.st.prefs.voice.speak_replies = true;
  await preferences();
  await waitFor(page, "import('./js/settings.js').then(m => m._debug().prefs?.voice?.speak_replies === true)");
  const turn = await fake.addTurn({ k: 'phone', text: 'Read again' }, '', 'open');
  await fake.updateTurn(turn.id, { end: 'done', reply: { text: 'A reply' } });
  await check(2, 'reply', 'warm', 'auto');
  await run("import('./js/jcards.js').then(m => m.refresh())");
  const open = async id => {
    await run(`import('./js/five-pages.js').then(m => m.openTarget('${id}'))`);
    await waitFor(page, `document.querySelector('.jc-learning h2')?.textContent===${JSON.stringify(cards.find(c=>c.id===id).entry.title)}`);
  };
  const body = '[data-learning-tts=body]';
  await open(cards[0].id);
  await click(body);
  await check(3, 'poem', 'warm');
  await open(cards[1].id);
  await click('[data-learning-tts=title]');
  await check(4, 'english', 'bright');
  await click('#setBtn');
  await click('#set-tts-nav');
  await waitFor(page, "document.querySelector('#tts-provider').value==='command'");
  writeFileSync(join(out, 'voices.png'), await shoot(page));
  await click('#tts-assist');
  await waitFor(page, "!document.querySelector('#fsEd').hidden");
  await run("document.getElementById('fsText').value = '回复 = warm\\n诗词 = alto\\n英语 = '");
  await click('#fsSend');
  await waitFor(page, "document.querySelector('#fsEd').hidden && document.querySelector('#tts-voice').textContent.includes('alto')");
  await click('#setBtn');
  await click(body);
  await check(5, 'english', '');
  fail = true;
  await open(cards[0].id);
  await click(body);
  await waitFor(page, "document.body.innerText.includes('主机自定义语音合成失败')", 15000);
  writeFileSync(join(out, 'failed.png'), await shoot(page));
  assert.deepEqual(calls[5], { why: 'custom_tts' });
  assert.equal(await run('starts'), 5);
  // Without a registered command, local voices keep working and an old onend cannot restart a loop.
  delete view.command;
  delete view.voice_hints;
  await run(`window.localCount = 0;
    window.SpeechSynthesisUtterance = class {};
    Object.defineProperty(window, 'speechSynthesis', { value: {
      getVoices: () => [{lang:'zh-CN', name:'local', localService:true, default:true}],
      speak: u => { window.lastNative = u; localCount++; u.onstart(); },
      cancel: () => { window.cancelled = true; }
    }}); void 0`);
  await preferences();
  await waitFor(page, "document.querySelector('#tts-provider').value==='phone'");
  await run("document.querySelector('[data-learning-tts=body]').click()");
  await waitFor(page, 'localCount===1');
  await run("window.cancelled=false; document.querySelector('#five-page .fp-back').click(); lastNative.onend()");
  assert.deepEqual(await run('[cancelled, localCount]'), [true, 1]);
  await open(cards[0].id);
  assert.equal(await run('localCount'), 1);
  assert.equal(calls.length, 6);
  assert.deepEqual(fake.st.errors, []);
  assert.deepEqual(page.problems, []);
  writeFileSync(join(out, 'command.json'), JSON.stringify(calls, null, 2));
  console.log('PASS three card types, auto reply, voice edit, empty hint and failed command without cloud');
} finally { await browser.close(); await fake.stop(); await web.stop(); }
