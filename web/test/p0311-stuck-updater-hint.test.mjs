// 0.31.1 (0311): a 0.30.47-0.30.65 Linux host whose own updater cannot finish gets ONE closable line on the phone page with the
// website's fixed repair command (js/stuck-updater-hint.js). Decision logic, the constant, the words and the module's shape.
// The failure texts below are what the 0.30.51 host writes (auto_update.notice / humane.json update.auto_rollback), synthetic ids.
import {test} from 'node:test';import assert from 'node:assert/strict';import {readFileSync} from 'node:fs';
globalThis.window ??= {};
const H = await import('../public/js/stuck-updater-hint.js');
const {hintFor, failurePage, newestFailure, stuckHost, STUCK_FIX, RECENT_S} = H;

const NOW = 1_800_000_000;   // seconds
const sys = (reply, extra = {}) => ({id: 40, ts: NOW - 3600, source: {k: 'sys', repair: 'reconnect'}, end: 'done', reply, ...extra});
const cmd = (kind, reply = '升级到 0.30.69 没成功（依赖包下载失败）。', extra = {}) =>
  ({id: 41, ts: NOW - 60, source: {k: 'cmd'}, card: {cmd: 'update', kind, repair: 'reconnect'}, end: 'done', reply, ...extra});
const FAIL = {
  zhNotice: '自动升级未完成，原因：依赖包下载失败。使用下方「修复连接」，或前往设置中的「紧急修复」。',
  zhKept: '自动升级未完成，原因：install_artifact_changed；Agent J 主机仍是 0.30.51，照常可用。',
  enNotice: 'Automatic update did not complete (dependency download failed). Use Repair connection below, or Settings → Emergency repair.',
  zhRollback: 'Agent J，夜里升级没成功，已回滚到 0.30.52，原因：服务没有按时回来。',
  enRollback: "Agent J, last night's update failed; I rolled back to 0.30.52 (the service did not come back in time).",
  oldWords: '升级到 0.30.69 没成功（已校验的安装包在安装前被改动或替换，已停止安装）；Agent J 主机仍是 0.30.65，照常可用。',
};
const show = (pages, o = {}) => hintFor({version: '0.30.51', platform: 'linux', pages, nowS: NOW, ...o});

test('in range + a recent failure page from this host → the line, keyed by version and the newest failure id', () => {
  for (const v of ['0.30.47', '0.30.51', '0.30.52', '0.30.60', '0.30.65'])
    for (const [name, text] of Object.entries(FAIL))
      assert.deepEqual(show([sys(text)], {version: v}), {v, id: 40}, v + ' ' + name);
  assert.deepEqual(show([cmd('error')]), {v: '0.30.51', id: 41}, 'a /update card of kind error');
  assert.deepEqual(show([sys(FAIL.zhNotice)], {platform: undefined}), {v: '0.30.51', id: 40}, 'platform unknown → the version alone');
  assert.deepEqual(show([sys(FAIL.zhNotice, {ts: null})]), {v: '0.30.51', id: 40}, 'a page without ts counts');
  assert.deepEqual(show([sys(FAIL.zhNotice, {id: 7}), {id: 8, ts: NOW, source: {k: 'phone'}, reply: 'hi', end: 'done'}, cmd('error', 'x', {id: 9})]), {v: '0.30.51', id: 9}, 'the newest failure');
});

test('out of the range, another platform or the old-updater card on screen → nothing', () => {
  for (const v of ['0.30.46', '0.30.66', '0.30.69', '0.31.0', '0.31.50', '0.29.51', '1.30.51', '0.30.51+local1', '0.30.510', '', null, undefined, 51])
    assert.equal(show([sys(FAIL.zhNotice)], {version: v}), null, String(v));
  for (const p of ['macos', 'other', 'windows']) assert.equal(show([sys(FAIL.zhNotice)], {platform: p}), null, p);
  assert.equal(stuckHost('0.30.51', 'linux'), true);
  assert.equal(show([sys(FAIL.oldWords)], {version: '0.30.65', card: true}), null, 'the page draws its own old-updater card');
});

test('success notices and pages that are not a failure from this host → nothing', () => {
  for (const ok of ['Agent J 主机空闲时已自动升级到 0.30.70（安装最新正式发布的改进）。', 'Agent J host updated automatically while idle to 0.30.70 (latest published fixes).',
    'Agent J 已自动升级到 0.30.70。'])
    assert.equal(show([sys(ok)]), null, ok);
  assert.equal(show([cmd('ok')]), null, '/update ok');
  assert.equal(show([cmd('info')]), null, '/update info (Olares Market)');
  assert.equal(show([sys('升级未完成：依赖包下载失败。')]), null, 'other words');
  assert.equal(show([]), null); assert.equal(show(undefined), null);
});

test('quoted, forwarded, relayed, assist, open or non-system copies of the words → nothing', () => {
  const t = FAIL.zhNotice;
  for (const [name, p] of Object.entries({
    via: sys(t, {source: {k: 'sys', repair: 'reconnect', via: 'same-owner'}}),
    forward: sys(t, {source: {k: 'sys', repair: 'reconnect', forward: {}}}),
    quote: sys(t, {source: {k: 'sys', repair: 'reconnect', quote: {id: 3}}}),
    assist: sys(t, {assist: {id: 'x'}}),
    open: sys(t, {end: 'open'}),
    noRepairMark: sys(t, {source: {k: 'sys'}}),
    agent: sys(t, {source: {k: 'agent', repair: 'reconnect'}}),
    phone: sys(t, {source: {k: 'phone', repair: 'reconnect'}}),
    task: sys(t, {source: {k: 'task', repair: 'reconnect'}}),
    cmdForward: cmd('error', 'x', {source: {k: 'cmd', forward: {}}}),
    cmdNoRepair: {...cmd('error'), card: {cmd: 'update', kind: 'error'}},
    cmdOther: {...cmd('error'), card: {cmd: 'doctor', kind: 'error', repair: 'reconnect'}},
  })) { assert.equal(failurePage(p), false, name); assert.equal(show([p]), null, name); }
});

test('7 days: an older failure page does not count, and scanning stops there', () => {
  assert.equal(show([sys(FAIL.zhNotice, {ts: NOW - RECENT_S - 1})]), null);
  assert.deepEqual(show([sys(FAIL.zhNotice, {ts: NOW - RECENT_S + 60})]), {v: '0.30.51', id: 40});
  assert.equal(newestFailure([sys(FAIL.zhNotice, {id: 1, ts: null}), {id: 2, ts: NOW - RECENT_S - 5, source: {k: 'phone'}, reply: '', end: 'done'}], NOW), null);
  assert.equal(RECENT_S, 604800);
});

test('closed for failure page N stays closed; failure page N+1 (or another version) brings it back', () => {
  const n = sys(FAIL.zhNotice, {id: 50}), n1 = sys(FAIL.zhRollback, {id: 57, ts: NOW - 10});
  assert.equal(show([n], {dismissed: {v: '0.30.51', id: 50}}), null);
  assert.equal(show([n, {id: 51, ts: NOW, source: {k: 'phone'}, reply: 'ok', end: 'done'}], {dismissed: {v: '0.30.51', id: 50}}), null, 'other pages do not bring it back');
  assert.deepEqual(show([n, n1], {dismissed: {v: '0.30.51', id: 50}}), {v: '0.30.51', id: 57});
  assert.deepEqual(show([n], {version: '0.30.52', dismissed: {v: '0.30.51', id: 50}}), {v: '0.30.52', id: 50});
});

test('the command is the website\'s constant, exactly; copy only, nothing sent', () => {
  assert.equal(STUCK_FIX, "curl --proto '=https' --tlsv1.2 -fsSL https://agentj.app/install-assistant.sh | sh -s -- --upgrade-only --repair-index");
  const src = readFileSync(new URL('../public/js/stuck-updater-hint.js', import.meta.url), 'utf8');
  assert.match(src, /copyable\(pre, \{variant: 'block'\}\)/, 'rendered through copyable');
  assert.match(src, /link\.href = GUIDE; link\.target = '_blank'; link\.rel = 'noopener noreferrer'/);
  assert.match(src, /const GUIDE = 'https:\/\/agentj\.app\/docs\/manual\/#upgrade-keeps-failing';/);
  assert.doesNotMatch(src, /sendApp|request\(|signed\(|termcommands|fixedLine|cmd_run|term_line|fetch\(/, 'no host message, no terminal, no network');
  assert.match(src, /registerLayer\(\{element: \(\) => box, open: \(\) => !!box && !box\.hidden, close/, 'Esc closes it');
  // relay.js: one import, the version / platform from preferences, the old card steps it aside
  const relay = readFileSync(new URL('../public/js/relay.js', import.meta.url), 'utf8'), app = readFileSync(new URL('../public/app.js', import.meta.url), 'utf8');
  assert.match(relay, /import \* as stuckHint from '\.\/stuck-updater-hint\.js';/);
  assert.match(relay, /paintStuck\(!!oldFix\);/);
  assert.match(app, /relay\.hostVersionIs\(m\.host\?\.version, m\.host\?\.platform\)/);
});

const dict = (f) => JSON.parse(readFileSync(new URL('../i18n/' + f, import.meta.url), 'utf8'));
test('the words: both languages, plain, no bare 主机 / 电脑 / computer, no trial words', () => {
  const zh = dict('web.zh.json'), en = dict('web.en.json');
  for (const k of ['p0311.stuck.text', 'p0311.stuck.guide']) {
    assert.ok(zh[k] && en[k], k);
    for (const f of ['web.zh.src.json', 'web.zh.override.json']) assert.equal(dict(f)[k], zh[k], f + ' ' + k);
    assert.doesNotMatch(zh[k], /(?<!Agent J )主机|电脑|试用|体验版|「|」/, k);
    assert.doesNotMatch(en[k], /\bcomputer\b|\btrial\b/i, k);
  }
  assert.ok(zh['p424.bannerClose'] && en['p424.bannerClose'], 'the shared close label');
  assert.match(zh['p0311.stuck.text'], /多半/); assert.match(en['p0311.stuck.text'], /most likely/);
  assert.match(zh['p0311.stuck.text'], /安装 Agent J 的同一个账户/); assert.match(en['p0311.stuck.text'], /same user that installed Agent J/);
  assert.match(zh['p0311.stuck.text'], /配对和设置都不变/); assert.match(en['p0311.stuck.text'], /pairing and settings stay the same/);
});
