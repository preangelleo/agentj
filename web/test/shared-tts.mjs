// Paired browser interaction with stubbed Host synthesis and browser voices. No provider credentials.
import assert from 'node:assert/strict';
import { generateKeyPairSync, randomBytes } from 'node:crypto';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { inflateSync } from 'node:zlib';
import { evaluate, key, launch, navigate, newPage, rect, shoot, sleep, tap, waitFor, waitState } from './browser.mjs';
import { parityRecorder } from '../../parity/lib.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const packRoot = new URL('../../host/agentj/cardpacks/', import.meta.url);
const packs = ['tang-song-learning', 'english-word-learning'].map(name => {
  const manifest = JSON.parse(readFileSync(new URL(name + '/card.json', packRoot)));
  const entry = JSON.parse(readFileSync(new URL(name + '/sample/' + manifest.data.file, packRoot))).lessons[0];
  if (name === 'tang-song-learning') entry.body = `春眠不觉晓，
处处闻啼鸟。
夜来风雨声，
花落知多少。`;
  return { ...manifest, entry, on: true, official: true };
});
const [poetry, english] = packs;
const sample = 'Here is the longer reply to read aloud. It has a second sentence.';
const compressed = 'Here is the short reply.';
const wav = Buffer.alloc(44 + 16000 * 2);
wav.write('RIFF'); wav.writeUInt32LE(wav.length - 8, 4); wav.write('WAVEfmt ', 8);
wav.writeUInt32LE(16, 16); wav.writeUInt16LE(1, 20); wav.writeUInt16LE(1, 22);
wav.writeUInt32LE(16000, 24); wav.writeUInt32LE(32000, 28);
wav.writeUInt16LE(2, 32); wav.writeUInt16LE(16, 34);
wav.write('data', 36); wav.writeUInt32LE(wav.length - 44, 40);
const chunks = [wav.subarray(0, 16000), wav.subarray(16000)].map(b => b.toString('base64'));
const out = resolve(process.env.SHARED_TTS_SCREENSHOT_DIR || 'reports/qa/0388-shared-tts');
mkdirSync(out, { recursive: true });

// Page background brightness of a screenshot: the median luma (0–255) of the outer 4 px columns, which only the page canvas
// paints. A "light" capture must be a light canvas, so an unapplied theme fails instead of shipping a dark picture.
const LIGHT_MIN_LUMA = 128;
// Exemption list: captures of pages that P299 (owner 2026-10-15, menu.css `--menu-bg` = Noir: "every page but chat = Noir,
// header included") keeps Noir in both themes. Chairman 2026-12-02 「朗读页改回深色」 withdrew the 0.30.88 light exception, so
// Settings → Read aloud is Noir like every other Settings page. These captures must instead stay dark (luma < 128) in both
// themes, which still catches an accidental light override.
const P299_NOIR = new Set(['settings']);
function edgeLuma(png) {
  let o = 8, w = 0, h = 0, n = 0;
  const idat = [];
  while (o < png.length) {
    const len = png.readUInt32BE(o), type = png.toString('latin1', o + 4, o + 8), d = png.subarray(o + 8, o + 8 + len);
    if (type === 'IHDR') {
      w = d.readUInt32BE(0); h = d.readUInt32BE(4); n = { 2: 3, 6: 4 }[d[9]];
      assert.ok(d[8] === 8 && n && d[12] === 0, '8-bit RGB(A), non-interlaced screenshot');
    }
    if (type === 'IDAT') idat.push(d);
    o += 12 + len;
  }
  const raw = inflateSync(Buffer.concat(idat)), st = w * n, px = Buffer.alloc(st * h), luma = [];
  for (let y = 0; y < h; y++) {
    const f = raw[y * (st + 1)];
    for (let i = 0; i < st; i++) {
      const a = i >= n ? px[y * st + i - n] : 0, b = y ? px[(y - 1) * st + i] : 0, c = i >= n && y ? px[(y - 1) * st + i - n] : 0;
      const q = a + b - c, pa = Math.abs(q - a), pb = Math.abs(q - b), pc = Math.abs(q - c);
      px[y * st + i] = raw[y * (st + 1) + 1 + i] + [0, a, b, (a + b) >> 1, pa <= pb && pa <= pc ? a : pb <= pc ? b : c][f];
    }
    for (const x of [0, 1, 2, 3, w - 4, w - 3, w - 2, w - 1]) {
      const k = y * st + x * n;
      luma.push(0.2126 * px[k] + 0.7152 * px[k + 1] + 0.0722 * px[k + 2]);
    }
  }
  return Math.round(luma.sort((x, y) => x - y)[luma.length >> 1]);
}

const web = await startWebServer({ publicDir: process.env.SHARED_TTS_WEB_PUBLIC_DIR });
const fake = await startFakeHost();
const browser = await launch({ args: ['--autoplay-policy=user-gesture-required'] });
const q = JSON.stringify;
const before = process.env.SHARED_TTS_BEFORE === '1';
async function click(page, selector, touch) {
  await evaluate(page, `document.querySelector(${q(selector)}).scrollIntoView({block:'center',behavior:'instant'})`);
  const { x, y } = await rect(page, selector);
  assert.equal(await evaluate(page, `!!document.elementFromPoint(${x},${y})?.closest(${q(selector)})`), true, selector + ' is hittable');
  if (touch) return tap(page, x, y);
  for (const type of ['mousePressed', 'mouseReleased']) {
    await page.send('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: 1 });
  }
}

try {
  for (const width of [390, 1440]) for (const scheme of ['light', 'dark']) {
    const touch = width === 390;
    const language = scheme === 'dark' ? 'en' : 'zh';
    const clickAt = selector => click(page, selector, touch);
    const ssState = x => `document.querySelector('#speakBtn').dataset.state===${q(x)}`;
    const status = (selector, x) => `document.querySelector(${q(selector)}).dataset.state===${q(x)}`;
    const settingsProvider = '#tts-provider', cardPlay = '[data-learning-tts=body]', wordPlay = '[data-learning-tts=title]';
    const tts = {
      provider: 'elevenlabs', providers: ['phone', 'elevenlabs'],
      voice: { id: 'voice-demo', name: 'Emma' }, compress: true, model: '',
      models: [{ id: 'claude:haiku', name: 'Claude Haiku' }],
      imported: [{ provider: 'elevenlabs', source: '~/coding/.env' }]
    };
    const voiceFor = () => tts.provider === 'phone' ? { id: '', name: '' }
      : tts.provider === 'elevenlabs' ? { id: 'voice-demo', name: 'Emma' } : { id: 'voice-zh', name: '中文女声' };
    fake.reset();
    fake.st.version = '0.30.86';
    fake.st.caps = ['jcards1'];
    fake.st.prefs = { appearance: { language, theme: scheme }, voice: { speak_replies: false }, ...(before ? {} : { tts }) };
    const calls = { text: [], synth: new Map(), script: [], keys: [], clear: 0, removed: [] };
    const updatePrefs = () => fake.send({ t: 'preferences', value: fake.st.prefs, host: {
      version: '0.30.86', settable: ['voice.tts.shared_provider', 'voice.tts.shared_compress', 'voice.tts.shared_model']
    } });
    let cloudGate;
    let keyCard;
    let wrongScope = width === 390 && scheme === 'light';
    fake.st.onApp = async (_c, m, send) => {
      const respond = (t, fields) => send({ t, r: m.r, ...fields }).then(() => true);
      if (m.t === 'jcard_list') return respond('jcard_items', { cards: packs.map(({ entry, ...c }) => c) });
      if (m.t === 'jcard_get') {
        const card = packs.find(c => c.id === m.id);
        return respond('jcard_get', { ok: true, id: m.id, template: 'learning', links: [], actions: [],
          learning: { position: 1, total: 3, completed: 0, today: null, revision: '0', entry: card.entry }
        });
      }
      if (m.t === 'tts_status') return respond('tts_status_res', { ok: true, view: tts });
      if (m.t === 'pref_set' && m.key.startsWith('voice.tts.shared_')) {
        tts[m.key.split('_').at(-1)] = m.value;
        tts.voice = voiceFor();
        await respond('pref_res', { ok: true, key: m.key });
        await updatePrefs();
        return true;
      }
      if (m.t === 'tts_script') {
        assert.equal(m.shared, true);
        calls.script.push(m.id);
        return respond('tts_script_res', { ok: true, text: compressed });
      }
      if (m.t === 'tts_get') {
        assert.equal(m.shared, true);
        const text = m.text ?? (tts.compress ? compressed : sample);
        calls.text.push({ provider: tts.provider, text, raw: typeof m.text === 'string' });
        if (cloudGate) await cloudGate;
        const cacheKey = tts.provider + ':' + tts.voice.id + ':' + text;
        if (!calls.synth.has(cacheKey)) calls.synth.set(cacheKey, calls.text.length);
        for (const [i, data] of chunks.entries()) await respond('tts_chunk', { i, data });
        return respond('tts_end', { ok: true, bytes: wav.length, mime: 'audio/wav' });
      }
      if (m.t === 'tts_clear') {
        calls.clear++;
        calls.synth.clear();
        return respond('tts_clear_res', { ok: true });
      }
      if (m.t === 'tts_import_remove') {
        calls.removed.push(m.provider);
        tts.imported = tts.imported.filter(row => row.provider !== m.provider);
        return respond('tts_import_remove_res', { ok: true, view: tts });
      }
      if (m.t === 'keys_set') {
        calls.keys.push({ name: m.name, scope: m.scope });
        keyCard = {
          t: 'elev', kind: 'secret', name: m.name, key_scope: wrongScope ? 'general' : 'tts',
          purpose: 'Volcengine speech', dest: 'Host key storage',
          id: randomBytes(16).toString('hex'), n: randomBytes(16).toString('hex'),
          epk: generateKeyPairSync('x25519').publicKey.export({ format: 'jwk' }).x,
          ttl: 120, passkey_required: true
        };
        return respond('keys_res', { ok: true, card: keyCard });
      }
      if (m.t === 'elev_answer' && m.id === keyCard?.id && m.ok === false) {
        return respond('elev_done', { id: keyCard.id, result: 'denied' });
      }
      return false;
    };
    const page = await newPage(browser, width, touch ? 844 : 900, scheme, {
      allow: [web.url, fake.relay + '/'], touch
    });
    try {
      await page.send('Page.addScriptToEvaluateOnNewDocument', { source: `(() => {
        const voice = lang => ({lang, name: lang, default:true, localService:true});
        let last;
        window.SpeechSynthesisUtterance = class {
          constructor(text) { this.text = text; this.volume = 1; }
        };
        window.spokenTexts = [];
        window.finishUtterance = () => last?.onend?.();
        Object.defineProperty(window, 'speechSynthesis', { value: {
          getVoices: () => [voice('en-US'),voice('zh-CN')],
          speak: (u) => {
            if (u.volume === 0) return;
            if (window.dropNextSpeech) { window.dropNextSpeech = false; return; }
            last = u;
            window.spokenTexts.push(u.text);
            u.onstart?.();
          },
          cancel: () => { last = undefined; }, pause: () => {}, resume: () => {}
        }});
        window.ttsAudio = [];
        window.ttsPauses = [];
        window.ttsWrapped = new WeakSet();
        const watchedAudio = new WeakSet();
        const pause = HTMLMediaElement.prototype.pause;
        HTMLMediaElement.prototype.pause = function() {
          if (!this.muted && this.src.startsWith('blob:')) window.ttsPauses.push(this.src);
          return pause.call(this);
        };
        const play = HTMLMediaElement.prototype.play;
        HTMLMediaElement.prototype.play = function() {
          if (!this.muted && this.src.startsWith('blob:')) {
            window.ttsAudio.push(this);
            if (!watchedAudio.has(this)) {
              watchedAudio.add(this);
              let previousTime = this.currentTime;
              this.addEventListener('timeupdate', () => {
                if (this.loop && !this.paused && this.currentTime < previousTime - 0.1) {
                  window.ttsWrapped.add(this);
                }
                previousTime = this.currentTime;
              });
            }
          }
          return play.call(this);
        };
      })()` });
      await navigate(page, fake.newPairing(web.url + '?lang=' + language));
      await waitState(page, 'awaiting-approval');
      await fake.approve();
      await waitState(page, 'ready');
      await evaluate(page, "document.getElementById('phone-env-dismiss')?.click();if(!document.getElementById('a2hs').hidden)document.getElementById('a2hs-ok').click()");
      await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
      await fake.addTurn({ k: 'phone', text: 'How does read-aloud work?' }, sample);
      await waitFor(page, `document.body.innerText.includes(${q(sample)})`);
      async function snapshot(name) {
        await evaluate(page, 'document.fonts.ready');
        // Review captures must not show a transient 「已保存」 notice over the card (chairman self-review 2026-12-02).
        await waitFor(page, "![...document.querySelectorAll('#toast, #notice-fifo, .toast')].some(n => n.classList.contains('on') && n.getClientRects().length && getComputedStyle(n).opacity !== '0')", 6000);
        await sleep(350);
        const file = `${before ? 'before-' : ''}${name}-${width}-${scheme}.png`, png = await shoot(page), luma = edgeLuma(png);
        writeFileSync(join(out, file), png);
        if (P299_NOIR.has(name)) {
          console.log(`screenshot ${file} background-luma=${luma} (P299 Noir page, needs < ${LIGHT_MIN_LUMA} in both themes)`);
          assert.ok(luma < LIGHT_MIN_LUMA, `${file}: P299 Noir page rendered light (luma ${luma})`);
        } else {
          console.log(`screenshot ${file} background-luma=${luma}${scheme === 'light' ? ` (light needs >= ${LIGHT_MIN_LUMA})` : ''}`);
          if (scheme === 'light') assert.ok(luma >= LIGHT_MIN_LUMA, `${file}: light screenshot has a dark background (luma ${luma})`);
        }
      }
      if (before) await snapshot('reply');
      await clickAt('#setBtn');
      await evaluate(page, "document.querySelector('#set-s-notify').scrollIntoView({block:'end',behavior:'instant'})");
      if (before) await snapshot('settings');
      else {
        await clickAt('#set-tts-nav');
        await waitFor(page, `document.querySelector(${q(settingsProvider)})?.value==='elevenlabs'`);
        const options = selector => evaluate(page, `[...document.querySelector(${q(selector)}).options].map(o=>o.value)`);
        assert.deepEqual(await options(settingsProvider), ['phone', 'elevenlabs']);
        assert.deepEqual(await options('#tts-model'), ['', 'claude:haiku']);
        assert.equal(await evaluate(page, "document.getElementById('tts-voice').textContent"), 'Emma · voice-demo');
        assert.equal(await evaluate(page, "document.getElementById('tts-imported').hidden"), false);
        assert.match(await evaluate(page, "document.getElementById('tts-imported-note').textContent"), /~\/coding\/\.env/);
        await snapshot('settings');
        await clickAt('#tts-import-remove');
        await waitFor(page, "!document.getElementById('confirm').hidden");
        await clickAt('#confirm-yes');
        await waitFor(page, "document.getElementById('tts-imported').hidden && document.getElementById('confirm').hidden");
        assert.deepEqual(calls.removed, ['elevenlabs']);
        await sleep(400);
        const keyButton = '[data-tts-key="VOLCENGINE_TTS_API_KEY"]';
        if (wrongScope) {
          await clickAt(keyButton);
          await waitFor(page, "document.getElementById('tts-status').textContent.length>0");
          assert.notEqual(await evaluate(page, "document.getElementById('elev')?.hidden"), false, 'a different key scope cannot open');
          wrongScope = false;
        }
        await clickAt(keyButton);
        await waitFor(page, "document.getElementById('elev')?.hidden===false");
        assert.deepEqual(calls.keys, Array(width === 390 && scheme === 'light' ? 2 : 1).fill({
          name: 'VOLCENGINE_TTS_API_KEY', scope: 'tts'
        }));
        assert.match(await evaluate(page, "document.getElementById('elev-title').textContent"), /VOLCENGINE_TTS_API_KEY/);
        await clickAt('#elev-deny');
        await clickAt('#elev-deny');
        await waitFor(page, "document.getElementById('elev')?.hidden!==false");
        tts.providers.push('volcengine');
        await updatePrefs();
        await waitFor(page, "document.querySelector('#tts-provider option[value=volcengine]')");
        assert.deepEqual(await options(settingsProvider), ['phone', 'elevenlabs', 'volcengine']);
        // Select settings with native keyboard events so change is an actual browser interaction.
        const select = async (selector, value) => {
          await evaluate(page, `document.querySelector(${q(selector)}).focus()`);
          await key(page, 'Home');
          const all = await options(selector);
          for (let i = 0; i < all.indexOf(value); i++) await key(page, 'ArrowDown');
          await key(page, 'Tab');
          await waitFor(page, `document.querySelector(${q(selector)}).value===${q(value)}`);
        };
        await select(settingsProvider, 'phone');
        await waitFor(page, "document.getElementById('tts-voice').textContent!== 'Emma · voice-demo'");
        await select('#tts-model', 'claude:haiku');
        assert.equal(tts.model, 'claude:haiku');
        await clickAt('#setBtn');
        if (width === 390 && scheme === 'light') await evaluate(page, 'window.dropNextSpeech=true');
        await clickAt('#speakBtn');
        if (width === 390 && scheme === 'light') {
          await waitFor(page, ssState('failed'));
          assert.equal(calls.script.length, 1, 'one prepared script before asking for a second gesture');
          await clickAt('#speakBtn');
        }
        await waitFor(page, ssState('playing'));
        assert.equal((await evaluate(page, 'spokenTexts.at(-1)')), compressed);
        assert.equal(calls.script.length, 1);
        await waitFor(page, "!document.querySelector('#toast.on,#notice-fifo.on')");
        await snapshot('reply');
        await clickAt('#speakBtn');
        await waitFor(page, ssState('idle'));
        await clickAt('#setBtn');
        await clickAt('#set-tts-nav');
        await clickAt('#tts-compress');
        await waitFor(page, "document.getElementById('tts-compress').getAttribute('aria-checked')==='false'");
        await waitFor(page, "!document.getElementById('tts-compress').disabled");
        assert.equal(tts.compress, false, 'the Host has saved the setting');
        await clickAt('#setBtn');
        const beforeFull = await evaluate(page, 'spokenTexts.length');
        await clickAt('#speakBtn');
        await waitFor(page, `spokenTexts.length===${beforeFull + 1} && (${ssState('playing')})`);
        assert.equal(await evaluate(page, 'spokenTexts.at(-1)'), sample);
        assert.equal(calls.script.length, 1, 'full playback requests no rewrite');
        await clickAt('#speakBtn');
        await waitFor(page, ssState('idle'));
        const models = tts.models;
        tts.compress = true;
        tts.models = [];
        await updatePrefs();
        await waitFor(page, "!document.getElementById('tts-model-note').hidden");
        const beforeUnavailable = await evaluate(page, 'spokenTexts.length');
        await clickAt('#speakBtn');
        await waitFor(page, `spokenTexts.length===${beforeUnavailable + 1} && (${ssState('playing')})`);
        assert.equal(await evaluate(page, 'spokenTexts.at(-1)'), sample);
        assert.equal(calls.script.length, 1, 'a host with no compression model gets no rewrite request');
        await clickAt('#speakBtn');
        tts.models = models;
        tts.compress = false;
        await updatePrefs();
      }
      if (before) await clickAt('#setBtn');
      const open = async card => {
        await evaluate(page, `import('./js/five-pages.js').then(m=>m.openTarget(${q(card.id)}))`);
        await waitFor(page, `document.querySelector('.jc-learning h2')?.textContent===${q(card.entry.title)}`);
      };
      await evaluate(page, "import('./js/jcards.js').then(m=>m.refresh())");
      await open(poetry);
      if (!before) {
        await clickAt(cardPlay);
        await waitFor(page, status(cardPlay, 'playing'));
        const start = await evaluate(page, 'spokenTexts.length');
        await evaluate(page, 'finishUtterance()');
        await waitFor(page, `spokenTexts.length>${start}`);
        assert.equal(await evaluate(page, 'spokenTexts.at(-1)'), poetry.entry.body);
        assert.equal(calls.script.length, 1, 'learning cards never request a rewrite');
        tts.compress = true;
        await updatePrefs();
        await waitFor(page, "document.getElementById('tts-compress').getAttribute('aria-checked')==='true'");
        assert.equal(await evaluate(page, status(cardPlay, 'playing')), true, 'reply-only prefs preserve the learning loop');
        await clickAt(cardPlay);
        await waitFor(page, status(cardPlay, 'paused'));
      }
      await snapshot('poem');
      await open(english);
      await snapshot('english');
      if (!before) {
        await clickAt(wordPlay);
        await waitFor(page, status(wordPlay, 'playing'));
        assert.equal(await evaluate(page, 'spokenTexts.at(-1)'), english.entry.title);
        await clickAt(wordPlay);
        await clickAt('.jc-learning-title');
        const readerPlay = '#rd [data-learning-tts=title]';
        await waitFor(page, status(readerPlay, 'paused'));
        await sleep(360); // The reader suppresses clicks during its existing double-tap dismissal window.
        await clickAt(readerPlay);
        await waitFor(page, status(readerPlay, 'playing'));
        await clickAt(readerPlay);
        await clickAt('#rdReadBtn');
        await waitFor(page, "document.getElementById('rd').hidden");
        await sleep(360);
        await waitFor(page, status(wordPlay, 'paused'));
        await clickAt('#setBtn');
        await waitFor(page, "!document.getElementById('settings').hidden");
        await clickAt('#set-tts-nav');
        // A user change can also arrive from another device through the authenticated preferences frame.
        for (const provider of ['elevenlabs', 'volcengine']) {
          tts.provider = provider;
          tts.voice = voiceFor();
          await updatePrefs();
          await waitFor(page, `document.querySelector(${q(settingsProvider)}).value===${q(provider)}`);
          await clickAt('#setBtn');
          if (width === 390 && scheme === 'light' && provider === 'elevenlabs') {
            let deliver;
            cloudGate = new Promise(resolve => { deliver = resolve; });
            await clickAt(cardPlay);
            await waitFor(page, status(cardPlay, 'gen'));
            const played = await evaluate(page, 'ttsAudio.length');
            await clickAt(cardPlay);
            await waitFor(page, status(cardPlay, 'idle'));
            deliver();
            cloudGate = null;
            await page.send('Runtime.evaluate', { expression: 'new Promise(r=>setTimeout(r,150))', awaitPromise: true });
            assert.equal(await evaluate(page, 'ttsAudio.length'), played, 'late bytes cannot start canceled playback');
          }
          const requestCount = calls.text.length;
          await clickAt(cardPlay);
          await waitFor(page, status(cardPlay, 'playing'));
          assert.equal(await evaluate(page, 'ttsAudio.at(-1).loop'), true);
          await waitFor(page, 'ttsWrapped.has(ttsAudio.at(-1))');
          assert.deepEqual(calls.text.at(-1), { provider, text: english.entry.body, raw: true });
          assert.equal(calls.text.length, requestCount + 1);
          await clickAt(cardPlay);
          await waitFor(page, status(cardPlay, 'paused'));
          assert.equal(await evaluate(page, 'ttsAudio.at(-1).paused'), true);
          await clickAt(cardPlay);
          await waitFor(page, status(cardPlay, 'playing'));
          assert.equal(calls.text.length, requestCount + 1, 'resume reuses the current audio');
          await open(poetry);
          assert.equal(await evaluate(page, 'ttsAudio.at(-1).paused'), true, 'changing cards stops the loop');
          assert.equal(await evaluate(page, 'ttsAudio.at(-1).hasAttribute("src")'), false, 'audio released');
          await open(english);
          await waitFor(page, status(cardPlay, 'idle'));
          assert.equal(calls.text.length, requestCount + 1, 'returning does not request a replay');
          await clickAt(cardPlay);
          await waitFor(page, status(cardPlay, 'playing'));
          const playingSource = await evaluate(page, 'ttsAudio.at(-1).src');
          await clickAt(wordPlay);
          await waitFor(page, status(wordPlay, 'playing'));
          assert.equal(await evaluate(page, `ttsPauses.at(-1)===${q(playingSource)}`), true, 'only one passage plays at a time');
          const generated = calls.synth.size;
          await clickAt(cardPlay);
          await waitFor(page, status(cardPlay, 'playing'));
          assert.equal(calls.synth.size, generated, 'a replay across visits uses the Host cache');
          await clickAt(cardPlay);
          await clickAt('#setBtn');
          await clickAt('#set-tts-nav');
        }
        await clickAt('#tts-clear');
        await waitFor(page, "!document.getElementById('confirm').hidden");
        await clickAt('#confirm-no');
        assert.equal(calls.clear, 0);
        await clickAt('#tts-clear');
        await waitFor(page, "!document.getElementById('confirm').hidden");
        await clickAt('#confirm-yes');
        await waitFor(page, "document.getElementById('tts-status').textContent.length>0");
        assert.equal(calls.clear, 1);
        const draft = 'Keep this unfinished note.';
        await evaluate(page, `document.getElementById('input').value=${q(draft)}`);
        await clickAt('#tts-assist');
        await waitFor(page, "document.getElementById('settings').hidden && document.body.dataset.fivePage==='chat'");
        await waitFor(page, "document.body.innerText.includes('agentj tts voice list')");
        const requests = fake.log.filter(m => m.t === 'say');
        assert.equal(requests.length, 1, 'the explicit click sends one request for guidance');
        assert.match(requests[0].text, /agentj tts voice list/);
        assert.equal(await evaluate(page, "document.getElementById('input').value"), draft);
      }
      assert.deepEqual(page.problems, []);
      assert.deepEqual(page.offsite.filter(url => /volcengine|elevenlabs/.test(url)), []);
      assert.deepEqual(fake.st.errors, []);
      console.log(`PASS ${width} ${scheme}${before ? ' baseline' : ''}`);
    } catch (error) {
      console.error('Browser problems', page.problems);
      console.error(await evaluate(page, `(() => ({
        playback: [...document.querySelectorAll('[data-learning-tts]')].map(b=>[b.dataset.speechId,b.dataset.state]),
        audio: window.ttsAudio?.slice(-1).map(a => ({ time: a.currentTime, duration: a.duration, muted: a.muted, paused: a.paused })),
        speechCalls: window.spokenTexts?.length, card: document.body.dataset.fivePage,
        modal: document.body.dataset.modal, toast: document.getElementById('toast')?.textContent,
        view: document.querySelector('.jc-learning h2')?.textContent
      }))()`));
      throw error;
    } finally { await page.dispose(); }
  }
} finally { await browser.close(); await fake.stop(); await web.stop(); }

if (process.env.AJ_PARITY_OUT && !before) {
  const parity = parityRecorder('web/test/shared-tts.mjs');
  parity.record('paired reply and learning read aloud', true);
  parity.write();
}
