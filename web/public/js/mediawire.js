// The wire side of media out (PROTOCOL §13, F21): the limits, the sanitiser of a page's `media` / `media_skip`, the
// slot ↔ item match and the HTML preview frame's attributes. Pure (no DOM, no session, no strings), so snap.js can use it
// and Node can test it; media.js does the fetching and the rendering.
export const CHUNK = 45056;
export const WINDOW = 8;
export const EAGER = 1024 * 1024;            // pictures up to this size load with the page
export const LRU_MAX = 64 * 1024 * 1024;
export const MAX_ITEMS = 24;                 // P194: = the host's per-page cap (a gallery reply is one page)
const MIB = 1024 * 1024;
export const CAPS = { image: 10 * MIB, audio: 25 * MIB, video: 50 * MIB, pdf: 25 * MIB, html: 4 * MIB, file: 25 * MIB };
export const WHYS = ['failed', 'too_big', 'outside', 'secret', 'type', 'gone', 'masked', 'too_many',   // P194: masked / too_many
  'private', 'key_file', 'key_content', 'key_card'];   // P211: agentj's folder (others) · credential file · real key · pickup card
export const HTML_CSP = "default-src 'none'; script-src 'none'; connect-src 'none'; img-src data:; style-src 'unsafe-inline'; form-action 'none'; base-uri 'none'";   // no network at all
/** P273: no scrollbar drawn inside a preview frame either (app.css can't reach into srcdoc); it still scrolls. */
export const FRAME_NOBAR = '<style>html,body,*{scrollbar-width:none}::-webkit-scrollbar{display:none;width:0;height:0}</style>';

const ID22 = /^[A-Za-z0-9_-]{22}$/;
const MIME = /^[a-z0-9.+-]{1,40}\/[a-z0-9.+-]{1,80}$/i;
const base = (s) => String(s).split(/[/\\]/).filter(Boolean).pop() || '';
const NAME_MAX = 128;

export function fileNameParts(name) {
  const dot = name.lastIndexOf('.');
  const hasSuffix = dot > 0 && dot < name.length - 1 && name.length - dot < NAME_MAX;
  return hasSuffix ? [name.slice(0, dot), name.slice(dot)] : [name, ''];
}

function cardName(value) {
  const name = base(value);
  if (name.length <= NAME_MAX) return name;
  const [stem, suffix] = fileNameParts(name);
  const prefix = stem.slice(0, NAME_MAX - suffix.length).replace(/[\uD800-\uDBFF]$/, '');
  return prefix + suffix;
}

function privateOffer(d,bytes){
  if(!d||!/^[0-9a-f]{32}$/.test(d.id)||!/^[A-Za-z0-9_-]{22}$/.test(d.seat)
    ||!Number.isSafeInteger(d.bytes)||d.bytes!==bytes||!Number.isInteger(d.expires))return null;
  if(d.transport!==undefined&&(d.transport!=='https1'||d.chunk_size!==65536||!/^[0-9a-f]{64}$/.test(d.sha256)))return null;
  return {id:d.id,seat:d.seat,bytes:d.bytes,expires:d.expires,
    ...(d.transport==='https1'?{transport:'https1',chunk_size:65536,sha256:d.sha256,mime:MIME.test(d.mime||'')?d.mime:'application/octet-stream',expires_at:d.expires}:{}),
    ...(/^\/[a-z2-7]{8}\/#file=[0-9a-f]{32}$/.test(d.locator)&&d.locator.endsWith(d.id)?{locator:d.locator}:{})};
}

/** The wire's media / media_skip of a turn → safe plain objects (unknown kinds, bad ids, over-cap sizes dropped). */
export function sanitize(t) {
  const media = (Array.isArray(t && t.media) ? t.media : []).filter((m) => m && typeof m === 'object'
    && ID22.test(m.mid) && typeof m.name === 'string' && typeof m.mime === 'string' && MIME.test(m.mime)
    && Object.hasOwn(CAPS, m.kind) && Number.isInteger(m.bytes) && m.bytes > 0 && m.bytes <= CAPS[m.kind]
    && typeof m.sha256 === 'string' && /^[0-9a-f]{64}$/.test(m.sha256)).slice(0, MAX_ITEMS)
    .map((m) => ({ mid: m.mid, name: cardName(m.name) || m.kind, mime: m.mime.toLowerCase(), kind: m.kind, bytes: m.bytes,
      sha256: m.sha256, ref: typeof m.ref === 'string' ? m.ref.slice(0, 512) : '',
      ...(privateOffer(m.download,m.bytes)&&(!m.download.sha256||m.download.sha256===m.sha256)?{download:privateOffer(m.download,m.bytes)}:{}) }));
  const skip = (Array.isArray(t && t.media_skip) ? t.media_skip : []).filter((s) => s && typeof s.name === 'string' && WHYS.includes(s.why))
    .slice(0, MAX_ITEMS * 2).map((s) => ({ name: cardName(s.name), why: s.why, bytes: Number.isInteger(s.bytes) && s.bytes > 0 ? s.bytes : 0,
      ...(typeof s.ref === 'string' && s.ref.length <= 1024 ? {ref: s.ref} : {}),
      ...(s.why === 'too_big' && Number.isSafeInteger(s.max_bytes) && s.max_bytes > 0
        && (s.scope === 'file' || (s.scope === 'page' && Number.isSafeInteger(s.used_bytes) && s.used_bytes >= 0))
        ? {scope: s.scope, max_bytes: s.max_bytes, ...(s.scope === 'page' ? {used_bytes: s.used_bytes} : {})} : {}),
      ...(privateOffer(s.download,s.bytes)?{download:privateOffer(s.download,s.bytes)}:{}),
      // P424 #142: where a key-like refusal is — the line and a two-character masked hint (never the text)
      ...(Number.isInteger(s.line) && s.line > 0 && s.line < 1e8 && typeof s.hint === 'string' && s.hint.length <= 4 ? { line: s.line, hint: s.hint } : {}) }));
  return { media, skip };
}

/** The attributes of the HTML preview frame — the whole policy in one place (unit-tested). */
export function sandboxAttrs() {
  return { sandbox: '', referrerpolicy: 'no-referrer', csp: HTML_CSP, allow: '', loading: 'eager' };
}
/** A reference as md.js / the computer wrote it → the comparable form (no <>, no backslash escapes, no ./). */
export function normRef(r) {
  let s = String(r || '').trim();
  if (s.startsWith('<') && s.endsWith('>')) s = s.slice(1, -1).trim();
  s = s.replace(/\\([!-/:-@[-`{-~])/g, '$1');
  if (/^file:\/\//i.test(s)) { try { s = decodeURIComponent(new URL(s).pathname); } catch { /* as it is */ } }
  return s.replace(/^\.\//, '');
}
/** Recognize published built-in locations. The host still decides what can be shared. */
export function internalMediaRef(ref) {
  const parts = [];
  for (const part of normRef(ref).replaceAll('\\', '/').toLowerCase().split('/')) {
    if (!part || part === '.') continue;
    if (part === '..' && parts.length && parts.at(-1) !== '..') parts.pop();
    else parts.push(part);
  }
  const path = parts.join('/');
  if (/(?:^|\/)(?:agentjarvis\/host|site-packages|dist-packages)\/agentj(?:\/|$)/.test(path)) return true;
  if (/(?:^|\/)(?:\.(?:claude|codex|agents)|\.config\/opencode)\/skills\/(?:agentj-[a-z0-9-]+|feedback-to-agentj-father)(?:\/|$)/.test(path)) return true;
  return /(?:^|\/)\.local\/state\/(?:agentj|agentjarvis-alpha)(?:\/|$)/.test(path)
    && !/\/generated_images\/[^/]+\/[^/]+\.(?:png|jpe?g|gif|webp|svg)$/.test(path);
}
/** Which item an inline slot (md.js `![](ref)`) shows: the same reference, else the only item with that file name. */
export function matchSlot(ref, items, used = new Set()) {
  const r = normRef(ref);
  const free = items.filter((m) => !used.has(m.mid));
  const same = free.find((m) => normRef(m.ref) === r);
  if (same) return same;
  const byName = free.filter((m) => m.name === base(r));
  return byName.length === 1 ? byName[0] : null;
}
/** P59 (ADR-A164): where each item and skip note of a page goes. refs = the data-ref of every slot in reading order (md.js
 *  `![](local)` and `[label](local)`). → { at: per slot {mid} | {skip: <index into skips>} | null (keep the source text),
 *  rest: the items no slot shows (the strip under the words), restSkips: the skip notes no slot shows }.
 *  Order of preference: the same reference, then the only item with that file name (two items of one name: no guess), then an item another slot already
 *  shows (the reply wrote it twice: shown twice, where it was written), then a refusal of that file name (its one-line note
 *  in place of the Markdown). Nothing is guessed when two items share a name. */
export function placeSlots(refs, items, skips = []) {
  const at = refs.map(() => null), used = new Set(), usedSkip = new Set();
  const rs = refs.map(normRef);
  rs.forEach((r, i) => {
    const m = items.find((x) => !used.has(x.mid) && normRef(x.ref) === r);
    if (m) { at[i] = { mid: m.mid }; used.add(m.mid); return; }
    // A directory may be delivered as a differently named ZIP. Keep an exact refusal or private
    // offer on its own link, ahead of unrelated items that happen to share its basename.
    const k = r ? skips.findIndex(s => s.ref && normRef(s.ref) === r) : -1;
    if (k >= 0) { at[i] = { skip: k }; usedSkip.add(k); }
  });
  const byName = (r) => { const n = base(r), all = n ? items.filter((x) => x.name === n) : []; return all.length === 1 ? all[0] : null; };
  rs.forEach((r, i) => {
    if (at[i]) return;
    const m = byName(r);
    if (m && !used.has(m.mid)) { at[i] = { mid: m.mid }; used.add(m.mid); }
  });
  rs.forEach((r, i) => {
    if (at[i]) return;
    const m = items.find((x) => normRef(x.ref) === r) || byName(r);
    if (m) { at[i] = { mid: m.mid }; return; }
    const n = base(r);
    if (!n) return;
    let k = skips.findIndex((s, j) => !s.ref && !usedSkip.has(j) && s.name === n);
    if (k < 0) k = skips.findIndex((s) => !s.ref && s.name === n);
    if (k >= 0) { at[i] = { skip: k }; usedSkip.add(k); }
  });
  return { at, rest: items.filter((m) => !used.has(m.mid)), restSkips: skips.filter((_, j) => !usedSkip.has(j)) };
}
// ---------------------------------------------------------------- numbered pieces of one file
/** The host's own piece sizes (attachment_rescue.py): private downloads, and stored copies when no download slot is free. */
export const PIECE_BYTES = { private: 100_000_000, inline: CAPS.file };
const PIECE = /^(.+)\.(\d{3})$/s;
/** Pieces of one file → one entry {name, bytes, parts: [piece, …]} among the skips, where the file's own size refusal was.
 *  Works on what every host already sends: neighbours named .001, .002 … of exactly the host's piece size, the last one
 *  shorter or the sum equal to the refused file. Anything less certain stays as it came: a wrong join would be a broken file. */
export function joinParts(items, skips) {
  const runs = (list, size, ok) => {
    const out = [], stems = list.map((x) => PIECE.exec(x.name));
    for (let i = 0; i < list.length; i++) {
      const stem = stems[i]?.[1];
      if (!stem || stems[i][2] !== '001') continue;
      let n = 1;
      while (stems[i + n]?.[1] === stem && Number(stems[i + n][2]) === n + 1) n++;
      const parts = list.slice(i, i + n), last = parts.at(-1);
      if (n < 2 || stems.filter((m) => m?.[1] === stem).length !== n || !parts.every((x) => ok(x, parts[0]))
        || !parts.slice(0, -1).every((x) => x.bytes === size) || last.bytes > size) continue;
      out.push({ stem, parts, bytes: parts.reduce((sum, x) => sum + x.bytes, 0), closed: last.bytes < size });
    }
    return out;
  };
  const joined = new Map(), gone = new Set();
  for (const r of runs(skips, PIECE_BYTES.private, (x, first) => x.download?.transport === 'https1' && x.download.seat === first.download?.seat)) {
    // The host cuts a long name to fit the number, and puts the folder in front when two files share a name.
    const own = skips.filter((s) => s.why === 'too_big' && !s.download && (s.name === r.stem
      || (r.stem.length >= NAME_MAX - 5 && s.name.startsWith(r.stem))
      || (r.stem.endsWith('-' + s.name) && normRef(s.ref).replace(/[/\\]/g, '-').endsWith(r.stem))));
    const whole = own.filter((s) => s.bytes === r.bytes);
    if (own.length ? whole.length !== 1 || joined.has(whole[0]) : !r.closed) continue;
    const from = whole[0] || r.parts[0];
    joined.set(from, { ...whole[0], name: from !== r.parts[0] && from.name.startsWith(r.stem) ? from.name : r.stem, why: 'too_big', bytes: r.bytes, parts: r.parts });
    for (const x of r.parts) if (x !== from) gone.add(x);
  }
  const stored = runs(items, PIECE_BYTES.inline, (x, first) => x.kind === 'file' && x.mime === 'application/octet-stream' && x.ref === first.ref)
    .filter((r) => r.closed);
  const used = new Set(stored.flatMap((r) => r.parts));
  return {
    items: items.filter((x) => !used.has(x)),
    skips: [...skips.filter((x) => !gone.has(x)).map((x) => joined.get(x) || x),
      ...stored.map((r) => ({ name: r.stem, why: 'too_big', bytes: r.bytes, ...(r.parts[0].ref ? { ref: r.parts[0].ref } : {}), parts: r.parts }))],
  };
}
/** Words between two files that are only a separator: 「 · 」, 「、」, 「 | 」, 「，」 … (a bracket or quote is never one). */
export const onlySeparator = (text) => /^[\s·•・‧∙⋅|｜/／、，,;；:：.。\-–—]*$/.test(text);

/** Blob type: QuickTime H.264 plays as MP4 on both engines; everything else as the computer typed it. */
export const blobType = (m) => (m.mime === 'video/quicktime' ? 'video/mp4' : m.mime);

// ---------------------------------------------------------------- P183: auto-load + preview routing (pure)
/** Auto-load ceilings: pictures and PDFs up to 5 MiB, everything else up to 2 MiB load by themselves once on screen. */
export const AUTO_MAX = { image: 5 * MIB, pdf: 5 * MIB, audio: 2 * MIB, video: 2 * MIB, html: 2 * MIB, file: 2 * MIB };
/** net = {saveData, type, effectiveType} (navigator.connection, or {} where the browser has none, e.g. iOS Safari).
 *  → true when this item should be fetched as soon as its card scrolls into view. Data saver, a cellular link or a 2G-class
 *  link: never (a tap still loads it). */
export function autoLoad(m, net = {}) {
  if (!m || !Object.hasOwn(AUTO_MAX, m.kind)) return false;
  if (net.saveData === true || net.type === 'cellular' || /(^|-)2g$/.test(String(net.effectiveType || ''))) return false;
  return m.bytes <= AUTO_MAX[m.kind];
}
const ext = (name) => { const s = String(name || '').toLowerCase(), i = s.lastIndexOf('.'); return i > 0 ? s.slice(i + 1) : ''; };
// file extension → highlight.js language (the common bundle's names)
const CODE = { js: 'javascript', mjs: 'javascript', cjs: 'javascript', ts: 'typescript', tsx: 'typescript', jsx: 'javascript',
  py: 'python', rb: 'ruby', go: 'go', rs: 'rust', java: 'java', kt: 'kotlin', swift: 'swift', c: 'c', h: 'c', cc: 'cpp', cpp: 'cpp',
  hpp: 'cpp', cs: 'csharp', php: 'php', sh: 'bash', bash: 'bash', zsh: 'bash', sql: 'sql', css: 'css', scss: 'scss', less: 'less',
  json: 'json', jsonl: 'json', xml: 'xml', svg: 'xml', yaml: 'yaml', yml: 'yaml', toml: 'ini', ini: 'ini', lua: 'lua', r: 'r',
  pl: 'perl', diff: 'diff', patch: 'diff', makefile: 'makefile', dockerfile: 'dockerfile' };
export const codeLang = (name) => CODE[ext(name)] || '';
const TEXT_MIME = /^(?:text\/|application\/(?:json|xml|yaml|toml|x-yaml|javascript|x-sh|sql)\b)/;
/** How the full-screen preview shows an item:
 *  image | pdf | audio | video | html | markdown | table (csv / tsv) | code (a known language) | text | sheet (xlsx / ods) |
 *  docx | none (pptx, odt, epub, zip, gz, anything else: say so and offer the download). */
export function previewKind(m) {
  if (!m) return 'none';
  if (['image', 'pdf', 'audio', 'video', 'html'].includes(m.kind)) return m.kind;
  const e = ext(m.name), mime = String(m.mime || '');
  if (e === 'md' || e === 'markdown' || mime === 'text/markdown') return 'markdown';
  if (e === 'csv' || e === 'tsv' || mime === 'text/csv' || mime === 'text/tab-separated-values') return 'table';
  if (e === 'xlsx' || e === 'xlsm' || e === 'xls' || e === 'ods' || /spreadsheetml|opendocument\.spreadsheet|ms-excel/.test(mime)) return 'sheet';
  if (e === 'docx' || /wordprocessingml/.test(mime)) return 'docx';
  if (codeLang(m.name)) return 'code';
  if (TEXT_MIME.test(mime) || ['txt', 'log', 'text'].includes(e)) return 'text';
  return 'none';
}
/** Preview limits: text shown up to TEXT_MAX bytes (the rest: "download for the whole file"), tables up to ROWS × COLS. */
export const PREVIEW = { TEXT_MAX: 2 * MIB, ROWS: 2000, COLS: 60, CELL: 2000, PDF_PAGES: 300 };
/** CSV / TSV (RFC 4180 quoting, CRLF / LF) → rows of strings, capped. → {rows, more} (more: rows or columns were cut). */
export function parseDelimited(text, sep = ',', lim = PREVIEW) {
  const rows = [];
  let row = [], cell = '', q = false, more = false, i = 0;
  const s = String(text || '').replace(/^﻿/, '');
  const push = () => { if (row.length < lim.COLS) row.push(cell.length > lim.CELL ? cell.slice(0, lim.CELL) + '…' : cell); else more = true; cell = ''; };
  const end = () => { push(); rows.push(row); row = []; };
  for (; i < s.length; i++) {
    const c = s[i];
    if (q) {
      if (c === '"') { if (s[i + 1] === '"') { cell += '"'; i++; } else q = false; }
      else cell += c;
      continue;
    }
    if (c === '"' && cell === '') { q = true; continue; }
    if (c === sep) { push(); continue; }
    if (c === '\r' && s[i + 1] === '\n') continue;
    if (c === '\n' || c === '\r') { end(); if (rows.length >= lim.ROWS) { more = i + 1 < s.length; break; } continue; }
    cell += c;
  }
  if (rows.length < lim.ROWS && (cell !== '' || row.length)) end();
  return { rows, more };
}
