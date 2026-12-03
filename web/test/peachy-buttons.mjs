// Discover controls by computed fill so new Peachy buttons in a scene enter the same guard.
import assert from 'node:assert/strict';
import { evaluate } from './browser.mjs';

function measurePeachyButtons(selector) {
  const root = document.querySelector(selector);
  const controls = 'button,[role="button"],[role="tab"],input:is([type="button"],[type="submit"],[type="reset"]),a:is(.aj-action,.aj-icon-action,.aj-navigation-action,.aj-btn)';
  const peachy = 'rgb(217, 119, 87)';
  const canvas = document.createElement('canvas').getContext('2d');
  const normalize = color => {
    if (!CSS.supports('color', color)) return color;
    canvas.fillStyle = '#000';
    canvas.fillStyle = color;
    return canvas.fillStyle;
  };
  const shown = node => node.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true });
  const label = node => node.id ? '#' + node.id : node.localName + '[' +
    (node.getAttribute('aria-label') || node.getAttribute('class') || node.getAttribute('role') || '') + ']';
  const solidPeachy = style => normalize(style.backgroundColor) === normalize(peachy) && style.backgroundImage === 'none';
  const hasPeachyFill = button => {
    if (solidPeachy(getComputedStyle(button))) return true;
    // A positioned pill behind the label can paint the control independently of its transparent hit area.
    return ['::before', '::after'].some(pseudo => {
      const paint = getComputedStyle(button, pseudo);
      return paint.content !== 'none' && paint.position === 'absolute' && Number(paint.zIndex) < 0 && solidPeachy(paint);
    });
  };
  const buttons = [...(root.matches(controls) ? [root] : []), ...root.querySelectorAll(controls)];
  return buttons.filter(button => shown(button) && hasPeachyFill(button)).map(button => {
    const paints = [];
    const record = (node, property, value) => paints.push({ node, property, value: normalize(value) });
    for (const node of [button, ...button.querySelectorAll('*')]) {
      if (!shown(node) || node.closest(controls) !== button || node.closest('defs,symbol,clipPath,mask,pattern')) continue;
      const style = getComputedStyle(node);
      if (node.matches('input') || [...node.childNodes].some(child => child.nodeType === Node.TEXT_NODE && child.textContent.trim())) {
        record(label(node), 'color', style.color);
        record(label(node), '-webkit-text-fill-color', style.webkitTextFillColor || style.color);
      }
      if (style.maskImage !== 'none') record(label(node), 'background-color', style.backgroundColor);
      if (node instanceof SVGGraphicsElement && node.matches('circle,ellipse,line,path,polygon,polyline,rect,text,tspan,use')) {
        for (const paint of ['fill', 'stroke'])
          if (style[paint] !== 'none') record(label(node), paint, style[paint]);
      }
      for (const pseudo of ['::before', '::after']) {
        const paint = getComputedStyle(node, pseudo);
        if (paint.content === 'none' || paint.content === 'normal' || paint.display === 'none') continue;
        if (/^["'].+["']$/.test(paint.content)) {
          record(label(node) + pseudo, 'color', paint.color);
          record(label(node) + pseudo, '-webkit-text-fill-color', paint.webkitTextFillColor || paint.color);
        }
        if (paint.maskImage !== 'none') record(label(node) + pseudo, 'background-color', paint.backgroundColor);
      }
    }
    return { button: label(button), paints };
  });
}

export const peachyButtons = (page, selector = 'body') =>
  evaluate(page, `(${measurePeachyButtons.toString()})(${JSON.stringify(selector)})`);

export function assertPeachyButtons(rows, scene, expected = '#faf9f5') {
  const failures = rows.flatMap(({ button, paints }) =>
    paints.filter(paint => paint.value !== expected).map(paint => ({ button, ...paint })));
  assert.deepEqual(failures, [], scene + ' Peachy buttons must use ' + expected + ' for every foreground paint');
}
