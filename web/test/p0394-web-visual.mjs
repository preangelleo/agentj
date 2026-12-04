// 0394 — the phone page's visual ticket (INCOMING-0389-popup-text-buttons-1203 + INCOMING-0391-visual-preexisting-1203),
// checked in the paired page with the shipped CSS, zh × dark / light at 390×844 and 1440×900:
//   #1 inline code on the always-Noir surfaces (notice, Agent-name dialog, full command view) is readable in the light theme
//   #2 the calendar editor: 「编辑文字」「取消」「保存」 are Lotion / Noir buttons; the footer does not sit on the note field
//   #3 a long centre confirmation keeps 「取消 / 发送」 inside the box and the text above them
//   #4 the colour dialog: 「恢复默认」「取消」「保存」 solid, in the flow at the dialog's end (never pinned over a field); the palette library is not a Lotion slab
//   0389 「返回修改」「暂时不配置了」「显示转移码」「撤销」 are solid buttons
//   #6 the To-do filter's chosen chip = transparent + solid edge + bold (the planted .fp-tab twin is in p0389-non-button-specimens)
// The choice controls inside these surfaces (filter chips, palette swatches' frame, checkbox) are asserted NOT to take the
// action look. Env: AJ_P0394_SHOTS (default reports/qa/p0394/, PNGs not tracked) / AJ_P0394_TAG (after) / AJ_P0394_PUBLIC
// (another public dir) / AJ_P0394_EXPECT_FAIL=1 (negative control on the pre-fix public) / AJ_P0394_SIZES (390x844,1440x900).
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitFor, waitState, evaluate, shoot, sleep } from './browser.mjs';
import { assertActionButtons, assertNonButtonControls } from './non-button-controls.mjs';

const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const OUT = process.env.AJ_P0394_SHOTS || join(ROOT, 'reports/qa/p0394');
const TAG = process.env.AJ_P0394_TAG || 'after';
const EXPECT_FAIL = process.env.AJ_P0394_EXPECT_FAIL === '1';
const SIZES = (process.env.AJ_P0394_SIZES || '390x844,1440x900').split(',').map(x => x.split('x').map(Number));

const act = (id, label) => ({ id, label });
const CARDS = [
  { id: 'errands', name: { zh: '杂事', en: 'Errands' }, desc: { zh: '家里的零碎事情', en: 'Small things' }, template: 'checklist', icon: 'checklist', accent: 'windstorm', on: true },
  { id: 'todo', name: { zh: '待办', en: 'To-do' }, desc: { zh: '待办', en: 'To-do' }, icon: 'checklist', accent: 'windstorm', on: true, official: true, plus: 'agentj-add-todo' },
];
const GET = {
  errands: { ok: true, id: 'errands', template: 'checklist', items: [{ id: 'milk', text: '买牛奶和鸡蛋', done: false, acts: [act('later', '改天')] }],
    selection: [], actions: [{ id: 'add', label: '加一条', draft: true }], links: [], anchors: [] },
  todo: { ok: true, id: 'todo', template: 'checklist', items: [
    { id: 't1', text: '给妈妈打个电话', done: false, owner: 'owner' }, { id: 't2', text: '整理本周周报', done: false, owner: 'agent' },
    { id: 't3', text: '续订域名', done: false, owner: 'owner' }], todo: {}, selection: [], actions: [], links: [], anchors: [] },
};
const PALETTE = { id: 'p1', colors: ['#4c335f', '#5e4572', '#715886', '#856b9b', '#997eb0', '#ad92c5', '#c2a7db', '#d8bcf1', '#ebd5ff', '#f9f2ff'] };
const LONG = '请为我的英语单词卡出 100 个「大学英语六级」水平的新词：先看已有的词，学过的不要再出；选真正属于这个水平、学了有用的词，不要太简单。'.repeat(9);

// text contrast of `sel` against everything painted under it (translucent chips composited down to the first opaque fill)
function inkContrast(sel) {
  const e = document.querySelector(sel);
  if (!e) return null;
  const rgb = s => { const m = s.match(/[\d.]+/g).map(Number), k = s.startsWith('color(') ? 255 : 1; return { c: m.slice(0, 3).map(v => v * k), a: m[3] ?? 1 }; };
  const lum = c => { const [r, g, b] = c.map(v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
  const stack = [];
  for (let n = e; n && n.nodeType === 1; n = n.parentElement) { const b = rgb(getComputedStyle(n).backgroundColor); if (b.a > 0) { stack.push(b); if (b.a >= 1) break; } }
  let base = stack.length && stack.at(-1).a >= 1 ? stack.pop().c : [255, 255, 255];
  while (stack.length) { const b = stack.pop(); base = base.map((v, i) => v * (1 - b.a) + b.c[i] * b.a); }
  const f = rgb(getComputedStyle(e).color), fc = f.c.map((v, i) => v * f.a + base[i] * (1 - f.a));
  const a = lum(fc), b = lum(base);
  return +((Math.max(a, b) + .05) / (Math.min(a, b) + .05)).toFixed(2);
}
const box = sel => `(()=>{const n=document.querySelector(${JSON.stringify(sel)});if(!n||!n.getClientRects().length)return null;const r=n.getBoundingClientRect();return {top:r.top,bottom:r.bottom,left:r.left,right:r.right}})()`;

export async function runP0394() {
  mkdirSync(OUT, { recursive: true });
  const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*', ...(process.env.AJ_P0394_PUBLIC ? { publicDir: process.env.AJ_P0394_PUBLIC } : {}) });
  const fake = await startFakeHost();
  const B = await launch();
  const url = web.url.replace('127.0.0.1', 'localhost');
  const failures = [];
  let checks = 0;
  try {
    for (const [w, h] of SIZES) for (const theme of ['dark', 'light']) {
      const tag = `${w}-${theme}`;
      fake.reset();
      fake.st.caps = ['jcards1', 'jpalette1'];
      fake.st.prefs = { appearance: { language: 'zh', theme }, voice: { speak_replies: false, wake_enabled: false }, agent: { session_mode: 'shared' } };
      fake.st.onApp = async (c, m, send) => {
        const reply = (t, v) => send({ t, r: m.r, ...v }).then(() => true);
        if (m.t === 'jcard_list') return reply('jcard_items', { cards: CARDS, colors: {} });
        if (m.t === 'jcard_get') return reply('jcard_get', GET[m.id] || GET.errands);
        if (m.t === 'jpalette') return reply('jpalette', { ok: true, palettes: [PALETTE] });
        return false;
      };
      const p = await newPage(B, w, h, theme, { touch: w < 500, allow: [url, fake.relay + '/'] });
      const save = async name => writeFileSync(join(OUT, `${TAG}-${name}-${tag}.png`), await shoot(p, ''));
      const guard = async (label, f) => {
        try { await f(); checks++; } catch (e) { if (!EXPECT_FAIL || e.code !== 'ERR_ASSERTION') throw e; failures.push(`${tag} ${label}: ${e.message.split('\n')[0]}`); }
      };
      const mod = (name, script) => evaluate(p, `import('./js/${name}.js').then(m=>{${script}})`);
      const within = async (inner, outer, label) => {
        const [a, b] = [await evaluate(p, box(inner)), await evaluate(p, box(outer))];
        assert.ok(a && b, `${label}: ${inner} and ${outer} are shown`);
        assert.ok(a.top >= b.top - 1 && a.bottom <= b.bottom + 1 && a.bottom <= h + 1, `${label}: ${inner} (${Math.round(a.top)}–${Math.round(a.bottom)}) stays inside ${outer} (${Math.round(b.top)}–${Math.round(b.bottom)})`);
      };
      try {
        await navigate(p, fake.newPairing(url + '?lang=zh')); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
        await evaluate(p, "for(const id of ['phone-env-dismiss','a2hs-ok','confirm-no']){const b=document.getElementById(id);if(b?.offsetParent)b.click()}");
        await mod('settings', `m.applyThemeLocal('${theme}')`);
        await fake.send({ t: 'status', s: 'idle', name: 'Agent J' });
        await sleep(400);

        // ---- #1 inline code on Noir surfaces
        await mod('ui', "m.notify({kind:'info',shape:'rect',ms:600000,text:'请在电脑上运行 `agentj doctor` 再试一次'})");
        await waitFor(p, "!!document.querySelector('#toast.on code')"); await sleep(300);
        await save('01-notice-code');
        await guard('notice code', async () => { const c = await evaluate(p, `(${inkContrast})('#toast code')`); assert.ok(c >= 4.5, `notice inline code contrast ${c} ≥ 4.5`); });
        await mod('ui', 'm.toastOff()');
        await evaluate(p, "document.getElementById('nameDlg').hidden=false"); await sleep(300);
        await save('02-name-dialog');
        await guard('name dialog code', async () => { const c = await evaluate(p, `(${inkContrast})('#nameDlg code')`); assert.ok(c >= 4.5, `Agent-name dialog inline code contrast ${c} ≥ 4.5`); });
        await evaluate(p, "document.getElementById('nameDlg').hidden=true");
        await evaluate(p, "(()=>{const d=document.getElementById('full541');d.querySelector('pre').textContent='agentj google youtube upload --title 周报样例 --file ~/Videos/weekly.mp4';d.showModal()})()"); await sleep(400);
        await save('03-command-full');
        await guard('full command', async () => { const c = await evaluate(p, `(${inkContrast})('#full541 pre')`); assert.ok(c >= 4.5, `full command view contrast ${c} ≥ 4.5`); });
        await evaluate(p, "document.getElementById('full541').close()");

        // ---- #2 calendar editor
        await mod('calendar', `const holder=document.createElement('div');holder.id='p0394-cal';holder.style.position='fixed';holder.style.left='-9999px';document.body.append(holder);m.drawCalendar(holder,{events:[]},{},()=>{});holder.querySelector('[data-day]').click()`);
        await waitFor(p, "!!document.querySelector('dialog.jc-cal-dialog[open]')"); await sleep(500);
        await evaluate(p, "document.activeElement?.blur()");
        await save('04-calendar-editor');
        await guard('calendar actions', () => assertActionButtons(p, 'dialog.jc-cal-dialog', `${tag} 添加日程`, ['.fp-action'], { min: 3 }));
        await guard('calendar footer', async () => {
          const g = await evaluate(p, `(()=>{const d=document.querySelector('dialog.jc-cal-dialog'),r=x=>d.querySelector(x).getBoundingClientRect();return {note:r('[data-edit-note]').bottom,footer:r('.jc-cal-footer').top,sh:d.scrollHeight,ch:d.clientHeight}})()`);
          assert.ok(g.footer >= g.note, `the 取消/保存 row (top ${Math.round(g.footer)}) does not cover 「编辑文字」 (bottom ${Math.round(g.note)})`);
          assert.ok(g.sh <= g.ch + 1, `the editor fits without scrolling (${g.sh} ≤ ${g.ch})`);
        });
        await evaluate(p, "document.querySelector('dialog.jc-cal-dialog').close();document.getElementById('p0394-cal').remove()");

        // ---- #3 long centre confirmation
        await mod('ui', `void m.confirmSheet('把这条消息发给 Agent？', ${JSON.stringify(LONG)}, '发送')`);
        await waitFor(p, "!document.getElementById('confirm').hidden"); await sleep(600);
        await save('05-long-confirm');
        await guard('long confirm buttons in the box', async () => {
          await within('#confirm-yes', '#confirm > .box', '长确认'); await within('#confirm-no', '#confirm > .box', '长确认');
          const [t, y] = [await evaluate(p, box('#confirm-text')), await evaluate(p, box('#confirm-yes'))];
          assert.ok(t.bottom <= y.top + 1, `the text (bottom ${Math.round(t.bottom)}) ends above the buttons (top ${Math.round(y.top)})`);
          assert.ok(await evaluate(p, "(()=>{const t=document.getElementById('confirm-text');return t.scrollHeight>t.clientHeight+20})()"), 'the long text scrolls inside the box');
        });
        await guard('long confirm actions', () => assertActionButtons(p, '#confirm', `${tag} 长确认`, ['#confirm-no', '#confirm-yes'], { min: 2 }));
        await mod('ui', 'm.closeConfirm()');
        // a short one is laid out as before: no inner scrolling
        await mod('ui', "void m.confirmSheet('把这条消息发给 Agent？', '给妈妈打个电话', '发送')");
        await waitFor(p, "!document.getElementById('confirm').hidden"); await sleep(400);
        await save('05b-short-confirm');
        await guard('short confirm', async () => {
          const g = await evaluate(p, "(()=>{const t=document.getElementById('confirm-text'),r=t.getBoundingClientRect(),y=document.getElementById('confirm-yes').getBoundingClientRect();return {scroll:t.scrollHeight>t.clientHeight+1,h:r.height,gap:y.top-r.bottom}})()");
          assert.ok(!g.scroll, 'a short confirmation text does not scroll');
          assert.ok(g.h <= 40 && g.gap <= 40, `a one-line confirmation keeps its compact layout (text ${Math.round(g.h)}px, ${Math.round(g.gap)}px above the buttons)`);
        });
        await mod('ui', 'm.closeConfirm()');

        // ---- 0389: plain-text actions on the goal / WeChat / seat-transfer dialogs
        const pay = { id: '1'.repeat(32), n: '2'.repeat(32), epk: Buffer.alloc(32, 7).toString('base64url'), ttl: 600 };
        await mod('longtask', `m.add({...${JSON.stringify(pay)},card:{card_id:'${pay.id}',nonce:'n1',title:'整理周报',goal:'把本周进展整理成一页',required:[],optional:[]}})`);
        await waitFor(p, "!!document.querySelector('#lt-back')?.getClientRects().length"); await sleep(400);
        await save('09-goal');
        await guard('goal back', () => assertActionButtons(p, '#lt', `${tag} 开工前确认`, ['#lt-back'], { min: 1 }));
        await mod('longtask', 'm.clear()');
        await mod('settings', "m.open('main')"); await sleep(300);
        await mod('wechat', 'm.show()');
        await waitFor(p, "!!document.querySelector('#wc-later')?.getClientRects().length"); await sleep(400);
        await save('10-wechat');
        await guard('wechat later', () => assertActionButtons(p, '#wechat-panel', `${tag} 微信`, ['#wc-later'], { min: 1 }));
        await mod('wechat', 'm.reset()');
        await mod('seatxfer', "m.open({prompt:'示例转移说明',expires_at:Math.floor(Date.now()/1000)+300})");
        await waitFor(p, "!!document.querySelector('#sxf-undo')?.getClientRects().length"); await sleep(400);
        await save('11-seat-transfer');
        await guard('seat transfer', () => assertActionButtons(p, '#sxf', `${tag} 转移席位`, ['#sxf-eye', '#sxf-undo'], { min: 2 }));
        await mod('seatxfer', 'm.close()');
        await mod('settings', 'm.close()'); await sleep(300);

        // ---- #6 the real To-do card: the chosen filter chip is an outlined choice, the other two rest dashed
        await mod('jcards', 'return m.refresh()');
        await waitFor(p, "import('./js/jcards.js').then(m=>m.deck().some(c=>c.id==='todo'))");
        await mod('five-pages', "m.openTarget('todo')");
        await waitFor(p, "document.querySelectorAll('.jc-body[data-card=todo] .jc-filter-chip').length===3"); await sleep(400);
        await save('12-todo-filter');
        await guard('todo filter', async () => {
          const m = await assertNonButtonControls(p, '.jc-body[data-card=todo]', `${tag} 待办筛选`, { selectors: ['.jc-filter-chip'], actions: [], min: 3 });
          assert.equal(m.controls.filter(c => c.chosen).length, 1, 'one filter chip is chosen');
        });

        // ---- #4 the colour dialog, opened from the card deck
        await mod('five-pages', 'm.toggleMenu()');
        await waitFor(p, "!document.querySelector('#five-menu').hidden && !!document.querySelector('.fp-menu-card[data-card=errands]')"); await sleep(300);
        const pt = await evaluate(p, "(()=>{const r=document.querySelector('.fp-menu-card[data-card=errands]').getBoundingClientRect();return {x:r.right-24,y:r.top+24};})()");
        await p.send('Input.dispatchMouseEvent', { type: 'mousePressed', button: 'left', clickCount: 1, ...pt }); await sleep(650);
        await p.send('Input.dispatchMouseEvent', { type: 'mouseReleased', button: 'left', clickCount: 1, ...pt });
        await waitFor(p, "!!document.querySelector('.jc-color-dialog[open] .jp-saved-head button')"); await sleep(300);
        // 0396: the picker scrolls inside the dialog (.jc-color-scroll); on a pre-0396 public the dialog itself scrolls
        const scrollTo = y => evaluate(p, `(()=>{const d=document.querySelector('.jc-color-dialog .jc-color-scroll')||document.querySelector('.jc-color-dialog');d.scrollTop=${y}==='end'?d.scrollHeight:${y}==='mid'?(d.scrollHeight-d.clientHeight)/2:0;return d.scrollTop})()`);
        for (const [pos, name] of [['"top"', '06-colour-top'], ['"mid"', '07-colour-library'], ['"end"', '08-colour-bottom']]) {
          await scrollTo(pos); await sleep(300);
          await save(name);
          // 0394 r2 (Jarvis 12-04): the row is not pinned — it sits at the end of the dialog, whole once scrolled there
          if (pos === '"end"') await guard(`colour dialog actions whole at the end (${name})`, async () => { for (const n of [1, 2, 3]) await within(`.jc-color-dialog .jc-dialog-actions button:nth-child(${n})`, '.jc-color-dialog', '卡片颜色'); });
        }
        await guard('colour dialog actions', () => assertActionButtons(p, '.jc-color-dialog[open]', `${tag} 卡片颜色`, ['.jc-dialog-actions button'], { min: 3 }));
        await guard('colour dialog row in the flow', async () => assert.equal(await evaluate(p, "getComputedStyle(document.querySelector('.jc-color-dialog .jc-dialog-actions')).position"), 'static', 'the colour dialog action row is not pinned over the fields'));
        await guard('colour library panel', async () => {
          const s = await evaluate(p, "(()=>{const s=getComputedStyle(document.querySelector('.jc-color-dialog .jp-palette'));return {fill:s.backgroundColor,ink:s.color}})()");
          assert.equal(s.fill, 'rgba(0, 0, 0, 0)', `the palette library has no slab of its own in the ${theme} theme (${s.fill})`);
          assert.equal(s.ink, 'rgb(250, 249, 245)', `the palette library text is Lotion on the Noir dialog (${s.ink})`);
          const c = await evaluate(p, `(${inkContrast})('.jc-color-dialog .jp-palette p')`);
          assert.ok(c >= 4.5, `the palette hint line is readable on the Noir dialog (${c} ≥ 4.5)`);
        });
        await scrollTo('"mid"');
        await guard('colour library actions', () => assertActionButtons(p, '.jc-color-dialog[open] .jp-palette', `${tag} 配色库`, ['.jc-chip'], { min: 4 }));
        await evaluate(p, "document.querySelector('.jc-color-dialog')?.dispatchEvent(new Event('cancel',{cancelable:true}))");
      } finally { await p.dispose(); }
    }
  } finally { await B.close(); await fake.stop(); await web.stop(); }
  if (EXPECT_FAIL) {
    assert.ok(failures.length, 'negative control: the pre-fix public must fail');
    console.log('NEGATIVE CONTROL OK —', failures.length, 'failing checks');
    for (const f of failures) console.log('  expected red:', f);
  }
  console.log(`p0394-web-visual ${TAG} OK (${checks} checks) → ${OUT}`);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) await runP0394();
