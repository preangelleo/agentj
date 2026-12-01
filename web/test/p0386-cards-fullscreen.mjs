#!/usr/bin/env node
// P0386 · Drive the shipped card controls in a paired local Chromium. The immutable baseline can
// be served through P0386_PUBLIC; P0386_BASELINE=1 records the old editor and chat references.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { startWebServer, PUBLIC_DIR } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { evaluate as ev, key, launch, navigate, newPage, rect, shoot, sleep, tap, waitFor, waitState } from './browser.mjs';

const out = resolve(process.env.P0386_SHOTS || 'reports/qa/0386-cards-fullscreen');
const baseline = process.env.P0386_BASELINE === '1';
const single = process.env.P0386_SINGLE === '1';
const checklistOnly = process.env.P0386_CHECKLIST_ONLY === '1';
const lang = process.env.P0386_LANG || 'zh';
const organization = JSON.parse(readFileSync(new URL('../../host/tests/fixtures/p244_wf.json', import.meta.url)));
const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*',
  publicDir: process.env.P0386_PUBLIC ? resolve(process.env.P0386_PUBLIC) + '/' : PUBLIC_DIR });
const fake = await startFakeHost();
const browser = await launch();
mkdirSync(out, { recursive: true });

const J = JSON.stringify;
const shown = sel => `!!document.querySelector(${J(sel)})?.getClientRects().length`;
const root = id => `.jc-body[data-card=${id}]`;
const editor = '#fsEd:not([hidden])';
const reader = '#rd:not([hidden])';
// The underlying chat ignores the compatibility click for 350 ms across a reader transition.
const readerTransition = 370;
const markdown = '## 行前准备\n\n记得带上**纸质地图**。\n\n- 在车站集合\n- 确认下午的天气\n\n```text\n周二 14:00\n```';
const checklistText = markdown + '\n\n集合前点清随身物品，依次检查水壶、雨具、备用电池和车票。到站后在服务台旁等候。';
const checklistPrompt = '更新出游清单，把集合准备标记为完成。';
const chatDraft = '保留在主聊天中的草稿';
const edited = markdown + '\n\n已核对最新安排。';
const noteTitle = '周末出游';
const entryDate = '2026-12-01';
const filename = 'weekend.md';
const file = Buffer.from(markdown);
const item = { mid: 'R'.repeat(22), mime: 'text/markdown', kind: 'file', bytes: file.length,
  sha256: createHash('sha256').update(file).digest('hex'), name: filename, ref: 'out/' + filename };
const date = new Date();
const dayKey = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const today = dayKey(date);
const tomorrow = dayKey(new Date(date.getFullYear(), date.getMonth(), date.getDate() + 1));
function card(id, zh, en, icon, accent, official = true) {
  return { id, name: { zh, en }, icon, accent, on: true, official };
}
const cards = [
  card('notes', '记事本', 'Notebook', 'note', 'emerald-oasis'),
  card('todo', '待办', 'To-do', 'checklist', 'windstorm'),
  card('calendar', '日历', 'Calendar', 'calendar', 'windstorm'),
  card('obsidian', 'Obsidian', 'Obsidian', 'note', 'magic-carpet'),
  card('files', '文件', 'Files', 'folder', 'sky'),
  card('automation', '自动化', 'Automation', 'bolt', 'magic-carpet'),
  card('custom-notes', '旅行清单', 'Travel notes', 'note', 'peachy-feeling', false),
  card('custom-guide', '出行指南', 'Travel guide', 'note', 'magic-carpet', false),
  card('custom-checklist', '集合清单', 'Gathering checklist', 'checklist', 'windstorm', false),
];
function initial() {
  return {
    notes: { template: 'notes', noteFields: true, entries: [{ id: 'memo', title: noteTitle, text: markdown, date: entryDate, editable: true }] },
    todo: { template: 'checklist', todo: {}, items: [
      { id: 'task', text: '准备周末出游', note: markdown, owner: 'owner', status: 'pending', editable: true, acts: [{ id: 'toggle', label: '标记完成' }] },
      { id: 'managed', text: '按团队计划出发', note: markdown, owner: 'agent', status: 'pending', managed: true },
    ] },
    calendar: { template: 'calendar', events: [{ id: 'outing', title: '出游计划', start: today, end: tomorrow, all_day: true,
      reminder: 15, source: 'owner', note: markdown }] },
    obsidian: { template: 'obsidian', vault: 'Weekend notes', entries: [{ id: 'picked', path: 'Travel/Plan.md', title: '休假计划', text: markdown }] },
    files: { template: 'files' },
    automation: { template: 'automation', items: [
      { id: 'trip-reminder', name: '出游提醒', source: 'agentj', description: markdown, last_result: '上一次成功执行。' },
    ] },
    'custom-notes': { template: 'notes', entries: [{ id: 'packing', text: markdown, editable: true }] },
    'custom-guide': { template: 'notes', text: markdown },
    'custom-checklist': { template: 'checklist', items: [
      { id: 'gathering', text: checklistText, done: false, acts: [{ id: 'done', label: '标记完成', prompt: checklistPrompt }] },
    ] },
  };
}
const checks = [];
const captures = [];
const failures = [];
const styleEvidence = {};
const capture = async (p, name) => {
  const png = await shoot(p);
  const path = name + '.png';
  writeFileSync(resolve(out, path), png);
  captures.push({ file: path, width: png.readUInt32BE(16), height: png.readUInt32BE(20) });
};
function check(tag, name, test) {
  return Promise.resolve().then(test).then(() => {
    checks.push({ tag, name });
    console.log(`PASS ${tag} ${name}`);
  }, error => {
    failures.push({ tag, name, message: error.message });
    console.error(`FAIL ${tag} ${name}: ${error.message}`);
  });
}

async function paired(width, height, scheme, data, mutations, gets) {
  fake.reset();
  fake.st.caps = ['jcards1', 'wf1'];
  fake.st.prefs = { appearance: { language: lang, theme: scheme }, voice: { speak_replies: false, wake_enabled: false } };
  const failuresOnce = new Set(['notes']);
  fake.st.onApp = async (c, msg, send) => {
    const reply = value => send({ t: msg.t === 'jcard_list' ? 'jcard_items' : msg.t, r: msg.r, ok: true, ...value }).then(() => true);
    if (msg.t === 'jcard_list') return reply({ cards });
    if (msg.t === 'wf_list') {
      for (const frame of msg.etag ? [{ t: 'wf_same' }] : organization.wf_list)
        await send({ ...frame, r: msg.r });
      return true;
    }
    if (msg.t === 'wf_doc' || msg.t === 'skill_get') {
      const fixture = msg.t === 'wf_doc' ? organization.wf_doc : organization.skill_get;
      return reply({ ...fixture, r: msg.r, folder: msg.folder, name: msg.name, text: '---\nfixture: p0386\n---\n' + markdown });
    }
    if (msg.t === 'jcard_get' && data[msg.id]) return reply({ id: msg.id, revision: 'r1', ...data[msg.id] });
    if (msg.t === 'jcard_note') {
      const failed = msg.op === 'edit' && failuresOnce.delete(msg.id);
      mutations.push({ ...msg, failed });
      if (failed) return reply({ ok: false, why: 'refused' });
      if (msg.id === 'todo' && msg.entry === 'task') data.todo.items[0].text = msg.text;
      if (msg.id === 'notes' && msg.entry === 'memo') {
        Object.assign(data.notes.entries[0], { text: msg.text, ...(typeof msg.title === 'string' ? { title: msg.title } : {}) });
      }
      if (msg.id === 'custom-notes' && msg.entry === 'packing') data[msg.id].entries[0].text = msg.text;
      return reply({ id: msg.id, item: { id: 'saved' } });
    }
    if (msg.t === 'jcard_cal') {
      mutations.push(msg);
      if (msg.op === 'edit') Object.assign(data.calendar.events[0], msg.event);
      return reply({ id: 'calendar' });
    }
    if (msg.t === 'jcard_files') return reply({ id: 'files', root: 'project', path: '', label: 'Weekend project',
      roots: [{ id: 'project', label: 'Weekend project' }], entries: [
        { name: filename, kind: 'file', bytes: file.length, dl: true },
        { name: 'map.pdf', kind: 'file', bytes: 800, dl: true },
        { name: 'restricted.md', kind: 'file', bytes: 42, dl: false },
      ] });
    if (msg.t === 'jcard_file') {
      gets.push({ type: msg.t, root: msg.root, path: msg.path });
      return msg.path === filename && msg.root === 'project' ? reply({ item }) : reply({ ok: false, why: 'refused' });
    }
    if (msg.t === 'media_get' && msg.mid === item.mid && msg.o === 0) {
      gets.push({ type: msg.t });
      await send({ t: 'media_chunk', mid: item.mid, o: 0, d: file.toString('base64url'), last: true });
      return true;
    }
    return false;
  };
  const page = await newPage(browser, width, height, scheme, { touch: width < 500, allow: [web.url, fake.relay + '/'] });
  await navigate(page, fake.newPairing(web.url + '?lang=' + lang));
  await waitState(page, 'awaiting-approval');
  await fake.approve();
  await waitState(page, 'ready');
  await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
  await ev(page, `document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click()`);
  await waitFor(page, `document.documentElement.dataset.theme===${J(scheme)}`);
  await fake.addTurn({ k: 'phone', text: '出游需要带什么？' }, markdown);
  await waitFor(page, `document.querySelector('#words h2')?.textContent==='行前准备'`);
  await type(page, '#input', chatDraft);
  return page;
}

async function click(page, selector) {
  await waitFor(page, shown(selector), 2500);
  await ev(page, `document.querySelector(${J(selector)}).click()`);
}

async function openCard(page, id) {
  await waitFor(page, '!history.state?.ajReader && !history.state?.ajCardOverlay', 2500);
  await ev(page, `import('./js/five-pages.js').then(m => m.openTarget('cards'))`);
  await click(page, `.fp-menu-card[data-card=${id}]`);
  try {
    await waitFor(page, shown(root(id)), 2500);
  } catch {
    const view = await ev(page, `({menuOpen:!document.getElementById('five-menu')?.hidden,
      pageOpen:!document.getElementById('five-page')?.hidden,
      card:document.querySelector('.jc-body')?.dataset.card, history:Object.keys(history.state||{})})`);
    throw new Error(`Opening ${id} did not reach its card page ${J(view)}: ${page.problems.join(' | ')}`);
  }
}

async function type(page, selector, value) {
  await ev(page, `(() => {
    const el = document.querySelector(${J(selector)});
    el.value = ${J(value)};
    el.dispatchEvent(new Event('input', { bubbles: true }));
  })()`);
}
const value = (page, sel) => ev(page, `document.querySelector(${J(sel)})?.value`);

async function gesture(page, selector, touch, count = 2) {
  await waitFor(page, shown(selector), 2000);
  await ev(page, `document.querySelector(${J(selector)}).scrollIntoView({block:'center',inline:'nearest'})`);
  await sleep(130);
  const { x, y } = await rect(page, selector);
  assert.equal(await ev(page, `document.querySelector(${J(selector)}).contains(document.elementFromPoint(${x},${y}))`), true,
    `gesture hits ${selector}`);
  if (touch) {
    await tap(page, x, y);
    if (count === 2) {
      await sleep(75);
      await tap(page, x, y);
    }
    return;
  }
  for (let clickCount = 1; clickCount <= count; clickCount++) {
    await page.send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', buttons: 1, clickCount });
    await page.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', clickCount });
  }
}

async function visual(page, mode) {
  const ids = mode === 'edit' ? ['fsEd', 'fsText', 'fsSend'] : ['rd', 'rdHd', 'rdScroll', 'rdWords', 'rdFt', 'rdFsBtn'];
  return ev(page, `Object.fromEntries(${J(ids)}.map(id => {
    const e=document.getElementById(id), r=e.getBoundingClientRect(), s=getComputedStyle(e);
    return [id, {x:r.x,y:r.y,width:r.width,height:r.height,background:s.backgroundColor,color:s.color,
      font:s.fontFamily,size:s.fontSize, paddingX:[s.paddingLeft,s.paddingRight]}];
  }))`);
}
function shell(reference, actual, id) {
  assert.deepEqual(actual[id], reference[id], 'same fullscreen shell geometry and palette');
  assert.equal(actual[id].background, 'rgb(44, 43, 38)', 'opaque Noir canvas');
  assert.equal(actual[id].color, 'rgb(250, 249, 245)', 'Lotion foreground');
}
function footprint(actual, reference, label) {
  for (const dim of ['x', 'y', 'width', 'height']) assert.equal(actual[dim], reference[dim], label + ' ' + dim);
}
async function solidActions(page, selector) {
  const actual = await ev(page, `[...document.querySelectorAll(${J(selector)})].filter(b=>b.getClientRects().length)
    .map(b=>{const s=getComputedStyle(b);return [s.backgroundColor,s.color,s.opacity]})`);
  assert.ok(actual.length, 'there are visible actions');
  assert.ok(actual.every(([bg, fg, opacity]) => bg === 'rgb(250, 249, 245)' && fg === 'rgb(44, 43, 38)' && opacity === '1'),
    'actions use solid Lotion with Noir glyphs: ' + J(actual));
}
async function verifyMarkdown(page) {
  assert.deepEqual(await ev(page, `(() => {
    const w = document.getElementById('rdWords');
    return [w.querySelector('h2')?.textContent,w.querySelector('strong')?.textContent,
      w.querySelectorAll('li').length,w.querySelector('pre code')?.textContent?.trim()];
  })()`), ['行前准备', '纸质地图', 2, '周二 14:00'], 'uses the same Markdown renderer');
}
async function escape(page, selector) {
  await key(page, 'Escape');
  await waitFor(page, `!${shown(selector)}`, 2500);
  if (selector === reader) await sleep(readerTransition);
}
async function reset(page) {
  for (const selector of [reader, editor, '.jc-dialog[open]']) {
    if (await ev(page, shown(selector))) await escape(page, selector);
  }
  await waitFor(page, '!history.state?.ajReader && !history.state?.ajCardOverlay', 2500);
  await ev(page, `import('./js/five-pages.js').then(m => m.openTarget('chat'))`);
  await waitFor(page, 'document.getElementById("five-page").hidden', 2500);
  // An asynchronous Back should restore a clean starting point for the next scene. Report
  // a leftover page marker separately if the failed step already shut the card.
  if (!await ev(page, '!history.state?.ajFive')) {
    try { await waitFor(page, '!history.state?.ajFive', 900); }
    catch {
      await ev(page, 'history.back()');
      await waitFor(page, '!history.state?.ajFive', 2500);
    }
  }
}

async function checkCustomChecklist(tag, page, touch, mutations) {
  await check(tag, 'custom checklist long row reads and preserves its confirmation', async () => {
    const id = 'custom-checklist';
    const row = `${root(id)} [data-item=gathering]`;
    const text = row + ' .jc-text';
    const confirm = '#confirm:not([hidden])';
    await openCard(page, id);
    await waitFor(page, shown(text), 2500);
    assert.equal(await ev(page, `document.querySelectorAll(${J(row + ' [data-todo-op], ' + row + ' [data-note-op]')}).length`), 0,
      'a generic checklist does not gain a direct edit or delete action');
    const writes = mutations.length, sends = fake.st.says.length;
    await gesture(page, text, touch);
    await waitFor(page, shown(reader), 2500);
    await verifyMarkdown(page);
    await sleep(readerTransition);
    assert.equal(await ev(page, shown(confirm)), false, 'the double gesture cancels the pending default action');
    assert.equal(fake.st.says.length, sends);
    assert.equal(mutations.length, writes);
    await solidActions(page, '#rdFsBtn,#rdReadBtn,#rdCopyBtn');
    await capture(page, 'custom-checklist-read-' + tag);
    await escape(page, reader);
    await waitFor(page, '!history.state?.ajCardOverlay', 2500);
    await gesture(page, text, touch, 1);
    await waitFor(page, shown(confirm), 2500);
    assert.equal(await ev(page, 'document.getElementById("confirm-text").textContent'), checklistPrompt,
      'single click still shows precisely the existing action prompt for confirmation');
    assert.equal(await ev(page, shown(reader)), false);
    assert.equal(fake.st.says.length, sends, 'opening confirmation does not send');
    await click(page, '#confirm-no');
    await waitFor(page, `!${shown(confirm)}`, 2500);
    assert.equal(fake.st.says.length, sends, 'cancel sends nothing');
    assert.equal(mutations.length, writes, 'read and cancel leave the checklist unchanged');
    assert.equal(await ev(page, shown(editor)), false);
    assert.equal(await value(page, '#input'), chatDraft);
    assert.deepEqual(page.problems, []);
  });
}

const editSelectors = {
  notes: `${root('notes')} [data-item=memo] [data-note-op=edit]`,
  todo: `${root('todo')} [data-item=task] [data-todo-op=edit]`,
  'custom-notes': `${root('custom-notes')} [data-item=packing] [data-note-op=edit]`,
};
const readSelectors = {
  notes: `${root('notes')} [data-item=memo] .fp-prose h2`,
  todo: `${root('todo')} [data-item=task] .jc-todo-note`,
  calendar: `${root('calendar')} [data-item=outing] > p:nth-of-type(2)`,
  obsidian: `${root('obsidian')} [data-item=picked] .fp-prose h2`,
  automation: `${root('automation')} [data-item=trip-reminder] dd[data-reader-surface]:nth-of-type(6)`,
  'custom-notes': `${root('custom-notes')} [data-item=packing] .fp-prose h2`,
  'custom-guide': `${root('custom-guide')} .fp-prose h2`,
};

try {
  for (const [width, height] of (single ? [[390, 844]] : [[390, 844], [1440, 900]])) {
    for (const scheme of (single ? ['dark'] : ['light', 'dark'])) {
      const tag = `${width}-${scheme}`;
      const data = initial(), mutations = [], fileGets = [];
      const page = await paired(width, height, scheme, data, mutations, fileGets);
      try {
        if (checklistOnly) {
          await checkCustomChecklist(tag, page, width < 500, mutations);
          continue;
        }
        await click(page, '#tFull');
        await waitFor(page, shown(editor));
        assert.equal(await value(page, '#fsText'), chatDraft);
        const editorRef = await visual(page, 'edit');
        await capture(page, 'chat-editor-' + tag);
        await escape(page, editor);
        await click(page, '#readBtn');
        await waitFor(page, shown(reader));
        const readerRef = await visual(page, 'read');
        await verifyMarkdown(page);
        await capture(page, 'chat-reader-' + tag);
        await escape(page, reader);
        styleEvidence[tag] = { chat: { editor: editorRef, reader: readerRef } };

        for (const id of (baseline ? ['notes', 'todo'] : ['notes', 'todo', 'custom-notes'])) {
          await check(tag, id + ' full-screen edit and card-only save', async () => {
            await openCard(page, id);
            await click(page, editSelectors[id]);
            await waitFor(page, `${shown(editor)} || ${shown('.jc-dialog[open]')}`, 2500);
            await capture(page, id + '-edit-' + tag);
            assert.equal(await ev(page, shown(editor)), true, 'must use the same full-screen editor as the composer');
            if (baseline) return;
            const geometry = await visual(page, 'edit');
            styleEvidence[tag][id] = { editor: geometry };
            shell(editorRef, geometry, 'fsEd');
            footprint(geometry.fsSend, editorRef.fsSend, 'primary action keeps the composer footprint');
            await solidActions(page, '#fsExit,#fsClear,#fsSlash,#fsSend');
            assert.match(await ev(page, `document.getElementById('fsSend').getAttribute('aria-label')`), /保存|Save/i);
            assert.equal(await value(page, '#fsText'), id === 'todo' ? '准备周末出游' : markdown);
            const n = mutations.length;
            await type(page, '#fsText', 'discarded draft');
            if (id === 'notes') {
              await ev(page, 'history.back()');
              await waitFor(page, `!${shown(editor)}`, 2500);
              assert.equal(await ev(page, shown(root(id))), true, 'Back returns to the same note card');
            } else {
              await escape(page, editor);
            }
            await waitFor(page, '!history.state?.ajCardOverlay', 2500);
            assert.equal(mutations.length, n, 'Closing keeps the persisted card text');
            assert.equal(await value(page, '#input'), chatDraft, 'card text never reaches the composer');
            await click(page, editSelectors[id]);
            await waitFor(page, shown(editor));
            assert.equal(await value(page, '#fsText'), id === 'todo' ? '准备周末出游' : markdown);
            await type(page, '#fsText', edited);
            await click(page, '#fsSend');
            if (id === 'notes') {
              await waitFor(page, `${shown(editor)} && !document.getElementById('fsSend').disabled`);
              assert.equal(await value(page, '#fsText'), edited, 'failed save retains the draft for retry');
              await click(page, '#fsSend');
            }
            await waitFor(page, `!${shown(editor)} && ${shown(root(id))}`);
            assert.equal(mutations.length, n + (id === 'notes' ? 2 : 1), 'one host mutation per explicit Save');
            const m = mutations.at(-1);
            assert.equal(m.t, 'jcard_note'); assert.equal(m.op, 'edit'); assert.equal(m.id, id);
            assert.equal(m.revision, 'r1'); assert.equal(m.text, edited);
            if (id === 'notes') { assert.equal(m.title, noteTitle); assert.equal(m.date, entryDate); }
          });
          await reset(page);
        }
        if (baseline) continue;

        await check(tag, 'calendar note full-screen edit + one event mutation', async () => {
          await openCard(page, 'calendar');
          const event = `${root('calendar')} [data-item=outing]`;
          await click(page, `${event} .jc-entry-actions button:first-child`);
          const field = '.jc-cal-dialog .text-editor-field';
          await click(page, field);
          await waitFor(page, shown(editor), 2500);
          await capture(page, 'calendar-edit-' + tag);
          const geometry = await visual(page, 'edit');
          styleEvidence[tag].calendar = { editor: geometry };
          shell(editorRef, geometry, 'fsEd');
          footprint(geometry.fsSend, editorRef.fsSend, 'primary action keeps the composer footprint');
          await solidActions(page, '#fsExit,#fsClear,#fsSlash,#fsSend');
          assert.equal(await value(page, '#fsText'), markdown);
          const n = mutations.length;
          await type(page, '#fsText', 'discarded calendar draft');
          await escape(page, editor);
          assert.equal(await ev(page, shown('.jc-cal-dialog[open]')), true, 'Escape leaves the event form open');
          assert.equal(mutations.length, n, 'Escape does not save the event');
          await waitFor(page, '!history.state?.ajCardOverlay', 2500);
          await click(page, field);
          await waitFor(page, shown(editor), 2500);
          assert.equal(await value(page, '#fsText'), markdown);
          await ev(page, 'history.back()');
          await waitFor(page, `!${shown(editor)}`, 2500);
          assert.equal(await ev(page, shown('.jc-cal-dialog[open]')), true, 'Back leaves the event form open');
          assert.equal(mutations.length, n, 'Back does not save the event');
          await click(page, field);
          await waitFor(page, shown(editor), 2500);
          await type(page, '#fsText', edited);
          await click(page, '#fsSend');
          await waitFor(page, `!${shown(editor)} && !${shown('.jc-cal-dialog[open]')} && ${shown(event)}`, 2500);
          assert.equal(mutations.length, n + 1);
          assert.deepEqual(mutations.at(-1).event, { title: '出游计划', all_day: true, start: today, end: tomorrow,
            note: edited, source: 'owner', reminder: 15 });
          assert.equal(mutations.at(-1).t, 'jcard_cal');
          assert.equal(mutations.at(-1).entry, 'outing');
        });
        await reset(page);

        for (const id of Object.keys(readSelectors).concat('files')) {
          await check(tag, id + ' full-screen Markdown read + safe close', async () => {
            await openCard(page, id);
            const n = mutations.length, reads = fileGets.length;
            if (id === 'files') {
              await click(page, `${root(id)} [data-item="${filename}"] .jc-row`);
            } else {
              await gesture(page, readSelectors[id], width < 500);
            }
            await waitFor(page, shown(reader), 2500);
            await verifyMarkdown(page);
            assert.equal(await ev(page, shown('#rdReplyBtn')), false, 'card content never receives chat actions');
            const geometry = await visual(page, 'read');
            styleEvidence[tag][id] = { ...styleEvidence[tag][id], reader: geometry };
            shell(readerRef, geometry, 'rd');
            await solidActions(page, '#rdFsBtn,#rdReadBtn,#rdCopyBtn');
            footprint(geometry.rdFsBtn, readerRef.rdFsBtn, 'type size keeps the reader placement');
            await capture(page, id + '-read-' + tag);
            await sleep(readerTransition);
            if (id === 'notes') {
              await click(page, '#rdCopyBtn');
              assert.equal(await ev(page, 'navigator.clipboard.readText()'), edited, 'copy reads the edited note');
            }
            await click(page, '#rdFsBtn');
            await solidActions(page, '#rdMinus:not(:disabled),#rdPlus:not(:disabled)');
            await click(page, '#rdPlus');
            assert.ok(parseInt((await visual(page, 'read')).rdWords.size) > parseInt(readerRef.rdWords.size));
            await click(page, '#rdMinus'); await click(page, '#rdFsBtn');
            if (id === 'notes') {
              await ev(page, 'history.back()');
              await waitFor(page, `!${shown(reader)}`);
              await sleep(readerTransition);
            } else if (id === 'custom-notes') {
              await click(page, '#rdReadBtn');
              await waitFor(page, `!${shown(reader)}`, 2500);
              await sleep(readerTransition);
            } else {
              await escape(page, reader);
            }
            assert.equal(await ev(page, shown(root(id))), true, 'returns to the same card');
            assert.equal(mutations.length, n, 'reading does not mutate a card');
            if (id === 'files') {
              assert.deepEqual(fileGets.slice(reads), [{ type: 'jcard_file', root: 'project', path: filename }, { type: 'media_get' }]);
              assert.equal(await ev(page, `document.querySelector('[data-item="restricted.md"] .jc-row').disabled`), true);
            }
            if (id === 'obsidian') assert.equal(await ev(page, shown(`${root(id)} .jc-auto-at`)), true, 'existing Ask Agent action remains');
            if (id === 'custom-guide') assert.equal(await ev(page, shown(`${root(id)} [data-note-op=edit]`)), false, 'read-only data gains no edit');
          });
          await reset(page);
        }
        await checkCustomChecklist(tag, page, width < 500, mutations);
        await reset(page);
        const documentationRoutes = {
          workflows: ['[data-folder=video-studio] .fp-card-head', '[data-folder=video-studio] .fp-tab[data-k=docs]',
            '[data-folder=video-studio] .fp-expanded .fp-file'],
          skills: ['[data-skill=agentj-browser] .fp-card-head', '#five-detail .fp-raw summary'],
          memory: ['#five-body .fp-file'],
          agentj: ['#five-body .fp-card-head'],
        };
        for (const [id, steps] of Object.entries(documentationRoutes)) {
          await check(tag, id + ' documentation reads in the shared reader', async () => {
            await ev(page, `import('./js/five-pages.js').then(m => m.openTarget('cards'))`);
            await click(page, `.fp-menu-card[data-page=${id}]`);
            for (const step of steps) await click(page, step);
            const prose = '#five-detail .fp-prose';
            await waitFor(page, shown(prose), 2500);
            await gesture(page, prose + ' h2', width < 500);
            await waitFor(page, shown(reader), 2500);
            await verifyMarkdown(page);
            assert.equal(await ev(page, "document.getElementById('rdWords').textContent.includes('fixture: p0386')"), false,
              'front matter is stripped the same way as the existing document');
            assert.equal(await ev(page, shown('#rdReplyBtn')), false);
            const geometry = await visual(page, 'read');
            styleEvidence[tag][id] = { reader: geometry };
            shell(readerRef, geometry, 'rd');
            await solidActions(page, '#rdFsBtn,#rdReadBtn,#rdCopyBtn');
            await capture(page, id + '-read-' + tag);
            await escape(page, reader);
            assert.equal(await ev(page, shown('#five-detail')), true, 'closing reader returns to the same document');
          });
          await reset(page);
        }

        await check(tag, 'editor can replace or hide primary action including keyboard', async () => {
          await ev(page, `window.p0386Actions=[];import('./js/fsedit.js').then(({openText})=>openText({
            title:'Test hidden actions', value:'draft', save:() => p0386Actions.push('save'),
            corners:{topRight:null,bottomLeft:null,bottomRight:null}
          }))`);
          await waitFor(page, shown(editor));
          for (const control of ['#fsClear', '#fsSlash', '#fsSend']) assert.equal(await ev(page, shown(control)), false);
          await ev(page, "document.getElementById('fsText').focus()");
          await key(page, 'Enter', { ctrl: true });
          assert.deepEqual(await ev(page, 'window.p0386Actions'), [], 'hidden primary action cannot be activated by keyboard');
          await escape(page, editor);
          await ev(page, `import('./js/fsedit.js').then(({openText})=>openText({
            title:'Test replaced actions', value:'draft', save:() => p0386Actions.push('save'),
            corners:{bottomRight:{label:'Apply',icon:'✓',action:({value,close})=>{p0386Actions.push(value);close()}}}
          }))`);
          await waitFor(page, shown(editor));
          assert.equal(await ev(page, "document.getElementById('fsSend').getAttribute('aria-label')"), 'Apply');
          await type(page, '#fsText', 'configuration draft');
          await ev(page, "document.getElementById('fsText').focus()");
          await key(page, 'Enter', { ctrl: true });
          await waitFor(page, `!${shown(editor)}`);
          assert.deepEqual(await ev(page, 'window.p0386Actions'), ['configuration draft']);
        });
        await check(tag, 'chat retains draft and restores fullscreen actions', async () => {
          assert.equal(await value(page, '#input'), chatDraft);
          assert.equal(fake.st.says.length, 0, 'card actions never send chat turns');
          await click(page, '#tFull'); await waitFor(page, shown(editor));
          assert.match(await ev(page, `document.getElementById('fsSend').getAttribute('aria-label')`), /发送|Send/i);
          assert.equal(await ev(page, shown('#fsSlash')), true, 'composer slash list restored');
          await escape(page, editor);
          await click(page, '#readBtn'); await waitFor(page, shown(reader));
          assert.equal(await ev(page, shown('#rdReplyBtn')), true, 'reply actions restored');
          assert.equal(await ev(page, "document.getElementById('rdWho').disabled"), false, 'reply history navigation restored');
          await escape(page, reader);
          assert.deepEqual(page.problems, [], 'browser runtime has no page errors');
        });
        await check(tag, 'reply Markdown attachment uses the existing file reader', async () => {
          const reply = await fake.addTurn({ k: 'phone', text: '查看附件' }, '出游安排见附件。');
          await fake.updateTurn(reply.id, { media: [item] });
          const attachment = `#mstrip .mcard[data-mid=${J(item.mid)}]`;
          await waitFor(page, `document.querySelector(${J(attachment)})?.dataset.state==='ready'`, 2500);
          await click(page, attachment + ' .pv');
          await waitFor(page, shown(reader), 2500);
          assert.equal(await ev(page, 'document.getElementById("rd").dataset.file'), '1');
          assert.equal(await ev(page, 'document.getElementById("rdFileName").textContent'), filename);
          await verifyMarkdown(page);
          assert.equal(await ev(page, shown('#rdfReply')), true, 'the reply attachment keeps its own actions');
          await escape(page, reader);
          assert.equal(await ev(page, shown(attachment)), true, 'closing returns to the reply attachment');
          assert.equal(fake.st.says.length, 0);
          assert.deepEqual(page.problems, []);
        });
      } finally {
        await page.dispose();
      }
    }
  }
} finally {
  await browser.close();
  await fake.stop();
  await web.stop();
  writeFileSync(resolve(out, 'browser.json'), JSON.stringify({ baseline, checklistOnly, lang, checks, failures, captures, styleEvidence }, null, 2) + '\n');
}
console.log(`P0386 card fullscreen checks: ${checks.length} passed, ${failures.length} failed; ${captures.length} captures`);
process.exitCode = failures.length ? 1 : 0;
