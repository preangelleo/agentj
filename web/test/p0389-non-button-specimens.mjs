// 0389 + 0390 (Jarvis 2026-12-03: a tap that performs an action is a solid button; only choices are transparent + dashed),
// rendered with the shipped CSS inside the paired page (dark / light, 390×844) — the browser half of the CSS gate
// non-button-controls.test.mjs.
// CHOICES (planted): 启动卡选项 .lt-opt · 文件预览 .mpvtab · 待办/文件筛选 .jc-filter-chip / 路径 .jc-crumb · English 级别
// .jc-english-choice · 五页筛选 .fp-tab / .fp-card .fp-tab / .busy-tabs · 表单 .fopt / 1–10 .fstar / .fadd · 设置
// button.setval.setwide / .rsassist__chip / 模型 Key .kbtn--add.
// ACTIONS (0390): planted card chips 「改天」「更多」「选择」, then the real surfaces from the 0.30.90 review — the checklist card
// (shots 10 / 14), the colour dialog's palette library 「刷新配色库」「载入」「删除」 (41) and 「收回授权」 on the approval strip
// next to the grant bar's (84 / 87): solid Lotion / Noir, ≥ 4.5:1, apart from their surface, never plain text.
// Same env as p0389-mail-rows.mjs (AJ_P0389_SHOTS / _TAG / _PUBLIC / _EXPECT_FAIL).
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitFor, waitState, evaluate, shoot, sleep } from './browser.mjs';
import { assertActionButtons, assertNonButtonControls } from './non-button-controls.mjs';

const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const OUT = process.env.AJ_P0389_SHOTS || join(ROOT, 'reports/qa/p0389-mail-rows');
const TAG = process.env.AJ_P0389_TAG || 'after';
const EXPECT_FAIL = process.env.AJ_P0389_EXPECT_FAIL === '1';
const FAMILIES = ['.lt-opt', '.mpvtab', '.jc-filter-chip', '.jc-crumb', '.jc-english-choice', '.fp-tab', '.busy-tabs button', '.fopt', '.fstars.ten .fstar', '.fadd',
  'button.setval.setwide', '.rsassist__chip', '.kbtn--add'];

// Built with DOM calls (the page CSP refuses injected <style>; layout tweaks go through CSSOM).
function plant(where) {
  const mk = (tag, cls, text, attrs = {}) => {
    const n = document.createElement(tag); if (cls) n.className = cls; if (text) n.textContent = text;
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); if (tag === 'button') n.type = 'button'; return n;
  };
  const sheet = mk('div'); sheet.id = 'p0389-spec';
  Object.assign(sheet.style, { position: 'fixed', inset: '0', zIndex: '9999', overflow: 'auto', padding: '12px 16px',
    background: 'var(--menu-bg)', color: 'var(--menu-text)', display: 'flex', flexDirection: 'column', gap: '10px', fontSize: '13px' });
  const row = (label, ...kids) => {
    const r = mk('div'); Object.assign(r.style, { display: 'flex', flexWrap: 'wrap', gap: '8px', alignItems: 'center' });
    const l = mk('div', '', label); Object.assign(l.style, { flex: '1 0 100%', opacity: '.7', fontSize: '12px' });
    r.append(l, ...kids); return r;
  };
  const wrap = (cls, ...kids) => { const w = mk('div', cls); Object.assign(w.style, { position: 'static', inset: 'auto', display: 'flex', flexWrap: 'wrap', gap: '8px', width: '100%' }); w.append(...kids); return w; };
  const action = mk('button', 'aj-action aj-action--primary', '发送（按钮）');
  const lt = wrap('lt', wrap('lt-input', mk('button', 'lt-opt', '每天一次'), mk('button', 'lt-opt', '每周一次', { 'aria-pressed': 'true' })));
  const mdoc = wrap('mdoc', wrap('mpvtabs', mk('button', 'mpvtab', 'Sheet1', { 'aria-selected': 'true' }), mk('button', 'mpvtab', 'Sheet2')));
  const jc = wrap('jc-body', mk('button', 'jc-chip jc-filter-chip', '全部', { 'aria-pressed': 'true' }), mk('button', 'jc-chip jc-filter-chip', '我', { 'aria-pressed': 'false' }),
    mk('button', 'jc-chip jc-crumb', '~'), mk('button', 'jc-chip jc-crumb', 'notes'));
  // 0390: the same family's actions — a tap runs something, so they are buttons
  const jcAct = wrap('jc-body', mk('button', 'jc-chip', '改天'), mk('button', 'jc-chip jc-more', '更多', { 'aria-haspopup': 'dialog' }),
    mk('button', 'jc-chip jc-sel-toggle', '选择', { 'aria-pressed': 'false' }));
  jcAct.id = 'p0390-jc-actions';
  const en = wrap('jc-english-dialog', mk('button', 'jc-chip jc-english-choice', '初级', { role: 'radio', 'aria-checked': 'true' }),
    mk('button', 'jc-chip jc-english-choice', '中级', { role: 'radio', 'aria-checked': 'false' }));
  en.style.background = 'var(--c-noir)'; en.style.padding = '8px'; en.style.color = 'var(--c-lotion)';
  const fp = wrap('fp-tabs', mk('button', 'fp-tab', '全部', { 'aria-pressed': 'true' }), mk('button', 'fp-tab', '全局', { 'aria-pressed': 'false' }));
  const fpc = wrap('fp-card', wrap('fp-tabs', mk('button', 'fp-tab', '本机', { 'aria-pressed': 'true' }), mk('button', 'fp-tab', '项目', { 'aria-pressed': 'false' })));
  fpc.style.background = 'var(--c-lotion)'; fpc.style.padding = '8px';
  const busy = wrap('busy-tabs', mk('button', '', '进行中', { 'aria-selected': 'true' }), mk('button', '', '已完成', { 'aria-selected': 'false' }));
  const opt = (text, on, chk) => { const b = mk('button', 'fopt' + (chk ? ' chk' : '') + (on ? ' on' : '')); const i = mk('span', 'fmark'); const t = mk('span', 'ftxt', text); b.append(i, t); return b; };
  const stars = wrap('fstars ten', ...[1, 2, 3, 4, 5].map(n => mk('button', 'fstar' + (n === 4 ? ' on' : ''), String(n))));
  const form = wrap('fq', wrap('fopts', opt('早上', true), opt('晚上', false), opt('周末也提醒', false, true)), stars, mk('button', 'fadd', '+ 添加一项'));
  const keys = wrap('relay-keys-mount', mk('button', 'kbtn kbtn--add', '+'));
  sheet.append(row('真按钮（应为实底）', action), row('启动卡选项', lt), row('文件预览标签', mdoc), row('卡片筛选 / 路径（选择）', jc), row('卡片动作（按钮）', jcAct), row('English 级别', en),
    row('五页筛选', fp), row('卡片内筛选', fpc), row('后台任务标签', busy), row('表单选项 / 1–10 / 添加', form), row('新增 Key', keys));
  const settings = document.getElementById('settings');
  const sv = mk('button', 'setval setwide', 'Claude Code'), rs = wrap('rsassist__chips', mk('button', 'rsassist__chip', '30 分钟', { 'aria-checked': 'false' }),
    mk('button', 'rsassist__chip', '2 小时', { 'aria-checked': 'true' }));
  const box = mk('div'); box.id = 'p0389-spec-settings'; box.append(row('设置：切换值 / 重启助手 chip', sv, rs));
  if (where === 'settings') { settings.hidden = false; settings.prepend(box); }
  document.body.append(sheet);
}

// ---------------------------------------------------------------- 0390: the real action surfaces
const CARD = 'errands';
const CARDS = [{ id: CARD, name: { zh: '杂事', en: 'Errands' }, desc: { zh: '家里的零碎事情', en: 'Small things' }, template: 'checklist',
  icon: 'checklist', accent: 'windstorm', on: true }];
const act = (id, label) => ({ id, label });
const CHECKLIST = { ok: true, id: CARD, template: 'checklist',
  items: [
    { id: 'milk', text: '买牛奶和鸡蛋', done: false, acts: [act('ask', '问问'), act('later', '改天')] },
    { id: 'plant', text: '给阳台的花换盆', done: false, acts: [act('ask', '问问'), act('later', '改天'), act('split', '拆成小步')] },
    { id: 'call', text: '给妈妈打个电话', done: true, acts: [act('ask', '问问'), act('later', '改天')] },
  ],
  selection: [act('clear', '删掉选中')], actions: [{ id: 'add', label: '加一条', draft: true }], links: [], anchors: [] };
const PALETTE = { id: 'p1', colors: ['#4c335f', '#5e4572', '#715886', '#856b9b', '#997eb0', '#ad92c5', '#c2a7db', '#d8bcf1', '#ebd5ff', '#f9f2ff'] };
const CARD_ACTIONS = [`.jc-body[data-card="${CARD}"] .jc-chip:not(.jc-filter-chip):not(.jc-crumb)`];

async function realActions(p, fake, theme, save, guard) {
  // approval strip (#116 elev-grant, review shot 84) next to the grant bar (#grant-off, shot 87) — both 「收回授权」
  await fake.addTurn({ k: 'phone', dev: 'other', name: 'iPhone', text: '上次做 PDF 的技能，是 speech deck 对吧' }, '好的，这次按上次的做法来。');
  await fake.send({ t: 'elev_grants', items: [{ g: '0123456789abcdef', exe: 'gzip', fmt: 'gzip -c -d', dev: 'x', left: 600 }] });
  await waitFor(p, `!document.getElementById('elev-grant')?.hidden`);
  await sleep(400);
  await save('06-approval-strip');
  await guard(`${theme} approval strip`, () => assertActionButtons(p, '#elev-grant', `${theme} 授权条`, ['#elev-grant-revoke'], { min: 1 }));
  await evaluate(p, `(()=>{document.getElementById('elev-grant').hidden=true;const b=document.getElementById('grant-bar');document.getElementById('grant-text').textContent='10 分钟内同类操作不再询问';b.hidden=false;return 1})()`);
  await sleep(300);
  await save('06b-grant-bar');
  await guard(`${theme} grant bar`, () => assertActionButtons(p, '#grant-bar', `${theme} 授权栏`, ['#grant-off'], { min: 1, sooty: true }));
  await evaluate(p, `document.getElementById('grant-bar').hidden=true`);

  // the checklist card face (review shots 10 / 14): row 「改天」, row 「更多」, 「选择」
  await evaluate(p, "import('./js/jcards.js').then(m=>m.refresh())");
  await waitFor(p, `import('./js/jcards.js').then(m=>m.deck().some(c=>c.id==='${CARD}'))`);
  await evaluate(p, `import('./js/five-pages.js').then(m=>m.openJlink('card/${CARD}'))`);
  await waitFor(p, `!!document.querySelector('.jc-body[data-card="${CARD}"] .jc-more')`);
  await sleep(400);
  await save('07-checklist-card');
  await guard(`${theme} checklist card`, () => assertActionButtons(p, `.jc-body[data-card="${CARD}"]`, `${theme} 清单卡`, CARD_ACTIONS, { min: 4 }));

  // the colour dialog's palette library (review shot 41): 保存配色 / 刷新配色库 / 载入 / 删除
  await evaluate(p, "import('./js/five-pages.js').then(m=>m.toggleMenu())");
  await waitFor(p, `!document.querySelector('#five-menu').hidden && !!document.querySelector('.fp-menu-card[data-card=${CARD}]')`);
  await sleep(300);
  const pt = await evaluate(p, `(()=>{const r=document.querySelector('.fp-menu-card[data-card=${CARD}]').getBoundingClientRect();return {x:r.right-24,y:r.top+24};})()`);
  await p.send('Input.dispatchMouseEvent', { type: 'mousePressed', button: 'left', clickCount: 1, ...pt }); await sleep(650);
  await p.send('Input.dispatchMouseEvent', { type: 'mouseReleased', button: 'left', clickCount: 1, ...pt });
  await waitFor(p, "!!document.querySelector('.jc-color-dialog[open] .jp-saved-head button')");
  await evaluate(p, "document.querySelector('.jc-color-dialog .jp-saved-head').scrollIntoView({block:'center'})");
  await sleep(400);
  await save('08-colour-library');
  await guard(`${theme} colour library`, () => assertActionButtons(p, '.jc-color-dialog[open] .jp-palette', `${theme} 配色库`, ['.jc-chip'], { min: 4 }));
  await evaluate(p, "document.querySelector('.jc-color-dialog')?.dispatchEvent(new Event('cancel',{cancelable:true}))");
}

export async function runP0389Specimens() {
  mkdirSync(OUT, { recursive: true });
  const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*', ...(process.env.AJ_P0389_PUBLIC ? { publicDir: process.env.AJ_P0389_PUBLIC } : {}) });
  const fake = await startFakeHost();
  const B = await launch();
  const failures = [];
  try {
    for (const theme of ['dark', 'light']) {
      fake.reset();
      fake.st.caps = ['jcards1', 'jpalette1'];
      fake.st.prefs = { appearance: { language: 'zh', theme }, voice: { speak_replies: false, wake_enabled: false }, agent: { session_mode: 'shared' } };
      fake.st.onApp = async (c, m, send) => {
        const reply = (t, v) => send({ t, r: m.r, ...v }).then(() => true);
        if (m.t === 'jcard_list') return reply('jcard_items', { cards: CARDS, colors: {} });
        if (m.t === 'jcard_get') return reply('jcard_get', CHECKLIST);
        if (m.t === 'jpalette') return reply('jpalette', { ok: true, palettes: [PALETTE] });
        return false;
      };
      const p = await newPage(B, 390, 844, theme, { touch: true, allow: [web.url, fake.relay + '/'] });
      const save = async (name) => writeFileSync(join(OUT, `${TAG}-${name}-390-${theme}.png`), await shoot(p, ''));
      const guard = async (label, f) => { try { await f(); } catch (e) { if (!EXPECT_FAIL) throw e; failures.push(`${label}: ${e.message.split('\n')[0]}`); } };
      try {
        await navigate(p, fake.newPairing(web.url + '?lang=zh')); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
        await evaluate(p, `document.getElementById('phone-env-dismiss')?.click()`);
        await evaluate(p, `(${plant})('chat')`);
        await sleep(300);
        writeFileSync(join(OUT, `${TAG}-04-specimens-390-${theme}.png`), await shoot(p, ''));
        await evaluate(p, `document.getElementById('p0389-spec').scrollTop = 1e5`);
        await sleep(200);
        writeFileSync(join(OUT, `${TAG}-04b-specimens-390-${theme}.png`), await shoot(p, ''));
        try { await assertNonButtonControls(p, '#p0389-spec', `${theme} specimens`, { selectors: FAMILIES, actions: ['.aj-action--primary'], min: 20 }); }
        catch (e) { if (!EXPECT_FAIL) throw e; failures.push(e.message.split('\n')[0]); }
        await guard(`${theme} card actions`, () => assertActionButtons(p, '#p0390-jc-actions', `${theme} 卡片动作`, ['.jc-chip'], { min: 3 }));
        await evaluate(p, `document.getElementById('p0389-spec').remove()`);
        await evaluate(p, `(${plant})('settings')`);
        await evaluate(p, `document.getElementById('p0389-spec').remove()`);
        await sleep(300);
        writeFileSync(join(OUT, `${TAG}-05-settings-390-${theme}.png`), await shoot(p, ''));
        try { await assertNonButtonControls(p, '#p0389-spec-settings', `${theme} settings`, { selectors: FAMILIES, actions: [], min: 3 }); }
        catch (e) { if (!EXPECT_FAIL) throw e; failures.push(e.message.split('\n')[0]); }
        await evaluate(p, `document.getElementById('p0389-spec-settings')?.remove();document.getElementById('settings').hidden=true`);
        await sleep(300);
        await realActions(p, fake, theme, save, guard);
      } finally { await p.close?.(); }
    }
  } finally { await B.close(); await fake.stop(); await web.stop(); }
  if (EXPECT_FAIL) {
    assert.ok(failures.length, 'negative control: the pre-fix CSS must fail');
    console.log('NEGATIVE CONTROL OK —', failures.length, 'failing views, e.g.', failures[0]);
    for (const f of failures) console.log('  expected red:', f);
  }
  console.log(`p0389-non-button-specimens ${TAG} OK → ${OUT}`);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) await runP0389Specimens();
