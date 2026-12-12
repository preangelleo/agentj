import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { useOf } from '../public/js/useof.js';
const source = readFileSync(new URL('../public/js/use.js', import.meta.url), 'utf8');
function formatter(lang = 'en') {
  const dict = JSON.parse(readFileSync(new URL(`../i18n/web.${lang}.json`, import.meta.url), 'utf8'));
  const t = (key, args) => String(dict[key] ?? key.split('.').reduce((v, k) => v?.[k], dict) ?? key)
    .replace(/\{(\w+)\}/g, (_, k) => args?.[k] ?? `{${k}}`);
  const ctx = vm.createContext({ t });
  vm.runInContext(source.replace(/^import .*$/mg, '').replace(/^export \{.*$/mg, '').replaceAll('export ', ''), ctx);
  return ctx;
}
test('R0114 preserves bounded display-only estimate, never replaces paid usd', () => {
  const u = useOf({ i: 12, o: 3, usd_est: 0.012 });
  assert.equal(u.usd_est, 0.012); assert.equal(u.usd, null);
  for (const v of [-1, Infinity, NaN, '0.1', 1e7]) assert.equal(useOf({ i: 1, usd_est: v }).usd_est, null);
});
test('R0114 estimate uses existing approximate cost, actual paid amount wins', () => {
  const f = formatter();
  assert.equal(f.costText(useOf({ i: 12, usd_est: 0.012 })), '≈$0.01');
  assert.equal(f.costText(useOf({ i: 12, usd: 0.03, usd_est: 0.012 })), '$0.03');
  assert.equal(f.costText(useOf({ i: 12, usd: 0, usd_est: 0.012 })), '$0.0000');
});
test('R0114 API tokens without either price say unknown in the current language', () => {
  for (const [lang, text] of [['en', 'Unknown price'], ['zh', '未知价']]) {
    const f = formatter(lang), u = useOf({ s: 2, i: 12, o: 3 });
    assert.equal(f.costText(u), text); assert.ok(f.useShort(u).includes(text));
    assert.ok(f.useRows(u).some(row => row[1] === text));
  }
});
test('R0114 subscription and unmeasured turns keep existing presentation', () => {
  const f = formatter();
  assert.equal(f.costText(useOf({ i: 12, b: 'sub', usd_est: 1 })), 'subscription');
  assert.equal(f.useShort(useOf({ s: 2 })), '2.0 s');
  assert.equal(f.useShort(null), ''); assert.equal(f.costText(useOf({ s: 2 })), '—');
});
test('R0114 estimates cannot enter today totals or become paid totals', () => {
  const f = formatter();
  const d = f.sanitizeToday({ n: 1, i: 12, usd_est: 999, no_usd: 1 });
  assert.equal(d.usd, 0); assert.equal(d.usd_est, undefined);
  assert.ok(!f.todayText(d).includes('$')); assert.ok(!f.todayText(d).includes('999'));
});
