// The 「no text selection」 rule of controls.css, read back; and the same rule written as one copy per owner, as it was before.
export const ROOTS = ':is(button,[role="button"],a.aj-action,[role="toolbar"],.top,.rmtop,.omtools,.tools,[data-no-select])';
export function selectionRule(css) {
  const at = css.indexOf(ROOTS + ':where('), rule = css.slice(at, css.indexOf('}', at) + 1);
  if (at < 0) throw new Error('controls.css has no selection rule');
  const [self, inside] = rule.slice(0, rule.indexOf('{')).split(/,\s*(?=:is\(button)/).map((s) => s.trim());
  const owners = [...self.matchAll(/\[data-aj-owner="([^"]+)"\]/g)].map((m) => m[1]);
  if (inside !== self + ' *') throw new Error('the rule must cover the root and everything in it, for the same owners');
  return { rule, owners };
}
export function expandOwners(css) {
  const { rule, owners } = selectionRule(css);
  return css.replace(rule, () => owners.map((o) => { const s = `${ROOTS}:where([data-aj-owner="${o}"])`, v = (p, d) => `${p}:var(--${o}-native-selection-${p},${d})`;
    return `${s},${s} *{${v('user-select', 'none')};${v('-webkit-user-select', 'none')};${v('-webkit-touch-callout', 'none')};${v('-webkit-tap-highlight-color', 'transparent')}}`; }).join('\n'));
}
