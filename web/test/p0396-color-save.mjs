// 0396 — the card colour dialog's 「恢复默认 / 取消 / 保存」 row (INCOMING-0391-visual-preexisting-1203 #4, second half;
// INCOMING-0395-carryover #2). The row sat at the end of one long scrolling dialog, so part-way down the dialog's bottom
// edge cut 「保存」 in half. 0394 pinned the row (position:sticky) and it then sat on the focused field with the iOS
// keyboard up, so that was taken back out. Checked here in the paired page with the shipped CSS:
//   keyboard down — at every scroll position of the picker the three buttons are whole, inside the dialog, hit-testable,
//                   and the row is in the flow (position:static, never an overlay); the picker's first and last parts
//                   can still be scrolled fully into view;
//   keyboard up   — (390 wide; window.visualViewport replaced as in p0374-ios-keyboard-webkit) every text field of the
//                   dialog, focused, is inside the visual viewport and nothing is drawn over it.
// Chromium only: this is not a WebKit run and not a physical iPhone. The WebKit twin is p0374-ios-keyboard-webkit card-colors.
// Env: AJ_P0396_SHOTS (default reports/qa/p0396, PNGs not tracked) / AJ_P0396_TAG (after) / AJ_P0396_PUBLIC (another
// public dir) / AJ_P0396_EXPECT_FAIL=1 (negative control on the pre-fix public) / AJ_P0396_SIZES / AJ_P0396_LANGS.
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitFor, waitState, evaluate, shoot, sleep } from './browser.mjs';

const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const OUT = process.env.AJ_P0396_SHOTS || join(ROOT, 'reports/qa/p0396');
const TAG = process.env.AJ_P0396_TAG ?? 'after';
const EXPECT_FAIL = process.env.AJ_P0396_EXPECT_FAIL === '1';
const SIZES = (process.env.AJ_P0396_SIZES || '390x844,1440x900').split(',').map(x => x.split('x').map(Number));
const LANGS = (process.env.AJ_P0396_LANGS || 'zh,en').split(',');
const KB = 380;   // iPhone 13 / 14 keyboard + its bar, as in p0374
const STEPS = 12;

const CARDS = [{ id: 'errands', name: { zh: '杂事', en: 'Errands' }, desc: { zh: '家里的零碎事情', en: 'Small things' }, template: 'checklist', icon: 'checklist', accent: 'windstorm', on: true }];
const GET = { ok: true, id: 'errands', template: 'checklist', items: [{ id: 'milk', text: '买牛奶和鸡蛋', done: false }], selection: [], actions: [], links: [], anchors: [] };
const PALETTE = { id: 'p1', colors: ['#4c335f', '#5e4572', '#715886', '#856b9b', '#997eb0', '#ad92c5', '#c2a7db', '#d8bcf1', '#ebd5ff', '#f9f2ff'] };
const FIELD = 'input:not([type=button]):not([type=submit]):not([type=reset]):not([type=checkbox]):not([type=radio]):not([type=range]):not([type=file]):not([type=color]):not([type=hidden]),textarea';

// before the page's scripts: a visualViewport stand-in whose height the test sets (desktop Chromium shows no keyboard)
function kbInit() {
  const vv = new EventTarget(); let kb = 0;
  for (const [k, get] of [['height', () => innerHeight - kb], ['width', () => innerWidth], ['offsetTop', () => 0], ['offsetLeft', () => 0],
    ['pageTop', () => 0], ['pageLeft', () => 0], ['scale', () => 1]]) Object.defineProperty(vv, k, { get });
  Object.defineProperty(window, 'visualViewport', { configurable: true, value: vv });
  window.__kbd = h => { kb = h; vv.dispatchEvent(new Event('resize')); };
}
// in the page: whichever element of the dialog scrolls (the dialog itself, or a scroll area inside it)
const SCROLLER = `(()=>{const d=document.querySelector('.jc-color-dialog[open]');return [d,...d.querySelectorAll('*')].find(n=>/auto|scroll/.test(getComputedStyle(n).overflowY)&&n.scrollHeight>n.clientHeight+1)||d})()`;
// in the page: the three buttons against the dialog box and the screen, and what a tap at each one's centre would reach
function rowState() {
  const d = document.querySelector('.jc-color-dialog[open]'), box = d.getBoundingClientRect(), top = box.top + d.clientTop, bottom = top + d.clientHeight;
  return [...d.querySelectorAll('.jc-dialog-actions button')].map(b => {
    const r = b.getBoundingClientRect(), hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    return { label: b.textContent.trim(), top: Math.round(r.top), bottom: Math.round(r.bottom), whole: r.height > 0 && r.top >= top - .5 && r.bottom <= bottom + .5 && r.bottom <= innerHeight + .5, hit: hit === b || b.contains(hit) };
  });
}
// in the page (as p0374's measure): the focused field against the visual viewport and every clipping ancestor, and what covers it
function fieldState(i, sel) {
  const el = [...document.querySelectorAll('.jc-color-dialog[open] :is(' + sel + ')')].filter(n => !n.disabled && !n.readOnly && n.getClientRects().length)[i];
  const vv = window.visualViewport, r = el.getBoundingClientRect(), bottom = vv.offsetTop + vv.height;
  let inside = r.height > 0 && r.top >= vv.offsetTop - .5 && r.bottom <= bottom + .5;
  for (let box = el.parentElement; inside && box && box !== document.body; box = box.parentElement) {
    const css = getComputedStyle(box);
    if (css.overflowY !== 'visible') { const edge = box.getBoundingClientRect().top + box.clientTop; inside = r.top >= edge - .5 && r.bottom <= edge + box.clientHeight + .5; }
    if (css.position === 'fixed') break;
  }
  const cx = r.left + r.width / 2, cy = r.top + r.height / 2, dx = Math.min(10, r.width / 4), cover = [];
  for (const [x, y] of [[cx, cy], [cx, r.top + 1], [cx, r.bottom - 1], [r.left + dx, cy], [r.right - dx, cy]]) {
    const hit = document.elementFromPoint(x, y);
    if (!(hit && (hit === el || el.contains(hit)))) cover.push(hit ? hit.tagName.toLowerCase() + '.' + String(hit.className).split(' ')[0] : 'nothing');
  }
  return { name: el.getAttribute('aria-label') || el.closest('label')?.textContent.trim().slice(0, 12) || el.type, rect: [Math.round(r.top), Math.round(r.bottom)], view: Math.round(bottom), inside, cover, focused: document.activeElement === el, kb: document.body.dataset.kb };
}

export async function runP0396() {
  mkdirSync(OUT, { recursive: true });
  const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*', ...(process.env.AJ_P0396_PUBLIC ? { publicDir: process.env.AJ_P0396_PUBLIC } : {}) });
  const fake = await startFakeHost();
  const B = await launch();
  const url = web.url.replace('127.0.0.1', 'localhost');
  const failures = [];
  let checks = 0;
  try {
    for (const [w, h] of SIZES) for (const theme of ['dark', 'light']) for (const lang of LANGS) {
      const tag = `${w}-${theme}-${lang}`, phone = w < 500;
      fake.reset();
      fake.st.caps = ['jcards1', 'jpalette1'];
      fake.st.prefs = { appearance: { language: lang, theme }, voice: { speak_replies: false, wake_enabled: false }, agent: { session_mode: 'shared' } };
      fake.st.onApp = async (c, m, send) => {
        const reply = (t, v) => send({ t, r: m.r, ...v }).then(() => true);
        if (m.t === 'jcard_list') return reply('jcard_items', { cards: CARDS, colors: {} });
        if (m.t === 'jcard_get') return reply('jcard_get', GET);
        if (m.t === 'jpalette') return reply('jpalette', { ok: true, palettes: [PALETTE] });
        return false;
      };
      const p = await newPage(B, w, h, theme, { touch: phone, allow: [url, fake.relay + '/'] });
      await p.send('Page.addScriptToEvaluateOnNewDocument', { source: `(${kbInit})()` });
      const save = async name => writeFileSync(join(OUT, `${TAG ? TAG + '-' : ''}${name}-${tag}.png`), await shoot(p, ''));
      const guard = async (label, f) => {
        try { await f(); checks++; } catch (e) { if (!EXPECT_FAIL || e.code !== 'ERR_ASSERTION') throw e; failures.push(`${tag} ${label}: ${e.message.split('\n')[0]}`); }
      };
      try {
        await navigate(p, fake.newPairing(url + '?lang=' + lang)); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
        await evaluate(p, "for(const id of ['phone-env-dismiss','a2hs-ok','confirm-no']){const b=document.getElementById(id);if(b?.offsetParent)b.click()}");
        await evaluate(p, `import('./js/settings.js').then(m=>{m.applyThemeLocal('${theme}')})`);
        await fake.send({ t: 'status', s: 'idle', name: 'Agent J' });
        await sleep(400);
        await evaluate(p, "import('./js/five-pages.js').then(m=>{m.toggleMenu()})");
        await waitFor(p, "!document.querySelector('#five-menu').hidden && !!document.querySelector('.fp-menu-card[data-card=errands]')"); await sleep(300);
        const pt = await evaluate(p, "(()=>{const r=document.querySelector('.fp-menu-card[data-card=errands]').getBoundingClientRect();return {x:r.right-24,y:r.top+24};})()");
        await p.send('Input.dispatchMouseEvent', { type: 'mousePressed', button: 'left', clickCount: 1, ...pt });   // the long press (600 ms) on the card's corner
        await waitFor(p, "!!document.querySelector('.jc-color-dialog[open]')", 20000);
        await p.send('Input.dispatchMouseEvent', { type: 'mouseReleased', button: 'left', clickCount: 1, ...pt });
        await waitFor(p, "!!document.querySelector('.jc-color-dialog[open] .jp-saved-head button')", 20000); await sleep(300);
        await evaluate(p, 'document.activeElement?.blur()');

        // ---- keyboard down: the row at every scroll position
        const max = await evaluate(p, `(()=>{const s=${SCROLLER};return s.scrollHeight-s.clientHeight})()`);
        await guard('the picker is longer than the dialog', async () => assert.ok(max > 100, `the colour picker scrolls (${max} px) — otherwise this case checks nothing`));
        const cut = [];
        for (let i = 0; i <= STEPS; i++) {
          const y = Math.round(max * i / STEPS);
          await evaluate(p, `(()=>{${SCROLLER}.scrollTop=${y}})()`); await sleep(120);
          const row = await evaluate(p, `(${rowState})()`);
          for (const b of row) if (!b.whole || !b.hit) cut.push(`${b.label}@${y} (${b.top}–${b.bottom}${b.hit ? '' : ', not reachable'})`);
          if (i === 0) await save('1-top');
          if (i === STEPS / 2) await save('2-mid');
          if (i === STEPS) await save('4-end');
        }
        await guard('row whole at every scroll position', async () => assert.deepEqual(cut, [], `「恢复默认 / 取消 / 保存」 whole and reachable at ${STEPS + 1} scroll positions`));
        // the position the ticket was filed from: 「保存」 half under the dialog's bottom edge (pre-fix: the dialog scrolls; else the same place in the picker)
        await evaluate(p, `(()=>{const d=document.querySelector('.jc-color-dialog[open]'),s=${SCROLLER},b=d.querySelector('.jc-dialog-actions .fp-action').getBoundingClientRect();
          if(s===d)d.scrollTop+=b.top+b.height/2-(d.getBoundingClientRect().top+d.clientTop+d.clientHeight);else s.scrollTop=s.scrollHeight-s.clientHeight-b.height/2})()`); await sleep(200);
        await save('3-save-edge');
        await guard('「保存」 whole where it used to be cut', async () => {
          const s = (await evaluate(p, `(${rowState})()`)).at(-1);
          assert.ok(s.whole && s.hit, `「${s.label}」 (${s.top}–${s.bottom}) is whole inside the dialog`);
        });
        await guard('row in the flow', async () => {
          const s = await evaluate(p, "(()=>{const a=document.querySelector('.jc-color-dialog .jc-dialog-actions'),s=getComputedStyle(a);return {pos:s.position,inDialog:a.parentElement.matches('.jc-color-dialog')}})()");
          assert.equal(s.pos, 'static', 'the action row is not pinned (sticky / fixed / absolute) over the picker');
        });
        await guard('nothing of the picker is lost', async () => {
          const g = await evaluate(p, `(()=>{const d=document.querySelector('.jc-color-dialog[open]'),s=${SCROLLER},e=s.getBoundingClientRect(),top=e.top+s.clientTop,bottom=top+s.clientHeight;
            s.scrollTop=0;const first=d.querySelector('.jc-sv').getBoundingClientRect().top;s.scrollTop=s.scrollHeight;const last=d.querySelector('.jp-palette').getBoundingClientRect().bottom;
            return {first:first>=top-.5,last:last<=bottom+.5}})()`);
          assert.deepEqual(g, { first: true, last: true }, 'the colour square (top) and the palette library (end) both scroll fully into view');
        });

        // the reason a greyed Save gives is written right above the row, outside the scrolling picker
        await evaluate(p, "(()=>{const f=document.querySelector('.jc-color-dialog[open] .jc-color-fields input');f.value='#12';f.dispatchEvent(new Event('input',{bubbles:true}))})()"); await sleep(250);
        await save('7-reason');
        await guard('reason line above the row', async () => {
          const g = await evaluate(p, `(()=>{const d=document.querySelector('.jc-color-dialog[open]'),w=d.querySelector('.jc-color-why'),a=d.querySelector('.jc-dialog-actions'),r=w.getBoundingClientRect(),b=d.getBoundingClientRect();
            return {text:!!w.textContent.trim(),whole:r.height>0&&r.top>=b.top&&r.bottom<=a.getBoundingClientRect().top+.5,gap:Math.round(a.getBoundingClientRect().top-r.bottom),disabled:d.querySelector('.jc-dialog-actions .fp-action').disabled,row:(${rowState})().every(x=>x.whole)}})()`);
          assert.ok(g.text && g.disabled, 'an unfinished HEX greys Save and says why');
          assert.ok(g.whole && g.row && g.gap >= 8, `the reason is whole, ${g.gap} px above a whole row`);
        });
        await evaluate(p, "(()=>{const f=document.querySelector('.jc-color-dialog[open] .jc-color-fields input');f.value='#536FA0';f.dispatchEvent(new Event('input',{bubbles:true}))})()"); await sleep(150);

        // ---- keyboard up (phone): every text field, focused, is in view and uncovered
        if (phone) {
          const n = await evaluate(p, `[...document.querySelectorAll('.jc-color-dialog[open] :is(${FIELD})')].filter(n=>!n.disabled&&!n.readOnly&&n.getClientRects().length).length`);
          await guard('fields', async () => assert.ok(n >= 5, `${n} text fields in the colour dialog, expected at least 5`));
          for (let i = 0; i < n; i++) {
            await evaluate(p, `(()=>{const el=[...document.querySelectorAll('.jc-color-dialog[open] :is(${FIELD})')].filter(n=>!n.disabled&&!n.readOnly&&n.getClientRects().length)[${i}];el.scrollIntoView({block:'center',inline:'nearest'});el.focus({preventScroll:true})})()`);
            await sleep(80);
            await evaluate(p, `window.__kbd(${KB})`); await sleep(450);
            const m = await evaluate(p, `(${fieldState})(${i}, ${JSON.stringify(FIELD)})`);
            await guard(`keyboard up · ${m.name}`, async () => {
              assert.equal(m.kb, '1', 'the page saw the keyboard');
              assert.ok(m.focused && m.inside && !m.cover.length, `field ${m.name} (${m.rect}) is focused, above the keyboard (${m.view})${m.cover.length ? ' and covered by ' + m.cover.join(',') : ''}`);
            });
            if (i === 0 || i === n - 1) {
              // the area the keyboard takes, painted only for the picture after the measurement: a popover, so it is above the modal
              // dialog in the top layer (CSSOM: the page CSP drops an injected <style>)
              await evaluate(p, "(()=>{const k=document.createElement('div'),s=k.style,vv=window.visualViewport;k.id='p0396-kbd';k.popover='manual';s.position='fixed';s.inset='auto';s.left='0';s.top=vv.height+'px';s.width='100vw';s.height=(innerHeight-vv.height)+'px';s.margin='0';s.padding='0';s.border='0';s.borderTop='1px solid rgba(250,249,245,.3)';s.boxSizing='border-box';s.background='#2b2a27';s.color='#faf9f5';s.placeItems='center';s.font='600 16px sans-serif';k.textContent=document.documentElement.lang.startsWith('en')?'Keyboard (simulated)':'键盘（模拟）';document.body.append(k);k.showPopover();s.display='grid'})()");
              await save(i === 0 ? '5-kb-hex' : '6-kb-last-field');
              await evaluate(p, "document.getElementById('p0396-kbd')?.remove()");
            }
            await evaluate(p, 'window.__kbd(0);document.activeElement?.blur()'); await sleep(200);
          }
          // the keyboard goes away again: the row is back, whole
          await guard('row whole after the keyboard', async () => {
            const bad = (await evaluate(p, `(${rowState})()`)).filter(b => !b.whole || !b.hit).map(b => b.label);
            assert.deepEqual(bad, [], 'the row is whole again once the keyboard is down');
          });
        }
        await evaluate(p, "document.querySelector('.jc-color-dialog')?.dispatchEvent(new Event('cancel',{cancelable:true}))");
      } finally { await p.dispose(); }
    }
  } finally { await B.close(); await fake.stop(); await web.stop(); }
  if (EXPECT_FAIL) {
    assert.ok(failures.length, 'negative control: the pre-fix public must fail');
    console.log('NEGATIVE CONTROL OK —', failures.length, 'failing checks');
    for (const f of failures) console.log('  expected red:', f);
  }
  console.log(`p0396-color-save ${TAG} OK (${checks} checks) → ${OUT}`);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) await runP0396();
