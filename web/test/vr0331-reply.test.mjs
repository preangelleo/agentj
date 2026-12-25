import test from 'node:test';
import assert from 'node:assert/strict';
import {RelayMD} from '../public/js/md.js';
// The browser translator reads window as soon as replybtn is imported.
globalThis.window ??= {innerWidth: 390, innerHeight: 844};
const {whole, paint} = await import('../public/js/replybtn.js');

const options = (text) => {
  const out = [];
  function walk(n) {
    if (n.tag === 'rlink') out.push(n.say);
    for (const child of n.children || []) walk(child);
  }
  for (const n of RelayMD.parse(text)) walk(n);
  return out;
};

test('two final option lines, inline choices and list choices preserve their reply targets', () => {
  for (const text of [
    '请选择：\n\n[继续](reply:继续)\n[暂停](reply:暂停)',
    '请选择：[继续](reply:继续) [暂停](reply:暂停)。',
    '- [继续](reply:继续)\n- [暂停](reply:暂停)',
    '（ [继续] ( reply:继续 ) 、 [暂停](reply:暂停) ）',
  ]) assert.deepEqual(options(text), ['继续', '暂停']);
  assert.equal(whole(' 继续 ', '继续'), true);
  assert.equal(whole('继续', '/secret'), false);
  assert.equal(whole('继续', '继续\u200b'), false);
});

test('a finished stream promotes trailing options even when the first block is unchanged', () => {
  const first = {};
  const buttons = [];
  const choice = {
    textContent: '继续', dataset: {say: '继续'}, parentElement: null, closest: () => null,
    replaceWith(button) { buttons.push(button); },
  };
  const root = {firstChild: first, _rb: first, querySelectorAll(selector) {
    if (selector === 'span.rlink[data-say]') return buttons.length ? [] : [choice];
    if (selector === 'button.rbtn') return buttons;
    if (selector === 'br') return [];
    return [];
  }};
  const before = globalThis.document;
  globalThis.document = {createElement() {
    return {dataset: {}, setAttribute() {}, classList: {toggle() {}}, addEventListener() {}};
  }};
  try {
    const page = {id: 1, source: {k: 'phone'}, end: 'open'};
    const ctx = {pages: () => [page], say: async () => true};
    paint(root, page, ctx);
    assert.equal(buttons.length, 0);
    page.end = 'done';
    paint(root, page, ctx);
    assert.deepEqual(buttons.map(b => b.dataset.say), ['继续']);
  } finally { globalThis.document = before; }
});

test('ninth and later normal replies keep visibility checks, quote binding and one-tap send', async () => {
  const sent = [], buttons = [], spans = [], notes = [];
  const root = {firstChild: {}, querySelectorAll(selector) {
    if (selector === 'span.rlink[data-say]') return spans;
    if (selector === 'button.rbtn') return buttons;
    if (selector === '.rb-note') return notes;
    return [];
  }};
  root._rb = root.firstChild;
  for (const say of [...Array.from({length: 10}, (_, i) => '选项' + (i + 1)), '/secret', '隐藏\u200b']) {
    spans.push({textContent: say, dataset: {say}, parentElement: null, closest: () => null,
      replaceWith(button) { buttons.push(button); }});
  }
  const before = globalThis.document;
  const rect = {width: 80, height: 50, top: 10, bottom: 60, left: 10, right: 90};
  let hit = null, scrolls = 0;
  globalThis.document = {
    createRange: () => ({selectNodeContents() {}, getClientRects: () => [rect]}),
    elementFromPoint: () => hit,
    createElement() {
      const attrs = new Map();
      return {dataset: {}, classList: {toggle() {}},
        getAttribute: key => attrs.get(key), setAttribute: (key, value) => attrs.set(key, value),
        addEventListener(name, listener) { this[name] = listener; },
        getBoundingClientRect: () => rect, contains: () => false,
        scrollIntoView() { scrolls++; }, after(note) { notes.push(note); }};
    },
  };
  try {
    const page = {id: 5, end: 'done', source: {k: 'phone'}};
    paint(root, page, {pages: () => [page, {id: 6}], say: async (...args) => { sent.push(args); return true; }});
    assert.equal(buttons.length, 10, 'command and hidden characters remain plain text');
    const ninth = buttons[8], tenth = buttons[9];
    assert.equal(buttons[7].dataset.replyOverflow, undefined);
    assert.equal(ninth.dataset.say, '选项9');
    assert.equal(ninth.dataset.replyOverflow, 'true');
    assert.equal(tenth.dataset.replyOverflow, 'true');
    const tap = async b => { b.click({stopPropagation() {}}); await Promise.resolve(); };
    await tap(ninth);
    assert.equal(scrolls, 1, 'a covered label only scrolls into view');
    assert.deepEqual(sent, []);
    hit = ninth;
    await tap(ninth);
    assert.deepEqual(sent, [['选项9', page, {id: 5, g: '0'}]]);   // §10.2c: which group was answered; the words are the same
    assert.equal(tenth.getAttribute('aria-disabled'), 'true');
    hit = tenth;
    await tap(tenth);
    assert.equal(sent.length, 1, 'the same group cannot send again');
  } finally { globalThis.document = before; }
});
