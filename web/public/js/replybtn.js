// P368 (backlog #78, Leo 10-17: 「在你的 response 里边可以放 button……点击就直接发给你」) · one-tap answers and #tags in a reply.
// The Agent writes `[派](reply:派)` (Markdown link, scheme reply:) — md.js makes it an inert <span class="rlink" data-say>
// showing the label (Telegram / mail / the reader show the same plain word). Here, on the reply card only, the spans of the
// Agent's own words become buttons: one tap sends the words AS THE OWNER through the same signed say as typing them
// (relay.js sayWords), the whole group greys out and says 「已回复：派」 — once per group. Never a button: a link inside a
// quote (blockquote), code, a host system / task / command page (a same-owner device task is the Agent's own turn), a page still being written, or once the owner has
// answered it (typed, or another remote). Words ≤ md.REPLY_MAX, never a /command (md.replyRef).
// P398 (#154, Leo 10-20: 「如果我当时没有点，先发了另外一条消息给你，然后再回过消息来点的时候，就已经不能点了」): a later
// message about something else no longer closes the group. Only an answer closes it — the owner's first message after it
// being one of its words (the old one-tap / typed answer), or any later message quoting this page (「回复 #N」) with one of
// its words. A tap on an older page goes as a reply to it (reply_to = its id), so the Agent knows which question it answers.
// #标签 in a reply → the chat search (P188) with that tag, every page that carries it.
// 0.31.1 (chairman 12-04 23:1x 「官方远程协助页也出按钮」): an official remote assist task's page (the chat page and the
// 「看实时画面」 feed, assist.js) gets the same buttons — same signed say, words only.
// 0.31.1 B3 (security 12-05): a tap sends exactly what the button shows, whole — never a cut label. On an official assist
// page a label over LABEL_MAX, or words over 2 × LABEL_MAX under a different label, stay words (no button); anywhere, words
// md.replyRef would refuse (hidden characters, S1) never become a button. Round 2 (security review): the button shows the
// label with its spaces folded, a label with a hidden character / blank glyph (wide spaces, braille blank …) or over
// REPLY_MAX stays words, and a tap on a button not wholly on screen (inside the viewport and every scrolling box) only
// scrolls it into view — the next tap sends. Round 3: a stray combining mark (不 + U+0353 drew 不 as nothing) is unseen too
// (md.js), and every line of the button's text must hit-test to the button itself — a sticky bar or sheet over it counts
// as off screen.
import { t } from './t.js';
import { isAssistSrc } from './assistsrc.js';
import { ownerPage, ownerWords } from './phone-activity.js';
import { RelayMD } from './md.js';

export const GROUP_MAX = 8;                         // primary buttons per reply; normal replies can show secondary controls
export const LABEL_MAX = 40;                        // official assist: a longer label (2× for the words line) stays words
const len = (s) => Array.from(s).length;
const fold = (s) => String(s == null ? '' : s).replace(/\s+/g, ' ').trim();
/** Whether a button can show these words whole: `label` the label as written, `say` what a tap sends, `cut` an official
    assist page (short lines only). The words pass md.replyRef again; the label holds no hidden character / blank glyph
    and, spaces folded (what the button shows), is at most REPLY_MAX. */
export function whole(label, say, cut = false) {
  let ok = false;
  try { ok = typeof say === 'string' && RelayMD.replyRef('reply:' + encodeURIComponent(say), '') === say; } catch (_) { /* lone surrogate */ }
  const raw = String(label == null ? '' : label), shown = fold(raw);
  ok = ok && !!shown && len(shown) <= RelayMD.REPLY_MAX && !RelayMD.unseen(raw) && !/[\u0000-\u0008\u000e-\u001f]/.test(raw);
  return ok && (!cut || (len(shown) <= LABEL_MAX && (shown === say || len(say) <= 2 * LABEL_MAX)));
}
/** The whole button lies inside the viewport and inside every box around it that clips (overflow ≠ visible), and nothing
    covers its words: each line of its text hit-tests to the button at its left, middle and right. */
export function onScreen(b) {
  const r = b.getBoundingClientRect();
  if (!(r.width > 0 && r.height > 0)) return false;
  let top = 0, left = 0, bottom = window.innerHeight, right = window.innerWidth;
  for (let e = b.parentElement; e && e !== document.documentElement; e = e.parentElement) {
    const cs = getComputedStyle(e);
    if (cs.overflowX === 'visible' && cs.overflowY === 'visible') continue;
    const q = e.getBoundingClientRect();
    top = Math.max(top, q.top); left = Math.max(left, q.left); bottom = Math.min(bottom, q.bottom); right = Math.min(right, q.right);
  }
  if (!(r.top >= top - 1 && r.left >= left - 1 && r.bottom <= bottom + 1 && r.right <= right + 1)) return false;
  const g = document.createRange(); g.selectNodeContents(b);
  const lines = [...g.getClientRects()].filter((q) => q.width > 0 && q.height > 0);
  return lines.length > 0 && lines.every((q) => [q.left + 1, (q.left + q.right) / 2, q.right - 1].every((x) => {
    const h = document.elementFromPoint(x, q.top + q.height / 2); return !!h && (h === b || b.contains(h)); }));
}
const NOT_AGENT = ['sys', 'task', 'cmd', 'friend_report'];           // host-written pages: not the Agent's own words
const SKIP = 'blockquote,pre,code,a,button,.mslot,.math,.mermaid-src,details';
const picked = new Map();                           // page id → the words this phone sent (until the next page shows it)
const lost = new Map();                             // the same key → the page of the answer that never arrived
const ctxOf = new WeakMap();                        // root → the latest ctx (a click reads it)

/** The words that answered `p` (null: not answered yet), from the page list: the owner's first page after it when its
    words are one of `says` and it quotes nothing else, or any later owner page quoting `p` with one of `says`. */
function answerOf(p, pages, says, never) {
  const i = pages.indexOf(p);
  if (i < 0) return null;
  let first = true;
  for (const q of pages.slice(i + 1)) {
    const s = q && q.source;
    if (!ownerPage(q)) continue;      // only a page the owner wrote answers the reply before it
    if (never && (q.end === 'failed' || q.end === 'stopped')) { never.push(q.id); first = false; continue; }
    const text = ownerWords(q), qid = s.quote ? s.quote.id : null;
    if (says.includes(text) && (qid === p.id || (first && qid === null))) return text;
    first = false;
  }
  return null;
}
/** This page's group state: {on, said} — on = the buttons can be tapped; said = the words chosen (shown 「已回复：…」).
    waits (§10.2c): the computer lists this page as unanswered, so an answer whose own page failed or was taken back is none. */
export function stateOf(p, pages, says, group = 0, waits = false) {
  if (!p || !Number.isInteger(p.id)) return { on: false, said: null };
  const key = p.id + ':' + group, never = waits ? [] : null;
  const ans = answerOf(p, pages || [], picked.has(key) && !says.includes(picked.get(key)) ? [...says, picked.get(key)] : says, never);
  if (never?.length && lost.get(key) !== never.at(-1)) { lost.set(key, never.at(-1)); picked.delete(key); }     // once per lost answer: the next tap counts
  const mine = picked.get(key);
  if (ans !== null) return { on: false, said: ans };
  if (mine) return { on: false, said: mine };
  return { on: p.end !== 'open', said: null };
}
/** A tap on a page the owner has written after (a later page exists): it goes as a reply to that page. */
export const older = (p, pages) => { const i = (pages || []).indexOf(p); return i >= 0 && i < pages.length - 1; };
// 0.31.1 (Leo 12-04 「为啥他给我的选择不是按钮？」): `task` means the host's scheduled-task notice — except a same-owner device
// task (same_owner.py, via 'same-owner'), whose page is this Agent's own turn answering the owner's other device. A friend
// task (k 'agent') already had buttons; a tap is still the owner's own signed words, so no new authority.
// 0.31.1 (chairman 12-04 23:1x): an official remote assist task — {k:'official_assist'} after snap.js, {k:'task',
// via:'official_assist'} as the host writes it — is the Agent's own turn too. A scheduled task / sys / cmd page stays words.
export const agentWords = (p) => { const s = (p && p.source) || {};
  return !!p && (!NOT_AGENT.includes(s.k) || (s.k === 'task' && s.via === 'same-owner') || isAssistSrc(s)); };
/** An official assist page: only short labels / words become buttons. */
export const clipped = (p) => !!p && isAssistSrc(p.source);

/** Inside a quote / code / link … of the reply itself. The reply's own box is a <blockquote> (#words): only what lies
    between `n` and `root` counts. */
function skipped(n, root) {
  const m = n.parentElement && n.parentElement.closest(SKIP);
  return !!m && m !== root && root.contains(m);
}
function upgrade(root, ownerRoot = root, cut = false) {
  const spans = [...root.querySelectorAll('span.rlink[data-say]')].filter((s) => !skipped(s, root));
  const out = [], groups = new Map();
  const already = [...ownerRoot.querySelectorAll('button.rbtn')].filter(b => typeof b.dataset.say === 'string');
  let nextGroup = already.reduce((n, b) => Math.max(n, Number(b.dataset.group) + 1), 0);
  for (const s of spans) {
    const overflow = already.length + out.length >= GROUP_MAX;
    if (cut && overflow) break;   // the official-assist surface keeps its existing cap
    const say = s.dataset.say, shown = fold(s.textContent);
    if (!whole(s.textContent, say, cut)) continue;    // stays the label as words: nothing off screen is ever sent
    const b = document.createElement('button'); b.setAttribute('data-aj-owner', 'aj-reply-action');
    const item = s.closest('li'), block = item || s.closest('p') || root;
    const line = item ? 0 : [...block.querySelectorAll('br')].filter(br => br.compareDocumentPosition(s) & Node.DOCUMENT_POSITION_FOLLOWING).length;
    let lines = groups.get(block); if (!lines) { lines = new Map(); groups.set(block, lines); }
    if (!lines.has(line)) lines.set(line, nextGroup++);
    b.dataset.group = String(lines.get(line));
    b.type = 'button'; b.className = 'rbtn'; b.dataset.say = say;
    if (overflow) b.dataset.replyOverflow = 'true';
    b.textContent = shown;                           // the label as plain words, spaces folded (no link / chip nested)
    if (shown !== say) { const x = document.createElement('small'); x.setAttribute('data-aj-owner','aj-reply-action'); x.className = 'rbtn-say'; x.textContent = say; b.append(x); }   // the words that go, whole, when the label differs
    b.addEventListener('click', (e) => { e.stopPropagation(); tap(ownerRoot, b); });
    s.replaceWith(b); out.push(b);
  }
  // The shared reply/reader renderer keeps prose intact; a bare separator between two controls is layout, not prose.
  for (const b of out) {
    const gap = b.nextSibling;
    if (gap && gap.nodeType === Node.TEXT_NODE && /^\s*·\s*$/.test(gap.data) && gap.nextSibling?.matches?.('button.rbtn')) gap.remove();
  }
  return out;
}
async function tap(root, b) {
  const c = ctxOf.get(root);
  if (!c || b.disabled || b.getAttribute('aria-disabled') === 'true') return;
  const st = stateOf(c.page, c.pages(), says(root, b.dataset.group), b.dataset.group, c.waits?.(c.page.id));
  if (!st.on) return;
  if (!onScreen(b)) { b.scrollIntoView({ block: 'center', inline: 'nearest' }); return; }   // see it whole first
  const p = c.page, say = b.dataset.say;
  const key = p.id + ':' + b.dataset.group;
  picked.set(key, say); paintGroup(root, c);
  let ok = false;
  try { ok = await c.say(say, older(p, c.pages()) ? p : null, { id: p.id, g: b.dataset.group }); } catch (_) { ok = false; }
  if (!ok && picked.get(key) === say) { picked.delete(key); paintGroup(root, c); }
}
/** The answer this phone sent for a group was refused: the page no longer says it was given. */
export function unsaid(id, group, roots) {
  picked.delete(id + ':' + group);
  for (const root of roots) { const c = ctxOf.get(root); if (c?.page.id === id) paintGroup(root, c); }
}
const says = (root, group) => [...root.querySelectorAll('button.rbtn')].filter(b => typeof b.dataset.say === 'string').filter(b => b.dataset.group === group).map(b => b.dataset.say);
function paintGroup(root, c) {
  const bs = [...root.querySelectorAll('button.rbtn')].filter(b => typeof b.dataset.say === 'string');
  if (!bs.length) return;
  for (const group of new Set(bs.map(b => b.dataset.group))) {
  const buttons = bs.filter(b => b.dataset.group === group);
  const st = stateOf(c.page, c.pages(), buttons.map((b) => b.dataset.say), group, c.waits?.(c.page.id));
  for (const b of buttons) {
    b.setAttribute('aria-disabled', st.on ? 'false' : 'true');
    b.classList.toggle('rb-off', !st.on);
    b.classList.toggle('rb-picked', !!st.said && b.dataset.say === st.said);
    b.title = st.on ? t('p368.tapSends', { say: b.dataset.say }) : st.said ? t('p368.said', { say: st.said }) : t(c.page.end === 'open' ? 'p398.writing' : 'p368.closed');
  }
  let note = [...root.querySelectorAll('.rb-note')].find(n => n.dataset.group === group);
  if (st.said) {
    if (!note) { note = document.createElement('span'); note.className = 'rb-note'; note.setAttribute('role', 'status'); note.dataset.group = group; buttons.at(-1).after(note); }
    note.textContent = t('p368.said', { say: st.said });
  } else if (note) note.remove();
  }
}

// ---- #tags
const TAG = /(^|[\s　，。！？；：、（(【\[「『"'\p{Script=Han}])#([\p{L}\p{N}_][\p{L}\p{N}_-]{0,31})(#?)/gu;
const HEX = (s) => /^(?:[0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$/i.test(s) && (/[a-f]/i.test(s) || s.length >= 6);   // #fff / #629887 are colours; #78 is a tag
function tags(root, find) {
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT), nodes = [];
  while (w.nextNode()) { const n = w.currentNode; if (n.data.includes('#') && !skipped(n, root) && !n.parentElement.closest('.rtag,.fp-link,.rbtn')) nodes.push(n); }
  for (const n of nodes) {
    const s = n.data, f = document.createDocumentFragment();
    let at = 0, hit = false;
    for (const m of s.matchAll(TAG)) {
      const tag = m[2];
      if (HEX(tag)) continue;
      const start = m.index + m[1].length;
      f.append(s.slice(at, start));
      const b = document.createElement('button'); b.setAttribute('data-aj-owner', 'aj-reply-action');
      // P417: P415 pasted the reply-group lines here (s is a string, `groups` is upgrade()-local) → TypeError on every #tag.
      // Tag buttons only run find(); they carry no reply-group state, so no data-group.
      b.type = 'button'; b.className = 'rtag'; b.textContent = '#' + tag + m[3]; b.dataset.tag = tag;
      b.title = t('p368.tagFind', { tag: '#' + tag });
      b.addEventListener('click', (e) => { e.stopPropagation(); find('#' + tag); });
      f.append(b); at = start + 1 + tag.length + m[3].length; hit = true;
    }
    if (!hit) continue;
    f.append(s.slice(at));
    n.replaceWith(f);
  }
}

/** Upgrades and paints the reply `root` of page `page`. ctx: { pages() → the page list, say(words) → Promise<bool>,
    find(query) }. Safe to call on every showPage: a root already upgraded is only repainted. */
export function paint(root, page, ctx) {
  if (!root) return;
  const c = { ...ctx, page };
  ctxOf.set(root, c);
  // The streaming parser retains the first block while appending the final choices.
  // Do not use the first child as the only signal to promote those new spans.
  if (page.end !== "open" && agentWords(page)) upgrade(root, root, clipped(page));
  if (root.firstChild !== root._rb) {                 // other decorators still run once per rebuild
    root._rb = root.firstChild;
    if (page.source?.k === 'sys' && page.end !== 'open') {
      if (['wsl', 'loop'].includes(page.source.guide)) {
        const block = document.createElement('p'), span = document.createElement('span');
        span.className = 'rlink';
        span.dataset.say = span.textContent = t('p570c.' + page.source.guide + 'Guide');
        block.append(span); root.append(block);
        upgrade(block, root);
      }
    }
    if (ctx.find) tags(root, ctx.find);
  }
  paintGroup(root, c);
}
/** Tests. */
export function debug() { return { picked: [...picked] }; }
