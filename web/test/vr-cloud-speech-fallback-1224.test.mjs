// vr-cloud-speech-fallback-1224: a host reading that fails goes on with this device's own voice.
// The real api.js request code and the real Speaker run in one context; the host, the clock and the voices are stand-ins.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const read = path => readFileSync(new URL('../public/js/' + path, import.meta.url), 'utf8');
const api = read('api.js'), speak = read('speak.js');
const plain = source => source.replace(/^import .*;$/gm, '').replaceAll('export const', 'const')
  .replaceAll('export function', 'function').replace('export class Speaker', 'class Speaker');
const POEM = '春眠不觉晓，处处闻啼鸟。', WORD = 'serendipity';
const CARDS = {
  reply: { id: 7, words: '这是一条很长的回复。', opts: {} },
  poem: { id: 'learning:tang-song-learning:1:body', words: POEM, opts: { raw: true, loop: true, cardKind: 'poem' } },
  english: { id: 'learning:english-word-learning:1:title', words: WORD, opts: { raw: true, loop: true, cardKind: 'english' } }
};
const settle = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };

function world({ voices = ['zh-CN', 'en-US'], play } = {}) {
  const w = { sent: [], events: [], notices: [], spoken: [], timers: new Map(), ends: new Set(), live: true, cancels: 0, paused: 0,
    resumed: 0, probes: 0, activation: { isActive: true } };
  let ids = 0;
  class FakeAudio {
    constructor() { this.paused = true; w.audio = this; }
    play() { this.paused = false; return (!this.muted && play ? play(this) : Promise.resolve()); }
    pause() { this.paused = true; }
    removeAttribute() { this.src = ''; }
  }
  const speechSynthesis = {
    getVoices: () => voices.map(lang => ({ lang, name: lang, localService: true, default: true })),
    speak(u) { if (u.volume === 0) { w.probes++; return; } w.spoken.push(u); u.onstart?.(); },
    cancel() { w.cancels++; }, pause() { w.paused++; }, resume() { w.resumed++; }
  };
  const ctx = w.ctx = vm.createContext({
    gen: () => (w.live ? w : null), onGenEnd: (g, fn) => { w.ends.add(fn); return () => w.ends.delete(fn); },
    newId: () => 'r' + ++ids, sendApp: async m => { w.sent.push(m); },
    setTimeout: (fn, ms) => { const id = ++ids; w.timers.set(id, { fn, ms }); return id; }, clearTimeout: id => w.timers.delete(id),
    Audio: FakeAudio, Blob, atob, btoa, Uint8Array, URL,
    RelayMD: { parse: text => [{ text }] },
    window: { speechSynthesis, SpeechSynthesisUtterance: class { constructor(text) { this.text = text; } }, AbortController,
      navigator: { userActivation: w.activation } },
    onState: (...args) => w.events.push(args), onNotice: why => w.notices.push(why)
  });
  vm.runInContext(plain(api.slice(api.indexOf('const speechWait ='), api.indexOf('// P67:'))), ctx);
  vm.runInContext(plain(speak), ctx);
  vm.runInContext('const speaker = new Speaker(onState, onNotice);', ctx);
  w.speaker = vm.runInContext('speaker', ctx);
  w.ends.add(() => w.speaker.offline());                          // app.js onReady puts this one ahead of every request
  w.shared = value => { ctx.value = value; vm.runInContext('configureSharedSpeech(value)', ctx); };
  w.shared({ provider: 'phone', command: true, compress: true, model: 'm', models: [{ id: 'm' }] });
  w.tap = async ({ id, words, opts }) => { w.job = w.speaker.tap(id, words, opts); await settle(); };
  w.answer = async m => { ctx.frame = { r: w.sent.at(-1).r, ...m }; vm.runInContext('routeSpeech(frame)', ctx); await settle(); };
  w.audioAnswer = async extra => {
    await w.answer({ t: 'tts_chunk', i: 0, data: btoa('audio') });
    await w.answer({ t: 'tts_end', ok: true, bytes: 5, mime: 'audio/wav', ...extra });
  };
  w.expire = async ms => { for (const [id, t] of [...w.timers]) if (t.ms === ms) { w.timers.delete(id); t.fn(); } await settle(); };
  w.disconnect = async () => { w.live = false; for (const fn of [...w.ends]) fn(); await settle(); };
  w.last = () => w.events.at(-1);
  w.requests = () => w.sent.map(m => m.t);
  return w;
}
const notSupported = () => Promise.reject(Object.assign(new Error('bad'), { name: 'NotSupportedError' }));
const FAULTS = {
  'the client timeout': async (w, kind) => w.expire(kind === 'reply' ? 190000 : 90000),
  'a lost connection': w => w.disconnect(),
  'a service the host cannot reach or wait for': w => w.answer({ t: 'tts_end', ok: false, why: 'custom_tts' }),
  'a broken stream': w => w.answer({ t: 'tts_end', ok: true, bytes: 9, mime: 'audio/wav' }),
  'audio the browser cannot decode': w => w.audioAnswer()
};

for (const [kind, card] of Object.entries(CARDS)) {
  for (const [name, fault] of Object.entries(FAULTS)) {
    test(`${kind}: ${name} → the device reads the same passage, one request, one notice`, async () => {
      const w = world({ play: notSupported });
      await w.tap(card);
      assert.deepEqual(w.last().slice(0, 2), [card.id, 'gen']);
      await fault(w, kind);
      assert.equal(w.spoken.map(u => u.text).join(''), card.words);
      assert.equal(w.spoken[0].voice.lang, kind === 'english' ? 'en-US' : 'zh-CN');
      assert.deepEqual(w.last().slice(0, 2), [card.id, 'playing']);
      assert.ok(!w.events.some(e => e[1] === 'failed' || e[1] === 'idle'), 'the button never flashes back');
      assert.deepEqual(w.requests(), ['tts_get']);
      assert.deepEqual(w.notices, ['host_fallback']);
      assert.equal(w.ends.size, 1, 'only the page keeps its listener on the connection');
    });
  }

  test(`${kind}: no local voice → only then the original error`, async () => {
    const w = world({ voices: ['fr-FR'] });
    await w.tap(card);
    await w.answer({ t: 'tts_end', ok: false, why: 'custom_tts' });
    assert.deepEqual(w.last(), [card.id, 'failed', 'custom_tts']);
    assert.deepEqual([w.spoken.length, w.notices.length], [0, 0]);
  });

  test(`${kind}: the owner's stop, and a second tap while loading, never fall back`, async () => {
    for (const leave of [w => w.speaker.stop(), w => w.tap(card)]) {
      const w = world();
      await w.tap(card);
      await leave(w);
      await settle();
      await w.disconnect();
      assert.deepEqual(w.last().slice(0, 2), [card.id, 'idle']);
      assert.deepEqual([w.spoken.length, w.notices.length, w.sent.length], [0, 0, 1]);
      assert.equal(w.timers.size, 0);
    }
  });

  test(`${kind}: taps after a fallback control the device voice and send nothing`, async () => {
    const w = world();
    await w.tap(card);
    await w.answer({ t: 'tts_end', ok: false, why: 'network' });
    await w.tap(card);
    if (kind === 'reply') {                                    // a reply stops, as it does with host audio
      assert.deepEqual(w.last().slice(0, 2), [card.id, 'idle']);
    } else {                                                   // a card pauses and resumes, and goes round and round
      assert.deepEqual([w.last()[1], w.paused], ['paused', 1]);
      await w.tap(card);
      assert.deepEqual([w.last()[1], w.resumed], ['playing', 1]);
      for (let n = 2; n < 5; n++) {
        w.spoken.at(-1).onend();
        assert.deepEqual([w.spoken.length, w.spoken.at(-1).text], [n, card.words]);
      }
      w.speaker.stop();
    }
    const heard = w.spoken.length;
    w.spoken.at(-1).onend();
    assert.equal(w.spoken.length, heard, 'a stopped loop stays stopped');
    assert.deepEqual(w.requests(), ['tts_get']);
  });
}

test('reply: an existing spoken script is read, whether the audio failed on the host or here', async () => {
  for (const fail of [w => w.answer({ t: 'tts_end', ok: false, why: 'custom_tts', text: '短稿。' }), w => w.audioAnswer({ text: '短稿。' })]) {
    const w = world({ play: notSupported });
    await w.tap(CARDS.reply);
    await fail(w);
    assert.deepEqual(w.spoken.map(u => u.text), ['短稿。']);
    assert.deepEqual(w.requests(), ['tts_get'], 'no rewrite is asked for');
  }
});

test('the notice comes once per page, and never together with the other-voice notice', async () => {
  const w = world();
  w.shared({ provider: 'phone', command: true, voice: { id: 'gone' }, compress: false, models: [] });
  for (const card of Object.values(CARDS)) {
    await w.tap(card);
    await w.answer({ t: 'tts_end', ok: false, why: 'custom_tts' });
    assert.equal(w.last()[1], 'playing');
  }
  assert.deepEqual(w.notices, ['host_fallback']);
});

test('what only the owner can settle is still reported, not read around', async () => {
  for (const why of ['missing_key', 'provider_rejected', 'unsafe_text', 'too_long']) {
    const w = world();
    await w.tap(CARDS.poem);
    await w.answer({ t: 'tts_end', ok: false, why });
    assert.deepEqual([w.last(), w.spoken.length], [[CARDS.poem.id, 'failed', why], 0]);
  }
});

test('a refused play() still asks for one tap and keeps the audio', async () => {
  let refuse = true;
  const w = world({ play: audio => {
    audio.paused = refuse;
    return refuse ? Promise.reject(Object.assign(new Error('x'), { name: 'NotAllowedError' })) : Promise.resolve();
  } });
  await w.tap(CARDS.poem);
  await w.audioAnswer();
  assert.deepEqual([w.last()[2], w.spoken.length], ['tap_play', 0]);
  refuse = false;
  await w.tap(CARDS.poem);
  assert.deepEqual([w.last()[1], w.sent.length], ['playing', 1]);
});

test('the connection ends: host audio stops as before, a device reading goes on', async () => {
  const w = world();
  await w.tap(CARDS.poem);
  await w.audioAnswer();
  assert.equal(w.last()[1], 'playing');
  await w.disconnect();
  assert.equal(w.last()[1], 'idle');
  assert.equal(w.spoken.length, 0);
  const n = world();
  await n.tap(CARDS.poem);
  await n.answer({ t: 'tts_end', ok: false, why: 'custom_tts' });
  await n.disconnect();
  assert.equal(n.last()[1], 'playing');
  n.spoken[0].onend();
  assert.equal(n.spoken.length, 2);
  assert.match(readFileSync(new URL('../public/app.js', import.meta.url), 'utf8'), /onGenEnd\(session\.gen\(\), relay\.speechOffline\)/);
});

test('pausing right after resuming rejects play() with AbortError: that is the owner, not a fault', async () => {
  let abort, plays = 0;
  const w = world({ play: () => (++plays === 2 ? new Promise((_, no) => { abort = no; }) : Promise.resolve()) });
  await w.tap(CARDS.poem);
  await w.audioAnswer();
  await w.tap(CARDS.poem);                                      // pause
  await w.tap(CARDS.poem);                                      // resume: play() is still pending
  await w.tap(CARDS.poem);                                      // pause again
  abort(Object.assign(new Error('x'), { name: 'AbortError' }));
  await settle();
  w.audio.onerror();                                            // and a late decode error may not start a voice while paused
  await settle();
  assert.deepEqual([w.last()[1], w.spoken.length], ['paused', 0]);
});

test('phones: device voices are primed inside the tap, before the network wait', async () => {
  const w = world();
  const job = w.speaker.tap(CARDS.poem.id, POEM, CARDS.poem.opts);
  assert.equal(w.probes, 1, 'synchronously within the gesture');
  await settle();
  await w.disconnect();
  await job;
  const auto = world();                                         // read by itself: the gesture is an earlier click
  auto.activation.isActive = false;
  auto.speaker.unlockAuto();
  assert.equal(auto.probes, 0, 'a pointerdown that is no gesture does not count as primed');
  auto.activation.isActive = true;
  auto.speaker.unlockAuto();
  auto.speaker.unlockAuto();
  assert.equal(auto.probes, 1);
});

test('phones: a voice the browser silently drops waits for one tap, without a second request', async () => {
  const w = world();
  const speakNow = w.ctx.window.speechSynthesis.speak;
  w.ctx.window.speechSynthesis.speak = () => {};
  await w.tap(CARDS.poem);
  await w.answer({ t: 'tts_end', ok: false, why: 'custom_tts' });
  await w.expire(2500);
  assert.deepEqual(w.last(), [CARDS.poem.id, 'failed', 'tap_play']);
  w.ctx.window.speechSynthesis.speak = speakNow;
  await w.tap(CARDS.poem);
  assert.deepEqual([w.last()[1], w.spoken[0].text, w.sent.length], ['playing', POEM, 1]);
});

test('the notice reuses the page toast and both languages have it', () => {
  assert.match(read('relay.js'), /why==='host_fallback'\)toast\(t\('r\.speak\.'\+why\),2600\)/);
  const words = lang => JSON.parse(readFileSync(new URL(`../i18n/web.${lang}.json`, import.meta.url)))['r.speak.host_fallback'];
  assert.equal(words('zh'), '朗读服务没接上，先用设备自带语音');
  assert.ok(words('en'));
});
