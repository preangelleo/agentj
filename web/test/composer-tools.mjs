import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { evaluate } from './browser.mjs';

const expected = JSON.parse(readFileSync(new URL('./composer-tools-0.30.85.json', import.meta.url)));
const buttonSelector = 'button,[role="button"],input:is([type="button"],[type="submit"],[type="reset"]),a[href]';

function measureToolbar(selector) {
  const row = document.querySelector('#tools');
  const origin = row.getBoundingClientRect();
  const measure = (node, fields) => {
    const style = getComputedStyle(node);
    return Object.fromEntries(fields.split(' ').map(field => [field, style.getPropertyValue(field)]));
  };
  const geometry = node => {
    const { x, y, width, height } = node.getBoundingClientRect();
    return [x - origin.x, y - origin.y, width, height].map(value => Math.round(value * 64) / 64);
  };
  return {
    width: origin.width,
    row: measure(row, 'display column-gap row-gap padding margin align-items justify-items background-color'),
    buttons: [...row.querySelectorAll(selector)].map(button => {
      const icon = button.querySelector('svg');
      return {
        id: button.id,
        bounds: geometry(button),
        style: measure(button, 'appearance -webkit-tap-highlight-color display background-color background-image color border-top border-right border-bottom border-left border-radius outline-style outline-width outline-offset box-shadow opacity padding margin flex-direction align-items justify-content gap min-width overflow position white-space'),
        iconStyle: icon && measure(icon, 'display width height fill stroke stroke-width stroke-linecap stroke-linejoin flex-shrink opacity'),
        artwork: icon?.outerHTML ?? null,
      };
    }),
  };
}

export async function assertComposerToolbar(page, width, label) {
  const measured = await evaluate(page, `(${measureToolbar})(${JSON.stringify(buttonSelector)})`);
  const saved = expected.viewports[width];
  assert.ok(saved, `${label} has a signed 0.30.85 baseline`);
  assert.equal(measured.width, saved.width, `${label} row width`);
  assert.deepEqual(measured.row, saved.row, `${label} row spacing`);
  const known = expected.buttons.map(button => button.id);
  const actualOrder = measured.buttons.map(button => button.id).filter(id => known.includes(id));
  assert.deepEqual(actualOrder, known, `${label} keeps the signed default order and all five controls`);
  for (const button of measured.buttons) {
    const name = button.id || '(unnamed button)';
    const old = expected.buttons.find(item => item.id === button.id);
    assert.equal(button.style['background-color'], 'rgba(0, 0, 0, 0)', `${label} ${name} has a transparent background`);
    assert.equal(button.style['background-image'], 'none', `${label} ${name} has no background image`);
    for (const side of ['top', 'right', 'bottom', 'left']) {
      assert.match(button.style[`border-${side}`], /^1px dashed /, `${label} ${name} ${side} border`);
    }
    assert.deepEqual(button.style, { ...expected.style, ...old?.style }, `${label} ${name} computed button style`);
    assert.deepEqual(button.iconStyle, { ...expected.iconStyle, ...old?.iconStyle }, `${label} ${name} computed icon style`);
    if (old) {
      assert.deepEqual(button.bounds, saved.bounds[button.id], `${label} ${name} size and position`);
      assert.equal(createHash('sha256').update(button.artwork).digest('hex'), old.artwork, `${label} ${name} SVG artwork`);
    } else {
      assert.equal(button.bounds[3], saved.bounds[known[0]][3], `${label} ${name} target height`);
    }
  }
  return measured;
}
