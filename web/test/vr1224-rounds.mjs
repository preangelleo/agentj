// vr-cloud-pending-cards-1224: 20 rounds each — answered without a connection, on two devices at once, across a reload, on
// another device, across a host kill. Every time: the Agent hears one answer, and every device shows the same list.
//   node web/test/vr1224-rounds.mjs offline|two|reload|device|restart      VR1224_ROUNDS=20
import { world, suite, waitBadge, onPage, answer, settledSays, clean, evaluate, waitFor, waitState, sleep, assert, reload, rowsOf, openList, row, shot } from './vr1224-lib.mjs';

const which = process.argv[2], N = Number(process.env.VR1224_ROUNDS || 20), W = await world(), S = suite();
const ask = (n) => W.add(`第 ${n} 件：现在发布吗？\n\n[发布${n}](reply:发布${n}) · [先不发${n}](reply:先不发${n})`);
const down = async (...ps) => { W.fake.setUp(false); for (const p of ps) await waitFor(p, `window.__ajState!=='ready'`); };
const clear = (p) => waitFor(p, `!!document.elementFromPoint(innerWidth/2,innerHeight/2)?.closest('#deck,#rm,main')`, 12000);   // 「已重新连上」 has gone
const back = async (...ps) => { W.fake.setUp(true); for (const p of ps) { await waitState(p, 'ready', 20000); await clear(p); } };
/** Nothing waits any more, here and on the computer, and the Agent has heard exactly `count` answers. */
async function same(count, ...ps) {
  await settledSays(W, count, 15000);
  for (const p of ps) await waitBadge(p, null, 10000);
  await sleep(120);
  const v = await W.view();
  assert.equal(v.got.length, count, 'the Agent hears it once: ' + JSON.stringify(v.got.slice(-3)));
  assert.deepEqual(v.list.items, []);
  for (const p of ps) await waitFor(p, `document.querySelectorAll('#outbox > *').length===0`, 6000);
  assert.equal((await W.view()).got.length, count, 'and nothing more after the queue is empty');
}

const rounds = {
  async offline() {
    const p = await W.open();
    for (let n = 1; n <= N; n++) {
      await ask(n); await onPage(p, `第 ${n} 件`); await waitBadge(p, 1);
      await down(p); await answer(p, `发布${n}`); await waitBadge(p, null);          // it is settled for him at once
      if (n % 4 === 0) { await reload(p, W.web.url).catch(() => {}); await sleep(50); }   // the page is even closed in between
      await back(p); await same(n, p);
      assert.equal((await W.view()).got.at(-1).split('\n').at(-1), `发布${n}`);
    }
    clean(p, [/WebSocket|ws:/]);
  },
  async two() {
    const a = await W.open(), b = await W.open({ width: 1024 });
    for (let n = 1; n <= N; n++) {
      await ask(n); await Promise.all([a, b].map((p) => onPage(p, `第 ${n} 件`))); await Promise.all([a, b].map((p) => waitBadge(p, 1)));
      if (n % 3 === 0) { await down(a, b); }                                         // both without a connection, both answer
      await Promise.all([answer(a, `发布${n}`), answer(b, `先不发${n}`)]);
      if (n % 3 === 0) await back(a, b);
      await same(n, a, b);
    }
    clean(a, [/WebSocket|ws:/]); clean(b, [/WebSocket|ws:/]);
  },
  async reload() {
    const p = await W.open();
    for (let n = 1; n <= N; n++) {
      await ask(n); await waitBadge(p, 1);
      await reload(p, W.web.url); await waitBadge(p, 1); await onPage(p, `第 ${n} 件`);
      if (n % 2) W.dropAckOnce();                                                    // it arrived, the answer to the page did not
      await answer(p, `发布${n}`);
      if (n % 4 < 2) { await sleep(n * 7); await reload(p, W.web.url); }
      await same(n, p);
    }
    clean(p, [/WebSocket|ws:/]);
  },
  async device() {
    const ps = [await W.open(), await W.open({ width: 1024 })];
    for (let n = 1; n <= N; n++) {
      if (n % 5 === 0) { const old = ps.shift(); W.pages.splice(W.pages.indexOf(old), 1); await old.dispose(); ps.push(await W.open({ width: n % 2 ? 390 : 1024 })); }
      const one = await ask(n), keep = await ask(100 + n), [a, b] = n % 2 ? ps : [ps[1], ps[0]];
      for (const p of ps) { await waitBadge(p, 2); await openList(p); }
      assert.deepEqual(await rowsOf(a), await rowsOf(b), 'both devices show the same rows');
      assert.deepEqual((await rowsOf(a)).map((x) => Number(x.id)), [one, keep]);
      for (const p of ps) await evaluate(p, `(document.getElementById('pendClose').click(),true)`);
      await onPage(a, `第 ${100 + n} 件`); await answer(a, `发布${100 + n}`);
      for (const p of ps) await waitBadge(p, 1);
      assert.deepEqual(await W.ids(), [one]);
      await openList(b); await evaluate(b, `(document.querySelector('#pendList .penddrop').click(),true)`);
      await same(n, ...ps);
    }
  },
  async restart() {
    const p = await W.open(); let again = 0, unsure = 0;
    for (let n = 1; n <= N; n++) {
      await ask(n); await onPage(p, `第 ${n} 件`); await waitBadge(p, 1);
      if (n % 4 === 1) { await W.restart(); await waitState(p, 'ready', 20000); await waitBadge(p, 1); await answer(p, `发布${n}`); }
      else if (n % 4 === 2) { await answer(p, `发布${n}`); await settledSays(W, n); await W.restart(); }
      else { await answer(p, `发布${n}`); await sleep((n * 13) % 40); await W.restart(); }      // killed while it is on its way
      await waitState(p, 'ready', 20000);
      await waitFor(p, `document.querySelectorAll('#outbox > *').length===0`, 20000); await sleep(200);
      // killed after the receipt, before the Agent had the words: never sent twice by itself, and never lost — it still waits
      const v = await W.view();
      if (v.got.length < n) { again++; assert.equal(v.list.items.length, 1, 'not heard, so it still waits'); await waitBadge(p, 1); await openList(p); await row(p, v.list.items[0].id); await onPage(p, `第 ${n} 件`); await answer(p, `发布${n}`); }   // the newest page is the lost answer
      else if (v.list.items.length) {
        // killed between the Agent's hearing it and the receipt's word for that: the computer can not know, says so on a page of its
        // own (as before this list), and the question waits. Never sent again by itself; the Agent, which did hear it, takes it down.
        unsure++; assert.equal(v.list.items.length, 1); await waitBadge(p, 1);
        assert.ok(v.turns.some((x) => x.src.k === 'sys' && /还没确认/.test(x.reply.text)) || v.turns.some((x) => x.end === 'failed'), 'the computer says it is not sure');
        await W.op('ctl', { req: { op: 'done', ids: [v.list.items[0].id] } });
      }
      await same(n, p);
    }
    console.log(`     answered again by hand after a kill in the middle: ${again}; heard, but the computer could not know: ${unsure}`);
    clean(p, [/WebSocket|ws:/]);
  },
};
await S.check(`${which} × ${N}`, rounds[which]);
if (S.failed()) for (const p of W.pages) await shot(p, 'fail-' + which + W.pages.indexOf(p)), console.log(await evaluate(p, `JSON.stringify([window.__ajState,document.getElementById('toast').textContent,document.getElementById('words').textContent.slice(0,120),document.querySelectorAll('#outbox > *').length])`).catch(String), p.problems.slice(-3));
if (S.failed()) { const v = await W.view(); console.log(JSON.stringify([v.list, v.got.slice(-3), v.turns.slice(-3), W.fake.log.filter((m) => m.t === 'say').slice(-4), W.trace?.slice(-12)])); }
await W.stop(); S.end();
