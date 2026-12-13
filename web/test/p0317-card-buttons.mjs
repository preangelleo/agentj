#!/usr/bin/env node
// 0317 card-buttons (chairman 12-13 16:3x, via Jarvis): 「按钮是不是应该放到 codeblock 下面，解释性文字上面，否则还要往下翻页才能
// 点击确认或者扫码」. The real phone page against fakehost.mjs (real Noise, own headless Chromium, never :9222; every id / key /
// text below is made up). For each card — the /goal opening card (signed plan), the command card (v2 and an older host's v1),
// the Face ID (UV) card, the sudo card, the secret pickup card, the login QR card, the long-task opening card and the centred
// confirmation — with a long explanation (≥ 15 rendered lines at 390 px for goal / command / UV):
//   · DOM order: the code block / plan / QR → the action buttons → the explanation;
//   · the first screen (390 × 844, nothing scrolled) shows the main button whole and on top (elementFromPoint).
// 390 × 844 light / dark × zh / en + 1440 × 900 (zh light, en dark). Shots → reports/qa/p0317/<tag>/ and, for the chairman,
// ~/coding/.agentj/outbox/0317-按钮上移-<卡种>-<zh|en>-<before|after>.png (390 light; P0317_OUTBOX overrides, '' = none).
//   node web/test/p0317-card-buttons.mjs                         → after, exit 1 on any failed check
//   AJ_P0317_PUBLIC=<base public/> P0317_TAG=before node …p0317-card-buttons.mjs → the base build (expected red), shots too
import { mkdirSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { deflateSync } from 'node:zlib';
import { approvalEnvelopeDigest, b64u } from '../../protocol/wire.js';
import { elevateChallenge } from '../public/js/faceid.js';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitFor, waitState, evaluate as ev, shoot, sleep } from './browser.mjs';

const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const TAG = process.env.P0317_TAG || 'after';
const OUT = join(process.env.P0317_OUT || join(ROOT, 'reports/qa/p0317'), TAG);
const OUTBOX = process.env.P0317_OUTBOX ?? join(homedir(), 'coding/.agentj/outbox');
mkdirSync(OUT, { recursive: true });
if (OUTBOX) mkdirSync(OUTBOX, { recursive: true });
const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*', ...(process.env.AJ_P0317_PUBLIC ? { publicDir: process.env.AJ_P0317_PUBLIC } : {}) });
const fake = await startFakeHost(), B = await launch();
const J = JSON.stringify, hex = (n, c = 'a') => c.repeat(n);
const UA = 'Mozilla/5.0 (Linux; Android 14; PJZ110) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Mobile Safari/537.36';
const results = [];
const check = (ok, what) => { results.push({ ok: !!ok, what }); console.log((ok ? 'ok   ' : 'FAIL ') + what); };

function png(n = 29) {   // a QR-looking test pattern (not a real code)
  const px = 8, w = n * px, rows = [];
  for (let y = 0; y < w; y++) { const r = [0]; for (let x = 0; x < w; x++) r.push(((Math.floor(x / px) * 7 + Math.floor(y / px) * 3) % 5) < 2 ? 0 : 255); rows.push(Buffer.from(r)); }
  const crc = (b) => { let c = ~0; for (const x of b) { c ^= x; for (let k = 0; k < 8; k++) c = (c >>> 1) ^ (0xedb88320 & -(c & 1)); } return ~c >>> 0; };
  const chunk = (t, d) => { const l = Buffer.alloc(4); l.writeUInt32BE(d.length); const td = Buffer.concat([Buffer.from(t), d]); const c = Buffer.alloc(4); c.writeUInt32BE(crc(td)); return Buffer.concat([l, td, c]); };
  const ih = Buffer.alloc(13); ih.writeUInt32BE(w, 0); ih.writeUInt32BE(w, 4); ih[8] = 8; ih[9] = 0;
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', ih), chunk('IDAT', deflateSync(Buffer.concat(rows))), chunk('IEND', Buffer.alloc(0))]).toString('base64');
}

// ---- the long words (synthetic)
const PLAN = {
  zh: ['目标：把官网注册转化率提上去', '现在 注册转化率 3.1% → 目标 注册转化率 5%，最多花 $5 实验费、3 小时', '停止条件：连续两轮改版都没有提升',
    '我最担心做错的是：把只领了优惠券、没真正注册的人也算成注册 → 我认为对的结果是：只算完成邮箱验证的账号，转化率 = 验证账号 ÷ 访问人数',
    '截止：12-13 18:55', 's01 · 核对注册口径', '验收：口径文件写明分子、分母和排除规则', "证据：reports/metric.txt 包含 'metric_ok'",
    's02 ← s01 · 改注册页文案并对比', '验收：对比报告给出改前改后转化率', "证据：reports/compare.txt 包含 'rate_before'", '执行动作仍走原有审批。'].join('\n'),
  en: ['Goal: Raise the sign-up conversion rate', 'Now 3.1% sign-up conversion → target 5%, spend at most $5 of experiments and 3 hours',
    'Stop when: two redesigns in a row bring no gain', 'What I fear getting wrong: counting people who only grabbed a coupon as sign-ups → the result I expect: only verified-email accounts count; rate = verified accounts ÷ visitors',
    'Until: 12-13 18:55', 's01 · Pin down the sign-up metric', 'Pass when: the metric file names numerator, denominator and exclusions', "Evidence: reports/metric.txt contains 'metric_ok'",
    's02 ← s01 · Rewrite the sign-up page copy and compare', 'Pass when: the comparison gives the rate before and after', "Evidence: reports/compare.txt contains 'rate_before'", 'Actions still use their ordinary approvals.'].join('\n'),
};
const LONG = {
  zh: '清理上个月导出的旧文件以腾出磁盘空间。先核对导出目录里的文件清单，只处理 2026-10 目录下的三个文件：订单表、库存表和月度汇总。本月的数据、模板和备份目录都不动。删除前会再列一次清单写进任务记录，删除后用 du 复核空间，并把结果回报给你。这一步删除后无法撤回，所以需要你确认；如果清单和你记得的不一样，点「拒绝」或「我有疑问」，我会先停下来把每个文件的来源讲清楚，再等你决定。',
  en: "Clean up last month's export files to free disk space. I first check the export folder's file list and only touch the three files under 2026-10: the orders sheet, the stock sheet and the monthly summary. This month's data, the templates and the backup folder stay as they are. Before deleting I list the files again into the task record; afterwards I check the space with du and report back to you. The deletion cannot be undone, so it needs your confirmation; if the list is not what you remember, tap Deny or the question button and I will stop and explain where each file came from before you decide.",
};
for (const k of ['zh', 'en']) LONG[k] = LONG[k] + ' ' + LONG[k];
const WHY = {
  zh: '你让我整理导出目录，但删除文件是做了就撤不回的操作，不在这次任务的授权里。这条命令只会删除上面列出的三个文件，不会碰本月的数据、模板和备份。删除前后各列一次清单写进任务记录，方便你事后核对。',
  en: 'You asked me to tidy the export folder, but deleting files cannot be undone and is outside this task\'s grant. This command only deletes the three files listed above and leaves this month\'s data, the templates and the backups alone. The file list is written to the task record before and after, so you can check it later.',
};
const L = (lang, zh, en) => (lang === 'zh' ? zh : en);
const source = (lang) => ({ channel: 'phone', verified: true, suspicious: false, sender: L(lang, '你', 'You'), message_id: 1, text: L(lang, '清理上个月导出的旧文件', "Clean up last month's exports") });
async function v2(lang, id, { tool, title, action, reason, details, hostTool = false, extra = {} }) {
  const envelope = { v: 2, channel: fake.channel, session: String(fake.st.epoch), request_id: id, revision: 1, nonce: 'fixture', title, source: source(lang),
    action, reason, ...(lang === 'en' ? { reason_en: reason } : {}), details, effects: tool === 'Bash' ? ['irreversible_delete'] : [], plan: null, expires_at: Math.ceil(Date.now() / 1000) + 600 };
  const digest = await approvalEnvelopeDigest(envelope);
  // a Face ID card's challenge is bound to this remote + the envelope (snap.js checks it before the card can be approved)
  const fa = extra.passkey_required ? { fa_ch: b64u(await elevateChallenge(fake.channel, fake.devs.at(-1).id, id, extra.pk_kind, id, digest)) } : {};
  await fake.ask({ t: 'ask', id, approval_v: 2, envelope, envelope_sha256: digest, revision: 1, review_state: 'pending',
    ttl: 600, tool, summary: details, cat: [], why: '', reason, ...(hostTool ? { host_tool: true } : {}), ...extra, ...fa });
}
const RM = 'rm -- exports/2026-10/orders.csv exports/2026-10/stock.csv exports/2026-10/summary.pdf';
const FACE = { passkey_required: true, fa: 'Y3JlZC0x', fa_ch: Buffer.alloc(32, 7).toString('base64url'), fa_s: 'local', pk_kind: 'sandbox' };

// scene: how to open it · the first-screen button · DOM order lists (every node must come after the one before it) · the
// explanation whose rendered lines are counted (≥ 15 at 390 for the chairman's three cards) · cleanup
const SCENES = [
  { name: 'goal', file: '目标打开卡', open: (lang, id) => v2(lang, id, { tool: 'agentj goal', hostTool: true, title: L(lang, '确认执行计划', 'Confirm plan'), action: 'agentj goal', reason: PLAN[lang].split('\n')[0], details: PLAN[lang] }),
    ready: "!document.getElementById('sheet').hidden && !document.getElementById('apprBtns').hidden && document.getElementById('apprAllow').disabled===false",
    main: '#apprAllow', order: [['#source541', '#details541', '#apprBtns', '#action541']], words: '#action541', lines: 15 },
  { name: 'command', file: '命令确认卡', open: (lang, id) => v2(lang, id, { tool: 'Bash', title: L(lang, '清理上个月的旧导出', 'Clean up last month\'s exports'), action: L(lang, '删除 3 个旧导出文件', 'Delete 3 old export files'), reason: LONG[lang], details: RM }),
    ready: "!document.getElementById('sheet').hidden && !document.getElementById('apprBtns').hidden && document.getElementById('apprAllow').disabled===false",
    main: '#apprAllow', order: [['#details541', '#apprBtns', '#action541']], words: '#action541', lines: 15 },
  { name: 'uv', file: 'UV卡', open: (lang, id) => v2(lang, id, { tool: 'Bash', title: L(lang, '清理上个月的旧导出', 'Clean up last month\'s exports'), action: L(lang, '删除 3 个旧导出文件', 'Delete 3 old export files'), reason: LONG[lang], details: RM, extra: FACE }),
    pre: () => fake.send({ t: 'pk_state', s: 'local' }),
    ready: "!document.getElementById('sheet').hidden && !document.getElementById('apprBtns').hidden && document.getElementById('apprAllow').disabled===false",
    main: '#apprAllow', order: [['#details541', '#apprBtns', '#action541']], words: '#action541', lines: 15 },
  { name: 'command-v1', file: '命令确认卡-旧主机', open: (lang, id) => fake.ask({ t: 'ask', id, tool: 'Bash', summary: RM, ttl: 600, cat: ['delete'], why: WHY[lang], cls: 'irreversible', why_scope: WHY[lang] }),
    ready: "!document.getElementById('sheet').hidden && !document.getElementById('apprBtns').hidden",
    main: '#apprAllow', order: [['#cmdBox', '#apprBtns', '#why'], ['#apprBtns', '#apprScope']], words: '#why' },
  { name: 'sudo', file: '管理员密码卡', open: (lang, id) => fake.send({ t: 'elev', id, kind: 'sudo', n: hex(32, 'b'), epk: Buffer.alloc(32, 9).toString('base64url'), ttl: 120, tries: 3, cmd: 'ufw allow 8443/tcp',
      why: L(lang, '放行 8443 端口', 'Open port 8443'), effect: L(lang, '改防火墙规则', 'Changes a firewall rule'), cls: 'irreversible', why_scope: WHY[lang] }),
    ready: "document.getElementById('elev')&&!document.getElementById('elev').hidden", main: '#elev-allow',
    order: [['#elev-rows', '#elev-input', '.elev-acts', '#elev-scope'], ['.elev-acts', '#elev-note']], words: '#elev-scope' },
  { name: 'pickup', file: '密钥领取卡', open: (lang, id) => fake.send({ t: 'secret_out', id, n: hex(32, 'c'), kind: 'text', name: 'DEMO_LABEL', purpose: L(lang, '演示用的领取说明', 'A demo pickup'), size: 8, ttl: 600, fa: 'Y3JlZC0x', fa_s: 'local', cls: 'credentials', why_scope: WHY[lang] }),
    ready: "document.getElementById('sout')&&!document.getElementById('sout').hidden", main: '#sout-open',
    order: [['#sout-rows', '.sout-main', '#sout-scope'], ['.sout-main', '#sout-note']], words: '#sout-note' },
  { name: 'login-qr', file: '扫码登录卡', open: (lang, id) => fake.send({ t: 'login_qr', id, n: hex(32, 'b'), site: 'mp-weixin', title: L(lang, '微信公众号', 'WeChat Official Accounts'), img: png(), ttl: 120, bind: hex(64, 'c'), tg: 'text', channel: 'Telegram' }),
    ready: "document.getElementById('lqr')&&!document.getElementById('lqr').hidden&&document.getElementById('lqr-img').complete", main: '#lqr-check',
    order: [['#lqr-frame', '.lqr-acts', '#lqr-note']], words: '#lqr-note' },
  { name: 'longtask', file: '长任务开工卡', open: (lang, id) => fake.send(ltCard(lang, id)),
    ready: "!!document.querySelector('#lt-go')?.getClientRects().length", main: '#lt-go',
    order: [['.lt-goal', '#lt-go', '#lt-back', '.lt-clauses'], ['#lt-back', '.lt-full']], words: '.lt-clauses' },
  { name: 'confirm', file: '居中确认', open: (lang) => ev(page, `import('./js/ui.js').then(m=>{void m.confirmSheet(${J(L(lang, '把这条消息发给 Agent？', 'Send this message to the Agent?'))},${J(LONG[lang].repeat(2))},${J(L(lang, '发送', 'Send'))});return true})`),
    ready: "!document.getElementById('confirm').hidden", main: '#confirm-yes', order: [['#confirm-title', '.confirm-row']], close: () => ev(page, "import('./js/ui.js').then(m=>{m.closeConfirm();return true})") },
];
function ltCard(lang, id) {
  const zh = lang === 'zh';
  const card = { schema_version: 1, card_id: id, task_id: 'weekly-brief', revision: 1, brief_digest: 'b'.repeat(64), registry_revision: 3, nonce: hex(32, 'd'),
    expires_at: new Date(Date.now() + 1800e3).toISOString().replace(/\.\d+Z$/, 'Z'), status: 'needs_input',
    required: [{ id: 'cap-phone-delivery', capability_id: 'phone-delivery', why: { zh: '需要：主人的已配对手机', en: "Needed: the owner's paired phone" },
      how: { zh: '我会自动检查；没通过会告诉你下一步', en: 'I check it automatically and tell you the next step if it fails' },
      reuse: { zh: '配一次，以后同类任务自动复用', en: 'Set up once, reused by similar tasks' }, status: 'unverified', action_kind: 'verify' }], optional: [] };
  const brief = { goal: zh ? '每周一 09:00 生成一份公开资料简报，推到你手机。' : 'Every Monday 09:00, a public-sources brief sent to your phone.',
    acceptance: [zh ? '每条都有可追溯来源' : 'Every item has a traceable source'], red_lines: [zh ? '不付费、不外发' : 'No payments, nothing sent outside'],
    deliverables: [{ path: 'reports/weekly.md', format: 'markdown', audience: 'owner' }],
    plan: { kind: 'weekly', schedule_task_ref: 'weekly-brief/task.json', timezone: 'Asia/Tokyo', human_enable_required: true },
    workflow: 'weekly-brief', title: { zh: '每周简报', en: 'Weekly brief' }, schedule: '0 9 * * 1', tz: 'Asia/Tokyo', scope_digest: 'd'.repeat(64), confirm: true };
  return { t: 'lt_card', kind: 'capability_preflight', id, card, brief, ttl: 1800, enable: { id: 'weekly-brief', tsha: 'e'.repeat(64) } };
}

// In the page: order (each list strictly ascending in the DOM, every node rendered), the main button whole on the first screen
// and on top, and how many lines the explanation takes.
const PROBE = (s) => `(()=>{const q=(x)=>document.querySelector(x),shown=(n)=>!!n&&n.getClientRects().length>0&&!n.closest('[hidden]');
  const order=${J(s.order)}.map(list=>{const bad=[];for(let i=0;i<list.length;i++){const n=q(list[i]);if(!shown(n))bad.push(list[i]+' not shown');
    if(i&&shown(n)&&shown(q(list[i-1]))&&!(q(list[i-1]).compareDocumentPosition(n)&Node.DOCUMENT_POSITION_FOLLOWING))bad.push(list[i-1]+' !< '+list[i]);}return bad}).flat();
  const b=q(${J(s.main)}),r=b&&b.getBoundingClientRect(),hit=r&&document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);
  const scrolled=[...document.querySelectorAll('*')].some(n=>n.scrollTop>0&&n.contains(b));
  const w=${J(s.words || '')}&&q(${J(s.words || '')}),lh=w?parseFloat(getComputedStyle(w).lineHeight)||20:0;
  return {order,main:r?{top:Math.round(r.top),bottom:Math.round(r.bottom),h:Math.round(r.height)}:null,vh:innerHeight,onTop:!!hit&&!!b&&(b===hit||b.contains(hit)),scrolled,
    lines:w&&shown(w)?Math.round(w.getBoundingClientRect().height/lh):0}})()`;

let page = null;
try {
  const runs = [[390, 844, 'light', 'zh'], [390, 844, 'dark', 'zh'], [390, 844, 'light', 'en'], [390, 844, 'dark', 'en'], [1440, 900, 'light', 'zh'], [1440, 900, 'dark', 'en']];
  let n = 0;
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
        if (s.pre) await s.pre();
        const id = (++n).toString(16).padStart(32, '0');
        await s.open(lang, id);
        await waitFor(page, s.ready, 10000);
        await ev(page, 'document.fonts.ready.then(()=>true)');
        await ev(page, `{const a=document.getElementById('a2hs');if(a&&!a.hidden)document.getElementById('a2hs-ok')?.click()}`);
        await sleep(450);
        const m = await ev(page, PROBE(s));
        check(m.order.length === 0, `${tag}: code / plan / QR → buttons → explanation ${m.order.join('; ')}`);
        check(m.main && m.main.top >= 0 && m.main.bottom <= m.vh && m.main.h >= 44 && m.onTop && !m.scrolled, `${tag}: ${s.main} whole on the first screen, on top, nothing scrolled ${J(m)}`);
        if (s.lines && w < 500) check(m.lines >= s.lines, `${tag}: the explanation is long (${m.lines} ≥ ${s.lines} lines)`);
        const png = await shoot(page, '');
        writeFileSync(join(OUT, tag + '.png'), png);
        if (OUTBOX && w < 500 && scheme === 'light' && ['goal', 'command', 'uv'].includes(s.name))
          writeFileSync(join(OUTBOX, `0317-按钮上移-${s.file}-${lang}-${TAG}.png`), png);
        if (s.close) await s.close();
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
console.log(`p0317 ${TAG}: ${results.length - bad.length}/${results.length} checks passed → ${OUT}`);
process.exit(bad.length ? 1 : 0);
