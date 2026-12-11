// R-0091 web half: 「暂停 Agent / 恢复」 in Settings → 安全 under 紧急停止, the signed `hold` write (CONTRACT-0316-pause §2) and
// the paused state shown in the existing 全部停下 banner slot (#estop-banner, §3) — no new element on the main page, the
// composer untouched. Pure half; the page itself (390 × 844, light / dark, zh / en) is web/test/p0316-hold.mjs.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { runInNewContext } from 'node:vm';
import DICT from '../public/i18n.js';
import { controlObject, controlMessage, CONTROL_ACTIONS } from '../public/proto/wire.js';

const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');
const controls = read('../public/js/controls.js');
const html = read('../public/index.html');
const app = read('../public/app.js');
const zh = JSON.parse(read('../i18n/web.zh.json')), en = JSON.parse(read('../i18n/web.en.json'));
const src = JSON.parse(read('../i18n/web.zh.src.json')), override = JSON.parse(read('../i18n/web.zh.override.json'));
const KEYS = ['menu', 'resume', 'pill', 'queued', 'confirmTitle', 'confirmText', 'fail'];

function node(id, extra = {}) {
  return { id, hidden: false, textContent: '', dataset: {}, ...extra };
}
/** The stop-everything + pause section of controls.js in a sandbox with a fake DOM, session and confirm sheet. */
function fixture({ lang = 'zh', confirm = true, res = { ok: true } } = {}) {
  const br = node('br'), note = node('note', { dataset: { i18n: 'estop.bannerNote' }, previousElementSibling: br });
  const strong = node('strong', { dataset: { i18n: 'estop.banner' } });
  const banner = node('estop-banner', { hidden: true, querySelector: (s) => (s === 'strong' ? strong : s === '[data-i18n="estop.bannerNote"]' ? note : null) });
  const nodes = new Map([banner, node('estop-by'), node('resume'), node('set-hold-row', { hidden: true }),
    node('set-hold-label', { dataset: { i18n: 'hold.menu' } }), node('set-hold-note', { hidden: true })].map((n) => [n.id, n]));
  const sent = [], toasts = [], sheets = [], calls = [];
  const t = (k, v = {}) => { assert.ok(k in DICT[lang], 'missing ' + lang + ' key ' + k); return DICT[lang][k].replace(/\{(\w+)\}/g, (_, n) => v[n] ?? ''); };
  const box = {
    el: (id) => nodes.get(id), t, toast: (s) => toasts.push(s),
    confirmSheet: async (...a) => { sheets.push(a); return confirm; },
    signed: async (action, target, extra) => ({ ...extra, action, target, n: 'a'.repeat(32), ts: 1, sig: 'x' }),
    signedWrite: async (action, target, extra) => { sent.push({ action, target, extra }); return res; },
    signedWriteFa: async (action) => { calls.push('fa:' + action); return { ok: true }; },
    command: async (o) => { sent.push({ action: o.t, extra: o }); return { ok: true }; },
    why: (c) => 'WHY:' + c, failNotice() {}, estop: { on: false, by: '' },
    H: { estopChanged: () => calls.push('estopChanged'), faceId: null },
  };
  const a = controls.indexOf('// ---- stop everything'), b = controls.indexOf('// ---- batch approval grants');
  assert.ok(a > 0 && b > a, 'controls.js keeps its stop-everything section');
  runInNewContext(controls.slice(a, b).replace(/^export /gm, '') +
    '\nthis.api={setEstop,renderEstop,onEstop,onResume,setHold,resetHold,onHold,onBannerResume,hold}', box);
  const settle = () => new Promise((r) => setImmediate(r));
  return { api: box.api, box, nodes, n: (id) => nodes.get(id), strong, note, br, sent, toasts, sheets, calls, settle };
}

test('wire: `hold` is a control action; its object text is "on" / "off" (CONTRACT §2)', async () => {
  assert.ok(CONTROL_ACTIONS.includes('hold'));
  assert.equal(controlObject('hold', { on: true }), 'on');
  assert.equal(controlObject('hold', { on: false }), 'off');
  assert.equal(controlObject('hold', {}), 'off', 'only on === true pauses');
  const m = new TextDecoder().decode(await controlMessage('CH', 'DEV', 'hold', 'a'.repeat(32), 1790000000123, { on: true }));
  assert.match(m, /^agentjarvis-control-v1\nCH\nDEV\nhold\na{32}\n1790000000123\n[0-9a-f]{64}$/);
});

test('dictionaries: the seven hold.* keys in both languages, zh src = override = generated, one language each', () => {
  const Z = (k) => zh['hold.' + k], E = (k) => en['hold.' + k];
  for (const k of KEYS) {
    assert.ok(Z(k) && E(k), 'hold.' + k);
    assert.equal(src['hold.' + k], Z(k), 'zh src ' + k);
    assert.equal(override['hold.' + k], Z(k), 'zh override ' + k);
    assert.equal(DICT.zh['hold.' + k], Z(k)); assert.equal(DICT.en['hold.' + k], E(k));
    assert.ok(!/[一-鿿]/.test(E(k)), 'en ' + k + ' has no Chinese');
  }
  assert.equal(Z('menu'), '暂停 Agent'); assert.equal(E('menu'), 'Pause Agent');
  assert.equal(Z('resume'), '恢复'); assert.equal(E('resume'), 'Resume');
  assert.equal(Z('pill'), '已暂停'); assert.equal(E('pill'), 'Paused');
  assert.match(Z('queued'), /\{n\}/); assert.match(E('queued'), /\{n\}/); assert.match(Z('fail'), /\{why\}/); assert.match(E('fail'), /\{why\}/);
});

test('markup: one Settings → 安全 row right under 紧急停止, hidden until the host speaks; nothing new on the main page', () => {
  const safety = html.slice(html.indexOf('id="set-s-safety"'), html.indexOf('</section>', html.indexOf('id="set-s-safety"')));
  const estopAt = safety.indexOf('id="set-estop"'), rowAt = safety.indexOf('id="set-hold-row"');
  assert.ok(estopAt > 0 && rowAt > estopAt, 'the pause row sits in Safety after the stop button');
  const row = safety.slice(safety.lastIndexOf('<div', rowAt), safety.indexOf('</div>', rowAt));
  assert.match(row, /class="setrow"/); assert.match(row, / hidden[ >]/);
  assert.doesNotMatch(row, /data-paired/, 'its own capability gate (hold_state seen), not the paired switch');
  assert.match(row, /<button type="button" id="set-hold" class="aj-action" data-aj-owner="aj-action" data-aj-action-context="dialog">/, 'the stop button\'s spec, unchanged');
  assert.match(row, /id="set-hold-label" data-i18n="hold.menu"/);
  assert.equal((html.match(/id="(set-hold|set-hold-row|set-hold-label|set-hold-note)"/g) || []).length, 4);
  const settingsAt = html.indexOf('id="settings"');
  assert.ok(html.indexOf('id="set-hold-row"') > settingsAt, 'inside Settings');
  assert.match(app, /case 'hold_state': controls\.setHold\(m\); return;/);
  assert.match(app, /\$\('resume'\)\.addEventListener\('click', controls\.onBannerResume\)/, 'the banner\'s one button resumes what is on');
  assert.match(app, /\$\('set-hold'\)\.addEventListener\('click', controls\.onHold\)/);
});

test('before any hold_state (older host) the row stays hidden; the first one shows 「暂停 Agent」 and no banner', () => {
  const f = fixture();
  f.api.renderEstop();
  assert.equal(f.n('set-hold-row').hidden, true);
  f.api.setHold({ t: 'hold_state', on: false, at: 1, by: '', queued: 0 });
  assert.equal(f.n('set-hold-row').hidden, false);
  assert.equal(f.n('set-hold-label').textContent, '暂停 Agent'); assert.equal(f.n('set-hold-label').dataset.i18n, 'hold.menu');
  assert.equal(f.n('set-hold-note').hidden, true);
  assert.equal(f.n('estop-banner').hidden, true);
  f.api.resetHold();
  assert.equal(f.n('set-hold-row').hidden, true, 'another computer: hidden until it speaks');
});

test('paused: the 全部停下 banner slot says 已暂停 (+ 排队 N 件), its button says 恢复; the row reads 恢复', () => {
  for (const lang of ['zh', 'en']) {
    const f = fixture({ lang });
    f.api.setHold({ t: 'hold_state', on: true, at: 1, by: 'iPhone', queued: 3 });
    assert.equal(f.n('estop-banner').hidden, false);
    assert.equal(f.strong.textContent, DICT[lang]['hold.pill']);
    assert.equal(f.n('estop-by').textContent, DICT[lang]['estop.by'].replace('{by}', 'iPhone'));
    assert.equal(f.note.textContent, DICT[lang]['hold.queued'].replace('{n}', '3'));
    assert.equal(f.note.hidden, false); assert.equal(f.br.hidden, false);
    assert.equal(f.n('resume').textContent, DICT[lang]['hold.resume']);
    assert.equal(f.n('set-hold-label').textContent, DICT[lang]['hold.resume']); assert.equal(f.n('set-hold-label').dataset.i18n, 'hold.resume');
    assert.equal(f.n('set-hold-note').hidden, false);
    assert.ok(f.n('set-hold-note').textContent.startsWith(DICT[lang]['hold.pill']));
    assert.ok(f.n('set-hold-note').textContent.endsWith(DICT[lang]['hold.queued'].replace('{n}', '3')));
    f.api.setHold({ t: 'hold_state', on: true, at: 1, by: 'iPhone', queued: 0 });
    assert.equal(f.note.hidden, true, 'nothing queued: no queue line'); assert.equal(f.br.hidden, true);
    assert.equal(f.n('set-hold-note').textContent, DICT[lang]['hold.pill'] + DICT[lang]['estop.by'].replace('{by}', 'iPhone'));
    for (const bad of [-1, 1.5, '4', null]) { f.api.setHold({ t: 'hold_state', on: true, queued: bad }); assert.equal(f.note.hidden, true, String(bad)); }
    f.api.setHold({ t: 'hold_state', on: false, at: 2, by: 'iPhone', queued: 0 });
    assert.equal(f.n('estop-banner').hidden, true);
    assert.equal(f.n('set-hold-label').textContent, DICT[lang]['hold.menu']);
    assert.equal(f.n('set-hold-note').hidden, true);
  }
});

test('stop everything wins the banner; lifting it shows the pause again (CONTRACT §1 independence)', () => {
  const f = fixture();
  f.api.setHold({ t: 'hold_state', on: true, by: 'iPhone', queued: 2 });
  f.box.estop.on = true; f.box.estop.by = 'terminal';
  f.api.renderEstop();
  assert.equal(f.n('estop-banner').hidden, false);
  assert.equal(f.strong.textContent, DICT.zh['estop.banner']);
  assert.equal(f.note.textContent, DICT.zh['estop.bannerNote']); assert.equal(f.note.hidden, false); assert.equal(f.br.hidden, false);
  assert.equal(f.n('estop-by').textContent, DICT.zh['estop.by'].replace('{by}', 'terminal'));
  assert.equal(f.n('resume').textContent, DICT.zh['estop.resume']);
  f.box.estop.on = false; f.box.estop.by = '';
  f.api.renderEstop();
  assert.equal(f.strong.textContent, DICT.zh['hold.pill']);
  f.api.setHold({ t: 'hold_state', on: false });
  assert.equal(f.n('estop-banner').hidden, true);
});

test('pause: the existing confirm sheet first; 取消 sends nothing, 确认 sends one signed hold {on:true}', async () => {
  const no = fixture({ confirm: false });
  no.api.setHold({ t: 'hold_state', on: false });
  await no.api.onHold();
  assert.equal(no.sheets.length, 1); assert.deepEqual(no.sent, []);
  const f = fixture();
  f.api.setHold({ t: 'hold_state', on: false });
  await f.api.onHold();
  assert.deepEqual(f.sheets[0].slice(0, 3), [DICT.zh['hold.confirmTitle'], DICT.zh['hold.confirmText'], DICT.zh['hold.menu']]);
  assert.equal(f.sheets[0].length, 3, 'the plain (non-danger) confirm, like 全部停下');
  assert.equal(f.sent.length, 1);
  assert.equal(f.sent[0].action, 'hold');
  assert.equal(JSON.stringify(f.sent[0].target), '{"on":true}');
  assert.equal(JSON.stringify(f.sent[0].extra), '{"t":"hold","on":true}');
  assert.deepEqual(f.toasts, [], 'ok: the host\'s hold_state + chat notice say it, no toast');
});

test('resume: one tap, no sheet, signed hold {on:false}; from the banner too; the banner still resumes stop-everything first', async () => {
  const f = fixture();
  f.api.setHold({ t: 'hold_state', on: true, queued: 1 });
  await f.api.onHold();
  assert.equal(f.sheets.length, 0);
  assert.equal(JSON.stringify(f.sent.map((s) => [s.action, s.target, s.extra])), '[["hold",{"on":false},{"t":"hold","on":false}]]');
  await f.api.onBannerResume();
  assert.equal(f.sent.length, 2); assert.equal(f.sent[1].target.on, false);
  f.box.estop.on = true;
  await f.api.onBannerResume();
  await f.settle();
  assert.equal(f.sent.length, 2, 'estop on: the banner button is the estop resume');
  assert.equal(f.sheets.length, 1); assert.equal(f.sheets[0][0], DICT.zh['estop.resumeTitle']);
  assert.deepEqual(f.calls, ['fa:resume']);
});

test('a refusal says why in a toast (existing why codes); nothing changes locally until the host says so', async () => {
  for (const lang of ['zh', 'en']) {
    const f = fixture({ lang, res: { ok: false, why: 'stale' } });
    f.api.setHold({ t: 'hold_state', on: false });
    await f.api.onHold();
    assert.deepEqual(f.toasts, [DICT[lang]['hold.fail'].replace('{why}', 'WHY:stale')]);
    assert.equal(f.api.hold.on, false);
    assert.equal(f.n('set-hold-label').textContent, DICT[lang]['hold.menu']);
  }
});
