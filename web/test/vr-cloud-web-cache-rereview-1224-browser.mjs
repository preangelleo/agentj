// vr-cloud-web-cache-review-1224, second round (after the repair c238adfd4e): what the first round's script does not ask. Same rules:
// PROBLEM = still there, CLEAN = not. Findings R1…: .jarvis/SECURITY-vr-cloud-web-cache-1224.md, 「复审」.
//   AJ_PLAYWRIGHT_MODULE=<playwright> node test/vr-cloud-web-cache-rereview-1224-browser.mjs [--strict] [part …]
import { createRequire } from 'node:module';
import { handle } from '../worker.ts';
import { startFakeHost } from './fakehost.mjs';
import { deployed, release, secureSite, TRUST } from './vr-cloud-web-cache-1224-lib.mjs';

const pw = createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE || 'playwright');
const args = process.argv.slice(2), strict = args.includes('--strict'), parts = args.filter((a) => a !== '--strict');
const mark = (v) => ({ 'app.js': (s) => `${s}\nwindow.__app = '${v}';\n` });
const [A, B] = await Promise.all([release('9.0.1', mark('A')), release('9.0.2', mark('B'))]);
const [onlyA, BoverA] = await Promise.all([deployed(A), deployed(B, A)]);
const WORDS = JSON.parse(A.all.get('cache-generations.json')).current.paths.find((p) => p.startsWith('js/locale-zh.'));
const browser = await pw.chromium.launch({ args: [TRUST] });
const phone = () => browser.newContext({ viewport: { width: 412, height: 915 }, isMobile: true, hasTouch: true, locale: 'zh-CN' });
const verdicts = [], note = (id, text) => console.log(`     ${id}: ${text}`);
const verdict = (id, clean, text) => { verdicts.push(clean); console.log(`${clean ? 'CLEAN  ' : 'PROBLEM'} ${id}: ${text}`); };
const runs = (page, ms = 15000) => page.waitForFunction(() => window.__app, null, { timeout: ms }).then(() => true, () => false);
const evil = (page) => page.evaluate(() => ({ ran: window.__evil || [], css: getComputedStyle(document.documentElement).getPropertyValue('--evil') }));
const loads = (site) => site.log.filter((x) => /^\/(?:\?|$)/.test(x.path)).length;
/** The file with a line of the attacker's at its end. */
const changed = (p, body) => { const kind = /\.(m?js|css)$/.exec(p)?.[1]; return kind && Buffer.concat([body, Buffer.from(kind === 'css' ? '\nhtml{--evil:1}\n' : `\n;(globalThis.__evil ||= []).push(${JSON.stringify(p)});\n`)]); };
/** The attacker also decides the headers. It matters: Chromium asks again for a refused module, now unchecked, only when it may not be kept. */
const unkept = (h, body) => { if (body) h['cache-control'] = 'no-store'; return body; };
const nameOf = (url) => /^\/r\/[^/]+\/([^?]+)/.exec(url)?.[1];
const pair = async (site, context, fake) => { const page = await context.newPage(); await page.goto(fake.newPairing(site.url)); await page.waitForFunction(() => window.__ajState === 'awaiting-approval'); await fake.approve(); await page.waitForFunction(() => window.__ajState === 'ready'); return page; };
/** Everything the page can load later, through its own code; twice, because a second try is where a check gets lost. */
const later = (page) => page.evaluate(async () => {
  const dir = /^\/r\/[^/]+\//.exec(new URL(document.querySelector('script[type="module"]').src).pathname)[0], mod = (p) => import(dir + p), out = {};
  const [release, scan, preview] = await Promise.all(['js/release.js', 'js/scan.js', 'js/preview.js'].map(mod));
  for (let i = 0; i < 2; i++) {
    const say = (k, v) => { (out[k] ||= []).push(v); };
    await scan.loadQrDecoder(); say('qr', !!window.jsQR);
    for (const p of ['js/assist-viewer.js', 'js/terminal.js', 'js/termpty.js']) say(p, await release.guarded(p).then(() => mod(p)).then(() => true, () => false));
    const bytes = new TextEncoder().encode('%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 99 99]>>endobj\ntrailer<</Root 1 0 R>>');
    for (const kind of Object.keys(preview.LIBS)) if (kind !== 'pdfWorker') {   // the same element preview.js adds, with the integrity release.js gives it
      const path = preview.LIBS[kind], s = document.createElement('script'); if (/\.mjs$/.test(path)) s.type = 'module'; s.integrity = release.integrity(path); s.src = release.asset(path);
      say(kind, await new Promise((go) => { s.onload = () => go(true); s.onerror = () => go(false); document.head.append(s); }));
    }
    say('pdf opened', window.pdfjsLib ? await (async () => { window.pdfjsLib.GlobalWorkerOptions.workerSrc = new URL(release.asset(preview.LIBS.pdfWorker), location.href).href; const d = await window.pdfjsLib.getDocument({ data: bytes.slice() }).promise; return d.numPages === 1; })().catch(() => false) : false);
  }
  return out;
});

const jobs = {
  /** Control: the same page with its list of modules but without release-start.js; the entry comes with the list, or after the browser
   *  has refused the changed module. If nothing ran in the second case, the other parts would prove nothing. */
  async control() {
    const naive = (late) => async (req, env) => {
      const h = new Headers(req.headers); if (new URL(req.url).pathname === '/') h.delete('accept-encoding'); const res = await handle(new Request(req, { headers: h }), env); if (new URL(req.url).pathname !== '/') return res;
      const html = await res.text(), list = /<template id="aj-modules">\n([\s\S]*?)<\/template>/.exec(html)[1], entry = /<link[^>]*href="([^"]+)" (integrity="[^"]+") data-aj-entry>/.exec(list);
      return new Response(html.replace(/<script src="[^"]*release-(?:start|heal)\.js"[^>]*><\/script>/g, '').replace(/<template id="aj-modules">[\s\S]*?<\/template>/, '').replace('</head>', `${list}${late ? '' : `<script type="module" src="${entry[1]}" ${entry[2]}></script>`}</head>`), { headers: res.headers });
    };
    for (const [label, h, late] of [['list and entry together', naive(false), false], ['the entry after the list was refused', naive(true), true], ['release-start.js', handle, false]]) {
      const site = await secureSite({ handle: h, read: onlyA.read }), context = await phone();
      try {
        site.tamper = (url, body, h) => (nameOf(url) === 'js/relay.js' ? unkept(h, changed('js/relay.js', A.files.get('js/relay.js'))) : null);
        const page = await context.newPage(); await page.goto(site.url);
        if (late) await page.evaluate(() => { const e = document.querySelector('[data-aj-entry]'), s = document.createElement('script'); s.type = 'module'; s.integrity = e.integrity; s.src = e.href; document.head.append(s); });
        await runs(page, 5000); const ran = (await evil(page)).ran.length > 0, times = site.log.filter((x) => nameOf(x.path) === 'js/relay.js').length;
        if (h !== handle) note('control', `${label}: a changed js/relay.js runs=${ran}, asked for ${times} times${late && !ran ? ' (THIS SCRIPT PROVES NOTHING)' : ''}`); else verdict('control', !ran, `${label}: a changed js/relay.js runs=${ran}`);
      } finally { await context.close(); site.stop(); }
    }
  },
  /** The server gives every file right the first time and changed from then on: any second, unchecked fetch of one page shows itself. */
  async refetch() {
    const site = await secureSite({ handle, read: onlyA.read }), fake = await startFakeHost(), context = await phone(), times = new Map();
    site.tamper = (url, body, h) => { const p = nameOf(url); if (!p) return null; h['cache-control'] = 'no-store'; const n = (times.get(url) || 0) + 1; times.set(url, n); return n > 1 ? changed(p, A.files.get(p)) || null : null; };
    try {
      const page = await pair(site, context, fake); await fake.addTurn({ k: 'phone', dev: 'other', name: 'iPhone', text: '？' }, '```js\nconst a = 1;\n```\n\n$$a^2$$\n\n```mermaid\ngraph TD; A-->B;\n```\n'); await page.waitForTimeout(2500);
      const got = await later(page), e = await evil(page), twice = [...times].filter(([, n]) => n > 1).map(([u, n]) => `${nameOf(u)}×${n}`), names = new Set(site.log.map((x) => nameOf(x.path)).filter((p) => /\.(m?js|css)$/.test(p || '')));
      const listed = await page.evaluate(() => [...document.querySelectorAll('[integrity]')].map((n) => (n.src || n.href).replace(/^.*?\/r\/[^/]+\//, '').split('?')[0]));
      note('refetch', `${names.size} scripts and styles asked for, ${times.size} addresses; asked for twice: ${twice.join(' ') || 'none'}; loaded later: ${JSON.stringify(got)}`);
      note('refetch', `asked for although no element with an integrity names them now: ${[...names].filter((p) => !listed.includes(p)).join(' ') || 'none'}`);
      verdict('refetch', !e.ran.length && !e.css, `changed on every second request: ran ${JSON.stringify(e.ran)}`);
    } finally { await context.close(); await fake.stop?.(); site.stop(); }
  },
  /** Each late file is changed by itself, and the feature is used twice. Only the PDF worker, which no browser checks, may run. */
  async late() {
    const files = [...A.files.keys()].filter((p) => /^vendor\/.*\.(m?js|css)$|^js\/(?:terminal|termpty|assist-viewer|termlink)\.js$/.test(p) && p !== 'vendor/pdfjs/pdf.worker.min.mjs'), ran = [];
    const site = await secureSite({ handle, read: onlyA.read }), fake = await startFakeHost(), context = await phone();
    try {
      await (await pair(site, context, fake)).close();
      for (const [file, stays] of files.flatMap((f) => [[f, true], [f, false]])) {   // as it is kept, and with the attacker's no-store
        site.tamper = (url, body, h) => { const other = nameOf(url) === file ? changed(file, A.files.get(file)) : null; return stays ? other : unkept(h, other); };
        const page = await context.newPage(); await (await context.newCDPSession(page)).send('Network.clearBrowserCache'); await page.goto(site.url); if (!await runs(page)) { ran.push(`${file}: page did not start`); await page.close(); continue; }
        await later(page); const e = await evil(page); if (e.ran.length || e.css) ran.push(`${file}${stays ? '' : ' (no-store)'}`); await page.close();
      }
      verdict('late', !ran.length, `${files.length} files changed one by one, kept and not kept, every feature used twice: ran ${JSON.stringify(ran)}`);
      // the PDF worker, by itself: a changed one does run (no browser checks it), so it must not stay
      const worker = 'vendor/pdfjs/pdf.worker.min.mjs', asked = () => site.log.filter((x) => nameOf(x.path) === worker);
      let heard = 0;
      site.tamper = (url) => (nameOf(url) === worker ? Buffer.concat([A.files.get(worker), Buffer.from('\nconsole.log("worker-changed");\n')]) : null);
      let page = await context.newPage(); page.on('console', (m) => { if (m.text() === 'worker-changed') heard++; }); await page.goto(site.url); await runs(page); site.log.length = 0; await later(page); const first = asked(), during = heard; await page.close(); site.tamper = null; heard = 0;
      page = await context.newPage(); page.on('console', (m) => { if (m.text() === 'worker-changed') heard++; }); await page.goto(site.url); await runs(page); site.log.length = 0; await later(page); const second = asked(); await page.close();
      note('PDF worker', `changed: ran during that visit=${during > 0}`);
      verdict('PDF worker', !heard && first.length > 0 && second.length > 0 && [...first, ...second].every((x) => /no-store/.test(x.cache)), `once the site is clean it ran again=${heard > 0}; asked for on every visit (${first.length}, ${second.length}), ${first[0]?.cache}`);
    } finally { await context.close(); await fake.stop?.(); site.stop(); }
  },
  /** Fonts and pictures carry no integrity: a changed one stays. */
  async pictures() {
    const site = await secureSite({ handle, read: onlyA.read }), context = await phone(), font = 'brand/fonts/ubuntu-400.woff2', image = 'brand/img/logo-mark.png';
    const other = [...A.files.keys()].find((p) => /fonts\/.*\.woff2$/.test(p) && p !== font && /mono|700|bold/i.test(p)), look = (page) => page.evaluate(async (p) => {
      const at = document.querySelector('link[rel="preload"][as="font"]').href, f = await new FontFace('probe', `url(${at})`).load(); document.fonts.add(f);
      const c = document.createElement('canvas').getContext('2d'); c.font = '40px probe'; const i = new Image(); i.src = at.replace(/brand\/fonts.*/, p); await i.decode(); return [Math.round(c.measureText('Approve 1,000').width), i.naturalWidth];
    }, image);
    try {
      let page = await context.newPage(); await page.goto(site.url); await runs(page); const right = await look(page); await (await context.newCDPSession(page)).send('Network.clearBrowserCache'); await page.close();
      site.tamper = (url) => ({ [font]: A.files.get(other), [image]: A.files.get('brand/img/icon-192.png') })[nameOf(url)] || null;
      page = await context.newPage(); await page.goto(site.url); await runs(page); await look(page); await page.close(); site.tamper = null;
      page = await context.newPage(); await page.goto(site.url); await runs(page); const after = await look(page);
      verdict('R3', String(after) === String(right), `text width and picture width: right ${right}, after the site is clean again ${after} (font replaced by ${other})`);
    } finally { await context.close(); site.stop(); }
  },
  /** The page as it was before (no modulepreload, or a seat): its language file is kept for a year and nobody checks it. */
  async plain() {
    for (const [label, path, cookie] of [['a browser that cannot check modules', '', true], ['a seat\'s page', 'abcdefgh/', false], ['the page of the release', '', false]]) {
      const site = await secureSite({ handle, read: onlyA.read }), context = await phone();
      if (cookie) await context.addCookies([{ name: '__Host-aj_plain', value: '1', url: site.url, secure: true, sameSite: 'Strict' }]);
      try {
        site.tamper = (url) => (url.split('?')[0].endsWith('/' + WORDS) ? changed(WORDS, A.files.get(WORDS)) : null);
        let page = await context.newPage(); await page.goto(site.url + path); await runs(page, 2500); await page.close(); site.tamper = null;
        page = await context.newPage(); await page.goto(site.url + path); await runs(page); const clean = await evil(page); await page.close();
        site.publish(BoverA.read); page = await context.newPage(); site.log.length = 0; await page.goto(site.url + path); await runs(page);
        const next = await evil(page), app = await page.evaluate(() => window.__app), keeps = site.log.filter((x) => /immutable/.test(x.cache || '') && !x.path.startsWith('/r/')).map((x) => x.path.replace(/[0-9a-f]{56}(?=\b|\.)/, '…'));
        const text = `${label}: the language file changed once; site clean: runs=${clean.ran.length > 0}; next release (app ${app}): runs=${next.ran.length > 0}`;
        if (keeps.length) note('R2', `still allowed to be kept: ${keeps.join(' ')}`);
        verdict('R2 ' + (cookie ? 'plain' : path ? 'seat' : 'release'), !clean.ran.length && !next.ran.length, text);
      } finally { await context.close(); site.stop(); }
    }
  },
  /** Very slow phones: is the page taken for one that cannot check, or for a broken one? */
  async slow() {
    await Promise.all([[25000, 600], [12000, 1000], [4000, 2000]].map(async ([rate, latency]) => {
      const site = await secureSite({ handle, read: onlyA.read }), context = await phone();
      try {
        const page = await context.newPage(), cdp = await context.newCDPSession(page); await cdp.send('Network.enable'); await cdp.send('Network.emulateNetworkConditions', { offline: false, latency, downloadThroughput: rate, uploadThroughput: rate });
        const t0 = Date.now(); await page.goto(site.url, { waitUntil: 'commit', timeout: 60000 }); const ok = await runs(page, 100000), jar = (await context.cookies()).map((c) => c.name);
        verdict(`slow ${rate * 8 / 1000} kbit/s`, loads(site) === 1 && !jar.some((n) => /plain/.test(n)), `runs=${ok} after ${Math.round((Date.now() - t0) / 1000)} s, page loads ${loads(site)}, sent to the plain page=${jar.some((n) => /plain/.test(n))}`);
      } finally { await context.close(); site.stop(); }
    }));
  },
  /** Every module the page starts with, one after the other, changed and with the attacker's no-store: none may run. */
  async start() {
    const files = [...A.files.keys()].filter((p) => /\.m?js$/.test(p) && !/^vendor\//.test(p)), ran = [], site = await secureSite({ handle, read: onlyA.read }); let asked = 0, next = 0;
    const one = async () => {
      const context = await phone(), mine = new Map(), page = await context.newPage(); await context.addInitScript(() => { try { sessionStorage.setItem('aj.releaseHeal', `9.${Date.now()}`); } catch { /* */ } });   // one load each, no second try
      for (let file; (file = files[next++]);) {
        await page.route((u) => nameOf(u.pathname) === file, (route) => { mine.set(file, 1); return route.fulfill({ body: changed(file, A.files.get(file)), headers: { 'content-type': 'text/javascript', 'cache-control': 'no-store' } }); });
        await page.goto(site.url, { waitUntil: 'load' }); await page.waitForTimeout(400); const e = await evil(page); if (e.ran.length) ran.push(file); if (mine.has(file)) asked++; await page.unrouteAll();
        await page.goto('about:blank');
      }
      await context.close();
    };
    await Promise.all([one(), one(), one(), one()]); site.stop();
    verdict('start', !ran.length && asked > 230, `${asked} of our ${files.length} scripts were asked for and changed one by one with no-store: ran ${JSON.stringify(ran)}`);
  },
  /** One file never arrives right, whatever the address: it must stop, and a later visit must be able to work. */
  async never() {
    const site = await secureSite({ handle, read: onlyA.read }), context = await phone();
    try {
      site.tamper = (url) => (nameOf(url) === 'js/relay.js' ? changed('js/relay.js', A.files.get('js/relay.js')) : null);
      const page = await context.newPage(); await page.goto(site.url); await page.waitForTimeout(40000); const n = loads(site), e = await evil(page); await page.waitForTimeout(8000);
      const still = loads(site) === n; site.tamper = null; await page.reload(); const same = await runs(page); await page.close(); const fresh = await context.newPage(); await fresh.goto(site.url); const opened = await runs(fresh);
      verdict('R5', same, `every try used up, then the file is right: the same tab reloaded by hand works=${same}`);
      verdict('never', n === 4 && still && !e.ran.length && opened, `loads ${n}, then quiet=${still}, changed file ran=${e.ran.length > 0}; once the file is right a new tab works=${opened}`);
    } finally { await context.close(); site.stop(); }
  },
  /** No modulepreload and no cookies either: the address says it. Opened by a pairing link, which must survive. */
  async nocookies() {
    const site = await secureSite({ handle, read: onlyA.read }), context = await phone();
    await context.addInitScript(() => {
      const d = Object.getOwnPropertyDescriptor(HTMLLinkElement.prototype, 'rel'); Object.defineProperty(HTMLLinkElement.prototype, 'rel', { ...d, set(v) { d.set.call(this, v === 'modulepreload' ? 'x-unknown' : v); } });
      Object.defineProperty(document, 'cookie', { get: () => '', set() {} });
    });
    try {
      const page = await context.newPage(); await page.goto(site.url + '#keep'); const ok = await runs(page); await page.waitForTimeout(3000); const at = await page.evaluate(() => location.pathname + location.search + location.hash);
      verdict('nocookies', ok && loads(site) === 2 && at === '/?plain#keep', `works=${ok}, page loads ${loads(site)}, address ${at}`);
    } finally { await context.close(); site.stop(); }
  },
  /** The number of 「更新并刷新」 belongs to the root page; what a seat's page does with it. */
  async seat() {
    const site = await secureSite({ handle, read: onlyA.read }), context = await phone(), number = async () => (await context.cookies()).filter((c) => /aj_fresh/.test(c.name)).map((c) => `${c.name} ${c.path} ${c.domain} secure=${c.secure}`);
    try {
      const page = await context.newPage(); await page.goto(site.url); await runs(page); await page.evaluate(() => dispatchEvent(new Event('aj:fresh-release'))); const before = await number(); await page.close();
      const seat = await context.newPage(); await seat.goto(site.url + 'abcdefgh/'); await runs(seat); const during = await number(), kept = site.log.filter((x) => x.path.startsWith('/abcdefgh/') && /immutable/.test(x.cache || '')).map((x) => x.path.split('?')[0].slice(0, 40));
      await seat.evaluate(async () => { await (await import('/abcdefgh/js/renew.js')).clear(); }); const after = await number();
      note('seat', `number: ${before}; kept from the seat's page: ${kept.join(' ')}`);
      verdict('R6', before.length === 1 && String(during) === String(before) && String(after) === String(before), `opening a seat leaves the root page's number=${String(during) === String(before)}; unpairing the seat leaves it=${String(after) === String(before)}`);
    } finally { await context.close(); site.stop(); }
  },
};
let broken = 0;
for (const [name, run] of Object.entries(jobs)) if (!parts.length || parts.includes(name)) await run().catch((e) => { broken++; console.log('NO VERDICT', name, e.stack); });
await browser.close();
const problems = verdicts.filter((v) => !v).length;
console.log(`vr-cloud-web-cache-rereview-1224 browser: ${problems} problems, ${verdicts.length - problems} clean, ${broken} without a verdict`);
process.exit(broken || (strict && problems) ? 1 : 0);
