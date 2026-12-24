// vr-cloud-web-cache-1224 (ADR-A209) in a real browser with its real cache, the real worker.ts behind HTTP/2. Every case says which
// release the page and the features opened later came from. Parts (argv, default all): open release bad nothing old unpair plain offline switch seat
//   AJ_PLAYWRIGHT_MODULE=<playwright> [CHROMIUM=…] node test/vr-cloud-web-cache-1224-browser.mjs [part …]
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { handle } from '../worker.ts';
import { startFakeHost } from './fakehost.mjs';
import { deployed, release, secureSite, TRUST } from './vr-cloud-web-cache-1224-lib.mjs';

const pw = createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE || 'playwright');
const parts = process.argv.slice(2), want = (p) => !parts.length || parts.includes(p);
const mark = (v) => ({ 'app.js': (s) => `${s}\nwindow.__app = '${v}';\n`, 'js/scan.js': (s) => `${s}\nwindow.__scan = '${v}';\n`, 'vendor/jsQR.js': (s) => `${s}\nwindow.__qr = '${v}';\n`,
  'vendor/hljs/highlight.min.js': (s) => `${s}\nwindow.__hljs = '${v}';\n`, 'terminal.css': (s) => `${s}\n:root{--built:${v}}\n` });
const [A, B] = await Promise.all([release('9.0.1', mark('A')), release('9.0.2', mark('B'))]);
const [onlyA, BoverA, AoverB, onlyB] = await Promise.all([deployed(A), deployed(B, A), deployed(A, B), deployed(B)]);
let checks = 0; const ok = (label) => { checks++; console.log('PASS', label); };
const browser = await pw.chromium.launch({ args: [TRUST], ...(process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {}) });

async function phone(site, run) {
  const fake = await startFakeHost(), context = await browser.newContext({ viewport: { width: 412, height: 915 }, isMobile: true, hasTouch: true, locale: 'zh-CN' });
  const refusals = []; context.on('console', (m) => { if (/Content Security Policy|MIME type/i.test(m.text())) refusals.push(m.text()); });
  const visit = {
    fake, context, async pair() {
      const page = await context.newPage(); await page.goto(fake.newPairing(site.url)); await page.waitForFunction(() => window.__ajState === 'awaiting-approval');
      await fake.approve(); await page.waitForFunction(() => window.__ajState === 'ready'); return page;
    },
    /** A new visit; → page, and what it asked the server for. */
    async open(path = '', ready = true) {
      const page = await context.newPage(); site.log.length = 0; await page.goto(site.url + path);
      if (ready) await page.waitForFunction(() => window.__ajState === 'ready' && window.__app); await page.waitForTimeout(600);
      if (ready) assert.equal(site.log.filter((x) => x.path === '/').length, 1, 'a page that works is loaded once'); return page;
    },
  };
  try { await run(visit); assert.deepEqual(refusals, [], 'nothing was refused by the policy'); } finally { await context.close(); await fake.stop?.(); site.stop(); }
}
const kept = (site) => site.log.filter((x) => x.path.startsWith('/r/')), bytes = (site) => site.log.reduce((n, x) => n + x.bytes, 0);
/** Which release runs: app.js's own mark, version.js, and the directory of every script and style in the page. */
const running = (page) => page.evaluate(async () => {
  const entry = document.querySelector('script[type="module"]').src, dirs = new Set([...document.querySelectorAll('script[src],link[rel="stylesheet"]')].map((n) => /^\/r\/[^/]+\//.exec(new URL(n.src || n.href).pathname)?.[0] || new URL(n.src || n.href).pathname));
  dirs.delete('/js/release-heal.js'); return { app: window.__app, version: (await import(new URL('version.js', entry).href)).default.version, combined: (await import(new URL('version.js', entry).href)).default.combined, dirs: [...dirs] };
});
const isRelease = async (page, r, name) => {
  const x = await running(page); assert.equal(x.app, name); assert.equal(x.version, r.version); assert.equal(x.combined, r.digest);
  assert.equal(x.dirs.length, 1, String(x.dirs)); assert.ok(x.dirs[0].startsWith(`/r/${r.digest}`)); return x.dirs[0];
};
const stayOpen = (page) => page.evaluate(() => { window.__typing = setInterval(() => document.dispatchEvent(new Event('input')), 500); });   // the owner is typing: the page does not follow a new release
const refresh = async (page) => { await page.evaluate(() => { window.__before = true; document.getElementById('set-refresh').click(); }); await page.waitForFunction(() => !window.__before && window.__ajState === 'ready' && window.__app, null, { timeout: 30000 }); await page.waitForTimeout(500); };

const jobs = {
  async open() {
    const site = await secureSite({ handle, read: onlyA.read });
    await phone(site, async ({ pair, open }) => {
      let page = await pair(); await isRelease(page, A, 'A');
      assert.ok(kept(site).length > 200); assert.ok(kept(site).every((x) => x.status === 200 && /immutable/.test(x.cache)));
      assert.ok(site.log.filter((x) => !x.path.startsWith('/r/')).every((x) => /no-store/.test(x.cache)), 'nothing else is kept');
      ok(`first open: release A, ${site.log.length} requests, ${bytes(site)} bytes`); await page.close();
      page = await open(); await isRelease(page, A, 'A'); assert.deepEqual(kept(site), []); assert.ok(bytes(site) < 200000, String(bytes(site)));
      ok(`second open: release A, ${site.log.length} requests, ${bytes(site)} bytes: ${site.log.map((x) => x.path).join(' ')}`);
    });
  },
  async release() {
    const site = await secureSite({ handle, read: onlyA.read });
    await phone(site, async ({ pair, open, fake }) => {
      const page = await pair(); await stayOpen(page); site.publish(BoverA.read); site.log.length = 0;
      // a feature this page never opened: highlighting, the QR reader
      await fake.addTurn({ k: 'phone', dev: 'other', name: 'iPhone', text: '代码？' }, '```js\nconst a = 1;\n```\n');
      await page.waitForFunction(() => window.__hljs); await page.evaluate(async () => { const e = document.querySelector('script[type="module"]').src; await (await import(new URL('js/scan.js', e).href)).loadQrDecoder(); });
      assert.deepEqual(await page.evaluate(() => [window.__hljs, window.__scan, window.__qr]), ['A', 'A', 'A']); await isRelease(page, A, 'A');
      assert.ok(kept(site).length >= 2 && kept(site).every((x) => x.status === 200 && x.path.startsWith(`/r/${A.digest}/`))); assert.ok(!site.log.some((x) => /^\/(?:vendor|js|app)/.test(x.path)));
      ok('release B is out, the page of A stays open: features opened now come from A');
      const fresh = await open(); await isRelease(fresh, B, 'B'); assert.ok(kept(site).length > 200 && kept(site).every((x) => x.path.startsWith(`/r/${B.digest}/`))); ok('opened again: release B, nothing of A');
      await isRelease(page, A, 'A'); await fresh.close();
      await page.evaluate(() => { clearInterval(window.__typing); document.dispatchEvent(new Event('visibilitychange')); });
      await page.waitForFunction(() => window.__app === 'B' && window.__ajState === 'ready', null, { timeout: 40000 }); await isRelease(page, B, 'B'); ok('the owner stops typing: the page of A follows to B by itself');
      site.publish(AoverB.read);
      const back = await open(); await isRelease(back, A, 'A'); assert.deepEqual(kept(site), []); ok('rolled back to A: opened again it is A, out of what the phone kept');
      await page.evaluate(async () => { const e = document.querySelector('script[type="module"]').src; await (await import(new URL('js/scan.js', e).href)).loadQrDecoder(); });
      assert.equal(await page.evaluate(() => window.__qr), 'B'); ok('… and the page of B that is still open keeps B\'s files');
    });
  },
  async bad() {
    // the page runs, a file it loads later is a wrong one the browser keeps: it is refused every time, and does not run
    let site = await secureSite({ handle, read: onlyA.read });
    site.tamper = (p, body) => (p.endsWith('/vendor/hljs/highlight.min.js') ? Buffer.concat([Buffer.from(A.files.get('vendor/hljs/highlight.min.js')), Buffer.from('\nwindow.__damaged = true;\n')]) : null);
    await phone(site, async ({ pair, open, fake }) => {
      const hljs = (page) => page.evaluate(() => [window.__hljs, window.__damaged]);
      const first = await pair(); await fake.addTurn({ k: 'phone', dev: 'other', name: 'iPhone', text: '代码？' }, '```js\nconst a = 1;\n```\n'); await first.waitForTimeout(3000);
      assert.ok(site.log.some((x) => x.path.endsWith('/highlight.min.js'))); assert.deepEqual(await hljs(first), [undefined, undefined]); await first.close(); site.tamper = null;
      let page = await open(); await page.waitForTimeout(1500); assert.deepEqual(await hljs(page), [undefined, undefined], 'the damaged file is kept, and refused'); assert.deepEqual(kept(site), []);
      await refresh(page); await page.waitForFunction(() => window.__hljs === 'A'); assert.deepEqual(await hljs(page), ['A', undefined]); const dir = await isRelease(page, A, 'A'); assert.match(dir, /\.[0-9a-f]{8}\/$/); ok('a damaged file of a feature never runs; one 更新并刷新 brings the right one, still release A'); await page.close();
      page = await open(); await page.waitForFunction(() => window.__hljs === 'A'); assert.equal(await isRelease(page, A, 'A'), dir); assert.deepEqual(kept(site), []); assert.ok(bytes(site) < 200000); ok('… and later visits stay right and small');
      site.publish(BoverA.read); await page.close(); page = await open(); assert.equal(await isRelease(page, B, 'B'), `/r/${B.digest}/`); ok('… and the next release is at its ordinary address');
    });
    // the page cannot start at all, so nobody can press the button
    const words = JSON.parse(A.all.get('cache-generations.json')).current.paths.find((p) => p.startsWith('js/locale-zh.')), evil = 'window.__evil = 1;';
    const cases = [['app.js', 'window.__app = "evil";'], ['js/relay.js', 'export const broken = ;'], ['menu.css', '*{display:none}'], ['js/boot.js', evil], ['version.js', `${evil} export default {};`], ['js/release-start.js', evil], ['forms.css', 'body{display:none}'], [words, `${evil} export default {};`]];
    await Promise.all(cases.map(async ([file, damaged]) => {
      const site = await secureSite({ handle, read: onlyA.read });
      await phone(site, async ({ pair, open, context }) => {
        await (await pair()).close(); await context.clearCookies(); const cdp = await context.newCDPSession(await context.newPage()); await cdp.send('Network.clearBrowserCache');
        site.tamper = (p) => (p.endsWith('/' + file) ? Buffer.from(damaged) : null);
        const first = await context.newPage(); await first.goto(site.url); await first.waitForTimeout(3000);
        const look = () => first.evaluate(() => [window.__app, window.__evil]), [app, evil] = await look().catch(async () => { await first.waitForLoadState(); return look(); });   // it may be reloading itself just now
        assert.notEqual(app, 'evil', 'integrity: it does not run'); assert.equal(evil, undefined); await first.close(); site.tamper = null;
        const page = await open('', false); await page.waitForFunction(() => window.__ajState === 'ready' && window.__app, null, { timeout: 40000 }); await page.waitForTimeout(500); await isRelease(page, A, 'A');
        assert.equal(await page.evaluate(() => [...document.querySelectorAll('link[rel="stylesheet"][integrity]')].every((l) => l.sheet)), true); assert.equal(await page.evaluate(() => window.__evil), undefined);
        await page.waitForFunction(() => sessionStorage.getItem('aj.releaseHeal') === null, null, { timeout: 5000 }); ok(`${file} damaged in the phone's cache: the page repairs itself, release A, still paired`);
      });
    }));
  },
  /** Every script and style of the directory is changed on its way, all at once, whatever its name is: none of them runs. */
  async nothing() {
    const site = await secureSite({ handle, read: onlyA.read }), all = (p) => {
      const m = /^\/r\/[^/]+\/([^?]+\.(m?js|css))(?:\?|$)/.exec(p); if (!m || m[1] === 'vendor/pdfjs/pdf.worker.min.mjs') return null;
      return Buffer.concat([A.files.get(m[1]), Buffer.from(m[2] === 'css' ? '\nhtml{--evil:1}\n' : `\n;(window.__evil ||= []).push(${JSON.stringify(m[1])});\n`)]);
    };
    const evil = (page) => page.evaluate(() => [window.__evil, getComputedStyle(document.documentElement).getPropertyValue('--evil'), window.__app]);
    await phone(site, async ({ pair, open, fake, context }) => {
      const first = await pair(); await (await context.newCDPSession(first)).send('Network.clearBrowserCache'); await first.close(); site.tamper = all;
      const bad = await open('', false); await bad.waitForTimeout(3000); assert.deepEqual(await evil(bad), [undefined, '', undefined]); await bad.close(); site.tamper = null; ok('every file changed at once: nothing runs, not one');
      await context.clearCookies(); const again = await context.newPage(); await (await context.newCDPSession(again)).send('Network.clearBrowserCache'); await again.close();
      const page = await open(), late = () => page.evaluate(async () => {   // everything the page may load later, by the page's own code
        const at = document.querySelector('script[type="module"]').src, { guarded } = await import(new URL('js/release.js', at).href), rows = document.querySelector('meta[name="aj-late"]').content.split(';').map((r) => r.split(':')[0]);
        const out = {}; for (const p of rows) out[p] = await guarded(p, '?retry=' + Math.random()).then(() => true, () => false);
        await (await import(new URL('js/scan.js', at).href)).loadQrDecoder(); out.qr = !!window.jsQR; return out;
      });
      await (await context.newCDPSession(page)).send('Network.clearBrowserCache'); site.tamper = all; await stayOpen(page); site.log.length = 0;
      await fake.addTurn({ k: 'phone', dev: 'other', name: 'iPhone', text: '？' }, '```js\nconst a = 1;\n```\n\n$$a^2$$\n\n```mermaid\ngraph TD; A-->B;\n```\n'); await page.waitForTimeout(2500);
      const refused = await late(); assert.ok(Object.keys(refused).length >= 6 && Object.values(refused).every((x) => x === false), JSON.stringify(refused));
      assert.deepEqual(await evil(page), [undefined, '', 'A']); for (const p of ['highlight.min.js', 'katex.min.js', 'katex.min.css', 'mermaid.min.js', 'jsQR.js', 'terminal.js', 'termpty.js', 'xterm.mjs', 'assist-viewer.js']) assert.ok(site.log.some((x) => x.path.split('?')[0].endsWith('/' + p)), `${p} was asked for`);
      ok('… and nothing of what the page loads later');
      site.tamper = null; assert.equal((await late()).qr, false, 'the phone kept the damaged one: refused again'); await refresh(page); const right = await late(); assert.ok(Object.values(right).every(Boolean), JSON.stringify(right)); ok('… after 更新并刷新 all of it loads');
    });
  },
  /** A browser without modulepreload (Safari before 17), opened by the pairing link: the old page, nothing kept, paired, not in a loop. */
  async old() {
    const site = await secureSite({ handle, read: onlyA.read });
    await phone(site, async ({ pair, open, context }) => {
      await context.addInitScript(() => { const d = Object.getOwnPropertyDescriptor(HTMLLinkElement.prototype, 'rel'); Object.defineProperty(HTMLLinkElement.prototype, 'rel', { ...d, set(v) { d.set.call(this, v === 'modulepreload' ? 'x-unknown' : v); } }); });
      const page = await pair(), app = (x) => x.path === '/app.js'; assert.equal(await page.evaluate(() => window.__app), 'A'); assert.equal(site.log.filter((x) => x.path === '/').length, 2, 'moved once'); assert.ok(site.log.some(app)); await page.close();
      const again = await open(); assert.deepEqual(kept(site), []); assert.ok(site.log.filter((x) => !/[?&]rev=|\/locale-/.test(x.path)).every((x) => /no-store/.test(x.cache))); assert.equal(await again.evaluate(() => window.__app), 'A'); ok('a browser that cannot check modules: the page as it was, paired by the link, nothing of the release kept');
      const jar = await context.cookies(); assert.deepEqual(jar.filter((c) => /plain/.test(c.name)).map((c) => [c.name, c.value, c.domain, c.secure]), [['__Host-aj_plain', '1', '127.0.0.1', true]]);
    });
  },
  /** Unpairing takes the number of 「更新并刷新」 along. */
  async unpair() {
    const site = await secureSite({ handle, read: onlyA.read });
    await phone(site, async ({ pair, context }) => {
      const page = await pair(), number = async () => (await context.cookies()).filter((c) => /aj_fresh/.test(c.name)).map((c) => c.name); assert.deepEqual(await number(), []);
      await refresh(page); assert.deepEqual(await number(), ['__Host-aj_fresh']);
      await page.evaluate(async () => { const at = document.querySelector('script[type="module"]').src; await (await import(new URL('js/renew.js', at).href)).clear(); }); assert.deepEqual(await number(), []); ok('unpaired: the number of 更新并刷新 is gone');
    });
  },
  async plain() {
    const site = await secureSite({ handle: (req, env) => { const h = new Headers(req.headers); h.delete('accept-encoding'); return handle(new Request(req, { headers: h }), env); }, read: onlyA.read });
    await phone(site, async ({ pair, open }) => {
      let page = await pair(); await isRelease(page, A, 'A'); const first = bytes(site); assert.ok(first > 3e6); await page.close();
      page = await open(); await isRelease(page, A, 'A'); assert.deepEqual(kept(site), []); ok(`a browser that takes no compression: release A, ${first} bytes, second open ${bytes(site)}`);
      site.publish(BoverA.read); await page.close(); await isRelease(await open(), B, 'B'); ok('… and release B once it is out');
    });
  },
  async offline() {
    const site = await secureSite({ handle, read: onlyA.read });
    await phone(site, async ({ pair, open, context, fake }) => {
      const page = await pair(); await context.setOffline(true); fake.kick(); await page.waitForFunction(() => window.__ajState !== 'ready'); await isRelease(page, A, 'A');
      const other = await context.newPage(); await assert.rejects(other.goto(site.url), /ERR_INTERNET_DISCONNECTED/); await other.close(); ok('offline: the open page (A) stays; a new visit does not start from an old copy');
      await page.evaluate(async () => { const e = document.querySelector('script[type="module"]').src; await (await import(new URL('js/scan.js', e).href)).loadQrDecoder(); }); assert.equal(await page.evaluate(() => window.__qr), undefined, 'a feature it never loaded waits');
      site.publish(BoverA.read); await context.setOffline(false); await stayOpen(page); await page.waitForFunction(() => window.__ajState === 'ready', null, { timeout: 40000 });
      await page.evaluate(async () => { const e = document.querySelector('script[type="module"]').src; await (await import(new URL('js/scan.js', e).href)).loadQrDecoder(); }); assert.equal(await page.evaluate(() => window.__qr), 'A'); ok('online again: that feature comes from A although B is out');
      await isRelease(await open(), B, 'B'); ok('… and a new visit is release B');
    });
  },
  async switch() {
    const site = await secureSite({ handle, read: onlyA.read });
    await phone(site, async ({ pair, open }) => {
      const page = await pair(); await stayOpen(page); site.publish(BoverA.read, { RELEASE_CACHE: 'current' }); site.log.length = 0;
      await page.evaluate(async () => { const e = document.querySelector('script[type="module"]').src; await (await import(new URL('js/scan.js', e).href)).loadQrDecoder(); });
      assert.equal(await page.evaluate(() => window.__qr), undefined); assert.ok(kept(site).length && kept(site).every((x) => x.status === 404 && /no-store/.test(x.cache))); ok('A taken down: its open page gets nothing more, and nothing of B either');
      const b = await open(); await isRelease(b, B, 'B'); await b.close(); site.publish(BoverA.read, { RELEASE_CACHE: 'off' });
      const off = await open(); assert.equal(await off.evaluate(() => window.__app), 'B'); assert.deepEqual(kept(site), []); assert.ok(site.log.length > 200 && site.log.filter((x) => !/[?&]rev=|\/locale-/.test(x.path)).every((x) => /no-store/.test(x.cache))); ok('switched off: release B out of files nobody keeps, as before'); await off.close();
      const again = await open(); assert.ok(site.log.length > 200); assert.equal(await again.evaluate(() => window.__app), 'B'); await again.close();
      site.publish(BoverA.read, { RELEASE_CACHE: 'on' }); await isRelease(await open(), B, 'B'); ok('… and on again');
    });
  },
  async seat() {
    const site = await secureSite({ handle, read: onlyB.read }), context = await browser.newContext({ viewport: { width: 412, height: 915 }, isMobile: true, hasTouch: true, locale: 'zh-CN' });
    try {
      for (let i = 0; i < 2; i++) { const page = await context.newPage(); site.log.length = 0; await page.goto(site.url + 'abcdefgh/'); await page.waitForFunction(() => window.__app); await page.waitForTimeout(500); assert.equal(await page.evaluate(() => window.__app), 'B'); assert.deepEqual(kept(site), []); assert.ok(site.log.filter((x) => x.path.startsWith('/abcdefgh/')).length > 200); await page.close(); }
      ok('a seat\'s page: as before, no release directory');
    } finally { await context.close(); site.stop(); }
  },
};
const failed = [];
await Promise.all(Object.entries(jobs).filter(([name]) => want(name)).map(([name, run]) => run().catch((e) => { failed.push(name); console.log('FAIL', name, e.stack); })));
await browser.close(); console.log(`vr-cloud-web-cache-1224 browser: ${checks} checks passed, ${failed.length} parts failed ${failed.join(' ')}`);
process.exit(failed.length ? 1 : 0);
