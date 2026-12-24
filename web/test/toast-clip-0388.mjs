// 0388 (chairman 12-03 11:22「为什么这个弹窗提醒下面不是圆角的」): a notice inside the reply card had its lower edge cut square
// against the reply bar — the notice stack (#reply-notices, its own scroll box) shrank below the 20px-padded notice whenever the
// reply text was long. The real paired page (fakehost.mjs) in Playwright Chromium and WebKit, 390×844 / 1440×900 / 390×600,
// light and dark, a long reply on the card. Every notice kind, in the card and on a page (Settings):
//   toast · toast with a button (「已清空文字 / 撤销」) · media toast · command notice · approval grant (#elev-grant) ·
//   e-stop · share hand-off · grant bar
// For each one:
//   clip     getBoundingClientRect lies wholly inside every clipping ancestor (overflow ≠ visible) and the viewport
//   paint    hit tests just inside the four edges land on the notice (nothing above it, nothing cut away)
//   radius   all four corner radii are > 0 and the outer corner point is NOT the notice (the rounding is really drawn)
//   gap      in the card: ≥ 8px to the reply bar below, ≥ 4px to the reply text above
//   lift     a #toast the card cannot hold whole (390×500 ≈ keyboard open) shows as the centred over-card result, clear of
//            the composer; a persistent banner there is reported as "room" (the stack scrolls) — it is never cut silently
//   AJ_PLAYWRIGHT_MODULE=…/playwright/index.mjs node web/test/toast-clip-0388.mjs
//   TOAST0388_OUT=<dir>       screenshots + geometry.json (default reports/qa/toast-clip-0388)
//   TOAST0388_PUBLIC=<dir>    serve another public/ (the pre-fix build for "before" shots; checks are recorded, not asserted)
//   TOAST0388_ENGINES=chromium,webkit   TOAST0388_ONLY=<regex over the case tag>
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {mkdirSync, writeFileSync} from 'node:fs';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {retryWebkitKeygen} from './webkit-keygen.mjs';
import {guardPlaywright} from './owner-shot-guard.mjs';

const pw = guardPlaywright(createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE || '/tmp/aj-webmcp-playwright/node_modules/playwright'));
const out = process.env.TOAST0388_OUT || 'reports/qa/toast-clip-0388';
const before = !!process.env.TOAST0388_PUBLIC;
const engines = (process.env.TOAST0388_ENGINES || 'chromium,webkit').split(',');
const only = process.env.TOAST0388_ONLY ? new RegExp(process.env.TOAST0388_ONLY) : null;
mkdirSync(out, {recursive: true});
const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Mobile/15E148 Safari/604.1';
const web = await startWebServer({port: 0, relayCsp: 'ws://127.0.0.1:*', ...(before ? {publicDir: process.env.TOAST0388_PUBLIC} : {})});
const fake = await startFakeHost();
const REPLY = ['好的，这次按上次的做法来：', '',
  ...Array.from({length: 14}, (_, i) => `- **第 ${i + 1} 步**：先找原始出处并核对事实，再整理成稿，逐页看一遍后再给您确认。`),
  '', '做好后 PDF 和每页的缩略总图发给您。'].join('\n');

// One measurement of the notice `sel` (and its placement). Runs in the page.
const MEASURE = (sel) => {
  const n = document.querySelector(sel);
  if (!n || n.hidden || !n.getClientRects().length) return {missing: true};
  const r = n.getBoundingClientRect(), cs = getComputedStyle(n);
  // every ancestor that clips: overflow other than visible, up to the containing chain (a fixed box escapes non-transformed ones)
  const clips = [];
  let fixed = cs.position === 'fixed';
  for (let a = n.parentElement; a && a !== document.documentElement; a = a.parentElement) {
    const s = getComputedStyle(a);
    const contains = s.transform !== 'none' || s.filter !== 'none' || /paint|layout|strict|content/.test(s.contain);
    if (fixed && !contains) continue;
    if (fixed && contains) fixed = s.position === 'fixed';
    if (s.overflowX !== 'visible' || s.overflowY !== 'visible') {
      const b = a.getBoundingClientRect(), bl = parseFloat(s.borderLeftWidth) || 0, bt = parseFloat(s.borderTopWidth) || 0;
      clips.push({who: a.id || a.className.split(' ')[0] || a.tagName, top: b.top + bt, left: b.left + bl, right: b.left + bl + a.clientWidth, bottom: b.top + bt + a.clientHeight});
    }
  }
  clips.push({who: 'viewport', top: 0, left: 0, right: innerWidth, bottom: innerHeight});
  const cut = clips.filter(c => r.top < c.top - 1 || r.left < c.left - 1 || r.right > c.right + 1 || r.bottom > c.bottom + 1)
    .map(c => ({who: c.who, top: +(c.top - r.top).toFixed(1), bottom: +(r.bottom - c.bottom).toFixed(1), left: +(c.left - r.left).toFixed(1), right: +(r.right - c.right).toFixed(1)}));
  const radii = ['borderTopLeftRadius', 'borderTopRightRadius', 'borderBottomRightRadius', 'borderBottomLeftRadius'].map(k => parseFloat(cs[k]) || 0);
  // hit tests: toasts may be pointer-events:none — lift that while probing
  const lifted = [n, ...n.querySelectorAll('*')].map(e => [e, e.style.pointerEvents]);
  lifted.forEach(([e]) => { e.style.pointerEvents = 'auto'; });
  const R = Math.min(...radii.filter(x => x > 0), 12), inset = 2;
  const own = (x, y) => { const h = document.elementFromPoint(x, y); return !!h && (h === n || n.contains(h)); };
  const edges = {
    top: own(r.left + r.width / 2, r.top + inset), bottom: own(r.left + r.width / 2, r.bottom - inset),
    left: own(r.left + inset + 3, r.top + r.height / 2), right: own(r.right - inset, r.top + r.height / 2),
    bottomLeftCurve: own(r.left + R, r.bottom - inset), bottomRightCurve: own(r.right - R, r.bottom - inset),
  };
  const corners = {tl: own(r.left + .5, r.top + .5), tr: own(r.right - .5, r.top + .5), br: own(r.right - .5, r.bottom - .5), bl: own(r.left + .5, r.bottom - .5)};
  lifted.forEach(([e, v]) => { e.style.pointerEvents = v; });
  // gaps inside the reply card
  // where the reply text ends to the eye: the bottom of #main. Under a receipt without a button #main reaches on behind it (ui.js
  // reachBehind) and that part counts as empty only when it is: the fade ends above it, or the last line does. Otherwise: the box.
  const textEnd = () => {
    const m = slot.parentElement.querySelector(':scope>main'), end = m.getBoundingClientRect().bottom, cs = getComputedStyle(m), reach = -parseFloat(cs.marginBottom) || 0;
    if (reach <= 0) return end;
    const fade = (cs.maskImage || cs.webkitMaskImage || '').match(/(-?[\d.]+)px[^p]*$/), last = document.querySelector('#words')?.lastElementChild?.getBoundingClientRect();
    const empty = m.closest('.rm').classList.contains('more') ? !!fade && Math.abs(Math.abs(+fade[1]) - reach) < .6 : !!last && last.bottom <= end - reach + .5;
    return empty ? end - reach : end;
  };
  let gap = null;
  const slot = n.closest('#reply-notices');
  if (slot) {
    const bar = document.getElementById('rmbar')?.getBoundingClientRect(), main = slot.parentElement.querySelector(':scope>main')?.getBoundingClientRect();
    gap = {toBar: bar ? +(bar.top - r.bottom).toFixed(1) : null, fromText: main ? +(r.top - textEnd()).toFixed(1) : null,
      slotScroll: slot.scrollHeight - slot.clientHeight,
      room: +(slot.clientHeight - parseFloat(getComputedStyle(slot).paddingTop) - parseFloat(getComputedStyle(slot).paddingBottom)).toFixed(1)};
  }
  // a notice outside the card (page result / lifted over-card result) keeps clear of the composer (#556)
  const covers = slot ? [] : ['tools', 'input'].map(id => document.getElementById(id)).filter(e => e && !e.closest('[hidden]') && e.getClientRects().length && !e.closest('#settings'))
    .filter(e => { const q = e.getBoundingClientRect(); return r.left < q.right && r.right > q.left && r.top < q.bottom && r.bottom > q.top; }).map(e => e.id);
  return {where: slot ? 'card' : (n.closest('.page-notices') ? 'page' : n.parentElement?.id || n.parentElement?.tagName),
    rect: {top: +r.top.toFixed(1), bottom: +r.bottom.toFixed(1), left: +r.left.toFixed(1), right: +r.right.toFixed(1), h: +r.height.toFixed(1)},
    position: cs.position, lifted: n.classList.contains('over-dlg') && !n.closest('.page-notices'), covers, radii, cut, edges, corners, gap};
};

const CASES = [
  {name: 'toast', sel: '#toast', show: `m.notify({kind:'warn',shape:'rect',ms:600000,text:'备份检查已完成，请看一下结果。'})`},
  {name: 'toast-act', sel: '#toast', show: `m.notify({kind:'confirm',ms:600000,text:'已清空文字',actions:[{label:'撤销',fn:()=>{}}]})`},
  {name: 'toast-media', sel: '#toast', show: `(()=>{const c=document.createElement('canvas');c.width=44;c.height=64;const g=c.getContext('2d');g.fillStyle='#4f7a6c';g.fillRect(0,0,44,64);
     const img=new Image();img.src=c.toDataURL();return m.notify({kind:'info',shape:'rect',ms:600000,text:'已截取这一页',media:img,actions:[{label:'发送',fn:()=>{}},{label:'保存',fn:()=>{}}]})})()`},
  {name: 'command', sel: '#toast', show: 'm.notify({kind:\'info\',shape:\'rect\',ms:600000,text:\'请在电脑上运行 `agentj doctor` 再试一次\'})'},
  {name: 'estop', sel: '#estop-banner', show: `(()=>{const b=document.getElementById('estop-banner');b.hidden=false;return 1})()`},
  {name: 'share', sel: '#share-notice', show: `(()=>{const b=document.getElementById('share-notice');document.getElementById('share-status').textContent='收到一张分享的截图';document.getElementById('share-paste').hidden=false;b.hidden=false;return 1})()`},
  {name: 'grant-bar', sel: '#grant-bar', show: `(()=>{const b=document.getElementById('grant-bar');document.getElementById('grant-text').textContent='10 分钟内同类操作不再询问';b.hidden=false;return 1})()`},
  {name: 'elev-grant', sel: '#elev-grant', host: {t: 'elev_grants', items: [{g: '0123456789abcdef', exe: 'gzip', fmt: 'gzip -c -d', dev: 'x', left: 600}]}},
];
const PAGE = [
  {name: 'page-toast', sel: '#toast', show: `m.notify({kind:'warn',shape:'rect',ms:600000,text:'邮箱地址格式不对，请再检查一下。'})`},
  {name: 'page-toast-act', sel: '#toast', show: `m.notify({kind:'confirm',ms:600000,text:'已清空文字',actions:[{label:'撤销',fn:()=>{}}]})`},
  {name: 'page-command', sel: '#toast', show: 'm.notify({kind:\'info\',shape:\'rect\',ms:600000,text:\'请在电脑上运行 `agentj doctor` 再试一次\'})'},
];
const hideAll = `(()=>{import('./js/ui.js').then(m=>m.toastOff?.());for(const id of ['estop-banner','share-notice','grant-bar','elev-grant']){const e=document.getElementById(id);if(e)e.hidden=true}
  const t=document.getElementById('toast');t.classList.remove('on');return 1})()`;

const rows = [], fails = [];
const record = (tag, g, persistent = false) => {
  const problems = [];
  // a persistent banner in a card shorter than the banner itself (keyboard open): it cannot be whole in the card; the stack
  // scrolls so it stays reachable — recorded as no-room, not hidden. A #toast never lands here: it lifts over the card.
  if (!g.missing && persistent && g.gap && g.gap.room + .5 < g.rect.h) {
    g.noRoom = true;
    if (!(g.gap.slotScroll > 0)) problems.push(`no room and the stack does not scroll ${JSON.stringify(g.gap)}`);
    rows.push({tag, ...g, problems});
    if (problems.length) fails.push(`${tag}: ${problems.join('; ')}`);
    console.log(`${problems.length ? 'FAIL' : 'room'} ${tag} — card room ${g.gap.room}px < banner ${g.rect.h}px, stack scrolls ${g.gap.slotScroll}px`);
    return;
  }
  if (g.missing) problems.push('not shown');
  else {
    if (g.covers?.length) problems.push(`covers ${g.covers}`);
    if (g.cut.length) problems.push(`clipped ${JSON.stringify(g.cut)}`);
    for (const [k, v] of Object.entries(g.edges)) if (!v) problems.push(`edge ${k} not painted`);
    if (g.radii.some(x => x <= 0)) problems.push(`radius ${g.radii}`);
    for (const [k, v] of Object.entries(g.corners)) if (v) problems.push(`corner ${k} square`);
    if (g.gap) {
      if (g.gap.toBar !== null && g.gap.toBar < 7.5) problems.push(`gap to reply bar ${g.gap.toBar}`);
      if (g.gap.fromText !== null && g.gap.fromText < 3.5) problems.push(`gap from reply text ${g.gap.fromText}`);
    }
  }
  rows.push({tag, ...g, problems});
  if (problems.length) fails.push(`${tag}: ${problems.join('; ')}`);
  console.log(`${problems.length ? 'FAIL' : 'ok  '} ${tag}${problems.length ? ' — ' + problems.join('; ') : ''}`);
};

try {
  for (const engine of engines) {
    const B = engine === 'webkit' ? await pw.webkit.launch() : await pw.chromium.launch({executablePath: process.env.CHROMIUM || '/usr/bin/chromium'});
    try {
      for (const [w, h] of (process.env.TOAST0388_SIZES || '390x844,1440x900,390x600,390x500').split(',').map(x => x.split('x').map(Number))) for (const scheme of ['light', 'dark']) {
        const base = `${engine}-${w}x${h}-${scheme}`;
        if (only && !CASES.concat(PAGE, [{name: 'stacked'}]).some(c => only.test(`${base}-${c.name}`))) continue;
        const phone = w === 390;
        const ctx = await B.newContext({viewport: {width: w, height: h}, colorScheme: scheme, locale: 'zh-CN', deviceScaleFactor: 2,
          ...(engine === 'webkit' && phone ? {isMobile: true, hasTouch: true, userAgent: IPHONE} : {hasTouch: phone})});
        if (engine === 'webkit') await retryWebkitKeygen(ctx);
        const p = await ctx.newPage(), errors = [];
        p.on('pageerror', (e) => errors.push(e.message));
        fake.reset(); fake.setUp(true); fake.st.prefs = {appearance: {language: 'zh', theme: scheme}};
        await p.goto(fake.newPairing(web.url.replace('127.0.0.1', 'localhost') + '?lang=zh'));
        await p.waitForFunction(() => window.__ajState === 'awaiting-approval'); await fake.approve();
        await p.waitForFunction(() => window.__ajState === 'ready');
        await fake.send({t: 'status', s: 'idle', agent: 'claude', name: 'Agent J'});
        await p.evaluate(() => { document.getElementById('phone-env-dismiss')?.click(); document.getElementById('a2hs-ok')?.click(); });
        const dev = await p.evaluate(() => import('./js/api.js').then(m => m.myDeviceId()));
        await fake.addTurn({k: 'phone', dev, text: '上次做 PDF 的技能，是 speech deck 对吧'}, REPLY);
        await p.waitForFunction(() => document.getElementById('pg')?.textContent === '1 / 1');
        await p.waitForTimeout(400);
        for (const c of CASES) {
          const tag = `${base}-${c.name}`;
          if (only && !only.test(tag)) continue;
          await p.evaluate(hideAll); await p.waitForTimeout(150);
          if (c.host) await fake.send(c.host); else await p.evaluate(`import('./js/ui.js').then(m=>{${c.show};return 1})`);
          await p.waitForTimeout(450);
          record(tag, await p.evaluate(MEASURE, c.sel), c.sel !== '#toast');
          await p.screenshot({path: `${out}/${tag}.png`});
        }
        // P440 guard: everything at once overflows the card — the reply bar stays whole inside the card, the stack scrolls,
        // and each notice scrolled into view (cardplace slotShow) is whole and rounded
        {
          const tag = `${base}-stacked`;
          if (!only || only.test(tag)) {
            await p.evaluate(hideAll); await p.waitForTimeout(150);
            for (const c of CASES) if (c.name !== 'toast' && c.name !== 'toast-media' && c.name !== 'command') {
              if (c.host) await fake.send(c.host); else await p.evaluate(`import('./js/ui.js').then(m=>{${c.show};return 1})`);
            }
            await p.waitForTimeout(450);
            const bar = await p.evaluate(() => { const b = document.getElementById('rmbar').getBoundingClientRect(), rm = document.getElementById('rmbar').closest('.rm').getBoundingClientRect(), s = document.getElementById('reply-notices');
              return {inside: b.top >= rm.top - .5 && b.bottom <= rm.bottom + .5 && b.height > 30, scroll: s.scrollHeight - s.clientHeight, bar: [b.top, b.bottom], rm: [rm.top, rm.bottom], kids: [...s.parentElement.children].filter(k => k.getClientRects().length).map(k => [k.id || k.className.split(' ')[0] || k.tagName, Math.round(k.getBoundingClientRect().height)])}; });
            const problems = bar.inside ? [] : [`reply bar cut ${JSON.stringify(bar)}`];
            for (const sel of ['#toast', '#estop-banner', '#share-notice', '#grant-bar', '#elev-grant']) {
              await p.evaluate((q) => import('./js/cardplace.js').then(m => m.slotShow(document.querySelector(q))), sel); await p.waitForTimeout(100);
              const g = await p.evaluate(MEASURE, sel);
              if (!g.missing && g.gap && g.gap.room + .5 < g.rect.h) continue;   // no-room banner: reachable by the scroll, see record()
              if (g.missing || g.cut.length || Object.values(g.edges).some(v => !v) || Object.values(g.corners).some(v => v)) problems.push(`${sel} ${JSON.stringify({cut: g.cut, edges: g.edges, corners: g.corners})}`);
            }
            rows.push({tag, bar, problems});
            if (problems.length) fails.push(`${tag}: ${problems.join('; ')}`);
            console.log(`${problems.length ? 'FAIL' : 'ok  '} ${tag} (stack scrolls ${bar.scroll}px)${problems.length ? ' — ' + problems.join('; ') : ''}`);
            await p.screenshot({path: `${out}/${tag}.png`});
          }
        }
        // page-level: Settings owns its local result card
        await p.evaluate(hideAll);
        await p.evaluate(() => import('./js/settings.js').then(m => m.open()));
        await p.waitForTimeout(500);
        for (const c of PAGE) {
          const tag = `${base}-${c.name}`;
          if (only && !only.test(tag)) continue;
          await p.evaluate(`import('./js/ui.js').then(m=>{m.toastOff?.();${c.show};return 1})`);
          await p.waitForTimeout(450);
          record(tag, await p.evaluate(MEASURE, c.sel));
          await p.screenshot({path: `${out}/${tag}.png`});
        }
        if (errors.length) fails.push(`${base}: page errors ${errors.join(' | ')}`);
        await ctx.close();
      }
    } finally { await B.close(); }
  }
} finally {
  writeFileSync(`${out}/geometry.json`, JSON.stringify({before, rows}, null, 2) + '\n');
  await fake.close?.(); await web.close?.();
}
console.log(`${rows.length} notices measured, ${fails.length} failing${before ? ' (before: recorded only)' : ''}`);
if (!before) assert.deepEqual(fails, [], fails.join('\n'));
console.log(before ? 'RECORDED toast-clip-0388 (before)' : 'PASS toast-clip-0388');
process.exit(0);
