// vr-cloud-web-cache-1224 (ADR-A209): /r/<release>/… is the only new address a phone may keep. The Worker answers it only when the release
// is this one or the one before AND the path is in that release's own list; the page and everything about a seat stay no-store.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { brotliDecompressSync, gunzipSync, gzipSync } from 'node:zlib';
import * as worker from '../worker.ts';
import { cachePath } from '../build-cache.mjs';
import { packFiles, previousRelease, recordedReleases } from '../pack.mjs';
import { fromPublic, fromSite, inRelease, loadRelease, rootPage } from '../release-dirs.mjs';
import { deployed, envOf, release } from './vr-cloud-web-cache-1224-lib.mjs';
import { sha } from './vr-cloud-web-fast-1224-assets.mjs';

const KEEP = 'private, max-age=31536000, immutable, no-transform', NEVER = 'private, no-store, no-transform', PDF_WORKER = 'vendor/pdfjs/pdf.worker.min.mjs';
const older = await release('0.0.8', { 'js/scan.js': (s) => s + '\n// older\n' });
const old = await release('0.0.9', { 'js/busy.js': (s) => s + '\n// old\n', 'js/gone.js': 'export default 1;\n'.repeat(100), 'brand/img/gone.png': 'old picture' });
const now = await release('0.1.0', { 'js/fresh.js': 'export default 2;\n' });
const live = await deployed(now, old), first = await deployed(old, older);
const N = now.digest, O = old.digest, SEAT = '/abcdefgh';
const get = async (path, { read = live.read, method = 'GET', headers = {}, vars = {}, env = envOf(read, vars) } = {}) => {
  const r = await worker.handle(new Request('https://m.agentj.app' + path, { method, headers }), env);
  const body = Buffer.from(await r.arrayBuffer()), coding = r.headers.get('content-encoding');
  return { status: r.status, h: (k) => r.headers.get(k), body, text: () => plain().toString(), plain, headers: r.headers };
  function plain() { return coding === 'br' ? brotliDecompressSync(body) : coding === 'gzip' ? gunzipSync(body) : body; }
};
const refused = async (path, why, options) => {
  const x = await get(path, options);
  assert.equal(x.status, 404, `${why}: ${path}`); assert.match(x.h('cache-control'), /no-store/, `${why}: ${path}`);
};

test('every file of the release under its directory: the bytes version.json names, kept for a year, private', async () => {
  const env = envOf(live.read), paths = [...now.files.keys()];
  assert.ok(paths.length > 350); assert.ok(paths.includes('app.js') && paths.includes('version.js') && paths.includes('brand/fonts/ubuntu-400.woff2') && paths.includes('app.css'));
  for (const p of paths) for (const ae of ['br', 'gzip', 'identity']) {
    const x = await get(`/r/${N}/${p}`, { env, headers: { 'accept-encoding': ae } });
    assert.equal(x.status, 200, p); assert.equal(x.h('cache-control'), p === PDF_WORKER ? NEVER : KEEP, p); assert.match(x.h('vary'), /accept-encoding/);
    assert.equal(sha(x.plain()), p === 'version.js' ? sha(now.all.get(p)) : now.manifest.files[p], `${p} ${ae}`);
    assert.equal(x.h('content-length'), String(x.body.length)); if (ae === 'identity') assert.equal(x.h('content-encoding'), null);
    assert.equal(x.h('x-content-type-options'), 'nosniff'); assert.ok(x.h('content-security-policy'));
  }
  for (const [p, type] of [['app.js', 'text/javascript'], ['vendor/pdfjs/pdf.min.mjs', 'text/javascript'], ['app.css', 'text/css'], ['brand/fonts/ubuntu-400.woff2', 'font/woff2'], ['brand/img/logo-mark.png', 'image/png'], ['assets/vendors/deepseek.svg', 'image/svg+xml']])
    assert.ok((await get(`/r/${N}/${p}`, { env })).h('content-type').startsWith(type), p);
  const head = await get(`/r/${N}/app.js`, { method: 'HEAD', headers: { 'accept-encoding': 'br' } }), full = await get(`/r/${N}/app.js`, { headers: { 'accept-encoding': 'br' } });
  assert.equal(head.body.length, 0); assert.deepEqual([...head.headers], [...full.headers]);
});

test('the root page: every script and style in this release\'s directory with its integrity; itself never kept; the policy is the old one', async () => {
  const before = await get('/', { vars: { RELEASE_CACHE: 'off' } });
  for (const path of ['/', '/friends', '/bots']) for (const ae of ['br', 'gzip', 'identity']) {
    const x = await get(path, { headers: { 'accept-encoding': ae } }), html = x.text();
    assert.equal(x.status, 200); assert.equal(x.h('cache-control'), NEVER); assert.equal(x.h('content-type'), 'text/html; charset=utf-8'); assert.equal(x.h('set-cookie'), null);
    assert.equal(x.h('content-security-policy'), before.h('content-security-policy')); assert.match(x.h('content-security-policy'), /script-src 'self';/);
    const tags = [...html.matchAll(/<(?:script|link rel="(?:stylesheet|modulepreload)")[^>]*>/g)].map((m) => m[0]);
    assert.equal(tags.filter((t) => !t.includes('modulepreload')).length, 14, 'the 12 of index.html without the module, its start, forms.css, and the way out'); assert.ok(tags[0].includes('/js/release-start.js"'), 'it listens before anything else is asked for');
    assert.ok(!tags.some((t) => /<script[^>]*type="module"/.test(t)), 'the module is started by release-start.js only'); assert.match(tags.filter((t) => t.includes('modulepreload')).at(-1), /\/app\.js" .* data-aj-entry>$/, 'what is needed is named first');
    for (const tag of tags) {
      if (tag.includes('release-heal')) { assert.equal(tag, '<script src="/js/release-heal.js" async>'); continue; }
      const [, p] = new RegExp(`(?:src|href)="/r/${N}/([^"?]+)"`).exec(tag), [, hash] = / integrity="sha256-([^"]+)"/.exec(tag);
      assert.equal(Buffer.from(hash, 'base64').toString('hex'), p === 'version.js' ? sha(now.all.get(p)) : now.manifest.files[p], p);
    }
    assert.ok(tags.some((t) => t.includes('/version.js"')));
    assert.doesNotMatch(html, /<script(?![^>]*\ssrc=)/, 'no inline script'); assert.match(html, new RegExp(`preload" href="/r/${N}/brand/fonts/`));
    assert.match(html, /<link rel="manifest" href="manifest\.webmanifest">/); assert.match(html, /rel="apple-touch-icon" href="apple-touch-icon\.png\?v=/);
  }
  // taken back to index.html it is index.html: nothing else was changed
  const html = (await get('/')).text(), undo = html.replace('<script src="/js/release-heal.js" async></script>\n', '').replace(/ integrity="[^"]+"/g, '').replaceAll(`/r/${N}/`, '')
    .replace('<script src="js/release-start.js"></script>\n', '').replace('<link rel="stylesheet" href="forms.css" data-agentj-forms="1">\n', '').replace(/<template id="aj-modules">\n(?:<link rel="modulepreload"[^>]*>\n)+<\/template>\n(?=<\/body>)/, '').replace(/<meta name="aj-late"[^>]*>/, '<script type="module" src="app.js"></script>');
  assert.doesNotMatch(undo, /modulepreload/, 'all of them inside the template: the first picture does not wait for them');
  assert.equal(undo, now.all.get('index.html').toString().replace(/(<(?:img|link rel="stylesheet")[^>]*(?:src|href)="[^"?]+)\?(?:v|rev)=[0-9a-f]+"/g, '$1"'));
  assert.equal((await get('/', { method: 'HEAD' })).body.length, 0);
});

test('never kept: the page, version.json, sw.js, the manifests, the way out of a damaged cache, seats, sounds, answers of the server', async () => {
  for (const p of ['/', '/friends', '/version.json', '/version.js', '/sw.js', '/sw.js?lang=en', '/manifest.webmanifest', '/manifest-dark.webmanifest', '/manifest-light.webmanifest', '/js/release-heal.js', '/robots.txt', '/app.js', '/js/relay.js',
    SEAT + '/', SEAT + '/friends', SEAT + '/app.js', SEAT + '/manifest.webmanifest?n=A', SEAT + '/sw.js', '/assets/cue-idle.mp3', '/nothing', '/index.html', SEAT]) {
    const x = await get(p, { headers: { 'accept-encoding': 'br' } });
    assert.match(x.h('cache-control'), /no-store/, p); assert.doesNotMatch(x.h('cache-control'), /immutable|max-age=[1-9]/, p);
  }
  for (const p of ['index.html', 'version.json', 'sw.js', 'manifest.webmanifest', 'manifest-dark.webmanifest', 'robots.txt', 'js/release-heal.js', 'assets/cue-idle.mp3', 'favicon.ico', '.aj/rt', '.aj/preview/auth']) {
    assert.ok(!inRelease(p), p); await refused(`/r/${N}/${p}`, 'not in a release directory');
  }
  // a seat's page is the page as before, byte for byte
  const seat = await get(SEAT + '/'); assert.equal(seat.status, 200); assert.ok(seat.plain().equals(now.all.get('index.html'))); assert.doesNotMatch(seat.text(), /\/r\//);
});

test('two releases, two lists: an old page gets its own files, never a mixture', async () => {
  for (const p of old.files.keys()) assert.equal(sha((await get(`/r/${O}/${p}`)).body), sha(old.files.get(p)), p);
  assert.match((await get(`/r/${O}/js/busy.js`, { headers: { 'accept-encoding': 'br' } })).text(), /\/\/ old\n$/); assert.doesNotMatch((await get(`/r/${N}/js/busy.js`)).text(), /\/\/ old\n$/);
  assert.equal((await get(`/r/${O}/js/gone.js`)).h('cache-control'), KEEP); assert.equal((await get(`/r/${O}/brand/img/gone.png`)).body.toString(), 'old picture');
  await refused(`/r/${N}/js/gone.js`, 'an old file under the new release'); await refused(`/r/${N}/brand/img/gone.png`, 'an old file under the new release');
  await refused(`/r/${O}/js/fresh.js`, 'a new file under the old release');
  await refused(`/r/${older.digest}/app.js`, 'the release before the previous one');
  assert.equal((await get(`/r/${older.digest}/js/scan.js`, { read: first.read })).status, 200, 'it was there one deploy ago');
  assert.ok((await get('/')).text().includes(`/r/${N}/app.js`)); assert.ok(!(await get('/')).text().includes(O), 'the page is the new release');
  // rolling back = deploying the old release over the new one: both directories are still there
  const back = await deployed(old, now);
  assert.ok((await get('/', { read: back.read })).text().includes(`/r/${O}/app.js`)); assert.equal((await get(`/r/${N}/js/fresh.js`, { read: back.read })).status, 200);
});

test('refused: wrong release, path not listed, other spelling, dots, encodings, a seat in front', async () => {
  const flip = (s) => (s[0] === 'a' ? 'b' : 'a') + s.slice(1);
  for (const [path, why] of [
    [`/r/${flip(N)}/app.js`, 'one digit off'], [`/r/${'0'.repeat(64)}/app.js`, 'unknown release'], [`/r/${N.slice(0, 63)}/app.js`, 'short'], [`/r/${N}0/app.js`, 'long'], [`/r/${N.toUpperCase()}/app.js`, 'upper case release'],
    [`/r/constructor/app.js`, 'object key'], [`/r/${N}/constructor`, 'object key'], [`/r/${N}/__proto__`, 'object key'], [`/r/${N}/toString.js`, 'object key'],
    [`/r/${N}/js/none.js`, 'not listed'], [`/r/${N}/App.js`, 'case'], [`/r/${N}/JS/relay.js`, 'case'], [`/R/${N}/app.js`, 'case'], [`/r/${N}/app.JS`, 'case'],
    [`/r/${N}/`, 'directory'], [`/r/${N}`, 'directory'], ['/r/', 'directory'], ['/r', 'directory'], [`/r//${N}/app.js`, 'double slash'], [`/r/${N}//app.js`, 'double slash'], [`//r/${N}/app.js`, 'double slash'], [`/r/${N}/app.js/`, 'trailing slash'],
    [`/r/${N}/%61pp.js`, 'encoded letter'], [`/%72/${N}/app.js`, 'encoded r'], [`/r%2f${N}/app.js`, 'encoded slash'], [`/r/${N}/js%2frelay.js`, 'encoded slash'], [`/r/${N}/js%5crelay.js`, 'encoded backslash'], [`/r/${N}/js%252frelay.js`, 'encoded twice'], [`/r/${N}/app.js%00`, 'NUL'], [`/r/${N}/app.js%20`, 'space'], [`/r/${N}/app.js;x`, 'parameter'],
    [`/r/${N}/../app.js`, 'dots'], [`/r/${N}/js/../../app.js`, 'dots'], [`/r/${N}/%2e%2e/app.js`, 'encoded dots'], [`/r/${N}/..%2fapp.js`, 'encoded dots'], [`/r/${N}/.packed/index.json`, 'internal'], [`/r/${N}/..%2f.packed%2findex.json`, 'internal'], [`/r/${N}/.preview/x.json`, 'internal'], [`/.packed/${sha(now.all.get('app.js'))}.raw`, 'internal'],
    [`${SEAT}/r/${N}/app.js`, 'seat in front'], [`${SEAT}/r/${O}/app.js`, 'seat in front'], [`${SEAT}/r/${N}.12345678/app.js`, 'seat in front'], [`/r/${N}${SEAT}/app.js`, 'seat inside'], [`/r${SEAT}/app.js`, 'seat for a release'], [`${SEAT}/%72/${N}/app.js`, 'seat, encoded r'], [`/r/${N}/abcdefgh/`, 'seat inside'],
    [`/r/${N}.1234567/app.js`, 'short number'], [`/r/${N}.123456789/app.js`, 'long number'], [`/r/${N}.1234567G/app.js`, 'not a number'], [`/r/${N}.ABCDEF12/app.js`, 'upper case number'], [`/r/${N}./app.js`, 'no number'], [`/r/${flip(N)}.12345678/app.js`, 'number on a wrong release'],
  ]) await refused(path, why).catch(async (e) => {   // the URL parser itself resolves dots; what is left must not be a kept answer
    const x = await get(path); if (!/dots/.test(why) || /immutable/.test(x.h('cache-control'))) throw e;
  });
  for (const path of [`/r/${N}/../../app.js`, `/r/${N}/js/../../../app.js`]) assert.match((await get(path)).h('cache-control'), /no-store/, path);
  for (const method of ['POST', 'PUT', 'DELETE', 'OPTIONS']) await refused(`/r/${N}/app.js`, method, { method });
  assert.equal((await worker.handle(new Request(`https://evil.example/r/${N}/app.js`), envOf(live.read))).status, 404);
  assert.equal((await get(`/r/${N}/app.js?retry=1`)).status, 200, 'a query does not name another file');
});

test('the switch: current takes the previous release down; off, unset or unknown also puts the page back to files nobody keeps', async () => {
  const env = (v) => ({ vars: { RELEASE_CACHE: v } });
  await refused(`/r/${O}/app.js`, 'previous down', env('current')); assert.equal((await get(`/r/${N}/app.js`, env('current'))).h('cache-control'), KEEP);
  assert.ok((await get('/', env('current'))).text().includes(`/r/${N}/`)); assert.equal((await get('/version.json', env('current'))).h('x-agentj-releases'), N);
  for (const v of ['off', '', 'ON', undefined]) {
    const page = await get('/', env(v)); assert.ok(page.plain().equals(now.all.get('index.html')), String(v)); assert.equal(page.h('cache-control'), NEVER);
    await refused(`/r/${O}/app.js`, 'previous down', env(v));
    const x = await get(`/r/${N}/js/relay.js`, env(v)); assert.equal(x.status, 200, 'a page that is open keeps working'); assert.equal(x.h('cache-control'), NEVER);
    assert.equal((await get('/version.json', env(v))).h('x-agentj-releases'), 'off');
  }
  assert.equal((await get('/version.json')).h('x-agentj-releases'), `${N}, ${O}`);
  for (const bad of [null, Buffer.from('bad'), Buffer.from('{"v":1,"files":{},"packed":{}}')]) assert.equal((await get('/version.json', { read: (p) => (p === '.packed/index.json' ? bad : live.read(p)) })).h('x-agentj-releases'), 'unavailable');
  assert.match(readFileSync(new URL('../wrangler.toml', import.meta.url), 'utf8'), /^RELEASE_CACHE = "on"$/m);
});

test('damaged or missing files on the server: never a kept answer; without the index the page is the old one', async () => {
  const swap = (p, b) => ({ read: (x) => (x === p ? b : live.read(x)) }), relay = now.manifest.files['js/relay.js'], page = JSON.parse(live.read('.packed/index.json')).page;
  await refused(`/r/${N}/js/relay.js`, 'damaged original', swap('js/relay.js', Buffer.from('bad')));
  await refused(`/r/${N}/js/relay.js`, 'missing original', swap('js/relay.js', null));
  const twin = await get(`/r/${N}/js/relay.js`, { ...swap(`.packed/${relay}.br`, Buffer.from('bad')), headers: { 'accept-encoding': 'br' } });
  assert.equal(twin.h('content-encoding'), null); assert.equal(sha(twin.body), relay);
  for (const bad of [Buffer.from('bad'), gzipSync('another file')]) await refused(`/r/${O}/js/gone.js`, 'damaged file of the previous release', swap(`.packed/${sha(old.all.get('js/gone.js'))}.raw`, bad));
  for (const s of [swap(`.packed/${page}.raw`, Buffer.from('bad')), swap('.packed/index.json', null), swap('.packed/index.json', Buffer.from('{"v":1,"files":{},"packed":{}}'))])
    assert.ok((await get('/', s)).plain().equals(now.all.get('index.html')));
  await refused(`/r/${N}/app.js`, 'no index', swap('.packed/index.json', null));
});

test('更新并刷新: the cookie moves the page to a new address of the same release; any other cookie changes nothing', async () => {
  const cookie = (v) => ({ headers: { cookie: v, 'accept-encoding': 'gzip, br' } }), plain = (await get('/')).text(), mine = N.slice(0, 8) + '0a1b2c3d';
  assert.equal((await get('/', cookie(`aj_fresh=${mine}`))).text(), plain, 'the plain name counts on http only: a sibling site could set it');
  const x = await get('/', cookie(`a=1; aj_fresh=${N.slice(0, 8)}ffffffff; __Host-aj_fresh=${mine}; b=2`));
  assert.equal(x.text(), plain.replaceAll(`/r/${N}/`, `/r/${N}.0a1b2c3d/`)); assert.equal(x.h('cache-control'), NEVER); assert.equal(x.h('content-encoding'), 'gzip');
  assert.equal(x.h('set-cookie'), `__Host-aj_fresh=${mine}; Path=/; Max-Age=34560000; SameSite=Strict; Secure`); assert.match(x.h('vary'), /cookie/);
  assert.equal(sha((await get(`/r/${N}.0a1b2c3d/js/relay.js`)).body), now.manifest.files['js/relay.js']); assert.equal((await get(`/r/${O}.0a1b2c3d/js/gone.js`)).status, 200);
  assert.equal((await get('/', { headers: { cookie: `__Host-aj_fresh=${mine}` } })).h('content-encoding'), null);
  for (const bad of [O.slice(0, 8) + '0a1b2c3d', N.slice(0, 8) + '0A1B2C3D', N.slice(0, 8) + '0a1b2c3', mine + '0', mine + '/', '"><script>', '']) {
    const y = await get('/', cookie(`__Host-aj_fresh=${bad}`)); assert.equal(y.text(), plain, bad); assert.equal(y.h('set-cookie'), null);
  }
  assert.equal((await get('/', { ...cookie(`__Host-aj_fresh=${mine}`), vars: { RELEASE_CACHE: 'off' } })).h('set-cookie'), null);
});

test('a browser that cannot check modules gets the page as it was: by its cookie or, without cookies, by the address', async () => {
  const index = now.all.get('index.html');
  for (const [path, cookie] of [['/', '__Host-aj_plain=1'], ['/friends', 'a=b; __Host-aj_plain=1'], ['/?plain', ''], ['/?add=AJ-1&plain', '']]) {
    const x = await get(path, { headers: { cookie } }); assert.ok(x.plain().equals(index), path); assert.equal(x.h('cache-control'), NEVER); assert.equal(x.h('set-cookie'), null, 'not renewed: asked again after a week');
  }
  for (const cookie of ['aj_plain=1', '__Host-aj_plain=0', '__Host-aj_plain=1x']) assert.ok(!(await get('/', { headers: { cookie } })).plain().equals(index), cookie);
});

test('the previous release comes from the live site, checked file by file; first use needs none; trouble stops the deploy', async () => {
  const site = (read, vars, spoil) => async (url) => { const u = new URL(url), r = await worker.handle(new Request(url), envOf(read, vars)); return spoil?.(u.pathname) ? new Response('other') : r; };
  const from = (g, cur = now.digest) => fromSite('https://m.agentj.app', cur, g);
  const got = await from(site(first.read)); assert.equal(got.digest, O); assert.equal(got.version, '0.0.9');
  assert.deepEqual([...got.files.keys()].sort(), [...old.files.keys()].sort()); for (const [p, b] of got.files) assert.ok(b.equals(old.files.get(p)), p);
  assert.equal((await from(site(live.read))).digest, O, 'the same release deployed again keeps the one before it');
  assert.equal((await from(site(live.read), 'f'.repeat(64))).digest, N, 'another release keeps the live one');
  const olderWorker = async (url) => { const r = await site(first.read)(url), headers = new Headers(r.headers); headers.delete('x-agentj-releases'); return new Response(r.body, { status: r.status, headers }); };
  await assert.rejects(from(olderWorker), /does not say which releases/, 'no header: a first use, which a person has to say'); await assert.rejects(from(site((p) => (p.startsWith('.packed/') ? null : old.all.get(p)))), /cannot read its own list/);
  const deploy = { WRANGLER_COMMAND: 'deploy' }, ours = [{ digest: O, version: '0.0.9' }];
  await assert.rejects(previousRelease(N, { env: deploy, get: olderWorker }), /AJ_WEB_PREVIOUS.*none/s); assert.equal(await previousRelease(N, { env: { ...deploy, AJ_WEB_PREVIOUS: 'none' }, get: olderWorker, recorded: [] }), null, 'the first use goes through with an empty list');
  let asked = 0; const counting = async (url) => { asked++; return site(first.read)(url); };
  await assert.rejects(previousRelease(N, { env: deploy, get: counting, recorded: [{ digest: older.digest, version: '0.0.8' }] }), new RegExp(`${O} is not in releases\\.json.*--record`, 's')); assert.equal(asked, 1, 'nothing of it is even fetched');
  assert.deepEqual(recordedReleases().filter((r) => !/^[0-9a-f]{64}$/.test(r.digest)), [], 'the committed list can be read');
  for (const v of ['off', 'current']) assert.equal(await previousRelease(N, { env: { ...deploy, RELEASE_CACHE: v }, get: async () => assert.fail('the site is not asked') }), null);
  assert.equal(await from(site(first.read, { RELEASE_CACHE: 'off' })), null); assert.equal(await from(site((await deployed(now)).read)), null, 'same release, none before it');
  await assert.rejects(from(site(first.read, {}, (p) => p.endsWith('/js/busy.js'))), /js\/busy\.js is not the file of release/);
  await assert.rejects(from(site(first.read, {}, (p) => p.endsWith('/version.js'))), /not a release manifest/);
  await assert.rejects(from(async () => { throw Error('offline'); }), /offline/); await assert.rejects(from(async () => new Response('', { status: 503 })), /503/);
  await assert.rejects(from(async () => new Response('{}', { headers: { 'x-agentj-releases': 'evil' } })), /unknown way/);
  await assert.rejects(previousRelease(N, { env: {}, get: async () => { throw Error('offline'); } }), /AJ_WEB_PREVIOUS/);
  assert.equal(await previousRelease(N, { env: { WRANGLER_COMMAND: 'dev' } }), null); assert.equal(await previousRelease(N, { env: { AJ_WEB_PREVIOUS: 'none' } }), null);
  assert.equal((await previousRelease(N, { env: deploy, get: site(first.read), recorded: ours })).digest, O);
  const dir = mkdtempSync(join(tmpdir(), 'aj-previous-'));
  try {
    for (const [p, b] of old.all) { mkdirSync(dirname(join(dir, p)), { recursive: true }); writeFileSync(join(dir, p), b); }
    assert.equal((await previousRelease(N, { env: { AJ_WEB_PREVIOUS: dir }, recorded: ours })).digest, O); await assert.rejects(previousRelease(N, { env: { AJ_WEB_PREVIOUS: dir }, recorded: [] }), /not in releases\.json/); assert.equal(await previousRelease(O, { env: { AJ_WEB_PREVIOUS: dir } }), null);
    writeFileSync(join(dir, 'app.js'), 'changed'); await assert.rejects(fromPublic(dir), /app\.js is not the file/); await assert.rejects(previousRelease(N, { env: { AJ_WEB_PREVIOUS: dir } }), /app\.js/);
  } finally { rmSync(dir, { recursive: true, force: true }); }
  await assert.rejects(loadRelease((p) => (p === 'version.js' ? Buffer.from(old.all.get(p).toString().replace('"app.js"', '"../app.js"')) : old.all.get(p))), /bad manifest entry/);
});

test('packing: files shared by two releases are stored once; build.mjs clears the new kind of file too', () => {
  const raw = [...live.packed.keys()].filter((p) => p.endsWith('.raw'));
  assert.equal(raw.length, 6, 'the root page, two changed modules (busy.js, version.js), cache-generations.json and the two files that are gone'); for (const p of raw) assert.ok(cachePath.test(p), p);
  assert.ok(!cachePath.test('.packed/x.raw') && !cachePath.test(`js/${'a'.repeat(64)}.raw`));
  const digest = (p) => (p === 'version.js' ? sha(now.all.get(p)) : now.manifest.files[p]), html = now.all.get('index.html').toString(), page = (h, d = digest) => rootPage(h, N, d, (p) => now.all.get(p).toString());
  assert.throws(() => page(html.replace('src="app.js"', 'src="app2.js"')), /app2\.js/); assert.throws(() => page(html.replace(/app\.css\?rev=./, 'app.css?rev=g')), /another version/);
  for (const gone of ['app.js', 'js/relay.js', 'version.js', 'js/terminal.js', 'vendor/xterm/xterm.mjs', 'forms.css', 'js/release-start.js']) assert.throws(() => page(html, (p) => (p === gone ? undefined : digest(p))), new RegExp(gone.replace('.', '\\.')), `no digest for ${gone}: no page`);
});

// ---- nothing that runs goes unchecked. A new file, or a new way of loading one, turns one of these red.
const tagged = (html) => [...html.matchAll(/<(?:script|link rel="(?:stylesheet|modulepreload)")[^>]*?(?:src|href)="\/r\/[0-9a-f]{64}\/([^"]+)" integrity="sha256-/g)].map((m) => m[1]);
/** Scripts and styles of the release that nobody checks: every way the page has to load one is followed. */
const unchecked = async (r) => {
  const site = await deployed(r), index = JSON.parse(site.read('.packed/index.json')), html = gunzipSync(site.read(`.packed/${index.page}.raw`)).toString();
  const known = new Set(tagged(html)); for (const row of /name="aj-late" content="([^"]*)"/.exec(html)[1].split(';')) for (const p of row.split(/[:,]/)) if (p) known.add(p);
  // loaded alone by code of the page, with integrity(path): the paths are written out, or in a table of vendor files
  for (const p of [...known]) for (const [, x] of r.all.get(p)?.toString().matchAll(/integrity\('([^']+)'\)|/g) || []) if (x) known.add(x);
  for (const p of ['js/render.js', 'js/preview.js']) for (const [, x] of /const LIBS = \{[\s\S]*?\n?\};/.exec(r.all.get(p))[0].matchAll(/'(vendor\/[^']+)'/g)) known.add(x);
  const excused = new Map([
    [PDF_WORKER, 'a Worker takes no integrity; never kept (UNKEPT in worker.ts)'],
    ['i18n.js', 'made by build.mjs for the tests and tools; no page asks for it'], ['js/recovery574.js', 'used by its own test only; no page asks for it'],
    ...JSON.parse(r.all.get('cache-generations.json')).previous.paths.map((p) => [p, 'the previous release\'s language file, for pages of the old kind']),
  ]);
  known.delete(PDF_WORKER);
  return [...r.files.keys()].filter((p) => /\.(?:m?js|css)$/.test(p) && !known.has(p) && !excused.has(p)).sort();
};
test('every script, style and module of the release is checked by the browser before it runs, or has a reason here', async () => {
  assert.deepEqual(await unchecked(now), ['js/fresh.js'], 'the file only this test\'s release has, which nothing loads: the test sees new files');
  // new files that ARE loaded are found by themselves: a new import, a new late module and what it needs
  const more = await release('0.1.2', { 'app.js': (s) => `import './js/new-one.js';\n${s}`, 'js/new-one.js': "export const later = () => import('./new-late.js');\n", 'js/new-late.js': "import './new-deep.js';\n", 'js/new-deep.js': 'export default 1;\n' });
  assert.deepEqual(await unchecked(more), []);
  for (const [p, b] of now.files) if (p.endsWith('.css')) assert.doesNotMatch(b.toString().replace(/\/\*[\s\S]*?\*\//g, ''), /@import/, `${p}: a style that loads another one, which nobody checks`);
  assert.deepEqual(await unchecked(await release('0.1.3', { 'new.css': 'a{}' })), ['new.css']);
  await assert.rejects(packFiles((await release('0.1.4', {})).all, { quality: 1, releases: { current: await release('0.1.4', { 'app.js': (s) => `import './js/none.js';\n${s}` }), previous: null } }), /js\/none\.js, which is not in the release/);
});
test('page code: whatever adds a script or a style gives its integrity, whatever loads a module asks guarded() first', () => {
  const PRE = new Set(['js/release-start.js', 'js/release-heal.js', 'js/release.js', 'sw.js', 'i18n.js', 'js/recovery574.js']), first = new Set(tagged(gunzipSync(live.packed.get(`.packed/${JSON.parse(live.read('.packed/index.json')).page}.raw`)).toString()));
  const findings = (p, text) => {
    const out = [], code = text.replace(/^\s*(?:\/\/|\*|\/\*).*$/gm, ''), dir = p.includes('/') ? 'js/' : '';
    for (const m of code.matchAll(/createElement\(\s*(['"`])(script|link)\1/g)) if (!/\.integrity = integrity\(/.test(code.slice(m.index, m.index + 260))) out.push(`${m[2]} without integrity`);
    for (const m of code.matchAll(/\bimport\(\s*(?:['"]\.\/([^'"?]+))?/g)) { if (m[1] && first.has(dir + m[1])) continue; if (!m[1] || !code.slice(Math.max(0, m.index - 400), m.index).includes('guarded(')) out.push(`import(${m[1] || '…'}) without guarded`); }
    if (/new (?:Shared)?Worker\(|importScripts|\beval\(|new Function\(|insertAdjacentHTML\([^)]*<script|serviceWorker\.register\((?!.*sw\.js)/.test(code)) out.push('another way to run code');
    return out;
  };
  const ours = [...now.files.keys()].filter((p) => /\.m?js$/.test(p) && !/^vendor\/|locale-(?:en|zh)\.|^js\/fresh\.js$/.test(p) && !PRE.has(p)); assert.ok(ours.length > 230);
  const formsOwn = 'link without integrity';   // forms.js adds its style only where the page does not name it: the root page does (test above)
  for (const p of ours) assert.deepEqual(findings(p, now.all.get(p).toString()), p === 'js/forms.js' ? [formsOwn] : [], p);
  assert.match(now.all.get('js/forms.js').toString(), /!document\.querySelector\('link\[data-agentj-forms\]'\)\) \{\n  const css = document\.createElement\('link'\)/);
  for (const [bad, why] of [["const s = document.createElement('script'); s.src = 'x.js';", 'script without integrity'], ["import('./assist-viewer.js')", 'import(assist-viewer.js) without guarded'], ['import(name)', 'import(…) without guarded'], ["new Worker('x.js')", 'another way to run code']])
    assert.deepEqual(findings('js/x.js', bad), [why]);
});

test('page code: what it loads later comes from its own directory; elsewhere nothing changes', async () => {
  const src = (p) => now.all.get(p).toString();
  for (const p of now.files.keys()) if (/^(?:app\.js|js\/(?!locale|vendor-marks))/.test(p) && p.endsWith('.js')) for (const [line] of src(p).matchAll(/^.*\.(?:src|href)\s*=.*$/gm))
    assert.doesNotMatch(line, /=\s*['"`](?:vendor|assets|brand|js)\//, `${p} loads by an address relative to the page: ${line.trim().slice(0, 120)}`);
  const run = (path, protocol = 'https:') => {
    const links = [], document = { cookie: '', querySelector: () => ({ content: 'js/terminal.js:vendor/x.mjs;js/other.js:' }), createElement: () => ({ remove() {} }), head: { append(l) { links.push(l); setTimeout(() => (l.href.includes('retry') ? l.onerror() : l.onload()), 1); } } };
    const m = vm.runInNewContext(`(() => { ${src('js/release.js').replace(/^export /gm, '').replace(/^import VERSION.*$/m, '').replace('import.meta.url', JSON.stringify('https://m.agentj.app' + path))}; return { asset, freshRelease, forgetFresh, integrity, guarded }; })()`,
      { URL, document, crypto, Uint32Array, location: { protocol }, btoa, VERSION: { files: { 'js/terminal.js': 'ab'.repeat(32), 'vendor/x.mjs': 'cd'.repeat(32), 'js/other.js': 'nonsense' } } });
    m.freshRelease(); return Object.assign([m.asset('vendor/jsQR.js'), document.cookie], { m, links, document });
  };
  const seat = run(SEAT + '/js/release.js'); assert.equal(seat.m.integrity('js/none.js'), '');
  for (const at of ['/js/release.js', SEAT + '/js/release.js', `${SEAT}/r/${N}/js/release.js`]) assert.deepEqual([...run(at)], ['vendor/jsQR.js', ''], at);
  const [at, cookie] = run(`/r/${N}/js/release.js`); assert.equal(at, `/r/${N}/vendor/jsQR.js`); assert.match(cookie, new RegExp(`^__Host-aj_fresh=${N.slice(0, 8)}[0-9a-f]{8}; Max-Age=34560000; Path=/; SameSite=Strict; Secure$`));
  assert.match(run(`/r/${N}/js/release.js`, 'http:')[1], /^aj_fresh=[^;]*; Max-Age=34560000; Path=\/; SameSite=Strict$/);
  // no digest, no element; one refused file, no module
  const { m, links, document } = run(`/r/${N}/js/release.js`);
  assert.equal(m.integrity('js/terminal.js'), 'sha256-' + Buffer.from('ab'.repeat(32), 'hex').toString('base64')); for (const p of ['js/none.js', 'js/other.js', 'constructor', '__proto__']) assert.throws(() => m.integrity(p), /no digest/, p);
  await m.guarded('js/terminal.js'); assert.deepEqual(links.map((l) => [l.rel, l.href, l.integrity.length]), [['modulepreload', `/r/${N}/js/terminal.js`, 51], ['modulepreload', `/r/${N}/vendor/x.mjs`, 51]]);
  await assert.rejects(m.guarded('js/terminal.js', '?retry=1'), /was refused/); await assert.rejects(m.guarded('js/other.js'), /no digest/); await assert.rejects(m.guarded('js/term'), /not listed/);
  m.forgetFresh(); assert.equal(document.cookie, '__Host-aj_fresh=; Max-Age=0; Path=/; SameSite=Strict; Secure');
  assert.match(src('js/renew.js'), /export async function clear\(\) \{\n  forgetFresh\(\);/, 'unpaired: the number goes with the ticket'); assert.match(src('app.js'), /ticketQueue\(renew\.clear\);\s+\/\/ P122: unpaired here/);
  assert.equal(run(`/r/${N}.0a1b2c3d/js/release.js`)[0], `/r/${N}.0a1b2c3d/vendor/jsQR.js`);
  assert.match(src('js/reload-guard.js'), /if \(reason === 'settings\.manual'\) globalThis\.dispatchEvent\?\.\(new Event\('aj:fresh-release'\)\);\n\s*navigate\(mode, url\);/);
  assert.match(src('js/release.js'), /addEventListener\?\.\('aj:fresh-release', freshRelease\)/);
  assert.match(src('js/settings.js'), /'settings\.manual'/);
});

/** A page's timers, run by hand. */
const clock = (start) => { const c = { now: start, jobs: [], setTimeout: (f, ms) => { c.jobs.push([c.now + ms, f]); }, run(ms) { const end = c.now + ms; for (;;) { c.jobs.sort((a, b) => a[0] - b[0]); if (!c.jobs.length || c.jobs[0][0] > end) break; const [t, f] = c.jobs.shift(); c.now = t; f(); } c.now = end; } }; return c; };
test('release-heal.js: a page that did not start tries again after 1 s, 3 s and 20 s, then stops; ten minutes later once more from the start; a page that runs is left alone', () => {
  const code = now.all.get('js/release-heal.js').toString(), store = new Map(); let time = 1e12;
  /** One page: `state` = what release-start.js found; → [ms until it reloaded or null, moved to new addresses]. */
  const visit = (state, { onLine = true, blocked = false, app = true, wait = 60000, after, cached = false } = {}) => {
    const c = clock(time), listeners = {}; let at = null;
    const window = { __ajRelease: state, addEventListener: (k, f) => { listeners[k] = f; }, ...(app ? { __ajState: 'ready' } : {}) }, navigator = { onLine }, document = { cookie: '', readyState: 'complete', querySelector: () => ({ getAttribute: () => `/r/${N}/app.js` }) };
    const sessionStorage = { getItem: (k) => { if (blocked) throw Error('blocked'); return store.get(k) ?? null; }, setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) };
    vm.runInNewContext(code, { window, document, sessionStorage, navigator, location: { protocol: 'https:', reload: () => { assert.equal(at, null, 'one reload a page'); at = c.now - time; } }, crypto, Uint32Array, Number, String, setTimeout: c.setTimeout, Date: { now: () => c.now }, performance: { getEntriesByName: () => (cached ? [{ transferSize: 0, decodedBodySize: 9 }] : [{ transferSize: 300, decodedBodySize: 0 }]) } });
    after?.({ state, navigator, listeners }); c.run(wait); time += at ?? wait;
    assert.match(document.cookie, new RegExp(`^(?:|__Host-aj_fresh=${N.slice(0, 8)}[0-9a-f]{8}; Path=/; Max-Age=34560000; SameSite=Strict; Secure)$`)); return [at, !!document.cookie];
  };
  const bad = () => ({ failed: 'x.js', ran: false }), good = () => ({ failed: '', ran: true });
  assert.deepEqual([visit(bad()), visit(bad()), visit(bad()), visit(bad()), visit(bad())], [[1000, false], [3000, true], [20000, true], [null, false], [null, false]], 'three tries, growing pauses, then it stops');
  time += 9 * 60000; assert.deepEqual(visit(bad(), { wait: 3.6e6 }), [1000, false], 'over ten minutes after the last try: counted from zero'); store.clear();
  assert.deepEqual([visit(bad()), visit(bad()), visit(bad()), visit(bad(), { wait: 86400000 })].at(-1), [null, false], 'a page that stopped never starts again by itself, not in a day'); store.clear();
  assert.deepEqual(visit(bad(), { cached: true }), [1000, true], 'wrong in this browser\'s own cache: new addresses at once'); store.clear();
  assert.deepEqual(visit(bad(), { blocked: true }), [null, false], 'cannot count: does not reload'); assert.deepEqual(visit(undefined), [1000, false], 'release-start.js itself was refused'); store.clear();
  assert.deepEqual(visit(bad(), { onLine: false }), [null, false]); assert.deepEqual(visit(bad(), { onLine: false, after: ({ navigator, listeners }) => { navigator.onLine = true; listeners.online(); } }), [1000, false], 'offline: waits until it is online'); store.clear();
  assert.deepEqual(visit({ failed: '', ran: false }), [null, false], 'still loading is not broken'); assert.deepEqual(visit({ failed: '', ran: false }, { after: ({ state }) => { state.failed = 'late.js'; state.onfail(); } }), [1000, false], 'it fails later');
  assert.equal(store.size, 1); assert.deepEqual(visit(good()), [null, false]); assert.equal(store.size, 0, 'a page that runs clears the count');
  assert.deepEqual(visit(good(), { app: false, after: ({ state }) => { state.failed = 'js/locale-zh.js'; state.onfail(); } }), [1000, false], 'app.js waits for its language file, and that is refused');
});

test('release-start.js: the module starts only after every module passed; a browser that cannot check goes to the old page, once', () => {
  const code = now.all.get('js/release-start.js').toString(), D = `/r/${N}/`;
  const page = ({ supports = true, search = '', cookies = true, known = false, had = '', list = true, names = ['js/a.js', 'version.js', 'app.js'], ua = 'UA' } = {}) => {
    const p = { on: {}, added: [], reloads: 0, went: [], store: new Map(known ? [['aj.releaseCheck', 'UA']] : []), clock: clock(0), jar: had };
    const Link = () => ({ relList: { supports: () => supports, contains: () => supports } });
    p.links = names.map((n) => ({ rel: 'modulepreload', integrity: 'sha256-' + n, href: D + n, entry: n === 'app.js' })); const style = { rel: 'stylesheet', integrity: 'sha256-s', href: D + 'app.css' }; p.style = style;
    const document = { currentScript: { src: D + 'js/release-start.js', integrity: 'sha256-me' }, addEventListener: (k, f) => { (p.on[k] ||= []).push(f); }, createElement: Link, getElementById: (id) => { assert.equal(id, 'aj-modules'); return list && { content: {} }; }, querySelector: () => p.links.find((l) => l.entry), querySelectorAll: () => [style, ...p.links, ...p.added], head: { appendChild: (n) => p.added.push(n) },
      get cookie() { return p.jar; }, set cookie(v) { assert.match(v, /^__Host-aj_plain=1; Path=\/; Max-Age=604800; SameSite=Strict; Secure$/); if (cookies) p.jar = v.split(';')[0]; } };
    const window = { addEventListener: (k, f) => { (p.on['w' + k] ||= []).push(f); } };
    vm.runInNewContext(code, { window, document, navigator: { userAgent: ua }, performance: {}, setTimeout: p.clock.setTimeout, localStorage: { getItem: (k) => p.store.get(k) ?? null, setItem: (k, v) => p.store.set(k, v) }, location: { protocol: 'https:', pathname: '/', search, hash: '#p=keep', reload: () => p.reloads++, replace: (u) => p.went.push(u) } });
    p.fire = (k, target) => { for (const f of p.on[k] || []) f({ target }); }; p.state = window.__ajRelease; p.entry = () => p.added.find((n) => n.type === 'module'); p.probe = (q) => p.added.find((n) => n.href?.endsWith(q)); return p;
  };
  let p = page(); assert.equal(p.probe('?wrong').integrity, 'sha256-' + 'A'.repeat(43) + '='); assert.equal(p.probe('?right').integrity, 'sha256-me');
  p.fire('DOMContentLoaded'); for (const l of p.links) p.fire('load', l); assert.equal(p.entry(), undefined, 'the browser has not shown yet that it refuses');
  p.probe('?wrong').onerror(); assert.equal(p.entry(), undefined, 'refused, but maybe nothing arrives at all'); p.probe('?right').onload();
  assert.equal(p.entry().integrity, 'sha256-app.js'); assert.equal(p.entry().src, D + 'app.js'); assert.equal(p.store.get('aj.releaseCheck'), 'UA'); assert.equal(p.state.ran, false); p.entry().onload(); assert.equal(p.state.ran, true);
  // Chromium from the tested version on refuses for certain: nothing is asked that leaves a red line; that the file arrives is still seen
  const chrome = (v) => `Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/${v}.0.0.0 Mobile Safari/537.36`;
  for (const v of [152, 160, 1000]) { p = page({ ua: chrome(v) }); assert.equal(p.probe('?wrong'), undefined, String(v)); p.fire('DOMContentLoaded'); for (const l of p.links) p.fire('load', l); assert.equal(p.entry(), undefined); p.probe('?right').onload(); assert.ok(p.entry()); assert.equal(p.store.get('aj.releaseCheck'), chrome(v)); }
  for (const ua of [chrome(151), chrome(15), chrome(99), 'Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/153.0.0.0 Mobile/15E148 Safari/604.1']) { p = page({ ua }); assert.ok(p.probe('?wrong'), ua); }
  p = page({ known: true }); assert.equal(p.added.length, 0, 'asked once per browser version'); p.fire('DOMContentLoaded'); p.fire('load', p.links[2]); p.fire('load', p.links[0]); assert.equal(p.entry(), undefined); p.fire('load', p.links[1]); assert.ok(p.entry());
  p.fire('error', { integrity: 'sha256-x', href: 'late.css' }); assert.equal(p.state.failed, '', 'what a feature adds later does not reload the page');
  for (const n of [0, 1, 2]) { p = page({ known: true }); let told = 0; p.fire('error', p.links[n]); p.state.onfail = () => told++; p.fire('DOMContentLoaded'); for (const l of p.links) p.fire('load', l); assert.equal(p.entry(), undefined, 'one refused module, no start'); assert.equal(p.state.failed, p.links[n].href); }
  p = page({ known: true }); p.fire('DOMContentLoaded'); p.fire('error', p.style); assert.equal(p.state.failed, p.style.href, 'a refused style too');
  p = page({ known: true, list: false }); p.fire('DOMContentLoaded'); assert.equal(p.state.failed, 'list', 'no list, no start'); assert.equal(p.entry(), undefined);
  // cannot check: says so itself, or lets a wrong one pass, or says nothing
  p = page({ supports: false }); assert.deepEqual([p.reloads, p.went, p.jar, p.state.failed], [1, [], '__Host-aj_plain=1', '']);
  p = page(); p.probe('?wrong').onload(); assert.equal(p.reloads, 1); p.fire('DOMContentLoaded'); for (const l of p.links) p.fire('load', l); assert.equal(p.entry(), undefined);
  p = page(); p.fire('DOMContentLoaded'); p.fire('wload'); p.clock.run(14000); assert.equal(p.reloads, 0); p.clock.run(2000); assert.equal(p.reloads, 1);
  p = page({ known: true }); p.fire('DOMContentLoaded'); p.fire('load', p.links[0]); p.fire('wload'); p.clock.run(60000); assert.equal(p.reloads, 0, 'a slow network is not an old browser');
  // no cookies, or a server that does not listen: never a loop
  p = page({ supports: false, cookies: false }); assert.deepEqual([p.reloads, p.went], [0, ['/?plain#p=keep']]); p = page({ supports: false, cookies: false, search: '?add=AJ-1' }); assert.deepEqual(p.went, ['/?add=AJ-1&plain#p=keep']);
  p = page({ supports: false, had: '__Host-aj_plain=1' }); assert.deepEqual([p.reloads, p.went], [0, ['/?plain#p=keep']]); p = page({ supports: false, search: '?plain' }); assert.deepEqual([p.reloads, p.went, p.state.failed], [0, [], 'plain']);
});
