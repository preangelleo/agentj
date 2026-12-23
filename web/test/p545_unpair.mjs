#!/usr/bin/env node
// P545 — an unpair (or a removal) on a seat's own page is final, also when the browser's storage does not play along. REAL web
// client in headless Chromium, synthetic Noise hosts (fakehost.mjs). "Held" = another tab of the same browser keeps a write
// transaction open on that database, so this page's own transactions on it wait until that tab lets go. Walks:
//   F1 the root page's database is held: the page says "disconnected" at once and ends on the pairing page; a start with it held
//      comes up too; the same with the seat's own database held as well (a browser whose storage does not answer)
//   F2 the root page and the seat's page are both paired: unpaired on the seat's page it stays unpaired, the root page keeps its
//      own pairing; a new pairing connects the seat's page again; and the copy whose movedTo mark could not be written goes too
//   F3 the seat moves to a new host while the owner unpairs: nothing is written back, the new seat keeps no copy
//   F4 records that could not be deleted are named in a sentence and go at the next start that can delete them
//   R  what an independent review found: an unpair on the root page counts for the seat's page too; a new pairing never brings the
//      old record back; pairings are told apart by their own number, not by the device key they share; and a failed move leaves no copy
//   P  what the second review found (PR #51), each with the tabs of ONE browser: P1 a root tab left open never connects again with
//      what a seat's page has unpaired (also held storage, also records made before pairing numbers); P2 a pairing of the root
//      page's own, made before there were numbers, is not deleted with the seat's; P3 an unpair removes the pairing this tab shows,
//      not a newer one of another tab; P4 the same for a removal by the computer; P5 the root page unpaired while a seat's page
//      takes its records over: they go again; P6 a mark left behind by an older version of the page does not break a move
//   F5 removed by the computer: the pairing another tab has made with another computer meanwhile is not touched
// Usage: node web/test/p545_unpair.mjs [F1a F1b …]
import { createHash } from 'node:crypto';
import { setTimeout as sleep } from 'node:timers/promises';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launchBrowser } from '../../tests/lib/browser.mjs';

let failed = 0;
const LEFT = /^已断开。浏览器这次没能删掉旧的配对记录，下次打开这个网页时会自动再删。$/;
// js/seats.js seatId (as in p550_seatmove.mjs)
function seatId(channel) {
  const d = createHash('sha256').update('agentj/seat-url/v1\n' + channel).digest();
  let n = 0n, out = '';
  for (let i = 0; i < 5; i++) n = (n << 8n) | BigInt(d[i]);
  for (let i = 0; i < 8; i++) out += 'abcdefghijklmnopqrstuvwxyz234567'[Number((n >> BigInt(35 - 5 * i)) & 31n)];
  return out;
}
const web = await startWebServer();
const browser = await launchBrowser();
const READY = `document.getElementById('status')?.dataset.state === 'ready'`;
const shown = (id) => `(() => { const e = document.getElementById('${id}'); return !!e && !e.closest('[hidden]') && e.getClientRects().length > 0; })()`;
const STARTED = `${READY} || ${shown('rv-card')}`;                 // main()'s last step on an unpaired page draws rv-card
const yes = (p) => p.then(() => true, () => false);

/** One phone: a browser context with the page and a second tab (`tab`) that looks at the stored records and holds databases. */
async function phone() {
  const p = await browser.newPage();
  const tab = await browser.newPage(390, 844, { context: p.browserContextId });
  await tab.goto(web.url + 'robots.txt');
  await tab.waitFor(`location.pathname === '/robots.txt' && document.readyState === 'complete'`);
  const open = (name) => `new Promise((res, rej) => { const r = indexedDB.open(${JSON.stringify(name)}); r.onupgradeneeded = () => r.transaction.abort(); r.onerror = (e) => { e.preventDefault(); res(null); }; r.onsuccess = () => res(r.result); })`;
  p.rec = (name, key = 'host') => tab.eval(`${open(name)}.then((db) => db && new Promise((res) => { const q = db.transaction('kv').objectStore('kv').get(${JSON.stringify(key)});
    q.onsuccess = () => { db.close(); const h = q.result; res(h === undefined ? null : ${JSON.stringify(key)} === 'host' ? { channel: h.channel, approved: h.approved, movedTo: h.movedTo || null, dk: h.dk, pn: h.pn || null, removed: h.removed || null } : true); }; }))`);
  p.hold = (name) => tab.eval(`${open(name)}.then((db) => new Promise((res) => { (window.held ||= {})[${JSON.stringify(name)}] = true; const tx = db.transaction('kv', 'readwrite'), st = tx.objectStore('kv');
    tx.oncomplete = () => db.close(); let first = true; const go = () => { if (first) { first = false; res(true); } if (window.held[${JSON.stringify(name)}]) st.get('host').onsuccess = go; }; st.get('host').onsuccess = go; }))`);
  // change the stored pairing from the other tab: `js` works on `h`; the way to make records of an older version of the page
  p.edit = (name, js) => tab.eval(`${open(name)}.then((db) => new Promise((res) => { const tx = db.transaction('kv', 'readwrite'), st = tx.objectStore('kv'); st.get('host').onsuccess = (e) => { const h = e.target.result; ${js}; st.put(h, 'host'); }; tx.oncomplete = () => { db.close(); res(true); }; }))`);
  p.mark = (id) => tab.eval(`localStorage.getItem('aj.unpaired${id ? '@' + id : ''}')`);
  p.another = () => another(p);
  p.letGo = (name) => tab.eval(`(window.held[${JSON.stringify(name)}] = false, true)`);
  drive(p);
  p.tab = tab;
  return p;
}
/** What a page of ours can do; also for a second page of the same browser (`another`). */
function drive(p) {
  p.path = () => p.eval('location.pathname');
  p.text = (id) => p.eval(`(() => { const e = document.getElementById('${id}'); return e.closest('[hidden]') ? '' : e.textContent; })()`);
  p.start = async (url) => { await p.goto(url); await p.waitFor(`document.readyState === 'complete' && location.href.startsWith(${JSON.stringify(url)})`); return yes(p.waitFor(STARTED, 90000)); };
  p.pair = async (host, url) => { await p.goto(host.newPairing(url)); await p.waitState('awaiting-approval', 90000); await host.approve(); await p.waitState('ready', 60000); };
  p.unpair = async () => { await p.click('#unpair'); await p.waitFor(shown('confirm')); await p.click('#confirm-yes'); };
  p.view = () => p.eval(`document.body.dataset.view + '/' + document.getElementById('status').dataset.state`);
  return p;
}
const another = async (p) => drive(await browser.newPage(390, 844, { context: p.browserContextId }));
/** The connection drops: has the computer accepted this browser again within `ms`? (its side, not what the page says) */
async function resumed(host, ms = 13000) {
  host.kick();
  for (let i = 0; i < 100 && host.devs.length; i++) await sleep(20);
  for (const end = Date.now() + ms; Date.now() < end; await sleep(50)) if (host.devs.length) return true;
  return false;
}
/** A phone paired on the root page whose pairing has moved to the seat's page (Settings 「改用本席位专属网址」, or opened there). */
async function moved(host) {
  const p = await phone(), A = seatId(host.channel);
  await p.pair(host, web.url);
  await p.goto(`${web.url}${A}/`);
  await p.waitFor(`location.pathname === '/${A}/' && ${READY}`, 90000);
  return { p, A, own: 'agentjarvis@' + A };
}
/** No longer "connected" soon after the tap — long before any storage bound (6 s) could have ended. */
const saysSo = (p) => yes(p.waitFor(`!(${READY})`, 3000));
const ends = (p) => yes(p.waitFor(`document.body.dataset.view === 'pair'`, 25000));

const KEPT = /^已断开。这个浏览器里还留着一条旧的配对记录，不会再用它连接/, OTHER = /^这个页面原来的配对已断开。这个浏览器后来又做了一次新的配对，没有动它/;
const ROOT = 'agentjarvis', OLD = 'delete h.pn';                    // OLD: as an older version of the page wrote it, no pairing number
/** The root page stays open in one tab, the seat's page is open in another: both connected. */
async function twoTabs(host, old = '') {
  const root = await phone(), A = seatId(host.channel), own = ROOT + '@' + A;
  await root.pair(host, web.url);
  const seat = await root.another();
  await seat.goto(`${web.url}${A}/`);
  await seat.waitFor(`location.pathname === '/${A}/' && ${READY}`, 90000);
  if (old) { await root.edit(ROOT, old); await root.edit(own, OLD); }
  return { root, seat, A, own };
}
/** Runs before the page's own scripts. */
const before = (p, source) => p.send('Page.addScriptToEvaluateOnNewDocument', { source });
/** Two pairings of one browser with one computer, one on each page, with one device key, neither with a number. */
async function oldPair(host) {
  const { p, A, own } = await moved(host);
  await p.unpair(); await ends(p);
  await p.pair(host, `${web.url}${A}/`);
  await p.pair(host, web.url);
  await p.edit(ROOT, OLD); await p.edit(own, OLD);
  return { p, A, own };
}

const CASES = {
  async F1a(check, host) {
    const { p, A, own } = await moved(host);
    check((await p.rec('agentjarvis'))?.movedTo === A, 'the root page holds its moved copy');
    await p.hold('agentjarvis');
    await p.unpair();
    check(await saysSo(p), `root database held, 解绑 → no longer 「已连接」 at once (${await p.view()})`);
    check(await ends(p), `and the page ends on the pairing page, the database still held (${await p.view()})`);
    check(LEFT.test(await p.text('pair-error')), `F4: it says in a sentence that the old record is still there (「${await p.text('pair-error')}」)`);
    check(await p.start(`${web.url}${A}/`) && !(await p.eval(READY)), `reloaded with it still held: the page starts and stays unpaired (${await p.view()})`);
    check(LEFT.test(await p.text('pair-error')), `F4: and says it again (「${await p.text('pair-error')}」)`);
    await p.letGo('agentjarvis');
    check(await p.start(`${web.url}${A}/?again`) && !(await p.eval(READY)) && await p.rec('agentjarvis') === null && await p.rec(own) === null,
      `F4: the next start deletes it (${await p.view()}, root ${JSON.stringify(await p.rec('agentjarvis'))})`);
    check(await p.text('pair-error') === '', 'F4: and has nothing more to say');
    check(await p.start(web.url) && !(await p.eval(READY)) && await p.path() === '/', 'the root page starts empty');
  },
  async F1b(check, host) {
    const { p, A, own } = await moved(host);
    await p.hold('agentjarvis'); await p.hold(own);
    await p.unpair();
    check(await saysSo(p), `both databases held (storage does not answer), 解绑 → no longer 「已连接」 at once (${await p.view()})`);
    check(await ends(p), `and the page ends on the pairing page (${await p.view()})`);
    check(LEFT.test(await p.text('pair-error')), `F4: with the sentence (「${await p.text('pair-error')}」)`);
    await p.letGo('agentjarvis'); await p.letGo(own);
    check((await p.rec(own))?.approved === true, 'its own record is really still there, approved');
    const n = host.conns;
    check(await p.start(`${web.url}${A}/`) && !(await p.eval(READY)) && host.conns === n, `the next start never connects with it (${await p.view()})`);
    check(await p.rec(own) === null && await p.rec('agentjarvis') === null && await p.rec(own, 'local') === null, 'F4: and deletes it, the root copy and the sealed records\' key');
  },
  async F1c(check, host) {
    const p = await phone(), A = seatId(host.channel);
    await p.pair(host, web.url);
    await p.hold('agentjarvis');
    check(await p.start(`${web.url}${A}/`), `the seat's page starts while the root's database is held (${await p.view()})`);
  },
  async F2a(check, host) {
    const p = await phone(), A = seatId(host.channel), own = 'agentjarvis@' + A;
    await p.pair(host, `${web.url}${A}/`);
    await p.pair(host, web.url);
    const root = await p.rec('agentjarvis'), seat = await p.rec(own);
    check(root?.approved && seat?.approved && !root.movedTo && root.dk !== seat.dk, 'the root page and the seat\'s page are each paired, with their own keys');
    await p.start(`${web.url}${A}/`);
    await p.waitState('ready');
    await p.unpair();
    check(await ends(p) && await p.text('pair-error') === '', `unpaired on the seat's page, nothing left over (${await p.view()})`);
    check(await p.start(`${web.url}${A}/?again`) && !(await p.eval(READY)) && await p.rec(own) === null, `reloaded: it stays unpaired (${await p.view()})`);
    check(await p.start(web.url) && await p.eval(READY) && await p.path() === '/', 'the root page\'s own pairing still works');
    await p.pair(host, `${web.url}${A}/`);
    check(await p.start(`${web.url}${A}/`) && await p.eval(READY), 'a new pairing on the seat\'s page connects it again, also after a reload');
  },
  async F2b(check, host) {
    const p = await phone(), A = seatId(host.channel), own = 'agentjarvis@' + A;
    await p.pair(host, web.url);
    // the seat's page takes the pairing over, but its mark on the root's record cannot be written
    const { identifier } = await p.send('Page.addScriptToEvaluateOnNewDocument', { source: `(() => { const put = IDBObjectStore.prototype.put;
      IDBObjectStore.prototype.put = function (v, k) { if (this.transaction.db.name === 'agentjarvis' && k === 'host' && v.movedTo) throw new DOMException('full', 'QuotaExceededError'); return put.apply(this, arguments); }; })()` });
    await p.goto(`${web.url}${A}/`);
    await p.waitFor(`location.pathname === '/${A}/' && ${READY}`);
    await p.send('Page.removeScriptToEvaluateOnNewDocument', { identifier });
    const root = await p.rec('agentjarvis');
    check(root?.approved && !root.movedTo && root.dk === (await p.rec(own))?.dk, 'taken over from the root page, whose copy could not be marked');
    await p.unpair();
    check(await ends(p), 'unpaired on the seat\'s page');
    check(await p.start(`${web.url}${A}/?again`) && !(await p.eval(READY)), `reloaded: it stays unpaired (${await p.view()})`);
    check(await p.rec('agentjarvis') === null, 'and the unmarked copy is gone');
  },
  async F3a(check, host, next) {
    const { p, A, own } = await moved(host), B = seatId(next.channel), theirs = 'agentjarvis@' + B;
    // the new seat's page has been opened here before, so its database exists and can be held
    await p.tab.eval(`new Promise((res) => { const r = indexedDB.open('${theirs}', 1); r.onupgradeneeded = () => r.result.createObjectStore('kv'); r.onsuccess = () => { r.result.close(); res(true); }; })`);
    next.trust(host.allowList());
    await p.hold(theirs);
    await host.send({ t: 'host_moved', relay: next.relay, channel: next.channel, hostPub: next.hostPub, name: 'Mac mini' });
    await p.waitFor(shown('confirm'));
    await p.eval(`(() => { const tx = IDBDatabase.prototype.transaction; IDBDatabase.prototype.transaction = function (n, m) { if (this.name === '${theirs}' && m === 'readwrite') window.__copying = true; return tx.apply(this, arguments); }; return true; })()`);
    await p.click('#confirm-yes');                                 // 「切过去」 …
    await p.waitFor('window.__copying');                           // … the copy to the new seat waits for the held database …
    await p.unpair();                                              // … and the owner unpairs
    check(await ends(p), `unpaired while the move was under way (${await p.view()})`);
    await p.letGo(theirs);
    let left; for (let i = 0; i < 100 && (left = await p.rec(theirs)) !== null; i++) await p.tab.eval('new Promise((r) => setTimeout(() => r(true), 100))');
    check(left === null, `the copy just written to the new seat goes again (${JSON.stringify(left)})`);
    check(await p.path() === `/${A}/` && await p.rec(own) === null, `this seat's record is not written back, no jump to the new seat (${await p.path()}, ${JSON.stringify(await p.rec(own))})`);
    check(await p.start(`${web.url}${B}/`) && !(await p.eval(READY)), `the new seat's page is not paired (${await p.view()})`);
    check(await p.start(`${web.url}${A}/`) && !(await p.eval(READY)) && await p.path() === `/${A}/`, `nor is this one after a reload (${await p.view()})`);
  },
  async F3b(check, host, next) {
    const p = await phone();
    await p.pair(host, web.url);
    next.trust(host.allowList());
    await host.send({ t: 'host_moved', relay: next.relay, channel: next.channel, hostPub: next.hostPub, name: 'Mac mini' });
    await p.waitFor(shown('confirm'));
    // another tab's unpair lands between the page's last look at the record and its write of the moved one
    await p.eval(`(() => { const get = IDBObjectStore.prototype.get; IDBObjectStore.prototype.get = function (k) { const q = get.apply(this, arguments);
      if (k === 'host' && !window.__gone) { window.__gone = 'asked'; const tx = this.transaction.db.transaction('kv', 'readwrite'); tx.objectStore('kv').delete('host'); tx.oncomplete = () => { window.__gone = 'done'; }; } return q; }; return true; })()`);
    await p.click('#confirm-yes');
    await p.waitFor(`window.__gone === 'done'`);
    check(await p.start(web.url) && !(await p.eval(READY)) && await p.rec('agentjarvis') === null, `root page: a record deleted meanwhile is not written back (${await p.view()}, ${JSON.stringify(await p.rec('agentjarvis'))})`);
  },
  async F3c(check, host, next) {
    const { p, own } = await moved(host), B = seatId(next.channel);
    next.trust(host.allowList());
    await host.send({ t: 'host_moved', relay: next.relay, channel: next.channel, hostPub: next.hostPub, name: 'Mac mini' });
    await p.waitFor(shown('confirm'));
    await p.click('#confirm-yes');
    check(await yes(p.waitFor(`location.pathname === '/${B}/' && ${READY}`, 25000)) && (await p.rec(own))?.movedTo === B, 'control: left alone, the move goes through to the new seat\'s page');
  },
  async R1(check, host) {
    const p = await phone(), A = seatId(host.channel);
    await p.pair(host, web.url);
    await p.hold('agentjarvis');
    await p.unpair();
    check(await ends(p) && LEFT.test(await p.text('pair-error')), `unpaired on the root page, its record could not be deleted (${await p.view()})`);
    await p.letGo('agentjarvis');
    check((await p.rec('agentjarvis'))?.approved === true, 'the record is still there');
    check(await p.start(`${web.url}${A}/`) && !(await p.eval(READY)), `the seat's page does not take it over (${await p.view()})`);
    check(await p.start(web.url) && !(await p.eval(READY)) && await p.rec('agentjarvis') === null, `the root page deletes it at its next start (${await p.view()})`);
  },
  async R2(check, host) {
    const p = await phone(), A = seatId(host.channel), own = 'agentjarvis@' + A;
    await p.pair(host, `${web.url}${A}/`);
    const old = (await p.rec(own)).pn;
    await p.hold(own);
    await p.unpair();
    check(await ends(p), 'unpaired on the seat\'s page, its record could not be deleted');
    await p.letGo(own);
    await p.pair(host, web.url);
    const now = (await p.rec('agentjarvis')).pn;
    check(!!old && !!now && old !== now && (await p.rec(own))?.pn === old, 'paired anew on the root page; the seat\'s old record is still there');
    check(await p.start(`${web.url}${A}/`) && (await p.rec(own))?.pn !== old, `opened again, the seat's page has dropped the old record (${await p.view()})`);
    check((await p.rec(own))?.pn === now && await p.eval(READY), 'and works with the new pairing');
  },
  async R3(check, host) {
    const { p, A, own } = await moved(host);
    await p.unpair(); await ends(p);
    await p.pair(host, `${web.url}${A}/`);
    await p.pair(host, web.url);
    const root = await p.rec('agentjarvis'), seat = await p.rec(own);
    check(!root.movedTo && root.pn !== seat.pn, `both pages paired anew (one device key: ${root.dk === seat.dk})`);
    await p.start(`${web.url}${A}/`); await p.waitState('ready');
    await p.unpair(); await ends(p);
    check((await p.rec('agentjarvis'))?.pn === root.pn && await p.start(web.url) && await p.eval(READY), `unpaired on the seat's page: the root page's own pairing stays (${await p.view()})`);
  },
  async R4(check, host, next) {
    const { p, A, own } = await moved(host), B = seatId(next.channel);
    next.trust(host.allowList());
    await host.send({ t: 'host_moved', relay: next.relay, channel: next.channel, hostPub: next.hostPub, name: 'Mac mini' });
    await p.waitFor(shown('confirm'));
    await p.eval(`(() => { const put = IDBObjectStore.prototype.put; IDBObjectStore.prototype.put = function (v, k) { if (this.transaction.db.name === '${own}' && k === 'host' && v.movedTo) { window.__failed = true; throw new DOMException('full', 'QuotaExceededError'); } return put.apply(this, arguments); }; return true; })()`);
    await p.click('#confirm-yes');
    await p.waitFor('window.__failed');
    let left; for (let i = 0; i < 50 && (left = await p.rec('agentjarvis@' + B)) !== null; i++) await p.tab.eval('new Promise((r) => setTimeout(() => r(true), 100))');
    check(left === null && (await p.rec(own))?.channel === host.channel && await p.path() === `/${A}/`, `the move could not be written down: it stays here, the new seat keeps no copy (${JSON.stringify(left)})`);
  },
  async R5(check, host, next) {
    const p = await phone(), A = seatId(host.channel), B = seatId(next.channel), theirs = 'agentjarvis@' + B;
    await p.pair(next, `${web.url}${B}/`);
    await p.hold(theirs); await p.unpair(); await ends(p); await p.letGo(theirs);
    await p.pair(host, `${web.url}${A}/`);
    next.trust(host.allowList());
    await host.send({ t: 'host_moved', relay: next.relay, channel: next.channel, hostPub: next.hostPub, name: 'Mac mini' });
    await p.waitFor(shown('confirm'));
    await p.click('#confirm-yes');
    check(await yes(p.waitFor(`location.pathname === '/${B}/' && ${READY}`, 25000)), `moved to a seat whose old record was still to be deleted: connected there (${await p.path()}, ${await p.view()})`);
  },
  async R6(check, host) {
    const { p, A } = await moved(host);
    await p.tab.eval(`(localStorage.setItem('aj.unpaired@${A}', '2.an-older-pairing'), true)`);
    check(await p.start(`${web.url}${A}/?again`) && await yes(p.waitState('ready')), `a mark left by an older pairing does not delete the one another tab has just made (${await p.view()})`);
  },
  async R7(check, host, next) {
    const p = await phone(), A = seatId(host.channel), B = seatId(next.channel), theirs = 'agentjarvis@' + B;
    await p.pair(next, `${web.url}${B}/`);
    const made = (await p.rec(theirs)).pn;
    await p.pair(host, `${web.url}${A}/`);
    await p.tab.eval(`(localStorage.setItem('aj.unpaired@${B}', '2.an-older-pairing'), true)`);
    next.trust(host.allowList());
    await host.send({ t: 'host_moved', relay: next.relay, channel: next.channel, hostPub: next.hostPub, name: 'Mac mini' });
    await p.waitFor(shown('confirm'));
    await p.click('#confirm-yes');
    await yes(p.waitFor(`location.pathname === '/${B}/' && ${READY}`, 25000));
    check(!!made && (await p.rec(theirs))?.pn === made, `moved to a seat paired anew since its unpair: that pairing is not replaced (${await p.path()}, ${await p.view()})`);
  },
  async R8(check, host) {
    const { p, A, own } = await moved(host);
    const q = await browser.newPage(390, 844, { context: p.browserContextId });
    await q.goto(`${web.url}${A}/`); await q.waitState('ready');
    await p.tab.eval(`(localStorage.setItem('aj.unpaired@${A}', '2'), true)`);     // unpaired in another tab, which could not delete the record
    host.kick();
    check(await yes(q.waitFor(`document.body.dataset.view === 'pair'`, 25000)), `a second tab that has to reconnect ends on the pairing page, not in 「重连中」 (${await q.eval('document.body.dataset.view')})`);
  },
  async P1a(check, host) {
    const { root, seat, A } = await twoTabs(host);
    await root.hold(ROOT); await seat.unpair();
    check(await ends(seat) && LEFT.test(await seat.text('pair-error')), 'unpaired on the seat\'s page, the root page\'s copy could not be deleted');
    await root.letGo(ROOT);
    check(!await resumed(host), `the connection drops: the root tab does not connect again with it (${await root.view()})`);
    check(LEFT.test(await root.text('pair-error')), `and says why (${await root.text('pair-error')})`);
    check(await root.start(`${web.url}${A}/`) && await root.rec(ROOT) === null, 'the next start deletes it');
  },
  async P1b(check, host) {
    const { root, seat } = await twoTabs(host);
    await root.hold(ROOT); await seat.unpair(); await ends(seat);
    check(!await resumed(host), `the storage is still held when the connection drops: not with the record it remembers either (${await root.view()})`);
  },
  async P1c(check, host) {
    const { root, seat } = await twoTabs(host, OLD);     // (the root tab stays as it is: loaded again it would go to the seat's page)
    await seat.start(`${await seat.eval('location.href')}?again`); await seat.waitState('ready');
    await root.hold(ROOT); await seat.unpair(); await ends(seat); await root.letGo(ROOT);
    check(!await resumed(host), `the same with records without a pairing number (${await seat.view()})`);
  },
  async P1d(check, host) {
    const { root, seat, A, own } = await twoTabs(host, OLD + '; delete h.movedTo');      // … whose movedTo mark was never written
    await seat.start(`${web.url}${A}/?again`); await seat.waitState('ready');
    await root.start(web.url + '?again'); await root.waitState('ready');
    check(await root.path() === '/', 'both tabs connected');
    await seat.unpair(); await ends(seat);
    check(KEPT.test(await seat.text('pair-error')) && await root.rec(own) === null, `the seat's page says the root page's record stays (${await seat.text('pair-error')})`);
    check((await root.rec(ROOT))?.approved === true, 'it is not deleted: it may be a pairing of its own');
    check(!await resumed(host), `but the root tab does not connect with it (${await root.view()})`);
    check(await root.start(web.url) && !(await root.eval(READY)) && KEPT.test(await root.text('pair-error')), `nor does the root page opened again (${await root.view()})`);
    check(await seat.start(`${web.url}${A}/?again2`) && !(await seat.eval(READY)), `nor the seat's page (${await seat.view()})`);
    await root.pair(host, web.url);
    check(await root.mark(A) === null && await root.start(web.url + '?new') && await yes(root.waitState('ready')), 'paired anew on the root page: works as ever');
  },
  async P1e(check, host) {
    const { root, seat, A } = await twoTabs(host, OLD);
    await root.goto(web.url + 'robots.txt'); await root.edit(ROOT, 'delete h.movedTo');
    await root.start(web.url); await root.waitState('ready');            // this tab remembers the record as it was before the mark
    await root.edit(ROOT, `h.movedTo = '${A}'`);
    await seat.start(`${web.url}${A}/?again`); await seat.waitState('ready');
    await seat.unpair(); await ends(seat);
    check(await root.rec(ROOT) === null && await seat.text('pair-error') === '', 'records without a number, unpaired on the seat\'s page: everything is deleted');
    await root.hold(ROOT);
    check(!await resumed(host), `then the storage does not answer and the connection drops: the root tab does not use what it remembers (${await root.view()})`);
    await root.letGo(ROOT);
    check(await yes(root.waitFor(`document.body.dataset.view === 'pair'`, 40000)), `and ends on the pairing page when the storage answers (${await root.view()})`);
  },
  async P1f(check, host) {
    const { root, seat, A } = await twoTabs(host, OLD + '; delete h.movedTo');
    await seat.start(`${web.url}${A}/?again`); await seat.waitState('ready');
    await seat.unpair(); await ends(seat);
    await root.goto(web.url + 'robots.txt');
    await seat.pair(host, `${web.url}${A}/`);
    check(await root.start(web.url) && !(await root.eval(READY)), `paired anew on the seat's page: the old record on the root page still does not connect (${await root.view()})`);
    check(await seat.start(`${web.url}${A}/?new`) && await yes(seat.waitState('ready')), 'the seat\'s page does');
    await root.pair(host, web.url);
    check(await root.start(web.url + '?new') && await yes(root.waitState('ready')), 'and the root page, once it is paired anew itself');
  },
  async P2a(check, host) {
    const { p, A, own } = await oldPair(host);
    const [r, s] = [await p.rec(ROOT), await p.rec(own)];
    check(r.dk === s.dk && !r.pn && !s.pn && !r.movedTo, 'two pairings of an older version, one device key');
    await p.start(`${web.url}${A}/`); await p.waitState('ready');
    await p.unpair(); await ends(p);
    check((await p.rec(ROOT))?.approved === true && await p.text('pair-error') === '', 'unpaired on the seat\'s page: the root page\'s own pairing stays');
    check(await p.start(web.url) && await yes(p.waitState('ready')), `and connects (${await p.view()})`);
  },
  async P2b(check, host) {
    const { p, A } = await oldPair(host), root = await p.another();
    await root.start(web.url); await root.waitState('ready');
    await p.start(`${web.url}${A}/`); await p.waitState('ready');
    await p.hold(ROOT); await p.unpair(); await ends(p); await p.letGo(ROOT);
    check(await resumed(host), `also when its storage was held just then: the root tab connects again after a drop (${await root.view()})`);
    check(await root.start(web.url + '?again') && await yes(root.waitState('ready')) && (await p.rec(ROOT))?.approved === true, 'and after a reload');
  },
  async P3a(check, host, next) { await staleTab(check, host, next); },
  async P3b(check, host, next) { await staleTab(check, host, next, OLD); },
  async P3c(check, host) {
    const p = await phone();
    await p.pair(host, web.url);
    await p.edit(ROOT, `h.pn = 'a-newer-pairing'`);     // unpaired and paired again in another tab
    await p.unpair(); await ends(p);
    check((await p.rec(ROOT))?.pn === 'a-newer-pairing' && OTHER.test(await p.text('pair-error')), 'the newer pairing is with the same computer: it stays too');
  },
  async P3d(check, host) {
    const { root, seat, own } = await twoTabs(host);
    await root.edit(own, `h.pn = 'a-newer-pairing'`);     // paired anew on the seat's page, in another tab
    await seat.unpair(); await ends(seat);
    check((await root.rec(own))?.pn === 'a-newer-pairing' && OTHER.test(await seat.text('pair-error')), 'the seat\'s page has a newer pairing: it stays');
    check(!await resumed(host), `the root tab does not connect again with the one unpaired just now (${await root.view()})`);
  },
  async P4(check, host) {
    const { p, own } = await moved(host);
    // the moment between the page's own clean-up and its note 「已移除」: another tab pairs with the SAME computer
    await p.eval(`(() => { const del = IDBObjectStore.prototype.delete; let done = false; IDBObjectStore.prototype.delete = function (k) { const q = del.apply(this, arguments); if (k === 'draft' && !done) { done = true; const st = this.transaction.db.transaction('kv', 'readwrite').objectStore('kv'); st.get('host').onsuccess = (e) => st.put({ ...e.target.result, pn: 'a-newer-pairing' }, 'host'); } return q; }; return true; })()`);
    await host.revokeAll();
    check(await yes(p.waitState('revoked', 25000)), 'removed by the computer');
    const h = await p.rec(own);
    check(h?.pn === 'a-newer-pairing' && h.approved === true && !h.removed, `the pairing made meanwhile with the same computer is not marked removed (${JSON.stringify(h)})`);
    check(!!await p.eval(`localStorage.getItem('aj.paired')`), 'and keeps its paired marker');
    check(OTHER.test(await p.text('takeover-note')), `and the removed page says so (「${await p.text('takeover-note')}」)`);
  },
  async P5a(check, host) {
    const root = await phone(), A = seatId(host.channel), own = ROOT + '@' + A;
    await root.pair(host, web.url);
    const seat = await root.another();
    // the seat's page has read the root page's records; its own database answers only when the root page has been unpaired
    await before(seat, `(() => { const oc = IDBObjectStore.prototype.openCursor; IDBObjectStore.prototype.openCursor = function () { if (this.transaction.db.name === 'agentjarvis' && !window.__read) { window.__read = 1; const r = indexedDB.open('${own}', 1); r.onupgradeneeded = () => r.result.createObjectStore('kv'); r.onsuccess = () => { const st = r.result.transaction('kv', 'readwrite').objectStore('kv'), end = Date.now() + 5000; const go = () => { if (!window.__go && Date.now() < end) st.get('x').onsuccess = go; }; go(); }; } return oc.apply(this, arguments); }; })()`);
    await seat.goto(`${web.url}${A}/`);
    await seat.waitFor('window.__read', 30000);
    await root.unpair(); await ends(root);
    check(await root.rec(ROOT) === null, 'the root page is unpaired while the seat\'s page takes its records over');
    await seat.eval('(window.__go = 1, true)');
    check(await yes(seat.waitFor(shown('rv-card'), 30000)) && !(await seat.eval(READY)) && !(await root.rec(own))?.approved, `the seat's page gives them up again (${await seat.view()})`);
    check(await root.mark(A) === null, 'and leaves no mark: the owner has not unpaired this seat');
  },
  async P5b(check, host) {
    const p = await phone(), A = seatId(host.channel);
    await p.pair(host, web.url);
    // the second look at the root page's record fails: nothing is known, nothing is deleted
    await before(p, `(() => { const get = IDBObjectStore.prototype.get, oc = IDBObjectStore.prototype.openCursor; let read = false; IDBObjectStore.prototype.openCursor = function () { if (this.transaction.db.name === 'agentjarvis') read = true; return oc.apply(this, arguments); }; IDBObjectStore.prototype.get = function () { if (read && this.transaction.db.name === 'agentjarvis') { window.__failed = 1; throw new DOMException('x', 'UnknownError'); } return get.apply(this, arguments); }; })()`);
    await p.goto(`${web.url}${A}/`);
    check(await yes(p.waitFor(`location.pathname === '/${A}/' && ${READY}`, 40000)) && !!await p.eval('window.__failed'), `the check itself fails: the seat's page keeps the pairing and connects (${await p.view()})`);
  },
  async P5c(check, host, next) {
    const p = await phone(), A = seatId(host.channel);
    await p.pair(host, web.url);
    // right after the seat's page has looked at the root page's record, another tab pairs the root page with computer two
    await before(p, `(() => { const get = IDBObjectStore.prototype.get; IDBObjectStore.prototype.get = function () { const q = get.apply(this, arguments), db = this.transaction.db; if (db.name === 'agentjarvis' && !window.__two) { window.__two = 1; const st = db.transaction('kv', 'readwrite').objectStore('kv'); get.call(st, 'host').onsuccess = (e) => st.put({ ...e.target.result, channel: '${next.channel}', pn: 'computer-two' }, 'host'); } return q; }; })()`);
    check(await p.start(`${web.url}${A}/`) && !!await p.eval('window.__two') && !(await p.eval(READY)), `the seat's page takes nothing over (${await p.view()})`);
    const r = await p.rec(ROOT);
    check(r?.pn === 'computer-two' && r.approved === true && !r.movedTo, `the root page's new pairing stays as it is (${JSON.stringify(r)})`);
  },
  async P6(check, host, next) {
    const p = await phone(), A = seatId(host.channel), B = seatId(next.channel), own = ROOT + '@' + A;
    await p.pair(host, `${web.url}${A}/`);
    await p.edit(own, OLD); await p.tab.eval(`(localStorage.setItem('aj.unpaired@${A}', '1'), true)`);   // unpaired here, then paired by an older version
    check(await p.start(`${web.url}${A}/?again`) && await yes(p.waitState('ready')), 'an old 「已解绑」 mark does not keep the pairing from connecting');
    check(await yes(p.waitFor(`!Object.keys(globalThis.AJSeat.root).some((k) => k.startsWith('aj.unpaired'))`, 5000)) && await p.mark(A) === null, `and is gone once connected (${await p.mark(A)})`);
    next.trust(host.allowList());
    await host.send({ t: 'host_moved', relay: next.relay, channel: next.channel, hostPub: next.hostPub, name: 'Mac mini' });
    await p.waitFor(shown('confirm'));
    await p.click('#confirm-yes');
    check(await yes(p.waitFor(`location.pathname === '/${B}/' && ${READY}`, 25000)), `the seat moves to its new host (${await p.path()}, ${await p.view()})`);
  },
  async F5(check, host, next) {
    const { p, own } = await moved(host);
    // another tab pairs this seat's record with another computer just as this page, told it was removed, wipes its local records
    await p.eval(`(() => { const del = IDBObjectStore.prototype.delete; let done = false; IDBObjectStore.prototype.delete = function (k) { const q = del.apply(this, arguments);
      if (k === 'draft' && !done) { done = true; const st = this.transaction.db.transaction('kv', 'readwrite').objectStore('kv'); st.get('host').onsuccess = (e) => st.put({ ...e.target.result, channel: '${next.channel}' }, 'host'); } return q; }; return true; })()`);
    await host.revokeAll();
    check(await yes(p.waitState('revoked', 25000)), `removed by the computer → the page says so (${await p.view()})`);
    const h = await p.rec(own);
    check(h?.approved === true && h.channel === next.channel && !h.removed, `the other pairing's record is not marked removed (${JSON.stringify(h)})`);
    check(OTHER.test(await p.text('takeover-note')), `and the removed page says that a newer pairing is there to open (「${await p.text('takeover-note')}」)`);
  },
};

/** One tab shows computer one; another tab of the same page pairs with computer two; 「解除配对」 in the first. */
async function staleTab(check, host, next, old = '') {
  const p = await phone(), q = await p.another();
  await p.pair(host, web.url);
  if (old) { await p.edit(ROOT, old); await p.start(web.url + '?again'); await p.waitState('ready'); }
  await p.eval(`(() => { const f = window.fetch; window.__cleared = 0; window.fetch = function (u, o) { if (String(o?.body || '').includes('"op":"clear"')) window.__cleared++; return f.apply(this, arguments); }; return true; })()`);
  await q.pair(next, web.url);
  if (old) await p.edit(ROOT, old);
  await p.tab.eval(`(localStorage.setItem('aj.paired', '1234567890'), true)`);
  await p.unpair();
  check(await ends(p) && !host.devs.length, 'unpaired in the tab that shows computer one: disconnected from it');
  check((await p.rec(ROOT))?.channel === next.channel, 'computer two\'s pairing, made in the other tab, stays');
  check(await p.tab.eval(`localStorage.getItem('aj.paired')`) === '1234567890' && await p.eval('window.__cleared') === 0 && await p.mark('') === null, 'with its paired marker and its renewal ticket');
  check(OTHER.test(await p.text('pair-error')), `and the page says so (${await p.text('pair-error')})`);
  check(await p.start(web.url + '?later') && await yes(p.waitState('ready')) && next.devs.length > 0, `opened again it is connected with computer two (${await p.view()})`);
}

const want = process.argv.slice(2);
try {
  // each case has its own phone and its own computers, so four run side by side
  const todo = Object.entries(CASES).filter(([k]) => !want.length || want.includes(k));
  const one = async ([k, run]) => {
    const lines = [], check = (ok, msg) => { if (!ok) failed++; lines.push(`${ok ? 'PASS' : 'FAIL'}  ${k} ${msg}`); };
    const hosts = [await startFakeHost(), await startFakeHost()];
    try { await run(check, ...hosts); } catch (e) { check(false, String(e && e.stack || e).slice(0, 500)); }
    finally { for (const h of hosts) await h.stop(); }
    console.log(lines.join('\n'));
  };
  await Promise.all(Array.from({ length: 4 }, async () => { while (todo.length) await one(todo.shift()); }));
} finally { await browser.close(); await web.stop(); }
console.log(failed ? `\n${failed} FAILED` : '\nALL PASS');
process.exit(failed ? 1 : 0);
