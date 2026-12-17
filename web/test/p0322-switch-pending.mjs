// 0.31.22 · vr-0322-switch-pending-1216 regression test:
// Backup AI accounts slow action buttons (设为当前 / 改名保存 / 删除 / 添加账号):
// 1. Clicking 「设为当前」 enters 「正在切换…」 disabled state within 100ms, disables sibling buttons & other cards' 设为当前,
//    adds no new DOM elements, and ignores duplicate clicks (exactly 1 acct_use sent, with defer_verify: true).
// 2. Completion updates card to 「当前」; failure restores button in-place and shows reason.
// 3. Same-page slow actions (rename save, delete, add) also enter immediate pending disabled state and dedup clicks.
import assert from 'node:assert/strict';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitState, waitFor, evaluate, sleep } from './browser.mjs';

const NOW = Math.floor(Date.now() / 1000);
const EXP1 = NOW + 86400 * 10;
const EXP2 = NOW + 86400 * 12;
const L = {
  zh: { main: '主号', b1: '备用1', b2: '备用2', c1: 'Codex主', c2: 'Codex备', use: '设为当前', switching: '正在切换…', del: '删除', deleting: '正在删除…', save: '保存', saving: '正在保存…', adding: '正在添加…', rc1: '重置券 1 张', rc2: '重置券 2 张', rcBad: '暂不可用' },
  en: { main: 'Main', b1: 'Backup 1', b2: 'Backup 2', c1: 'Codex Main', c2: 'Codex Backup', use: 'Make current', switching: 'Switching…', del: 'Delete', deleting: 'Deleting…', save: 'Save', saving: 'Saving…', adding: 'Adding…', rc1: '1 reset credit', rc2: '2 reset credits', rcBad: 'unavailable' },
};

function sample(s) {
  return {
    primary: {
      claude: { type: 'oauth', name: 'claude', set: true, state: 'in', use: 'sub', use_name: 'CLAUDE_CODE_OAUTH_TOKEN' },
      codex: { type: 'oauth', name: 'codex', set: true, state: 'in', use: 'login' },
    },
    claude: {
      active: 'c1a1c1a1',
      items: [
        { id: 'c1a1c1a1', name: s.main, method: 'token', added: NOW - 86400 * 9, quota: { pct: 77, window: 'week', at: NOW - 60 } },
        { id: 'c2b2c2b2', name: s.b1, method: 'token', added: NOW - 86400 * 3, quota: { pct: 42, window: 'week', at: NOW - 86400 } },
        { id: 'c3c3c3c3', name: s.b2, method: 'token', added: NOW - 86400 * 2, quota: { pct: 13, window: 'week', at: NOW - 86400 } },
      ],
    },
    codex: {
      active: 'd1d1d1d1',
      items: [
        { id: 'd1d1d1d1', name: s.c1, method: 'device', added: NOW - 86400 * 2, quota: { pct: 23, window: 'week', at: NOW - 60 }, reset_credits: { status: 'ok', count: 1, credits: [{ id: 'rc1', expires_at: EXP1 }], nearest_expires_at: EXP1 } },
        { id: 'd2d2d2d2', name: s.c2, method: 'device', added: NOW - 86400, quota: { pct: 5, window: 'week', at: NOW - 3600 }, reset_credits: { status: 'ok', count: 0, credits: [], nearest_expires_at: null } },
      ],
    },
    conflict: [],
  };
}

const web = await startWebServer(), fake = await startFakeHost(), B = await launch();
try {
  for (const [lang, width, theme] of [['zh', 390, 'dark'], ['en', 1440, 'light']]) {
    const s = L[lang];
    fake.reset(); fake.setUp(true);
    let view = sample(s);
    const seen = [];
    let holdUse = null, holdRen = null, holdDel = null, holdAdd = null, pushSend = null;

    fake.st.onApp = async (c, m, send) => {
      pushSend = send;
      if (String(m.t).startsWith('acct_')) {
        seen.push({ ...m });
        if (m.t === 'acct_get') {
          await send({ t: 'acct_res', r: m.r, ok: true, view });
          return true;
        }
        if (m.t === 'acct_use') {
          const outcome = await new Promise((res) => { holdUse = res; });
          holdUse = null;
          if (outcome.ok) {
            const h = view[m.harness];
            view = { ...view, [m.harness]: { ...h, active: m.id } };
          }
          const replyView = outcome.cacheMissCodex
            ? { ...view, codex: { ...view.codex, items: view.codex.items.map((i) => ({ ...i, reset_credits: { status: 'error', why: 'cache_miss', count: null, credits: [], nearest_expires_at: null } })) } }
            : view;
          await send({ t: 'acct_res', r: m.r, ok: outcome.ok, ...(outcome.why ? { why: outcome.why } : {}), view: replyView });
          return true;
        }
        if (m.t === 'acct_rename') {
          const outcome = await new Promise((res) => { holdRen = res; });
          holdRen = null;
          if (outcome.ok) {
            const h = view[m.harness];
            view = { ...view, [m.harness]: { ...h, items: h.items.map((i) => i.id === m.id ? { ...i, name: m.name } : i) } };
          }
          await send({ t: 'acct_res', r: m.r, ...outcome, view });
          return true;
        }
        if (m.t === 'acct_del') {
          const outcome = await new Promise((res) => { holdDel = res; });
          holdDel = null;
          if (outcome.ok) {
            const h = view[m.harness];
            view = { ...view, [m.harness]: { ...h, items: h.items.filter((i) => i.id !== m.id) } };
          }
          await send({ t: 'acct_res', r: m.r, ...outcome, view });
          return true;
        }
      }
      if (String(m.t).startsWith('auth_')) {
        seen.push({ ...m });
        if (m.t === 'auth_start') {
          const outcome = await new Promise((res) => { holdAdd = res; });
          holdAdd = null;
          await send({ t: 'auth_res', r: m.r, ...outcome });
          return true;
        }
        await send({ t: 'auth_res', r: m.r, ok: true, view: { dot: false, flow: null, harnesses: [] } });
        return true;
      }
      return false;
    };

    const p = await newPage(B, width, width === 390 ? 844 : 1000, theme, { touch: width === 390, allow: [web.url, fake.relay + '/'] });
    try {
      await navigate(p, fake.newPairing(web.url + '?lang=' + lang));
      await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
      await evaluate(p, `document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click();document.documentElement.dataset.theme='${theme}'`);
      await evaluate(p, `document.getElementById('setBtn').click()`);
      await waitFor(p, `!document.getElementById('settings').hidden`);
      await evaluate(p, `document.getElementById('set-accts-nav').click()`);
      await waitFor(p, `!document.getElementById('set-accts').hidden && document.querySelectorAll('#acct-list .acctrow').length===5`);

      // 1. Click 设为当前 on 备用1 -> pending within 100ms, no new elements, sibling & other cards disabled, double-click deduped
      const beforeBtns = await evaluate(p, `document.querySelectorAll('#acct-list .acctrow[data-id=c2b2c2b2] button').length`);
      const switchTiming = await evaluate(p, `(() => {
        const t0 = performance.now();
        const row = () => document.querySelector('#acct-list .acctrow[data-id=c2b2c2b2]');
        const b = row().querySelector('.acctuse');
        b.click();
        const elapsed = performance.now() - t0;
        const afterRow = row();
        const u = afterRow.querySelector('.acctuse');
        const ren = afterRow.querySelector('.acctren');
        const del = afterRow.querySelector('.acctdel');
        const otherClaudeUse = document.querySelector('#acct-list .acctrow[data-id=c3c3c3c3] .acctuse');
        const otherCodexUse = document.querySelector('#acct-list .acctrow[data-id=d2d2d2d2] .acctuse');
        // Rapid duplicate clicks while pending
        u.click(); u.click(); otherClaudeUse.click(); otherCodexUse.click();
        return {
          elapsed,
          btnCount: afterRow.querySelectorAll('button').length,
          text: u.textContent,
          disabled: u.disabled,
          busy: u.getAttribute('aria-busy'),
          renDisabled: ren.disabled,
          delDisabled: del.disabled,
          otherClaudeDisabled: otherClaudeUse.disabled,
          otherCodexDisabled: otherCodexUse.disabled,
        };
      })()`);

      assert.ok(switchTiming.elapsed <= 100, `pending state took ${switchTiming.elapsed}ms (> 100ms)`);
      assert.equal(switchTiming.btnCount, beforeBtns, 'no new DOM button elements added');
      assert.equal(switchTiming.text, s.switching);
      assert.equal(switchTiming.disabled, true);
      assert.equal(switchTiming.busy, 'true');
      assert.equal(switchTiming.renDisabled, true);
      assert.equal(switchTiming.delDisabled, true);
      assert.equal(switchTiming.otherClaudeDisabled, true);
      assert.equal(switchTiming.otherCodexDisabled, true);

      for (let i = 0; i < 40 && !holdUse; i++) await sleep(25);
      assert.ok(holdUse, 'acct_use reached host');
      await sleep(80);
      const useMsgs = seen.filter((m) => m.t === 'acct_use');
      assert.equal(useMsgs.length, 1, 'duplicate clicks must not send a second acct_use');
      assert.equal(useMsgs[0].defer_verify, true, 'acct_use requests defer_verify for fast response');

      // Complete switch -> card becomes current
      holdUse({ ok: true });
      await waitFor(p, `!!document.querySelector('#acct-list .acctrow[data-id=c2b2c2b2] .acctcur')`);
      assert.equal(await evaluate(p, `document.querySelector('#acct-list .acctrow[data-id=c3c3c3c3] .acctuse').disabled`), false);

      // 2. Failure restores button in-place and shows reason
      await evaluate(p, `document.querySelector('#acct-list .acctrow[data-id=c3c3c3c3] .acctuse').click()`);
      for (let i = 0; i < 40 && !holdUse; i++) await sleep(25);
      assert.ok(holdUse, 'second acct_use reached host');
      holdUse({ ok: false, why: 'io' });
      await waitFor(p, `document.getElementById('acct-msg').classList.contains('ardanger')`);
      const restored = await evaluate(p, `(() => {
        const u = document.querySelector('#acct-list .acctrow[data-id=c3c3c3c3] .acctuse');
        return { text: u.textContent, disabled: u.disabled, busy: u.getAttribute('aria-busy') };
      })()`);
      assert.equal(restored.text, s.use);
      assert.equal(restored.disabled, false);
      assert.equal(restored.busy, null);

      // 3. Rename save -> pending within 100ms, deduped, failure keeps draft, success closes
      await evaluate(p, `document.querySelector('#acct-list .acctrow[data-id=c3c3c3c3] .acctren').click()`);
      await waitFor(p, `!!document.querySelector('#acct-list .acctform input')`);
      const renTiming = await evaluate(p, `(() => {
        const i = document.querySelector('#acct-list .acctform input');
        i.value = 'Renamed-2';
        const t0 = performance.now();
        document.querySelector('#acct-list .acctform .aj-action--primary').click();
        const elapsed = performance.now() - t0;
        const save = document.querySelector('#acct-list .acctform .aj-action--primary');
        save.click();
        return {
          elapsed,
          text: save.textContent,
          disabled: save.disabled,
          busy: save.getAttribute('aria-busy'),
          inputDisabled: document.querySelector('#acct-list .acctform input').disabled,
          inputVal: document.querySelector('#acct-list .acctform input').value,
          otherUseDisabled: document.querySelector('#acct-list .acctrow[data-id=d2d2d2d2] .acctuse').disabled,
        };
      })()`);
      assert.ok(renTiming.elapsed <= 100, `rename pending took ${renTiming.elapsed}ms`);
      assert.equal(renTiming.text, s.saving);
      assert.equal(renTiming.disabled, true);
      assert.equal(renTiming.busy, 'true');
      assert.equal(renTiming.inputDisabled, true);
      assert.equal(renTiming.inputVal, 'Renamed-2');
      assert.equal(renTiming.otherUseDisabled, true);
      for (let i = 0; i < 40 && !holdRen; i++) await sleep(25);
      assert.equal(seen.filter((m) => m.t === 'acct_rename').length, 1, 'rename deduped');
      holdRen({ ok: true });
      await waitFor(p, `!document.querySelector('#acct-list .acctform')`);
      assert.equal(await evaluate(p, `document.querySelector('#acct-list .acctrow[data-id=c3c3c3c3] .acctname').textContent`), 'Renamed-2');

      // 4. Delete -> pending within 100ms, sibling & other cards disabled, deduped, deny restores
      const delTiming = await evaluate(p, `(() => {
        const t0 = performance.now();
        document.querySelector('#acct-list .acctrow[data-id=c3c3c3c3] .acctdel').click();
        const elapsed = performance.now() - t0;
        const r = document.querySelector('#acct-list .acctrow[data-id=c3c3c3c3]');
        const del = r.querySelector('.acctdel');
        del.click();
        return {
          elapsed,
          text: del.textContent,
          disabled: del.disabled,
          busy: del.getAttribute('aria-busy'),
          useDisabled: r.querySelector('.acctuse').disabled,
          renDisabled: r.querySelector('.acctren').disabled,
          otherUseDisabled: document.querySelector('#acct-list .acctrow[data-id=d2d2d2d2] .acctuse').disabled,
        };
      })()`);
      assert.ok(delTiming.elapsed <= 100, `delete pending took ${delTiming.elapsed}ms`);
      assert.equal(delTiming.text, s.deleting);
      assert.equal(delTiming.disabled, true);
      assert.equal(delTiming.busy, 'true');
      assert.equal(delTiming.useDisabled, true);
      assert.equal(delTiming.renDisabled, true);
      assert.equal(delTiming.otherUseDisabled, true);
      for (let i = 0; i < 40 && !holdDel; i++) await sleep(25);
      assert.equal(seen.filter((m) => m.t === 'acct_del').length, 1, 'delete deduped');
      holdDel({ ok: false, why: 'denied' });
      await waitFor(p, `!document.querySelector('#acct-list .acctrow[data-id=c3c3c3c3] .acctdel').disabled`);
      assert.equal(await evaluate(p, `document.querySelector('#acct-list .acctrow[data-id=c3c3c3c3] .acctdel').textContent`), s.del);

      // 5. Add account submit -> pending within 100ms, deduped
      await evaluate(p, `document.querySelector('#acct-list [data-kind=claude] .acctadd').click()`);
      await waitFor(p, `!!document.querySelector('#acct-list [data-kind=claude] .acctform input')`);
      const addTiming = await evaluate(p, `(() => {
        const f = document.querySelector('#acct-list [data-kind=claude] .acctform');
        f.querySelector('input').value = 'New-3';
        const t0 = performance.now();
        f.querySelector('.aj-action--primary').click();
        const elapsed = performance.now() - t0;
        const addBtn = document.querySelector('#acct-list [data-kind=claude] .acctadd');
        addBtn.click();
        return { elapsed, text: addBtn.textContent, disabled: addBtn.disabled, busy: addBtn.getAttribute('aria-busy') };
      })()`);
      assert.ok(addTiming.elapsed <= 100, `add pending took ${addTiming.elapsed}ms`);
      assert.equal(addTiming.text, s.adding);
      assert.equal(addTiming.disabled, true);
      assert.equal(addTiming.busy, 'true');
      for (let i = 0; i < 40 && !holdAdd; i++) await sleep(25);
      assert.equal(seen.filter((m) => m.t === 'auth_start').length, 1, 'add deduped');
      holdAdd({ ok: false, why: 'denied' });
      await waitFor(p, `!document.querySelector('#acct-list [data-kind=claude] .acctadd').disabled`);

      // 6. Codex reset_credits preserved across cache_miss fast-view switch reply, then updated by background acct_view push
      const rcBefore = await evaluate(p, `document.querySelector('#acct-list .acctrow[data-id=d1d1d1d1] .acctcredits').textContent`);
      assert.ok(rcBefore.includes(s.rc1) && !rcBefore.toLowerCase().includes(s.rcBad), `expected initial reset credit, got: ${rcBefore}`);
      await evaluate(p, `document.querySelector('#acct-list .acctrow[data-id=d2d2d2d2] .acctuse').click()`);
      for (let i = 0; i < 40 && !holdUse; i++) await sleep(25);
      holdUse({ ok: true, cacheMissCodex: true });
      await waitFor(p, `document.querySelector('#acct-list .acctrow[data-id=d2d2d2d2]').dataset.active==='1'`);
      const rcAfterFast = await evaluate(p, `document.querySelector('#acct-list .acctrow[data-id=d1d1d1d1] .acctcredits').textContent`);
      assert.ok(rcAfterFast.includes(s.rc1) && !rcAfterFast.toLowerCase().includes(s.rcBad), `fast-view cache_miss must preserve prior reset credit, got: ${rcAfterFast}`);

      // Push refreshed view from host background probe -> UI updates to 2 reset credits
      const refreshed = {
        ...view,
        codex: {
          ...view.codex,
          items: view.codex.items.map((i) => i.id === 'd1d1d1d1'
            ? { ...i, reset_credits: { status: 'ok', count: 2, credits: [{ id: 'rc1', expires_at: EXP2 }, { id: 'rc2', expires_at: EXP2 + 86400 }], nearest_expires_at: EXP2 } }
            : i),
        },
      };
      await pushSend({ t: 'acct_view', view: refreshed });
      await waitFor(p, `document.querySelector('#acct-list .acctrow[data-id=d1d1d1d1] .acctcredits').textContent.includes(${JSON.stringify(s.rc2)})`);

      // Geometry & console check
      const geom = await evaluate(p, `(()=>{const e=document.getElementById('set-accts');const bs=[...e.querySelectorAll('button')].filter(b=>b.getClientRects().length).map(b=>b.getBoundingClientRect().height);return {overflow:e.scrollWidth>e.clientWidth+1,min:Math.min(...bs)}})()`);
      assert.equal(geom.overflow, false, JSON.stringify(geom));
      assert.ok(geom.min >= 44, JSON.stringify(geom));
      assert.deepEqual(p.problems.filter((x) => !/favicon/.test(x)), [], 'console errors');
    } finally {
      await p.dispose();
    }
  }
} finally {
  await B.close(); await fake.stop(); await web.stop();
}
console.log('p0322-switch-pending PASS: switch/rename/delete/add instant pending (<100ms), deduped, failure recovery, >=44px, 0 console errors');
