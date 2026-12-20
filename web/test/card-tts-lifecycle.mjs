// Real Chromium playback against an isolated paired Host serving only synthetic silence.
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { evaluate, launch, navigate, newPage, shoot, sleep, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const out = process.env.CARD_TTS_SHOTS || 'reports/qa/vr-card-tts-1219';
mkdirSync(out, { recursive: true });
const id = 'tang-song-learning';
const pack = new URL('../../host/agentj/cardpacks/tang-song-learning/', import.meta.url);
const card = JSON.parse(readFileSync(new URL('card.json', pack)));
const entry = JSON.parse(readFileSync(new URL('sample/' + card.data.file, pack))).lessons[0];
entry.body = '春眠不觉晓，处处闻啼鸟。';
const wav = Buffer.alloc(44 + 16000);
wav.write('RIFF'); wav.writeUInt32LE(wav.length - 8, 4); wav.write('WAVEfmt ', 8);
wav.writeUInt32LE(16, 16); wav.writeUInt16LE(1, 20); wav.writeUInt16LE(1, 22);
wav.writeUInt32LE(8000, 24); wav.writeUInt32LE(16000, 28);
wav.writeUInt16LE(2, 32); wav.writeUInt16LE(16, 34);
wav.write('data', 36); wav.writeUInt32LE(wav.length - 44, 40);

const web = await startWebServer();
const host = await startFakeHost();
const browser = await launch();
const rows = [];
try {
  for (const width of [390, 1440]) for (const theme of ['light', 'dark']) {
    host.reset();
    host.st.caps = ['jcards1'];
    host.st.prefs = { appearance: { language: 'zh', theme }, voice: { speak_replies: false },
      tts: { provider: 'elevenlabs', providers: ['phone', 'elevenlabs'], voice: {}, compress: false } };
    let release;
    let hold = false;
    host.st.onApp = async (_c, m, send) => {
      const answer = (t, values) => send({ t, r: m.r, ...values });
      if (m.t === 'jcard_list') await answer('jcard_items', { cards: [{ ...card, official: true, on: true }] });
      else if (m.t === 'jcard_get') await answer('jcard_get', { ok: true, id, template: 'learning', links: [], actions: [],
        learning: { entry, position: 1, total: 1, completed: 0, today: null, revision: '0' } });
      else if (m.t === 'tts_get') {
        await answer('tts_chunk', { i: 0, data: wav.toString('base64') });
        if (hold) await new Promise(resolve => { release = resolve; });
        await answer('tts_end', { ok: true, mime: 'audio/wav', bytes: wav.length });
      } else return false;
      return true;
    };
    const page = await newPage(browser, width, width === 390 ? 844 : 900, theme, { allow: [web.url, host.relay + '/'] });
    const run = expr => evaluate(page, expr);
    const click = selector => run(`document.querySelector('${selector}').click()`);
    const shot = async label => writeFileSync(join(out, `${label}-${width}-${theme}.png`), await shoot(page));
    const play = '[data-learning-tts=body]';
    const back = '#five-page .fp-back';
    const playing = async (selector = play) => {
      await click(selector);
      await waitFor(page, `document.querySelector('${selector}').dataset.state==='playing' && !lastAudio.paused`);
    };
    const open = async () => {
      await run(`import('./js/five-pages.js').then(m => m.openTarget('${id}'))`);
      await waitFor(page, `document.querySelector('${play}')?.dataset.state==='idle'`);
    };
    const stopped = async reason => {
      // Chromium retains currentSrc as the URL of the last selected resource even at NETWORK_EMPTY.
      await waitFor(page, "lastAudio.paused && !lastAudio.loop && !lastAudio.hasAttribute('src') && lastAudio.networkState===0 && lastAudio.readyState===0");
      const before = await run('starts');
      await sleep(180);
      assert.equal(await run('starts'), before, reason + ' restarted playback');
      const state = await run("({paused:lastAudio.paused, loop:lastAudio.loop, source:lastAudio.hasAttribute('src'), network:lastAudio.networkState, ready:lastAudio.readyState, revoked:released.has(lastUrl)})");
      assert.deepEqual(state, { paused: true, loop: false, source: false, network: 0, ready: 0, revoked: true }, reason);
      rows.push({ width, theme, reason, ...state });
    };
    try {
      await navigate(page, host.newPairing(web.url + '?lang=zh'));
      await waitState(page, 'awaiting-approval');
      await host.approve();
      await waitState(page, 'ready');
      await run(`document.getElementById('phone-env-dismiss')?.click();
        if (!document.getElementById('a2hs').hidden) document.getElementById('a2hs-ok').click();
        window.starts = 0; window.released = new Set();
        const revoke = URL.revokeObjectURL;
        URL.revokeObjectURL = url => { released.add(url); revoke.call(URL,url); };
        const start = HTMLMediaElement.prototype.play;
        HTMLMediaElement.prototype.play = function() {
          if (!this.muted && this.src.startsWith('blob:')) {
            window.lastUrl = this.src; window.lastAudio = this; starts++;
          }
          return start.call(this);
        }; void 0`);
      await host.addTurn({ k: 'phone', text: '读一首春天的诗。' }, '春眠不觉晓，处处闻啼鸟。');
      await host.addTurn({ k: 'phone', text: '后两句呢？' }, '夜来风雨声，花落知多少。');
      await waitFor(page, "document.body.innerText.includes('夜来风雨声')");
      await run("import('./js/jcards.js').then(m => m.refresh())");
      await open();
      await playing();
      assert.equal(await run('lastAudio.loop'), true);
      await run(`document.querySelector('${play}').scrollIntoView({block:'center'})`);
      await shot('playing');
      await click(back);
      await stopped('back');
      await shot('closed');
      await open();
      await stopped('reopened');
      await playing();
      await run(`Object.defineProperty(document, 'visibilityState', {value:'hidden',configurable:true});
        document.dispatchEvent(new Event('visibilitychange'));
        delete document.visibilityState; document.dispatchEvent(new Event('visibilitychange'))`);
      await stopped('hidden-visible');
      await playing();
      await run("window.dispatchEvent(new Event('pagehide'))");
      await stopped('pagehide');
      await playing();
      await host.clearHistory();
      await stopped('history epoch');
      await click(back);
      await host.addTurn({ k: 'phone', text: '再读一首。' }, '白日依山尽。');
      await host.addTurn({ k: 'phone', text: '下一句。' }, '黄河入海流。');
      await waitFor(page, "document.body.innerText.includes('黄河入海流')");
      await playing('#speakBtn');
      await click('#pgPrev');
      await waitFor(page, "document.body.innerText.includes('白日依山尽')");
      await stopped('reply unmounted');
      await open();
      hold = true;
      await click(play);
      for (let i = 0; i < 100 && !release; i++) await sleep(25);
      assert.ok(release, 'synthesis in flight');
      await click(back);
      release(); hold = false;
      await stopped('late tts_end');
      await open();
      await playing();
      await run("import('./js/session.js').then(m => m.closeSession())");
      await stopped('session end');
      assert.deepEqual(page.problems, []);
      assert.deepEqual(host.st.errors, []);
      console.log('PASS card speech lifecycle', width, theme);
    } finally { release?.(); await page.dispose(); }
  }
  writeFileSync(join(out, 'audio-state.json'), JSON.stringify(rows, null, 2));
} finally { await browser.close(); await host.stop(); await web.stop(); }
