// vr-cloud-webkit-coldstart-1222 — cold start, open the page, get connected; nothing else, many times, on Safari's engine
// (Playwright WebKit) and Chromium. Every round is a NEW browser process with an empty profile:
//   pair    = open a pairing link → awaiting-approval → approve → ready
//   resume  = load the same page again in that browser (a phone reopening the app) → ready
// A failure is recorded with its phase, how long it took, what the screen said, and every WebCrypto / IndexedDB / WebSocket
// failure the page met (an init script watches the browser's own APIs, so an old page can be measured the same way).
// Rounds that got ready although such a failure happened are counted as `healed`. The verdict bound (30 s) is the original
// test's; it is not a retry. Not a gate test: it needs both engines and several minutes.
//   node web/test/coldstart_loop.mjs --engine webkit|chromium [--n 500] [--jobs 3] [--load] [--public <dir>] [--out file.json]
// --load keeps every core busy with 2 spinning processes per core, and says so in the result.
import {spawn} from 'node:child_process';
import {createRequire} from 'node:module';
import {writeFileSync} from 'node:fs';
import {cpus, loadavg} from 'node:os';
import {parseArgs} from 'node:util';
import {startFakeHost} from './fakehost.mjs';
import {startWebServer, PUBLIC_DIR} from './serve.mjs';

const {values: A} = parseArgs({options: {engine: {type: 'string', default: 'webkit'}, n: {type: 'string', default: '500'}, jobs: {type: 'string', default: '3'},
  load: {type: 'boolean', default: false}, public: {type: 'string'}, out: {type: 'string'}}});
const N = Number(A.n), LIMIT = 30000;
const PW = createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE || '/tmp/aj-webmcp-playwright/node_modules/playwright');
const phone = PW.devices[A.engine === 'webkit' ? 'iPhone 13' : 'Pixel 5'];

/** Runs in the page before its own code: what the browser's APIs refused, in order. Names and messages only — no key, no data. */
function watch() {
  const F = window.__apiFailures = [], t0 = performance.now();
  const note = (what, e) => { if (F.length < 40) F.push({at: Math.round(performance.now() - t0), what, err: e ? `${e.name}: ${e.message}` : ''}); };
  const S = SubtleCrypto.prototype;
  for (const k of ['generateKey', 'importKey', 'exportKey', 'wrapKey', 'unwrapKey', 'deriveBits', 'encrypt', 'decrypt', 'sign', 'digest']) {
    const real = S[k];
    S[k] = function (...a) {
      const alg = (x) => (typeof x === 'string' ? x : x && x.name) || '';
      const name = `${k} ${a.map(alg).filter((x) => /^[A-Z]/.test(x)).join('+')}`;
      const p = real.apply(this, a); p.catch((e) => note(name, e)); return p;
    };
  }
  const open = IDBFactory.prototype.open;
  IDBFactory.prototype.open = function (...a) { const r = open.apply(this, a); r.addEventListener('error', () => note('idb open ' + a[0], r.error)); r.addEventListener('blocked', () => note('idb blocked ' + a[0])); return r; };
  const tx = IDBDatabase.prototype.transaction;
  IDBDatabase.prototype.transaction = function (...a) {
    let t; try { t = tx.apply(this, a); } catch (e) { note('idb transaction', e); throw e; }
    t.addEventListener('abort', () => note('idb abort ' + a[1], t.error)); return t;
  };
  const WS = window.WebSocket;
  window.WebSocket = class extends WS { constructor(...a) { super(...a); this.addEventListener('close', (e) => note(`ws close ${e.code}`)); } };
  addEventListener('unhandledrejection', (e) => note('unhandled', e.reason instanceof Error ? e.reason : new Error(String(e.reason))));
  // Playwright's WebKit on Linux has no audio device
  window.AudioContext = window.webkitAudioContext = window.Audio = undefined;
}
const snapshot = () => ({state: window.__ajState, view: document.body?.dataset.view, status: document.getElementById('status')?.textContent,
  error: document.getElementById('error-view')?.hidden === false ? document.getElementById('error-text')?.textContent : null,
  record: document.body?.dataset.fail || null, api: window.__apiFailures});

const web = await startWebServer({port: 0, publicDir: A.public ?? PUBLIC_DIR});
const spinners = A.load ? Array.from({length: cpus().length * 2}, () => spawn(process.execPath, ['-e', 'for(;;);'], {stdio: 'ignore'})) : [];
const R = {engine: A.engine, load: A.load, rounds: 0, failures: [], healed: [], noSign: 0, ms: {pair: [], resume: []}};
let next = 0;
async function step(page, phase, ok) {
  const t0 = Date.now();
  try { await page.waitForFunction((want) => window.__ajState === want || window.__ajState === 'error', ok, {timeout: LIMIT}); } catch { /* told by the snapshot */ }
  const s = await page.evaluate(snapshot);
  if (s.state !== ok) throw Object.assign(new Error(phase), {rec: {phase, ms: Date.now() - t0, kind: s.state === 'error' ? 'error page' : 'timeout', ...s}});
  return {s, ms: Date.now() - t0};
}
async function round(host, i) {
  host.reset();
  const browser = await PW[A.engine].launch();
  try {
    const ctx = await browser.newContext({...phone, serviceWorkers: 'block'});
    await ctx.addInitScript(watch);
    const page = await ctx.newPage(), crashed = [];
    page.on('pageerror', (e) => crashed.push(e.message)); page.on('crash', () => crashed.push('page crashed'));
    try {
      await page.goto(host.newPairing(web.url.replace('127.0.0.1', 'localhost')));
      const a = await step(page, 'pair: open → code', 'awaiting-approval');
      await host.approve();
      const b = await step(page, 'pair: approved → ready', 'ready');
      R.ms.pair.push(a.ms + b.ms);
      if (!host.devs[0]?.sk) R.noSign++;                     // the computer got no approval key with this pairing: it can chat, not approve
      await page.reload();
      const c = await step(page, 'resume: reopen → ready', 'ready');
      R.ms.resume.push(c.ms);
      const api = [...b.s.api, ...c.s.api].filter((x) => !x.what.startsWith('ws close'));
      if (api.length) R.healed.push({round: i, api});
    } catch (e) {
      R.failures.push({round: i, ...(e.rec ?? {phase: 'harness', kind: 'exception', error: e.message}), crashed});
    }
  } finally { await browser.close().catch(() => {}); }
}
const t0 = Date.now();
try {
  await Promise.all(Array.from({length: Number(A.jobs)}, async () => {
    const host = await startFakeHost();
    try { while (next < N) { const i = next++; await round(host, i); R.rounds++; } } finally { await host.stop(); }
  }));
} finally { for (const p of spinners) p.kill('SIGKILL'); await web.stop(); }
const p = (a, q) => a.sort((x, y) => x - y)[Math.min(a.length - 1, Math.floor(a.length * q))] ?? null;
const tally = (rows) => rows.reduce((o, k) => { o[k] = (o[k] ?? 0) + 1; return o; }, {});
const summary = {engine: R.engine, cpuFull: R.load, rounds: R.rounds, loads: R.ms.pair.length + R.ms.resume.length + R.failures.length, failed: R.failures.length,
  what: tally(R.failures.map((f) => `${f.kind} | ${f.phase} | ${f.status} | ${f.api?.find((x) => !x.what.startsWith('ws close'))?.what ?? f.error}`)),
  metAndHealed: tally(R.healed.flatMap((h) => h.api.map((x) => x.what))), pairedWithoutApprovalKey: R.noSign,
  pairMs: {p50: p(R.ms.pair, .5), p99: p(R.ms.pair, .99), max: p(R.ms.pair, 1)}, resumeMs: {p50: p(R.ms.resume, .5), p99: p(R.ms.resume, .99), max: p(R.ms.resume, 1)},
  loadavg: loadavg()[0].toFixed(1), seconds: Math.round((Date.now() - t0) / 1000)};
if (A.out) writeFileSync(A.out, JSON.stringify({summary, failures: R.failures, healed: R.healed}, null, 1));
for (const f of R.failures) console.log('FAILURE ' + JSON.stringify(f));
console.log(JSON.stringify(summary, null, 1));
process.exit(R.failures.length ? 1 : 0);
