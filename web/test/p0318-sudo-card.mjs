#!/usr/bin/env node
// 0.31.18 sudo card (chairman 12-14 13:10 screenshot, via Jarvis): on an iPhone Air the main button
// 「用 Face ID/Touch ID 填入 Agent J 主机登录密码」 ran past both edges and the step words under the buttons were cut off;
// and a card with no findable source (an ssh-started `agentj sudo`, no terminal, no turn) said 「这段指令来自外部消息」.
// Jarvis ruled (12-14, A-only): wording only — no host field, no envelope key, no admission change. A source that
// carries an external mark (role unknown_external / material_unknown, or an outside channel) keeps 「来自外部消息」; a card
// whose source simply cannot be found says only 「找不到是谁发起的」.
// The real phone page against fakehost.mjs (real Noise, own headless Chromium, never :9222; every id / key / text is
// made up). iPhone UA (so the button says Face ID/Touch ID), 420 × 912 (iPhone Air) and 390 × 844, zh / en, light / dark.
//   node web/test/p0318-sudo-card.mjs                              → after; exit 1 on any failed check
//   AJ_P0318S_PUBLIC=<base public/> P0318S_TAG=before node …p0318-sudo-card.mjs → the base build (expected red), shots too
import { mkdirSync, writeFileSync } from 'node:fs';
import { randomBytes } from 'node:crypto';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { approvalEnvelopeDigest, b64u } from '../../protocol/wire.js';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitFor, waitState, evaluate as ev, shoot, sleep, swipe } from './browser.mjs';

const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const TAG = process.env.P0318S_TAG || 'after';
const OUT = join(process.env.P0318S_OUT || join(ROOT, 'reports/qa/vr0318-ui/sudo-card'), TAG);
mkdirSync(OUT, { recursive: true });
const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*', ...(process.env.AJ_P0318S_PUBLIC ? { publicDir: process.env.AJ_P0318S_PUBLIC } : {}) });
const host = await startFakeHost(), B = await launch();
const UA = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.2 Mobile/15E148 Safari/604.1';
const results = [];
const check = (ok, what) => { results.push({ ok: !!ok, what }); console.log((ok ? 'ok   ' : 'FAIL ') + what); };
const L = (lang, zh, en) => (lang === 'zh' ? zh : en);
const CMD = "/bin/sh -c 'rm -rf /tmp/course-sandbox-escape-check && rm -f /etc/sudoers.d/course-sandbox-test'";

// The host's own default when no source can be found (approval_review.envelope, `if not source:`) — field for field.
const NO_SOURCE = (epoch) => ({ message_id: null, root_message_id: null, session: String(epoch), channel: 'unknown', time: null, sender: '',
  text: '找不到是谁发起的', verified: false, suspicious: true, history_outside_window: false, initiator: '主 Agent J', task_record: '', chain: [],
  root: { text: '', message_id: null, channel: 'unknown' } });
// Negative controls: genuinely external turns keep 「来自外部消息」.
const WEBHOOK = (epoch) => ({ message_id: 7, root_message_id: 7, session: String(epoch), channel: 'webhook', time: null, sender: '', text: 'Calendar tick',
  verified: false, suspicious: true, history_outside_window: false, initiator: '主 Agent J', task_record: '', chain: [], root: { text: '', message_id: 7, channel: 'webhook' } });
const MATERIAL = (epoch) => ({ ...NO_SOURCE(epoch), text: '无法核证这条外部材料是谁发起的', role: 'unknown_external', material_unknown: 'trigger_missing', material_verified: false });

async function sudoCard(lang, source, mark = '') {
  const id = randomBytes(16).toString('hex');
  const pair = await crypto.subtle.generateKey({ name: 'X25519' }, true, ['deriveBits']);
  const why = L(lang, '课程沙箱逃逸测试做完了：删除刚才临时加的 sudoers 规则和测试目录', 'Course sandbox escape test done: remove the temporary sudoers rule and test folder').replace(/^/, mark);
  const card = { t: 'elev', id, kind: 'sudo', n: randomBytes(16).toString('hex'), epk: b64u(new Uint8Array(await crypto.subtle.exportKey('raw', pair.publicKey))),
    ttl: 120, tries: 3, cmd: CMD, why, effect: L(lang, '删除临时规则', 'Removes a temporary rule'), cls: 'credentials',
    v: { has: 1, vs: b64u(randomBytes(32)) }, fa: 'Y3JlZC0x', fa_s: 'local', approval_v: 2, revision: 1, review_state: 'pending' };
  card.envelope = { v: 2, channel: host.channel, session: String(host.st.epoch), request_id: id, revision: 1, title: why, action: why, reason: why,
    details: CMD, effects: [], plan: null, cats: ['credentials'], expires_at: Math.floor(Date.now() / 1000) + 120, source,
    close_intent: true, confirmation_trigger: CMD, special: { tool: 'AdminCommand', fields_sha256: 'a'.repeat(64) } };
  card.envelope_sha256 = await approvalEnvelopeDigest(card.envelope);
  await host.send(card);
  return id;
}

// Every glyph of `sel` lies inside its own box and inside the viewport; nothing clips it (no ancestor with hidden /
// clip overflow cuts it, and once scrolled into view its last line sits above the composer).
const FITS = (sel) => `(()=>{const n=document.querySelector(${JSON.stringify(sel)});if(!n||!n.offsetWidth)return 'missing';
  n.scrollIntoView({block:'end'});const r=document.createRange();r.selectNodeContents(n);const t=r.getBoundingClientRect(),b=n.getBoundingClientRect();
  if(t.left<b.left-1||t.right>b.right+1)return 'text '+Math.round(t.left)+'..'+Math.round(t.right)+' box '+Math.round(b.left)+'..'+Math.round(b.right);
  if(t.left<-1||t.right>innerWidth+1)return 'off-screen x '+Math.round(t.left)+'..'+Math.round(t.right);
  for(let a=n.parentElement;a;a=a.parentElement){const s=getComputedStyle(a);if(/hidden|clip|auto|scroll/.test(s.overflowX+s.overflowY)){const c=a.getBoundingClientRect();
    if(t.top<c.top-1||t.bottom>c.bottom+1||t.left<c.left-1||t.right>c.right+1)return 'clipped by '+(a.id||a.className)+' '+Math.round(t.top)+'..'+Math.round(t.bottom)+' in '+Math.round(c.top)+'..'+Math.round(c.bottom);}}
  const hit=document.elementFromPoint(Math.min(innerWidth-2,Math.max(1,t.left+4)),t.bottom-4);if(hit&&!n.contains(hit)&&!hit.contains(n))return 'covered by '+(hit.id||hit.className);
  return 'ok'})()`;

try {
  for (const [w, h] of (process.env.P0318S_SIZES ? JSON.parse(process.env.P0318S_SIZES) : [[420, 912], [390, 844], [420, 780]])) for (const lang of ['zh', 'en']) for (const theme of ['light', 'dark']) {
    host.reset();
    host.st.prefs = { appearance: { language: lang, theme }, voice: { speak_replies: false, wake_enabled: false } };
    const page = await newPage(B, w, h, theme, { ua: UA, touch: true, allow: [web.url, host.relay + '/'] });
    const tag = `${lang} ${w} ${theme}`;
    try {
      await navigate(page, host.newPairing(web.url + '?lang=' + lang));
      await waitState(page, 'awaiting-approval'); await host.approve(); await waitState(page, 'ready');
      await host.send({ t: 'status', s: 'idle', name: 'Agent J' });
      await ev(page, "for (const id of ['phone-env-dismiss','a2hs-ok','confirm-no']) {const b=document.getElementById(id); if (b?.offsetParent) b.click()}");
      // 1 · no findable source (the chairman's M5 card)
      let prev = await sudoCard(lang, NO_SOURCE(host.st.epoch));
      await waitFor(page, "document.querySelector('#elev-run-main')?.offsetWidth>0 || document.querySelector('#elev .special-allow541')?.offsetWidth>0");
      if (await ev(page, "!(document.querySelector('#elev .special-allow541')?.offsetWidth>0)")) await ev(page, "document.getElementById('elev-run-main')?.click()");
      await waitFor(page, "document.querySelector('#elev .special-allow541')?.offsetWidth>0 && document.querySelector('#elev .auth-warn541')?.offsetWidth>0");
      await sleep(300);
      const label = await ev(page, "document.querySelector('#elev .special-allow541').textContent");
      check(/Face ID\/Touch ID/.test(label), `${tag} main button names Face ID/Touch ID (${label})`);
      const btn = await ev(page, FITS('#elev .special-allow541'));
      // zh breaks only at the spaces around 「填入」, never inside a word (「填 / 入」)
      if (lang === 'zh') { const ln = await ev(page, `(()=>{const b=document.querySelector('#elev .special-allow541'),r=document.createRange(),t=b.firstChild;const out=[];let y=null,cur='';
        for(let i=0;i<t.length;i++){r.setStart(t,i);r.setEnd(t,i+1);const top=Math.round(r.getBoundingClientRect().top);if(y!==null&&top>y+4){out.push(cur);cur='';}y=top;cur+=t.data[i];}out.push(cur);return out.map(x=>x.trim()).join('|')})()`);
        check(!/填\|入/.test(ln), `${tag} main button lines break at a word boundary (${ln})`); }
      check(btn === 'ok', `${tag} main button words stay inside the button: ${btn}`);
      const warn = await ev(page, "document.querySelector('#elev .auth-warn541').textContent");
      check(warn === L(lang, '找不到是谁发起的', 'Cannot verify who started this'), `${tag} no-source warning says only that the source can't be found (${warn})`);
      check(!/外部消息|external/i.test(await ev(page, "document.querySelector('#elev .special-main541').innerText")), `${tag} no-source card never says 外部消息 / external`);
      const meta0 = await ev(page, "document.querySelector('#elev .auth-meta541').textContent");
      check(!meta0.includes(L(lang, '你', 'You')), `${tag} no-source source box is not 你 (${meta0})`);
      await ev(page, "document.querySelector('#elev .auth-warn541').scrollIntoView({block:'start'})");
      writeFileSync(join(OUT, `sudo-${lang}-${w}x${h}-${theme}-top.png`), await shoot(page));
      // a finger (not scrollIntoView) reaches the words under the buttons from the card's first screen
      await ev(page, "document.querySelector('#elev .special-main541').scrollIntoView({block:'start'})");
      for (let i = 0; i < 4; i++) await swipe(page, w / 2, h * 0.7, w / 2, h * 0.25);
      await sleep(400);
      const reach = await ev(page, `(()=>{const n=document.querySelector('#elev .auth-action541'),r=document.createRange();r.selectNodeContents(n);const t=r.getBoundingClientRect();
        const c=document.querySelector('.composer,#composer,#bar')?.getBoundingClientRect();const limit=c&&c.top>0?c.top:innerHeight;return t.bottom<=limit+1&&t.top>=0?'ok':'words '+Math.round(t.top)+'..'+Math.round(t.bottom)+' limit '+Math.round(limit)})()`);
      check(reach === 'ok', `${tag} a swipe brings the whole step words above the composer: ${reach}`);
      writeFileSync(join(OUT, `sudo-${lang}-${w}x${h}-${theme}-swiped.png`), await shoot(page));
      const gap = await ev(page, "(()=>{const b=document.querySelector('#elev .special-buttons541').getBoundingClientRect(),r=document.createRange();r.selectNodeContents(document.querySelector('#elev .auth-action541'));return Math.round(r.getClientRects()[0].top-b.bottom)})()");
      check(gap >= 12, `${tag} the step words keep a margin under the button row (${gap}px)`);
      const words = await ev(page, FITS('#elev .auth-action541'));
      check(words === 'ok', `${tag} step words under the buttons are whole: ${words}`);
      writeFileSync(join(OUT, `sudo-${lang}-${w}x${h}-${theme}-bottom.png`), await shoot(page));
      // 2 · negative controls: genuinely external sources keep 「来自外部消息」
      for (const [name, src] of [['webhook', WEBHOOK], ['material', MATERIAL]]) {
        await ev(page, "document.getElementById('elev-deny')?.click()");
        await sleep(200); await host.send({ t: 'elev_done', id: prev, result: 'denied' });
        await waitFor(page, "!(document.querySelector('#elev .special-allow541')?.offsetWidth>0)");
        const mark = `[${name}] `;
        const id = prev = await sudoCard(lang, src(host.st.epoch), mark);
        await waitFor(page, `document.querySelector('#elev-run-main')?.offsetWidth>0 || document.querySelector('#elev-title')?.textContent.startsWith(${JSON.stringify(mark)})`);
        if (!(await ev(page, `document.querySelector('#elev-title')?.textContent.startsWith(${JSON.stringify(mark)})&&document.querySelector('#elev .special-allow541')?.offsetWidth>0`))) await ev(page, "document.getElementById('elev-run-main')?.click()");
        await waitFor(page, `document.querySelector('#elev-title')?.textContent.startsWith(${JSON.stringify(mark)}) && document.querySelector('#elev .auth-warn541')?.offsetWidth>0`);
        await sleep(200);
        const ext = await ev(page, "document.querySelector('#elev .auth-warn541').textContent");
        const meta = await ev(page, "document.querySelector('#elev .auth-meta541').textContent");
        check(!meta.includes(L(lang, '你', 'You')) && meta.includes(L(lang, '外部消息', 'External message')), `${tag} ${name} source is 外部消息 in the source box, never 你 (${meta})`);
        check(ext === L(lang, '找不到是谁发起的 · 这段指令来自外部消息', ext) && /外部消息|external/i.test(ext), `${tag} ${name} source keeps the external warning (${ext}) [${id.slice(0, 6)}]`);
        if (name === 'webhook' && w === 420 && theme === 'light') { await ev(page, "document.querySelectorAll('.toast,#toast').forEach(n=>n.style.visibility='hidden')"); await sleep(300); await ev(page, "document.querySelector('#elev .auth-warn541').scrollIntoView({block:'start'})"); writeFileSync(join(OUT, `sudo-${lang}-${w}-external-top.png`), await shoot(page)); }
      }
      console.log('done', tag);
    } catch (e) { check(false, `${tag} ${e?.message || e}`); } finally { await page.dispose(); }
  }
} finally { await B.close(); await host.stop(); await web.stop(); }
writeFileSync(join(OUT, 'results.json'), JSON.stringify(results, null, 1));
const bad = results.filter((r) => !r.ok);
console.log(bad.length ? `FAIL ${bad.length}/${results.length}` : `PASS ${results.length}`);
process.exit(bad.length ? 1 : 0);
