// vr-cloud-red-popup-tail-1222 · a recording that has just begun survives the start-up scan (Chromium, real IndexedDB).
// pending() runs once shortly after every connection and purges empty leftovers of an earlier page. A take whose first chunk was
// still on its way looked exactly like one: its row was deleted, the later chunks became orphans, and after a reload the recording
// was silently gone (p182 went red under load). A real leftover — an empty take of an earlier page — must still be purged.
import assert from 'node:assert/strict';
import { startWebServer } from './serve.mjs';
import { launch, newPage, navigate, evaluate } from './browser.mjs';

const web = await startWebServer(), B = await launch();
let pass = 0;
const REC = `const r = await import('./js/longrec.js'); const chunk = () => new Blob([new Uint8Array(1024)], { type: 'audio/webm' });
  const rows = (s) => new Promise((ok, no) => { const o = indexedDB.open('agentj-rec', 1); o.onerror = () => no(o.error); o.onsuccess = () => {
    const g = o.result.transaction([s]).objectStore(s).getAll(); g.onsuccess = () => { o.result.close(); ok(g.result); }; g.onerror = () => no(g.error); }; });`;
const run = (p, body) => evaluate(p, `(async () => { ${REC} ${body} })()`);
try {
  const p = await newPage(B, 390, 844, 'light', { allow: [web.url] });
  try {
    await navigate(p, web.url);
    // 1. the scan falls between the start of the recording and its first chunk, then the page goes away without closing the segment
    const id = await run(p, `const id = await r.startTake('audio/webm'); const seen = await r.pending();
      if (seen.length) throw new Error('an empty take was offered'); await r.addChunk(id, 0, 0, chunk(), 5000); await r.addChunk(id, 0, 1, chunk(), 5000); return id;`);
    assert.deepEqual((await run(p, `return rows('takes')`)).map((t) => t.id), [id], 'the live take keeps its row');
    await navigate(p, web.url);
    const back = await run(p, `return r.pending()`);
    assert.deepEqual(back.map((t) => [t.id, t.segs.map((s) => [s.n, s.ms])]), [[id, [[0, 10000]]]], 'the reloaded page offers the recording');
    await run(p, `await r.dropTake(${JSON.stringify(id)})`); pass++;
    // 2. the same with a segment already closed too short to keep: only the live page's row stays, nothing is offered
    const short = await run(p, `const id = await r.startTake('audio/webm'); await r.closeSeg(id, 0, 100); await r.pending();
      await r.addChunk(id, 1, 0, chunk(), 5000); return id;`);
    await navigate(p, web.url);
    assert.deepEqual((await run(p, `return r.pending()`)).map((t) => [t.id, t.segs.map((s) => s.n)]), [[short, [1]]], 'the next segment is recoverable');
    await run(p, `await r.dropTake(${JSON.stringify(short)})`); pass++;
    // 3. an empty take of an earlier page is a leftover and is purged as before
    await run(p, `await r.startTake('audio/webm')`);
    assert.equal((await run(p, `return rows('takes')`)).length, 1);
    await navigate(p, web.url);
    assert.deepEqual(await run(p, `return r.pending()`), []);
    assert.deepEqual([await run(p, `return rows('takes')`), await run(p, `return rows('chunks')`)], [[], []], 'an earlier page\'s empty take is purged'); pass++;
    // 4. the mark of a live take goes with the take: once dropped (as a whole, with its last segment, or by unpairing), an empty row
    //    under the same id is a leftover like any other
    const ROW = `const put = (id) => new Promise((ok, no) => { const o = indexedDB.open('agentj-rec', 1); o.onupgradeneeded = () => { o.result.createObjectStore('takes', { keyPath: 'id' });
      o.result.createObjectStore('chunks', { keyPath: ['take', 'seg', 'i'] }); }; o.onsuccess = () => { const t = o.result.transaction(['takes'], 'readwrite');
      t.objectStore('takes').put({ id, t0: Date.now(), mime: 'audio/webm', segs: {} }); t.oncomplete = () => { o.result.close(); ok(); }; t.onerror = () => no(t.error); }; o.onerror = () => no(o.error); });`;
    for (const [how, drop] of [['dropTake', 'await r.dropTake(id)'], ['dropSeg', 'await r.addChunk(id, 0, 0, chunk(), 5000); await r.dropSeg(id, 0)'], ['wipe', 'await r.wipe()']]) {
      const left = await run(p, `${ROW} const id = await r.startTake('audio/webm'); await r.pending(); if ((await rows('takes')).length !== 1) throw new Error('live row lost');
        ${drop}; await put(id); await r.pending(); return rows('takes');`);
      assert.deepEqual(left, [], how + ' forgets the take'); pass++;
    }
  } finally { await p.dispose(); }
  console.log('p1222-rec-live-take: PASS', pass);
} finally { await B.close(); await web.stop(); }
