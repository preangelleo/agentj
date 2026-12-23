// vr-0333-integ2-1223: what a rebuild leaves on disk. Kept: this build's styles and language modules, and those of the release before it
// (pages opened before the update still ask for them). Removed: everything of a build that never shipped, and any stray hash.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { cpSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

test('a rebuild removes old-hash language modules and styles, except those of the last release', () => {
  const src = fileURLToPath(new URL('../../', import.meta.url)), dir = mkdtempSync(join(tmpdir(), 'aj-cache-clean-'));
  try {
    for (const p of ['web/build.mjs', 'web/build-cache.mjs', 'web/i18n', 'web/styles', 'web/brand', 'web/public', 'brand', 'protocol', 'host/agentj/__init__.py']) cpSync(join(src, p), join(dir, p), { recursive: true });
    const pub = join(dir, 'web/public'), words = join(dir, 'web/i18n/web.en.json'), init = join(dir, 'host/agentj/__init__.py');
    const cached = () => ['js', 'brand', '.'].flatMap((d) => readdirSync(join(pub, d)).filter((n) => /\.[0-9a-f]{64}\./.test(n)).map((n) => (d === '.' ? n : `${d}/${n}`))).sort();
    const index = () => JSON.parse(readFileSync(join(pub, 'cache-generations.json'), 'utf8'));
    const build = (text) => {
      if (text) { const d = JSON.parse(readFileSync(words, 'utf8')); d['cache.clean'] = text; writeFileSync(words, JSON.stringify(d)); }
      execFileSync(process.execPath, [join(dir, 'web/build.mjs')], { stdio: 'pipe', maxBuffer: 64 << 20 });
      const g = index();
      assert.deepEqual(cached(), [...new Set([...g.current.paths, ...g.previous.paths])].sort(), 'only the two generations of the index are on disk');
      return g;
    };
    const stray = `js/locale-en.${'0'.repeat(64)}.js`;
    writeFileSync(join(pub, stray), 'export default {};\n');
    const a = build('one'), b = build('two');
    const en = (g) => g.paths.find((p) => p.startsWith('js/locale-en.'));
    assert.ok(!cached().includes(stray), 'a stray hash');
    assert.notEqual(en(a.current), en(b.current));
    assert.ok(!cached().includes(en(a.current)), 'the same version built again: the first try is gone');
    assert.deepEqual(b.previous, a.previous, 'the last release stays');
    writeFileSync(init, readFileSync(init, 'utf8').replace(/^__version__ = "[^"]+"$/m, '__version__ = "99.0.0"'));
    const c = build('three');
    assert.deepEqual(c.previous, b.current, 'a new version keeps the one before it');
    assert.ok(!cached().includes(en(a.previous)) || en(a.previous) === en(b.current), 'and drops the one before that');
  } finally { rmSync(dir, { recursive: true, force: true }); }
});
