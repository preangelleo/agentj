import { readNoteTextFile, NOTE_FILE_MAX } from './note-text-file.js';
import { copyButton } from './copycode.js';
import {todoItems, todoPage, TODO_BATCH, todoClosed} from './todo-view.js';
// P360 Agent J Cards (PROTOCOL §34, spec agentjarvis/docs/specs/AGENTJ-CARDS-SPEC.md): cards 6, 7, 8 … in the logo menu.
// The computer does the work; this page only draws one of the built-in templates from what the computer read and turns a
// button into a chat message — shown in full on the official confirm card, sent only on the owner's tap (or put in the
// message box as a draft). No card code runs here, no card can style the confirm card, only display preferences are stored on the phone.
import {drawCalendar} from './calendar.js';
import {drawFitness} from './jcard-fitness.js';
import * as EN from './jcard-english.js';
import {ask1, peer, isReady, textMax} from './session.js';
import {RelayMD} from './md.js';
import {t, lang, both} from './t.js';
import {confirmSheet, toast} from './ui.js';
import {registerLayer} from './layers.js';
import {sysWhen, cronText, nativeSchedulerControl, agentjTaskTarget, setTask} from './controls.js';
import {cardColor, cardHomeColor, cardSwatch, setColors, resetColors} from './jcard-color.js';
import * as PF from './pagefind.js';
import {mountPalette,resetPalettes} from './palette.js';
import {save as saveMedia, readTextMedia, readsAsText} from './media.js';
import {dismissCardEditor, openText} from './fsedit.js';
import {bindReading, cardReading, dismissCardReading, openReading, refreshReading} from './fullscreen-reader.js';
import {bindReaderSwipe, contentSkip, LESSON_EDGE} from './reader-swipe.js';
import {glyph} from './icons.js';
import { DOUBLE_MS, fileDoubleTap } from './file-gestures.js';

let system = [], list = null, busy = null, epoch = 0, view = 0;
const subs = [];
let todoScroll = null;
const todoViews = new WeakMap(), todoLimits = new Map();
const learningOriginal = new Set();
const englishAsked = new Map();   // 0.30.88: card id → until when this page waits for the words it asked the Agent for
let learningSpeaker = null;
const learningSpeechKey = 'learning:';
export function bindLearningSpeaker(speaker) { learningSpeaker = speaker; }
export function isLearningSpeech(id) { return typeof id === 'string' && id.startsWith(learningSpeechKey); }
function stopLearningSpeech() {
  if (isLearningSpeech(learningSpeaker?.id)) learningSpeaker.stop();
}
export function paintLearningSpeech(id, state) {
  for (const play of document.querySelectorAll('[data-learning-tts]')) {
    if (play.dataset.speechId === id) paintPlay(play, state);
  }
}
function paintPlay(button, state) {
  button.dataset.state = state;
  const action = { gen: 'cancel', playing: 'pause', paused: 'resume' }[state] || 'play';
  const label = t('tts.' + action) + ' · ' + t(button.dataset.ttsLabel);
  button.setAttribute('aria-label', label);
  button.title = label;
  button.setAttribute('aria-pressed', String(state === 'playing'));
  button.replaceChildren(icon({ gen: 'ttsStop', playing: 'ttsPause' }[state] || 'ttsPlay', 'jc-play-icon'));
}
function learningPlay(id, kind, text, label) {
  const key = learningSpeechKey + id + ':' + kind;
  const cardKind = id.startsWith('tang-song-learning:') ? 'poem'
    : id.startsWith('english-word-learning:') ? 'english' : 'learning';
  const play = button('', () => learningSpeaker?.tap(key, text, { raw: true, loop: true, cardKind }), 'jc-learning-play');
  play.dataset.learningTts = kind;
  play.dataset.ttsLabel = label;
  play.dataset.speechId = key;
  paintPlay(play, learningSpeaker?.state(key) || 'idle');
  return play;
}

export const available = () => !!peer.jcards1;
export const cards = () => list || [];
export const catalogReady = () => list !== null;
export const namedCards = () => [...system, ...deck()];
/** The cards the deck shows after the five system cards (switched on, in the computer's order). */
export const deck = () => cards().filter((c) => c.on);
export const nameOf = (c) => pick(c && c.name);
export function onChange(fn) { subs.push(fn); }
export function clear() { stopLearningSpeech(); dismissCardEditor(); dismissCardReading(); todoScroll?.abort(); todoScroll = null; todoLimits.clear(); learningOriginal.clear(); hideDoneChoice = undefined; filterOf.clear(); resetPalettes(); system = []; list = null; busy = null; epoch++; view++; resetColors(); for(const d of document.querySelectorAll('.jc-dialog'))d.dispatchEvent(new Event('cancel',{cancelable:true})); }
// P360 (every card has a unique internal URL): a card's address is its id — card/<id>[#<anchor>] (the name may
// repeat). ID / ANCHOR mirror host jcards.ID_RE / ANCHOR_RE.
export const ID = /^[a-z][a-z0-9-]{1,31}$/, ANCHOR = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
export const ADDR = /^card\/([a-z][a-z0-9-]{1,31})(?:#([A-Za-z0-9][A-Za-z0-9_-]{0,63}))?/;
/** One internal address, whole (host jcards.JLINK_RE): skill/ · workflow/ · doc/[<folder>/]<file>.md · card/<id>[#<anchor>] · page/. */
export const JLINK = /^(skill\/[a-z0-9][a-z0-9-]{1,63}|workflow\/[A-Za-z0-9][A-Za-z0-9._-]{0,79}|doc\/(?:[A-Za-z0-9][A-Za-z0-9._-]{0,79}\/)?[A-Za-z0-9][A-Za-z0-9._-]{0,79}\.md|card\/[a-z][a-z0-9-]{1,31}(?:#[A-Za-z0-9][A-Za-z0-9_-]{0,63})?|page\/(?:chat|workflows|skills|memory|agentj|friends|bots|cards))$/;
/** `@<name>（card/<id>）` for every switched-on card — what a mention puts in the message (the Agent reads the id), with the
 *  chip's label. Two cards with one name (or a card named like a system card, `taken`) carry 「官方」/「我的」, or the id. */
export function mentions(taken = []) {
  const on = deck(), out = [];
  for (const c of on) {
    const n = nameOf(c), same = on.filter((x) => nameOf(x) === n);
    let tag = '';
    if (same.length > 1) tag = same.filter((x) => !!x.official === !!c.official).length > 1 ? c.id : t(c.official ? 'p360.tagOfficial' : 'p360.tagMine');
    else if (taken.includes(n)) tag = t('p360.tagMine');
    out.push({ c, text: `@${n}\uFF08card/${c.id}\uFF09`, label: '@' + n + (tag ? ' · ' + tag : ''), tag });
  }
  return out;
}
const pick = (v) => (v && typeof v === 'object' ? v[lang()] || v.en || v.zh || '' : String(v || ''));
const changed = () => { for (const f of subs) f(); };
function node(tag, text, cls) { const n = document.createElement(tag); if (text !== undefined) n.textContent = text; if (cls) n.className = cls; n.setAttribute('data-aj-owner', 'aj-wallet'); return n; }
function button(text, fn, cls = 'fp-action') { const n = node('button', text, cls); n.type = 'button'; n.onclick = fn; return n; }

/** jcard_list → the list (one request at a time; an older computer without the capability: an empty list). */
export function refresh() {
  if (!available() || !isReady()) return Promise.resolve(cards());
  if (busy) return busy;
  const e = epoch;
  busy = ask1({ t: 'jcard_list', lang: lang(), learning: true, fitness: true }, 'jcard_items', 15000).then((m) => {
    busy = null;
    if (e !== epoch || !Array.isArray(m.cards)) return cards();
    const before = JSON.stringify([system, list]);
    setColors(m.colors || {});
    system = Array.isArray(m.system) ? m.system : [];
    list = m.cards.filter((c) => c && typeof c.id === 'string');
    if (JSON.stringify([system, list]) !== before) changed();
    return list;
  });
  return busy;
}

/** jcard_set: the switch saves on the host. Plaza cards and downloadable courses require the current jcard_perm digest. */
export async function setOn(id, on, seen) {
  const c = cards().find((x) => x.id === id);
  const generation = epoch;
  const m = await ask1({ t: 'jcard_set', id, on, ...(seen ? { seen } : {}) }, 'jcard_res', on && c?.downloads === true ? 25000 : 15000);
  if (epoch !== generation || !m.ok) return false;
  const current = cards().find((x) => x.id === id);
  if (current) { current.on = on; changed(); }
  return true;
}

// ---------------------------------------------------------------- line icons (the manifest names one; no card images)
const PATHS = {
  note: 'M6 3h9l4 4v14H6zM14 3v5h5M9 12h7M9 16h7',
  checklist: 'M10 6h10M10 12h10M10 18h10M3.5 6l1.5 1.5L8 4.5M3.5 12l1.5 1.5L8 10.5M3.5 18l1.5 1.5L8 16.5',
  calendar: 'M4 6h16v15H4zM4 10h16M8 3v5M16 3v5',
  folder: 'M3 6h6l2 2h10v12H3z',
  board: 'M4 4h16v16H4zM4 9h16M9 9v11',
  book: 'M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3zM5 17a3 3 0 0 1 3-3h11',
  star: 'm12 3 2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1-4.4-4.3 6.1-.9z',
  bolt: 'M13 2 4 14h7l-1 8 9-12h-7z',
  check: 'M5 12.5l4 4L19 7',
  box: 'M5 5h14v14H5z',
  cancel: 'M5 5h14v14H5zM9 9l6 6M15 9l-6 6',
  copy: 'M9 8h11v13H9zM5 16H3V3h11v2',
  ttsPlay: 'M8 5.5v13l10.5-6.5z',
  ttsPause: 'M9 6v12M15 6v12',
  ttsStop: 'M6 6h12v12H6z',
  edit: 'm4 16-1 5 5-1L20 8l-4-4zM13 7l4 4',
  delete: 'M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7M14 10v7',
  out: 'M14 4h6v6M20 4l-9 9M18 14v6H4V6h6',
  task: 'M7 5h13v15H7zM4 8H2v13h14v-2M10 10h7M10 14h5',
  report: 'M5 3h10l4 4v14H5zM15 3v5h4M8 12h8M8 16h8',
  download: 'M12 4v11M7 10l5 5 5-5M5 20h14',
};
export function icon(key, cls = 'fp-line-icon') {
  const ns = 'http://www.w3.org/2000/svg', s = document.createElementNS(ns, 'svg');
  for (const [k, v] of [['viewBox', '0 0 24 24'], ['class', cls], ['aria-hidden', 'true'], ['fill', 'none'], ['stroke', 'currentColor'], ['stroke-width', '1.7'], ['stroke-linecap', 'round'], ['stroke-linejoin', 'round']]) s.setAttribute(k, v);
  const p = document.createElementNS(ns, 'path'); p.setAttribute('d', PATHS[key] || PATHS.note); s.append(p); return s;
}

/** One deck card (the menu builds the five system cards itself). `i` = its place in the deck (5, 6, …). */
export function deckCard(c, i, open) {
  const b = button('', open, 'fp-menu-card jc-card jc-accent-' + (/^[a-z-]{2,32}$/.test(c.accent) ? c.accent : 'noir'));
  if (c.template === 'learning') b.classList.add('jc-learning-card');
  b.dataset.card = c.id; b.style.setProperty('--fp-i', String(i));
  const head = node('div', undefined, 'fp-menu-head jc-head');
  head.append(icon(c.icon, 'fp-line-icon jc-icon'));
  b.append(head, node('h2', nameOf(c), 'jc-name'), node('p', pick(c.desc), 'jc-desc'));   // one strip look with the five
  cardColor(b, c.id);
  return b;
}

// ---------------------------------------------------------------- one card's page
const PROBLEM = { empty: 'p360.empty', refused: 'p360.refused', bad_data: 'p360.badData', unreadable: 'p360.unreadable', off: 'p360.off', not_found: 'p360.gone' };
// P432: a card whose data comes from its own server on the computer (jcards_server.WHYS)
for (const w of ['server_down', 'server_timeout', 'not_card', 'server_status', 'too_big', 'too_soon', 'busy', 'bad_reply', 'stopped']) PROBLEM[w] = 'p432.' + w;
Object.assign(PROBLEM, { not_set: 'p432.o.notSet', no_vault: 'p432.o.noVault', not_a_folder: 'p432.o.noVault', no_notes: 'p432.o.noNotes' });   // P432 Obsidian

/** The element of place `at` on a drawn card page (null: not there — the page stays at its top). */
function place(box, at, m) {
  if (at === 'latest') return box.querySelector('.jc-entry') || [...box.querySelectorAll('.jc-item')].at(-1) || box;
  if (!at || !ANCHOR.test(at)) return null;
  const block = (b) => b === 'top' ? box : b === 'content' ? box.querySelector('.jc-notes,.jc-list,[data-anchor="content"]') : box.querySelector(b === 'actions' ? '.jc-actions,.jc-learning-nav' : '.jc-links');
  if (at === 'top' || at === 'actions' || at === 'links') return block(at);
  const a = (Array.isArray(m.anchors) ? m.anchors : []).find((x) => x && x.id === at);
  if (a && a.block) return block(a.block);
  if (a && a.heading) return [...box.querySelectorAll('.jc-notes :is(h1,h2,h3,h4,h5,h6)')].find((h) => h.textContent.trim() === String(a.heading).trim()) || headingEntry(box, a.heading, m);
  return [...box.querySelectorAll('.jc-item,.jc-entry')].find((li) => li.dataset.item === at) || null;   // a checklist row
}
// Legacy heading anchors retain their source-order semantics after paragraphs become cards.
// Mirror the host's note span boundaries; entry text equality would confuse duplicate notes.
function headingEntry(box, heading, m) {
  if (!Array.isArray(m.entries)) return null;
  let count=0, active=false, found=false;
  for (const line of String(m.text||'').split(/\r?\n/)) {
    const head=/^#{1,6}\s/.test(line), boundary=!line.trim()||head||/^\s*([-*_])(?:\s*\1){2,}\s*$/.test(line),bullet=/^(?:[-+*]|\d+[.)])\s+/.test(line);
    if (boundary||bullet) active=false;
    if (head) {
      if(found)return box; // An empty section stays at the card top.
      const parsed=node('div');parsed.append(RelayMD.toDOM(RelayMD.parse(line),document));
      if(parsed.textContent.trim()===String(heading).trim())found=true;
    }
    if(!boundary&&!active){if(found)return box.querySelectorAll('.jc-entry')[count]||box;count++;active=true;}
  }
  return found?box:null;
}
const WEB = /^https?:\/\/[^\s@/?#]+([/?#]\S*)?$/;
/** A card's web link: the address is shown whole first; the new tab gets no opener and no referrer (this page's address
 *  carries the pairing). Anything not plain http(s) — or with user:password@ — is not opened. */
async function web(href) {
  let u = null;
  try { u = new URL(href); } catch (_) { /* not an address */ }
  if (!u || !WEB.test(href) || !/^https?:$/.test(u.protocol) || u.username || u.password) return;
  const ask = confirmSheet(t('p360.webTitle'), href, t('p360.webOpen'));
  const shown = document.getElementById('confirm-text');
  if (shown) shown.textContent = href;
  if (await ask) window.open(u.href, '_blank', 'noopener,noreferrer');
}

/** Lesson controls write only the requesting remote's progress. The host returns the current lesson and revision. */
function drawLearning(box, initial, id, live, hooks, cardTitle) {
  const wrap = node('div', undefined, 'jc-learning');
  const status = node('p', '', 'jc-learning-status');
  status.setAttribute('role', 'status');
  box.append(status, wrap);
  let current = initial, pending = false, unwatch = null;
  const waitingNow = () => (englishAsked.get(id) || 0) > Date.now();
  // Phone: a sideways swipe on the card, or in its full-screen reader, is the previous / next button (mouse keeps the buttons).
  // The first and last lesson only give a short bounce; it never wraps around.
  function swipe(dir, surface = wrap) {
    if (!live() || pending) return;
    const target = wrap.querySelector(`[data-learn-op=${dir > 0 ? 'next' : 'previous'}]`);
    if (target && !target.disabled) {
      const from = current.position;
      // A swipe can start anywhere down the lesson: the new one is read from its top (the buttons are already there).
      change('jump', { number: from + dir }, target).then(() => {
        const page = wrap.closest('#five-page');
        if (current.position !== from && page) page.scrollTop = 0;
      });
      return;
    }
    if (!matchMedia('(prefers-reduced-motion: reduce)').matches)
      surface.animate?.([{ transform: 'translateX(0)' }, { transform: `translateX(${dir < 0 ? 10 : -10}px)` }, { transform: 'translateX(0)' }], { duration: 180 });
  }
  bindReaderSwipe(wrap, { open: () => live() && !cardReading(), step: dir => swipe(dir), exclude: target => contentSkip(target, wrap), edge: LESSON_EDGE });   // @ix read.lesson_prev read.lesson_next

  // 0.30.88 English Words: ask the Agent for the words today's goal still misses (confirm card), then read the card
  // again while it writes them in batches — the page stays usable, new words appear on their own.
  async function askWords() {
    const e = EN.englishOf(current);
    if (!e || e.need <= 0 || !live()) return;
    const prompt = EN.wordsPrompt(e, e.need);
    if (prompt.length > textMax()) return;
    // Sent straight to the Agent like 「请 Agent 生成解读」: a draft in the message box stays where it is.
    if (await run({ prompt }, { say: text => hooks.sayReviewedLearning(text) }, id)) englishAsked.set(id, Date.now() + 15 * 60000);
  }
  function watchWords() {
    if (unwatch || !waitingNow()) return;
    unwatch = EN.watch(() => ask1({ t: 'jcard_get', id, lang: lang() }, 'jcard_get', 15000), fresh => {
      if (!live()) return false;
      if (pending || document.querySelector('.jc-english-dialog[open]')) return true;
      const after = fresh.ok && fresh.id === id ? EN.englishOf(fresh.learning) : null;
      if (!after) return true;
      const before = EN.englishOf(current);
      if (after.need <= 0) englishAsked.delete(id);
      if (!before || after.remaining !== before.remaining || after.need !== before.need || fresh.learning.total !== current.total) {
        paint(fresh.learning, '');
        hooks.drawn?.();
      }
      return after.need > 0 && waitingNow();
    }, live, { most: Math.max(0, (englishAsked.get(id) || 0) - Date.now()) });
  }

  async function change(op, fields, target) {
    if (!live() || pending) return;
    const focus = document.activeElement === target;
    const focusKey = target.dataset.learnOp;
    const controls = [...wrap.querySelectorAll('button:not(:disabled), input:not(:disabled)')];
    pending = true;
    status.textContent = '';
    for (const n of controls) n.disabled = true;
    const result = await ask1({ t: 'jcard_learning', id, lang: lang(), op, revision: current.revision, ...fields }, 'jcard_learning', 15000);
    if (!live()) return;
    pending = false;
    if (result.ok && result.id === id && (result.learning?.entry || EN.englishOf(result.learning))) {
      paint(result.learning, focus ? focusKey : '');
      hooks.drawn?.();
      if ((op === 'more' || op === 'settings') && EN.englishOf(result.learning)?.need > 0) askWords();
      if (op === 'mark' && fields.done && result.learning.done) {
        // The painted Next action uses the acknowledged position and revision.
        const next = wrap.querySelector('[data-learn-op=next]');
        if (next.disabled) status.textContent = t('learning.finishedLast');
        else {
          if (focus) next.focus({ preventScroll: true });
          next.click();
        }
      }
      return;
    }
    // Never resubmit a write automatically. Read the new revision after a concurrent change.
    if (result.why === 'conflict') {
      pending = true;
      const fresh = await ask1({ t: 'jcard_get', id, lang: lang() }, 'jcard_get', 15000);
      if (!live()) return;
      pending = false;
      if (fresh.ok && fresh.id === id && (fresh.learning?.entry || EN.englishOf(fresh.learning))) {
        paint(fresh.learning, focus ? focusKey : '');
        hooks.drawn?.();
        status.textContent = t('learning.conflict');
        return;
      }
    }
    for (const n of controls) n.disabled = false;
    if (target.type === 'checkbox') target.checked = current.reminder;
    if (focus) target.focus({ preventScroll: true });
    status.textContent = t(PROBLEM[result.why] || 'learning.saveFailed');
  }

  function paint(progress, focusKey) {
    current = progress;
    const { entry, position, total, completed, today, done, reminder, due } = progress;
    const simplified = progress.simplified;
    const hasScripts = typeof simplified?.body === 'string' && Array.isArray(simplified.sections);
    const showOriginal = learningOriginal.has(id);
    const reading = hasScripts && !showOriginal ? simplified : entry;
    const speechId = entry && id + ':' + entry.id + ':' + (reading === simplified ? 'simplified' : 'original');
    // Redrawing the same passage (e.g. a reminder change) keeps its pause position.
    if (!speechId || !learningSpeaker?.id?.toString().startsWith(learningSpeechKey + speechId + ':')) stopLearningSpeech();
    const unit = pick(progress.unit_label) || t('learning.defaultUnit');
    const summary = node('div', undefined, 'jc-learning-progress');
    summary.append(
      node('p', t('learning.progress', { position, total, completed, unit })),
      node('p', today === null ? t('learning.todayEmpty') : t('learning.today', { today, unit }), 'jc-learning-today')
    );
    const en = EN.englishOf(progress);
    const englishParts = en ? [EN.goalLine(en, unit), EN.panel(en, unit, {
      more: b => change('more', {}, b), generate: () => askWords(), waiting: waitingNow() })].filter(Boolean) : [];
    if (en) watchWords();
    const reminderRow = node('label', t('learning.reminder'), 'jc-learning-reminder');
    const check = node('input');
    check.type = 'checkbox';
    check.checked = reminder;
    check.dataset.learnOp = 'reminder';
    check.onchange = () => change('reminder', { enabled: check.checked }, check);
    reminderRow.prepend(check);
    const settingsRow = en ? node('div', undefined, 'jc-english-row') : reminderRow;
    if (en) {   // the level + daily count sheet sits in the card's shared 「更多」 sheet, not on the card face
      const save = (level, daily) => change('settings', { level, daily }, wrap.querySelector('[data-learn-op=menu]') || wrap)
        .then(() => current.english?.level === level && current.english?.daily === daily);
      const acts = node('div', undefined, 'jc-actions');
      const b = button(t('p0388.more'), () => more(cardTitle, [EN.settingsAction(en, save)], hooks, id, null, null, b), 'fp-action jc-action');
      b.dataset.more = '1'; b.dataset.learnOp = 'menu'; b.setAttribute('aria-haspopup', 'dialog');
      acts.append(b); settingsRow.append(reminderRow, acts);
    }
    if (!entry) {      // an English level the Agent has not written words for yet
      summary.replaceChildren(node('p', t('learning.en.none', { completed, unit })));
      wrap.replaceChildren(summary, ...englishParts, settingsRow);
      if (focusKey) wrap.querySelector(`[data-learn-op="${focusKey}"]:not(:disabled)`)?.focus({ preventScroll: true });
      return;
    }
    const nav = node('div', undefined, 'jc-learning-nav');
    const action = (key, fn) => {
      const b = button(t('learning.' + key, { unit }), event => fn(event.currentTarget), 'fp-action jc-learning-button');
      b.dataset.learnOp = key;
      return b;
    };
    const previous = action('previous', b => change('jump', { number: position - 1 }, b));
    previous.disabled = position <= 1;
    const next = action('next', b => change('jump', { number: position + 1 }, b));
    next.disabled = position >= total;
    const mark = action('mark', b => change('mark', { entry: entry.id, done: !done }, b));
    mark.dataset.done = String(done);
    if (done) mark.textContent = t('learning.unmark');
    nav.append(previous, mark, next); // P0388: Mark learned sits in the middle, the same reach for either thumb
    const jump = node('form', undefined, 'jc-learning-jump');
    const number = node('input');
    number.type = 'number';
    number.inputMode = 'numeric';
    number.min = '1';
    number.max = String(total);
    number.step = '1';
    number.required = true;
    number.placeholder = String(position);
    const label = node('label', t('learning.number'));
    label.append(number);
    const go = node('button', t('learning.jump'), 'fp-action jc-learning-button');
    go.type = 'submit';
    go.dataset.learnOp = 'jump';
    jump.append(label, go);
    jump.onsubmit = event => {
      event.preventDefault();
      if (!jump.reportValidity() || !Number.isInteger(number.valueAsNumber)) return;
      change('jump', { number: number.valueAsNumber }, go);
    };

    const lesson = node('article', undefined, 'jc-learning-lesson');
    lesson.dataset.anchor = 'content';
    const hasWord = id === 'english-word-learning';
    const original = learningBody(reading.body, speechId, hasWord, 'jc-learning-section');
    const copyTemplate = original.querySelector('.copy').cloneNode(true);
    const reader = { title: cardTitle || entry.title, step: swipe, owner: wrap,
      render: root => renderLearningReading(root, entry, reading, copyTemplate.cloneNode(true), speechId, hasWord) };
    const trigger = button(entry.title, () => openReading({ ...reader, trigger }), 'jc-learning-title');
    trigger.setAttribute('aria-haspopup', 'dialog');
    trigger.setAttribute('aria-controls', 'rd');
    trigger.title = t('r.rd.aria');
    const title = node('h2');
    title.append(trigger);
    if (hasWord) {
      title.classList.add('jc-learning-word');
      title.append(learningPlay(speechId, 'title', entry.title, 'tts.word'));
    }
    lesson.append(title);
    if (entry.subtitle) lesson.append(node('p', entry.subtitle, 'jc-learning-subtitle'));
    lesson.append(original);
    if (progress.annotate === true && /^[0-9a-f]{64}$/.test(progress.annotationRevision) && /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(entry.id)) {
      const data = JSON.stringify({ title: entry.title, body: entry.body, sources: entry.sources || [] });
      const command = `agentj card annotate ${id} ${entry.id} --file`;
      const format = JSON.stringify({ lessonRevision: progress.annotationRevision, sections: [{ title: '…', text: '…' }] });
      const prompt = t('learning.annotatePrompt', { command, format, data });
      if (prompt.length <= textMax()) {
        const annotation = action('annotate', target => run({ prompt }, {
          say: text => { if (live() && target.isConnected) hooks.sayReviewedLearning(text); }
        }, id));
        annotation.classList.add('jc-learning-annotation');
        lesson.append(annotation);
      }
    }
    for (const section of reading.sections) lesson.append(learningSection(section));
    if (entry.sources?.length || hasScripts) {
      const sources = learningSources(entry.sources);
      if (hasScripts) {
        const script = button(t(showOriginal ? 'learning.simplifiedScript' : 'learning.originalScript'), () => {
          if (!live() || pending) return;
          if (showOriginal) learningOriginal.delete(id);
          else learningOriginal.add(id);
          paint(progress, 'script');
          hooks.drawn?.();
        }, 'jc-link jc-link-in');
        script.dataset.learnOp = 'script';
        sources.querySelector('.jc-links').append(script);
      }
      lesson.append(sources);
    }
    bindReading(lesson, { ...reader, trigger });
    wrap.replaceChildren(summary, ...englishParts, node('p', due ? t('learning.due', { unit }) : '', 'jc-learning-due'), nav, jump, lesson, settingsRow);
    refreshReading(wrap, { ...reader, trigger });
    if (focusKey) (wrap.querySelector(`[data-learn-op="${focusKey}"]:not(:disabled)`) || trigger).focus({ preventScroll: true });
  }

  paint(initial, '');
}

function learningBody(body, speechId, hasWord, cls) {
  const original = node('section', undefined, cls);
  original.append(node('h3', t(hasWord ? 'tts.example' : 'learning.body')), RelayMD.toDOM([{ tag: 'pre', code: body }], document));
  const copy = original.querySelector('.codeblock .copy');
  if (body?.trim()) copy.before(learningPlay(speechId, 'body', body, hasWord ? 'tts.example' : 'learning.body'));
  copy.addEventListener('click', () => copyButton(body, copy));
  return original;
}

function learningSection(section, fullscreen = false) {
  const item = node('section', undefined, fullscreen ? undefined : 'jc-learning-section');
  const glossary = breakdownTable(section);
  item.append(node('h3', section.title));
  if (glossary) {
    const wrap = node('div', undefined, fullscreen ? 'tablewrap' : 'fp-prose jc-learning-breakdown');
    wrap.append(glossary);
    item.append(wrap);
  } else item.append(fullscreen ? learningMarkdown(section.text) : node('p', section.text));
  return item;
}

function learningMarkdown(text) {
  const prose = RelayMD.toDOM(RelayMD.parse(text), document);
  // Course data cannot become chat actions or on-device file references.
  for (const ref of prose.querySelectorAll('.rlink,.rcmd,.mslot')) ref.replaceWith(...ref.childNodes);
  for (const link of prose.querySelectorAll('a[href]')) {
    const href = link.getAttribute('href');
    // The full destination appears in the same confirmation used by source buttons.
    // Keep it out of href so native menu/auxiliary navigation cannot skip that step.
    for (const attr of ['href', 'target', 'rel']) link.removeAttribute(attr);
    link.setAttribute('role', 'link');
    link.tabIndex = 0;
    link.onclick = () => web(href);
    link.onkeydown = event => {
      if (event.key !== 'Enter') return;
      event.preventDefault();
      link.click();
    };
  }
  for (const host of prose.querySelectorAll('.lhost')) host.remove();
  return prose;
}

function learningSources(entries = []) {
  const sources = node('section', undefined, 'jc-learning-sources');
  const links = node('div', undefined, 'jc-links');
  sources.append(node('h3', t('learning.sources')), links);
  for (const source of entries) {
    const link = button('', () => web(source.url), 'jc-link jc-link-web');
    link.append(node('span', source.title), icon('out', 'jc-link-icon'));
    links.append(link);
  }
  return sources;
}

function renderLearningReading(root, entry, reading, copy, speechId, hasWord) {
  const lesson = node('article', undefined, 'jc-learning-reader');
  const title = node('h1', entry.title, hasWord ? 'jc-learning-word' : undefined);
  if (hasWord) title.append(learningPlay(speechId, 'title', entry.title, 'tts.word'));
  lesson.append(title);
  if (entry.subtitle) lesson.append(node('p', entry.subtitle, 'jc-learning-reading-subtitle'));
  const body = node('div', undefined, 'jc-learning-reading-body');
  copy.title = t('ar.copy');
  copy.setAttribute('aria-label', copy.title);
  copy.addEventListener('click', event => {
    event.stopPropagation(); // The reader's delegated CodeBlock handler owns only buttons inside a CodeBlock.
    copyButton(reading.body, copy);
  });
  const actions = node('div', undefined, 'jc-learning-reading-actions');
  if (reading.body?.trim()) actions.append(learningPlay(speechId, 'body', reading.body, hasWord ? 'tts.example' : 'learning.body'));
  actions.append(copy);
  body.append(node('p', reading.body), actions);
  lesson.append(body);
  for (const section of reading.sections) lesson.append(learningSection(section, true));
  if (entry.sources?.length) lesson.append(learningSources(entry.sources));
  root.replaceChildren(lesson);
}

// Use the reader's existing two-column table for legacy and generated glossary rows.
function breakdownTable(section) {
  if (!both('learning.breakdownTitle').includes(section.title)) return null;
  const rows = section.text.split(/[；\n]/u).map(line => line.split('｜').map(cell => cell.trim()));
  if (!rows.every(row => row.length === 2 && row.every(Boolean))) return null;
  const table = node('table');
  const body = node('tbody');
  for (const [term, definition] of rows) {
    const row = node('tr');
    const heading = node('th', term);
    heading.scope = 'row';
    row.append(heading, node('td', definition));
    body.append(row);
  }
  table.append(body);
  return table;
}

/** Draws card `id` into `body` (the five-pages page). hooks: { title(text), say(text), draft(text), nav(jlink), at? }. */
export async function render(body, id, hooks, {automationPage = 0} = {}) {
  stopLearningSpeech();
  todoScroll?.abort(); todoScroll = null;
  const e = ++view, c = cards().find((x) => x.id === id), again = () => { if (e === view && body.isConnected) render(body, id, hooks, {automationPage}); };
  body.replaceChildren();
  hooks.title(c ? nameOf(c) : '');
  const wait = node('p', t('p244.fivepages31'), 'fp-meta'); body.append(wait);
  const m = await ask1({ t: 'jcard_get', id, lang: lang(), ...(id==='automation'?{automation_page:automationPage}:{}) }, 'jcard_get', 15000);
  if (e !== view || !body.isConnected) return;
  body.replaceChildren();
  const box = node('section', undefined, 'jc-body' + (c ? ' jc-accent-' + c.accent : ''));
  box.dataset.card = id; box.dataset.template = m.template || c?.template || ''; box.dataset.anchor = 'top';
  cardHomeColor(box,id);
  body.append(box);
  if (!m.ok) { box.append(node('p', t(PROBLEM[m.why] || (m.t === 'offline' || m.t === 'timeout' ? 'p360.offline' : 'p360.gone')), 'jc-note')); return; }
  if(id==='todo'&&m.todo?.capacity?.near_limit)box.append(node('p',t('p0287.todo.nearLimit'),'jc-note'));
  if (m.problem) box.append(node('p', t(PROBLEM[m.problem] || 'p360.unreadable'), 'jc-note'));
  if (m.template === 'calendar') {
    drawCalendar(box,m,hooks,()=>render(body,id,hooks));
  } else if (m.template === 'palette') {
    box.append(mountPalette().element);
  } else if (m.template === 'learning' && (m.learning?.entry || EN.englishOf(m.learning))) {
    drawLearning(box, m.learning, id, () => e === view && box.isConnected && document.body.dataset.fivePage === 'card', hooks, nameOf(c));
  } else if (m.template === 'fitness' && m.fitness) {
    drawFitness(box, m.fitness, id, () => e === view && box.isConnected && document.body.dataset.fivePage === 'card', icon);
  } else if (m.template === 'notes' && Array.isArray(m.entries)) {
    const stack = node('div', undefined, 'jc-notes jc-stack');
    for (const it of m.entries) {
      const entry = node('article', undefined, 'jc-entry'); entry.dataset.item = it.id;
      const acts = node('div', undefined, 'jc-entry-actions');
      for (const [op, key] of [['copy','copy'],['edit','edit'],['delete','delete']]) {
        const b = button('', async () => {
          if (op === 'copy') { await copyButton(it.text, b); return; }
          const fields = id === 'notes' && c?.official && m.noteFields === true;
          let refresh = null;
          const save = async (text, trigger) => {
            if (e !== view || !body.isConnected) return false;
            const result = await ask1({t:'jcard_note', id, entry:it.id, revision:m.revision, op, ...(op === 'edit' ? (fields ? text : {text}) : {})}, 'jcard_note', 15000);
            if (e !== view || !body.isConnected) return false;
            if (result.ok || ['conflict', 'changed'].includes(result.why)) {
              refresh = async () => {
                if (e !== view || !body.isConnected) return;
                const expected = view + 1;
                await render(body, id, hooks);
                if (!result.ok && view === expected && body.isConnected)
                  body.prepend(node('p', t('p386.changed'), 'jc-note'));
              };
              return true;
            }
            const error = t(result.why === 'looks_like_a_secret' ? 'p415.secret' : 'p386.failed');
            if (op === 'edit') toast(error);
            else { trigger.disabled = false; entry.append(node('p', error, 'jc-note')); }
            return false;
          };
          if (op === 'edit') {
            editNote(it.text, text => save(text, b), {
              trigger:b, fields:fields ? it : null, onSaved:() => refresh?.(),
            });
          } else if (await confirmSheet(t('p386.delete'), it.text, t('p386.delete'))) {
            b.disabled = true;
            if (await save(undefined, b)) await refresh?.();
          }
        }, 'jc-entry-icon');
        if (op === 'edit' && it.editable === false) b.disabled = true;
        b.setAttribute('aria-label', t('p386.'+op)); b.title=t('p386.'+op); b.dataset.noteOp=op; b.append(icon(key)); acts.append(b);
      }
      const prose=node('div',undefined,'fp-prose'); prose.append(RelayMD.toDOM(RelayMD.parse(String(it.text)),document)); if(id === 'notes' && c?.official) {
        if(it.title) entry.append(node('strong',String(it.title),'jc-note-title'));
        entry.append(prose);
        if(it.date) { const date=node('time',String(it.date),'jc-note-date'); date.dateTime=String(it.date); entry.append(date); }
        entry.append(acts);
      } else entry.append(acts,prose);
      const text = String(it.text || '');
      if (text.trim()) bindReading(prose, {title:it.title || nameOf(c), text});
      RAW.set(entry,text); stack.append(entry);
    }
    box.append(stack);
  } else if (m.template === 'automation' && Array.isArray(m.items)) {
    const pg=m.pagination;
    if(pg && Number.isInteger(pg.page) && pg.page>=0 && Number.isInteger(pg.pages) && pg.pages>=1 && pg.page<pg.pages && Number.isInteger(pg.total) && pg.total>=0) {
      const nav=node('div',undefined,'fp-actions jc-auto-nav'), page=pg.page;
      const move=next=>{if(e===view && body.isConnected)render(body,id,hooks,{automationPage:next});};
      const prev=button(t('media.pv.prev'),()=>move(page-1),'jc-auto-control'), next=button(t('media.pv.next'),()=>move(page+1),'jc-auto-control');nav.setAttribute('data-aj-owner','aj-wallet');prev.setAttribute('data-aj-owner','aj-wallet');next.setAttribute('data-aj-owner','aj-wallet');
      prev.disabled=page===0;next.disabled=page+1>=pg.pages;
      nav.append(prev,node('span',t('media.pv.page',{n:page+1,of:pg.pages})+' · '+t('mem.count',{n:pg.total}),'jc-auto-meta'),next);box.append(nav);
      if(pg.scan_limited===true)box.append(node('p',t('p0280.scheduler.scanLimited'),'jc-note'));
    }
    const stack=node('div',undefined,'jc-stack');
    for(const it of m.items) {
      const row=node('article',undefined,'jc-entry jc-automation'); row.dataset.item=it.id;
      row.append(node('h2',it.name));
      const at=button('@',()=>hooks.draft(String(it.prompt||'/agentj-automation @'+it.name)+' '),'jc-auto-at'); at.setAttribute('aria-label',t('p386.ask',{name:it.name})); row.append(at);
      const fields=node('dl'); for(const key of ['schedule','repeat','next','harness','model','description','source','scope','owner','execution','last','last_result','visibility']) { let value=it[key]; if(Array.isArray(value))value=sysWhen(value); else if(key==='schedule' && value) { let when=it.when; if(!when && typeof value==='string' && value.startsWith('[')){try{when=JSON.parse(value);}catch{}} value=Array.isArray(when)?sysWhen(when):cronText(value); } if((key==='next'||key==='last') && typeof value==='number') { const date=new Date(value>1e14?value/1000:value>1e11?value:value*1000); value=Number.isFinite(date.getTime())?date.toLocaleString(lang()==='zh'?'zh-CN':'en-GB'):null; } const desc = node('dd',value===0?'0':value||t('p386.unknown')); if (['description','last_result'].includes(key) && typeof value === 'string' && value.trim()) bindReading(desc, {title:it.name, text:value}); fields.append(node('dt',({scope:t('p0280.scheduler.scope'),owner:t('p0280.scheduler.owner'),execution:t('p0280.scheduler.execution'),last:t('p0280.scheduler.last'),last_result:t('p0280.scheduler.last_result'),visibility:t('p0280.scheduler.visibility')})[key]||t('p386.'+key)),desc); } row.append(fields);
      const control=it.control, task=agentjTaskTarget(it);
      if(control?.supported && control.target && (it.source==='agentj' ? task : control.target.kind!=='agentj-task')) {
        const target=structuredClone(control.target), snapshot=JSON.stringify(target), v=view;
        const action=button(task ? t(task.enabled?'tasks.disable':'tasks.enable') : target.op==='restore'?t('p0280.scheduler.restore'):t('p0280.scheduler.disable'),async()=>{
          action.disabled=true;
          try {
            if(v!==view || !row.isConnected || JSON.stringify(control.target)!==snapshot)return;
            const result=task ? await setTask({...it,id:task.id,tsha:task.tsha},!task.enabled,it.name,()=>v===view&&row.isConnected&&JSON.stringify(control.target)===snapshot) : await nativeSchedulerControl(target);
            if(v!==view || !row.isConnected || JSON.stringify(control.target)!==snapshot)return;
            if(!task)toast(result.ok?t('p0280.scheduler.done'):t('p0280.scheduler.failed'));
            if(result.ok)again(); else action.disabled=false;
          } catch { if(v===view && row.isConnected) { toast(t('p0280.scheduler.failed')); action.disabled=false; } }
        },'jc-auto-control');action.setAttribute('data-aj-owner','aj-wallet'); row.append(action);
      } else row.append(node('p',t('p0280.scheduler.readOnly'),'jc-note'));
      stack.append(row);
    } box.append(stack);
  } else if (m.template === 'obsidian') {   // P432: the Obsidian card — the picked notes; @ drafts the edit for the Agent
    if (m.vault) box.append(node('p', m.vault, 'fp-meta jc-vault'));
    const stack = node('div', undefined, 'jc-notes jc-stack');
    for (const it of Array.isArray(m.entries) ? m.entries : []) {
      const entry = node('article', undefined, 'jc-entry jc-obsidian'); entry.dataset.item = it.id;
      entry.append(node('h2', String(it.title || '')));
      const at = button('@', () => hooks.draft('/agentj-obsidian ' + atPath(String(it.path || ''))), 'jc-auto-at'); at.setAttribute('aria-label', t('p432.o.ask', { name: String(it.title || '') })); entry.append(at);
      if (it.problem) entry.append(node('p', t(it.problem === 'gone' ? 'p432.o.gone' : 'p360.refused'), 'jc-note'));
      const prose = node('div', undefined, 'fp-prose'); prose.append(RelayMD.toDOM(RelayMD.parse(String(it.text || '')), document)); entry.append(prose);
      if (it.cut) entry.append(node('p', t('p360.cut'), 'jc-note'));
      if (!it.problem && String(it.text || '').trim()) bindReading(prose, {title:String(it.title || nameOf(c)), text:String(it.text), trailing:it.cut ? t('p360.cut') : ''});
      RAW.set(entry, String(it.text || '') + ' ' + String(it.path || '')); stack.append(entry);
    }
    box.append(stack);
  } else if (m.template === 'files') {     // P432: the Files card — one folder at a time
    await files(box, id, hooks, () => e === view && body.isConnected);
  } else if (m.template === 'notes' && m.text) {
    const prose = node('div', undefined, 'fp-prose jc-notes');
    prose.append(RelayMD.toDOM(RelayMD.parse(String(m.text)), document));
    bindReading(prose, {title:nameOf(c), text:String(m.text), trailing:m.cut ? t('p360.cut') : ''});
    box.append(prose);
  } else if (m.template === 'checklist' && Array.isArray(m.items) && (m.items.length || m.todo)) {
    const todo = !!(m.todo && typeof m.todo === 'object');
    const ul = node('ul', undefined, 'jc-list');
    // 0.30.88 selectionActions: 「选择」 → rows become checkboxes, a bar under the list carries the card's selection buttons.
    // The host makes each button's message from the picked ids (jcard_select); it goes on the confirm card like any button.
    const sel = { on: false, ids: new Set(), bar: null, layer: null };
    const selActs = !todo && Array.isArray(m.selection) ? m.selection.filter((a) => a && typeof a.id === 'string') : [];
    const selMax = Number.isInteger(m.selectionMax) && m.selectionMax > 0 ? m.selectionMax : 50;
    const makeItem = it => {
      const li = node('li', undefined, 'jc-item'), acts = Array.isArray(it.acts) ? it.acts : [];
      li.dataset.item = it.id; li.dataset.done = it.done ? '1' : '0';
      if (sel.on) return pickRow(li, it);
      const main = button('', acts[0] ? () => run(acts[0], hooks, id, it.id, again) : null, 'jc-row');
      if (todo && id === 'todo' && c?.official && it.owner === 'agent' && it.plan === true)
        li.append(node('strong', t('p0311.todo.plan'), 'jc-todo-plan'));
      if (todo) todoRow(li, main, it);
      else if (m.itemToggle === true && typeof m.revision === 'string') {   // 0.30.88: tick done on the card (jcard_item), no message
        const tick = button('', () => toggleItem(tick), 'jc-tick');
        tick.setAttribute('role', 'checkbox'); tick.setAttribute('aria-checked', String(!!it.done)); tick.setAttribute('aria-label', String(it.text || ''));
        tick.dataset.tick = '1'; tick.append(icon(it.done ? 'check' : 'box', 'jc-check')); li.append(tick);
        main.append(node('span', String(it.text || ''), 'jc-text'));
      } else main.append(icon(it.done ? 'check' : 'box', 'jc-check'), node('span', String(it.text || ''), 'jc-text'));
      if (acts[0]) main.setAttribute('aria-label', `${acts[0].label}：${it.text}`); else main.disabled = true;
      li.append(main);
      if (id === 'todo' && c?.official) {
        li.classList.add('jc-todo-item');
        const footer = node('div', undefined, 'jc-todo-footer');
        const meta = main.querySelector('.jc-todo-meta');
        if (meta) meta.parentElement.append(meta); // keep labels in the toggle, after the full-width note
        const actions = node('div', undefined, 'jc-todo-actions');
        footer.append(actions); li.append(footer);
        // Only host-projected internal destinations; never turn free-text sources or report paths into URLs.
        for (const [kind, ref] of [['task', it.task], ['report', it.report]]) {
          const dest = typeof ref === 'string' ? ref : ref?.jlink;
          if (typeof dest !== 'string' || !JLINK.test(dest)) continue;
          const label = t('p0311.todo.' + kind);
          const link = button('', () => hooks.nav(dest), 'jc-entry-icon jc-todo-link');
          link.dataset.todoLink = kind;
          link.setAttribute('aria-label', label); link.title = label;
          link.append(icon(kind)); actions.append(link);
        }
        for (const op of it.managed ? [] : ['edit', 'delete']) {
          const b = button('', async () => {
            if (op === 'delete' && !await confirmSheet(t('p386.delete'), it.text, t('p386.delete'))) return;
            const save = async text => {
              if (e !== view || !body.isConnected) return false;
              const r = await ask1({t:'jcard_note',id,op,entry:it.id,revision:m.revision,text}, 'jcard_note',15000);
              if (e !== view || !body.isConnected) return false;
              if (!r.ok) { toast(t(r.why === 'too_large' ? 'p0287.todo.tooLarge' : r.why === 'looks_like_a_secret' ? 'p415.secret' : r.why === 'conflict' ? 'p386.changed' : 'p386.failed')); return false; }
              render(body,id,hooks); return true;
            };
            if (op === 'edit') editNote(it.text, save, {trigger:b}); else await save();
          }, 'jc-entry-icon');
          if (op === 'edit' && it.editable === false) b.disabled = true;
          b.setAttribute('aria-label', t('p386.' + op)); b.title = t('p386.' + op);
          b.dataset.todoOp = op; b.append(icon(op)); actions.append(b);
        }
      }
      const note = main.querySelector('.jc-todo-note');
      if (note) {
        main.after(note);
        bindReading(note, {title:String(it.text || nameOf(c)), text:String(it.note)});
      } else if (String(it.text || '').length > 200 || String(it.text || '').includes('\n')) {
        // Keep the existing toggle on its row. A long title gets the same reading gesture.
        enableRowReading(main, {title:nameOf(c), text:String(it.text)}, acts[0] ? () => run(acts[0], hooks, id, it.id, again) : null);
      }
      const chips = acts.slice(1);   // 0.30.88: 2 shown per row (the row + one chip); from the 3rd the chip is 「更多」
      if (chips.length > 1) { const b = button(t('p0388.more'), () => more(String(it.text || ''), chips, hooks, id, it.id, again, b), 'jc-chip jc-more'); b.setAttribute('aria-haspopup', 'dialog'); li.append(b); }
      else for (const a of chips) li.append(button(a.label, () => run(a, hooks, id, it.id, again), 'jc-chip'));
      async function toggleItem(tick) {
        if (e !== view || !body.isConnected || tick.disabled) return;
        tick.disabled = true;
        const r = await ask1({ t: 'jcard_item', id, item: it.id, done: !it.done, revision: m.revision }, 'jcard_item', 15000);
        if (e !== view || !body.isConnected || !li.isConnected) return;
        if (!r.ok) { toast(t(r.why === 'conflict' ? 'p386.changed' : 'p386.failed')); if (r.why === 'conflict') again(); else tick.disabled = false; return; }
        m.revision = r.revision;   // only this row changes: its done and its buttons' {{item.done}}
        const next = makeItem({ ...it, done: r.done === true, ...(Array.isArray(r.acts) ? { acts: r.acts } : {}) });
        li.replaceWith(next); next.querySelector('.jc-tick')?.focus({ preventScroll: true });
      }
      return li;
    };
    function pickRow(li, it) {
      const picked = sel.ids.has(it.id);
      li.dataset.picked = picked ? '1' : '0';
      const main = button('', () => {
        if (!sel.ids.has(it.id) && sel.ids.size >= selMax) { toast(t('p0388.tooMany', { n: selMax })); return; }
        if (sel.ids.has(it.id)) sel.ids.delete(it.id); else sel.ids.add(it.id);
        const next = makeItem(it); li.replaceWith(next); next.querySelector('.jc-row')?.focus({ preventScroll: true }); paintBar();
      }, 'jc-row jc-pick');
      main.setAttribute('role', 'checkbox'); main.setAttribute('aria-checked', String(picked));
      main.append(icon(picked ? 'check' : 'box', 'jc-check'), node('span', String(it.text || ''), 'jc-text'));
      li.append(main);
      return li;
    }
    function paintBar() {
      if (!sel.bar) return;
      const n = sel.ids.size;
      sel.bar.querySelector('.jc-sel-count').textContent = t('p0388.selected', { n });
      for (const b of sel.bar.querySelectorAll('.jc-sel-act')) b.disabled = n === 0;
    }
    function selecting(on) {
      if (e !== view || !body.isConnected) return;
      sel.on = on; sel.ids.clear(); box.dataset.selecting = on ? '1' : '0';
      ul.replaceChildren(...m.items.map(makeItem));
      sel.layer?.dispose(); sel.layer = null;
      sel.bar?.remove(); sel.bar = null;
      const toggle = box.querySelector('.jc-sel-toggle');
      if (toggle) toggle.parentElement.hidden = on;
      if (!on) { toggle?.focus({ preventScroll: true }); return; }
      const bar = node('div', undefined, 'jc-selbar'); bar.setAttribute('role', 'toolbar'); bar.setAttribute('aria-label', t('p0388.select'));
      const count = node('span', '', 'jc-sel-count'); count.setAttribute('aria-live', 'polite'); bar.append(count);
      for (const a of selActs) {
        const b = button(String(a.label || ''), () => sendPicked(a, b), 'jc-sel-act'); b.dataset.act = a.id; if (a.draft) b.dataset.draft = '1'; bar.append(b);
      }
      const cancel = button(t('p386.cancel'), () => selecting(false), 'jc-sel-cancel'); bar.append(cancel);
      ul.after(bar); sel.bar = bar; paintBar();
      // Esc and the remote's Back leave selection first (one layer above the card page, layers.js), then the page
      sel.layer = registerLayer({ element: () => bar, open: () => sel.on && bar.isConnected && bar.getClientRects().length > 0,
        close: () => selecting(false), fallback: () => box.querySelector('.jc-sel-toggle'), rank: 5, trap: false });
      ul.querySelector('.jc-row')?.focus({ preventScroll: true });
    }
    async function sendPicked(a, b) {
      if (!sel.ids.size || b.disabled) return;
      b.disabled = true;
      const r = await ask1({ t: 'jcard_select', id, act: a.id, items: [...sel.ids], lang: lang() }, 'jcard_select', 15000);
      if (e !== view || !body.isConnected || !sel.on) return;
      b.disabled = false;
      if (!r.ok) { toast(t(r.why === 'changed' ? 'p386.changed' : r.why === 'too_long' ? 'p0388.tooMany' : 'p386.failed', { n: Math.max(1, sel.ids.size - 1) })); if (r.why === 'changed') again(); return; }
      if (r.draft) { hooks.draft(draftText(String(r.prompt || ''))); selecting(false); return; }
      if (await run({ id: a.id, label: r.label, prompt: r.prompt }, hooks, id, null, again)) selecting(false);   // true = 发送
    }
    if (selActs.length && m.items.length) {
      const tools = node('div', undefined, 'jc-seltools');
      const pick = button(t('p0388.select'), () => selecting(true), 'jc-chip jc-sel-toggle'); pick.setAttribute('aria-pressed', 'false');
      tools.append(pick); box.append(tools);
    }
    if (todo) {
      ul.dataset.todoList = '1';
      const state = mountTodo(box, ul, m.items, id, makeItem, hooks, () => e === view && body.isConnected);
      todoViews.set(body, state);
    } else { for (const it of m.items) ul.append(makeItem(it)); box.append(ul); }
  }
  if (m.cut) box.append(node('p', t('p360.cut'), 'jc-note'));
  if (c?.official && ['notes','todo'].includes(id)) {
    const row = node('div', undefined, 'jc-actions');
    const add = button(t(id === 'notes' ? 'p415.addNote' : 'p415.addTodo'), () => directAdd(id, hooks), 'fp-action jc-action'); add.dataset.act = 'add';
    if (id === 'notes') { add.replaceChildren(document.querySelector('#rm-add > svg').cloneNode(true)); add.setAttribute('aria-label', t('p415.addNote')); add.title = t('p415.addNote'); }
    const coop = button(t('p415.collaborate'), () => { hooks.draft('/agentj-add-' + (id === 'notes' ? 'note' : 'todo') + ' '); const i=document.getElementById('input'); i.value='/agentj-add-' + (id === 'notes' ? 'note' : 'todo') + ' '; i.dispatchEvent(new Event('input')); i.focus({preventScroll:true}); i.setSelectionRange(i.value.length,i.value.length); }, 'fp-action jc-action'); coop.dataset.act = 'collaborate';
    row.append(add, coop); box.append(row);
  } else if (Array.isArray(m.actions) && m.actions.length) {
    const row = node('div', undefined, 'jc-actions');
    const SHOWN = 4, shown = m.actions.length > SHOWN ? m.actions.slice(0, SHOWN - 1) : m.actions;   // 0.30.88: the 4th place is 「更多」
    for (const a of shown) { const b = button(a.label, () => run(a, hooks, id, null, again), 'fp-action jc-action'); b.dataset.act = a.id; if (a.draft) b.dataset.draft = '1'; if (a.call) b.dataset.call = '1'; row.append(b); }
    if (shown.length < m.actions.length) { const b = button(t('p0388.more'), () => more(nameOf(c), m.actions.slice(SHOWN - 1), hooks, id, null, again, b), 'fp-action jc-action'); b.dataset.more = '1'; b.setAttribute('aria-haspopup', 'dialog'); row.append(b); }
    box.append(row);
  }
  // links (a hyperlink opens a new browser tab; an internal link navigates in place): href → the web page, jlink → inside Agent J
  if (Array.isArray(m.links) && m.links.length) {
    const row = node('div', undefined, 'jc-links');
    for (const l of m.links) {
      const out = typeof l.href === 'string', b = button(l.label, () => (out ? web(l.href) : hooks.nav(String(l.jlink || ''))), 'jc-link ' + (out ? 'jc-link-web' : 'jc-link-in'));
      b.dataset.link = l.id;
      if (out) { b.title = l.href; b.append(icon('out', 'jc-link-icon')); }
      row.append(b);
    }
    box.append(row);
  }
  if (hooks.drawn) hooks.drawn();   // P393: the page's search runs again over what was just drawn
  const at = place(box, hooks.at, m);
  if (at) {
    at.dataset.at = '1'; at.scrollIntoView({ block: 'start' }); at.classList.add('jc-flash');
    setTimeout(() => { at.classList.remove('jc-flash'); delete at.dataset.at; }, 1600);
  }
  // Storage paths belong to the managing skill, not the owner's card surface.
}

// P393 (#124 「搜「免费」显示没找到，但第一条就含「永久免费码」」): the magnifier on a card page searches the card's own records —
// every note / checklist row / automation as drawn (plus a note's raw text, so a link's address counts too). Rows that do not
// match step aside (the DOM is kept, nothing is fetched again), every hit is marked, the first one scrolled into view; a card
// drawn as one block of prose (an older computer) gets the in-text find. → { n, unit: 'entry' | 'hit' }.
const RAW = new WeakMap();
export function filter(body, q) {
  const todo = todoViews.get(body);
  if (todo && todo.box.isConnected) return todo.search(q);
  const ts = PF.terms(q), units = body ? [...body.querySelectorAll('.jc-entry, .jc-item')] : [];
  for (const u of units) {
    const on = !ts.length || PF.matches(u.textContent + ' ' + (RAW.get(u) || ''), ts);
    if (on) delete u.dataset.findOut; else u.dataset.findOut = '1';
  }
  if (!ts.length) { PF.clearMarks(); return { n: 0, unit: 'entry' }; }
  const box = body.querySelector('.jc-body') || body;
  const marks = PF.mark(box, q);
  if (units.length) {
    const shown = units.filter((u) => !u.dataset.findOut);
    if (shown[0]) shown[0].scrollIntoView({ block: 'nearest' });
    return { n: shown.length, unit: 'entry' };
  }
  if (marks) PF.step(1);
  return { n: marks, unit: 'hit' };
}

// P393 #131: a draft that ends in a slash command (`/agentj-add-todo`) goes in with a trailing space, so the box shows the
// command as an internal link at once instead of waiting for the owner's own space.
export const draftText = (text) => /(?:^|\s)[/\uFF0F][a-z0-9][a-z0-9-]{1,63}$/.test(text) ? text + ' ' : text;

// ---------------------------------------------------------------- the To-do card (P394 #130)
// P394: a label filter — only Agent J's items, only the owner's items — the host sends owner, status, start / end and
// what is due (jcards_todo.phone_items, already in the card's order); this page only draws them and filters by owner. The
// filter lives in this page's memory (nothing is stored on the phone).
const FILTERS = ['all', 'agent', 'owner'], filterOf = new Map();
const FLAG = { overdue: 'p394.overdue', due_soon: 'p394.dueSoon', end_met: 'p394.endMet', ready: 'p394.ready' };   // a free-text condition shows as its words
// localStorage is already seat-scoped by the app storage adapter. Blocked storage keeps this visit's choice.
let hideDoneChoice;
function hideDone() {
  if (hideDoneChoice === undefined) { try { hideDoneChoice = localStorage.getItem('aj.todo.hideDone') !== '0'; } catch { hideDoneChoice = true; } }
  return hideDoneChoice;
}
function mountTodo(box, ul, items, id, makeItem, hooks, live) {
  let query = '', limit = todoLimits.get(id) || TODO_BATCH, filtered = [];
  const row = node('div', undefined, 'jc-filter'); row.setAttribute('role','group'); row.setAttribute('aria-label',t('p394.filter'));
  const choice = node('label', undefined, 'jc-hide-done'), check = node('input'); check.type = 'checkbox'; check.checked = hideDone(); check.dataset.todoHideDone = '1';
  choice.append(check,node('span',t('p0287.hideDone')));
  for (const owner of FILTERS) {
    const b = button('', () => { filterOf.set(id,owner); limit = TODO_BATCH; paint(); }, 'jc-chip jc-filter-chip'); b.dataset.filter = owner; row.append(b);
  }
  box.append(row,choice,ul);
  const matches = it => !query || PF.matches([it.text,it.note,t(it.owner === 'agent'?'p394.byAgent':'p394.byOwner'),...((it.flags||[]).map(f=>FLAG[f]?t(FLAG[f]):'')),when(it.start,'start'),when(it.end,'end')].join(' '),PF.terms(query));
  function paint() {
    const owner = filterOf.get(id) || 'all';
    filtered = todoItems(items,{owner,hideDone:check.checked,matches});
    ul.replaceChildren(...todoPage(filtered,limit).map(makeItem));
    for (const b of row.querySelectorAll('.jc-filter-chip')) {
      const key = b.dataset.filter;
      b.textContent = t('p394.f.'+key)+' '+todoItems(items,{owner:key,hideDone:check.checked}).length;
      b.setAttribute('aria-pressed',String(key === owner));
    }
    ul.dataset.loaded = String(Math.min(filtered.length,limit)); ul.dataset.total = String(filtered.length);
    todoLimits.set(id,limit);
    if(query) PF.mark(box,query); else PF.clearMarks();
  }
  check.onchange = () => { hideDoneChoice = check.checked; try { localStorage.setItem('aj.todo.hideDone',check.checked?'1':'0'); } catch {} limit=TODO_BATCH; paint(); };
  // A requested internal anchor is explicit navigation, including to a completed or later item.
  const at = hooks.at === 'latest' ? items.at(-1)?.id : hooks.at, anchor = items.find(it=>it.id===at);
  if(anchor) {
    filterOf.set(id,'all'); if(todoClosed(anchor))check.checked=false;
    const eligible=todoItems(items,{hideDone:check.checked});
    limit=Math.max(limit,Math.ceil((eligible.indexOf(anchor)+1)/TODO_BATCH)*TODO_BATCH);
  }
  paint();
  const scroller = box.closest('#five-page');
  todoScroll = new AbortController();
  scroller?.addEventListener('scroll', () => {
    if(!live() || scroller.hidden || filtered.length <= limit)return;
    const edge = ul.getBoundingClientRect().bottom, bottom = scroller.getBoundingClientRect().bottom;
    if(scroller.scrollTop > 0 && edge <= bottom + 80) { limit += TODO_BATCH; paint(); }
  }, {passive:true,signal:todoScroll.signal});
  return {box,search(q) { const next=String(q||''); if(next!==query)limit=TODO_BATCH; query=next; paint(); return {n:query?filtered.length:0,unit:'entry'}; }};
}
function enableRowReading(row, options, toggle) {
  const text = row.querySelector('.jc-text');
  if (!text) return;
  if (row.disabled) {
    row.disabled = false;
    row.onclick = () => openReading({...options, trigger:row});
    return;
  }
  let timer = 0;
  row.onclick = event => {
    if (!event.detail || !text.contains(event.target)) { toggle?.(); return; }
    clearTimeout(timer);
    if (event.detail < 2) timer = setTimeout(() => { if (row.isConnected) toggle?.(); }, DOUBLE_MS + 20);
  };
  const read = () => { clearTimeout(timer); openReading({...options, trigger:row}); };
  fileDoubleTap(text, read, undefined, () => true);
  text.dataset.readerSurface = '1';
  row.setAttribute('aria-keyshortcuts', 'Alt+Enter');
  row.addEventListener('keydown', event => {
    if (event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey && event.key === 'Enter') {
      event.preventDefault(); event.stopPropagation(); read();
    }
  });
}
function when(c, kind) {
  if (!c || typeof c !== 'object') return '';
  let v = String(c.text || '');
  if (c.kind === 'at' && Number.isFinite(c.at)) {
    const d = new Date(c.at), loc = lang() === 'zh' ? 'zh-CN' : 'en-GB';
    v = c.date ? d.toLocaleDateString(loc, { month: 'short', day: 'numeric' }) : d.toLocaleString(loc, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  } else if (c.kind === 'after') v = t('p394.after', { what: v });
  return t('p394.' + kind, { when: v });
}
function todoRow(li, main, it) {
  const closed = it.status === 'done' || it.status === 'cancelled';
  li.dataset.owner = it.owner === 'agent' ? 'agent' : 'owner'; li.dataset.status = String(it.status || 'pending'); li.dataset.state = String(it.state || '');
  const flags = Array.isArray(it.flags) ? it.flags : [];
  if (!closed && flags.some((f) => f in FLAG && f !== 'check')) li.dataset.mark = flags.includes('overdue') ? 'overdue' : flags.includes('ready') && flags.length === 1 ? 'ready' : 'due';
  const body = node('span', undefined, 'jc-todo-body'), meta = node('span', undefined, 'jc-todo-meta');
  meta.append(node('span', t(li.dataset.owner === 'agent' ? 'p394.byAgent' : 'p394.byOwner'), 'jc-tag jc-tag-' + li.dataset.owner));
  if (it.status === 'active' || it.status === 'cancelled') meta.append(node('span', t('p394.s.' + it.status), 'jc-tag'));
  if (!closed) for (const f of flags) if (FLAG[f]) meta.append(node('span', t(FLAG[f]), 'jc-tag jc-flag jc-flag-' + f));
  for (const [k, c] of [['start', it.start], ['end', it.end]]) { const w = when(c, k); if (w) meta.append(node('span', w, 'jc-when')); }
  body.append(node('span', String(it.text || ''), 'jc-text'), meta);
  if (it.note) body.append(node('span', String(it.note), 'jc-todo-note'));
  main.append(icon(it.status === 'done' ? 'check' : it.status === 'cancelled' ? 'cancel' : 'box', 'jc-check'), body);
}

/** 0.30.88 「更多」: the buttons past the shown ones, in a sheet; a tap closes it and runs the button as usual (confirm card). */
function more(title, list, hooks, id, item, again, trigger) {
  document.querySelector('.jc-more-dialog')?.dispatchEvent(new Event('cancel', { cancelable: true }));
  const d = node('dialog', undefined, 'jc-dialog jc-more-dialog'), box = node('div', undefined, 'jc-more-list');
  const done = (back) => { if (!d.isConnected) return; d.close(); d.remove(); if (back) trigger?.focus({ preventScroll: true }); };
  const close = button('×', () => done(true), 'jc-dialog-close'); close.setAttribute('aria-label', t('p386.cancel'));
  for (const a of list) {
    const b = button(a.label, () => { done(false); if (a.open) a.open(trigger); else run(a, hooks, id, item, again); }, 'jc-more-act'); b.dataset.act = a.id;
    if (a.draft) b.dataset.draft = '1'; if (a.call) b.dataset.call = '1'; box.append(b);
  }
  d.append(close, node('h2', t('p0388.more')), ...(title ? [node('p', title, 'jc-more-what')] : []), box);
  d.addEventListener('cancel', (ev) => { ev.preventDefault(); done(true); });
  document.body.append(d); d.showModal(); box.querySelector('button')?.focus({ preventScroll: true });
}

/** A button: a draft goes into the message box; anything else is shown whole on the official confirm card first. P432: a
 *  button of the card's own server shows where it goes (POST to the loopback port and route) and runs only on 「运行」. */
async function run(a, hooks, id, item, again) {
  if (a.call) {
    const ask = confirmSheet(t('p432.callTitle'), a.label, t('p432.run'));
    const shown = document.getElementById('confirm-text');
    if (shown) shown.textContent = `${a.label}\n${String(a.where || '')}`;
    if (!await ask) return;
    const r = await ask1({ t: 'jcard_call', id, act: a.id, ...(item ? { item } : {}), lang: lang() }, 'jcard_call', 15000);
    toast(r.ok ? (r.message || t('p432.done')) : t(PROBLEM[r.why] || 'p432.failed'), 2600);
    if (r.ok && again) again();
    return;
  }
  const text = String(a.prompt || '');
  if (!text) return;
  if (a.draft) { hooks.draft(draftText(text)); return; }
  const ask = confirmSheet(t('p360.confirmTitle'), text, t('p360.send'));
  const shown = document.getElementById('confirm-text');
  if (shown) shown.textContent = text;   // exactly what will be sent (the sheet's fillText would turn `…` into code)
  if (await ask) { hooks.say(text); return true; }
  return false;
}

// ---------------------------------------------------------------- the Files card (P432, official `files`)
// Folders of the Agent J host, one listing at a time (jcard_files: the host walks without following links and leaves out
// hidden and credential names); a document downloads through the §13 media channel (jcard_file → media_get), its @ puts
// `@<path>` in the message box (nothing is sent) so the Agent reads it on the host. The folder shown lives in this page's memory.
const FWHY = { stopped: 'p432.stopped', no_root: 'p432.f.noRoot', refused: 'p360.refused', gone: 'p432.f.gone', not_found: 'p432.f.gone', secret: 'p432.f.secret', too_big: 'p432.f.tooBig', type: 'p432.f.type', off: 'p360.off', private: 'p360.refused', outside: 'p360.refused' };
const folderOf = new Map();
const kb = (n) => (n < 1024 ? n + ' B' : n < 1048576 ? (n / 1024).toFixed(n < 10240 ? 1 : 0) + ' KB' : (n / 1048576).toFixed(1) + ' MB');
export const atPath = (p) => '@' + (/\s/.test(p) ? `"${p}"` : p) + ' ';
async function files(box, id, hooks, live) {
  const wrap = node('div', undefined, 'jc-files'); box.append(wrap);
  const go = async (root, path) => {
    const r = await ask1({ t: 'jcard_files', id, ...(root ? { root } : {}), path: path || '' }, 'jcard_files', 15000);
    if (!live()) return;
    wrap.replaceChildren();
    const roots = Array.isArray(r.roots) ? r.roots : [];
    if (roots.length > 1) {
      const row = node('div', undefined, 'jc-filter'); row.setAttribute('role', 'group'); row.setAttribute('aria-label', t('p432.f.roots'));
      for (const x of roots) { const b = button(x.label, () => go(x.id, ''), 'jc-chip jc-filter-chip'); b.dataset.root = x.id; b.setAttribute('aria-pressed', String(x.id === r.root)); row.append(b); }
      wrap.append(row);
    }
    if (!r.ok || !Array.isArray(r.entries)) { wrap.append(node('p', t(FWHY[r.why] || (r.t === 'offline' || r.t === 'timeout' ? 'p360.offline' : 'p432.f.gone')), 'jc-note')); return; }
    folderOf.set(id, { root: r.root, path: r.path });
    const segs = r.path ? r.path.split('/') : [], crumbs = node('nav', undefined, 'jc-crumbs'), top = roots.find((x) => x.id === r.root);
    crumbs.setAttribute('aria-label', t('p432.f.where'));
    crumbs.append(button(top ? top.label : '~', () => go(r.root, ''), 'jc-chip jc-crumb'));
    segs.forEach((x, i) => crumbs.append(button(x, () => go(r.root, segs.slice(0, i + 1).join('/')), 'jc-chip jc-crumb')));
    wrap.append(crumbs);
    const ul = node('ul', undefined, 'jc-list jc-files-list');
    if (!r.entries.length) wrap.append(node('p', t('p432.f.empty'), 'jc-note'));
    for (const f of r.entries) {
      const rel = (r.path ? r.path + '/' : '') + f.name, li = node('li', undefined, 'jc-item jc-file');
      li.dataset.item = f.name; li.dataset.kind = f.kind;
      const item = () => ask1({t:'jcard_file', id, root:r.root, path:rel}, 'jcard_file', 15000);
      const readable = f.kind !== 'dir' && f.dl && readsAsText(f);
      const main = button('', f.kind === 'dir' ? () => go(r.root, rel) : readable ? async () => {
        main.disabled = true;
        try {
          const x = await item();
          if (!live() || !main.isConnected) return;
          if (!x.ok || !x.item) { toast(t(FWHY[x.why] || 'p432.f.gone')); return; }
          const file = await readTextMedia(x.item);
          if (file && live() && main.isConnected) openReading({...file, trigger:main});
        } catch (error) {
          if (live() && main.isConnected) toast(t(error?.why === 'sha' ? 'media.shaBad' : 'media.pv.fail'));
        } finally { main.disabled = false; }
      } : null, 'jc-row');
      main.append(icon(f.kind === 'dir' ? 'folder' : 'note', 'jc-check'), node('span', f.name, 'jc-text'));
      if (f.kind !== 'dir') {
        main.disabled = !readable;
        main.append(node('small', kb(Number(f.bytes) || 0), 'jc-when'));
        if (readable) main.setAttribute('aria-label', t('media.act.preview') + ' · ' + f.name);
      }
      li.append(main);
      if (f.kind !== 'dir') {
        const at = button('@', () => hooks.draft(atPath(r.label + '/' + f.name)), 'jc-chip jc-file-at'); at.setAttribute('aria-label', t('p432.f.at', { name: f.name })); li.append(at);
        if (f.dl) {
          const dl = button('', async () => {
            dl.disabled = true;
            const x = await item();
            dl.disabled = false;
            if (!x.ok || !x.item) { toast(t(FWHY[x.why] || 'p432.f.gone'), 2600); return; }
            saveMedia(x.item);
          }, 'jc-chip jc-file-dl');
          dl.append(icon('download', 'jc-link-icon')); dl.setAttribute('aria-label', t('p432.f.dl', { name: f.name })); li.append(dl);
        }
      }
      ul.append(li);
    }
    wrap.append(ul);
    if (r.more) wrap.append(node('p', t('p432.f.more', { n: r.more }), 'jc-note'));
    if (hooks.drawn) hooks.drawn();
  };
  const w = folderOf.get(id) || {};
  await go(w.root, w.path || '');
}

// ---------------------------------------------------------------- Settings → Cards
// R-0071: an official card's one-line download note (the size is that of the pinned files: chinese-poetry @ b8594f8,
// 148,829 + 151,283 bytes). Any other card with learningSources says 'r0071.need' without a size.
const NEED = { 'tang-song-learning': 'r0071.needPoetry' };
/** Fills #set-cards-list: official cards (default on, P393 #129) and the owner's own, each with its switch. hooks: { note(text) }. */
export function renderSettings(hooks) {
  const box = document.getElementById('set-cards-list');
  if (!box) return;
  const generation = epoch;
  box.replaceChildren();
  const groups = [['p360.official', cards().filter((c) => c.official)], ['p360.mine', cards().filter((c) => !c.official)]];
  for (const [title, rows] of groups) {
    box.append(node('h3', t(title), 'setg'));
    if (!rows.length) { box.append(node('p', t(title === 'p360.mine' ? 'p360.mineEmpty' : 'p360.loading'), 'setnote')); continue; }
    for (const c of rows) {
      const row = node('div', undefined, 'setrow jc-setrow'); row.dataset.card = c.id;
      const ic = node('span', undefined, 'jc-dot jc-accent-' + c.accent); ic.append(icon(c.icon, 'jc-dot-icon'));
      cardSwatch(ic, c.id);
      const lab = node('span', undefined, 'setlab jc-setlab'); lab.append(node('b', nameOf(c)), node('small', pick(c.desc)));
      const sw = button('', null, 'tgl'); sw.setAttribute('role', 'switch'); sw.setAttribute('aria-checked', String(!!c.on)); sw.setAttribute('aria-label', nameOf(c)); sw.append(node('i'));
      const live = () => epoch === generation && sw.isConnected && !!row.getClientRects().length;
      const downloadsCard = c.downloads === true;
      const protectedSwitch = !c.on && (c.src === 'plaza' || downloadsCard);
      // R-0071 (chairman 12-09): a card that needs third-party data says so in ONE small line; the review below it is plain
      // words, the host's full terms (addresses, SHA-256, data file, buttons) stay whole inside the row's 「详情」 fold.
      if (downloadsCard && !c.on) lab.append(node('small', t(NEED[c.official ? c.id : ''] || 'r0071.need'), 'jc-need'));
      const disclosure = protectedSwitch ? node('div', undefined, 'jc-src') : null;
      if (disclosure) disclosure.setAttribute('aria-live', 'polite');
      let reviewedDigest = null, terms = '';
      const lead = () => t(c.src === 'plaza' ? (downloadsCard ? 'r0071.leadPlazaDl' : 'r0071.leadPlaza') : 'r0071.leadDl');
      function paint(words, retry) {
        const open = !!disclosure.querySelector('details')?.open;
        const kids = [node('small', words, 'jc-src-lead')];
        if (retry) {
          const again = button(t('p295.ct.retry'), retry, 'aj-action aj-action--sm jc-src-retry');
          again.setAttribute('data-aj-owner', 'aj-action'); again.setAttribute('data-aj-action-context', 'dialog');
          kids.push(again);
        }
        if (terms) {
          const more = node('details', undefined, 'setfold jc-src-more'), head = node('summary');
          head.append(node('small', t('p332.details')));
          more.append(head, node('small', terms, 'jc-src-terms'));
          more.open = open;
          kids.push(more);
        }
        disclosure.replaceChildren(...kids);
      }
      async function showReview(failedDigest) {
        reviewedDigest = null;
        disclosure.hidden = false;
        paint(t('p360.loading'));
        const answer = await ask1({ t: 'jcard_perm', id: c.id, lang: lang() }, 'jcard_perm', 15000);
        if (!live()) return;
        if (!answer.ok || answer.id !== c.id || !/^[0-9a-f]{16}$/.test(answer.digest)
            || typeof answer.text !== 'string' || !answer.text.trim()) {
          terms = '';
          paint(t('p360.setFailed'));
          return;
        }
        terms = [t('p432.p.title', {name: nameOf(c)}), answer.text].join('\n');
        reviewedDigest = answer.digest;
        // Same terms as the tap that failed: one plain reason + 「重试」 (the same reviewed tap again). Changed terms: a new review.
        if (failedDigest && failedDigest === answer.digest) paint(t(downloadsCard ? 'r0071.failed' : 'p360.setFailed'), () => sw.onclick());
        else paint(lead());
      }
      sw.onclick = async () => {
        const on = sw.getAttribute('aria-checked') !== 'true';
        if (!live() || sw.disabled) return;
        const downloads = on && downloadsCard;
        sw.disabled = true;
        try {
          if (protectedSwitch && !reviewedDigest) {
            // A first tap reveals the terms but does not write or start a download.
            await showReview();
            return;
          }
          if (!downloads) sw.setAttribute('aria-checked', String(on));
          else if (disclosure) paint(t('r0071.installing'));
          const tried = on ? reviewedDigest : null;
          const ok = await setOn(c.id, on, tried);
          if (!live()) return;
          sw.setAttribute('aria-checked', String(ok ? on : !on));
          if (!ok) {
            if (!protectedSwitch) hooks.note(t('p360.setFailed'));
            // A changed digest needs a newly displayed review and a new owner tap.
            else await showReview(tried);
          }
        } finally {
          sw.disabled = false;
        }
      };
      if (disclosure) {
        disclosure.hidden = true;
        lab.append(disclosure);
      }
      row.append(ic, lab, sw); box.append(row);
    }
  }
}

// P415: owner edits remain local until an explicit save on the paired card channel.
export async function directAdd(id, hooks) {
  const generation = epoch, trigger = document.activeElement;
  const snapshot = id === 'notes' ? await ask1({t:'jcard_get',id,lang:lang()},'jcard_get',15000) : null;
  if (generation !== epoch || !trigger?.isConnected) return null;
  if (id === 'notes' && !snapshot?.ok) { toast(t('p386.failed')); return null; }
  const fields = id === 'notes' && snapshot.noteFields === true;
  let anchor = '';
  return editNote('', async text => {
    if (generation !== epoch) return false;
    const r = await ask1({t:'jcard_note', id, op:'add', ...(fields?text:{text})}, 'jcard_note', 15000);
    if (generation !== epoch) return false;
    if (!r.ok) { toast(t(r.why === 'too_large' ? 'p0287.todo.tooLarge' : r.why === 'looks_like_a_secret' ? 'p415.secret' : 'p386.failed')); return false; }
    anchor = id === 'notes' ? 'latest' : r.item.id;
    return true;
  }, {
    title:t(id === 'notes' ? 'p415.addNote' : 'p415.addTodo'),
    trigger, fields:fields ? {title:''} : null, importText:id === 'notes',
    onSaved() {
      if (generation !== epoch) return;
      toast(t('p415.saved')); hooks.nav('card/' + id + '#' + anchor);
    },
  });
}
function editNote(value, save, {title = t('p386.edit'), trigger, fields = null, importText = false, onSaved} = {}) {
  let titleInput = null;
  if (fields) {
    titleInput = document.createElement('input');
    titleInput.setAttribute('data-aj-owner', 'aj-editor');
    titleInput.type = 'text'; titleInput.value = fields.title || ''; titleInput.maxLength = 1024;
    titleInput.setAttribute('aria-label', t('p474.title'));
    titleInput.placeholder = t('p474.title');
  }
  let reading = false, picker = null, onPaste;
  const corners = {
    bottomLeft: {label:t('p415.paste'), icon:glyph('copy'), async action(editor) {
      try {
        const text = await navigator.clipboard.readText();
        if (text && !editor.insert(text) && editor.active()) toast(t('p167.size'));
        editor.focus();
      } catch { if (editor.active()) toast(t('p415.pasteHelp')); }
    }},
  };
  if (importText) {
    picker = document.createElement('input');
    picker.setAttribute('data-aj-owner', 'aj-editor');
    picker.type = 'file'; picker.accept = '.txt,text/plain'; picker.hidden = true;
    const load = async (editor, files) => {
      if (reading || !editor.active()) return;
      if (files.length !== 1) { toast(t('p167.type')); return; }
      reading = true;
      try {
        const text = await readNoteTextFile(files[0]);
        if (editor.active() && !editor.insert(text, NOTE_FILE_MAX)) throw new Error('size');
        editor.focus();
      } catch (error) {
        if (editor.active()) toast(t('p167.' + (['type','size','utf8','secret'].includes(error.message) ? error.message : 'read')));
      } finally { reading = false; picker.value = ''; }
    };
    let pendingEditor;
    corners.topRight = {label:t('p167.choose'), icon:glyph('file'), action(editor) { pendingEditor = editor; picker.click(); }};
    picker.onchange = () => { if (pendingEditor) load(pendingEditor, [...picker.files]); };
    onPaste = (event, editor) => {
      const files = [...(event.clipboardData?.files || [])];
      if (!files.length) return;
      event.preventDefault(); event.stopPropagation(); load(editor, files);
    };
  }
  return openText({
    title, value, trigger, corners, onPaste, maxLength:16000, focus:true, history:true,
    headerField:titleInput, accessory:picker,
    label:fields ? t('p474.content') : title, placeholder:fields ? t('p474.content') : '',
    async save(text) {
      if (reading || !text.trim()) return false;
      return save(fields ? {text, title:titleInput.value, ...(fields.date ? {date:fields.date} : {})} : text);
    },
    onClose(outcome) { if (outcome.saved) onSaved?.(); },
  });
}
