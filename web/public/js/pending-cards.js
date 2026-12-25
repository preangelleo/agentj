// vr-cloud-pending-cards-1224 (PROTOCOL §10.2c): every confirmation the owner has not dealt with, behind the reply card's
// bottom-left disc. The computer keeps the list; this page draws it, walks through it and says what the owner did. A computer
// without `pend1` never sends one: the button stays hidden and every other use of the disc works as before.
//   disc    stuck session → 待审批 with its number (this) → interrupt / queue → the same icon without a number (hotkey.js).
//           Interrupt, queue and put-away fingerprint cards are listed at the foot of the sheet when they step aside.
//   words   `/pending` or `/待审批` sent from here opens the list while something waits; otherwise it goes to the Agent.
//   walk    starts only from a row: open that message, and when it is dealt with (here or elsewhere) open the next, oldest
//           first; after the last one the newest page again. New messages never take the screen; the page number leaves it.
//           A page that comes by itself takes no tap for a moment: the finger was on its way to the one before. While the page
//           still has a choice nobody took, the next one waits longer.
//   tap     the same words as before, with `pend` beside them, so two devices answering at once reach the Agent once.
import { t, onLang, lang } from './t.js';
import { el, toast, toastDrop } from './ui.js';
import { registerLayer } from './layers.js';
import { longPress } from './longpress.js';
import { isReady, sendApp, peer, hostId } from './session.js';
import { openHot, setHotLegacy } from './hotkey.js';
import { specialAnchor } from './approval-anchor541.js';

const KEY = 'aj.pend.v1', OLD_MS = 7 * 86400000, NEXT_MS = 450, MORE_MS = 2000, SHIELD_MS = 800, HIDE_MS = 20000;
let H = null;                       // relay.js: {jump, newest, page, openCard, folded, keyCards, queued}
let items = [], host = null;        // the computer's rows, and which computer they came from
const hid = new Map();              // id → until when: dealt with here, before the computer's next list says so
let before = [];                    // … on an earlier connection: the first list of this one knows better (a killed computer never had it)
let shield = 0, landed = null, hand = false;   // until when a page that came by itself takes no tap; that page; the owner did something since
let drops = [], walk = null, timer = 0, oldOpen = false, told = '';

// ---- 「不用办了」 without a connection: ids only, for this one computer, until it has heard them
function store(write) {
  try {
    if (write) { if (drops.length) localStorage.setItem(KEY, JSON.stringify({ h: write, ids: drops })); else localStorage.removeItem(KEY); return; }
    const v = JSON.parse(localStorage.getItem(KEY) || 'null');
    const kept = v && v.h === hostId() && Array.isArray(v.ids) ? v.ids.filter(Number.isInteger).slice(0, 200) : [];
    drops = [...new Set([...kept, ...drops])];
  } catch { /* no storage: this page only */ }
}
const say = (m) => { sendApp(m).catch(() => {}); };

/** This computer keeps the list. */
export const on = () => !!(H && peer.p33 && peer.pend1);
/** What still waits, oldest first, as this page knows it right now. */
export function rows() {
  if (!on() || (hostId() && host !== hostId())) return [];     // while the link is down the last list stays
  const now = Date.now(), waiting = new Set([...H.queued(), ...drops]);
  const out = items.filter((x) => !waiting.has(x.id) && !(hid.get(x.id) > now));
  const known = new Set(out.map((x) => x.id));
  for (const c of H.folded()) if (!known.has('a:' + c.id) && !(hid.get('a:' + c.id) > now)) out.push({ id: 'a:' + c.id, kind: 'approval', ts: c.ts, title: c.title });
  return out.sort((a, b) => a.ts - b.ts);
}
/** The computer lists this message as not answered yet, and nothing was answered here since. */
export const waits = (id) => rows().some((x) => x.id === id);
/** Is this page's message in the computer's list? (its buttons are then answered once for all devices) */
export const tagFor = (id, g) => (on() && Number.isInteger(id) ? { id, g } : null);
export const walking = () => !!walk;
/** The page number: out of the walk; what is left stays in the list. */
export function leave() { walk = null; clearTimeout(timer); }

export function onMessage(m) {
  if (m.t === 'pend_res') {
    const n = drops.indexOf(m.id);
    if (n >= 0) { hide(m.id); drops.splice(n, 1); store(hostId()); }
    return;
  }
  if (!Array.isArray(m.items)) return;
  host = hostId();
  items = m.items.filter((x) => x && (Number.isInteger(x.id) || /^[qa]:[\w-]{1,64}$/.test(x.id)) && Number.isFinite(x.ts))
    .slice(0, 200).map((x) => ({ id: x.id, kind: String(x.kind || ''), ts: x.ts, title: typeof x.title === 'string' ? x.title.slice(0, 200) : '', gone: x.gone === true }));
  const there = new Set(items.map((x) => x.id));
  for (const id of hid.keys()) if (!there.has(id) || before.includes(id)) hid.delete(id);
  before = [];
  sync();
}
/** Connected again: what was dropped offline goes out now. */
export function ready() {
  setHotLegacy(!on());
  if (host && host !== hostId()) { items = []; drops = []; hid.clear(); leave(); }      // another computer
  store(); before = [...hid.keys()];
  if (on()) for (const id of drops) say({ t: 'pend_done', id, how: 'dismiss' });
  sync();
}
export function forget() { items = []; host = null; drops = []; hid.clear(); leave(); try { localStorage.removeItem(KEY); } catch { /* none */ } sync(); }

function hide(id) { before = before.filter((x) => x !== id); hid.set(id, Date.now() + HIDE_MS); setTimeout(sync, HIDE_MS + 50); }
/** A tap, a form or a quote went out for this message. */
export function done(id) { if (on() && id != null) { hide(id); if (walk?.id === id) walk.moved = false; sync(); } }
/** What a tapped answer says about itself (「已发送」): up until the walk shows the next message, whose buttons it would cover. */
export function tell(text, ms) { told = text; toast(text, ms); }
/** 「执行」 ran here without a chat message: tell the computer. */
export function ran(id) { if (on() && Number.isInteger(id)) { say({ t: 'pend_done', id, how: 'button' }); done(id); } }
/** An approval card without a fingerprint was put away on this device. */
export function fold(id) { if (on()) say({ t: 'pend_fold', id }); sync(); }
function drop(id) {
  drops.push(id); store(host);
  if (isReady()) say({ t: 'pend_done', id, how: 'dismiss' });
  sync();
}

// ---- the walk
/** The page changed without the owner's hand on it. The mark on <body> is for tests. */
function guard(at = null) {
  shield = performance.now() + SHIELD_MS; landed = at; hand = false; document.body.dataset.pendshield = '1';
  setTimeout(lift, SHIELD_MS + 20);
}
function lift(now = false) { if (now) shield = 0; if (performance.now() >= shield) delete document.body.dataset.pendshield; }
function stopTap(e) {
  if (performance.now() >= shield) return;
  if (hand && landed !== null && H.page() !== landed) { lift(true); return; }      // turned to another page by hand: every tap counts there
  const inside = e.type !== 'keydown' && e.target.closest?.('button,a,label,input,summary,[role=button]')?.closest('#words,#rdWords,#sheet');
  if (!inside && !(e.key === 'Enter' && (e.ctrlKey || e.metaKey) && document.body.dataset.sheet === '1')) { hand ||= !['Control', 'Meta', 'Shift', 'Alt'].includes(e.key); return; }
  e.stopImmediatePropagation(); if (e.cancelable && e.type !== 'pointerdown') e.preventDefault();      // Ctrl+Enter = the approval card's own key
}
const left = () => rows().filter((x) => !walk?.skip.has(x.id));
async function open(x, byHand = true) {
  clearTimeout(timer);
  if (byHand) lift(true); else guard();
  const w = walk = { id: x.id, skip: walk?.skip || new Set() };
  const how = typeof x.id === 'string' ? (H.openCard(x.id) ? 'ok' : 'gone') : x.gone ? 'gone' : await H.jump(x.id);
  if (how === 'ok') { toastDrop(told); told = ''; if (!byHand) guard(H.page()); }      // also when the owner went elsewhere meanwhile: it changes the page all the same
  if (walk !== w || how === 'ok') return;
  if (how === 'offline') { toast(t('pend.offline'), 3200); leave(); return; }
  toast(t('pend.gone'), 3200);
  w.skip.add(x.id);
  timer = setTimeout(next, NEXT_MS);
}
function next() {
  if (!walk) return;
  const x = left()[0];
  if (x) { open(x, false); return; }
  const rest = rows().length;
  leave(); H.newest(); guard(H.page());
  if (!rest) toast(t('pend.allDone'), 2200, 'success');
}

/** One place that repaints: the disc, the open sheet, the walk. */
export function sync() {
  if (!H) return;
  const list = rows(), b = el('pendCardsBtn');
  const name = list.length ? t('pend.btn', { n: list.length }) : '';
  if (b.hidden !== !list.length || (name && b.title !== name)) {        // unchanged = untouched: one write costs a whole layout
    b.hidden = !list.length;
    if (name) { b.querySelector('.queueCount').textContent = String(list.length); b.title = name; b.setAttribute('aria-label', name); }
  }
  if (isOpen()) { if (list.length) paint(list); else close(); }
  if (walk && !list.some((x) => x.id === walk.id) && !walk.moved) { walk.moved = true; clearTimeout(timer); timer = setTimeout(next, el('words').querySelector('button.rbtn:not([aria-disabled="true"])') ? MORE_MS : NEXT_MS); }
}

// ---- the sheet
const isOpen = () => !el('pendMenu').hidden;
export function close() { el('pendMenu').hidden = true; }
function show() { oldOpen = false; el('pendMenu').hidden = false; paint(rows()); el('pendBody').scrollTop = 0; }
function when(ts) {
  const d = new Date(ts), now = new Date(), two = (n) => String(n).padStart(2, '0'), hm = two(d.getHours()) + ':' + two(d.getMinutes());
  if (d.toDateString() === now.toDateString()) return hm;
  return (lang() === 'en' ? d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' }) : (d.getMonth() + 1) + '月' + d.getDate() + '日') + ' ' + hm;
}
function button(cls, text, fn) {
  const b = document.createElement('button');
  b.type = 'button'; b.className = cls; b.textContent = text; b.setAttribute('data-aj-owner', 'aj-menu');
  b.addEventListener('click', (e) => { e.stopPropagation(); fn(); });
  return b;
}
function row(x) {
  const li = document.createElement('li'), title = x.title || t('pend.untitled');
  li.className = 'pendrow'; li.dataset.id = String(x.id);
  const go = button('pendgo', '', () => { close(); leave(); open(x); });
  const b = document.createElement('b'), s = document.createElement('span');
  b.textContent = title; s.textContent = when(x.ts);
  go.append(b, s); li.append(go);
  if (typeof x.id === 'number') {
    const no = button('penddrop', t('pend.drop'), () => drop(x.id));
    no.setAttribute('aria-label', t('pend.dropAria', { title })); li.append(no);
  }
  return li;
}
/** `/pending` or `/待审批` and nothing else: the list opens here (true) while something waits. Works offline too. */
export const isAsk = (text) => /^\s*[/\uff0f](?:pending|待审批)\s*$/i.test(text);
export function ask() { if (!rows().length) return false; show(); return true; }
/** What had this place before: each stays one tap away. */
function others() {
  const out = [], act = (id) => { const b = el(id); if (b && !b.hidden && !b.disabled) out.push(button('pendmore', b.getAttribute('aria-label') || b.title, () => { close(); b.click(); })); };
  const sp = specialAnchor(), keys = H.keyCards();         // fingerprint / key cards that were put away
  if (sp) out.push(button('pendmore', t('p541.pending', { n: sp.count }), () => { close(); sp.open(); }));
  if (keys.length) out.push(button('pendmore', t('p541.pending', { n: keys.length }), () => { close(); H.openCard('a:' + keys[0].id); }));
  act('main-thread-interrupt'); act('ownerQueueBtn');
  return out;
}
let painted = '';
function paint(list) {
  const old = Date.now() - OLD_MS, fresh = list.filter((x) => x.ts >= old), past = list.filter((x) => x.ts < old), foot = others();
  const key = JSON.stringify([lang(), oldOpen, list, foot.map((b) => b.textContent)]);
  if (key === painted && el('pendList').childElementCount) return;      // a status tick never rebuilds a row under a finger
  painted = key;
  el('pendTitle').textContent = t('pend.title', { n: list.length });
  const li = fresh.map(row);
  if (past.length) {
    const more = document.createElement('li'), b = button('pendold', t('pend.old', { n: past.length }), () => { oldOpen = !oldOpen; paint(rows()); });
    b.setAttribute('aria-expanded', String(oldOpen)); more.append(b); li.push(more);
    if (oldOpen) li.push(...past.map(row));
  }
  el('pendList').replaceChildren(...li);
  el('pendMore').replaceChildren(...foot);
}

export function init(hooks) {
  H = hooks;
  for (const type of ['pointerdown', 'click', 'keydown']) window.addEventListener(type, stopTap, true);
  el('pendCardsBtn').addEventListener('click', show);   // @ix card.pending
  longPress(el('pendCardsBtn'), openHot);               // the same hold as on its twin: change the binding
  el('pendClose').addEventListener('click', close);
  const menu = el('pendMenu'), sheet = el('pendSheet');
  menu.addEventListener('click', (e) => { if (e.target === menu) close(); });
  // the scrim swallows drags (the reply cards underneath never page)
  menu.addEventListener('touchmove', (e) => { if (!sheet.contains(e.target) && e.cancelable) e.preventDefault(); }, { passive: false });
  sheet.addEventListener('touchmove', (e) => e.stopPropagation(), { passive: true });
  registerLayer({ element: () => menu, open: isOpen, close, fallback: () => (el('pendCardsBtn').hidden ? el('webReportBtn') : el('pendCardsBtn')), rank: 31, trap: true });
  onLang(() => { painted = ''; sync(); });
  sync();
}
/** Tests. */
export const debug = () => ({ items, hid: [...hid.keys()], drops: drops.slice(), walk: walk && { id: walk.id, skip: [...walk.skip] } });
