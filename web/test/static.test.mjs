// Static + Worker checks for the web client. Run: node --test web/test/*.test.mjs
import { test } from 'node:test';
import { createHash } from 'node:crypto';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative, sep } from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { existsSync } from 'node:fs';
import { PUBLIC_DIR, PROTOCOL_DIR, PROTO_FILES, I18N_DIR, HAVE_BRAND, sourceFiles, manifest, dictionaries, i18nModule, syncHtml } from '../build.mjs';
// agentjarvis/brand and agentjarvis/i18n exist in the monorepo only; the public export ships web/ alone (then the checks
// that need them are skipped, everything else still runs on the shipped copies)
const POLISH = fileURLToPath(new URL('../../i18n/polish.py', import.meta.url));
const GLOSSARY_FILE = fileURLToPath(new URL('../../i18n/glossary.json', import.meta.url));
import {checkedPreviewRemainder} from './inert-preview-policy.mjs';
import { handle, csp, webHeaders } from '../worker.ts';

const walk = (d) => readdirSync(d).flatMap((n) => { const p = join(d, n); return statSync(p).isDirectory() ? walk(p) : [p]; });
const files = walk(PUBLIC_DIR);
const rel = (p) => relative(PUBLIC_DIR, p).split(sep).join('/');
import {resolveDefaults} from '../tools/css-defaults.mjs';
const read = (p) => { const text=readFileSync(p,'utf8'); return String(p).endsWith('.css') ? resolveDefaults(text) : String(p).endsWith('.html') ? text.replace(/ data-aj-(?:owner|action-context)="[^"]+"/g,'') : text; };
const pub = (r) => join(PUBLIC_DIR, r);
const JS = files.filter((f) => f.endsWith('.js') || f.endsWith('.mjs'));
const APP = read(pub('app.js'));
// PROMPT-33: the page is app.js + the modules under js/ (relay's page ported). Every rule that used to look at app.js
// alone now looks at all of them (OURS) — the same rules over more code, never fewer.
const MODULES = ['api', 'blobs', 'boot', 'controls', 'md', 'push', 'relay', 'session', 'settings', 'snap', 'speak', 'store', 't', 'ui', 'wav', 'elevate', 'outbox', 'render', 'friends', 'qr', 'share', 'device-label', 'sfx', 'cues', 'shotclip', 'sendvol',
  'media', 'mediawire', 'private-files', 'preview', 'mailfwd', 'icons', 'search',   // P183: the file cards, the preview views and the mail-dialog door
  'unread', 'interactions.gen',   // P207: this device's unread mark (turn ids only) + the key table generated from interactions.json
  'version-notice', 'five-pages', 'workflow-compose',
  'toolorder', 'toolsort',   // P340: the composer buttons' order (aj.toolOrder, four ids) + its Settings row   // P240: the version check (its one metadata GET had a branch below but the file was never in this list)
  'jcards',   // P360: Agent J Cards (deck cards 6+, one card's template page, Settings → Cards)
  'termhook', 'terminal', 'termpty',   // 0.26.9 #463: + the full terminal (xterm) · P408: the web terminal's Settings row + its lazily loaded page (same rules: no storage, no import())
  'bang', 'vault', 'vaultrow', 'browser-profile-card',
  'layout-diag', 'layout-sample', 'render-diag'];   // 11-22: the layout diagnostic and its render counters are under the same storage / network rules   // P414: 「!」 lines + their result card, the PRF vault helpers, Settings → 电脑密码
const OURS_FILES = ['app.js', ...MODULES.map((m) => `js/${m}.js`)];
const OURS = OURS_FILES.map((r) => read(pub(r))).join('\n');
const HTML = read(pub('index.html'));

test('expected files ship, robots.txt disallows all', () => {
  for (const r of ['index.html', 'app.js', 'app.css', 'i18n.js', 'sw.js', 'manifest.webmanifest', 'proto/noise.js', 'proto/wire.js', 'proto/search.js', 'version.json', 'version.js',
    'robots.txt', 'favicon.ico', 'apple-touch-icon.png', 'brand/palette.css', 'brand/base.css', 'brand/lang.js', 'brand/ui.js', 'brand/account-links.js', 'brand/img/icon-192.png',
    'brand/img/icon-512.png', 'brand/img/icon-512-maskable.png', 'brand/img/logo-mark.png', 'brand/img/status/logo-working.png',
    'brand/img/status/logo-waiting.png', 'brand/img/status/logo-question.png', 'brand/img/status/logo-offline.png',
    ...OURS_FILES, 'assets/rocket-mask-128.png', 'assets/rocket-mask-256.png', 'assets/rocket-lotion.png', 'assets/rocket-whoosh.mp3',
    ...['idle', 'working', 'waiting', 'question', 'offline', 'all-done'].map((c) => `assets/cue-${c}.mp3`)]) {   // P575
    assert.ok(files.includes(pub(r)), `missing public/${r}`);
  }
  assert.equal(read(pub('robots.txt')), 'User-agent: *\nDisallow: /\n');
});

test('proto/ copies are byte-identical to protocol/', () => {
  for (const n of PROTO_FILES) assert.ok(readFileSync(pub(`proto/${n}`)).equals(readFileSync(join(PROTOCOL_DIR, n))), `proto/${n} differs — run build.mjs`);
});

test('version.json / version.js match the shipped files', () => {
  const m = JSON.parse(read(pub('version.json')));
  assert.deepEqual(m, manifest(sourceFiles()), 'version.json is stale — run build.mjs');
  // #547 private transport bundles are excluded by build.sourceFiles and never formal assets.
  // ADR-A208: .packed/ (generated before a deploy, not committed) holds other encodings of these same files; vr-cloud-web-fast-1224.test.mjs covers them.
  const shipped = files.map(rel).filter((r) => !r.startsWith('.preview/') && !r.startsWith('.packed/') && r !== 'version.json' && r !== 'version.js').sort();
  assert.deepEqual(Object.keys(m.files).sort(), shipped, 'manifest must cover every shipped file');
  assert.match(m.combined, /^[0-9a-f]{64}$/);
  assert.equal(read(pub('version.js')), `// generated by build.mjs — do not edit\nexport default ${JSON.stringify(m, null, 2)};\n`);
});

// The only absolute URLs anywhere: plain links to our own site's pages (navigation, never a resource the page loads —
// CSP default-src 'self' + connect-src = the relays enforce that too), plus — in app.js only — the new web origin the
// legacy host sends an unpaired visitor to. The relay URLs live only in the Worker CSP config (app.js pins relay HOSTS).
// (F1: the menu's 「邀请与积分」 opens the account page at its invite block — the one link with a fragment)
const SUPPORT_LINK = 'https://support.agentj.app/';   // P400: exact, no path / query / fragment
const SITE_LINK = /^https:\/\/agentj\.app\/(?:hotkeys?|(?:[a-z-]+\/)*[a-z-]*(?:#invite|#credits|#brand-kit|#approval-level)?)$/;
const MAIL_LINK = /^mailto:feedback@agentj\.app$/;   // F13 / P168: Settings → 帮助和反馈, the error / removed pages, the disconnected card (the human fallback mailbox)
const NEW_WEB_ORIGIN = 'https://m.agentj.app';
const LICENCE_TEXT = new Set(['assets/CUE-LICENSE.md', 'brand/fonts/UFL-1.0-ubuntu.txt', 'brand/fonts/OFL-1.1-lexend.txt', 'brand/fonts/README.md',
  'vendor/VERSIONS.md', 'vendor/hljs/LICENSE.txt', 'vendor/katex/LICENSE.txt', 'vendor/mermaid/LICENSE.txt',
  'vendor/pdfjs/LICENSE.txt', 'vendor/mammoth/LICENSE.txt', 'vendor/xlsx/LICENSE.txt', 'vendor/xterm/LICENSE.txt', 'vendor/xterm/addon-fit-LICENSE.txt']);   // licence texts cite their sources
// Upstream bytes, pinned: any change must be reviewed again (P57 adds highlight.js / KaTeX / mermaid, loaded lazily by
// js/render.js; every file + its source is in vendor/VERSIONS.md, re-checked by p57_render.test.mjs).
const VENDORED = {
  'vendor/jsQR.js': 'bc40c8a15196236b2314db0856f72ca0b49980cd5413b8c852a7349f5fee0859',
  'vendor/jsQR-LICENSE.txt': 'c6596eb7be8581c18be736c846fb9173b69eccf6ef94c5135893ec56bd92ba08',
  'vendor/hljs/highlight.min.js': '8ab71eb09c51f501e5e25157d9cff100e46cc29bcbfc744d0b746d451fca7f53',
  'vendor/katex/katex.min.js': '103a53763cc033bba8d175bf3f0ba597c3505c9b6747dd3f2c7bc2a6bfcc8ae7',
  'vendor/katex/katex.min.css': 'd4ab5b8ee16989b070cdb0ea24bd6ad48fc8df1b787f280f29d3ae4f959f2c00',
  'vendor/mermaid/mermaid.min.js': '6484afc32872a3aa16cac9a76ba1816a1ed4cc870a6593cc2e17757750f518b2',
  // P183: the full-screen preview's document views (js/preview.js, loaded on first 预览 of that kind)
  'vendor/pdfjs/pdf.min.mjs': 'bccc24ea711db8e44503629519904a5292d73b9daaa214bbe7cdcc282b0f4259',
  'vendor/pdfjs/pdf.worker.min.mjs': '145d2dd3ab0c86151011dba95acfa2d5336e2accd59388ea43dbee0efddaaec6',
  'vendor/mammoth/mammoth.browser.min.js': '92914a3708cfdf1e62cb553d1856a7fedab21da83d8ee82845de2f897b368cab',
  'vendor/xlsx/xlsx.core.min.js': '197255b0c278588117e45c14c1b25398562864cd9ffa9752c4b4d29f6d9bfd27',
  // 0.26.9 #463: the full web terminal (js/termpty.js, loaded on the first PTY open only)
  'vendor/xterm/xterm.mjs': 'b336ec65a086c056d4804b3d4c2347da5663d3f23c3f25be866467bd8857ad59',
  'vendor/xterm/xterm.css': '854a7c0fb70e8b1a083c16797ab827299fb18744f5ad34f227b48337e33293c6',
  'vendor/xterm/addon-fit.mjs': '2d87e1bddc73be9111de8beee5370c3bb7aac9c94e18e6f245f02ca741ef1769',
};
// P183: mammoth bundles underscore, whose _.template builds a `new Function` — mammoth's convertToHtml never calls it, and
// CSP script-src 'self' (no 'unsafe-eval') would refuse it anyway. Exactly this many, nowhere else.
const UPSTREAM_NEW_FUNCTION = { 'vendor/mammoth/mammoth.browser.min.js': 1 };
test('no URLs to anywhere in shipped files except links to agentj.app pages', () => {
  for (const f of files) {
    const s = read(f);
    let wordingFile = rel(f);
    if (/^js\/locale-(en|zh)\.[a-f0-9]{64}\.js$/.test(wordingFile)) {
      assert.equal(createHash('sha256').update(s).digest('hex'), wordingFile.split('.')[1]);
      const literal = /^export default (\{[^\n]*\});\n$/.exec(s);
      assert.ok(literal && Object.values(JSON.parse(literal[1])).every(v => typeof v === 'string'), 'locale module has only dictionary text');
      wordingFile = 'i18n.js';
    }
    const vendored = VENDORED;
    // License URLs in these immutable upstream bytes are attribution, not requests.
    // Any changed bytes must be reviewed again; the live browser gate checks zero off-site traffic.
    if (vendored[rel(f)]) assert.equal(createHash('sha256').update(readFileSync(f)).digest('hex'), vendored[rel(f)]);
    if (!LICENCE_TEXT.has(rel(f)) && !vendored[rel(f)]) {
      for (const m of s.matchAll(/\b(?:https?|wss?):\/\/[^\s"'<>)`]*/gi)) {
        if (rel(f) === 'app.js' && m[0] === NEW_WEB_ORIGIN) continue;
        // 0.16 (§17.1): the friend share link is text the owner copies / shows as a QR, and the SVG namespace is a name —
        // neither is ever requested (the browser gate still checks zero off-site traffic)
        if (rel(f) === 'proto/wire.js' && m[0] === 'https://m.agentj.app/friends#add=') continue;
        // ADR-A177: a compact pairing link with an empty relay field means our relay (the page still only connects where
        // allowRelay + CSP connect-src allow)
        if (rel(f) === 'proto/wire.js' && m[0] === 'wss://relay.agentj.app') continue;
        // P190 (§27): a reverse pairing code is text a new page shows as a QR; the page never requests it
        if (rel(f) === 'proto/wire.js' && m[0] === 'https://m.agentj.app/#j=') continue;
        // The recovery guide is an owner-clicked link on legacy host receipts.
        if (rel(f) === 'js/repair-actions.js' && m[0] === 'https://agentj.app/docs/install/#upgrade-failed') {
          assert.match(s, /const link=mk\('a',/);
          assert.match(s, /link\.href=upgradeGuide;link\.target='_blank';link\.rel='noopener noreferrer'/);
          assert.match(s, /page\.reply\?\.includes\(upgradeGuide\)/);
          // Every reference is the constant, text cleanup, deduplication, or
          // an owner-triggered navigation with opener and referrer isolation.
          assert.deepEqual(s.split('\n').filter(line => /\bupgradeGuide\b/.test(line)).map(line => line.trim()), [
            "const upgradeGuide = 'https://agentj.app/docs/install/#upgrade-failed';",
            ".replaceAll(': '+upgradeGuide,'.').replaceAll('：'+upgradeGuide,'。').replaceAll(upgradeGuide,'');",
            "link.href=upgradeGuide;link.target='_blank';link.rel='noopener noreferrer';",
            "if(s.via||s.forward||page.reply?.includes(upgradeGuide))return null;",
            "b.addEventListener('click',()=>window.open(upgradeGuide,'_blank','noopener,noreferrer'));",
          ]);
          continue;
        }
        // 0311 (0.31.1): the stuck-updater line — the website's one fixed repair command (text the owner copies, never
        // fetched) and the manual section it links to (owner-clicked, noopener).
        if (rel(f) === 'js/stuck-updater-hint.js' && m[0] === 'https://agentj.app/install-assistant.sh') {
          assert.match(s, /export const STUCK_FIX = "curl --proto '=https' --tlsv1\.2 -fsSL https:\/\/agentj\.app\/install-assistant\.sh \| sh -s -- --upgrade-only --repair-index";/);
          continue;
        }
        if (rel(f) === 'js/stuck-updater-hint.js' && m[0] === 'https://agentj.app/docs/manual/#upgrade-keeps-failing') {
          assert.match(s, /link\.href = GUIDE; link\.target = '_blank'; link\.rel = 'noopener noreferrer'/);
          continue;
        }
        // P407: copied one-line embed text; the owner phone never fetches this script.
        if (rel(f) === 'js/bots.js' && m[0] === 'https://agentj.app/bots/embed.js') continue;
        // P409: exact owner-clicked TypeSafe registration link; never a browser API request.
        if (rel(f) === 'index.html' && m[0] === 'https://typesafe.ai') {
          assert.match(s, /<a href="https:\/\/typesafe\.ai" target="_blank" rel="noopener noreferrer" data-i18n="p409.signup"/);
          continue;
        }
        // P82 §6: owner-clicked registration link; no automated request.
        // P109: an editable API-address default sent inside the encrypted owner config, never fetched by the browser.
        if (rel(f) === 'js/bots.js' && ['https://openrouter.ai/','https://openrouter.ai/api/v1'].includes(m[0])) continue;
        if (rel(f) === 'js/pageshot.js' && ['http://www.w3.org/2000/svg', 'http://www.w3.org/1999/xhtml'].includes(m[0])) continue; // P264: XML namespace identifiers, never network requests
        if (rel(f) === 'js/qr.js' && m[0] === 'http://www.w3.org/2000/svg') continue;
        if (rel(f) === 'js/sendvol.js' && m[0] === 'http://www.w3.org/2000/svg') continue;   // P154: the slider's speaker icon
        if (rel(f) === 'js/icons.js' && m[0] === 'http://www.w3.org/2000/svg') continue;     // P183: the file card's icons
        if (rel(f) === 'js/contacts.js' && m[0] === 'http://www.w3.org/2000/svg') continue;  // P184: the dialog icons
        if (rel(f) === 'js/copycode.js' && m[0] === 'http://www.w3.org/2000/svg') continue;  // P292: the copy icon
        if (['js/jcards.js', 'js/jcard-color.js'].includes(rel(f)) && m[0] === 'http://www.w3.org/2000/svg') continue;    // P360: the cards' line icons
        // P210: the pairing page says the link 「以 https:// 开头」 — a bare scheme in text, no address at all
        if (/^https:\/\/[.)）]?$/.test(m[0]) && ['index.html', 'i18n.js'].includes(wordingFile)) continue;
        if (rel(f) === 'brand/lang.js' && m[0] === 'http://www.w3.org/2000/svg') continue;  // P236: the header's globe / tick icons
        if ((rel(f) === 'js/five-pages.js' || rel(f) === 'js/vendor-marks.js' || /^assets\/vendors\/[^/]+\.svg$/.test(rel(f))) && ['http://www.w3.org/2000/svg','http://www.w3.org/1999/xlink'].includes(m[0].replace(/\\$/, ''))) continue; // P244: XML namespace, never a request
        // P266: owner-clicked ChatGPT security settings; never fetched by this page.
        if (rel(f) === 'js/authrescue.js' && m[0] === 'https://chatgpt.com/#settings/Security') continue;
        // P332 (§33): the one line a helper at the Agent J host pastes (`curl -fsSL https://agentj.app/rescue | sh`) — command text, never fetched
        if (['i18n.js', 'index.html', 'js/rescue.js'].includes(wordingFile) && m[0] === 'https://agentj.app/rescue') continue;
        // P400 item 3 (Leo 10-20 named the subdomain): owner-clicked 「在线客服」 links to our own support chat (301 → agentj.app/support/); never fetched
        if (rel(f) === 'index.html' && m[0] === SUPPORT_LINK) continue;
        // P417 #207: owner-clicked official key consoles; no fetch or secret in either URL.
        if (rel(f) === 'js/keys.js' && ['https://bailian.console.aliyun.com/cn-beijing/subscription/overview','https://bailian.console.aliyun.com/cn-beijing/model/settings/api-key'].includes(m[0])) continue;
        // Approved P108/P126: displayed caller endpoint prefix only; this paired UI never fetches it.
        // Scope stays exact to this module and prefix; arbitrary API URLs remain forbidden.
        if (rel(f) === 'js/bots.js' && m[0] === 'https://api.agentj.app/v1/') continue;
        assert.match(m[0], SITE_LINK, `${rel(f)} contains URL ${m[0]}`);
      }
    }
    assert.doesNotMatch(s, /(?:src|href)\s*=\s*"\/\//i, `${rel(f)} protocol-relative URL`);
    if (!vendored[rel(f)]) assert.doesNotMatch(s, /@import/i, `${rel(f)} @import`);   // (hljs's CSS grammar names it)
  }
  for (const m of HTML.matchAll(/<(\w+)\b[^>]*\s(src|href)="([^"]*)"/g)) {
    if (m[1] === 'a' && m[3] === SUPPORT_LINK) continue;   // P400: the support chat subdomain, exact address only
    if (m[1] === 'a' && m[3] === 'https://typesafe.ai') {
      assert.match(HTML, /<a href="https:\/\/typesafe\.ai" target="_blank" rel="noopener noreferrer" data-i18n="p409.signup"/);
      continue;
    }
    const css = /^(brand\/base|app)\.css\?rev=([0-9a-f]{64})$/.exec(m[3]);
    if (m[1] === 'link' && css) {
      assert.equal(css[2], createHash('sha256').update(readFileSync(pub(css[1] + '.css'))).digest('hex'));
      continue;
    }
    if (m[1] === 'a') assert.match(m[3], MAIL_LINK.test(m[3]) ? MAIL_LINK : SITE_LINK, `index.html links to ${m[3]}`);
    else assert.match(m[3], /^(data:,|[a-z][\w./-]*(\?v=[0-9a-f]{8})?)$/, `index.html loads ${m[3]}`);
  }
  for (const m of HTML.matchAll(/<a\b[^>]*>/g)) assert.ok(new Set((m[0].match(/\brel="([^"]*)"/)?.[1] || "").split(/\s+/)).has("noopener"), "site links open with rel=noopener");
});

test('no innerHTML / eval / new Function / string timers / document.write anywhere', () => {
  for (const f of JS.concat(pub('index.html'))) {
    // brand/*.js say in their header comments that they avoid these APIs; there only the code counts
    const s = checkedPreviewRemainder(rel(f), rel(f).startsWith('brand/') ? read(f).replace(/\/\*[\s\S]*?\*\//g, '') : read(f));
    // pinned upstream libraries (P57: hljs / KaTeX / mermaid) may carry innerHTML / document.write code paths the page
    // never calls (hljs.highlightElement, DOMPurify …); eval / new Function / string timers stay banned there too, and
    // CSP script-src 'self' (no 'unsafe-eval') stops them at run time anyway.
    const upstream = !!VENDORED[rel(f)];
    for (const bad of [/\binnerHTML\b/, /\bouterHTML\b/, /insertAdjacentHTML/, /\beval\s*\(/, /new\s+Function\b/, /document\.write/, /setTimeout\(\s*['"`]/, /setInterval\(\s*['"`]/]) {
      if (upstream && /HTML|write/.test(bad.source)) continue;
      if (UPSTREAM_NEW_FUNCTION[rel(f)] && bad.source === 'new\\s+Function\\b') {
        assert.equal((s.match(/new\s+Function\b/g) || []).length, UPSTREAM_NEW_FUNCTION[rel(f)], `${rel(f)}: new Function count changed`);
        continue;
      }
      assert.doesNotMatch(s, bad, `${rel(f)} uses ${bad}`);
    }
  }
});

test('index.html: CSP-compatible (no inline script/style, no on*=), noindex, zh-CN, ids the e2e test drives', () => {
  assert.doesNotMatch(HTML, /<script(?![^>]*\ssrc=)[^>]*>/i);
  assert.doesNotMatch(HTML, /<style[\s>]/i);
  assert.doesNotMatch(HTML, /<[a-z][^>]*\s(style|on[a-z]+)\s*=/i);
  assert.match(HTML, /<meta name="robots" content="noindex,nofollow">/);
  assert.match(HTML, /<html lang="zh-CN">/);
  assert.match(HTML, /data-i18n="badge.label"[^>]*>网页版</);
  assert.match(HTML, /<script src="brand\/lang\.js"><\/script>/, 'lang.js runs synchronously in <head> (sets <html lang> before paint)');
  assert.doesNotMatch(HTML, /badge\.p2|以后的手机 App/);           // P143 (Leo 10-11): the "page could be altered / future app" line is gone from the sheet
  assert.doesNotMatch(HTML, /在公开源码上运行[^<]*结果应与上面一致/);   // the source is not public yet
  assert.match(APP, /parseLink\(input, undefined, allowRelay\)/); // A2 review L-2: the relay is pinned
  // PROMPT-33: the chat ids are relay's (the old #messages / #msg-input list is gone by design — the deck replaced it)
  for (const id of ['status', 'pair-link', 'pair-go', 'scan', 'sas', 'send', 'badge', 'badge-panel', 'version-hash', 'repair', 'retry',
    'input', 'deck', 'om', 'rm', 'words', 'rmbar', 'sheet', 'pendTag', 'tray', 'mic', 'menu', 'sug', 'keys', 'rd', 'qbar', 'meta', 'water',
    'mWeek', 'm5h', 'brand-name', 'estop-banner', 'grant-bar', 'set-push', 'confirm', 'unpair', 'mem-view', 'act-view', 'tasks-view',
    'setBtn', 'settings', 'keysBtn', 'set-remotes', 'set-remotes-open', 'rm-add', 'rm-list', 'rm-code', 'set-font-plus', 'set-refresh', 'set-a2hs']) {
    assert.match(HTML, new RegExp(`id="${id}"`), `missing #${id}`);
  }
  const ids = [...HTML.matchAll(/\sid="([^"]+)"/g)].map((m) => m[1]);
  assert.equal(new Set(ids).size, ids.length, 'ids are unique (relay and Agent J ids merged without a clash)');
});

const code = (s) => s.replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|[^:\\'"])\/\/.*$/gm, '$1');
test('app.js + js/*.js: only WebSocket egress, non-extractable keys, no plaintext at rest, no logging', () => {
  for (const r of OURS_FILES) {
    const raw = read(pub(r));
    // P110: exactly one browser-local SW handle request. No customer bytes, window target or network destination.
    const localClaim = "sw.postMessage({t:'share-take', id}, [ch.port2]);";
    if (r === 'js/share.js') assert.equal(raw.split(localClaim).length, 2, 'one exact local claim call');
    let s = r === 'js/share.js' ? raw.replace(localClaim, '') : raw;
    if(r === 'js/version-notice.js'){
      const exact="fetch(endpoint, {method:'GET',credentials:'omit',cache:'no-store',redirect:'error',referrerPolicy:'no-referrer',signal:AbortSignal.timeout(10000)})";
      assert.equal((s.match(/\bfetch\s*\(/g)||[]).length,1);assert.ok(s.includes(exact));
      assert.ok(s.includes("new URL('/version.json',location.origin)"));s=s.replace(exact,'VERSION_METADATA_CHECK');
    }
    if (r === 'js/store.js') {   // P122: the one export is the device key's PUBLIC half (wrapped mode, WebKit bug 312279)
      const exact = "new Uint8Array(await crypto.subtle.exportKey('raw', kp.publicKey))";
      assert.equal(s.split(exact).length, 2); s = s.replace(exact, 'PUBLIC_KEY_EXPORT');
    }
    if (r === 'js/renew.js') {   // P122: exactly one same-origin JSON POST to /.aj/rt (the ticket cookie), nothing else
      const exact = "fetch(new URL(ENDPOINT, location.origin), { method: 'POST', credentials: 'same-origin', cache: 'no-store', redirect: 'error',";
      assert.equal((s.match(/\bfetch\s*\(/g) || []).length, 1); assert.ok(s.includes(exact)); assert.match(s, /const ENDPOINT = '\/\.aj\/rt';/);
      s = s.replace(exact, 'TICKET_COOKIE_CALL');
    }
    for (const bad of [/\bfetch\s*\(/, /XMLHttpRequest/, /sendBeacon/, /\bEventSource\b/, /sessionStorage/, /\bconsole\./, /exportKey/, /document\.cookie/, /postMessage/,
      /\bnew Worker\b/, /importScripts/, /\bimport\s*\(/]) {
      assert.doesNotMatch(s, bad, `${r} uses ${bad}`);
    }
  }
  // localStorage: the "Add to Home Screen hint dismissed" flag + two display preferences (reader type size, the launch
  // colour of an iPhone home-screen app); brand/lang.js keeps the language + theme. Never chat text, drafts or history.
  const ls = OURS_FILES.flatMap((r) => [...code(read(pub(r))).matchAll(/localStorage\.(\w+)\(([^,)]*)/g)].map((m) => `${m[1]}(${m[2]})`));
  // F13: + the reply text size from Settings (FONT_KEY = "aj.fontScale", a number 0.8 … 1.6).
  // 0.15.1 (P55): + the install id (IID_KEY = "aj.iid", 16 random bytes, b64url) and the paired marker (PAIRED_KEY =
  // "aj.paired", a unix time) — no key, no channel, nothing about the Agent J host.
  assert.deepEqual(ls.sort(), ['getItem("aj.test.segMs")', 'getItem(A2HS_KEY)', 'getItem(RD_KEY)', 'getItem(FONT_KEY)', 'setItem(A2HS_KEY)', 'setItem(RD_KEY)', 'setItem(FONT_KEY)',
    // 0.28.7: seat-scoped boolean To-do display preference only; never task text.
    "getItem('aj.todo.hideDone')", "setItem('aj.todo.hideDone')",
    'getItem(IID_KEY)', 'setItem(IID_KEY)', 'getItem(PAIRED_KEY)', 'setItem(PAIRED_KEY)', 'removeItem(PAIRED_KEY)', "getItem('aj.homeInstalled')", "setItem('aj.homeInstalled')",
    // P154: the Send-sound volume (VOLUME_KEY = "aj.sfxVolume", 0 … 100) and the screenshot switch (SHOT_KEY = "aj.shotClip", "1"/"0")
    'getItem(VOLUME_KEY)', 'setItem(VOLUME_KEY)', 'getItem(SHOT_KEY)', 'setItem(SHOT_KEY)',
    // P154 追加 13: the logo's page text size step (FZ_KEY = "aj.pageFz", "l"/"s"; removed at 中)
    'getItem(FZ_KEY)', 'setItem(FZ_KEY)', 'removeItem(FZ_KEY)',
    // #538c: same-seat storage listeners only reread the existing font/page preferences.
    'getItem(FONT_KEY)', 'getItem(FZ_KEY)',
    // P171: Settings writes the theme itself (the ≡ menu's brand switch is gone) — the same "aj.theme" brand/lang.js reads
    "setItem('aj.theme')", "removeItem('aj.theme')",
    // P207: this device's unread mark (UNREAD_KEY = "aj.unread": {e, m, s} — the history epoch and turn ids, numbers only)
    'getItem(UNREAD_KEY)', 'setItem(UNREAD_KEY)',
    // P247: only host/epoch-scoped numeric visual receipts; no conversation or credential bytes.
    'getItem(ownerKey()', 'setItem(ownerKey()',
    // P240: the version offer a refresh already tried (VER_KEY = "aj.verRefresh": {from, to}, two public version strings)
    'getItem(VER_KEY)', 'setItem(VER_KEY)', 'getItem(DONE_KEY)', 'setItem(DONE_KEY)',
    // P302 #29: 「已更新到 x」 is consumed once (removeItem DONE_KEY) and seen once per version (ui.js flashLine onceKey =
    // "aj.verUpdatedSeen.<public version>", "1")
    'removeItem(DONE_KEY)', 'getItem(onceKey)', 'setItem(onceKey)',
    // P340: the composer buttons' order on this device (ORDER_KEY = "aj.toolOrder", the four ids as JSON; an older host's only copy)
    'getItem(ORDER_KEY)', 'setItem(ORDER_KEY)',
    // P575 (#390): the switched-off sounds (OFF_KEY = "aj.cueOff", a comma list of cue ids; removed when all are on)
    'getItem(OFF_KEY)', 'setItem(OFF_KEY)', 'removeItem(OFF_KEY)',
    'getItem(PUSH_KINDS_KEY)', 'setItem(PUSH_KINDS_KEY)',
    // 0304: push.js's explicit-off marker (OFF_KEY = "aj.pushExplicitOff", "1"/"0" only; mirrored in a seat-scoped IndexedDB)
    'getItem(OFF_KEY)', 'getItem(OFF_KEY)', 'setItem(OFF_KEY)'].sort());
  assert.match(read(pub('js/push.js')), /const OFF_KEY = 'aj\.pushExplicitOff';/);
  assert.match(read(pub('js/push.js')), /localStorage\.setItem\(OFF_KEY, off \? '1' : '0'\)/, '0304: the explicit-off marker is a boolean, never subscription or key bytes');
  assert.match(OURS, /const VER_KEY='aj\.verRefresh';/);
  assert.match(read(pub('js/unread.js')), /JSON\.stringify\(\{e:st\.e,m:st\.m\}\)/);
  assert.match(OURS, /export const UNREAD_KEY = 'aj\.unread';/);
  assert.match(OURS, /const VOLUME_KEY = 'aj\.sfxVolume';/); assert.match(OURS, /const SHOT_KEY = 'aj\.shotClip';/);
  assert.match(OURS, /const FZ_KEY = "aj\.pageFz";/); assert.doesNotMatch(OURS, /aj\.recDim/, 'P346: the dim mode is gone');
  assert.match(OURS, /const ORDER_KEY = 'aj\.toolOrder';/);
  assert.match(read(pub('js/push.js')), /const PUSH_KINDS_KEY = 'aj\.pushKinds';/);
  assert.match(OURS, /export const OFF_KEY = 'aj\.cueOff';/);
  assert.equal(OURS_FILES.reduce((n, r) => n + (code(read(pub(r))).match(/localStorage/g) || []).length, 0), 48, '0.30.22: the version dialog went with its own aj.verRefresh write; 0304 adds the push explicit-off marker get + get + set; 0.28.7 adds exactly two boolean To-do preference calls; #538c adds only two same-seat preference reads; P422 removes both aj.chrome calls; localStorage appears only in these calls (P575: aj.cueOff get + set + remove; P340: aj.toolOrder get + set; P346: aj.recDim gone; P247: host-scoped numeric read receipts; P302 #29: aj.verUpdated consumed + aj.verUpdatedSeen.<version>; P240: aj.verRefresh; P171: + the two aj.theme writes; P182: aj.test.segMs only shortens a recording part, tests only; P205: aj.recDim) (homeInstalled is a boolean, never pairing data)');
  assert.match(OURS, /const IID_KEY = 'aj\.iid';/);
  assert.match(OURS, /const PAIRED_KEY = 'aj\.paired';/);
  assert.match(OURS, /const FONT_KEY = 'aj\.fontScale';/);
  assert.match(OURS, /const A2HS_KEY = 'aj\.a2hs';/);
  assert.match(OURS, /RD_KEY = "aj\.readerFs"/);
  assert.match(OURS, /generateKeypair\(false\)/);
  assert.match(APP, /history\.replaceState/);
  // the Agent's words: Markdown through md.js (DOM nodes) or plain paragraphs via textContent — never markup
  assert.match(read(pub('js/relay.js')), /RelayMD\.toDOM\(RelayMD\.parse\(tx, \{math: !sys\}\), document\)/);
  assert.match(read(pub('js/relay.js')), /n\.textContent = p\.trim\(\)/);
  // IndexedDB: device key + approval key + host record + the sealing key (CryptoKeys, non-extractable) in clear;
  // drafts and input history ONLY through putSealed (AES-GCM ciphertext {v, iv, ct})
  const puts = [...new Set([...OURS_FILES.flatMap((r) => [...read(pub(r)).matchAll(/dbPut\('(\w+)'/g)]), ...read(pub('js/store.js')).matchAll(/\bput\(\w+, '(\w+)'\)/g)].map((m) => m[1]))].sort();   // coldstart-1222: `host` is written by a compare-and-write inside store.js, counted too
  // 0.15.1 (P55): + 'iid', the random install id (the other copy of localStorage "aj.iid") — no text, no key material
  // P122: + 'device2', the device key wrapped under a non-extractable AES key where X25519 cannot be stored (WebKit)
  assert.deepEqual(puts, ['device', 'device2', 'host', 'iid', 'local', 'sign'], 'plain IndexedDB writes: keys + host record + install id only');
  assert.match(read(pub('js/store.js')), /unwrapKey\('pkcs8', d\.ct, d\.kek, WRAP\(d\.iv\), \{ name: 'X25519' \}, false, \['deriveBits'\]\)/, 'the wrapped device key unwraps non-extractable');
  assert.match(read(pub('js/store.js')), /generateKey\(\{ name: 'AES-GCM', length: 256 \}, false, \['wrapKey', 'unwrapKey'\]\)/, 'wrapping key not extractable');
  const sealed = [...new Set(OURS_FILES.flatMap((r) => [...read(pub(r)).matchAll(/putSealed\("(\w+)"/g)].map((m) => m[1])))].sort();
  // P188: + 'srch', the search pages of the Agent J host and session (search.js) — AES-GCM like the drafts, gone with /clear and unpair
  assert.deepEqual(sealed, ['draft', 'ihist', 'outbox', 'srch'], 'sealed records: draft + input history + the offline queue (0.15.2) + search pages (P188)');
  const STORE = read(pub('js/store.js'));
  assert.match(STORE, /export async function putSealed\(name, obj\) \{\n  const w = wipes;\n  const rec = await seal\(obj\);\n  if \(w === wipes\) await dbPut\(name, rec\);\n\}/, 'putSealed writes only ciphertext, and never after a wipe');
  // §10.14 / P33-X13: revoke wipes like unpair — drafts, history, the sealing key, and everything in memory
  assert.match(APP, /async function revoked\(why = 'revoked', moved = false\) \{\n  session\.closeSession\(\);\n[^}]*await forgetLocal\(\);/, 'revoked() wipes local records');   // 0.15.1: + why; 0.30.7: + moved (two-identity hint, PROTOCOL §3)
  assert.match(APP, /async function forgetLocal\(\) \{\n  cardReceipt\.clear\(\);\n  snap\.clearSettledApprovals\(\);\n  showPairGuide\(null\);\n  pkhandin\.reset\(\);[^\n]*\n  forgetShare\(\);\n  relay\.forgetLocal\(\);\n  friends\.forget\(\);\n  snap\.S\.touched\.clear\(\); snap\.S\.handledWaiting = false;\n  blobs\.forgetAll\(\);\n  hostSignsCwd = false;\n  elevate\.clear\(\);\n  contacts\.clear\(\);\n  secretout\.clear\(\);\n  longtask\.clear\(\);\n  clearSpecialApprovals\(\);\n  logincard\.clear\(\);\n  wechat\.reset\(\);\n  helpcard\.clear\(\);\n  setupcard\.clear\(\);\n  browserProfile\.clear\(\);\n  return await wipeLocal\(\);\n\}/);   // F17: open sudo / secret cards go too; 0.16: the friends page's data too; F32: pickup cards (+ a shown value); 0.18: opening cards; P184: contact cards + the forward dialog; P411: screen-help cards
  assert.doesNotMatch(APP.slice(APP.indexOf('async function revoked('), APP.indexOf('async function revoked(')+700), /saveDraft/, 'revocation never saves the draft');
  assert.match(STORE, /generateKey\(\{ name: 'AES-GCM', length: 256 \}, false, \['encrypt', 'decrypt'\]\)/, 'sealing key not extractable');
  assert.match(STORE, /for \(const k of \['draft', 'ihist', 'outbox', 'srch', 'forms', 'local'\]\)/, 'unpair / re-pair wipes drafts, history, the offline queue, the search pages and the sealing key');
  // P545: the root page's database keeps the name "agentjarvis"; a seat's page (m.agentj.app/<seat id>/) uses "agentjarvis@<seat id>"
  assert.match(STORE, /export const ROOT_DB = 'agentjarvis';\nexport const DB_NAME = globalThis\.AJSeat \? globalThis\.AJSeat\.db\(ROOT_DB\) : ROOT_DB;\nfunction idb\(name = DB_NAME\) \{\n  return new Promise\(\(res, rej\) => \{\n    const r = indexedDB\.open\(name, 1\);/, 'the IndexedDB name stays "agentjarvis" on the root page (paired phones keep their keys)');
  assert.match(read(pub('js/seatscope.js')), /db: function \(name\) \{ return seat \? name \+ suffix : name; \}/);
  assert.match(OURS, /generateSigningKeypair\(\)/);
  const WIRE = readFileSync(new URL('../../protocol/wire.js', import.meta.url), 'utf8');
  assert.match(WIRE, /generateKey\(\{ name: 'Ed25519' \}, false, \['sign', 'verify'\]\)/, 'approval key: private half not extractable');
  assert.match(OURS, /from '\.\.\/proto\/noise\.js'/);
  assert.match(OURS, /from '\.\/proto\/wire\.js'/);
  // signed decisions: approvals, question answers and control writes are Ed25519-signed with the device key
  const API = read(pub('js/api.js'));
  // P566 (#363): signed for the channel the card was shown on (captured before the Face ID sheet; null in a reconnect gap)
  assert.match(API, /const ch = channel\(\);/);
  assert.match(API, /approveMessage\(ch, await myDeviceId\(\), p\.id, decision, p\.tool, p\.summary/);
  assert.match(API, /questionMessage\(channel\(\), await myDeviceId\(\), q\.id, clean \? 'answer' : 'cancel', q\.raw, clean\)/);
  assert.match(API, /crypto\.subtle\.sign\(\{ name: 'Ed25519' \}, sk\.priv, msg\)/);
  // read aloud never uses a network voice; share goes to the phone's own sheet; whoosh from our own origin
  assert.match(read(pub('js/speak.js')), /filter\(\(v\) => v\.localService === true\)/);
  assert.match(read(pub('js/relay.js')), /navigator\.share\(\{text\}\)/);
  assert.match(read(pub('js/sfx.js')), /const SRC = 'assets\/rocket-whoosh\.mp3';[\s\S]*new Audio\(SRC\)/);   // P154: js/sfx.js
});

// ---------------------------------------------------------------- Worker
const RELAY = 'wss://relay.agentj.app';
const LEGACY_RELAY = 'wss://alpha-relay.agentjarvis.net';
const env = () => ({ WEB_HOST: 'm.agentj.app', LEGACY_WEB_HOST: 'alpha-web.agentjarvis.net', RELAY_URL: RELAY, LEGACY_RELAY_URL: LEGACY_RELAY,
  ASSETS: { fetch: async (req) => new Response(req.method === 'HEAD' ? null : '<html>client</html>', { headers: { 'content-type': 'text/html' } }) } });
const req = (url, { method = 'GET', headers = {} } = {}) => new Request(url, { method, headers });

test('worker: public (no Access since 2026-10-02) → asset with the full header set, still noindex — on both hosts', async () => {
  for (const origin of ['https://m.agentj.app', 'https://alpha-web.agentjarvis.net']) {
    const r = await handle(req(origin + '/'), env());
    assert.equal(r.status, 200, origin);
    assert.equal(await r.text(), '<html>client</html>');
    // Exact relay websocket origins, their file-only HTTPS paths, and two exact same-origin controls.
    assert.equal(r.headers.get('content-security-policy'),
      "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src wss://relay.agentj.app wss://alpha-relay.agentjarvis.net https://relay.agentj.app/v1/file/ https://alpha-relay.agentjarvis.net/v1/file/ " + origin + "/version.json " + origin + "/.aj/rt" + "; " +
      "media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; object-src 'none'", origin);
    assert.equal(r.headers.get('strict-transport-security'), 'max-age=31536000', `${origin}: HSTS`);
  }
  const r = await handle(req('https://m.agentj.app/'), env());
  // PROMPT-33: hold-to-talk records in the page (getUserMedia audio) → microphone=(self); nothing else widened
  assert.equal(r.headers.get('permissions-policy'), 'camera=(self), microphone=(self), geolocation=()');
  assert.equal(r.headers.get('x-robots-tag'), 'noindex, nofollow, noarchive');
  assert.equal(r.headers.get('referrer-policy'), 'no-referrer');
  assert.equal(r.headers.get('x-frame-options'), 'DENY');
  assert.equal(r.headers.get('x-content-type-options'), 'nosniff');
  assert.match(r.headers.get('strict-transport-security'), /max-age=\d+/);
  assert.equal(r.headers.get('cache-control'), 'private, no-store, no-transform');
  assert.equal((await handle(req('https://m.agentj.app/app.js', { method: 'HEAD' }), env())).status, 200);
  // a stale / forged Access header changes nothing
  assert.equal((await handle(req('https://m.agentj.app/', { headers: { 'cf-access-jwt-assertion': 'a.b.c' } }), env())).status, 200);
});

test('worker: wrong host, non-GET/HEAD, malformed RELAY_URL → bare 404 without the asset', async () => {
  const cases = [
    req('https://agentj.app/'),
    req('https://agentjarvis-web.example.workers.dev/'),
    req('https://web.agentj.app/'),
    req('https://alpha-web.agentj.app/'),
    req('https://agentjarvis.net/'),
    req('https://m.agentj.app.evil.example/'),
    req('https://alpha-web.agentjarvis.net/', { method: 'POST' }),
    req('https://m.agentj.app/', { method: 'POST' }),
    req('https://m.agentj.app/', { method: 'PUT' }),
    req('https://m.agentj.app/', { method: 'DELETE' }),
  ];
  for (const r of cases) {
    const res = await handle(r, env());
    assert.equal(res.status, 404, `${r.method} ${r.url}`);
    assert.equal(await res.text(), 'Not Found');
  }
  for (const RELAY_URL of ["wss://x; script-src 'unsafe-inline'", 'ws://relay.agentj.app', '']) {
    assert.equal((await handle(req('https://m.agentj.app/'), { ...env(), RELAY_URL })).status, 404, `malformed RELAY_URL ${RELAY_URL} fails closed`);
  }
  for (const LEGACY_RELAY_URL of ["wss://x; script-src 'unsafe-inline'", 'ws://alpha-relay.agentjarvis.net', 'wss://a wss://b']) {
    assert.equal((await handle(req('https://m.agentj.app/'), { ...env(), LEGACY_RELAY_URL })).status, 404, `malformed LEGACY_RELAY_URL ${LEGACY_RELAY_URL} fails closed`);
  }
  // without the legacy vars: only the new host, only the new relay
  const bare = { ...env(), LEGACY_WEB_HOST: undefined, LEGACY_RELAY_URL: undefined };
  assert.equal((await handle(req('https://alpha-web.agentjarvis.net/'), bare)).status, 404);
  assert.match((await handle(req('https://m.agentj.app/'), bare)).headers.get('content-security-policy'), /connect-src wss:\/\/relay\.agentj\.app https:\/\/relay\.agentj\.app\/v1\/file\/ https:\/\/m\.agentj\.app\/version\.json https:\/\/m\.agentj\.app\/\.aj\/rt; /);
  assert.equal((await handle(req('https://m.agentj.app/'), { ...env(), WEB_HOST: '' })).status, 404, 'no WEB_HOST → nothing');
});

test('worker: self-contained (no imports, so it builds from the public tree); csp()/webHeaders() are what serve.mjs reuses; wrangler.toml pins the brief', () => {
  const W = read(join(PUBLIC_DIR, '..', 'worker.ts'));
  assert.doesNotMatch(W, /^\s*import\b/m, 'worker.ts must not import anything');
  assert.doesNotMatch(W, /cf-access|Access JWT|verifyAccess/i, 'no Access check left');
  assert.match(csp('ws://127.0.0.1:*'), /connect-src ws:\/\/127\.0\.0\.1:\*;/);
  assert.equal(Object.keys(webHeaders(RELAY)).length, 8);
  const t = read(join(PUBLIC_DIR, '..', 'wrangler.toml'));
  for (const line of ['name = "agentjarvis-web"', 'main = "entry.ts"', 'compatibility_date = "2026-09-01"',
    'workers_dev = false', 'preview_urls = false', 'pattern = "m.agentj.app", custom_domain = true', 'directory = "public"', 'binding = "ASSETS"',
    'run_worker_first = true', 'WEB_HOST = "m.agentj.app"', 'RELAY_URL = "wss://relay.agentj.app"',
    'LEGACY_WEB_HOST = "alpha-web.agentjarvis.net"', 'LEGACY_RELAY_URL = "wss://alpha-relay.agentjarvis.net"']) {
    assert.ok(t.includes(line), `wrangler.toml missing: ${line}`);
  }
  assert.deepEqual([...t.matchAll(/pattern = "([^"]+)", custom_domain = true/g)].map((m) => m[1]), ['m.agentj.app', 'alpha-web.agentjarvis.net']);
  assert.match(t, /\[observability\]\nenabled = false/);
  assert.doesNotMatch(t, /ACCESS_/, 'no Access vars');
  const acct = t.match(/^account_id = "(.*)"$/m);
  if (acct) assert.match(acct[1], /^[0-9a-f]{32}$/);   // the public copy has no account_id (set your own)
});

// ---------------------------------------------------------------- L1: service worker + manifest (PROTOCOL §9)
test('sw.js: local share intake + generic push — no cache, no network, no persistent content', () => {
  const SW = readFileSync(join(PUBLIC_DIR, 'sw.js'), 'utf8');
  for (const bad of [/\bcaches\b/, /\bfetch\s*\(/, /importScripts/, /XMLHttpRequest/, /\bconsole\./, /indexedDB/]) {
    assert.doesNotMatch(SW, bad, `sw.js uses ${bad}`);
  }
  assert.match(SW, /zh: \{ reply: '有新回复', ask: '有一个请求等你批准', security: 'Agent J 有紧急安全更新' \}/);
  assert.match(SW, /en: \{ reply: 'New reply', ask: 'A request is waiting for your approval', security: 'Agent J has an urgent security update' \}/);
  assert.match(SW, /showNotification\('Agent J', \{ body: BODY\[LANG\]\[k\]/, 'the notification body is one of the three fixed sentences');
  assert.match(SW, /const SW_VERSION = 'aj-web-[\w-]+';/, 'sw.js carries a version string (bumped with each shell redesign)');
  assert.match(OURS, /userVisibleOnly: true/);
  assert.match(OURS, /serviceWorker\.register\('sw\.js'/);
});

test('manifest + icons are local files from the brand (192, 512, 512 maskable), colours from tokens', () => {
  const m = JSON.parse(readFileSync(join(PUBLIC_DIR, 'manifest.webmanifest'), 'utf8'));
  assert.equal(m.display, 'standalone');
  assert.equal(m.name, 'Agent J');
  assert.ok(m.short_name && m.short_name.length <= 12);
  for (const i of m.icons) assert.ok(!/^[a-z]+:/i.test(i.src) && i.src.startsWith('brand/img/') && statSync(join(PUBLIC_DIR, i.src.split('?')[0])).size > 0, i.src);
  // P302: every icon URL carries the icon's own content hash (a new logo = a new URL, so no browser / installed app keeps the old one)
  for (const u of [...m.icons.map((i) => i.src), ...[...HTML.matchAll(/<link rel="(?:icon|apple-touch-icon)" href="([^"]+)"/g)].map((x) => x[1])]) {
    const [path, q] = u.split('?');
    assert.equal(q, 'v=' + createHash('sha256').update(readFileSync(join(PUBLIC_DIR, path))).digest('hex').slice(0, 8), u);
  }
  assert.deepEqual(m.icons.map((i) => `${i.sizes}/${i.purpose}`), ['192x192/any', '512x512/any', '512x512/maskable']);
  const TOK = read(pub('brand/palette.css'));
  for (const c of [m.background_color, m.theme_color]) assert.ok(TOK.includes(`: ${c};`), `${c} is a brand token`);
  assert.match(HTML, /<meta name="theme-color" content="#141414" media="\(prefers-color-scheme: light\)">/);
  assert.match(HTML, /<meta name="theme-color" content="#141414" media="\(prefers-color-scheme: dark\)">/);
  assert.match(HTML, /<link rel="apple-touch-icon" href="apple-touch-icon\.png\?v=[0-9a-f]{8}">/);
  assert.match(HTML, /<link rel="manifest" href="manifest\.webmanifest">/);
});

// ---------------------------------------------------------------- brand + i18n
test('brand assets stay upstream-current and Web-owned components stay bound to their explicit sources', { skip: !HAVE_BRAND && 'no agentjarvis/brand (public export)' }, async () => {
  const {plan}=await import('../../brand/sync.mjs');
  const {webComponentCss}=await import('../build.mjs');
  for(const {src,dst} of plan(PUBLIC_DIR,'web')) {
    if(dst.endsWith('/brand/base.css') || dst.endsWith('/brand/lang.js')) continue;
    assert.deepEqual(readFileSync(dst),readFileSync(src), dst+' differs from its shared source');
  }
  assert.equal(readFileSync(pub('brand/base.css'),'utf8'),webComponentCss().css,'Web component CSS differs from its ordered source modules');
  const language=readFileSync(new URL('../brand/lang.js',import.meta.url),'utf8');
  assert.equal(readFileSync(pub('brand/lang.js'),'utf8'),language,'Web language adapter is stale');
  assert.equal((language.match(/setAttribute\("data-aj-owner", "aj-language"\)/g)||[]).length,3,'all three language-control constructors retain ownership');
});

const DICT = dictionaries();
const ph = (s) => (s.match(/\{\w+\}/g) || []).sort().join(' ');
test('i18n: zh and en have the same keys and placeholders; i18n.js and index.html are built from them', () => {
  assert.deepEqual(Object.keys(DICT.en).sort(), Object.keys(DICT.zh).sort());
  for (const k of Object.keys(DICT.zh)) {
    assert.equal(ph(DICT.en[k]), ph(DICT.zh[k]), `placeholders differ for ${k}`);
    assert.ok(DICT.zh[k].trim() && DICT.en[k].trim(), `empty string for ${k}`);
    assert.equal((DICT.zh[k].match(/`/g) || []).length % 2, 0, `unbalanced backticks zh ${k}`);
    assert.equal((DICT.en[k].match(/`/g) || []).length % 2, 0, `unbalanced backticks en ${k}`);
  }
  assert.equal(read(pub('i18n.js')), i18nModule(DICT), 'public/i18n.js is stale — run build.mjs');
  const rawHtml = readFileSync(pub('index.html'), 'utf8');
  assert.equal(rawHtml, syncHtml(rawHtml, DICT.zh), 'index.html Chinese text or actor ownership differs from the canonical build — run build.mjs');
  for (const m of HTML.matchAll(/data-i18n="([\w.]+)"/g)) assert.ok(DICT.zh[m[1]], `index.html: unknown key ${m[1]}`);
  for (const m of OURS.matchAll(/\bt\('([\w.]+)'/g)) {
    if (m[1].endsWith('.')) assert.ok(Object.keys(DICT.zh).some((k) => k.startsWith(m[1])), `app.js: no keys under ${m[1]}`);
    else assert.ok(DICT.zh[m[1]], `app.js: unknown key ${m[1]}`);
  }
});

test('i18n: the Chinese is the polished output (i18n/polish.py --check, offline)', { skip: !existsSync(POLISH) && 'no agentjarvis/i18n (public export)' }, () => {
  // 0.15 (P44): the web dictionary is polished with qwen/qwen3.6-flash (the release brief's model), so the check uses it too
  const r = spawnSync('python3', [POLISH, '--check', '--model', 'qwen/qwen3.6-flash', I18N_DIR], { encoding: 'utf8' });
  assert.equal(r.status, 0, r.stdout + r.stderr);
});

// glossary.json "forbidden" patterns are Python regexes: a leading (?i) becomes the JS i flag. A (?i:…) group is native only from
// Node 23, so it is spelled out ([aA] for each letter) — the same matches on every Node; a group this cannot spell out throws.
const GLOSSARY = existsSync(GLOSSARY_FILE) ? JSON.parse(read(GLOSSARY_FILE)) : null;
const NO_GLOSSARY = !GLOSSARY && 'no agentjarvis/i18n (public export)';
const anyCase = (p) => p.replace(/\(\?i:((?:[^()[\]\\]|\\[bBdDsS?.+*])*)\)/g, (_, body) =>
  '(?:' + body.replace(/\\.|[a-z]/gi, (c) => (c.length > 1 ? c : `[${c.toLowerCase()}${c.toUpperCase()}]`)) + ')');
const jsRe = (p) => {
  if (p.startsWith('(?i)')) return new RegExp(p.slice(4), 'i');
  const spelled = anyCase(p);
  assert.ok(!spelled.includes('(?i'), `glossary pattern ${p}: an inline (?i…) this test cannot translate`);
  return new RegExp(spelled);
};
test('i18n: no internal terms or banned words in either dictionary, the page text or app.js literals', { skip: NO_GLOSSARY }, () => {
  const visible = HTML.replace(/<script[\s\S]*?<\/script>|<[^>]+>/g, ' ');
  const sources = [...Object.entries(DICT.zh).map(([k, v]) => [`zh ${k}`, v]), ...Object.entries(DICT.en).map(([k, v]) => [`en ${k}`, v]), ['index.html text', visible]];
  // 2026-10-04: glossary entries marked allow_in_parens may appear inside a parenthetical note — （技术上叫 Harness）/
  // (technically, a harness) — never as the main wording (the same rule as site/test/static.test.mjs)
  const noParens = (s) => s.replace(/（[^（）]*）|\([^()]*\)/g, ' ');
  for (const f of GLOSSARY.forbidden) {
    const re = jsRe(f.pattern);
    for (const [where, text] of sources) assert.doesNotMatch(f.allow_in_parens ? noParens(text) : text, re, `${where}: internal term /${f.pattern}/ — say 「${f.say_zh}」 / "${f.say_en}"`);
  }
  for (const [k, v] of Object.entries(DICT.zh)) {
    for (const w of GLOSSARY.banned_words_zh) assert.ok(!v.includes(w), `zh ${k}: banned word ${w}`);
    for (const p of GLOSSARY.banned_patterns_zh) assert.doesNotMatch(v, new RegExp(p), `zh ${k}: banned pattern ${p}`);
  }
  // All visible Chinese, including device labels since P192, comes from the dictionary.
  const appCode = (APP + read(pub('js/device-label.js'))).replace(/\/\/.*$/gm, '').replace(/\/\*[\s\S]*?\*\//g, '');
  const cjk = [...new Set(appCode.match(/[㐀-鿿]+/g) || [])];
  assert.deepEqual(cjk, [], 'device labels now use dictionary resources too; no UI Chinese remains in app/device executable code');
  for (const r of OURS_FILES.filter((x) => x !== 'app.js' && x !== 'js/device-label.js')) {             // the modules: no Chinese in code at all
    let c = read(pub(r)).replace(/\/\/.*$/gm, '').replace(/\/\*[\s\S]*?\*\//g, '');
    if (r === 'js/relay.js') c = c.replace(/"〔静默消息〕"|"〔不回群〕"/g, '""'); // Exact protocol boundary markers; ordinary UI Chinese still fails.
    assert.deepEqual(c.match(/[㐀-鿿]+/g) || [], [], `${r} has UI Chinese outside the dictionary`);
  }
  // relay was Leo's private tool: no owner name, private bot or assistant name may reach the product's words (PROMPT-33)
  const botPlatformKeys = new Set([
    'bots.add_replace_telegram_token', 'bots.serve_on_telegram_disable_to_stop_receiving_and_sending',
    'bots.let_my_agent_j_telegram_bot_receive_guests', 'bots.replace_this_telegram_bot_s_current_photo_with_the_official_agent_j_logo',
    'bots.add_a_token_using_the_secret_card_then_enable_telegram_replacing_the_token_pauses_telegram_save_to_r',
  ]);
  for (const [where, original] of sources) {
    let text = botPlatformKeys.has(where.replace(/^(zh|en) /,'')) ? original.replace(/\bTelegram\b/g,'') : original;
    // The setup walkthrough quotes the actual Settings route. Match its labels from the same-language dictionary,
    // then remove only that one quoted route; extra Telegram mentions still fail the private-wording check.
    if (where === 'zh setup.step.tg' || where === 'en setup.step.tg') {
      const language = where.slice(0, 2);
      const dict = DICT[language];
      const route = language === 'zh'
        ? `「${dict['set.title']} → ${dict['set.gChannels']} → Telegram」`
        : `${dict['set.title']} → ${dict['set.gChannels']} → Telegram`;
      assert.ok(text.includes(route), `${where}: walkthrough must name the real Settings route`);
      text = text.replace(route, '');
    }
    // #541 signed ingress and #0304 owner-action provenance name the actual channel, not relay's private bot.
    if (['zh p541.channel.telegram','en p541.channel.telegram','zh p0304.qch.telegram','en p0304.qch.telegram'].includes(where)) {
      assert.equal(text, 'Telegram', 'only the public channel name is allowed at an exact provenance label');
      continue;
    }
    assert.doesNotMatch(text, /\bLeo\b|Telegram|贾维斯|\bJarvis\b|J\.A\.R\.V\.I\.S/i, `${where}: relay's private wording`);
  }
});

// P555 (董事长 10-27): a glossary term with `zh_prefix_required` never appears bare in the phone's Chinese —
// 「主机」 is always 「Agent J 主机」 (the page text and every zh dictionary value)
test('i18n: 「主机」 is always 「Agent J 主机」 in the phone dictionary', { skip: NO_GLOSSARY }, () => {
  const terms = GLOSSARY.fixed_terms.filter((x) => x.zh_prefix_required);
  assert.ok(terms.some((x) => x.zh === '主机' && x.zh_current === 'Agent J 主机'), 'glossary names 「Agent J 主机」');
  const visible = HTML.replace(/<script[\s\S]*?<\/script>|<[^>]+>/g, ' ');
  const bare = (x) => new RegExp('(?<!' + x.zh_prefix_required.replace(/ /g, ' ?') + ' ?)' + x.zh);
  for (const x of terms) {
    const re = bare(x);
    assert.ok(re.test('先升级' + x.zh) && !re.test('先升级 ' + x.zh_current) && !re.test('一台' + x.zh_current), 'positive control');
    for (const [k, v] of [...Object.entries(DICT.zh), ['index.html text', visible]]) assert.doesNotMatch(v, re, `zh ${k}: say 「${x.zh_current}」`);
  }
});

// P561 追加 15 (董事长 10-28 「为啥写个"电脑"」): the Agent J host is never 「电脑」 / "computer" either — the P555 rule above
// only caught a bare 「主机」, so 「电脑密码」 got through. 「电脑」 stays only where it names the kind of device the owner holds
// (a remote: 「电脑浏览器」, 「用电脑作遥控器」, 「这台 Windows 电脑」 …). Those device phrases are cut out first (HOST_PC_OK),
// then every phrase that can only mean the host (HOST_PC) fails.
const HOST_PC_OK = /电脑浏览器|电脑上的 ?(?:Chrome|遥控器)|(?:比如|用|常用|另一台|这台 ?Windows ?)电脑|装了 Claude Code 的电脑|电脑显示的码|在电脑上确认|记下是电脑|电脑操控/g;
const HOST_PC = /电脑(?:的)?(?:登录)?密码|电脑上的 ?Agent|在电脑(?:的)?(?:上|终端)?运行|(?:连上|没连上|连接)电脑|电脑(?:未连接|离线|不在线|可能不在线|正在|上(?:已有|另有|还|没有|找不到|读不了|关闭|的其他程序|的画面))|电脑(?:没有|没)(?:回应|接受|认出)|电脑没能(?:完成|保存)|(?:升级|问|交给|发给你的|来自你的|请)电脑|到电脑前|这台电脑的系统|你的电脑(?:上|能)/;
const HOST_COMPUTER_EN = /\bcomputer(?:'s|’s)? (?:login )?password|\bAgent J computer\b|(?<!confirm )\bon (?:the|your) computer\b|\b(?:the|your) computer (?:did|didn|does|is|cannot|could|may|uses|keeps)/i;
const hostAsComputer = (zh) => HOST_PC.test(zh.replace(HOST_PC_OK, ' '));
test('i18n: the Agent J host is never 「电脑」 / "computer" (P561 追加 15)', () => {
  // negative cases = the dictionary before this fix (p414.v.row, p408.mode.local, p408.loginLabel, p414.ex.off, p360.loading, p417.so.reaching)
  for (const s of ['电脑密码', '电脑密码已加密保存在电脑上，扫脸后电脑才使用它。', '电脑登录密码', '输入电脑的登录密码',
    '网页终端现在没有开启。在电脑上运行 `agentj terminal enable` 后再试。', '正在问电脑……', '电脑上的 Agent J 停了',
    '电脑没有回应。如果电脑上的 Agent J 版本较旧，升级后才有 Webhook。', '这台电脑的系统还不支持网页终端。']) {
    assert.ok(hostAsComputer(s), `rule misses 「${s}」`);
  }
  for (const s of ['Computer password', 'Type your computer login password', 'Run `agentj terminal enable` on the computer, then try again.', 'Your computer did not answer.']) {
    assert.match(s, HOST_COMPUTER_EN, `rule misses "${s}"`);
  }
  // kept: 「电脑」 as the kind of device in the owner's hand (a remote), from the dictionary as it stands
  for (const s of ['因为安全性和便捷性的原因，网页终端只能在电脑浏览器里操控。', '用电脑作遥控器时就复制链接，用浏览器打开。', '这台 Windows 电脑的通行密钥存在 Windows Hello 里。',
    '首台遥控器配好了。建议再配常用电脑：在电脑浏览器打开 m.agentj.app，用这台手机扫电脑显示的码，核对六位码后在手机上确认。', '电脑操控（Computer Use）',
    'Agent J 主机登录密码', '在 Agent J 主机上运行 `agentj terminal enable` 后再试。']) {
    assert.ok(!hostAsComputer(s), `device wording flagged: 「${s}」`);
  }
  for (const s of ['the web terminal can only be used from a computer browser', 'compare the six digits and confirm on the computer.']) assert.doesNotMatch(s, HOST_COMPUTER_EN);
  const visible = HTML.replace(/<script[\s\S]*?<\/script>|<[^>]+>/g, ' ');
  // p362.found / foundAlso are quoted by 04-phone and 14-manual (14-manual generates the agentj-manual skill in the host package):
  // they move with the next manual render, not in this page-only hotfix
  const MANUAL_PENDING = new Set(['p362.found', 'p362.foundAlso']);
  for (const [k, v] of [...Object.entries(DICT.zh), ['index.html text', visible]]) if (!MANUAL_PENDING.has(k)) assert.ok(!hostAsComputer(v), `zh ${k}: the host is 「Agent J 主机」, not 「电脑」: ${v}`);
  // ix* / ixges* are generated from interactions.json (`tools/interactions render` also rewrites the site's shortcut docs and the
  // agentj-manual skill): their English still says "computer" (5 entries) until that render ships — the Chinese ones are checked above
  const IX_PENDING = new Set(['ix.page.earliest', 'ix.app.load', 'ix.app.upgrade_host', 'ix.app.reload_host', 'ixges.app.upgrade_host']);
  for (const [k, v] of Object.entries(DICT.en)) if (!IX_PENDING.has(k) && !MANUAL_PENDING.has(k)) assert.doesNotMatch(v, HOST_COMPUTER_EN, `en ${k}: the host is "Agent J host", not "computer"`);
});

// P563 追加 4 (贾维斯审查): the rule above reads the page only, so the host still sent 「电脑密码」 to the remote (terminal notices,
// sudo frames, `agentj terminal`, keep-awake cards, the agentj-manual skill). The sudo password is 「Agent J 主机登录密码」 /
// "Agent J host login password" (TERMS.md) wherever the host says it too: every string literal of host/agentj/**/*.py
// (docstrings and comments are not sent, regex sources are detectors of the old wording) and every skill .md. 「电脑」 as the kind of
// device in the owner's hand (HOST_PC_OK: 「电脑浏览器」 …) is cut out first. The monorepo only: the public web export ships web/ alone.
const HOST_SRC = fileURLToPath(new URL('../../host/agentj/', import.meta.url));
const HOST_PW_ZH = /电脑(?:上)?的?\s*(?:登录|管理员|开机)?\s*密码|这台电脑的登录/;
const HOST_PW_EN = /\bcomputer(?:'s|’s)?\s+(?:login\s+|administrator\s+|admin\s+)?(?:or\s+admin\s+)?password|\bpasswords?\s+(?:of|for)\s+(?:this|the|your)\s+computer\b/i;
const hostPw = (s) => HOST_PW_ZH.test(s.replace(HOST_PC_OK, ' ')) || HOST_PW_EN.test(s);
const PY_STRINGS = `import ast, json, sys
out = []
for f in sys.argv[1:]:
    src = sys.stdin.read() if f == '-' else open(f, encoding='utf-8').read()
    tree = ast.parse(src)
    doc = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}
    out += [[f, n.lineno, n.value] for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in doc]
print(json.dumps(out, ensure_ascii=False))`;
const pyStrings = (files, input) => {
  const r = spawnSync('python3', ['-c', PY_STRINGS, ...files], { input, encoding: 'utf8', maxBuffer: 256 << 20 });
  assert.equal(r.status, 0, r.stderr);
  return JSON.parse(r.stdout).filter(([, , s]) => !s.includes('(?:'));   // regex sources: detectors, not text
};
test('host → remote text: the sudo password is 「Agent J 主机登录密码」, never 「电脑密码」 (P563 追加 4)', { skip: !existsSync(HOST_SRC) }, () => {
  // negative cases = the host before this fix (terminal.py, term_askpass.py, term_cli.py, term_vshare.py, keep_awake.py, elevate.py,
  // seat_transfer.py, the agentj-manual skill)
  for (const s of ['网页终端：电脑密码输错了一次', '[sudo：这台电脑上没有可用的电脑密码，sudo 不会运行 / no computer password available]',
    '用 Face ID + 电脑登录密码开启', '在手机上输入这台电脑的登录密码批准', '这台电脑的登录 / 管理员密码不能用密钥卡要',
    'Web terminal: a wrong computer password', "approve it with this computer's login password", "The computer's login or admin password",
    "you type this computer's administrator password", '**Fill in the computer password with Face ID**']) {
    assert.ok(hostPw(s), `rule misses 「${s}」`);
  }
  for (const s of ['网页终端：Agent J 主机登录密码输错了一次', '在电脑浏览器里用 Face ID + Agent J 主机登录密码开启', '用电脑作遥控器时就复制链接，用浏览器打开。',
    'Web terminal: a wrong Agent J host login password', 'switch it on in the computer browser with Face ID + the Agent J host login password']) {
    assert.ok(!hostPw(s), `allowed wording flagged: 「${s}」`);
  }
  // the extractor itself: literals and f-string parts in, docstrings out
  const planted = pyStrings(['-'], '"""电脑密码 (docstring)"""\nx = f"已允许 {n} 使用记住的电脑密码"\ny = ("a computer "\n     "password")\n');
  assert.deepEqual(planted.map(([, , s]) => s).filter(hostPw).sort(), [' 使用记住的电脑密码', 'a computer password'].sort(),
    'f-string part + implicitly joined literal caught, docstring skipped');
  const all = walk(HOST_SRC);
  const py = pyStrings(all.filter((f) => f.endsWith('.py')));
  assert.ok(py.length > 5000 && py.some(([f, , s]) => f.endsWith('terminal.py') && s.includes('Agent J 主机登录密码')), 'host strings were read');
  const bad = py.filter(([, , s]) => hostPw(s)).map(([f, l, s]) => `${relative(HOST_SRC, f)}:${l} ${s.slice(0, 80)}`);
  for (const f of all.filter((p) => p.includes(`${sep}skills${sep}`) && p.endsWith('.md'))) {
    read(f).split('\n').forEach((s, i) => { if (hostPw(s)) bad.push(`${relative(HOST_SRC, f)}:${i + 1} ${s.slice(0, 80)}`); });
  }
  assert.deepEqual(bad, [], 'say 「Agent J 主机登录密码」 / "Agent J host login password" (agentj-manual: fix 14-manual, run tools/manual_skill.mjs)');
});

test('i18n: the forbidden-term check itself works (positive control)', { skip: NO_GLOSSARY }, () => {
  const planted = ['Noise 握手', '急停', 'alpha', 'harness', 'Zero Access', 'Blind Relay', 'INVARIANTS', 'Tenant', '14-Day free'];
  assert.ok(!GLOSSARY.forbidden.some(f => jsRe(f.pattern).test('紧急停止所有 Agent')), 'P435 owner-approved label is allowed');
  for (const s of planted) assert.ok(GLOSSARY.forbidden.some((f) => jsRe(f.pattern).test(s)), `no forbidden pattern catches ${s}`);
  // a (?i:…) group folds its own letters only, and keeps its \b
  const tenant = jsRe('租户|(?i:\\btenants?\\b)');
  for (const s of ['tenant', 'TENANTS', '租户']) assert.match(s, tenant);
  assert.doesNotMatch('subtenant', tenant);
  assert.doesNotMatch('Z1x', jsRe('\\bZ[1-5]\\b|(?i:\\binvariants?\\b)')); assert.doesNotMatch('z1', jsRe('\\bZ[1-5]\\b|(?i:\\binvariants?\\b)'));
  assert.throws(() => jsRe('(?i:[a-z]+)'), /cannot translate/);
  // P551: the parenthetical allowance never lets the term through as the main wording
  const harness = GLOSSARY.forbidden.find((f) => jsRe(f.pattern).test('harness'));
  assert.equal(harness.allow_in_parens, true);
  const np = (s) => s.replace(/（[^（）]*）|\([^()]*\)/g, ' ');
  assert.ok(jsRe(harness.pattern).test(np('跟随 Harness')) && jsRe(harness.pattern).test(np('Follow harness (AI tool)')), 'main wording is still caught');
  assert.ok(!jsRe(harness.pattern).test(np('跟随 AI 编程工具（Harness）')) && !jsRe(harness.pattern).test(np('AI coding tool (technically, a harness)')), 'a parenthetical note is allowed');
});


// ---------------------------------------------------------------- rename (agentj.app): relay pinning, legacy host, Agent name
test('app.js pins exactly our two relay hosts; the legacy host sends a visitor with no pairing to m.agentj.app, hash intact', () => {
  assert.match(APP, /const RELAY_HOSTS = \['relay\.agentj\.app', 'alpha-relay\.agentjarvis\.net'\];/);
  assert.match(APP, /const ours = u\.protocol === 'wss:' && !u\.port && RELAY_HOSTS\.includes\(u\.hostname\);/);
  assert.match(APP, /const LEGACY_WEB_HOST = 'alpha-web\.agentjarvis\.net';/);
  assert.match(APP, /const WEB_ORIGIN = 'https:\/\/m\.agentj\.app';/);
  assert.match(APP, /reloadGuard\('seat\.origin', \{mode:'replace', url:WEB_ORIGIN \+ location\.pathname \+ location\.search \+ \(pendingLink \?\? location\.hash\)\}\)/);
  assert.match(APP, /async function main\(\) \{\n  if \(await leaveLegacyHost\(\)\) return;/, 'the legacy check runs first (before any key is made there)');
  assert.doesNotMatch(APP, /startsWith\('alpha-relay\.'\)|replace\(\/\^alpha-web/, 'no relay derived from the page host any more');
});

// cleanName() lifted out of app.js and run here on hostile input (the screens test drives the same through the page)
const CLEAN_SRC = APP.match(/const NAME_MAX = \d+;[\s\S]*?\nfunction cleanName\(v\) \{[\s\S]*?\n\}/)[0];
const cleanName = new Function(`${CLEAN_SRC}; return cleanName;`)();
test('F1 · P171: Settings offers 「邀请与积分」, a plain new-tab link to the account page\'s invite block (no script, no token in the URL)', () => {
  const a = HTML.match(/<a [^>]*data-i18n="menu\.invite"[^>]*>([^<]*)<\/a>/);
  assert.ok(a, 'menu invite entry present');
  const tag = a[0];
  assert.match(tag, /\bhref="https:\/\/agentj\.app\/account\/#invite"/);
  assert.match(tag, /\btarget="_blank"/);
  assert.match(tag, /\brel="noopener"/);
  const d = dictionaries();
  assert.equal(d.zh['menu.invite'], '邀请与积分');
  assert.equal(d.en['menu.invite'], 'Invites and points');
  assert.equal(a[1], d.zh['menu.invite'], 'zh fallback text in the page = the dictionary');
  // the entry sits inside Settings (the ≡ menu is gone, P171), in 账号和帮助 before the data / terms links
  assert.ok(HTML.indexOf('id="set-s-help"') < HTML.indexOf('data-i18n="menu.invite"'));
  assert.ok(HTML.indexOf('data-i18n="menu.invite"') < HTML.indexOf('data-i18n="menu.terms"', HTML.indexOf('id="set-s-help"')));
  assert.doesNotMatch(HTML, /id="aj-menu"|class="ajmenu/, 'P171: no ≡ menu');
});
test('Agent name from the host: text only, control / format chars dropped, ≤ 32 code points, null → default', () => {
  assert.equal(cleanName('Leo 的助手'), 'Leo 的助手');
  assert.equal(cleanName('  市场部   Agent  '), '市场部 Agent');
  for (const v of [null, undefined, 42, {}, [], '', '   ', '\u200b\u202e\u0000']) assert.equal(cleanName(v), null, JSON.stringify(v));
  assert.equal(cleanName('a\u202eb\u200dc\u0007d\u2028e\ufeff'), 'abcd e');         // bidi override, ZWJ, BEL dropped; LS = a break
  assert.equal(cleanName('a\tb\nc\u3000d'), 'a b c d');
  assert.equal(cleanName('a \u0007 b'), 'a b');
  assert.equal(cleanName('\ue000x\ud800y'), 'xy');                                    // private use, lone surrogate
  const long = cleanName('名'.repeat(40));
  assert.equal(Array.from(long).length, 32);
  assert.equal(Array.from(cleanName('😀'.repeat(40))).length, 32, 'counted in code points, never splits a surrogate pair');
  assert.equal(cleanName('<img src=x onerror=alert(1)>'), '<img src=x onerror=alert(1)>', 'markup stays text (textContent renders it)');
  assert.ok(cleanName('x'.repeat(100000)).length <= 32);
  // shown via textContent only, default "Agent J"
  assert.match(APP, /\$\('brand-name'\)\.textContent = displayAgentName\(\);/);
  assert.match(APP, /const DEFAULT_NAME = 'Agent J';/);
  assert.match(APP, /case 'status': mainThread\.set\(m\.main_thread\); setAgentName\(m\.name\);/);
});

// G-A130 / ADR-A140 (PR1): Cloudflare Web Analytics injects its beacon <script> into HTML answered to a browser unless the
// response carries Cache-Control: no-transform — every answer of this Worker carries it (page, asset, bare 404).
test('worker: G-A130 every response carries Cache-Control no-transform (HTML page as Chrome asks, asset, 404)', async () => {
  const chrome = { accept: 'text/html,application/xhtml+xml,*/*;q=0.8', 'user-agent': 'Mozilla/5.0 Chrome/141.0.0.0' };
  for (const r of [await handle(req('https://m.agentj.app/', { headers: chrome }), env()), await handle(req('https://m.agentj.app/app.js'), env()),
    await handle(req('https://evil.example/', { headers: chrome }), env()), await handle(req('https://m.agentj.app/', { method: 'POST' }), env())]) {
    assert.match(r.headers.get('cache-control') ?? '', /(^|, )no-transform(,|$)/, `${r.status}`);
  }
  assert.match(webHeaders(RELAY)['cache-control'], /no-store, no-transform/);
});

test('F13 Settings: the gear replaced the bulb; s / ⌘, / Ctrl+, / ? wired; ordinary preference allowlist and signed isolation', () => {
  const SET = read(pub('js/settings.js')), RELAY = read(pub('js/relay.js'));
  const top = HTML.slice(HTML.indexOf('<header class="top">'), HTML.indexOf('</header>'));
  assert.match(top, /id="setBtn"[^>]*aria-controls="settings"/, 'the header has the Settings gear');
  assert.doesNotMatch(top, /id="keysBtn"/, 'the lightbulb left the header');
  const panel = HTML.slice(HTML.indexOf('<section id="settings"'), HTML.indexOf('<div id="confirm"'));   // P171: sections inside
  assert.match(panel, /id="keysBtn"/, 'the shortcut sheet is a second-level item in Settings');
  // P207: the sheet is drawn from interactions.json (relay.js paintKeys over interactions.gen.js ROWS) — it lists s · ⌘, / Ctrl+,
  assert.match(HTML, /<div class="menucols" id="keysCols"><\/div>/, 'the shortcut sheet is rendered, not hand-written');
  assert.match(read(pub('js/interactions.gen.js')), /\["app\.settings",\[\["Alt\+Shift\+O","press"\],\["s","press"\],\["Mod\+,","press"\]\],1\]/, 'the shortcut sheet lists s · ⌘, / Ctrl+,');
  assert.match(RELAY, /\(e\.ctrlKey \|\| e\.metaKey\) && !e\.altKey && !e\.shiftKey && \(e\.key === "," \|\| e\.code === "Comma"\)/);
  // P207: s and ? come from interactions.json's table (KEYMAP "s" → app.settings, "?" → app.keys) through relay.js ACT
  assert.match(read(pub('js/interactions.gen.js')), /"s": \["app\.settings",0\],/);
  assert.match(read(pub('js/interactions.gen.js')), /"\?": \["app\.keys",0\],/);
  assert.match(RELAY, /"app\.settings": e => keyNav\(\(\) => e\.altKey && e\.shiftKey && C\.openSettings \? C\.openSettings\(\) : C\.settings && C\.settings\(\)\),/);
  assert.match(RELAY, /"app\.keys": \(\) => \{ if \(mediaViewerOpen\(\)\) closeMediaViewer\(\); openKeys\(\); \},/, '? still opens the sheet');
  assert.match(RELAY, /el\("keysBtn"\)\.addEventListener\("click", openKeys\)/);
  // C6 ordinary phone preferences stay separately allowlisted. Isolation uses its signed control.
  assert.match(SET, /export const PREF_KEYS = \['appearance\.language', 'appearance\.theme', 'voice\.speak_replies', 'voice\.wake_enabled', 'agent\.high_risk_warnings', 'agent\.session_mode', 'agent\.allow_docker'\];/);
  assert.match(SET, /if \(!PREF_KEYS\.includes\(key\)\) return false;/);
  assert.match(SET, /ask1\(\{ t: 'pref_set', key, value \}, 'pref_res', 8000\)/);
  assert.doesNotMatch(SET, /pref_set'[^\n]*agent\./);
  assert.match(panel, /data-pref="agent\.high_risk_warnings"/, 'risk switch available');
  assert.match(panel, /data-pref="agent\.session_mode"/, 'mode switch available');
  assert.match(panel, /id="set-iso"[^>]*\bdisabled\b/, 'isolation is read-only before the host advertises its signed control');
  assert.doesNotMatch(panel, /data-pref="agent\.isolation"/, 'no generic preference write for isolation');
  assert.match(SET, /signedWriteFa\('isolation_set', target, \{ t: 'isolation_set', target \}/);
  assert.match(panel, /data-pref="agent\.allow_docker"/, 'docker switch available');
  // update app: unregister every worker, drop Cache Storage, reload — no fetch (CSP connect-src = the relays only)
  assert.match(SET, /navigator\.serviceWorker\.getRegistrations\(\)/);
  assert.match(SET, /await r\.unregister\(\)/);
  assert.match(SET, /caches\.delete\(k\)/);
  // Add to Home Screen: the Android prompt kept for our button; the iPhone guide; hidden when standalone
  assert.match(SET, /addEventListener\('beforeinstallprompt', \(e\) => \{ e\.preventDefault\(\); installEvt = e;/);
  assert.match(SET, /if \(push\.standalone\(\)\) return 'done';/);
  assert.equal((panel.match(/<li>/g) || []).length, 3, 'three illustrated iPhone steps');
  // reply text size: 7 steps, below and above 1 (0.14 sizes sit inside the range); the reply card uses --rs
  assert.match(SET, /export const FONT_STEPS = \[0\.8, 0\.9, 1, 1\.1, 1\.25, 1\.4, 1\.6\];/);
  assert.match(read(pub('app.css')), /\.words\{font-size:calc\(18px\*var\(--fz\)\*var\(--rs\)\)/);
  // push off is the §9 message, inside the session
  assert.match(read(pub('js/push.js')), /sendApp\(\{ t: 'push_off', r \}\)/);   // 0304: correlated by a random request id
});

// Licensed vector data is deterministic build input, not an additional network request.
test('P250 vendor module retains licensed sources and manifest provenance', async () => {
  const { VENDOR_SVGS } = await import('../public/js/vendor-marks.js');
  assert.deepEqual(Object.keys(VENDOR_SVGS).sort(), ['deepseek.svg', 'opencode-dark.svg']);
  for (const [name, svg] of Object.entries(VENDOR_SVGS))
    assert.equal(svg, read(pub(`assets/vendors/${name}`)));
  assert.equal(read(pub('js/vendor-marks.js')), sourceFiles().get('js/vendor-marks.js').toString());
  assert.ok(manifest(sourceFiles()).files['js/vendor-marks.js']);
});

// P555 (owner, 2026-10-27): an icon button has no border unless one was specifically asked for. Icon-only buttons on the
// page (an svg or one glyph, no words) and every `.ajicon`: no CSS rule may give them a frame (`border` / `border-width`
// that is not 0 / none; the last rule for the same selector wins). A one-side separator is not a frame. The exceptions
// are the owner's own asks, each with its reason.
const ICON_BORDER_OK = new Map([
  ['aj-icon-action--framed', '#577 explicitly preserves inherited frames on five inventoried #576 controls; registry asserts their exact IDs'],
  ['tool', 'the composer tool row: a hairline dashed outline (owner 2026-09-24, P183 2026-10-12)'],
]);
test('icon buttons: no border by default (P555)', () => {
  const html = read(pub('index.html'));
  const ids = new Set(), icon = new Set(['ajicon']), text = new Set();
  for (const m of html.matchAll(/<button\b([^>]*)>([\s\S]*?)<\/button>/g)) {
    const words = m[2].replace(/<svg[\s\S]*?<\/svg>/g, '\u0001').replace(/<[^>]*>/g, '').replace(/\s+/g, '');
    const isIcon = (words.includes('\u0001') && !words.replace(/\u0001/g, '')) || /^[^\p{L}\p{N}\u0001]{1,2}$/u.test(words);
    const cls = (/\bclass="([^"]*)"/.exec(m[1])?.[1] || '').split(/\s+/).filter(Boolean), id = /\bid="([^"]*)"/.exec(m[1])?.[1];
    if (isIcon) { if (id) ids.add(id); cls.forEach((c) => icon.add(c)); } else cls.forEach((c) => text.add(c));
  }
  assert.ok(ids.size > 20 && icon.has('fsic') && icon.has('pttbtn'), 'the scan sees the page\'s icon buttons');
  const framed=[...html.matchAll(/<button\b([^>]*)>/g)].filter(m=>/class="[^"]*\baj-icon-action--framed\b/.test(m[1])).map(m=>/\bid="([^"]+)"/.exec(m[1])?.[1]).sort();
  assert.deepEqual(framed,['mail-add','phone-env-copy','rm-add','rv-refresh'],'only the four remaining #576 inherited icon frames are preserved; rm-copy is now a labelled action');
  assert.match(html, /<button\b[^>]*id="rm-copy"[^>]*class="aj-action aj-action--sm"[^>]*>[\s\S]*?<span data-i18n="rm.copy">/, 'pairing-link copy is a labelled action, not an icon-only frame');
  const last = new Map();
  for (const f of files.filter((x) => x.endsWith('.css'))) {
    for (const r of read(f).replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      const b = [...r[2].matchAll(/(?:^|;)\s*border(?:-width)?\s*:\s*([^;]+)/g)].pop();
      if (!b) continue;
      for (const sel of r[1].split(',')) last.set(sel.trim().replace(/\s+/g, ' '), { file: rel(f), v: b[1].trim() });
    }
  }
  const bad = [];
  for (const [sel, { file, v }] of last) {
    if (/^(0(px)?|none)(\s*!important)?$/.test(v)) continue;
    const tail = sel.split(/[\s>+~]+/).pop().replace(/::?[a-z-]+(\([^)]*\))?/g, '');
    const hit = [...tail.matchAll(/([.#])([\w-]+)/g)].find(([, k, n]) => (k === '#' ? ids.has(n) : icon.has(n) && !text.has(n)) && !ICON_BORDER_OK.has(n));
    if (hit) bad.push(`${file}: ${sel} → border ${v}`);
  }
  assert.deepEqual(bad, [], 'icon buttons with a border (remove it, or name the owner\'s ask in ICON_BORDER_OK)');
  assert.match(read(pub('app.css')), /\.ajicon\{[^}]*border:0;[^}]*background:none/);
});


test('cue license notice covers only the shipped cues and exact official provenance sources', () => {
  const notice = read(pub('assets/CUE-LICENSE.md'));
  const cited = [...new Set(notice.match(/\bcue-[a-z-]+\.mp3\b/g))].sort();
  const shipped = files.map(rel).filter(f => /^assets\/cue-[a-z-]+\.mp3$/.test(f)).map(f => f.slice('assets/'.length)).sort();
  assert.deepEqual(cited, shipped, 'notice scope matches the six shipped cue files');
  const urls = [...new Set([...notice.matchAll(/\b(?:https?|wss?):\/\/[^\s"'<>)`]*/gi)].map(m => m[0]))].sort();
  assert.deepEqual(urls, [
    'https://elevenlabs.io/creative-terms',
    'https://help.elevenlabs.io/hc/en-us/articles/13313564601361-Can-I-publish-the-content-I-generate-on-the-platform',
  ], 'license citations are exactly the two reviewed official sources');
});

test('push kind metadata stores only the exact three categories; unknown keys and content are rejected', async () => {
  const descriptor=Object.getOwnPropertyDescriptor(globalThis,'localStorage');
  const windowDescriptor=Object.getOwnPropertyDescriptor(globalThis,'window');
  if(!windowDescriptor)Object.defineProperty(globalThis,'window',{configurable:true,value:{}});
  let value=null;const writes=[];
  Object.defineProperty(globalThis,'localStorage',{configurable:true,value:{
    getItem(key){return key==='aj.pushKinds'?value:null;},
    setItem(key,text){writes.push([key,text]);value=text;}
  }});
  try {
    const push=await import('../public/js/push.js');writes.length=0;
    assert.deepEqual(push.KINDS,['ask','reply','security']);
    for(const bad of ['["reply","conversation contents"]','{"reply":"message"}','["security",{"text":"private"}]']) {
      value=bad;assert.deepEqual(push.kinds(),['ask','reply','security']);
      await push.setKind('reply',false);
      assert.deepEqual(writes.at(-1),['aj.pushKinds','["ask","security"]']);
    }
    const before=writes.length;await push.setKind('aj.pushKinds.content',true);await push.setKind('message body',true);
    assert.equal(writes.length,before,'negative control: no unknown category or storage key');
    assert.ok(writes.every(([key,text])=>key==='aj.pushKinds'&&JSON.parse(text).every(k=>['ask','reply','security'].includes(k))));
  } finally {
    if(descriptor)Object.defineProperty(globalThis,'localStorage',descriptor);else delete globalThis.localStorage;
    if(!windowDescriptor)delete globalThis.window;
  }
});
