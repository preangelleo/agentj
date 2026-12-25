// The end-to-end session (PROTOCOL §2–§4, §8, §10.0 / §10.1 / §10.13). One live session at a time.
// phase: wait-host → hs → (pair) approval | (resume) ready-wait → ready. Frames are handled strictly in order (async
// crypto must not interleave); transport sends are serialized (CipherState nonces = socket order) and paced to the
// relay's per-socket budget. Everything the page sends or receives travels inside Noise transport messages.
// Crypto generations (P33-X01): every completed handshake opens a new generation {send, live, chain}; a reset (host down,
// close, a new session) ends it. A send is bound to the generation it was queued on and re-checks it after pacing and
// after encryption, so nothing queued before a reset can ever be encrypted under — or reach the socket of — the next
// session; `hello` is always the first message of a generation; app messages go only on a `ready` generation.
import { hostKind } from './offhint.js';
import { SayTimes } from './saytime.js';
import { IK, IKPSK2, Handshake } from '../proto/noise.js';
import { KIND, MAX_JSON, MAX_JSON_P33, MAX_TEXT_P33, padJson, unpadJson, Defrag, pairPrologue, resumePrologue, safetyCode, frame, b64u } from '../proto/wire.js';
import { deviceKey, signKey, installId, isStorageError, handshakeKeypair } from './store.js';

const says = new SayTimes();
const enc = new TextEncoder();
const EMPTY = new Uint8Array(0);

// §10.0: once both ends announced "p33", app-message JSON ≤ 61 440 bytes (60 KiB) and text ≤ 20 000 code units.
// Padding (padJson / unpadJson) and frag reassembly (Defrag, §10.1: one open id, i = 0 … N−1, N fixed, ≤ 2 MiB, any other
// message drops the partial) are protocol/wire.js's — the same code the host's tests run against.
export const P33_JSON = MAX_JSON_P33;
export const P33_TEXT = MAX_TEXT_P33;
export const OLD_TEXT = 4000;

class ProtocolError extends Error {}
class SocketGone extends Error {}   // our own send found the socket closed: a lost connection, not a bad peer

// ---------------------------------------------------------------- pacing (§10.3 / §10.13)
// ≤ 50 frames per 10 s from this socket, or — once the relay said {"t":"rate","n":240,"w":10} — ≤ 220 per 10 s and
// ≤ 22 per second (headroom under the relay's 240 / 10 s, so a burst never costs the socket).
export class Pacer {
  constructor(now = () => performance.now()) { this.now = now; this.sent = []; this.boost = false; }
  limits() { return this.boost ? { w: 10000, n: 220, s: 22 } : { w: 10000, n: 50, s: 50 }; }
  /** ms to wait before the next frame may go (0 = now). */
  wait() {
    const t = this.now(), L = this.limits();
    while (this.sent.length && t - this.sent[0] >= L.w) this.sent.shift();
    let w = 0;
    if (this.sent.length >= L.n) w = this.sent[this.sent.length - L.n] + L.w - t;
    const lastSec = this.sent.filter((x) => t - x < 1000);
    if (lastSec.length >= L.s) w = Math.max(w, lastSec[lastSec.length - L.s] + 1000 - t);
    return Math.max(0, Math.ceil(w));
  }
  mark() { this.sent.push(this.now()); }
}

// ---------------------------------------------------------------- the session
let H = null;                                   // hooks from app.js
let sess = null;
let reconnectTimer = null;
// P129: the first retry after a drop is almost immediate (a relay or network blink is over in well under a second), then
// the ladder doubles to 30 s. A missed pong is not proof of a dead socket: the host may be busy streaming to this page, or
// this page busy decrypting — any frame heard during the wait counts as alive, and only HEARTBEAT_MISSES misses in a row
// with nothing heard close the session, including a foreground probe (P452: CPU starvation is not a lost socket).
const BACKOFF_FIRST = 250;
// P133: the ladder stops at a few seconds (a grey page waiting 30 s for its next try reads as broken); coming back to the foreground
// or the network coming back retries at once. A resume that opened but did not get to ready within RESUME_STALL_MS is
// abandoned and retried (the relay or the computer dropped it silently) — never a pairing or a computer that is down.
// 0.30.91 (P0391): the cap is 2 s while the page is in front (a weak-signal outage ends with the page retrying within 2 s,
// not 5), 5 s while hidden; the ladder itself still doubles from 250 ms with the P193 jitter.
const BACKOFF_MAX = 2000, BACKOFF_MAX_HIDDEN = 5000, RESUME_STALL_MS = 30000;
// 0.30.91 (P0391): a socket still CONNECTING this long while the page is in front is abandoned and retried (a weak-signal
// connect can hang far longer than a retry costs). RESUME_STALL_MS stays the bound for "open but never ready".
// A connect needs ≈ 3–4 round trips (TCP, TLS, upgrade): with a measured link the window is max(2 s, 4·srtt + 1 s) of the
// last one (a hung attempt that began just before the network came back is dropped within ~2 s); with no RTT known yet
// (a fresh load) it is 4 s. Once a run of stalls has spent CONNECT_STALL_GROW_MS hanging, each further window doubles
// from ≥ 4 s up to 16 s, so a link that really needs longer is never cut forever; any open resets the run.
export const CONNECT_STALL_MS = 4000, CONNECT_STALL_MIN_MS = 2000, CONNECT_STALL_MAX_MS = 16000, CONNECT_STALL_GROW_MS = 24000;
let stallSpent = 0, stallsOver = 0, linkSrtt = null;
function connectWindow() {
  const base = linkSrtt == null ? CONNECT_STALL_MS
    : Math.min(CONNECT_STALL_MAX_MS, Math.max(CONNECT_STALL_MIN_MS, Math.round(4 * linkSrtt + 1000)));
  if (stallSpent < CONNECT_STALL_GROW_MS) return base;
  return Math.min(CONNECT_STALL_MAX_MS, Math.max(CONNECT_STALL_MS, base) * 2 ** (stallsOver + 1));
}
// R-0051 W2: before `ready` there is no heartbeat, and a socket that sits in wait-host hears the relay only on a change. After
// sleep or a network switch that socket can be a zombie that will never hear `host up`. Coming back to the front or online,
// a resume that heard nothing for SILENT_MS (wall clock: iOS stops performance.now() in sleep) is replaced by a fresh socket —
// quietly: the relay answers the new one at once with the same `host` status, so the status line does not flicker.
const SILENT_MS = 15000;
let quietUntil = 0;
let backoff = BACKOFF_FIRST;
// P168: what the offline card may say about the automatic reconnect — real numbers only (no invented progress):
// attempts = scheduled retries since the last ready session, nextAt = when the pending one fires (null = none pending).
let retries = 0, nextAt = null;
export const retryInfo = () => ({ attempts: retries, nextAt });
let heartbeatTimer = null, heartbeatRun = 0, heartbeatMisses = 0;
const HEARTBEAT_MS = 20000, HEARTBEAT_TIMEOUT_MS = 30000, HEARTBEAT_RETRY_MS = 3000, HEARTBEAT_MISSES = 3;
// P129: why the previous session ended — sent (diagnostics only) in the next resume's hello as rc, logged by the host.
let lastDrop = { why: 'load', code: null, at: 0 };
function dropped(why, code = null) { if (!lastDrop) lastDrop = { why, code: Number.isInteger(code) ? code : null, at: Date.now() }; }
export function reconnectReason() {
  if (!lastDrop) return null;
  const rc = { why: lastDrop.why };
  if (lastDrop.code !== null && lastDrop.code >= 1000 && lastDrop.code <= 4999) rc.code = lastDrop.code;
  if (lastDrop.at) rc.down = Math.max(0, Math.min(Date.now() - lastDrop.at, 7 * 86400 * 1000));
  return rc;
}
// P75/F36: transport closes are never proof that a pairing was removed. iOS can freeze
// a handshake past the host timeout. Only an authenticated `removed` can revoke it;
// confirm a revoked record once with the same device key before clearing local data.
let refusals = 0, removalProbe = false;
// A transport refusal may offer an owner-initiated passkey check; only an authenticated frame can revoke access.
export const repeatedRefusals = () => refusals >= 2;
export const peer = { heartbeat: false, p33: false, asr: 'off', hist: 'off', tgfwd: false, wxfwd: false, wxbound: false, tgbound: false, wxknown: false, tgknown: false, pair1: false, tgfile: false, busyget: false, contacts: false, hfind: false, systasks: false, plat: null, boot: null };
const CLIENT_CAPS = Object.freeze(['p33', 'lt1', 'pair1', 'card_receipt1', 'card_ask_receipt1', 'card_special_receipt1', 'gray_edit1', 'cardform1']);
export function configure(hooks) { H = hooks; }
export const current = () => sess;
/** A session, or the wait before its next socket (current() is null then): somebody is connecting or pairing. */
export const underway = () => !!(sess || pairTimer || reconnectTimer);
/** A pairing or a passkey sign-in that is not through yet (approved and saved, or ended). */
export const pairing = () => !!pairTimer || !!sess && sess.mode !== 'resume';
export const isReady = () => !!sess && sess.phase === 'ready';
/** The current ready generation (null when not ready): a caller that must not send to a later session pins it. */
export const gen = () => (isReady() && sess.gen && sess.gen.live ? sess.gen : null);
export const channel = () => (sess ? sess.ctx.channel : null);
/** Which computer this session talks to (channel + host key); uploads are bound to it. */
export const hostId = () => (sess ? sess.ctx.channel + ':' + b64u(sess.ctx.hostPub) : null);
export const jsonMax = () => (peer.p33 ? P33_JSON : MAX_JSON);
export const textMax = () => (peer.p33 ? P33_TEXT : OLD_TEXT);

export function closeSession() {
  clearTimeout(heartbeatTimer); heartbeatTimer = null; heartbeatRun++;
  clearTimeout(reconnectTimer); reconnectTimer = null; nextAt = null;
  clearTimeout(pairTimer); pairTimer = null;
  const s = sess; sess = null;
  if (s) { stopProbes(s); clearTimeout(s.connectTimer); endGen(s); s.closedByUs = true; try { s.ws.close(1000); } catch { /* already closed */ } }
}

/** N-W4 (audit 2026-11-22): a writer of its own for one feature riding the chat session (the web terminal). Frames sent with
 *  it stop — also the ones still waiting in the pacer — the moment `live` turns false; the Noise session, its pending asks
 *  and every other sender (uploads, chat) are not touched. sendApp(obj, g, w). */
export const newWriter = () => ({ live: true });
export function endWriter(w) { if (w) w.live = false; }

/** Invalidate unsent frames on a disconnected writer before retrying the existing pairing. */
export function disconnectGeneration(g) {
  if (!g || g !== gen()) return false;
  dropped('offline');
  closeSession();
  H.onHostDown();
  scheduleReconnect();
  return true;
}

export function openSession(mode, ctx) {
  closeSession();
  const quiet = mode === 'resume' && Date.now() < quietUntil;
  quietUntil = 0;
  const ws = new WebSocket(ctx.relay + '/v1/dev/' + ctx.channel);
  ws.binaryType = 'arraybuffer';
  const s = { ws, mode, ctx, phase: 'wait-host', hs: null, gen: null, recv: null, chain: Promise.resolve(),
    closedByUs: false, pairTry: 0, frag: new Defrag(), pacer: new Pacer(), removed: null, rxAt: 0, foreground: globalThis.document?.visibilityState !== 'hidden', heardAt: Date.now(),
    linkAt: 0, openedAt: performance.now(), connectTimer: null, echo: false, srtt: null, rttvar: null, pings: [], probe: null, probeAt: -Infinity, probeFails: 0, tick: null, watch: null };
  if (mode === 'pair') { refusals = 0; removalProbe = false; }
  sess = s;
  if (mode === 'resume') armStall(s);
  if (mode === 'resume') armConnect(s, connectWindow());
  if (!quiet) H.setStatus('connecting', 'st.connecting');
  ws.onopen = () => {
    clearTimeout(s.connectTimer); s.connectTimer = null; stallSpent = 0; stallsOver = 0;
    if (sess === s) { if (foreground()) probe(s); else sendPing(s); }   // P0391: the first rping tells whether this relay echoes
    if (!quiet && sess === s && s.phase === 'wait-host') H.setStatus('waiting-host', 'st.waitingHost');
  };
  ws.onmessage = (ev) => {
    // linkAt: anything on this socket (the relay probe's evidence). rxAt / heardAt: the session's own frames only — the
    // relay's echo must never make a dead computer look alive to the heartbeat (P452) or to the silent-resume check.
    s.linkAt = performance.now();
    if (isRpong(ev.data)) return onRpong(s);           // the relay's own echo: never part of the Noise stream
    s.rxAt = s.linkAt; s.heardAt = Date.now();
    s.chain = s.chain.then(() => onFrame(s, ev.data)).catch((e) => protocolFail(s, e));
  };
  ws.onclose = (ev) => { stopProbes(s); clearTimeout(s.connectTimer); s.chain = s.chain.then(() => onClose(s, ev)); };
  ws.onerror = () => { /* a close event always follows */ };
  return s;
}

class StaleSend extends Error {}
/** P0391: fn() once generation g ends (at once if it already has). → unsubscribe. A say waiting for its say_res uses it
 *  to end as `lost` the moment its session goes, instead of a 30 s timeout on a socket that is already gone. */
export function onGenEnd(g, fn) {
  if (!g || !g.live) { fn(); return () => {}; }
  (g.ends ||= new Set()).add(fn);
  return () => g.ends?.delete(fn);
}
function endGen(s) {
  const g = s.gen;
  if (!g) return;
  g.live = false; s.gen = null;
  for (const fn of g.ends || []) { try { fn(); } catch { /* one waiter never blocks disconnect cleanup */ } }
  g.ends = null;
  // Long signed operations must not wait ten minutes or accept a reply on a later Noise generation.
  for (const [r, answer] of pending) if (answer.generation === g) {
    pending.delete(r);
    try { answer({ t: 'offline' }); } catch { /* one consumer never blocks disconnect cleanup */ }
  }
}
function resetCrypto(s) { s.hs = null; endGen(s); s.recv = null; s.frag = new Defrag(); }

async function onFrame(s, data) {
  if (s !== sess) return;
  if (typeof data === 'string') {                     // relay status; anything else from the relay is ignored
    let m; try { m = JSON.parse(data); } catch { return; }
    if (m && m.t === 'host' && typeof m.up === 'boolean') {
      // P424 (#145): `up` on a ready session = a newer host socket replaced the one this session talked to (serve back
      // after its rescue watchdog, a restart quicker than the relay's close) — that session is gone: RESUME now on this
      // socket, never sit on a dead session (and its rescue banner) until a frame fails.
      if (m.up && s.phase === 'ready' && s.mode === 'resume') swapped(s);
      // R-0103: `up` while this socket's RESUME is still in flight = the relay replaced the host socket (relay.ts host_replaced
      // sends no `up:false` first) — that handshake went to the dead one and will never be answered. Reopen at once instead of
      // waiting out the 30 s stall (12-11 11:55: the M1 page sat on 「正在重新连接」 while the computer was already back).
      else if (m.up && s.mode === 'resume' && (s.phase === 'hs' || s.phase === 'ready-wait')) return renewed(s);
      // 0.31.2 clone-guard (SPEC §3d / §5): `why:"cloned"` = a copy of this host's state directory on another computer reported
      // itself; the original is not up. Same down path; the page only learns the reason (any other status clears it) first,
      // so the status painted by hostDown already knows it.
      H.onHostCloned?.(!m.up && m.why === 'cloned');
      return m.up ? hostUp(s) : hostDown(s);
    }
    if (m && m.t === 'rate' && m.n === 240 && m.w === 10) { s.pacer.boost = true; H.onRate?.(true); }
    return;
  }
  const b = new Uint8Array(data);
  if (b.length < 1) throw new ProtocolError('empty frame');
  const kind = b[0], body = b.subarray(1);
  if (kind === KIND.HS_RESP) {
    if (s.phase !== 'hs') throw new ProtocolError('unexpected HS_RESP');
    const payload = await s.hs.readMessage(body);
    if (payload.length !== 0) throw new ProtocolError('msg2 payload must be empty');
    const { send, recv, h } = await s.hs.split();
    endGen(s);
    s.hs = null; s.recv = recv;
    const g = s.gen = { send, live: true, chain: Promise.resolve() };
    const caps = [...CLIENT_CAPS];
    if (H.loginQrCli) caps.push(H.loginQrCli);
    if (globalThis.PublicKeyCredential && typeof globalThis.navigator?.credentials?.get === 'function') caps.push('bprof1');
    // hello is the first thing on the new generation's chain: nothing else can be queued on it before this line
    if (s.mode === 'pair') {
      s.phase = 'approval';
      await sendOn(s, g, { t: 'hello', caps }, MAX_JSON);
      H.onSas(await safetyCode(h));
    } else if (s.mode === 'restore') {
      // F20 (§12): hello, then the passkey assertion — the host answers pk_ok + ready, or pk_fail + close
      s.phase = 'pk-wait';
      await sendOn(s, g, { t: 'hello', caps, ...H.helloExtra(), ...rcField() }, MAX_JSON);
      const pk = { t: 'pk_restore', ...s.ctx.pk };
      try { pk.iid = await installId(s.ctx.channel); } catch { /* no storage: the record simply keeps no install hash */ }
      await sendOn(s, g, pk, MAX_JSON);
    } else {
      s.phase = 'ready-wait';
      // the host replays what this page has not seen: §8 since (old hosts), §10.5 hist (p33 hosts)
      await sendOn(s, g, { t: 'hello', caps, ...H.helloExtra(), ...rcField() }, MAX_JSON);
    }
    return;
  }
  if (kind === KIND.DATA) {
    const receiver = s.recv;
    if (!receiver) throw new ProtocolError('DATA before handshake');
    const plaintext = await receiver.decrypt(EMPTY, body);
    if (s !== sess || s.recv !== receiver) return;  // The owner switched sessions while decryption was pending.
    const whole = s.frag.feed(unpadJson(plaintext, P33_JSON));
    if (whole) return onApp(s, whole);
    return;
  }
  throw new ProtocolError('bad kind');
}

function rcField() { const rc = reconnectReason(); return rc ? { rc } : {}; }

function readCaps(m) {
  peer.recoveryStall = m.recovery_stall || null;
  peer.wfresume1 = Array.isArray(m.caps) && m.caps.includes('wfresume1');
  peer.friendreport1 = Array.isArray(m.caps) && m.caps.includes('friendreport1');
  peer.privatefiles1 = Array.isArray(m.caps) && m.caps.includes('privatefiles1');
  peer.privatefiles2 = Array.isArray(m.caps) && m.caps.includes('privatefiles2');
  peer.mailuv1 = Array.isArray(m.caps) && m.caps.includes('mailuv1');
  peer.wf1 = Array.isArray(m.caps) && m.caps.includes('wf1');
  peer.jpalette1 = Array.isArray(m.caps) && m.caps.includes('jpalette1'); // P420 global palette library
  peer.sk1 = peer.wf1 && m.caps.includes('sk1');   // P426 (§39): skill health + skill_archive / skill_restore
  peer.jcards1 = Array.isArray(m.caps) && m.caps.includes('jcards1');   // P360 (§34): Agent J Cards
  peer.externalmcp1 = Array.isArray(m.caps) && m.caps.includes('externalmcp1');
  peer.hooks1 = Array.isArray(m.caps) && m.caps.includes('hooks1');   // P366: Settings → Webhook (hook_list / hook_set)
  peer.heartbeat_prompt = Array.isArray(m.caps) && m.caps.includes('heartbeat_prompt');
  peer.heartbeat = Array.isArray(m.caps) && m.caps.includes('heartbeat');
  peer.p33 = Array.isArray(m.caps) && m.caps.includes('p33');
  peer.cardReceipt1 = peer.p33 && m.mode !== 'rescue' && m.caps.includes('card_receipt1');
  peer.cardAskReceipt1 = peer.p33 && m.mode !== 'rescue' && m.caps.includes('card_ask_receipt1');
  peer.cardSpecialReceipt1 = peer.cardReceipt1 && m.caps.includes('card_special_receipt1');
  peer.cardform1 = peer.p33 && m.caps.includes('cardform1');   // §29.4: takes `say.card`
  peer.wxbound = peer.p33 && Array.isArray(m.caps) && m.caps.includes('wxbound');
  peer.tgbound = peer.p33 && Array.isArray(m.caps) && (m.caps.includes('tgbound') || m.caps.includes('tgfwd'));
  peer.wxknown = peer.tgknown = false;   // P569: caps are a guess; only the channel's own status (wechat.js) says it is unbound
  peer.wxfwd = peer.p33 && Array.isArray(m.caps) && m.caps.includes('wxfwd');
  peer.tgfwd = peer.p33 && Array.isArray(m.caps) && m.caps.includes('tgfwd');   // P118 (B10): share → the owner's own Telegram
  peer.tgfile = peer.p33 && Array.isArray(m.caps) && m.caps.includes('tgfile'); // P183: a reply's file → the owner's Telegram
  peer.busyget = peer.p33 && Array.isArray(m.caps) && m.caps.includes('busyget'); // P160 (§22): one 「在办」 row's detail
  peer.contacts = peer.p33 && Array.isArray(m.caps) && m.caps.includes('contacts');   // P184 (§25): address book + 转发到邮箱
  peer.hfind = peer.p33 && Array.isArray(m.caps) && m.caps.includes('hfind');   // P188 (§28): the computer answers hist_find
  peer.systasks = peer.p33 && Array.isArray(m.caps) && m.caps.includes('systasks');   // P207 §2: the computer's own scheduled tasks (read-only)
  peer.asr = ['ready', 'not_installed', 'off', 'broken'].includes(m.asr) ? m.asr : (peer.p33 ? 'not_installed' : 'off');
  peer.hist = m.hist === 'on' ? 'on' : 'off';
  peer.pair1 = peer.p33 && Array.isArray(m.caps) && m.caps.includes('pair1');   // P153: add a remote from here (§3.3)
  peer.cards1 = peer.p33 && Array.isArray(m.caps) && m.caps.includes('cards1'); // P203 (§29.1): signed open-cards snapshot
  peer.upg1 = peer.p33 && Array.isArray(m.caps) && m.caps.includes('upg1');     // P203 (§29.2): upgrade impact + card
  peer.mq = peer.p33 && Array.isArray(m.caps) && m.caps.includes('mq5');        // P286 (§10.6): ≤ 5 quotes in one say
  peer.ss = peer.p33 && Array.isArray(m.caps) && m.caps.includes('ss1');        // P398 (§10.2): answers say_sync
  peer.queuedrop1 = peer.p33 && Array.isArray(m.caps) && m.caps.includes('queuedrop1');   // 0378: answers queue_drop (one queued page / all)
  peer.pend1 = peer.p33 && Array.isArray(m.caps) && m.caps.includes('pend1');   // §10.2c: keeps the 待审批 list
  peer.assist_term1 = peer.p33 && Array.isArray(m.caps) && m.caps.includes('assist_term1');
  peer.assist1 = peer.p33 && Array.isArray(m.caps) && m.caps.includes('assist1');   // 0.26.9 #468 (§B2): official remote assist (js/assist.js)
  Object.assign(peer, hostKind(m));                   // P287: what the offline line says if this computer goes away
  peer.rescue = m.mode === 'rescue';                  // P332 (§33): the rescue watchdog answers instead of Agent J
}

async function onApp(s, m) {
  if (s.mode === 'restore') {                         // F20 (§12): a passkey restore in progress
    if (m.t === 'pk_ok') { s.pkOk = true; return; }
    if (m.t === 'pk_fail') { s.pkFail = ['unknown', 'bad', 'expired', 'revoked'].includes(m.why) ? m.why : 'bad'; return; }
    if (m.t === 'removed') { s.pkFail = 'unknown'; return; }   // a host without §12: this key is simply not listed
    if (m.t !== 'ready' || s.phase !== 'pk-wait') throw new ProtocolError('unexpected ' + m.t);
    readCaps(m);
    const host = await H.onApproved(s.ctx);           // the same record a pairing stores; nothing else is wiped
    if (s !== sess) return;
    s.mode = 'resume'; s.ctx = host;
    return enterReady(s);
  }
  if (m.t === 'removed' && s.mode === 'resume') {     // §3: the host says why it will close this device (then closes)
    s.removed = m.why === 'replaced' ? 'replaced' : 'revoked';
    s.removedMoved = s.removed === 'replaced' && m.moved === true;   // 0.30.7: this phone's other copy took over
    return;
  }
  if (m.t === 'pair_wait') {                          // P153 (§3.3): a card is on the paired remotes; nothing to type here
    if (s.mode === 'pair' && s.phase === 'approval') H.onPairWait?.(m);
    return;
  }
  if (m.t === 'approved') {
    if (s.mode !== 'pair' || s.phase !== 'approval') throw new ProtocolError('unexpected approved');
    readCaps(m);
    const host = await H.onApproved(s.ctx);
    if (s !== sess) return;                           // saving took its time and the owner has moved on: not this one's ready
    s.mode = 'resume'; s.ctx = host;                  // drop the PSK; a later host restart resumes on this socket
    return enterReady(s);
  }
  if (m.t === 'ready') {
    if (s.mode !== 'resume' || s.phase !== 'ready-wait') throw new ProtocolError('unexpected ready');
    readCaps(m);
    return enterReady(s);
  }
  if (s.phase !== 'ready') {
    if (m.t === 'msg') throw new ProtocolError('msg before ready');
    return;
  }
  if (m.t === 'msg' && (typeof m.text !== 'string' || m.text.length > textMax())) throw new ProtocolError('bad msg');
  H.onLive?.();                                       // R-0103: a ready session heard its computer (any frame, the pong too)
  const took = says.heard(m);
  if (took) sendApp(took).catch(() => {});
  // A bug in the page's own rendering must cost a screen update, never the session (it is not the peer's fault).
  try {
    if (typeof m.r === 'string' && pending.has(m.r)) return pending.get(m.r)(m);
    return await H.onApp(m);
  } catch (e) { H.onUiError?.(e, m.t); }
}

function enterReady(s) {
  s.phase = 'ready';
  backoff = BACKOFF_FIRST; retries = 0; nextAt = null;
  lastDrop = null; heartbeatMisses = 0;
  refusals = 0; removalProbe = false;
  H.onReady();
  armHeartbeat();
  sendVisibility();
}

async function hostUp(s) {
  if (s.phase !== 'wait-host') return;                // duplicate "up"
  let dev;
  try { dev = await deviceKey(); } catch (e) {
    // N-W2: the device key could not be read just now (unknown — never a new key). A resume is tried again on the ladder;
    // nothing about the pairing changes. A pairing or a restore in progress ends as a protocol failure, as before.
    if (!isStorageError(e) || e.why === 'device-unusable' || s.mode !== 'resume') throw e;   // unusable: the page's own screen (onProtocolFail → 重置本机密钥)
    if (s !== sess) return;
    dropped('error');
    closeSession();
    H.onHostDown();
    scheduleReconnect();
    return;
  }
  let msg1;
  if (s.mode === 'pair') {
    const p = s.ctx;
    if (p.expires < Math.floor(Date.now() / 1000)) { closeSession(); return H.onPairFailed(); }
    s.hs = await new Handshake({ protocol: IKPSK2, initiator: true, prologue: pairPrologue(p.channel, p.pairingId), s: dev, rs: p.hostPub, psk: p.psk, e: await handshakeKeypair() }).init();
    const sk = await signKey();
    const info = sk ? { v: 1, name: H.deviceLabel(), sk: b64u(sk.pub) } : { v: 1, name: H.deviceLabel() };
    try { info.iid = await installId(p.channel); } catch { /* no storage: the host simply cannot match it */ }
    msg1 = frame(KIND.PAIR_INIT, p.pairingId, await s.hs.writeMessage(enc.encode(JSON.stringify(info))));
    H.setStatus('pairing', 'st.pairing');
  } else {
    s.hs = await new Handshake({ protocol: IK, initiator: true, prologue: resumePrologue(s.ctx.channel), s: dev, rs: s.ctx.hostPub, e: await handshakeKeypair() }).init();
    const sk = await signKey();                       // a device paired before L1 registers its approval key here (host keeps the first)
    const info = sk ? { v: 1, sk: b64u(sk.pub) } : { v: 1 };
    if (s.mode === 'restore') info.pk = 1;   // F20 / P122: inside the encrypted msg1 — the relay sees a plain RESUME
    msg1 = frame(KIND.RESUME_INIT, await s.hs.writeMessage(enc.encode(JSON.stringify(info))));
    if (s !== sess) return;                           // R-0103: a superseded session never paints over the current one
    H.setStatus('connecting', 'st.resuming');
  }
  if (s !== sess || s.ws.readyState !== WebSocket.OPEN) return;
  s.phase = 'hs';
  s.ws.send(msg1);
  s.pacer.mark();
}

function swapped(s) {
  dropped('host');
  clearTimeout(heartbeatTimer); heartbeatTimer = null; heartbeatRun++;
  resetCrypto(s);
  s.phase = 'wait-host';
  H.onHostDown();
  H.setStatus('connecting', 'st.resuming');
}
function renewed(s) {
  dropped('host');
  closeSession();
  H.onHostDown();
  backoff = BACKOFF_FIRST;                            // the first rung (250 ms): the computer is back, only our socket is stale
  scheduleReconnect();
}
function hostDown(s) {
  if (s.mode === 'restore' && s.phase !== 'wait-host') { closeSession(); return H.onRestoreFailed?.('bad'); }
  if (s.mode === 'pair' && s.phase !== 'wait-host') {  // host restarted mid-pairing: the pairing is gone
    closeSession();
    return H.onPairFailed();
  }
  dropped('host');
  resetCrypto(s);                                     // the host lost all session state; redo RESUME on its next "up"
  s.phase = 'wait-host';
  H.onHostDown();
  H.setStatus('waiting-host', 'st.hostDown');
}

function onClose(s, ev) {
  if (s !== sess) return;                             // superseded or closed by us
  sess = null; endGen(s);
  dropped('close', ev && ev.code);
  if (s.mode === 'restore') return H.onRestoreFailed?.(s.pkFail || 'bad');   // F20: never "removed", never a retry loop
  if (s.mode === 'pair' && retryPair(s, ev)) return;
  if (s.mode === 'pair') return H.onPairFailed();     // a pairing that ended (refused, timed out, …) never means "removed"
  if (s.removed) {
    refusals = 0;
    // A replaced browser must yield to the other one rather than taking it back.
    if (s.removed === 'replaced' || removalProbe) {
      removalProbe = false;
      return H.onRevoked(s.removed, s.removedMoved === true);
    }
    removalProbe = true; // one silent confirmation using the existing record/key
  }
  if (s.foreground && globalThis.document?.visibilityState !== 'hidden' &&
      (ev.code === 4010 || ((s.phase === 'hs' || s.phase === 'ready-wait') && ev.code !== 1006))) ++refusals;
  H.onHostDown();
  scheduleReconnect();
}

// coldstart-1222: a pairing whose socket was lost (reset, relay restarting) BEFORE its first frame went out has used nothing:
// the one-time link is still whole, so the same link goes on a new socket, a few times. Once PAIR_INIT is out the computer has
// spent the link, and a close code of the relay's own (4xxx) is an answer: both end the pairing as before.
const PAIR_RETRIES = 6, SOCKET_LOST = [1001, 1005, 1006, 1011, 1012, 1013];
let pairTimer = null;
function retryPair(s, ev) {
  const n = s.pairTry;
  if (s.phase !== 'wait-host' || !SOCKET_LOST.includes(ev?.code) || n >= PAIR_RETRIES || s.ctx.expires < Math.floor(Date.now() / 1000)) return false;
  H.setStatus('connecting', 'st.connecting');
  pairTimer = setTimeout(() => { pairTimer = null; openSession('pair', s.ctx).pairTry = n + 1; }, Math.min(BACKOFF_FIRST * 2 ** n, BACKOFF_MAX));
  return true;
}

function protocolFail(s, e) {
  if (s !== sess) return;
  // coldstart-1222: the socket went away while an answer was being worked on: a lost connection, handled as one (a resume
  // reconnects) instead of the 「无法校验」 error page. Now, not at its close event: a closing handshake can take its time.
  if (e instanceof SocketGone) { stopProbes(s); return onClose(s, { code: 1006 }); }
  dropped('error');
  const wasPair = s.mode === 'pair', phase = s.phase;
  closeSession();
  if (s.mode === 'restore') return H.onRestoreFailed?.('bad');
  H.onProtocolFail(wasPair, e, phase);
}

function armStall(s) {
  setTimeout(() => {
    if (s !== sess || s.phase === 'ready') return;
    if (s.phase === 'wait-host' && s.ws.readyState === WebSocket.OPEN) return armStall(s);   // the relay says the computer is down
    lastDrop = lastDrop ? { ...lastDrop, why: 'stall' } : { why: 'stall', code: null, at: Date.now() };   // keeps the first close code
    closeSession();
    H.onHostDown();
    scheduleReconnect();
  }, RESUME_STALL_MS);
}

export function scheduleReconnect() {
  clearTimeout(reconnectTimer);
  // P193 (B12): after the near-immediate first try, each wait is jittered into [½, 1] × the ladder step, so a relay
  // deploy that drops every phone at once does not bring them all back in the same instant. Never above the cap
  // (P0391: BACKOFF_MAX in front, BACKOFF_MAX_HIDDEN in the background).
  const step = Math.min(backoff, foreground() ? BACKOFF_MAX : BACKOFF_MAX_HIDDEN);
  const wait = backoff === BACKOFF_FIRST ? backoff : Math.round(step * (0.5 + Math.random() / 2));
  backoff = Math.min(backoff * 2, BACKOFF_MAX_HIDDEN);
  retries++; nextAt = Date.now() + wait;
  H.setStatus('connecting', 'st.retryIn', { n: Math.max(1, Math.round(wait / 1000)) });
  reconnectTimer = setTimeout(() => { reconnectTimer = null; nextAt = null; runResume(); }, wait);
}
// R-0051 W1: H.resume() reads IndexedDB before it opens a socket. A rejected read (iOS back from the background: "connection to
// IndexedDB server lost") used to end the ladder — no socket, no timer, the page stuck on 「N 秒后重试」. A failed resume that
// left no session and no pending timer schedules the next rung instead.
function runResume() {
  let p;
  try { p = H.resume(); } catch (e) { p = Promise.reject(e); }
  Promise.resolve(p).catch(() => { quietUntil = 0; if (!sess && !reconnectTimer) scheduleReconnect(); });
}
// 0311: back in front, a resume handshake that lived through a hide (iOS froze it past the host's timeout), or an open socket with
// no relay echo to judge it, is replaced at once. CONNECTING stays the connect watchdog's, an echoing wait-host socket the probe's.
function silentResume(s) {
  return s && s === sess && s.mode === 'resume' && s.phase !== 'ready' && !reconnectTimer && (Date.now() - s.heardAt >= SILENT_MS ||
    (!s.foreground && foreground() && s.ws.readyState === WS_OPEN && (s.phase !== 'wait-host' || !s.echo)));
}
function armHeartbeat(ms = HEARTBEAT_MS) {
  clearTimeout(heartbeatTimer);
  heartbeatTimer = peer.heartbeat && isReady() ? setTimeout(checkConnection, ms) : null;
}
/** Detect an open socket whose peer stopped answering; no message is declared received by this probe.
 *  Foreground probes share the load grace. A miss is retried after HEARTBEAT_RETRY_MS; any frame resets the count. */
export async function checkConnection(fast = false, why = 'hb') {
  const s = sess, g = gen(), run = ++heartbeatRun;
  if (!s || !g || !peer.heartbeat || document.visibilityState !== 'visible') return;
  const askedAt = performance.now();
  const answer = await ask1({t: 'ping'}, 'pong', HEARTBEAT_TIMEOUT_MS);
  if (sess !== s || gen() !== g || run !== heartbeatRun || document.visibilityState !== 'visible') return;
  if (answer.t === 'pong') { heartbeatMisses = 0; armHeartbeat(); return; }
  const heard = answer.t === 'timeout' && s.rxAt > askedAt && s.ws.readyState === WebSocket.OPEN;
  if (heard) { heartbeatMisses = 0; armHeartbeat(HEARTBEAT_RETRY_MS); return; }   // busy, not dead
  if (answer.t === 'timeout' && ++heartbeatMisses < HEARTBEAT_MISSES && s.ws.readyState === WebSocket.OPEN) {
    armHeartbeat(HEARTBEAT_RETRY_MS);
    return;
  }
  heartbeatMisses = 0;
  dropped(fast ? why : 'hb');
  closeSession();
  H.onHostDown();
  scheduleReconnect();
}
export function reconnectNow(why = 'visibility') {
  const s = sess;
  if (s && foreground()) {
    probe(s);                                           // P0391: back in front / online / pageshow → ask the relay at once
    if (s.mode === 'resume' && s.ws.readyState === WS_CONNECTING) armConnect(s, s.connectMs - (performance.now() - s.openedAt));
  }
  if (isReady()) checkConnection(true, why);
  else if (silentResume(sess)) {
    lastDrop = lastDrop ? { ...lastDrop, why: 'stall' } : { why: 'stall', code: null, at: Date.now() };   // keeps the first close code
    closeSession();
    backoff = BACKOFF_FIRST;
    quietUntil = Date.now() + 5000;                    // only the openSession this resume makes
    runResume();
    return;
  }
  if (reconnectTimer) { clearTimeout(reconnectTimer); reconnectTimer = null; nextAt = null; backoff = BACKOFF_FIRST; runResume(); }
}

/** Send one app message on the ready session; resolves when it is on the socket. `g` pins a generation (gen()): when the
 *  session was reset or replaced since, the send is refused — it is never re-sent on its own (the caller re-offers it).
 *  `observe` can sample a transient event after pacing, before the send consumes its encryption nonce. */
export function sendApp(obj, g = gen(), w = null, observe = null) {
  const s = sess;
  if (!s || !g || s.gen !== g || s.phase !== 'ready') return Promise.reject(new StaleSend('no session'));
  if (w && !w.live) return Promise.reject(new StaleSend('writer closed'));
  if (obj.t !== 'say') return sendOn(s, g, obj, jsonMax(), w, observe);
  says.start(obj.sid);
  const p = sendOn(s, g, obj, jsonMax(), w, observe);
  p.then(() => says.mark(obj.sid, 'sent'), () => {});
  return p;
}
function sendOn(s, g, obj, max, w = null, observe = null) {
  const alive = () => g.live && s.gen === g && sess === s && (!w || w.live);
  const p = g.chain.then(async () => {
    if (!alive()) throw new StaleSend('session reset');
    const pt = padJson(obj, max);
    for (let w = s.pacer.wait(); w > 0; w = s.pacer.wait()) {
      await new Promise((r) => setTimeout(r, w));
      if (!alive()) throw new StaleSend('session reset');
    }
    if (observe && !observe()) throw new StaleSend('observation ended');
    const ct = await g.send.encrypt(EMPTY, pt);     // g.send: this generation's CipherState, never a later one
    if (!alive()) throw new StaleSend('session reset');
    if (s.ws.readyState !== WebSocket.OPEN) throw new SocketGone('socket closed');
    s.ws.send(frame(KIND.DATA, ct));
    s.pacer.mark();
    if (s.phase === 'ready') watchSend(s, performance.now());
  });
  g.chain = p.catch(() => {});
  return p;
}

// ---------------------------------------------------------------- relay liveness echo (0.30.91, P0391)
// A socket whose path died without a close event (weak signal, NAT rebinding) stays OPEN; the host heartbeat above needs
// ≈ 96 s to call it. The relay answers the exact text frame {"t":"rping"} with {"t":"rpong"} at the edge — never forwarded
// to the host, so a busy host does not delay it. While the page is in front every OPEN socket is probed every
// PROBE_EVERY_MS; a probe fails only if NOTHING was heard on that socket since it was sent and its timer was not late
// (P452: a frozen or starved page is not a lost socket); PROBE_FAILS failures in a row → `link`, reconnect at once.
// A relay that never answered (s.echo false) gets no verdict at all: the probe is then a harmless ignored text frame.
const RPING = '{"t":"rping"}';
export const PROBE_EVERY_MS = 10000, PROBE_FIRST_MS = 3000, PROBE_MIN_MS = 2000, PROBE_MAX_MS = 6000, PROBE_LATE_MS = 1000, PROBE_FAILS = 2;
const WS_CONNECTING = 0, WS_OPEN = 1;               // numeric: test stand-ins define only WebSocket.OPEN
const foreground = () => globalThis.document?.visibilityState !== 'hidden';
/** clamp(srtt + 4·rttvar + 1 s, 2 s, 6 s); 3 s before the first sample. */
export function probeTimeout(s) {
  if (s.srtt == null) return PROBE_FIRST_MS;
  return Math.min(PROBE_MAX_MS, Math.max(PROBE_MIN_MS, Math.round(s.srtt + 4 * s.rttvar + 1000)));
}
/** RFC 6298 smoothing: α = 1/8, β = 1/4; the first sample sets srtt = r, rttvar = r / 2. */
export function rttSample(s, r) {
  if (s.srtt == null) { s.srtt = r; s.rttvar = r / 2; return; }
  s.rttvar = 0.75 * s.rttvar + 0.25 * Math.abs(s.srtt - r);
  s.srtt = 0.875 * s.srtt + 0.125 * r;
}
function isRpong(data) {
  if (typeof data !== 'string' || data.length > 64) return false;
  try { const m = JSON.parse(data); return !!m && m.t === 'rpong'; } catch { return false; }
}
function onRpong(s) {
  if (s !== sess) return;
  s.echo = true;
  const at = s.pings.shift();                         // rpongs come back in rping order: this one answers the oldest
  if (at !== undefined) { rttSample(s, performance.now() - at); linkSrtt = s.srtt; }
}
function sendPing(s) {
  if (s !== sess || s.ws.readyState !== WS_OPEN) return false;
  try { s.ws.send(RPING); } catch { return false; }
  s.pacer.mark();                                     // an old relay counts it against this socket's frame budget
  s.pings.push(performance.now());
  if (s.pings.length > 16) s.pings.shift();
  return true;
}
function stopProbes(s) {
  if (!s) return;
  clearTimeout(s.tick); clearTimeout(s.watch); if (s.probe) clearTimeout(s.probe.timer);
  s.tick = s.watch = s.probe = null; s.probeFails = 0;
}
function armTick(s, ms = PROBE_EVERY_MS) {
  clearTimeout(s.tick);
  s.tick = s === sess && foreground() ? setTimeout(() => { s.tick = null; if (s.probe) armTick(s); else probe(s); }, ms) : null;
}
/** One probe in flight per socket; only in front; a busy pacer defers it instead of over-running the relay's budget. */
function probe(s) {
  if (!s || s !== sess || s.probe || s.ws.readyState !== WS_OPEN || !foreground()) return;
  const busy = s.pacer.wait();
  if (busy > 0) { armTick(s, busy); return; }
  clearTimeout(s.watch); s.watch = null;
  const ms = probeTimeout(s), at = performance.now();
  if (!sendPing(s)) return;
  s.probeAt = at;
  s.probe = { sentAt: at, due: at + ms, timer: setTimeout(() => probeDue(s), ms) };
  armTick(s);
}
function probeDue(s) {
  const p = s.probe;
  if (!p || s !== sess) return;
  s.probe = null;
  if (s.linkAt > p.sentAt) { s.probeFails = 0; return; }   // heard anything = alive (P452)
  if (!foreground() || s.ws.readyState !== WS_OPEN) return;
  if (performance.now() - p.due > PROBE_LATE_MS) { probe(s); return; }   // frozen / starved: not evidence, ask afresh
  if (!s.echo || s.mode !== 'resume') return;        // an old relay, or a pairing in progress: never a verdict
  if (++s.probeFails < PROBE_FAILS) { probe(s); return; }
  dropped('link');
  closeSession();
  H.onHostDown();
  backoff = BACKOFF_FIRST;                            // the first rung (250 ms): the path is dead, not the computer
  scheduleReconnect();
}
/** An app frame went out on a ready session: its rping rides right behind it, so "nothing heard within one probe timeout
 *  of the send" is already the first probe's verdict (a message typed into a dead socket is noticed in 2 timeouts, not 3).
 *  At most one such probe per probe timeout; a busier sender only arms a check that probes if the link stays silent. */
function watchSend(s, at) {
  if (s.watch || s.probe || !s.echo || !foreground()) return;
  const ms = probeTimeout(s);
  if (at - s.probeAt >= ms) { probe(s); return; }
  s.watch = setTimeout(() => { s.watch = null; if (s === sess && s.linkAt <= at) probe(s); }, ms);
}
function armConnect(s, ms) {
  clearTimeout(s.connectTimer);
  if (s.connectMs === undefined) s.connectMs = ms;
  s.connectTimer = setTimeout(() => {
    s.connectTimer = null;
    if (s !== sess || s.ws.readyState !== WS_CONNECTING || !foreground()) return;   // hidden: re-armed on the way back
    if (stallSpent >= CONNECT_STALL_GROW_MS) stallsOver++;
    stallSpent += s.connectMs;
    dropped('stall');
    closeSession();
    H.onHostDown();
    backoff = BACKOFF_FIRST;                            // the 4 s hang was the wait: the next socket goes at the first rung
    scheduleReconnect();
  }, Math.max(0, ms));
}

// ---------------------------------------------------------------- requests with an id (r) echoed on every answer
const pending = new Map();
/** P561 (追加 6, #335): the next ready generation within `ms` (the current one at once), else null. A passkey sheet can send the
 *  page to the background and the system drops its socket (华为 Pad 10-28 00:02: dev_gone twice, the approval never left). */
export async function whenReady(ms = 25000) {
  const until = Date.now() + ms;
  for (let g = gen(); ; g = gen()) {
    if (g) return g;
    if (Date.now() >= until) return null;
    await new Promise((r) => setTimeout(r, 250));
  }
}
export function randHex(bytes) { return Array.from(crypto.getRandomValues(new Uint8Array(bytes)), (b) => b.toString(16).padStart(2, '0')).join(''); }
/** obj + a fresh r → every answer carrying that r goes to onMsg until done(r). → r, or null when not ready. */
export function request(obj, onMsg, g = gen(), onSent = null) {   // P566: onSent = the frame went out on the socket
  if (!isReady() || !g) return null;
  const r = randHex(8);
  const answer = (m) => onMsg(m); answer.generation = g;
  pending.set(r, answer);
  sendApp({ ...obj, r }, g).then(() => onSent?.(), () => {
    const answer = pending.get(r);
    if (answer) { pending.delete(r); answer({t: 'offline'}); }
  });
  return r;
}
export function done(r) { pending.delete(r); }
/** One request → the first answer of type `want` (or {t:'timeout'} / {t:'offline'}). */
export function ask1(obj, want, ms = 20000, onUpdate = null) {
  return new Promise((resolve) => {
    const r = request(obj, (m) => { if (m.t === want || m.t === 'offline') { pending.delete(r); resolve(m); } else { onUpdate?.(m); } });
    if (!r) { resolve({ t: 'offline' }); return; }
    setTimeout(() => { if (pending.delete(r)) resolve({ t: 'timeout' }); }, ms);
  });
}
export const pendingCount = () => pending.size;

// Each report pins the current Noise generation; queued reports retain observation order.
function sendVisibility() {
  const g = gen();
  if (g) sendApp({t: 'vis', fg: document.visibilityState === 'visible'}, g).catch(() => {});
}
function syncVisiblePage() {
  if (globalThis.document?.visibilityState === 'visible') sendVisibility();
}
globalThis.addEventListener?.('pageshow', syncVisiblePage);
globalThis.addEventListener?.('pageshow', () => { if (sess && foreground()) probe(sess); });   // P0391 (bfcache restore)
globalThis.addEventListener?.('focus', syncVisiblePage);
globalThis.document?.addEventListener?.('resume', syncVisiblePage);

// iOS freezes background timers; a foreground probe starts a fresh deadline instead of expiring an old one.
globalThis.document?.addEventListener?.('visibilitychange', () => {
  sendVisibility();
  clearTimeout(heartbeatTimer); heartbeatTimer = null; heartbeatRun++;
  if (document.visibilityState === 'hidden' && sess) { sess.foreground = false; stopProbes(sess); }
  if (document.visibilityState === 'visible') { refusals = 0; reconnectNow(); }
});
// P133: the network coming back retries at once; going away is the reason the next resume reports.
globalThis.addEventListener?.('online', () => reconnectNow('offline'));
globalThis.addEventListener?.('offline', () => dropped('offline'));
