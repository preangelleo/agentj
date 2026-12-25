// vr-cloud-web-cache-review-1224, second round (after the repair c238adfd4e). Plain tests = held; `todo` tests = findings, stating what
// should hold (.jarvis/SECURITY-vr-cloud-web-cache-1224.md, 「复审」). Nothing here talks to a real site.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import * as worker from '../worker.ts';
import { previousRelease } from '../pack.mjs';
import { deployed, envOf, release } from './vr-cloud-web-cache-1224-lib.mjs';

const ORIGIN = 'https://m.agentj.app', WEB = fileURLToPath(new URL('..', import.meta.url));
const N = await release('0.1.0'), M = await release('0.1.1', { 'js/busy.js': (s) => s + '\n// M\n' }), Q = await release('0.1.2', { 'js/busy.js': (s) => s + '\n// Q\n' });
const site = (read, vars = {}) => { const e = envOf(read, vars); return (url) => worker.handle(new Request(url), e); };
const row = (r) => ({ digest: r.digest, version: r.version }), deploy = (r, recorded, get, env = {}) => previousRelease(r.digest, { env: { WRANGLER_COMMAND: 'deploy', RELEASE_CACHE: 'on', ...env }, recorded: recorded.map(row), get });
const ask = (path, headers = {}, vars = {}, read = site0.read) => worker.handle(new Request(ORIGIN + path, { headers }), envOf(read, vars));
const site0 = await deployed(M, N);

test('releases, one after the other: first use, a record, the next, off and on again', async () => {
  const older = (path) => async (url) => (new URL(url).pathname === '/version.json' ? new Response(N.all.get('version.json')) : new Response('', { status: 404 }));   // the Worker of today's main: no header
  await assert.rejects(deploy(N, [], older()), /first use/); assert.equal(await deploy(N, [], older(), { AJ_WEB_PREVIOUS: 'none' }), null);
  const first = await deployed(N); await assert.rejects(deploy(M, [], site(first.read)), /not in releases\.json/, 'the record was forgotten');
  assert.equal((await deploy(M, [N, M], site(first.read))).digest, N.digest);
  const second = await deployed(M, N); assert.equal((await deploy(Q, [N, M, Q], site(second.read))).digest, M.digest); assert.equal((await deploy(M, [N, M], site(second.read))).digest, N.digest);
  assert.equal(await deploy(Q, [N, M, Q], site(second.read, { RELEASE_CACHE: 'off' })), null); assert.equal(await deploy(Q, [N, M, Q], async () => { throw Error('must not be asked'); }, { RELEASE_CACHE: 'current' }), null);
  let asked = 0; await assert.rejects(deploy(Q, [Q], (u) => { asked++; return site(second.read)(u); }), /not in releases\.json/); assert.equal(asked, 1, 'nothing of an unknown release is downloaded');
});

test('R1. going back as the runbook says (check out the older source, deploy) works', { todo: 'R1: the older source has the older releases.json, which cannot know the release that is live' }, async () => {
  const out = await deploy(N, [N], site(site0.read)).then((x) => `went on, previous = ${x?.version}`, (e) => e.message);
  console.log(`# ${out.slice(0, 260)}`); assert.match(out, /^went on, previous = 0\.1\.1/);
});

test('the command itself: --record, a second time, and what a first deploy prints', () => {
  const dir = mkdtempSync(join(tmpdir(), 'aj-web-'));
  try {
    for (const f of ['pack.mjs', 'release-dirs.mjs', 'releases.json', 'wrangler.toml', 'public']) cpSync(join(WEB, f), join(dir, f), { recursive: true, filter: (p) => !/\.packed/.test(p) });
    const run = (args, env = {}) => { try { return execFileSync('node', ['pack.mjs', ...args], { cwd: dir, encoding: 'utf8', stdio: 'pipe', env: { PATH: process.env.PATH, ...env } }); } catch (e) { return `STOPPED ${e.stderr}`; } };
    const toml = join(dir, 'wrangler.toml'), text = readFileSync(toml, 'utf8').replace(/^WEB_HOST = .*$/m, 'WEB_HOST = "nowhere.invalid"'); writeFileSync(toml, text);   // never the real site
    const known = () => JSON.parse(readFileSync(join(dir, 'releases.json'), 'utf8')).releases, before = known();   // the shipped ones are in it since 0.33.4
    assert.match(run(['--record']), /^recorded: /); assert.match(run(['--record']), /^already recorded: /); assert.equal(known().length, before.length + 1); assert.deepEqual(known().filter((r) => before.some((b) => b.digest === r.digest)), before);
    assert.match(run([], { WRANGLER_COMMAND: 'deploy', AJ_WEB_PREVIOUS: 'none' }), /previous none/);
    assert.match(run([], { WRANGLER_COMMAND: 'deploy' }), /STOPPED[\s\S]*not available/);
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

test('R4. a remark behind RELEASE_CACHE = "on" in wrangler.toml must not quietly leave the previous release out', { todo: 'R4: the setting is read with a pattern that wants the line to end there' }, () => {
  const dir = mkdtempSync(join(tmpdir(), 'aj-web-'));
  try {
    for (const f of ['pack.mjs', 'release-dirs.mjs', 'releases.json', 'wrangler.toml', 'public']) cpSync(join(WEB, f), join(dir, f), { recursive: true, filter: (p) => !/\.packed/.test(p) });
    const toml = join(dir, 'wrangler.toml'); writeFileSync(toml, readFileSync(toml, 'utf8').replace(/^WEB_HOST = .*$/m, 'WEB_HOST = "nowhere.invalid"').replace('RELEASE_CACHE = "on"', 'RELEASE_CACHE = "on"   # back on'));
    let out; try { out = execFileSync('node', ['pack.mjs'], { cwd: dir, encoding: 'utf8', stdio: 'pipe', env: { PATH: process.env.PATH, WRANGLER_COMMAND: 'deploy' } }); } catch (e) { out = `STOPPED ${e.stderr}`; }
    console.log(`# ${out.split('\n').find((l) => /previous/.test(l))}`); assert.match(out, /^STOPPED/, 'it is on: the site has to be asked');
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

test('the two cookies count for the root page only: seats, previews, files and version.json answer the same with and without them', async () => {
  const cookie = `__Host-aj_fresh=${M.digest.slice(0, 8)}0a1b2c3d; __Host-aj_plain=1`, S = '/abcdefgh', pin = 'a'.repeat(64);
  const vars = { PREVIEW_CONFIG: JSON.stringify({ v: 1, seats: { abcdefgh: { bundleSha256: pin, manifestSha256: pin, combined: pin, hostPublicKey: 'A'.repeat(43) } } }) };
  for (const v of [{}, vars]) for (const p of [S + '/', S, S + '/friends', S + '/app.js', S + '/js/release-start.js', S + '/js/release.js', S + '/manifest.webmanifest?n=A', S + '/.aj/preview/bootstrap.js', S + '/.aj/preview/auth', S + `/r/${M.digest}/app.js`, `/r/${M.digest}/app.js`, '/version.json', '/app.js', '/sw.js']) {
    const [a, b] = await Promise.all([ask(p, { cookie }, v), ask(p, {}, v)]); assert.equal(a.status, b.status, p); assert.deepEqual([...a.headers], [...b.headers], p); assert.deepEqual(Buffer.from(await a.arrayBuffer()), Buffer.from(await b.arrayBuffer()), p);
  }
  for (const p of ['/', '/friends', '/bots']) { const x = await (await ask(p, { cookie: '__Host-aj_plain=1' })).text(); assert.doesNotMatch(x, /\/r\//); }
  for (const bad of ['aj_plain=1', '__Host-aj_plain=0', '__Host-aj_plain=11', 'x__Host-aj_plain=1', '__Secure-aj_plain=1']) assert.match(await (await ask('/', { cookie: bad })).text(), /\/r\//, `${bad} must not send a phone to the plain page`);
});
