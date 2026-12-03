// 0389 (chairman 2026-12-03) + 0390 (Jarvis 2026-12-03 ruling): a tap that PERFORMS AN ACTION is a button — solid
// Lotion / Noir from the shared button tokens, never plain text, never outline-only. Only CHOICE controls (pick one of
// several values or tick: option / tick / contact rows, sort and filter chips, tabs, levels, form options) are transparent
// with a dashed edge; a chosen one turns its edge solid (or keeps its signed accent fill) but never takes the Lotion / Noir
// action pair. Exception: the composer icon row (#tools) stays transparent + dashed (composer-icons-frozen).
// Shared by the browser gates (p0389-mail-rows.mjs, p0389-non-button-specimens.mjs) and the CSS gate
// (non-button-controls.test.mjs). The spec is agentjarvis/brand/CONTROLS.md 「action-vs-choice」.
import assert from 'node:assert/strict';
import { evaluate } from './browser.mjs';

// Rendered in the 「转发到邮箱」 dialog (both pages) — checked in a real page.
export const MAIL_NON_BUTTONS = ['.ct-mode', '.ct-person', '.ct-sorts button', '.ct-add'];
export const MAIL_ACTIONS = ['#ctFwd-cancel', '#ctFwd-send'];

// CHOICE families (979878cc6c, 12-01 「Fill remote outline buttons」, had swept them into a solid fill; 0389 restored them).
// selector → the CSS file that owns its resting rule. A new choice family belongs here, not in ACTION_RULES.
export const CHOICE_RULES = [
  ['app.css', '.ct-mode,.ct-person'],
  ['app.css', '.ct-sorts button'],
  ['app.css', '.ct-add'],
  ['app.css', '.lt .lt-opt,.lt .lt-filter .lt-opt'],
  ['app.css', '.mpvtab'],
  ['menu.css', '#settings button.setval.setwide'],
  ['menu.css', ':is(#models-view,.relay-keys-mount) .kbtn--add'],
  ['menu.css', '#settings .rsassist__chip'],
  ['cards.css', '.jc-filter-chip,.jc-crumb'],
  ['cards.css', '.jc-english-dialog .jc-english-choice'],
  ['five-pages.css', '.fp-tab'],
  ['five-pages.css', '.fp-card .fp-tab'],
  ['five-pages.css', '.busy-tabs button'],
  ['forms.css', '.fopt'],
  ['forms.css', '.fstars.ten .fstar'],
  ['forms.css', '.fadd'],
];
export const NON_BUTTON_RULES = CHOICE_RULES;   // the 0389 name, kept for older imports
// ACTION families that 0389 had painted like choices (shots 10 / 14 / 41 / 84 of the 0.30.90 review) — 0390 makes them
// solid again. selector → owning CSS file; the resting rule must fill and ink with the shared button tokens.
//   .jc-chip: the checklist row's 「改天」 and row 「更多」, 「选择」, the Files card's @ / download, the palette's
//   保存配色 / 刷新配色库 / 载入 / 删除 (choices in that family override it: CHOICE_RULES .jc-filter-chip,.jc-crumb and
//   .jc-english-choice). .elev-grant-revoke: 「收回授权」 on the approval strip, the same pill as #grant-off.
export const ACTION_RULES = [
  ['cards.css', '.jc-chip'],
  ['app.css', '.elev-grant .elev-grant-revoke'],
  ['app.css', '.grant-off'],
  // 0394 (0389 popup-text-buttons + 0391 #2 / #4): the last plain-text / accent-filled popup actions, named one by one —
  // the colour dialog's 「恢复默认」「取消」「保存」, the calendar editor's 「编辑文字」「取消」「保存」, and 「返回修改」
  // 「暂时不配置了」「显示转移码」「撤销」 on the goal / WeChat / seat-transfer dialogs.
  ['cards.css', '.jc-color-dialog .jc-dialog-actions .jc-plain'],
  ['cards.css', '.jc-color-dialog .jc-dialog-actions .fp-action'],
  ['cards.css', '.jc-cal-dialog .fp-action'],
  ['app.css', '#lt .lt-back,#wechat-panel #wc-later,#sxf #sxf-eye,#sxf #sxf-undo'],
];
// 0394 (0391 #6): choice families whose CHOSEN state is the plain choice look — still transparent, the edge turns solid and
// the label bold — with no accent fill (the To-do / Files filter chips and the five-page tabs used to fill with the card
// accent / Banana). selector → the CSS rules of its chosen state, none of which may declare a background.
export const CHOSEN_OUTLINE = ['.jc-filter-chip', '.fp-tab'];
export const CHOSEN_RULES = [
  ['cards.css', '.jc-filter-chip[aria-pressed="true"]'],
  ['five-pages.css', '.fp-tab[aria-pressed=true]'],
  ['five-pages.css', '.fp-card .fp-tab[aria-pressed=true]'],
];
// Tokens that paint a solid action button; a choice rule must not use them for its fill or ink.
export const BUTTON_TOKENS = /--(?:dialog|menu|menu-panel|menu-canvas|page|form|file)-button-(?:bg|fg)|--form-action-(?:bg|fg)|--file-action-(?:bg|fg)/;
// An action's fill / ink must come from one of these (the button tokens above, or the strong-button pair).
export const ACTION_FILL = /^var\(--(?:(?:dialog|menu|menu-panel|menu-canvas|page|form|file)-button-bg|form-action-bg|file-action-bg|btn-strong-bg)\b/;
export const ACTION_INK = /^var\(--(?:(?:dialog|menu|menu-panel|menu-canvas|page|form|file)-button-fg|form-action-fg|file-action-fg|btn-strong-ink)\b/;

const selected = '[aria-checked="true"],[aria-selected="true"],[aria-pressed="true"],.on,[open]';

function measure(root, selectors, actions, selectedSel) {
  const host = document.querySelector(root);
  const visible = n => n.getBoundingClientRect().width > 0 && n.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true });
  const paint = n => {
    const s = getComputedStyle(n);
    return { name: n.id || n.className || n.tagName, text: n.textContent.trim().slice(0, 24), chosen: n.matches(selectedSel),
      fill: s.backgroundColor, image: s.backgroundImage, ink: s.color, weight: +s.fontWeight,
      borders: ['top', 'right', 'bottom', 'left'].map(side => [s[`border-${side}-style`], parseFloat(s[`border-${side}-width`])]) };
  };
  const probe = document.createElement('i');
  document.body.append(probe);
  const pair = ['--c-lotion', '--c-noir'].map(v => { probe.style.backgroundColor = `var(${v})`; return getComputedStyle(probe).backgroundColor; });
  probe.remove();
  return {
    pair,
    controls: selectors.flatMap(sel => [...host.querySelectorAll(sel)].filter(visible).map(n => ({ sel, ...paint(n) }))),
    actions: actions.map(sel => host.querySelector(sel)).filter(n => n && visible(n)).map(paint),
  };
}

const opaque = c => !/^rgba\(.*,\s*0\)$/.test(c) && c !== 'transparent';

export async function assertNonButtonControls(page, root, label, { selectors = MAIL_NON_BUTTONS, actions = MAIL_ACTIONS, min = 1, outlined = CHOSEN_OUTLINE } = {}) {
  const m = await evaluate(page, `(${measure})(${JSON.stringify(root)},${JSON.stringify(selectors)},${JSON.stringify(actions)},${JSON.stringify(selected)})`);
  assert.ok(m.controls.length >= min, `${label}: expected at least ${min} non-button control(s), saw ${m.controls.length}`);
  for (const c of m.controls) {
    const name = `${label} ${c.sel} 「${c.text}」`;
    assert.equal(c.image, 'none', `${name} has no background image`);
    if (!c.chosen) for (const [, width] of c.borders) assert.ok(width > 0, `${name} keeps a visible edge`);
    if (!c.chosen) {
      assert.equal(c.fill, 'rgba(0, 0, 0, 0)', `${name} has a transparent fill (not a button)`);
      for (const [style] of c.borders) assert.equal(style, 'dashed', `${name} rests with a dashed edge`);
    } else {
      // a chosen chip may keep its signed accent (Banana / Shield / Peachy), never the Lotion / Noir action pair
      assert.ok(!m.pair.includes(c.fill), `${name} chosen state is not painted like an action button (${c.fill})`);
      for (const [style] of c.borders) assert.match(style, /^(dashed|solid|none)$/, `${name} chosen edge`);
      if (outlined.includes(c.sel)) {   // 0394: chosen = transparent + solid edge + bold, never an accent fill
        assert.equal(c.fill, 'rgba(0, 0, 0, 0)', `${name} chosen state keeps a transparent fill (${c.fill})`);
        for (const [style, width] of c.borders) assert.ok(style === 'solid' && width > 0, `${name} chosen edge is a solid line (${style} ${width}px)`);
        assert.ok(c.weight >= 600, `${name} chosen label is bold (${c.weight})`);
      }
    }
  }
  for (const a of m.actions) assert.ok(opaque(a.fill), `${label} action ${a.name} stays solid (${a.fill})`);
  return m;
}

// 0390: every visible action under `root` is a real button — an opaque Lotion / Noir fill with the other one as ink
// (≥ 4.5:1), a fill that differs from the surface it sits on (so it never reads as plain text), no dashed edge, ≥ 44 px tall.
function measureActions(root, selectors) {
  const host = document.querySelector(root);
  const visible = n => n.getBoundingClientRect().width > 0 && n.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true });
  const probe = document.createElement('i');
  document.body.append(probe);
  const [lotion, noir, sooty] = ['--c-lotion', '--c-noir', '--c-sooty'].map(v => { probe.style.backgroundColor = `var(${v})`; return getComputedStyle(probe).backgroundColor; });
  const pair = [lotion, noir];
  probe.remove();
  const rgba = c => { const m = c.match(/[\d.]+/g).map(Number); return { r: m[0], g: m[1], b: m[2], a: m.length > 3 ? m[3] : 1 }; };
  const lum = ({ r, g, b }) => { const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
  const ratio = (x, y) => { const [a, b] = [lum(rgba(x)), lum(rgba(y))].sort((p, q) => q - p); return (a + 0.05) / (b + 0.05); };
  const surface = n => { for (let e = n.parentElement; e; e = e.parentElement) { const c = getComputedStyle(e).backgroundColor; if (rgba(c).a >= 0.99) return c; } return 'rgb(255, 255, 255)'; };
  if (!host) return { pair, sooty, missing: true, actions: [] };
  return {
    pair, sooty,
    actions: selectors.flatMap(sel => [...host.querySelectorAll(sel)].filter(visible).map(n => {
      const s = getComputedStyle(n), r = n.getBoundingClientRect(), under = surface(n);
      return { sel, text: (n.textContent.trim() || n.getAttribute('aria-label') || '').slice(0, 24), fill: s.backgroundColor, ink: s.color, under,
        image: s.backgroundImage, alpha: rgba(s.backgroundColor).a, contrast: +ratio(s.backgroundColor, s.color).toFixed(2),
        apart: +ratio(s.backgroundColor, under).toFixed(2), h: Math.round(r.height),
        borders: ['top', 'right', 'bottom', 'left'].map(side => s[`border-${side}-style`]) };
    })),
  };
}

// `sooty: true` also accepts Sooty as the dark half — only for the older strong-button pair (#grant-off: --btn-strong-*).
export async function assertActionButtons(page, root, label, selectors, { min = 1, sooty = false } = {}) {
  const m = await evaluate(page, `(${measureActions})(${JSON.stringify(root)},${JSON.stringify(selectors)})`);
  if (sooty) m.pair.push(m.sooty);
  assert.ok(!m.missing, `${label}: ${root} is on the page`);
  assert.ok(m.actions.length >= min, `${label}: expected at least ${min} action button(s), saw ${m.actions.length}`);
  for (const a of m.actions) {
    const name = `${label} ${a.sel} 「${a.text}」`;
    assert.equal(a.image, 'none', `${name} has no background image`);
    assert.ok(a.alpha >= 0.99, `${name} is a solid button, not plain text (fill ${a.fill})`);
    assert.ok(m.pair.includes(a.fill), `${name} fill is Lotion or Noir (${a.fill})`);
    assert.ok(m.pair.includes(a.ink) && a.ink !== a.fill && (a.fill === m.pair[0]) !== (a.ink === m.pair[0]), `${name} ink is the other one of Lotion / Noir (${a.ink})`);
    assert.ok(a.contrast >= 4.5, `${name} text contrast ${a.contrast} ≥ 4.5`);
    assert.ok(a.fill !== a.under && a.apart >= 1.2, `${name} stands apart from the surface under it (${a.fill} on ${a.under}, ${a.apart}:1)`);
    for (const style of a.borders) assert.notEqual(style, 'dashed', `${name} has no dashed (choice) edge`);
    assert.ok(a.h >= 44, `${name} is ${a.h}px tall (≥ 44)`);
  }
  return m;
}
