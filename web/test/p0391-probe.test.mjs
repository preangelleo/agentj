// 0.30.91 (P0391 F2): the relay liveness echo, the connect watchdog and the in-front backoff cap — the real js/session.js
// driven with a stand-in WebSocket, mocked timers and a fake performance clock (no browser, no network, a few ms each).
import {test, mock} from 'node:test';
import assert from 'node:assert/strict';

let clock = 1000;
Object.defineProperty(globalThis, 'performance', {value: {now: () => clock}, configurable: true, writable: true});
mock.timers.enable({apis: ['setTimeout']});
/** Advance the page clock and the timers together; `late` = the page was frozen that much longer than the timers saw. */
function advance(ms, late = 0) { clock += late; for (let left = ms; left > 0; left -= 50) { const d = Math.min(50, left); clock += d; mock.timers.tick(d); } }

const RPING = '{"t":"rping"}', RPONG = '{"t":"rpong"}';
function env() {
  const on = {}, docOn = {};
  globalThis.document = {visibilityState: 'visible', addEventListener: (n, fn) => { (docOn[n] ||= []).push(fn); }};
  globalThis.addEventListener = (n, fn) => { (on[n] ||= []).push(fn); };
  const sockets = [];
  class WS {
    static OPEN = 1;
    constructor(url) { this.url = url; this.readyState = WS.initial; this.closed = null; this.sent = []; sockets.push(this); }
    close(c) { this.closed = c; this.readyState = 3; }
    send(d) { this.sent.push(d); }
    open() { this.readyState = 1; this.onopen?.(); }
    hear(d) { this.onmessage?.({data: d}); }
    pings() { return this.sent.filter((x) => x === RPING).length; }
  }
  WS.initial = 1;
  globalThis.WebSocket = WS;
  const hidden = (h) => { globalThis.document.visibilityState = h ? 'hidden' : 'visible'; for (const fn of docOn.visibilitychange || []) fn(); };
  return {WS, on, sockets, hidden};
}
const ctx = {relay: 'ws://127.0.0.1:1', channel: 'c'.repeat(22), hostPub: new Uint8Array(32)};
function hooks(S, log, open = true) {
  return {setStatus: (s, k) => log.push(k), onHostDown() { log.push('down'); }, onReady() {}, helloExtra: () => ({}),
    resume() { log.push('resume'); if (open) S.openSession('resume', ctx); }};
}
let n = 0;
async function fresh(open = true) {
  const E = env(), S = await import('../public/js/session.js?p0391-' + (++n)), log = [];
  S.configure(hooks(S, log, open));
  return {E, S, log};
}

test('probe timeout: 3 s before a sample, then clamp(srtt + 4·rttvar + 1 s, 2 s, 6 s) with RFC 6298 smoothing', async () => {
  const {S} = await fresh();
  const s = {srtt: null, rttvar: null};
  assert.equal(S.probeTimeout(s), 3000);
  S.rttSample(s, 40); assert.deepEqual([s.srtt, s.rttvar], [40, 20]);
  assert.equal(S.probeTimeout(s), 2000, 'a fast link still waits at least 2 s');
  S.rttSample(s, 120); assert.equal(s.rttvar, 0.75 * 20 + 0.25 * 80); assert.equal(s.srtt, 0.875 * 40 + 0.125 * 120);
  for (let i = 0; i < 40; i++) S.rttSample(s, 1500);
  assert.ok(S.probeTimeout(s) >= 2500 && S.probeTimeout(s) <= 6000);
  const slow = {srtt: null, rttvar: null}; S.rttSample(slow, 4000);
  assert.equal(S.probeTimeout(slow), 6000, 'never above 6 s');
});

test('an old relay that never echoes: rpings go out, nothing is ever closed', async () => {
  const {E, S, log} = await fresh();
  try {
    S.openSession('resume', ctx); const ws = E.sockets[0]; ws.open();
    assert.equal(ws.pings(), 1, 'the first rping goes out on open');
    advance(60000);
    assert.equal(ws.closed, null, 'no echo → no verdict');
    assert.ok(ws.pings() >= 5, 'still probed every ~10 s (harmless ignored text): ' + ws.pings());
    assert.ok(!log.includes('down'));
  } finally { S.closeSession(); }
});

test('an echoing relay that goes silent: two failed probes → link, closed, first rung 250 ms', async () => {
  const {E, S, log} = await fresh();
  try {
    S.openSession('resume', ctx); const ws = E.sockets[0]; ws.open();
    advance(30); ws.hear(RPONG);                          // echo learnt, RTT 30 ms → timeout 2 s
    const t0 = clock;
    advance(10000);                                       // the 10 s probe goes out
    assert.equal(ws.pings(), 2);
    advance(2000);                                        // first failure → probe again at once
    assert.equal(ws.pings(), 3);
    assert.equal(ws.closed, null, 'one failure is not enough');
    advance(2000);
    assert.equal(ws.closed, 1000, 'second failure closes');
    assert.ok(clock - t0 <= 14100, 'dead socket called ≈ 14 s after the last sign of life at most');
    assert.ok(log.includes('down'));
    // a stand-in never reaches `ready`, so the first cause of this page's outage ('load') is kept — dropped() never
    // overwrites it; a ready session's 'link' reaches the host's rc log (p0391-weak-signal.mjs, real browser)
    assert.equal(S.reconnectReason().why, 'load');
    assert.ok(S.retryInfo().nextAt - Date.now() <= 250, 'first rung');
    advance(250);
    assert.equal(E.sockets.length, 2, 'a fresh socket after 250 ms');
  } finally { S.closeSession(); }
});

test('anything heard counts as alive (P452), and a late (frozen) timer is no evidence', async () => {
  const {E, S} = await fresh();
  try {
    S.openSession('resume', ctx); const ws = E.sockets[0]; ws.open();
    advance(20); ws.hear(RPONG);
    advance(10000); advance(1000); ws.hear('{"t":"host","up":false}');   // the probe's rpong is late, but the socket spoke
    advance(1500);
    assert.equal(ws.closed, null);
    assert.equal(ws.pings(), 2, 'no immediate re-probe after a heard probe');
    // the page froze: the next probe's timer fires 5 s after due with nothing heard → ask afresh, no failure counted
    advance(8000); const p0 = ws.pings();
    advance(2000, 5000);
    assert.equal(ws.pings(), p0 + 1, 'a fresh probe after the late timer');
    ws.hear(RPONG);
    advance(2100);
    assert.equal(ws.closed, null, 'frozen time was not a failure');
  } finally { S.closeSession(); }
});

test('hidden page: no probes; back in front probes at once and still needs two real failures', async () => {
  const {E, S} = await fresh();
  try {
    S.openSession('resume', ctx); const ws = E.sockets[0]; ws.open();
    advance(20); ws.hear(RPONG);
    E.hidden(true);
    const p0 = ws.pings();
    advance(60000);
    assert.equal(ws.pings(), p0, 'no rping while hidden');
    assert.equal(ws.closed, null);
    E.hidden(false); S.reconnectNow();
    assert.equal(ws.pings(), p0 + 1, 'visible → one probe at once (one in flight)');
    advance(2000); assert.equal(ws.closed, null);
    advance(2000); assert.equal(ws.closed, 1000);
  } finally { S.closeSession(); }
});

test('a pairing socket is probed but never closed by a missing echo verdict', async () => {
  const {E, S} = await fresh();
  try {
    S.openSession('pair', {...ctx, pairingId: new Uint8Array(16), psk: new Uint8Array(32), expires: 2e9});
    const ws = E.sockets[0]; ws.open(); advance(20); ws.hear(RPONG);
    advance(30000);
    assert.equal(ws.closed, null);
  } finally { S.closeSession(); }
});

test('connect watchdog: CONNECTING 4 s in front → stall + retry; hidden → left alone until back in front', async () => {
  const {E, S, log} = await fresh(false);
  try {
    E.WS.initial = 0;
    S.openSession('resume', ctx); const ws = E.sockets[0];
    advance(3900); assert.equal(ws.closed, null);
    advance(200); assert.equal(ws.closed, 1000, 'abandoned at 4 s');
    assert.ok(log.includes('down'));
    assert.ok(S.retryInfo().nextAt, 'a retry is scheduled');
    S.closeSession();
    E.hidden(true);
    S.openSession('resume', ctx); const ws2 = E.sockets[1];
    advance(10000); assert.equal(ws2.closed, null, 'hidden: no watchdog verdict');
    E.hidden(false); S.reconnectNow();
    advance(10); assert.equal(ws2.closed, 1000, 'back in front after > 4 s connecting → replaced at once');
    S.closeSession();
    // consecutive stalls keep the 4 s window until 24 s were spent hanging, then it doubles (a very slow link is never cut forever)
    for (let i = 2; i < S.CONNECT_STALL_GROW_MS / S.CONNECT_STALL_MS; i++) { S.openSession('resume', ctx); advance(4100); assert.equal(E.sockets.at(-1).closed, 1000, 'stall ' + (i + 1) + ': 4 s'); S.closeSession(); }
    S.openSession('resume', ctx); const ws5 = E.sockets.at(-1);
    advance(4100); assert.equal(ws5.closed, null, 'after 24 s spent hanging: 8 s');
    advance(1000); ws5.open(); advance(9000); assert.equal(ws5.closed, null, 'a 5 s upgrade gets through');
    S.closeSession();
    S.openSession('resume', ctx); const ws3 = E.sockets.at(-1);
    advance(1000); ws3.open(); advance(10000);
    assert.equal(ws3.closed, null, 'an opened socket is never a connect stall');
  } finally { E.WS.initial = 1; S.closeSession(); }
});

test('backoff cap: 2 s in front, 5 s hidden; 250 ms first, jittered into [½, 1] × step', async () => {
  const {E, S} = await fresh(false);
  try {
    const waits = () => { const w = []; for (let i = 0; i < 10; i++) { S.scheduleReconnect(); w.push(S.retryInfo().nextAt - Date.now()); } S.closeSession(); return w; };
    S.closeSession();
    const front = waits();
    assert.ok(front[0] >= 249 && front[0] <= 250, `first rung is 250 ms (nextAt is read against a later Date.now(), ±1 ms): ${front[0]}`);
    front.forEach((x, i) => { const st = Math.min(250 * 2 ** i, 2000); assert.ok(i === 0 || (x >= st / 2 - 1 && x <= st + 1), `front ${i}: ${x}`); });
    assert.ok(Math.max(...front) <= 2001);
    E.hidden(true);
    S.closeSession();
    const back = waits();
    assert.ok(Math.max(...back) > 2001 && Math.max(...back) <= 5001, 'hidden ladder reaches up to 5 s: ' + JSON.stringify(back));
  } finally { E.hidden(false); S.closeSession(); }
});

test('connect window with a measured link: max(2 s, 4·srtt + 1 s); 4 s only while no RTT is known', async () => {
  const {E, S} = await fresh(false);
  try {
    S.openSession('resume', ctx); const ws = E.sockets[0]; ws.open();
    advance(5); ws.hear(RPONG);                            // srtt 5 ms → 4·5 + 1000 < 2000 → the 2 s floor
    S.closeSession();
    E.WS.initial = 0;
    S.openSession('resume', ctx); const a = E.sockets[1];
    advance(1900); assert.equal(a.closed, null);
    advance(200); assert.equal(a.closed, 1000, 'a hung attempt on a known fast link is dropped at 2 s');
    S.closeSession();
    // a slow measured link (srtt 900 ms) gets 4·900 + 1000 = 4.6 s
    E.WS.initial = 1;
    S.openSession('resume', ctx); const b = E.sockets[2]; b.open();
    for (let i = 0; i < 40; i++) { advance(900); b.hear(RPONG); advance(9100); }
    S.closeSession();
    E.WS.initial = 0;
    S.openSession('resume', ctx); const c = E.sockets.at(-1);
    advance(4400); assert.equal(c.closed, null, 'slow link: not cut at 4.4 s');
    advance(400); assert.equal(c.closed, 1000, 'slow link: cut at ≈ 4.6 s');
  } finally { E.WS.initial = 1; S.closeSession(); }
});
