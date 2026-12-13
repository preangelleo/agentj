#!/usr/bin/env node
// 0317 confirmSheet buttons (chairman 12-13: 「按钮是不是应该放到 codeblock 下面，解释性文字上面，否则还要往下翻页才能点击确认或者
// 扫码」; Jarvis ruling 4: a confirmSheet that carries a code / details block and a long explanation takes the same order, a plain
// short confirmation stays). The real phone page against fakehost.mjs (real Noise, own headless Chromium, never :9222; every
// address / key / text below is made up). Scenes:
//   · fa       — controls.js signed('host_write') → policy_ready (the real call at controls.js:39): the host's long summary
//                (≥ 15 lines) + its folded 详情 (request JSON). Order: details → buttons → summary.
//   · ssh      — owner-hosts.js:53 (real component: Settings → 自有 SSH 设备 → 撤销, the growth sheet): the review rows (keys +
//                fingerprints, ≥ 15 lines) were under the words and pushed 「确认」 off the first screen. Order: buttons → words + rows.
//   · mail     — bots.js:131 shape: recipient + a long body (≥ 15 lines), no details. The body is what gets signed; order stays.
//   · cheap    — settings.js approvalSet shape: the candidate JSON + its one-line note, no details. Order stays.
//   · grow     — pkSheet (keys.js delete shape), the growth sheet. Order stays.
//   · short    — a one-line confirmation (menu unpair shape). Order stays.
// Every scene, 390 × 844 first screen, nothing scrolled: 「确认」 whole, on top, ≥ 44 px.
// 390 × 844 light / dark × zh / en + 1440 × 900 (zh light, en dark). Shots → reports/qa/p0317-confirmsheet/<tag>/ and, for the
// chairman, ~/coding/.agentj/outbox/0317-按钮上移-确认弹窗[-自有SSH设备]-<zh|en>-<before|after>.png (fa / ssh, 390 light; P0317_OUTBOX='' = none).
//   node web/test/p0317-confirmsheet.mjs                                → after, exit 1 on any failed check
//   AJ_P0317_PUBLIC=<base public/> P0317_TAG=before node …p0317-confirmsheet.mjs    → the base build (expected red), shots too
import { mkdirSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitFor, waitState, evaluate as ev, shoot, sleep } from './browser.mjs';

const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const TAG = process.env.P0317_TAG || 'after';
const OUT = join(process.env.P0317_OUT || join(ROOT, 'reports/qa/p0317-confirmsheet'), TAG);
const OUTBOX = process.env.P0317_OUTBOX ?? join(homedir(), 'coding/.agentj/outbox');
mkdirSync(OUT, { recursive: true });
if (OUTBOX) mkdirSync(OUTBOX, { recursive: true });
const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*', ...(process.env.AJ_P0317_PUBLIC ? { publicDir: process.env.AJ_P0317_PUBLIC } : {}) });
const fake = await startFakeHost(), B = await launch();
const J = JSON.stringify;
const UA = 'Mozilla/5.0 (Linux; Android 14; PJZ110) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Mobile Safari/537.36';
const results = [];
const check = (ok, what) => { results.push({ ok: !!ok, what }); console.log((ok ? 'ok   ' : 'FAIL ') + what); };
const L = (lang, zh, en) => (lang === 'zh' ? zh : en);

// ---- synthetic words
const people = (lang) => Array.from({ length: 16 }, (_, i) => L(lang, `新增：客户${i + 1} <client${i + 1}@acme-studio.cn>（只读回复）`, `Added: Client ${i + 1} <client${i + 1}@acme-studio.cn> (reply only)`));
const SUMMARY = (lang) => [L(lang, '保存邮件通道设置', 'Save mail channel settings'), ...people(lang), L(lang, '轮询间隔：10 分钟 → 5 分钟', 'Poll every: 10 min → 5 min')].join('\n');
const DETAILS = 'host_write\n' + J({ kind: 'mail_set', cfg: { address: 'demo@acme-studio.cn', poll_minutes: 5, allow: Array.from({ length: 16 }, (_, i) => `client${i + 1}@acme-studio.cn`) } }, null, 2) + '\nRequest SHA-256: ' + 'a'.repeat(64);
const BODY = (lang) => Array.from({ length: 18 }, (_, i) => L(lang, `第 ${i + 1} 段：您好，关于上周的订单，我们已经核对了发货记录和付款状态，会在两个工作日内回复您。`, `Paragraph ${i + 1}: Hello, about last week's order, we have checked the shipping record and the payment and will reply within two working days.`)).join('\n');
const CHEAP = J({ model: 'demo-small-1', threshold: 0.42, evidence: { source: 'reports/privacy-eval.jsonl', model: 'demo-small-1', threshold: 0.42, source_file: 'privacy-eval.jsonl', source_sha256: 'b'.repeat(64),
  jev: { counts: { tp: 91, fn: 9, fp: 4, tn: 96, unavailable: 0 }, recall: 0.91 }, cheap: { counts: { tp: 93, fn: 7, fp: 6, tn: 94, unavailable: 0 }, recall: 0.93 } } }, null, 2);

const sshRow = (alias, seed, host) => { const blob = Buffer.concat([Buffer.from([0, 0, 0, 11]), Buffer.from('ssh-ed25519'), Buffer.from([0, 0, 0, 32]), Buffer.alloc(32, seed)]);
  return { alias, hostname: host, user: 'xiaoming', port: 22, public_key: 'ssh-ed25519 ' + blob.toString('base64'), fingerprint: 'SHA256:' + Buffer.alloc(32, seed + 40).toString('base64').replace(/=+$/, ''), peer: '', expires: Math.floor(Date.now() / 1000) + 30 * 86400 }; };
const SSH = [sshRow('nas', 1, 'nas.acme-studio.cn'), sshRow('build', 2, 'build.acme-studio.cn'), sshRow('studio-mac', 3, 'mac.acme-studio.cn'), sshRow('backup', 4, 'backup.acme-studio.cn'), sshRow('render', 5, 'render.acme-studio.cn')];
const mod = (body) => `import('./js/ui.js').then(m=>{${body};return true})`;
const SHOWN = "!document.getElementById('confirm').hidden";
const SCENES = [
  { name: 'fa', file: '确认弹窗', site: 'controls.js:39',
    open: async (lang) => {
      fake.st.onApp = async (c, m, send) => {
        if (m.t !== 'policy_prepare') return false;
        await send({ t: 'policy_ready', r: m.r, n: 'c'.repeat(32), target: m.target, level: 'uv', summary: SUMMARY(lang), details: DETAILS, fa: 'Y3JlZC0x', fa_ch: Buffer.alloc(32, 3).toString('base64url') });
        return true;
      };
      await ev(page, "import('./js/session.js').then(s=>{s.peer.mailuv1=true;return true})");
      await ev(page, "import('./js/controls.js').then(c=>{c.signed('host_write',{kind:'mail_set',cfg:{address:'demo@acme-studio.cn'}}).catch(()=>{});return true})");
    },
    order: [['#confirm-title', '#confirm-details', '.confirm-row', '#confirm-pk', '#confirm-text']], lines: 15 },
  { name: 'mail', site: 'bots.js:131', open: (lang) => ev(page, mod(`void m.confirmSheet(${J(L(lang, '确认邮件收件人和正文', 'Confirm the email recipient and body'))},${J('client@acme-studio.cn\n\n' + BODY(lang))},${J(L(lang, '签名发送', 'Sign and send'))})`)),
    order: [['#confirm-title', '#confirm-text', '.confirm-row']], lines: 15 },
  { name: 'cheap', site: 'settings.js:389', open: (lang) => ev(page, mod(`void m.confirmSheet(${J(L(lang, '审核低价安全审核模型', 'Review the low-cost safety reviewer'))},${J(CHEAP + '\n' + L(lang, '请核对真实评测的来源、模型、阈值、来源文件哈希和召回对比。这会改变安全审核，须由你本人用 Face ID 确认。', 'Check the real evaluation source, model, threshold, source file hash and the recall comparison. This changes the safety review, so you confirm it yourself with Face ID.'))},${J(L(lang, '用 Face ID 确认此候选', 'Confirm this candidate with Face ID'))},true)`)),
    order: [['#confirm-title', '#confirm-text', '.confirm-row']] },
  { name: 'ssh', file: '确认弹窗-自有SSH设备', site: 'owner-hosts.js:53', open: async (lang) => {
      // the real component: Settings → 自有 SSH 设备 → 撤销 one of five rows → owner_hosts_set → passkey_required → faceIdStep
      fake.st.onApp = async (c, m, send) => {
        if (m.t === 'owner_hosts_get') { await send({ t: 'owner_hosts_state', r: m.r, scope: { channel: fake.channel, host: 'studio', seat: 'main' }, rev: 'r1', valid: true,
          rows: SSH.map((r) => ({ ...r, owner: 'self', status: 'active', ssh: 'ssh ' + r.alias, scp: 'scp ' + r.alias })), candidates: [] }); return true; }
        if (m.t === 'owner_hosts_set') { await send({ t: 'ctl_res', r: m.r, action: 'owner_hosts_set', ok: false, why: 'passkey_required', fa: 'Y3JlZC0x', fa_s: 'local', fa_ch: Buffer.alloc(32, 5).toString('base64url') }); return true; }
        return false;
      };
      await ev(page, "import('./js/settings.js').then(m=>{m.open();return true})");
      const prefs = fake.prefsMsg(); prefs.host.owner_hosts = 1; await fake.send(prefs);
      await waitFor(page, "document.querySelectorAll('#owner-hosts-list button').length>0");
      await ev(page, `import('./js/t.js').then(i=>{[...document.querySelectorAll('#owner-hosts-list button')].find(b=>b.textContent===i.t('ownerHosts.revoke')).click();return true})`);
    },
    order: [['#confirm-title', '.confirm-row', '#confirm-pk', '#confirm-text', '.owner-hosts__review']], lines: 15 },
  { name: 'grow', site: 'keys.js:603 (pkSheet)', open: (lang) => ev(page, `import('./js/pkassist.js').then(m=>{void m.pkSheet('local',${J(L(lang, '删除 DEMO_KEY？', 'Delete DEMO_KEY?'))},${J(L(lang, '这把密钥正在使用。删除后用到它的程序会立刻失败；本机文件里的值不会被改动。', 'This key is in use. Programs that use it fail at once after deleting; the value in local files is not changed.'))},${J(L(lang, '删除', 'Delete'))},true);return true})`),
    order: [['#confirm-title', '#confirm-text', '.confirm-row', '#confirm-pk']] },
  { name: 'short', site: 'app.js:1700', open: (lang) => ev(page, mod(`void m.confirmSheet(${J(L(lang, '解除配对？', 'Unpair?'))},${J(L(lang, '这台手机将不再连接到这台电脑。', 'This phone stops connecting here.'))},${J(L(lang, '解除配对', 'Unpair'))},true)`)),
    order: [['#confirm-title', '#confirm-text', '.confirm-row']], compact: true },
];

// In the page: order (each list strictly ascending in the DOM, every node rendered), 「确认」 whole on the first screen and on top,
// how many lines the text holds (its scroll height: a long text scrolls inside the box), and a short text's compact layout.
const PROBE = (s) => `(()=>{const q=(x)=>document.querySelector(x),shown=(n)=>!!n&&n.getClientRects().length>0&&!n.closest('[hidden]');
  const order=${J(s.order)}.map(list=>{const bad=[];for(let i=0;i<list.length;i++){const n=q(list[i]);if(!shown(n)&&list[i]!=='#confirm-pk')bad.push(list[i]+' not shown');
    const a=i&&q(list[i-1]);if(a&&n&&!(a.compareDocumentPosition(n)&Node.DOCUMENT_POSITION_FOLLOWING))bad.push(list[i-1]+' !< '+list[i]);}
    const drawn=list.filter(x=>shown(q(x)));   // what the eye sees: no CSS order / reverse / grid placement may flip it back
    for(let i=1;i<drawn.length;i++)if(!(q(drawn[i-1]).getBoundingClientRect().top<q(drawn[i]).getBoundingClientRect().top))bad.push(drawn[i-1]+' not drawn above '+drawn[i]);
    return bad}).flat();
  const b=q('#confirm-yes'),r=b.getBoundingClientRect(),hit=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);
  const scrolled=[...document.querySelectorAll('*')].some(n=>n.scrollTop>0&&n.contains(b))||scrollY>0;
  const w=q('#confirm-text'),lh=parseFloat(getComputedStyle(w).lineHeight)||20,wr=w.getBoundingClientRect();
  return {order,main:{top:Math.round(r.top),bottom:Math.round(r.bottom),h:Math.round(r.height)},vh:innerHeight,onTop:!!hit&&(b===hit||b.contains(hit)),scrolled,
    lines:Math.round(w.scrollHeight/lh),textH:Math.round(wr.height),textScroll:w.scrollHeight>w.clientHeight+1,gap:Math.round(r.top-wr.bottom)}})()`;

let page = null;
try {
  const runs = [[390, 844, 'light', 'zh'], [390, 844, 'dark', 'zh'], [390, 844, 'light', 'en'], [390, 844, 'dark', 'en'], [1440, 900, 'light', 'zh'], [1440, 900, 'dark', 'en']];
  for (const [w, h, scheme, lang] of runs) {
    for (const s of SCENES) {
      const tag = `${s.name}-${lang}-${scheme}-${w}`;
      fake.reset();
      fake.st.prefs = { appearance: { language: lang, theme: scheme } };
      page = await newPage(B, w, h, scheme, { ua: w < 500 ? UA : undefined, touch: w < 500, allow: [web.url, fake.relay + '/'] });
      try {
       try {
        await navigate(page, fake.newPairing(web.url + (lang === 'en' ? '?lang=en' : '?lang=zh')));
        await waitState(page, 'awaiting-approval'); await fake.approve(); await waitState(page, 'ready');
        await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
        await ev(page, `for(const id of ['phone-env-dismiss','a2hs-ok']){const b=document.getElementById(id);if(b&&b.offsetParent)b.click()}`);
        await sleep(200);
        await s.open(lang);
        await waitFor(page, SHOWN, 10000);
        await ev(page, 'document.fonts.ready.then(()=>true)');
        await ev(page, `{const a=document.getElementById('a2hs');if(a&&!a.hidden)document.getElementById('a2hs-ok')?.click()}`);
        await sleep(450);
        const m = await ev(page, PROBE(s));
        check(m.order.length === 0, `${tag} (${s.site}): ${s.order.map((l) => l.join(' → ')).join(' ; ')} ${m.order.join('; ')}`);
        check(m.main.top >= 0 && m.main.bottom <= m.vh && m.main.h >= 44 && m.onTop && !m.scrolled, `${tag}: #confirm-yes whole on the first screen, on top, ≥ 44 px, nothing scrolled ${J(m)}`);
        if (s.lines && w < 500) check(m.lines >= s.lines, `${tag}: the explanation is long (${m.lines} ≥ ${s.lines} lines)`);
        if (s.compact) check(!m.textScroll && m.textH <= 40 && m.gap <= 40, `${tag}: a one-line confirmation keeps its compact layout (text ${m.textH}px, ${m.gap}px above the buttons)`);
        const png = await shoot(page, '');
        writeFileSync(join(OUT, tag + '.png'), png);
        if (OUTBOX && w < 500 && scheme === 'light' && s.file) writeFileSync(join(OUTBOX, `0317-按钮上移-${s.file}-${lang}-${TAG}.png`), png);
        await ev(page, mod('m.closeConfirm()'));
        // the next sheet without details puts the text back where a plain confirmation has it
        if (s.name === 'fa') {
          await ev(page, mod(`void m.confirmSheet('t','x','y')`)); await waitFor(page, SHOWN);
          const back = await ev(page, PROBE({ order: [['#confirm-title', '#confirm-text', '#confirm-details', '.confirm-row']] }));
          check(back.order.length === 0 || back.order.every((x) => x === '#confirm-details not shown'), `${tag}: a later plain confirmation is title → text → buttons again ${back.order.join('; ')}`);
          await ev(page, mod('m.closeConfirm()'));
        }
       } catch (e) {
        check(false, `${tag}: ${String(e?.message || e).slice(0, 300)}`);
        writeFileSync(join(OUT, tag + '-error.png'), await shoot(page, '').catch(() => Buffer.alloc(0)));
       }
      } finally { await page.dispose(); page = null; }
    }
  }
} finally {
  await B.close(); await fake.stop(); await web.stop();
}
const bad = results.filter((r) => !r.ok);
writeFileSync(join(OUT, 'results.json'), J({ tag: TAG, checks: results.length, failed: bad.length, results }, null, 1) + '\n');
console.log(`p0317-confirmsheet ${TAG}: ${results.length - bad.length}/${results.length} checks passed → ${OUT}`);
process.exit(bad.length ? 1 : 0);
