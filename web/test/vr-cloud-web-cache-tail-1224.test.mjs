// vr-cloud-web-cache-tail-1224: what the second review of the release directories left open (R1, R2, R4, R5, R6 in
// .jarvis/SECURITY-vr-cloud-web-cache-1224.md, 「复审」) and the size of the preview bundle. Nothing here talks to a real site.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { execFile, execFileSync } from 'node:child_process';
import { chmodSync, cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { delimiter, dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { gunzipSync } from 'node:zlib';
import * as worker from '../worker.ts';
import * as packing from '../pack.mjs';
import { freezePreview } from '../preview-bundle.mjs';
import { fromSite, moduleGraph } from '../release-dirs.mjs';
import { deployed, envOf, release, secureSite } from './vr-cloud-web-cache-1224-lib.mjs';
import { fromDir, sha } from './vr-cloud-web-fast-1224-assets.mjs';

const WEB = fileURLToPath(new URL('..', import.meta.url)), TOML = readFileSync(join(WEB, 'wrangler.toml'), 'utf8'), SEAT = '/abcdefgh', NEVER = 'private, no-store, no-transform';
const { previousRelease, publicFiles } = packing;
const N = await release('0.1.0'), M = await release('0.1.1', { 'js/busy.js': (s) => s + '\n// M\n' });
const live = await deployed(M, N);
const ask = (path, { headers = {}, vars = {}, read = live.read } = {}) => worker.handle(new Request('https://m.agentj.app' + path, { headers }), envOf(read, vars));
const temp = (t) => { const dir = mkdtempSync(join(tmpdir(), 'aj-tail-')); t.after(() => rmSync(dir, { recursive: true, force: true })); return dir; };
const put = (dir, files) => { for (const [p, b] of files) { mkdirSync(dirname(join(dir, p)), { recursive: true }); writeFileSync(join(dir, p), b); } };

// ---------------------------------------------------------------- R1
/** A repository with agentjarvis/web at two releases, a real site that serves the newer one, and a `wrangler` that runs the [build] of
 *  the folder it is started in, as the real one does, and publishes that folder. */
async function world(t) {
  const site = await secureSite({ handle: worker.handle, read: live.read }), root = temp(t), repo = join(root, 'repo'), web = join(repo, 'agentjarvis/web'), bin = join(root, 'bin'), out = join(root, 'published');
  t.after(() => site.stop());
  const git = (...a) => execFileSync('git', ['-C', repo, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', ...a], { encoding: 'utf8' }).trim();
  const list = (...rs) => JSON.stringify({ v: 1, releases: rs.map((r) => ({ digest: r.digest, version: r.version })) });
  const source = (r, records) => {
    rmSync(web, { recursive: true, force: true }); mkdirSync(web, { recursive: true });
    for (const f of ['pack.mjs', 'release-dirs.mjs', 'back.mjs', 'worker.ts', 'entry.ts']) if (existsSync(join(WEB, f))) cpSync(join(WEB, f), join(web, f));
    const slow = 'quality = 11', packer = readFileSync(join(web, 'pack.mjs'), 'utf8'); assert.ok(packer.includes(slow)); writeFileSync(join(web, 'pack.mjs'), packer.replace(slow, 'quality = 1'));   // the best compression takes 20 s a deploy
    writeFileSync(join(web, 'wrangler.toml'), TOML.replace(/^WEB_HOST = .*$/m, `WEB_HOST = "${new URL(site.url).host}"`)); put(join(web, 'public'), r.all);
    if (records) writeFileSync(join(web, 'releases.json'), records);
  };
  const commit = (name) => { git('add', '-A'); git('commit', '-qm', name); return git('rev-parse', 'HEAD'); };
  mkdirSync(repo, { recursive: true }); git('init', '-q', '-b', 'main');
  mkdirSync(bin); writeFileSync(join(bin, 'wrangler'), `#!${process.execPath}
const { execSync } = require('node:child_process'), { cpSync, readFileSync, rmSync } = require('node:fs');
if (process.argv[2] !== 'deploy') process.exit(9);
console.log('wrangler ' + process.argv.slice(2).join(' '));
const build = /^\\[build\\]\\s*command = "([^"]+)"/m.exec(readFileSync('wrangler.toml', 'utf8'))[1];
try { execSync(build, { stdio: 'inherit', env: { ...process.env, WRANGLER_COMMAND: 'deploy' } }); } catch { process.exit(1); }
if (!process.argv.includes('--dry-run')) { rmSync(${JSON.stringify(out)}, { recursive: true, force: true }); cpSync('.', ${JSON.stringify(out)}, { recursive: true }); }
`); chmodSync(join(bin, 'wrangler'), 0o755);
  // the site lives in this process: nothing here may block. The certificate is the test's own, hence NODE_TLS_REJECT_UNAUTHORIZED
  const run = (command, args, env = {}) => new Promise((ok) => execFile(command, args, { cwd: web, encoding: 'utf8', env: { PATH: bin + delimiter + process.env.PATH, HOME: root, TMPDIR: root, NODE_TLS_REJECT_UNAUTHORIZED: '0', ...env } }, (e, stdout, stderr) => ok({ code: e ? e.code : 0, text: stdout + stderr })));
  return { site, root, web, out, git, list, source, commit, run, publish: () => site.publish(fromDir(join(out, 'public'))), left: () => readdirSync(root).filter((n) => n.startsWith('aj-web-back-')) };
}
const get = async (w, path) => { const log = w.site.env; const r = await worker.handle(new Request(w.site.url.slice(0, -1) + path), log); return { status: r.status, text: Buffer.from(await r.arrayBuffer()).toString(), h: (k) => r.headers.get(k) }; };

test('R1. going back: one command takes the older release live again, the newer one stays for the pages that are open, and forward again works', async (t) => {
  const w = await world(t); w.source(N, w.list(N)); const older = w.commit('N'); w.source(M, w.list(N, M)); const newer = w.commit('M');
  // the old way, which the runbook used to recommend: older source, older list
  w.git('checkout', '-q', older); const plain = await w.run('wrangler', ['deploy']);
  assert.notEqual(plain.code, 0); assert.match(plain.text, /not in releases\.json/); assert.match(plain.text, /node back\.mjs <commit>/, 'it says what to do instead'); assert.ok(!existsSync(w.out));
  w.git('checkout', '-q', newer);
  const dry = await w.run('node', ['back.mjs', older, '--dry-run']); assert.equal(dry.code, 0, dry.text); assert.ok(!existsSync(w.out), 'a dry run publishes nothing');
  const back = await w.run('node', ['back.mjs', older]); assert.equal(back.code, 0, back.text);
  assert.match(back.text, new RegExp(`going back to 0\\.1\\.0 ${N.digest}`)); assert.match(back.text, new RegExp(`previous 0\\.1\\.1 ${M.digest}`));
  assert.equal(w.git('status', '--porcelain'), '', 'the checkout is untouched'); assert.equal(w.git('rev-parse', 'HEAD'), newer); assert.deepEqual(w.left(), [], 'nothing is left behind');
  w.publish();
  assert.equal((await get(w, '/version.json')).h('x-agentj-releases'), `${N.digest}, ${M.digest}`); assert.ok((await get(w, '/')).text.includes(`/r/${N.digest}/app.js`));
  assert.match((await get(w, `/r/${M.digest}/js/busy.js`)).text, /\/\/ M\n$/, 'a page of the newer release that is open keeps its files'); assert.doesNotMatch((await get(w, `/r/${N.digest}/js/busy.js`)).text, /\/\/ M\n$/);
  // forward again, the ordinary way
  const again = await w.run('wrangler', ['deploy']); assert.equal(again.code, 0, again.text); w.publish();
  assert.equal((await get(w, '/version.json')).h('x-agentj-releases'), `${M.digest}, ${N.digest}`);
});

test('R1. going back lets nothing unknown through: a live release nobody recorded, an older one never published, a changed older one', async (t) => {
  const w = await world(t), X = await release('0.1.1', { 'js/busy.js': (s) => s + '\n// somebody else\n' });
  w.source(N, w.list(N)); const older = w.commit('N'); w.source(X, w.list(N)); const draft = w.commit('never published');
  w.source(N, w.list(N)); writeFileSync(join(w.web, 'public/app.js'), 'changed'); const spoilt = w.commit('spoilt');
  w.source(M, w.list(N, M)); w.commit('M');
  w.site.publish((await deployed(X, M)).read);
  const bad = await w.run('node', ['back.mjs', older]); assert.equal(bad.code, 1); assert.match(bad.text, new RegExp(`${X.digest} is not in releases\\.json`)); assert.match(bad.text, /NOT DEPLOYED/);
  assert.ok(!w.site.log.some((x) => x.path.startsWith('/r/')), 'not one of its files was fetched');
  const none = await w.run('node', ['back.mjs', older], { AJ_WEB_PREVIOUS: 'none' }); assert.equal(none.code, 0, none.text); assert.match(none.text, /previous none/); rmSync(w.out, { recursive: true });
  for (const [what, why] of [[draft, /never recorded as published/], [spoilt, /app\.js is not the file/], ['nowhere', /NOT DEPLOYED/], ['--dry-run', /usage/]]) {
    const r = await w.run('node', ['back.mjs', what]); assert.notEqual(r.code, 0, what); assert.match(r.text, why); assert.doesNotMatch(r.text, /^wrangler /m, 'wrangler is not even started');
  }
  assert.ok(!existsSync(w.out)); assert.deepEqual(w.left(), []);
  // source from before the list: says what that means, and deploys as it always did
  w.source(N, null); writeFileSync(join(w.web, 'wrangler.toml'), '[build]\ncommand = "node -v"\n'); const ancient = w.commit('before the list'); w.source(M, w.list(N, M)); w.commit('M again');
  const r = await w.run('node', ['back.mjs', ancient]); assert.equal(r.code, 0, r.text); assert.match(r.text, /WARNING: this source is from before release folders/);
});

// ---------------------------------------------------------------- R2
test('R2. a seat\'s page, the plain page and the page with the switch off: the phone may keep nothing, whatever the address', async () => {
  const styles = ['app.css', 'brand/base.css'].map((p) => `${p}?rev=${M.manifest.files[p]}`), env = { AE: { 'accept-encoding': 'br' } };
  const names = [...M.all.keys(), ...styles, ...JSON.parse(M.all.get('cache-generations.json')).previous.paths, '', 'friends', '?plain'];
  for (const p of names) for (const [at, o] of [[SEAT + '/', {}], ['/', { headers: { cookie: '__Host-aj_plain=1' } }], ['/', { vars: { RELEASE_CACHE: 'off' } }]]) {
    const x = await ask(at + p, { ...o, headers: { ...env.AE, ...o.headers } }); await x.body?.cancel();
    assert.equal(x.headers.get('cache-control'), NEVER, at + p);
  }
  for (const p of styles) { const x = await ask(SEAT + '/' + p); assert.equal(x.status, 200); assert.equal(sha(Buffer.from(await x.arrayBuffer())), p.split('rev=')[1], 'still checked before it leaves'); }
  assert.match((await ask(`/r/${M.digest}/app.js`)).headers.get('cache-control'), /immutable/, 'the checked directory is kept as before');
});

test('R2. the language files have addresses no phone was ever allowed to keep', () => {
  // published with permission to be kept for a year: both generations of the release before this change
  const kept = ['zh.4383e90fa32ddaeb08136db0d1ae39296adf9f61cd3c0d308cdd14b16824fa7d', 'en.adf02a28e2c67b9e313634d0861ebaeeecde7e8b0d2a3997fcf3218e13b37a4f', 'zh.dd2b8fe0de102d96250958b4e4764fcb4697f3e308c165e48335dc557fb903b4', 'en.c8ef19402d9fd4ae9ef436635b5ddf70e4717712aa97e9e124b3e70508615fea'];
  const loaders = readFileSync(join(WEB, 'public/js/locale-assets.js'), 'utf8').split('export const common')[0], named = [...loaders.matchAll(/import\("\.\/locale-((?:en|zh)\.[0-9a-f]{64})\.js"\)/g)].map((m) => m[1]);
  assert.equal(named.length, 2); for (const n of named) {
    assert.ok(!kept.includes(n), n); const text = readFileSync(join(WEB, `public/js/locale-${n}.js`), 'utf8'); assert.equal(sha(text), n.slice(3));
    assert.ok(text.startsWith('export default { "'), 'the same words as they were written before would have the old address again: build-cache.mjs says why');
  }
});

// ---------------------------------------------------------------- R4
test('R4. RELEASE_CACHE is read as wrangler reads it, and anything unclear stops', () => {
  const line = 'RELEASE_CACHE = "on"', toml = (x) => { assert.ok(TOML.includes(line)); return TOML.replace(line, () => x); }, read = (x) => packing.releaseSwitch(toml(x));
  for (const [x, v] of [[line, 'on'], [line + '   # back on', 'on'], [line + '# "off"', 'on'], ["RELEASE_CACHE = 'off'", 'off'], ['  RELEASE_CACHE="current" # one', 'current'], ['# RELEASE_CACHE = "off"\n' + line, 'on']]) assert.equal(read(x), v, x);
  assert.equal(packing.releaseSwitch(TOML.replaceAll('\n', '\r\n')), 'on');
  for (const x of ['RELEASE_CACHE = "ON"', 'RELEASE_CACHE = "On"', 'RELEASE_CACHE = "on "', 'RELEASE_CACHE = ""', 'RELEASE_CACHE = "true"']) assert.throws(() => read(x), /Write exactly "on", "current" or "off"/, x);
  for (const x of ['RELEASE_CACHE = true', 'RELEASE_CACHE = on', 'RELEASE_CACHE = "on" "off"', 'RELEASE_CACHE = """on"""', 'RELEASE_CACHE = "o\\u006e"', 'RELEASE_CACHE = "on', '"RELEASE_CACHE" = "on"', '', '# ' + line, 'release_cache = "on"', line + '\n' + line, line + '\nRELEASE_CACHE = "off"', '[env.x.vars]\n' + line])
    assert.throws(() => read(x), /wrangler\.toml/, JSON.stringify(x));
  assert.throws(() => packing.releaseSwitch(TOML.replace(line, '') + '\n' + line), /exactly once, in \[vars\]/, 'at the end of the file it belongs to another table');
});

test('R4. packing stops at a value nobody knows, for deploy and dev, before it writes anything; the Worker says it aloud and the next deploy stops', async (t) => {
  const dir = temp(t); for (const f of ['pack.mjs', 'release-dirs.mjs', 'releases.json']) cpSync(join(WEB, f), join(dir, f)); put(join(dir, 'public'), M.all);
  const run = (value, env = {}) => { writeFileSync(join(dir, 'wrangler.toml'), TOML.replace('RELEASE_CACHE = "on"', `RELEASE_CACHE = ${value}`)); try { return execFileSync(process.execPath, ['pack.mjs'], { cwd: dir, encoding: 'utf8', stdio: 'pipe', env: { PATH: process.env.PATH, ...env } }); } catch (e) { return `STOPPED ${e.stderr}`; } };
  for (const command of ['deploy', 'dev']) for (const value of ['"ON"', '"true"', 'true']) assert.match(run(value, { WRANGLER_COMMAND: command, AJ_WEB_PREVIOUS: 'none' }), /^STOPPED[\s\S]*RELEASE_CACHE/);
  assert.match(run('"on"', { WRANGLER_COMMAND: 'deploy', AJ_WEB_PREVIOUS: 'none', RELEASE_CACHE: 'off' }), /^STOPPED[\s\S]*"off" in this shell and "on" in wrangler\.toml/);
  assert.ok(!existsSync(join(dir, 'public/.packed')));
  await assert.rejects(previousRelease(M.digest, { env: { RELEASE_CACHE: 'ON' }, get: () => assert.fail('the site is not asked') }), /Write exactly/);
  for (const v of ['ON', 'on ', 'true', '', undefined]) {
    for (const p of ['/', '/version.json']) assert.match((await ask(p, { vars: { RELEASE_CACHE: v } })).headers.get('x-agentj-setting'), /RELEASE_CACHE/, `${p} ${v}`);
    await assert.rejects(fromSite('https://m.agentj.app', N.digest, (url) => ask(new URL(url).pathname, { vars: { RELEASE_CACHE: v } })), /RELEASE_CACHE it does not know/);
  }
  for (const v of ['on', 'current', 'off']) for (const p of ['/', '/version.json']) assert.equal((await ask(p, { vars: { RELEASE_CACHE: v } })).headers.get('x-agentj-setting'), null);
});

// ---------------------------------------------------------------- R5, R6
test('R5. every try used up and the tab reloaded by hand: a wrong copy of the browser\'s own gets new addresses, a wrong answer of the site does not, and it ends', () => {
  const code = M.all.get('js/release-heal.js').toString(), store = new Map(); let time = 1e12;
  const visit = (cached) => {
    const jobs = []; let reloads = 0; const document = { cookie: '', readyState: 'complete', querySelector: () => ({ getAttribute: () => `/r/${M.digest}/app.css` }) };
    vm.runInNewContext(code, { window: { __ajRelease: { failed: 'x.js' }, addEventListener() {} }, document, navigator: { onLine: true }, location: { protocol: 'https:', reload: () => reloads++ }, crypto, Uint32Array, setTimeout: (f, ms) => jobs.push([ms, f]), Date: { now: () => time },
      sessionStorage: { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: (k) => store.delete(k) }, performance: { getEntriesByName: () => [cached ? { transferSize: 0, decodedBodySize: 9 } : { transferSize: 300, decodedBodySize: 9 }] } });
    const waits = jobs.map(([ms, f]) => { time += ms; f(); return ms; }); return [waits, reloads, /^__Host-aj_fresh=/.test(document.cookie)];
  };
  assert.deepEqual([visit(false), visit(false), visit(false), visit(false)], [[[1000], 1, false], [[3000], 1, true], [[20000], 1, true], [[], 0, false]]);
  assert.deepEqual(visit(true), [[1000], 1, true], 'reloaded by hand: the copy of the last try'); assert.deepEqual(visit(false), [[], 0, false], 'the site itself still sends it wrong: quiet again');
  assert.deepEqual([visit(true), visit(true), visit(true), visit(true)].map((x) => x[1]), [1, 1, 0, 0], 'never without an end, even if new addresses do not help');
});

test('R6. unpairing a seat leaves the number of the root page alone', () => {
  const code = M.all.get('js/release.js').toString().replace(/^export /gm, '').replace(/^import VERSION.*$/m, '').replace('import.meta.url', '"https://m.agentj.app/js/release.js"');
  const after = (pathname) => { const document = { cookie: 'untouched' }; vm.runInNewContext(`(() => { ${code}; return forgetFresh; })()`, { URL, document, location: { protocol: 'https:', pathname } })(); return document.cookie; };
  for (const p of ['/abcdefgh/', '/abcdefgh/friends', '/a2b3c4d5/']) assert.equal(after(p), 'untouched', p);
  for (const p of ['/', '/friends', '/bots']) assert.match(after(p), /^__Host-aj_fresh=; Max-Age=0/, p);
});

// ---------------------------------------------------------------- the preview bundle
/** public/ as a publisher prepares it for a preview (README, "Seat preview channel"). */
function candidate(dir, extra = {}) {
  const files = new Map([...publicFiles(), ['.aj/preview/bootstrap.js', Buffer.from(worker.PREVIEW_BOOTSTRAP)], ...Object.entries(extra)]), old = JSON.parse(files.get('version.json')); files.delete('version.json'); files.delete('version.js');
  const paths = [...files.keys()].sort(), listed = Object.fromEntries(paths.map((p) => [p, sha(files.get(p))]));
  const json = JSON.stringify({ v: 1, version: old.version, algo: 'sha256', combined: sha(paths.map((p) => `${listed[p]}  ${p}\n`).join('')), files: listed, preview: { channel: 'preview' } }, null, 2) + '\n';
  files.set('version.json', Buffer.from(json)); files.set('version.js', Buffer.from('// generated by build.mjs — do not edit\nexport default ' + json.trimEnd() + ';\n')); put(dir, files); return files;
}
test('the preview bundle has at least 3 MiB left, holds everything a previewed page can ask for, and the Worker takes it', async (t) => {
  const dir = temp(t), all = candidate(join(dir, 'c')), warned = []; t.mock.method(console, 'warn', (x) => warned.push(x));
  const pin = freezePreview(join(dir, 'c'), join(dir, 'out')), raw = readFileSync(join(dir, 'out', pin.bundleSha256 + '.json')), bundle = JSON.parse(raw), has = (p) => Object.hasOwn(bundle.files, p);
  console.log(`# preview bundle ${pin.bytes} bytes, ${pin.room} left; left out: ${pin.omitted.join(' ')}`);
  assert.equal(pin.bytes, raw.length); assert.ok(24 * 1024 * 1024 - raw.length >= 3 * 1024 * 1024, `${24 * 1024 * 1024 - raw.length} left`); assert.equal(pin.room, 24 * 1024 * 1024 - raw.length); assert.deepEqual(warned, []);
  assert.equal(pin.largest.length, 10); assert.equal(pin.largest[0].path, 'vendor/mermaid/mermaid.min.js'); assert.equal(pin.candidateCombined, JSON.parse(all.get('version.json')).combined);
  const env = envOf((p) => (p === `.preview/${pin.bundleSha256}.json` ? raw : null)); assert.ok(await worker.previewBundle(new Request('https://m.agentj.app/'), env, pin), 'every check of the Worker passes, none was changed for this');
  for (const [p, b] of all) if (has(p) && !/^version\.js/.test(p)) assert.ok(Buffer.from(bundle.files[p], 'base64').equals(b), p); else if (!/^version\.js/.test(p)) assert.ok(pin.omitted.includes(p), p);
  // everything a page can ask for: what index.html names, every module now or later, and every other file but the ones named here
  const { previous, current } = JSON.parse(all.get('cache-generations.json'));
  assert.deepEqual(pin.omitted, ['app.css', 'brand/base.css', 'i18n.js', 'js/recovery574.js', ...previous.paths.filter((p) => !current.paths.includes(p))].sort());
  const { start, late } = moduleGraph('app.js', (p) => { assert.ok(has(p), `a module asks for ${p}`); return all.get(p).toString(); }); for (const p of [...start, ...[...late].flat(2)]) assert.ok(has(p), p);
  for (const [, url] of all.get('index.html').toString().matchAll(/<(?:script|link|img)\b[^>]*?\s(?:src|href)="([^":]+)"/g)) { const a = worker.versionedAsset('/' + url.split('?')[0], new URLSearchParams(url.split('?')[1])); assert.ok(has(a ? a.path.slice(1) : url.split('?')[0]), url); }
  for (const p of ['app.css', 'brand/base.css']) assert.equal(sha(gunzipSync(Buffer.from(bundle.files[p.replace('.css', `.${sha(all.get(p))}.css.gz`)], 'base64'))), sha(all.get(p)), 'the style is there, once');
  const code = [...bundle.manifest && Object.keys(bundle.files)].filter((p) => /\.(?:m?js|html|css)$/.test(p) && !/^vendor\/|^version\.js/.test(p));
  for (const p of code) for (const gone of ['i18n.js', 'recovery574']) assert.doesNotMatch(all.get(p).toString().replace(/^\s*(?:\/\/|\*|\/\*).*$/gm, ''), new RegExp(`['"\`/]${gone.replace('.', '\\.')}`), `${p} names ${gone}`);
});

test('the preview bundle: a page that still asks for a plain style keeps it; under 1 MiB left it warns; over the limit it stops', (t) => {
  const dir = temp(t), warned = []; t.mock.method(console, 'warn', (x) => warned.push(x)); let n = 0;
  const freeze = (extra) => { const at = join(dir, String(n++)); candidate(at, extra); return freezePreview(at, join(dir, 'out')); };
  assert.ok(!freeze({ 'index.html': Buffer.from(publicFiles().get('index.html').toString().replace(/app\.css\?rev=[0-9a-f]+/, 'app.css')) }).omitted.includes('app.css')); assert.deepEqual(warned, []);
  const room = freeze({}).room, fill = (left) => ({ 'assets/fill.bin': Buffer.alloc(Math.floor((room - left) * 3 / 4), 7) });
  freeze(fill(1200000)); assert.deepEqual(warned, []);
  const tight = freeze(fill(900000)); assert.ok(tight.room > 0 && tight.room < 1048576); assert.equal(warned.length, 1); assert.match(warned[0], new RegExp(`WARNING: only ${tight.room} bytes left.*Largest: vendor/mermaid`));
  assert.throws(() => freeze(fill(-5000)), /exceeds asset limit by \d+ bytes\. Largest: vendor\/mermaid/);
});
