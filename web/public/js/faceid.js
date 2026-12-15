// F20 (0.15.2, PROTOCOL §12): a passkey (Face ID / Touch ID / the phone's screen lock) proves "the same already-approved
// phone" — a Home Screen app, a private tab or a browser that cleared its data reconnects without a second pairing. It
// never widens anything: the computer only lets the record that holds this passkey take the new key.
// Pure helpers + the two WebAuthn ceremonies; app.js / session.js do the wiring. Shared with F17 later (a passkey before
// 「同意」 on sudo / secret cards): register(), assert() and the codecs carry no Agent-J screen logic.
//
// User handle (≤ 64 bytes, stored in the passkey itself, so a context with NO stored data learns which computer to reach):
//   0x01 ‖ relay index u8 ‖ channel id raw (16) ‖ host X25519 public key (32)   = 50 bytes   (v1, ≤ 0.25.16 passkeys + the P122 ticket)
//   0x02 ‖ the same 49 bytes ‖ this remote's tag (8)                            = 58 bytes   (v2, P564: every new passkey)
// P564 (董事长 10-28 10:5x): a synced passkey manager (iCloud Keychain Mac ↔ iPhone, Google Password Manager Oppo ↔ Pad)
// keeps ONE passkey per rpId + user handle, so a v1 handle (one per host) made on one remote overwrote another remote's key.
// The tag (first 8 bytes of this browser's install id for the channel) makes the handle one per remote; the host checks only
// bytes 2..50 (its channel + key), so both versions restore.
// Relay index: 0 = relay.agentj.app, 1 = alpha-relay.agentjarvis.net (both wss, no port), 2 = a loopback test relay (only on
// a 127.0.0.1 / localhost page, whose URL then comes from the page's `?relay=` — tests only; never on a real origin).
import { sha256, concat } from '../proto/noise.js';
import { b64u, unb64u } from '../proto/wire.js';
import { osOf } from './phone-env.js';

// (built from host names: the shipped files carry no literal URLs except agentj.app page links — static.test.mjs)
export const RELAYS = ['relay.agentj.app', 'alpha-relay.agentjarvis.net'].map((h) => 'wss:' + '//' + h);
export const LOOPBACK = 2;
export const HANDLE_V = 1;
export const HANDLE_V2 = 2;
export const TAG_LEN = 8;
export const RESTORE_LABEL = 'agentjarvis/passkey/restore/v1\n';
const LOOP_HOSTS = ['127.0.0.1', 'localhost'];
const isLoop = (hostname) => LOOP_HOSTS.includes(hostname);

/** WebAuthn with a user-verifying platform authenticator (Face ID, Touch ID, Android screen lock)? Never throws. */
export async function supported() {
  try {
    const P = globalThis.PublicKeyCredential;
    if (!P || !navigator.credentials?.create || !navigator.credentials?.get) return false;
    return await P.isUserVerifyingPlatformAuthenticatorAvailable();
  } catch { return false; }
}

/** P561 追加 11/12 (董事长 10-28 00:57, Mac M1 Safari): may 「在本机设置」 start here? The host's other-remote approval costs
 *  the owner a tap on another device, so a browser that cannot make a key at all is told at once — but only then. Safari on a
 *  Mac / iPhone saves the key in iCloud Keychain and its isUserVerifyingPlatformAuthenticatorAvailable() answered false on a
 *  Mac with working Touch ID (host.log: it had answered true 30 s earlier — pk_peer_req is only sent after it), so on Apple
 *  systems the WebAuthn API itself is enough and create() decides; elsewhere the platform check stays.
 *  → 'yes' | 'no' (no WebAuthn create() in this browser / not a secure page) | 'noPlatform' (WebAuthn, no platform unlock). */
export async function setupSupport(os = platOf()) {
  try {
    const P = globalThis.PublicKeyCredential;
    if (!P || !navigator.credentials?.create || !navigator.credentials?.get || globalThis.isSecureContext === false) return 'no';
  } catch { return 'no'; }
  if (await supported()) return 'yes';
  return os === 'mac' || os === 'ios' ? 'yes' : 'noPlatform';
}
// P561 追加 11: why the last create() of this browser failed (an error NAME only, never the message) — the setup sheet
// says it, and support can ask for it (localStorage, this origin only).
const REG_ERR = 'aj.pk.regErr';
/** → {name, at} of the last failed registration here, or null. */
export function lastRegError() {
  try { const v = JSON.parse(globalThis.localStorage?.getItem(REG_ERR) || 'null'); return v && typeof v.name === 'string' ? v : null; } catch { return null; }
}
function noteRegError(e) {
  const name = e && typeof e.name === 'string' && /^[A-Za-z]{1,40}$/.test(e.name) ? e.name : 'Error';
  try { globalThis.localStorage?.setItem(REG_ERR, JSON.stringify({ name, at: Date.now() })); } catch { /* private mode */ }
  return name;
}

/** The relay URL → its index in the handle, or -1 (a relay we cannot name: no passkey is offered then). */
export function relayIndex(url, hostname = location.hostname) {
  const i = RELAYS.indexOf(String(url).replace(/\/+$/, ''));
  if (i >= 0) return i;
  try {
    const u = new URL(url);
    if (isLoop(hostname) && u.protocol === 'ws:' && isLoop(u.hostname)) return LOOPBACK;
  } catch { /* not a URL */ }
  return -1;
}

/** v1 (50 B) without `tag`; v2 (58 B) with this remote's 8-byte tag (P564). */
export function encodeHandle({ relayIndex: ri, channel, hostPub, tag = null }) {
  const ch = unb64u(channel);
  const hk = hostPub instanceof Uint8Array ? hostPub : new Uint8Array(hostPub);
  if (!(ri >= 0 && ri <= 255) || ch.length !== 16 || hk.length !== 32) throw new Error('bad handle parts');
  if (tag === null) return concat(Uint8Array.of(HANDLE_V, ri), ch, hk);
  if (!(tag instanceof Uint8Array) || tag.length !== TAG_LEN) throw new Error('bad handle parts');
  return concat(Uint8Array.of(HANDLE_V2, ri), ch, hk, tag);
}

/** The handle from a passkey → {relay, channel, hostPub}. Refuses another version, an unknown relay index, and index 2
 *  on a non-loopback page. testRelay = the loopback relay URL a test page was given (`?relay=`). */
export function decodeHandle(bytes, { hostname = location.hostname, testRelay = null } = {}) {
  const b = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes || []);
  if (!(b.length === 50 && b[0] === HANDLE_V) && !(b.length === 50 + TAG_LEN && b[0] === HANDLE_V2)) throw new Error('bad handle');
  let relay = RELAYS[b[1]];
  if (b[1] === LOOPBACK) {
    if (!isLoop(hostname) || !testRelay) throw new Error('bad relay');
    const u = new URL(testRelay);
    if (u.protocol !== 'ws:' || !isLoop(u.hostname)) throw new Error('bad relay');
    relay = testRelay.replace(/\/+$/, '');
  }
  if (!relay) throw new Error('bad relay');
  return { relay, channel: b64u(b.slice(2, 18)), hostPub: b.slice(18, 50) };
}

/** SHA-256(label ‖ new device X25519 pub ‖ its Ed25519 approval pub ‖ ts u64 BE (ms) ‖ nonce(16)) — the host recomputes it
 *  from the session's own key, so the assertion is useless with any other key. */
export async function restoreChallenge(x25519Pub, ed25519Pub, ts, nonce) {
  if (x25519Pub.length !== 32 || ed25519Pub.length !== 32 || nonce.length !== 16) throw new Error('bad challenge parts');
  const t = new Uint8Array(8);
  new DataView(t.buffer).setBigUint64(0, BigInt(ts));
  return sha256(concat(new TextEncoder().encode(RESTORE_LABEL), x25519Pub, ed25519Pub, t, nonce));
}

/** Make everything get() needs BEFORE the tap (iOS wants the system sheet to follow the tap with no slow work between). */
export async function prepareRestore(x25519Pub, ed25519Pub, now = Date.now()) {
  const nonce = crypto.getRandomValues(new Uint8Array(16));
  return { ts: now, nonce, challenge: await restoreChallenge(x25519Pub, ed25519Pub, now, nonce) };
}

const buf = (x) => new Uint8Array(x);

/** Create the passkey for this phone ↔ computer (call straight from a tap). → the pk_reg message. Throws on refusal.
 *  P547: `peer` = another remote of the owner approved this setup (pk_offer.peer): the record's old key is NOT verified —
 *  it may be lost (#317) or borrowed (#300) — so approve() never runs and create() starts in the same tick as the tap
 *  (no browser cross-device QR sheet, no await before the system Face ID sheet). */
export function register(offerNonce, opts) {
  // P561 追加 11: the same call (create() still starts in this tick), plus the failure's name kept for the sheet / support
  return makeKey(offerNonce, opts).catch((e) => { noteRegError(e); throw e; });
}
async function makeKey(offerNonce, { relayIndex: ri, channel, hostPub, tag = null, name = 'Agent J', rpName = 'Agent J', displaySuffix = ' · Agent J 主机', replace = null, peer = false }) {
  // P564: one user handle per remote (a synced manager keeps one passkey per handle). The tag is stable for this browser, so
  // the same remote still replaces its own left-behind key (#323 ③); every caller passes it (regOpts / offerPasskey).
  // A resident credential for the same user handle can be replaced by create(). Verify the old one first (not after a peer approval).
  const replace_fa = replace && !peer ? await approve(await sha256(new TextEncoder().encode(
    ['agentj/passkey/replace-offer/v1', b64u(offerNonce), replace, location.hostname].join('\n'))), replace) : null;
  const cred = await navigator.credentials.create({ publicKey: {
    rp: { id: location.hostname, name: rpName },
    user: { id: encodeHandle({ relayIndex: ri, channel, hostPub, tag }), name, displayName: name + displaySuffix },
    challenge: offerNonce,
    pubKeyCredParams: [{ type: 'public-key', alg: -7 }, { type: 'public-key', alg: -8 }, { type: 'public-key', alg: -257 }],
    authenticatorSelection: { residentKey: 'required', requireResidentKey: true, userVerification: 'required', authenticatorAttachment: 'platform' },
    attestation: 'none', timeout: 60000, excludeCredentials: [],
  } });
  const r = cred.response;
  const spki = typeof r.getPublicKey === 'function' ? r.getPublicKey() : null;
  const alg = typeof r.getPublicKeyAlgorithm === 'function' ? r.getPublicKeyAlgorithm() : null;
  if (!spki || ![-7, -8, -257].includes(alg)) throw new Error('no public key');
  const result = { t: 'pk_reg', id: b64u(buf(cred.rawId)), alg, spki: b64u(buf(spki)), cd: b64u(buf(r.clientDataJSON)), att: b64u(buf(r.attestationObject)) };
  keepTransports(result.id, typeof r.getTransports === 'function' ? r.getTransports() : null);   // P561: get() asks where create() said it put it
  if (replace_fa) result.replace_fa = replace_fa;
  // P539 (#300): where the passkey lives and which system made it, so the computer can tell this remote "own passkey" from
  // "borrowed over a phone scan". `att` is already the attestation object in pk_reg, so the attachment travels as `aa`.
  const a = attachmentOf(cred);
  if (a) result.aa = a;
  result.plat = platOf();
  return result;
}
/** cred.authenticatorAttachment: 'platform' | 'cross-platform', or null when the browser does not say. */
export const attachmentOf = (cred) => (cred && ['platform', 'cross-platform'].includes(cred.authenticatorAttachment) ? cred.authenticatorAttachment : null);
const PLATS = ['ios', 'android', 'mac', 'windows', 'linux', 'other'];
let platFn = () => osOf(String(globalThis.navigator?.userAgent || ''), globalThis.navigator?.maxTouchPoints || 0);
/** Tests: another system. */
export function setPlatform(fn) { platFn = fn; }
const platOf = () => { try { const p = platFn(); return PLATS.includes(p) ? p : 'other'; } catch { return 'other'; } };

/** Ask for a passkey of this site (call straight from a tap). → {id, cd, ad, sig, uh (bytes)}. allow = credential ids
 *  (b64url) this page knows are its own (P545: a seat's page asks only for that seat's passkey — no list to pick from);
 *  [] = any (discoverable). */
export async function assert(challenge, allow = []) {
  const cred = await navigator.credentials.get({ publicKey: {
    challenge, rpId: location.hostname, userVerification: 'required', timeout: 60000,
    allowCredentials: allow.map((id) => ({ type: 'public-key', id: unb64u(id), transports: TRANSPORTS.unknown })),
  } });
  const r = cred.response;
  if (!r.userHandle) throw new Error('no user handle');
  const out = { id: b64u(buf(cred.rawId)), cd: b64u(buf(r.clientDataJSON)), ad: b64u(buf(r.authenticatorData)),
    sig: b64u(buf(r.signature)), uh: buf(r.userHandle) };
  const a = attachmentOf(cred);   // P539: pk_restore `att` (a phone scan = 'cross-platform' = a borrowed passkey)
  if (a) out.att = a;
  return out;
}

/** The phone holds a passkey the computer no longer knows (revoked / never saved there): let the system drop it. */
export function forgetDead(credId) {
  try { globalThis.PublicKeyCredential?.signalUnknownCredential?.({ rpId: location.hostname, credentialId: credId })?.catch?.(() => {}); } catch { /* optional API */ }
}

// ---------------------------------------------------------------- F17 收尾 (P59, ADR-A163, PROTOCOL §16.1): Face ID before 「同意」
export const ELEVATE_LABEL = 'agentjarvis/passkey/elevate/v1';
/** SHA-256(UTF-8(label \n channel \n device \n card id \n kind \n "approve" \n card nonce \n shown digest)) — same as
 *  host/agentj/passkey.py elevate_challenge. Computed when the card arrives (no timestamp), so the tap goes straight to get(). */
export async function elevateChallenge(channel, device, id, kind, nonce, digest) {
  const parts = [ELEVATE_LABEL, channel, device, id, kind, 'approve', nonce, digest];
  if (!parts.every((x) => typeof x === 'string' && x && !x.includes('\n'))) throw new Error('bad challenge parts');
  return sha256(new TextEncoder().encode(parts.join('\n')));
}

// P555 追加 d (董事长 10-27 13:16, Mac M1 Chrome): a key the Agent J host knows lives on THIS remote was asked for with a bare
// allowCredentials entry, so Chrome on macOS, not matching it among the authenticators it looked at, went straight to its
// cross-device sheet (scan with a phone / insert a security key) — never Touch ID. Every get() for this remote's own key
// now says where to look: its own key → transports ['internal'] + hints ['client-device'] (the platform authenticator,
// never the QR); a borrowed one (#300, made over a phone scan) → ['hybrid']; not placed → both. pk_state sets it.
export const TRANSPORTS = { local: ['internal'], borrowed: ['hybrid'], unknown: ['internal', 'hybrid'] };
let own = 'unknown';
/** app.js on pk_state: this remote's own key state (local | borrowed | unknown; anything else = unknown). */
export function setOwnState(s) { own = Object.hasOwn(TRANSPORTS, s) ? s : 'unknown'; }
/** The get() fields for one credential id of this remote by its state (pure when st / plain are given). P559 (董事长 10-27
 *  17:05, 华为 Pad 「已设好」 yet the fingerprint / face never passed): `plain` = the request with no transports filter and no
 *  hints (an empty list = any way the device keeps it), the form a phone / tablet authenticator that keeps keys its own way
 *  (HarmonyOS, a tablet in desktop mode) answers. */
export function wantOf(credId, st = own, plain = isPlain(credId), ids = [credId]) {
  const k = Object.hasOwn(TRANSPORTS, st) ? st : 'unknown';
  // a borrowed key lives on the other phone: always the phone route, the plain form is only for this device's own key
  if (plain && k !== 'borrowed') return { allowCredentials: ids.map((id) => ({ type: 'public-key', id: unb64u(id), transports: [] })) };
  if (k === 'borrowed') return { allowCredentials: ids.map((id) => ({ type: 'public-key', id: unb64u(id), transports: TRANSPORTS.borrowed })), hints: ['hybrid'] };
  // P561 (追加 3/8, 华为 Pad 10-28 00:28: the SAME key passed in the plain form and then, once the mark was cleared, the P555
  // form — ['internal'] + hints ['client-device'] — got 「在此设备上未发现 m.agentj.app 的任何通行密钥」; Google Password Manager
  // keeps it, on Android and on desktop Chrome): this device's own key is asked for with the transports its create() reported
  // on this browser, as reported, and no hints; nothing kept (a key made before this version) → no filter at all
  return { allowCredentials: ids.map((id) => ({ type: 'public-key', id: unb64u(id), transports: transportsOf(id) || [] })) };
}
// P559: per key, which request form this device last answered. A failed tap switches the form for the next tap (the card's
// 「再试一次」 — no second system sheet without a tap, iOS); a success keeps the form.
// P561 (董事长 10-27 22:47, Mac M1 Chrome): 「已设好」 only said the Agent J host has a key on record — the browser said
// 「No passkeys available」 and Settings kept saying 「已设好」. Now the first refusal of this device's own key (NotAllowedError:
// the browser does not tell "cancelled" from "no such key here") marks it 「钥匙找不到了」 at once, until a tap passes here or
// this device saves a new key (clearFailed). An interruption (AbortError) says nothing about the key and marks nothing.
// P561 追加 3/4 (董事长 10-28 00:1x: reset twice, 「设置成功」 shown, the row still said 「重新设置」 after a reload; the card still
// failed): (1) 0.25.15 never cleared the mark when a new key was saved; (2) a card that arrived before the reset carries the
// OLD credential id (the Agent J host does not re-send it), so 「再试一次」 asked the browser for the replaced key — 「No
// passkeys」 again — and marked the row again. Now OWN = the newest key this browser saved (pk_reg_res ok): every own-key
// get() asks for it first, and the mark counts only for that key. The 0.25.15 mark (`aj.pk.failed`, never cleared by a reset)
// is dropped once (migration) — the first refusal marks again at once.
// P566 (#350, iPhone Air 10-28 16:03 「找不到了」 with nothing re-registered; five seat apps on one rpId): (1) one refusal never marks
// it — the browser says NotAllowedError for a cancel, a timeout and a page sent to the background too. Only a refusal that came
// back while the page stayed in front, well inside the timeout, counts, and only the SECOND such one in a row (the first one
// switched the request form, P559 — 「先用宽松方式再试一次」) marks 「找不到了」. (2) OWN is kept per computer (channel): every
// own-key get() asks only for keys of THIS seat — the card's own id and the newest key this browser saved for the same
// computer, never another seat's. A key from 0.25.18 or older (no channel) is no longer asked for (the card's id still is).
// (3) An answer with a credential this get() did not ask for (another seat's key) is a `WrongSeatKey` error: said as such,
// nothing sent, nothing marked.
const PLAIN = 'aj.pk.plain.', FAILED = 'aj.pk.failed2', OLD_FAILED = 'aj.pk.failed', OWN = 'aj.pk.own', TR = 'aj.pk.tr.', SUSPECT = 'aj.pk.suspect';
export const GET_TIMEOUT = 60000;
let chan = null;
/** app.js on ready: the computer (channel) this page talks to — OWN is read and written for it alone. */
export function setChannel(c) { chan = typeof c === 'string' && c ? c : null; }
const store = () => { try { return globalThis.localStorage || null; } catch { return null; } };
const getK = (k) => { try { return store()?.getItem(k) ?? null; } catch { return null; } };
const setK = (k, v) => { try { const s = store(); if (s) { if (v === null) s.removeItem(k); else s.setItem(k, v); } } catch { /* private mode */ } };
setK(OLD_FAILED, null);
export const isPlain = (credId) => getK(PLAIN + credId) === '1';
const KNOWN_TR = ['internal', 'hybrid', 'usb', 'nfc', 'ble', 'smart-card'];
function keepTransports(id, list) {
  const tr = Array.isArray(list) ? [...new Set(list.filter((x) => KNOWN_TR.includes(x)))] : [];
  if (tr.length) setK(TR + id, tr.join(','));
}
/** The transports create() reported for this key on this browser, or null. */
export function transportsOf(id) {
  const tr = String(getK(TR + id) || '').split(',').filter((x) => KNOWN_TR.includes(x));
  return tr.length ? tr : null;
}
/** P566: the newest key this browser saved for THIS computer (OWN = "<channel> <id>"), or null. */
export function ownKey() {
  const v = String(getK(OWN) || ''), i = v.indexOf(' ');
  return i > 0 && chan && v.slice(0, i) === chan ? v.slice(i + 1) || null : null;
}
/** The credential ids to ask for: the newest key this browser saved for this computer first, then the card's (deduplicated). */
export function ownIds(credId) {
  const o = ownKey();
  return o && o !== credId ? [o, credId] : [credId];
}
/** This device's own (newest) key was refused here since its last pass (Settings: 「这台遥控器的钥匙找不到了」). */
export const failedHere = () => { const f = getK(FAILED), o = ownKey(); return !!f && (!o || f === o); };
/** P566 (#350): a refusal that may mean 「no such key here」 — not a cancel / timeout / page sent to the background. */
export const plainMiss = (err, { hidden = false, ms = 0 } = {}) => err === 'NotAllowedError' && !hidden && ms < GET_TIMEOUT - 5000;
const changed = (was) => {   // P560: Settings repaints its row in this session too (app.js), not only after a reload
  if (was !== failedHere()) try { globalThis.dispatchEvent?.(new Event('agentj-pk-failed-change')); } catch { /* node tests */ }
};
/** After a get() for this remote's own key: ok = it passed; err = the rejection's name. → whether the next tap uses the plain form. */
export function noteResult(credId, ok, plain = isPlain(credId), err = 'NotAllowedError', info = {}) {
  const was = failedHere();
  if (ok) { setK(FAILED, null); setK(SUSPECT, null); }
  else if (plainMiss(err, info)) {                    // P566 (#350): the second clear miss in a row (both forms tried) marks it
    if (getK(SUSPECT) === credId) setK(FAILED, credId); else setK(SUSPECT, credId);
  }
  if (!ok) setK(PLAIN + credId, plain ? null : '1');
  changed(was);
  return ok ? plain : !plain;
}
/** P561: this device saved a new key of its own (pk_reg_res ok, id = its credential id) — it becomes the key every own-key
 *  get() asks for first, and the old 「找不到了」 mark goes with the old key. */
export function clearFailed(id = null) {
  const was = failedHere();
  if (typeof id === 'string' && id && chan) setK(OWN, chan + ' ' + id);   // P566: for this computer only
  setK(FAILED, null); setK(SUSPECT, null);
  changed(was);
}

/** WebAuthn get() exists at all (no platform check: the record already holds a passkey made on this phone). */
export const canAssert = () => !!(globalThis.PublicKeyCredential && navigator.credentials?.get);

// One owner can answer a card from another paired device while this browser's
// system prompt is open. Only prompts belonging to the settled card are closed.
// Bind by the per-request challenge object (never its bytes). A PRF and an
// ordinary assertion for the same elevation share the card's lifecycle.
const cards = new WeakMap();
export function forCard(challenge, card) {
  cards.set(challenge, card);
  return challenge;
}
const prompts = new Map();
export function endPrompt(card) {
  for (const controller of prompts.get(card) || []) controller.abort();
}
export async function getForCard(publicKey) {
  const card = cards.get(publicKey.challenge);
  if (!card) return navigator.credentials.get({publicKey});
  const active = prompts.get(card) || new Set(), controller = new AbortController();
  active.add(controller);
  prompts.set(card, active);
  try {
    const cred = await navigator.credentials.get({publicKey, signal: controller.signal});
    if (!controller.signal.aborted) return cred;
  } catch (e) {
    if (!controller.signal.aborted) throw e;
  } finally {
    active.delete(controller);
    if (!active.size) prompts.delete(card);
  }
  // Also drop a stale assertion from a provider which ignored the abort signal.
  const error = new Error('card ended');
  error.name = 'CardEnded';
  throw error;
}

/** Face ID for one card. NOT async on purpose: get() starts synchronously inside the tap (iOS user-gesture rule).
 *  st = where the key lives (default: this remote's pk_state; the P555 self-check passes 'local' — is it HERE?).
 *  → a promise of the `fa` object {id, cd, ad, sig}; rejects on cancel / failure. */
export function approve(challenge, credId, where = false, st = own) {
  const ids = st === 'borrowed' ? [credId] : ownIds(credId), key = ids[0], plain = isPlain(key);   // P561: the newest own key first
  const doc = globalThis.document, t0 = Date.now();
  let hidden = !!doc?.hidden;
  const seen = () => { if (doc?.hidden) hidden = true; };   // P566 (#350): the page went to the background meanwhile
  doc?.addEventListener?.('visibilitychange', seen);
  const off = () => doc?.removeEventListener?.('visibilitychange', seen);
  return getForCard({
    challenge, rpId: location.hostname, userVerification: 'required', timeout: GET_TIMEOUT, ...wantOf(key, st, plain, ids),
  }).then((cred) => {
    off();
    const r = cred.response;
    const out = { id: b64u(buf(cred.rawId)), cd: b64u(buf(r.clientDataJSON)), ad: b64u(buf(r.authenticatorData)), sig: b64u(buf(r.signature)) };
    if (!ids.includes(out.id)) { const e = new Error('another seat'); e.name = 'WrongSeatKey'; e.wrongSeat = true; throw e; }   // P566 (#350)
    if (st !== 'borrowed') noteResult(key, true, plain);
    const a = where ? attachmentOf(cred) : null;    // P555 self-check: + where the key lives (`aa`, advisory)
    if (a) out.aa = a;
    return out;
  }, (e) => { off(); if (st !== 'borrowed' && e?.name !== 'CardEnded') noteResult(key, false, plain, e && e.name, { hidden, ms: Date.now() - t0 }); throw e; });
}

// ---------------------------------------------------------------- F32 (P73, ADR-A180, PROTOCOL §18): the secret pickup card
// Face ID opens it with the same assertion as above, kind "secret_out", over this digest of what the card shows (pure, so
// node tests can check it against host/agentj/secret_out.py).
export const SECRET_OUT_CTX = 'agentjarvis-secret-out-v1';
export const SECRET_OUT_KIND = 'secret_out';
/** What the card shows before Face ID, in the host's order: name, purpose, text|file, file name, size (bytes). */
export const secretOutFields = (c) => [c.name, c.purpose || '', c.kind, c.filename || '', String(c.size), ...(c.approval_v===2?[c.envelope_sha256]:[])];
const hexOf = (u) => Array.from(u, (b) => b.toString(16).padStart(2, '0')).join('');
/** hex SHA-256(ctx \n kind \n one hex sha256(field) line per field). */
export async function secretOutDigest(fields) {
  const te = new TextEncoder();
  const lines = [SECRET_OUT_CTX, SECRET_OUT_KIND];
  for (const f of fields) lines.push(hexOf(await sha256(te.encode(f))));
  return hexOf(await sha256(te.encode(lines.join('\n'))));
}

// ---------------------------------------------------------------- P352 「模型和 API Key」: copy / delete a key from the host key file
// Same Face ID assertion as above (elevateChallenge), kind "key_" + op, over this digest of the one thing the tap acts on
// (pure; the host's agentj/keys.py computes the same): hex SHA-256(UTF-8("agentjarvis-keys-v1\n" + op + "\n" + NAME)).
export const KEYS_CTX = 'agentjarvis-keys-v1';
export async function keysDigest(op, name, extra) {   // P362: extra = importExtra(src, keep) for op import
  return hexOf(await sha256(new TextEncoder().encode(KEYS_CTX + '\n' + op + '\n' + name + (extra ? '\n' + extra : ''))));
}
