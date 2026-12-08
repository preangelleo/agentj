// 0.31.2 clone-guard (SPEC §3d / §5) on the real page against the local fake host (real Noise session, never the production
// relay): the relay's {"t":"host","up":false,"why":"cloned"} → after the ordinary 10 s the offline dialog (#connDlg) says
// data-state="cloned" with the §5 words in the page's language only, `agentj pair --new-host` as code with the copy button
// (a real click lands on the clipboard); {"t":"host","up":true} → 「已重新连上」 and gone; a plain {"t":"host","up":false}
// afterwards is today's 「Agent J 主机离线」. The fake relay sends no `why`, so the status frame is delivered on the page's
// own relay socket (captured before load) through session.js's own onmessage — the same entry a relay frame takes.
// zh × light / dark × 390 / 1440 (+ en 390 light / dark). Shots → $P0312_OUT (default reports/qa/p0312-clone/), no token /
// link / address bar.
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitState, waitFor, evaluate, shoot, sleep } from './browser.mjs';

const OUT = process.env.P0312_OUT || 'reports/qa/p0312-clone';
mkdirSync(OUT, { recursive: true });
const web = await startWebServer(), fake = await startFakeHost(), browser = await launch();
let checks = 0;
const check = (ok, label) => { assert.ok(ok, label); checks++; console.log('PASS', label); };
const STILL = `(()=>{const s=document.createElement('style');s.textContent='*,*::before,*::after{animation:none!important;transition:none!important;caret-color:transparent!important}';document.head.append(s);return true})()`;
const CAPTURE = `(()=>{const W=window.WebSocket;window.__p0312ws=[];window.WebSocket=class extends W{constructor(...a){super(...a);window.__p0312ws.push(this)}}})()`;
const relaySays = (m) => `(()=>{const w=window.__p0312ws.filter(w=>w.readyState===1).pop();if(!w)return false;w.onmessage(new MessageEvent('message',{data:${JSON.stringify(JSON.stringify(m))}}));return true})()`;
// the command's ink against its chip composited over the dialog square, the paragraph's opacity included (the page's own
// --code-bg is a light chip in the light theme; #connDlg is Noir in both) → WCAG contrast ratio
const CODE_CONTRAST = `(()=>{const P=s=>{let m=s.match(/rgba?\\(([^)]+)\\)/);if(m){const a=m[1].split(/[\\s,\\/]+/).filter(Boolean).map(Number);return[a[0],a[1],a[2],a[3]??1]}`
  + `m=s.match(/color\\(srgb ([^)]+)\\)/);if(m){const a=m[1].split(/[\\s\\/]+/).filter(Boolean).map(Number);return[a[0]*255,a[1]*255,a[2]*255,a[3]??1]}return null};`
  + `const over=(f,b)=>[0,1,2].map(i=>f[i]*f[3]+b[i]*(1-f[3])).concat(1);const L=c=>{const v=c.slice(0,3).map(x=>{x/=255;return x<=.03928?x/12.92:((x+.055)/1.055)**2.4});return .2126*v[0]+.7152*v[1]+.0722*v[2]};`
  + `const c=document.querySelector('#connText code'),sq=P(getComputedStyle(document.querySelector('#connDlg .sq')).backgroundColor),chip=over(P(getComputedStyle(c).backgroundColor),sq);`
  + `const ink=P(getComputedStyle(c).color),op=+getComputedStyle(document.getElementById('connText')).opacity;const fg=over([ink[0],ink[1],ink[2],ink[3]*op],chip);`
  + `const a=L(fg),b=L(chip);return Math.round((Math.max(a,b)+.05)/(Math.min(a,b)+.05)*100)/100})()`;
const shown = (st) => `(()=>{const d=document.getElementById('connDlg');return !!d&&!d.hidden&&d.dataset.state===${JSON.stringify(st)}&&d.getClientRects().length>0})()`;
const WORDS = {
  zh: { title: 'Agent J 主机离线', text: '这份 Agent J 是从另一台 Agent J 主机复制来的（比如用迁移助理整机搬过来），不能和原来那台同时使用。可以回到原来那台使用。要把这台配对为新的 Agent J 主机，请在这台打开终端（Windows 上先打开 Ubuntu，或在 PowerShell 输入 wsl），再运行 agentj pair --new-host。原来那台不再用了？可以在原来那台用「转移席位到另一台 Agent J 主机」把席位转给这台，或在原来那台打开终端（Windows 上先打开 Ubuntu，或在 PowerShell 输入 wsl），再运行 agentj service uninstall。', down: '转发服务器能连上' },
  en: { title: 'Agent J host is offline', text: 'This copy of Agent J was copied from another computer (for example by Migration Assistant) and cannot run alongside the original. You can go back to the original computer. To pair this one as a new host, open its terminal (on Windows, open Ubuntu or type wsl in PowerShell), then run agentj pair --new-host. Retiring the original? On the original, use “Move this seat to another Agent J host” to move its seat here, or open its terminal (on Windows, open Ubuntu or type wsl in PowerShell), then run agentj service uninstall.', down: 'The relay server answers' },
};

async function paired(width, theme, lang) {
  fake.reset(); fake.setUp(true); fake.st.prefs = { appearance: { language: lang } };
  const p = await newPage(browser, width, 844, theme, { allow: [web.url, fake.relay + '/'] });
  await p.send('Page.addScriptToEvaluateOnNewDocument', { source: CAPTURE });
  await navigate(p, fake.newPairing(web.url + '?lang=' + lang)); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
  await evaluate(p, `document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click();true`);
  await evaluate(p, STILL);
  await fake.say(lang === 'zh' ? '这一轮正常跑完了，您不用处理。' : 'This round finished normally; nothing to do.', 'agent');
  await sleep(300);
  return p;
}

try {
  const combos = process.env.P0312_QUICK ? [['zh', 'light', 390]]
    : [['zh', 'light', 390], ['zh', 'dark', 390], ['zh', 'light', 1440], ['zh', 'dark', 1440], ['en', 'light', 390], ['en', 'dark', 390]];
  for (const [lang, theme, width] of combos) {
    const tag = `${lang}-${theme}-${width}`, W = WORDS[lang];
    const p = await paired(width, theme, lang);
    try {
      // the computer goes away (relay: host down) and the relay knows why: a copy on another computer reported itself
      const t0 = Date.now();
      fake.setUp(false);
      await waitFor(p, `document.body.dataset.conn==='off'||document.body.hasAttribute('data-relink')`, 15000);
      check(await evaluate(p, relaySays({ t: 'host', up: false, why: 'cloned' })), `the cloned status reaches the page's relay socket ${tag}`);
      check(await evaluate(p, `window.__ajState`) === 'waiting-host', `the ordinary host-down state ${tag}`);
      check(await evaluate(p, `document.getElementById('connDlg').hidden`), `no popup in the first seconds (same timing as any outage) ${tag}`);
      await waitFor(p, shown('cloned'), 25000);
      check(Date.now() - t0 >= 9800, `popup after the usual 10 s ${tag}`);
      const d = await evaluate(p, `(()=>{const x=document.getElementById('connText'),c=x.querySelector('code'),w=c&&c.closest('.cc'),b=w&&w.querySelector('.cc-btn');`
        + `const s=document.querySelector('#connDlg .sq').getBoundingClientRect();const btn=[...document.querySelectorAll('#connRow button')].filter(b=>!b.hidden).map(b=>{const r=b.getBoundingClientRect();return{h:r.height,w:r.width}});`
        + `const br=b&&b.getBoundingClientRect();return{title:document.getElementById('connTitle').textContent,text:x.textContent,hidden:x.hidden,code:c&&c.textContent,`
        + `btnVis:!!br&&br.width>0&&br.height>0&&getComputedStyle(b).visibility!=='hidden',btnLabel:b&&b.getAttribute('aria-label'),`
        + `cx:s.x+s.width/2,cy:s.y+s.height/2,vw:innerWidth,vh:innerHeight,inside:s.left>=0&&s.right<=innerWidth&&s.top>=0&&s.bottom<=innerHeight,btn,focus:document.activeElement?.closest?.('#connDlg')?1:0}})()`);
      check(d.title === W.title, `title ${tag}: ${d.title}`);
      check(!d.hidden && d.text === W.text, `the §5 words, this language only ${tag}: ${d.text}`);
      check(!d.text.includes(W.down), `not the generic offline words ${tag}`);
      check(d.code === 'agentj pair --new-host' && d.btnVis && !!d.btnLabel, `the command is code with a visible copy button ${tag}`);
      const ratio = await evaluate(p, CODE_CONTRAST);
      check(ratio >= 4.5, `the command reads on its chip in the Noir dialog (${ratio}:1 ≥ 4.5) ${tag}`);
      check(Math.abs(d.cx - d.vw / 2) < 2 && Math.abs(d.cy - d.vh / 2) < 40 && d.inside, `centred, fully on screen ${tag}`);
      check(d.btn.length === 2 && d.btn.every((x) => x.h >= 44), `稍后 · 立即重试 stay, ≥ 44 px ${tag}`);
      check(d.focus === 0, `the popup does not take focus ${tag}`);
      writeFileSync(`${OUT}/${tag}-cloned.png`, await shoot(p));
      // one real click on the copy button → the clipboard holds exactly the command
      const r = await evaluate(p, `(()=>{const r=document.querySelector('#connText .cc-btn').getBoundingClientRect();return{x:r.x+r.width/2,y:r.y+r.height/2}})()`);
      for (const type of ['mousePressed', 'mouseReleased']) await p.send('Input.dispatchMouseEvent', { type, x: r.x, y: r.y, button: 'left', clickCount: 1 });
      await sleep(300);
      check(await evaluate(p, `navigator.clipboard.readText()`) === 'agentj pair --new-host', `the copy button copies the command ${tag}`);
      check(await evaluate(p, shown('cloned')), `copying keeps the dialog open ${tag}`);
      // the original (or a re-paired) host comes up: the reason goes with the outage
      fake.setUp(true); await waitState(p, 'ready', 15000);
      await waitFor(p, shown('up'), 3000);
      await waitFor(p, `document.getElementById('connDlg').hidden`, 4000);
      check(true, `host up → 「已重新连上」, then gone ${tag}`);
      // control: the next plain outage is today's dialog, without the copied-host words
      fake.setUp(false);
      await waitFor(p, shown('down'), 25000);
      const t2 = await evaluate(p, `document.getElementById('connText').textContent`);
      check(t2.startsWith(W.down) && !t2.includes('--new-host') && !(await evaluate(p, `!!document.querySelector('#connText code')`)), `a plain status without why = today's words ${tag}`);
      if (width === 390 && theme === 'light') writeFileSync(`${OUT}/${tag}-plain-down.png`, await shoot(p));
      fake.setUp(true); await waitState(p, 'ready', 15000);
      assert.equal(p.problems.filter((x) => !/WebSocket|ERR_|net::/i.test(x)).length, 0, 'no page errors ' + tag + ' ' + p.problems.join(' | '));
      check(p.offsite.length === 0, `nothing off-site ${tag}`);
    } finally { await p.dispose(); }
  }
  console.log(`PASS p0312-clone-guard: ${checks} checks`);
} finally { await browser.close(); await fake.stop(); await web.stop(); }
