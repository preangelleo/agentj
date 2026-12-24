// P207 §1 · tap the Weekly / 5H numbers → the standard centred dark dialog (the P150 gdlg / P207 --dlg-* card), not a toast.
// The owner (2026-10-13): 「点了会给个小弹窗……没有用我们标准的那种中间的黑色的那种弹窗……要改回到中间黑色那个弹窗，统一一下」.
// relay.js hands over what it already knows (the quota windows, context %, the age of the numbers); nothing is fetched.
// Esc / a tap outside / 「知道了」 close it (js/layers.js).
// P303 (owner 2026-10-15): as wide as the input-message card, as tall as its content; a 「重置周期」 bar (day N of 7, how long
// until the reset, when), a line under each quota (pace, projection), the used part of a bar Peek-a-Blue when it runs ahead
// of the even pace, Mellow Marrow at ≥ 80 %, Peachy Feeling at ≥ 90 % (js/quotapace.js decides).
import { resetCreditText } from './reset-credits.js';
import { registerLayer } from './layers.js';
import { t, lang, onLang } from './t.js';
import { el, mk } from './ui.js';
import { cycle, tier, allowedPct, projection, span } from './quotapace.js';

let last = null;          // the last data shown (repainted on a language change)
let opener = null;

function row(label, pct, text, glow, sub) {
  const li = mk('li');
  const k = mk('span'); k.textContent = label;
  li.append(k);
  if (typeof pct === 'number' && Number.isFinite(pct)) {
    const bar = mk('span', 'ub'), i = mk('i');
    i.style.width = Math.max(0, Math.min(100, pct)) + '%';
    bar.append(i);
    if (glow) li.dataset.glow = glow;
    const v = mk('b'); v.textContent = Math.round(pct) + '%';
    li.append(bar, v);
  } else {
    li.className = 'txt';
    const v = mk('b'); v.textContent = text || '—'; v.style.textAlign = 'left';
    li.append(v);
  }
  if (sub && sub.length) { const s = mk('small', 'usub', undefined, 'aj-status'); s.textContent = sub.join(' · '); li.append(s); }
  return li;
}

/** 「还有 4 天 2 小时」 / 「2 小时 13 分」 */
export function spanText(sec) {
  const x = span(sec);
  return x.d ? t('p303.spanD', { d: x.d, h: x.h }) : x.h ? t('p303.spanH', { h: x.h, m: x.m }) : t('p303.spanM', { m: x.m });
}
/** How old the numbers are, in the units people use: 「2 天 19 小时前的数据」, never a count of seconds. */
export const ageText = (sec) => Number.isFinite(sec) ? t('r.usage.age', { when: sec < 60 ? t('busy.dur.s') : spanText(sec) }) : '';   // no number, no age
/** 10月18日 周六 09:00 / Sat, Oct 18, 09:00 — the owner's own clock */
function when(reset) {
  try {
    return new Date(reset * 1000).toLocaleString(lang() === 'en' ? 'en-US' : 'zh-CN',
      { month: 'short', day: 'numeric', weekday: 'short', hour: '2-digit', minute: '2-digit', hour12: false });
  } catch (_) { return ''; }
}

const hhmm = (at) => { const d = new Date(at * 1000); return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0'); };

/** 12-19 14:05 */
function dayTime(sec) {
  const at = Number.isFinite(sec) && sec > 0 ? new Date(sec * 1000) : null;
  return at ? String(at.getMonth() + 1).padStart(2, '0') + '-' + String(at.getDate()).padStart(2, '0') + ' ' + hhmm(sec) : '—';
}
/** vr-1224: the main chat and new tasks use different accounts (or the main chat's is not known, and the number is `account`'s). */
export function usingNote(w) {
  return w.tasks ? t(w.session ? 'quota.mainOn' : 'quota.mainUnknown', { a: w.session || w.account, b: w.tasks }) : '';
}
/** An old reading of the account in use: whose it is, when it was read, and the account this conversation still runs on. */
export function accountNote(w) {
  const v = { a: w.account, t: dayTime(w.at), s: w.session };
  if (w.tasks || typeof w.session !== 'string') return t('quota.staleAcct', v);
  return t(w.session ? 'quota.staleSession' : 'quota.staleSessionOther', v);
}

/** One quota window → its row + (weekly with a known reset) the 「重置周期」 row right under it. */
export function quotaRows(w, now = Date.now()) {
  // vr-1224: its week is over — the last number read, said as such, with no bar of its own
  if (w.passed && !w.expired) return [row(w.label, null, t('quota.passedWait'), '', [...(w.tasks ? [usingNote(w)] : []), t('quota.lastRead', { p: Math.round(w.pct), t: dayTime(w.at) })])];
  const c = w.stale || w.expired ? null : cycle(w.window, w.reset, now, w.at);
  const glow = tier(w.pct, c, { pace: w.window === 'weekly' });
  const sub = [];
  if (glow === 'empty') sub.push(t('p303.empty'));
  else if (glow === 'tight') sub.push(t('p303.tight'));
  else if (glow === 'fast') sub.push(t('p303.fastD', { a: Math.round(allowedPct(c)) }));
  const pr = projection(w.pct, c);
  // a weekly quota still within the even pace never reads 「会用完」 (early in a day a straight line overshoots; the rule wins)
  if (pr && pr.emptyIn != null) { if (glow || w.window !== 'weekly') sub.push(t('p303.emptyIn', { when: spanText(pr.emptyIn) })); }
  else if (pr) sub.push(t('p303.atReset', { p: pr.atReset }));
  if (c && w.window === '5h') sub.push(t('p303.resetIn', { when: spanText(c.left) }));
  // P433 (#196): when this reading was measured, and 「读数可能过期」 when a confirmed limit contradicted it
  if (w.expired) sub.unshift(t('p565b.expiredWhy'));   // P565 追加 B: the status line stopped; never 「AI 已确认额度用完」
  else if (w.stale && w.account) sub.unshift(accountNote(w));
  else if (w.stale) sub.unshift(t('p433.staleWhy'));
  else if (Number.isFinite(w.at) && w.at > 0) sub.push(t('p433.updated', { t: hhmm(w.at) }));
  if (w.tasks) sub.unshift(usingNote(w));
  const out = [row(w.label, w.pct, null, glow, sub)];
  if (c && w.window === 'weekly') {
    const at = when(w.reset);
    out.push(row(t('p303.cycle'), c.frac * 100, null, '',
      [t('p303.cycleDay', { n: c.step, of: c.steps }), t('p303.resetIn', { when: spanText(c.left) }), ...(at ? [at] : [])]));
    out[1].classList.add('cyc');
  }
  return out;
}

function paint() {
  const d = last;
  if (!d) return;
  const list = el('usageList');
  const rows = d.windows.flatMap((w) => quotaRows(w));
  if (d.reset_credits) rows.push(row(t('p563.label'), null, resetCreditText(d.reset_credits)));
  if (typeof d.ctx === 'number') rows.push(row(t('p207set.usage.ctx'), d.ctx, null, tier(d.ctx, null, { pace: false })));
  else if (d.ctxText) rows.push(row(t('p207set.usage.ctx'), null, d.ctxText));
  if (d.heartbeat) {
    const h = d.heartbeat;
    const measured = h.available === true && [h.input_tokens, h.output_tokens, h.total_tokens, h.turns].every(n => Number.isSafeInteger(n) && n >= 0);
    rows.push(row(t('p589.usage'), null, measured ? t('p589.tokens', {n: h.total_tokens.toLocaleString()}) : '—', '',
      [measured ? t('p589.detail', {i: h.input_tokens.toLocaleString(), o: h.output_tokens.toLocaleString(), n: Number.isSafeInteger(h.measured_turns) ? h.measured_turns : h.turns}) : t('p589.unavailable'), ...(measured && h.complete === false ? [t('p589.partial', {m: Number.isSafeInteger(h.measured_turns) ? h.measured_turns : '—', n: h.turns})] : []), t('p589.scope')]));
  }
  list.replaceChildren(...rows);
  el('usageNone').hidden = !!d.source;
  list.hidden = !d.source && !d.heartbeat && !d.reset_credits;
  el('usageAge').textContent = d.source && d.age != null ? ageText(d.age) : '';
}

// P303: the card takes the input-message card's width (the source card when it is up, else the deck less its 2 × 12 px)
function fitWidth() {
  const sq = el('usageDlg').querySelector('.sq'), om = el('om'), deck = el('deck');
  let w = om && !om.hidden ? om.getBoundingClientRect().width : 0;
  if (!w && deck) {
    const cs = getComputedStyle(deck);
    w = deck.clientWidth - parseFloat(cs.paddingLeft || 0) - parseFloat(cs.paddingRight || 0) - 24;
  }
  if (w > 200) sq.style.setProperty('--usage-w', Math.round(w) + 'px');
  else sq.style.removeProperty('--usage-w');
}

/** relay.js: {source, windows: [{window, reset, label, pct, at?, stale?}], ctx: number|null, ctxText: string|null, age: number|null} */
export function openUsage(data, from) {
  last = data;
  opener = from || document.activeElement;
  paint();
  fitWidth();
  el('usageDlg').hidden = false;
  el('usageClose').focus({ preventScroll: true });
}
export function closeUsage() {
  const d = el('usageDlg');
  if (!d || d.hidden) return;
  d.hidden = true;
  if (opener && opener.isConnected && typeof opener.focus === 'function') opener.focus({ preventScroll: true });
}
export const usageOpen = () => !!el('usageDlg') && !el('usageDlg').hidden;

export function initUsage() {
  const d = el('usageDlg');
  if (!d || d.dataset.wired) return;
  d.dataset.wired = '1';
  d.addEventListener('click', (e) => { if (e.target === d) closeUsage(); });
  el('usageClose').addEventListener('click', closeUsage);
  registerLayer({ element: () => d, open: usageOpen, close: closeUsage, fallback: () => el('mWeek'), rank: 5 });
  onLang(() => { if (usageOpen()) paint(); });
}
