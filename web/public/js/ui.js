// Small page helpers shared by the modules: element lookup, the Noir Notification (notify / toast / toastAction), the
// two-step confirm dialog of Agent J's signed writes.
import { activeLayer } from './layers.js';
import { initSurfaceOutlines } from './surface-outline.js';
import { fillText, t as tr } from './t.js';
import { SVG } from './icons.js';
import { configureCopyNotice } from './copycode.js';
import { slotShow } from './cardplace.js';   // 0.26.9 #472: a notice above a docked card scrolls only the reply's slot
export const el = (id) => document.getElementById(id);
export function mk(tag, cls, text, owner, actionContext) { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; if (owner) e.setAttribute('data-aj-owner', owner); if (actionContext) e.setAttribute('data-aj-action-context', actionContext); return e; }
// Explicit page-copy slot: the caller supplies the node's own semantic owner.
export function pageCopy(node) { node.setAttribute('data-aj-page-copy', ''); return node; }

// P200 追加 2 (Leo, 2026-10-13): a tapped / clicked button or icon never keeps a ring. Chromium also matches
// :focus-visible when focus moves by script after the last input was a key — typing in the field and then closing a
// dialog put a black ring on the header robots, "random" to the owner. So the page decides itself: <html data-kbd> only
// after a navigation key from a real keyboard (Tab, arrows / Enter / Space / Esc outside a text field); any pointer
// (mouse, touch, pen) clears it. app.css draws rings only under html[data-kbd] — keyboard users still get one.
const NAV_KEYS = new Set(['Tab', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Enter', ' ', 'Escape', 'Home', 'End', 'PageUp', 'PageDown']);
const typing = (t) => !!t && (t.isContentEditable || t.tagName === 'TEXTAREA' || (t.tagName === 'INPUT' && !/^(button|checkbox|radio|range|submit|reset|color|file)$/.test(t.type)));
export function kbdKey(e) { return e.key === 'Tab' || (NAV_KEYS.has(e.key) && !e.isComposing && !typing(e.target) && !e.ctrlKey && !e.metaKey && !e.altKey); }
if (typeof document !== 'undefined') {
  const root = document.documentElement;
  addEventListener('keydown', (e) => { if (e.isTrusted && kbdKey(e)) root.dataset.kbd = '1'; }, true);
  addEventListener('pointerdown', () => { delete root.dataset.kbd; }, true);
}

export const CMD_TOAST_MS = 6000;
// P425: once-per-device public-version marker; never stores message content.
export function notifyOnce(spec, onceKey) {
  if (onceKey) { try { if (localStorage.getItem(onceKey)) return false; localStorage.setItem(onceKey, '1'); } catch {} }
  notify(spec);
  return true;
}
// Two placements: centred circle/square for transient status/information; rect inside the reply for execution/actions.
// Colours and actions retain P318's Noir tokens. Held notices keep ms:0 and can be dismissed with Escape.
// A circle is a layout decision, measured against the rendered font, never a character limit.
export function circleStatus(text) {
  return !!String(text ?? '').trim() && !/[\r\n\u2028\u2029]/u.test(String(text));
}
export function circleFits(box) {
  if (!document.fonts || document.fonts.status !== 'loaded' || !circleStatus(box.querySelector('.nt-body')?.textContent)) return false;
  const probe = box.cloneNode(true);
  probe.removeAttribute('id'); probe.removeAttribute('role'); probe.setAttribute('aria-hidden', 'true'); probe.inert = true;
  probe.classList.remove('square', 'on'); probe.classList.add('circle');
  Object.assign(probe.style, { visibility:'hidden', pointerEvents:'none', left:'-10000px', top:'0', transform:'none', transition:'none', maxHeight:'none' });
  const col = probe.querySelector('.nt-text'), body = probe.querySelector('.nt-body');
  Object.assign(col.style, { width:'max-content', maxWidth:'none', flex:'none' });
  Object.assign(body.style, { whiteSpace:'pre', overflowWrap:'normal' });
  document.body.appendChild(probe);
  try {
    const css = getComputedStyle(probe), font = getComputedStyle(body);
    if (!document.fonts.check(font.font)) return false;
    // This hidden probe has transform:none: fractional layout widths cannot be rounded into a false fit.
    const bounds = probe.getBoundingClientRect(), content = col.getBoundingClientRect();
    const width = bounds.width - parseFloat(css.paddingLeft) - parseFloat(css.paddingRight);
    const height = bounds.height - parseFloat(css.paddingTop) - parseFloat(css.paddingBottom);
    const icon = probe.querySelector('.nt-ico');
    return width > 0 && content.width <= width && body.getBoundingClientRect().height <= parseFloat(font.lineHeight) + 0.01
      && content.height + (icon?.clientHeight || 0) + parseFloat(css.rowGap || 0) <= height;
  } finally { probe.remove(); }
}
function sizeCircle(box) {
  if (!box?._circleWanted) return;
  const fits = circleFits(box);
  box.classList.toggle('circle', fits); box.classList.toggle('square', !fits);
}
export const NOTIFY_ACCENTS = ['--state', '--emerald-oasis', '--windstorm', '--peachy-feeling', '--magic-carpet'];
export const FORMATS = Object.freeze({
  success:  { accent: '--emerald-oasis',  icon: 'check',    ms: 1800, shape: 'circle' },
  info:     { accent: '--state',      icon: 'info',     ms: 1800, shape: 'circle' },
  warn:     { accent: '--peachy-feeling', icon: 'warn',     ms: 3000, shape: 'rect' },
  error:    { accent: '--peachy-feeling', icon: 'error',    ms: 3000, shape: 'rect' },
  progress: { accent: '--state',   icon: 'progress', ms: 0,    shape: 'rect' },
  confirm:  { accent: '--state',      icon: 'confirm',  ms: 0,    shape: 'rect' },
});
// line icons, 24-box; app.css strokes them with --nt-accent
const ICONS = {
  check: ['M5 12.5l4.5 4.5L19 7.5'],
  info: ['M12 11v6', 'M12 7.5v.01', 'M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18z'],
  warn: ['M12 9v4.5', 'M12 17v.01', 'M10.3 4.2L2.6 18a2 2 0 0 0 1.7 3h15.4a2 2 0 0 0 1.7-3L13.7 4.2a2 2 0 0 0-3.4 0z'],
  error: ['M15 9l-6 6', 'M9 9l6 6', 'M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18z'],
  progress: ['M12 3a9 9 0 1 0 9 9'],
  confirm: ['M9.5 9a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6V14', 'M12 17.5v.01', 'M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18z'],
};
/** The resolved format of a spec (pure; unit-tested): kind falls back to info, ms 0 = held. */
export function notifyFormat(spec = {}) {
  const kind = Object.prototype.hasOwnProperty.call(FORMATS, spec.kind) ? spec.kind : 'info', f = FORMATS[kind];
  let shape = ['circle', 'square', 'rect'].includes(spec.shape) ? spec.shape : f.shape;
  // Structured/actionable notices retain their reply/page owner. A long A notice stays centred, without truncation.
  if (shape !== 'rect' && ((spec.actions || []).length || spec.title || spec.media)) shape = 'rect';
  else if (shape === 'circle' && !circleStatus(spec.text)) shape = 'square';
  const ms = spec.ms === undefined || spec.ms === null ? f.ms : Math.max(0, +spec.ms || 0);
  return { kind, accent: f.accent, icon: f.icon, shape, ms };
}
function icon(name) {
  const NS = SVG, s = document.createElementNS(NS, 'svg');
  s.setAttribute('viewBox', '0 0 24 24'); s.setAttribute('aria-hidden', 'true'); s.setAttribute('class', 'nt-ico');
  for (const d of ICONS[name] || ICONS.info) { const p = document.createElementNS(NS, 'path'); p.setAttribute('d', d); s.appendChild(p); }
  return s;
}
// P440: execution / actionable notices belong to the current reply, never above the input card.
export function replyNotice(node) {
  // Interactive sheets own the stage overlay; execution notices alone use this slot.
  if (node?.classList.contains('sheet')) return node;
  const host = el('reply-notices');
  if (host && node) host.appendChild(node);
  return node;
}
export function executionToast(text, ms = 3600, kind = 'info') {
  return notify({ text, ms, kind, shape: 'rect' });
}
if (typeof document !== 'undefined') {
  for (const id of ['shared-status', 'version-later', 'setup-banner', 'ar-renew', 'qr-banner', 'rescue-banner', 'estop-banner', 'grant-bar', 'share-notice']) replyNotice(el(id));
}
// 0.30.7 (chairman 11-11): Settings already says this exact sentence in its own status line (mail-msg …) → no second copy of it
// as a notice on top of the overlay. Only plain sentences: a notice with a button is not an echo.
function settingsLine(text) {
  const s = text == null ? '' : String(text).trim(), page = el('settings');
  if (!s || !page || page.hidden || !page.getClientRects().length) return null;
  return [...page.querySelectorAll('[role="status"]')].find((n) => !n.closest('#toast') && n.getClientRects().length && n.textContent.trim() === s) || null;
}
/** A Settings status line now says `text`: put away a notice that only repeats it (the line arrived after the notice). */
export function settingsSaid(text) {
  const s = text == null ? '' : String(text).trim();
  if (!s || !settingsLine(s)) return false;
  // An inline result supersedes only its identical sentence, not an unrelated action/held notice.
  const removed = infoQueue.filter(spec => String(spec.text).trim() === s).length;
  infoQueue = infoQueue.filter(spec => String(spec.text).trim() !== s);
  let matched = removed > 0;
  for (const box of noticeNodes()) {
    if (!box.classList.contains('on') || box.classList.contains('act') || box.querySelector('.nt-body')?.textContent.trim() !== s) continue;
    matched = true;
    if (box.id === 'notice-fifo') { clearTimeout(infoTimer); hideNotice(box); infoActive = false; nextInfo(); }
    else hideNotice(box);
  }
  return matched;
}
// P252: only the ordinary default-duration info lane queues. Explicit durations, commands,
// structured/rectangular results and every other kind retain invocation-time deadlines on #toast.
// No deduplication: a fresh DOM body and an empty 180ms interval announce repeated sentences.
const INFO_GAP_MS = 180; // current actor --dlg-dur, not an additional display delay
let infoQueue = [], infoActive = false, infoTimer;
const noticeNodes = () => [el('toast'), el('notice-fifo')].filter(Boolean);
function hideNotice(box) {
  if (!box) return;
  clearTimeout(box._t); delete box.dataset.hold;
  box.classList.remove('on', 'act', 'mail-saved');
}
function infoNode() {
  let box = el('notice-fifo');
  if (!box) {
    box = mk('div', 'toast', undefined, 'aj-notice'); box.id = 'notice-fifo';
    box.setAttribute('aria-live', 'polite'); box.setAttribute('aria-atomic', 'true');
    document.body.appendChild(box);
  }
  return box;
}
function nextInfo() {
  while (infoQueue.length && settingsLine(infoQueue[0].text)) infoQueue.shift();
  if (!infoQueue.length) { infoActive = false; return; }
  infoActive = true;
  const spec = infoQueue.shift(), box = infoNode();
  renderNotice(spec, box, () => {
    box.replaceChildren();
    infoTimer = setTimeout(nextInfo, INFO_GAP_MS);
  });
}
export function notify(spec = {}) {
  const f = notifyFormat(spec);
  const ordinary = f.kind === 'info' && f.ms === FORMATS.info.ms && f.shape !== 'rect'
    && !spec.title && !spec.media && !spec.close && !(spec.actions || []).length
    && !/`[^`\n]+`/.test(String(spec.text ?? ''));
  if (!ordinary) return renderNotice(spec, el('toast'));
  if (!el('toast')) return null;
  if (settingsLine(spec.text)) return renderNotice(spec, el('toast')); // retains existing inline echo handling
  infoQueue.push({ ...spec, text: String(spec.text ?? '') });
  if (!infoActive) nextInfo();
  return infoNode();
}
function renderNotice(spec, box, expired) {
  const f = notifyFormat(spec);
  if (!box) return null;
  box.setAttribute('data-aj-owner', 'aj-notice'); // This producer owns the existing notice actor, including scroll targets.
  if (!(spec.actions || []).length) { const line = settingsLine(spec.text); if (line) { line.scrollIntoView?.({ block: 'nearest' }); return null; } }
  delete box.dataset.sharedFollow;
  delete box.dataset.pkTest;
  delete box.dataset.previewFailure;
  delete box.dataset.popupNotice; box.style.removeProperty('--aj-notice-popup-z');
  box.classList.remove('act', 'mail-saved', 'circle', 'square', 'rect', 'glance', 'over-dlg', 'closable');
  box.classList.toggle('glance', !!spec.glance);
  box.dataset.kind = f.kind; box.style.setProperty('--nt-accent', 'var(' + f.accent + ')');
  box.setAttribute('role', f.kind === 'error' || f.kind === 'warn' ? 'alert' : 'status');
  const t = spec.text == null ? '' : String(spec.text), n = mk('span', 'nt-body'), kids = [icon(f.icon)];
  // P340 #27: a rect may carry a small picture of what it is about (the screenshot it just took) — an <img> the caller built
  if (spec.media && f.shape === 'rect' && spec.media.nodeType === 1) { spec.media.classList.add('nt-media'); kids.push(spec.media); }
  const col = mk('span', 'nt-text');
  if (spec.title && f.shape === 'rect') col.appendChild(mk('b', 'nt-title', spec.title));
  // P292: a toast that names a `command` shows it as code with ⧉ (copycode.js) and stays long enough to tap it
  const cmd = /`[^`\n]+`/.test(t);
  let ms = f.ms;
  if (cmd) { fillText(n, t); ms = ms && Math.max(ms, CMD_TOAST_MS); } else n.textContent = t;
  col.appendChild(n); kids.push(col);
  const acts = (spec.actions || []).filter((a) => a && a.label && typeof a.fn === 'function');
  if (acts.length && f.shape === 'rect') {
    const row = mk('span', 'nt-acts');
    for (const a of acts) {
      const b = document.createElement('button'); b.setAttribute('data-aj-owner', 'aj-notice'); b.type = 'button'; b.className = 'undo'; b.textContent = a.label;
      b.addEventListener('mousedown', (e) => e.preventDefault());            // keep the field's focus; on pointerdown WebKit would drop the tap's click
      b.addEventListener('click', () => { hideNotice(box); a.fn(b); });
      row.appendChild(b);
    }
    kids.push(row);
  }
  // 0.30.7 (chairman 11-11): a phone has no Esc — a held notice may carry its own close button (spec.close = its label)
  if (spec.close) {
    const x = document.createElement('button'); x.type = 'button'; x.className = 'nt-close'; x.setAttribute('data-aj-owner', 'aj-notice');
    x.setAttribute('aria-label', String(spec.close)); x.title = String(spec.close);
    const s = document.createElementNS(SVG, 'svg'); s.setAttribute('viewBox', '0 0 24 24'); s.setAttribute('aria-hidden', 'true');
    for (const d of ['M6.5 6.5l11 11', 'M17.5 6.5l-11 11']) { const p = document.createElementNS(SVG, 'path'); p.setAttribute('d', d); s.appendChild(p); }
    x.appendChild(s);
    x.addEventListener('mousedown', (e) => e.preventDefault());            // keep the field's focus (as above)
    x.addEventListener('click', () => hideNotice(box));
    kids.push(x);
  }
  box.replaceChildren(...kids);
  box.classList.toggle('closable', !!spec.close);
  box._circleWanted = f.shape === 'circle';
  box.classList.add(f.shape);
  // #556: a visible password / confirmation card owns the stage; its results use a centred rounded card above it.
  const dlg = f.shape === 'rect' && document.querySelector('.ajmodal.dlgcard:not([hidden]):not(.cp-docked),#confirm:not([hidden]):not(.cp-docked)');
  if (dlg) { document.body.appendChild(box); box.classList.add('over-dlg'); }
  else if (f.shape === 'rect') {
    // A non-chat page owns its local result card; do not hide errors behind Settings / the terminal.
    const page = [el('term'), el('settings'), el('rd'), ...document.querySelectorAll('.view.sub, #five-page')].find((n) => n && !n.hidden && n.getClientRects().length);
    const local = page && (page.querySelector('.setbox') || page);
    if (local) {
      let area = local.querySelector('.page-notices');
      if (!area) { area = mk('div', 'reply-notices page-notices'); local.appendChild(area); }
      area.appendChild(box);
      box.classList.add('over-dlg'); // #556: page results are centred cards, never a sticky bottom bar.
    } else {
      replyNotice(box);
      // 0.26.9 #472: a card open under the reply card — the notice goes right above it (never below its fold) and into view
      const slot = el('reply-notices'), card = slot && [...slot.children].find((n) => n.classList.contains('cp-docked') && !n.hidden && n.getClientRects().length);
      if (card) { if (box.nextElementSibling !== card) slot.insertBefore(box, card); slotShow(box); }
    }
  }
  else if (box.parentElement && box.parentElement !== document.body) document.body.appendChild(box);
  box.classList.toggle('aj-notice-command', cmd); box.classList.toggle('act', !!acts.length && f.shape === 'rect');
  box.classList.toggle('media', kids.some((k) => k.classList && k.classList.contains('nt-media')));
  if (ms) delete box.dataset.hold; else box.dataset.hold = '1';
  sizeCircle(box);
  box.classList.add('on');
  fitNotice();
  clearTimeout(box._t);
  if (ms) box._t = setTimeout(() => { hideNotice(box); expired?.(); }, ms);
  return box;
}
// A centred notice may use the viewport centre only while it stays clear of the composer.
// Refit for the software keyboard, a growing draft and rotation; never move focus or scroll the page.
export function noticeBounds(height, protectedTop, noticeHeight) {
  const bottom = Math.max(16, Math.min(height - 16, protectedTop - 12));
  const maxHeight = Math.max(1, bottom - 16), half = Math.min(noticeHeight, maxHeight) / 2;
  return { top: Math.max(16 + half, Math.min(height / 2, bottom - half)), maxHeight };
}
// 0388 (chairman 12-03「弹窗提醒下面不是圆角的」): a reply card too short to hold the whole notice next to its bar (keyboard
// open, a short window) must not cut it — the notice shows as the centred over-card result (#556 over-dlg) instead.
// Only a rendered slot is judged; a notice that fits keeps its place in the card.
function slotHolds(box) {
  const slot = box.parentElement;
  if (!slot || slot.id !== 'reply-notices' || !slot.getClientRects().length || !box.getClientRects().length) return true;
  const cs = getComputedStyle(slot), room = slot.clientHeight - (parseFloat(cs.paddingTop) || 0) - (parseFloat(cs.paddingBottom) || 0);
  return box.getBoundingClientRect().height <= room + 0.5;
}
function liftUnfit(box) {
  if (!box.classList.contains('on') || !box.classList.contains('rect') || box.classList.contains('over-dlg') || slotHolds(box)) return;
  document.body.appendChild(box); box.classList.add('over-dlg');
}
// A notice on screen is fitted again whenever the shared popup on top changes: the first one opens under it (it would cover the
// notice), another opens over that one, or it closes — the receipt of a saved card (P256) belongs at the centre once the password
// field is gone. Popups open and close in different ways (`hidden`, body[data-sheet] for #sheet, `open` of a <dialog>, added to or
// removed from the page), so this asks activeLayer(), which knows them all. One observer for the page's life, idle while no notice
// is up: opening a popup never adds another. It decides one microtask later: a popup that has just opened gets its aj-shared-popup
// class from another observer (ontop.js → cardplace.js) of the same round.
let noticePopup = null, noticeTier = NaN, popupCheck = false;   // the popup the notice on screen was fitted around, and its tier
const tierOf = (popup) => popup ? Number(getComputedStyle(popup).zIndex) : NaN;
const topPopup = () => { const top = activeLayer()?.element(); return top?.classList.contains('aj-shared-popup') ? top : null; };
const noticeUp = () => noticeNodes().some((n) => n.classList.contains('on'));
function followPopup() {
  popupCheck = false;
  if (!noticeUp()) return;
  const top = topPopup();
  if (top === noticePopup && Object.is(tierOf(top), noticeTier)) return;   // a card shown again in the same popup moves it up
  noticePopup = top; noticeTier = tierOf(top); fitNotice();
}
if (typeof document !== 'undefined' && document.body && typeof MutationObserver !== 'undefined') new MutationObserver(() => {
  if (!popupCheck && noticeUp()) { popupCheck = true; queueMicrotask(followPopup); }
}).observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ['hidden', 'open', 'data-sheet'] });
/** A receipt without a button of its own (「已发送 /clear」) stands in the reply card between the text and its bar, so nothing scrolls
 *  under it by itself. While it is up it takes no touch and #main reaches down behind it (app.css .takes-none, --aj-reply-reach): a
 *  finger that starts on it drags the text with the browser's own scrolling. Notices with a button, a close button or a command: as before. */
function reachBehind() {
  const slot = el('reply-notices'), main = el('main'), box = el('toast');
  if (!slot || !main || !box) return;
  const on = box.parentElement === slot && box.classList.contains('on') && !['act', 'closable', 'aj-notice-command'].some((c) => box.classList.contains(c));
  slot.classList.toggle('takes-none', on);
  if (on) main.style.setProperty('--aj-reply-reach', slot.offsetHeight + 'px'); else main.style.removeProperty('--aj-reply-reach');
}
function fitNotice(box) {
  if (!box) { for (const node of noticeNodes()) fitNotice(node); reachBehind(); return; }
  liftUnfit(box);
  if (!box?.classList.contains('on') || !['circle', 'square', 'mail-saved', 'over-dlg'].some(c => box.classList.contains(c))) return;
  if (typeof window.innerHeight !== 'number') return;
  sizeCircle(box);
  const view = window.visualViewport, height = view?.height || window.innerHeight, offset = view?.offsetTop || 0;
  // A result is one visual step above its current popup, not above an arbitrary future tier.
  // It never becomes a modal owner: password focus, Tab, Escape and signed UV keep their existing layer.
  const popup = noticePopup = topPopup(), z = noticeTier = tierOf(popup);
  if (Number.isFinite(z)) {
    box.dataset.popupNotice = '1';
    if (box.style.getPropertyValue('--aj-notice-popup-z') !== String(z + 1)) box.style.setProperty('--aj-notice-popup-z', String(z + 1));
  } else if (box.dataset.popupNotice) { delete box.dataset.popupNotice; box.style.removeProperty('--aj-notice-popup-z'); }
  // Keep the password/key field readable and clickable while a transient result is present.
  const fields = popup ? [...popup.querySelectorAll('input:not([type=hidden]),textarea,select')] : [];
  const protectedRects = [el('tools'), el('input'), ...fields].filter(n => n && !n.closest('[hidden]') && n.getClientRects().length)
    .map(n => n.getBoundingClientRect()).filter(r => r.height && r.top >= offset && r.top < offset + height);
  let protectedTop = protectedRects.length ? Math.min(...protectedRects.map(r => r.top)) - offset : height;
  const priority = el('toast'), fifo = el('notice-fifo');
  const together = priority?.classList.contains('on') && fifo?.classList.contains('on');
  // The immediate actor keeps its reply/page placement. If both are centred, reserve the lower
  // half of the existing safe area for it; the FIFO then fits above its actual rendered bounds.
  // Both retain scrolling and the same composer/password protection, never a new layer owner.
  let bounds;
  if (together && box === priority) {
    const start = 16, bottom = Math.max(start + 1, Math.min(height - 16, protectedTop - 12));
    const half = Math.max(1, (bottom - start - 12) / 2);
    bounds = { top: start + half + 12 + half / 2, maxHeight: half };
  } else {
    if (together && box === fifo) {
      const rect = priority.getBoundingClientRect();
      if (rect.height && rect.top >= offset && rect.top < offset + height) protectedTop = Math.min(protectedTop, rect.top - offset);
    }
    bounds = noticeBounds(height, protectedTop, box.scrollHeight);
  }
  box.style.setProperty('--aj-notice-center-y', `${bounds.top + offset}px`);
  box.style.setProperty('--aj-notice-max-height', `${bounds.maxHeight}px`);
  // P461: an ordinary square or centred result never takes the tap meant for the control under it; #556: only one too long to
  // show whole scrolls (app.css leaves notices with a button of their own alone).
  if (box.classList.contains('square') || box.classList.contains('over-dlg')) box.style.setProperty('--aj-notice-square-pointer-events', box.scrollHeight > box.clientHeight + 1 ? 'auto' : 'none');
  else box.style.removeProperty('--aj-notice-square-pointer-events');
}
if (typeof document !== 'undefined') {
  document.fonts?.addEventListener('loading', () => fitNotice());
  document.fonts?.addEventListener('loadingdone', () => fitNotice());
  if (typeof MutationObserver !== 'undefined') new MutationObserver(() => fitNotice()).observe(document.documentElement, { attributes:true, attributeFilter:['style','class'] });
  addEventListener('resize', () => fitNotice());
  window.visualViewport?.addEventListener('resize', () => fitNotice());
  window.visualViewport?.addEventListener('scroll', () => fitNotice());
  if (typeof ResizeObserver !== 'undefined') {
    const watch = new ResizeObserver(() => fitNotice());
    for (const id of ['tools', 'input', 'reply-notices']) { const n = el(id); if (n) watch.observe(n); }
  }
}
// the glance: kind info (an upload holds its progress line by passing a long ms)
/** P590 reload guard stopped automatic reloads: 15 s, Esc, and (0.30.7, chairman 11-11) its own close button — a phone has no Esc. */
export const RELOAD_STOP_MS = 15000;
export function reloadStoppedNotice() { return notify({ kind: 'info', shape: 'square', text: tr('reload.stopped'), ms: RELOAD_STOP_MS, close: tr('reload.close') }); }
export function toast(t, ms, kind = 'info') { return notify({ kind, text: t, ms: ms || FORMATS[kind]?.ms || 1800 }); }
export function toastOff() {
  clearTimeout(infoTimer); infoQueue.length = 0; infoActive = false;
  for (const node of noticeNodes()) hideNotice(node);
  el('notice-fifo')?.replaceChildren();
}
/** Put away exactly this sentence if it is up; any other notice stays. */
export function toastDrop(t) {
  const box = el('toast');
  if (t && box?.classList.contains('on') && box.querySelector('.nt-body')?.textContent === t) hideNotice(box);
}
// Action deadline begins now; ordinary FIFO notices never replace or postpone it.
export function toastAction(t, label, fn, ms) { notify({ kind: 'confirm', text: t, actions: [{ label, fn }], ms: ms || 5000 }); }
// a held notice is a layer like any other: Esc puts it away (transient ones go by themselves)
if (typeof document !== 'undefined') addEventListener('keydown', (e) => {
  // Modal editors and the focused PTY program own Escape while a recent notice is still visible.
  const owner = e.key === 'Escape' ? activeLayer() : null;
  const terminal = owner?.element()?.id === 'term';
  if (owner?.trap && !terminal) return;
  const program = !e.isComposing && !e.ctrlKey && !e.metaKey && e.target?.closest?.('#term-xt');
  const modal = [...document.querySelectorAll('.gdlg:not([hidden]),.ajmodal:not([hidden]):not(.cp-docked),#fsEd:not([hidden]),#rd:not([hidden])')]
    .some(n => !(terminal && n.id === 'settings') && n.getClientRects().length && getComputedStyle(n).visibility !== 'hidden');
  // The terminal may cover Settings; that underlying page must not own its header's Escape.
  if (document.querySelector('dialog[open]') || program || modal || document.body.dataset.sheet === '1') return;
  const visibleNotice = e.key === 'Escape' && noticeNodes().some(n => n.classList.contains('on'));
  if (visibleNotice) { toastOff(); e.preventDefault(); e.stopImmediatePropagation(); }
}, true);

/** Two-step confirmation for every write (and /clear): → true / false. `danger` = a destructive yes (unbind, unpair);
 *  `no` = an optional label for the other button (P182). */
const pkOff = () => { const b = el('confirm-pk'); if (b) { b.hidden = true; b.replaceChildren(); } };
/** 0317 (chairman 12-13): a sheet with a code / details block puts its words under the buttons; a plain one keeps them above. */
export const confirmTextLast = (on = true) => { const x = el('confirm-text'); if (on) el('confirm-pk').after(x); else el('confirm-details').before(x); };
let activeConfirm = null;
export function confirmSheet(title, text, yes, danger = false, no, details = '', presentation = 'center', onAnswer = null) {
  // An incoming confirmation may take the shared surface. The old one is dismissed, never answered.
  activeConfirm?.dismiss();
  return new Promise((resolve) => {
    el('confirm-title').textContent = title; fillText(el('confirm-text'), text);   /* P292: `agentj pair` in the text → code + ⧉ */ el('confirm-yes').textContent = yes;
    const raw = el('confirm-details'); raw.open = false; raw.hidden = !details; confirmTextLast(!!details);
    pkOff();   // P539: pkassist.pkSheet() fills #confirm-pk after this; every other sheet has none
    el('confirm-raw').textContent = details;
    el('confirm-yes').classList.toggle('aj-action--danger', !!danger);              // P171: unbind / unpair read as destructive
    el('confirm-yes').classList.toggle('aj-action--primary', !danger);
    const noBtn = el('confirm-no'), noWas = noBtn.textContent;              // P182: an optional label for the other button
    if (no) noBtn.textContent = no;
    const box = el('confirm'), opener = document.activeElement;
    box.dataset.popupKind = presentation;
    box.hidden = false; box.dataset.modalOpen = '1';
    el('confirm-yes').focus();
    const done = (v) => { activeConfirm = null; if (no) noBtn.textContent = noWas; box.hidden = true; raw.open = false; el('confirm-raw').textContent = ''; pkOff(); delete box.dataset.modalOpen; el('confirm-yes').onclick = null; el('confirm-no').onclick = null; if(opener?.isConnected&&!opener.closest('[hidden]')) opener.focus({preventScroll:true}); resolve(v); };
    const answer = (v) => { try { onAnswer?.(v); } finally { done(v); } };
    activeConfirm = { dismiss: () => done(false), onAnswer };
    el('confirm-yes').onclick = () => answer(true);
    el('confirm-no').onclick = () => answer(false);
  });
}
/** Pure information never requires acknowledgement. Long explanations wrap in the centred rounded square. */
export function noticeSheet(title, text) {
  notify({ kind: 'info', shape: 'circle', glance: true, text: String(text || title).replace(/`/g, ''), ms: 2000 });
  return Promise.resolve();
}
export const confirmOpen = () => !el('confirm').hidden;
export function closeConfirm(expectedAnswer) {
  if (!el('confirm').hidden && (!expectedAnswer || activeConfirm?.onAnswer === expectedAnswer)) activeConfirm?.dismiss();
}

/**
 * A secret or one-time code emptied by script stays in the browser's undo history: redo writes it back, also into the field's next use
 * and also when the key is pressed in another field. The step is not cancelled, as Chromium keeps a cancelled one on top of its history
 * and ordinary fields could not undo past it; it runs, and the field is put back as it was. Call it before the field's own listeners.
 * The same function is in dashboard/public/l10n.js (separate sites); test/secret-undo.test.mjs holds the two equal.
 */
export function noUndo(input) {
  let before = null;   // what the field held, for the one step between its two events only: never kept, never written by another event
  const history = (e) => e.inputType === 'historyUndo' || e.inputType === 'historyRedo';
  input.addEventListener('beforeinput', (e) => {
    before = history(e) ? { value: input.value, caret: [input.selectionStart, input.selectionEnd, input.selectionDirection] } : null;
  });
  input.addEventListener('input', (e) => {
    const held = before;
    before = null;
    if (!history(e)) return;
    e.stopImmediatePropagation();
    input.value = held?.value ?? '';
    // an e-mail field has no caret to read (null); in a field without the focus Safari would take the focus with it
    if (held?.caret[0] != null && input.ownerDocument.activeElement === input) input.setSelectionRange(...held.caret);
  });
  return input;
}

export function human(n) {
  return n < 1024 ? n + ' B' : n < 1048576 ? (n / 1024).toFixed(0) + ' KB' : (n / 1048576).toFixed(1) + ' MB';
}
export function stamp() { const d = new Date(); return [d.getHours(), d.getMinutes(), d.getSeconds()].map((n) => String(n).padStart(2, '0')).join(''); }
export function mmss(s) { s = Math.round(s); return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); }

// Copy primitives remain usable by pure renderers without importing page event handlers.
configureCopyNotice(spec => notify(spec));

if (typeof document !== "undefined") initSurfaceOutlines();
