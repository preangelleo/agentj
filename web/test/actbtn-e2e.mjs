// Settings buttons inside a reply, on the real page: fake host + own headless Chromium, loopback only (vr-button-local-1222).
//   parity  every button sends exactly what the Settings control sends, with no sheet; Settings keeps its own sheet
//   states  triple tap, real progress, sweep, fingerprint + cancel, offline / unknown / failed, reload, 24 h
//   cards   step states in the page's language; a sent chooser's options are disabled
//   trust   friends, automations, official assist, quotes, code, half replies, the reader, page scripts: words only
// ACTBTN_SHOTS=<dir> → also the screenshots (phone / desktop × light / dark × zh / en).
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { randomBytes, generateKeyPairSync } from 'node:crypto';
import { join } from 'node:path';
import test from 'node:test';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, evaluate, navigate, waitFor, waitState, shoot, sleep } from './browser.mjs';
import { BUTTON_REGISTRY as REG } from '../public/js/button-registry.gen.js';

const b64u = (b) => Buffer.from(b).toString('base64url'), J = JSON.stringify, DAY = 86400000;
const cred = randomBytes(16), PRIV = generateKeyPairSync('ec', { namedCurve: 'P-256' }).privateKey.export({ type: 'pkcs8', format: 'der' }).toString('base64');
const ACTS = ['rescue_do', 'reset', 'cmd_run', 'hold', 'resume', 'slash', 'pref_set'];
const TARGET = { rescue_do: (m) => ({ action: m.action }), reset: () => ({ what: 'connection' }), cmd_run: (m) => ({ cmd: m.cmd }), hold: (m) => ({ on: m.on }), resume: () => ({}) };
const bare = ({ r, n, ts, sig, ...m }) => m;
const fence = (v) => '```agentj\n' + J(v) + '\n```';

/** One page paired with its own fake host. `H.on(m, send)` answers an action; returning nothing = accepted at once. */
async function world(B, web, { lang = 'zh', theme = 'light', w = 390, h = 844, passkey = false, still = false } = {}) {
  const fake = await startFakeHost(), PAGE = web.url.replace('127.0.0.1', 'localhost'), H = { got: [], on: null };
  fake.st.runCmds = ['doctor', 'reconnect']; fake.st.prefs = { appearance: { language: lang, theme }, voice: { speak_replies: false }, updates: { mode: 'ask', auto_install: false } };
  fake.st.onApp = async (c, m, send) => {
    if (m.t === 'say') { H.says = (H.says || []).concat(m.text); return H.sayOnly ? send({ t: 'say_res', sid: m.sid, ok: true, state: 'delivered' }).then(() => true) : false; }
    if (!ACTS.includes(m.t)) return false;
    if (TARGET[m.t]) assert.ok(await fake.verifyControl(c, m.t, m, TARGET[m.t](m)), m.t + ' is signed by this phone');
    H.got.push(m);
    if (H.on) { const r = await H.on(m, send); if (r !== undefined) return r; }
    if (m.t === 'pref_set') return false;
    if (m.t === 'slash') return true;
    await send(m.t === 'rescue_do' || m.t === 'reset' ? { t: 'reset_done', r: m.r, flow: m.t === 'reset' ? 'reset' : m.action, ok: true, step: 4, text: 'ok' }
      : { t: 'ctl_res', r: m.r, action: m.t, ok: true, ...(m.cmd ? { cmd: m.cmd, code: 0, out: '', ms: 1 } : {}) });
    return true;
  };
  const p = await newPage(B, w, h, theme, { touch: w < 500, allow: [PAGE, web.url, fake.relay + '/'] });
  if (still) await p.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: theme }, { name: 'prefers-reduced-motion', value: 'reduce' }] });
  const W = { p, fake, H, lang, theme };
  W.ev = (x) => evaluate(p, x);
  W.until = (x, ms) => waitFor(p, x, ms);
  W.tidy = () => W.ev(`(()=>{for(const id of ['a2hs-ok','phone-env-dismiss']){const e=document.getElementById(id);if(e&&e.getBoundingClientRect().height)e.click();}return true})()`);
  W.turn = async (text, src = {}, end = 'done', extra) => {
    const t = await fake.addTurn({ k: 'phone', dev: 'x', text: '请看', ...src }, text, end, null, extra);
    await W.until(`document.querySelector('#words').textContent.includes(${J(text.split('\n')[0].slice(0, 12))})`); await sleep(150);
    return t;
  };
  W.btn = (id, n = 0) => `document.querySelectorAll('#words .setting-action[data-act="${id}"]')[${n}]`;
  W.state = (id, n) => W.ev(`${W.btn(id, n)}?.dataset.actionState??null`);
  W.is = (id, s, ms, n) => W.until(`${W.btn(id, n)}?.dataset.actionState===${J(s)}`, ms);
  W.text = (id, n) => W.ev(`${W.btn(id, n)}.innerText.trim()`);
  W.tap = async (id, times = 1, n = 0) => {
    const r = await W.ev(`(()=>{const e=${W.btn(id, n)};e.scrollIntoView({block:'nearest'});const r=e.getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]})()`);
    for (let i = 0; i < times; i++) for (const type of ['mousePressed', 'mouseReleased']) await p.send('Input.dispatchMouseEvent', { type, x: r[0], y: r[1], button: 'left', clickCount: 1 });
  };
  W.popup = () => W.ev(`!document.getElementById('confirm').hidden`);
  W.fresh = async () => { H.got.length = 0; H.on = null; };
  W.clickId = (id) => W.ev(`(()=>{const e=document.getElementById(${J(id)});if(!e)return false;e.click();return true})()`);
  W.pair = async () => {
    await navigate(p, fake.newPairing(PAGE + '?lang=' + lang)); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
    if (passkey) {
      await p.send('WebAuthn.enable', { enableUI: false });
      W.auth = (await p.send('WebAuthn.addVirtualAuthenticator', { options: { protocol: 'ctap2', transport: 'internal', hasResidentKey: true, hasUserVerification: true, isUserVerified: true, automaticPresenceSimulation: false } })).authenticatorId;
      await p.send('WebAuthn.addCredential', { authenticatorId: W.auth, credential: { credentialId: cred.toString('base64'), isResidentCredential: true, rpId: 'localhost', privateKey: PRIV, userHandle: randomBytes(8).toString('base64'), signCount: 1 } });
    }
    await W.tidy(); await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' }); await fake.send({ t: 'estop_state', on: false }); await fake.send({ t: 'hold_state', on: false }); await sleep(200);
  };
  W.finger = (on) => p.send('WebAuthn.setAutomaticPresenceSimulation', { authenticatorId: W.auth, enabled: on });
  W.end = async () => { assert.deepEqual(p.problems.filter((x) => !/WebSocket|ERR_/.test(x)), []); assert.deepEqual(p.offsite, []); await p.dispose(); await fake.stop(); };
  W.kill = async () => { await p.dispose().catch(() => {}); await fake.stop().catch(() => {}); };
  await W.pair();
  return W;
}
const link = (loc, words = '点这里') => `[${words}](settings:do/${loc})`;
const askFinger = (m, send) => m.fa ? undefined : send({ t: 'ctl_res', r: m.r, action: m.t, ok: false, why: 'passkey_required', ...(m.cmd ? { cmd: m.cmd } : {}), fa: b64u(cred), fa_s: 'local', fa_ch: b64u(randomBytes(32)) }).then(() => true);

// id → [button locator, how Settings does it, does Settings ask first]
const SETTINGS = [
  ['repair', 'repair', (W) => W.clickId('rs-repair-go'), true],
  ['reset-link', 'reset-link', (W) => W.clickId('rs-reset-go'), false],
  ['fix-link', 'fix-link', (W) => W.clickId('rs-cmd-reconnect'), false],
  ['resume', 'resume', async (W) => { await W.fake.send({ t: 'estop_state', on: true }); await sleep(120); return W.clickId('resume'); }, true, (W) => W.fake.send({ t: 'estop_state', on: true })],
  ['hold', 'hold=on', (W) => W.clickId('set-hold'), true],
  ['hold', 'hold=off', async (W) => { await W.fake.send({ t: 'hold_state', on: true }); await sleep(120); return W.clickId('set-hold'); }, false, (W) => W.fake.send({ t: 'hold_state', on: true })],
  ['theme', 'theme=dark', (W) => W.ev(`(document.querySelector('[data-set-theme="dark"]').click(),true)`), false],
  ['theme', 'theme=light', (W) => W.ev(`(document.querySelector('[data-set-theme="light"]').click(),true)`), false],
  ['theme', 'theme=system', (W) => W.ev(`(document.querySelector('[data-set-theme="system"]').click(),true)`), false],
];

async function parity(B, web) {
  const W = await world(B, web, { passkey: true });
  try {
    for (const [id, loc, viaSettings, asks, ready] of SETTINGS) {
      await W.fresh();
      await W.clickId('set-open') || await W.ev(`(document.querySelector('[data-open-settings]')?.click(),true)`);
      assert.ok(await viaSettings(W), loc + ': the Settings control exists');
      if (asks) { await W.until(`!document.getElementById('confirm').hidden`).catch((e) => { throw new Error(loc + ': ' + e.message); }); assert.equal(W.H.got.length, 0, loc + ': Settings still asks first'); await W.clickId('confirm-yes'); }
      for (let i = 0; i < 60 && !W.H.got.length; i++) await sleep(50);
      await sleep(250);
      const want = W.H.got.map(bare); assert.equal(want.length, 1, loc + ': Settings sends one request');
      assert.equal(await W.popup(), false);
      await W.fresh(); await W.fake.send({ t: 'estop_state', on: false }); await W.fake.send({ t: 'hold_state', on: false });
      if (ready) await ready(W);
      await W.turn(`对照 ${loc}\n\n${link(loc)}`);
      const box = `(()=>{const r=${W.btn(id)}.getBoundingClientRect();return [r.width,r.height,document.querySelector('#words').scrollHeight,document.querySelector('#words').querySelectorAll('*').length-${W.btn(id)}.querySelectorAll('*').length]})()`;
      const before = await W.ev(box); assert.ok(before[1] >= 44, 'finger-size target');
      await W.tap(id, 3); await W.is(id, 'success');
      assert.deepEqual(W.H.got.map(bare), want, loc + ': same request as Settings, once');
      assert.equal(await W.popup(), false, loc + ': no sheet');
      assert.deepEqual(await W.ev(box), before, loc + ': same size, nothing added around it');
    }
    // the two switches of Settings write several keys; the button writes the same keys in the same order
    for (const [id, loc, keys] of [['speak', 'speak=on', [['voice.speak_replies', true]]], ['speak', 'speak=off', [['voice.speak_replies', false]]],
      ['updates', 'updates=auto', [['updates.auto_install', true], ['updates.mode', 'auto']]], ['updates', 'updates=ask', [['updates.auto_install', false], ['updates.mode', 'ask']]]]) {
      await W.fresh(); await W.turn(`偏好 ${loc}\n\n${link(loc)}`); await W.tap(id, 3); await W.is(id, 'success');
      assert.deepEqual(W.H.got.map((m) => [m.t, m.key, m.value]), keys.map(([k, v]) => ['pref_set', k, v]), loc);
    }
    // 检查并升级: this phone's signed /update, no impact card
    await W.fresh(); await W.turn('有新版\n\n' + link('hostupg')); await W.tap('hostupg', 3); await W.is('hostupg', 'success');
    assert.deepEqual(W.H.got.map((m) => [m.t, m.cmd, Object.keys(m).sort().join()]), [['slash', 'update', 'cmd,n,sig,t,ts']]);
    // already in the wanted state → nothing is sent
    await W.fresh(); await W.turn('没有停着\n\n' + link('resume') + ' ' + link('hold=off')); await W.tap('resume'); await W.is('resume', 'success'); await W.tap('hold'); await W.is('hold', 'success');
    assert.deepEqual(W.H.got, []);
    // 更新并刷新网页: the result survives the reload it causes
    await W.turn('页面旧了\n\n' + link('refresh')); await W.ev(`(window.__before=1,true)`); await W.tap('refresh');
    await W.until('window.__before===undefined&&window.__ajState==="ready"', 15000); await W.until(`!!${W.btn('refresh')}`, 8000);
    assert.equal(await W.state('refresh'), 'success'); assert.equal(await W.ev(`${W.btn('refresh')}.disabled`), true);
    assert.deepEqual(W.H.got, []);
    await W.end();
  } catch (e) { await W.kill(); throw e; }
}

async function states(B, web) {
  const W = await world(B, web, { passkey: true });
  try {
    // real progress: each host step moves the fill; other buttons of the same action wait
    let step; W.H.on = (m, send) => { step = send.bind(null); step.r = m.r; return true; };
    await W.turn(`修一下\n\n${link('repair')}\n\n${link('repair')}`); await W.tap('repair', 3); await W.is('repair', 'busy');
    assert.equal(W.H.got.length, 1, 'three taps, one request');
    assert.equal(await W.ev(`${W.btn('repair')}.hasAttribute('data-known')`), false, 'no step heard → the sweep');
    assert.notEqual(await W.ev(`getComputedStyle(${W.btn('repair')}.querySelector('.setting-action-fill')).animationName`), 'none');
    const width = () => W.ev(`parseFloat(${W.btn('repair')}.querySelector('.setting-action-fill').style.inlineSize)||0`), seen = [];
    for (const n of [1, 2, 3]) { await step({ t: 'reset_step', r: step.r, flow: 'repair', step: n, state: 'run', text: `第 ${n} 步` }); await W.until(`${W.btn('repair')}.innerText.includes('第 ${n} 步')`); seen.push(await width()); }
    assert.deepEqual(seen, [13, 38, 63]);
    assert.equal(await W.ev(`${W.btn('repair')}.getAttribute('aria-busy')`), 'true');
    await step({ t: 'reset_done', r: step.r, flow: 'repair', ok: false, step: 3, why: 'no_reply', text: 'Agent 重启后 90 秒内没有回话。' });
    await W.is('repair', 'failed'); assert.equal(await W.text('repair'), '90 秒没回话 · 再试一次');
    assert.match(await W.ev(`document.getElementById('act-live').textContent`), /90 秒没回话/);
    W.H.on = null; await W.tap('repair'); await W.is('repair', 'success'); assert.equal(W.H.got.length, 2, 'the failed button runs again');
    await W.tap('repair', 2); await sleep(150); assert.equal(W.H.got.length, 2, 'a finished button is spent');

    // another reply's button of the same action: greyed while this one runs, its words and state untouched
    await W.fresh(); W.H.on = (m, send) => { step = send.bind(null); step.r = m.r; return true; };
    await W.turn(`先开后关\n\n${link('hold=on')}\n\n${link('hold=off')}`); await W.tap('hold'); await W.is('hold', 'busy');
    await step({ t: 'ctl_res', r: step.r, action: 'hold', ok: true }); await W.is('hold', 'success');
    const look = (n) => W.ev(`(()=>{const e=${W.btn('hold', 0)}.ownerDocument.querySelectorAll('#words .setting-action')[${n}],c=getComputedStyle(e);return {text:e.innerText.trim(),state:e.dataset.actionState,off:e.disabled,held:e.hasAttribute('data-held'),grey:+c.opacity<1,bg:c.backgroundColor}})()`);
    const idle = await look(0); assert.deepEqual([idle.text, idle.held, idle.grey], ['✓ 已暂停', false, false]);
    await W.fake.send({ t: 'hold_state', on: true }); await sleep(150); await W.tap('hold', 1, 1); await W.is('hold', 'busy', undefined, 1);
    const held = await look(0); assert.deepEqual(held, { ...idle, held: true, grey: true, off: true }, 'greyed only: same words, same state, same colour');
    await step({ t: 'ctl_res', r: step.r, action: 'hold', ok: true }); await W.is('hold', 'success', undefined, 1);
    assert.deepEqual(await look(0), idle, 'back as it was');
    await W.fake.send({ t: 'hold_state', on: false });

    // a host that asks for the fingerprint: the system sheet at once; cancelled → nothing ran, tap again
    await W.fresh(); W.H.on = askFinger; await W.turn('断线了\n\n' + link('fix-link'));
    await W.ev(`(()=>{const c=navigator.credentials,get=c.get.bind(c);c.get=()=>new Promise((_,no)=>{c.get=get;window.__no=no});return true})()`);   // the owner's 「取消」 on the system sheet
    await W.tap('fix-link'); await W.is('fix-link', 'finger');
    assert.match(await W.text('fix-link'), /指纹/); assert.equal(await W.popup(), false);
    await W.ev(`(window.__no(new DOMException('no','NotAllowedError')),true)`); await W.is('fix-link', 'ready');
    assert.equal(W.H.got.filter((m) => m.fa).length, 0, 'cancelled: nothing ran');
    await W.finger(true); await W.tap('fix-link'); await W.is('fix-link', 'success', 12000);
    const [first, second] = W.H.got.slice(-2); assert.deepEqual([second.n, second.ts, second.sig], [first.n, first.ts, first.sig], 'the same signed request, with the fingerprint'); assert.ok(second.fa);

    // refused / old host
    await W.fresh(); W.fake.st.prefRefuse = 'locked'; await W.turn('存不上\n\n' + link('speak=on')); await W.tap('speak'); await W.is('speak', 'failed'); W.fake.st.prefRefuse = null;
    await W.fake.st.prefs; W.fake.st.runCmds = ['doctor']; await W.fake.send(W.fake.prefsMsg()); await W.fresh();
    await W.turn('旧电脑\n\n' + link('fix-link')); await W.tap('fix-link'); await W.is('fix-link', 'unsupported'); assert.deepEqual(W.H.got, []);

    // sent, then the link drops: unknown, locked, never sent again
    await W.fresh(); W.H.on = () => { W.fake.kick(); return true; };
    await W.turn('断在半路\n\n' + link('theme=dark')); await W.tap('theme'); await W.is('theme', 'unknown', 12000); await waitState(W.p, 'ready', 20000); await sleep(400);
    assert.equal(W.H.got.length, 1); assert.equal(await W.ev(`${W.btn('theme')}.disabled`), true);
    // not connected: nothing is sent, and the same button works once the link is back
    await W.fresh(); await W.turn('先断开\n\n' + link('speak=off')); W.fake.setUp(false); await W.until(`window.__ajState!=='ready'`); await W.tap('speak'); await W.is('speak', 'offline'); assert.deepEqual(W.H.got, []);
    W.fake.setUp(true); await waitState(W.p, 'ready', 20000); await sleep(300); await W.tap('speak'); await W.is('speak', 'success'); assert.equal(W.H.got.length, 1);

    // reload: a result stays; a run cut in the middle is unknown, never 「没有执行」
    await W.fresh(); W.H.on = () => true; await W.turn('刷新中断\n\n' + link('theme=light') + '\n\n' + link('hold=on')); await W.tap('theme'); await W.is('theme', 'busy');
    await W.p.send('Page.reload'); await sleep(400); await waitState(W.p, 'ready', 20000); await W.until(`!!${W.btn('theme')}`, 8000);
    assert.equal(await W.state('theme'), 'unknown'); assert.equal(await W.state('hold'), 'ready');
    // results are kept one day
    await W.ev(`(()=>{const k='aj.action-button.v2',a=JSON.parse(localStorage.getItem(k));for(const r of Object.values(a))r.time-=${DAY + 5000};localStorage.setItem(k,JSON.stringify(a));return true})()`);
    await W.p.send('Page.reload'); await sleep(400); await waitState(W.p, 'ready', 20000); await W.until(`!!${W.btn('theme')}`, 8000); assert.equal(await W.state('theme'), 'ready');
    // unpaired while a button still runs: its late answer writes nothing back to this phone
    let late; await W.fresh(); W.H.on = (m, send) => { late = () => send({ t: 'ctl_res', r: m.r, action: 'hold', ok: true }); return true; };
    await W.fake.send({ t: 'hold_state', on: false }); await W.turn('解绑时还在跑\n\n' + link('hold=on')); await W.tap('hold'); await W.is('hold', 'busy');
    assert.equal(await W.ev(`!!localStorage.getItem('aj.action-button.v2')`), true);
    await W.ev(`import('/js/actbtn.js').then(m=>(m.forgetActions(),true))`); await late(); await sleep(400);
    assert.equal(await W.ev(`localStorage.getItem('aj.action-button.v2')`), null, 'nothing comes back after an unpair');
    // a reply older than a day: the name goes back as the owner's words, nothing runs
    await W.fresh(); const old = await W.turn('昨天的\n\n' + link('repair')); await W.fake.updateTurn(old.id, { ts: Date.now() - DAY - 9000 });
    await W.p.send('Page.reload'); await sleep(400); await waitState(W.p, 'ready', 20000); await W.until(`document.querySelector('#words').textContent.includes('昨天的')`, 8000); await sleep(200);
    assert.equal(await W.ev(`!!${W.btn('repair')}`), false); assert.deepEqual(W.H.got, []);
    assert.equal(await W.ev(`[...document.querySelectorAll('#words [data-say], #words .rbtn')].some(b=>b.textContent.includes('一键修复'))`), true);
    await W.end();
  } catch (e) { await W.kill(); throw e; }
}

async function trust(B, web) {
  const W = await world(B, web, { still: true });
  try {
    const none = async (why) => { assert.equal(await W.ev(`document.querySelectorAll('#words .setting-action').length`), 0, why); };
    await W.turn(`名字以登记为准\n\n${link('theme=dark', '清空所有数据')}`); assert.equal(await W.text('theme'), '换成深色');
    await W.ev(`(${W.btn('theme')}.click(),${W.btn('theme')}.dispatchEvent(new MouseEvent('click',{bubbles:true})),true)`); await sleep(200); assert.deepEqual(W.H.got, [], 'a page script cannot press it');
    W.H.on = () => true; await W.tap('theme'); await W.is('theme', 'busy');
    assert.equal(await W.ev(`getComputedStyle(${W.btn('theme')}.querySelector('.setting-action-fill')).animationName`), 'none', 'reduced motion: still');
    await W.fresh();
    for (const [loc, words] of [['restart-agent', '重启一下'], ['no-such', '未登记'], ['theme=purple', '紫色'], ['theme', '没有值'], ['repair=now', '多带值'], ['hold=on;x', '带尾巴'], ['REPAIR', '大写']]) {
      await W.turn(`只是文字 ${words}\n\n${link(loc, words)}`); await none(loc); assert.ok((await W.ev(`document.querySelector('#words').innerText`)).includes(words));
    }
    await W.turn('引用和代码\n\n> ' + link('repair') + '\n\n`' + link('repair') + '`\n\n```\n' + link('repair') + '\n```'); await none('quote / code');
    // the owner's finished reply that quotes a letter: the quoted locator stays words, the reply's own one is a button
    await W.turn('信里写的是：\n\n> 请点 ' + link('repair', '信里的按钮') + '\n>\n> > ' + link('reset-link', '更里层') + '\n\n- 列表\n\n  > ' + link('hold=on', '列表里的引用') + '\n\n正常按钮：\n\n' + link('repair'));
    assert.deepEqual(await W.ev(`(()=>{const w=document.querySelector('#words'),b=[...w.querySelectorAll('.setting-action')];return [b.length,b.filter(x=>x.parentElement.closest('blockquote')!==w).length,w.querySelectorAll('blockquote').length,document.querySelectorAll('#words blockquote :is(button,a,.rset)').length,['信里的按钮','更里层','列表里的引用'].every(x=>w.innerText.includes(x))]})()`), [1, 0, 3, 0, true], 'quoted locators are words');
    // whoever carried the owner's words, the main Agent's own reply has its buttons
    for (const [why, src] of [['owner quotes an earlier message', { quote: { id: 1, text: '旧消息' } }], ['Telegram', { k: 'telegram' }], ['same-owner device', { k: 'task', via: 'same-owner' }]]) {
      await W.fresh(); await W.turn(`也有按钮 ${why}\n\n${link('repair')}`, src); assert.equal(await W.state('repair'), 'ready', why);
      await W.tap('repair'); await W.is('repair', 'success'); assert.deepEqual(W.H.got.map((m) => m.action), ['repair'], why + ': it runs');
    }
    await W.fresh();
    for (const [why, src, end] of [['friend report', { k: 'friend_report' }], ['friend', { k: 'friend', from: 'AJ-1' }], ['automation', { k: 'auto', name: '每日' }], ['official assist', { k: 'official_assist' }], ['official assist task', { k: 'task', via: 'official_assist' }],
      ['half reply', {}, 'open'], ['stopped reply', {}, 'stopped']]) { await W.turn(`来源不对 ${why}\n\n${link('repair')}`, src, end).catch(() => {}); await none(why); }
    await W.fake.addTurn({ k: 'host', text: '电脑提示 ' + link('repair') }, '', 'done'); await sleep(400); await none('host page');
    await W.turn('全屏阅读\n\n' + link('repair')); assert.equal(await W.state('repair'), 'ready');
    await W.clickId('readBtn'); await sleep(300); assert.equal(await W.ev(`document.querySelectorAll('.setting-action').length`), 1, 'the reader shows words'); await W.ev(`(document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true})),true)`);
    assert.deepEqual(W.H.got, []);
    assert.equal(REG['restart-agent'].enabled, false, 'stays off until vr-restart-attach-1222 is accepted');
    await W.end();
  } catch (e) { await W.kill(); throw e; }
}

/** The cards on the real page, in both languages: step states in the page's language, a sent chooser really disabled. */
async function cards(B, web) {
  for (const [lang, want, sentWord] of [['en', ['Waiting for you', 'Did not succeed', 'In progress', 'Pending', 'Done'], 'Submitted: '], ['zh', ['等你', '没成功', '进行中', '待开始', '已完成'], '已提交：']]) {
    const W = await world(B, web, { lang, passkey: true });
    try {
      await W.turn('Card A\n\n' + fence({ component: 'steps', title: 'Trip', items: ['waiting', 'failed', 'active', 'pending', 'done'].map((status) => ({ label: 'x', status })) }));
      assert.deepEqual(await W.ev(`[...document.querySelectorAll('#words .rc-step small')].map(x=>x.textContent)`), want, lang);
      if (lang === 'en') assert.doesNotMatch(await W.ev(`document.querySelector('#words').innerText`), /[\u4e00-\u9fff]/, 'no Chinese in the English card');
      await W.turn('Card B\n\n' + fence({ component: 'choose', title: 'Trip', questions: [{ label: 'Day', type: 'single', options: ['Fri', 'Sat'] }, { label: 'Book', type: 'multi', options: ['Train', 'Hotel'] }] }));
      const box = '#words .reply-component', at = (sel, n = 0) => W.ev(`(()=>{const e=document.querySelectorAll(${J(box + ' ')}+${J(sel)})[${n}];e.scrollIntoView({block:'nearest'});const r=e.getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]})()`);
      const press = async (sel, n) => { const [x, y] = await at(sel, n); for (const type of ['mousePressed', 'mouseReleased']) await W.p.send('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: 1 }); };
      const open = () => W.ev(`document.querySelectorAll('${box} input:not(:disabled),${box} button:not(:disabled)').length`);
      assert.equal(await open(), 4, 'four options, submit waits for both answers');
      await press('.rc-option', 1); await press('.rc-option', 2); assert.equal(await open(), 5);
      W.H.sayOnly = true;                                // accepted, and this page stays in view
      await press('.rc-submit'); await W.until(`document.querySelector('${box} .rc-choose-status').textContent.startsWith(${J(sentWord)})`);
      assert.equal(await open(), 0, 'sent: every option and the submit button are disabled');
      assert.equal((W.H.says || []).length, 1, 'one message');
      await W.end();
    } catch (e) { await W.kill(); throw e; }
  }
}

const COPY = {
  zh: { look: '帮我看看', ask: '怎么发了没反应？', up: '它卡住了，修一次就好，对话会接着用。', net: '网络正常，是电脑和中继的连接卡住了。', step: '正在接回对话…', no: 'Agent 重启后 90 秒内没有回话。', pick: '三个标题都能用，挑一个我就发。',
    single: { title: '周报标题', questions: [{ label: '用哪个标题', type: 'single', options: ['本周三件大事', '钱往哪儿走', '一张图看懂这一周'] }] }, trip: '出发前还差这些，你选，我来订。',
    multi: { title: '京都周末', questions: [{ label: '哪天走', type: 'single', options: ['周五晚', '周六早'] }, { label: '帮你订哪些', type: 'multi', options: ['新干线', '酒店', '晚餐', '租车'] }] }, go: '周报视频在做，成片出来我直接发你。',
    steps: { title: '周报视频', items: [['写稿', 'done'], ['配音', 'done'], ['渲染画面', 'active', '第 14 段，共 20 段'], ['选封面', 'waiting', '两张封面在上一条'], ['发布到频道', 'pending']] } },
  en: { look: 'Take a look', ask: 'Why no answer?', up: 'It got stuck. One repair fixes it, and the chat carries on.', net: 'Your network is fine. The link between the computer and the relay is stuck.', step: 'Reopening the chat…', no: 'No reply 90 seconds after the restart.', pick: 'All three titles work. Pick one and I will send it.',
    single: { title: 'Weekly title', questions: [{ label: 'Which title', type: 'single', options: ['Three big things', 'Where the money goes', 'The week in one chart'] }] }, trip: 'A few things left before you go. Pick, and I will book.',
    multi: { title: 'Kyoto weekend', questions: [{ label: 'Which day', type: 'single', options: ['Friday night', 'Saturday morning'] }, { label: 'Book for you', type: 'multi', options: ['Train', 'Hotel', 'Dinner', 'Car'] }] }, go: 'The weekly video is in progress. I will send it when it is done.',
    steps: { title: 'Weekly video', items: [['Script', 'done'], ['Voice', 'done'], ['Render', 'active', 'Part 14 of 20'], ['Pick a cover', 'waiting', 'Two covers in the last message'], ['Publish', 'pending']] } },
};
async function shots(B, web, dir, lang, theme, [w, h, dev]) {
  const W = await world(B, web, { lang, theme, w, h, passkey: true }), C = COPY[lang], out = [], say = W.turn;
  W.turn = (text, src = { text: C.look }) => say(text, src);
  const snap = async (name) => { await W.until(`!document.getElementById('toast').classList.contains('on')`, 9000).catch(() => {}); await sleep(450);
    assert.equal(await W.ev('document.documentElement.scrollWidth>innerWidth'), false, name + ' fits'); const f = join(dir, `${name}-${dev}-${theme}-${lang}.png`); writeFileSync(f, await shoot(W.p, '')); out.push(f); };
  try {
    let send, r; const catchOne = (m, s) => { send = s; r = m.r; return true; };
    await W.turn(C.up + '\n\n' + link('repair'), { text: C.ask }); await snap('1-ready');
    W.H.on = catchOne; await W.tap('repair'); await W.is('repair', 'busy'); await send({ t: 'reset_step', r, flow: 'repair', step: 2, state: 'run', text: C.step }); await W.until(`${W.btn('repair')}.hasAttribute('data-known')`); await snap('2-progress');
    await send({ t: 'reset_done', r, flow: 'repair', ok: true, step: 4, text: 'ok' }); await W.is('repair', 'success'); await snap('5-success');
    await W.turn(C.up + ' \n\n' + link('repair'), { text: C.ask + ' ' }); await W.is('repair', 'ready'); await W.tap('repair'); await W.is('repair', 'busy'); await send({ t: 'reset_done', r, flow: 'repair', ok: false, step: 2, why: 'no_reply', text: C.no }); await W.is('repair', 'failed'); await snap('6-failed');
    await W.turn(C.net + '\n\n' + link('fix-link')); await W.tap('fix-link'); await W.is('fix-link', 'busy'); await snap('3-sweep');
    await send({ t: 'ctl_res', r, action: 'cmd_run', ok: true, cmd: 'reconnect', code: 0, out: '', ms: 1 }); await W.is('fix-link', 'success');
    W.H.on = askFinger; await W.turn(C.net + ' \n\n' + link('fix-link')); await W.is('fix-link', 'ready'); await W.tap('fix-link'); await W.is('fix-link', 'finger'); await snap('4-finger');
    const pick = (q, o) => W.ev(`(()=>{const e=document.querySelectorAll('#words fieldset')[${q}].querySelectorAll('input')[${o}];e.click();return e.checked})()`);
    await W.turn(C.pick + '\n\n' + fence({ component: 'choose', ...C.single })); await pick(0, 1); await snap('7-single');
    await W.turn(C.trip + '\n\n' + fence({ component: 'choose', ...C.multi })); await pick(0, 0); await pick(1, 0); await pick(1, 1); await snap('8-multi');
    await W.turn(C.go + '\n\n' + fence({ component: 'steps', title: C.steps.title, items: C.steps.items.map(([label, status, note]) => ({ label, status, ...(note ? { note } : {}) })) })); await snap('9-steps');
    await W.end(); return out;
  } catch (e) { await W.kill(); throw e; }
}

test('settings buttons inside a reply (real page)', { timeout: 240000 }, async (t) => {
  const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*' }), B = await launch();
  try {
    const only = process.env.ACTBTN_ONLY, dir = process.env.ACTBTN_SHOTS;
    await Promise.all([['parity', parity], ['states', states], ['trust', trust], ['cards', cards]].filter(([n]) => !only || only === n).map(([n, f]) => t.test(n, () => f(B, web))));
    if (dir) {
      mkdirSync(dir, { recursive: true });
      const jobs = ['zh', 'en'].flatMap((l) => ['light', 'dark'].flatMap((th) => [[390, 844, 'phone'], [1440, 900, 'desktop']].map((d) => [l, th, d])));
      for (let i = 0; i < jobs.length; i += 8) await Promise.all(jobs.slice(i, i + 8).map(([l, th, d]) => t.test(`shots ${l} ${th} ${d[2]}`, () => shots(B, web, dir, l, th, d))));
    }
  } finally { await B.close(); await web.stop(); }
});
