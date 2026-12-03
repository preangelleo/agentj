// 0389 + 0390 (Jarvis 2026-12-03 ruling): resting CSS rules, grouped by what a tap does.
//   ACTION — a tap performs something: solid, painted with the shared button tokens, never a dashed edge.
//   CHOICE — a tap picks one of several values or ticks: transparent, dashed, no button tokens.
// So a later 「全局同类」 sweep cannot repaint one group like the other unnoticed. Browser checks: p0389-mail-rows.mjs (the
// real 「转发到邮箱」 dialog), p0389-non-button-specimens.mjs (every other family + the real checklist card, colour dialog
// and approval strip). Spec: agentjarvis/brand/CONTROLS.md 「action-vs-choice」.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { ACTION_FILL, ACTION_INK, ACTION_RULES, BUTTON_TOKENS, CHOICE_RULES, CHOSEN_RULES } from './non-button-controls.mjs';

const css = name => readFileSync(new URL(`../public/${name}`, import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
const esc = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const rules = (text, sel) => [...text.matchAll(new RegExp(`(?:^|[}\\n])\\s*${esc(sel)}\\s*\\{([^}]*)\\}`, 'g'))].map(m => m[1]);
const decl = (body, prop) => [...body.matchAll(new RegExp(`(?:^|[;{\\s])${prop}\\s*:([^;]*)`, 'g'))].map(m => m[1].trim());

test('action and choice groups do not share a selector', () => {
  const choices = new Set(CHOICE_RULES.map(([, sel]) => sel));
  for (const [, sel] of ACTION_RULES) assert.ok(!choices.has(sel), `${sel} is registered as both an action and a choice`);
});

for (const [file, sel] of ACTION_RULES) {
  test(`ACTION ${file} ${sel}: solid, filled and inked with the button tokens, no dashed edge`, () => {
    const found = rules(css(file), sel);
    assert.ok(found.length, `${sel} rule present in ${file}`);
    const first = found[0];
    const fills = [...decl(first, 'background'), ...decl(first, 'background-color')];
    assert.equal(fills.length, 1, `${sel} declares its fill once`);
    assert.match(fills[0], ACTION_FILL, `${sel} fill ${fills[0]} comes from an action-button token`);
    const inks = decl(first, 'color');
    assert.equal(inks.length, 1, `${sel} declares its ink once`);
    assert.match(inks[0], ACTION_INK, `${sel} ink ${inks[0]} comes from an action-button token`);
    for (const body of found) for (const b of [...decl(body, 'border'), ...decl(body, 'border-style')]) {
      assert.doesNotMatch(b, /dashed/, `${sel} never rests with a dashed (choice) edge`);
    }
    for (const h of decl(first, 'min-height')) if (/^\d+px$/.test(h)) assert.ok(parseInt(h, 10) >= 44, `${sel} min-height ${h} ≥ 44px`);
  });
}

for (const [file, sel] of CHOICE_RULES) {
  test(`CHOICE ${file} ${sel}: transparent, dashed, no button tokens`, () => {
    const found = rules(css(file), sel);
    assert.ok(found.length, `${sel} rule present in ${file}`);
    const first = found[0];
    for (const body of found) {
      assert.doesNotMatch(body, BUTTON_TOKENS, `${sel} must not paint with an action-button token`);
      for (const bg of [...decl(body, 'background'), ...decl(body, 'background-color')]) {
        assert.match(bg, /^(none|transparent|var\(--aj-[\w-]+,\s*transparent\))$/, `${sel} background ${bg}`);
      }
    }
    const border = decl(first, 'border').join(' ');
    if (border) assert.match(border, /dashed/, `${sel} rests with a dashed edge`);
  });
}

for (const [file, sel] of CHOSEN_RULES) {
  test(`CHOSEN ${file} ${sel}: solid edge, no fill (0394)`, () => {
    const found = rules(css(file), sel);
    assert.ok(found.length, `${sel} rule present in ${file}`);
    for (const body of found) {
      assert.doesNotMatch(body, /background/, `${sel} chosen state declares no fill`);
      assert.doesNotMatch(body, BUTTON_TOKENS, `${sel} chosen state must not paint with an action-button token`);
    }
    assert.match(found.join(';'), /border-style:\s*solid/, `${sel} chosen edge turns solid`);
  });
}

test('the 「转发到邮箱」 picker no longer fills the chosen sort chip', () => {
  const chosen = rules(css('app.css'), '.ct-sorts button[aria-selected="true"]').join(';');
  assert.doesNotMatch(chosen, /background/);
});

test('the palette library binds its action buttons to its own panel (the colour dialog sits outside .jc-body)', () => {
  // Outside a card body --menu-button-bg is unset, so a .jc-chip there painted no fill at all — 「载入」「删除」「刷新配色库」
  // read as plain text (0.30.90 review shot 41). The palette panel names its own pair.
  const body = rules(css('cards.css'), '.jp-palette').join(';');
  assert.match(body, /--menu-button-bg:\s*var\(--menu-panel-button-bg\)/);
  assert.match(body, /--menu-button-fg:\s*var\(--menu-panel-button-fg\)/);
});
