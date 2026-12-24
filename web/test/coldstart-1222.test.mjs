// vr-cloud-webkit-coldstart-1222 — what used to leave a phone on an error page right after opening it, each cause set off on
// purpose in the real js/store.js and js/session.js (stand-in IndexedDB of audit1122-idb.mjs, stand-in WebSocket, and a real
// Noise responder for the computer). And the other half: an identity that does not match still stops, with no retry.
// The same causes on the whole page, in both engines: coldstart_recover.mjs.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { withStorage, sleep, settled, hex } from './audit1122-idb.mjs';
import { Handshake, IK, IKPSK2, generateKeypair } from '../public/proto/noise.js';
import { KIND, frame, resumePrologue, pairPrologue, padJson, b64u } from '../public/proto/wire.js';

const operationError = () => new DOMException('The operation failed for an operation-specific reason', 'OperationError');
/** generateKey refuses the first left[alg] calls (left.kept = the first call for an extractable key, the one wrapped and
 *  stored on WebKit); → how many calls each algorithm got. */
async function withKeygen(left, body, error = operationError) {
  const real = SubtleCrypto.prototype.generateKey, calls = {};
  SubtleCrypto.prototype.generateKey = function (alg, ...a) {
    const name = a[0] === true && left.kept ? 'kept' : alg.name; calls[name] = (calls[name] ?? 0) + 1;
    if ((left[name] ?? 0) > 0) { left[name]--; return Promise.reject(error()); }
    return real.call(this, alg, ...a);
  };
  try { return await body(calls); } finally { SubtleCrypto.prototype.generateKey = real; }
}

for (const probe of ['fail', 'ok']) test(`device key: one refused generateKey does not cost the start (${probe === 'fail' ? 'wrapped record, WebKit' : 'direct record'})`, () => withStorage(async ({ F, fresh }) => {
  F.ctl.probe = probe;
  await withKeygen(probe === 'ok' ? { X25519: 2 } : { kept: 1 }, async () => {
    const r = await settled((await fresh('mint')).deviceKey(), 9000);
    assert.equal(r.ok, true, 'was: OperationError → 「用不了」: ' + r.e);
    assert.equal(r.v.pub.length, 32);
    assert.equal(hex((await (await fresh('again')).deviceKey()).pub), hex(r.v.pub), 'the key that was kept is the key in use');
  });
}));

test('approval key: a refused generateKey does not leave the phone unable to approve', () => withStorage(async ({ F, fresh }) => {
  await withKeygen({ Ed25519: 1 }, async () => {
    assert.ok(await (await fresh('sign')).signKey(), 'was: null, silently');
    assert.ok(F.data().get('sign'));
  });
}));

test('making a key: only OperationError is asked again, a bounded number of times', () => withStorage(async ({ F, fresh }) => {
  F.ctl.probe = 'fail';
  await withKeygen({ X25519: 1e9 }, async (calls) => {
    const r = await settled((await fresh('never')).deviceKey(), 9000);
    assert.equal(r.e?.name, 'OperationError', 'an engine that never makes a key still ends in the error page');
    assert.ok(calls.X25519 <= 16, 'bounded: ' + calls.X25519);
    assert.deepEqual(F.log.puts, []);
  });
  await withKeygen({ X25519: 1e9 }, async (calls) => {
    const r = await settled((await fresh('nosupport')).deviceKey(), 9000);
    assert.equal(r.e?.name, 'NotSupportedError', 'the page tells this one apart (error.noCrypto)');
    assert.ok(calls.X25519 <= 2, 'not asked again');
  }, () => new DOMException('no such curve', 'NotSupportedError'));
}));

test('boot: a key-store probe that never answers does not hold the page for good', () => withStorage(async ({ F, fresh }) => {
  const open = F.indexedDB.open;
  F.indexedDB.open = (name, v) => (name === 'aj-x25519-probe' ? {} : open(name, v));
  const r = await settled((await fresh('probe-hang')).deviceKey(), 9000);
  assert.notEqual(r, 'HUNG');
  assert.equal(r.ok, true);
  assert.ok(F.data().get('device2'), 'unproven = the wrapped record');
}));

// ---------------------------------------------------------------- the session
function env() {
  const old = { doc: globalThis.document, ws: globalThis.WebSocket, add: globalThis.addEventListener };
  globalThis.document = { visibilityState: 'visible', addEventListener() {} };
  globalThis.addEventListener = () => {};
  const sockets = [];
  globalThis.WebSocket = class WS {
    static OPEN = 1;
    constructor(url) { this.url = url; this.readyState = 1; this.closed = null; this.sent = []; sockets.push(this); }
    close(c) { this.closed = c; this.readyState = 3; }
    send(b) { this.sent.push(b); }
  };
  return { sockets, restore() { globalThis.document = old.doc; globalThis.WebSocket = old.ws; globalThis.addEventListener = old.add; } };
}
const CH = 'c'.repeat(22);
let n = 0;
/** body({S, E, seen, host}) with a computer that has a real key; seen = what the page was told. */
const withSession = (body) => withStorage(async () => {
  const E = env(), S = await import(`../public/js/session.js?coldstart-${++n}`), host = await generateKeypair(false);
  const seen = { status: [], fail: [], pairFailed: 0, resumes: 0 };
  const ctx = { relay: 'ws://127.0.0.1:1', channel: CH, hostPub: host.pub };
  S.configure({ setStatus: (s, k) => seen.status.push(k), onHostDown() {}, onReady() {}, helloExtra: () => ({}), deviceLabel: () => 'x',
    onProtocolFail: (pair, e, phase) => seen.fail.push(`${pair ? 'pair' : 'resume'}/${phase} ${e.name}`), onPairFailed: () => { seen.pairFailed++; },
    resume: async () => { seen.resumes++; S.openSession('resume', ctx); } });
  try { await body({ S, E, seen, host, ctx }); } finally { S.closeSession(); E.restore(); }
});
const up = async (s) => { s.ws.onmessage({ data: '{"t":"host","up":true}' }); await s.chain; };
const bin = (s, u8) => { s.ws.onmessage({ data: u8.buffer.slice(u8.byteOffset, u8.byteOffset + u8.byteLength) }); return s.chain; };
async function answer(s, host) {
  const init = s.ws.sent.find((f) => typeof f !== 'string');
  const hs = await new Handshake({ protocol: IK, initiator: false, prologue: resumePrologue(CH), s: host }).init();
  await hs.readMessage(new Uint8Array(init).subarray(1));
  const msg = frame(KIND.HS_RESP, await hs.writeMessage());
  return { msg, ...(await hs.split()) };
}
const link = (host, ttl = 300) => ({ relay: 'ws://127.0.0.1:1', channel: CH, hostPub: host.pub, pairingId: new Uint8Array(16).fill(1), psk: new Uint8Array(32).fill(2), expires: Math.floor(Date.now() / 1000) + ttl });

test('handshake key: one refused generateKey does not end the session, resume and pairing', () => withSession(async ({ S, seen, host, ctx }) => {
  await (await import('../public/js/store.js')).deviceKey();
  for (const [mode, c] of [['resume', ctx], ['pair', link(host)]]) await withKeygen({ X25519: 1 }, async () => {
    const s = S.openSession(mode, c);
    await up(s);
    assert.deepEqual(seen.fail, [], 'was: 「连接出错，已断开」');
    assert.equal(s.phase, 'hs');
    assert.equal(s.ws.sent.filter((f) => typeof f !== 'string').length, 1, 'the handshake went out');
  });
}));

test('handshake key: every handshake has its own', () => withSession(async ({ S, ctx }) => {
  const seenKeys = new Set();
  for (let i = 0; i < 3; i++) { const s = S.openSession('resume', ctx); await up(s); seenKeys.add(hex(s.hs.e.pub)); }
  assert.equal(seenKeys.size, 3);
}));

test('connection reset while the computer\'s answer is being worked on: reconnect, not the error page', () => withSession(async ({ S, E, seen, host, ctx }) => {
  const s = S.openSession('resume', ctx);
  await up(s);
  const { msg } = await answer(s, host);
  s.ws.readyState = 3;                                             // the peer reset it; the close event comes behind the frame
  const work = bin(s, msg);
  s.ws.onclose({ code: 1006 });
  await work; await s.chain;
  assert.deepEqual(seen.fail, [], 'was: 「收到一段无法校验的数据」');
  for (let i = 0; i < 40 && E.sockets.length < 2; i++) await sleep(25);
  assert.equal(E.sockets.length, 2, 'a new socket by itself');
}));

test('pairing: a socket lost before anything was sent goes on with the same link; once the link is spent it does not', () => withSession(async ({ S, E, seen, host }) => {
  const s = S.openSession('pair', link(host));
  s.ws.onclose({ code: 1006 }); await s.chain;
  assert.equal(seen.pairFailed, 0, 'was: 「没有批准，或者链接过期了」');
  for (let i = 0; i < 40 && E.sockets.length < 2; i++) await sleep(25);
  assert.equal(E.sockets.length, 2);
  const again = S.current();
  assert.equal(again.mode, 'pair');
  await up(again);
  assert.equal(again.phase, 'hs');
  again.ws.onclose({ code: 1006 }); await again.chain;
  assert.equal(seen.pairFailed, 1, 'PAIR_INIT is out: the link is used up');
  await sleep(600);
  assert.equal(E.sockets.length, 2);
}));

test('pairing: refused by the relay, expired, or lost again and again — ends', () => withSession(async ({ S, E, seen, host }) => {
  let s = S.openSession('pair', link(host));
  s.ws.onclose({ code: 4010 }); await s.chain;
  assert.equal(seen.pairFailed, 1, 'an answer, not a lost socket');
  s = S.openSession('pair', link(host, -5));
  s.ws.onclose({ code: 1006 }); await s.chain;
  assert.equal(seen.pairFailed, 2, 'expired');
  s = S.openSession('pair', link(host)); s.pairTry = 6;
  s.ws.onclose({ code: 1006 }); await s.chain;
  assert.equal(seen.pairFailed, 3, 'bounded');
  s = S.openSession('pair', link(host));
  s.ws.onclose({ code: 1006 }); await s.chain;
  const opened = E.sockets.length;
  S.closeSession();                                                // the owner left the pairing screen meanwhile
  await sleep(500);
  assert.equal(E.sockets.length, opened, 'nothing comes back after it');
}));

// ---------------------------------------------------------------- what must still stop
test('identity: an answer that does not prove the computer\'s key stops the session — no reconnect, no second try', () => withSession(async ({ S, E, seen, host, ctx }) => {
  const s = S.openSession('resume', ctx);
  await up(s);
  const { msg } = await answer(s, host);
  msg[msg.length - 1] ^= 1;
  await bin(s, msg);
  assert.equal(seen.fail.length, 1); assert.match(seen.fail[0], / OperationError$/, 'the same error NAME as a refused key: it must not be taken for one');
  assert.equal(s.ws.closed, 1000);
  await sleep(700);
  assert.equal(E.sockets.length, 1);
  assert.equal(seen.resumes, 0);
  assert.equal(S.retryInfo().nextAt, null);
}));

test('I1: the same answer on a socket already closed is still a failed proof, never a lost connection', () => withSession(async ({ S, E, seen, host, ctx }) => {
  const s = S.openSession('resume', ctx);
  await up(s);
  const { msg } = await answer(s, host);
  msg[msg.length - 1] ^= 1; s.ws.readyState = 3;
  const work = bin(s, msg);
  s.ws.onclose({ code: 1006 });
  await work; await s.chain; await sleep(700);
  assert.equal(seen.fail.length, 1); assert.equal(E.sockets.length, 1); assert.equal(seen.resumes, 0); assert.equal(S.retryInfo().nextAt, null);
}));

test('identity: another computer answering in its place stops too', () => withSession(async ({ S, E, seen, ctx }) => {
  const s = S.openSession('resume', ctx);
  await up(s);
  // it cannot open msg1 (that is sealed to the real key): the best it can do is an answer of its own making
  const other = await generateKeypair(false), me = await (await import('../public/js/store.js')).deviceKey();
  const hs = await new Handshake({ protocol: IK, initiator: true, prologue: resumePrologue(CH), s: other, rs: me.pub }).init();
  await bin(s, frame(KIND.HS_RESP, (await hs.writeMessage()).slice(0, 48)));
  assert.equal(seen.fail.length, 1);
  await sleep(500);
  assert.equal(E.sockets.length, 1);
}));

test('identity: a frame that does not decrypt, on a session already made, stops it', () => withSession(async ({ S, E, seen, host, ctx }) => {
  const s = S.openSession('resume', ctx);
  await up(s);
  const { msg, send } = await answer(s, host);
  await bin(s, msg);
  assert.equal(s.phase, 'ready-wait');
  const ct = await send.encrypt(new Uint8Array(0), padJson({ t: 'ready', caps: [] }, 16384));
  ct[3] ^= 1;
  await bin(s, frame(KIND.DATA, ct));
  assert.equal(seen.fail.length, 1); assert.match(seen.fail[0], / OperationError$/);
  await sleep(500);
  assert.equal(E.sockets.length, 1);
}));

// ---------------------------------------------------------------- security review 1223: what is tried again must still be wanted
const rec = (dk, over = {}) => ({ relay: 'wss://x', channel: CH, hostPub: new Uint8Array(32), approved: true, dk, ...over });
/** setTimeout that notes every wait and does not wait it out; body(waits). */
async function withClock(body, skip = () => true) {
  const real = globalThis.setTimeout, waits = [];
  globalThis.setTimeout = (fn, ms, ...a) => { waits.push(ms); return real(fn, skip(ms) ? 0 : ms, ...a); };
  try { return await body(waits, (ms) => new Promise((r) => real(r, ms))); } finally { globalThis.setTimeout = real; }
}
function page(hidden = false) {
  const old = globalThis.document, on = new Set();
  globalThis.document = { visibilityState: hidden ? 'hidden' : 'visible', addEventListener: (_, f) => on.add(f), removeEventListener: (_, f) => on.delete(f) };
  return { on, show(v) { globalThis.document.visibilityState = v ? 'visible' : 'hidden'; for (const f of [...on]) f(); }, restore() { globalThis.document = old; } };
}

test('F1: deleting a dead pairing takes only the one it was decided on', () => withStorage(async ({ F, fresh }) => {
  const S = await fresh('drop'), mine = b64u((await S.deviceKey()).pub);
  await S.dbPut('host', rec('dead'));
  assert.equal(await S.dropHost('dead'), true);
  assert.equal(await S.dbGet('host'), undefined);
  await (await fresh('other-tab')).dbPut('host', rec(mine));
  assert.equal(await S.dropHost('dead'), false, 'another tab has paired since');
  assert.equal(F.data().get('host').dk, mine);
  assert.equal(await S.dropHost(mine), false, 'a pairing whose key IS the stored one is alive, whatever key this page still holds');
  assert.equal(F.data().get('host').dk, mine);
  assert.equal(b64u((await S.deviceKey()).pub), mine, 'read afresh');
}));

test('F2: a save that comes late never lands on a pairing made since — in this page or in another tab', () => withStorage(async ({ F, fresh }) => {
  const S = await fresh('save'), A = rec('k', { channel: 'A', pairedAt: Date.now() - 2000 }), B = rec('k', { channel: 'B', pairedAt: Date.now() - 1000 });
  assert.equal(await S.saveHost(A, () => true), 'saved');
  assert.equal(S.lastHost().channel, 'A');
  let live = true; F.ctl.slow.set('host', 30);
  const late = S.saveHost(rec('k', { channel: 'C', pairedAt: Date.now() }), () => live);
  live = false;                                                    // the session is replaced while the store is still working
  assert.equal(await late, 'superseded'); assert.equal(F.data().get('host').channel, 'A');
  await S.dbPut('host', B);
  assert.equal(await S.saveHost(A, () => true), 'newer'); assert.equal(F.data().get('host').channel, 'B');
  await S.dbPut('host', { ...B, pairedAt: Date.now() + 864e5 });
  assert.equal(await S.saveHost(rec('k', { channel: 'D', pairedAt: Date.now() }), () => true), 'saved', 'a clock set back never locks a phone out of pairing');
}));

test('F2: a session replaced while its approval was being saved does not become ready', () => withSession(async ({ S, seen, host, ctx }) => {
  let saved; const ready = [], wait = new Promise((r) => { saved = r; });
  S.configure({ setStatus() {}, onHostDown() {}, onReady: () => ready.push(S.channel()), helloExtra: () => ({}), deviceLabel: () => 'x', onSas() {},
    onProtocolFail: (p, e) => seen.fail.push(e.message), onPairFailed() {}, resume() {}, onApproved: async () => { await wait; return ctx; } });
  const l = link(host), s = S.openSession('pair', l);
  await up(s);
  const init = new Uint8Array(s.ws.sent.find((f) => typeof f !== 'string'));
  const hs = await new Handshake({ protocol: IKPSK2, initiator: false, prologue: pairPrologue(CH, l.pairingId), s: host, psk: l.psk }).init();
  await hs.readMessage(init.subarray(17));
  const msg = frame(KIND.HS_RESP, await hs.writeMessage()), { send } = await hs.split();
  await bin(s, msg);
  assert.equal(s.phase, 'approval');
  const work = bin(s, frame(KIND.DATA, await send.encrypt(new Uint8Array(0), padJson({ t: 'approved', caps: [] }, 16384))));
  await sleep(20);
  const b = S.openSession('resume', { ...ctx, channel: 'd'.repeat(22) });
  saved(); await work;
  assert.deepEqual(ready, [], 'was: the page went ready for the first computer on the second one\'s session');
  assert.equal(S.current(), b); assert.deepEqual(seen.fail, []);
}));

test('F3: a browser known to have a seat never falls back to the memory store: unknown, not unpaired', () => withStorage(async ({ F, fresh }) => {
  F.ctl.open = 'fail';
  const S = await fresh('known'); S.expectRecords();
  for (const p of [() => S.dbGet('host'), S.rootHost, S.deviceKey]) { const r = await settled(p(), 9000); assert.equal(r.e?.name, 'StorageError'); }
  assert.equal(S.persists(), true);
  const N = await fresh('new');
  assert.equal(await N.dbGet('host'), undefined, 'control: a browser never used here still works without a store');
  assert.equal(N.persists(), false);
  const k = await N.deviceKey(); assert.equal(k.pub.length, 32); assert.ok(await N.signKey());
  assert.equal(await N.saveHost(rec('m'), () => true), 'saved'); assert.equal((await N.dbGet('host')).dk, 'm'); assert.equal(await N.dropHost('m'), true);
}));

test('F5: a broken store is asked ever more slowly, never without a pause, and not at all in the background', () => withStorage(async ({ fresh }) => {
  const S = await fresh('slow'), P = page(), broken = () => Promise.reject(new S.StorageError('open'));
  try {
    await withClock(async (waits) => {
      let n = 0, stuck = 0;
      assert.equal(await S.untilStored(() => (++n < 11 ? broken() : Promise.resolve('back')), { onStuck: () => { stuck++; } }), 'back');
      assert.deepEqual(waits, [300, 1000, 2500, 3000, 6000, 12000, 24000, 30000, 30000, 30000]); assert.equal(stuck, 1);
      waits.length = 0;
      await assert.rejects(S.untilStored(broken, { keep: false }), /storage: open/); assert.deepEqual(waits, [300, 1000, 2500]);
    });
    await withClock(async (waits, real) => {
      let n = 0, ok = false;
      P.show(false);
      const p = S.untilStored(() => { n++; return ok ? Promise.resolve('back') : broken(); });
      await real(80);
      assert.equal(n, 4, 'the first tries only'); assert.deepEqual(waits, [300, 1000, 2500], 'then no clock while hidden');
      ok = true; P.show(true);
      assert.equal(await p, 'back'); assert.equal(n, 5, 'asked at once in front'); assert.equal(waits.length, 3); assert.equal(P.on.size, 0);
    });
    await assert.rejects(S.untilStored(() => Promise.reject(new S.StorageError('device-unusable'))), /device-unusable/);
  } finally { P.restore(); }
}));

test('pairing: the pauses between its reconnects grow, and none is skipped', () => withSession(async ({ S, E, seen, host }) => {
  await withClock(async (waits, real) => {
    let s = S.openSession('pair', link(host));
    for (let i = 1; i <= 6; i++) { s.ws.onclose({ code: 1006 }); await s.chain; await real(15); assert.equal(E.sockets.length, i + 1); s = S.current(); }
    s.ws.onclose({ code: 1006 }); await s.chain;
    assert.deepEqual(waits, [250, 500, 1000, 2000, 2000, 2000]); assert.equal(seen.pairFailed, 1);
  });
}));

test('F6: a pairing between two sockets is still under way', () => withSession(async ({ S, host }) => {
  assert.equal(S.underway(), false);
  const s = S.openSession('pair', link(host)); assert.equal(S.underway(), true);
  s.ws.onclose({ code: 1006 }); await s.chain;
  assert.equal(S.current(), null); assert.equal(S.underway(), true, 'current() alone says nobody is there');
  S.closeSession(); assert.equal(S.underway(), false);
}));

for (const probe of ['fail', 'ok']) test(`F7: two tabs opened together on a new phone end up with one identity (${probe === 'fail' ? 'wrapped' : 'direct'} record)`, () => withStorage(async ({ F, fresh }) => {
  F.ctl.probe = probe;
  const [a, b] = await Promise.all([fresh('t1'), fresh('t2')]);
  const [ka, kb, sa, sb] = await Promise.all([a.deviceKey(), b.deviceKey(), a.signKey(), b.signKey()]);
  assert.equal(hex(ka.pub), hex(kb.pub)); assert.equal(hex(sa.pub), hex(sb.pub));
  assert.equal(F.log.puts.filter((k) => k.startsWith('device')).length, 1);
  assert.equal(hex((await (await fresh('reload')).deviceKey()).pub), hex(ka.pub));
}));

// ---------------------------------------------------------------- second review: what the rework of F1 and F3 brought along
const direct = async () => { const k = await generateKeypair(false); return { priv: k.priv, pub: k.pub }; };
const broken = async () => ({ v: 2, kek: await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['wrapKey', 'unwrapKey']), ct: new Uint8Array(64), iv: new Uint8Array(12), pub: crypto.getRandomValues(new Uint8Array(32)) });

test('R1: the pairing\'s own key does not open, another one does: an answer at once, not a loop', () => withStorage(async ({ F, fresh }) => {
  const w = await broken(), d = await direct(), db = F.data();
  db.set('device2', w); db.set('device', d); db.set('host', rec(b64u(w.pub)));
  const S = await fresh('r1'); let asks = 0, over = false;
  const ask = (f) => (over || ++asks > 40 ? Promise.reject(new Error('endless')) : f());
  const r = await settled(S.settlePairing(db.get('host'), { ask }), 5000); over = true;
  assert.equal(r.ok, true, String(r.e ?? r)); assert.equal(r.v.lost, true);
  assert.ok(asks <= 6, 'asked ' + asks);
  assert.equal(db.get('host').dk, b64u(w.pub), 'nothing deleted that the store still has the key of'); assert.ok(db.get('device2'));
}, { paired: true }));

test('R1: records that keep changing under the start-up are looked at again only after a pause', () => withStorage(async ({ F, fresh }) => {
  const S = await fresh('r1b'), P = page(); await S.deviceKey(); let n = 0;
  try {
    const d = F.data(); d.set('host', rec('gone0'));
    await withClock(async (waits) => {
      waits.length = 0;
      // every delete finds yet another pairing (another tab, over and over), five times; then the last one is dead for good
      const r = await S.settlePairing(d.get('host'), { ask: async (f) => { if (String(f).includes('dropHost') && n < 5) d.set('host', rec('gone' + ++n)); return f(); } });
      assert.equal(r.lost, true); assert.equal(d.get('host'), undefined);
      assert.equal(waits.filter((w) => w === 300).length, 5, 'one pause before each further round');
    }, (ms) => ms === 300);
  } finally { P.restore(); }
}));

const SEAT = 'agentjarvis@abcdefgh';
/** body({F, seat, root, open}): a seat's page; open(tag) = that page loaded afresh. */
const withSeat = (body) => withStorage(async ({ F, fresh }) => {
  const old = globalThis.AJSeat; globalThis.AJSeat = { id: 'abcdefgh', base: '/abcdefgh/', root: null, db: (n) => n + '@abcdefgh' };
  try { await body({ F, seat: F.data(SEAT), root: F.data(), open: fresh }); } finally { if (old === undefined) delete globalThis.AJSeat; else globalThis.AJSeat = old; }
});
const same = (a, b) => { assert.deepEqual([...a.keys()].sort(), [...b.keys()].sort()); for (const [k, v] of b) assert.equal(a.get(k), v, k); };

test('R2: a seat\'s page that made a key of its own takes the root page\'s pairing over with the key that belongs to it', () => withSeat(async ({ F, seat, root, open }) => {
  const d = await direct(); root.set('device', d); root.set('sign', { priv: 1, pub: new Uint8Array(32).fill(7) }); root.set('host', rec(b64u(d.pub)));
  F.ctl.probe = 'fail';
  const S = await open('r2'), own = await S.deviceKey(); await S.signKey();
  assert.ok(seat.get('device2'), 'the other kind of record');
  assert.equal((await S.adoptRootStore()).channel, CH);
  assert.notEqual(hex((await S.deviceKey()).pub), hex(own.pub)); assert.equal(hex((await S.deviceKey()).pub), hex(d.pub));
  assert.equal(seat.has('device2'), false); assert.equal(seat.get('sign'), root.get('sign'));
  const T = await open('r2-again'), r = await T.settlePairing(await T.dbGet('host'));
  assert.equal(r.lost, false, 'was: deleted as a pairing whose key is gone'); assert.equal(r.host.channel, CH);
}));

test('R2: nothing is lost when the take-over is not complete, is aborted, or the seat has a pairing already', () => withSeat(async ({ F, seat, root, open }) => {
  F.ctl.probe = 'fail';
  const S = await open('r2-keep'); await S.deviceKey(); await S.signKey();
  const d = await direct(), before = new Map(seat);
  const root0 = (o) => { root.clear(); for (const [k, v] of Object.entries(o)) root.set(k, v); return new Map(root); };
  for (const [what, o] of Object.entries({
    'no key came along': { host: rec(b64u(d.pub)) },
    'another key than the pairing\'s': { host: rec('else'), device: d },
    'a key that does not open': await (async () => { const w = await broken(); return { host: rec(b64u(w.pub)), device2: w }; })(),
    'half a key': { host: rec(b64u(d.pub)), device: { pub: d.pub } },
  })) { const r = root0(o); assert.equal(await S.adoptRootStore(), false, what); same(seat, before); same(root, r); }
  const r = root0({ device: d, host: rec(b64u(d.pub)), iid: 'x' });
  for (const k of ['device', 'host', 'iid']) {                      // the copy fails at any of its writes
    F.ctl.failPut.set(k, 'QuotaExceededError');
    await assert.rejects(S.adoptRootStore(), { name: 'StorageError' }); F.ctl.failPut.clear();
    same(seat, before); same(root, r);
  }
  const other = rec(b64u((await S.deviceKey()).pub), { channel: 'o'.repeat(22) });
  seat.set('host', other); const paired = new Map(seat);
  assert.equal(await S.adoptRootStore(), false); same(seat, paired); same(root, r);
}));

// ---------------------------------------------------------------- third review: a late save, a take-over and an unpair crossing each other
/** navigator.locks as the browser has it, for one name at a time: shared / exclusive, ifAvailable, in order. */
const withLocks = async (body) => {
  const old = Object.getOwnPropertyDescriptor(globalThis, 'navigator'), held = new Map(), wake = [];
  const locks = { async request(name, { mode = 'exclusive', ifAvailable = false }, fn) {
    const free = () => { const h = held.get(name) ?? []; return !h.length || (mode === 'shared' && h.every((m) => m === 'shared')); };
    while (!free()) { if (ifAvailable) return fn(null); await new Promise((r) => wake.push(r)); }
    held.set(name, [...(held.get(name) ?? []), mode]);
    try { return await fn({ name, mode }); } finally { const h = held.get(name); h.splice(h.indexOf(mode), 1); for (const w of wake.splice(0)) w(); }
  } };
  Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { locks } });
  const P = page();
  try { await body(); } finally { P.restore(); if (old) Object.defineProperty(globalThis, 'navigator', old); else delete globalThis.navigator; }
};

test('V3: a newer pairing the owner has unpaired does not turn a late save away; one in order still does', () => withStorage(async ({ F, fresh }) => {
  const S = await fresh('v3'), now = Date.now(), b = rec('k', { channel: 'b'.repeat(22), pairedAt: now }), a = rec('k', { pairedAt: now - 1000 });
  F.data().set('host', b);
  assert.equal(await S.saveHost(a, () => true, () => false), 'newer'); assert.equal(F.data().get('host'), b);
  assert.equal(await S.saveHost(a, () => true, (h) => h === b), 'saved'); assert.equal(F.data().get('host'), a);
}));

test('V1: while a tab pairs, no tab replaces its device key; afterwards the take-over goes through', () => withLocks(() => withSeat(async ({ seat, root, open }) => {
  const d = await direct(); root.set('device', d); root.set('host', rec(b64u(d.pub)));
  const two = await open('v1-pairs'), one = await open('v1-takes'); const r = new Map(root);
  let busy = true, begun; const on = new Promise((res) => { begun = res; }), pairing = two.keepKeys(begun, () => busy); await on;
  const before = new Map(seat);
  await assert.rejects(one.adoptRootStore(), { name: 'StorageError', why: 'busy' }); same(seat, before); same(root, r);
  busy = false; await pairing;
  assert.equal((await one.adoptRootStore()).channel, CH); assert.equal(hex(seat.get('device').pub), hex(d.pub));
})));

test('V1: a pairing begins with the key that is stored now, not with one another tab has replaced', () => withLocks(() => withSeat(async ({ F, seat, root, open }) => {
  const d = await direct(); root.set('device', d); root.set('host', rec(b64u(d.pub)));
  const two = await open('v1b-pairs'), one = await open('v1b-takes'), own = await two.deviceKey();
  await one.adoptRootStore(); assert.equal(hex((await two.deviceKey()).pub), hex(own.pub), 'it still remembers the old one');
  await two.keepKeys(() => {}, () => false); assert.equal(hex((await two.deviceKey()).pub), hex(d.pub));
  F.ctl.open = 'fail'; [...F.log.live].forEach((db) => db.loseConnection());
  await two.keepKeys(() => {}, () => false); assert.equal(hex((await two.deviceKey()).pub), hex(d.pub), 'a store that cannot be read: as it was');
})));

test('V2, V8: what speaks against a take-over is asked again in the transaction that writes it', () => withSeat(async ({ F, seat, root, open }) => {
  const S = await open('v2'); await S.deviceKey(); const before = new Map(seat);
  const d = await direct(); root.set('device', d); root.set('host', rec(b64u(d.pub))); const r = new Map(root);
  let asked = 0, reads = 0; const open0 = F.indexedDB.open; F.indexedDB.open = (n, v) => { if (n === SEAT) reads++; return open0(n, v); };
  assert.equal(await S.adoptRootStore('', () => { asked++; assert.equal(reads, 1, 'after the records were read, on this seat\'s store'); return true; }), false);
  assert.equal(asked, 1); same(seat, before); same(root, r);
}));

test('a seat that moves to a new host: the copy on its new page never leaves two device keys side by side', () => withSeat(async ({ F, seat, open }) => {
  const S = await open('move'), d = await direct(), there = F.data('agentjarvis@bcdefghi'); there.set('device2', await broken()); seat.set('device', d);
  assert.equal(await S.copyToSeat('bcdefghi', rec(b64u(d.pub))), true);
  assert.equal(there.has('device2'), false); assert.equal(there.get('device'), d);
}));
