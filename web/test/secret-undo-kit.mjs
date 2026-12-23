// Shared by secret-undo.mjs (phone page) and ../../dashboard/test/secret_undo_browser.mjs (account page): both engines, real keys,
// and the question itself — a secret field was emptied by script: does undo or redo bring the secret back?
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const { chromium, webkit } = createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE || 'playwright');
const only = (process.env.SECRET_UNDO_ENGINE || '').split(',').filter(Boolean);
export const engines = [['chromium', chromium], ['webkit', webkit]].filter(([name]) => !only.length || only.includes(name));
// Linux WebKit: the same software rendering as p0374-ios-keyboard-webkit.mjs, or its compositor can crash
export const launchEngine = (type) => type.launch({ env: { ...process.env, LIBGL_ALWAYS_SOFTWARE: '1', WEBKIT_SKIA_ENABLE_CPU_RENDERING: '1' } });

const UNDO = 'Control+z', REDO = ['Control+y', 'Control+Shift+z'];
/** every field of the page that holds any of `secret` (a redo can also bring back a part of it) */
const holders = (p, secret) => p.evaluate((s) => [...document.querySelectorAll('input,textarea')]
  .filter((i) => i.value && [...Array(Math.max(1, s.length - 3)).keys()].some((n) => i.value.includes(s.slice(n, n + 4)))).map((i) => i.id || i.type), secret);
async function press(p, secret, keys, from, field) {
  for (const k of keys) {
    await p.keyboard.press(k);
    const found = await holders(p, secret);
    if (found.length) return `${k} in ${from} → ${found.join(',')}`;
    if (await field.isVisible() && await field.inputValue()) return `${k} in ${from} → part of it`;   // a slow page makes one step of each key
  }
  return '';
}
/** Undo and both redo shortcuts, pressed in the emptied field and then in an ordinary one. → '' or the key that brought it back. */
async function comeback(p, secret, field, other) {
  for (const [name, at] of [['the field', field], ['another field', other]]) {
    if (!at || !(await at.isVisible()) || !(await at.isEnabled())) continue;
    await at.focus();
    const hit = await press(p, secret, [...REDO, UNDO, UNDO, ...REDO, ...REDO, UNDO, UNDO, UNDO, ...REDO, ...REDO, ...REDO], name, field);
    if (hit) return hit;
  }
  return '';
}
export const staysEmpty = async (...a) => assert.equal(await comeback(...a) || 'nothing came back', 'nothing came back');
/** Typing, deleting, pasting: what the field must still do. Leaves `secret` in the field, typed with real keys.
 *  `native`: a field that is thrown away with its history instead of being guarded; undo and redo work in it, so its caret moves with them. */
export async function typeInto(p, field, secret, { native = false } = {}) {
  await field.focus();
  await p.keyboard.type(secret);
  assert.equal(await field.inputValue(), secret, 'typing');
  await p.keyboard.press('Backspace');
  assert.equal(await field.inputValue(), secret.slice(0, -1), 'deleting');
  await p.keyboard.type(secret.at(-1));
  // undo and redo must leave a half-typed secret as it stands (it was so for the secret card before this ticket)
  await p.keyboard.press(UNDO); await p.keyboard.press(REDO[0]);
  assert.equal(await field.inputValue(), secret, 'undo and redo do not touch what is typed');
  if (native) return;
  // and the caret stays in the middle of it (an e-mail or number field has none to read)
  const caret = () => field.evaluate((f) => [f.selectionStart, f.selectionEnd]);
  for (let i = 0; i < 3; i++) await p.keyboard.press('ArrowLeft');
  const at = await caret();
  if (at[0] === null) return;
  assert.deepEqual(at, [secret.length - 3, secret.length - 3], 'the arrow keys move the caret');
  for (const k of [UNDO, REDO[0]]) { await p.keyboard.press(k); assert.deepEqual(await caret(), at, `the caret after ${k}`); }
  await p.keyboard.press('End');
}
/** Select all, copy from an ordinary field, paste over what the secret field holds. */
export async function pasteInto(p, field, secret) {
  await field.evaluate((f, v) => { const t = document.createElement('input'); t.id = 'qa-paste-source'; t.value = v; f.after(t); t.focus(); t.select(); }, secret);   // beside the field: a dialog keeps the focus inside
  await p.keyboard.press('Control+c');
  await p.evaluate(() => document.getElementById('qa-paste-source').remove());
  await field.focus(); await p.keyboard.press('Control+a'); await p.keyboard.press('Control+v');
  assert.equal(await field.inputValue(), secret, 'pasting');
}

/** Typed last: in Chromium a paste over the pairing link hides that it can come back. */
export async function retype(p, field, secret, opts) {
  await p.keyboard.press('Control+a'); await p.keyboard.press('Backspace');
  assert.equal(await field.inputValue(), '', 'deleting everything');
  await typeInto(p, field, secret, opts);
}

/** Words typed in an ordinary field before a secret was typed elsewhere can still be undone and redone. Undo takes more presses:
 *  the secret's own steps, up to one per key, lie on top in the browser's one history per page, with or without the guard. */
export async function ordinaryUndo(p, field, words) {
  const until = async (key, want) => { for (let i = 0; i < 60 && await field.inputValue() !== want; i++) await p.keyboard.press(key); return field.inputValue(); };
  await field.focus();
  // on a busy machine the secret's keys make fewer steps, and the presses in the card can already have reached these words: redo has them
  assert.equal(await until(REDO[1], words), words, 'the words are there, or redo brings them back');
  assert.equal(await until(UNDO, ''), '', 'undo in an ordinary field');
  assert.equal(await until(REDO[1], words), words, 'redo in an ordinary field');   // not Ctrl+Y: in the message box that is the terminal key "yank" (js/termkeys.js)
}

/** Runs the checks of one file, prints one line each, and sets the exit code. */
export function recorder() {
  const rows = [];
  return {
    rows,
    async check(name, fn) {
      try { await fn(); rows.push({ name, ok: true }); console.log('PASS', name); }
      catch (e) { rows.push({ name, ok: false }); console.log('FAIL', name, '—', String(e.message).split('\n').filter(Boolean).slice(0, 3).join(' ').slice(0, 300)); }
    },
    end() {
      const bad = rows.filter((r) => !r.ok).length;
      console.log(JSON.stringify({ passed: rows.length - bad, failed: bad }));
      if (bad) process.exitCode = 1;
    },
  };
}
