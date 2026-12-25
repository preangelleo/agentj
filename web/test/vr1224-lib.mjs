// vr-cloud-pending-cards-1224: a real page, the real Noise link (fakehost.mjs) and the real host list (vr1224-host-bridge.py).
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createInterface } from 'node:readline';
import { mkdtempSync, mkdirSync, rmSync, writeFileSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitState, waitFor, evaluate, sleep, tap } from './browser.mjs';
export { evaluate, waitFor, waitState, sleep, navigate, assert };

const J = JSON.stringify;
const BRIDGE = fileURLToPath(new URL('./vr1224-host-bridge.py', import.meta.url));
const VENV = fileURLToPath(new URL('../../host/.venv/bin/python', import.meta.url));
const PY = process.env.AJ_PYTHON || (existsSync(VENV) ? VENV : 'python3');
const FORWARD = new Set(['say', 'say_sync', 'say_cancel', 'pend_get', 'pend_fold', 'pend_done']);
const ALL = new Set(['hist_turn', 'hist_meta', 'pend_list']);
export const OUT = process.env.VR1224_OUT || 'reports/qa/vr1224';

/** One world: relay + host + browser. opts: {publicDir: an older page, bridge: false = an older computer} */
export async function world({ publicDir, bridge = true } = {}) {
  const web = await startWebServer(publicDir ? { publicDir, relayCsp: 'ws://127.0.0.1:*' } : { relayCsp: 'ws://127.0.0.1:*' });
  const fake = await startFakeHost(), browser = await launch(), dir = mkdtempSync(join(tmpdir(), 'vr1224-'));
  const senders = new Map();
  let child = null, n = 0, wait = new Map(), dropAck = false;
  const W = { web, fake, browser, dir, pages: [], trace: [], dropAckOnce() { dropAck = true; } };

  function sync(v) { fake.st.epoch = v.epoch; fake.st.turns = v.turns; fake.st.pendList = v.list; }
  function onLine(line) {
    const o = JSON.parse(line);
    if ('n' in o) { const w = wait.get(o.n); wait.delete(o.n); if (w) o.err ? w[1](new Error(o.err)) : w[0](o.v); return; }
    const m = o.m;
    if (!m) return;                                        // the host's own event lines
    if (ALL.has(m.t)) {
      if (o.dev !== 'watch') return;
      if (m.t === 'hist_turn') { const i = fake.st.turns.findIndex((x) => x.id === m.turn.id); if (i < 0) fake.st.turns.push(m.turn); else fake.st.turns[i] = m.turn; }
      if (m.t === 'hist_meta' && m.epoch !== fake.st.epoch) { fake.st.epoch = m.epoch; fake.st.turns = []; }
      if (m.t === 'pend_list') fake.st.pendList = m;
      fake.send(m);
      return;
    }
    if (o.dev === 'watch') return;
    if (/^say_/.test(m.t)) W.trace.push(m);
    if (m.t === 'say_res' && dropAck) { dropAck = false; fake.kick(); return; }      // it arrived, the answer did not
    senders.get(o.dev)?.(m);
  }
  async function up() {
    child = spawn(PY, [BRIDGE, dir], { stdio: ['pipe', 'pipe', process.env.VR1224_DEBUG ? 'inherit' : 'ignore'] });
    createInterface({ input: child.stdout }).on('line', onLine);
    sync(await new Promise((res, rej) => { wait.set(0, [res, rej]); child.once('exit', () => rej(new Error('host bridge ended'))); }));
  }
  W.op = (op, o = {}) => new Promise((res, rej) => { const k = ++n; wait.set(k, [res, rej]); child.stdin.write(J({ n: k, op, ...o }) + '\n'); });
  W.add = (text, src, kw) => W.op('add', { src: src || { k: 'phone', text: '看一下' }, text, ...(kw || {}) });
  W.view = () => W.op('view');
  W.ids = async () => (await W.view()).list.items.map((x) => x.id);
  /** The host process is killed (-9) and starts again on its own files; the remotes see it leave and come back. */
  W.restart = async (link = true) => {
    const gone = new Promise((r) => child.once('exit', r));
    child.kill('SIGKILL'); await gone; wait = new Map();
    await sleep(40);                                       // frames fakehost already took go out before the link is cut
    if (link) fake.setUp(false);
    await up();
    if (link) fake.setUp(true);
  };
  W.reset = async () => {                                  // an empty world for the next block; the browser stays
    for (const p of W.pages.splice(0)) await p.dispose();
    fake.reset(); fake.setUp(true); senders.clear(); dropAck = false;
    if (!bridge) return;
    child?.removeAllListeners('exit'); child?.kill('SIGKILL'); wait = new Map();
    rmSync(join(dir, 's'), { recursive: true, force: true });
    await up();
    fake.st.autoReply = false;
    fake.st.extraCaps = ['pend1', 'cardform1'];
    fake.st.onApp = (c, m, send) => {
      if (!FORWARD.has(m.t)) return false;
      if (m.t === 'say') fake.st.says.push(m);
      senders.set(c.devId, send);
      W.op('app', { dev: c.devId, m }).catch((e) => { W.trace.push({ m: m.t, err: String(e) }); });
      return true;
    };
  };
  W.open = async ({ lang = 'zh', theme = 'light', width = 390, height, hot } = {}) => {
    fake.st.prefs = { appearance: { language: lang, theme }, ...(hot ? { ui: { card_hot_action: hot } } : {}) };
    if (bridge) fake.st.menu = await W.op('menu', { lang });
    const p = await newPage(browser, width, height || (width < 500 ? 844 : 768), theme, { touch: width < 500, allow: [web.url, fake.relay + '/'] });
    p.touch = width < 500; W.pages.push(p);
    await navigate(p, 'about:blank');
    await navigate(p, fake.newPairing(web.url + '?lang=' + lang));
    await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
    await quiet(p);
    return p;
  };
  W.stop = async () => {
    for (const p of W.pages) await p.dispose().catch(() => {});
    child?.removeAllListeners('exit'); child?.kill('SIGKILL');
    await browser.close(); await fake.stop(); await web.close?.();
    rmSync(dir, { recursive: true, force: true });
  };
  await W.reset();
  return W;
}

export const quiet = (p) => evaluate(p, `(()=>{document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click();return true})()`);
export const reload = async (p, url) => { await navigate(p, url); await waitState(p, 'ready'); await quiet(p); };

/** A real tap: the element has to be on the screen and on top. */
export async function click(p, sel, text, now = false) {
  if (!now) await waitFor(p, `!document.body.dataset.pendshield`);      // a page that came by itself takes no tap for a moment
  const pick = `(()=>{const L=[...document.querySelectorAll(${J(sel)})].filter(e=>e.getClientRects().length&&(${text === undefined ? 'true' : `e.textContent.trim()===${J(text)}`}));return L[0]})()`;
  await waitFor(p, `(()=>{const e=${pick};if(!e)return false;const r=e.getBoundingClientRect(),h=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
    if(h&&e.contains(h))return true;e.scrollIntoView({block:'center'});return false})()`);
  const at = await evaluate(p, `(()=>{const r=${pick}.getBoundingClientRect();return{x:r.x+r.width/2,y:r.y+r.height/2}})()`);
  if (p.touch) await tap(p, at.x, at.y);
  else for (const type of ['mousePressed', 'mouseReleased']) await p.send('Input.dispatchMouseEvent', { type, button: 'left', clickCount: 1, x: at.x, y: at.y });
}
export const seen = (id) => `(()=>{const e=document.getElementById(${J(id)});return !!e&&e.getClientRects().length>0&&getComputedStyle(e).visibility!=='hidden'})()`;
/** The disc: how many wait, or null when the ordinary icon is there. */
export const badge = (p) => evaluate(p, `${seen('pendCardsBtn')}?Number(document.querySelector('#pendCardsBtn .queueCount').textContent):null`);
export const waitBadge = (p, n, ms) => waitFor(p, n === null ? `!${seen('pendCardsBtn')}` : `${seen('pendCardsBtn')}&&document.querySelector('#pendCardsBtn .queueCount').textContent==='${n}'`, ms);
export const onPage = (p, text, ms) => waitFor(p, `document.getElementById('words').textContent.includes(${J(text)})`, ms);
export const words = (p) => evaluate(p, `document.getElementById('words').textContent`);
export const toast = (p, text, ms) => waitFor(p, `document.getElementById('toast').textContent.includes(${J(text)})`, ms);
export const rowsOf = (p) => evaluate(p, `[...document.querySelectorAll('#pendList .pendrow')].map(e=>({id:e.dataset.id,title:e.querySelector('b').textContent,when:e.querySelector('span').textContent,drop:!!e.querySelector('.penddrop')}))`);
export async function openList(p) { await click(p, '#pendCardsBtn'); await waitFor(p, `!document.getElementById('pendMenu').hidden`); }
export const row = (p, id) => click(p, `#pendList .pendrow[data-id="${id}"] .pendgo`);
export const answer = (p, say) => click(p, `#words button.rbtn[data-say=${J(say)}]`);
/** The owner's own way back to the newest page: the page number (double tap). */
export async function pageNumber(p) {
  const r = await evaluate(p, `(()=>{const r=document.getElementById('pgLatest').getBoundingClientRect();return{x:r.x+r.width/2,y:r.y+r.height/2}})()`);
  if (p.touch) { await tap(p, r.x, r.y); await sleep(60); await tap(p, r.x, r.y); return; }
  for (const c of [1, 2]) for (const type of ['mousePressed', 'mouseReleased']) await p.send('Input.dispatchMouseEvent', { type, button: 'left', clickCount: c, x: r.x, y: r.y });
}
export async function settledSays(W, count, ms = 8000) {
  for (let t = 0; t < ms; t += 40) { const v = await W.view(); if (v.got.length >= count) return v; await sleep(40); }
  throw new Error(`the Agent heard ${(await W.view()).got.length} of ${count}`);
}
/** A picture for people: twice the CSS pixels. */
export async function shot(p, name) {
  mkdirSync(OUT, { recursive: true }); await sleep(470);
  const { cssLayoutViewport: v } = await p.send('Page.getLayoutMetrics');
  const { data } = await p.send('Page.captureScreenshot', { format: 'png', clip: { x: 0, y: v.pageY, width: v.clientWidth, height: v.clientHeight, scale: 2 } });
  writeFileSync(join(OUT, name + '.png'), Buffer.from(data, 'base64'));
}
export const clean = (p, allow = []) => { assert.deepEqual(p.problems.filter((x) => !allow.some((a) => a.test(x))), []); assert.deepEqual(p.offsite, []); };

export function suite() {
  const bad = []; let ok = 0;
  return {
    async check(name, fn) {
      const t = Date.now();
      try { await fn(); ok++; console.log(`ok   ${name} (${Date.now() - t} ms)`); }
      catch (e) { bad.push(name); console.log(`FAIL ${name}\n     ${String(e.stack || e).split('\n').slice(0, 7).join('\n     ')}`); }
    },
    failed: () => bad.length > 0,
    end() { console.log(`${ok} passed, ${bad.length} failed`); process.exit(bad.length || !ok ? 1 : 0); },
  };
}
