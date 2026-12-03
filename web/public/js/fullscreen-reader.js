// Profile-independent surface for replies, text files and card content.
import { copyButton } from './copycode.js';
import { fileDoubleTap } from './file-gestures.js';
import { RelayMD } from './md.js';
import { t } from './t.js';
import { pushCardOverlay } from './card-overlay-history.js';
import { bindReaderSwipe, contentSkip, LESSON_EDGE } from './reader-swipe.js';

const $ = id => document.getElementById(id);
let reading = null;

export const readerOpen = () => !$('rd').hidden;
export const cardReading = () => reading;
export const copyReading = () => reading?.text && copyButton(reading.text, $('rdCopyBtn'));

export function showReaderSurface() {
  const root = $('rd');
  root.hidden = false;
  root.dataset.modalOpen = '1';
  document.body.dataset.reader = '1';
}

export function hideReaderSurface() {
  const root = $('rd');
  root.hidden = true;
  delete root.dataset.modalOpen;
  delete document.body.dataset.reader;
  $('rdWords').replaceChildren();
}

export function renderTextPreview(root, file, render = text => {
  root.replaceChildren(RelayMD.toDOM(RelayMD.parse(text), document));
}) {
  if (file.kind === 'markdown') render(file.text);
  else if (file.kind === 'code') {
    let length = 3;
    for (const match of file.text.matchAll(/`+/g)) length = Math.max(length, match[0].length + 1);
    const fence = '`'.repeat(length);
    render(fence + file.lang + '\n' + file.text.replace(/\n$/, '') + '\n' + fence, true);
  } else {
    root.replaceChildren();
    for (const part of file.text.replace(/\n+$/, '').split(/\n\s*\n/)) {
      const p = document.createElement('p');
      p.className = 'rdftext';
      p.textContent = part;
      root.append(p);
    }
  }
  if (file.cut) {
    const p = document.createElement('p');
    p.className = 'mpvnote';
    p.textContent = t('media.pv.more');
    root.append(p);
  }
}

let config = null;
export function configureCardReader(options) {
  config = options;
  // A card document that pages (learning cards) turns with a sideways swipe; the chat's own reader swipe stays off for cards.
  const scroll = $('rdScroll');
  bindReaderSwipe(scroll, { open: () => readerOpen() && !!reading?.step, step: dir => reading?.step(dir, scroll),
    exclude: target => contentSkip(target, scroll), edge: LESSON_EDGE });   // @ix read.lesson_prev read.lesson_next
}
export function dismissCardReading() {
  if (reading) config.close();
}

export function openReading({ title, text, render, trailing, trigger = document.activeElement, canCopy = true, step, owner }) {
  if (!config || readerOpen() || (!render && !text)) return false;
  const words = $('rdWords');
  if (render) render(words);
  else words.replaceChildren(RelayMD.toDOM(RelayMD.parse(String(text)), document));
  if (trailing) {
    const message = document.createElement('p');
    message.className = 'mpvnote';
    message.textContent = trailing;
    words.append(message);
  }
  const root = $('rd'), copy = $('rdCopyBtn'), head = $('rdWho'), actions = $('rdActs');
  const label = title || t('r.rd.aria');
  reading = { trigger, text:canCopy ? text : '', labels:[], step, owner };
  for (const node of [root, head, actions]) {
    reading.labels.push([node, node.getAttribute('data-i18n-attr'), node.getAttribute('aria-label'), node.getAttribute('title')]);
    node.removeAttribute('data-i18n-attr');
    node.setAttribute('aria-label', label);
    node.removeAttribute('title');
  }
  root.dataset.cardReader = '1';
  if (reading.text) root.dataset.cardCopy = '1';
  head.disabled = true;
  const back = $('rdReadBtn'), exit = t('r.rd.exit');
  back.hidden = false; back.disabled = false; back.classList.add('on');
  back.setAttribute('aria-pressed', 'true');
  back.setAttribute('aria-label', exit); back.title = exit;
  $('rdName').textContent = title || '';
  $('rdTime').textContent = '';
  copy.disabled = false;
  copy.hidden = false;
  showReaderSurface();
  $('rdScroll').scrollTop = 0;
  config.open();
  reading.leave = pushCardOverlay(config.close);
  $('rdFsBtn').focus({ preventScroll: true });
  return true;
}

/** The open card document moved on (a learning card's previous / next lesson): show the new one in place. */
export function refreshReading(owner, { title, render, trigger }) {
  if (!reading || reading.owner !== owner || !readerOpen()) return false;
  render($('rdWords'));
  reading.trigger = trigger;
  $('rdName').textContent = title || '';
  $('rdScroll').scrollTop = 0;
  config.open();   // the reader's own Markdown upgrades; it also mutes taps for a moment right after the turn
  return true;
}

export function closeCardReading() {
  const state = reading;
  if (!state) return;
  const root = $('rd');
  hideReaderSurface();
  delete root.dataset.cardReader;
  delete root.dataset.cardCopy;
  for (const [node, i18n, label, title] of state.labels) {
    for (const [name, value] of [['data-i18n-attr',i18n],['aria-label',label],['title',title]]) {
      if (value === null) node.removeAttribute(name);
      else node.setAttribute(name, value);
    }
  }
  $('rdWho').disabled = false;
  reading = null;
  state.leave?.();
  if (state.trigger?.isConnected) state.trigger.focus({ preventScroll: true });
}

/** Give an existing prose region the reply's double click/tap and a keyboard entry. */
export function bindReading(surface, options) {
  const open = () => openReading({ ...options, trigger: options.trigger || surface });
  if (!options.trigger) surface.tabIndex = 0;
  surface.dataset.readerSurface = '1';
  fileDoubleTap(surface, open, undefined, target => {
    const selection = getSelection();
    if (selection && !selection.isCollapsed && surface.contains(selection.anchorNode)) return false;
    return !target.closest('button,a,summary,input,textarea,select,[role=link],[role=button],[data-cc],.codeblock');
  });
  if (options.trigger) return;
  surface.addEventListener('keydown', event => {
    if (event.target !== surface || event.key !== 'Enter') return;
    event.preventDefault();
    event.stopPropagation();
    open();
  });
}
