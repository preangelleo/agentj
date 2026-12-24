// vr-cloud-web-cache-review-1224: independent security review of ADR-A209, in a real browser with its real cache. Each part ends in a
// verdict: PROBLEM = the finding is still there, CLEAN = it is not. Findings: .jarvis/SECURITY-vr-cloud-web-cache-1224.md.
//   AJ_PLAYWRIGHT_MODULE=<playwright> node test/vr-cloud-web-cache-review-1224-browser.mjs [--strict] [part …]
// Exit: 0 every part reached a verdict (--strict: and none is a PROBLEM), 1 otherwise. Only loopback servers are used.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { handle } from '../worker.ts';
import { startFakeHost } from './fakehost.mjs';
import { deployed, envOf, release, secureSite, TRUST } from './vr-cloud-web-cache-1224-lib.mjs';

const pw = createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE || 'playwright');
const args = process.argv.slice(2), strict = args.includes('--strict'), parts = args.filter((a) => a !== '--strict');
const mark = (v) => ({ 'app.js': (s) => `${s}\nwindow.__app = '${v}';\n` });
const [A, B] = await Promise.all([release('9.0.1', mark('A')), release('9.0.2', mark('B'))]);
const [onlyA, BoverA, onlyB] = await Promise.all([deployed(A), deployed(B, A), deployed(B)]);
const browser = await pw.chromium.launch({ args: [TRUST] });
const phone = (more = {}) => browser.newContext({ viewport: { width: 412, height: 915 }, isMobile: true, hasTouch: true, locale: 'zh-CN', ...more });
const verdicts = [], note = (id, text) => console.log(`     ${id}: ${text}`);
const verdict = (id, clean, text) => { verdicts.push(clean); console.log(`${clean ? 'CLEAN  ' : 'PROBLEM'} ${id}: ${text}`); };
const pages = (site) => site.log.filter((x) => x.path === '/').length;
const runs = (page, ms = 15000) => page.waitForFunction(() => window.__app, null, { timeout: ms }).then(() => true, () => false);
const seen = async (page) => (await page.waitForFunction(() => document.getElementById('version-hash')?.textContent?.length === 64, null, { timeout: 2000 }).catch(() => {}), page).evaluate(() => ({ app: window.__app, evil: window.__evil === 1, hash: document.getElementById('version-hash')?.textContent }));
/** Every module app.js needs at its start (static imports, followed), except those the manifest does not list (version.js). */
async function graph(r) {
  const found = new Set(['app.js']);
  for (const p of found) for (const [, from] of r.files.get(p).toString().matchAll(/(?:^|[;\n}])\s*(?:import|export)\b(?:[^'"();]*?\bfrom)?\s*['"](\.{1,2}\/[^'"]+)['"]/g)) { const q = new URL(from, 'https://x/' + p).pathname.slice(1); if (r.manifest.files[q]) found.add(q); }
  return [...found].filter((p) => p !== 'app.js');
}

const jobs = {
  /** One visit while the site (or a proxy the phone trusts) hands out one changed module; then the site is clean again. */
  async poison() {
    const evil = (p, body) => (p.endsWith('/js/relay.js') ? Buffer.concat([A.files.get('js/relay.js'), Buffer.from('\nwindow.__evil = 1;\n')]) : null);
    const site = await secureSite({ handle, read: onlyA.read }), fake = await startFakeHost(), context = await phone();
    try {
      // (Adapted to the repair: a page with a changed module no longer starts, so the phone pairs first and loses its cache after.)
      let page = await context.newPage();
      await page.goto(fake.newPairing(site.url)); await page.waitForFunction(() => window.__ajState === 'awaiting-approval'); await fake.approve(); await page.waitForFunction(() => window.__ajState === 'ready');
      const others = site.log.filter((x) => !x.path.startsWith('/r/')); assert.ok(others.length > 3 && others.every((x) => /no-store/.test(x.cache || '')), JSON.stringify(others));
      note('pairing', `everything outside /r/ was no-store: ${[...new Set(others.map((x) => x.path))].join(' ')}`);
      const checked = await page.evaluate(() => document.querySelectorAll('script[integrity],link[integrity]').length), loaded = site.log.filter((x) => /^\/r\/.*\.(js|css)$/.test(x.path)).length;
      note('integrity', `${checked} of ${loaded} scripts and styles of a first visit are checked by the browser`);
      await page.close(); page = await context.newPage(); await (await context.newCDPSession(page)).send('Network.clearBrowserCache'); site.tamper = evil;
      await page.goto(site.url); await page.waitForTimeout(2500); const attacked = await seen(page); note('P1', `during the change: app ${attacked.app}, changed module ${attacked.evil}`);
      await page.close(); site.tamper = null; site.publish((await deployed(A)).read);   // cleaned up: the same release deployed again
      const after = [];
      for (let i = 0; i < 3; i++) { page = await context.newPage(); await page.goto(site.url); await runs(page); after.push(await seen(page)); if (i === 1) { await page.reload(); await runs(page); after.push(await seen(page)); } await page.close(); }
      assert.ok(after.every((x) => x.app === 'A' && x.hash === A.digest));
      verdict('P1', !attacked.evil && !after.some((x) => x.evil), `changed js/relay.js after the site is clean again: runs in ${after.filter((x) => x.evil).length} of ${after.length} later visits; the badge shows the right hash ${A.digest.slice(0, 12)} each time`);
      site.publish(BoverA.read); page = await context.newPage(); await page.goto(site.url); await runs(page); const next = await seen(page); await page.close();
      note('P1', `after a release with another digest: app ${next.app}, changed module ${next.evil}`);
      const old = await phone(), before = await secureSite({ handle, read: onlyA.read, env: { RELEASE_CACHE: 'off' } });   // = how the page was served before ADR-A209
      before.tamper = evil; page = await old.newPage(); await page.goto(before.url); await runs(page); const during = await seen(page); await page.close(); before.tamper = null;
      page = await old.newPage(); await page.goto(before.url); await runs(page); note('P1', `the same with RELEASE_CACHE=off (the old behaviour): changed module during ${during.evil}, next visit ${(await seen(page)).evil}`);
      await old.close(); before.stop();
    } finally { await context.close(); await fake.stop?.(); site.stop(); }
  },
  /** The same with version.js, which the badge, the version line and the version check all read. */
  async badge() {
    const site = await secureSite({ handle, read: onlyA.read }), context = await phone();
    try {
      site.tamper = (p) => (p.endsWith('/version.js') ? Buffer.from(A.files.get('version.js').toString().replaceAll(A.digest, B.digest).replace('"version": "9.0.1"', '"version": "9.0.2"')) : null);
      let page = await context.newPage(); await page.goto(site.url); await runs(page); await page.close(); site.tamper = null;
      page = await context.newPage(); site.log.length = 0; await page.goto(site.url); await runs(page); const later = await seen(page);
      await page.waitForTimeout(16000);   // longer than the 10 s of quiet after which a page follows the site's version by itself
      verdict('P1 version.js', later.hash === A.digest, `runs release A (app ${later.app}), the badge says ${later.hash.slice(0, 12)} = ${later.hash === B.digest ? 'release B' : 'release A'}; page loads in 16 s: ${pages(site)} (no loop)`);
      assert.ok(pages(site) <= 2);
    } finally { await context.close(); site.stop(); }
  },
  /** The suggested repair of P1: every module named once more as modulepreload + integrity. No policy change, no inline script. */
  async repair() {
    const modules = await graph(A), links = (dir) => modules.map((p) => `<link rel="modulepreload" href="${dir}${p}" integrity="sha256-${Buffer.from(A.manifest.files[p], 'hex').toString('base64')}">`).join('\n');
    const patched = async (req, env) => {   // the Worker's own page, with the links added for the directory it names
      if (new URL(req.url).pathname !== '/') return handle(req, env);
      const h = new Headers(req.headers); h.delete('accept-encoding');
      const r = await handle(new Request(req.url, { headers: h }), env), text = await r.text(), dir = /\/r\/[0-9a-f.]+\//.exec(text)[0], out = new Headers(r.headers); out.delete('content-length');
      return new Response(text.replace('<script type="module"', `${links(dir)}\n<script type="module"`), { status: r.status, headers: out });
    };
    const site = await secureSite({ handle: patched, read: onlyA.read }), context = await phone();
    try {
      note('repair', `${modules.length} modules named`);
      site.tamper = (p) => (p.endsWith('/js/relay.js') ? Buffer.concat([A.files.get('js/relay.js'), Buffer.from('\nwindow.__evil = 1;\n')]) : null);
      let page = await context.newPage(); await page.goto(site.url); await page.waitForTimeout(3000); const first = await seen(page); await page.close(); await context.clearCookies();
      site.tamper = null;
      page = await context.newPage(); await page.goto(site.url); const started = await runs(page); const later = await seen(page);
      note('repair', `P1 with modulepreload + integrity on every module: during the change app=${first.app} evil=${first.evil}; next visit started=${started} evil=${later.evil}`);
      verdict('repair', !first.evil && !later.evil && started, 'the suggested repair keeps a changed module from running and the page recovers');
    } finally { await context.close(); site.stop(); }
  },
  /** A release is spreading: the page comes from a server that has it, its files from one that does not yet (3 s). */
  async spreading() {
    let late = true; const oldEnv = envOf(onlyA.read, { WEB_HOST: '127.0.0.1' }), answer = (req, env) => handle(req, late && !['/', '/version.json'].includes(new URL(req.url).pathname) ? oldEnv : env);
    const site = await secureSite({ handle: answer, read: BoverA.read }), context = await phone();
    try {
      const page = await context.newPage(), t0 = Date.now(), at = []; page.on('request', (r) => { if (r.isNavigationRequest()) at.push(Date.now() - t0); });
      await page.goto(site.url); await page.waitForTimeout(3000); late = false; const during = pages(site);
      const alone = await runs(page, 12000), total = pages(site);
      note('P2', `page loads at ${at.join(', ')} ms; ${during} while the files answered 404; every try was used up ${at.at(-1)} ms after opening`);
      const tries = await page.evaluate(() => sessionStorage.getItem('aj.releaseHeal'));
      const clicks = alone || await page.evaluate(() => { document.querySelectorAll('button').forEach((b) => b.click()); return window.__app || null; });   // a page that works would do what the buttons say
      await page.reload(); const byHand = await runs(page);
      verdict('P2', alone, `12 s after every server has the release: page works by itself=${alone} (loads ${total}, tries ${tries}, any button helps=${!!clicks}); reloaded by hand=${byHand}`);
      late = true; const old = await phone(), site2 = await secureSite({ handle: answer, read: BoverA.read, env: { RELEASE_CACHE: 'off' } }), p2 = await old.newPage();
      await p2.goto(site2.url); note('P2', `the same moment with RELEASE_CACHE=off (the old behaviour): page works=${await runs(p2)} (app ${(await seen(p2)).app})`); await old.close(); site2.stop();
    } finally { await context.close(); site.stop(); }
  },
  /** A browser without <link rel=modulepreload> (Safari before 17): no load or error event ever comes from the probe. */
  async nopreload() {
    for (const [label, supported] of [['with modulepreload', true], ['without modulepreload', false]]) {
      const site = await secureSite({ handle, read: onlyA.read }), context = await phone();
      if (!supported) await context.addInitScript(() => { const d = Object.getOwnPropertyDescriptor(HTMLLinkElement.prototype, 'rel'); Object.defineProperty(HTMLLinkElement.prototype, 'rel', { ...d, set(v) { d.set.call(this, v === 'modulepreload' ? 'x-unknown' : v); } }); });
      try {
        site.tamper = (p) => (p.endsWith('/app.js') ? Buffer.from('window.__app = "damaged";') : null);
        let page = await context.newPage(); await page.goto(site.url); await page.waitForTimeout(2500); await page.close(); await context.clearCookies(); site.tamper = null;
        const works = [];
        for (let i = 0; i < 3; i++) { page = await context.newPage(); await page.goto(site.url); works.push(await runs(page, 5000)); await page.reload(); works.push(await runs(page, 5000)); await page.close(); }
        const text = `${label}: app.js damaged once in the phone's cache, then three new visits, each reloaded once: works = ${works.join(' ')}`;
        if (supported) { note('P3', text); assert.ok(works.at(-1)); } else verdict('P3', works.at(-1), text);
      } finally { await context.close(); site.stop(); }
    }
  },
  /** app.js runs, but something at its end throws: import() rejects, so release-heal.js takes a working page for a broken one. */
  async throws() {
    const T = await release('9.0.3', { 'app.js': (s) => `${s}\nwindow.__app = 'T';\nthrow new Error('late');\n` }), site = await secureSite({ handle, read: (await deployed(T)).read }), context = await phone();
    try {
      const counts = [];
      for (let i = 0; i < 2; i++) { const page = await context.newPage(); site.log.length = 0; await page.goto(site.url); await page.waitForTimeout(5000); counts.push(pages(site)); assert.equal((await seen(page)).app, 'T'); await page.close(); }
      verdict('P8', counts.every((n) => n === 1), `a page that runs but throws at its end is loaded ${counts.join(' and ')} times in two new tabs (then it stops)`);
    } finally { await context.close(); site.stop(); }
  },
  /** The whole directory answers 404 for good, or storage is blocked: no endless reloading, no other address. */
  async loop() {
    const none = (req, env) => (new URL(req.url).pathname.startsWith('/r/') ? new Response('no', { status: 404, headers: { 'cache-control': 'no-store' } }) : handle(req, env));
    for (const blocked of [false, true]) {
      const site = await secureSite({ handle: none, read: onlyB.read }), context = await phone();
      if (blocked) await context.addInitScript(() => Object.defineProperty(window, 'sessionStorage', { get() { throw new DOMException('blocked', 'SecurityError'); } }));
      try {
        const page = await context.newPage(), urls = []; page.on('framenavigated', (f) => urls.push(new URL(f.url()).href.replace(site.url, '/')));
        await page.goto(site.url + '#p=keep'); await page.waitForTimeout(6000);
        verdict(blocked ? 'loop, storage blocked' : 'loop', urls.length === (blocked ? 1 : 3) && urls.every((u) => u === '/#p=keep'), `loads ${urls.length}, addresses ${[...new Set(urls)].join(' ')}`);
      } finally { await context.close(); site.stop(); }
    }
  },
};
let broken = 0;
for (const [name, run] of Object.entries(jobs)) if (!parts.length || parts.includes(name)) await run().catch((e) => { broken++; console.log('NO VERDICT', name, e.stack); });
await browser.close();
const problems = verdicts.filter((v) => !v).length;
console.log(`vr-cloud-web-cache-review-1224 browser: ${problems} problems reproduced, ${verdicts.length - problems} clean, ${broken} without a verdict`);
process.exit(broken || (strict && problems) ? 1 : 0);
