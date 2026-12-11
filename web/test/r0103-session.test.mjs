// R-0103 (chairman 12-11 「为啥要用户手动刷新啊……以前也不需要啊」): the page's session layer after a short relay blip.
// Driven through the real js/session.js with a stand-in WebSocket (same harness as r0051-session.test.mjs). The browser
// journeys (Safari's engine + Chromium, desktop / iPhone / Android profiles) are r0103-relay-blip.mjs.
import {test} from 'node:test';
import assert from 'node:assert/strict';

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
function env() {
  const old = {doc: globalThis.document, ws: globalThis.WebSocket, add: globalThis.addEventListener};
  const on = {};
  globalThis.document = {visibilityState: 'visible', addEventListener: (n, fn) => { on[n] = fn; }};
  globalThis.addEventListener = (n, fn) => { on[n] = fn; };
  const sockets = [];
  class WS { static OPEN = 1; constructor(url) { this.url = url; this.readyState = 1; this.closed = null; this.sent = []; sockets.push(this); } close(c) { this.closed = c; this.readyState = 3; } send(d) { this.sent.push(d); } }
  globalThis.WebSocket = WS;
  return {on, sockets, restore() { globalThis.document = old.doc; globalThis.WebSocket = old.ws; globalThis.addEventListener = old.add; }};
}
const ctx = {relay: 'ws://127.0.0.1:1', channel: 'c'.repeat(22), hostPub: new Uint8Array(32)};
const hooks = (resume, log = []) => ({setStatus: (s, k) => log.push(k), resume, onHostDown() { log.push('down'); }, onReady() {}, helloExtra: () => ({})});
async function relaySays(s, m) { s.ws.onmessage({data: JSON.stringify(m)}); await s.chain; }

for (const phase of ['hs', 'ready-wait']) {
  test(`a replaced host socket (up:true only) while the resume is in phase ${phase}: reopen at once, not after the 30 s stall`, async () => {
    const E = env();
    const S = await import('../public/js/session.js?r0103' + phase);
    const log = []; let resumed = 0;
    S.configure(hooks(async () => { resumed++; S.openSession('resume', ctx); }, log));
    try {
      const s = S.openSession('resume', ctx);
      s.phase = phase;                                   // RESUME_INIT (or hello) already went to the host socket that died
      const t0 = Date.now();
      await relaySays(s, {t: 'host', up: true});         // relay.ts host_replaced: the new host socket, no `up:false` before it
      assert.equal(s.ws.closed, 1000, 'the socket whose handshake went to the dead host is closed');
      for (let i = 0; i < 40 && !resumed; i++) await sleep(25);
      assert.equal(resumed, 1, 'a fresh resume starts on the first rung');
      assert.ok(Date.now() - t0 < 1000, 'within a second, not the 30 s RESUME_STALL_MS');
      assert.notEqual(S.current(), s);
      assert.equal(S.repeatedRefusals(), false, 'never counted as a refusal (no passkey prompt)');
    } finally { S.closeSession(); E.restore(); }
  });
}

test('control: up:true while waiting for the host still answers on the same socket (no reconnect)', async () => {
  const E = env();
  const S = await import('../public/js/session.js?r0103ctl');
  let resumed = 0;
  S.configure(hooks(async () => { resumed++; }));
  try {
    const s = S.openSession('resume', ctx);
    await relaySays(s, {t: 'host', up: false});
    assert.equal(s.phase, 'wait-host');
    s.ws.onmessage({data: JSON.stringify({t: 'host', up: true})});   // hostUp needs the device key: not awaited here
    await sleep(50);
    assert.equal(s.ws.closed === 1000 && S.current() !== s && resumed > 0, false, 'the wait-host socket is not torn down by up:true');
  } finally { S.closeSession(); E.restore(); }
});

test('control: up:true during a pairing handshake is left alone (pairing is not a resume)', async () => {
  const E = env();
  const S = await import('../public/js/session.js?r0103pair');
  let resumed = 0;
  S.configure({...hooks(async () => { resumed++; }), onPairFailed() {}});
  try {
    const s = S.openSession('pair', {...ctx, pairingId: new Uint8Array(16), psk: new Uint8Array(32), expires: 4e9});
    s.phase = 'hs';
    await relaySays(s, {t: 'host', up: true});
    assert.equal(s.ws.closed, null);
    assert.equal(S.current(), s);
    assert.equal(resumed, 0);
  } finally { S.closeSession(); E.restore(); }
});

// The version follow while the page cannot reach its computer (app.js passes offline = link gate `down`): only the missing
// connection stops being a blocker; recording, sends, attachments, open card choices and focused fields still block.
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
test('refresh guard: offline lifts only the connection blocker', () => {
  const src = readFileSync(new URL('../public/js/relay.js', import.meta.url), 'utf8').match(/export function refreshBlocked\([^\n]*\)\{[\s\S]*?\n\}/)[0].replace('export ', '');
  const base = {C: {connected: () => false}, ptt: false, asrBusy: false, sending: false, atts: [], quotes: [], askBusy: false, apprBusy: false, apprHold: false,
    askState: () => 'closed', askSel: {id: null, picks: []}, cur: null, input: {}, document: {querySelectorAll: () => [], activeElement: null}, getComputedStyle: () => ({visibility: 'visible'})};
  const blocked = (opts, changes = {}) => vm.runInNewContext(src + `;refreshBlocked(${JSON.stringify(opts)})`, {...base, ...changes});
  assert.equal(blocked({}), true, 'disconnected blocks the follow by default (connected pages, pull-to-refresh)');
  assert.equal(blocked({offline: true}), false, 'a page that has been down the whole quiet window may follow');
  for (const key of ['ptt', 'asrBusy', 'sending', 'askBusy', 'apprBusy', 'apprHold']) assert.equal(blocked({offline: true}, {[key]: true}), true, key);
  assert.equal(blocked({offline: true}, {atts: [{}]}), true, 'attachments');
  assert.equal(blocked({offline: true}, {document: {querySelectorAll: () => [], activeElement: {matches: () => true}}}), true, 'a focused field');
});
