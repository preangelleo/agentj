// 0311 (chairman 12-04) compact-while-busy / stuck shared session — the web half. While the host's `status` says
// `stuck` ({why, s}), the reply card's bottom-left disc becomes 「恢复会话连接」 and every owner Stop starts the signed
// 一键修复 (`rescue_do {action:"repair"}`) instead of a plain /stop. Node unit checks with a minimal DOM + the static
// wiring; the real page in Chromium against fakehost.mjs (signatures verified, shots) is test/p0311-stuck-session.mjs.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

class El {
  constructor(id){ this.id = id; this.hidden = false; this.disabled = false; this.dataset = {}; this.attrs = {}; this.on = {}; this.title = ''; }
  setAttribute(k, v){ this.attrs[k] = String(v); } getAttribute(k){ return k in this.attrs ? this.attrs[k] : null; }
  addEventListener(e, f){ (this.on[e] ||= []).push(f); }
  click(){ for (const f of this.on.click || []) f({}); }
}
const ids = new Map();
const byId = id => { if (!ids.has(id)) ids.set(id, new El(id)); return ids.get(id); };
globalThis.addEventListener ||= () => {}; globalThis.window ||= globalThis;
globalThis.document ||= {getElementById: byId, addEventListener(){}, documentElement: {lang: 'zh'}, body: {dataset: {}}, querySelector: () => null, querySelectorAll: () => []};
globalThis.document.getElementById = byId;

const S = await import('../public/js/stuck-session.js');
const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');
const zh = JSON.parse(read('../i18n/web.zh.json')), en = JSON.parse(read('../i18n/web.en.json'));
const src = JSON.parse(read('../i18n/web.zh.src.json')), ov = JSON.parse(read('../i18n/web.zh.override.json'));

// fake hooks: the link, 全部停下 and rescue.js's repair (recorded)
const link = {ready: true, gen: {n: 1}, estop: false, run: {st: 'idle', text: '', why: ''}, answer: 'started'};
const calls = {repair: 0, toasts: []};
S.init({ready: () => link.ready, gen: () => (link.ready ? link.gen : null), estopOn: () => link.estop,
  repair: () => { calls.repair++; if (link.answer === 'started') link.run = {st: 'run', text: '', why: ''}; return link.answer; },
  repairRun: () => link.run, whyLine: why => (why === 'offline' ? 'OFFLINE' : ''), toast: (text, kind) => calls.toasts.push({text, kind})});
const disc = byId('stuck-recover');
const fresh = () => { S._reset(); Object.assign(link, {ready: true, gen: {n: 1}, estop: false, run: {st: 'idle', text: '', why: ''}, answer: 'started'}); calls.repair = 0; calls.toasts = []; };

test('0311 sanitize: only a well-formed {why, s} is stuck; unknown why → "other"; anything malformed → not stuck', () => {
  for (const why of ['menu', 'dialog', 'no_dequeue', 'idle_unconsumed']) assert.deepEqual(S.sanitize({why, s: 12}), {why, s: 12});
  assert.deepEqual(S.sanitize({why: 'compact_wait', s: 0}), {why: 'other', s: 0}, 'unknown reason, still stuck');
  assert.deepEqual(S.sanitize({why: 'menu', s: 86400, extra: 'x'}), {why: 'menu', s: 86400}, 'extra keys dropped');
  for (const bad of [undefined, null, false, 0, 1, 'menu', [], ['menu', 3], {}, {why: 'menu'}, {s: 3}, {why: 3, s: 3}, {why: null, s: 3},
    {why: 'menu', s: -1}, {why: 'menu', s: 86401}, {why: 'menu', s: 1.5}, {why: 'menu', s: '3'}, {why: 'menu', s: NaN}, {why: 'menu', s: Infinity},
    {why: 'menu', s: null}, {why: 'menu', s: true}])
    assert.equal(S.sanitize(bad), null, JSON.stringify(bad));
});

test('0311 disc: not stuck → hidden (the slot stays the hot key / queue / interrupt); stuck → 「恢复会话连接」 shown; malformed → hidden', () => {
  fresh();
  S.set(undefined); assert.equal(disc.hidden, true); assert.equal(S.isStuck(), false);
  S.set({why: 'menu', s: 40}); assert.equal(disc.hidden, false); assert.equal(S.isStuck(), true); assert.equal(disc.disabled, false);
  assert.equal(disc.getAttribute('aria-label'), zh['p0311.stuck.recover']); assert.equal(disc.title, zh['p0311.stuck.recover']);
  assert.deepEqual(S.view(), {why: 'menu', s: 40});
  S.set({why: 'menu', s: '40'}); assert.equal(disc.hidden, true, 'a malformed status clears it');
  S.set({why: 'dialog', s: 3}); S.set(null); assert.equal(disc.hidden, true, 'a status without `stuck` = not stuck');
});

test('0311 disc tap: one signed repair (via rescue.repairNow), disabled + turning while it runs, its result as one toast', () => {
  fresh(); S.set({why: 'menu', s: 40});
  disc.click();
  assert.equal(calls.repair, 1);
  assert.equal(disc.disabled, true); assert.equal(disc.dataset.state, 'run'); assert.equal(disc.getAttribute('aria-busy'), 'true');
  assert.equal(disc.getAttribute('aria-label'), zh['p0311.stuck.running']);
  disc.click(); assert.equal(calls.repair, 1, 'a disabled disc never starts a second run');
  S.connection(false); link.ready = false; S.refresh();
  assert.equal(disc.hidden, false, 'its own run keeps the disc (turning) while the restart drops the link');
  link.ready = true; link.gen = {n: 2}; link.run = {st: 'ok', text: 'Agent 回话了，会话已恢复。', why: ''}; S.refresh();
  assert.deepEqual(calls.toasts.at(-1), {text: 'Agent 回话了，会话已恢复。', kind: 'info'});
  assert.equal(disc.hidden, true, 'done and no longer stuck → the slot is back to normal');
  // a failed run without host text → the rescue reason, else our own line
  fresh(); S.set({why: 'menu', s: 1}); disc.click(); link.run = {st: 'fail', text: '', why: 'offline'}; S.refresh();
  assert.deepEqual(calls.toasts.at(-1), {text: 'OFFLINE', kind: 'warn'});
  fresh(); S.set({why: 'menu', s: 1}); disc.click(); link.run = {st: 'fail', text: '', why: 'timeout'}; S.refresh();
  assert.equal(calls.toasts.at(-1).text, zh['p0311.stuck.fail']);
});

test('0311 Stop: stuck → the repair (api.slash answers "repair", no /stop); not stuck / estop / disconnected / new generation → plain /stop', () => {
  fresh();
  assert.equal(S.stopRedirect(), null, 'not stuck: ordinary Stop');
  S.set({why: 'no_dequeue', s: 90});
  assert.equal(S.stopRedirect(), 'repair'); assert.equal(calls.repair, 1);
  assert.equal(calls.toasts.at(-1).text, zh['p0311.stuck.stop']);
  // a second Stop while it runs: no second repair, says so
  link.answer = 'running'; assert.equal(S.stopRedirect(), 'repair'); assert.equal(calls.repair, 2, 'asked'); assert.equal(calls.toasts.at(-1).text, zh['p0311.stuck.busy']);
  // another 紧急修复 run going → not started either
  fresh(); S.set({why: 'menu', s: 5}); link.answer = 'busy'; assert.equal(S.stopRedirect(), 'repair'); assert.equal(calls.toasts.at(-1).text, zh['p0311.stuck.busy']);
  // 全部停下: not stuck — Stop / the disc are today's
  fresh(); S.set({why: 'menu', s: 5}); link.estop = true; S.refresh();
  assert.equal(S.isStuck(), false); assert.equal(disc.hidden, true); assert.equal(S.stopRedirect(), null); assert.equal(calls.repair, 0);
  link.estop = false; S.refresh(); assert.equal(S.isStuck(), true, 'still the host\'s word once Stop everything lifts');
  // disconnected / another session generation: the old word is dropped
  S.connection(false); assert.equal(S.isStuck(), false); assert.equal(S.stopRedirect(), null);
  fresh(); S.set({why: 'menu', s: 5}); link.gen = {n: 9}; assert.equal(S.isStuck(), false); assert.equal(S.stopRedirect(), null);
  assert.equal(calls.repair, 0);
});

test('0311 wiring: one Stop choke point (api.slash), the same signed rescue_do repair, the shared disc slot', () => {
  const api = read('../public/js/api.js'), app = read('../public/app.js'), relay = read('../public/js/relay.js'), rescue = read('../public/js/rescue.js');
  const html = read('../public/index.html'), css = read('../public/app.css');
  // api.slash: the redirect runs before anything is sent, only for stop
  const slash = api.slice(api.indexOf('export function slash('), api.indexOf('export async function model('));
  assert.ok(slash.indexOf("if (cmd === 'stop' && stopRedirect)") > 0 && slash.indexOf("if (cmd === 'stop' && stopRedirect)") < slash.indexOf('sendApp('), 'redirect before the /stop is sent');
  // every owner Stop goes through C.api.slash('stop') — no other path sends a slash stop
  assert.equal([...relay.matchAll(/t:\s*['"]slash['"]/g)].length, 0, 'relay.js never builds a slash message itself');
  assert.match(relay, /const r = C\.api\.slash\("stop"\);\n\s+if \(!r\)\{ toast\(t\('p328\.stopNet'\), 2400\); return; \}/);
  assert.match(relay, /if \(r === "repair"\) return;/);
  assert.match(relay, /'interrupt':\(\)=>C\.api\.slash\('stop'\)/);
  assert.match(relay, /stop\.addEventListener\("click", \(\) => \{ stop\.disabled = more\.disabled = true; C\.api\.slash\('stop'\); \}\);/);
  assert.match(app, /case 'status': mainThread\.set\(m\.main_thread\);[^\n]*? snap\.setStatus\(m\); stuckSession\.set\(m\.stuck\);/);
  assert.match(app, /mainThread\.connection\(on\);\n\s+stuckSession\.connection\(on\);/);
  assert.match(app, /api\.setStopRedirect\(stuckSession\.stopRedirect\);/);
  assert.match(app, /rescue\.onChange\(stuckSession\.refresh\);/);
  assert.match(app, /repair: rescue\.repairNow, repairRun: rescue\.repairRun/);
  // the repair is rescue.js's own start('repair') = its signed rescue_do path; one run at a time; no second signer
  assert.match(rescue, /export function repairNow\(\) \{ if \(S\.repair\.st === 'run'\) return 'running'; if \(anyRun\(\)\) return 'busy'; start\('repair', 'repair'\); return 'started'; \}/);
  assert.match(rescue, /: await signed\('rescue_do', \{ action \}, \{ t: 'rescue_do', action \}\);/);
  assert.doesNotMatch(read('../public/js/stuck-session.js'), /signed\(|sendApp|ask1|controlMessage/, 'the disc never signs or sends by itself');
  // the disc: one more occupant of the same .wrbtn slot, hidden by default, owned like its siblings
  const btn = html.match(/<button class="wrbtn" id="stuck-recover"[^>]*>/)?.[0] || '';
  assert.match(btn, / hidden /); assert.match(btn, /data-aj-owner="aj-reply-action"/);
  assert.ok(html.indexOf('id="stuck-recover"') > html.indexOf('id="ownerQueueBtn"') && html.indexOf('id="stuck-recover"') < html.indexOf('id="rmIcons"'), 'in the left slot, before the icon group');
  assert.match(css, /\.rmbar:has\(#stuck-recover:not\(\[hidden\]\)\) :is\(#webReportBtn,#main-thread-interrupt,#ownerQueueBtn,#pending541\)\{display:none!important\}/);
  assert.match(relay, /const wr = el\("stuck-recover"\) && !el\("stuck-recover"\)\.hidden \? el\("stuck-recover"\)/, 'fitBar measures the disc that shows');
});

test('0311 dictionaries: zh + en for every new line, zh source = override = built', () => {
  for (const k of ['p0311.stuck.recover', 'p0311.stuck.running', 'p0311.stuck.stop', 'p0311.stuck.busy', 'p0311.stuck.fail']) {
    assert.ok(zh[k] && en[k], k); assert.equal(src[k], zh[k], k); assert.equal(ov[k], zh[k], k);
    assert.doesNotMatch(zh[k] + en[k], /试用|trial/i, k);
  }
  assert.equal(zh['p0311.stuck.recover'], '恢复会话连接'); assert.equal(en['p0311.stuck.recover'], 'Reconnect session');
});
