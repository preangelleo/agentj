// 0.30.88 English Words card: level + daily word count (settings sheet), today's goal, 「再来一组」 and asking the Agent
// for new words. The host owns the level, the count and the word banks (jcards_learning_english.py); this page only shows
// them, saves the owner's choice through jcard_learning, and puts the word request on the official confirm card.
import { t } from './t.js';
import { registerLayer } from './layers.js';

const ID = /^[a-z0-9]{2,16}$/;
let sheetGeneration = 0;
registerLayer({ element: () => document.querySelector('.jc-english-dialog[open]'), open: () => !!document.querySelector('.jc-english-dialog[open]'),
  close: () => document.querySelector('.jc-english-dialog[open]')?.dispatchEvent(new Event('cancel', { cancelable: true })), rank: 81 });

function node(tag, text, cls) { const n = document.createElement(tag); if (text !== undefined) n.textContent = text; if (cls) n.className = cls; n.setAttribute('data-aj-owner', 'aj-wallet'); return n; }
function button(text, fn, cls) { const n = node('button', text, cls); n.type = 'button'; n.onclick = fn; return n; }
const int = (v, lo, hi) => Number.isInteger(v) && v >= lo && v <= hi;

/** The host's english block, or null when it is not one the page understands. */
export function englishOf(progress) {
  const e = progress && progress.english;
  if (!e || typeof e !== 'object' || !ID.test(e.level) || !Array.isArray(e.levels) || !int(e.daily, 1, 1000) || !int(e.dailyMax, 1, 1000)
      || !int(e.goal, 1, 100000) || !int(e.doneToday, 0, 100000) || !int(e.remaining, 0, 100000) || !int(e.need, 0, 1000)) return null;
  return e;
}

/** 「今天 3 / 20 词 · 大学英语四级（CET-4）」 under the progress line. */
export function goalLine(e, unit) {
  const p = node('p', t('learning.en.goal', { done: e.doneToday, goal: e.goal, unit, level: String(e.levelName || '') }), 'jc-learning-goal');
  p.dataset.englishGoal = '1';
  return p;
}

/** Today's goal reached → 「再来一组」; not enough words left for today → ask the Agent for the missing ones. */
export function panel(e, unit, { more, generate, waiting }) {
  const box = node('div', undefined, 'jc-english-panel');
  if (e.doneToday >= e.goal) {
    box.append(node('p', t('learning.en.doneToday', { goal: e.goal, unit }), 'jc-english-note'));
    if (e.more === true) {
      const b = button(t('learning.en.more'), ev => more(ev.currentTarget), 'fp-action jc-learning-button jc-english-act');
      b.dataset.learnOp = 'more';
      box.append(b);
    }
    return box;
  }
  if (e.need <= 0) return null;
  box.append(node('p', waiting ? t('learning.en.waiting', { n: e.need, unit }) : t(e.remaining ? 'learning.en.short' : 'learning.en.empty', { n: e.need, unit, level: String(e.levelName || '') }), 'jc-english-note'));
  const b = button(t('learning.en.generate', { n: e.need, unit }), ev => generate(ev.currentTarget), 'fp-action jc-learning-button jc-english-act');
  b.dataset.learnOp = 'generate';
  box.append(b);
  return box;
}

/** The request the owner sees whole on the confirm card. The host re-checks every word and drops repeats. */
export function wordsPrompt(e, count) {
  const format = JSON.stringify({ words: [{ word: '…', phonetic: '/…/', pos: '…', example: '…', meaning: '…', zh: '…', usage: '…', patterns: '… · …' }] });
  return t('learning.en.prompt', { level: String(e.levelName || e.level), n: count, command: `${e.command} --level ${e.level}`, batch: e.batchMax, format });
}

/** 「水平与每日词数」 as an item of the card's shared 「更多」 sheet (jcards.js more()); nothing new on the card face. */
export function settingsAction(e, save) {
  return { id: 'english-settings', label: t('learning.en.settings'), open: trigger => openSettings(e, save, trigger) };
}

/** Level and daily count, one sheet (P299 Noir, the shared popup system). `save(level, daily)` resolves true when the host kept it. */
export function openSettings(e, save, trigger) {
  document.querySelector('.jc-english-dialog')?.dispatchEvent(new Event('cancel', { cancelable: true }));
  const generation = ++sheetGeneration;
  const d = node('dialog', undefined, 'jc-dialog jc-english-dialog');
  let level = e.level, daily = e.daily, saving = false;
  const done = back => { if (!d.isConnected) return; d.close(); d.remove(); if (back) trigger?.focus({ preventScroll: true }); };
  const close = button('×', () => done(true), 'jc-dialog-close'); close.setAttribute('aria-label', t('p386.cancel'));
  const group = (title, cls) => { const g = node('div', undefined, 'jc-english-choices ' + cls); g.setAttribute('role', 'radiogroup'); g.setAttribute('aria-label', title); return g; };
  const choose = (g, b) => { for (const x of g.querySelectorAll('[role=radio]')) x.setAttribute('aria-checked', String(x === b)); };
  const levels = group(t('learning.en.level'), 'jc-english-levels');
  for (const x of e.levels) {
    if (!x || !ID.test(x.id)) continue;
    const b = button(String(x.name || x.id), () => { level = x.id; choose(levels, b); }, 'jc-chip jc-english-choice');
    b.setAttribute('role', 'radio'); b.setAttribute('aria-checked', String(x.id === level)); b.dataset.level = x.id;
    levels.append(b);
  }
  const counts = group(t('learning.en.daily'), 'jc-english-counts');
  const custom = node('input', undefined, 'jc-english-custom');
  custom.type = 'number'; custom.inputMode = 'numeric'; custom.min = '1'; custom.max = String(e.dailyMax); custom.step = '1';
  custom.placeholder = t('learning.en.custom', { max: e.dailyMax });
  custom.setAttribute('aria-label', t('learning.en.custom', { max: e.dailyMax }));
  const presets = Array.isArray(e.presets) ? e.presets.filter(n => int(n, 1, e.dailyMax)) : [];
  for (const n of presets) {
    const b = button(String(n), () => { daily = n; custom.value = ''; choose(counts, b); }, 'jc-chip jc-english-choice');
    b.setAttribute('role', 'radio'); b.setAttribute('aria-checked', String(n === daily)); b.dataset.daily = String(n);
    counts.append(b);
  }
  if (!presets.includes(daily)) custom.value = String(daily);
  custom.oninput = () => { const v = custom.valueAsNumber; if (int(v, 1, e.dailyMax)) { daily = v; choose(counts, null); } };
  const error = node('p', '', 'jc-english-error'); error.setAttribute('role', 'status');
  const actions = node('div', undefined, 'jc-dialog-actions');
  const ok = button(t('learning.en.save'), async () => {
    if (saving || generation !== sheetGeneration) return;
    if (custom.value !== '' && !int(custom.valueAsNumber, 1, e.dailyMax)) { error.textContent = t('learning.en.bad', { max: e.dailyMax }); custom.focus(); return; }
    saving = true; ok.disabled = true; error.textContent = '';
    const kept = await save(level, daily);
    saving = false;
    if (!d.isConnected) return;
    if (kept) done(true); else { ok.disabled = false; error.textContent = t('learning.saveFailed'); }
  }, 'fp-action');
  ok.dataset.learnOp = 'save';
  const cancel = button(t('p386.cancel'), () => done(true), 'fp-action');
  cancel.dataset.learnOp = 'cancel';
  actions.append(cancel, ok);
  d.append(close, node('h2', t('learning.en.title')),
    node('h3', t('learning.en.level'), 'jc-english-head'), levels,
    node('h3', t('learning.en.daily'), 'jc-english-head'), counts, custom,
    node('p', t('learning.en.keep'), 'jc-english-hint'), error, actions);
  d.addEventListener('cancel', ev => { ev.preventDefault(); done(true); });
  document.body.append(d); d.showModal();
  levels.querySelector('[aria-checked=true]')?.focus({ preventScroll: true });
  return d;
}

/** While the Agent writes words in batches, read the card again now and then; stop when nothing more is missing. */
export function watch(read, apply, live, { every = 6000, most = 15 * 60000 } = {}) {
  const stop = Date.now() + most;
  let timer = 0, alive = true;
  const tick = async () => {
    if (!alive || !live() || Date.now() > stop) { alive = false; return; }
    const keep = await apply(await read());
    if (alive && keep && live()) timer = setTimeout(tick, every); else alive = false;
  };
  timer = setTimeout(tick, every);
  return () => { alive = false; clearTimeout(timer); };
}
