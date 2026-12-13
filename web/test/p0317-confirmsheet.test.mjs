// 0317 confirmSheet buttons (chairman 12-13: 「按钮是不是应该放到 codeblock 下面，解释性文字上面，否则还要往下翻页才能点击确认或者
// 扫码」; Jarvis ruling 4: a confirmSheet with a code / details block and a long explanation takes the same order, a plain short
// confirmation stays). Static half (web-unit): the shared sheet's default order, the one switch that moves its words under the
// buttons, the two callers that carry a block (the FA mail sheet's 详情, the owned-SSH review rows), and no CSS that flips the
// order back visually. The rendered half (390 × 844 first screen, zh / en, light / dark) is test/p0317-confirmsheet.mjs.
// AJ_P0317_PUBLIC=<another public/> runs the same assertions on that tree (the baseline red run / the negative control).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { rules, declarations } from '../tools/css-syntax.mjs';

const PUB = process.env.AJ_P0317_PUBLIC || fileURLToPath(new URL('../public/', import.meta.url));
const read = (f) => readFileSync(join(PUB, f), 'utf8');
const chain = (s, list, what) => {
  for (let k = 1; k < list.length; k++) {
    const i = s.indexOf(list[k - 1]), j = s.indexOf(list[k]);
    assert.ok(i >= 0 && j >= 0, `${what}: ${list[k - 1]} / ${list[k]} present`);
    assert.ok(i < j, `${what}: ${list[k - 1]} comes before ${list[k]}`);
  }
};

test('the shared sheet: a plain confirmation keeps title → words → (folded 详情) → buttons → passkey line', () => {
  const html = read('index.html');
  const box = html.slice(html.indexOf('<div id="confirm" class="ajmodal ajconfirm"'), html.indexOf('<div class="pkassist" id="confirm-pk"') + 60);
  chain(box, ['id="confirm-title"', 'id="confirm-text"', 'id="confirm-details"', 'class="ajrow confirm-row"', 'id="confirm-pk"'], 'confirm markup');
});

test('a sheet with a details block: details → buttons → passkey line → words; the next plain one puts the words back', () => {
  const src = read('js/ui.js');
  assert.match(src, /export const confirmTextLast = \(on = true\) => \{ const x = el\('confirm-text'\); if \(on\) el\('confirm-pk'\)\.after\(x\); else el\('confirm-details'\)\.before\(x\); \};/);
  const open = src.slice(src.indexOf('export function confirmSheet('), src.indexOf('export function noticeSheet('));
  assert.match(open, /raw\.hidden = !details; confirmTextLast\(!!details\);/, 'every confirmSheet call places the words by its own details');
  assert.ok(open.indexOf('confirmTextLast(!!details)') < open.indexOf("box.hidden = false"), 'placed before the sheet is shown');
});

test('the callers that carry a block: the FA mail sheet passes its 详情, the owned-SSH review moves the words under the buttons', () => {
  // controls.js: the host's policy_ready summary + details (Request SHA-256 JSON) → the 6th argument
  assert.match(read('js/controls.js'), /confirmSheet\(t\('p336\.faTitle'\), prepared\.summary, t\('p336\.faYes'\), false, undefined, prepared\.details \|\| ''\)/);
  const oh = read('js/owner-hosts.js');
  assert.match(oh, /^import \{ confirmTextLast \} from '\.\/ui\.js';$/m);
  assert.match(oh, /\{\$\('confirm-text'\)\.append\(node\('pre',reviewRows\(target\.rows\),'owner-hosts__review'\)\);confirmTextLast\(\);\}/);
});

test('any code that adds a block to the sheet words also moves them under the buttons', () => {
  const bad = [];
  for (const f of readdirSync(join(PUB, 'js')).filter((x) => /^[a-z0-9-]+\.js$/.test(x))) {
    const src = read('js/' + f);
    for (const m of src.matchAll(/(?:getElementById\('confirm-text'\)|\$\('confirm-text'\)|el\('confirm-text'\))\.(?:append|prepend|appendChild|insertAdjacentElement)\(/g)) {
      const stmt = src.slice(m.index, src.indexOf('\n', m.index));
      if (!stmt.includes('confirmTextLast(')) bad.push(`${f}: ${stmt.slice(0, 120)}`);
    }
  }
  assert.deepEqual(bad, []);
});

test('no CSS rule flips the sheet back visually (order / *-reverse / grid placement on its parts or its box)', () => {
  const part = /#confirm-(?:title|text|details|raw|pk|yes|no)\b|\.confirm-row\b|\.owner-hosts__review\b/;
  const parent = /(?:#confirm|\.ajconfirm)(?:[.#:[][^\s>,]*)?(?:\s*>\s*(?:\.box|:is\([^)]*\)))?\s*$/;
  const bad = [];
  for (const f of readdirSync(PUB).filter((x) => x.endsWith('.css'))) {
    for (const r of rules(read(f))) {
      for (const sel of r.head.split(',')) {
        const target = sel.trim().split(/\s+|>|~|\+/).filter(Boolean).pop() || '';
        for (const { property, value } of declarations(r.body)) {
          const name = property.trim().toLowerCase();
          if (part.test(target) && /^(?:order|grid-row|grid-row-start|grid-row-end|grid-area)$/.test(name)) bad.push(`${f}: ${sel.trim()} { ${name}: ${value} }`);
          if ((parent.test(sel.trim()) || part.test(target)) && /^(?:flex-direction|flex-flow)$/.test(name) && /reverse/.test(value)) bad.push(`${f}: ${sel.trim()} { ${name}: ${value} }`);
        }
      }
    }
  }
  assert.deepEqual(bad, []);
});
