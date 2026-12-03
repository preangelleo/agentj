import assert from 'node:assert/strict';
import { guardPlaywright } from './owner-shot-guard.mjs';
import { createRequire } from 'node:module';
import { mkdirSync } from 'node:fs';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';

const require = createRequire(import.meta.url);
const { webkit } = guardPlaywright(require(process.env.AJ_PLAYWRIGHT_MODULE || '/tmp/aj-webmcp-playwright/node_modules/playwright'));
const out = process.env.AJ_SPEAKER_OUT || 'reports/qa/shared-tts-0388';
const theme = process.env.AJ_SPEAKER_THEME || 'light';
mkdirSync(out, { recursive: true });

const web = await startWebServer();
const host = await startFakeHost();
const browser = await webkit.launch();
try {
  host.st.prefs = { appearance: { language: 'en', theme }, voice: { tts: { mode: 'phone' } } };
  const context = await browser.newContext({ viewport: { width: 390, height: 900 }, colorScheme: theme });
  await context.addInitScript(() => {
    // Use real WebKit clicks and app routing with a deterministic local system voice.
    window.Audio = undefined;
    window.SpeechSynthesisUtterance = class {
      constructor(text) { this.text = text; }
    };
    window.__speech = { spoken: [], cancelled: 0, paused: 0, resumed: 0, activation: [] };
    const speech = Object.getPrototypeOf(window.speechSynthesis);
    speech.getVoices = () => [{ name: 'Local English', lang: 'en-US', localService: true, default: true }];
    speech.speak = utterance => {
      window.__speech.spoken.push(utterance.text);
      window.__speech.activation.push(navigator.userActivation?.isActive);
      window.__startSpeech = () => utterance.onstart();
    };
    speech.cancel = () => { window.__speech.cancelled++; };
    speech.pause = () => { window.__speech.paused++; };
    speech.resume = () => { window.__speech.resumed++; };
  });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(host.newPairing(web.url.replace('127.0.0.1', 'localhost') + '?lang=en'));
  await page.waitForFunction(() => window.__ajState === 'awaiting-approval');
  await host.approve();
  await page.waitForFunction(() => window.__ajState === 'ready');
  await page.evaluate(() => {
    for (const id of ['phone-env-dismiss', 'a2hs-ok']) document.getElementById(id)?.click();
  });
  await host.addTurn({ k: 'phone', name: 'You', text: 'What did the gardener plant?' },
    'The gardener planted lavender beside the stone path.');
  const button = page.locator('#speakBtn');
  await button.click();
  await page.waitForFunction(() => typeof window.__startSpeech === 'function');
  assert.equal(await button.getAttribute('data-state'), 'gen');
  assert.deepEqual(await page.evaluate(() => window.__speech.spoken), ['The gardener planted lavender beside the stone path.']);
  assert.deepEqual(await page.evaluate(() => window.__speech.activation), [true]);

  const before = await page.evaluate(() => window.__speech.cancelled);
  const nextTheme = theme === 'light' ? 'dark' : 'light';
  // An unrelated Host preferences refresh can arrive between the click and the OS starting the utterance.
  await host.send(host.prefsMsg({
    ...host.st.prefs, appearance: { language: 'en', theme: nextTheme },
  }));
  await page.waitForFunction(value => document.documentElement.dataset.theme === value, nextTheme);
  assert.equal(await button.getAttribute('data-state'), 'gen');
  await page.evaluate(() => window.__startSpeech());
  assert.equal(await button.getAttribute('data-state'), 'playing');

  await host.send(host.prefsMsg());
  await page.waitForFunction(value => document.documentElement.dataset.theme === value, theme);
  assert.equal(await button.getAttribute('data-state'), 'playing');
  await page.screenshot({ path: `${out}/reply-speaker-${theme}-390.png` });
  await button.click();
  assert.equal(await button.getAttribute('data-state'), 'paused');
  assert.equal(await page.evaluate(() => window.__speech.cancelled), before);
  await button.click();
  assert.equal(await button.getAttribute('data-state'), 'playing');
  await host.send(host.prefsMsg({
    ...host.st.prefs, voice: { tts: { mode: 'phone', rate: 1.1 } },
  }));
  await page.waitForFunction(() => document.querySelector('#speakBtn').dataset.state === 'idle');
  assert.equal(await page.evaluate(() => window.__speech.cancelled), before + 1);
  assert.deepEqual(errors, []);
  console.log('PASS reply speaker WebKit trusted click, host preferences refresh, pause and resume', theme);
} finally {
  await browser.close();
  await host.stop();
  await web.stop();
}
