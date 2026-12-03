// 0.30.88 checklist card face (ticket st_o_kcUT8op97g5fU2RcN56g items 1–3, chairman 12-02 「卡片三项都做」).
// Paired Chromium → real Host.on_jcard → a private host state with one owner checklist card. Only the relay is a fixture.
//   toggle  ② itemToggle: the row's box ticks done on the card (jcard_item), no message, no confirm card
//   select  ① selectionActions: 「选择」 → pick rows → a button under them → the host's message on the confirm card → 发送
//   more    ③ plan B: 6 card / 3 item buttons → 3 + 「更多」 on the card, row + 「更多」 per item; the sheet's buttons run as usual
// Every stage: 390×844 and 1440×900, light and dark, screenshots + a light/dark brightness check on the PNG itself.
//   P0388_SHOTS=<dir>   where the screenshots go (default reports/qa/p0388-cards)
//   P0388_STAGES=toggle,…  which stages run (default: all)
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { inflateSync } from 'node:zlib';
import { evaluate, launch, navigate, newPage, rect, shoot, sleep, tap, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const hostDir = join(ROOT, 'agentjarvis/host');
const localPython = join(hostDir, '.venv/bin/python');
const python = process.env.AJ_PYTHON || (existsSync(localPython) ? localPython : 'python3');
const OUT = process.env.P0388_SHOTS || join(ROOT, 'reports/qa/p0388-cards');
const STAGES = (process.env.P0388_STAGES || 'toggle,select,more').split(',');
const CID = 'errands';
const q = JSON.stringify;

export const MANIFEST = {
  schemaVersion: 1, id: CID, version: '1.0', name: { zh: '杂事', en: 'Errands' },
  description: { zh: '家里的零碎事情', en: 'Small things at home' }, icon: 'checklist', accent: 'windstorm',
  template: 'checklist', data: { file: 'items.json' }, plus: 'agentj-cards', itemToggle: true,
  actions: [{ id: 'add', label: { zh: '加一条', en: 'Add one' }, prompt: '/agentj-cards 给杂事加一条：', draft: true }],
  itemActions: [
    { id: 'ask', label: { zh: '问问', en: 'Ask' }, prompt: '/agentj-cards 杂事 {{item.id}} {{item.text}} 现在{{item.done}}' },
    { id: 'later', label: { zh: '改天', en: 'Later' }, prompt: '/agentj-cards 把 {{item.id}} 挪到下周' },
  ],
  selectionActions: [
    { id: 'clear', label: { zh: '删掉选中', en: 'Delete picked' }, prompt: '/agentj-cards 删掉杂事里的 {{items.ids}}' },
    { id: 'note', label: { zh: '记一笔', en: 'Note' }, prompt: '/agentj-cards 给 {{items.ids}} 记一笔：', draft: true },
  ],
};
const say = (label, prompt, more = {}) => ({ id: label.en.toLowerCase().replace(/[^a-z]+/g, '-').replace(/-$/, ''), label, prompt, ...more });
export const MORE_MANIFEST = { ...MANIFEST, itemToggle: false,
  actions: [
    say({ zh: '加一条', en: 'Add one' }, '/agentj-cards 给杂事加一条：', { draft: true }),
    say({ zh: '排个先后', en: 'Order them' }, '/agentj-cards 给杂事排个先后'),
    say({ zh: '本周回顾', en: 'Week review' }, '/agentj-cards 回顾杂事这周'),
    say({ zh: '清掉已完成', en: 'Clear done' }, '/agentj-cards 清掉杂事里已完成的'),
    say({ zh: '导出清单', en: 'Export' }, '/agentj-cards 把杂事导出成表格'),
    say({ zh: '问问进度', en: 'Progress' }, '/agentj-cards 杂事还剩几件'),
  ],
  itemActions: [
    say({ zh: '问问', en: 'Ask' }, '/agentj-cards 杂事 {{item.id}} {{item.text}}'),
    say({ zh: '改天', en: 'Later' }, '/agentj-cards 把 {{item.id}} 挪到下周'),
    say({ zh: '拆成小步', en: 'Split' }, '/agentj-cards 把 {{item.id}} 拆成小步'),
  ],
};
export const ITEMS = { items: [
  { id: 'milk', text: '买牛奶和鸡蛋', done: false },
  { id: 'bill', text: '交这个月的电费', done: true },
  { id: 'plant', text: '给阳台的花换盆', done: false },
  { id: 'mail', text: '去快递柜取包裹', done: false },
  { id: 'call', text: '给妈妈打个电话', done: true },
] };

const tmp = mkdtempSync(join(tmpdir(), 'agentj-p0388-'));
const state = join(tmp, 'state');
const env = { ...process.env, PYTHONPATH: hostDir, PYTHONDONTWRITEBYTECODE: '1', AGENTJ_STATE_DIR: state, HOME: join(tmp, 'home'),
  XDG_CONFIG_HOME: join(tmp, 'config'), XDG_DATA_HOME: join(tmp, 'data'), XDG_STATE_HOME: join(tmp, 'xstate') };
const SETUP = `
import json, pathlib, shutil, sys
from agentj import jcards
root, tmp, manifest, items = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3], sys.argv[4]
shutil.rmtree(root, ignore_errors=True); root.mkdir(mode=0o700)
folder = tmp / "card"; shutil.rmtree(folder, ignore_errors=True); (folder / "sample").mkdir(parents=True)
doc = json.loads(manifest)
(folder / "card.json").write_text(manifest, encoding="utf-8")
(folder / "sample" / doc["data"]["file"]).write_text(items, encoding="utf-8")
r = jcards.apply(root, folder)
assert r["ok"], r
print(json.dumps({"ok": True}))
`;
const READ = `
import json, pathlib, sys
from agentj import jcards
print((jcards.data_dir(pathlib.Path(sys.argv[1]), sys.argv[2]) / "items.json").read_text(encoding="utf-8"))
`;
const BACKEND = `
import asyncio, json, pathlib, sys
from types import SimpleNamespace
from agentj import serve, wire
from agentj.state import State
root, message, device, encoded = sys.argv[1:]
m = json.loads(message)
st = State(pathlib.Path(root))
pub = wire.unb64u(encoded)
if not st.is_allowed(pub):
    st.add_device(pub, "Local test remote")
out = []
async def reply(_s, response):
    out.append(response); return True
s = SimpleNamespace(cid="c", device=device, pub=pub, state="ready", name="Local test remote", fg=True, p33=True, fitness_cards=False)
host = SimpleNamespace(st=st, lang="zh", agent_cfg=None, send_app=reply, stopped=lambda: False, sessions={"c": s})
asyncio.run(serve.Host.on_jcard(host, s, m["t"], m))
assert len(out) == 1
print(json.dumps(out[0], ensure_ascii=False))
`;
const py = (src, ...args) => execFileSync(python, ['-c', src, ...args], { cwd: hostDir, encoding: 'utf8', env });
const setup = (manifest = MANIFEST, items = ITEMS) => py(SETUP, state, tmp, JSON.stringify(manifest), JSON.stringify(items, null, 2) + '\n');
const hostItems = () => JSON.parse(py(READ, state, CID)).items;
const key = Buffer.alloc(32, 88);
const peer = { devPub: key, devId: createHash('sha256').update('agentjarvis/device/v1').update(key).digest().subarray(0, 12).toString('base64url') };
const backend = (m, c = peer) => JSON.parse(py(BACKEND, state, JSON.stringify(m), c.devId || peer.devId, Buffer.from(c.devPub || peer.devPub).toString('base64url')));

// ---------------------------------------------------------------- PNG brightness (8-bit RGB / RGBA, non-interlaced)
function png(buf) {
  let o = 8, w = 0, h = 0, ct = 6; const idat = [];
  while (o < buf.length) { const n = buf.readUInt32BE(o), t = buf.toString('ascii', o + 4, o + 8); if (t === 'IHDR') { w = buf.readUInt32BE(o + 8); h = buf.readUInt32BE(o + 12); ct = buf[o + 17]; } if (t === 'IDAT') idat.push(buf.subarray(o + 8, o + 8 + n)); o += 12 + n; }
  const bpp = ct === 6 ? 4 : 3, raw = inflateSync(Buffer.concat(idat)), st = w * bpp, px = new Uint8Array(w * h * 3); let prev = new Uint8Array(st);
  for (let y = 0; y < h; y++) { const f = raw[y * (st + 1)], line = raw.subarray(y * (st + 1) + 1, (y + 1) * (st + 1)), cur = new Uint8Array(st);
    for (let i = 0; i < st; i++) { const a = i >= bpp ? cur[i - bpp] : 0, b = prev[i], c = i >= bpp ? prev[i - bpp] : 0; let v = line[i];
      if (f === 1) v += a; else if (f === 2) v += b; else if (f === 3) v += (a + b) >> 1; else if (f === 4) { const p = a + b - c, pa = Math.abs(p - a), pb = Math.abs(p - b), pc = Math.abs(p - c); v += pa <= pb && pa <= pc ? a : pb <= pc ? b : c; } cur[i] = v & 255; }
    for (let x = 0; x < w; x++) for (let k = 0; k < 3; k++) px[(y * w + x) * 3 + k] = cur[x * bpp + k]; prev = cur; }
  return { w, h, px };
}
const lin = (v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
/** → {mean, light, canvas}: mean relative luminance of the whole shot, the share of pixels lighter than 0.5, and the
 *  luminance of the page canvas (the bottom-left corner, below the card panel) */
export function brightness(buf) {
  const { w, h, px } = png(buf); let sum = 0, light = 0;
  const L = (i) => 0.2126 * lin(px[i * 3]) + 0.7152 * lin(px[i * 3 + 1]) + 0.0722 * lin(px[i * 3 + 2]);
  for (let i = 0; i < w * h; i++) { const l = L(i); sum += l; if (l > 0.5) light++; }
  return { mean: +(sum / (w * h)).toFixed(3), light: +(light / (w * h)).toFixed(3), canvas: +L((h - 4) * w + 4).toFixed(3) };
}

async function press(page, selector) {
  await waitFor(page, `!!document.querySelector(${q(selector)})?.getClientRects().length`);
  await evaluate(page, `document.querySelector(${q(selector)}).scrollIntoView({block:'center',behavior:'instant'})`);
  const hittable = `(() => { const t = document.querySelector(${q(selector)}); if (!t) return [false]; const b = t.getBoundingClientRect();
    const hit = document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2); return [!t.disabled && t.contains(hit), hit?.className]; })()`;
  try { await waitFor(page, `${hittable}[0]`); } catch (error) { throw new Error(`Cannot tap ${selector}: ${q(await evaluate(page, hittable))}`, { cause: error }); }
  const { x, y } = await rect(page, selector);
  await tap(page, x, y);
}

const shots = [];
async function snap(page, name, theme, { modal = false } = {}) {
  const buf = await shoot(page);
  const b = brightness(buf);
  const file = join(OUT, name + '.png');
  writeFileSync(file, buf);
  // 浅色截图必须真浅色: a light canvas (Lotion) and mostly light pixels around the card's own fill; dark the other way.
  // Before 0.30.88 an owner checklist page stayed on the Noir menu canvas in the light theme: {mean .138, light .056}.
  // Popups (the official confirm card, the 「更多」 sheet: Noir cards on both themes) sit on the shared popup veil, which dims
  // the page: judge the veiled canvas instead (light ≈ .22–.49, dark ≤ .08 measured).
  if (modal) assert.ok(theme === 'light' ? b.canvas >= 0.18 && b.mean >= 0.18 : b.canvas <= 0.1 && b.mean <= 0.2, `${name}: ${theme} modal shot ${q(b)}`);
  else if (theme === 'light') assert.ok(b.canvas >= 0.85 && b.mean >= 0.5 && b.light >= 0.5, `${name}: light shot is not light ${q(b)}`);
  else assert.ok(b.canvas <= 0.05 && b.mean <= 0.25 && b.light <= 0.3, `${name}: dark shot is not dark ${q(b)}`);
  shots.push({ file, ...b });
  return file;
}

const stage = {
  /** ② itemToggle */
  async toggle(page, fake, tag, theme) {
    const n = ITEMS.items.length;
    await waitFor(page, `document.querySelectorAll('.jc-body[data-card="${CID}"] .jc-item .jc-tick').length === ${n}`);
    const rows = await evaluate(page, `[...document.querySelectorAll('.jc-item')].map(li => ({ id: li.dataset.item, done: li.dataset.done,
      checked: li.querySelector('.jc-tick').getAttribute('aria-checked'), role: li.querySelector('.jc-tick').getAttribute('role'),
      w: Math.round(li.querySelector('.jc-tick').getBoundingClientRect().width), h: Math.round(li.querySelector('.jc-tick').getBoundingClientRect().height) }))`);
    assert.deepEqual(rows.map(r => [r.id, r.done, r.checked, r.role]), ITEMS.items.map(i => [i.id, i.done ? '1' : '0', String(i.done), 'checkbox']));
    assert.ok(rows.every(r => r.w >= 44 && r.h >= 44), `${tag}: tick targets ≥ 44 px ${q(rows)}`);
    // the box sits where the old row icon was: text starts at the same place for every row
    const lefts = await evaluate(page, `[...document.querySelectorAll('.jc-item .jc-text')].map(e => Math.round(e.getBoundingClientRect().left))`);
    assert.equal(new Set(lefts).size, 1, `${tag}: row text aligned ${lefts}`);
    await snap(page, `toggle-before-${tag}`, theme);
    const said = fake.st.says.length;
    await press(page, '.jc-item[data-item="milk"] .jc-tick');
    await waitFor(page, `document.querySelector('.jc-item[data-item="milk"]')?.dataset.done === '1'`);
    assert.equal(await evaluate(page, `document.querySelector('.jc-item[data-item="milk"] .jc-tick').getAttribute('aria-checked')`), 'true');
    assert.equal(hostItems().find(i => i.id === 'milk').done, true, `${tag}: the host file has milk done`);
    assert.deepEqual(hostItems().map(i => i.id), ITEMS.items.map(i => i.id), `${tag}: the other rows untouched`);
    assert.equal(fake.st.says.length, said, `${tag}: a tick sends nothing to the Agent`);
    assert.equal(await evaluate(page, `document.getElementById('confirm').hidden`), true, `${tag}: no confirm card`);
    assert.equal(await evaluate(page, `getComputedStyle(document.querySelector('.jc-item[data-item="milk"] .jc-text')).textDecorationLine.includes('line-through')`), true);
    await snap(page, `toggle-after-${tag}`, theme);
    // the row's own button still proposes its message, now with the new {{item.done}}
    await press(page, '.jc-item[data-item="milk"] .jc-row');
    await waitFor(page, `!document.getElementById('confirm').hidden`);
    assert.ok((await evaluate(page, `document.getElementById('confirm-text').textContent`)).endsWith('现在已完成'), `${tag}: row message re-rendered`);
    await press(page, '#confirm-no');
    await waitFor(page, `document.getElementById('confirm').hidden`);
    // untick, then a change made on the computer in between → the phone redraws, nothing is overwritten
    await press(page, '.jc-item[data-item="milk"] .jc-tick');
    await waitFor(page, `document.querySelector('.jc-item[data-item="milk"]')?.dataset.done === '0'`);
    assert.equal(hostItems().find(i => i.id === 'milk').done, false);
    const changed = { items: ITEMS.items.map(i => (i.id === 'mail' ? { ...i, text: '电脑上改过的一条' } : i)) };
    py(`import pathlib, sys\nfrom agentj import jcards_card_data as d\nr = d.set_data(pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3])\nassert r["ok"], r`, state, CID, JSON.stringify(changed));
    await press(page, '.jc-item[data-item="plant"] .jc-tick');
    await waitFor(page, `[...document.querySelectorAll('.jc-text')].some(e => e.textContent === '电脑上改过的一条')`);
    assert.equal(hostItems().find(i => i.id === 'plant').done, false, `${tag}: a stale tick never overwrites`);
    console.log(`PASS toggle ${tag}`);
  },

  /** ① selectionActions + {{items.ids}} */
  async select(page, fake, tag, theme) {
    const n = ITEMS.items.length;
    await waitFor(page, `document.querySelectorAll('.jc-item').length === ${n}`);
    assert.equal(await evaluate(page, `document.querySelector('.jc-sel-toggle')?.textContent`), '选择');
    assert.equal(await evaluate(page, `!!document.querySelector('.jc-selbar')`), false, `${tag}: no bar before 选择`);
    await press(page, '.jc-sel-toggle');
    await waitFor(page, `!!document.querySelector('.jc-selbar') && document.querySelector('.jc-body').dataset.selecting === '1'`);
    const mode = await evaluate(page, `({ boxes: [...document.querySelectorAll('.jc-item .jc-row')].map(b => b.getAttribute('role') + ':' + b.getAttribute('aria-checked')),
      ticks: document.querySelectorAll('.jc-item .jc-tick').length, chips: document.querySelectorAll('.jc-item .jc-chip').length,
      acts: [...document.querySelectorAll('.jc-selbar .jc-sel-act')].map(b => b.textContent + ':' + b.disabled),
      count: document.querySelector('.jc-sel-count').textContent, toggle: document.querySelector('.jc-seltools').hidden,
      cardButtons: getComputedStyle(document.querySelector('.jc-body > .jc-actions')).display })`);
    assert.deepEqual(mode, { boxes: Array(n).fill('checkbox:false'), ticks: 0, chips: 0, acts: ['删掉选中:true', '记一笔:true'], count: '已选 0 条', toggle: true, cardButtons: 'none' }, tag);
    await press(page, '.jc-item[data-item="milk"] .jc-row');
    await press(page, '.jc-item[data-item="mail"] .jc-row');
    await waitFor(page, `document.querySelector('.jc-sel-count').textContent === '已选 2 条'`);
    assert.deepEqual(await evaluate(page, `[...document.querySelectorAll('.jc-item[data-picked="1"]')].map(li => li.dataset.item)`), ['milk', 'mail']);
    assert.equal(await evaluate(page, `[...document.querySelectorAll('.jc-sel-act')].every(b => !b.disabled)`), true);
    // buttons in the bar are solid Lotion / Noir only (chairman 12-02: 弹出按钮只许 Lotion/Noir 实底)
    const solids = await evaluate(page, `[...document.querySelectorAll('.jc-selbar button')].map(b => { const s = getComputedStyle(b); return s.backgroundColor + '|' + s.color; })`);
    const LOTION = 'rgb(250, 249, 245)', NOIR = 'rgb(44, 43, 38)';
    assert.ok(solids.every(x => [LOTION + '|' + NOIR, NOIR + '|' + LOTION].includes(x)), `${tag}: bar buttons ${solids}`);
    // REVIEW-0388-round2-ui: 「取消」 too is a visible solid — every bar button's fill differs from the bar it sits on
    const barBg = await evaluate(page, `getComputedStyle(document.querySelector('.jc-selbar')).backgroundColor`);
    assert.ok(solids.every(x => x.split('|')[0] !== barBg), `${tag}: a bar button blends into the bar ${barBg} ${solids}`);
    await snap(page, `select-picked-${tag}`, theme);
    const said = fake.st.says.length;
    await press(page, '.jc-sel-act[data-act="clear"]');
    await waitFor(page, `!document.getElementById('confirm').hidden`);
    const want = '/agentj-cards 删掉杂事里的 milk,mail';
    assert.equal(await evaluate(page, `document.getElementById('confirm-text').textContent`), want, `${tag}: the host's message, shown whole`);
    await snap(page, `select-confirm-${tag}`, theme, { modal: true });
    await press(page, '#confirm-no');
    await waitFor(page, `document.getElementById('confirm').hidden`);
    assert.equal(fake.st.says.length, said, `${tag}: 取消 sends nothing`);
    assert.equal(await evaluate(page, `document.querySelector('.jc-sel-count')?.textContent`), '已选 2 条', `${tag}: 取消 keeps the picks`);
    await press(page, '.jc-sel-act[data-act="clear"]');
    await waitFor(page, `!document.getElementById('confirm').hidden`);
    await press(page, '#confirm-yes');
    await waitFor(page, `!document.querySelector('.jc-selbar')`);
    await sleep(200);
    assert.ok(fake.st.says.slice(said).some(m => JSON.stringify(m).includes(want)), `${tag}: 发送 sends exactly the message ${q(fake.st.says.slice(said))}`);
    assert.equal(await evaluate(page, `document.querySelector('.jc-body').dataset.selecting`), '0', `${tag}: sent → selection ends`);
    // the draft button puts the message in the box; Esc leaves selection mode without sending
    await evaluate(page, "import('./js/five-pages.js').then(m => m.openJlink('card/" + CID + "'))");
    await press(page, '.jc-sel-toggle');
    await press(page, '.jc-item[data-item="bill"] .jc-row');
    await press(page, '.jc-sel-act[data-act="note"]');
    await waitFor(page, `document.getElementById('input').value.includes('给 bill 记一笔')`);
    await evaluate(page, `(()=>{const i=document.getElementById('input');i.value='';i.dispatchEvent(new Event('input'));})()`);
    await evaluate(page, "import('./js/five-pages.js').then(m => m.openJlink('card/" + CID + "'))");
    await waitFor(page, `!!document.querySelector('.jc-sel-toggle')`);
    await press(page, '.jc-sel-toggle');
    await waitFor(page, `!!document.querySelector('.jc-selbar')`);
    await page.send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
    await page.send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
    await waitFor(page, `!document.querySelector('.jc-selbar') && !document.querySelector('.jc-seltools').hidden`);
    assert.equal(await evaluate(page, `document.body.dataset.fivePage`), 'card', `${tag}: Esc only leaves selection, not the card`);
    assert.equal(fake.st.says.length, said + 1, `${tag}: one message in all`);
    console.log(`PASS select ${tag}`);
  },

  /** ③ 「更多」 (plan B: the visible limits stay 4 / 2) */
  async more(page, fake, tag, theme) {
    const n = ITEMS.items.length;
    await waitFor(page, `document.querySelectorAll('.jc-item').length === ${n}`);
    const shown = await evaluate(page, `({ card: [...document.querySelectorAll('.jc-body > .jc-actions .jc-action')].map(b => b.textContent + (b.dataset.more ? '*' : '')),
      rows: [...document.querySelectorAll('.jc-item')].map(li => [...li.querySelectorAll('.jc-chip')].map(b => b.textContent + (b.classList.contains('jc-more') ? '*' : '')).join()),
      wide: (() => { const r = document.querySelector('.jc-body > .jc-actions'); return r.scrollWidth <= r.clientWidth; })(),
      ticks: document.querySelectorAll('.jc-tick').length })`);
    assert.deepEqual(shown, { card: ['加一条', '排个先后', '本周回顾', '更多*'], rows: Array(n).fill('更多*'), wide: true, ticks: 0 }, tag);
    await snap(page, `more-card-${tag}`, theme);
    const said = fake.st.says.length;
    // the card's 「更多」: the three left over, solid Lotion on the Noir sheet; a tap closes the sheet and asks as usual
    await press(page, '.jc-body > .jc-actions .jc-action[data-more]');
    await waitFor(page, `!!document.querySelector('.jc-more-dialog[open]')`);
    const sheet = await evaluate(page, `[...document.querySelectorAll('.jc-more-dialog .jc-more-act')].map(b => { const s = getComputedStyle(b); return [b.textContent, s.backgroundColor, s.color, Math.round(b.getBoundingClientRect().height)]; })`);
    const LOTION = 'rgb(250, 249, 245)', NOIR = 'rgb(44, 43, 38)';
    assert.deepEqual(sheet.map(x => x[0]), ['清掉已完成', '导出清单', '问问进度']);
    assert.ok(sheet.every(x => x[1] === LOTION && x[2] === NOIR && x[3] >= 44), `${tag}: sheet buttons solid Lotion ${q(sheet)}`);
    assert.equal(await evaluate(page, `getComputedStyle(document.querySelector('.jc-more-dialog')).backgroundColor`), NOIR);
    assert.equal(await evaluate(page, `document.querySelector('.jc-more-dialog').classList.contains('aj-shared-popup')`), true, `${tag}: the shared popup system owns the sheet`);
    await snap(page, `more-card-sheet-${tag}`, theme, { modal: true });
    await press(page, '.jc-more-dialog .jc-more-act[data-act="export"]');
    await waitFor(page, `!document.querySelector('.jc-more-dialog') && !document.getElementById('confirm').hidden`);
    assert.equal(await evaluate(page, `document.getElementById('confirm-text').textContent`), '/agentj-cards 把杂事导出成表格');
    await press(page, '#confirm-no');
    await waitFor(page, `document.getElementById('confirm').hidden`);
    // one row's 「更多」: the row's text under the title, its two left-over buttons; Esc closes only the sheet
    await press(page, '.jc-item[data-item="plant"] .jc-more');
    await waitFor(page, `!!document.querySelector('.jc-more-dialog[open]')`);
    assert.equal(await evaluate(page, `document.querySelector('.jc-more-what').textContent`), '给阳台的花换盆');
    assert.deepEqual(await evaluate(page, `[...document.querySelectorAll('.jc-more-dialog .jc-more-act')].map(b => b.textContent)`), ['改天', '拆成小步']);
    await snap(page, `more-item-sheet-${tag}`, theme, { modal: true });
    await page.send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
    await page.send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
    await waitFor(page, `!document.querySelector('.jc-more-dialog')`);
    assert.equal(await evaluate(page, `document.body.dataset.fivePage`), 'card', `${tag}: Esc closes only the sheet`);
    await press(page, '.jc-item[data-item="plant"] .jc-more');
    await press(page, '.jc-more-dialog .jc-more-act[data-act="split"]');
    await waitFor(page, `!document.getElementById('confirm').hidden`);
    assert.equal(await evaluate(page, `document.getElementById('confirm-text').textContent`), '/agentj-cards 把 plant 拆成小步');
    await press(page, '#confirm-yes');
    await waitFor(page, `document.getElementById('confirm').hidden`);
    await sleep(300);
    assert.equal(fake.st.says.length, said + 1, `${tag}: one message, after 发送 only`);
    assert.ok(JSON.stringify(fake.st.says.at(-1)).includes('/agentj-cards 把 plant 拆成小步'));
    console.log(`PASS more ${tag}`);
  },
};
const MANIFESTS = { more: MORE_MANIFEST };

let web, fake, browser;
try {
  mkdirSync(OUT, { recursive: true });
  web = await startWebServer();
  fake = await startFakeHost();
  browser = await launch();
  fake.st.caps = ['jcards1'];
  const replies = new Set(['jcard_list', 'jcard_get', 'jcard_set', 'jcard_item', 'jcard_select', 'jcard_perm']);
  fake.st.onApp = async (connection, message, send) => {
    if (!replies.has(message.t)) return false;
    await send(backend(message, connection));
    return true;
  };
  for (const name of STAGES) {
    assert.ok(stage[name], 'unknown stage ' + name);
    for (const [w, h] of [[390, 844], [1440, 900]]) for (const theme of ['light', 'dark']) {
      const tag = `${w}-${theme}`;
      setup(MANIFESTS[name] || MANIFEST);
      fake.st.prefs = { appearance: { language: 'zh', theme }, voice: { speak_replies: false, wake_enabled: false }, agent: { session_mode: 'shared' } };
      const page = await newPage(browser, w, h, theme, { allow: [web.url, fake.relay + '/'], touch: true });
      try {
        await navigate(page, fake.newPairing(web.url + '?lang=zh'));
        await waitState(page, 'awaiting-approval');
        await fake.approve();
        await waitState(page, 'ready');
        await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
        await evaluate(page, "document.getElementById('phone-env-dismiss')?.click();if(!document.getElementById('a2hs').hidden)document.getElementById('a2hs-ok').click()");
        await waitFor(page, `document.documentElement.dataset.theme === ${q(theme)}`);
        await evaluate(page, "import('./js/jcards.js').then(m => m.refresh())");
        await waitFor(page, `import('./js/jcards.js').then(m => m.deck().some(c => c.id === ${q(CID)}))`);
        await evaluate(page, `import('./js/five-pages.js').then(m => m.openJlink(${q('card/' + CID)}))`);
        await waitFor(page, `!!document.querySelector('.jc-body[data-card="${CID}"] .jc-item')`);
        await sleep(200);
        try { await stage[name](page, fake, tag, theme); } catch (error) {
          writeFileSync(join(OUT, `FAIL-${name}-${tag}.png`), await shoot(page).catch(() => Buffer.alloc(0)));
          throw error;
        }
        assert.deepEqual(page.problems, [], `${tag}: page problems`);
      } finally {
        await page.dispose();
      }
    }
  }
  writeFileSync(join(OUT, 'shots.json'), JSON.stringify(shots, null, 1) + '\n');
  console.log(`p0388-checklist: PASS ${STAGES.join(',')} · ${shots.length} shots → ${OUT}`);
} finally {
  if (browser) await browser.close();
  if (fake) await fake.stop();
  if (web) await web.stop();
  rmSync(tmp, { recursive: true, force: true });
}
