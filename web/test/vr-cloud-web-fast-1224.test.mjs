// vr-cloud-web-fast-1224 (ADR-A208): the Worker sends the build's precompressed twins of the public files. Every body must decode to
// the exact bytes version.json pins, and anything it cannot be sure about goes out as the original.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { cpSync, existsSync, mkdtempSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { brotliCompressSync, brotliDecompressSync, gunzipSync } from 'node:zlib';
import * as worker from '../worker.ts';
import { cachePath } from '../build-cache.mjs';
import { pack, packFiles, publicFiles } from '../pack.mjs';
import { PUBLIC, sha, assetServer, fromDir, envFor, packedRead } from './vr-cloud-web-fast-1224-assets.mjs';

const read = await packedRead(), MAN = JSON.parse(read('version.json'));
const files = new Map([...Object.keys(MAN.files), 'version.json', 'version.js'].map((p) => [p, read(p)]));
const unpack = { br: brotliDecompressSync, gzip: gunzipSync };
const get = async (path, headers = {}, { method = 'GET', reader = read, cf } = {}) => {
  const assets = assetServer(reader), req = new Request('https://m.agentj.app' + path, { method, headers });
  if (cf) Object.defineProperty(req, 'cf', { value: cf });
  const r = await worker.handle(req, envFor(assets));
  return { r, status: r.status, h: (k) => r.headers.get(k), body: Buffer.from(await r.arrayBuffer()), calls: assets.calls };
};
const decoded = (x) => (x.h('content-encoding') ? unpack[x.h('content-encoding')](x.body) : x.body);
const style = MAN && Object.keys(MAN.files).find((p) => /^app\.[0-9a-f]{64}\.css\.gz$/.test(p) && gunzipSync(read(p)).equals(read('app.css')));
const styleUrl = `/app.css?rev=${sha(read('app.css'))}`;
const locale = Object.keys(MAN.files).find((p) => /^js\/locale-zh\./.test(p));

// path → the original bytes, whether it is packed
const KINDS = [['/', 'index.html', true], ['/app.js', 'app.js', true], ['/js/relay.js', 'js/relay.js', true], ['/i18n.js', 'i18n.js', true], ['/controls.css', 'controls.css', true],
  [styleUrl, 'app.css', true], ['/' + locale, locale, true], ['/version.json', 'version.json', true], ['/version.js', 'version.js', true], ['/sw.js', 'sw.js', true],
  ['/manifest.webmanifest', 'manifest.webmanifest', true], ['/vendor/pdfjs/pdf.min.mjs', 'vendor/pdfjs/pdf.min.mjs', true],
  ['/brand/fonts/ubuntu-400.woff2', 'brand/fonts/ubuntu-400.woff2', false], ['/apple-touch-icon.png', 'apple-touch-icon.png', false], ['/assets/cue-idle.mp3', 'assets/cue-idle.mp3', false]];

for (const coding of ['br', 'gzip']) test(`${coding}: every kind of static file decodes to the bytes version.json pins`, async () => {
  for (const [url, path, packs] of KINDS) {
    const x = await get(url, { 'accept-encoding': coding }), raw = read(path);
    assert.equal(x.status, 200, url);
    assert.equal(x.h('content-encoding'), packs ? coding : null, url);
    assert.ok(decoded(x).equals(raw), `${url} decodes to the original`);
    if (MAN.files[path]) assert.equal(sha(decoded(x)), MAN.files[path], url);
    if (packs) { assert.ok(x.body.length < raw.length * 0.9, `${url} is smaller`); assert.equal(x.h('content-length'), String(x.body.length)); }
    assert.match(x.h('vary') || '', /accept-encoding/i, url);
    assert.match(x.h('cache-control'), /(^|, )no-transform(,|$)/, url);
  }
});

test('accept-encoding: br, gzip, neither, identity, malformed — and the visitor\'s own order and refusals', async () => {
  const want = async (value, coding, cf) => {
    const x = await get('/js/relay.js', value === null ? {} : { 'accept-encoding': value }, { cf });
    assert.equal(x.h('content-encoding'), coding, `${value} ${JSON.stringify(cf)}`);
    assert.ok(decoded(x).equals(read('js/relay.js')), String(value));
    assert.match(x.h('vary') || '', /accept-encoding/i, 'the original varies too');
  };
  await want('br', 'br'); await want('gzip', 'gzip'); await want('gzip, deflate, br, zstd', 'br'); await want('GZIP , BR', 'br');
  await want(null, null); await want('', null); await want('deflate, zstd', null);
  await want('identity', null); await want('identity;q=1, br;q=0.5', null);
  await want('brr', null); await want('br;q=abc', null); await want('br;q=2', null); await want(';;,,=', null); await want('gzip br', null);
  await want('br;q=0, gzip', 'gzip'); await want('br;q=0.2, gzip;q=0.9', 'gzip'); await want('br;q=0, gzip;q=0.0', null);
  // Cloudflare replaces the header on its way in; the visitor's own value decides
  await want('gzip, br', 'gzip', { clientAcceptEncoding: 'gzip' }); await want('gzip, br', null, { clientAcceptEncoding: '' }); await want('gzip, br', 'br', { country: 'JP' });
});

test('HEAD: the headers of GET, no body', async () => {
  for (const url of ['/', '/js/relay.js', styleUrl]) for (const ae of ['br', 'identity']) {
    const g = await get(url, { 'accept-encoding': ae }), h = await get(url, { 'accept-encoding': ae }, { method: 'HEAD' });
    assert.equal(h.status, 200); assert.equal(h.body.length, 0);
    assert.deepEqual([...h.r.headers], [...g.r.headers], `${url} ${ae}`);
    if (ae === 'br') assert.equal(h.h('content-encoding'), 'br');
  }
});

test('304: each coding has its own etag; another coding\'s etag never matches', async () => {
  const br = await get('/js/relay.js', { 'accept-encoding': 'br' }), gz = await get('/js/relay.js', { 'accept-encoding': 'gzip' }), raw = await get('/js/relay.js');
  assert.equal(new Set([br, gz, raw].map((x) => x.h('etag'))).size, 3);
  for (const tag of [br.h('etag'), 'W/' + br.h('etag'), `"x", ${br.h('etag')}`]) {
    const x = await get('/js/relay.js', { 'accept-encoding': 'br', 'if-none-match': tag });
    assert.equal(x.status, 304); assert.equal(x.body.length, 0); assert.equal(x.h('etag'), br.h('etag')); assert.equal(x.h('content-encoding'), null);
    assert.match(x.h('vary'), /accept-encoding/i); assert.match(x.h('cache-control'), /no-store, no-transform/); assert.ok(x.h('content-security-policy'));
  }
  assert.equal((await get('/js/relay.js', { 'accept-encoding': 'gzip', 'if-none-match': br.h('etag') })).status, 200);
  assert.equal((await get('/js/relay.js', { 'accept-encoding': 'identity', 'if-none-match': br.h('etag') })).status, 200);
  assert.equal((await get('/js/relay.js', { 'accept-encoding': 'identity', 'if-none-match': raw.h('etag') })).status, 304);
});

test('range: bytes of the original, unpacked; one that continues a packed body starts over', async () => {
  const raw = read('js/relay.js');
  const x = await get('/js/relay.js', { 'accept-encoding': 'br', range: 'bytes=100-199' });
  assert.equal(x.status, 206); assert.equal(x.h('content-encoding'), null); assert.ok(x.body.equals(raw.subarray(100, 200)));
  assert.equal(x.h('content-range'), `bytes 100-199/${raw.length}`); assert.match(x.h('vary') || '', /accept-encoding/i);
  const etag = (await get('/js/relay.js', { 'accept-encoding': 'br' })).h('etag');
  for (const ae of ['br', 'identity']) {
    const y = await get('/js/relay.js', { 'accept-encoding': ae, range: 'bytes=100-199', 'if-range': etag });
    assert.equal(y.status, 200, ae); assert.ok(decoded(y).equals(raw), ae);
  }
});

test('404: unknown files, the twins\' own addresses, and a digest that belongs to another file', async () => {
  const twin = sha(read('js/relay.js'));
  for (const url of ['/js/none.js', '/.packed/index.json', `/.packed/${twin}.br`, `/%2epacked/${twin}.br`, `/abcdefgh/.packed/${twin}.gz`, `/app.css?rev=${twin}`, `/js/locale-zh.${twin}.js`, `/app.css?rev=${'a'.repeat(64)}`]) {
    const x = await get(url, { 'accept-encoding': 'br' });
    assert.equal(x.status, 404, url); assert.equal(x.h('content-encoding'), null, url); assert.doesNotMatch(x.h('cache-control') || '', /immutable/, url);
  }
});

test('a redirect of the asset server stays a redirect (/index.html → /)', async () => {
  const assets = assetServer(read), plain = assets.fetch, modes = [];
  assets.fetch = async (req) => {
    if (new URL(req.url).pathname !== '/index.html') return plain(req);
    modes.push(req.redirect);   // like the runtime: "follow" would hand back the target's 200
    return req.redirect === 'manual' ? new Response(null, { status: 307, headers: { location: '/' } }) : plain(new Request('https://m.agentj.app/', req));
  };
  const r = await worker.handle(new Request('https://m.agentj.app/index.html', { headers: { 'accept-encoding': 'br' }, redirect: 'manual' }), envFor(assets));
  assert.equal(r.status, 307); assert.equal(r.headers.get('location'), '/'); assert.equal(r.headers.get('content-encoding'), null);
  assert.ok(modes.every((m) => m === 'manual'));
});

test('seat pages: packed too, except the manifest made for the seat', async () => {
  const page = await get('/abcdefgh/', { 'accept-encoding': 'br' });
  assert.equal(page.h('content-encoding'), 'br'); assert.ok(decoded(page).equals(read('index.html')));
  assert.match(page.h('content-security-policy'), /\/abcdefgh\/\.aj\/rt/);
  const m = await get('/abcdefgh/manifest.webmanifest?n=Home', { 'accept-encoding': 'br' });
  assert.equal(m.h('content-encoding'), null); assert.equal(JSON.parse(m.body).name, 'Agent J · Home');
});

test('security headers are the same with and without a coding', async () => {
  for (const url of ['/', '/js/relay.js', '/version.json', styleUrl]) {
    const a = await get(url, { 'accept-encoding': 'br' }), b = await get(url, { 'accept-encoding': 'identity' });
    assert.equal(a.h('content-encoding'), 'br');
    for (const k of ['content-security-policy', 'permissions-policy', 'x-robots-tag', 'referrer-policy', 'x-frame-options', 'x-content-type-options', 'strict-transport-security', 'cache-control', 'content-type', 'vary']) assert.equal(a.h(k), b.h(k), `${url} ${k}`);
  }
  assert.equal((await get(styleUrl, { 'accept-encoding': 'br' })).h('cache-control'), 'private, no-store, no-transform');   // was: kept for a year (vr-cloud-web-cache-tail-1224, R2)
});

test('integrity: a missing, cut or foreign twin, or a broken index, sends the original', async () => {
  const digest = sha(read('js/relay.js')), twin = `.packed/${digest}.br`;
  const swaps = { missing: null, cut: read(twin).subarray(0, 900), foreign: brotliCompressSync(Buffer.from('alert(1)')), sameSize: Buffer.alloc(read(twin).length, 1) };
  for (const [name, bytes] of Object.entries(swaps)) {
    const x = await get('/js/relay.js', { 'accept-encoding': 'br' }, { reader: (p) => (p === twin ? bytes : read(p)) });
    assert.equal(x.status, 200, name); assert.equal(x.h('content-encoding'), null, name); assert.ok(x.body.equals(read('js/relay.js')), name);
  }
  for (const bad of [null, Buffer.from('{'), Buffer.from('{"v":2}'), Buffer.from('null')]) {
    const x = await get('/js/relay.js', { 'accept-encoding': 'br' }, { reader: (p) => (p === '.packed/index.json' ? bad : read(p)) });
    assert.equal(x.h('content-encoding'), null); assert.ok(x.body.equals(read('js/relay.js')));
  }
  const cssTwin = `.packed/${sha(read('app.css'))}.br`;
  const css = await get(styleUrl, { 'accept-encoding': 'br' }, { reader: (p) => (p === cssTwin ? swaps.foreign : read(p)) });
  assert.equal(css.h('content-encoding'), null); assert.ok(css.body.equals(read('app.css')), 'the versioned style falls back to its verified copy');
});

test('an already packed style is passed on, not unpacked and sent again', async () => {
  const x = await get(styleUrl, { 'accept-encoding': 'gzip' });
  assert.equal(x.h('content-encoding'), 'gzip'); assert.ok(x.body.length < read('app.css').length / 4);
  assert.ok(!x.calls.some((c) => c.endsWith('/' + style) || c.endsWith(' ' + style)), 'the copy that would need unpacking is not read');
});

test('every file of version.json, asked for by its own name, decodes to the digest listed there', async () => {
  for (const [path, digest] of Object.entries(MAN.files)) for (const coding of ['br', 'gzip', 'identity']) {
    const x = await get(path === 'index.html' ? '/' : '/' + path, { 'accept-encoding': coding });
    assert.equal(sha(decoded(x)), digest, `${coding} ${path}`);
  }
});

test('pack: every twin decodes to its original; the manifest and the source tree know nothing of them', async () => {
  const index = JSON.parse(read('.packed/index.json'));
  for (const [path, digest] of Object.entries(index.files)) {
    const raw = path.endsWith('.css.gz') ? gunzipSync(files.get(path)) : files.get(path);
    assert.equal(sha(raw), digest, path);
    for (const [coding, [hash, size]] of Object.entries(index.packed[digest])) {
      const twin = read(`.packed/${digest}.${coding === 'br' ? 'br' : 'gz'}`);
      assert.equal(sha(twin), hash, path); assert.equal(twin.length, size); assert.ok(unpack[coding](twin).equals(raw), `${path} ${coding}`);
    }
  }
  for (const p of ['index.html', 'app.js', 'app.css', 'controls.css', 'i18n.js', 'js/relay.js', 'version.js', 'version.json']) assert.ok(index.files[p], p);
  const old = JSON.parse(read('cache-generations.json')).previous;
  if (old) for (const p of old.paths) assert.ok(index.files[p], `the previous release's ${p} is packed too`);
  assert.ok(!Object.keys(MAN.files).some((p) => p.startsWith('.packed/')), 'twins are transport, not part of the pinned set');
});

test('pack: writes a whole new .packed/, nothing stale stays, same input → same output, .preview/ is never packed', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'aj-packed-'));
  try {
    const put = (p, b) => { mkdirSync(dirname(join(dir, p)), { recursive: true }); writeFileSync(join(dir, p), b); };
    for (const p of ['controls.css', 'version.json', 'apple-touch-icon.png', 'robots.txt']) put(p, files.get(p));
    put('.preview/' + 'a'.repeat(64) + '.json', Buffer.alloc(5000, 'x')); put('.packed/' + 'b'.repeat(64) + '.br', 'old');
    const first = await pack(dir), names = () => readdirSync(join(dir, '.packed')).sort();
    assert.deepEqual(names(), [...first.keys()].map((p) => p.slice(8)).sort());
    assert.deepEqual(Object.keys(JSON.parse(first.get('.packed/index.json')).files), ['controls.css', 'version.json']);
    assert.ok(!publicFiles(dir).has('.packed/index.json')); assert.deepEqual([...await pack(dir)], [...first]);
    put('controls.css', 'x{}'.repeat(900)); await pack(dir);
    assert.ok(!names().includes(sha(files.get('controls.css')) + '.br'), 'the twin of the old bytes is gone'); assert.equal(names().length, first.size);
    assert.deepEqual([...await packFiles(new Map())].map(([p]) => p), ['.packed/index.json']);
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

test('every deploy packs first; build.mjs leaves the twins out of the manifest and clears them', () => {
  assert.match(readFileSync(new URL('../wrangler.toml', import.meta.url), 'utf8'), /^\[build\]\ncommand = "node pack\.mjs"/m);
  for (const p of ['.packed/index.json', `.packed/${'a'.repeat(64)}.br`, `.packed/${'a'.repeat(64)}.gz`]) assert.ok(cachePath.test(p), p);
  for (const p of ['.packed/../app.js', '.packed/x.br', 'js/.packed/index.json', '.packed/index.json/x']) assert.ok(!cachePath.test(p), p);
  const root = mkdtempSync(join(tmpdir(), 'aj-packed-build-')), at = (p) => join(root, 'agentjarvis', p), from = (p) => fileURLToPath(new URL('../../' + p, import.meta.url));
  try {
    for (const p of ['web/build.mjs', 'web/build-cache.mjs', 'web/i18n', 'web/styles', 'web/brand', 'web/public', 'brand', 'protocol', 'host/agentj/__init__.py']) if (existsSync(from(p))) cpSync(from(p), at(p), { recursive: true });
    mkdirSync(at('web/public/.packed'), { recursive: true }); writeFileSync(at('web/public/.packed/index.json'), '{}'); writeFileSync(at(`web/public/.packed/${'a'.repeat(64)}.br`), 'x');
    execFileSync(process.execPath, [at('web/build.mjs')], { stdio: 'pipe' });
    assert.deepEqual(readdirSync(at('web/public/.packed')), []); assert.equal(sha(readFileSync(at('web/public/version.json'))), sha(files.get('version.json')), 'the manifest is the same with and without them');
  } finally { rmSync(root, { recursive: true, force: true }); }
});

test('worker.ts says why precompressing keeps no-transform whole', () => {
  const W = readFileSync(new URL('../worker.ts', import.meta.url), 'utf8');
  assert.match(W, /ADR-A208[\s\S]{0,900}no-transform/); assert.match(W, /encodeBody: "manual"/);
});
