#!/usr/bin/env node
// sim-phone — a simulated phone for test environments without a real phone.
//
// It is a real (headless) Chromium running the real Agent J web client. It never bypasses pairing: it shows the
// 6-digit safety code like a phone does, and a human (or the test) still types those 6 digits and the approval
// passphrase into the host (`agentj pair` / `agentj admin`). Node >= 22, no npm dependencies.
//
// Usage:
//   node sim-phone.mjs --link <pairing link> [--web <url>] [--profile <dir>] [--send "<text>"] [--approve | --deny] [--wait <s>]
//   node sim-phone.mjs --profile <dir> [--send "<text>"] [--approve | --deny] [--wait <s>]     (an already paired profile)
//
//   --link <url>     the pairing link: `agentj pair --no-qr` prints it; the `agentj admin` page shows it under 显示链接
//   --web <url>      the web client to open (default: the link's own origin, else https://m.agentj.app)
//   --profile <dir>  keep the browser profile (the device key and pairing) in <dir>, so later runs resume as the same phone
//   --send <text>    after pairing / resuming, send this message and print the replies
//   --approve        answer the next approval card with 批准 (allow); a card that needs the owner's fingerprint is refused (exit 8)
//   --deny           answer the next approval card with 拒绝 (deny)
//   --wait <s>       how long to wait for a reply / an approval card (default 60; pairing itself waits up to 180 s)
//
// Output (stdout, one event per line):
//   CODE 123456          the safety code the page shows — type it (and the passphrase) into the host
//   PAIRED               the host approved this phone (or a saved profile resumed: RESUMED)
//   SENT <text>          the message left the phone
//   REPLY <line>         one line of a finished reply from the computer (Agent or `agentj send`)
//   ASK <tool>: <line>   an approval card appeared (first line of what the Agent wants to run)
//   ANSWERED allow|deny  this tool pressed 批准 / 拒绝
//   ASK-RESULT <result>  what the host decided: allow | deny | timeout | gone
//   AGENT <status>       the Agent's status changed (idle | working | waiting | down …)
// Errors: one line on stderr, prefixed "sim-phone:".
//
// Exit codes:
//   0  done (paired / resumed; the reply arrived; the card was answered)
//   1  usage error (bad arguments, Node < 22)
//   2  no Chromium found or it did not start
//   3  pairing refused or failed (wrong code, expired / invalid link, revoked device, page error)
//   4  timed out waiting for the host to approve the pairing
//   5  --send: no reply within --wait seconds
//   6  --approve / --deny: no approval card within --wait seconds
//   7  not paired: no --link and the profile holds no paired computer (or it could not reconnect)
//   8  --approve: the card needs the owner's fingerprint; this simulated phone has none and never fakes one
import { spawn } from 'node:child_process';
import { mkdtempSync, readFileSync, existsSync, rmSync, mkdirSync, unlinkSync, realpathSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';
import { join, resolve, delimiter } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';

const DEFAULT_WEB = 'https://m.agentj.app';
/** The IndexedDB database the deployed web client keeps its device key and pairing in (`web/public/js/store.js` → ROOT_DB,
 *  store "kv"). The one place sim-phone names it; `test.mjs` checks it against store.js and
 *  `tests/sim_phone_live.mjs` (LIVE=1) against what m.agentj.app really creates. It kept the old name through the rename
 *  to Agent J — renaming it would lose every paired phone's key, so it is not a brand string. */
export const WEB_DB = 'agentjarvis';
const PAIR_WAIT_S = 180;
const EXIT = { ok: 0, usage: 1, chromium: 2, pairFailed: 3, pairTimeout: 4, noReply: 5, noCard: 6, notPaired: 7, needsOwner: 8 };

class Exit extends Error { constructor(code, msg) { super(msg); this.code = code; } }
const out = (line) => process.stdout.write(line + '\n');
const oneLine = (s) => String(s).replace(/[\r\n]+/g, ' ').trim();

const USAGE = `usage: node sim-phone.mjs --link <pairing link> [--web <url>] [--profile <dir>] [--send "<text>"] [--approve|--deny] [--wait <s>]
       node sim-phone.mjs --profile <dir> [--send "<text>"] [--approve|--deny] [--wait <s>]
For test environments without a real phone only; it never bypasses pairing (see README.md).`;

export function parseArgs(argv) {
  const a = { wait: 60 };
  for (let i = 0; i < argv.length; i++) {
    const k = argv[i];
    const val = () => { if (i + 1 >= argv.length) throw new Exit(EXIT.usage, `${k} needs a value`); return argv[++i]; };
    if (k === '--link') a.link = val();
    else if (k === '--web') a.web = val();
    else if (k === '--profile') a.profile = val();
    else if (k === '--send') a.send = val();
    else if (k === '--wait') a.wait = Number(val());
    else if (k === '--approve') a.answer = a.answer && a.answer !== 'allow' ? 'both' : 'allow';
    else if (k === '--deny') a.answer = a.answer && a.answer !== 'deny' ? 'both' : 'deny';
    else if (k === '-h' || k === '--help') a.help = true;
    else throw new Exit(EXIT.usage, `unknown argument ${k}`);
  }
  if (a.help) return a;
  if (a.answer === 'both') throw new Exit(EXIT.usage, '--approve and --deny are exclusive');
  if (!Number.isFinite(a.wait) || a.wait <= 0 || a.wait > 3600) throw new Exit(EXIT.usage, '--wait must be 1–3600 seconds');
  if (a.link !== undefined && !a.link.includes('#p=')) throw new Exit(EXIT.usage, '--link must be a pairing link (it contains #p=)');
  if (a.link === undefined && a.profile === undefined) throw new Exit(EXIT.usage, 'give --link, or --profile of an already paired phone');
  if (a.send !== undefined && !a.send.trim()) throw new Exit(EXIT.usage, '--send needs some text');
  let web = a.web;
  if (!web && a.link) { try { const u = new URL(a.link); if (/^https?:$/.test(u.protocol)) web = u.origin + u.pathname; } catch {} }
  web = web || DEFAULT_WEB;
  let u;
  try { u = new URL(web); } catch { throw new Exit(EXIT.usage, '--web is not a URL'); }
  if (!/^https?:$/.test(u.protocol)) throw new Exit(EXIT.usage, '--web must be http(s)');
  u.hash = '';
  a.web = u.toString();
  return a;
}

// ---------------------------------------------------------------- Chromium
export function findChromium(env = process.env) {
  if (env.CHROMIUM) return existsSync(env.CHROMIUM) ? env.CHROMIUM : null;
  if (existsSync('/usr/bin/chromium')) return '/usr/bin/chromium';
  for (const name of ['chromium', 'chromium-browser', 'google-chrome', 'google-chrome-stable']) {
    for (const dir of (env.PATH || '').split(delimiter)) {
      if (dir && existsSync(join(dir, name))) return join(dir, name);
    }
  }
  const mac = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
  return existsSync(mac) ? mac : null;
}

function cdp(wsUrl) {
  const ws = new WebSocket(wsUrl);
  let id = 0; const pending = new Map();
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) { const { res, rej } = pending.get(m.id); pending.delete(m.id); m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); }
  };
  const ready = new Promise((r, j) => { ws.onopen = r; ws.onerror = () => j(new Error('CDP connection failed')); });
  return {
    ready, close: () => { try { ws.close(); } catch {} },
    send: (method, params = {}) => new Promise((res, rej) => { const i = ++id; pending.set(i, { res, rej }); ws.send(JSON.stringify({ id: i, method, params })); }),
  };
}

export async function launch(bin, profileDir) {
  const persistent = !!profileDir;
  const profile = persistent ? resolve(profileDir) : mkdtempSync(join(tmpdir(), 'sim-phone-'));
  mkdirSync(profile, { recursive: true });
  const portFile = join(profile, 'DevToolsActivePort');
  if (existsSync(portFile)) { try { unlinkSync(portFile); } catch {} }   // a stale one from an earlier run
  const flags = ['--headless=new', `--user-data-dir=${profile}`, '--remote-debugging-port=0', '--remote-debugging-address=127.0.0.1',
    '--no-first-run', '--no-default-browser-check', '--disable-gpu', '--hide-scrollbars', '--disable-background-networking',
    '--disable-component-update', '--disable-sync', '--disable-extensions', '--mute-audio', '--password-store=basic'];
  if (process.getuid?.() === 0) flags.push('--no-sandbox');   // root in a container: Chromium refuses its sandbox
  const chrome = spawn(bin, [...flags, 'about:blank'], { stdio: ['ignore', 'ignore', 'pipe'] });
  let err = '';
  chrome.stderr.on('data', (d) => { err += d; if (err.length > 8000) err = err.slice(-4000); });
  let port;
  for (let i = 0; i < 150 && !port && chrome.exitCode === null; i++) {
    if (existsSync(portFile)) port = Number(readFileSync(portFile, 'utf8').split('\n')[0]) || undefined;
    if (!port) await sleep(100);
  }
  const cleanup = async () => {
    chrome.kill('SIGTERM');
    for (let i = 0; i < 30 && chrome.exitCode === null && chrome.signalCode === null; i++) await sleep(100);
    try { chrome.kill('SIGKILL'); } catch {}
    if (!persistent) rmSync(profile, { recursive: true, force: true });
  };
  if (!port) { await cleanup(); throw new Exit(EXIT.chromium, 'Chromium did not start' + (/profile|SingletonLock|in use/i.test(err) ? ' (is the profile in use by another sim-phone?)' : '')); }
  const version = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json();
  const browser = cdp(version.webSocketDebuggerUrl); await browser.ready;
  // The default browser context: its storage (IndexedDB = the device key and the paired computer) lives in the profile.
  const { targetId } = await browser.send('Target.createTarget', { url: 'about:blank' });
  const p = cdp(`ws://127.0.0.1:${port}/devtools/page/${targetId}`); await p.ready;
  await p.send('Runtime.enable'); await p.send('Page.enable');
  await p.send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
  const page = {
    goto: (url) => p.send('Page.navigate', { url }),
    send: (method, params) => p.send(method, params),        // P220: screenshots of the phone for e2e reports
    eval: async (expr) => {
      const r = await p.send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true });
      if (r.exceptionDetails) throw new Error('page: ' + (r.exceptionDetails.exception?.description || r.exceptionDetails.text));
      return r.result.value;
    },
  };
  return { page, close: async () => { p.close(); browser.close(); await cleanup(); } };
}

// ---------------------------------------------------------------- the phone
// Everything below only reads the page and presses the page's own buttons — the same things a person's thumb does.
const SNAPSHOT = `(async () => {
  const q = (s) => document.querySelector(s);
  const { S } = await import('/js/snap.js');              // the page's own state: the cards it holds, newest result included
  const st = q('#status'), pe = q('#pair-error');
  const seen = (a) => ({ id: a.id, tool: a.tool, summary: a.summary, state: a.state, passkey: a.passkey_required === true });
  const shown = (e) => !!e && !e.closest('[hidden]') && e.getClientRects().length > 0;
  return { state: st?.dataset.state || '', status: st?.textContent || '', pairError: pe && !pe.hidden ? pe.textContent : '', sas: (q('#sas')?.textContent || '').replace(/\\D/g, ''),
    asks: [...S.asks.values()].map(seen), lastAsk: S.lastAsk ? seen(S.lastAsk) : null,
    buttons: document.body.dataset.sheet === '1' && shown(q('#apprDeny')) && !q('#apprDeny').disabled ? q('#cmd')?.textContent || '' : null,
    composer: !!q('#input') && !q('#input').disabled && !q('#send').disabled, input: q('#input')?.value ?? '',
    booted: !!st && st.dataset.state !== 'idle' || shown(q('#rv-card')), agent: document.body.dataset.agent || '' };
})()`;
/** The conversation as the page reads it (its own history request over the paired session); null = no answer. */
const TURNS = (after) => `import('/js/snap.js').then((s) => s.history({ after: ${after}, limit: 50 })).then((h) => h && h.turns.map((t) =>
  ({ id: t.id, k: t.source.k, said: t.source.text, reply: t.reply, end: t.end })))`;
const LAST = `import('/js/snap.js').then((s) => s.history({ limit: 1 })).then((h) => h && (h.turns.length ? h.turns.at(-1).id : 0))`;
/** the page's word for a finished card → this tool's */
const RESULT = { approved: 'allow', denied: 'deny', timeout: 'timeout', expired: 'timeout', stopped: 'deny' };

export const BOOT = `(async () => {
  const dbs = indexedDB.databases ? await indexedDB.databases() : [];
  if (!dbs.some((d) => d.name === ${JSON.stringify(WEB_DB)})) return { device: false, paired: false };
  return await new Promise((res) => {
    const r = indexedDB.open(${JSON.stringify(WEB_DB)});
    r.onerror = () => res(null);
    r.onsuccess = () => {
      const db = r.result;
      if (!db.objectStoreNames.contains('kv')) { db.close(); return res({ device: false, paired: false }); }
      const tx = db.transaction('kv', 'readonly'), st = tx.objectStore('kv');
      const d = st.get('device'), h = st.get('host');
      tx.oncomplete = () => { db.close(); res({ device: !!d.result, paired: !!(h.result && h.result.approved) }); };
      tx.onerror = tx.onabort = () => { db.close(); res(null); };
    };
  });
})()`;

async function snapshot(page) {
  try { return await page.eval(SNAPSHOT); } catch { return null; }      // mid-navigation
}

async function waitFor(page, pred, ms) {
  const t0 = Date.now();
  let s = null;
  while (Date.now() - t0 < ms) {
    s = await snapshot(page);
    if (s) { const v = pred(s); if (v) return v; }
    await sleep(100);
  }
  return null;
}

async function run(a) {
  const bin = findChromium();
  if (!bin) throw new Exit(EXIT.chromium, 'no Chromium / Chrome found (set CHROMIUM=/path/to/chromium)');
  const { page, close } = await launch(bin, a.profile);
  try {
    await page.goto(a.web);
    // the client is up when it settled on a state (idle = not paired; connecting / waiting-host / ready = a saved pairing)
    // The client has booted once its device key is in its storage (the first thing it does); then it either shows 未配对 or
    // resumes the saved pairing. Read-only peek, and only at a database the client already created (never create it).
    let boot = null;
    for (let t0 = Date.now(); Date.now() - t0 < 20000 && !boot?.device; await sleep(150)) {
      const s = await snapshot(page);
      if (s && s.state === 'error' && /无法使用/.test(s.status)) throw new Exit(EXIT.pairFailed, 'the web client cannot run in this browser');
      boot = await page.eval(BOOT).catch(() => null);
    }
    if (!boot?.device) throw new Exit(EXIT.pairFailed, `the web client did not start at ${a.web}`);
    // main() has finished: it left "idle" for a saved pairing, or drew the unpaired page's own code — its last step, which also
    // drops a pairing started before it ("idle" alone is the HTML's first value)
    await waitFor(page, (s) => s.booted, 20000);

    if (a.link) {
      // The in-app 扫码 hands the QR's text to the client's startPairing(); the paste box + 开始配对 is the same call with
      // the same text — so we "scan" by pasting the link there (no new client path, no shortcut past the handshake).
      await page.eval(`(() => { const t = document.querySelector('#pair-link'); t.value = ${JSON.stringify(a.link)};
        t.dispatchEvent(new Event('input', { bubbles: true })); document.querySelector('#pair-go').click(); return true; })()`);
      const shown = await waitFor(page, (s) => (s.state === 'awaiting-approval' && /^\d{6}$/.test(s.sas)) ? s
        : s.pairError || ['error', 'revoked'].includes(s.state) ? { fail: s } : null, 60000);
      if (!shown) throw new Exit(EXIT.pairTimeout, 'no safety code: the computer did not answer (is `agentj serve` running, is the link fresh?)');
      if (shown.fail) throw new Exit(EXIT.pairFailed, `pairing did not start: ${oneLine(shown.fail.pairError || shown.fail.status)}`);
      out(`CODE ${shown.sas}`);
      const done = await waitFor(page, (s) => s.state === 'ready' ? s : ['error', 'revoked', 'idle'].includes(s.state) ? { fail: s } : null, PAIR_WAIT_S * 1000);
      if (!done) throw new Exit(EXIT.pairTimeout, `the computer did not approve within ${PAIR_WAIT_S} s`);
      if (done.fail) throw new Exit(EXIT.pairFailed, `pairing refused: ${oneLine(done.fail.status)}`);
      out('PAIRED');
    } else {
      if (!boot.paired) throw new Exit(EXIT.notPaired, 'this profile has no paired computer — run once with --link');
      const done = await waitFor(page, (s) => s.state === 'ready' ? s : s.state === 'revoked' ? { fail: s } : null, Math.max(30, a.wait) * 1000);
      if (!done) throw new Exit(EXIT.notPaired, 'could not reconnect to the paired computer (is `agentj serve` running?)');
      if (done.fail) throw new Exit(EXIT.pairFailed, 'this phone was removed from the computer (revoked)');
      out('RESUMED');
    }

    if (a.send === undefined && !a.answer) return EXIT.ok;
    const deadline = Date.now() + a.wait * 1000, left = () => Math.max(1, deadline - Date.now());
    const until = async (fn) => { while (Date.now() < deadline) { const v = await fn().catch(() => null); if (v !== null && v !== undefined && v !== false) return v; await sleep(150); } return null; };
    const first = await until(() => page.eval(LAST));       // everything up to here was said before this run
    if (first === null) throw new Exit(EXIT.noReply, `the computer did not answer the phone's history request within ${a.wait} s`);
    const base = await snapshot(page);
    const askSeen = new Set(), askDone = new Set(base?.lastAsk ? [base.lastAsk.id] : []), turnSeen = new Set();
    let lastAgent = base?.agent ?? '', answered = '', gotReply = false;
    if (a.send !== undefined) {
      await page.eval(`(() => { const t = document.querySelector('#input'); t.focus(); t.value = ${JSON.stringify(a.send)};
        t.dispatchEvent(new Event('input', { bubbles: true })); return true; })()`);
      if (!(await waitFor(page, (s) => s.composer, left()))) throw new Exit(EXIT.noReply, 'the page did not let the message be sent');
      await page.eval(`(() => { document.querySelector('#send').click(); return true; })()`);
      if (!(await waitFor(page, (s) => s.input === '', left()))) throw new Exit(EXIT.noReply, 'the computer did not take the message');
      out(`SENT ${oneLine(a.send)}`);                      // the page empties its box once the computer has the message
    }
    while (Date.now() < deadline) {
      const s = await snapshot(page);
      if (!s) { await sleep(100); continue; }
      if (s.state === 'revoked') throw new Exit(EXIT.pairFailed, 'this phone was removed from the computer (revoked)');
      if (s.agent !== lastAgent) { lastAgent = s.agent; if (s.agent) out(`AGENT ${s.agent}`); }
      for (const k of s.asks) {
        if (!askSeen.has(k.id)) { askSeen.add(k.id); out(`ASK ${oneLine(k.tool)}: ${oneLine(k.summary.split('\n')[0])}`); }
        if (!a.answer || answered || k.state !== 'open' || s.asks.length > 1 && s.buttons !== k.summary) continue;
        if (a.answer === 'allow' && k.passkey) throw new Exit(EXIT.needsOwner, "this card needs the owner's fingerprint: answer it on a real phone (sim-phone can only --deny it)");
        if (s.buttons === null) continue;                  // the sheet is still opening
        await page.eval(`(() => { document.querySelector(${JSON.stringify(a.answer === 'allow' ? '#apprAllow' : '#apprDeny')}).click(); return true; })()`);
        answered = k.id;
        out(`ANSWERED ${a.answer}`);
      }
      if (s.lastAsk && askSeen.has(s.lastAsk.id) && !askDone.has(s.lastAsk.id)) { askDone.add(s.lastAsk.id); out(`ASK-RESULT ${RESULT[s.lastAsk.state] ?? 'gone'}`); }
      for (const t of await page.eval(TURNS(first)).catch(() => null) ?? []) {
        if (t.end === 'open' || turnSeen.has(t.id)) continue;
        turnSeen.add(t.id);
        const text = t.k === 'cmd' ? '' : t.reply || (t.k === 'host' ? t.said : '');
        if (text) for (const line of text.split('\n')) out(`REPLY ${line}`);
        if (text && t.k === 'phone' && t.said.trim() === a.send?.trim()) gotReply = true;   // the answer to THIS message, not a heartbeat page
      }
      const idle = !s.agent || ['idle', 'down', 'none'].includes(s.agent);
      if ((a.send === undefined || gotReply && idle) && (!a.answer || answered && askDone.has(answered))) return EXIT.ok;
      await sleep(250);
    }
    if (a.answer && !answered) throw new Exit(EXIT.noCard, `no approval card within ${a.wait} s`);
    if (a.answer && !askDone.has(answered)) throw new Exit(EXIT.noCard, `the computer did not confirm the answer within ${a.wait} s`);
    if (a.send !== undefined && !gotReply) throw new Exit(EXIT.noReply, `no reply within ${a.wait} s`);
    return EXIT.ok;                                    // got what was asked; the Agent was still busy at the deadline
  } finally {
    await close();
  }
}

async function main() {
  const major = Number(process.versions.node.split('.')[0]);
  if (major < 22 || typeof WebSocket === 'undefined') { process.stderr.write('sim-phone: needs Node >= 22 (global WebSocket)\n'); return EXIT.usage; }
  let a;
  try { a = parseArgs(process.argv.slice(2)); } catch (e) {
    process.stderr.write(`sim-phone: ${e.message}\n${USAGE}\n`); return e.code ?? EXIT.usage;
  }
  if (a.help) { out(USAGE); return EXIT.ok; }
  try { return await run(a); } catch (e) {
    process.stderr.write(`sim-phone: ${oneLine(e.message)}\n`);
    return e instanceof Exit ? e.code : EXIT.pairFailed;
  }
}

const isMain = (() => { try { return realpathSync(process.argv[1]) === realpathSync(fileURLToPath(import.meta.url)); } catch { return false; } })();
if (isMain) {
  main().then((c) => process.exit(c));
}
