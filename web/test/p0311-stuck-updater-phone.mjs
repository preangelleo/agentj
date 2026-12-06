// 0.31.1 (0311) the stuck-updater line (js/stuck-updater-hint.js) — e2e on the real page against the local fake host (real
// Noise), own headless Chromium (never :9222). Synthetic data only: no account, key, token or address.
// Per combo (zh × light/dark × 390/1440, en × light 390 / dark 1440), Linux host on 0.30.51:
//   1 nothing loaded that failed → no line
//   2 the host's own 「自动升级未完成」 notice, then an ordinary page → ONE line in the chat's banner stack, folded (Jarvis 12-05:
//     at 390 px the open card covered the reply): one row ≤ 72 px (short sentence, aria-expanded=false, ≥ 44 px) and the reply's
//     last line still inside the reading area; a tap unfolds it: the sentence, the website's fixed command (one line, copy ⧉
//     ≥ 44 px), the manual link (noopener), ✕ ≥ 44 px; no horizontal overflow
//   3 Esc closes it, remembered for that failure page ({v, id}); a redraw keeps it closed
//   4 a newer failure page brings it back, folded again; a click on copy copies exactly the line, nothing is sent; ✕ closes it
//   5 0.30.65 + the old-updater card (install_artifact_changed) on screen → the line steps aside; the next page shows it
//   6 the host says macos → no line; the host comes back on 0.30.69 → no line
// P0311_BEFORE=1 (the base tree, without the module): step 2 only, the same screen, for the before / after shots.
// Shots → P0311_OUT (reports/qa/0311-old-updater-guidance/shots): <before|after|after-open>-<lang>-<w>-<theme>.png (after = folded)
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitFor, waitState, evaluate, shoot, sleep, rect } from './browser.mjs';

const OUT = process.env.P0311_OUT || 'reports/qa/0311-old-updater-guidance/shots', BEFORE = process.env.P0311_BEFORE === '1';
const FIX = "curl --proto '=https' --tlsv1.2 -fsSL https://agentj.app/install-assistant.sh | sh -s -- --upgrade-only --repair-index";
const GUIDE = 'https://agentj.app/docs/manual/#upgrade-keeps-failing';
const PHONE_UA = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1';
// what a 0.30.51 host writes (auto_update.notice; humane update.auto_rollback; the 0.30.58-0.30.65 /update words)
const W = {
  zh: { notice: '自动升级未完成，原因：依赖包下载失败。使用下方「修复连接」，或前往设置中的「紧急修复」。',
    rollback: 'Agent J，夜里升级没成功，已回滚到 0.30.51，原因：服务没有按时回来。',
    old: '升级到 0.30.69 没成功（已校验的安装包在安装前被改动或替换，已停止安装）；Agent J 主机仍是 0.30.65，照常可用。',
    ask: '今天的补货清单好了吗？', reply: '好了，三家供应商的报价已经对过，补货清单在下面：\n\n- A 款 200 件\n- B 款 80 件\n- C 款暂不补', text: '旧版本升级程序' },
  en: { notice: 'Automatic update did not complete (dependency download failed). Use Repair connection below, or Settings → Emergency repair.',
    rollback: "Agent J, last night's update failed; I rolled back to 0.30.51 (the service did not come back in time).",
    old: 'The upgrade to 0.30.69 did not go through (the verified package changed or was replaced before installing, so installation stopped); still on 0.30.65, working as before.',
    ask: 'Is today\'s restock list ready?', reply: 'Yes. I compared the three suppliers\' quotes; the restock list is below:\n\n- Style A 200\n- Style B 80\n- Style C not now', text: 'older updater' },
};
const SYS = { k: 'sys', text: '', repair: 'reconnect' };

export async function runP0311Stuck({ B, web, fake, out = OUT }) {
  mkdirSync(out, { recursive: true });
  let checks = 0;
  const fails = [];
  const check = (ok, label) => { if (!ok) fails.push(label); else checks++; };
  const PAGE = web.url.replace('127.0.0.1', 'localhost');
  const combos = BEFORE ? [['zh', 'light', 390], ['zh', 'dark', 390], ['zh', 'light', 1440], ['zh', 'dark', 1440]]
    : [['zh', 'light', 390], ['zh', 'dark', 390], ['zh', 'light', 1440], ['zh', 'dark', 1440], ['en', 'light', 390], ['en', 'dark', 1440]];
  for (const [lang, theme, w] of combos) {
    const s = W[lang], tag = `${lang}-${w}-${theme}`, h = w === 390 ? 844 : 900;
    fake.reset(); fake.setUp(true);
    fake.st.prefs = { appearance: { language: lang, theme }, voice: { speak_replies: false } }; fake.st.autoReply = false;
    fake.st.version = '0.30.51'; fake.st.platform = 'linux';
    const p = await newPage(B, w, h, theme, { touch: false, allow: [web.url, PAGE, fake.relay + '/'] });
    const line = () => evaluate(p, `(()=>{const b=document.getElementById('stuck-updater');if(!b)return {exists:false,shown:false};
      const r=b.getBoundingClientRect(),code=b.querySelector('pre code'),cp=b.querySelector('.cc-btn'),a=b.querySelector('a'),x=b.querySelector('.setup-banner__x');
      const q=e=>{const z=e&&e.getBoundingClientRect();return z?{w:Math.round(z.width),h:Math.round(z.height),top:Math.round(z.top),bottom:Math.round(z.bottom),left:Math.round(z.left),right:Math.round(z.right)}:null};
      const cs=getComputedStyle(b),pre=b.querySelector('pre'),op=b.querySelector('.setup-banner__open'),bd=b.querySelector('.setup-banner__body');
      const mn=document.getElementById('main').getBoundingClientRect(),ws=[...document.querySelectorAll('#words li, #words p')].filter(e=>e.textContent.trim()),lw=ws[ws.length-1];
      return {exists:true,shown:!b.hidden&&r.height>0,inStack:b.parentElement&&b.parentElement.id,text:(b.querySelector('.setup-banner__text')||{}).textContent,
        code:code&&code.textContent,codeLines:code?Math.round(code.getBoundingClientRect().height/parseFloat(getComputedStyle(code).lineHeight)):0,
        copy:q(cp),copyLabel:cp&&cp.getAttribute('aria-label'),link:a&&{href:a.href,rel:a.rel,target:a.target,text:a.textContent,box:q(a)},x:q(x),xLabel:x&&x.getAttribute('aria-label'),
        box:q(b),bg:cs.backgroundColor,fg:cs.color,preBg:pre&&getComputedStyle(pre).backgroundColor,codeFg:code&&getComputedStyle(code).color,
        vh:innerHeight,over:document.documentElement.scrollWidth>innerWidth+1,cards:document.querySelectorAll('#stuck-updater').length,
        oldCard:!!document.querySelector('#cmdx:not([hidden]) [data-old-updater-fix]'),
        folded:!!op&&op.getAttribute('aria-expanded')==='false'&&!!bd&&bd.hidden,open:q(op),openText:op&&op.textContent,
        lastWord:lw&&lw.textContent,lastBottom:lw?Math.round(lw.getBoundingClientRect().bottom):null,mainBottom:Math.round(mn.bottom)}})()`);
    const unfold = async () => { await evaluate(p, `document.querySelector('#stuck-updater .setup-banner__open').click(); true`); await sleep(250); };
    const save = async (name) => writeFileSync(resolve(out, `${name}-${tag}.png`), await shoot(p, ''));
    try {
      if (w === 390) await p.send('Emulation.setUserAgentOverride', { userAgent: PHONE_UA });
      await navigate(p, fake.newPairing(PAGE + '?lang=' + lang)); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
      await evaluate(p, `import('./js/settings.js').then(m=>{m.applyThemeLocal('${theme}');return true})`);
      await evaluate(p, `if(!document.getElementById('a2hs').hidden)document.getElementById('a2hs-ok').click(); document.getElementById('phone-env-dismiss')?.click(); true`);
      await evaluate(p, `(()=>{window.__cc=[];const c=navigator.clipboard;const w=c.writeText.bind(c);c.writeText=async(t)=>{window.__cc.push(t);return w(t)};return true})()`);
      const says0 = fake.st.says.length;
      // ---- 1
      await fake.addTurn({ k: 'phone', dev: null, text: s.ask }, s.reply, 'done'); await sleep(600);
      const a = await line();
      check(!a.shown, '1 no failure loaded → no line ' + tag + JSON.stringify(a));
      // ---- 2
      const f1 = await fake.addTurn(SYS, s.notice, 'done');
      await fake.addTurn({ k: 'phone', dev: null, text: s.ask }, s.reply, 'done');
      await sleep(900);
      if (BEFORE) {
        check(!(await line()).shown, 'before: no line on the base tree ' + tag);
        await save('before');
      } else {
        await waitFor(p, `!!document.getElementById('stuck-updater') && !document.getElementById('stuck-updater').hidden`, 6000).catch((e) => fails.push('2 the line never showed ' + tag + ' ' + e.message));
        let b = await line();
        check(b.shown && b.cards === 1 && b.inStack === 'reply-notices', '2 one line in the banner stack ' + tag + JSON.stringify(b));
        check(b.folded && b.open && b.open.h >= 44 && b.box.h <= 72 && !!b.openText, '2 folded: one row ≤ 72 px ' + tag + JSON.stringify([b.folded, b.box, b.open, b.openText]));
        check(b.lastWord && b.lastWord.includes(s.reply.split('- ').pop()) && b.lastBottom <= b.mainBottom + 1, '2 folded: the reply\'s last line still in the reading area ' + tag + JSON.stringify([b.lastWord, b.lastBottom, b.mainBottom]));
        check(!b.over, '2 folded: no horizontal overflow ' + tag);
        await save('after');
        await unfold();
        b = await line();
        check(b.shown && !b.folded, '2 a tap unfolds it ' + tag + JSON.stringify([b.folded, b.box]));
        check(b.text && b.text.includes(s.text), '2 the sentence in the page language ' + tag + JSON.stringify(b.text));
        check(b.code === FIX && b.codeLines === 1, '2 the website\'s fixed line, one line ' + tag + JSON.stringify([b.code, b.codeLines]));
        check(b.copy && b.copy.w >= 44 && b.copy.h >= 44 && b.x && b.x.w >= 44 && b.x.h >= 44, '2 copy and ✕ ≥ 44 px ' + tag + JSON.stringify([b.copy, b.x]));
        check(b.link && b.link.href === GUIDE && /noopener/.test(b.link.rel) && b.link.target === '_blank' && b.link.box.h >= 44, '2 the manual link, noopener ' + tag + JSON.stringify(b.link));
        check(!!b.xLabel && !!b.copyLabel, '2 labelled controls ' + tag);
        check(!b.over, '2 no horizontal overflow ' + tag);
        check(b.box.top >= 0 && b.box.bottom <= b.vh, '2 the whole line on the first screen ' + tag + JSON.stringify(b.box));
        check(b.bg === 'rgb(44, 43, 38)' && b.fg === 'rgb(250, 249, 245)' && b.codeFg === 'rgb(250, 249, 245)', '2 Noir card, Lotion text in both themes ' + tag + JSON.stringify([b.bg, b.fg, b.codeFg, b.preBg]));
        await save('after-open');
        // ---- 3 Esc
        await evaluate(p, `document.activeElement?.blur(); true`);
        await p.send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
        await p.send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
        await sleep(300);
        const c = await line();
        const stored = JSON.parse(await evaluate(p, `localStorage.getItem('aj.stuckUpdater')`) || 'null');
        check(!c.shown && stored && stored.v === '0.30.51' && stored.id === f1.id, '3 Esc closes it, remembered for that failure page ' + tag + JSON.stringify([c.shown, stored]));
        await fake.send(fake.prefsMsg()); await fake.addTurn({ k: 'phone', dev: null, text: s.ask }, s.reply, 'done'); await sleep(600);
        check(!(await line()).shown, '3 stays closed across a redraw and a new ordinary page ' + tag);
        // ---- 4 a newer failure page
        const f2 = await fake.addTurn(SYS, s.rollback, 'done');
        await waitFor(p, `!document.getElementById('stuck-updater').hidden`, 6000).catch((e) => fails.push('4 a newer failure did not bring it back ' + tag + ' ' + e.message));
        check((await line()).folded, '4 the newer failure opens folded ' + tag);
        await unfold();
        // copy: exactly the line
        await evaluate(p, `document.querySelector('#stuck-updater .cc-btn').click(); true`);
        await waitFor(p, `window.__cc.length > 0`, 4000).catch(() => {});
        const copied = await evaluate(p, `window.__cc[window.__cc.length-1] ?? null`);
        check(copied === FIX, '4 a click on copy copies exactly the line ' + tag + JSON.stringify(copied));
        check(fake.st.says.length === says0, '4 nothing was sent to the host ' + tag);
        await evaluate(p, `document.querySelector('#stuck-updater .setup-banner__x').click(); true`); await sleep(300);
        const stored2 = JSON.parse(await evaluate(p, `localStorage.getItem('aj.stuckUpdater')`) || 'null');
        check(!(await line()).shown && stored2 && stored2.id === f2.id, '4 ✕ closes it for the newer page ' + tag + JSON.stringify(stored2));
        // ---- 5 0.30.65 + the old-updater card on screen
        fake.st.version = '0.30.65'; await fake.send(fake.prefsMsg()); await sleep(300);
        await fake.addTurn({ k: 'cmd', text: '/update' }, s.old, 'done', { cmd: 'update', kind: 'error', repair: 'reconnect', system_name: 'AgentJ' });
        await waitFor(p, `!!document.querySelector('#cmdx [data-old-updater-fix]')`, 8000).catch((e) => fails.push('5 the old-updater card never drew ' + tag + ' ' + e.message));
        await sleep(300);
        const d = await line();
        check(d.oldCard && !d.shown, '5 the old-updater card on screen → the line steps aside ' + tag + JSON.stringify(d));
        await fake.addTurn({ k: 'phone', dev: null, text: s.ask }, s.reply, 'done');
        await waitFor(p, `!document.getElementById('stuck-updater').hidden`, 6000).catch((e) => fails.push('5 the next page did not show the line ' + tag + ' ' + e.message));
        // ---- 6 macOS, then 0.30.69
        fake.st.platform = 'macos'; await fake.send(fake.prefsMsg()); await sleep(400);
        check(!(await line()).shown, '6 a macOS host → no line ' + tag);
        fake.st.platform = 'linux'; await fake.send(fake.prefsMsg()); await sleep(400);
        check((await line()).shown, '6 back on Linux → the line ' + tag);
        fake.st.version = '0.30.69'; await fake.send(fake.prefsMsg()); await sleep(400);
        check(!(await line()).shown, '6 the host on 0.30.69 → no line ' + tag);
        check(fake.st.says.length === says0, '6 nothing was ever sent to the host ' + tag);
      }
      const problems = p.problems.filter((x) => !/WebSocket|ERR_CONNECTION|net::/i.test(x));
      check(!problems.length && !p.offsite.length, 'no console errors / off-site requests ' + tag + JSON.stringify([problems.slice(0, 5), p.offsite.slice(0, 3)]));
      console.log((fails.length ? 'DONE-WITH-FAILS ' : 'PASS ') + 'p0311-stuck ' + tag);
    } catch (e) { fails.push('EXCEPTION ' + tag + ' ' + (e && e.stack || e)); }
    finally { await p.dispose(); }
  }
  fake.st.version = null; fake.st.platform = 'linux';
  console.log(`p0311-stuck${BEFORE ? ' (before)' : ''}: ${checks} checks passed, ${fails.length} failed; shots → ${out}`);
  for (const f of fails) console.log('FAIL ' + f);
  writeFileSync(resolve(out, BEFORE ? 'browser-before.json' : 'browser.json'), JSON.stringify({ checks, fails, at: new Date().toISOString() }, null, 2));
  assert.equal(fails.length, 0, fails.join('\n'));
  return checks;
}
if (process.argv[1] && import.meta.url.endsWith(process.argv[1].split('/').pop())) {
  const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*' }), fake = await startFakeHost(), B = await launch();
  try { await runP0311Stuck({ B, web, fake }); } finally { await B.close(); await fake.stop(); await web.stop(); }
}
