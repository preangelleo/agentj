// P551 (#316 #318): every confirmation card is drawn above whatever is open — a dialog, a page, the reader, the camera — and
// takes the keyboard focus; when it goes, the focus returns to where it was (an e-mail being typed keeps its words).
// One tier for all of them: CSS `--z-confirm` (app.css); among themselves the latest card is on top (`--ontop-n`), and
// layers.js gives them TOP_RANK so Esc / the remote's Back reach the card first.
//  · the approval / question sheet lives inside the chat stage (its own stacking context). When anything covers the stage
//    it floats: scrim + sheet move to <body> (`.ontop-float`: whole-screen scrim, the card at the bottom) and come home
//    when the card closes or folds.
//  · a modal <dialog> (J Cards editors, the calendar) sits in the browser's top layer, above every z-index, and makes the
//    rest of the page inert — so the card moves INTO that dialog while it is open (fixed position, the viewport is still
//    its frame) and comes home when the card or the dialog closes.
import { focusDraft } from './composer-focus.js';
import { activeLayer } from './layers.js';
import { sync as cardSync } from './cardplace.js';   // 0.26.9 #472: the card's place under the reply card

const SURFACES = '#confirm, .ajmodal.elev, .ajmodal.lqr, .ajmodal.sout, .ajmodal.pkp';   // P561: + 「另一台批准」 (an open ③ card hid it, both sides)
// The same nodes in the same order as querySelectorAll(SURFACES). This runs on every key typed: a selector list makes the browser test
// every element of the page, while it keeps an index of a class and of an id (vr-cloud-web-fast-1224).
let modals = null;
export function surfaces() {
  if (typeof document.getElementsByClassName !== 'function') return [...document.querySelectorAll(SURFACES)];
  modals ||= document.getElementsByClassName('ajmodal');
  const found = new Set(document.querySelectorAll('#confirm'));
  for (const n of modals) if (n.matches(SURFACES)) found.add(n);
  return [...found].sort((a, b) => (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1));
}
const FOCUSABLE = 'button:not([disabled]),a[href],summary,input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])';
const state = new Map();            // node → {n, prev, card, homes: [[node, marker, where it was moved to]]}
let serial = 0, busy = false, probe = 0;
// ui.confirmSheet focuses its own button before the observer below sees the sheet: the field it took the focus from is that
// focusin's relatedTarget, not document.activeElement any more.
const tookFrom = new Map();         // card about to open → the control outside it that had the focus (the first taker counts:
                                    // over a modal <dialog> layers.js moves the focus about before sync() runs)
if (typeof document !== 'undefined') document.addEventListener('focusin', (e) => {
  const node = e.target?.closest?.(SURFACES);
  if (node && !state.has(node) && !tookFrom.has(node) && !node.contains(e.relatedTarget)) tookFrom.set(node, e.relatedTarget);
}, true);

const $ = (id) => document.getElementById(id);
const shown = (n) => !!n && n.isConnected && !n.hidden && !n.closest('[hidden]') && n.getClientRects().length > 0;
const sheetOpen = () => document.body.dataset.sheet === '1' && !!$('sheet') && !$('sheet').hidden;
const modal = (d) => { try { return d.matches(':modal'); } catch { return d.open; } };   // :modal — Safari 15.6+, Chrome 105+
const topDialog = () => [...document.querySelectorAll('dialog')].filter((d) => d.open && modal(d)).at(-1) || null;

/** The confirmation cards open now, the top one last. */
export function openCards() {
  return [...state.entries()].sort((a, b) => a[1].n - b[1].n).map(([node]) => node);
}
/** The card the owner is looking at (null = none open). relay.js: ⌘↩ approves only when the sheet is this one. */
export const topCard = () => openCards().at(-1) || null;

function primary(node) {
  if (node.id === 'sheet') {
    for (const id of ['doubt541c', 'apprAllow', 'askSend']) { const b = $(id); if (shown(b) && !b.disabled) return b; }
    for (const box of ['qs', 'frAsk', 'apprBtns']) { const b = $(box)?.querySelector(FOCUSABLE); if (b && shown(b)) return b; }
    return $('sheetClose');
  }
  const pick = node.querySelector('[autofocus],.aj-action--primary:not([hidden]):not([disabled]),.aj-action--danger:not([hidden]):not([disabled])');
  return shown(pick) ? pick : [...node.querySelectorAll(FOCUSABLE)].find(shown) || null;
}
function parts(node) {
  if (node.id !== 'sheet') return [node];
  const scrim = node.previousElementSibling?.classList.contains('scrim') ? node.previousElementSibling : document.querySelector('.scrim');
  return scrim ? [scrim, node] : [node];
}
function move(s, node, into) {
  for (const p of parts(node)) {
    let home = s.homes.find(([q]) => q === p);
    if (!home) { const mark = document.createComment('p551 card home'); p.before(mark); s.homes.push(home = [p, mark]); }
    home[2] = into;
    if (p.parentNode !== into) into.append(p);
  }
}
function goHome(s) {
  for (const [p, mark, at] of s.homes) { if (p.classList.contains('ontop-float')) p.classList.remove('ontop-float'); if (mark.isConnected && p.parentNode === at) mark.replaceWith(p); else mark.remove(); }   // no longer where it was put: auth-overlay.js already took it home
  s.homes = [];
}
/** Is the chat stage under something? (probe with the sheet at home; anything that is not the stage itself = covered) */
function stageCovered() {
  const stage = $('stage');
  if (!stage) return true;
  const r = stage.getBoundingClientRect();
  if (r.width < 2 || r.height < 2) return true;
  for (const [fx, fy] of [[0.5, 0.5], [0.5, 0.85], [0.15, 0.3]]) {
    const hit = document.elementFromPoint(r.left + r.width * fx, r.top + r.height * fy);
    if (!hit || !stage.contains(hit)) return true;
  }
  return false;
}
function place(node, s) {
  const dlg = topDialog();
  if (node.id === 'sheet') {
    if (node.classList.contains('auth-approval') && !dlg) return;  // auth-overlay.js already lifted it above Settings, not above a modal <dialog>
    const floated = node.classList.contains('ontop-float');
    if (!floated && !dlg && !stageCovered()) return;                // nothing over the stage: the card stays where it lives
    move(s, node, dlg || document.body);
    for (const p of parts(node)) if (!p.classList.contains('ontop-float')) p.classList.add('ontop-float');   // no-op adds still queue a mutation
    return;
  }
  if (dlg && node.parentNode !== dlg) {
    move(s, node, dlg);
    node.classList.add('aj-shared-popup');    // popup-layout.js marks a card only while it is visible, and layers.js hides the dialog under an unmarked one: the first card of a page load stayed invisible inside it
    node.classList.add('ontop-float');        // the same mark as the sheet's: the dialog drops its transform and its clip (app.css), or the card is cut off
  }
  else if (!dlg && s.homes.length) goHome(s);
}
/** place(); true = the card just moved into a modal <dialog>. Outside it the card was covered and inert: let the layers see the new
 *  place first, or it stays invisible and its button takes no focus. The dialog's own control gets the focus back afterwards. */
function settle(node, s) {
  const from = node.parentNode;
  place(node, s);
  if (node.parentNode === from || !(node.parentNode instanceof HTMLDialogElement)) return false;
  const at = document.activeElement;
  if (s.shown && node.parentNode.contains(at) && !node.contains(at)) s.prev = at;
  activeLayer(); focusIn(node, true);
  return true;
}
function focusIn(node, again = false) {
  if (!again && node.contains(document.activeElement)) return;
  const b = primary(node);
  if (b) { try { b.focus({ preventScroll: true }); } catch { /* old browsers */ } }
}
function restore(s) {
  const prev = s.prev;
  if (prev?.closest?.('[inert]')) activeLayer();   // the dialog under the card is inert until the layers sync — an inert field takes no focus
  if (!prev || !prev.isConnected || !shown(prev) || !prev.matches?.(FOCUSABLE + ',[contenteditable="true"]')) return;
  if (openCards().some((n) => n.contains(document.activeElement))) return;
  if (/^(input|workflow-compose)$/.test(prev.id)) focusDraft(prev, { preventScroll: true });
  else try { prev.focus({ preventScroll: true }); } catch { /* old browsers */ }
}
function stamp(node, n) { for (const p of parts(node)) p.style.setProperty('--ontop-n', String(n)); }

export function sync(records) {
  if (busy) return;
  busy = true;
  // Woken by a change of the page with no card open, before and after: cardplace.js watches the same changes and its own pass is
  // the very next callback (app.js starts it right after this one). One pass then, not two of the same (vr-cloud-web-fast-1224).
  let idle = !state.size && !!records && records.some((r) => r.type === 'childList' || r.attributeName !== 'data-card');
  try {
    const now = new Set(surfaces().filter(shown));
    if (sheetOpen()) now.add($('sheet'));
    for (const [node, s] of [...state]) {
      if (now.has(node)) continue;
      state.delete(node);
      goHome(s);
      for (const p of parts(node)) p.style.removeProperty('--ontop-n');
      restore(s);
    }
    for (const node of now) {
      let s = state.get(node);
      const card = node.dataset.card || '';
      if (!s) {
        s = { n: (serial += 2), prev: tookFrom.get(node) || document.activeElement, card, homes: [] };
        state.set(node, s);
        stamp(node, s.n);
        if (!settle(node, s)) focusIn(node);
        s.shown = true;
      } else if (s.card !== card) {      // the sheet now shows another card: it is a new confirmation — on top again, focused
        s.card = card;
        if (!node.contains(document.activeElement) && document.activeElement !== document.body) s.prev = document.activeElement;
        s.n = (serial += 2);
        stamp(node, s.n);
        if (!settle(node, s) && card) focusIn(node, true);
      } else if (node.id !== 'sheet' || node.classList.contains('ontop-float')) settle(node, s);
      // the sheet at home: is something covering the stage now? (layout probe — at most once a frame)
      else if (!probe) probe = requestAnimationFrame(() => { probe = 0; const t = state.get(node); if (t && sheetOpen()) { busy = true; try { settle(node, t); } finally { busy = false; } } });
    }
    tookFrom.clear();
    if (!state.size) serial = 0;
    if (state.size) document.body.dataset.ontop = '1'; else delete document.body.dataset.ontop;
    if (state.size) idle = false;
  } finally { busy = false; }
  if (!idle) cardSync();
}
// A dialog removed with a card inside it (`dialog.close(); dialog.remove()`) would take the card along. This observer is made when
// the module loads — before layers.js makes its own — so the card is home again before anyone looks it up by id.
const rescue = () => { for (const s of state.values()) if (s.homes.some(([p]) => !p.isConnected)) goHome(s); };
if (typeof MutationObserver !== 'undefined' && typeof document !== 'undefined' && document.body) new MutationObserver(rescue).observe(document.body, { subtree: true, childList: true });
export function initOntop() {
  new MutationObserver((records) => sync(records)).observe(document.body, { subtree: true, childList: true, attributes: true,
    attributeFilter: ['hidden', 'open', 'class', 'data-view', 'data-sheet', 'data-card'] });
  // a modal dialog that closes takes its children with it (some remove themselves): bring a card inside it home first
  document.addEventListener('close', (e) => {
    if (!(e.target instanceof HTMLDialogElement)) return;
    for (const s of state.values()) if (s.homes.length && s.homes.some(([p]) => e.target.contains(p))) goHome(s);
    sync();
  }, true);
  sync();
}
