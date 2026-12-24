// vr-cloud-web-fast-1224: controls.css 「no text selection」 is one rule. It must name every registered owner and nothing else.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { expandOwners, ROOTS, selectionRule } from './vr-cloud-web-fast-1224-owners.mjs';

const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');
const CSS = read('../public/controls.css');

test('one rule carries every registered owner, each once', () => {
  const { owners, rule } = selectionRule(CSS);
  const sites = JSON.parse(read('../control-ownership-sites.json')), parts = JSON.parse(read('../component-ownership.json'));
  const registered = new Set([...sites.owners, ...parts.components.map((c) => c.namespace), ...Object.keys(parts.independentFamilies)]);
  assert.equal(new Set(owners).size, owners.length, 'no owner twice');
  for (const o of sites.owners) assert.ok(owners.includes(o), `registered owner without the rule: ${o}`);
  for (const o of owners) assert.ok(registered.has(o), `the rule names an owner nobody registered: ${o}`);
  assert.match(rule, /\{user-select:none;-webkit-user-select:none;-webkit-touch-callout:none;-webkit-tap-highlight-color:transparent;?\}$/);
  assert.equal(CSS.split(ROOTS + ':where(').length, 3, 'written once: the root, and everything in it');
});

test('the private variables of the 52 copies had no other reader and no writer: nothing to override', () => {
  assert.doesNotMatch(CSS, /-native-selection-/);
  for (const f of ['../public/app.css', '../public/brand/base.css', '../public/app.js', '../public/index.html']) assert.doesNotMatch(read(f), /-native-selection-/, f);
});

test('expandOwners gives back one rule per owner (the form the browser comparison uses)', () => {
  const { owners } = selectionRule(CSS), old = expandOwners(CSS);
  assert.equal(old.split('{user-select:var(').length - 1, owners.length);
  assert.ok(old.includes(`${ROOTS}:where([data-aj-owner="aj-account"])`));
});
