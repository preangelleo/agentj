// 0.31.2 clone-guard (SPEC §3a / §3d / §5): a copy of the Agent J host's state directory on another computer reports itself to
// the relay, and the relay tells the phone {"t":"host","up":false,"why":"cloned"}. The page keeps the ordinary host-down path
// (session state reset, 「Agent J 主机离线」 timing) and says why in the one offline dialog (#connDlg, data-state="cloned"):
// the §5 text, with `agentj pair --new-host` as copyable code. {"t":"host","up":true} — or any status without `why` — clears
// it; a status without `why` behaves exactly as before. Real js/session.js with a stand-in WebSocket; the dialog's pure
// chooser; the dictionaries; the wiring in app.js / conn-dlg.js. The real page: web/test/p0312-clone-guard.mjs.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function env() {
  const old = { doc: globalThis.document, ws: globalThis.WebSocket, add: globalThis.addEventListener };
  globalThis.document = { visibilityState: 'visible', addEventListener() {} };
  globalThis.addEventListener = () => {};
  const sockets = [];
  class WS { static OPEN = 1; constructor(url) { this.url = url; this.readyState = 1; this.closed = null; sockets.push(this); } close(c) { this.closed = c; this.readyState = 3; } send() {} }
  globalThis.WebSocket = WS;
  return { sockets, restore() { globalThis.document = old.doc; globalThis.WebSocket = old.ws; globalThis.addEventListener = old.add; } };
}
const ctx = { relay: 'ws://127.0.0.1:1', channel: 'c'.repeat(22), hostPub: new Uint8Array(32) };
function hooks(log, { cloned = true } = {}) {
  const h = {
    setStatus: (s, k) => log.push(`status:${s}:${k}`), resume() {}, onHostDown() { log.push('down'); }, onReady() {},
    helloExtra: () => ({}), onProtocolFail() { log.push('protocol-fail'); }, onPairFailed() { log.push('pair-failed'); },
  };
  if (cloned) h.onHostCloned = (on) => log.push(`cloned:${on}`);
  return h;
}
async function relaySays(s, m) { s.ws.onmessage({ data: JSON.stringify(m) }); await s.chain; await sleep(0); }

test('0312: {"t":"host","up":false,"why":"cloned"} runs the ordinary host-down path and tells the page why', async () => {
  const E = env();
  const S = await import('../public/js/session.js?p0312a');
  const log = [];
  S.configure(hooks(log));
  try {
    const s = S.openSession('resume', ctx);
    log.length = 0;
    await relaySays(s, { t: 'host', up: false, why: 'cloned' });
    assert.equal(s.phase, 'wait-host');
    assert.ok(log.includes('down') && log.includes('status:waiting-host:st.hostDown'), `the host-down path ran: ${log}`);
    assert.ok(log.includes('cloned:true'), `the page is told the reason: ${log}`);
    assert.ok(log.indexOf('cloned:true') < log.indexOf('status:waiting-host:st.hostDown'), 'the reason is known before the status repaints');
    log.length = 0;
    await relaySays(s, { t: 'host', up: true });
    assert.equal(log[0], 'cloned:false', `"up" clears the reason first: ${log}`);
  } finally { S.closeSession(); E.restore(); }
});

test('0312: a status without why (or with another why) clears the reason and behaves as before', async () => {
  const E = env();
  const S = await import('../public/js/session.js?p0312b');
  const log = [];
  S.configure(hooks(log));
  try {
    const s = S.openSession('resume', ctx);
    await relaySays(s, { t: 'host', up: false, why: 'cloned' });
    log.length = 0;
    await relaySays(s, { t: 'host', up: false });
    assert.deepEqual(log, ['cloned:false', 'down', 'status:waiting-host:st.hostDown'], 'a fresh plain status: reason gone, same down path');
    log.length = 0;
    await relaySays(s, { t: 'host', up: false, why: 'something-else' });
    assert.deepEqual(log, ['cloned:false', 'down', 'status:waiting-host:st.hostDown'], 'an unknown why is not "cloned"');
    log.length = 0;
    await relaySays(s, { t: 'host', up: true, why: 'cloned' });
    assert.equal(log[0], 'cloned:false', '"up" is never cloned, whatever else it carries');
  } finally { S.closeSession(); E.restore(); }
});

test('0312: an app without the hook, and a pairing, keep today\'s behaviour on a cloned status', async () => {
  const E = env();
  const S = await import('../public/js/session.js?p0312c');
  const log = [];
  S.configure(hooks(log, { cloned: false }));
  try {
    const s = S.openSession('resume', ctx);
    log.length = 0;
    await relaySays(s, { t: 'host', up: false, why: 'cloned' });
    assert.deepEqual(log, ['down', 'status:waiting-host:st.hostDown'], 'no hook: exactly the plain down path, no throw');
    const p = S.openSession('pair', { ...ctx, expires: 2 ** 31, pairingId: new Uint8Array(16), psk: new Uint8Array(32) });
    log.length = 0;
    await relaySays(p, { t: 'host', up: false, why: 'cloned' });
    assert.equal(S.current(), p, 'a pairing waiting for the host keeps waiting');
    assert.ok(!log.includes('pair-failed'));
  } finally { S.closeSession(); E.restore(); }
});

globalThis.window ??= globalThis;   // conn-dlg.js → t.js / layers.js read window at import
const { connMode } = await import('../public/js/conn-dlg.js');

test('0312: the offline dialog says "cloned" instead of "down" — same timing, same gates', () => {
  const base = { link: 'down', elapsed: 10000, painted: 'waiting-host', paired: true };
  assert.equal(connMode({ ...base, cloned: true }), 'cloned');
  assert.equal(connMode(base), 'down', 'no reason: today\'s dialog');
  assert.equal(connMode({ ...base, cloned: false }), 'down');
  assert.equal(connMode({ ...base, cloned: true, painted: 'connecting' }), 'reconnecting', 'this device offline: the reason is not about it');
  assert.equal(connMode({ ...base, cloned: true, elapsed: 9999 }), null, 'under 10 s: the dot only, as for any outage');
  assert.equal(connMode({ ...base, cloned: true, link: 'up' }), null, 'connected: nothing');
  assert.equal(connMode({ ...base, cloned: true, paired: false }), null);
  assert.equal(connMode({ ...base, cloned: true, covered: true }), null);
});

// zh: the §5 text with 「电脑」 → 「Agent J 主机」 (static.test 「主机」 rule; coordinator 12-06)
const SPEC_ZH = '这份 Agent J 是从另一台 Agent J 主机复制来的（比如用迁移助理整机搬过来），不能和原来那台同时使用。可以回到原来那台使用。要把这台配对为新的 Agent J 主机，请在这台打开终端（Windows 上先打开 Ubuntu，或在 PowerShell 输入 wsl），再运行 `agentj pair --new-host`。原来那台不再用了？可以在原来那台用「转移席位到另一台 Agent J 主机」把席位转给这台，或在原来那台打开终端（Windows 上先打开 Ubuntu，或在 PowerShell 输入 wsl），再运行 `agentj service uninstall`。';
const SPEC_EN = 'This copy of Agent J was copied from another computer (for example by Migration Assistant) and cannot run alongside the original. You can go back to the original computer. To pair this one as a new host, open its terminal (on Windows, open Ubuntu or type wsl in PowerShell), then run `agentj pair --new-host`. Retiring the original? On the original, use “Move this seat to another Agent J host” to move its seat here, or open its terminal (on Windows, open Ubuntu or type wsl in PowerShell), then run `agentj service uninstall`.';

test('0312: the §5 words, one language each, the command as code (copy button through fillText)', () => {
  const zh = JSON.parse(read('../i18n/web.zh.json')), en = JSON.parse(read('../i18n/web.en.json'));
  const src = JSON.parse(read('../i18n/web.zh.src.json')), ov = JSON.parse(read('../i18n/web.zh.override.json'));
  assert.equal(zh['p0312.conn.clonedText'], SPEC_ZH);
  assert.equal(src['p0312.conn.clonedText'], SPEC_ZH);
  assert.equal(ov['p0312.conn.clonedText'], SPEC_ZH, 'human wording wins over the polish');
  assert.equal(en['p0312.conn.clonedText'], SPEC_EN);
  assert.doesNotMatch(en['p0312.conn.clonedText'], /[㐀-鿿]/, 'English only');
  const built = read('../public/i18n.js');
  assert.ok(built.includes('p0312.conn.clonedText'), 'i18n.js rebuilt (node build.mjs)');
  assert.ok(built.includes('agentj service uninstall') && built.includes('转移席位到另一台 Agent J 主机'),
    'st_4RaO ②: the dialog tells what to do on the old computer (uninstall there, or move the seat)');
  const DLG = read('../public/js/conn-dlg.js');
  assert.ok(/cloned: 'p0312\.conn\.clonedText'/.test(DLG), 'the cloned state reads the §5 text');
  assert.ok(/fillText\(\$\('connText'\)/.test(DLG), 'connText is filled with fillText: `code` → <code> + the copy button');
  assert.ok(/^#connDlg\{--code-bg:var\(--dlg-chip\)\}/m.test(read('../public/app.css')),
    'the command chip uses the dialog layer\'s chip (the page\'s light-theme --code-bg is Lotion ink on Salt: 1.08:1)');
});

test('0312: app.js keeps the reason from session.js and hands it to the dialog; the P287 hint stays away', () => {
  const APP = read('../public/app.js');
  assert.ok(/onHostCloned: \(on\) => \{ hostCloned = on === true;/.test(APP), 'session hook onHostCloned keeps the reason');
  assert.ok(/conndlg\.init\(\{[\s\S]{0,300}cloned: \(\) => hostCloned/.test(APP), 'the dialog reads it');
  assert.ok(/const down = state === 'waiting-host' && statusKey\[0\] === 'st\.hostDown' && view === 'chat' && downSince && !hostCloned;/.test(APP),
    'the 「电脑睡着了？」 hint (P287) would give the wrong advice for a copied host');
});
