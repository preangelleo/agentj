// 0389 (chairman 12-02): every Settings page, section, row, switch, field and button has a stable locator; the registry
// (public/js/setloc-registry.js) cannot drift from the page, a removed / renamed locator must be retired with its new home.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { deriveLocators, compare, LOC } from '../tools/settings-locators.mjs';
import { LOCATORS, RETIRED } from '../public/js/setloc-registry.js';
import { resolve, inlineable, LOC_SCHEME } from '../public/js/setloc.js';

const web = fileURLToPath(new URL('../', import.meta.url));
const html = readFileSync(web + 'public/index.html', 'utf8');
const PAGES = ['main', 'ios', 'remotes', 'mail', 'contacts', 'auth', 'imessage', 'cards', 'tts', 'notify', 'hooks', 'files', 'accts'];

test('the registry is exactly what the page has (tools/settings-locators.mjs --check)', () => {
  const r = spawnSync(process.execPath, [web + 'tools/settings-locators.mjs'], { encoding: 'utf8' });
  assert.equal(r.status, 0, r.stdout + r.stderr);
  const { locators, problems } = deriveLocators(html);
  assert.deepEqual(problems, []);
  assert.deepEqual(compare(locators, { LOCATORS, RETIRED }), []);
});

test('coverage: every Settings page, section, switch, select and field is located; nothing without a locator', () => {
  const kinds = {}; for (const e of Object.values(LOCATORS)) kinds[e.kind] = (kinds[e.kind] || 0) + 1;
  assert.equal(kinds.page, PAGES.length);
  for (const p of PAGES) assert.ok(Object.values(LOCATORS).some(e => e.kind === 'page' && e.page === p), p);
  assert.ok(kinds.section >= 10 && kinds.switch >= 30 && kinds.select >= 20 && kinds.input >= 30 && kinds.button >= 80 && kinds.row >= 60, JSON.stringify(kinds));
  const switches = (html.slice(html.indexOf('id="settings"')).match(/role="switch"/g) || []).length;
  assert.ok(kinds.switch >= switches - 2, `switches ${kinds.switch} / ${switches}`);   // two sit in the header, outside the pages
  for (const [loc, e] of Object.entries(LOCATORS)) {
    assert.match(loc, LOC);
    assert.ok(PAGES.includes(e.page), loc);
    assert.ok(e.sel.length < 260 && !/[<{}]/.test(e.sel), loc);
  }
});

test('drift guard: a renamed id, a removed row and a new unregistered control are each refused', () => {
  const renamed = deriveLocators(html.replace('id="set-pk-row"', 'id="set-passkey-row"')).locators;
  const issues = compare(renamed, { LOCATORS, RETIRED });
  assert.ok(issues.some(i => i.startsWith('gone: pk-row')), issues.join('\n'));
  assert.ok(issues.some(i => i.startsWith('unregistered: passkey-row')));
  // retiring the old locator with its new home is the only way through
  const reg2 = { LOCATORS: { ...Object.fromEntries(Object.entries(LOCATORS).filter(([l]) => l !== 'pk-row')), 'passkey-row': renamed['passkey-row'] }, RETIRED: { 'pk-row': 'passkey-row' } };
  assert.deepEqual(compare(renamed, reg2).filter(i => !i.startsWith('drift:')), []);
  const added = deriveLocators(html.replace('<div class="setrow" id="set-lang-row">', '<div class="setrow" id="set-lang-row"><button type="button" id="set-new-thing">x</button>')).locators;
  assert.ok(compare(added, { LOCATORS, RETIRED }).some(i => i.startsWith('unregistered: new-thing')));
  const noKey = deriveLocators(html.replace('<div class="setrow" id="set-lang-row">', '<div class="setrow" id="set-lang-row"><button type="button">x</button>'));
  assert.ok(noKey.problems.some(p => /control without a stable locator/.test(p)), 'a control with no id and nothing stable must be refused');
});

test('resolve: retired names follow their new home; unknown names resolve to nothing', () => {
  assert.equal(resolve('pk-row').sel, '#set-pk-row');
  assert.equal(resolve('nope'), null);
  assert.equal(resolve(''), null);
  for (const [old, to] of Object.entries(RETIRED)) assert.equal(resolve(old).loc, resolve(to).loc);
  assert.equal(inlineable(resolve('pk-row')), true);
  assert.equal(inlineable(resolve('s-safety')), false);
  assert.equal(inlineable(resolve('tts')), false);
  assert.equal(inlineable(resolve('remotes-open')), false);
  assert.match('settings:row.set.theme/set-theme=dark', LOC_SCHEME);
  assert.doesNotMatch('settings:javascript:alert(1)', LOC_SCHEME);
});

test('md.js: [label](settings:loc) → <span class="rset" data-loc>; anything else stays words', async () => {
  const src = readFileSync(web + 'public/js/md.js', 'utf8');
  assert.match(src, /function setRef\(raw\)/);
  assert.match(src, /tag: "rset", loc: rs/);
  assert.match(src, /sp\.className = "rset";/);
  const { RelayMD } = await import('../public/js/md.js');
  const nodes = JSON.stringify(RelayMD.parse('打开 [外观](settings:row.set.theme) 和 [坏的](settings:../x) 和 [脚本](settings:javascript:x)'));
  assert.match(nodes, /"tag":"rset","loc":"row\.set\.theme"/);
  assert.doesNotMatch(nodes, /"loc":"\.\.\/x"|"loc":"javascript/);
});

test('wiring: the reply links, the 「去设置」 notices and the one go(); the popup buttons exist', () => {
  const relay = readFileSync(web + 'public/js/relay.js', 'utf8'), app = readFileSync(web + 'public/app.js', 'utf8');
  const settings = readFileSync(web + 'public/js/settings.js', 'utf8');
  assert.match(relay, /linkSettings\(root,loc=>C\.goSetting\?\.\(loc\),t\)/);
  assert.match(relay, /toastAction\(t\('p435\.stopWhere'\), t\('loc\.go'\), \(\) => C\.goSetting\?\.\('estop'\)/);
  assert.match(relay, /C\.goSetting\?\.\('tts-keys'\)/);
  assert.match(app, /goSetting: loc => settings\.go\(loc\)/);
  assert.match(settings, /export async function go\(loc, \{ jumpOnly = false \} = \{\}\)/);
  assert.ok(resolve('estop') && resolve('tts-keys'), 'the notices point at registered locators');
  assert.match(html, /id="set-inline-done" class="aj-action"/);   // Lotion solid on the Noir card (P299)
  assert.match(html, /id="set-inline-all" class="aj-action"/);    // REVIEW-0388-round2-ui: solid as well, never a text-only button
});

test('the Agent\'s list (reply-components settings-link → agentj-reply-components skill) names only live locators', () => {
  const rc = JSON.parse(readFileSync(web + 'reply-components.json', 'utf8')).components.find(c => c.name === 'settings-link');
  assert.ok(rc, 'settings-link component');
  const named = [...rc.parameters.locator.matchAll(/(?:\. |· )([a-z][\w.=/-]+) /g)].map(m => m[1]);
  assert.ok(named.length >= 20, named.join(','));
  for (const l of named) assert.ok(resolve(l), 'unknown locator in the Agent\'s list: ' + l);
  const ex = /settings:([^)]+)\)/.exec(rc.example)[1];
  assert.ok(resolve(ex), ex);
  const skill = readFileSync(web + '../host/agentj/skills/agentj-reply-components/SKILL.md', 'utf8');
  assert.match(skill, /## settings-link/);
});
