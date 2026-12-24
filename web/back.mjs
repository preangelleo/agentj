// Go back to an older release in one step (README, "Going back"). Run it from the NEWEST source:
//   node back.mjs <commit or tag of the older release> [what else wrangler deploy should get, e.g. --dry-run]
// `wrangler deploy` in a plain checkout of older source stops: its releases.json is as old as it is and cannot name the release that
// is live now, which looks the same as a site somebody else changed. This takes the older source out of git into a temporary folder,
// gives it the releases.json of THIS checkout, and runs the older source's own `wrangler deploy` there. Nothing is waved through:
//   - the older release must be in the list itself (source from before the list existed is told apart by having none);
//   - its pack.mjs still refuses a live release that is not in the list, and still checks every file it carries over.
// Your checkout is not touched. AJ_WEB_PREVIOUS=none works as always (the newer release is dangerous: do not carry it).
import { execFileSync, spawnSync } from 'node:child_process';
import { copyFileSync, existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { recordedReleases, releaseSwitch } from './pack.mjs';
import { fromPublic } from './release-dirs.mjs';

const WEB = fileURLToPath(new URL('./', import.meta.url));

/** → {dir: the older web/ ready to deploy, commit, target: its release, lists: false = source from before releases.json}. */
export async function prepare(revision, web = WEB) {
  const git = (...args) => execFileSync('git', ['-C', web, ...args], { maxBuffer: 1 << 30, stdio: ['ignore', 'pipe', 'pipe'] });
  const commit = git('rev-parse', '--verify', '--end-of-options', `${revision}^{commit}`).toString().trim();
  const list = join(web, 'releases.json'), newest = recordedReleases(list), dir = mkdtempSync(join(tmpdir(), 'aj-web-back-'));
  try {
    execFileSync('tar', ['-x', '-C', dir], { input: git('archive', '--format=tar', commit) });   // run in web/, git archives that folder alone
    const target = await fromPublic(join(dir, 'public')), lists = existsSync(join(dir, 'releases.json'));
    if (lists) {
      if (!newest.some((r) => r.digest === target.digest)) throw Error(`release ${target.version} ${target.digest} of ${commit.slice(0, 12)} is not in releases.json: it was never recorded as published. Choose a recorded one:\n${newest.map((r) => `  ${r.version} ${r.digest}`).join('\n') || '  (the list is empty)'}`);
      releaseSwitch(readFileSync(join(dir, 'wrangler.toml'), 'utf8'));   // an older pack.mjs may not notice a value it cannot read
      copyFileSync(list, join(dir, 'releases.json'));
    }
    return { dir, commit, target, lists };
  } catch (e) { rmSync(dir, { recursive: true, force: true }); throw e; }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const [revision, ...more] = process.argv.slice(2);
  if (!revision || revision.startsWith('-')) { console.error('usage: node back.mjs <commit or tag of the older release> [arguments for wrangler deploy]'); process.exit(2); }
  let status = 1, ready;
  try {
    ready = await prepare(revision);
    console.log(`going back to ${ready.target.version} ${ready.target.digest} (${ready.commit.slice(0, 12)})`);
    if (!ready.lists) console.warn('WARNING: this source is from before release folders. Pages that are open now need a refresh, and the next deploy needs AJ_WEB_PREVIOUS=none.');
    const r = spawnSync('wrangler', ['deploy', ...more], { cwd: ready.dir, stdio: 'inherit' });
    if (r.error) throw Error(`wrangler did not start: ${r.error.message}`);
    status = r.status ?? 1;
    if (status) console.error('NOT DEPLOYED. If the build stopped at "not in releases.json": the list of this checkout does not name the live release either. Get the newest source and run this again. If the newest list does not name it, treat the site as changed by somebody else: AJ_WEB_PREVIOUS=none node back.mjs …');
  } catch (e) { console.error(`NOT DEPLOYED. ${e.message}`); } finally { if (ready) rmSync(ready.dir, { recursive: true, force: true }); }
  process.exit(status);
}
