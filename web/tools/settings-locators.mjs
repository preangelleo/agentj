/** 0389 Settings locator registry (chairman 12-02: every Settings section, switch, field and button has a stable locator; a
 *  button in the chat takes the owner straight to it). Source of truth = public/js/setloc-registry.js (a module: CSP lets the
 *  page import, never fetch, JSON). This tool derives the locators from public/index.html:
 *    pages    the Settings views (#set-main and every .setsub)          loc = id without "set-"     e.g. tts
 *    sections .setcard                                                   loc = id without "set-"     e.g. s-look
 *    rows     .setrow / .setnav / .setid / details.setfold              loc = id without "set-", else "row." + its label key
 *    controls button / input / select / textarea / [role=switch]        loc = id without "set-", else "<row loc>/<attr>=<value>"
 *  --check  every derived locator is registered with the same selector/page/kind, and every registered locator still exists
 *           (a renamed or removed one moves to RETIRED with its new home: locators are never silently dropped)
 *  --write  rewrite the registry from the page, keeping RETIRED; refuses when a registered locator vanished without RETIRED. */
import {readFileSync, writeFileSync} from 'node:fs';
import {fileURLToPath, pathToFileURL} from 'node:url';
import path from 'node:path';
import {parseHtml} from './generate-node-owners.mjs';
const web = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const REG = path.join(web, 'public/js/setloc-registry.js');
const PAGE_OF = {'set-main': 'main', 'set-local-files': 'files'};
const pageName = id => PAGE_OF[id] || id.replace(/^set-/, '');
const strip = id => id.replace(/^set-/, '');
const LOC = /^[A-Za-z0-9][A-Za-z0-9._=/-]{0,119}$/;
export {LOC};
const CTL = n => ['button', 'input', 'select', 'textarea'].includes(n.tag) || n.attrs.role === 'switch';
const ROW = n => ['setrow', 'setnav', 'setid'].some(c => n.classes.includes(c)) || (n.tag === 'details' && n.classes.includes('setfold'));
const SEC = n => n.classes.includes('setcard');
const esc = s => s.replace(/["\\]/g, '\\$&');
const own = (row, nodes) => nodes.filter(n => { for (let x = n.parent; x; x = x.parent) { if (x === row) return true; if (ROW(x)) return false; } return false; });
/** A row's stable name: its label's i18n key (else its first own i18n key, else the id of something in it). */
function rowName(row, nodes) {
  const kids = own(row, nodes);
  const lab = kids.find(n => n.classes.includes('setlab') && n.attrs['data-i18n']) || kids.find(n => n.attrs['data-i18n'] && !n.classes.includes('setnote'));
  const pick = lab ? {key: lab.attrs['data-i18n'], sel: `[data-i18n="${esc(lab.attrs['data-i18n'])}"]`, n: lab} : null;
  const idd = !pick && kids.find(n => n.attrs.id);
  const p = pick || (idd ? {key: idd.attrs.id.replace(/^set-/, ''), sel: '#' + idd.attrs.id, n: idd} : null);
  if (!p) return null;
  // a row inside another row (#tts-keys > details > .setrow): the outer one must not match too
  return {key: p.key, sel: p.n.parent === row ? `> ${p.sel}` : p.sel};
}
const SKIP_ATTR = /^data-(aj-|i18n|paired|unpaired|keywords|ix-|cc$|loc$)/;
function disc(n) {
  if (n.attrs.name && n.attrs.value) return {key: `${n.attrs.name}=${n.attrs.value}`, sel: `[name="${esc(n.attrs.name)}"][value="${esc(n.attrs.value)}"]`};
  for (const [k, v] of Object.entries(n.attrs)) if (k.startsWith('data-') && !SKIP_ATTR.test(k) && v) return {key: `${k.slice(5)}=${v}`, sel: `[${k}="${esc(v)}"]`};
  if (n.attrs['data-i18n']) return {key: n.attrs['data-i18n'], sel: `[data-i18n="${esc(n.attrs['data-i18n'])}"]`};
  if (n.attrs.name) return {key: 'name=' + n.attrs.name, sel: `[name="${esc(n.attrs.name)}"]`};
  return null;
}
export function deriveLocators(html) {
  const nodes = parseHtml(html), settings = nodes.find(n => n.attrs.id === 'settings');
  if (!settings) throw Error('no #settings');
  const within = (n, a) => { for (let x = n.parent; x; x = x.parent) if (x === a) return true; return false; };
  const inSet = nodes.filter(n => within(n, settings));
  const pageOf = n => { for (let x = n; x; x = x.parent) if (x.attrs.id === 'set-main' || x.classes.includes('setsub')) return x; return null; };
  const out = {}, problems = [];
  const add = (loc, e, n) => {
    if (!LOC.test(loc)) problems.push(`bad locator ${loc} (line ${n.line})`);
    else if (out[loc]) problems.push(`duplicate locator ${loc} (lines ${out[loc].line}, ${n.line})`);
    else out[loc] = {...e, line: n.line};
  };
  const rowLoc = new Map();
  for (const n of inSet) {
    const page = pageOf(n);
    if (!page) continue;                                     // header, search, unpaired links: not Settings content
    const pg = pageName(page.attrs.id);
    if (n === page) { add(pg, {sel: '#' + n.attrs.id, page: pg, kind: 'page'}, n); continue; }
    if (SEC(n)) {
      if (n.attrs.id) add(strip(n.attrs.id), {sel: '#' + n.attrs.id, page: pg, kind: 'section'}, n);
      continue;
    }
    if (ROW(n)) {
      let loc, sel;
      if (n.attrs.id) { loc = strip(n.attrs.id); sel = '#' + n.attrs.id; }
      else {
        const k = rowName(n, inSet);
        if (!k) { problems.push(`row without id or label key (line ${n.line})`); continue; }
        loc = 'row.' + k.key;
        sel = `#${page.attrs.id} .${n.classes.find(c => ['setrow', 'setnav', 'setid', 'setfold'].includes(c))}:has(${k.sel})`;
      }
      rowLoc.set(n, {loc, sel});
      add(loc, {sel, page: pg, kind: n.classes.includes('setnav') ? 'nav' : 'row'}, n);
      continue;
    }
    if (CTL(n)) {
      if (n.classes.includes('setsidebtn')) continue;      // the wide screen's section list: a way to a section, not a setting
      if (n.attrs.type === 'hidden') continue;
      const kind = n.attrs.role === 'switch' ? 'switch' : n.tag === 'button' ? 'button' : n.tag === 'select' ? 'select' : 'input';
      if (n.attrs.id) { add(strip(n.attrs.id), {sel: '#' + n.attrs.id, page: pg, kind}, n); continue; }
      let row = null; for (let x = n.parent; x && x !== page; x = x.parent) if (rowLoc.has(x)) { row = x; break; }
      let anchor = null; if (!row) for (let x = n.parent; x && x !== page; x = x.parent) if (x.attrs.id) { anchor = x; break; }
      const base = row ? rowLoc.get(row) : anchor ? {loc: strip(anchor.attrs.id), sel: '#' + anchor.attrs.id} : null;
      const d = disc(n);
      if (!base || !d) { problems.push(`control without a stable locator (line ${n.line}${base ? ', in ' + base.loc : ''})`); continue; }
      add(`${base.loc}/${d.key}`, {sel: `${base.sel} ${n.tag}${d.sel}`, page: pg, kind}, n);
    }
  }
  for (const e of Object.values(out)) delete e.line;
  return {locators: out, problems};
}
export async function loadRegistry(file = REG) {
  return import(pathToFileURL(file).href + '?t=' + Date.now());
}
export function compare(derived, reg) {
  const issues = [];
  for (const [loc, e] of Object.entries(derived)) {
    const r = reg.LOCATORS[loc];
    if (!r) issues.push(`unregistered: ${loc} (${e.sel}) — run tools/settings-locators.mjs --write`);
    else for (const k of ['sel', 'page', 'kind']) if (r[k] !== e[k]) issues.push(`drift: ${loc}.${k} registered ${JSON.stringify(r[k])}, page has ${JSON.stringify(e[k])}`);
  }
  for (const loc of Object.keys(reg.LOCATORS)) if (!derived[loc]) issues.push(`gone: ${loc} — move it to RETIRED with the locator that replaces it`);
  for (const [old, to] of Object.entries(reg.RETIRED || {})) {
    if (reg.LOCATORS[old]) issues.push(`retired and live: ${old}`);
    if (!reg.LOCATORS[to]) issues.push(`retired ${old} points to missing ${to}`);
  }
  return issues;
}
function render(locators, retired) {
  const lines = ['// GENERATED by tools/settings-locators.mjs --write from public/index.html. Do not edit LOCATORS by hand;',
    '// rename / removal: add `old: new` to RETIRED (kept by --write). public/js/setloc.js decides inline vs jump by kind.',
    '// 0389 (chairman 12-02): every Settings page, section, row, switch, field and button has a stable locator.',
    'export const LOCATORS = Object.freeze({'];
  for (const [loc, e] of Object.entries(locators)) lines.push(`  ${JSON.stringify(loc)}: Object.freeze(${JSON.stringify(e)}),`);
  lines.push('});', 'export const RETIRED = Object.freeze(' + JSON.stringify(retired, null, 2) + ');', '');
  return lines.join('\n');
}
if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const html = readFileSync(path.join(web, 'public/index.html'), 'utf8');
  const {locators, problems} = deriveLocators(html);
  if (problems.length) { console.error(problems.join('\n')); process.exit(2); }
  let reg = {LOCATORS: {}, RETIRED: {}};
  try { reg = await loadRegistry(); } catch (_) { /* first write */ }
  if (process.argv.includes('--write')) {
    const gone = Object.keys(reg.LOCATORS).filter(l => !locators[l] && !(reg.RETIRED || {})[l]);
    if (gone.length && !process.argv.includes('--first')) { console.error('vanished without RETIRED: ' + gone.join(', ')); process.exit(3); }
    writeFileSync(REG, render(locators, reg.RETIRED || {}));
    console.log(JSON.stringify({ok: true, locators: Object.keys(locators).length}));
  } else {
    const issues = compare(locators, reg);
    console.log(JSON.stringify({ok: !issues.length, locators: Object.keys(locators).length, issues}, null, 1));
    process.exit(issues.length ? 1 : 0);
  }
}
