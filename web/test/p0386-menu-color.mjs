// Real menu rendering over an isolated paired host. Assert the computed fill, not the card's accent name.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { evaluate, launch, navigate, newPage, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const json = (path) => JSON.parse(readFileSync(new URL(path, import.meta.url), 'utf8'));
const official = json('../../host/tests/fixtures/p360_cards.json').list.cards.slice(0, 4);
const learning = json('../../host/agentj/cardpacks/tang-song-learning/card.json');
const custom = [
  { id: 'reading', name: 'Reading', accent: 'windstorm', icon: 'book', template: 'notes' },
  { id: learning.id, name: learning.name, accent: learning.accent, icon: learning.icon, template: 'learning' },
  { id: 'english-word-learning', name: 'English Vocabulary', accent: 'windstorm', icon: 'book', template: 'learning' },
];
const palette = {
  'emerald-oasis': '#629887', windstorm: '#6a9bcc', 'magic-carpet': '#827dbd',
  'peachy-feeling': '#d97757', noir: '#2c2b26',
};
const systemFills = {
  chat: palette['emerald-oasis'], workflows: palette.windstorm, skills: palette['magic-carpet'],
  memory: palette['peachy-feeling'], agentj: palette.noir, terminal: palette.windstorm,
  friends: palette['emerald-oasis'], bots: palette.windstorm,
};
const canonical = (hex) => `rgb(${hex.slice(1).match(/../g).map((x) => parseInt(x, 16)).join(', ')})`;
const automatic = new Set([palette['emerald-oasis'], palette.windstorm, palette['magic-carpet'], '#71bbde'].map(canonical));
const lotion = canonical('#faf9f5'), sooty = canonical('#141414');
const refresh = (page) => evaluate(page, `import('./js/jcards.js').then((m) => m.refresh())`);

async function checkDeck(page, cards, colors, terminal, label) {
  const expected = [
    'chat', 'workflows', 'skills', 'memory', 'agentj', ...(terminal ? ['terminal'] : []),
    ...cards.filter((card) => card.on).map((card) => card.id), 'friends', 'bots',
  ];
  const defaults = { ...systemFills, ...Object.fromEntries(cards.map((card) => [card.id, palette[card.accent] || palette.noir])) };
  const preferred = expected.map((id) => canonical(colors[id] || defaults[id]));
  const { canvas, result } = await evaluate(page, `(() => {
    const menu = document.getElementById('five-menu');
    const result = Array.from(menu.querySelectorAll('.fp-menu-card'), (card) => {
      const style = getComputedStyle(card);
      const svg = card.querySelector('svg');
      return { id: card.dataset.page || card.dataset.card, fill: style.backgroundColor, ink: style.color,
        stroke: svg ? getComputedStyle(svg).stroke : null, index: Number(style.getPropertyValue('--fp-i')),
        boxShadow: style.boxShadow, border: style.borderTopWidth };
    });
    return { canvas: getComputedStyle(menu).backgroundColor, result: menu.hidden ? [] : result };
  })()`);
  assert.deepEqual(result.map(({ id }) => id), expected, `${label}: host order and switches`);
  for (const [i, { id, fill, ink, stroke, index, boxShadow, border }] of result.entries()) {
    assert.equal(index, i, `${label}: ${id} menu position`);
    assert.match(fill, /^rgb\(\d+, \d+, \d+\)$/, `${label}: ${id} is opaque`);
    assert.notEqual(fill, result[i - 1]?.fill, `${label}: ${result[i - 1]?.id} and ${id} share ${fill}`);
    const customCard = cards.find((card) => card.id === id);
    if (customCard) assert.notEqual(fill, canvas, `${label}: ${id} is visible against the menu canvas`);
    if (stroke) assert.equal(stroke, ink, `${label}: ${id} text and icon match`);
    if (customCard?.template === 'learning') {
      assert.equal(boxShadow, 'none', `${label}: ${id} has no idle outline shadow`);
      assert.equal(border, '0px', `${label}: ${id} has no border`);
    }
    if (fill === preferred[i]) {
      if (!colors[id]) assert.equal(ink, lotion, `${label}: ${id} retains its stock Lotion ink`);
      if (['#6a9bcc', '#c7dedc'].includes(colors[id]?.toLowerCase())) assert.equal(ink, sooty, `${label}: ${id} keeps readable ink for its saved colour`);
      continue;
    }
    assert.ok(automatic.has(fill), `${label}: ${id} only uses existing non-red colours for substitution`);
    assert.ok(preferred[i] === result[i - 1]?.fill || (customCard && preferred[i] === canvas), `${label}: ${id} keeps a preferred colour whenever it can`);
    assert.notEqual(fill, canvas, `${label}: ${id} substitution contrasts with the canvas`);
    assert.notEqual(fill, preferred[i + 1], `${label}: ${id} does not displace the next card's preferred colour`);
    assert.equal(ink, fill === canonical('#71bbde') ? sooty : lotion, `${label}: ${id} uses the palette fallback ink`);
  }
  return result;
}

const web = await startWebServer({ publicDir: process.env.P0386_PUBLIC_DIR });
const host = await startFakeHost();
const browser = await launch();
try {
  for (const scheme of ['dark', 'light']) for (const terminal of [true, false]) {
    host.reset();
    host.st.caps = ['jcards1'];
    host.st.prefs = { appearance: { language: 'en', theme: scheme }, voice: { speak_replies: false } };
    host.st.terminal = terminal ? { os: true, on: false, mobile: true } : null;

    let cards = [...official, ...custom].map((card) => ({ ...card, on: false }));
    let colors = terminal ? { agentj: '#6a9bcc', terminal: '#6A9BCC' } : { friends: '#2C2B26' };
    host.st.onApp = async (_conn, msg, send) => {
      if (msg.t === 'jcard_list') await send({ t: 'jcard_items', r: msg.r, cards, colors });
      else if (msg.t === 'jcard_set') {
        cards.find((card) => card.id === msg.id).on = msg.on;
        await send({ t: 'jcard_res', r: msg.r, ok: true, on: msg.on });
      } else return false;
      return true;
    };

    const width = Number(process.env.P0386_WIDTH || 390);
    const page = await newPage(browser, width, 844, scheme, { touch: width === 390, allow: [web.url, host.relay + '/'] });
    try {
      await navigate(page, host.newPairing(web.url + '?lang=en'));
      await waitState(page, 'awaiting-approval');
      await host.approve();
      await waitState(page, 'ready');
      await waitFor(page, `document.documentElement.dataset.theme === ${JSON.stringify(scheme)}`);
      await evaluate(page, `import('./js/settings.js').then((m) => m.open())`);
      await waitFor(page, `import('./js/termhook.js').then((m) => m.state() === ${JSON.stringify(terminal ? 'off' : 'none')})`);
      await evaluate(page, `import('./js/settings.js').then((m) => m.close())`);
      await refresh(page);
      await evaluate(page, `import('./js/five-pages.js').then((m) => m.toggleMenu())`);
      await checkDeck(page, cards, colors, terminal, 'saved hex equals an adjacent default or override');

      // A colour-only refresh must repaint the open deck, including when a saved colour is removed.
      colors = { agentj: '#141414', notes: '#6A9BCC', todo: '#c7dedc', 'english-word-learning': '#629887' };
      await refresh(page);
      if (terminal) assert.equal((await checkDeck(page, cards, colors, terminal, 'colour-only refresh')).find((c) => c.id === 'terminal').fill, canonical(palette.windstorm));

      // Gray code visits every subset by toggling one real wallet switch request at a time.
      let previous = 0;
      for (let step = 0; step < 2 ** cards.length; step++) {
        const mask = step ^ (step >> 1);
        if (step) {
          const index = Math.log2(previous ^ mask);
          const args = JSON.stringify([cards[index].id, Boolean(mask & (1 << index))]);
          assert.equal(await evaluate(page, `import('./js/jcards.js').then((m) => m.setOn(...${args}))`), true);
        }
        await checkDeck(page, cards, colors, terminal, `${scheme}/${terminal}: switches ${mask}`);
        previous = mask;
      }

      // Resolved presets and saved HEX aliases use the same RGB equality across the whole custom run.
      const accents = ['noir', 'windstorm', 'magic-carpet'];
      for (const a of accents) for (const b of accents) for (const c of accents) {
        cards = custom.map((card, i) => ({ ...card, accent: i === 0 ? a : 'emerald-oasis', on: true }));
        colors = { [custom[1].id]: palette[b].toUpperCase(), [custom[2].id]: palette[c] };
        await refresh(page);
        await checkDeck(page, cards, colors, terminal, `${scheme}/${terminal}: ${a}/${b}/${c}`);
      }

      colors = { ...colors, [custom[0].id]: '#f7827e', [custom[1].id]: '#F7827E', [custom[2].id]: '#f7827e' };
      for (const [a, b, c] of [[0, 1, 2], [0, 2, 1], [1, 0, 2], [1, 2, 0], [2, 0, 1], [2, 1, 0]]) {
        cards = [a, b, c].map((i) => ({ ...custom[i], on: true }));
        await refresh(page);
        await checkDeck(page, cards, colors, terminal, `${scheme}/${terminal}: reordered ${a}/${b}/${c}`);
      }

      // Changing the canvas while the menu is open can exclude a third palette colour.
      colors = {};
      cards = custom.map((card, i) => ({ ...card, accent: ['emerald-oasis', 'windstorm', 'magic-carpet'][i], on: true }));
      await refresh(page);
      await host.send({ t: 'theme', v: 1, id: 'custom-test', colors: { menu: { background: palette.windstorm } } });
      await waitFor(page, `document.documentElement.dataset.look === 'custom-test'`);
      const themed = await checkDeck(page, cards, colors, terminal, 'custom canvas repaints in place');
      assert.equal(themed.find((card) => card.id === learning.id).fill, canonical('#71bbde'));
      await host.send({ t: 'theme', v: 1, factory: 'robots' });
      await waitFor(page, `document.documentElement.dataset.look === 'robots'`);
      const reset = await checkDeck(page, cards, colors, terminal, 'factory canvas and system Noir restored');
      assert.equal(reset.find((card) => card.id === 'agentj').fill, canonical(palette.noir));
      assert.equal(reset.find((card) => card.id === learning.id).fill, canonical(palette.windstorm));
      assert.ok(!host.log.some(({ t }) => t === 'jcard_color'), 'automatic colours do not write to the host');
      console.log(`PASS 0386 ${width}px ${scheme} terminal ${terminal ? 'present' : 'absent'}: 128 switch subsets, 27 custom colour sets, 6 reorders`);
    } finally { await page.dispose(); }
  }
} finally {
  await browser.close();
  await host.stop();
  await web.stop();
}
