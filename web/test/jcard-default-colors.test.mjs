import assert from 'node:assert/strict';
import test from 'node:test';
import { DefaultCardColors, distance, MIN_ADJ } from '../public/js/jcard-default-colors.js';
import { DEFAULT_CARD_PALETTE as palette } from '../public/js/jcard-default-palette.js';

const clears = (fill, ...neighbours) => neighbours.every(other => distance(fill, other) >= MIN_ADJ);

function fixtureColors() {
  const upper = palette.find((fill, i) => palette.slice(i + 1).some(other => !clears(fill, other)));
  const lower = palette.find(fill => fill !== upper && !clears(fill, upper));
  const distant = palette.filter(fill => clears(fill, upper, lower));
  const first = distant[0];
  const second = distant.find(fill => clears(fill, first));
  const third = distant.find(fill => clears(fill, first, second));
  return { upper, lower, first, second, third };
}

function fixtureAllocator(t, order, fills) {
  const key = 'aj.card-default-colors.v1.reorder-test';
  const storage = new Map([[key, JSON.stringify({ order, fills })]]);
  const original = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    value: { getItem: id => storage.get(id), setItem: (id, value) => storage.set(id, value) },
  });
  t.after(() => {
    if (original) Object.defineProperty(globalThis, 'localStorage', original);
    else delete globalThis.localStorage;
  });
  return () => new DefaultCardColors('reorder-test');
}

function assertRecolour(t, order, next, fills, custom, target) {
  const openAllocator = fixtureAllocator(t, order, fills);
  const allocator = openAllocator();
  const effective = id => custom[id] ?? allocator.get(id);

  for (let i = 1; i < order.length; i++) {
    assert.ok(clears(effective(order[i]), effective(order[i - 1])));
  }
  allocator.assign(next, Object.keys(fills), custom);

  const expected = { ...fills };
  if (target) {
    const i = next.indexOf(target);
    const neighbours = [next[i - 1], next[i + 1]].filter(Boolean).map(effective);
    const reserved = new Set([...Object.values(fills), ...Object.values(custom)]);
    expected[target] = palette.find(fill => !reserved.has(fill) && clears(fill, ...neighbours));
    assert.ok(expected[target], 'fixture needs an available replacement');
  }
  const reloaded = openAllocator();
  for (const [id, fill] of Object.entries(expected)) {
    assert.equal(allocator.get(id), fill, id);
    assert.equal(reloaded.get(id), fill, id + ' persists after reload');
  }
  for (let i = 1; i < next.length; i++) {
    const [upper, lower] = [next[i - 1], next[i]];
    if (custom[upper] && custom[lower]) {
      assert.ok(!clears(effective(upper), effective(lower)), 'the explicit pair keeps its conflict');
    } else {
      assert.ok(clears(effective(upper), effective(lower)), upper + ' / ' + lower);
    }
  }
}

for (const [label, fixed, target] of [
  ['chooses the lower card', [], 'lower'],
  ['chooses the upper card when the lower card has a custom colour', ['lower'], 'upper'],
  ['keeps both colours when both are custom', ['upper', 'lower'], null],
]) {
  test('reorder departure conflict ' + label, t => {
    const { upper, lower, first, second, third } = fixtureColors();
    const order = ['upper', 'moved', 'lower', 'middle', 'tail'];
    const next = ['upper', 'lower', 'middle', 'moved', 'tail'];
    const fills = { upper, lower, moved: first, middle: second, tail: third };
    const custom = Object.fromEntries(fixed.map(id => [id, fills[id]]));
    assertRecolour(t, order, next, fills, custom, target);
  });
}

test('a moved card takes priority over a card that just became visible', t => {
  const { upper, lower, first, second, third } = fixtureColors();
  const order = ['lead', 'moved', 'middle', 'tail'];
  const next = ['lead', 'middle', 'tail', 'moved', 'visible'];
  const fills = { lead: first, moved: upper, middle: second, tail: third, visible: lower };
  assertRecolour(t, order, next, fills, {}, 'moved');
});

test('a newly visible upper card does not take priority over the lower card during a reorder', t => {
  const { upper, lower, first, second, third } = fixtureColors();
  const order = ['lead', 'moved', 'lower', 'middle'];
  const next = ['lead', 'visible', 'lower', 'middle', 'moved'];
  const fills = { lead: first, moved: second, lower, middle: third, visible: upper };
  assertRecolour(t, order, next, fills, {}, 'lower');
});
