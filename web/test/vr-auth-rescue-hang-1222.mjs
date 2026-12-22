// vr-auth-rescue-hang-1222 on the real page against the local fake host: a start that fails (reason + 重试), a start that never
// answers (the page's own limit), a restarted service, 继续切换, a new account whose login fails, an account deleted with leftovers.
// 390 px, zh/en × light/dark → reports/qa/vr-auth-rescue-hang-1222/*.png
import assert from 'node:assert/strict';
import {mkdirSync, writeFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch, newPage, navigate, waitFor, waitState, evaluate, shoot, sleep} from './browser.mjs';
const out = process.env.ARH_OUT || (process.env.OLARES_RUN_OUT ? resolve(process.env.OLARES_RUN_OUT, 'shots') : 'reports/qa/vr-auth-rescue-hang-1222');
mkdirSync(out, {recursive: true});
const $ = (id) => `document.getElementById('${id}')`;
const T = {zh: {retry: '重试', go: '继续切换到 Claude Code', say: '切换到 Claude Code', failed: /没能启动/, stalled: /等了太久/, lost: /服务重启过/, left: /缓存文件没删干净/, kept: /登录凭据没删掉/, add: '添加账号'},
  en: {retry: 'Try again', go: 'Continue switching to Claude Code', say: 'switch to Claude Code', failed: /could not be started/, stalled: /taken too long/, lost: /service restarted/, left: /cache files are still/, kept: /could not be deleted/, add: 'Add account'}};
const row = (extra = {}) => ({kind: 'claude', label: 'Claude Code', installed: true, current: true, state: 'login', routes: [], ...extra});
const web = await startWebServer(), fake = await startFakeHost(), B = await launch();
try {
  for (const lang of ['zh', 'en']) for (const theme of ['light', 'dark']) {
    const s = T[lang]; fake.reset(); fake.setUp(true);
    const seen = []; let view = {dot: true, flow: null, harnesses: [row()]}, del = {ok: true, leftover: true};
    const now = Math.floor(Date.now() / 1000);
    let accts = {codex: {active: 'a1a1a1a1', items: [{id: 'a1a1a1a1', name: 'A', method: 'device', added: now, quota: null}, {id: 'b2b2b2b2', name: 'B', method: 'device', added: now, quota: null}]}, claude: {active: null, items: []}, conflict: []};
    fake.st.onApp = async (c, m, send) => {
      if (String(m.t).startsWith('auth_')) {
        seen.push(m);
        if (m.t === 'auth_start') view = {...view, flow: {kind: m.kind, route: m.route, stage: 'starting', ...(m.account ? {account: m.account.name} : {})}};
        if (m.t === 'auth_cancel') view = {...view, flow: {...view.flow, stage: 'failed', why: WHY}};
        await send({t: 'auth_res', r: m.r, ok: true, view}); return true;
      }
      if (String(m.t).startsWith('acct_')) {
        seen.push(m);
        if (m.t === 'acct_del' && del.ok) accts = {...accts, codex: {...accts.codex, items: accts.codex.items.filter((x) => x.id !== m.id)}};
        await send({t: 'acct_res', r: m.r, ...(m.t === 'acct_del' ? del : {ok: true}), view: accts}); return true;
      }
      return false;
    };
    const p = await newPage(B, 390, 844, theme, {touch: true, allow: [web.url, fake.relay + '/']});
    const WHY = {zh: '官方登录命令没能启动，还没开始登录', en: 'the official login command could not be started; no sign-in began'}[lang];
    const save = async (name, toast = false) => { if (!toast) await evaluate(p, `for(const i of ['toast','notice-fifo'])document.getElementById(i)?.classList.remove('on')`); await sleep(toast ? 350 : 500); writeFileSync(resolve(out, `${lang}-${theme}-${name}.png`), await shoot(p, '')); };
    const push = () => fake.send({t: 'auth_rescue', view});
    const click = (sel, label) => evaluate(p, `[...document.querySelectorAll(${JSON.stringify(sel + ' button')})].find(b=>b.textContent===${JSON.stringify(label)}).click()`);
    const text = (sel) => evaluate(p, `document.querySelector(${JSON.stringify(sel)}).textContent`);
    const until = (sel, re) => waitFor(p, `${re}.test(document.querySelector(${JSON.stringify(sel)})?.textContent||'')`);
    try {
      await navigate(p, fake.newPairing(web.url + '?lang=' + lang)); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
      await evaluate(p, `document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click();document.documentElement.dataset.theme='${theme}'`);
      await evaluate(p, `${$('setBtn')}.click()`); await waitFor(p, `!${$('settings')}.hidden`);
      await evaluate(p, `${$('set-auth-nav')}.click()`); await waitFor(p, `!!document.querySelector('#ar-list [data-kind=claude] button')`);
      // the start failed on the host: reason + 重试 instead of a spinner, and 重试 starts the same route
      view = {...view, flow: {kind: 'claude', route: 'setup_token', stage: 'starting'}}; await push();
      await waitFor(p, `!${$('ar-flow')}.hidden`); await save('1-starting');
      const flowFailed = {kind: 'claude', route: 'setup_token', stage: 'failed', why: WHY};
      view = {...view, flow: flowFailed, harnesses: [row({last: {result: 'failed', why: 'start_failed', route: 'setup_token'}})]}; await push();
      await until('#ar-list', s.failed); assert.ok(await evaluate(p, `${$('ar-flow')}.hidden || !${$('ar-flow')}.textContent`), 'no spinner box left');
      const h = await evaluate(p, `document.querySelector('#ar-list .arretry').getBoundingClientRect().height`); assert.ok(h >= 32, 'tappable ' + h);
      await save('2-failed-retry');
      await click('#ar-list', s.retry); await waitFor(p, `!${$('ar-flow')}.hidden`);
      assert.deepEqual([seen.at(-1).t, seen.at(-1).kind, seen.at(-1).route], ['auth_start', 'claude', 'setup_token']);
      // the host never answers again: the page ends the wait by itself
      await evaluate(p, `{const real=Date.now.bind(Date);window.__skew=110000;Date.now=()=>real()+window.__skew}`);
      await until('#ar-flow', s.stalled); await save('3-stalled');
      let n = seen.length; await click('#ar-flow', s.retry); await waitFor(p, `!document.querySelector('#ar-flow .arstalled')`); await sleep(200);
      assert.deepEqual(seen.slice(n).filter((m) => m.t !== 'auth_get').map((m) => m.t), ['auth_cancel', 'auth_start']);
      // the service restarted: its first view has no run
      view = {...view, flow: null, harnesses: [row()]}; await push(); await until('#ar-msg', s.lost); await save('4-service-restarted');
      view = {...view, flow: {kind: 'claude', route: 'setup_token', stage: 'verifying', saved: true}}; await push(); await waitFor(p, `!${$('ar-msg')}.textContent`);
      // signed in; the switch it was for is one tap away and is the owner's own message
      view = {dot: false, flow: {kind: 'claude', route: 'setup_token', stage: 'done'}, resume_switch: 'claude', harnesses: [row({state: 'ok', last: {result: 'recovered', route: 'setup_token'}})]}; await push();
      await waitFor(p, `!!document.querySelector('#ar-list .arresume')`); assert.equal(await text('#ar-msg'), '', 'no stale restart notice'); assert.equal(await text('#ar-list .arresume'), s.go); await save('5-continue-switch');
      await click('#ar-list', s.go); await waitFor(p, `${$('settings')}.hidden`); await waitFor(p, `document.body.textContent.includes(${JSON.stringify(s.say)})`); await save('6-switch-sent', true);
      // AI accounts: the reason and 重试 stay after a failed new login; deleting tells leftovers from a kept login
      view = {...view, resume_switch: undefined};
      await evaluate(p, `${$('setBtn')}.click()`); await waitFor(p, `!${$('settings')}.hidden`); await evaluate(p, `${$('set-accts-nav')}.click()`);
      await waitFor(p, `document.querySelectorAll('#acct-list .acctrow').length===2`);
      const delB = () => evaluate(p, `[...document.querySelectorAll('#acct-list .acctrow')].find(r=>r.querySelector('.acctname').textContent==='B').querySelector('.acctdel').click()`);
      del = {ok: false, why: 'io'}; await delB(); await until('#acct-msg', s.kept); await save('7-account-login-kept');
      del = {ok: true, leftover: true}; await delB(); await waitFor(p, `document.querySelectorAll('#acct-list .acctrow').length===1`);
      await waitFor(p, `${s.left}.test(document.body.textContent)`); await save('8-account-deleted-leftover', true);
      assert.equal(await evaluate(p, `document.documentElement.scrollWidth<=innerWidth`), true, 'no sideways scroll');
      assert.deepEqual(p.problems, []); assert.deepEqual(p.offsite, []);
      console.log('PASS vr-auth-rescue-hang-1222 ' + lang + '-' + theme);
    } finally { fake.st.onApp = null; await p.dispose(); }
  }
} finally { await B.close(); await fake.stop(); await web.stop(); }
