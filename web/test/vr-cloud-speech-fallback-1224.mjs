// vr-cloud-speech-fallback-1224 in a real Chromium: a speech service (a real local HTTP server) dies in the middle of its
// answer, then the page loses its connection. Reply, poem and English card go on with the device's voice.
// Headless Chromium ships no speech voices, so speechSynthesis is a recorder; <audio>, the page and the transport are real.
//   CHROMIUM=<binary> node web/test/vr-cloud-speech-fallback-1224.mjs
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { join } from 'node:path';
import { evaluate, launch, navigate, newPage, rect, shoot, sleep, tap, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const out = process.env.SPEECH_FALLBACK_SHOTS || 'reports/qa/vr-cloud-speech-fallback-1224';
mkdirSync(out, { recursive: true });
const packs = Object.fromEntries(['tang-song-learning', 'english-word-learning'].map(id => {
  const root = new URL(`../../host/agentj/cardpacks/${id}/`, import.meta.url);
  const card = JSON.parse(readFileSync(new URL('card.json', root)));
  return [id, { ...card, on: true, official: true, entry: JSON.parse(readFileSync(new URL('sample/' + card.data.file, root))).lessons[0] }];
}));
const [poem, english] = Object.values(packs);
poem.entry.body = '春眠不觉晓，处处闻啼鸟。';
const REPLY = '这是一条比较长的回复，讲了三件事。', SCRIPT = '三件事，都办好了。';
const NOTICE = { zh: '朗读服务没接上，先用设备自带语音', en: "Read-aloud service unavailable. Using this device's voice for now." };
const wav = Buffer.alloc(44 + 16000);
wav.write('RIFF'); wav.writeUInt32LE(wav.length - 8, 4); wav.write('WAVEfmt ', 8);
wav.writeUInt32LE(16, 16); wav.writeUInt16LE(1, 20); wav.writeUInt16LE(1, 22);
wav.writeUInt32LE(8000, 24); wav.writeUInt32LE(16000, 28); wav.writeUInt16LE(2, 32); wav.writeUInt16LE(16, 34);
wav.write('data', 36); wav.writeUInt32LE(wav.length - 44, 40);

// The speech service: 'up' answers, 'dies' sends half a WAV and cuts the line, 'noise' sends bytes that are no audio,
// 'hangs' never finishes.
let mode = 'up', served = 0;
const service = createServer((req, res) => {
  served++;
  if (mode === 'hangs') return;
  const body = mode === 'noise' ? Buffer.from('this is not a sound') : wav;
  res.writeHead(200, { 'content-type': 'audio/wav', 'content-length': body.length });
  if (mode !== 'dies') return res.end(body);
  res.write(body.subarray(0, 4000), () => res.destroy());
});
await new Promise(done => service.listen(0, '127.0.0.1', done));
const speechUrl = `http://127.0.0.1:${service.address().port}/speak`;

const web = await startWebServer();
const host = await startFakeHost();
const browser = await launch({ args: ['--autoplay-policy=user-gesture-required'] });
const q = JSON.stringify;
try {
  for (const [width, lang, theme] of [[390, 'zh', 'light'], [1440, 'en', 'dark']]) {
    const touch = width === 390;
    mode = 'up';
    host.reset();
    host.st.caps = ['jcards1'];
    host.st.prefs = { appearance: { language: lang, theme }, voice: { speak_replies: false }, tts: { provider: 'phone', command: true,
      providers: ['phone'], voice: {}, compress: true, model: 'claude:haiku', models: [{ id: 'claude:haiku', name: 'Claude Haiku' }] } };
    const asked = [];
    host.st.onApp = async (_c, m, send) => {
      const answer = (t, values) => send({ t, r: m.r, ...values }).then(() => true);
      if (m.t === 'jcard_list') return answer('jcard_items', { cards: Object.values(packs).map(({ entry, ...c }) => c) });
      if (m.t === 'jcard_get') return answer('jcard_get', { ok: true, id: m.id, template: 'learning', links: [], actions: [],
        learning: { entry: packs[m.id].entry, position: 1, total: 1, completed: 0, today: null, revision: '0' } });
      if (m.t !== 'tts_get' && m.t !== 'tts_script') return false;
      asked.push(m.t);
      const script = m.card_kind === 'reply' ? { text: SCRIPT } : {};
      void (async () => {                                          // like the host, speech never holds up other requests
        let sound;
        try { sound = Buffer.from(await (await fetch(speechUrl, { method: 'POST' })).arrayBuffer()); }
        catch { return answer('tts_end', { ok: false, why: 'custom_tts', ...script }); }      // as serve.on_tts does
        await answer('tts_chunk', { i: 0, data: sound.toString('base64') });
        return answer('tts_end', { ok: true, bytes: sound.length, mime: 'audio/wav', ...script });
      })().catch(() => {});                                        // that connection may be gone by now
      return true;
    };
    const page = await newPage(browser, width, touch ? 844 : 900, theme, { allow: [web.url, host.relay + '/'], touch });
    const run = expr => evaluate(page, expr);
    const click = async selector => {                                                   // trusted input: a real gesture
      await run(`document.querySelector(${q(selector)}).scrollIntoView({block:'center',behavior:'instant'})`);
      const { x, y } = await rect(page, selector);
      if (touch) return tap(page, x, y);
      for (const type of ['mousePressed', 'mouseReleased']) {
        await page.send('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: 1 });
      }
    };
    const is = (selector, state) => waitFor(page, `document.querySelector(${q(selector)})?.dataset.state===${q(state)}`);
    const spoken = () => run('spokenTexts.join("|")');
    const open = async pack => {
      await waitFor(page, "import('./js/jcards.js').then(m => m.refresh()).then(list => list.length === 2)", 15000);
      await run(`import('./js/five-pages.js').then(m => m.openTarget(${q(pack.id)}))`);
      await waitFor(page, `document.querySelector('.jc-learning h2')?.textContent===${q(pack.entry.title)}`);
    };
    const ready = async () => {
      await waitState(page, 'ready');
      await waitFor(page, `document.body.innerText.includes(${q(REPLY)}) || !!document.querySelector('.jc-learning')`);
    };
    const play = '[data-learning-tts=body]', word = '[data-learning-tts=title]', back = '#five-page .fp-back', reply = '#speakBtn';
    try {
      await page.send('Page.addScriptToEvaluateOnNewDocument', { source: `(() => {
        const voice = lang => ({ lang, name: lang, default: true, localService: true });
        let last;
        window.spokenTexts = []; window.probes = []; window.notices = 0; window.calls = [];
        window.SpeechSynthesisUtterance = class { constructor(text) { this.text = text; this.volume = 1; } };
        window.finishUtterance = () => last?.onend?.();
        Object.defineProperty(window, 'speechSynthesis', { value: {
          getVoices: () => [voice('en-US'), voice('zh-CN')],
          speak(u) {
            if (u.volume === 0) { probes.push(navigator.userActivation.isActive); return; }
            last = u; spokenTexts.push(u.text); setTimeout(() => u.onstart?.(), 0);
          },
          cancel() { last = undefined; }, pause() { calls.push('pause'); }, resume() { calls.push('resume'); }
        } });
        const seen = new WeakMap();
        new MutationObserver(() => {
          for (const n of document.querySelectorAll('#toast, #notice-fifo')) {
            const on = n.classList.contains('on') && n.textContent.includes(${q(NOTICE[lang])});
            if (on && !seen.get(n)) notices++;
            seen.set(n, on);
          }
        }).observe(document, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['class'] });
      })()` });
      await navigate(page, host.newPairing(web.url + '?lang=' + lang));
      await waitState(page, 'awaiting-approval');
      await host.approve();
      await waitState(page, 'ready');
      await run("document.getElementById('phone-env-dismiss')?.click();if(!document.getElementById('a2hs').hidden)document.getElementById('a2hs-ok').click()");
      await host.addTurn({ k: 'phone', text: '进展如何？' }, REPLY);
      await waitFor(page, `document.body.innerText.includes(${q(REPLY)})`);

      // While the service works, its own audio plays and the device stays silent.
      await open(poem);
      await click(play);
      await is(play, 'playing');
      assert.deepEqual([await spoken(), await run('notices')], ['', 0]);
      await run(`document.querySelector(${q(play)}).click()`);
      await is(play, 'paused');

      // It dies in the middle of an answer: poem, English word, reply.
      mode = 'dies';
      await open(english);
      await click(word);
      await is(word, 'playing');
      assert.equal(await run('spokenTexts.at(-1)'), english.entry.title);
      await waitFor(page, 'notices===1');
      writeFileSync(join(out, `notice-${width}-${lang}-${theme}.png`), await shoot(page));
      await open(poem);
      const before = asked.length;
      await click(play);
      await is(play, 'playing');
      assert.equal(await run('spokenTexts.at(-1)'), poem.entry.body);
      const rounds = await run('spokenTexts.length');
      await run('finishUtterance()');                                                   // the loop goes on
      await waitFor(page, `spokenTexts.length===${rounds + 1} && spokenTexts.at(-1)===${q(poem.entry.body)}`);
      await click(play);
      await is(play, 'paused');
      await click(play);
      await is(play, 'playing');
      assert.deepEqual(await run('calls'), ['pause', 'resume']);
      assert.equal(asked.length, before + 1, 'pausing and resuming asks the service for nothing');
      await click(back);
      await sleep(150);
      await run('finishUtterance()');
      assert.equal(await run('spokenTexts.length'), rounds + 1, 'leaving the card ends the loop');
      await click(reply);
      await is(reply, 'playing');
      assert.equal(await run('spokenTexts.at(-1)'), SCRIPT, 'the spoken script that exists');
      await click(reply);
      await is(reply, 'idle');

      // Bytes that are no audio: the browser refuses them, and the same passage is read.
      mode = 'noise';
      await click(reply);
      await is(reply, 'playing');
      assert.equal(await run('spokenTexts.at(-1)'), SCRIPT);
      await click(reply);
      await is(reply, 'idle');

      // Leaving, or tapping again, while the service hangs is the owner's choice.
      mode = 'hangs';
      const heard = await run('spokenTexts.length');
      await click(reply);
      await is(reply, 'gen');
      await click(reply);
      await is(reply, 'idle');
      await open(poem);
      await click(play);
      await is(play, 'gen');
      await click(back);
      await sleep(200);
      assert.equal(await run('spokenTexts.length'), heard);

      // The connection to the host goes while it hangs: no waiting for the timeout.
      await click(reply);
      await is(reply, 'gen');
      host.kick();
      await waitFor(page, `spokenTexts.length===${heard + 1}`, 4000);
      assert.equal(await run('spokenTexts.at(-1)'), REPLY, 'no script arrived, so the whole reply');
      await is(reply, 'playing');
      await ready();
      await click(reply);
      await is(reply, 'idle');
      for (const [pack, button, text] of [[poem, play, poem.entry.body], [english, word, english.entry.title]]) {
        await open(pack);
        await click(button);
        await is(button, 'gen');
        const n = await run('spokenTexts.length');
        host.kick();
        await waitFor(page, `spokenTexts.length>${n}`, 4000);
        assert.equal(await run('spokenTexts.at(-1)'), text);
        await ready();
        await run("import('./js/relay.js').then(m => m.stopSpeech())");
      }

      assert.equal(await run('notices'), 1, 'one notice in the whole visit');
      assert.ok(!asked.includes('tts_script'), 'no rewrite is started for a fallback');
      assert.deepEqual(await run('probes'), [true], 'device voices primed once, inside a real gesture');
      assert.deepEqual(page.problems.filter(p => !/WebSocket|ERR_/.test(p)), []);
      assert.deepEqual(page.offsite, []);
      console.log('PASS speech fallback', width, lang, theme, 'service calls', served, 'readings', await run('spokenTexts.length'));
    } finally { await page.dispose(); }
  }
} finally {
  await browser.close(); await host.stop(); await web.stop();
  service.closeAllConnections(); service.close();
}
