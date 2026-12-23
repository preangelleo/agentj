// P182: long recordings survive a reload, a crash or a dropped connection. Every few seconds the recorder's newest chunk is
// sealed (store.js sealBytes: the same per-profile AES-GCM key as the drafts) and written to its own IndexedDB database
// "agentj-rec"; a 20-minute segment is a run of chunks, a take is up to 10 segments. Nothing here talks to the network:
// relay.js turns a closed segment into a tray attachment (uploaded at once), and drops it from here when the message that
// carried it was accepted, or when the human removes or discards it — never because nobody answered. Unpair / revoke wipe the
// whole database (wipe()).
import { sealBytes, unsealBytes } from './store.js';

const NAME = globalThis.AJSeat ? globalThis.AJSeat.db('agentj-rec') : 'agentj-rec';   // P545: one per seat page
// A conservative container floor, not voice activity detection: silence with real frames is valid.
export const MIN_REC_BYTES = 256, MIN_REC_SECS = 0.5;
export const usable = (blob, secs) => !!blob && blob.size >= MIN_REC_BYTES && Number.isFinite(secs) && secs >= MIN_REC_SECS;
const firstChunks = new Map(); // before the first usable slice, nothing is persisted
// The takes of this very page (being recorded, or put back into its tray): id → {t0, mime, free}. None of them is a leftover.
// Other pages of this browser profile (a second tab, the Home Screen app) see it through a Web Lock per take, held as long as
// this page lives: the browser frees it when the page is closed or crashes, and only then may another page have the take.
const mine = new Map();
const lockName = (id) => NAME + ':' + id;
const locks = globalThis.navigator?.locks;
let dbp = null;
function db() {
  if (!dbp) dbp = new Promise((res, rej) => {
    const r = indexedDB.open(NAME, 1);
    r.onupgradeneeded = () => {
      r.result.createObjectStore('takes', { keyPath: 'id' });
      r.result.createObjectStore('chunks', { keyPath: ['take', 'seg', 'i'] });
    };
    r.onsuccess = () => { const d = r.result; d.onversionchange = () => { d.close(); dbp = null; }; res(d); };
    r.onerror = () => { dbp = null; rej(r.error); };
  });
  return dbp;
}
async function tx(stores, mode, fn) {
  const d = await db();
  return new Promise((res, rej) => {
    const t = d.transaction(stores, mode);
    let out;
    Promise.resolve(fn(t, (v) => { out = v; })).catch(rej);
    t.oncomplete = () => res(out);
    t.onerror = t.onabort = () => rej(t.error);
  });
}
const req = (r) => new Promise((res, rej) => { r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error); });
const range = (take, seg) => seg == null
  ? IDBKeyRange.bound([take, -Infinity, -Infinity], [take, Infinity, Infinity])
  : IDBKeyRange.bound([take, seg, -Infinity], [take, seg, Infinity]);

// Two notes are written at once (localStorage: a reload right after cannot lose them), while IndexedDB commits when it can:
//   gone  this part (seg `*`: the whole take) is deleted. A deletion a reload cut short is made good by the next page, unasked.
//   try   this part is going out with a message: {sid, name, bytes, after, epoch}. Whether it arrived is in the computer's history,
//         also when the page went before the answer came (relay.js recTried).
const note = {
  key: (kind, take, seg) => NAME + '.' + kind + ':' + take + ':' + seg,
  set: (kind, take, seg, v = 1) => { try { localStorage.setItem(note.key(kind, take, seg), JSON.stringify(v)); } catch { /* blocked: as before, without the note */ } },
  get: (kind, take, seg) => { try { return JSON.parse(localStorage.getItem(note.key(kind, take, seg))); } catch { return null; } },
  del: (kind, take, seg) => { try { localStorage.removeItem(note.key(kind, take, seg)); } catch { /* blocked */ } },
  all: (kind = '') => { try { return Object.keys(localStorage).filter((k) => k.startsWith(NAME + '.' + kind)); } catch { return []; } },
};
const isGone = (take, seg) => !!(note.get('gone', take, '*') || note.get('gone', take, seg));
export const trying = (take, seg, v) => v ? note.set('try', take, seg, v) : note.del('try', take, seg);
/** The deletions an earlier page did not get to commit. */
function finishGone() {
  for (const k of note.all('gone:')) {
    const [take, seg] = k.slice(NAME.length + 6).split(':');
    if (seg === '*') dropTake(take); else dropSeg(take, Number(seg));
  }
  return q;
}

// one write queue: a segment is closed only after its last chunk landed
let q = Promise.resolve();
const later = (fn) => (q = q.then(fn, fn).catch(() => {}));

/** This page takes `id` over. false = another page of this profile has it: hands off. */
export function claim(id, t0 = Date.now(), mime = '') {
  if (mine.has(id)) return Promise.resolve(true);
  const own = (free) => { mine.set(id, { t0, mime, free }); return true; };
  if (!locks) return Promise.resolve(own(() => {}));
  return new Promise((res) => {
    locks.request(lockName(id), { ifAvailable: true }, (lock) => lock ? new Promise((free) => res(own(free))) : res(false))
      .catch(() => res(own(() => {})));                   // locks refused here: the recording is stored all the same
  });
}
const idle = new Map();           // takes whose last stored part went: no longer held — unless one is still recording, then addChunk takes it back
const letGo = (id) => { mine.get(id)?.free(); mine.delete(id); };
/** This page is done with a take nobody has decided about: it stays stored and is asked about next time, here or elsewhere. */
export const release = (id) => later(() => letGo(id));
/** The locks held in every open page now. null = this browser cannot tell (every browser that can pair has Web Locks). */
const held = async () => locks ? new Set(((await locks.query()).held || []).map((l) => l.name)) : null;

export const newId = () => Date.now().toString(36) + '-' + Array.from(crypto.getRandomValues(new Uint8Array(4)), (x) => x.toString(16).padStart(2, '0')).join('');
export async function startTake(mime, id = newId()) {
  const t0 = Date.now();
  await claim(id, t0, mime);     // before the row exists: a pending(), here or in another page, may already be reading
  await later(() => tx(['takes'], 'readwrite', (t) => t.objectStore('takes').put({ id, t0, mime, segs: {} })));
  return id;
}
/** One recorder chunk (Blob) of segment `seg`, `ms` long; sealed before it is stored. */
export function addChunk(take, seg, i, blob, ms) {
  return later(async () => {
    const key = take + ':' + seg;
    let batch = firstChunks.get(key) || [];
    if (i === 0 || batch.length) {
      batch.push({i, blob, ms}); firstChunks.set(key, batch);
      if (!usable(new Blob(batch.map(x => x.blob)), batch.reduce((n, x) => n + x.ms, 0) / 1000)) return;
      firstChunks.delete(key);
    } else batch = [{i, blob, ms}];
    const was = idle.get(take);
    if (was && await claim(take, was.t0, was.mime)) idle.delete(take);
    for (const x of batch) {
      const rec = await sealBytes(new Uint8Array(await x.blob.arrayBuffer()));
      await tx(['takes', 'chunks'], 'readwrite', async (t) => {
        t.objectStore('chunks').put({ take, seg, i: x.i, ms: x.ms, rec });
        const takes = t.objectStore('takes'), live = mine.get(take);
        let v = await req(takes.get(take));
        // the row went with an earlier part (sent or removed) while the take goes on: chunks without one are never found again
        if (!v && live) takes.put(v = { id: take, t0: live.t0, mime: live.mime, segs: {} });
        if (v && !v.mime && x.blob.type){ v.mime = x.blob.type; takes.put(v); }
      });
    }
  });
}
function patchSeg(take, seg, patch) {
  return later(() => tx(['takes'], 'readwrite', async (t) => {
    const s = t.objectStore('takes');
    const v = await req(s.get(take));
    if (!v) return;
    v.segs[seg] = { ...(v.segs[seg] || {}), ...patch };
    s.put(v);
  }));
}
export const closeSeg = (take, seg, ms) => patchSeg(take, seg, { ms, done: true });
export const setBid = (take, seg, bid) => patchSeg(take, seg, { bid });

/** The segment's chunks in order, unsealed, as one Blob (null = none); `unread`: chunks that are there but could not be read now. */
async function readSeg(take, seg, mime) {
  await q;
  const rows = await tx(['chunks'], 'readonly', async (t, out) => out(await req(t.objectStore('chunks').getAll(range(take, seg)))));
  const parts = [];
  for (const r of rows) { const b = await unsealBytes(r.rec); if (b) parts.push(b); }
  return { blob: parts.length ? new Blob(parts, { type: mime || 'audio/webm' }) : null, unread: rows.length - parts.length };
}
/** The segment as one Blob (its chunks in order, unsealed); null when nothing readable is left. */
export const segBlob = async (take, seg, mime) => (await readSeg(take, seg, mime)).blob;
export function dropSeg(take, seg) {
  note.set('gone', take, seg);
  return later(async () => { let empty = false; firstChunks.delete(take + ':' + seg); await tx(['takes', 'chunks'], 'readwrite', async (t) => {
    t.objectStore('chunks').delete(range(take, seg));
    const s = t.objectStore('takes');
    const v = await req(s.get(take));
    if (!v) return;
    delete v.segs[seg];
    const left = await req(t.objectStore('chunks').count(range(take)));
    if (!Object.keys(v.segs).length && !left) { s.delete(take); empty = true; } else s.put(v);
  }); if (empty && mine.has(take)) { idle.set(take, mine.get(take)); letGo(take); } note.del('try', take, seg); note.del('gone', take, seg); });
}
export function dropTake(take) {
  note.set('gone', take, '*');
  return later(() => {
    idle.delete(take);
    for (const key of firstChunks.keys()) if (key.startsWith(take + ':')) firstChunks.delete(key);
    return tx(['takes', 'chunks'], 'readwrite', (t) => { t.objectStore('chunks').delete(range(take)); t.objectStore('takes').delete(take); })
      .then(() => { for (const k of note.all()) if (k.includes(':' + take + ':')) try { localStorage.removeItem(k); } catch { /* blocked */ } })
      .finally(() => letGo(take));
  });
}
/** The leftovers on this phone (not accepted by the computer, in no open page's hands): [{id, t0, mime, segs:[{n, ms, bid, tried}]}],
 *  oldest first, without `except`; `tried` = it was going out when its page went (note 'try'). A segment whose recorder never closed (reload / crash mid-take) is counted from its chunks. */
export async function pending(except = []) {
  await q;
  await finishGone();
  const before = await held();
  const [takes, keys] = await tx(['takes', 'chunks'], 'readonly', async (t, out) => {
    const a = await req(t.objectStore('takes').getAll());
    const rows = await req(t.objectStore('chunks').getAll());
    out([a, rows.map((r) => [r.take, r.seg, r.ms])]);
  });
  // Asked again after the rows (a page holds its take before it writes the row), and before them: a page that closed in
  // between may have stored more than was read here.
  const after = await held(), busy = before && after && new Set([...before, ...after]);
  const out = [];
  for (const v of takes.sort((a, b) => a.t0 - b.t0)) {
    if (mine.has(v.id) || except.includes(v.id) || busy?.has(lockName(v.id))) continue;
    const per = {};
    for (const [tk, sg, ms] of keys) if (tk === v.id) per[sg] = (per[sg] || 0) + (ms || 0);
    const segs = Object.keys(per).map(Number).sort((a, b) => a - b)
      .map((n) => ({ n, ms: (v.segs[n]?.done ? v.segs[n].ms : per[n]), bid: v.segs[n] && v.segs[n].bid, tried: note.get('try', v.id, n) }))
      .filter((s) => !isGone(v.id, s.n));                 // its deletion did not work: it is not asked about all the same
    const valid = [];
    let kept = !busy;              // cannot tell whether a page is recording it: an empty take stays
    for (const s of segs) {
      // Historical 0:00 entries are purged before offering a dialog; done:0 must not fall back to chunk wall time.
      const { blob, unread } = await readSeg(v.id, s.n, v.mime);
      if (usable(blob, s.ms / 1000)) valid.push(s);
      else if (unread || !busy) kept = true;              // the store or its key did not answer: that is not an empty recording
      else await dropSeg(v.id, s.n);
    }
    if (valid.length) out.push({ id: v.id, t0: v.t0, mime: v.mime, segs: valid });
    else if (!kept) await dropTake(v.id);
  }
  return out;
}
/** A recording on this phone that no computer has taken yet, in whichever page's hands. The sound itself is not read. */
export async function unsent() {
  await q;
  const per = {};
  await tx(['chunks'], 'readonly', async (t) => {
    for (const r of await req(t.objectStore('chunks').getAll())) if (!isGone(r.take, r.seg)) { const k = r.take + ':' + r.seg; per[k] = (per[k] || 0) + (r.ms || 0); }
  });
  return Object.values(per).some((ms) => ms >= MIN_REC_SECS * 1000);
}

// A message the computer accepted but has not begun ("queued") can still be taken back, also after this page was reloaded. Its
// recordings are not leftovers (they are not in "agentj-rec" any more), so they wait in a small database of their own, one
// row per message: { sid, turn, part, recs: [{name, type, dur, label, bid, id, from, rec}] }, `rec` sealed like a chunk. relay.js
// ends the row when the message was taken, removed or taken back. The page that holds it has a lock, as for a take.
const WAIT = globalThis.AJSeat ? globalThis.AJSeat.db('agentj-recq') : 'agentj-recq';
const waitKey = (sid) => 'queued:' + sid;
async function waitTx(mode, fn) {
  const d = await new Promise((res, rej) => {
    const r = indexedDB.open(WAIT, 1);
    r.onupgradeneeded = () => r.result.createObjectStore('sends', { keyPath: 'sid' });
    r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error);
  });
  d.onversionchange = () => d.close();
  try {
    return await new Promise((res, rej) => {
      const t = d.transaction(['sends'], mode), g = fn(t.objectStore('sends'));
      t.oncomplete = () => res(g.result); t.onerror = t.onabort = () => rej(t.error);
    });
  } finally { d.close(); }
}
/** The take a waiting recording becomes when it is taken back: always the same one, so that doing it twice (a reload in between) leaves one. */
export const backId = (sid, i) => 'q-' + sid + '-' + i;
/** `recs`: [{file, dur, label, bid, id: backId, from: {take, seg} | null}]. The parts it came from are dropped once the row is written. */
export function waitPut(sid, turn, part, recs) {
  const key = waitKey(sid);
  return later(async () => {
    await claim(key);
    const rows = [];
    for (const { file, ...r } of recs) rows.push({ ...r, name: file.name, type: file.type, rec: await sealBytes(new Uint8Array(await file.arrayBuffer())) });
    if (!mine.has(key)) return;                            // unpaired meanwhile
    await waitTx('readwrite', (s) => s.put({ sid, turn, part, recs: rows }));
    for (const r of recs) if (r.from) dropSeg(r.from.take, r.from.seg);
  });
}
/** The waiting messages no other page holds; this page holds them from here on. Unreadable sound: `file` is null. */
export async function waitTake() {
  await q;
  const out = [];
  for (const v of await waitTx('readonly', (s) => s.getAll())) {
    if (mine.has(waitKey(v.sid)) || !await claim(waitKey(v.sid))) continue;
    if (!await waitTx('readonly', (s) => s.get(v.sid))) { letGo(waitKey(v.sid)); continue; }   // ended by the page that had it
    const recs = [];
    v.recs = v.recs.filter((r) => !isGone(r.id, 0));       // taken back, and sent or discarded since
    if (!v.recs.length) { waitEnd(v.sid, true); continue; }
    for (const { rec, name, type, ...r } of v.recs) {
      const b = await unsealBytes(rec);
      recs.push({ ...r, name, file: b && new File([b], name, { type }) });
    }
    out.push({ ...v, recs });
  }
  return out;
}
/** This page is done with it: `gone` = the message's fate is known, otherwise the next page to look decides. */
export const waitEnd = (sid, gone) => later(async () => {
  try { if (gone) await waitTx('readwrite', (s) => s.delete(sid)); } finally { letGo(waitKey(sid)); }
});
/** A message that came back: its recordings are takes again and its row goes, in one step of the queue. `recs`: [{id, file, ms, bid}].
 *  → true = stored. This page has them; release() what is not in its tray. */
export async function waitBack(sid, recs) {
  let ok = false;
  await later(async () => {
    for (const r of recs) {
      if (isGone(r.id, 0) || !await claim(r.id, Date.now(), r.file.type)) continue;   // sent again already / another page has it
      const rec = await sealBytes(new Uint8Array(await r.file.arrayBuffer()));
      if (!mine.has(r.id)) return;                         // unpaired meanwhile
      await tx(['takes', 'chunks'], 'readwrite', (t) => {
        t.objectStore('takes').put({ id: r.id, t0: mine.get(r.id).t0, mime: r.file.type, segs: { 0: { ms: r.ms, done: true, bid: r.bid } } });
        t.objectStore('chunks').put({ take: r.id, seg: 0, i: 0, ms: r.ms, rec });
      });
    }
    ok = true;
    await waitTx('readwrite', (s) => s.delete(sid));
    letGo(waitKey(sid));
  });
  if (!ok) waitEnd(sid, false);
  return ok;
}
/** Unpair / revoke / remove: every stored recording goes (and its key went with store.wipeLocal). */
export async function wipe() {
  firstChunks.clear(); idle.clear();
  for (const id of [...mine.keys()]) letGo(id);
  for (const k of note.all()) try { localStorage.removeItem(k); } catch { /* blocked */ }
  try { if (dbp) (await dbp).close(); } catch { /* not open */ }
  dbp = null;
  for (const n of [NAME, WAIT]) await new Promise((res) => { try { const r = indexedDB.deleteDatabase(n); r.onsuccess = r.onerror = r.onblocked = () => res(); } catch { res(); } });
}
