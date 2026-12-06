// 0.31.1 (0311, Jarvis 12-04: 「旧升级器自己过不去」 — let the product guide the owner instead of a support reply). A Linux host on
// 0.30.47-0.30.65 has an updater that can never finish (umask 002: it writes its dependency cache 0664, then refuses it). No
// new package can fix the updater that would install it, so the owner runs the website's one fixed line on that host once.
// This page (B channel, always the newest) shows ONE closable line in the chat's banner stack (#reply-notices, with the
// rescue / assist banners) when both are true:
//   · the connection's own host version is 0.30.47-0.30.65 (the same range as repair-actions.oldUpdaterFixOf), and when the
//     host says its platform (host_info.platform), it is "linux";
//   · the loaded history holds a host-generated failure page from the last 7 days (page ts, seconds; a page without ts
//     counts): a system page repairOf() accepts — not a quote / via / forward / assist page — whose text carries one of the
//     old hosts' fixed failure phrases (auto_update.notice, humane update.auto_rollback, the install_artifact_changed words)
//     or a `/update` card of kind error.
// Copy only: the line is a constant (STUCK_FIX, the manual's #upgrade-keeps-failing section), nothing is sent to the host,
// nothing runs, no pairing changes. Closing (✕ / Esc) is remembered on this device as {v: host version, id: newest failure
// page id} (public data only); a newer failure page brings it back. A host outside the range hides it by itself.
// While the page on screen draws the old-updater card (repair-actions.js, its own terminal line) this line steps aside:
// one fix on screen, never two.
// It opens folded (Jarvis 12-05: at 390 px the open card pushed the reply off the screen): one 44 px row, the short sentence
// + ▾; a tap unfolds the sentence, the line and the link (aria-expanded). Each new failure page opens folded again.
import {mk} from './ui.js';
import {t, onLang} from './t.js';
import {copyable} from './copycode.js';
import {repairOf, OLD_UPDATER_WORDS} from './repair-actions.js';
import {registerLayer} from './layers.js';

export const STUCK_FIX = "curl --proto '=https' --tlsv1.2 -fsSL https://agentj.app/install-assistant.sh | sh -s -- --upgrade-only --repair-index";
const GUIDE = 'https://agentj.app/docs/manual/#upgrade-keeps-failing';
export const RECENT_S = 7 * 86400;
const KEY = 'aj.stuckUpdater';
// The 0.30.47-0.30.65 hosts' own fixed words (auto_update.notice / humane.json update.auto_rollback, both languages)
const FAIL_WORDS = ['自动升级未完成', '夜里升级没成功', 'Automatic update did not complete', "last night's update failed", ...OLD_UPDATER_WORDS];

/** The host version (and platform, when known) of the stuck updater. */
export function stuckHost(version, platform) {
  const m = /^0\.30\.(\d{1,3})$/.exec(typeof version === 'string' ? version : '');
  if (!m || +m[1] < 47 || +m[1] > 65) return false;
  return !(typeof platform === 'string' && platform && platform !== 'linux');
}
/** A host-generated upgrade failure page (never a quoted, forwarded or relayed copy of one). */
export function failurePage(p) {
  if (!repairOf(p)) return false;
  const s = p.source;
  if (s.via || s.forward || s.quote || p.assist) return false;
  if (s.k === 'cmd') return p.card?.cmd === 'update' && p.card.kind === 'error';
  return s.k === 'sys' && typeof p.reply === 'string' && FAIL_WORDS.some((w) => p.reply.includes(w));
}
/** The newest failure page of the last RECENT_S seconds in `pages` (id order), or null. */
export function newestFailure(pages, nowS = Date.now() / 1000) {
  const list = Array.isArray(pages) ? pages : [];
  for (let i = list.length - 1; i >= 0; i--) {
    const p = list[i], old = typeof p?.ts === 'number' && nowS - p.ts > RECENT_S;
    if (old) return null;                  // id order: everything before it is older still
    if (failurePage(p) && Number.isInteger(p.id)) return p;
  }
  return null;
}
/** What to show: {v, id} or null. `dismissed` = the stored {v, id} of the last ✕. */
export function hintFor({version, platform, pages, dismissed, nowS, card} = {}) {
  if (card || !stuckHost(version, platform)) return null;
  const f = newestFailure(pages, nowS);
  if (!f) return null;
  if (dismissed && dismissed.v === version && dismissed.id === f.id) return null;
  return {v: version, id: f.id};
}

function readDismissed() {
  try { const d = JSON.parse(localStorage.getItem(KEY) || 'null'); return d && typeof d.v === 'string' && Number.isInteger(d.id) ? d : null; } catch { return null; }
}
let box = null, shown = null, last = {}, openKey = '';
function close() {
  if (shown) { try { localStorage.setItem(KEY, JSON.stringify(shown)); } catch { /* blocked storage: closed for this page load */ } }
  last.closed = shown; paint(last);
}
function words() {
  if (!box) return;
  box.querySelector('.setup-banner__open').textContent = t('p0311.stuck.short');
  box.querySelector('.setup-banner__text').textContent = t('p0311.stuck.text');
  box.querySelector('.setup-banner__link').textContent = t('p0311.stuck.guide');
  const x = box.querySelector('.setup-banner__x'); x.setAttribute('aria-label', t('p424.bannerClose')); x.title = t('p424.bannerClose');
}
function build() {
  const slot = document.getElementById('reply-notices');
  if (!slot) return null;
  box = mk('div', 'setup-banner setup-banner--stuck'); box.id = 'stuck-updater'; box.hidden = true; box.setAttribute('role', 'status');
  const col = mk('div', 'setup-banner__col');
  const open = mk('button', 'setup-banner__open', '', 'aj-recovery'); open.type = 'button';
  open.setAttribute('aria-controls', 'stuck-updater-body');
  open.addEventListener('click', () => fold(open.getAttribute('aria-expanded') === 'true'));
  const body = mk('div', 'setup-banner__body'); body.id = 'stuck-updater-body';
  // the line in a pre that scrolls sideways (never wrapped: a wrap is not a space when typed by hand); copy at its right
  const pre = mk('pre'); pre.dataset.lang = 'sh'; pre.append(mk('code', '', STUCK_FIX));
  const link = mk('a', 'setup-banner__link', '', 'aj-recovery'); link.href = GUIDE; link.target = '_blank'; link.rel = 'noopener noreferrer';
  body.append(mk('p', 'setup-banner__text'), copyable(pre, {variant: 'block'}), link);
  const x = mk('button', 'setup-banner__x', '✕', 'aj-recovery'); x.type = 'button'; x.addEventListener('click', close);
  col.append(open, body); box.append(col, x); fold(true);
  const rescue = document.getElementById('rescue-banner');
  if (rescue && rescue.parentElement === slot) rescue.before(box); else slot.append(box);
  registerLayer({element: () => box, open: () => !!box && !box.hidden, close, rank: 1, trap: false, preserveOutsideFocus: true});
  onLang(words); words();
  return box;
}
function fold(folded) {
  if (!box) return;
  box.querySelector('.setup-banner__open').setAttribute('aria-expanded', folded ? 'false' : 'true');
  box.querySelector('.setup-banner__body').hidden = folded;
}
/** relay.js: the host version / platform, the loaded turns, and whether the old-updater card is on screen. */
export function paint(s = {}) {
  last = {...last, ...s};
  const want = hintFor({...last, dismissed: last.closed || readDismissed()});
  shown = want;
  if (!want && !box) return;
  if (!box && !build()) return;
  const key = want ? want.v + '#' + want.id : '';
  if (key !== openKey) { openKey = key; fold(true); }   // a new failure page (or a new version) opens folded
  box.hidden = !want;
}
