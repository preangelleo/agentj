// md.js — relay's safe Markdown subset (pwa/assets/md.js), as an ES module for the Agent J web client (PROMPT-33).
// relay's logic: parse() → plain objects, toDOM() → DOM node by node (createElement / textContent, an allowlist of
// tags and attributes, never an HTML parser). Changes: the code block's button label is set by the page (LABELS, from the
// i18n dictionaries); the module exports RelayMD; and (PROMPT-33 security review) — P33-X12: tables are bounded (≤ 32
// columns, ≤ 300 rows, ≤ 4 000 cells per text; beyond that the lines stay plain text) and toDOM stops creating elements
// after 20 000 (the rest becomes one text node), so rendering cost stays linear in the input; P33-C08: links are https:,
// http: or mailto: only, open with rel="noopener noreferrer", and a link whose words are not its address shows the real
// host after them (small, .lhost): a link whose words say bank.com but which goes to evil.example reads "bank.com (evil.example)".
import { SVG } from './icons.js';   // 0.26.9 #432: the code block's copy glyph
const MOD = { LABELS: { copy: "Copy", copyAria: "Copy code", copied: "Copied", image: "image", tapCopy: "Click to copy", details: "Details", choosePreparing: "Preparing options…", formPreparing: "Preparing the form…" } };
// md.js — a small, safe Markdown subset for the agent's words (M1.5-pwa-md-ptt).
//
// The agent's text is untrusted input: it quotes web pages, files and tool
// output verbatim. So this file never hands a string to the HTML parser. It is
// two pure steps:
//
//   parse(text)        -> a tree of plain objects {tag, attrs, children} / {text}
//   toDOM(tree, doc)   -> DOM, built node by node with createElement/textContent
//
// toDOM re-checks every tag and attribute against an allowlist, so even a bug in
// parse() cannot produce a <script>, an on* handler or a javascript: href. Raw
// HTML in the source is not "sanitised" — it is simply never interpreted, and
// shows up as the literal characters the agent wrote.
//
// Supported: ATX headings, paragraphs (single newlines kept as line breaks),
// **strong** / __strong__, *em* / _em_, ~~del~~, `code`, fenced code (``` / ~~~,
// unclosed fences run to the end), ordered/unordered lists with nesting,
// blockquotes, [links](http..) / <http..> / bare http(s) URLs, horizontal rules,
// GFM pipe tables. Images are shown as a link, never fetched (F21: an image of a local
// file becomes a slot that media.js fills with the bytes the computer sent inside the session; P59: so does a
// [label](local file) link).
(function (root) {
  "use strict";
  const LABELS = root.LABELS;

  const MAX_INPUT = 200000;      // beyond this, the tail is shown as plain text
  const MAX_DEPTH = 12;          // nesting guard for blockquote/list/emphasis recursion
  const MAX_COLS = 32;           // a wider "table" is shown as its lines
  const MAX_ROWS = 300;          // rows past this (or past the cell budget) are shown as their lines
  const MAX_CELLS = 4000;        // table cells per parse(), shared by every table in the text
  const MAX_NODES = 20000;       // elements per toDOM(); the rest of the text is appended as one text node
  // P57 (render lane): md.js only MARKS code / math / diagrams — every node is still createElement + textContent.
  // render.js (lazy, after the page settles) upgrades the marks with the vendored highlight.js / KaTeX / mermaid.
  // Past these sizes a block is not marked at all, so it stays exactly the plain text it is today.
  const MAX_CODE_HL = 20000;     // a fenced block longer than this gets no data-lang (no highlighting)
  const MAX_TEX = 4000;          // longer "math" stays text
  const MAX_MERMAID = 10000;     // a longer ```mermaid block stays a code block
  let cellBudget = MAX_CELLS;    // reset by parse()
  const PUNCT = /[!-\/:-@\[-`{-~]/;
  const WORD = /[\p{L}\p{N}]/u;

  // ------------------------------------------------------------------ links
  // Only absolute http(s) and mailto:<one plain address>. Everything else (javascript:, data:, vbscript:,
  // file:, relative paths that would resolve against the secret base) is text.
  const MAILTO = /^mailto:[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$/i;
  // Mail query parameters are never actions: only the one decoded address can become a copy value.
  function mailHref(raw) {
    if (typeof raw !== "string" || !/^mailto:/i.test(raw)) return null;
    let addr = raw.slice(7).split(/[?#]/, 1)[0];
    try { addr = decodeURIComponent(addr); } catch (_) { return null; }
    return MAILTO.test("mailto:" + addr) ? "mailto:" + addr : null;
  }
  function safeHref(raw) {
    if (typeof raw !== "string") return null;
    const s = raw.replace(/[\u0000-\x20\u007f-\u009f]/g, "");
    // Preserve the link-navigation allowlist: mail headers are not allowed destinations.
    if (!/[?#]/.test(s) && /^mailto:/i.test(s)) return mailHref(s);
    if (!/^https?:\/\//i.test(s)) return null;
    let u;
    try { u = new URL(s); } catch (_) { return null; }
    if (u.protocol !== "http:" && u.protocol !== "https:") return null;
    return u.href;
  }
  // F21: a destination naming a file on the computer (absolute, ~/, ./, relative or file:) — the host may have sent it
  // with the page (media.js). Any other scheme (http(s) stays a link; data:, javascript:, mailto: …) and "//host" → null.
  function localRef(raw) {
    if (typeof raw !== "string") return null;
    const s = raw.trim();
    if (!s || s.length > 1024 || /[\u0000-\u001f\u007f]/.test(s) || s.startsWith("//")) return null;
    if (/^file:/i.test(s)) return s;
    return /^[A-Za-z][A-Za-z0-9+.-]*:/.test(s) ? null : s;
  }
  // P368 (#78): [派](reply:派) — a one-tap answer the Agent offers. Returns the words a tap would send (the label when the
  // destination is just "reply:"), or null: not reply:, empty, over REPLY_MAX, several lines / control or bidi characters, or a
  // command ("/…" would run instead of being said). Here it only becomes an inert <span class="rlink">: the label as text
  // (what every other surface shows); relay.js (replybtn.js) alone turns one into a button, on the Agent's own words.
  const REPLY_MAX = 200;
  // 0.31.1 S1 (security 12-05): a tap sends exactly what the button shows. A closed set the phone does not show, or shows as
  // a look-alike space: DEL/C1, NBSP, soft hyphen, CGJ, ALM, Hangul/braille fillers, Khmer/Mongolian invisibles, every
  // U+2000–200F space / zero-width / LRM-RLM, LS/PS, bidi, U+205F–206F joiners / invisible operators / isolates, variation
  // selectors (VS15/VS16 only right after a pictograph: ❤️), BOM, specials, private use, lone surrogates, shorthand/musical
  // format and the blank note head U+1D159, plane 14 (tags, VS supplement), and every other format character (\p{Cf}).
  // A superset of host bundle.py _HIDDEN and provenance._FMT. components.js (confirm / form) and replybtn.js (labels) use it.
  const HIDDEN = /[\p{Cf}\u007f-\u00a0\u00ad\u034f\u061c\u115f\u1160\u1680\u17b4\u17b5\u180b-\u180f\u2000-\u200f\u2028-\u202f\u205f-\u206f\u2800\u3164\ufe00-\ufe0d\ufeff\uffa0\ufff0-\ufffb\ue000-\uf8ff\ud800-\udfff\u{1bca0}-\u{1bca3}\u{1d159}\u{1d173}-\u{1d17a}\u{e0000}-\u{e0fff}\u{f0000}-\u{10ffff}]|(?:^|[^\p{Extended_Pictographic}])[\ufe0e\ufe0f]/u;
  // Round 3 (security review): a combining mark the phone may draw as nothing, taking its base with it (不 + U+0353 showed
  // blank: no font holds both). After NFC every mark belongs to one of these scripts, follows a letter of that script, and
  // at most 3 stand together; inherited / common marks (U+0300…, U+20D0…, Arabic harakat) and marks after Han, kana,
  // Hangul, Latin, symbols or spaces refuse. `unseen` = HIDDEN or such a mark: the one test for reply words, labels, components.
  const MARK_SCRIPTS = ["Hebrew", "Devanagari", "Bengali", "Gurmukhi", "Gujarati", "Oriya", "Tamil", "Telugu", "Kannada", "Malayalam",
    "Sinhala", "Thai", "Lao", "Tibetan", "Myanmar", "Khmer"].map((s) => [new RegExp("\\p{sc=" + s + "}", "u"), new RegExp("\\p{scx=" + s + "}", "u")]);
  function marksSeen(v) {
    let run = 0, base = "";
    for (const c of Array.from(String(v).normalize("NFC"))) {
      if (c === "\ufe0e" || c === "\ufe0f") continue;   // VS15/VS16: HIDDEN's pictograph rule
      if (!/\p{M}/u.test(c)) { run = 0; base = c; continue; }
      const s = MARK_SCRIPTS.find(([sc]) => sc.test(c));
      if (++run > 3 || !s || !/\p{L}/u.test(base) || !s[1].test(base)) return false;
    }
    return true;
  }
  function unseen(v) { return HIDDEN.test(String(v)) || !marksSeen(v); }
  function replyRef(raw, label) {
    if (typeof raw !== "string" || !/^reply:/i.test(raw)) return null;
    let v = raw.slice(6);
    try { v = decodeURIComponent(v); } catch (_) { /* keep it as written */ }
    v = (v || String(label || "")).trim();
    // + C0 (lines, tabs) and two spaces in a row (shown as one)
    if (!v || Array.from(v).length > REPLY_MAX || /[\u0000-\u001f]|[ \u3000]{2}/.test(v) || unseen(v) || /^[/\uff0f]/.test(v)) return null;
    return v;
  }
  // 0.26.9 #447: [查看待核对的后台结果](reply:/recover-background) — a one-tap Agent J command. Only an ASCII "/name" + optional
  // one-line argument; the label stays the words shown. md.js only marks it (<span class="rcmd" data-cmd>); slashlink.js
  // decides on the page whether the name is a phone command (a link) or stays the label as text.
  // 0389: [打开「外观」](settings:row.set.theme) — a place in Agent J's Settings (public/js/setloc.js resolves the locator;
  // an unknown one stays words). Only the locator characters; never a URL.
  function setRef(raw) {
    const m = typeof raw === "string" && /^settings:([A-Za-z0-9][A-Za-z0-9._=/-]{0,119})$/.exec(raw.trim());
    return m ? m[1] : null;
  }
  function replyCmd(raw) {
    if (typeof raw !== "string" || !/^reply:/i.test(raw)) return null;
    let v = raw.slice(6);
    try { v = decodeURIComponent(v); } catch (_) { /* keep it as written */ }
    v = v.trim();
    return /^\/[a-z][a-z0-9-]{0,39}(?: [\x21-\x7e]{1,80})?$/.test(v) ? v : null;
  }
  // The destination a reader should see next to the words: the host (the address for mailto:), or null when the words
  // already are that address (a bare URL, an autolink, a link whose words are its own address, a mailto: showing its address).
  function shownTarget(href, words) {
    const w = String(words || "").trim().toLowerCase().replace(/\/+$/, "");
    if (href.startsWith("mailto:")) {
      const addr = href.slice(7);
      return w === addr.toLowerCase() || w === href.toLowerCase() ? null : addr;
    }
    let u;
    try { u = new URL(href); } catch (_) { return null; }
    const full = href.toLowerCase().replace(/\/+$/, "");
    if (w === full || w === full.replace(/^https?:\/\//, "")) return null;
    let dw = null;
    try { dw = new URL(String(words).trim()).href.toLowerCase().replace(/\/+$/, ""); } catch (_) { /* words are not a URL */ }
    return dw === full ? null : u.host;
  }

  // ------------------------------------------------------------------ inline
  function text(t) { return { text: t }; }

  function runLen(s, i, c) { let n = 0; while (s[i + n] === c) n++; return n; }

  // Index raw backtick runs once per string and parse, including nested link labels.
  // A cached miss for one length does not help growing runs of different lengths.
  const ccCache = new Map();
  let ccLastString = null, ccLastIndex = null;
  function clearCodeCache() { ccCache.clear(); ccLastString = null; ccLastIndex = null; }
  function codeClose(s, i, n) {
    if (s !== ccLastString) {
      let index = ccCache.get(s);
      if (!index) {
        const next = new Map(), byLength = new Map();
        let at = 0;
        while (at < s.length) {
          const j = s.indexOf("`", at);
          if (j < 0) break;
          const length = runLen(s, j, "`");
          let positions = byLength.get(length);
          if (!positions) { positions = []; byLength.set(length, positions); }
          else next.set(positions[positions.length - 1], j);
          positions.push(j);
          at = j + length;
        }
        index = { next, byLength };
        ccCache.set(s, index);
      }
      ccLastString = s; ccLastIndex = index;
    }
    const index = ccLastIndex;
    if (index.next.has(i)) return index.next.get(i);
    // An escaped first backtick can leave an opener in the middle of a raw run.
    const positions = index.byLength.get(n);
    if (!positions) return -1;
    let lo = 0, hi = positions.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (positions[mid] < i + n) lo = mid + 1; else hi = mid;
    }
    return lo < positions.length ? positions[lo] : -1;
  }
  // Total characters tryLink may scan per parse(): "[[[[…" costs ≤ 2 000 per bracket otherwise.
  const LINK_WORK = 4000000;
  let linkWork = 0;

  // Closing delimiter for emphasis: exactly `len` of c, preceded by non-space,
  // skipping escapes and code spans, and — for "_" — not followed by a letter.
  function findClose(s, from, c, len) {
    let k = from;
    while (k < s.length) {
      const ch = s[k];
      if (ch === "\\") { k += 2; continue; }
      if (ch === "`") {
        const n = runLen(s, k, "`"), e = codeClose(s, k, n);
        k = e < 0 ? k + n : e + n; continue;
      }
      if (ch === c) {
        const n = runLen(s, k, c);
        if (n === len && k > from && !/\s/.test(s[k - 1]) &&
            !(c === "_" && k + n < s.length && WORD.test(s[k + n]))) return k;
        k += n; continue;
      }
      k++;
    }
    return -1;
  }

  // [label](dest "title") starting at i (s[i] === "["). Returns {end, label, dest}.
  function tryLink(s, i) {
    if (linkWork > LINK_WORK) return null;           // budget spent: the rest of the brackets are text
    let depth = 0, k = i;
    for (; k < s.length && k - i < 2000; k++, linkWork++) {
      const ch = s[k];
      if (ch === "\\") { k++; continue; }
      if (ch === "`") {
        const n = runLen(s, k, "`"), e = codeClose(s, k, n);
        k = (e < 0 ? k + n : e + n) - 1; continue;
      }
      if (ch === "[") depth++;
      else if (ch === "]" && --depth === 0) break;
    }
    if (s[k] !== "]") return null;
    const label = s.slice(i + 1, k);
    let open = k + 1;
    if (s[open] !== "(") {
      // Tolerate spacing for reply options only, never rewrite normal links.
      while (/[ \t]/.test(s.charAt(open))) open++;
      if (s[open] !== "(" || !/^\([ \t]*reply:/i.test(s.slice(open, open + 64))) return null;
    }
    let p = open + 1;
    while (s[p] === " ") p++;
    let dest = "";
    if (s[p] === "<") {
      const e = s.indexOf(">", p);
      if (e < 0) return null;
      dest = s.slice(p + 1, e); p = e + 1;
    } else {
      let par = 0; const st = p;
      const rep = /^reply:/i.test(s.slice(st, st + 6));   // P368: [用方案 A](reply:用方案 A) — the words may hold spaces (one line)
      for (; p < s.length; p++) {
        const ch = s[p];
        if (ch === "\\") { p++; continue; }
        if (rep ? /[\n\r]/.test(ch) : /\s/.test(ch)) break;
        if (ch === "(") par++;
        else if (ch === ")") { if (par === 0) break; par--; }
      }
      dest = s.slice(st, p);
    }
    while (s[p] === " ") p++;
    if (s[p] === '"' || s[p] === "'") {            // optional title, ignored
      const e = s.indexOf(s[p], p + 1);
      if (e < 0) return null;
      p = e + 1;
      while (s[p] === " ") p++;
    }
    if (s[p] !== ")") return null;
    return { end: p + 1, label, dest };
  }

  // A bare URL: printable ASCII only, so "见http(s)://x.io/a这里" stops at 这,
  // and trailing sentence punctuation / an unbalanced ")" is left outside.
  function bareUrl(s, i) {
    const m = /^https?:\/\/[\x21-\x7e]+/i.exec(s.slice(i, i + 4000));
    if (!m) return null;
    let u = m[0].replace(/[<>"'`].*$/, "");
    for (;;) {
      const last = u[u.length - 1];
      if (/[.,;:!?*_~]/.test(last)) { u = u.slice(0, -1); continue; }
      if (last === ")" && (u.match(/\(/g) || []).length < (u.match(/\)/g) || []).length) {
        u = u.slice(0, -1); continue;
      }
      break;
    }
    return /^https?:\/\/./i.test(u) ? u : null;
  }

  // ------------------------------------------------------------------ math (P57)
  // Delimiters: display $$…$$ and \[…\] (own lines, or inside a paragraph), inline \(…\) and $…$.
  // The $…$ rule is Pandoc's, so prices stay prices: the opening $ has a non-space right after it; the closing $ has a
  // non-space (not "\", not "$") right before it and is NOT followed by a digit or "$"; it is the next unescaped $ after
  // the opener (no $ inside inline math); nothing in between crosses a line
  // break or a backtick; ≤ MAX_TEX characters. So "$3 and $4", "$3/$4", "5$ or 6$" are text and "$x^2$" is math.
  // "\$" is always a literal dollar. \(…\) and \[…\] stay on one line inside a paragraph; $$…$$ may span its lines.
  // mc: one scan cache per parseInline call — "the next X at/after f is at k" — so a run of openers stays linear.
  function nextAt(s, tok, from, mc, test) {
    const c = mc[tok];
    if (c && c.f <= from && (c.k < 0 || c.k >= from)) return c.k;
    let k = from;
    for (;;) { k = s.indexOf(test ? "$" : tok, k); if (k < 0 || !test || test(s, k)) break; k++; }
    mc[tok] = { f: from, k };
    return k;
  }
  // P341 (#19): shell text is not math. A closer followed by a letter / "_" / "(" / "{" is the next shell variable
  // ("$(ls -d x) … $HOME"), an opener "${" is one, and "&&" / "~/" inside is a command line — those stay text.
  const dollarCloses = (s, k) => !/[\s\\$]/.test(s[k - 1]) && !/[0-9$A-Za-z_({]/.test(s[k + 1] || "");
  const SHELLISH = /&&|~\/|\$\(|\$\{/;
  let noMath = false;            // P341: parse(src, {math: false}) — host-written system pages never render TeX
  function mathAt(s, i, mc) {
    if (noMath) return null;
    const two = s.slice(i, i + 2);
    const pair = two === "$$" ? ["$$", true] : two === "\\[" ? ["\\]", true] : two === "\\(" ? ["\\)", false] : null;
    let k, end;
    if (pair) {
      k = nextAt(s, pair[0], i + 2, mc);
      if (k < 0) return null;
      if (pair[0] !== "$$") { const nl = nextAt(s, "\n", i, mc); if (nl >= 0 && nl < k) return null; }
      end = k + 2;
    } else {
      if (s[i] !== "$" || i > 0 && s[i - 1] === "$" || !s[i + 1] || /\s/.test(s[i + 1])) return null;
      k = nextAt(s, "$c", i + 1, mc, (x, j) => x[j - 1] !== "\\");   // the NEXT unescaped $ must be the closer:
      if (k < 0 || !dollarCloses(s, k)) return null;                    // "$5，公式 $E=mc^2$" → only "$E=mc^2$" is math
      const nl = nextAt(s, "\n", i, mc), bt = nextAt(s, "`", i, mc);
      if (nl >= 0 && nl < k || bt >= 0 && bt < k) return null;
      end = k + 1;
    }
    const tex = s.slice(i + (pair ? 2 : 1), k);
    if (!tex.trim() || tex.length > MAX_TEX || !pair && (s[i + 1] === "{" || SHELLISH.test(tex))) return null;
    return { end, node: { tag: "math", tex, display: pair ? pair[1] : false, src: s.slice(i, end) } };
  }

  function parseInline(s, depth, inLink) {
    depth = depth || 0;
    const out = [];
    let buf = "";
    const flush = () => { if (buf) { out.push(text(buf)); buf = ""; } };
    if (depth > MAX_DEPTH) return [text(s)];
    const mc = {};
    // Once a closer search for (char, len) fails, every later one would scan the
    // same suffix and fail too: remembering that keeps "*a *b *c …" linear.
    const noClose = {};
    const linkPossible = s.includes("](") || /\][ \t]+\([ \t]*reply:/i.test(s);
    let i = 0;
    while (i < s.length) {
      const ch = s[i];
      if (ch === "$" || ch === "\\" && (s[i + 1] === "(" || s[i + 1] === "[")) {   // P57 math (before "\" escapes)
        const mt = mathAt(s, i, mc);
        if (mt) { flush(); out.push(mt.node); i = mt.end; continue; }
      }
      if (ch === "\\" && i + 1 < s.length && PUNCT.test(s[i + 1])) { buf += s[i + 1]; i += 2; continue; }
      if (ch === "\n") { flush(); out.push({ tag: "br" }); i++; continue; }
      if (ch === "`") {
        const n = runLen(s, i, "`"), e = codeClose(s, i, n);
        if (e < 0) { buf += s.slice(i, i + n); i += n; continue; }
        let c = s.slice(i + n, e).replace(/\n/g, " ");
        if (c.length > 2 && c[0] === " " && c[c.length - 1] === " " && c.trim()) c = c.slice(1, -1);
        flush(); out.push({ tag: "code", children: [text(c)] });
        i = e + n; continue;
      }
      // #495: known harness metadata aliases disappear from prose; code spans/fences remain literal.
      if (ch === ":") {
        const citation = /^:(?:codex-file-citation|codex-citation|file-citation)\{[^}\n]{0,4096}\}/.exec(s.slice(i, i + 4128));
        if (citation) { i += citation[0].length; continue; }
      }
      if (ch === "[" || (ch === "!" && s[i + 1] === "[")) {
        const img = ch === "!";
        const L = linkPossible ? tryLink(s, img ? i + 1 : i) : null;
        if (!L || (inLink && !img)) { buf += ch; i++; continue; }
        const dest = L.dest.replace(/\\([!-\/:-@\[-`{-~])/g, "$1");
        const href = safeHref(dest) || mailHref(dest);
        flush();
        // F21 (§13): an image of a local file → a slot media.js fills with the file the computer sent (the source text
        // stays inside it until then, and for good when nothing was sent); never fetched from the path itself
        const rp = !img && !inLink && !href ? replyRef(dest, flatText(parseInline(L.label, depth + 1, true))) : null;
        const rc = !rp && !img && !inLink && !href ? replyCmd(dest) : null;
        const rs = !rp && !rc && !img && !inLink && !href ? setRef(dest) : null;
        if (rs) out.push({ tag: "rset", loc: rs, children: parseInline(L.label, depth + 1, true) });
        else if (rp) out.push({ tag: "rlink", say: rp, children: parseInline(L.label, depth + 1, true) });
        else if (rc) out.push({ tag: "rcmd", cmd: rc, children: L.label.trim() ? parseInline(L.label, depth + 1, true) : [text(rc)] });
        else if (!href && img && localRef(dest)) out.push({ tag: "mslot", ref: localRef(dest), children: [text(s.slice(i, L.end))] });
        // P59 (ADR-A164): a link to a local file too — media.js puts the file's card there (label kept as words); the
        // source text stays when the computer sent nothing for it
        else if (!href && !inLink && localRef(dest)) out.push({ tag: "mslot", ref: localRef(dest), link: true, label: flatText(parseInline(L.label, depth + 1, true)), children: [text(s.slice(i, L.end))] });
        else if (!href) out.push(text(s.slice(i, L.end)));      // unsafe: show the source
        else if (img) out.push({ tag: "a", attrs: { href }, children: [text(L.label || LABELS.image)] });
        else out.push({ tag: "a", attrs: { href }, children: parseInline(L.label, depth + 1, true) });
        i = L.end; continue;
      }
      if (ch === "<") {
        const m = /^<(https?:\/\/[^\s<>]+)>/i.exec(s.slice(i, i + 4000));
        const href = m && (safeHref(m[1]) || mailHref(m[1]));
        if (href && !inLink) { flush(); out.push({ tag: "a", attrs: { href }, children: [text(m[1])] }); i += m[0].length; continue; }
        buf += ch; i++; continue;
      }
      if ((ch === "h" || ch === "H") && !inLink && !(i > 0 && /[A-Za-z0-9]/.test(s[i - 1]))) {
        const u = bareUrl(s, i), href = u && safeHref(u);
        if (href) { flush(); out.push({ tag: "a", attrs: { href }, children: [text(u)] }); i += u.length; continue; }
      }
      if (ch === "*" || ch === "_" || ch === "~") {
        const n = runLen(s, i, ch);
        const next = s[i + n];
        const opens = next !== undefined && !/\s/.test(next) &&
                      !(ch === "_" && i > 0 && WORD.test(s[i - 1]));
        let tried = null;
        if (opens) {
          const plan = ch === "~" ? (n === 2 ? [[2, ["del"]]] : [])
                     : n >= 3 ? [[3, ["strong", "em"]], [2, ["strong"]], [1, ["em"]]]
                     : n === 2 ? [[2, ["strong"]]] : [[1, ["em"]]];
          for (const [len, tags] of plan) {
            const key = ch + len;
            if (noClose[key]) continue;
            const j = findClose(s, i + n, ch, len);
            if (j < 0) { noClose[key] = true; continue; }
            tried = { len, tags, j }; break;
          }
        }
        if (!tried) { buf += s.slice(i, i + n); i += n; continue; }
        const { len, tags, j } = tried;
        buf += s.slice(i, i + n - len);              // surplus opener chars stay literal
        flush();
        let node = parseInline(s.slice(i + n, j), depth + 1, inLink);
        for (let t = tags.length - 1; t >= 0; t--) node = [{ tag: tags[t], children: node }];
        out.push(node[0]);
        i = j + len; continue;
      }
      buf += ch; i++;
    }
    flush();
    return out;
  }

  // ------------------------------------------------------------------ blocks
  const RE = {
    blank: /^\s*$/,
    fence: /^( {0,3})(`{3,}|~{3,})\s*([^`\s]*)[^`]*$/,
    heading: /^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$/,
    hr: /^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$/,
    quote: /^ {0,3}> ?/,
    item: /^( *)([-*+]|\d{1,9}[.)])( +|$)(.*)$/,
    tableSep: /^ *\|? *:?-+:? *(\| *:?-+:? *)*\|? *$/,
    math: /^ {0,3}(\$\$|\\\[)(.*)$/,               // P57: a display-math block opens
  };
  const indentOf = l => l.match(/^ */)[0].length;
  const detab = l => l.replace(/\t/g, "    ");

  function splitRow(line) {
    let t = line.trim();
    if (t.startsWith("|")) t = t.slice(1);
    if (t.endsWith("|") && !t.endsWith("\\|")) t = t.slice(0, -1);
    const cells = []; let cur = "";
    for (let k = 0; k < t.length; k++) {
      if (t[k] === "\\" && t[k + 1] === "|") { cur += "|"; k++; continue; }
      if (t[k] === "`") {                            // a pipe inside `code` is not a column
        const n = runLen(t, k, "`"), e = codeClose(t, k, n);
        if (e >= 0) { cur += t.slice(k, e + n); k = e + n - 1; continue; }
      }
      if (t[k] === "|") { cells.push(cur.trim()); cur = ""; continue; }
      cur += t[k];
    }
    cells.push(cur.trim());
    return cells;
  }

  function isTableStart(lines, i) {
    return lines[i].includes("|") && i + 1 < lines.length && RE.tableSep.test(lines[i + 1]) &&
           lines[i + 1].includes("-") && (lines[i + 1].includes("|") || lines[i].trim().startsWith("|"));
  }

  function startsBlock(lines, i) {
    const l = lines[i];
    return RE.fence.test(l) || RE.heading.test(l) || RE.hr.test(l) || RE.quote.test(l) ||
           RE.item.test(l) && !RE.blank.test(l.replace(RE.item, "$4")) || isTableStart(lines, i) || !noMath && RE.math.test(l);
  }

  // P57: a display-math block — "$$ … $$" / "\[ … \]" on one line, or the opener's line … a line ending in the closer,
  // with no blank line in between and ≤ MAX_TEX characters; otherwise null (the lines stay a paragraph). The closer
  // line and the length come from per-call caches (mc), so a page of unclosed "$$" lines stays linear.
  function mathBlock(lines, i, mc) {
    const m = RE.math.exec(lines[i]), close = m[1] === "$$" ? "$$" : "\\]";
    const rest = m[2].replace(/\s+$/, "");
    const node = (tex, next) => tex.trim() && tex.length <= MAX_TEX
      ? { node: { tag: "math", tex, display: true, block: true, src: lines.slice(i, next).join("\n") }, next } : null;
    if (rest.endsWith(close)) return rest.length > close.length ? node(rest.slice(0, -close.length), i + 1) : null;
    const scan = (key, ok) => {
      const c = mc[key];
      if (c && c.f <= i + 1 && (c.k < 0 || c.k >= i + 1)) return c.k;
      let k = i + 1;
      while (k < lines.length && !ok(lines[k])) k++;
      if (k >= lines.length) k = -1;
      mc[key] = { f: i + 1, k };
      return k;
    };
    const k = scan(close, (l) => l.replace(/\s+$/, "").endsWith(close)), b = scan("blank", (l) => RE.blank.test(l));
    if (k < 0 || b >= 0 && b < k) return null;
    if (!mc.pre) { mc.pre = [0]; for (const l of lines) mc.pre.push(mc.pre[mc.pre.length - 1] + l.length + 1); }
    if (mc.pre[k + 1] - mc.pre[i] > MAX_TEX + 8) return null;
    const last = lines[k].replace(/\s+$/, "");
    return node([rest, ...lines.slice(i + 1, k), last.slice(0, -close.length)].join("\n"), k + 1);
  }

  // While the object streams, hide it until its top-level component can be identified.
  // Track quoted strings and nesting so an option labelled "component" cannot select a renderer.
  function mayBePendingChoose(code) {
    if (!/^\s*(?:\{|$)/.test(code)) return false;
    let level = 0, key = false, colon = false;
    for (const token of code.matchAll(/"(?:[^"\\]|\\[\s\S])*"|[{}\[\]:,]/g)) {
      const value = token[0];
      if (level === 1) {
        if (colon) {
          if (value[0] !== '"') return false;
          try { const x = JSON.parse(value); return x === "form" ? x : x === "choose"; } catch { return false; }
        }
        if (value === ":" && key) { colon = true; continue; }
        // A string is a key only if the next non-space byte is a colon.
        if (value[0] === '"' && /^\s*:/.test(code.slice(token.index + value.length))) {
          try { key = JSON.parse(value) === "component"; } catch { key = false; }
        } else { key = false; }
      }
      if (value === "{" || value === "[") level++;
      if (value === "}" || value === "]") level--;
    }
    return true;
  }

  function parseBlocks(lines, depth, ranges, streaming = false) {
    const out = [];
    const mc = {};                                   // P57: mathBlock's scan caches for these lines
    let i = 0;
    while (i < lines.length) {
      const start = i, count = out.length;
      try {
      const line = lines[i];
      if (RE.blank.test(line)) { i++; continue; }

      if (!noMath && RE.math.test(line)) {           // P57 display math; not a block → falls through to a paragraph
        const mb = mathBlock(lines, i, mc);
        if (mb) { out.push(mb.node); i = mb.next; continue; }
      }

      let m = RE.fence.exec(line);
      if (m) {
        const ind = m[1].length, fch = m[2][0], flen = m[2].length, lang = m[3] || "";
        const body = [];
        let closed = false;
        i++;
        while (i < lines.length) {
          const cm = /^( {0,3})(`{3,}|~{3,})\s*$/.exec(lines[i]);
          if (cm && cm[2][0] === fch && cm[2].length >= flen) { i++; closed = true; break; }
          body.push(lines[i].replace(new RegExp("^ {0," + ind + "}"), ""));
          i++;
        }
        const code = body.join("\n");
        const pending = streaming && !closed && lang.toLowerCase() === "agentj" && mayBePendingChoose(code);
        if (pending) out.push({ tag: "choosePending", form: pending === "form" });
        else out.push({ tag: "pre", lang, code });
        continue;
      }

      m = RE.heading.exec(line);
      if (m) {
        out.push({ tag: "h" + m[1].length, children: parseInline((m[2] || "").trim(), depth) });
        i++; continue;
      }

      if (RE.hr.test(line)) { out.push({ tag: "hr" }); i++; continue; }

      if (RE.quote.test(line)) {
        const inner = [];
        while (i < lines.length && !RE.blank.test(lines[i])) {
          if (RE.quote.test(lines[i])) inner.push(lines[i].replace(RE.quote, ""));
          else if (inner.length && !startsBlock(lines, i)) inner.push(lines[i]);   // lazy continuation
          else break;
          i++;
        }
        out.push({ tag: "blockquote",
                   children: depth >= MAX_DEPTH ? [{ tag: "p", children: [text(inner.join("\n"))] }]
                                                : parseBlocks(inner, depth + 1, undefined, streaming) });
        continue;
      }

      m = RE.item.exec(line);
      if (m && !RE.blank.test(m[4])) {
        const res = parseList(lines, i, depth, streaming);
        out.push(res.node); i = res.next; continue;
      }

      if (isTableStart(lines, i)) {
        const head = splitRow(line);
        if (head.length > MAX_COLS || cellBudget < head.length) {      // too wide / over budget: its lines, as text
          const raw = [line, lines[i + 1]];
          i += 2;
          while (i < lines.length && !RE.blank.test(lines[i]) && lines[i].includes("|") && !RE.fence.test(lines[i])) raw.push(lines[i++]);
          out.push({ tag: "p", children: [text(raw.join("\n"))] });
          continue;
        }
        const aligns = splitRow(lines[i + 1]).map(c =>
          /^:-+:$/.test(c) ? "c" : /-+:$/.test(c) ? "r" : "");
        const cols = head.length;
        const cell = (tag, t, k) => {
          const n = { tag, children: parseInline(t || "", depth) };
          if (aligns[k]) n.attrs = { class: "al-" + aligns[k] };
          return n;
        };
        const rows = [], rest = [];
        cellBudget -= cols;
        i += 2;
        while (i < lines.length && !RE.blank.test(lines[i]) && lines[i].includes("|") &&
               !RE.fence.test(lines[i])) {
          if (rest.length || rows.length >= MAX_ROWS || cellBudget < cols) { rest.push(lines[i]); i++; continue; }
          cellBudget -= cols;
          const cells = splitRow(lines[i]);
          const tr = [];
          for (let k = 0; k < cols; k++) tr.push(cell("td", cells[k], k));
          rows.push({ tag: "tr", children: tr });
          i++;
        }
        out.push({ tag: "table", children: [
          { tag: "thead", children: [{ tag: "tr", children: head.map((t, k) => cell("th", t, k)) }] },
          { tag: "tbody", children: rows }] });
        if (rest.length) out.push({ tag: "p", children: [text(rest.join("\n"))] });
        continue;
      }

      // paragraph: until a blank line or anything that starts another block
      const para = [line.trim()];
      i++;
      while (i < lines.length && !RE.blank.test(lines[i]) && !startsBlock(lines, i)) {
        para.push(lines[i].trim()); i++;
      }
      out.push({ tag: "p", children: parseInline(para.join("\n"), depth) });
      } finally { if (ranges && out.length > count) ranges.push({start, end: i, count: out.length - count, cells: cellBudget, work: linkWork}); }
    }
    return out;
  }

  function parseList(lines, i, depth, streaming) {
    const first = RE.item.exec(lines[i]);
    const baseIndent = first[1].length;
    const ordered = /\d/.test(first[2]);
    const bulletChar = ordered ? first[2].slice(-1) : first[2];
    const list = { tag: ordered ? "ol" : "ul", children: [] };
    if (ordered) { const st = parseInt(first[2], 10); if (st !== 1) list.attrs = { start: String(st) }; }
    let loose = false;

    while (i < lines.length) {
      const m = RE.item.exec(lines[i]);
      if (!m || m[1].length !== baseIndent || RE.blank.test(m[4])) break;
      const sameKind = ordered ? /\d/.test(m[2]) && m[2].slice(-1) === bulletChar : m[2] === bulletChar;
      if (!sameKind) break;
      const contentIndent = baseIndent + m[2].length + Math.min(m[3].length || 1, 4);
      const body = [m[4]];
      i++;
      let sawBlank = false;
      while (i < lines.length) {
        const l = lines[i];
        if (RE.blank.test(l)) { body.push(""); sawBlank = true; i++; continue; }
        const ind = indentOf(l);
        const im = RE.item.exec(l);
        if (im && im[1].length <= baseIndent && !RE.blank.test(im[4])) break;   // sibling or outer item
        if (ind > baseIndent) {                                                // belongs to this item
          body.push(l.slice(Math.min(ind, contentIndent)));
          if (sawBlank) loose = true;
          sawBlank = false; i++; continue;
        }
        if (!sawBlank && !startsBlock(lines, i)) { body.push(l.trim()); i++; continue; }   // lazy line
        break;
      }
      while (body.length && body[body.length - 1] === "") body.pop();
      // trailing blank before the next sibling makes the list loose
      if (i < lines.length && RE.blank.test(lines[i - 1] || "x")) loose = loose || !!RE.item.exec(lines[i]);
      const kids = depth >= MAX_DEPTH ? [{ tag: "p", children: [text(body.join("\n"))] }]
                                      : parseBlocks(body, depth + 1, undefined, streaming);
      list.children.push({ tag: "li", children: kids });
      // skip blank lines between siblings
      let k = i;
      while (k < lines.length && RE.blank.test(lines[k])) k++;
      const nx = k < lines.length && RE.item.exec(lines[k]);
      if (k !== i && nx && nx[1].length === baseIndent) { loose = true; i = k; }
    }
    // Tight lists render their paragraphs inline (no paragraph margins).
    if (!loose) for (const li of list.children)
      li.children = li.children.flatMap(c => c.tag === "p" ? c.children.length ? [{ tag: "span", children: c.children }] : [] : [c]);
    return { node: list, next: i };
  }

  function parse(src, opts, streaming = false) {
    if (src == null) return [];
    noMath = !!opts && opts.math === false;
    let s = String(src).replace(/\r\n?/g, "\n").replace(/\u0000/g, "�");
    let tail = "";
    if (s.length > MAX_INPUT) { tail = s.slice(MAX_INPUT); s = s.slice(0, MAX_INPUT); }
    cellBudget = MAX_CELLS; linkWork = 0; clearCodeCache();
    const out = parseBlocks(s.split("\n").map(detab), 0, undefined, streaming);
    if (tail) out.push({ tag: "p", children: [text(tail)] });
    clearCodeCache(); noMath = false;
    return out;
  }

  // A stream owns only its source/tree and metadata. Never send source to diagnostics.
  // Keep the final top-level block AND the last nonblank region mutable: a later
  // math closer/table delimiter can reinterpret earlier lines in that region.
  function stream(parent, doc, opts) {
    let source = "", identity, offset = 0, fixed = [], trees = [], nodes = [], budget = {left: MAX_NODES};
    let prefixCells = MAX_CELLS, prefixWork = 0, saturated = false;
    const metrics = {updates: 0, parsedUnits: 0, fullUnits: 0, resets: 0};
    function update(raw, key, finish = false) {
      const next = String(raw || "").replace(/\r\n?/g, "\n").replace(/\u0000/g, "�");
      const reset = key !== identity || !next.startsWith(source);
      if (reset) {
        offset = 0; fixed = []; prefixCells = MAX_CELLS; prefixWork = 0; metrics.resets++; identity = key;
      }
      metrics.updates++; metrics.fullUnits += next.length;
      // Oversized input uses the full parser's exact plain-text tail policy.
      const full = finish || next.length > MAX_INPUT || saturated;
      const base = full ? 0 : offset, tail = next.slice(base);
      metrics.parsedUnits += tail.length;
      let parsed, ranges = [], lines = tail.split("\n").map(detab);
      if (full) parsed = parse(next, opts, !finish);
      else {
        noMath = !!opts && opts.math === false;
        cellBudget = prefixCells; linkWork = prefixWork; clearCodeCache();
        try { parsed = parseBlocks(lines, 0, ranges, true); }
        finally { clearCodeCache(); noMath = false; }
      }
      const all = full ? parsed : fixed.concat(parsed);
      // Compare semantic trees, not DOM (which lazy renderers may have upgraded).
      let keep = full || reset || saturated ? 0 : fixed.length;
      while (!reset && !saturated && keep < all.length && keep < trees.length && JSON.stringify(all[keep]) === JSON.stringify(trees[keep])) keep++;
      if (keep === 0) budget = {left: MAX_NODES};
      else budget = {...nodes[keep - 1].budget};
      for (let i = nodes.length - 1; i >= keep; i--) for (const n of nodes[i].dom) n.remove();
      nodes.length = keep;
      saturated = false;
      for (let i = keep; i < all.length; i++) {
        if (budget.left <= 0) {
          const frag = toDOM(all.slice(i), doc, undefined, budget), dom = Array.from(frag.childNodes);
          parent.appendChild(frag); nodes.push({dom, budget: {...budget}}); saturated = true; break;
        }
        const frag = toDOM([all[i]], doc, undefined, budget), dom = Array.from(frag.childNodes);
        parent.appendChild(frag); nodes.push({dom, budget: {...budget}});
      }
      trees = all; source = next;
      if (!full && ranges.length) {
        const last = ranges[ranges.length - 1];
        let region = lines.length - 1;
        while (region > 0 && !RE.blank.test(lines[region - 1])) region--;
        const cut = Math.min(last.start, region);
        let n = 0;
        for (const r of ranges) if (r.end <= cut) n += r.count;
        // Only advance at an actual parser boundary, including loose lists.
        const boundary = ranges.find(r => r.start >= cut);
        if (boundary && n) {
          offset = base + tail.split("\n").slice(0, boundary.start).reduce((sum, l) => sum + l.length + 1, 0);
          fixed = all.slice(0, fixed.length + n);
          const committed = ranges.filter(r => r.end <= cut).at(-1);
          prefixCells = committed.cells; prefixWork = committed.work;
        }
      }
      return metrics;
    }
    // Synchronous, trusted decorators may replace a top-level code wrapper
    // with a component. Adopt those nodes so later tail removal owns them too.
    function adopt() {
      const children = Array.from(parent.childNodes);
      let at = 0;
      for (const group of nodes) {
        const count = group.dom.length;
        group.dom = children.slice(at, at + count); at += count;
      }
    }
    return {update, adopt, metrics};
  }

  // ------------------------------------------------------------------ DOM
  // The second wall: whatever parse() produced, only these tags and these
  // attributes (with these values) can reach the document.
  const TAGS = new Set(["p", "h1", "h2", "h3", "h4", "h5", "h6", "strong", "em", "del", "code",
    "pre", "blockquote", "ul", "ol", "li", "a", "hr", "br", "span",
    "table", "thead", "tbody", "tr", "th", "td", "details", "summary"]);
  const ATTRS = {
    a: { href: v => safeHref(v) },
    ol: { start: v => /^\d{1,9}$/.test(v) ? v : null },
    th: { class: v => /^al-[cr]$/.test(v) ? v : null },
    td: { class: v => /^al-[cr]$/.test(v) ? v : null },
  };

  // The same strokes as copycode.js glyph(): two sheets (cc-g0) and the tick its feedback swaps in (cc-ok).
  function copyGlyph(doc) {
    const NS = SVG, s = doc.createElementNS(NS, "svg");
    for (const [k, v] of [["viewBox", "0 0 24 24"], ["fill", "none"], ["stroke", "currentColor"], ["stroke-width", "1.9"],
      ["stroke-linecap", "round"], ["stroke-linejoin", "round"], ["aria-hidden", "true"]]) s.setAttribute(k, v);
    for (const [tag, a] of [["rect", { class: "cc-g0", x: "8.5", y: "8.5", width: "11.5", height: "11.5", rx: "2.5" }],
      ["path", { class: "cc-g0", d: "M15.5 8.5V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v7.5a2 2 0 0 0 2 2h2.5" }],
      ["path", { class: "cc-ok", d: "M5 12.5l4.5 4.5L19 7.5" }]]) {
      const e = doc.createElementNS(NS, tag);
      for (const k in a) e.setAttribute(k, a[k]);
      s.appendChild(e);
    }
    return s;
  }

  function codeBlock(node, doc) {
    const wrap = doc.createElement("div");
    wrap.className = "codeblock";
    const btn = doc.createElement("button"); btn.setAttribute('data-aj-owner', 'aj-prose');
    btn.type = "button";
    btn.className = "copy";
    btn.setAttribute("aria-label", LABELS.copyAria);
    // 0.26.9 #432 (owner 11-03: 「Copy的Icon大家一看也都能看懂，就不用写文字了……Icon不分语言」): the shared copy glyph
    // (copycode.js, the reply card's ⧉), no word; the label stays in aria-label / title, in the page's language.
    btn.title = LABELS.copyAria;
    if (doc.createElementNS) btn.appendChild(copyGlyph(doc));
    else btn.textContent = LABELS.copy;               // a DOM without SVG (unit-test stand-ins): the word, as before
    // The button lives in a bar above the code, never on top of it.
    const bar = doc.createElement("div");
    bar.className = "bar";
    const lang = String(node.lang || "").toLowerCase();
    // Shell commands are ready to copy or paste. Keep the language hint for highlighting, out of the visible command.
    if (node.lang && lang !== "sh" && /^[\w+#.-]{1,32}$/.test(node.lang)) {
      const lab = doc.createElement("span");
      lab.className = "lang";
      lab.textContent = node.lang;
      bar.appendChild(lab);
    }
    bar.appendChild(btn);
    const pre = doc.createElement("pre"); pre.setAttribute('data-aj-owner','aj-prose');
    const code = doc.createElement("code"); code.setAttribute('data-aj-owner','aj-prose');
    code.setAttribute("data-cc", "ext");             // P292 copycode.js: a click on the code presses this block's 拷贝
    code.textContent = String(node.code == null ? "" : node.code);
    // P57 marks for render.js: ```mermaid → .mermaid-src (still a code block: copy, and the fallback); any other
    // named language → <pre data-lang>. Oversized blocks get no mark and stay plain.
    const len = code.textContent.length;
    if (lang === "mermaid") { if (len <= MAX_MERMAID) wrap.className = "codeblock mermaid-src"; }
    else if (/^[\w+#.-]{1,32}$/.test(lang) && len <= MAX_CODE_HL) pre.setAttribute("data-lang", lang);
    pre.appendChild(code);
    wrap.append(bar, pre);
    return wrap;
  }

  // P339: a fenced block whose info string is exactly `details` (the host's goal result notice puts the raw commands there)
  // → a native <details>, closed, whose <summary> is the page's label (LABELS.details, 「详情」 / "Details") and whose body is
  // the usual code block (copy button, textContent only; no language mark, so nothing tries to highlight "details").
  function detailsBlock(node, doc) {
    const d = doc.createElement("details");
    d.className = "mddetails";
    const s = doc.createElement("summary"); s.setAttribute('data-aj-owner', 'aj-prose');
    s.textContent = LABELS.details;
    d.appendChild(s);
    d.appendChild(codeBlock({ tag: "pre", lang: "", code: node.code }, doc));
    return d;
  }

  // P57: math → <span class="math"> (inline) / <div class="math display"> (its own block) whose text is the source
  // as written, delimiters included (so until render.js typesets it — or if it never does — the reader sees exactly
  // what the agent wrote), and data-tex = the TeX between the delimiters (an attribute value, never markup).
  function mathEl(node, doc) {
    const el = doc.createElement(node.block ? "div" : "span");
    el.className = node.display ? "math display" : "math";
    el.setAttribute("data-tex", String(node.tex));
    el.textContent = String(node.src);
    return el;
  }

  // The plain text of a subtree (iterative: no recursion limit, linear).
  function flatText(nodes) {
    const out = [], stack = [nodes];
    while (stack.length) {
      const top = stack.pop();
      if (Array.isArray(top)) { for (let k = top.length - 1; k >= 0; k--) stack.push(top[k]); continue; }
      if (!top || typeof top !== "object") continue;
      if (typeof top.text === "string") out.push(top.text);
      else if (top.tag === "pre") out.push("\n" + String(top.code == null ? "" : top.code) + "\n");
      else if (top.tag === "math") out.push(String(top.src));
      else if (top.tag === "br" || top.tag === "p" || top.tag === "tr" || top.tag === "li") { out.push("\n"); if (top.children) stack.push(top.children); }
      else if (top.children) stack.push(top.children);
    }
    return out.join("");
  }

  function toDOM(nodes, doc, parent, budget) {
    doc = doc || document;
    parent = parent || doc.createDocumentFragment();
    budget = budget || { left: MAX_NODES };
    const list = nodes || [];
    for (let idx = 0; idx < list.length; idx++) {
      const n = list[idx];
      if (!n || typeof n !== "object") continue;
      if (typeof n.text === "string") { parent.appendChild(doc.createTextNode(n.text)); continue; }
      if (budget.left <= 0) {                        // over the element budget: the rest of this level as one text node
        parent.appendChild(doc.createTextNode(flatText(list.slice(idx))));
        break;
      }
      budget.left--;
      if (n.tag === "pre") { parent.appendChild(n.lang === "details" ? detailsBlock(n, doc) : codeBlock(n, doc)); continue; }
      if (n.tag === "math") { parent.appendChild(mathEl(n, doc)); continue; }
      if (n.tag === "choosePending") {
        const p = doc.createElement("p");
        p.className = "rc-choose-preparing";
        p.setAttribute("data-aj-owner", "aj-prose");
        p.setAttribute("role", "status");
        p.textContent = n.form ? LABELS.formPreparing : LABELS.choosePreparing;
        parent.appendChild(p);
        continue;
      }
      if (n.tag === "rlink") {                       // P368: <span class="rlink" data-say="…"> + the label
        const sp = doc.createElement("span");
        sp.className = "rlink";
        sp.setAttribute("data-say", String(n.say == null ? "" : n.say).slice(0, 4 * REPLY_MAX));
        toDOM(n.children, doc, sp, budget);
        parent.appendChild(sp);
        continue;
      }
      if (n.tag === "rset") {                        // 0389: <span class="rset" data-loc="…"> + the label (setloc.js links it)
        const sp = doc.createElement("span");
        sp.className = "rset";
        sp.setAttribute("data-loc", String(n.loc == null ? "" : n.loc).slice(0, 120));
        toDOM(n.children, doc, sp, budget);
        parent.appendChild(sp);
        continue;
      }
      if (n.tag === "rcmd") {                        // 0.26.9 #447: <span class="rcmd" data-cmd="/name arg"> + the label
        const sp = doc.createElement("span");
        sp.className = "rcmd";
        sp.setAttribute("data-cmd", String(n.cmd == null ? "" : n.cmd).slice(0, 128));
        toDOM(n.children, doc, sp, budget);
        parent.appendChild(sp);
        continue;
      }
      if (n.tag === "mslot") {                       // F21: <span class="mslot" data-ref="…"> + the source text
        const sp = doc.createElement("span");
        sp.className = "mslot";
        sp.setAttribute("data-ref", String(n.ref == null ? "" : n.ref).slice(0, 1024));
        if (n.link === true) {                       // P59: a [label](local file) — the label as an attribute value (text)
          sp.setAttribute("data-link", "1");
          sp.setAttribute("data-label", String(n.label == null ? "" : n.label).slice(0, 200));
        }
        toDOM(n.children, doc, sp, budget);
        parent.appendChild(sp);
        continue;
      }
      if (!TAGS.has(n.tag)) continue;
      // An <a> whose href does not pass is never created: it becomes a <span>.
      const href = n.tag === "a" ? safeHref(String((n.attrs || {}).href)) : null;
      const tag = n.tag === "a" && !href ? "span" : n.tag;
      const el = doc.createElement(tag); el.setAttribute('data-aj-owner', 'aj-prose');
      const allowed = ATTRS[tag] || {};
      for (const [k, v] of Object.entries(n.attrs || {})) {
        const ok = allowed[k] && allowed[k](String(v));
        if (ok) el.setAttribute(k, ok);
      }
      if (tag === "a") { el.setAttribute("target", "_blank"); el.setAttribute("rel", "noopener noreferrer"); }
      // P154: inline `code` (a code block's <code> is made in codeBlock) — one click copies it; P292: through copycode.js
      // (data-cc="bare": no icon inside the reply's prose, the shade flashes, relay.js says 「已拷贝」 on cc:copied).
      if (tag === "code") { el.className = "icode"; if (!budget.inLink) { el.tabIndex = 0; el.setAttribute("role", "button"); } el.setAttribute("title", LABELS.tapCopy); el.setAttribute("data-cc", "bare"); }
      if (n.tag === "table") {
        const scroll = doc.createElement("div");
        scroll.className = "tablewrap";
        scroll.appendChild(el);
        parent.appendChild(scroll);
      } else parent.appendChild(el);
      const wasInLink = budget.inLink;
      if (tag === "a") budget.inLink = true;
      if (n.children) toDOM(n.children, doc, el, budget);
      budget.inLink = wasInLink;
      if (tag === "a") {                             // P33-C08: the real destination, when the words say something else
        const where = shownTarget(href, el.textContent);
        if (where) {
          const h = doc.createElement("span");
          h.className = "lhost";
          h.textContent = " (" + where + ")";
          parent.appendChild(h);
        }
      }
    }
    return parent;
  }

  // ------------------------------------------------------------------ copy
  // navigator.clipboard only exists in a secure context: the tunnel (HTTPS) has
  // it, a phone on the LAN over plain http does not. The fallback is the old
  // hidden-textarea + execCommand("copy"), which still works on both engines
  // inside a user gesture. Resolves true/false; never throws.
  function legacyCopy(t, doc) {
    doc = doc || document;
    const ta = doc.createElement("textarea"); ta.setAttribute('data-aj-owner', 'aj-prose');
    ta.value = t;
    ta.setAttribute("readonly", "");
    ta.style.cssText = "position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;font-size:16px";
    doc.body.appendChild(ta);
    const sel = doc.getSelection && doc.getSelection();
    const prev = sel && sel.rangeCount ? sel.getRangeAt(0) : null;
    let ok = false;
    try {
      ta.focus({ preventScroll: true });
      ta.select();
      ta.setSelectionRange(0, t.length);            // iOS ignores select() alone
      ok = !!doc.execCommand("copy");
    } catch (_) { ok = false; }
    ta.remove();
    if (prev && sel) { try { sel.removeAllRanges(); sel.addRange(prev); } catch (_) {} }
    return ok;
  }

  async function copyText(t, nav, doc) {
    nav = nav || (typeof navigator !== "undefined" ? navigator : {});
    if (nav.clipboard && typeof nav.clipboard.writeText === "function") {
      try { await nav.clipboard.writeText(t); return true; } catch (_) { /* fall through */ }
    }
    return legacyCopy(t, doc);
  }

  root.RelayMD = { stream, parse, parseInline: (s) => { linkWork = 0; cellBudget = MAX_CELLS; clearCodeCache(); const out = parseInline(s); clearCodeCache(); return out; }, toDOM, safeHref, mailHref, localRef, replyRef, replyCmd, REPLY_MAX, HIDDEN, unseen, shownTarget, copyText, legacyCopy, LABELS,
    LIMITS: { MAX_INPUT, MAX_COLS, MAX_ROWS, MAX_CELLS, MAX_NODES, MAX_CODE_HL, MAX_TEX, MAX_MERMAID } };
})(MOD);
export const RelayMD = MOD.RelayMD;
export default RelayMD;
