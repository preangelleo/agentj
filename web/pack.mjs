// Pack the public files for sending (ADR-A208): br + gzip twins in public/.packed/, which worker.ts picks from by accept-encoding.
// wrangler.toml [build] runs this before every deploy and `wrangler dev`, so the twins are always made from what is published.
//   .packed/<sha256 of the original>.br|.gz   the file's own bytes, encoded
//   .packed/index.json                        {v, files: {path: sha256}, packed: {sha256: {br: [sha256, size], gzip: [sha256, size]}}}
//                                             + the release directories, see release-dirs.mjs (ADR-A209)
// Generated, never committed, never in version.json: a twin decompresses to exactly the bytes version.json pins, so the manifest
// does not depend on a compressor's version. build.mjs clears .packed/ (cachePath): changed files are never sent from an old twin.
// Without it the Worker sends the originals.
//   node web/pack.mjs
//   node web/pack.mjs --record [public directory]   add a release to releases.json (see README, Deploy)
import { createHash } from 'node:crypto';
import { mkdirSync, readdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, extname, join, relative, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { brotliCompress, constants, gunzipSync, gzip, gzipSync } from 'node:zlib';
import { fromPublic, fromSite, rootPage } from './release-dirs.mjs';

const PUBLIC_DIR = fileURLToPath(new URL('./public/', import.meta.url));
export const packedDir = '.packed';
const TYPES = new Set(['.html', '.css', '.js', '.mjs', '.json', '.webmanifest', '.svg', '.txt', '.md']);   // fonts, images, sound: already compressed
const sha = (bytes) => createHash('sha256').update(bytes).digest('hex');
const br = promisify(brotliCompress), gz = promisify(gzip);
const CODINGS = {
  br: ['.br', (bytes, quality) => br(bytes, { params: { [constants.BROTLI_PARAM_QUALITY]: quality, [constants.BROTLI_PARAM_MODE]: constants.BROTLI_MODE_TEXT, [constants.BROTLI_PARAM_SIZE_HINT]: bytes.length } })],
  gzip: ['.gz', (bytes) => gz(bytes, { level: 9 })],
};

/** files: path → original bytes. Returns path → bytes of everything below .packed/.
 *  releases = {current, previous | null} (release-dirs.mjs): also the /r/<release>/ directories and the root page (ADR-A209). */
export async function packFiles(files, { quality = 11, releases = null } = {}) {
  const originals = new Map(), index = { v: 1, files: {}, packed: {} }, out = new Map();
  for (const path of [...files.keys()].sort()) {
    const style = path.endsWith('.css.gz');   // the versioned styles: ?rev= names the digest of the style inside
    if (!style && !TYPES.has(extname(path))) continue;
    const bytes = style ? gunzipSync(files.get(path)) : files.get(path);
    if (bytes.length < 1024) continue;
    index.files[path] = sha(bytes); originals.set(index.files[path], bytes);
  }
  if (releases) {
    const { current, previous } = releases, listed = ({ files }) => Object.fromEntries([...files].map(([p, bytes]) => [p, sha(bytes)]));
    const page = Buffer.from(rootPage(files.get('index.html').toString(), current.digest, (p) => (p === 'version.js' ? sha(current.files.get(p)) : current.manifest.files[p]), (p) => {
      if (!current.files.has(p)) throw Error(`a module of the page asks for ${p}, which is not in the release`);
      return current.files.get(p).toString();
    }));
    const store = (digest, bytes) => { index.raw[digest] = `${packedDir}/${digest}.raw`; out.set(index.raw[digest], gzipSync(bytes, { level: 9 })); };
    Object.assign(index, { current: current.digest, page: sha(page), releases: { [current.digest]: listed(current) }, raw: {} });
    store(index.page, page); originals.set(index.page, page);
    if (previous) {
      const old = index.releases[previous.digest] = listed(previous), here = new Map(Object.entries(index.releases[current.digest]).map(([p, digest]) => [digest, p]));
      for (const [p, bytes] of previous.files) {
        if (index.raw[old[p]]) continue;
        if (here.has(old[p])) { index.raw[old[p]] = here.get(old[p]); continue; }   // still published by this release, maybe under another name
        store(old[p], bytes);
        if (TYPES.has(extname(p)) && bytes.length >= 1024) originals.set(old[p], bytes);
      }
    }
  }
  const jobs = [...originals].flatMap(([digest, bytes]) => Object.entries(CODINGS).map(async ([coding, [ext, pack]]) => [digest, coding, ext, bytes.length, await pack(bytes, quality)]));
  for (const [digest, coding, ext, size, data] of await Promise.all(jobs)) {
    if (data.length > size * 0.9) continue;   // not worth it
    (index.packed[digest] ||= {})[coding] = [sha(data), data.length];
    out.set(`${packedDir}/${digest}${ext}`, data);
  }
  for (const [path, digest] of Object.entries(index.files)) if (!index.packed[digest]) delete index.files[path];
  out.set(`${packedDir}/index.json`, Buffer.from(JSON.stringify(index, null, 1) + '\n'));
  return out;
}
/** Everything the asset server will publish from dir, except the generated .packed/ and the private .preview/ bundles. */
export function publicFiles(dir = PUBLIC_DIR) {
  return new Map(readdirSync(dir, { recursive: true, withFileTypes: true }).filter((e) => e.isFile())
    .map((e) => relative(dir, join(e.parentPath, e.name)).split(sep).join('/')).filter((p) => !/^\.(?:packed|preview)\//.test(p)).map((p) => [p, readFileSync(join(dir, p))]));
}
/** releases.json = the digests we ourselves have put (or are about to put) on the site, oldest first; committed. The site is asked for
 *  the previous release, so something outside the site has to say which digests are ours. */
const RELEASES = fileURLToPath(new URL('./releases.json', import.meta.url));
export function recordedReleases(file = RELEASES) {
  const { v, releases } = JSON.parse(readFileSync(file, 'utf8'));
  if (v !== 1 || !Array.isArray(releases) || !releases.every((r) => /^[0-9a-f]{64}$/.test(r?.digest) && typeof r.version === 'string')) throw Error('releases.json is not a list of releases');
  return releases;
}
/** Adds the release in `dir` to the list. → {added, sameVersion: earlier digests with the same version text}. */
export async function recordRelease(dir = PUBLIC_DIR, file = RELEASES) {
  const { digest, version } = await fromPublic(dir), releases = recordedReleases(file), added = !releases.some((r) => r.digest === digest);
  if (added) writeFileSync(file, `{"v": 1, "releases": [\n${[...releases, { digest, version }].map((r) => '  ' + JSON.stringify({ digest: r.digest, version: r.version })).join(',\n')}\n]}\n`);
  return { digest, version, added, sameVersion: releases.filter((r) => r.version === version && r.digest !== digest).map((r) => r.digest) };
}
const TOML = () => readFileSync(new URL('./wrangler.toml', import.meta.url), 'utf8');
/** One text of [vars] in wrangler.toml, as wrangler itself reads it (quotes, a remark behind it). Missing, twice, in another table or
 *  written in a way this does not know: an error. A guess here would publish something else than the Worker then does. */
export function setting(name, toml = TOML()) {
  const found = [], key = new RegExp(`^[^#=]*\\b${name}\\b[^=]*=`);
  let table = '';
  for (const line of toml.split(/\r?\n/)) {
    if (/^\s*\[/.test(line)) table = /^\s*\[\s*([\w.-]+)\s*\]\s*(?:#.*)?$/.exec(line)?.[1] ?? line; else if (key.test(line)) found.push([table, line.trim()]);
  }
  if (found.length !== 1 || found[0][0] !== 'vars') throw Error(`wrangler.toml must set ${name} exactly once, in [vars]: found ${found.length ? found.map(([t, l]) => `[${t}] ${l}`).join(' and ') : 'none'}`);
  const m = new RegExp(`^${name}\\s*=\\s*(?:"([^"\\\\]*)"|'([^']*)')\\s*(?:#.*)?$`).exec(found[0][1]);
  if (!m) throw Error(`wrangler.toml: cannot read ${found[0][1]}`);
  return m[1] ?? m[2];
}
const known = (value) => { if (!['on', 'current', 'off'].includes(value)) throw Error(`RELEASE_CACHE is ${JSON.stringify(value)}. Write exactly "on", "current" or "off" (lower case, no spaces)`); return value; };
/** RELEASE_CACHE of wrangler.toml, or an error: the Worker would take any other value for "off". */
export const releaseSwitch = (toml) => known(setting('RELEASE_CACHE', toml));
/** The previous release: AJ_WEB_PREVIOUS = `none`, or its public/ directory; unset = what the site (wrangler.toml WEB_HOST) serves
 *  now, since those are the pages still open. Only a digest in releases.json is taken. `wrangler dev` needs none, and neither does a
 *  deploy that takes the previous release down (RELEASE_CACHE is not "on"): the site is then not asked at all. A failure stops the
 *  deploy: without the files, a page opened before it could not load what it has not loaded yet, so that is a person's decision. */
export async function previousRelease(current, { env = process.env, get, recorded } = {}) {
  const from = env.AJ_WEB_PREVIOUS || (env.WRANGLER_COMMAND === 'dev' ? 'none' : '');
  if (from === 'none' || known(env.RELEASE_CACHE ?? releaseSwitch()) !== 'on') return null;
  const ours = (digest) => {
    if (!(recorded || recordedReleases()).some((r) => r.digest === digest)) throw Error(`release ${digest} is not in releases.json. Going back to older source? Its list cannot name the release that is live: run node back.mjs <commit> from the newest source instead. If the release is ours, build it from its own source and record it: node pack.mjs --record <its public/ directory>. If nobody can say where it comes from, the site may have been changed: do not carry it`);
  };
  try {
    if (from) { const old = await fromPublic(from); if (old.digest === current) return null; ours(old.digest); return old; }
    return await fromSite(`https://${setting('WEB_HOST')}`, current, get, ours);
  } catch (e) {
    throw Error(`the previous release is not available (${e.message}). Set AJ_WEB_PREVIOUS to the public/ directory of a recorded release, or to none to deploy without it: pages that are open now then need a refresh.`, { cause: e });
  }
}
/** Writes a complete new .packed/ beside the old one, then swaps. */
export async function pack(dir = PUBLIC_DIR, options) {
  const packed = await packFiles(publicFiles(dir), options), next = join(dir, packedDir + '.next');
  rmSync(next, { recursive: true, force: true });
  for (const [path, bytes] of packed) { const f = join(next, path.slice(packedDir.length + 1)); mkdirSync(dirname(f), { recursive: true }); writeFileSync(f, bytes); }
  rmSync(join(dir, packedDir), { recursive: true, force: true }); renameSync(next, join(dir, packedDir));
  return packed;
}
const SAME = (version, digests) => `WARNING: version ${version} was already published with other files (${digests.map((d) => d.slice(0, 12)).join(', ')}). Pages that are open follow the version text only: raise the version, or they stay on the old files until they are opened again.`;
if (process.argv[1] === fileURLToPath(import.meta.url) && process.argv[2] === '--record') {
  const r = await recordRelease(process.argv[3]);
  console.log(`${r.added ? 'recorded' : 'already recorded'}: ${r.version} ${r.digest}${r.added ? '. Commit releases.json' : ''}`);
  if (r.sameVersion.length) console.warn(SAME(r.version, r.sameVersion));
} else if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const cache = releaseSwitch();   // first: a value nobody knows stops `wrangler deploy` and `wrangler dev` before anything is made
  if ((process.env.RELEASE_CACHE ?? cache) !== cache) throw Error(`RELEASE_CACHE is ${JSON.stringify(process.env.RELEASE_CACHE)} in this shell and "${cache}" in wrangler.toml. The Worker gets the one in wrangler.toml: change it there`);
  console.log(`RELEASE_CACHE "${cache}"`);
  const current = await fromPublic(PUBLIC_DIR), previous = await previousRelease(current.digest);
  const packed = await pack(PUBLIC_DIR, { releases: { current, previous } });
  console.log(`packed ${packed.size - 1} files, ${[...packed.values()].reduce((n, b) => n + b.length, 0)} bytes`);
  console.log(`release ${current.version} ${current.digest}\nprevious ${previous ? `${previous.version} ${previous.digest}` : 'none'}`);
  const ours = recordedReleases(), twice = ours.filter((r) => r.version === current.version && r.digest !== current.digest).map((r) => r.digest);
  if (process.env.WRANGLER_COMMAND !== 'dev' && !ours.some((r) => r.digest === current.digest)) console.warn('WARNING: this release is not in releases.json, and the next deploy will stop at it. Record it: node pack.mjs --record');
  if (twice.length) console.warn(SAME(current.version, twice));
}
