// P0391: a deterministic weak-network repro for the phone page (chairman 12-03: the home-screen app on an iPhone drops
// often on a weak signal). The real page in an owned headless Chromium (never the shared :9222) talks to the encrypted
// fake relay + host (fakehost.mjs) THROUGH a TCP network simulator (netsim.mjs), so its real WebSocket, heartbeat, retry
// ladder, quiet window, offline queue and composer run against: a network switch that resets (S1), a network switch that
// leaves the old socket a zombie and new connects hanging (S2), a short dip on the same path (S3), a slow lossy link (S4)
// and the browser going offline / online (S5).
//
// Each trial is independent: its own fake host, simulator and browser context, paired fresh, 390×844, foreground. The
// host answers ping (like serve.py), dedupes a repeated sid with `dup` (compose.Sends), auto-replies to every say.
// Messages go through the real composer (#input + #send): 2 during the outage, 1 after (S4: 10 spaced 3 s). The "user"
// types the next message only into an empty field; a message left in the field more than 31 s after its click (past the
// page's own 30 s say timeout) is sent again by hand once — that counts as a manual resend (the message was not
// delivered by the page by itself).
//
// Per trial: restore → working ready (ms; >120 s = stuck), what the page showed (#connDlg[data-state], body[data-conn],
// body[data-relink], __ajState; sampled every 50 ms), resumes (hello frames, with rc.why), and per message: arrived at the
// host, how many distinct sids / turns, manual resends, the auto reply on the page.
//
// Env: P0391_LABEL (default run) · OUT (default web/reports/qa/p0391-weak-signal/<label>/) ·
//      P0391_MEASURE_ONLY=1 (exit ≠ 0 only on harness errors; else the acceptance targets are asserted — expected red on
//      the unfixed page) · P0391_ONLY=S1,S3 · P0391_TRIALS=3 · P0391_TRIALS_LONG=<trials for 30 s outages, default = TRIALS>
//      · P0391_CONCURRENCY=6 · TMPDIR (Chromium profile; use ~/.cache/p0391-tmp, not /tmp).
import { mkdirSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startNetSim } from './netsim.mjs';
import { launch, newPage, navigate, waitState, evaluate, sleep } from './browser.mjs';

const LABEL = process.env.P0391_LABEL || 'run';
const OUT = process.env.OUT || join(fileURLToPath(new URL('../reports/qa/p0391-weak-signal/', import.meta.url)), LABEL);
const MEASURE_ONLY = process.env.P0391_MEASURE_ONLY === '1';
const ONLY = (process.env.P0391_ONLY || '').split(',').map((x) => x.trim()).filter(Boolean);
const TRIALS = Number(process.env.P0391_TRIALS || 3);
const TRIALS_LONG = Number(process.env.P0391_TRIALS_LONG || TRIALS);
const CONC = Number(process.env.P0391_CONCURRENCY || 6);
const READY_CAP = 120000, SETTLE_CAP = 45000, MANUAL_AFTER = 31000, REPLY_WAIT = 6000;
const TARGET_READY = 3000;
mkdirSync(OUT, { recursive: true });

const offline = (p, on) => p.send('Network.emulateNetworkConditions', { offline: on, latency: 0, downloadThroughput: -1, uploadThroughput: -1 });
// scenario: start(sim, p) at the outage start, restore(sim, p) at its end; recovers = the old path comes back by itself
const SCEN = {
  S1: { name: 'switch-refuse', outages: [3000, 10000, 30000], recovers: false,
    start: (sim) => sim.refuse(), restore: (sim) => sim.restore() },
  S2: { name: 'switch-hang', outages: [3000, 10000, 30000], recovers: false,
    start: (sim) => sim.blackhole({ existing: true, fresh: true, forever: true }), restore: (sim) => sim.restore() },
  S3: { name: 'short-dip', outages: [3000], recovers: true,
    start: (sim) => sim.blackhole({ existing: true, fresh: true, forever: false }), restore: (sim) => sim.restore() },
  S4: { name: 'lossy-60s', outages: [60000], recovers: true, lossy: true,
    start: (sim) => { sim.latency(300); sim.lossy({ p: 0.1, stallMs: 1500 }); }, restore: (sim) => sim.restore() },
  S5: { name: 'offline-online', outages: [5000], recovers: false,
    start: async (sim, p) => { await offline(p, true); sim.refuse(); },
    restore: async (sim, p) => { sim.restore(); await offline(p, false); await evaluate(p, `dispatchEvent(new Event('online'));true`); } },
};

const SAMPLER = `(()=>{const P=window.__p0391={tl:[],last:''};clearInterval(window.__p0391t);
  const f=()=>{const d=document.getElementById('connDlg');const dlg=d&&!d.hidden&&d.getClientRects().length?(d.dataset.state||'?'):'-';
    const k=[window.__ajState,document.body.dataset.conn||'',dlg,document.body.hasAttribute('data-relink')?1:0].join('|');
    if(k!==P.last){P.last=k;P.tl.push([Date.now(),window.__ajState,document.body.dataset.conn||'',dlg,document.body.hasAttribute('data-relink')?1:0]);}};
  f();window.__p0391t=setInterval(f,50);return true})()`;
const TYPE = (text) => `(()=>{const i=document.getElementById('input');if(i.value!=='')return i.value;i.focus();i.value=${JSON.stringify(text)};
  i.dispatchEvent(new Event('input'));document.getElementById('send').click();return true})()`;

// ---------------------------------------------------------------- the user at the composer
class User {
  constructor(p) { this.p = p; this.queue = []; this.msgs = new Map(); this.manual = 0; this.busy = false; this.timer = setInterval(() => this.tick(), 200); this.errors = []; }
  at(text, when, phase) { this.msgs.set(text, { text, phase, plannedAt: when, clicks: [], manual: 0 }); this.queue.push(text); }
  async tick() {
    if (this.busy) return; this.busy = true;
    try {
      const now = Date.now();
      const field = await evaluate(this.p, `document.getElementById('input').value`);
      const head = this.queue[0];
      if (field === '' && head && this.msgs.get(head).plannedAt <= now) {
        const r = await evaluate(this.p, TYPE(head));
        if (r === true) { this.queue.shift(); this.msgs.get(head).clicks.push(Date.now()); }
      } else if (field && this.msgs.has(field)) {
        const m = this.msgs.get(field);
        if (m.clicks.length && now - m.clicks[m.clicks.length - 1] > MANUAL_AFTER) {   // still there past the say timeout
          await evaluate(this.p, `document.getElementById('send').click();true`);
          m.clicks.push(Date.now()); m.manual++; this.manual++;
        }
      }
    } catch (e) { this.errors.push(String(e).slice(0, 200)); }
    finally { this.busy = false; }
  }
  pending() { return this.queue.length; }
  stop() { clearInterval(this.timer); }
}

// ---------------------------------------------------------------- one trial
let seedN = 0;
async function trial(B, web, key, outage, k) {
  const S = SCEN[key];
  const id = `${key}-${outage / 1000}s-t${k + 1}`;
  const sim = await startNetSim({ seed: 1000 + (++seedN) });
  const fake = await startFakeHost({ advertise: sim.url });
  sim.setTarget(fake.relay);
  const st = fake.st;
  st.heartbeat = true; st.autoReply = true;
  fake.answer('ping', () => ({ t: 'pong' }));
  // the real host's dedupe (compose.Sends): a sid this device already used is answered `dup` (as p57_offline.mjs does)
  Object.defineProperty(st, 'sayWhy', { configurable: true, set() {},
    get() { const m = st.says[st.says.length - 1]; return m && st.says.slice(0, -1).some((x) => x.sid === m.sid) ? 'dup' : null; } });
  st.says.push = function (...a) { for (const x of a) if (x && typeof x === 'object') x.__at = Date.now(); return Array.prototype.push.apply(this, a); };
  const rec = { id, scenario: key, name: S.name, outageMs: outage, trial: k + 1 };
  let p, user;
  try {
    p = await newPage(B, 390, 844, 'light', { allow: [web.url, sim.url + '/', fake.relay + '/'] });
    await navigate(p, fake.newPairing(web.url));
    await waitState(p, 'awaiting-approval', 20000); await fake.approve(); await waitState(p, 'ready', 20000);
    await evaluate(p, `for(const id of ['phone-env-dismiss','a2hs-ok']){const b=document.getElementById(id);if(b&&b.offsetParent)b.click();}true`);
    const pre = await evaluate(p, `import('./js/session.js').then(m=>({hb:m.peer.heartbeat,vis:document.visibilityState}))`);
    rec.preflight = pre;
    if (!pre.hb || pre.vis !== 'visible') throw new Error('preflight: heartbeat ' + pre.hb + ' visibility ' + pre.vis);
    // heartbeat phase: the outage starts 1.5 / 7.5 / 13.5 s after ready (the first ping goes 20 s after ready) — a fixed sweep
    const phase = 1500 + (k * 6000) % 18000;
    await sleep(phase);
    rec.hbPhaseMs = phase;
    await evaluate(p, SAMPLER);
    const helloBase = fake.log.length, saysBase = st.says.length;
    user = new User(p);
    const t0 = Date.now();
    rec.simBefore = sim.counters();
    await S.start(sim, p);
    const tag = (n) => `p0391 ${id} m${n} ${Math.random().toString(36).slice(2, 8)}`;
    if (S.lossy) for (let i = 0; i < 10; i++) user.at(tag(i + 1), t0 + 1000 + i * 3000, 'during');
    else { user.at(tag(1), t0 + Math.round(outage * 0.25), 'during'); user.at(tag(2), t0 + Math.round(outage * 0.6), 'during'); }
    await sleep(Math.max(0, t0 + outage - Date.now()));
    const restoreAt = Date.now();
    await S.restore(sim, p);
    rec.simAtRestore = sim.counters();
    // working ready: the page re-entered `ready` after it had left it, at/after restore; or (a path that comes back by
    // itself) it never left ready at all
    let readyAt = null;
    for (;;) {
      const tl = await evaluate(p, `window.__p0391.tl`);
      const since = tl.filter((x) => x[0] >= t0);
      const left = tl.some((x) => x[0] >= t0 && x[1] !== 'ready');
      const cur = tl[tl.length - 1];
      if (cur[1] === 'ready') {
        if (left) { const enter = [...tl].reverse().find((x, i, a) => x[1] === 'ready' && (i === a.length - 1 || a[i + 1][1] !== 'ready')); readyAt = Math.max(enter[0], restoreAt); break; }
        if (S.recovers) { readyAt = restoreAt; break; }
      }
      void since;
      if (Date.now() - restoreAt > READY_CAP) break;
      await sleep(100);
    }
    rec.stuck = readyAt === null;
    rec.readyMs = readyAt === null ? null : readyAt - restoreAt;
    if (!S.lossy) user.at(tag(3), Date.now(), 'after');
    // settle: every message at the host and the field + harness queue + outbox empty, or SETTLE_CAP
    const texts = () => [...user.msgs.keys()];
    const arrived = (t) => st.says.slice(saysBase).some((m) => m.text === t);
    const settleStart = Date.now();
    for (;;) {
      const obx = await evaluate(p, `document.querySelectorAll('#outbox .obi').length`);
      const field = await evaluate(p, `document.getElementById('input').value`);
      if (texts().every(arrived) && !user.pending() && !field && !obx) break;
      if (Date.now() - settleStart > SETTLE_CAP) { rec.settleTimeout = { field: field ? (user.msgs.has(field) ? 'harness-msg' : 'other') : '', outbox: obx, queue: user.pending() }; break; }
      await sleep(200);
    }
    user.stop();
    // replies on the page
    const replyDeadline = Date.now() + REPLY_WAIT;
    let turnsJson = '';
    for (;;) {
      turnsJson = await evaluate(p, `import('./js/relay.js').then(m=>JSON.stringify(m.loadedTurns()))`);
      if (texts().filter(arrived).every((t) => turnsJson.includes('echo: ' + t)) || Date.now() > replyDeadline) break;
      await sleep(250);
    }
    const tl = await evaluate(p, `window.__p0391.tl`);
    const win = tl.filter((x) => x[0] >= t0);
    const hellos = fake.log.slice(helloBase).filter((m) => m.t === 'hello');
    rec.reconnects = hellos.length;
    rec.rc = hellos.map((h) => (h.rc ? h.rc.why + (h.rc.code ? ':' + h.rc.code : '') : '-'));
    rec.dialogStates = [...new Set(win.map((x) => x[3]).filter((x) => x !== '-'))];
    rec.dialogShown = win.some((x) => ['down', 'reconnecting', 'update'].includes(x[3]));
    rec.dialogFirstMs = (() => { const e = win.find((x) => ['down', 'reconnecting', 'update'].includes(x[3])); return e ? e[0] - t0 : null; })();
    rec.connValues = [...new Set(win.map((x) => x[2]))];
    rec.connOffMs = (() => { let ms = 0; for (let i = 0; i < win.length; i++) if (win[i][2] === 'off') ms += (win[i + 1] ? win[i + 1][0] : Date.now()) - win[i][0]; return ms; })();
    rec.relinkSeen = win.some((x) => x[4] === 1);
    rec.states = [...new Set(win.map((x) => x[1]))];
    rec.leftReadyAtMs = (() => { const e = win.find((x) => x[1] !== 'ready'); return e ? e[0] - t0 : null; })();
    rec.timeline = win.map((x) => [x[0] - t0, x[1], x[2], x[3], x[4]]);
    rec.restoreAtMs = restoreAt - t0;
    rec.messages = texts().map((t) => {
      const m = user.msgs.get(t), says = st.says.slice(saysBase).filter((x) => x.text === t);
      const sids = new Set(says.map((x) => x.sid));
      const turns = st.turns.filter((x) => x.src && x.src.k === 'phone' && x.src.text === t).length;
      const first = says[0];
      return { phase: m.phase, clicks: m.clicks.length, manual: m.manual, arrived: says.length > 0, sids: sids.size, frames: says.length, turns,
        lostWithoutManual: !says.some((x) => x.sid && m.clicks.length && x.__at < (m.manual ? m.clicks[1] : Infinity)),
        clickToHostMs: first && m.clicks.length ? first.__at - m.clicks[0] : null, plannedToHostMs: first ? first.__at - m.plannedAt : null,
        blockedMs: m.clicks.length ? m.clicks[0] - m.plannedAt : null, reply: turnsJson.includes('echo: ' + t) };
    });
    rec.lost = rec.messages.filter((m) => !m.arrived).length;
    rec.lostWithoutManual = rec.messages.filter((m) => m.lostWithoutManual).length;
    rec.manualResends = user.manual;
    rec.dupSids = rec.messages.reduce((n, m) => n + Math.max(0, m.sids - 1), 0);
    rec.dupTurns = rec.messages.reduce((n, m) => n + Math.max(0, m.turns - 1), 0);
    rec.dupAnswered = rec.messages.reduce((n, m) => n + (m.frames - m.sids), 0);
    rec.noReply = rec.messages.filter((m) => m.arrived && !m.reply).length;
    rec.simEnd = sim.counters();
    rec.hostErrors = st.errors.slice(0, 5);
    rec.userErrors = user.errors.slice(0, 5);
    rec.pageProblems = p.problems.filter((x) => !/WebSocket|ERR_|net::/i.test(x)).slice(0, 5);
  } catch (e) {
    rec.harnessError = String(e && e.stack || e).slice(0, 600);
  } finally {
    user?.stop();
    try { await p?.dispose(); } catch { /* gone */ }
    await fake.stop().catch(() => {}); await sim.stop().catch(() => {});
  }
  return rec;
}

// ---------------------------------------------------------------- run
const plan = [];
for (const key of Object.keys(SCEN)) {
  if (ONLY.length && !ONLY.includes(key)) continue;
  for (const o of SCEN[key].outages) for (let k = 0; k < (o >= 30000 && !SCEN[key].lossy ? TRIALS_LONG : TRIALS); k++) plan.push([key, o, k]);
}
// longest first (S2 waits out the heartbeat), so the pool packs well
const cost = ([key, o]) => (key === 'S2' ? 130000 : 15000) + o;
plan.sort((a, b) => cost(b) - cost(a));
const web = await startWebServer();
const B = await launch();
const results = [];
const started = Date.now();
try {
  let next = 0;
  await Promise.all(Array.from({ length: Math.min(CONC, plan.length) }, async () => {
    while (next < plan.length) {
      const [key, o, k] = plan[next++];
      const r = await trial(B, web, key, o, k);
      results.push(r);
      writeFileSync(join(OUT, `${r.id}.json`), JSON.stringify(r, null, 1));
      console.log(`${r.id}: ${r.harnessError ? 'HARNESS ERROR ' + r.harnessError.split('\n')[0] : `ready ${r.stuck ? 'STUCK' : r.readyMs + ' ms'} · reconnects ${r.reconnects} [${r.rc.join(',')}] · dialog ${r.dialogShown ? r.dialogStates.join('/') : 'no'} · lost ${r.lost} (w/o manual ${r.lostWithoutManual}) · manual ${r.manualResends} · dup ${r.dupSids}/${r.dupTurns} · noReply ${r.noReply}`}`);
    }
  }));
} finally { await B.close(); await web.stop(); }

// ---------------------------------------------------------------- summary
const order = (a, b) => a.scenario.localeCompare(b.scenario) || a.outageMs - b.outageMs || a.trial - b.trial;
results.sort(order);
writeFileSync(join(OUT, 'trials.json'), JSON.stringify(results, null, 1));
const med = (xs) => { if (!xs.length) return null; const s = [...xs].sort((a, b) => a - b); const m = s.length >> 1; return s.length % 2 ? s[m] : Math.round((s[m - 1] + s[m]) / 2); };
const groups = new Map();
for (const r of results) { const g = `${r.scenario} ${r.name} ${r.outageMs / 1000}s`; if (!groups.has(g)) groups.set(g, []); groups.get(g).push(r); }
const rows = [];
for (const [g, rs] of groups) {
  const ok = rs.filter((r) => !r.harnessError), rd = ok.filter((r) => !r.stuck).map((r) => r.readyMs);
  const msgs = ok.flatMap((r) => r.messages);
  rows.push({ group: g, trials: rs.length, harnessErrors: rs.length - ok.length, readyMedian: med(rd), readyMax: rd.length ? Math.max(...rd) : null,
    stuck: ok.filter((r) => r.stuck).length, msgs: msgs.length, lost: ok.reduce((n, r) => n + r.lost, 0), lostWithoutManual: ok.reduce((n, r) => n + r.lostWithoutManual, 0),
    manual: ok.reduce((n, r) => n + r.manualResends, 0), dupSids: ok.reduce((n, r) => n + r.dupSids, 0), dupTurns: ok.reduce((n, r) => n + r.dupTurns, 0),
    noReply: ok.reduce((n, r) => n + r.noReply, 0), dialog: `${ok.filter((r) => r.dialogShown).length}/${ok.length}`,
    dialogStates: [...new Set(ok.flatMap((r) => r.dialogStates))].join('/') || '-', connOffMedian: med(ok.map((r) => r.connOffMs)),
    reconnects: ok.map((r) => r.reconnects).join(','), rc: [...new Set(ok.flatMap((r) => r.rc))].join(','),
    clickToHostMax: Math.max(0, ...msgs.map((m) => m.clickToHostMs ?? 0)), plannedToHostMax: Math.max(0, ...msgs.map((m) => m.plannedToHostMs ?? 0)),
    keptReadyMedian: med(ok.map((r) => (r.leftReadyAtMs ?? r.restoreAtMs))) });
}
const head = ['group', 'trials', 'readyMedian', 'readyMax', 'stuck', 'msgs', 'lost', 'lostWithoutManual', 'manual', 'dupSids', 'dupTurns', 'noReply', 'dialog', 'dialogStates', 'connOffMedian', 'keptReadyMedian', 'reconnects', 'rc', 'clickToHostMax', 'plannedToHostMax', 'harnessErrors'];
const md = [`# P0391 weak-signal — ${LABEL} (${new Date().toISOString()}, ${Math.round((Date.now() - started) / 1000)} s)`, '',
  '| ' + head.join(' | ') + ' |', '|' + head.map(() => '---').join('|') + '|', ...rows.map((r) => '| ' + head.map((h) => r[h] ?? '-').join(' | ') + ' |')].join('\n');
writeFileSync(join(OUT, 'summary.json'), JSON.stringify(rows, null, 1));
writeFileSync(join(OUT, 'summary.md'), md + '\n');
console.log('\n' + md + '\n\n→ ' + OUT);

// ---------------------------------------------------------------- verdict
const harness = results.filter((r) => r.harnessError).length + (results.length !== plan.length ? 1 : 0);
const fails = [];
for (const r of results) {
  if (r.harnessError) continue;
  if (r.stuck) fails.push(`${r.id}: stuck > ${READY_CAP} ms`);
  if (['S1', 'S2', 'S5'].includes(r.scenario) && !r.stuck && r.readyMs > TARGET_READY) fails.push(`${r.id}: ready ${r.readyMs} ms after restore > ${TARGET_READY}`);
  if (r.lostWithoutManual) fails.push(`${r.id}: ${r.lostWithoutManual} message(s) not delivered without a manual resend (${r.lost} never)`);
  if (r.dupSids || r.dupTurns) fails.push(`${r.id}: duplicates sids ${r.dupSids} turns ${r.dupTurns}`);
  if (r.noReply) fails.push(`${r.id}: ${r.noReply} auto repl(ies) not on the page`);
  if (r.scenario === 'S3' && (r.reconnects || r.dialogShown)) fails.push(`${r.id}: short dip → reconnects ${r.reconnects}, dialog ${r.dialogShown}`);
}
writeFileSync(join(OUT, 'verdict.json'), JSON.stringify({ measureOnly: MEASURE_ONLY, harnessErrors: harness, fails }, null, 1));
if (harness) { console.error(`HARNESS ERRORS: ${harness}`); process.exit(2); }
if (fails.length) {
  console.log(`${MEASURE_ONLY ? 'MEASURE (targets not met)' : 'FAIL'}: ${fails.length}\n  ` + fails.join('\n  '));
  if (!MEASURE_ONLY) process.exit(1);
} else console.log('PASS p0391-weak-signal: all acceptance targets met');
