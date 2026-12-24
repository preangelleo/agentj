// vr-cloud-progress-card-1223: a long job's progress card inside 「在办事项」 (PROTOCOL §22.2).
//   node web/test/vr-cloud-progress-card-1223.mjs           the real page in Chromium against the stand-in host
//   node web/test/vr-cloud-progress-card-1223.mjs --real    real `agentj serve`, relay and `agentj busy run` jobs, from start
//                                                                       to end; the five states → AJ_SHOTS (needs wrangler on PATH)
// AJ_PC_ONLY=zh (or zh-390-light) keeps the combinations that start so; such parts can run side by side. Real clicks everywhere.
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync, chmodSync, appendFileSync, existsSync } from 'node:fs';
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitState, waitFor, evaluate, shoot, sleep } from './browser.mjs';

const REAL = process.argv.includes('--real'), ONLY = process.env.AJ_PC_ONLY || '';
const SHOTS = process.env.AJ_SHOTS || mkdtempSync(join(tmpdir(), 'aj-progress-card-'));
mkdirSync(SHOTS, { recursive: true });
let failed = 0, passed = 0;
const same = (got, want, what) => { const ok = JSON.stringify(got) === JSON.stringify(want); ok ? passed++ : failed++; console.log(`${ok ? 'PASS' : 'FAIL'}  ${what}${ok ? '' : `\n      got  ${JSON.stringify(got)}\n      want ${JSON.stringify(want)}`}`); };
const COMBOS = ['zh', 'en'].flatMap((lang) => [390, 1024].flatMap((width) => ['light', 'dark'].map((theme) => ({ lang, width, theme, name: `${lang}-${width}-${theme}` })))).filter((c) => !ONLY || c.name.startsWith(ONLY));

const q = (p, expr) => evaluate(p, expr);
const clickRow = async (p, id) => {
  const row = `[...document.querySelectorAll('#busyList li')].find((x) => x.dataset.taskId === ${JSON.stringify(id)})`;
  if (await q(p, `document.getElementById('busyDlg').hidden`)) await q(p, `document.getElementById('busyDots').click()`);
  if (!(await q(p, `document.getElementById('busyOne').hidden`))) await q(p, `document.getElementById('busyBack').click()`);
  await waitFor(p, `!!${row}`); await q(p, `${row}.click()`);
  await waitFor(p, `!document.getElementById('busyOne').hidden && !!document.querySelector('#busyOne .reply-component[data-task]')`);
};
const list = (p) => q(p, `[...document.querySelectorAll('#busyList li')].map((li) => ({ id: li.dataset.taskId, name: li.querySelector('span').textContent, line: li.querySelector('.busy-identity small').textContent, still: !!li.querySelector('i.still') }))`);
const card = (p) => q(p, `(() => { const c = document.querySelectorAll('#busyOne .reply-component[data-task]'); if (c.length !== 1) return c.length;
  return { title: c[0].querySelector('h3').firstChild.textContent.trim(), head: c[0].querySelector('h3 small')?.textContent || '', steps: [...c[0].querySelectorAll('.rc-step')].map((li) => [li.dataset.status, li.innerText.replace(/\\s+/g, ' ').trim()]) }; })()`);
/** Text inside the card, inside the window, uncovered, unclipped — and its contrast on what is really behind it. */
const audit = (p) => q(p, `(() => {
  const bad = [], box = document.querySelector('#busyOne .reply-component[data-task]'), R = (e) => e.getBoundingClientRect(), sq = R(document.querySelector('#busyDlg .sq'));
  if (document.documentElement.scrollWidth > innerWidth) bad.push('page scrolls sideways');
  const ctx = Object.assign(document.createElement('canvas'), { width: 1, height: 1 }).getContext('2d', { willReadFrequently: true });
  const rgba = (c) => { ctx.clearRect(0, 0, 1, 1); ctx.fillStyle = c; ctx.fillRect(0, 0, 1, 1); const d = ctx.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255]; };
  const over = (a, b) => [0, 1, 2].map((i) => a[i] * a[3] + b[i] * (1 - a[3])).concat(1);
  const lum = (c) => { const [r, g, b] = c.map((v) => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
  let low = 99, lines = 0;
  const walk = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
  for (let n; (n = walk.nextNode());) {
    if (!n.data.trim()) continue;
    const chain = []; for (let e = n.parentElement; e; e = e.parentElement) chain.push(e);
    let bg = [255, 255, 255, 1], alpha = 1;
    for (const e of [...chain].reverse()) bg = over(rgba(getComputedStyle(e).backgroundColor), bg);
    for (const e of chain) alpha *= +getComputedStyle(e).opacity;
    const ink = rgba(getComputedStyle(n.parentElement).color); ink[3] *= alpha;
    const [x, y] = [lum(over(ink, bg)), lum(bg)].sort((a, b) => b - a); low = Math.min(low, (x + .05) / (y + .05));
    const r = document.createRange(); r.selectNodeContents(n);
    for (const k of r.getClientRects()) {
      if (k.width < 1) continue; lines++;
      if (k.left < sq.left || k.right > sq.right + .5 || k.right > innerWidth || k.left < 0) bad.push('outside: ' + n.data);
      if (k.top < 0 || k.bottom > innerHeight || k.top < sq.top || k.bottom > sq.bottom) { bad.push('off screen: ' + n.data); continue; }
      const top = document.elementFromPoint((k.left + k.right) / 2, (k.top + k.bottom) / 2);
      if (!top || !box.contains(top)) bad.push('covered: ' + n.data);
    }
  }
  for (const e of [box, ...box.querySelectorAll('*')]) {
    if (e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).display !== 'inline') bad.push('wider than its box: ' + e.textContent.slice(0, 30));
    if (getComputedStyle(e).textOverflow === 'ellipsis') bad.push('ellipsis: ' + e.textContent.slice(0, 30));
  }
  if (!lines) bad.push('no text');
  return { bad: [...new Set(bad)], low: Math.round(low * 100) / 100 };
})()`);
async function clean(p, what) { const a = await audit(p); same(a.bad, [], what + ': no overflow, covering or cut'); same(a.low >= 4.5, true, `${what}: text contrast ${a.low}:1`); return a; }
const dismiss = (p) => q(p, `for (const id of ['phone-env-dismiss','confirm-no','a2hs-ok']) { const e = document.getElementById(id); if (e && e.getBoundingClientRect().height) e.click(); }`);

const W = { zh: { cut: '剪辑', check: '检查', out: '成品', a: '新品短片', b: '周报排版', note: '12 / 30 段', running: '进行中', done: '已完成', failed: '失败', unknown: '待核实', waiting: '等你', pending: '等待', last: '上次 12 / 30 段', quiet: '10 分钟没有新进展', none: '没有进行中的任务', at: '更新', ask: '用哪张封面？', code: '检查没通过，编号 3' },
  en: { cut: 'Edit', check: 'Check', out: 'Final video', a: 'Launch video', b: 'Weekly layout', note: '12 / 30 clips', unknown: 'Unconfirmed', last: 'Last: 12 / 30 clips', quiet: 'No news for 10 min', none: 'Nothing is running now', at: 'Updated', ask: 'Which cover?', code: 'Check failed, code 3' } };

// ------------------------------------------------------------------------------------------------ the page, stand-in host
async function page(env, c, { files = {} } = {}) {
  const { web, fake, B } = env;
  fake.reset(); fake.st.busyget = true;
  fake.st.prefs = { appearance: { theme: c.theme, language: c.lang }, voice: { speak_replies: false } };
  env.asked = [];
  fake.st.onApp = async (_c, m, send) => {
    if (m.t === 'busy_get') { env.asked.push(m.id); await send({ t: 'busy_info', r: m.r, id: m.id, item: { id: m.id, src: 'file' } }); return true; }
    if (m.t !== 'media_get') return false;
    const b = files[m.mid];
    await send(b ? { t: 'media_chunk', mid: m.mid, o: 0, d: b.toString('base64url'), last: true } : { t: 'media_err', mid: m.mid, why: 'gone' });
    return true;
  };
  const p = await newPage(B, c.width, c.width < 500 ? 844 : 768, c.theme, { allow: [web.url, fake.relay + '/'], touch: c.width < 500 });
  await navigate(p, fake.newPairing(web.url + '?lang=' + c.lang));
  await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready'); await dismiss(p);
  return p;
}
const T1 = 'run:0123456789ab', T2 = 'run:ba9876543210';
const AT = new Date(2026, 11, 23, 14, 6).getTime();
async function fakePart(env, c) {
  const w = W[c.lang], sec = Math.floor(Date.now() / 1000), word = (s) => q(p, `import('./js/t.js').then((m) => m.t('components.${s}'))`);
  const text = Buffer.from('hello\n'), mid = 'M'.repeat(22);
  const file = { mid, name: 'final.txt', mime: 'text/plain', kind: 'file', bytes: text.length, sha256: createHash('sha256').update(text).digest('hex'), ref: 0 };
  const p = await page(env, c, { files: { [mid]: text } });
  const { fake } = env;
  const steps = (...s) => [w.cut, w.check, w.out].map((label, i) => ({ label, status: s[i]?.[0] || 'pending', ...(s[i]?.[1] || {}) }));
  const mk = (task, state, st, more = {}) => ({ task, run: 1, seq: 5, at: AT, state, steps: st, ...more });
  const row = (id, label, x = {}) => ({ id, who: null, kind: 'temp', label, since: sec - 60, c: id === T1 ? 0 : 1, ...x });
  const send = (tasks, ended, n = tasks.length) => fake.send({ t: 'busy', by: 'Agent J', tasks, task_count: n, unknown_count: 0, live_process_count: n, ...(ended ? { ended } : {}) });
  const running = mk(T1, 'active', steps(['active', { note: w.note }]));
  try {
    // list + card, two jobs side by side
    await send([row(T1, w.a, { card: running }), row(T2, w.b, { card: mk(T2, 'active', steps(['done'], ['active'])) })]);
    await waitFor(p, `document.getElementById('busyDots').dataset.n === '2'`);
    await q(p, `document.getElementById('busyDots').click()`); await waitFor(p, `document.querySelectorAll('#busyList li').length === 2`);
    let rows = await list(p);
    same([rows[0].line.startsWith(`${w.cut} ${w.note}`), rows[1].line.startsWith(`${w.check} ${await word('active')}`)], [true, true], `${c.name}: each row starts with its own step — ${rows.map((r) => r.line).join(' | ')}`);
    writeFileSync(join(SHOTS, `fake-list-${c.name}.png`), await shoot(p));
    const look = async (what, card1, want, head, ended) => {
      if (ended) await send([], [row(T1, w.a, { card: card1, ended: sec })]); else await send([row(T1, w.a, { card: card1 }), row(T2, w.b, { card: mk(T2, 'active', steps(['done'], ['active'])) })]);
      await waitFor(p, `document.getElementById('busyDots').dataset.n === '${ended ? 0 : 2}'`);
      if (await q(p, `document.getElementById('busyOne').hidden || document.getElementById('busyDlg').hidden`)) await clickRow(p, T1);
      await waitFor(p, `[...document.querySelectorAll('#busyOne .rc-step')].map((x) => x.dataset.status).join() === ${JSON.stringify(want.map((x) => x[0]).join())}`);
      const got = await card(p);
      same([got.title, got.steps.map((s) => s[0]), want.map((x, i) => x.slice(1).every((t) => got.steps[i][1].includes(t)))], [w.a, want.map((x) => x[0]), want.map(() => true)], `${c.name}: ${what}`);
      same([got.head.includes('14:06'), head ? got.head.includes(head) : true], [true, true], `${c.name}: ${what} — ${got.head}`);
      await clean(p, `${c.name}: ${what}`);
    };
    await look('running', running, [['active', w.cut, w.note], ['pending'], ['pending']]);
    same((await card(p)).steps.some((s) => s[1].includes(w.b)), false, `${c.name}: the other job is not on this card`);
    await look('waiting for the owner', mk(T1, 'waiting', steps(['waiting', { note: w.ask }])), [['waiting', await word('waiting'), w.ask], ['pending'], ['pending']]);
    await look('unconfirmed', mk(T1, 'unknown', steps(['unknown', { note: w.note, old: true }])), [['unknown', w.unknown, w.last], ['pending'], ['pending']]);
    await look('quiet for ten minutes', { ...running, quiet: 10 }, [['active', w.note], ['pending'], ['pending']], w.quiet);
    // the computer out of reach: unconfirmed at once, and back
    await look('running again', running, [['active', w.note], ['pending'], ['pending']]);
    fake.setUp(false); await waitFor(p, `document.body.dataset.conn === 'off' && document.querySelector('#busyOne .rc-step').dataset.status === 'unknown'`, 15000);
    let got = await card(p);
    same([got.steps.map((s) => s[0]), got.steps[0][1].includes(w.last)], [['unknown', 'unknown', 'unknown'], true], `${c.name}: offline → unconfirmed, with the last note`);
    await sleep(400); await clean(p, `${c.name}: offline`); writeFileSync(join(SHOTS, `fake-offline-${c.name}.png`), await shoot(p));
    fake.setUp(true); await waitFor(p, `document.body.dataset.conn === 'on'`, 20000);
    await send([row(T1, w.a, { card: running }), row(T2, w.b)]);
    await waitFor(p, `document.querySelector('#busyOne .rc-step')?.dataset.status === 'active'`); same(true, true, `${c.name}: back online → running`);
    // ended: still here, not counted, one robot at rest as the way in
    const failedCard = mk(T1, 'failed', steps(['done'], ['failed', { note: w.code }]).slice(0, 2), { over: true });
    await look('failed', failedCard, [['done'], ['failed', await word('failed'), w.code]], '', true);
    const doneCard = mk(T1, 'done', steps(['done'], ['done'], ['done', { file: { name: 'final.txt', item: file } }]), { over: true });
    await look('done', doneCard, [['done'], ['done'], ['done', 'final.txt']], '', true);
    writeFileSync(join(SHOTS, `fake-done-${c.name}.png`), await shoot(p));
    env.asked.length = 0; await q(p, `document.getElementById('busyBack').click()`); await sleep(100); rows = await list(p);
    same([rows.map((r) => [r.id, r.name, r.still]), rows[0].line.startsWith(await word('done')), rows[0].line.includes('14:06'), await q(p, `document.getElementById('busyTitle').textContent`), await q(p, `document.getElementById('busyDots').dataset.n`)],
      [[[T1, w.a, true]], true, true, w.none, '0'], `${c.name}: ended job listed, nothing counted — ${rows[0].line}`);
    await q(p, `document.getElementById('busyClose').click()`); await waitFor(p, `document.getElementById('busyDlg').hidden`); await sleep(1200);
    same(await q(p, `(() => { const b = document.getElementById('busyDots'), i = b.querySelectorAll('i.rb'); return [b.hidden, i.length, [...i].every((x) => x.classList.contains('still')), b.getAnimations({ subtree: true }).filter((a) => a.playState === 'running').length]; })()`),
      [false, 1, true, 0], `${c.name}: one robot at rest, no dance`);
    // the finished file opens where a reply's file opens
    await clickRow(p, T1);
    const node = await q(p, `(window.__a = document.querySelector('#busyOne a')).focus(), 1`); await send([], [row(T1, w.a, { card: doneCard, ended: sec })]); await sleep(150);
    same([node, await q(p, `document.activeElement === window.__a && window.__a.isConnected`)], [1, true], `${c.name}: an unchanged card keeps its focus`);
    await q(p, `window.__a.click()`);
    await waitFor(p, `document.getElementById('busyDlg').hidden && document.elementFromPoint(innerWidth / 2, innerHeight / 2) && document.body.innerText.includes('hello')`);
    same(true, true, `${c.name}: the finished file opens`);
    writeFileSync(join(SHOTS, `fake-file-${c.name}.png`), await shoot(p));
    await navigate(p, env.web.url + '?lang=' + c.lang); await waitState(p, 'ready'); await dismiss(p);
    // a file that is gone / a name without a link
    await send([], [row(T1, w.a, { card: mk(T1, 'done', steps(['done'], ['done', { file: { name: 'none.txt' } }], ['done', { file: { name: 'gone.txt', item: { ...file, mid: 'G'.repeat(22), name: 'gone.txt' } } }]), { over: true }) })]);
    await waitFor(p, `!document.getElementById('busyDots').hidden`); await clickRow(p, T1);
    same(await q(p, `[...document.querySelectorAll('#busyOne a')].map((a) => a.textContent)`), ['gone.txt'], `${c.name}: no file, no link`);
    await q(p, `document.querySelector('#busyOne a').click()`); await waitFor(p, `document.querySelector('#busyOne a').textContent === 'gone.txt' && /\\S/.test(document.querySelector('#toast, .toast')?.textContent || '')`);
    same(await q(p, `document.getElementById('busyDlg').hidden`), false, `${c.name}: a file that is gone says so and stays on the card`);
    // a job without steps, an old computer, garbage: as before
    await send([row(T1, w.a)], []); await waitFor(p, `document.getElementById('busyDots').dataset.n === '1'`); await q(p, `document.getElementById('busyBack').click()`); await sleep(100);
    rows = await list(p); const before = rows[0].line;
    await q(p, `document.querySelector('#busyList li').click()`); await waitFor(p, `!document.getElementById('busyOne').hidden`);
    same(await q(p, `[!!document.querySelector('#busyOne .bo-what'), document.querySelectorAll('#busyOne .reply-component').length]`), [true, 0], `${c.name}: a job without steps keeps its old view (${before})`);
    for (const bad of [{ task: T1 }, { task: T1, steps: 'x', state: 'active' }, { task: T1, state: 'dancing', steps: steps(['active']) }, 7]) await send([row(T1, w.a, { card: bad })], [row(T2, w.b), null, 3]);
    await sleep(200); await q(p, `document.getElementById('busyBack').click()`); same((await list(p)).map((r) => r.id), [T1], `${c.name}: a broken card is ignored`);
    await send([], []); await waitFor(p, `document.getElementById('busyDlg').hidden`); same(true, true, `${c.name}: nothing left → closed`);
    same([p.problems.filter((x) => !/WebSocket|ERR_|net::/.test(x)), p.offsite], [[], []], `${c.name}: no page error, nothing off-site`);
  } catch (e) { writeFileSync(join(SHOTS, `fake-ERROR-${c.name}.png`), await shoot(p)); console.log('page problems', p.problems); throw e; } finally { await p.dispose(); }
}

// ------------------------------------------------------------------------------------------------ the real thing
async function realPart(web, B) {
  const HERE = dirname(fileURLToPath(import.meta.url));
  const { HostProc } = await import('../../tests/lib/host.mjs');
  const { startLocalRelay } = await import('../../relay/test/local_relay.mjs');
  const relay = await startLocalRelay({}), tmp = mkdtempSync(join(tmpdir(), 'aj-pc-real-')), work = join(tmp, 'work'), bin = join(tmp, 'bin');
  mkdirSync(work); mkdirSync(bin);
  writeFileSync(join(bin, 'claude'), `#!/bin/sh\nexec python3 ${join(HERE, '../../host/tests/fakeclaude.py')} "$@"\n`); chmodSync(join(bin, 'claude'), 0o700);
  // The product's own entry for the jobs, not the recording launcher.
  const host = join(HERE, '../../host'), agentj = join(bin, 'agentj');
  writeFileSync(agentj, `#!/bin/sh\nPYTHONPATH=${host} exec ${process.env.AJ_PYTHON || join(host, '.venv/bin/python')} -m agentj.cli "$@"\n`); chmodSync(agentj, 0o700);
  const h = new HostProc({ relay: relay.url, web: web.url.replace(/\/$/, ''), env: { AGENTJ_CLAUDE_BIN: join(bin, 'claude'), AGENTJ_TEST_PASSKEY_ORIGIN: 'loopback', AGENTJ_SERVICE_NAME: 'pc1223-never-a-unit', PATH: bin + ':' + process.env.PATH } }).init({ workingRoot: work });
  h.run(['agent', 'claude', '--dir', work]);
  await h.serve();
  const Q = (lang) => `?relay=${encodeURIComponent(relay.url)}&lang=${lang}`, base = web.url.replace('127.0.0.1', 'localhost').replace(/\/$/, '') + '/';
  const jobs = [];
  // A real job: `agentj busy run` starts bash, which runs the lines this test appends to its file — each step is the job's own.
  const job = (lang, label) => { const f = join(work, `${lang}-${jobs.length}.sh`); writeFileSync(f, '');
    const child = spawn(agentj, ['busy', 'run', '--label', label, '--', 'bash', '-c', `n=0; while :; do n=$((n+1)); while [ "$(wc -l < "$0")" -lt $n ]; do sleep .1; done; eval "$(sed -n "$n"p "$0")"; done`, f], { env: h.env, cwd: work, stdio: 'ignore', detached: true });
    const j = { lang, label, do: (line) => appendFileSync(f, line + '\n'), child, end: new Promise((r) => child.on('exit', r)) }; jobs.push(j); return j; };
  const wire = () => JSON.parse(h.run(['busy', 'list', '--json']));
  const find = (j) => { const m = wire(); return [...m.tasks, ...(m.ended || [])].find((x) => x.label === j.label); };
  const until = async (ok, what, ms = 150000) => { const end = Date.now() + ms; for (;;) { let v; try { v = await ok(); } catch { v = null; } if (v) return v; if (Date.now() > end) throw new Error('timeout: ' + what + '\n' + JSON.stringify(wire()).slice(0, 1500) + '\n' + h.stderr.slice(-600)); await sleep(250); } };
  const phone = async (c) => {
    const p = await newPage(B, c.width, c.width < 500 ? 844 : 768, c.theme, { allow: [base, relay.url], touch: c.width < 500 });
    await p.send('Emulation.setTimezoneOverride', { timezoneId: Intl.DateTimeFormat().resolvedOptions().timeZone });
    const pr = await h.pair(); await navigate(p, base + Q(c.lang) + pr.link.slice(pr.link.indexOf('#')));
    await waitState(p, 'awaiting-approval', 20000);
    const sas = (await q(p, `document.querySelector('#sas').textContent`)).replace(/\D/g, ''); await pr.waitPrompt(); pr.typeCode(sas); await pr.exited;
    await waitState(p, 'ready', 25000); await sleep(1500); await dismiss(p); await sleep(300); await dismiss(p);
    return p;
  };
  const as = async (p, c) => {
    const height = c.width < 500 ? 844 : 768;
    await p.send('Emulation.setDeviceMetricsOverride', { width: c.width, height, deviceScaleFactor: 2, mobile: c.width < 500 });
    await p.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: c.theme }] });
    h.run(['config', 'set', 'appearance.language', c.lang]);          // the words follow the computer's setting
    await navigate(p, base + Q(c.lang)); await waitState(p, 'ready', 25000); await dismiss(p);
    await waitFor(p, `import('./js/t.js').then((m) => m.lang() === '${c.lang}')`, 15000);
    await waitFor(p, `document.getElementById('busyDots').querySelectorAll('i').length > 0`, 15000);
  };
  const shotAll = async (p, state, pick, more = async () => {}) => {
    for (const c of COMBOS) {
      await as(p, c); const j = pick(c.lang), x = find(j);
      if (state === 'running' || state === 'done') { await q(p, `document.getElementById('busyDots').click()`); await sleep(500); writeFileSync(join(SHOTS, `list-${state}-${c.name}.png`), await shoot(p)); }
      await clickRow(p, x.id); await more(p, c, j); await sleep(350);
      const got = await card(p); same(got.title, j.label, `real ${state} ${c.name}: ${got.head} ${got.steps.map((s) => s[1]).join(' | ')}`);
      await clean(p, `real ${state} ${c.name}`); writeFileSync(join(SHOTS, `card-${state}-${c.name}.png`), await shoot(p));
    }
  };
  try {
    const p = await phone(COMBOS[0]);
    const J = { zh: job('zh', W.zh.a), en: job('en', W.en.a) };
    for (const l of ['zh', 'en']) { const w = W[l], n = (s) => `'${s}'`; J[l].do(`agentj busy step plan cut=${n(w.cut)} check=${n(w.check)} out=${n(w.out)}`); J[l].do(`agentj busy step cut active ${n(w.note)}`); }
    await until(() => ['zh', 'en'].every((l) => find(J[l])?.card?.steps[0].note === W[l].note), 'both jobs report');
    await shotAll(p, 'running', (l) => J[l]);
    // the question is really open on the host; the job names it
    await q(p, `document.getElementById('busyClose').click()`);
    await q(p, `(() => { const i = document.getElementById('input'); i.focus(); i.value = ${JSON.stringify('ASK: ' + JSON.stringify([{ question: W.zh.ask, header: 'cover', options: [{ label: 'A', description: '' }, { label: 'B', description: '' }] }]))}; i.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('send').click(); })()`);
    const ev = await h.until(() => h.events.find((e) => /question|ask/i.test(e.ev || '') && (e.q || e.id || e.qid)), 30000, 'question open');
    const qid = ev.q || ev.qid || ev.id;
    for (const l of ['zh', 'en']) J[l].do(`agentj busy step cut waiting '${W[l].ask}' --ask '${qid}'`);
    await until(() => ['zh', 'en'].every((l) => find(J[l]).card.state === 'waiting'), 'waiting');
    await shotAll(p, 'waiting', (l) => J[l]);
    // serve stops: this phone says unconfirmed; the jobs go on writing; a new serve reads on from there
    const c0 = COMBOS[0]; await clickRow(p, find(J[c0.lang]).id);
    await h.stop(); await waitFor(p, `document.body.dataset.conn === 'off' && document.querySelector('#busyOne .rc-step').dataset.status === 'unknown'`, 30000);
    same((await card(p)).steps[0][0], 'unknown', 'real: the computer went away → unconfirmed'); await sleep(400); await clean(p, 'real: offline'); writeFileSync(join(SHOTS, `card-offline-${c0.name}.png`), await shoot(p));
    for (const l of ['zh', 'en']) J[l].do(`agentj busy step cut done; agentj busy step check -- true; agentj busy step out active`);
    await h.serve(); await waitFor(p, `document.body.dataset.conn === 'on' && document.querySelector('#busyOne .rc-step:last-child')?.dataset.status === 'active'`, 60000);
    same((await card(p)).steps.map((s) => s[0]), ['done', 'done', 'active'], 'real: back online after a serve restart → the steps written meanwhile');
    // another phone sees the same card
    const p2 = await phone(COMBOS.at(-1)); await waitFor(p2, `document.getElementById('busyDots').dataset.n === '2'`, 15000); await clickRow(p2, find(J[c0.lang]).id);
    same((await card(p2)).steps.map((s) => s[0]), (await card(p)).steps.map((s) => s[0]), 'real: a second phone shows the same card'); await p2.dispose();
    // the end, with a file
    for (const l of ['zh', 'en']) J[l].do(`echo finished-${l} > final-${l}.txt; agentj busy step out done --file final-${l}.txt; exit 0`);
    same(await Promise.all([J.zh.end, J.en.end]), [0, 0], 'real: both jobs ended by themselves');
    await until(() => wire().task_count === 0 && wire().ended.length === 2, 'ended');
    await shotAll(p, 'done', (l) => J[l]);
    const l0 = COMBOS.at(-1).lang; await q(p, `document.querySelector('#busyOne a').click()`);
    await waitFor(p, `document.getElementById('busyDlg').hidden && document.body.innerText.includes('finished-${l0}')`, 15000); same(true, true, 'real: the finished file opens from the card'); writeFileSync(join(SHOTS, `file-${COMBOS.at(-1).name}.png`), await shoot(p));
    // failed by exit code; killed together with its wrapper → unconfirmed
    const F = { zh: job('zh', W.zh.b), en: job('en', W.en.b) }, K = { zh: job('zh', W.zh.a + ' 2'), en: job('en', W.en.a + ' 2') };
    for (const l of ['zh', 'en']) for (const j of [F[l], K[l]]) { const w = W[l]; j.do(`agentj busy step plan cut='${w.cut}' check='${w.check}' out='${w.out}'`); j.do(`agentj busy step cut active '${w.note}'`); }
    for (const l of ['zh', 'en']) F[l].do(`agentj busy step cut done; agentj busy step check -- sh -c 'exit 3'; exit $?`);
    same(await Promise.all([F.zh.end, F.en.end]), [0, 0], 'real: `busy run` itself ends 0 outside a harness, as before (ADR-0313)');
    await until(() => ['zh', 'en'].every((l) => find(K[l])?.card?.steps[0].note === W[l].note && find(F[l]).card.state === 'failed'), 'failed + two alive');
    same(wire().task_count, 2, 'real: only the two live jobs are counted');
    await shotAll(p, 'failed', (l) => F[l]);
    for (const l of ['zh', 'en']) { const pid = find(K[l]).source.pid; process.kill(K[l].child.pid, 'SIGKILL'); try { process.kill(-pid, 'SIGKILL'); } catch { process.kill(pid, 'SIGKILL'); } }
    await until(() => wire().task_count === 0, 'killed jobs gone', 130000);
    await shotAll(p, 'unknown', (l) => K[l]);
    same(wire().ended.map((x) => x.card.state).sort(), ['done', 'done', 'failed', 'failed', 'unknown', 'unknown'], 'real: six ended cards, each with its own end');
    await p.dispose();
  } finally { for (const j of jobs) try { process.kill(-j.child.pid, 'SIGKILL'); } catch { /* ended */ } await h.stop().catch(() => {}); await relay.stop(); }
}

const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*' });
const B = await launch({ args: existsSync('/.dockerenv') || process.env.AJ_NO_SANDBOX ? ['--no-sandbox'] : [] });
try {
  if (REAL) await realPart(web, B);
  else { const fake = await startFakeHost(); try { for (const c of COMBOS) await fakePart({ web, fake, B }, c); } finally { await fake.stop(); } }
} catch (e) { failed++; console.log('FAIL  ' + (e.stack || e)); } finally { await B.close(); await web.stop(); }
console.log(`${REAL ? 'real' : 'page'}: ${passed} passed, ${failed} failed; pictures in ${SHOTS}`);
process.exitCode = failed ? 1 : 0;
