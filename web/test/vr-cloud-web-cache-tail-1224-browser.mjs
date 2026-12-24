// vr-cloud-web-cache-tail-1224 in a real browser with its real cache. PROBLEM = wrong, CLEAN = right. Only loopback servers are used.
//   AJ_PLAYWRIGHT_MODULE=<playwright> node test/vr-cloud-web-cache-tail-1224-browser.mjs [--strict] [part …]
import { createRequire } from 'node:module';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { handle, PREVIEW_BOOTSTRAP, versionedAsset } from '../worker.ts';
import { publicFiles } from '../pack.mjs';
import { freezePreview } from '../preview-bundle.mjs';
import { startFakeHost } from './fakehost.mjs';
import { guardPlaywright } from './owner-shot-guard.mjs';   // owner shots: placeholder words fail the capture
import { deployed, release, secureSite, TRUST } from './vr-cloud-web-cache-1224-lib.mjs';
import { sha } from './vr-cloud-web-fast-1224-assets.mjs';
import { seatId } from '../public/js/seats.js';

const pw = guardPlaywright(createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE || 'playwright'));
const args = process.argv.slice(2), strict = args.includes('--strict'), parts = args.filter((a) => a !== '--strict');
const browser = await pw.chromium.launch({ args: [TRUST] });
const phone = (more = {}) => browser.newContext({ viewport: { width: 412, height: 915 }, isMobile: true, hasTouch: true, locale: 'zh-CN', colorScheme: 'light', ...more });
const verdicts = [], verdict = (id, clean, text) => { verdicts.push(clean); console.log(`${clean ? 'CLEAN  ' : 'PROBLEM'} ${id}: ${text}`); };
const runs = (page, ms = 15000) => page.waitForFunction(() => window.__ajState !== undefined, null, { timeout: ms }).then(() => true, () => false);
const mb = (n) => Math.round(n / 1000) + ' kB';

/** A release as it was before this ticket: the same words without the space, so at the addresses phones were told to keep for a year. */
async function before() {
  const all = publicFiles(), index = all.get('cache-generations.json').toString(), edits = {}, moved = [];
  for (const p of JSON.parse(index).current.paths.filter((x) => x.startsWith('js/locale-'))) {
    const text = all.get(p).toString().replace('export default { "', 'export default {"'), old = p.replace(/[0-9a-f]{64}/, sha(text)); edits[p] = null; moved.push([p, old, text]);
  }
  const swap = (s) => moved.reduce((x, [p, old]) => x.replaceAll(p.slice(3), old.slice(3)), s);
  const base = await release('9.0.0', { 'js/locale-assets.js': swap, 'cache-generations.json': (s) => swap(s).replace(/"version": "[^"]+"/, '"version": "9.0.0"') });
  for (const [p, old, text] of moved) { base.all.delete(p); base.all.set(old, Buffer.from(text)); }
  return { all: base.all, names: moved.map(([, old]) => old) };
}
/** … and the Worker of that time: the versioned addresses may be kept. */
const olderHandle = async (req, env) => {
  const r = await handle(req, env), url = new URL(req.url), rest = url.pathname.replace(/^\/[a-z2-7]{8}(?=\/)/, '');
  if (!r.ok || !versionedAsset(rest, url.searchParams)) return r;
  const headers = new Headers(r.headers); headers.set('cache-control', 'private, max-age=31536000, immutable, no-transform'); return new Response(r.body, { status: r.status, headers });
};

const jobs = {
  /** A phone that kept a changed language file while the old Worker was live. After the upgrade it must never be used again. */
  async oldcopies() {
    const old = await before(), next = await deployed(await release('9.0.1'));
    for (const [label, path, cookie] of [['seat', 'abcdefgh/', false], ['plain page', '', true]]) {
      let current = olderHandle; const site = await secureSite({ handle: (...a) => current(...a), read: (p) => old.all.get(p) || null, env: { RELEASE_CACHE: 'off' } }), context = await phone();
      if (cookie) await context.addCookies([{ name: '__Host-aj_plain', value: '1', url: site.url, secure: true, sameSite: 'Strict' }]);
      const open = async () => { const page = await context.newPage(); site.log.length = 0; await page.goto(site.url + path); const ok = await runs(page); await page.waitForTimeout(500); const evil = await page.evaluate(() => window.__evil === 1); await page.close(); return { ok, evil, bytes: site.log.reduce((n, x) => n + x.bytes, 0) }; };
      try {
        site.tamper = (url, body) => (old.names.some((n) => url.split('?')[0].endsWith('/' + n)) ? Buffer.concat([body, Buffer.from('\nwindow.__evil = 1;\n')]) : null);
        // the change keeps the file valid, compressed answers would not be: ask for plain ones while it lasts
        current = (req, env) => { const headers = new Headers(req.headers); headers.delete('accept-encoding'); return olderHandle(new Request(req, { headers }), env); };
        const during = await open(); site.tamper = null; const still = await open();
        current = handle; site.publish(next.read, { RELEASE_CACHE: 'on' }); const after = [await open(), await open()], keeps = site.log.filter((x) => /immutable|max-age=[1-9]/.test(x.cache || ''));
        console.log(`     ${label}: changed copy ran during=${during.evil}, after the site was clean again=${still.evil} (both expected: the old behaviour)`);
        verdict(`R2 ${label}`, during.evil && still.evil && after.every((x) => x.ok && !x.evil) && !keeps.length, `after the upgrade: works=${after.map((x) => x.ok)}, changed copy runs=${after.map((x) => x.evil)}, still allowed to be kept: ${keeps.map((x) => x.path).join(' ') || 'nothing'}`);
        current = olderHandle; await open(); const kept = await open(); console.log(`     ${label}: bytes of a second visit when kept ${mb(kept.bytes)}, now ${mb(after[1].bytes)}`);
      } finally { await context.close(); site.stop(); }
    }
  },
  /** The candidate as it was built and as the bundle carries it, on a seat's address: same pictures, same answers. */
  async preview() {
    const dir = mkdtempSync(join(tmpdir(), 'aj-tail-preview-'));
    try {
      const full = publicFiles(); full.delete('version.json'); full.delete('version.js'); full.set('.aj/preview/bootstrap.js', Buffer.from(PREVIEW_BOOTSTRAP));
      const paths = [...full.keys()].sort(), files = Object.fromEntries(paths.map((p) => [p, sha(full.get(p))])), version = JSON.parse(publicFiles().get('version.json')).version;
      const json = JSON.stringify({ v: 1, version, algo: 'sha256', combined: sha(paths.map((p) => `${files[p]}  ${p}\n`).join('')), files, preview: { channel: 'preview' } }, null, 2) + '\n';
      full.set('version.json', Buffer.from(json)); full.set('version.js', Buffer.from('// generated by build.mjs — do not edit\nexport default ' + json.trimEnd() + ';\n'));
      for (const [p, b] of full) { mkdirSync(dirname(join(dir, 'c', p)), { recursive: true }); writeFileSync(join(dir, 'c', p), b); }
      const pin = freezePreview(join(dir, 'c'), join(dir, 'out')), bundle = JSON.parse(readFileSync(join(dir, 'out', pin.bundleSha256 + '.json')));
      console.log(`     preview: ${pin.bytes} bytes, ${pin.room} left, left out ${pin.omitted.length} files; largest ten:\n${pin.largest.map((x) => `       ${x.bytes} ${x.path}`).join('\n')}`);
      const see = async (read) => {
        const site = await secureSite({ handle, read, env: { RELEASE_CACHE: 'off' } }), fake = await startFakeHost({ channelSeed: Buffer.alloc(32, 7), visualSeed: 'tail' }), seat = '/' + await seatId(fake.channel) + '/', shots = [], out = { shots }, context = await phone({ reducedMotion: 'reduce' }), errors = [];
        try {
          const page = await context.newPage(); page.on('pageerror', (e) => errors.push(e.message));
          await page.goto(fake.newPairing(site.url.slice(0, -1) + seat)); await page.waitForFunction(() => window.__ajState === 'awaiting-approval'); await fake.approve(); await page.waitForFunction(() => window.__ajState === 'ready');
          await fake.addTurn({ k: 'phone', dev: 'other', name: 'iPhone', text: '？' }, '## 标题\n\n```js\nconst a = 1;\n```\n\n$$a^2$$\n\n```mermaid\ngraph TD; A-->B;\n```\n'); await page.waitForTimeout(3000);
          const still = () => page.evaluate(() => { const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT); while (w.nextNode()) if (/\d{1,2}:\d{2}/.test(w.currentNode.data)) w.currentNode.data = w.currentNode.data.replace(/\d{1,2}:\d{2}(?::\d{2})?/g, '00:00'); });   // the two runs are not in the same minute
          const shot = async () => (await still(), shots).push(sha(await page.screenshot({ animations: 'disabled', caret: 'hide' })));
          for (const lang of ['zh', 'en']) { await page.evaluate((l) => window.AJLang.set(l), lang); await page.waitForTimeout(800); for (const size of [[412, 915], [1440, 900]]) { await page.setViewportSize({ width: size[0], height: size[1] }); await page.waitForTimeout(500); await shot(); } }
          out.late = await page.evaluate(async (seat) => {
            const mod = (p) => import(seat + p), got = {}, [scan, preview] = await Promise.all(['js/scan.js', 'js/preview.js'].map(mod)); await scan.loadQrDecoder(); got.qr = !!window.jsQR;
            for (const p of ['js/assist-viewer.js', 'js/terminal.js', 'js/termpty.js']) got[p] = await mod(p).then(() => true, () => false);
            for (const [k, p] of Object.entries(preview.LIBS)) if (k !== 'pdfWorker') got[k] = await new Promise((ok) => { const s = document.createElement('script'); if (/\.mjs$/.test(p)) s.type = 'module'; s.onload = () => ok(true); s.onerror = () => ok(false); s.src = seat + p; document.head.append(s); });
            return got;
          }, seat);
          out.missing = [...new Set(site.log.filter((x) => x.status >= 400).map((x) => `${x.status} ${x.path.split('?')[0]}`))].sort(); out.asked = [...new Set(site.log.map((x) => x.path.split('?')[0]))].filter((p) => !/bootstrap/.test(p)).sort(); out.errors = errors;
          return out;
        } finally { await context.close(); await fake.stop?.(); site.stop(); }
      };
      const whole = await see((p) => full.get(p) || null), small = await see((p) => (Object.hasOwn(bundle.files, p) ? Buffer.from(bundle.files[p], 'base64') : null));
      verdict('preview files', JSON.stringify(whole.missing) === JSON.stringify(small.missing) && JSON.stringify(whole.asked) === JSON.stringify(small.asked), `${small.asked.length} addresses asked for, the same ones; refused: before ${JSON.stringify(whole.missing)}, now ${JSON.stringify(small.missing)}`);
      verdict('preview features', JSON.stringify(whole.late) === JSON.stringify(small.late) && Object.values(small.late).every(Boolean) && JSON.stringify(whole.errors) === JSON.stringify(small.errors), `${JSON.stringify(small.late)}, page errors ${JSON.stringify(small.errors)}`);
      verdict('preview pictures', JSON.stringify(whole.shots) === JSON.stringify(small.shots), `${small.shots.length} screenshots (zh / en, 412 and 1440 wide), equal byte for byte: ${whole.shots.map((s, i) => s === small.shots[i])}`);
    } finally { rmSync(dir, { recursive: true, force: true }); }
  },
};
let broken = 0;
for (const [name, run] of Object.entries(jobs)) if (!parts.length || parts.includes(name)) await run().catch((e) => { broken++; console.log('NO VERDICT', name, e.stack); });
await browser.close();
const problems = verdicts.filter((v) => !v).length;
console.log(`vr-cloud-web-cache-tail-1224 browser: ${problems} problems, ${verdicts.length - problems} clean, ${broken} without a verdict`);
process.exit(broken || (strict && problems) ? 1 : 0);
