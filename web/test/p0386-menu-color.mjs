// Real Agent J screens with an isolated paired host. Measure the composited DOM colours.
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { evaluate, launch, navigate, newPage, shoot, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';
import { contrast, oklch } from '../public/js/palette-color.js';
import { DefaultCardColors, distance, MIN_ADJ } from '../public/js/jcard-default-colors.js';
import { DEFAULT_CARD_PALETTE } from '../public/js/jcard-default-palette.js';

const lotion = '#faf9f5', noir = '#2c2b26';
const defaultTextFloor = 3, customTextFloor = 4.5;
const fixtures = JSON.parse(readFileSync(new URL('../../host/tests/fixtures/p360_cards.json', import.meta.url)));
const official = fixtures.list.cards.slice(0, 4);
const names = [
  '配色板', '文件管理', 'Obsidian', '唐诗宋词', '英语单词', '健身卡', '读书', '记账', '习惯',
  '相册', '播客', '天气', '股票', '旅行', '菜谱', '家务', '孩子', '宠物',
];
const extras = names.map((name, i) => ({
  id: i === names.length - 1 ? 'terminal' : 'card-' + i, name, desc: '', accent: 'windstorm', icon: 'book',
  template: i === 3 || i === 4 ? 'learning' : 'notes',
}));
const width = Number(process.env.P0386_WIDTH || 390);
const out = process.env.P0387_SHOTS;
const evidence = [];
if (out) mkdirSync(out, {recursive: true});
const refresh = page => evaluate(page, `import('./js/jcards.js').then(m => m.refresh())`);
const toggle = page => evaluate(page, `import('./js/five-pages.js').then(m => m.toggleMenu())`);
const stable = rows => Object.fromEntries(rows.map(({id,fill}) => [id,fill]));
const strip = (map, id) => Object.fromEntries(Object.entries(map).filter(([key]) => key !== id));
function compositeContrast(fill, ink, opacity) {
  const bytes = hex => hex.slice(1).match(/../g).map(value => parseInt(value,16));
  const background = bytes(fill);
  const actualInk = '#' + bytes(ink).map((value,i) => (
    Math.round(value * opacity + background[i] * (1 - opacity)).toString(16).padStart(2,'0')
  )).join('');
  return contrast(fill,actualInk);
}

assert.equal(new Set(DEFAULT_CARD_PALETTE).size, 216);
assert.ok(DEFAULT_CARD_PALETTE.slice(0, 48).some(fill => contrast(fill, lotion) < customTextFloor));
for (const [i, fill] of DEFAULT_CARD_PALETTE.entries()) {
  assert.ok(contrast(fill, lotion) >= defaultTextFloor);
  assert.ok(compositeContrast(fill,lotion,.8) >= defaultTextFloor);
  if (i > 0) assert.ok(distance(fill, DEFAULT_CARD_PALETTE[i - 1]) >= MIN_ADJ);
  assert.ok(oklch(fill).h > 40 && oklch(fill).h < 335);
}

// Verify all single moves and the sequence that exposed the departure gap.
function verifyReorders() {
  const head = ['chat','workflows','skills','memory','agentj','system:terminal'];
  const tail = ['friends','bots'];
  const mine = [...official.map(c => c.id), ...names.map((_,i) => 'card-' + i)];
  const ids = [...head,...mine,...tail];
  const fresh = () => {
    const allocator = new DefaultCardColors();
    allocator.assign(ids,ids,{});
    return allocator;
  };
  const move = (cards, from, to) => {
    const order = cards.slice();
    order.splice(to,0,order.splice(from,1)[0]);
    return order;
  };
  const verify = (allocator, order) => {
    const full = [...head,...order,...tail], fills = full.map(id => allocator.get(id));
    assert.equal(new Set(fills).size,full.length);
    assert.ok(fills.slice(1).every((fill,i) => distance(fill,fills[i]) >= MIN_ADJ));
  };
  let singles = 0;
  for (const [from,id] of mine.entries()) for (const to of mine.keys()) {
    if (from === to) continue;
    const allocator = fresh(), before = new Map(ids.map(key => [key,allocator.get(key)]));
    const next = move(mine,from,to);
    allocator.assign([...head,...next,...tail],ids,{});
    verify(allocator,next);
    const changed = ids.filter(key => before.get(key) !== allocator.get(key));
    assert.ok(changed.length <= 2, 'single move recoloured ' + changed.join(', '));
    assert.ok(changed.every(key => key === id));
    singles++;
  }

  function consecutive(cards) {
    const catalogue = [...head,...cards,...tail], allocator = new DefaultCardColors();
    allocator.assign(catalogue,catalogue,{});
    let sequence = cards, seed = 385, moves = 0, maxChanges = 0;
    const randomIndex = () => {
      seed = Math.imul(1664525,seed) + 1013904223 | 0;
      return Math.floor((seed >>> 0) * cards.length / 2**32);
    };
    while (moves < 30) {
      const from = randomIndex(), to = randomIndex();
      if (from === to) continue;
      const before = Object.fromEntries(catalogue.map(id => [id,allocator.get(id)]));
      sequence = move(sequence,from,to);
      const full = [...head,...sequence,...tail];
      allocator.assign(full,catalogue,{});
      verify(allocator,sequence);
      const after = Object.fromEntries(catalogue.map(id => [id,allocator.get(id)]));
      const changed = full.filter(id => before[id] !== after[id]);
      assert.ok(changed.length <= 2);
      const used = new Set(Object.values(before));
      for (const recoloured of changed) {
        const i = full.indexOf(recoloured);
        const neighbours = [after[full[i-1]],after[full[i+1]]].filter(Boolean);
        assert.equal(after[recoloured],DEFAULT_CARD_PALETTE.find(fill =>
          !used.has(fill) && neighbours.every(other => distance(fill,other) >= MIN_ADJ)
        ));
        used.delete(before[recoloured]);
        used.add(after[recoloured]);
      }
      if (catalogue.length === 116 && moves === 12) {
        assert.deepEqual(changed.sort(), ['custom-20','custom-41']);
      }
      maxChanges = Math.max(maxChanges,changed.length);
      moves++;
    }
    console.log(`PASS ${catalogue.length} cards, ${moves} consecutive moves (max recolours ${maxChanges})`);
    return maxChanges;
  }
  assert.equal(singles,462);
  console.log(`PASS ${singles} single moves`);
  consecutive(mine);
  assert.equal(consecutive(Array.from({length:108},(_,i) => 'custom-' + i)), 2);
}
verifyReorders();

{
  const ids = ['first','fixed','default','last'];
  const allocator = new DefaultCardColors();
  allocator.assign(ids,ids,{});
  const before = Object.fromEntries(ids.map(id => [id,allocator.get(id)]));
  const colors = {first:before.default,fixed:before.last};
  allocator.assign(ids,ids,colors);
  // The adjacent swap favours the editable mover and also repairs the stationary pair.
  allocator.assign(['first','default','fixed','last'],ids,colors);
  const after = Object.fromEntries(ids.map(id => [id,allocator.get(id)]));
  assert.deepEqual(strip(strip(after,'default'),'last'),strip(strip(before,'default'),'last'));
  assert.ok(distance(after.default,colors.first) >= MIN_ADJ);
  assert.ok(distance(after.default,colors.fixed) >= MIN_ADJ);
  assert.ok(distance(after.last,colors.fixed) >= MIN_ADJ);
}

async function deck(page, cards, terminal, colors) {
  const actual = await evaluate(page, `(() => {
    const hex = rgb => '#'+rgb.match(/\\d+/g).slice(0,3).map(x=>Number(x).toString(16).padStart(2,'0')).join('');
    const css = el => getComputedStyle(el);
    const menu = document.querySelector('#five-menu:not([hidden])');
    return [...menu.querySelectorAll('.fp-menu-card')].map(el => {
      const title = el.querySelector('h2');
      const current = el.querySelector('.fp-current');
      const key = getComputedStyle(title,'::after');
      return {
        id: el.dataset.colorDefault || el.dataset.colorCard,
        fill: hex(css(el).backgroundColor),
        ink: hex(css(title).color),
        stroke: el.querySelector('svg') ? hex(css(el.querySelector('svg')).stroke) : null,
        index: Number(css(el).getPropertyValue('--fp-i')),
        generated: el.hasAttribute('data-default-fill'),
        current: current ? {ink:hex(css(current).color),opacity:Number(css(current).opacity)} : null,
        key: title.hasAttribute('data-key') && key.display !== 'none'
          ? {ink:hex(key.color),opacity:Number(key.opacity)} : null,
      };
    });
  })()`);
  assert.deepEqual(actual.map(x => x.id), [
    'chat','workflows','skills','memory','agentj', ...(terminal ? ['system:terminal'] : []),
    ...cards.filter(c => c.on).map(c => c.id), 'friends','bots',
  ]);
  for (const [i, row] of actual.entries()) {
    assert.equal(row.index, i);
    if (row.stroke) assert.equal(row.stroke, row.ink);
    const explicit = colors[row.id === 'system:terminal' ? 'terminal' : row.id];
    assert.equal(row.generated,!explicit && row.id !== 'agentj');
    const floor = row.generated ? defaultTextFloor : customTextFloor;
    assert.ok(contrast(row.fill, row.ink) >= floor, JSON.stringify(row));
    if (!explicit) assert.equal(row.ink, lotion);
    for (const detail of [row.current,row.key].filter(Boolean)) {
      assert.equal(detail.opacity,row.generated ? .8 : .75);
      if (row.generated) {
        assert.equal(detail.ink,lotion);
        assert.ok(compositeContrast(row.fill,detail.ink,detail.opacity) >= defaultTextFloor, JSON.stringify(row));
      }
    }
  }
  return actual;
}

function assertDefaults(rows) {
  assert.equal(new Set(rows.map(c => c.fill)).size, rows.length);
  for (const c of rows) {
    assert.equal(c.ink, lotion);
    assert.ok(c.id === 'agentj' ? c.fill === noir : DEFAULT_CARD_PALETTE.includes(c.fill));
  }
}
const minAdjacent = rows => Math.min(...rows.slice(1).map((c,i) => distance(c.fill, rows[i].fill)));
async function assertMenuTheme(page, scheme) {
  const actual = await evaluate(page, `(() => {
    const menu = document.querySelector('#five-menu:not([hidden])');
    return {
      width: innerWidth,
      theme: document.documentElement.dataset.theme,
      prefersLight: matchMedia('(prefers-color-scheme: light)').matches,
      canvas: menu && getComputedStyle(menu).backgroundColor,
    };
  })()`);
  assert.deepEqual(actual,{
    width, theme:scheme, prefersLight:scheme === 'light',
    canvas:scheme === 'light' ? 'rgb(250, 249, 245)' : 'rgb(44, 43, 38)',
  });
  return actual;
}
async function capture(page, name, menuScheme) {
  if (!out) return;
  if (menuScheme) await assertMenuTheme(page,menuScheme);
  writeFileSync(join(out,name + '.png'),await shoot(page));
}
const web = await startWebServer({ publicDir: process.env.P0386_PUBLIC_DIR });
const host = await startFakeHost();
const browser = await launch();
try {
  for (const scheme of ['dark', 'light']) for (const terminal of [true, false]) {
    host.reset();
    host.st.caps = ['jcards1'];
    host.st.prefs = { appearance: { language: 'zh', theme: scheme }, voice: { speak_replies: false } };
    host.st.terminal = terminal ? { os: true, on: false, mobile: true } : null;
    let cards = [...official, ...extras].map(card => ({...card, on: true}));
    let colors = {};
    host.st.onApp = async (_conn, msg, send) => {
      if (msg.t === 'jcard_list') await send({ t:'jcard_items', r:msg.r, cards, colors });
      else if (msg.t === 'jcard_set') {
        cards.find(c => c.id === msg.id).on = msg.on;
        await send({ t:'jcard_res', r:msg.r, ok:true, on:msg.on });
      } else if (msg.t === 'jcard_get') {
        await send({ ...fixtures.get.zh.notes, t:'jcard_get', r:msg.r, id:msg.id });
      } else return false;
      return true;
    };
    const page = await newPage(browser, width, 844, scheme, {touch:width === 390, allow:[web.url,host.relay + '/']});
    try {
      await navigate(page, host.newPairing(web.url + '?lang=zh'));
      await waitState(page, 'awaiting-approval');
      await host.approve();
      await waitState(page, 'ready');
      await waitFor(page, `document.documentElement.dataset.theme === ${JSON.stringify(scheme)}`);
      await evaluate(page, `import('./js/settings.js').then(m => m.open())`);
      await waitFor(page, `import('./js/termhook.js').then(m => m.state() === ${JSON.stringify(terminal ? 'off' : 'none')})`);
      await evaluate(page, `import('./js/settings.js').then(m => m.close())`);
      await refresh(page);
      await toggle(page);
      const initial = await deck(page, cards, terminal, colors), before = stable(initial);
      const menuTheme = await assertMenuTheme(page,scheme);
      assert.ok(initial.length >= 17);
      assertDefaults(initial);
      assert.ok(initial.some(row => row.generated && row.current));
      if (width !== 390) assert.ok(initial.some(row => row.generated && row.key));
      assert.ok(minAdjacent(initial) >= MIN_ADJ, `initial gap: ${minAdjacent(initial)}`);
      const tag = `${width}-${scheme}`;
      if (terminal) {
        await capture(page, `menu-${tag}`,scheme);
        await evaluate(page, `document.querySelector('#five-menu').scrollTop=620`);
        await capture(page, `menu-${tag}-scroll`,scheme);
        await evaluate(page, `document.querySelector('#five-menu').scrollTop=0`);
      }

      // Every single hide and reappearance keeps the other assignments and clears the new adjacency.
      let minAfterHide = 1;
      for (const {id} of cards) {
        for (const on of [false,true]) {
          assert.equal(await evaluate(page, `import('./js/jcards.js').then(m => m.setOn(${JSON.stringify(id)}, ${on}))`), true);
          const rows = await deck(page, cards, terminal, colors);
          assert.deepEqual(stable(rows), on ? before : strip(before,id));
          assertDefaults(rows);
          minAfterHide = Math.min(minAfterHide, minAdjacent(rows));
        }
      }
      assert.ok(minAfterHide >= MIN_ADJ, `single-switch gap: ${minAfterHide}`);

      await toggle(page);
      await evaluate(page, `import('./js/settings.js').then(m => m.open())`);
      await evaluate(page, `document.getElementById('set-cards-nav').click()`);
      const switchSelector = '#set-cards-list [data-card="notes"] [role="switch"]';
      const notesSwitch = `document.querySelector(${JSON.stringify(switchSelector)})`;
      await waitFor(page, `${notesSwitch}?.matches('[aria-checked="true"]:not(:disabled)')`);
      await evaluate(page, `${notesSwitch}.click()`);
      // aria-checked updates optimistically. The enabled switch acknowledges the host write.
      await waitFor(page, `${notesSwitch}?.matches('[aria-checked="false"]:not(:disabled)')`);
      assert.equal(cards.find(({id}) => id === 'notes').on, false, 'Notes is off on the host');
      await evaluate(page, `import('./js/settings.js').then(m => m.close())`);
      await toggle(page);
      const settingsToggle = await deck(page, cards, terminal, colors);
      assert.deepEqual(stable(settingsToggle),strip(before,'notes'));
      assert.ok(minAdjacent(settingsToggle) >= MIN_ADJ);
      assert.equal(await evaluate(page, `import('./js/jcards.js').then(m => m.setOn('notes',true))`), true);

      // A new card fits between two already-assigned cards without touching either.
      const inserted = {...extras[0], id:'new-card', on:true};
      cards.splice(4,0,inserted);
      await refresh(page);
      const added = await deck(page,cards,terminal,colors);
      assertDefaults(added);
      assert.deepEqual(strip(stable(added),inserted.id),before);
      assert.ok(minAdjacent(added) >= MIN_ADJ);

      // The client's reorder input is the host's next ordered snapshot.
      // Moving onto a close colour repairs the moved card, then persists its new fill.
      const moveAfter = (id, after) => {
        const [moved] = cards.splice(cards.findIndex(c => c.id === id),1);
        cards.splice(cards.findIndex(c => c.id === after)+1,0,moved);
      };
      const movedId = 'card-8', anchor = 'card-0';
      const departureLeft = 'card-7', departureRight = 'card-9';
      const addedColors = stable(added), reserved = new Set(Object.values(addedColors));
      // One explicit fill creates a near pair at the departure, but only after the move.
      const departureFill = DEFAULT_CARD_PALETTE.find(fill =>
        !reserved.has(fill) && contrast(fill,lotion) >= customTextFloor &&
        distance(fill,addedColors[departureRight]) < MIN_ADJ && ['card-6',movedId].every(id => distance(fill,addedColors[id]) >= MIN_ADJ)
      );
      assert.ok(departureFill);
      reserved.add(departureFill);
      colors = {[departureLeft]:departureFill};
      await refresh(page);
      const beforeMove = await deck(page,cards,terminal,colors), beforeMoveColors = stable(beforeMove);
      assert.ok(minAdjacent(beforeMove) >= MIN_ADJ);
      assert.ok(distance(beforeMoveColors[movedId],beforeMoveColors[anchor]) < MIN_ADJ);
      moveAfter(movedId,anchor);
      await refresh(page);
      const movedDeck = await deck(page,cards,terminal,colors), moved = stable(movedDeck);
      assertDefaults(movedDeck);
      assert.deepEqual(strip(strip(moved,movedId),departureRight),strip(strip(beforeMoveColors,movedId),departureRight));
      assert.notEqual(moved[departureRight],beforeMoveColors[departureRight]);
      assert.notEqual(moved[movedId],beforeMoveColors[movedId]);
      const position = movedDeck.findIndex(c => c.id === movedId);
      const neighbours = [movedDeck[position-1].fill,movedDeck[position+1].fill];
      const reorderedMinAdjacent = Math.min(...neighbours.map(fill => distance(moved[movedId],fill)));
      assert.ok(reorderedMinAdjacent >= MIN_ADJ);
      assert.equal(moved[movedId],DEFAULT_CARD_PALETTE.find(fill =>
        !reserved.has(fill) && neighbours.every(other => distance(fill,other) >= MIN_ADJ)
      ));
      const departureIndex = movedDeck.findIndex(c => c.id === departureLeft);
      assert.equal(movedDeck[departureIndex+1].id,departureRight);
      const departureGap = distance(moved[departureLeft],moved[departureRight]);
      assert.ok(departureGap >= MIN_ADJ);
      assert.ok(minAdjacent(movedDeck) >= MIN_ADJ);
      // A moved owner colour keeps its fill. Repair the conflicting default instead.
      const fixedAnchor = 'card-10';
      colors = {...colors,[movedId]:moved[fixedAnchor]};
      await refresh(page);
      const customBefore = stable(await deck(page,cards,terminal,colors));
      moveAfter(movedId,fixedAnchor);
      await refresh(page);
      const fixedDeck = await deck(page,cards,terminal,colors), fixed = stable(fixedDeck);
      assert.equal(fixed[movedId],colors[movedId]);
      const fixedPosition = fixedDeck.findIndex(c => c.id === fixedAnchor);
      const fixedNeighbours = [fixedDeck[fixedPosition-1].fill,fixedDeck[fixedPosition+1].fill];
      const fixedReserved = new Set([...Object.values(customBefore),moved[movedId],addedColors[departureLeft]]);
      const fixedReplacement = DEFAULT_CARD_PALETTE.find(fill =>
        !fixedReserved.has(fill) && fixedNeighbours.every(other => distance(fill,other) >= MIN_ADJ)
      );
      assert.ok(fixedReplacement);
      assert.deepEqual(fixed,{...customBefore,[fixedAnchor]:fixedReplacement});
      assert.ok(minAdjacent(fixedDeck) >= MIN_ADJ);

      // A default card still moves away from a stationary owner's colour.
      const anotherMoved = 'card-4';
      colors = {...colors,[fixedAnchor]:fixed[anotherMoved]};
      await refresh(page);
      const beforeCustomTarget = stable(await deck(page,cards,terminal,colors));
      moveAfter(anotherMoved,fixedAnchor);
      await refresh(page);
      const atCustomTarget = await deck(page,cards,terminal,colors), targetColors = stable(atCustomTarget);
      assert.deepEqual(strip(targetColors,anotherMoved),strip(beforeCustomTarget,anotherMoved));
      const targetIndex = atCustomTarget.findIndex(c => c.id === anotherMoved);
      for (const neighbour of [atCustomTarget[targetIndex-1],atCustomTarget[targetIndex+1]]) {
        assert.ok(distance(targetColors[anotherMoved],neighbour.fill) >= MIN_ADJ);
      }

      // Two matching explicit fills remain the owner's choice.
      colors = {...colors, 'agentj':'#141414', 'notes':'#F7827E', 'todo':'#f7827e'};
      await refresh(page);
      const custom = stable(await deck(page,cards,terminal,colors));
      assert.equal(custom.agentj,'#141414');
      assert.equal(custom.notes,'#f7827e');
      assert.equal(custom.todo,'#f7827e');
      moveAfter('notes','todo');
      await refresh(page);
      const customReordered = stable(await deck(page,cards,terminal,colors));
      assert.equal(customReordered.notes,custom.notes);
      assert.equal(customReordered.todo,custom.todo);
      assert.equal(customReordered.agentj,custom.agentj);
      assert.deepEqual(customReordered,custom);
      colors = {};
      await refresh(page);
      const current = await deck(page,cards,terminal,colors);
      assertDefaults(current);

      await host.send({t:'theme',v:1,id:'custom-test',colors:{menu:{background:'#6a9bcc'}}});
      await waitFor(page,`document.documentElement.dataset.look === 'custom-test'`);
      assert.deepEqual(stable(await deck(page,cards,terminal,colors)),stable(current));
      await host.send({t:'theme',v:1,factory:'robots'});
      await waitFor(page,`document.documentElement.dataset.look === 'robots'`);

      const persisted = await evaluate(page,`Promise.all([import('./js/session.js'),import('./js/jcard-default-colors.js')]).then(([s,c]) => {
        const stored = new c.DefaultCardColors(s.hostId());
        const other = new c.DefaultCardColors('another-host');
        return {notes:stored.get('notes'), newCard:stored.get('new-card'), moved:stored.get(${JSON.stringify(movedId)}), other:other.get('notes') ?? null};
      })`);
      assert.deepEqual(persisted,{notes:stable(current).notes, newCard:stable(current)['new-card'], moved:moved[movedId], other:null});
      assert.ok(!host.log.some(({t}) => t === 'jcard_color'));

      if (terminal) {
        const loaded = page.waitFor('Page.loadEventFired');
        await page.send('Page.reload');
        await loaded;
        await waitState(page,'ready');
        await evaluate(page, `import('./js/settings.js').then(m => m.open())`);
        await waitFor(page, `import('./js/termhook.js').then(m => m.state() === 'off')`);
        await evaluate(page, `import('./js/settings.js').then(m => m.close())`);
        await refresh(page);
        await toggle(page);
        assert.deepEqual(stable(await deck(page,cards,terminal,colors)),stable(current));
        await evaluate(page,`document.querySelector('#five-menu .fp-menu-card[data-card=notes]').click()`);
        await waitFor(page,`document.querySelector('#five-page:not([hidden]) .jc-body[data-card=notes]')`);
        const computed = await evaluate(page,`getComputedStyle(document.querySelector('.jc-body[data-card=notes]')).backgroundColor`);
        assert.equal(computed,`rgb(${stable(current).notes.slice(1).match(/../g).map(x=>parseInt(x,16)).join(', ')})`);
        await capture(page,`home-notes-${tag}`);
      }
      evidence.push({width,scheme,terminal,menuTheme,count:initial.length,initialMinAdjacent:minAdjacent(initial),
        singleSwitchMinAdjacent:minAfterHide,reorderedMinAdjacent,departureGap,initialMinContrast:Math.min(...initial.map(x=>contrast(x.fill,x.ink))), initial, added});
      console.log(`PASS ${tag} terminal=${terminal} cards=${initial.length} gap=${minAdjacent(initial).toFixed(5)} single-switch=${minAfterHide.toFixed(5)} reordered=${reorderedMinAdjacent.toFixed(5)} departure=${departureGap.toFixed(5)}`);
    } finally { await page.dispose(); }
  }
  if (out) writeFileSync(join(out,'browser-metrics.json'),JSON.stringify(evidence,null,2)+'\n');
} finally {
  await browser.close();
  await host.stop();
  await web.stop();
}
