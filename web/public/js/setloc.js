// 0389 (chairman 12-02): 「设置里内容太多……涉及到要到设置里做什么事情的时候，最好能直接定位过去」 /
// 「每一个开关每一个交互……直接把那个 component 在对话页面这里通过弹窗给用户」.
// One locator → one place in Settings (setloc-registry.js, generated from index.html; tools/settings-locators.mjs --check
// keeps them from drifting). go(loc) shows that very control over the chat (inline: Settings itself, in its popup form,
// filtered to the one row — the same element, handlers and data as the full page) when it is a row / switch / field / button,
// and opens Settings at it (scrolled, highlighted) when it is a page, section or a way into a sub-page.
// The Agent's `[label](settings:<loc>)` and the page's own 「去设置」 notices both end here. Unknown locator → plain Settings.
import { LOCATORS, RETIRED } from './setloc-registry.js';

export const LOC_SCHEME = /^settings:([A-Za-z0-9][A-Za-z0-9._=/-]{0,119})$/;
const NOT_INLINE = new Set(['page', 'section', 'nav']);

/** A locator (or a retired one) → {loc, sel, page, kind}, else null. */
export function resolve(loc) {
  let l = String(loc ?? '').trim();
  for (let i = 0; i < 4 && Object.hasOwn(RETIRED, l); i++) l = RETIRED[l];
  return Object.hasOwn(LOCATORS, l) ? { loc: l, ...LOCATORS[l] } : null;
}
/** Shown in place over the chat (item 3) or opened in Settings (item 2). */
export const inlineable = (entry) => !!entry && !NOT_INLINE.has(entry.kind);
export const all = () => Object.keys(LOCATORS);

/** The Agent's links: md.js marks `[label](settings:loc)` as <span class="rset" data-loc>; each becomes an internal link
 *  (the same quiet action as the /command links) that calls go(loc). An unknown locator keeps its label as words. */
export function linkSettings(box, go, t) {
  if (!box) return 0;
  let n = 0;
  for (const sp of [...box.querySelectorAll('span.rset[data-loc]')]) {
    const label = sp.textContent.trim() || t('loc.open');
    const entry = resolve(sp.dataset.loc);
    const quoted = sp.parentElement?.closest('pre, a, button, blockquote');   // the reply box #words is itself a <blockquote>
    if (!entry || (quoted && quoted !== box && box.contains(quoted))) { sp.replaceWith(document.createTextNode(label)); continue; }
    const b = document.createElement('button');
    b.type = 'button';
    b.setAttribute('data-aj-owner', 'aj-action'); b.setAttribute('data-aj-action-context', 'dialog');
    b.className = 'aj-action aj-action--quiet slash-command-link';
    b.dataset.loc = entry.loc;
    b.textContent = label;
    b.title = t(inlineable(entry) ? 'loc.inlineTip' : 'loc.openTip');
    b.addEventListener('click', (e) => { e.preventDefault(); e.stopPropagation(); go(entry.loc); });
    sp.replaceWith(b); n++;
  }
  return n;
}
