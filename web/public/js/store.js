// IndexedDB (db "agentjarvis", store "kv" — the name and version stay, so paired phones keep their keys) and the
// phone-local encrypted store (PROTOCOL §10.14). Records: device (X25519, non-extractable), sign (Ed25519,
// non-extractable), host (relay, channel, host key, cached Agent name), local (AES-256-GCM key, non-extractable) and two
// sealed records — draft, ihist — that hold only {iv, ct}: drafts and sent-input history are not stored as readable JSON.
// What that buys (P33-C05, PROTOCOL §10.14): the key sits in the same origin's IndexedDB as the ciphertext, so it stops a
// casual read of the stored files (a backup, a copied store) — not code running in this origin, and not someone who copies
// the whole browser profile and runs it. The same holds for the device keys.
import { generateKeypair, sha256, concat } from '../proto/noise.js';
import { generateSigningKeypair, b64u } from '../proto/wire.js';

// Audit 2026-11-22 (N-W1 / N-W2 / N-W3): a storage failure is an outcome of its own — never "no record". Every read / write
// either completes on the real store or rejects with a StorageError (`why`: open | open-timeout | blocked | tx | timeout |
// read-timeout | device-unusable); the caller stops this attempt and tries again, and the next attempt opens the store afresh.
export class StorageError extends Error {
  constructor(why, cause) { super('storage: ' + why); this.name = 'StorageError'; this.why = why; if (cause) this.cause = cause; }
}
export const isStorageError = (e) => !!e && e.name === 'StorageError';
// N-W3: an open that never answers (or waits behind another tab) is given up after OPEN_MS, a transaction after OP_MS.
const OPEN_MS = 4000, OP_MS = 6000;
// P545: a seat's page (m.agentj.app/<seat id>/) keeps its own database "agentjarvis@<seat id>" (js/seatscope.js); the root
// page keeps "agentjarvis".
export const ROOT_DB = 'agentjarvis';
export const DB_NAME = globalThis.AJSeat ? globalThis.AJSeat.db(ROOT_DB) : ROOT_DB;
function idb(name = DB_NAME) {
  return new Promise((res, rej) => {
    const r = indexedDB.open(name, 1);
    let over = false;
    const fail = (why, cause) => { if (over) return; over = true; clearTimeout(timer); rej(new StorageError(why, cause)); };
    const timer = setTimeout(() => fail('open-timeout'), OPEN_MS);
    r.onupgradeneeded = () => r.result.createObjectStore('kv');
    // an answer after the bound: that connection is closed again (it would block a later upgrade and nobody holds it)
    r.onsuccess = () => { if (over) { try { r.result.close(); } catch { /* closed */ } return; } over = true; clearTimeout(timer); res(r.result); };
    r.onerror = () => fail('open', r.error);
    r.onblocked = () => fail('blocked');
  });
}
// Some private modes and embedded browsers expose IndexedDB but reject every open. Keep the session usable (and able to
// reconnect) with an in-memory store — ONLY there (N-W1): the open was refused outright (not a timeout, not blocked), IndexedDB
// never worked on this page, and this browser provably holds no paired marker and no install id (W-1: usedHereBefore()). That page's only data is this map, so it stays for the
// page's lifetime and leaves no paired marker behind. Everywhere else a failure is a StorageError and nothing touches the map.
const memory = new Map();
let storageFailed = false;
let everOpened = false;
// Security review r1, W-1: "never paired here" needs proof, not a missing marker. This browser counts as never used here only
// when localStorage could be READ and holds neither the paired marker nor an install id. If it cannot be read (refused,
// absent) the answer is unknown = "may have been paired": a StorageError and the retry path, never the memory store.
// The two reads below are the page's only reads of these two keys (static.test.mjs enumerates every localStorage call);
// both throw when storage is refused or absent, and each caller decides what "unreadable" means for it.
const readPaired = () => localStorage.getItem(PAIRED_KEY);
const readIid = () => localStorage.getItem(IID_KEY);
function usedHereBefore() {                           // true | false | null (unknown)
  try { return !!(readPaired() || readIid()); }
  catch { return null; }
}
const memoryOnly = (e) => !everOpened && usedHereBefore() === false && !(isStorageError(e) && (e.why === 'open-timeout' || e.why === 'blocked'));
// R-0051 W12: one connection for the page's key-value reads and writes instead of an open + close per operation. The browser
// may close it under us (iOS: "connection to IndexedDB server lost"; another tab upgrading): such a lost connection is dropped
// and the operation tried once more on a fresh one. Any other failure rejects with a StorageError (N-W1; it used to fall back
// to memory, which made a paired phone read as unpaired) and drops the connection, so the next operation opens a new one.
// r1b F3: a forced loss aborts the running transactions BEFORE onclose fires, so the error itself must say "connection":
// an abort with no error / AbortError / UnknownError, or InvalidStateError / TransactionInactiveError, retries once on a fresh
// connection; a store error (ConstraintError, DataError, DataCloneError, a thrown Error …) is not retried.
let conn = null;
const gone = new WeakSet();
const CONN_ERRORS = new Set(['AbortError', 'UnknownError', 'InvalidStateError', 'TransactionInactiveError']);
const connLost = (db, e) => gone.has(db) || e == null || CONN_ERRORS.has(e.name);
function shared() {
  if (conn) return conn;
  const p = conn = idb().then((db) => {
    everOpened = true;
    const lost = () => { gone.add(db); if (conn === p) conn = null; };
    db.onclose = lost;
    db.onversionchange = () => { lost(); db.close(); };
    p.db = db;
    return db;
  });
  p.catch(() => { if (conn === p) conn = null; });
  return p;
}
function release(db) {
  gone.add(db);
  if (conn && conn.db === db) conn = null;
  try { db.close(); } catch { /* already closed */ }
}
async function kv(mode, fn, again = true) {
  if (storageFailed) {
    const key = fn({ get: (k) => ({ result: memory.get(k) }), put: (v, k) => { memory.set(k, v); return { result: v }; }, delete: (k) => { memory.delete(k); return { result: undefined }; } });
    return key?.result;
  }
  let db;
  try { db = await shared(); } catch (e) {
    if (!memoryOnly(e)) throw isStorageError(e) ? e : new StorageError('open', e);   // shared() dropped `conn`: the next call opens again
    storageFailed = true; return kv(mode, fn);
  }
  let tx;
  try { tx = db.transaction('kv', mode); } catch (e) {
    // InvalidStateError: the connection is closing / closed — a lost connection, not a broken store
    const lost = connLost(db, e);                     // before release(): release marks the db gone
    release(db);
    if (again && lost) return kv(mode, fn, false);
    throw new StorageError('tx', e);
  }
  let timer;
  try {
    return await new Promise((res, rej) => {
      timer = setTimeout(() => rej(new StorageError('timeout')), OP_MS);
      const req = fn(tx.objectStore('kv'));
      tx.oncomplete = () => res(req.result);
      tx.onerror = tx.onabort = () => rej(tx.error);
    });
  } catch (e) {
    if (isStorageError(e)) {                          // it never completed: unknown. Not tried again here (a write may still land)
      try { tx.abort(); } catch { /* finished or gone */ }
      release(db);
      throw e;
    }
    const lost = connLost(db, e);
    release(db);
    if (again && lost) return kv(mode, fn, false);   // lost while this transaction ran (abort may precede onclose)
    throw new StorageError('tx', e);
  } finally { clearTimeout(timer); }
}
// 0311: `host` as this page last read or wrote it (completed operations only; a failed write forgets it). Back from the
// background iOS can lose the page's IndexedDB for good ("Connection to Indexed Database server lost") — the reconnect
// ladder then resumes with this copy (app.js resume) instead of failing every rung before a socket (12-04 21:52).
let hostSeen;
const get = {};
const note = (k, p, v) => k !== 'host' ? p : p.then((r) => { hostSeen = v === get ? r : v; return r; }, (e) => { if (v !== get) hostSeen = undefined; throw e; });
export const lastHost = () => hostSeen;
export const dbGet = (k) => note(k, kv('readonly', (s) => s.get(k)), get);
export const dbPut = (k, v) => note(k, kv('readwrite', (s) => s.put(v, k)), v);
export const dbDel = (k) => note(k, kv('readwrite', (s) => s.delete(k)), undefined);

/** P545: the root page's database, only when it exists — a seat's page never creates an empty one (no upgrade = no create). */
function rootIdb() {
  return new Promise((res, rej) => {
    const r = indexedDB.open(ROOT_DB);
    let over = false;                                 // N-W3: bounded like idb(); a late answer is closed again
    const timer = setTimeout(() => { over = true; rej(new StorageError('open-timeout')); }, OPEN_MS);
    r.onupgradeneeded = () => r.transaction.abort();
    r.onsuccess = () => {
      clearTimeout(timer);
      if (over) { try { r.result.close(); } catch { /* closed */ } return; }
      if (r.result.objectStoreNames.contains('kv')) res(r.result); else { r.result.close(); res(null); }
    };
    r.onerror = (e) => { clearTimeout(timer); e.preventDefault(); if (over) return; r.error && r.error.name === 'AbortError' ? res(null) : rej(r.error); };
    r.onblocked = () => { clearTimeout(timer); if (!over) { over = true; rej(new StorageError('blocked')); } };
  });
}
/** P545: every record of the root page's database → this seat's own one, as structured clones (the non-extractable keys stay
 *  CryptoKeys; nothing is exported). A copy: the root page keeps its records. Only when this seat has no pairing yet. */
export async function adoptRootStore() {
  if (DB_NAME === ROOT_DB) return false;
  const from = await rootIdb();
  if (!from) return false;
  const recs = await new Promise((res, rej) => {
    const tx = from.transaction('kv', 'readonly'), st = tx.objectStore('kv'), out = [];
    const q = st.openCursor();
    q.onsuccess = () => { const c = q.result; if (c) { out.push([c.key, c.value]); c.continue(); } };
    tx.oncomplete = () => { from.close(); res(out); };
    tx.onerror = tx.onabort = () => { from.close(); rej(tx.error); };
  });
  if (!recs.some(([k, v]) => k === 'host' && v && v.approved)) return false;
  // Finish an existing initializer before copying, and hold new callers until the copy settles.
  while (devKeyBarrier) await devKeyBarrier;
  let release;
  const barrier = new Promise((res) => { release = res; });
  devKeyBarrier = barrier;
  try {
    if (devKeyFlight) await devKeyFlight.catch(() => {});
    const to = await idb();
    return await new Promise((res, rej) => {
    const tx = to.transaction('kv', 'readwrite'), st = tx.objectStore('kv');
    const has = st.get('host');
    has.onsuccess = () => {
      if (has.result && has.result.approved) { res(false); return; }   // this seat is paired already: nothing changes
      for (const [k, v] of recs) st.put(k === 'host' ? { ...v, movedTo: undefined } : v, k);
    };
    tx.oncomplete = () => { to.close(); devKey = null; signKp = undefined; localKey = null; hostSeen = undefined; res(true); };
    tx.onerror = tx.onabort = () => { to.close(); rej(tx.error); };
    });
  } finally {
    if (devKeyBarrier === barrier) devKeyBarrier = null;
    release();
  }
}
/** P550 (P545 × P547): the seat moved to a new host whose channel names another seat id. This seat page's records go to that
 *  seat's own database (a copy, like adoptRootStore: structured clones, the non-extractable keys stay CryptoKeys) with `host`
 *  = the moved record — the same records P547 rewrites in place on the root page. → true copied, false when that seat's page
 *  is paired already (nothing changes there). Only from a seat's page. */
export async function copyToSeat(seat, host) {
  const name = ROOT_DB + '@' + seat;
  if (DB_NAME === ROOT_DB || name === DB_NAME || !/^[a-z2-7]{8}$/.test(seat)) throw new Error('seat');
  const from = await idb();
  const recs = await new Promise((res, rej) => {
    const tx = from.transaction('kv', 'readonly'), st = tx.objectStore('kv'), out = [];
    const q = st.openCursor();
    q.onsuccess = () => { const c = q.result; if (c) { if (c.key !== 'host') out.push([c.key, c.value]); c.continue(); } };
    tx.oncomplete = () => { from.close(); res(out); };
    tx.onerror = tx.onabort = () => { from.close(); rej(tx.error); };
  });
  const to = await idb(name);
  return new Promise((res, rej) => {
    let done = false;
    const tx = to.transaction('kv', 'readwrite'), st = tx.objectStore('kv');
    const has = st.get('host');
    has.onsuccess = () => {
      if (has.result && has.result.approved) return;
      for (const [k, v] of recs) st.put(v, k);
      st.put(host, 'host'); done = true;
    };
    tx.oncomplete = () => { to.close(); res(done); };
    tx.onerror = tx.onabort = () => { to.close(); rej(tx.error); };
  });
}
/** P545: the root page's record says this pairing now lives on its seat's page (the root page opens that page instead —
 *  one device key, one page talking to the computer). Every other root record stays as it was. */
export async function markRootMoved(seat) {
  const db = await rootIdb();
  if (!db) return;
  return new Promise((res, rej) => {
    const tx = db.transaction('kv', 'readwrite'), st = tx.objectStore('kv'), q = st.get('host');
    q.onsuccess = () => { if (q.result && q.result.approved) st.put({ ...q.result, movedTo: seat }, 'host'); };
    tx.oncomplete = () => { db.close(); res(); };
    tx.onerror = tx.onabort = () => { db.close(); rej(tx.error); };
  });
}
/** P545: the seat page that took the root page's pairing over unpaired / was removed: the root's moved copy (record, drafts,
 *  history, queue, search pages and their key) goes too — it can never be used again. The device keys stay. */
export async function dropRootPairing(seat) {
  const db = await rootIdb();
  if (!db) return;
  return new Promise((res, rej) => {
    const tx = db.transaction('kv', 'readwrite'), st = tx.objectStore('kv'), q = st.get('host');
    q.onsuccess = () => { if (q.result && q.result.movedTo === seat) for (const k of ['host', 'draft', 'ihist', 'outbox', 'srch', 'local']) st.delete(k); };
    tx.oncomplete = () => { db.close(); res(); };
    tx.onerror = tx.onabort = () => { db.close(); rej(tx.error); };
  });
}
/** The root page's pairing record, without creating the root database (the root page's own seat routing; a seat's page once). */
export async function rootHost() {
  const db = await rootIdb();
  if (!db) return undefined;
  return new Promise((res, rej) => {
    const tx = db.transaction('kv', 'readonly'), q = tx.objectStore('kv').get('host');
    tx.oncomplete = () => { db.close(); res(q.result); };
    tx.onerror = tx.onabort = () => { db.close(); rej(tx.error); };
  });
}

// P122 (root cause of "every open asks for the QR again" on iPhone): WebKit — Safari and every iOS browser — cannot read a
// stored X25519 CryptoKey back from IndexedDB (WebKit bug 312279: get() returns null or never completes; Ed25519, P-256 and
// AES keys are fine). So the device key is stored directly only where a probe in a throw-away database proves the round trip;
// elsewhere it is kept WRAPPED ('device2'): AES-GCM(pkcs8) under a non-extractable AES key in the same record, unwrapped on
// load straight into a non-extractable X25519 key — the private bytes never reach page script. Trade-off (stated in
// PROTOCOL §12.1): same-origin script could unwrap it as extractable, which it could not do with a directly stored key; the
// same bound as the sealed records below (a casual read of the stored files learns nothing; code in this origin is trusted).
const READ_MS = 2500;
const within = (p, ms) => Promise.race([p, new Promise((r) => setTimeout(() => r(undefined), ms))]);
async function x25519Persists() {
  const name = 'aj-x25519-probe';
  try {
    const kp = await generateKeypair(false);
    const db = await new Promise((res, rej) => { const r = indexedDB.open(name, 1); r.onupgradeneeded = () => r.result.createObjectStore('kv'); r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error); });
    const io = (mode, fn) => new Promise((res, rej) => { const tx = db.transaction('kv', mode); const q = fn(tx.objectStore('kv')); tx.oncomplete = () => res(q.result); tx.onerror = tx.onabort = () => rej(tx.error); });
    await io('readwrite', (st) => st.put({ priv: kp.priv }, 'k'));
    const back = await within(io('readonly', (st) => st.get('k')), READ_MS);
    db.close();
    return !!(back && back.priv && back.priv.algorithm?.name === 'X25519');
  } catch { return false; } finally { try { indexedDB.deleteDatabase(name); } catch { /* best effort */ } }
}
const WRAP = (iv) => ({ name: 'AES-GCM', iv });
async function wrappedKeypair() {
  const kek = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['wrapKey', 'unwrapKey']);
  const kp = await crypto.subtle.generateKey({ name: 'X25519' }, true, ['deriveBits']);   // extractable only to be wrapped
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(await crypto.subtle.wrapKey('pkcs8', kp.privateKey, kek, WRAP(iv)));
  const pub = new Uint8Array(await crypto.subtle.exportKey('raw', kp.publicKey));
  const rec = { v: 2, pub, iv, ct, kek };
  return { rec, kp: { priv: await unwrapDevice(rec), pub } };        // the extractable original is dropped here
}
const unwrapDevice = (d) => crypto.subtle.unwrapKey('pkcs8', d.ct, d.kek, WRAP(d.iv), { name: 'X25519' }, false, ['deriveBits']);

let devKey = null;
let devKeyFlight = null;
let devKeyBarrier = null;
export async function deviceKey() {
  while (devKeyBarrier) await devKeyBarrier;
  if (devKey) return devKey;
  // Publish before the first await: every caller shares the same persisted identity.
  const flight = devKeyFlight ?? (devKeyFlight = loadDeviceKey());
  try { return await flight; }
  finally { if (devKeyFlight === flight) devKeyFlight = null; }
}
// N-W2: one key record, three outcomes. → the value, or undefined = the read COMPLETED and there is no record; a read that
// timed out or failed is unknown and rejects (StorageError) — it used to count as "no record", and the new key written next
// replaced the real one (the phone had to be paired again).
async function readKey(k) {
  let timer;
  try { return await Promise.race([dbGet(k), new Promise((_, rej) => { timer = setTimeout(() => rej(new StorageError('read-timeout')), READ_MS); })]); }
  finally { clearTimeout(timer); }
}
/** The stored device key → the key, or null when BOTH reads completed and found nothing. A read that timed out or failed
 *  rejects as it is (unknown); a record that is present but unusable rejects with StorageError('device-unusable'), whose
 *  `seen` holds the two records exactly as read (resetDeviceIdentity deletes only those). Never writes. */
async function storedDeviceKey() {
  const w = await readKey('device2');
  let unusable = null;
  if (w !== undefined) {
    try {
      if (!(w && w.v === 2 && w.kek && w.ct && w.iv && w.pub)) throw new Error('shape');
      return { priv: await unwrapDevice(w), pub: new Uint8Array(w.pub) };
    } catch (e) {
      // 0.30.84 security review L1: a browser that cannot do X25519 right now is not a broken key — rethrow so the page shows
      // error.noCrypto and never offers the reset (another browser version could still use this key).
      if (e && e.name === 'NotSupportedError') throw e;
      unusable = e;                                    // there, but it does not unwrap: kept as it is, never replaced
    }
  }
  const d = await readKey('device');
  if (d && d.priv && d.pub) return { priv: d.priv, pub: new Uint8Array(d.pub) };
  // A record that is present but unusable stays (this attempt fails; nothing is written): whether to give such a browser a
  // new identity is the owner's call (resetDeviceIdentity below, after an explicit confirmation), never a silent overwrite.
  if (w !== undefined || d !== undefined) { const e = new StorageError('device-unusable', unusable); e.seen = { w, d }; throw e; }
  return null;
}
// A record's identity for the compare-and-delete below: its public half and wrapped bytes (a structured clone is a new object
// on every read; a key minted since has another public key). CryptoKeys inside are not compared — the bytes beside them are.
const hex = (v) => Array.isArray(v) ? v.join(',') : (v instanceof ArrayBuffer || ArrayBuffer.isView(v)) ? Array.from(new Uint8Array(v.buffer ?? v, v.byteOffset ?? 0, v.byteLength), (b) => b.toString(16).padStart(2, '0')).join('') : null;
const recId = (r) => r === undefined ? 'absent' : r === null || typeof r !== 'object' ? 'value:' + typeof r + ':' + String(r)
  : JSON.stringify([Object.keys(r).sort(), r.v ?? null, hex(r.pub), hex(r.ct), hex(r.iv), !!r.priv, !!r.kek]);
/** 0.30.84 M4 (chairman 2026-11-22): the owner confirmed 「重置本机密钥」 on the error page. Only in the definitive
 *  present-but-unusable state, checked again here: a usable key, no record, a read that timed out / failed, or the memory-only
 *  page refuses (rejects) and deletes nothing. The delete is one compare-and-delete transaction: this page's database (P545:
 *  this seat's own) loses device2 / device / sign / host only while device2 / device are still exactly the records found
 *  unusable — another tab that reset first, or paired since, makes this one refuse. Sealed drafts / queue, their key and the
 *  install id stay. The paired marker is cleared, so the reloaded page opens as an unpaired browser. */
export async function resetDeviceIdentity() {
  if (storageFailed) throw new StorageError('reset-refused');
  while (devKeyBarrier) await devKeyBarrier;
  let release;
  const barrier = new Promise((res) => { release = res; });
  devKeyBarrier = barrier;                            // this tab's deviceKey() callers wait for the outcome
  try {
    if (devKeyFlight) await devKeyFlight.catch(() => {});
    let seen = null;
    try { await storedDeviceKey(); } catch (e) {
      if (!isStorageError(e) || e.why !== 'device-unusable') throw e;
      seen = e.seen;
    }
    if (!seen) throw new StorageError('reset-refused');   // usable, or no record at all: nothing to reset
    const done = await kv('readwrite', (st) => {
      const out = { result: false }, a = st.get('device2'), b = st.get('device');
      b.onsuccess = () => {                           // requests answer in order: both reads are in, the transaction is open
        if (recId(a.result) !== recId(seen.w) || recId(b.result) !== recId(seen.d)) return;
        for (const k of ['device2', 'device', 'sign', 'host']) st.delete(k);
        out.result = true;
      };
      return out;
    });
    if (!done) throw new StorageError('reset-refused');
    devKey = null; signKp = undefined; hostSeen = undefined;
    markPaired(false);
    return true;
  } finally {
    if (devKeyBarrier === barrier) devKeyBarrier = null;
    release();
  }
}
async function loadDeviceKey() {
  const have = await storedDeviceKey();
  if (have) return (devKey = have);
  // A new key only when BOTH reads completed and found nothing.
  if (await x25519Persists()) {
    const kp = await generateKeypair(false);          // extractable: false — the private key never leaves WebCrypto
    await dbPut('device', { priv: kp.priv, pub: kp.pub });
    return (devKey = kp);
  }
  const { rec, kp } = await wrappedKeypair();
  await dbPut('device2', rec);
  return (devKey = kp);
}

// ---------------------------------------------------------------- 0.15.1 (P55): surviving a lost key, and saying so
// Install id: 16 random bytes kept in BOTH localStorage ("aj.iid") and IndexedDB ("iid"), so either copy restores the
// other. The pairing msg1 carries only a per-computer hash of it (PROTOCOL §3 `iid`): when this browser lost its device
// key but kept one copy, the computer replaces the old record instead of counting a second remote; two computers cannot
// match their hashes. It is not a fingerprint: nothing about the phone goes into it, and unpairing does not reset it.
const IID_KEY = 'aj.iid';
let iidRaw = null;
async function installRaw() {
  if (iidRaw) return iidRaw;
  let v = null;
  try { v = readIid(); } catch { /* blocked storage */ }
  if (!/^[A-Za-z0-9_-]{22}$/.test(v || '')) v = await dbGet('iid');   // N-W1: an unknown read rejects — no new id over the stored one
  if (!/^[A-Za-z0-9_-]{22}$/.test(v || '')) v = b64u(crypto.getRandomValues(new Uint8Array(16)));
  // W-1: the memory-only page persists nothing — its install id lives with the page, so it can never match (and make a
  // computer replace) the record of an earlier pairing, and a reload is a first visit again
  if (!storageFailed) { try { localStorage.setItem(IID_KEY, v); } catch { /* blocked storage */ } }
  try { await dbPut('iid', v); } catch { /* the other copy still holds it */ }
  return (iidRaw = v);
}
/** The install id as this computer (channel) sees it: b64url(SHA-256("agentjarvis/iid/v1\n" + channel + "\n" + id)[0:16]). */
export async function installId(channel) {
  const raw = await installRaw();
  return b64u((await sha256(concat(new TextEncoder().encode('agentjarvis/iid/v1\n' + channel + '\n'), new TextEncoder().encode(raw)))).slice(0, 16));
}
// Paired marker (localStorage "aj.paired"): set on approval, cleared on unpair. When the page opens with the marker but
// without its pairing in IndexedDB, the browser deleted the site's data — the page says exactly that, not "removed".
const PAIRED_KEY = 'aj.paired';
export function markPaired(on) {
  if (on && storageFailed) return;                    // N-W1: a pairing held only in memory is gone with the page — no marker for it
  try { if (on) localStorage.setItem(PAIRED_KEY, String(Math.floor(Date.now() / 1000))); else localStorage.removeItem(PAIRED_KEY); } catch { /* blocked */ }
}
export function wasPaired() { try { return !!readPaired(); } catch { return false; } }
/** Ask the browser not to evict this origin's storage (no prompt in Safari / Chrome; a refusal changes nothing). */
export async function askPersist() { try { return await navigator.storage?.persist?.(); } catch { return false; } }

// Ed25519 approval key (PROTOCOL §8). null = this browser cannot sign → it can chat but not approve.
let signKp;
export async function signKey() {
  if (signKp !== undefined) return signKp;
  try {
    const d = await dbGet('sign');                    // N-W2: an unknown read rejects → null below, nothing minted, not cached
    if (d && d.priv && d.pub) return (signKp = { priv: d.priv, pub: new Uint8Array(d.pub) });
    if (d !== undefined) return null;                 // a record is there but unusable: never replaced
    const kp = await generateSigningKeypair();       // private key not extractable
    await dbPut('sign', { priv: kp.priv, pub: kp.pub });
    return (signKp = kp);
  } catch { return null; }
}

// ---------------------------------------------------------------- sealed records (§10.14)
// One AES-256-GCM key per browser profile, generated non-extractable and kept as a CryptoKey in IndexedDB (structured
// clone keeps it opaque). A sealed value = {v:1, iv, ct}; the plaintext JSON exists only in memory.
const enc = new TextEncoder();
const dec = new TextDecoder();
let localKey = null;
let wipes = 0;                                       // bumped by wipeLocal: a write started before a wipe never lands after it
async function sealKey() {
  if (localKey) return localKey;
  const w = wipes;
  const k = await dbGet('local');
  if (k && k.key) return w === wipes ? (localKey = k.key) : sealKey();
  const key = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);
  if (w !== wipes) return sealKey();
  await dbPut('local', { key });
  return (localKey = key);
}
export async function seal(obj) {
  const key = await sealKey();
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, key, enc.encode(JSON.stringify(obj))));
  return { v: 1, iv, ct };
}
export async function unseal(rec) {
  if (!rec || rec.v !== 1 || !rec.iv || !rec.ct) return null;
  try {
    const key = await sealKey();
    return JSON.parse(dec.decode(await crypto.subtle.decrypt({ name: 'AES-GCM', iv: rec.iv }, key, rec.ct)));
  } catch { return null; }
}
/** P182: bytes (a recording chunk) under the same key → {v:1, iv, ct}; null back when the key is gone (unpaired). */
export async function sealBytes(u8) {
  const key = await sealKey();
  const iv = crypto.getRandomValues(new Uint8Array(12));
  return { v: 1, iv, ct: new Uint8Array(await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, key, u8)) };
}
export async function unsealBytes(rec) {
  if (!rec || rec.v !== 1 || !rec.iv || !rec.ct) return null;
  try { return new Uint8Array(await crypto.subtle.decrypt({ name: 'AES-GCM', iv: rec.iv }, await sealKey(), rec.ct)); }
  catch { return null; }
}
export async function putSealed(name, obj) {
  const w = wipes;
  const rec = await seal(obj);
  if (w === wipes) await dbPut(name, rec);
}
/** N-W1: like getSealed, but "could not read" rejects (StorageError) instead of reading as "nothing stored" — for a caller
 *  that writes the record back (the offline queue): an unknown read must never be followed by a write over the real record. */
export async function readSealed(name) {
  const rec = await dbGet(name);
  if (!rec) return null;
  await sealKey();
  return unseal(rec);
}
export async function getSealed(name) { try { return await readSealed(name); } catch { return null; } }
/** Unpair / revoke: the drafts, the input history, the offline queue (0.15.2, outbox.js), the search pages (P188, search.js) and the key that sealed them go. */
export async function wipeLocal() {
  localKey = null; wipes++;
  for (const k of ['draft', 'ihist', 'outbox', 'srch', 'forms', 'local']) { try { await dbDel(k); } catch { /* nothing stored */ } }
}
