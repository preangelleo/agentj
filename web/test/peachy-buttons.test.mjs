import assert from 'node:assert/strict';
import { globSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { declarations, rules } from '../tools/css-syntax.mjs';
import { splitSelectors } from '../tools/ownership-contract.mjs';
import { assertPeachyButtons, peachyButtons } from './peachy-buttons.mjs';
import { evaluate, launch, navigate, newPage, waitFor } from './browser.mjs';
import { startWebServer } from './serve.mjs';

test('solid Peachy action text, SVG fill and stroke inherit the shared Lotion token', { timeout: 45_000 }, async () => {
  const web = await startWebServer();
  let browser;
  try {
    browser = await launch();
    for (const theme of ['light', 'dark']) {
      const page = await newPage(browser, 390, 844, theme, { allow: [web.url] });
      try {
        await navigate(page, web.url);
        await evaluate(page, `(async () => {
          const fixture = document.createElement('section');
          fixture.id = 'peachy-fixture';
          fixture.className = 'menupage';
          fixture.style.cssText = 'position:fixed;inset:0;display:block;z-index:9999';
          fixture.innerHTML = \`
            <button id="label-action" class="aj-action aj-action--danger"><span>Delete</span></button>
            <button id="icon-action" class="aj-icon-action aj-icon-action--danger">
              <svg width="24" height="24" viewBox="0 0 24 24">
                <path id="filled-icon" fill="currentColor" d="M2 2h8v8H2z"/>
                <path id="stroked-icon" fill="none" stroke="currentColor" d="M13 2h8v8h-8z"/>
              </svg>
            </button>
            <button id="navigation-action" class="aj-navigation-action aj-navigation-action--danger">Remove</button>
            <button id="saved-color" class="fp-menu-card" data-color-card="peachy-test" data-page="agentj" style="position:static;height:auto">
              <span class="fp-menu-head" style="position:static"><img src="assets/five-robot.png" alt="">Custom Peachy color</span>
            </button>
            <div class="jc-actions"><button id="menu-accent" class="jc-action">Custom menu accent</button></div>
            <button id="menu-primary" class="aj-action aj-action--primary">Custom primary fill</button>
            <div class="segrow"><button id="menu-segment" class="setsegment" aria-pressed="true">Custom selected segment</button></div>
            <div class="srsort"><button id="menu-sort" aria-pressed="true">Custom selected sort</button></div>
            <div class="toolsort"><button id="menu-drag" class="tschip dragging"><span class="tsnum">1</span>Drag</button></div>
            <button id="new-action" style="background:#d97757;color:var(--peachy-button-fg)">New control</button>
            <button style="background:#2c2b26;color:#faf9f5">Noir</button>
            <button style="background:#faf9f5;color:#2c2b26">Lotion</button>
          \`;
          document.body.append(fixture);
          const settings = await import('./js/settings.js');
          settings.applyThemeLocal(${JSON.stringify(theme)});
          const cards = await import('./js/jcard-color.js');
          cards.setColors({'peachy-test':'#D97757'});
          const customTheme = await import('./js/theme.js');
          customTheme.applyTheme({t:'theme', v:1, id:'peachy-test', colors:{menu:{accent:'#D97757',text:'#D97757',panel:'#D97757'}}});
        })()`);
        await waitFor(page, `document.documentElement.dataset.theme === '${theme}' && !!document.getElementById('saved-color').style.backgroundColor`);
        const settle = () => evaluate(page, `(async () => {
          const fixture = document.querySelector('#peachy-fixture');
          await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
          const animations = fixture.getAnimations({subtree: true}).filter(animation =>
            Number.isFinite(animation.effect.getComputedTiming().endTime));
          await Promise.allSettled(animations.map(animation => animation.finished));
        })()`);
        await settle();
        const read = () => peachyButtons(page, '#peachy-fixture');
        const rows = await read();
        assert.deepEqual(rows.map(row => row.button),
          ['#label-action', '#icon-action', '#navigation-action', '#saved-color', '#menu-accent', '#menu-primary',
            '#menu-segment', '#menu-sort', '#menu-drag', '#new-action']);
        assertPeachyButtons(rows, theme);
        const launcher = rows.find(row => row.button === '#saved-color');
        assert.ok(launcher.paints.some(paint => paint.node.endsWith('::before') && paint.property === 'background-color'),
          'The visible launcher silhouette is painted with the shared foreground');
        const iconPaints = rows.find(row => row.button === '#icon-action').paints;
        for (const [node, property] of [['#filled-icon', 'fill'], ['#stroked-icon', 'stroke']])
          assert.ok(iconPaints.some(paint => paint.node === node && paint.property === property), `missing ${node} ${property}`);

        await page.send('DOM.enable');
        await page.send('CSS.enable');
        const { root } = await page.send('DOM.getDocument');
        for (const selector of ['#label-action', '#icon-action', '#navigation-action']) {
          const { nodeId } = await page.send('DOM.querySelector', { nodeId: root.nodeId, selector });
          await page.send('CSS.forcePseudoState', { nodeId, forcedPseudoClasses: ['hover'] });
        }
        await settle();
        assertPeachyButtons(await read(), theme + ' hovered');

        await evaluate(page, "document.documentElement.style.setProperty('--peachy-button-fg','#6a9bcc')");
        await settle();
        assertPeachyButtons(await read(), theme + ' shared token probe', '#6a9bcc');
        await evaluate(page, `document.documentElement.style.removeProperty('--peachy-button-fg');
          document.getElementById('filled-icon').setAttribute('fill','#2c2b26');
          document.getElementById('stroked-icon').setAttribute('stroke','#141414');
          document.querySelector('#label-action span').style.color='#2c2b26';`);
        await settle();
        const broken = await read();
        assert.throws(() => assertPeachyButtons(broken, theme), error =>
          /#filled-icon/.test(error.message) && /#stroked-icon/.test(error.message) && /#label-action/.test(error.message));
      } finally {
        await page.dispose();
      }
    }
  } finally {
    await browser?.close();
    await web.stop();
  }
});


const publicPath = fileURLToPath(new URL('../public/', import.meta.url));
const foregroundToken = '--peachy-button-fg';
// Existing backgrounds on displays, badges and decoration. Pseudo-elements do not set a button's surface.
const nonButtons = new Set([
  '.rmbar .act .bang', '.rdacts .act .bang', '.macts .mact .bang', '.estop-banner', '.fr-dot',
  '.rmmeter[data-full="true"] i', '#settings .rmmeter[data-full="true"] i', '.res-list li[data-hot="1"] .resbar i',
  '.usage-list li[data-glow="empty"] .ub i', '.ardot', '.elev-run[data-state="ask"] .elev-run-dot',
  '.elev-run[data-state="done"][data-ok="0"] .elev-run-dot', '.count541', '.approval-special541.ajmodal>.box',
  '.jc-item[data-mark] .jc-flag:not(.jc-flag-ready)', '.jc-dot', '.fp-category-local', '.aj-dot--warn',
  '.jc-fitness-status,.jc-fitness-advisory',
  'body[data-status=waiting] .dot', '.pttring', '.pendtag .dot', '.ask .dot', '.apprallow .fill', '.apprbatch .fill',
  '.tgl[aria-checked="true"] i', '.rmmeter i', '.rmdot[data-on="true"]', '.elev-run .elev-run-dot', '.aj-dot',
]);

function winningPaint(decls, ...properties) {
  const entries = decls.filter(({ property }) => properties.includes(property));
  return (entries.findLast(({ value }) => /!important\s*$/.test(value)) || entries.at(-1))?.value;
}

function findUngovernedPeachy(stylesheets) {
  const authored = Object.entries(stylesheets).flatMap(([file, css]) =>
    rules(css).filter(rule => !rule.head.startsWith('@')).map(rule =>
      ({ file, selector: rule.head, decls: declarations(rule.body) })));
  const definitions = new Map();
  for (const { decls } of authored) for (const { property, value } of decls) {
    if (!property.startsWith('--')) continue;
    const known = definitions.get(property) || [];
    known.push(value);
    definitions.set(property, known);
  }
  const resolves = (value, literal, target, seen = new Set()) => {
    const candidate = value?.replace(/\s*!important\s*$/, '').trim();
    if (!candidate) return false;
    if (literal?.test(candidate)) return true;
    const ref = candidate.match(/^var\(\s*(--[\w-]+)\s*(?:,\s*([\s\S]+))?\)$/);
    if (!ref) return false;
    const [, name, fallback] = ref;
    if (name === target || resolves(fallback, literal, target, seen)) return true;
    if (seen.has(name)) return false;
    const next = new Set([...seen, name]);
    return (definitions.get(name) || []).some(definition => resolves(definition, literal, target, next));
  };
  const peachy = /^(?:#d97757(?:ff)?|rgba?\(\s*217[,\s]+119[,\s]+87(?:\s*[,/]\s*1(?:\.0+)?)?\s*\))$/i;
  const issues = [];
  for (const { file, selector, decls } of authored) {
    if (nonButtons.has(selector) || splitSelectors(selector).every(part => /::(?:before|after)\s*$/.test(part))) continue;
    const background = winningPaint(decls, 'background-color', 'background');
    if (!resolves(background, peachy, '--c-peachy-feeling')) continue;
    if (!resolves(winningPaint(decls, 'color'), null, foregroundToken)) issues.push(file + ' ' + selector);
  }
  return { issues, foregroundDefinitions: definitions.get(foregroundToken) };
}

test('authored solid Peachy fills bind to the global foreground token', () => {
  const css = Object.fromEntries(globSync('**/*.css', { cwd: publicPath, exclude: ['vendor/**'] }).map(file =>
    [file, readFileSync(new URL('../public/' + file, import.meta.url), 'utf8')]));
  const { issues, foregroundDefinitions } = findUngovernedPeachy(css);
  assert.deepEqual(foregroundDefinitions, ['var(--c-lotion)']);
  assert.deepEqual(issues, []);
  css['future.css'] = `
    :root { --new-accent: var(--c-peachy-feeling) }
    .added { background: var(--optional,
 var(--new-accent)); color: var(--c-noir) }
    .later { background-color: #faf9f5; background: #d97757; color: var(--c-noir) }
    .important { background-color: rgb(217 119 87) !important; background: #faf9f5; color: var(--c-noir) }
  `;
  assert.deepEqual(findUngovernedPeachy(css).issues, ['future.css .added', 'future.css .later', 'future.css .important']);
});
