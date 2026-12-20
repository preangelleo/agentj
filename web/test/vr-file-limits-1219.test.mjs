import test from 'node:test';
import assert from 'node:assert/strict';
import {checkOffer} from '../public/js/private-transfer.js';
import {sanitize, autoLoad, placeSlots, previewKind} from '../public/js/mediawire.js';

globalThis.window ??= {};
const {skipText} = await import('../public/js/media.js');
const {downloadError} = await import('../public/js/private-files.js');
const mib = 1_048_576;
const offer = {transport: 'https1', id: 'a'.repeat(32), seat: 'c'.repeat(22), bytes: 99_000_000,
  expires: Math.floor(Date.now()/1000) + 3600, chunk_size: 65536, sha256: 'f'.repeat(64)};

test('Private downloads use decimal MB and reject over-budget offers before claim', () => {
  for (const bytes of [65 * mib, 99_000_000, 100_000_000]) checkOffer({...offer, bytes});
  for (const bytes of [100_000_001, 101_000_000]) {
    assert.throws(() => checkOffer({...offer, bytes}), e => e.code === 'budget' && /100 MB/.test(downloadError(e)));
  }
});

test('A 2.2 MB HTML reply can be previewed on demand, preserving the existing auto-load budget', () => {
  const item = {mid: 'h'.repeat(22), name: '角色试听.html', kind: 'html', mime: 'text/html', sha256: offer.sha256};
  for (const bytes of [2_200_000, 4 * mib]) {
    const [html] = sanitize({media: [{...item, bytes}]}).media;
    assert.equal(previewKind(html), 'html');
    assert.equal(autoLoad(html), false);
  }
  assert.deepEqual(sanitize({media: [{...item, bytes: 4 * mib + 1}]}).media, []);
});

test('A ZIP or refusal stays at its own directory reference even with a same-name sibling', () => {
  const ref = 'out/project/', name = 'project.zip';
  const zip = {mid: 'p'.repeat(22), name, mime: 'application/zip', kind: 'file', sha256: offer.sha256, bytes: 1024, ref};
  const {media, skip} = sanitize({media: [zip], media_skip: [
    {name, ref: 'other/project/', why: 'too_big', bytes: offer.bytes, download: offer},
    {name, ref: 'outside/project/', why: 'outside'}]});
  assert.deepEqual(placeSlots(['./out/project/', 'other/project/', 'outside/project/', 'other/project/'], media, skip),
    {at: [{mid: zip.mid}, {skip: 0}, {skip: 1}, {skip: 0}], rest: [], restSkips: []});
  assert.equal(skip[0].download.id, offer.id);
});

test('The page budget is distinct from the private and inline per-file limits', () => {
  const skipped = extra => sanitize({media_skip: [{name: '项目.zip', why: 'too_big', ...extra}]}).skip[0];
  for (const amount of [17.4, 47.06]) {
    const s = skipped({scope: 'page', used_bytes: 94 * mib, max_bytes: 100 * mib, bytes: Math.round(amount * mib)});
    assert.match(skipText(s), /本页.*94 MiB.*100 MiB/);
    assert.ok(skipText(s).includes(amount + ' MiB'));
    assert.doesNotMatch(skipText(s), /单个/);
  }
  assert.match(skipText(skipped({scope: 'file', max_bytes: 100_000_000, bytes: 101_000_000})), /101 MB.*单个.*100 MB/);
  assert.match(skipText(skipped({scope: 'file', max_bytes: 25 * mib, bytes: 30 * mib})), /30 MiB.*单个.*25 MiB/);
  assert.equal(skipped({scope: 'page', used_bytes: 'x', max_bytes: 100 * mib}).scope, undefined);
});
