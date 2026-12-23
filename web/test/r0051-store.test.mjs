// R-0051 W12: js/store.js keeps one IndexedDB connection for its key-value operations; a connection the browser closed is
// replaced once; a store that cannot be opened at all (and was never paired here) still falls back to memory (W1). A small
// stand-in IndexedDB counts opens.
import {test} from 'node:test';
import assert from 'node:assert/strict';

function fakeIDB({failOpen = false, reqDelay = 0, failPut = null} = {}) {
  const data = new Map(), stats = {opens: 0, closes: 0, live: new Set()};
  const later = (fn) => setTimeout(fn, 0);
  class DB {
    constructor() { this.closed = false; this.lost = false; this.pending = new Set(); stats.live.add(this); }
    createObjectStore() {}
    close() { if (!this.closed) { this.closed = true; stats.closes++; stats.live.delete(this); } }
    transaction(name, mode) {
      if (this.closed || this.lost) { const e = new Error('The database connection is closing.'); e.name = this.lostName || 'InvalidStateError'; throw e; }
      const tx = {error: null, aborted: false};
      this.pending.add(tx);
      const req = (fnv) => {
        const r = {result: undefined};
        tx.open = (tx.open || 0) + 1;
        setTimeout(() => {
          if (tx.aborted) return;
          try { r.result = fnv(); } catch (e) { tx.error = e; this.pending.delete(tx); tx.onerror && tx.onerror(); return; }
          tx.open--; r.onsuccess && r.onsuccess();           // may add another request: the transaction completes after the last
          later(() => { if (tx.aborted || tx.open) return; this.pending.delete(tx); tx.oncomplete && tx.oncomplete(); });
        }, reqDelay);
        return r;
      };
      tx.objectStore = () => ({get: (k) => req(() => data.get(k)), put: (v, k) => req(() => {
        if (mode !== 'readwrite') throw new Error('ro');
        if (failPut && k === failPut) { const e = new Error('Key already exists'); e.name = 'ConstraintError'; throw e; }
        data.set(k, v); return k; }), delete: (k) => req(() => { data.delete(k); })});
      return tx;
    }
    // the browser drops the connection (iOS back from the background)
    loseConnection() { this.lost = true; stats.live.delete(this); this.onclose && this.onclose(); }
    // r1b F3 order: a forced close aborts the running transactions first; onclose comes later (or never)
    forceLoss(errorName = 'AbortError', closeAfter = 30) {
      this.lost = true; stats.live.delete(this);
      for (const tx of this.pending) {
        tx.aborted = true; tx.error = errorName ? Object.assign(new Error('aborted'), {name: errorName}) : null;
        tx.onabort && tx.onabort();
      }
      this.pending.clear();
      if (closeAfter !== null) setTimeout(() => this.onclose && this.onclose(), closeAfter);
    }
  }
  const indexedDB = {
    open() {
      stats.opens++;
      const r = {};
      later(() => {
        if (failOpen || stats.failOpen) { r.error = new Error('UnknownError'); r.onerror && r.onerror(); return; }
        r.result = new DB(); if (stats.opens === 1) r.onupgradeneeded && r.onupgradeneeded(); r.onsuccess && r.onsuccess();
      });
      return r;
    },
  };
  return {indexedDB, data, stats};
}
async function withStore(tag, opts, body) {
  const old = globalThis.indexedDB, F = fakeIDB(opts);
  globalThis.indexedDB = F.indexedDB;
  try { const S = await import('../public/js/store.js?' + tag); await body(S, F); } finally { globalThis.indexedDB = old; }
}

test('W12: many key-value operations share one connection', () => withStore('w12a', {}, async (S, F) => {
  for (let i = 0; i < 40; i++) { await S.dbPut('k' + i, i); assert.equal(await S.dbGet('k' + i), i); }
  await S.dbDel('k0');
  assert.equal(await S.dbGet('k0'), undefined);
  assert.equal(F.stats.opens, 1, 'one open for 82 operations');
  assert.equal(F.data.get('k39'), 39, 'written to the database, not to the memory fallback');
}));

test('W12: concurrent first operations wait for the same open', () => withStore('w12b', {}, async (S, F) => {
  await Promise.all(Array.from({length: 10}, (_, i) => S.dbPut('c' + i, i)));
  assert.equal(F.stats.opens, 1);
  assert.equal(F.data.size, 10);
}));

test('W12: a connection the browser lost is replaced, and storage stays persistent', () => withStore('w12c', {}, async (S, F) => {
  await S.dbPut('a', 1);
  const [db] = F.stats.live; db.loseConnection();
  await S.dbPut('b', 2);
  assert.equal(F.stats.opens, 2, 'reopened once');
  assert.equal(F.data.get('b'), 2, 'the write reached the database');
  const [db2] = F.stats.live; db2.lost = true;              // lost without a close event: the transaction itself throws
  assert.equal(await S.dbGet('a'), 1);
  assert.equal(F.stats.opens, 3);
  await S.dbPut('c', 3);
  assert.equal(F.data.get('c'), 3, 'still persistent after a silent loss');
  assert.equal(F.stats.opens, 3);
}));

test('W12: another tab upgrading closes this connection; the next operation opens a new one', () => withStore('w12d', {}, async (S, F) => {
  await S.dbPut('a', 1);
  const [db] = F.stats.live; db.onversionchange();
  assert.equal(db.closed, true);
  assert.equal(await S.dbGet('a'), 1);
  assert.equal(F.stats.opens, 2);
}));

// Security review r1 (W-1): the memory store needs a READABLE localStorage with no marker / install id in it (a browser
// always has one; node does not) — this test now supplies an empty one.
test('W1 regression: a store that never opens falls back to memory and keeps working', () => withStore('w12e', {failOpen: true}, async (S, F) => {
  const had = Object.getOwnPropertyDescriptor(globalThis, 'localStorage'), m = new Map();
  Object.defineProperty(globalThis, 'localStorage', {configurable: true, value: {getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => { m.set(k, String(v)); }, removeItem: (k) => { m.delete(k); }}});
  try {
  await S.dbPut('host', {approved: true});
  assert.deepEqual(await S.dbGet('host'), {approved: true});
  assert.equal(F.data.size, 0);
  const opens = F.stats.opens;
  await S.dbPut('x', 1);
  assert.equal(F.stats.opens, opens, 'no further opens once in memory mode');
  } finally { if (had) Object.defineProperty(globalThis, 'localStorage', had); else delete globalThis.localStorage; }
}));

// P545: the background updates of the pairing record (dbEditHost) and the copy the reconnect ladder falls back to (lastHost)
test('dbEditHost: one transaction; a deleted record is never written back', () => withStore('edit-a', {}, async (S, F) => {
  await S.dbPut('host', {approved: true, name: 'old'});
  assert.deepEqual(await S.dbEditHost((h) => h && {...h, name: 'new'}), {approved: true, name: 'new'});
  assert.deepEqual(F.data.get('host'), {approved: true, name: 'new'});
  assert.deepEqual(S.lastHost(), {approved: true, name: 'new'});
  assert.deepEqual(await S.dbEditHost(() => false), {approved: true, name: 'new'}, 'nothing to change: the record as it is');
  await S.dbDel('host');
  assert.equal(await S.dbEditHost((h) => h && {...h, name: 'late'}), undefined);
  assert.equal(F.data.has('host'), false, 'stays deleted');
  assert.equal(S.lastHost(), undefined);
}));
test('dbEditHost: a store that cannot be read keeps lastHost (0311: the next reconnect needs it)', () => withStore('edit-b', {}, async (S, F) => {
  await S.dbPut('host', {approved: true, channel: 'c'});
  F.stats.failOpen = true;
  const [db] = F.stats.live; db.loseConnection();
  await assert.rejects(S.dbEditHost((h) => ({...h, name: 'x'})), S.isStorageError);
  assert.deepEqual(S.lastHost(), {approved: true, channel: 'c'});
}));
test('dbEditHost: a write that failed is unknown, so lastHost is forgotten', () => withStore('edit-c', {failPut: 'host'}, async (S, F) => {
  F.data.set('host', {approved: true});
  await S.dbGet('host');
  await assert.rejects(S.dbEditHost((h) => ({...h, name: 'x'})), S.isStorageError);
  assert.equal(S.lastHost(), undefined);
}));

const tick = () => new Promise((r) => setImmediate(r));
// by wall clock, not by a count of ticks: a re-open answers on a 0 ms timer, which 200 immediates can outrun on a busy machine
async function pendingOn(F, n) { for (const end = Date.now() + 2000; Date.now() < end;) { const [db] = F.stats.live; if (db && db.pending.size >= n) return db; await tick(); } throw new Error('no pending transactions'); }

for (const [name, closeAfter] of [['AbortError', 30], ['UnknownError', 30], [null, null]]) {
  test(`r1b F3: abort (${name ?? 'no error'}) before close — pending read and write finish on a fresh connection`, () =>
    withStore('f3-' + (name || 'null'), {reqDelay: 15}, async (S, F) => {
      await S.dbPut('host', {approved: true});                 // persisted pairing state
      const read = S.dbGet('host'), write = S.dbPut('draft', 'x');
      const db = await pendingOn(F, 2);
      db.forceLoss(name, closeAfter);                         // aborts land before onclose (or with no onclose at all)
      assert.deepEqual(await read, {approved: true}, 'the read is served from the database, not empty memory');
      assert.equal(await write, 'draft');
      assert.equal(F.data.get('draft'), 'x', 'the write reached the database');
      assert.equal(F.stats.opens, 2, 'one fresh connection for both');
      await new Promise((r) => setTimeout(r, 40));
      assert.deepEqual(await S.dbGet('host'), {approved: true}, 'later operations stay on the database');
      assert.equal(F.stats.opens, 2);
    }));
}

test('r1b F3: InvalidStateError / TransactionInactiveError from a dying connection retry once', () => withStore('f3-ise', {}, async (S, F) => {
  await S.dbPut('host', 1);
  const [db] = F.stats.live; db.lost = true;               // transaction() throws InvalidStateError, no close event
  assert.equal(await S.dbGet('host'), 1);
  assert.equal(F.stats.opens, 2);
  const [db2] = F.stats.live; db2.lost = true; db2.lostName = 'TransactionInactiveError';
  await S.dbPut('k', 3);
  assert.equal(F.data.get('k'), 3);
  assert.equal(F.stats.opens, 3);
}));

// Audit 2026-11-22 (N-W1): these two controls used to assert the memory fallback. Once IndexedDB worked on the page a failure
// is a StorageError — nothing is served from, or written to, the memory map — and the next operation opens the store again.
test('r1b F3 control: a store error (ConstraintError) is not retried and is surfaced (N-W1: no memory fallback)', () =>
  withStore('f3-store', {failPut: 'bad'}, async (S, F) => {
    await S.dbPut('host', 1);
    await assert.rejects(S.dbPut('bad', 2), {name: 'StorageError'});
    assert.equal(F.stats.opens, 1, 'no reconnect for a store error');
    assert.equal(F.data.has('bad'), false);
    assert.equal(await S.dbGet('bad'), undefined, 'read from the database: nothing was kept in memory');
    assert.equal(await S.dbGet('host'), 1, 'the real records are still there');
    assert.equal(F.stats.opens, 2, 'the failed connection was dropped; the next operation opened a new one');
  }));

test('r1b F3 control: a fresh connection that fails again is surfaced — only one retry (N-W1: no memory fallback)', () => withStore('f3-twice', {reqDelay: 15}, async (S, F) => {
  await S.dbPut('host', 1);
  const read = S.dbGet('host');
  (await pendingOn(F, 1)).forceLoss('AbortError', null);
  const second = await pendingOn(F, 1);                       // the retry's transaction on connection 2
  second.forceLoss('AbortError', null);
  await assert.rejects(read, {name: 'StorageError'});
  assert.equal(F.stats.opens, 2, 'exactly one retry');
  assert.equal(await S.dbGet('host'), 1, 'the next attempt reads the real record');
  assert.equal(F.stats.opens, 3);
}));
