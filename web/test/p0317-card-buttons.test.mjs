// 0317 card-buttons (chairman 12-13 16:3x: 「按钮是不是应该放到 codeblock 下面，解释性文字上面，否则还要往下翻页才能点击确认或者扫码」):
// every confirmation / approval / QR card puts its action buttons right after the code block (or the plan / the QR) and its
// explanations under them. Static half (web-unit): the DOM order each card is built in + no CSS that reorders it visually.
// The rendered half (real page, 390 × 844 first screen, zh / en) is test/p0317-card-buttons.mjs.
// AJ_P0317_PUBLIC=<another public/> runs the same assertions on that tree (the baseline red run).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { rules, declarations } from '../tools/css-syntax.mjs';

const PUB = process.env.AJ_P0317_PUBLIC || fileURLToPath(new URL('../public/', import.meta.url));
const read = (f) => readFileSync(join(PUB, f), 'utf8');
const before = (s, a, b, what) => {
  const i = s.indexOf(a), j = s.indexOf(b);
  assert.ok(i >= 0, `${what}: ${a} present`); assert.ok(j >= 0, `${what}: ${b} present`);
  assert.ok(i < j, `${what}: ${a} comes before ${b}`);
};
const chain = (s, list, what) => { for (let k = 1; k < list.length; k++) before(s, list[k - 1], list[k], what); };
// The argument text of the one call that starts with `start` (balanced parentheses).
function call(src, start, what) {
  const at = src.indexOf(start); assert.ok(at >= 0, `${what}: ${start} present`);
  let depth = 0;
  for (let i = at + start.indexOf('('); i < src.length; i++) {
    if (src[i] === '(') depth++;
    else if (src[i] === ')' && --depth === 0) return src.slice(at, i + 1);
  }
  throw new Error(what + ': unbalanced call');
}

test('approval sheet (#sheet): code block / plan → buttons → explanations', () => {
  const html = read('index.html');
  const sheet = html.slice(html.indexOf('<section class="sheet" id="sheet"'), html.indexOf('<button class="pendtag"'));
  const id = (x) => `id="${x}"`;
  // the signed command (folded 命令详情 in v2, the code block in v1) and the inputs that go into the signature stay above
  chain(sheet, [id('source541'), id('details541'), id('cmdBox'), id('apprMailAllow'), id('askState'), id('apprBtns')], 'sheet head');
  // the button group: 批准 / 拒绝 row, its passkey line, 批准并加进目标授权, 批量批准, the countdown
  chain(sheet, [id('apprBtns'), id('apprPk'), id('apprGoalAdd'), id('apprBatch'), id('askLeft')], 'sheet buttons');
  // every explanation (the step's words / the goal plan, the scope line, the request source, why, the Agent's note) under them
  for (const x of ['action541', 'apprScope', 'approvalSource572', 'why', 'cmdReason']) before(sheet, id('askLeft'), id(x), 'sheet explanations');
  before(sheet, id('cmdReason'), 'class="elsewhere"', 'sheet foot');
});

test('terminal sheet (H1 / classifier command card, sudo, login): code → buttons → words', () => {
  const src = read('js/terminal.js');
  const build = call(src, "sheet.append(node('p', 'term-sh-origin'", 'terminal build');
  chain(build, ["'term-sh-title'", 'copyable(pre,', 'copyable(pre2,', "'term-sh-warn'", 'shPw, sbad', 'acts', "'term-sh-pk'", "'term-sh-note'"], 'terminal build');
  // a command card (agent / confirm) moves its words under the passkey line; sudo's text is its code block's label
  assert.match(src, /\$\(o\.kind === 'agent' \|\| o\.kind === 'confirm' \? 'term-sh-pk' : 'term-sh-title'\)\.after\(\$\('term-sh-text'\)\);/);
});

test('sudo / secret card (elevate): command rows + field → buttons → scope line + note', () => {
  const src = read('js/elevate.js');
  const form = call(src, "form.append(hide,", 'elevate form');
  chain(form, ["'elev-title'", "'elev-rows'", 'input', 'saveOpt', "'elev-left'", 'err, acts'], 'elevate form');
  assert.ok(!form.includes("'elev-scope'") && !form.includes("'elev-note'"), 'the scope line and the note are not above the buttons');
  chain(call(src, 'acts.after(', 'elevate after'), ["'elev-pk'", "'elev-scope'", "'elev-note'"], 'elevate under the buttons');
});

test('secret pickup card: rows → buttons → scope line + note', () => {
  const box = call(read('js/secretout.js'), "box.append(node('p', 'sout-kicker'", 'secretout box');
  chain(box, ["'sout-title'", "'sout-rows'", 'mask, val', "'sout-left'", 'main', "'sout-pk'", 'decline', "'sout-scope'", "'sout-note'"], 'secretout box');
});

test('login QR card: QR → buttons → how-to note', () => {
  const box = call(read('js/logincard.js'), "box.append(node('p', 'lqr-kicker'", 'login box');
  chain(box, ["'lqr-title'", 'frame', "'lqr-left'", 'acts', 'tg, later', "'lqr-note'"], 'login box');
});

test('v2 special decoration (sudo / secret / pickup / terminal login): details → buttons → the step words', () => {
  const src = read('js/approval-special541.js');
  assert.match(src, /actions\.append\(allow,doubt,deny\);box\.append\(actions\);actions\.after\(action\);/);
  assert.match(src, /d\.action\?\.remove\(\)/, 'restore removes the moved words with the rest of the decoration');
});

test('long-task opening card: plan + choices → buttons → setup, clauses, full brief', () => {
  const src = read('js/longtask.js');
  const r = src.slice(src.indexOf('function render()'), src.indexOf('function complete('));
  chain(r, ["t('lt.what')", "t('lt.choose'", 'box.append(go, back)', "t('lt.setup')", "lt-opt-sec'", "t('lt.confirms')", "'lt-sec lt-full'"], 'long-task render');
});

test('no CSS rule reorders a card visually (order / *-reverse / grid placement on the moved blocks or their parents)', () => {
  const moved = /#(?:action541|apprScope|approvalSource572|why|cmdReason|apprBtns|apprPk|details541|cmdBox|askLeft|elev-scope|elev-note|elev-pk|elev-rows|sout-scope|sout-note|sout-pk|sout-rows|lqr-note|lqr-frame|lqr-warning|term-sh-text|term-sh-note|term-sh-pk|term-sh-pre|lt-go|lt-back)\b|\.(?:elev-acts|sout-main|lqr-acts|term-acts|special-buttons541|special-main541|auth-action541|lt-sec|lt-clauses|lt-full|lt-left)\b/;
  const parent = /(?:^|[\s>,])(?:#sheet|\.sheet|\.term-sheet|#term-sheet|#elev-form|\.elev|\.sout|\.lqr|#lt-box|\.lt)(?:[.#:[][^\s>,]*)?(?:\s*>\s*\.box)?\s*$/;
  const bad = [];
  for (const f of readdirSync(PUB).filter((x) => x.endsWith('.css'))) {
    for (const r of rules(read(f))) {
      for (const sel of r.head.split(',')) {
        const target = sel.trim().split(/\s+|>|~|\+/).filter(Boolean).pop() || '';
        for (const { property, value } of declarations(r.body)) {
          const name = property.trim().toLowerCase();
          if (moved.test(target) && /^(?:order|grid-row|grid-row-start|grid-row-end|grid-area)$/.test(name)) bad.push(`${f}: ${sel.trim()} { ${name}: ${value} }`);
          if (parent.test(sel.trim()) && /^(?:flex-direction|flex-flow)$/.test(name) && /reverse/.test(value)) bad.push(`${f}: ${sel.trim()} { ${name}: ${value} }`);
        }
      }
    }
  }
  assert.deepEqual(bad, []);
});
