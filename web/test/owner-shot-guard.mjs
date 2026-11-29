// Owner-shot guard (0.30.84). The owner reads our screenshots, so a capture fails when sample data in the picture uses
// a placeholder word ("Fixture", "example.com", "Lorem", ...) instead of readable sample names (Telegram, 王小明, Acme Studio).
// One guard for every capture path:
//   - CDP clients (web/test/browser.mjs, tests/lib/browser.mjs) wrap `send` with withShotGuard(): every
//     Page.captureScreenshot first reads the visible text inside the capture area.
//   - Playwright scripts wrap the module once with guardPlaywright(require('playwright')): page / locator / element
//     screenshot() runs the same check first.
// Scanned: rendered text nodes inside the capture area, input/textarea values (placeholder attribute while empty),
// select labels, alt text of images that did not load, document.title. Product wording is not exempt by default:
// PRODUCT_TEXT lists the exact product input hints that legitimately contain a matched word (checked against i18n by the gate).
// AJ_SHOT_GUARD_AUDIT=<file> (inventory runs only, never in a gate) appends each hit as a JSON line and lets the capture go on.
import { appendFileSync } from 'node:fs';

const WORDS = ['fixtures?', 'lorem', 'ipsum', 'placeholder', 'dummy', 'foo', 'foobar', 'bar', 'test-host'];
const SUBSTRINGS = ['example.test', 'example.com', 'example.org', 'example.net'];
// "bar" is ordinary English in product text ("tap the bar above the message box", "bar chart"); it is a placeholder
// only when it stands alone as a name.
const BAR_BEFORE = /(?:^|[^A-Za-z])(?:the|a|this|that|status|address|menu|progress|tab|tool|title|side|search|nav|navigation|scroll|top|bottom|input|reply|action|app|task|toolbar|grab|drag)\s+$/i;
const BAR_AFTER = /^\s*(?:chart|charts|graph|graphs|above|below|at|on|or line|\/\s*line)\b/i;
// Exact product input hints (the placeholder attribute of an empty field) that contain a matched word. Only placeholder
// entries are exempt: the same string as rendered text still fails. The gate checks each one against product i18n.
export const PRODUCT_TEXT = new Set([
  'agent@example.com',   // web/i18n/web.en.json mail.addrPh: address-format hint of the mail form (RFC 2606 domain)
  'you@example.com',     // dashboard/public/i18n.js signin.email_ph: sign-in e-mail hint (zh + en)
]);

const wordRe = new RegExp(`(?<![A-Za-z0-9])(${WORDS.join('|')})(?![A-Za-z0-9])`, 'gi');   // _ and - separate words: QA_PLACEHOLDER, fixture-a
const camelRe = /(?<![A-Za-z0-9])(Fixture|Dummy|Placeholder|Lorem)(?=[A-Z0-9])/g;   // FixtureHost, DummyChannel2
// any other reserved-looking example domain: example.cn, mail.example (lower-case TLD, so "For example.Then" is prose)
const exampleRe = /(?<![A-Za-z0-9_-])[Ee]xample\.[a-z]{2,}(?![A-Za-z0-9_])|(?<=[A-Za-z0-9-])\.example(?!\.?[A-Za-z0-9_-])/g;

/** Pure check. entries: [{text, where}] → [{word, where, text}] (text = a short excerpt around the hit). */
export function findPlaceholders(entries) {
  const hits = [];
  for (const { text, where } of entries) {
    if (typeof text !== 'string' || !text.trim() || (PRODUCT_TEXT.has(text.trim()) && /\[placeholder\]$/.test(where))) continue;
    const add = (word, i) => hits.push({ word, where, text: excerpt(text, i, word.length) });
    const low = text.toLowerCase();
    for (const s of SUBSTRINGS) for (let i = low.indexOf(s); i >= 0; i = low.indexOf(s, i + 1)) add(text.slice(i, i + s.length), i);
    exampleRe.lastIndex = 0;
    for (let m; (m = exampleRe.exec(text));) if (!SUBSTRINGS.some((s) => low.startsWith(s, m.index))) add(m[0], m.index);
    for (const re of [wordRe, camelRe]) {
      re.lastIndex = 0;
      for (let m; (m = re.exec(text));) {
        const w = m[1];
        if (w.toLowerCase() === 'bar' && (BAR_BEFORE.test(text.slice(0, m.index)) || BAR_AFTER.test(text.slice(m.index + 3)))) continue;
        if (re === wordRe || !hits.some((h) => h.where === where && h.word.toLowerCase() === w.toLowerCase())) add(w, m.index);
      }
    }
  }
  return hits;
}
function excerpt(t, i, n) { const a = Math.max(0, i - 24), b = Math.min(t.length, i + n + 24); return (a ? '…' : '') + t.slice(a, b).replace(/\s+/g, ' ') + (b < t.length ? '…' : ''); }

/** Runs in the page (self-contained: Playwright serialises it, CDP evaluates its source; no eval, so CSP is no obstacle).
 *  arg: an Element (element screenshot) or {area: {x, y, width, height} in document coordinates | null = whole document,
 *  viewport: true = the current viewport}. Returns [{text, where}]. */
export function collectVisibleText(arg) {
  const root = arg && arg.nodeType === 1 ? arg : null;
  const area = root ? null : arg?.viewport ? { x: scrollX, y: scrollY, width: innerWidth, height: innerHeight } : (arg?.area || null);
  const out = [];
  const sx = window.scrollX, sy = window.scrollY;
  const hit = (r) => r.width > 0 && r.height > 0 && (!area || (r.right + sx > area.x && r.left + sx < area.x + area.width && r.bottom + sy > area.y && r.top + sy < area.y + area.height));
  const shown = (el) => {
    if (!el || !el.isConnected) return false;
    if (el.checkVisibility) return el.checkVisibility({ opacityProperty: true, visibilityProperty: true, contentVisibilityAuto: true });
    for (let e = el; e && e.nodeType === 1; e = e.parentElement || e.getRootNode?.().host) { const s = getComputedStyle(e); if (s.display === 'none' || s.visibility === 'hidden' || s.opacity === '0') return false; }
    return true;
  };
  const sel = (el) => {
    const part = (e) => e.localName + (e.id ? '#' + e.id : '') + (typeof e.className === 'string' && e.className.trim() ? '.' + e.className.trim().split(/\s+/).slice(0, 2).join('.') : '');
    const parts = []; for (let e = el; e && e.nodeType === 1 && parts.length < 3; e = e.parentElement) { parts.unshift(part(e)); if (e.id) break; }
    return parts.join(' > ');
  };
  const range = document.createRange();
  const walk = (node) => {
    const tw = document.createTreeWalker(node, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
    for (let n = tw.currentNode; n; n = tw.nextNode()) {
      if (n.nodeType === 3) {
        const p = n.parentElement;
        if (!n.data.trim() || !p || /^(script|style|noscript|template|option|title)$/i.test(p.localName) || !shown(p)) continue;
        range.selectNodeContents(n);
        if ([...range.getClientRects()].some(hit)) out.push({ text: n.data, where: sel(p) });
        continue;
      }
      const el = n;
      if (el.shadowRoot) walk(el.shadowRoot);
      if (/^(input|textarea|select|img)$/i.test(el.localName) && shown(el) && hit(el.getBoundingClientRect())) {
        if (el.localName === 'img') { if (el.alt && (!el.complete || !el.naturalWidth)) out.push({ text: el.alt, where: sel(el) + '[alt]' }); continue; }
        if (el.localName === 'select') { const o = el.selectedOptions?.[0]; if (o) out.push({ text: o.label || o.text, where: sel(el) }); continue; }
        if (el.type === 'password' || el.type === 'hidden') continue;
        if (/^(button|submit|reset)$/i.test(el.type)) { if (el.value) out.push({ text: el.value, where: sel(el) }); continue; }
        if (el.value) out.push({ text: el.value, where: sel(el) + '[value]' });
        else if (el.placeholder) out.push({ text: el.placeholder, where: sel(el) + '[placeholder]' });
      }
    }
  };
  walk(root || document.documentElement);
  if (!root && document.title) out.push({ text: document.title, where: 'title' });
  return out;
}

function fail(hits, how) {
  const audit = process.env.AJ_SHOT_GUARD_AUDIT;
  if (audit) { appendFileSync(audit, JSON.stringify({ script: process.argv[1], how, hits }) + '\n'); return; }
  const list = hits.slice(0, 8).map((h) => `"${h.word}" in ${h.where}: ${JSON.stringify(h.text)}`).join('; ');
  const e = new Error(`owner-shot guard: placeholder word visible in the capture (${how}) — use readable sample names (Telegram, 王小明, Acme Studio): ${list}${hits.length > 8 ? ` (+${hits.length - 8} more)` : ''}`);
  e.code = 'OWNER_SHOT_PLACEHOLDER'; e.hits = hits;
  throw e;
}

/** CDP: wrap a raw `send(method, params)`; Page.captureScreenshot is checked first (same session, Runtime.evaluate). */
export function withShotGuard(send) {
  return async (method, params = {}) => {
    if (method === 'Page.captureScreenshot') await checkCdp(send, params);
    return send(method, params);
  };
}
async function checkCdp(send, params) {
  // No clip → the viewport, unless captureBeyondViewport (whole document).
  const area = params.clip ? { x: params.clip.x, y: params.clip.y, width: params.clip.width, height: params.clip.height } : null;
  const expr = `(${collectVisibleText})(${JSON.stringify({ area, viewport: !area && !params.captureBeyondViewport })})`;
  const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true });
  if (r.exceptionDetails) throw new Error('owner-shot guard: could not read the page: ' + (r.exceptionDetails.exception?.description || r.exceptionDetails.text));
  const hits = findPlaceholders(r.result.value || []);
  if (hits.length) fail(hits, 'Page.captureScreenshot');
}

/** Playwright: patch the module once (chromium / webkit / firefox launchers); returns the same module. */
export function guardPlaywright(pw) {
  for (const type of [pw.chromium, pw.webkit, pw.firefox].filter(Boolean)) patchBrowserType(Object.getPrototypeOf(type));
  return pw;
}
/** Playwright: guard an existing page (and with it every page / locator / element handle of that library copy). */
export function guardPage(page) { patchPage(page); return page; }

const PATCHED = Symbol.for('agentj.ownerShotGuard');
function once(proto, name, wrap) {
  if (!proto || typeof proto[name] !== 'function' || proto[name][PATCHED]) return;
  const orig = proto[name]; const f = wrap(orig); f[PATCHED] = true; proto[name] = f;
}
function patchBrowserType(proto) {
  for (const m of ['launch', 'connect', 'connectOverCDP']) once(proto, m, (orig) => async function (...a) { const b = await orig.apply(this, a); patchBrowser(b); return b; });
  once(proto, 'launchPersistentContext', (orig) => async function (...a) { const c = await orig.apply(this, a); patchContext(c); return c; });
}
function patchBrowser(b) {
  const proto = Object.getPrototypeOf(b);
  once(proto, 'newContext', (orig) => async function (...a) { const c = await orig.apply(this, a); patchContext(c); return c; });
  once(proto, 'newPage', (orig) => async function (...a) { const p = await orig.apply(this, a); patchPage(p); return p; });
  for (const c of b.contexts?.() || []) patchContext(c);
}
function patchContext(c) {
  once(Object.getPrototypeOf(c), 'newPage', (orig) => async function (...a) { const p = await orig.apply(this, a); patchPage(p); return p; });
  c.pages().forEach(patchPage); c.on('page', patchPage);
}
function patchPage(page) {
  const proto = Object.getPrototypeOf(page);
  if (proto.screenshot?.[PATCHED]) return;
  once(proto, 'screenshot', (orig) => async function (opts = {}) {
    const area = opts.clip ? { ...opts.clip } : null;
    const items = await this.evaluate(collectVisibleText, { area, viewport: !area && !opts.fullPage });
    const hits = findPlaceholders(items); if (hits.length) fail(hits, 'page.screenshot');
    return orig.call(this, opts);
  });
  const elementShot = (orig) => async function (opts = {}) {
    const items = await this.evaluate(collectVisibleText);
    const hits = findPlaceholders(items); if (hits.length) fail(hits, 'element.screenshot');
    return orig.call(this, opts);
  };
  once(Object.getPrototypeOf(page.locator('html')), 'screenshot', elementShot);
  page.$('html').then((h) => { if (h) once(Object.getPrototypeOf(h), 'screenshot', elementShot); }).catch(() => {});
}
