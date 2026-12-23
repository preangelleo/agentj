// The browser runs of secret-undo.mjs and dashboard/test/secret_undo_browser.mjs cover each field; here: the two sites hold one function,
// and its rules on their own (no browser).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const source = (p) => readFileSync(new URL(p, import.meta.url), 'utf8').match(/^export (function noUndo\([\s\S]*?^\})$/m)?.[1];
const web = source('../public/js/ui.js');

test('phone page and account page have the same noUndo', () => {
  assert.ok(web);
  assert.equal(source('../../dashboard/public/l10n.js'), web);
});

test('an undo or redo step runs, is put back and is not seen by the page; other edits are', () => {
  const noUndo = new Function(`return (${web})`)(), input = Object.assign(new EventTarget(), { value: '' }), seen = [];
  assert.equal(noUndo(input), input);
  input.addEventListener('input', (e) => seen.push(e.inputType));
  const edit = (inputType, value) => {
    const before = Object.assign(new Event('beforeinput', { cancelable: true }), { inputType });
    input.dispatchEvent(before);
    assert.equal(before.defaultPrevented, false, 'a cancelled step blocks undo in other fields');
    input.value = value;
    input.dispatchEvent(Object.assign(new Event('input'), { inputType }));
  };
  edit('insertText', 'fake'); assert.equal(input.value, 'fake');
  edit('historyUndo', ''); assert.equal(input.value, 'fake');
  input.value = '';
  for (const step of ['historyRedo', 'historyUndo', 'historyRedo']) { edit(step, 'fake'); assert.equal(input.value, ''); }
  edit('insertFromPaste', 'pasted'); edit('deleteContentBackward', 'paste'); assert.equal(input.value, 'paste');
  assert.deepEqual(seen, ['insertText', 'insertFromPaste', 'deleteContentBackward']);
});

test('the kept value lives for one step only, and the caret goes back with it (vr-0333-integ2-1223)', () => {
  const noUndo = new Function(`return (${web})`)();
  const doc = {}, field = (caret) => Object.assign(noUndo(new EventTarget()), { value: '', ownerDocument: doc, selectionStart: caret, selectionEnd: caret, selectionDirection: caret === null ? null : 'none',
    set: [], setSelectionRange(...a) { if (caret === null) throw new Error('InvalidStateError'); this.set.push(a); } });
  const fire = (input, type, inputType) => input.dispatchEvent(Object.assign(new Event(type, { cancelable: true }), { inputType }));
  const step = (input, value) => { fire(input, 'beforeinput', 'historyRedo'); input.value = value; fire(input, 'input', 'historyRedo'); };
  const a = field(3); doc.activeElement = a;
  a.value = 'fake-secret'; step(a, 'fake');
  assert.equal(a.value, 'fake-secret'); assert.deepEqual(a.set, [[3, 3, 'none']], 'the caret stays where it was');
  // the page empties the field; an input event that no beforeinput announced must not write the kept value
  a.value = ''; fire(a, 'input', 'historyRedo'); assert.equal(a.value, '');
  a.value = 'late'; fire(a, 'input', 'historyUndo'); assert.equal(a.value, '', 'what an unannounced step wrote is not kept either');
  a.value = 'typed'; fire(a, 'input', 'insertText'); assert.equal(a.value, 'typed'); assert.equal(a.set.length, 1);
  const b = field(2); b.value = 'x'; step(b, 'y'); assert.equal(b.value, 'x'); assert.deepEqual(b.set, [], 'a field without the focus does not ask for it');
  const mail = field(null); doc.activeElement = mail; mail.value = 'a@example.com'; step(mail, 'a@'); assert.equal(mail.value, 'a@example.com', 'a field without a caret');
});
