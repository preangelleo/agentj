// 0.30.84 r2 (chairman 2026-11-29): no red anywhere, solid Lotion / Noir buttons, every card and button ≥ 20 px from the
// viewport edges. This gate FAILS when
//   (a) shipped Web CSS / JS paints a danger / error / destructive style with a red colour — RED below, or any use of the
//       Strawberry Field token — or a danger token (--danger, --c-danger, --danger-line, --danger-bg, --menu-danger) still
//       resolves to red in the page (light + dark, page root, menu layer, confirm card, dialog card);
//   (b) at 390 × 844 (light + dark) the error page (the 「重置本机密钥」 variant), the shared #confirm card for the key reset and
//       for 「解除配对」, and the other confirm kinds this harness can open (ordinary, destructive, upgrade, the grown passkey
//       sheet) have a visible button or card edge closer than 20 px to a viewport edge — left / right always, top after
//       scrolling every scroller to the top, bottom after scrolling to the bottom;
//   (c) a button on those surfaces is not a solid fill (Lotion, Noir, or Peachy Feeling for a destructive action), carries a
//       ring of another colour, or has the same fill as the card it sits on.
// RED = hue within ±12° of 0° with HSL saturation > 35 % and lightness 15–93 %. Peachy Feeling #d97757 — the chairman's
// danger accent — sits at 14.8°, so the band stops at 12° (a ±20° band would forbid the required accent itself).
// Allowlist (explicit, file-level, justified): brand/palette.css is a byte copy of agentjarvis/brand/palette.css shared with
// agentj.app and the Dashboard; build.mjs overwrites it. Its danger tokens are re-pointed by web-owned app.css and (a) proves
// that at runtime. vendor/ is third-party code. Non-danger reds (the terminal's ANSI red, the recording dot, the colour
// pickers and robot colours an owner chooses) are not danger styles and are not matched by the context rule below.
//   node web/test/p0384-edges.mjs
//   P0384_EDGES_PUBLIC=<public/ of another tree> … the same checks on other bytes (the 0.30.83 bite proof)
//   P0384_EDGES_SHOTS=<dir> P0384_EDGES_TAG=<before|after> … chairman screenshots 0384r2-<tag>-<scene>-390-<theme>-<top|bottom>.png
import { mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { assertPeachyButtons, peachyButtons } from './peachy-buttons.mjs';
import { startWebServer, PUBLIC_DIR } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitState, waitFor, evaluate, shoot, sleep } from './browser.mjs';

const PUB = (process.env.P0384_EDGES_PUBLIC || PUBLIC_DIR).replace(/\/?$/, '/');
const SHOTS = process.env.P0384_EDGES_SHOTS || '', TAG = process.env.P0384_EDGES_TAG || 'after';
const OUT = process.env.P0384_EDGES_OUT || 'reports/qa/p0384/edges';
mkdirSync(OUT, { recursive: true }); if (SHOTS) mkdirSync(SHOTS, { recursive: true });
const J = JSON.stringify, failures = [], measured = [];
const fail = (what) => { failures.push(what); console.error('FAIL', what); };

// ---------------------------------------------------------------- (a) static: red danger styles in shipped CSS / JS
const ALLOW = new Map([['brand/palette.css', 'byte copy of agentjarvis/brand/palette.css (agentj.app + Dashboard); web re-points its danger tokens, checked at runtime']]);
const NAMED = { red: '#ff0000', darkred: '#8b0000', crimson: '#dc143c', firebrick: '#b22222', indianred: '#cd5c5c', maroon: '#800000',
  brown: '#a52a2a', lightcoral: '#f08080', salmon: '#fa8072', tomato: '#ff6347', pink: '#ffc0cb', lightpink: '#ffb6c1', hotpink: '#ff69b4' };
export function hsl(r, g, b) {
  r /= 255; g /= 255; b /= 255;
  const max = Math.max(r, g, b), min = Math.min(r, g, b), l = (max + min) / 2, d = max - min;
  if (!d) return [0, 0, l];
  const s = d / (1 - Math.abs(2 * l - 1));
  const h = max === r ? 60 * (((g - b) / d) % 6) : max === g ? 60 * ((b - r) / d + 2) : 60 * ((r - g) / d + 4);
  return [(h + 360) % 360, s, l];
}
export const isRedHsl = (h, s, l) => (h <= 12 || h >= 348) && s > 0.35 && l >= 0.15 && l <= 0.93;
const hexRgb = (x) => { x = x.replace('#', ''); if (x.length <= 4) x = [...x.slice(0, 3)].map((c) => c + c).join(''); return [0, 2, 4].map((i) => parseInt(x.slice(i, i + 2), 16)); };
/** Every red colour literal in a CSS value / JS line. */
export function redLiterals(text) {
  const out = [];
  for (const m of text.matchAll(/#([0-9a-f]{8}|[0-9a-f]{6}|[0-9a-f]{3,4})(?![0-9a-z_-])/gi)) if (isRedHsl(...hsl(...hexRgb(m[1])))) out.push(m[0]);
  for (const m of text.matchAll(/rgba?\(\s*([\d.]+%?)[\s,]+([\d.]+%?)[\s,]+([\d.]+%?)/gi)) {
    const v = m.slice(1, 4).map((x) => x.endsWith('%') ? parseFloat(x) * 2.55 : parseFloat(x));
    if (isRedHsl(...hsl(...v))) out.push(m[0]);
  }
  for (const m of text.matchAll(/hsla?\(\s*(-?[\d.]+)(?:deg)?[\s,]+([\d.]+)%[\s,]+([\d.]+)%/gi))
    if (isRedHsl(((parseFloat(m[1]) % 360) + 360) % 360, parseFloat(m[2]) / 100, parseFloat(m[3]) / 100)) out.push(m[0]);
  for (const m of text.matchAll(/(?<![\w-])([a-z]+)(?![\w-])/gi)) if (NAMED[m[1].toLowerCase()] && isRedHsl(...hsl(...hexRgb(NAMED[m[1].toLowerCase()])))) out.push(m[1]);
  return out;
}
const DANGER = /danger|destruct|error|\berr\b|-err\b|\berr-|[^a-z]bad\b|-bad\b|\bbad-|fail|refus|revok|reject|estop|invalid|warn|delet|\bdel\b|-del\b|unpair|unbind|conflict|msgerr/i;
/** [selector, property, value, line] of every declaration in a stylesheet (comments, strings and at-rule nesting handled). */
export function declarations(css) {
  css = css.replace(/\/\*[\s\S]*?\*\//g, (c) => c.replace(/[^\n]/g, ' '));
  const out = [], stack = []; let buf = '', quote = '', line = 1, startLine = 1, paren = 0;
  for (const ch of css) {
    if (ch === '\n') line++;
    if (quote) { buf += ch; if (ch === quote) quote = ''; continue; }
    if (ch === '"' || ch === "'") { quote = ch; buf += ch; continue; }
    if (ch === '(') paren++; if (ch === ')') paren--;
    if (ch === '{' && !paren) { stack.push(buf.trim()); buf = ''; startLine = line; continue; }
    if ((ch === ';' && !paren) || ch === '}') {
      const d = buf.trim(); buf = '';
      const i = d.indexOf(':');
      if (stack.length && i > 0) {
        const selector = [...stack].reverse().find((s) => !s.startsWith('@')) || stack.at(-1);
        out.push([selector, d.slice(0, i).trim(), d.slice(i + 1).trim(), startLine]);
      }
      if (ch === '}') stack.pop();
      startLine = line; continue;
    }
    if (!buf.trim()) startLine = line;
    buf += ch;
  }
  return out;
}
function walk(dir) { return readdirSync(dir).flatMap((n) => { const p = join(dir, n); return statSync(p).isDirectory() ? walk(p) : [p]; }); }
export function staticScan(pub) {
  const hits = [], files = walk(pub).map((p) => relative(pub, p)).filter((r) => !r.startsWith('vendor/') && !r.startsWith('.preview/'));
  const css = files.filter((r) => r.endsWith('.css')), js = files.filter((r) => /\.m?js$/.test(r) && !/(^|\/)locale-|^i18n\.js$|^sw\.js$/.test(r));
  // tokens a web-owned rule defines red (strawberry by name, or a red literal); palette.css definitions count unless web re-points them
  const red = new Set(), webDefined = new Set(), paletteRed = new Set();
  const decl = Object.fromEntries(css.map((r) => [r, declarations(readFileSync(join(pub, r), 'utf8'))]));
  for (const [r, ds] of Object.entries(decl)) for (const [, prop, value] of ds) if (prop.startsWith('--')) {
    const isRed = /strawberry/i.test(value) || redLiterals(value).length > 0;
    if (ALLOW.has(r)) { if (isRed) paletteRed.add(prop); } else { webDefined.add(prop); if (isRed) red.add(prop); }
  }
  for (const p of paletteRed) if (!webDefined.has(p)) red.add(p);
  for (let changed = true; changed;) {   // a token defined as var(<red token>) is red too
    changed = false;
    for (const [r, ds] of Object.entries(decl)) if (!ALLOW.has(r)) for (const [, prop, value] of ds)
      if (prop.startsWith('--') && !red.has(prop) && [...value.matchAll(/var\(\s*(--[\w-]+)/g)].some((m) => red.has(m[1]))) { red.add(prop); changed = true; }
  }
  for (const [r, ds] of Object.entries(decl)) {
    if (ALLOW.has(r)) continue;
    for (const [selector, prop, value, line] of ds) {
      const refs = [...value.matchAll(/var\(\s*(--[\w-]+)/g)].map((m) => m[1]);
      const context = `${selector} ${prop} ${refs.join(' ')}`;
      const why = [];
      if (/strawberry/i.test(prop + value)) why.push('Strawberry Field token');
      if (DANGER.test(context)) {
        const lits = redLiterals(value); if (lits.length) why.push('red ' + lits.join(','));
        const toks = refs.filter((t) => red.has(t)); if (toks.length) why.push('red token ' + toks.join(','));
      }
      if (why.length) hits.push(`${r}:${line} ${selector.slice(0, 80)} { ${prop}: ${value.slice(0, 90)} } — ${why.join('; ')}`);
    }
  }
  for (const r of js) readFileSync(join(pub, r), 'utf8').split('\n').forEach((l, i) => {
    if (/strawberry/i.test(l) && /style|color|background|setProperty/i.test(l)) hits.push(`${r}:${i + 1} Strawberry Field token in an inline style`);
    else if (DANGER.test(l) && /style|color|background|setProperty|fill|stroke/i.test(l) && redLiterals(l).length) hits.push(`${r}:${i + 1} red ${redLiterals(l).join(',')} in a danger inline style`);
  });
  return hits;
}

const hits = staticScan(PUB);
for (const h of hits) fail('static ' + h);
console.log(`${hits.length ? 'FAIL' : 'ok'} static scan: ${hits.length} red danger styles`);

// ---------------------------------------------------------------- (b) + (c) runtime, 390 × 844, light + dark
const web = await startWebServer({ publicDir: PUB }), fake = await startFakeHost(), browser = await launch();
const HOOK = `(() => { const raw = IDBFactory.prototype.open; window.__ajRawOpen = (name, v) => raw.call(indexedDB, name, v); })()`;
// Break this page's device key: the record stays, its private half is gone → present but unusable (as p0384-keyreset.mjs).
const BREAK = `new Promise((res, rej) => { const r = __ajRawOpen('agentjarvis'); r.onupgradeneeded = () => r.result.createObjectStore('kv');
  r.onsuccess = () => { const d = r.result, tx = d.transaction('kv', 'readwrite'), st = tx.objectStore('kv');
    const a = st.get('device'), b = st.get('device2');
    b.onsuccess = () => { const rec = a.result || b.result; const pub = rec ? rec.pub : new Uint8Array(32).fill(9);
      st.delete('device2'); st.put({ pub, broken: true }, 'device'); };
    tx.oncomplete = () => { d.close(); res(true); }; tx.onerror = () => { d.close(); rej(tx.error); }; }; r.onerror = () => rej(r.error); })`;
const SCROLL = (y) => `(()=>{for(const e of [document.scrollingElement, ...document.querySelectorAll('body *')]) if (e && e.scrollHeight > e.clientHeight + 1 && getComputedStyle(e).overflowY !== 'visible' || e === document.scrollingElement) e.scrollTop = ${y}; return true})()`;
const inModule = (p, name, script) => evaluate(p, `import('./js/${name}.js').then(m=>{${script}; return true})`);

/** Measure one surface: root = the page / card element, card = the drawn card (null for a page). Runs in the page. */
function probe(rootSel, cardSel, pos) {
  const vv = visualViewport, W = vv?.width || innerWidth, H = vv?.height || innerHeight, M = 20;
  const parse = (v) => { const n = v.match(/[\d.]+/g)?.map(Number) || []; return { rgb: n.slice(0, 3).map(Math.round), a: n[3] ?? 1, css: v }; };
  const hex = ({ rgb }) => '#' + rgb.map((x) => x.toString(16).padStart(2, '0')).join('');
  const root = document.querySelector(rootSel), card = cardSel ? document.querySelector(cardSel) : null;
  const shown = (n) => n && n.getClientRects().length && n.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true });
  const out = { W, H, items: [], edges: [] };
  const clipOf = (n) => { let r = n.getBoundingClientRect(), [l, t, rt, b] = [r.left, r.top, r.right, r.bottom];
    for (let p = n.parentElement; p; p = p.parentElement) { const s = getComputedStyle(p); if (/(auto|scroll|hidden|clip)/.test(s.overflowY + s.overflowX)) {
      const q = p.getBoundingClientRect(); l = Math.max(l, q.left); t = Math.max(t, q.top); rt = Math.min(rt, q.right); b = Math.min(b, q.bottom); } }
    return { l, t, r: rt, b }; };
  const check = (n, label) => {
    const c = clipOf(n); if (c.r <= c.l || c.b <= c.t || c.b <= 0 || c.t >= H) return;   // scrolled out of view
    const e = { label, left: Math.round(c.l), right: Math.round(W - c.r), top: Math.round(c.t), bottom: Math.round(H - c.b) };
    out.edges.push(e);
    if (e.left < M || e.right < M) out.items.push(`${label} ${e.left}/${e.right} px from the left/right edge`);
    if (pos === 'top' && e.top < M) out.items.push(`${label} ${e.top} px from the top edge`);
    if (pos === 'bottom' && e.bottom < M) out.items.push(`${label} ${e.bottom} px from the bottom edge`);
    if (card && n === card && !grow) { if (e.top < M) out.items.push(`${label} ${e.top} px from the top edge`); if (e.bottom < M) out.items.push(`${label} ${e.bottom} px from the bottom edge`); }
  };
  // A grown sheet (data-popup-system="grow") is edge-attached by the shared popup system: it spans the width and stands on the
  // waterline, so only its buttons are held to the 20 px rule; every floating (centred) card is held on all four sides.
  const grow = root.dataset.popupSystem === 'grow';
  if (card && shown(card) && !grow) check(card, 'card');
  // a page's own cards (notices, hints, the two-id box) are cards too
  if (!card) for (const n of root.querySelectorAll('.note,.hint,.twoid')) if (shown(n) && !n.closest('[hidden]')) check(n, '#' + (n.id || n.className.split(' ')[0]) + ' card');
  const surface = parse(getComputedStyle(card || document.body).backgroundColor);
  const surfaceFill = card ? surface : parse(getComputedStyle(document.querySelector('#app') || document.body).backgroundColor);
  out.surface = hex(surface);
  out.buttons = [];
  for (const b of root.querySelectorAll('button,[role="button"],a.aj-action')) {
    if (!shown(b) || b.closest('[hidden]')) continue;
    const s = getComputedStyle(b), label = '#' + (b.id || b.className.split(' ')[0]) + ' 「' + b.textContent.trim().slice(0, 16) + '」';
    check(b, label);
    const fill = parse(s.backgroundColor), ink = parse(s.color);
    const ring = ['Top', 'Right', 'Bottom', 'Left'].filter((k) => parseFloat(s['border' + k + 'Width']) > 0).map((k) => parse(s['border' + k + 'Color']));
    out.buttons.push({ label, icon: !b.textContent.trim(), fill: fill.a ? hex(fill) : 'transparent', ink: hex(ink), ring: ring.map(hex), image: s.backgroundImage, danger: b.classList.contains('aj-action--danger') });
  }
  out.surfaceFill = surfaceFill.a ? hex(surfaceFill) : 'transparent';
  const tokens = {};
  for (const [where, n] of [['root', document.documentElement], ['card', card || root], ['menu', document.getElementById('settings')], ['dialog', document.querySelector('.ajmodal.dlgcard')]])
    if (n) for (const t of ['--danger', '--c-danger', '--danger-line', '--danger-bg', '--menu-danger', '--strawberry-field']) { const v = getComputedStyle(n).getPropertyValue(t).trim(); if (v) tokens[where + ' ' + t] = v; }
  out.tokens = tokens;
  return out;
}
const LOTION = '#faf9f5', NOIR = '#2c2b26', PEACHY = '#d97757';
const tokenRed = (v) => { const m = v.match(/^#([0-9a-f]{3,8})$/i) || v.match(/rgba?\(([^)]*)\)/i); if (!m) return false; return redLiterals(v).length > 0; };
async function measure(p, theme, scene, rootSel, cardSel, { both = true } = {}) {
  for (const pos of both ? ['top', 'bottom'] : ['top']) {
    await evaluate(p, SCROLL(pos === 'top' ? 0 : 1e6)); await sleep(250);
    const m = await evaluate(p, `(${probe.toString()})(${J(rootSel)},${J(cardSel)},${J(pos)})`);
    const peachyPaints = await peachyButtons(p, rootSel);
    try { assertPeachyButtons(peachyPaints, `${scene} ${theme} ${pos}`); }
    catch (error) { fail(error.message); }
    measured.push({ scene, theme, pos, edges: m.edges, buttons: m.buttons, surface: m.surface, peachyPaints });
    for (const i of m.items) fail(`${scene} ${theme} ${pos}: ${i}`);
    for (const b of m.buttons) {
      // icon-only controls (the inline ⧉ copy glyph of a code chip, a notice's copy icon) are glyphs, not labelled buttons:
      // held to the 20 px edges above, not to the fill rule (reported separately)
      if (b.icon) continue;
      const want = b.danger ? [PEACHY] : [LOTION, NOIR];
      const surf = cardSel ? m.surface : m.surfaceFill;
      if (!want.includes(b.fill) || b.image !== 'none') fail(`${scene} ${theme}: ${b.label} fill ${b.fill} is not solid ${want.join('/')}`);
      else if (b.fill === surf) fail(`${scene} ${theme}: ${b.label} fill ${b.fill} matches its surface (reads as text-only)`);
      for (const c of [b.fill, b.ink, ...b.ring]) if (tokenRed(c)) fail(`${scene} ${theme}: ${b.label} paints red ${c}`);
    }
    for (const [k, v] of Object.entries(m.tokens)) if (tokenRed(v)) fail(`${scene} ${theme}: token ${k} resolves to red ${v}`);
    if (SHOTS && ['m4confirm', 'errorpage', 'unpair'].includes(scene)) writeFileSync(join(SHOTS, `0384r2-${TAG}-${scene}-390-${theme}-${pos}.png`), await shoot(p));
    writeFileSync(join(OUT, `${TAG}-${scene}-390-${theme}-${pos}.png`), await shoot(p));
  }
  await evaluate(p, SCROLL(0));
}
const openConfirm = async (p) => { await waitFor(p, `!document.getElementById('confirm').hidden`); await sleep(500); };
const closeConfirm = async (p) => { await evaluate(p, `(()=>{const b=document.getElementById('confirm-no'); if(!document.getElementById('confirm').hidden) b.click(); return true})()`); await waitFor(p, `document.getElementById('confirm').hidden`); await sleep(200); };
const M4 = { title: '重置本机密钥？', text: '会删除这个浏览器里坏掉的设备密钥和配对记录，删除后无法恢复。接着在Agent J 主机上运行 `agentj pair`，重新配对这台设备。', yes: '重置并重新配对' };   // web.zh.json error.keyReset*

try {
  for (const theme of ['light', 'dark']) {
    fake.reset(); fake.st.prefs = { appearance: { language: 'zh', theme } };
    const p = await newPage(browser, 390, 844, theme, { touch: true, allow: [web.url, fake.relay + '/'] });
    await p.send('Page.addScriptToEvaluateOnNewDocument', { source: HOOK });
    try {
      await navigate(p, 'about:blank'); await navigate(p, fake.newPairing(web.url + '?lang=zh'));
      await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
      await evaluate(p, `(()=>{for(const id of ['phone-env-dismiss','a2hs-ok','confirm-no']){const b=document.getElementById(id);if(b?.offsetParent)b.click()}return true})()`);
      await fake.send({ t: 'status', s: 'idle', name: 'Agent J' }); await sleep(300);
      // the ordinary and the destructive confirm from the chat
      await inModule(p, 'ui', `void m.confirmSheet('清空这段对话？', '清空后，这段对话里的消息会从这台手机上移走。', '清空')`);
      await openConfirm(p); await measure(p, theme, 'ordinary', '#confirm', '#confirm>.box', { both: false }); await closeConfirm(p);
      await inModule(p, 'ui', `void m.confirmSheet('结束这个排队任务？', '结束后，这个任务不会再继续。', '结束任务', true)`);
      await openConfirm(p); await measure(p, theme, 'destructive', '#confirm', '#confirm>.box', { both: false }); await closeConfirm(p);
      // the upgrade card (host upg_card) and the grown passkey sheet
      const id = '1'.repeat(32);
      await fake.send({ t: 'upg_card', id, from: '0.30.83', to: '0.30.84', ttl: 90, items: [{ k: 'queue', n: 1 }] });
      await waitFor(p, `document.getElementById('confirm').dataset.kind === 'upg' && !document.getElementById('confirm').hidden`).catch(() => {});
      if (await evaluate(p, `!document.getElementById('confirm').hidden`)) {
        await sleep(400); await measure(p, theme, 'upgrade', '#confirm', '#confirm>.box', { both: false });
        await inModule(p, 'upgcard', `m.done({id:${J(id)}})`); await waitFor(p, `document.getElementById('confirm').hidden`).catch(() => {});
      } else fail(`upgrade ${theme}: the upgrade confirm did not open`);
      await inModule(p, 'pkassist', `void m.pkSheet('local','在这台遥控器验证','通过本机通行密钥继续。','继续验证')`);
      await openConfirm(p); await measure(p, theme, 'passkey-grow', '#confirm', '#confirm>.box', { both: false }); await closeConfirm(p);
      // 「解除配对」 from Settings
      await inModule(p, 'settings', 'm.open()'); await sleep(500);
      await waitFor(p, "document.querySelector('#unpair').checkVisibility()");
      const settings = await evaluate(p, `(() => {
        const button = document.querySelector('#unpair');
        button.scrollIntoView({block:'center',behavior:'instant'});
        const { left, right, top, bottom } = button.getBoundingClientRect();
        const hit = left >= 0 && right <= innerWidth && top >= 0 && bottom <= innerHeight
          && button.contains(document.elementFromPoint((left + right) / 2, (top + bottom) / 2));
        return { theme: document.documentElement.dataset.theme, hit };
      })()`);
      if (settings.theme !== theme || !settings.hit) fail(`settings ${theme}: incorrect theme or offscreen unpair button`);
      const unpairPaint = await peachyButtons(p, '#unpair');
      if (unpairPaint.length !== 1) fail(`settings ${theme}: #unpair has no solid Peachy fill`);
      try { assertPeachyButtons(unpairPaint, `settings ${theme}`); }
      catch (error) { fail(error.message); }
      if (SHOTS) writeFileSync(join(SHOTS, `settings-unpair-390-${theme}.png`), await shoot(p));
      await evaluate(p, "document.querySelector('#unpair').click()");
      await openConfirm(p); await measure(p, theme, 'unpair', '#confirm', '#confirm>.box'); await closeConfirm(p);
      await inModule(p, 'settings', 'm.close()'); await sleep(300);
      // the error page from a present-but-unusable device key, then its confirm
      await evaluate(p, BREAK);
      await navigate(p, 'about:blank'); await navigate(p, web.url + '?lang=zh');
      await waitFor(p, `!document.getElementById('error-view').hidden`, 20000); await sleep(400);
      await measure(p, theme, 'errorpage', '#pages', null);
      const action = await evaluate(p, `document.getElementById('retry').dataset.action`);
      if (action === 'keyreset') await evaluate(p, `(()=>{document.getElementById('retry').click();return true})()`);
      else {   // bytes without the M4 entry (0.30.83): the same shared card with the M4 words, so the card itself is still measured
        fail(`errorpage ${theme}: the error page offers ${J(action)}, not 「重置本机密钥」`);
        await inModule(p, 'ui', `void m.confirmSheet(${J(M4.title)}, ${J(M4.text)}, ${J(M4.yes)})`);
      }
      await openConfirm(p); await measure(p, theme, 'm4confirm', '#confirm', '#confirm>.box'); await closeConfirm(p);
      if (p.problems.some((x) => /exception/.test(x))) fail(`${theme}: page exceptions ${J(p.problems.filter((x) => /exception/.test(x)))}`);
    } finally { await p.dispose(); }
  }
} finally {
  writeFileSync(join(OUT, `${TAG}-measurements.json`), J({ pub: PUB === PUBLIC_DIR.replace(/\/?$/, '/') ? 'tree' : 'other', staticHits: hits, failures, measured }, null, 2) + '\n');
  await browser.close(); await fake.stop(); await web.stop();
}
console.log(`${failures.length ? 'FAIL' : 'PASS'} p0384-edges: ${failures.length} failures, ${measured.length} measured views`);
process.exit(failures.length ? 1 : 0);
