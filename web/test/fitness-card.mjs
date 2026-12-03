// Drive the existing card catalogue and full-screen reader over an isolated paired Noise peer.
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { evaluate, key, launch, navigate, newPage, shoot, sleep, tap, waitFor, waitState } from './browser.mjs';
import { assertPeachyButtons, peachyButtons } from './peachy-buttons.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';
import { contrast } from '../public/js/palette-color.js';

const scenarios = [
  { id: 'weekday', minutes: 10, project: '快走' },
  { id: 'weekend', minutes: 30, project: '骑行' },
  { id: 'travel', minutes: 10, project: '无器械活动' },
];
const catalogue = [
  { id: 'learning', name: { zh: '学习卡', en: 'Learning' }, accent: 'noir', icon: 'book',
    on: true, official: true, template: 'learning' },
  { id: 'official-fitness', name: { zh: '健身卡', en: 'Fitness' }, accent: 'noir', icon: 'bolt',
    on: true, official: true, template: 'fitness' },
];
const today = '2026-12-01';
const out = resolve(process.env.FITNESS_SCREENSHOT_DIR || process.env.AJ_SHOTS || 'reports/qa/fitness-card-v0-1201');
mkdirSync(out, { recursive: true });
const shots = new Set((process.env.FITNESS_SCREENSHOT_STATES || 'overview,plan,record,reader').split(','));
const captureEnabled = name => process.env.FITNESS_WRITE_SCREENSHOTS !== '0' && shots.has(name);
const q = JSON.stringify;
const read = (p, expression) => evaluate(p, expression);
const click = (p, selector) => evaluate(p, `document.querySelector(${q(selector)}).click()`);
async function press(p, selector, touch) {
  const [x, y, hit, target] = await read(p, `(() => {
    const el = document.querySelector(${q(selector)});
    el.scrollIntoView({ block: 'nearest', behavior: 'instant' });
    const r = el.getBoundingClientRect();
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    return [x,y,el.contains(document.elementFromPoint(x,y)),document.elementFromPoint(x,y)?.outerHTML.slice(0,140)];
  })()`);
  assert.ok(hit, q({ selector, x, y, target }));
  if (touch) return tap(p, x, y);
  await p.send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
  await p.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
}
const action = (p, name) => click(p, `[data-fitness-op="${name}"]`);
const editor = '#fsEd:not([hidden])';
const save = p => click(p, '#fsSend');
const editorClosed = p => waitFor(p, `!document.querySelector(${q(editor)}) && !history.state?.ajCardOverlay`);
const set = (p, field, value) => evaluate(p, `(() => {
  const control = document.querySelector(${q(['note', 'template'].includes(field) ? '#fsText' : '.jc-fitness-dialog [name=' + field + ']')});
  control.value = ${q(value)};
  control.dispatchEvent(new Event('input', { bubbles: true }));
  control.dispatchEvent(new Event('change', { bubbles: true }));
})()`);

async function capture(p, name, width, scheme) {
  await read(p, 'document.fonts.ready.then(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))))');
  const geometry = await read(p, `(() => {
    const sheet = document.querySelector(${q(editor)});
    const root = sheet || document.querySelector('.jc-fitness');
    return {
      overflows: root.scrollWidth > root.clientWidth,
      controls: [...root.querySelectorAll('button:not(#fsGrab)')].filter(n=>!n.disabled && !n.hidden).map(n=>{
        const r=n.getBoundingClientRect(), c=getComputedStyle(n);
        return [r.height,r.left,innerWidth-r.right,c.backgroundColor,n.dataset.fitnessOp,n.closest("section") && getComputedStyle(n.closest("section")).backgroundColor];
      }),
    };
  })()`);
  assert.equal(geometry.overflows, false);
  assert.ok(geometry.controls.length > 0);
  const colors = ['rgb(44, 43, 38)', 'rgb(250, 249, 245)'];
  for (const [height, left, right, color, op, sectionFill] of geometry.controls) {
    assert.ok(height >= 44 && left >= 19.9 && right >= 19.9, q({ name, width, scheme, height, left, right }));
    if (op === 'read') assert.equal(color, 'rgba(0, 0, 0, 0)', 'History is a reading row');
    else if (op === 'delete' || op === 'reset') assert.equal(color, 'rgb(217, 119, 87)', 'Destructive control uses Peachy');
    else {
      assert.ok(colors.includes(color), q({ name, width, scheme, color }));
      if (sectionFill) assert.notEqual(color, sectionFill, 'The button fill must be visible against its card');
    }
  }
  const peachy = await peachyButtons(p, name === 'overview' ? '.jc-fitness' : editor);
  assertPeachyButtons(peachy, `Fitness ${name} ${width} ${scheme}`);
  if (name === 'overview') {
    assert.ok(peachy.some(({ paints }) => paints.some(paint => paint.property === 'stroke')), 'The trash icon paints a Lotion stroke');
  } else if (name === 'plan') {
    assert.ok(peachy.length > 0, 'The reset plan action paints Lotion on Peachy');
  }
  if (name === 'overview') {
    const scene = await read(p, `(() => {
      const select = document.querySelector('.jc-fitness-today select[name="scene"]');
      const style = getComputedStyle(select);
      const hex = rgb => '#' + rgb.match(/\\d+/g).slice(0, 3)
        .map(value => Number(value).toString(16).padStart(2, '0')).join('');
      return { theme: document.documentElement.dataset.theme, label: select.selectedOptions[0]?.textContent,
        ink: hex(style.color), fill: hex(style.backgroundColor), chevron: style.backgroundImage,
        textColor: style.color };
    })()`);
    assert.equal(scene.theme, scheme);
    assert.ok(scene.label);
    const ratio = contrast(scene.ink, scene.fill);
    assert.ok(ratio >= 4.5, q({ width, scheme, ...scene, ratio }));
    assert.equal(scene.chevron.split(scene.textColor).length, 3, 'both halves of the select chevron use the same contrasting foreground');
    console.log(`PASS ${width} ${scheme} Fitness scene control contrast`);
  }
  if (name !== 'overview') assert.equal(await read(p, "getComputedStyle(document.getElementById('fsPos')).visibility"), 'hidden');
  if (captureEnabled(name))
    writeFileSync(join(out, `fitness-${name}-${width}-${scheme}.png`), await shoot(p));
}

const web = await startWebServer();
const fake = await startFakeHost();
const browser = await launch();
try {
  for (const [width, height] of [[390, 844], [1440, 900]]) for (const scheme of ['light', 'dark']) {
    const locale = process.env.FITNESS_LANG === 'en' ? 'en' : 'zh';
    const journal = [];
    const plan = { goal: 2, days: [2, 6], time: '19:00', reminders: false, confirmed: true };
    const current = { id: 'slot-1', scene: 'weekday', at: today + 'T19:00', status: 'planned' };
    let revision = 0, slot = current, conflict = false, negotiated = false;
    let records = [{ id: 'entry-1', project: '散步', minutes: 20, note: '河边', date: '2026-11-30', scene: 'weekday' }];
    const publicTemplate = { schemaVersion: 1, goal: 2, scenes: scenarios };
    const snapshot = () => ({ ok: true, id: 'official-fitness', template: 'fitness', fitness: {
      revision: String(revision), plan, scenes: scenarios, today, current: slot,
      week: { planned: plan.goal, recorded: records.length, rescheduled: 0, minutes: 20, rate: 100 },
      records, publicTemplate, due: null,
    } });
    fake.reset();
    fake.st.caps = ['jcards1'];
    fake.st.prefs = { appearance: { language: locale, theme: scheme }, voice: { speak_replies: false, wake_enabled: false },
      agent: { session_mode: 'shared' } };
    fake.st.onApp = async (_connection, m, send) => {
      const reply = async (type, value) => { await send({ t: type, r: m.r, ...value }); return true; };
      if (m.t === 'jcard_list') {
        negotiated = m.fitness === true;
        return reply('jcard_items', { cards: catalogue.filter(c => c.template !== 'fitness' || negotiated) });
      }
      if (m.t === 'jcard_get' && m.id === 'official-fitness') return reply(m.t, snapshot());
      if (m.t !== 'jcard_fitness') return false;
      assert.equal(m.id, 'official-fitness');
      assert.equal(m.revision, String(revision));
      journal.push(m);
      revision++;
      if (conflict) { conflict = false; return reply(m.t, { ok: false, id: m.id, why: 'conflict' }); }
      if (m.op === 'plan') Object.assign(plan, { goal: m.goal, days: m.days, time: m.time, reminders: m.reminders });
      if (m.op === 'start') slot = { ...(slot || current), status: 'started', scene: m.scene };
      if (m.op === 'reschedule') slot = { ...slot, status: 'planned', at: m.at };
      if (m.op === 'skip') slot = null;
      if (m.op === 'record') {
        records = [{ id: 'entry-2', project: m.project, minutes: m.minutes, note: m.note, date: today, scene: m.scene }, ...records];
        slot = null;
      }
      if (m.op === 'delete') records = records.filter(row => row.id !== m.entry);
      if (m.op === 'import') Object.assign(plan, { goal: m.template.goal, reminders: false, confirmed: false });
      return reply(m.t, snapshot());
    };
    const p = await newPage(browser, width, height, scheme, { allow: [web.url, fake.relay + '/'], touch: width < 600 });
    try {
      await navigate(p, fake.newPairing(web.url + '?lang=' + locale));
      await waitState(p, 'awaiting-approval');
      await fake.approve();
      await waitState(p, 'ready');
      await evaluate(p, "document.getElementById('phone-env-dismiss')?.click();if(!document.getElementById('a2hs').hidden)document.getElementById('a2hs-ok').click()");
      await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
      await evaluate(p, "import('./js/jcards.js').then(m=>m.refresh())");
      assert.equal(negotiated, true, 'The normal catalogue request advertises fitness support');
      await evaluate(p, "import('./js/five-pages.js').then(m=>m.toggleMenu())");
      const menu = '#five-menu [data-card=official-fitness]';
      await waitFor(p, `!!document.querySelector(${q(menu)})`);
      const colors = await read(p, `(() => {
        const card = document.querySelector(${q(menu)});
        return [card.previousElementSibling, card, card.nextElementSibling].map(n=>getComputedStyle(n).backgroundColor);
      })()`);
      assert.ok(colors[0] !== colors[1] && colors[1] !== colors[2], q(colors));
      await click(p, menu);
      await waitFor(p, "!!document.querySelector('.jc-fitness')");
      assert.ok(await read(p, `document.documentElement.dataset.theme===${q(scheme)}`));
      const sections = await read(p, `[...document.querySelectorAll('.jc-fitness > section')].map(section => [
        getComputedStyle(section).backgroundColor,
        getComputedStyle(section.querySelector('h2')).color,
      ])`);
      assert.equal(sections.length, 3);
      assert.equal(new Set(sections.map(([fill]) => fill)).size, sections.length, 'Adjacent overview sections have distinct solid fills');
      const luminance = rgb => rgb.match(/\d+/g).slice(0, 3).map(Number).reduce((sum, c, i) => {
        const s = c / 255;
        return sum + [0.2126, 0.7152, 0.0722][i] * (s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4);
      }, 0);
      for (const [fill, ink] of sections) {
        assert.match(fill, /^rgb\(/, 'Each overview section has an opaque fill');
        const contrast = [luminance(fill), luminance(ink)].sort((a, b) => a - b);
        assert.ok((contrast[1] + 0.05) / (contrast[0] + 0.05) >= 4.5, q({ fill, ink }));
      }
      assert.deepEqual(await read(p, "[...document.querySelectorAll('.jc-fitness [data-fitness-primary]')].map(e => e.dataset.fitnessOp)"), ['start']);
      const secondary = await read(p, `['reschedule', 'skip'].map(op => {
        const button = document.querySelector('[data-fitness-op=' + op + ']');
        const c = getComputedStyle(button);
        return [c.backgroundColor, c.color, c.borderTopWidth];
      })`);
      for (const style of secondary) assert.deepEqual(style, ['rgb(250, 249, 245)', 'rgb(44, 43, 38)', '0px'],
        'Secondary actions use borderless Lotion with Noir text');
      assert.ok(await read(p, "!document.querySelector('[data-fitness-op=record]')"));
      assert.ok(await read(p, "!!document.querySelector('[data-fitness-section=progress] [data-fitness-op=template]')"));
      assert.ok(await read(p, `(() => {
        const row = document.querySelector('[data-item="entry-1"]');
        const link = row.querySelector('[data-fitness-op=read]');
        return link.getBoundingClientRect().width > row.getBoundingClientRect().width * .65
          && link.textContent.includes('散步') && link.textContent.includes('20');
      })()`));
      await capture(p, 'overview', width, scheme);
      if (width === 390 && captureEnabled('delete')) {
        assert.ok(await read(p, `(() => {
          const button = document.querySelector('[data-item="entry-1"] [data-fitness-op=delete]');
          button.scrollIntoView({ block: 'center', behavior: 'instant' });
          const { left, right, top, bottom } = button.getBoundingClientRect();
          return left >= 0 && right <= innerWidth && top >= 0 && bottom <= innerHeight
            && button.contains(document.elementFromPoint((left + right) / 2, (top + bottom) / 2));
        })()`), 'The visible delete icon is inside the 390px screenshot');
        writeFileSync(join(out, `fitness-delete-390-${scheme}.png`), await shoot(p));
      }
      if (captureEnabled('reader')) {
        await click(p, '[data-item="entry-1"] [data-fitness-op=read]');
        await waitFor(p, "!document.getElementById('rd').hidden && document.getElementById('rdWords').textContent.includes('河边')");
        writeFileSync(join(out, `fitness-reader-${width}-${scheme}.png`), await shoot(p));
        await key(p, 'Escape');
        await waitFor(p, "document.getElementById('rd').hidden && !history.state?.ajCardOverlay");
        await sleep(350);
      }
      await fake.send({ t: 'jcard_fitness_notice', id: 'official-fitness', kind: 'session', project: 'PRIVATE NOTICE TEXT' });
      await waitFor(p, "document.querySelector('.jc-fitness-advisory')?.textContent.trim().length > 0");
      assert.ok(await read(p, "!document.querySelector('.jc-fitness-advisory').textContent.includes('PRIVATE NOTICE TEXT')"));

      await action(p, 'plan');
      await waitFor(p, `!!document.querySelector('${editor} [name=goal]')`);
      await capture(p, 'plan', width, scheme);
      await key(p, 'Escape');
      await editorClosed(p);
      assert.equal(journal.length, 0, 'Closing the editor does not change the plan');
      await action(p, 'plan');
      await set(p, 'time', '18:30');
      await click(p, '.jc-fitness-dialog [name=reminders]');
      await save(p);
      await editorClosed(p);
      assert.equal(journal.at(-1).op, 'plan');
      assert.equal(journal.at(-1).time, '18:30');
      assert.equal(journal.at(-1).reminders, true);

      await action(p, 'reschedule');
      await set(p, 'at', today + 'T20:00');
      await save(p);
      await editorClosed(p);
      assert.equal(journal.at(-1).op, 'reschedule');
      assert.equal(journal.at(-1).at, today + 'T20:00');

      await action(p, 'start');
      await waitFor(p, "!document.querySelector('[data-fitness-op=start]')");
      assert.equal(journal.at(-1).op, 'start');
      assert.deepEqual(await read(p, "[...document.querySelectorAll('.jc-fitness [data-fitness-primary]')].map(e => e.dataset.fitnessOp)"), ['record']);

      await action(p, 'record');
      await waitFor(p, `!!document.querySelector('${editor} [name=minutes]')`);
      await set(p, 'project', '徒手训练');
      await set(p, 'minutes', '12');
      await set(p, 'note', '随手记');
      await capture(p, 'record', width, scheme);
      await set(p, 'project', '<b>徒手训练</b> [链接](https://agentj.app/) `文字`');
      await save(p);
      await editorClosed(p);
      assert.equal(journal.at(-1).op, 'record');
      assert.equal(journal.at(-1).minutes, 12);
      assert.ok(await read(p, "document.querySelector('.jc-fitness').textContent.includes('<b>徒手训练</b>')"));
      assert.equal(await read(p, "document.querySelector('.jc-fitness b')"), null);
      await click(p, '[data-item="entry-2"] [data-fitness-op=read]');
      await waitFor(p, "!document.getElementById('rd').hidden && document.getElementById('rdWords').textContent.includes('随手记')");
      await key(p, 'Escape');
      await waitFor(p, "document.getElementById('rd').hidden && !history.state?.ajCardOverlay");
      // The shared reader suppresses the closing gesture's trailing click for 350 ms.
      await sleep(350);

      await press(p, '[data-fitness-op=template]', width < 600);
      await waitFor(p, `!!document.querySelector(${q(editor)})`);
      await press(p, '#fsSlash', width < 600);
      await waitFor(p, "navigator.clipboard.readText().then(text => text.includes('schemaVersion'))");
      const shared = JSON.parse(await read(p, 'navigator.clipboard.readText()'));
      assert.deepEqual(shared, publicTemplate);
      const requestCount = journal.length;
      await set(p, 'template', '{bad JSON');
      await save(p);
      await waitFor(p, "document.querySelector('.jc-fitness-dialog [role=status]')?.textContent.trim().length > 0");
      assert.equal(journal.length, requestCount, 'Invalid template JSON never reaches the host');
      await set(p, 'template', JSON.stringify({ ...publicTemplate, goal: 3 }));
      await save(p);
      await editorClosed(p);
      assert.equal(journal.at(-1).op, 'import');
      assert.equal(plan.reminders, false);
      assert.equal(records.length, 2);

      await action(p, 'start');
      await waitFor(p, "!!document.querySelector('[data-fitness-op=record]')");
      conflict = true;
      await action(p, 'record');
      await set(p, 'project', '散步');
      await set(p, 'minutes', '12');
      await save(p);
      await waitFor(p, "document.querySelector('.jc-fitness-dialog [role=status]')?.textContent.trim().length > 0");
      assert.ok(await read(p, `!!document.querySelector('${editor} [name=project]')`));
      await key(p, 'Escape');
      await editorClosed(p);

      await click(p, '[data-item="entry-2"] [data-fitness-op=delete]');
      await waitFor(p, "!document.getElementById('confirm').hidden");
      assert.ok(await read(p, "!document.querySelector('#confirm-text a,#confirm-text code,#confirm-text [data-cc]')"));
      assert.ok(await read(p, "!document.getElementById('confirm-text').textContent.includes('徒手训练')"));
      assert.equal(await read(p, "getComputedStyle(document.getElementById('confirm-yes')).backgroundColor"), 'rgb(217, 119, 87)');
      const confirmPaint = await peachyButtons(p, '#confirm-yes');
      assert.equal(confirmPaint.length, 1, 'The visible delete confirmation is Peachy');
      assertPeachyButtons(confirmPaint, `Fitness delete confirmation ${width} ${scheme}`);
      await click(p, '#confirm-yes');
      await waitFor(p, "!document.querySelector('[data-item=entry-2]')");
      assert.equal(journal.at(-1).op, 'delete');
      assert.deepEqual(p.problems, [], 'browser errors');
      console.log(`PASS ${width} ${scheme} ${locale}`);
    } finally { await p.dispose(); }
  }
} finally { await browser.close(); await fake.stop(); await web.stop(); }
