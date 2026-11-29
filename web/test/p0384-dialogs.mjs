// 0.30.84 M3 (queue #077 / #079, chairman ruling 7 + Jarvis 11-22): on a wide viewport the ordinary centred dialogs share the
// confirm card's 30rem cap and stay centred; the previous-task dialog is centred and capped the same way; the 「在办」 and usage
// dialogs keep the chat column's width; a phone is unchanged. The passkey prompt says 「这台设备」 / "this device".
// Real product DOM and openers, Noise and browser against fakehost.mjs; every input is synthetic and local.
//   node web/test/p0384-dialogs.mjs                       checks + after-*.png
//   P0384_BEFORE=<public/ of the base tree> node …/p0384-dialogs.mjs  measurements + before-*.png (no width checks)
//   P0384_OUT=<dir> overrides the shot folder (default reports/qa/p0384/dialogs)
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitState, waitFor, evaluate, shoot, sleep, tap } from './browser.mjs';

const BEFORE = process.env.P0384_BEFORE || '', TAG = BEFORE ? 'before' : 'after';
const out = process.env.P0384_OUT || 'reports/qa/p0384/dialogs';
mkdirSync(out, { recursive: true });
const web = await startWebServer(BEFORE ? { publicDir: BEFORE } : {});
const fake = await startFakeHost(), browser = await launch();
const J = JSON.stringify, rows = [], shots = [];
const flat = (o, p = '') => Object.entries(o).reduce((a, [k, v]) => (v && typeof v === 'object' ? Object.assign(a, flat(v, p + k + '.')) : (a[p + k] = v, a)), {});
const DICT = { zh: flat(JSON.parse(readFileSync(new URL('../i18n/web.zh.json', import.meta.url), 'utf8'))),
  en: flat(JSON.parse(readFileSync(new URL('../i18n/web.en.json', import.meta.url), 'utf8'))) };
const CAP = 480;                                         // 30rem at the page's 16 px root
const WORDS = { zh: { running: '整理今天的会议记录', rows: ['列出下周要办的三件事', '查一下周五的航班有没有改时间'] },
  en: { running: 'Tidy up the notes from today', rows: ['List three things for next week', 'Check whether the Friday flight changed'] } };

/** The visible card of a dialog root: its .sq / .box, or the native <dialog> itself. */
const measure = (sel) => evaluate(page, `(() => {
  const root = document.querySelector(${J(sel)});
  const card = root.tagName === 'DIALOG' ? root : root.querySelector(':scope > :is(.sq,.box)');
  const r = card.getBoundingClientRect(), vw = visualViewport.width, vh = visualViewport.height;
  const cs = getComputedStyle(card);
  return { w: Math.round(r.width), l: Math.round(r.left), r: Math.round(vw - r.right), t: Math.round(r.top), b: Math.round(vh - r.bottom),
    cx: Math.round(r.left + r.width / 2 - vw / 2), fill: cs.backgroundColor, ink: cs.color, system: root.dataset.popupSystem || null,
    cardVar: parseFloat(root.style.getPropertyValue('--popup-card-width')) || null };
})()`);
let page;
async function settle() { await sleep(350); await evaluate(page, `new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))`); }
async function shot(name) { await settle(); writeFileSync(join(out, name + '.png'), await shoot(page)); shots.push(name + '.png'); }
async function click(selector) {
  const pt = await evaluate(page, `(()=>{const r=document.querySelector(${J(selector)}).getBoundingClientRect();return{x:r.x+r.width/2,y:r.y+r.height/2}})()`);
  if (page.uiTouch) await tap(page, pt.x, pt.y);
  else for (const type of ['mousePressed', 'mouseReleased']) await page.send('Input.dispatchMouseEvent', { type, button: 'left', clickCount: 1, x: pt.x, y: pt.y });
}
function check(name, m, width, { wide = false } = {}) {
  rows.push({ name, width, ...m });
  if (BEFORE) return;
  if (width >= 1440 && !wide) assert.ok(m.w <= CAP, `${name}@${width}: card ≤ ${CAP} px, got ${m.w}`);
  if (width >= 1440 && wide) assert.ok(m.w > CAP, `${name}@${width}: stays at the chat column's width, got ${m.w}`);
  // 0.30.84 r2 (chairman 11-29): every card keeps ≥ 20 px to a phone edge — the phone card is the width less 2 × 20 (was 2 × 16)
  if (width < 500 && name !== 'conn') assert.equal(m.w, width - 40, `${name}@${width}: the phone card keeps the 20 px gutters`);
  assert.ok(Math.abs(m.cx) <= 2, `${name}@${width}: centred horizontally (offset ${m.cx})`);
  for (const side of ['l', 'r', 't', 'b']) assert.ok(m[side] >= 20, `${name}@${width}: ≥ 20 px to the ${side} edge, got ${m[side]}`);
}

try {
  for (const [lang, width, theme] of [['zh', 390, 'light'], ['zh', 390, 'dark'], ['zh', 1440, 'light'], ['zh', 1440, 'dark'], ['en', 1440, 'dark'], ['en', 390, 'light']]) {
    fake.reset(); fake.log.length = 0;
    fake.st.prefs = { appearance: { language: lang, theme } }; fake.st.extraCaps = ['queuedrop1']; fake.st.queueDrop = true; fake.st.autoReply = false;
    page = await newPage(browser, width, width === 390 ? 844 : 900, theme, { touch: width === 390, allow: [web.url, fake.relay + '/'] });
    page.uiTouch = width === 390;
    const tag = `${width}-${theme}-${lang}`;
    try {
      await navigate(page, 'about:blank');
      await navigate(page, fake.newPairing(web.url + '?lang=' + lang)); await waitState(page, 'awaiting-approval'); await fake.approve(); await waitState(page, 'ready');
      await evaluate(page, `(()=>{for(const id of ['phone-env-dismiss','a2hs-ok','confirm-no']){const b=document.getElementById(id);if(b?.offsetParent)b.click()}return true})()`);
      await fake.send({ t: 'status', s: 'idle', name: 'Agent J' });
      await settle();

      // an ordinary centred dialog through its own opener: rename this remote
      await evaluate(page, `import('./js/dev-rename.js').then(m => { m.open(); return true; })`);
      await waitFor(page, `!document.getElementById('renameDlg').hidden`);
      await settle();
      check('rename', await measure('#renameDlg'), width);
      if (lang === 'zh') await shot(`${TAG}-rename-${tag}`);
      await evaluate(page, `(()=>{document.getElementById('renameCancel').click();return true})()`);
      await waitFor(page, `document.getElementById('renameDlg').hidden`);

      // the other static global dialogs, shown as their scripts show them (their content needs no host data for the frame)
      for (const [name, id, wide] of [['load', 'loadDlg'], ['quote', 'quoteDlg'], ['name', 'nameDlg'], ['busy', 'busyDlg', true], ['usage', 'usageDlg', true]]) {
        await evaluate(page, `(()=>{document.getElementById(${J(id)}).hidden=false;return true})()`);
        await settle();
        check(name, await measure('#' + id), width, { wide: wide && width >= 1440 });
        await evaluate(page, `(()=>{document.getElementById(${J(id)}).hidden=true;return true})()`);
      }

      // the ordinary confirm card (already capped since audit 1122 ruling 3 on Settings; here from the chat)
      await evaluate(page, `import('./js/ui.js').then(m => { void m.confirmSheet(${J(lang === 'zh' ? '确认这项操作？' : 'Confirm this?')}, ${J(lang === 'zh' ? '这只是一个本地样例。' : 'A local sample only.')}, ${J(lang === 'zh' ? '确认' : 'Confirm')}); return true; })`);
      await waitFor(page, `!document.getElementById('confirm').hidden`);
      await settle();
      check('confirm', await measure('#confirm'), width);
      if (lang === 'zh') await shot(`${TAG}-confirm-${tag}`);
      await evaluate(page, `(()=>{document.getElementById('confirm-no').click();return true})()`);

      // the passkey prompt: app.js offerPasskey()'s own call (grow sheet; the later button relabelled as it does)
      await evaluate(page, `Promise.all([import('./js/ui.js'), import('./js/t.js')]).then(([u, {t}]) => {
        const no = document.getElementById('confirm-no'); no.dataset.i18n = 'pk.later'; no.textContent = t('pk.later');
        void u.confirmSheet(t('pk.askTitle'), t('pk.askText'), t('pk.save'), false, undefined, '', 'grow'); return true; })`);
      await waitFor(page, `!document.getElementById('confirm').hidden`);
      await settle();
      const pkTitle = await evaluate(page, `document.getElementById('confirm-title').textContent`);
      rows.push({ name: 'pk-title', width, lang, text: pkTitle });
      // t() swaps 「Face ID」 for the platform's own name (pkassist), so the device noun is what is compared
      const noun = DICT[lang]['pk.askTitle'].match(/这台(?:手机|设备)|this (?:phone|device)/)[0];
      assert.ok(pkTitle.includes(noun), `the prompt shows the dictionary's device noun ${noun}, got ${pkTitle}`);
      if (!BEFORE) assert.match(pkTitle, lang === 'zh' ? /这台设备/ : /this device/, 'the passkey prompt names the device, not a phone');
      await shot(`${TAG}-passkey-${tag}`);
      await evaluate(page, `import('./js/t.js').then(({t}) => { const no=document.getElementById('confirm-no'); no.click(); no.dataset.i18n='sheet.cancel'; no.textContent=t('sheet.cancel'); return true; })`);
      await waitFor(page, `document.getElementById('confirm').hidden`);

      // the previous-task dialog: a running turn and two queued owner messages, opened through its own button
      const W = WORDS[lang];
      await fake.addTurn({ k: 'phone', source_kind: 'phone', source_role: 'owner', text: W.running }, '', 'open');
      await fake.send({ t: 'status', s: 'working', agent: 'claude', name: 'Agent J' });
      for (const text of W.rows) await fake.addTurn({ k: 'phone', source_kind: 'phone', source_role: 'owner', text }, '', 'open', { queued: true });
      await waitFor(page, `!!document.querySelector('#ownerQueueBtn:not([hidden])')`);
      await click('#ownerQueueBtn');
      await waitFor(page, `document.getElementById('ownerQueueDialog').open`);
      await settle();
      check('prevtask', await measure('#ownerQueueDialog'), width);
      if (lang === 'zh') await shot(`${TAG}-prevtask-${tag}`);
      await evaluate(page, `(()=>{document.getElementById('ownerQueueDialog').close();return true})()`);
      assert.deepEqual(page.problems.filter(s => !/favicon|ERR_|WebSocket/.test(s)), [], `${tag}: no page errors`);
    } finally { await page.dispose(); }
  }
} finally {
  writeFileSync(join(out, `${TAG}-measure.json`), J(rows, null, 1) + '\n');
  await browser.close(); await fake.stop(); await web.stop();
}
for (const r of rows) console.log(TAG, r.name, r.width, r.text ?? `w=${r.w} cx=${r.cx} l=${r.l} r=${r.r} t=${r.t} b=${r.b} ${r.system}`);
console.log(`${BEFORE ? 'MEASURED' : 'PASS'} p0384 dialogs: ${rows.length} measurements, ${shots.length} shots → ${out}`);
