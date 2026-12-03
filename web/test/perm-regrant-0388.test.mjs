// 0388 (chairman 12-02): a refused microphone / camera → 「重新允许」 asks again in one tap (permregrant.js).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRegrant, platform, pathKey, deniedKey, iosMajor, FRESH_MS, FAST_MS, KINDS } from '../public/js/permregrant.js';

const UA = {
  iphone18: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Mobile/15E148 Safari/604.1',
  iphone17: 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1',
  ipados: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Safari/605.1.15',
  android: 'Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0 Mobile Safari/537.36',
  macSafari: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Safari/605.1.15',
  macChrome: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0 Safari/537.36',
};
const nav = (ua, touch = 0) => ({ userAgent: ua, maxTouchPoints: touch });

function memStore() { const m = new Map(); return { getItem: k => m.has(k) ? m.get(k) : null, setItem: (k, v) => m.set(k, String(v)), removeItem: k => m.delete(k), m }; }
function rig({ answers = [], ua = UA.iphone18, standalone = true, reloadOk = true, visible = true } = {}) {
  const log = [], store = memStore(); let clock = 1_000_000, vis = visible, visFns = new Set();
  const stopped = [];
  const r = createRegrant({
    t: (k) => k, toast: (text, ms) => log.push(['toast', text, ms]),
    toastAction: (text, label, fn, ms) => log.push(['action', text, label, fn, ms]),
    reload: () => { log.push(['reload']); return reloadOk; },
    getUserMedia: async (c) => {
      log.push(['gum', JSON.stringify(c)]);
      const a = answers.shift() || { err: 'NotAllowedError' };
      if (a.ms) clock += a.ms;
      if (a.err) throw Object.assign(new Error(a.err), { name: a.err });
      const tr = { stop: () => stopped.push(c) };
      return { getTracks: () => [tr] };
    },
    store: () => store, now: () => clock, visible: () => vis,
    onVisible: fn => visFns.add(fn), offVisible: fn => visFns.delete(fn),
    standalone: () => standalone, nav: () => nav(ua),
  });
  return { r, log, store, stopped, tick: ms => { clock += ms; }, show: () => { vis = true; for (const f of [...visFns]) f(); }, get clock() { return clock; } };
}
const kinds = log => log.map(e => e[0] === 'toast' || e[0] === 'action' ? `${e[0]}:${e[1]}` : e[0]);

test('platform: home-screen app vs browser tab, iPadOS desktop UA, Android, Mac Safari vs Chrome', () => {
  assert.equal(platform(nav(UA.iphone18), true), 'ios-app');
  assert.equal(platform(nav(UA.iphone18), false), 'ios-safari');
  assert.equal(platform(nav(UA.ipados, 5), false), 'ios-safari');
  assert.equal(platform(nav(UA.android), true), 'android-app');
  assert.equal(platform(nav(UA.android), false), 'android');
  assert.equal(platform(nav(UA.macSafari), false), 'mac-safari');
  assert.equal(platform(nav(UA.macChrome), false), 'desktop');
  assert.equal(iosMajor(nav(UA.iphone18)), 18);
  assert.equal(iosMajor(nav(UA.iphone17)), 17);
});

test('copy keys: refusal and settings path differ per platform; every key exists in zh and en', () => {
  assert.equal(deniedKey('mic', 'ios-app'), 'perm.mic.denied.app');
  assert.equal(deniedKey('mic', 'ios-safari'), 'perm.mic.denied.page');
  assert.equal(pathKey('mic', 'ios-app', nav(UA.iphone18)), 'perm.mic.path.ios18');
  assert.equal(pathKey('cam', 'ios-safari', nav(UA.iphone17)), 'perm.cam.path.ios');
  assert.equal(pathKey('mic', 'android-app', nav(UA.android)), 'perm.mic.path.androidApp');
  assert.equal(pathKey('mic', 'mac-safari', nav(UA.macSafari)), 'perm.mic.path.macSafari');
  const zh = JSON.parse(readFileSync(new URL('../i18n/web.zh.json', import.meta.url)));
  const en = JSON.parse(readFileSync(new URL('../i18n/web.en.json', import.meta.url)));
  const keys = ['perm.again'];
  for (const k of Object.keys(KINDS)) {
    keys.push(...['denied.app', 'denied.page', 'granted', 'tap', 'allow', 'failed', 'path.ios18', 'path.ios', 'path.androidApp', 'path.android', 'path.macSafari', 'path.desktop'].map(s => `perm.${k}.${s}`));
  }
  for (const k of keys) { assert.ok(zh[k], `zh ${k}`); assert.ok(en[k], `en ${k}`); }
  // the chairman's screenshot: the old line told a home-screen app to dig in Settings and nothing else
  assert.match(zh['perm.mic.denied.app'], /「重新允许」/);
  assert.doesNotMatch(zh['perm.mic.denied.app'], /设置 →/);
  assert.match(zh['perm.mic.path.ios18'], /设置 → App → Safari浏览器 → 麦克风/);
});

test('denied() shows the refusal with 「重新允许」 (held 12 s)', () => {
  const { r, log } = rig();
  r.denied('mic');
  assert.equal(log[0][0], 'action'); assert.equal(log[0][1], 'perm.mic.denied.app'); assert.equal(log[0][2], 'perm.again'); assert.equal(log[0][4], 12000);
});

test('regrant: the tap itself asks first; a grant stops its tracks at once and never reloads', async () => {
  const { r, log, stopped } = rig({ answers: [{ ms: 2500 }] });
  assert.equal(await r.regrant('mic'), 'granted');
  assert.deepEqual(kinds(log), ['gum', 'toast:perm.mic.granted']);
  assert.equal(stopped.length, 1);
});

test('regrant: a refusal faster than FAST_MS (WebKit cached the no) → one mark + guarded reload', async () => {
  const { r, log, store } = rig({ answers: [{ err: 'NotAllowedError', ms: 5 }] });
  assert.equal(await r.regrant('cam'), 'reload');
  assert.deepEqual(kinds(log), ['gum', 'reload']);
  assert.equal(JSON.parse(store.getItem('aj.permRegrant.v1')).kind, 'cam');
});

test('regrant: a person who said no again in a real prompt gets the settings path, no reload', async () => {
  const { r, log } = rig({ answers: [{ err: 'NotAllowedError', ms: FAST_MS + 900 }] });
  assert.equal(await r.regrant('mic'), 'path');
  assert.deepEqual(kinds(log), ['gum', 'toast:perm.mic.path.ios18']);
});

test('regrant: a reload the guard refuses leaves no mark and says the path', async () => {
  const { r, log, store } = rig({ answers: [{ err: 'NotAllowedError' }], reloadOk: false });
  assert.equal(await r.regrant('mic'), 'path');
  assert.equal(store.getItem('aj.permRegrant.v1'), null);
  assert.deepEqual(kinds(log), ['gum', 'reload', 'toast:perm.mic.path.ios18']);
});

test('resume after the reload: asks once at once, mark removed before asking (no loop), granted line', async () => {
  const { r, log, store, stopped } = rig({ answers: [{ err: 'NotAllowedError' }, { ms: 1500 }] });
  await r.regrant('mic');                // fast no → mark + reload
  log.length = 0;
  const p = r.resume();
  assert.equal(store.getItem('aj.permRegrant.v1'), null, 'mark gone before the ask settles');
  assert.equal(await p, 'granted');
  assert.deepEqual(kinds(log), ['gum', 'toast:perm.mic.granted']);
  assert.equal(stopped.length, 1, 'permission only — the grant is stopped, nothing records');
  assert.equal(await r.resume(), null, 'a second load asks nothing');
});

test('resume: a browser that wants a tap → 「允许麦克风」 (inside that tap) → still no → settings path; never a reload', async () => {
  const { r, log, store } = rig({ answers: [{ err: 'NotAllowedError' }, { err: 'NotAllowedError' }, { err: 'NotAllowedError' }], ua: UA.android, standalone: false });
  await r.regrant('mic');
  log.length = 0;
  assert.equal(await r.resume(), 'tap');
  const act = log.find(e => e[0] === 'action');
  assert.equal(act[1], 'perm.mic.tap'); assert.equal(act[2], 'perm.mic.allow');
  act[3]();
  await new Promise(res => setTimeout(res, 0));
  assert.deepEqual(kinds(log), ['gum', 'action:perm.mic.tap', 'gum', 'toast:perm.mic.path.android']);
  assert.ok(!log.some(e => e[0] === 'reload'));
  assert.equal(store.getItem('aj.permRegrant.v1'), null);
});

test('resume: a stale or forged mark asks nothing', async () => {
  const a = rig();
  a.store.setItem('aj.permRegrant.v1', JSON.stringify({ kind: 'mic', at: a.clock - FRESH_MS - 1 }));
  assert.equal(await a.r.resume(), null);
  a.store.setItem('aj.permRegrant.v1', JSON.stringify({ kind: 'screen', at: a.clock }));
  assert.equal(await a.r.resume(), null);
  a.store.setItem('aj.permRegrant.v1', '{oops');
  assert.equal(await a.r.resume(), null);
  assert.ok(!a.log.some(e => e[0] === 'gum'));
});

test('resume: a page that loads hidden waits for its first visible moment (within FRESH_MS), never asks while hidden', async () => {
  const a = rig({ answers: [{ ms: 1000 }], visible: false });
  a.store.setItem('aj.permRegrant.v1', JSON.stringify({ kind: 'cam', at: a.clock }));
  const p = a.r.resume();
  await new Promise(res => setTimeout(res, 0));
  assert.ok(!a.log.some(e => e[0] === 'gum'));
  a.show();
  assert.equal(await p, 'granted');
  const b = rig({ visible: false });
  b.store.setItem('aj.permRegrant.v1', JSON.stringify({ kind: 'cam', at: b.clock }));
  const q = b.r.resume(); b.tick(FRESH_MS + 1); b.show();
  assert.equal(await q, null);
  assert.ok(!b.log.some(e => e[0] === 'gum'));
});

test('wiring: PTT refusal, camera sheet refusal and QR scan refusal all reach 「重新允许」; reload goes through the guard', () => {
  const relay = readFileSync(new URL('../public/js/relay.js', import.meta.url), 'utf8');
  const app = readFileSync(new URL('../public/app.js', import.meta.url), 'utf8');
  assert.match(relay, /err\?\.name === 'NotAllowedError' && C\.permDenied\) C\.permDenied\('mic'\)/);
  assert.match(relay, /if \(refused && C\.permDenied\) C\.permDenied\('cam'\)/);
  assert.match(app, /permRegrant\.denied\('cam'\)/);
  assert.match(app, /reloadGuard\('perm_regrant', \{ manual: true \}\)/);
  assert.match(app, /permRegrant\.resume\(\)/);
  const mod = readFileSync(new URL('../public/js/permregrant.js', import.meta.url), 'utf8');
  assert.doesNotMatch(mod, /location\.reload|MediaRecorder/);
});
