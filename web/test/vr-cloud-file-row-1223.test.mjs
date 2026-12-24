// vr-cloud-file-row-1223: which numbered pieces are one file. A wrong join is a broken file, so anything unsure stays apart.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as wire from '../public/js/mediawire.js';

const M = 100_000_000, MIB25 = 25 * 1048576;
const offer = (i, bytes, extra) => ({ transport: 'https1', id: String(i).padStart(32, '0'), seat: 'c'.repeat(22), bytes, expires: 1, chunk_size: 65536, sha256: 'f'.repeat(64), ...extra });
const pieces = (stem, ...sizes) => sizes.map((bytes, i) => ({ name: `${stem}.${String(i + 1).padStart(3, '0')}`, why: 'too_big', bytes, download: offer(i, bytes) }));
const whole = (name, bytes, ref = 'out/' + name) => ({ name, ref, why: 'too_big', scope: 'file', max_bytes: M, bytes });
const join = (skips, items = []) => wire.joinParts(items, skips);
const names = (r) => r.skips.map((s) => s.name + (s.parts ? '=' + s.parts.length : ''));

test('the refused file and its pieces are one entry, at the place of the file', () => {
  const r = join([whole('film.mp4', 507_000_000), { name: 'x', why: 'gone', bytes: 0 }, ...pieces('film.mp4', M, M, M, M, M, 7_000_000)]);
  assert.deepEqual(names(r), ['film.mp4=6', 'x']);
  assert.equal(r.skips[0].bytes, 507_000_000);
  assert.equal(r.skips[0].ref, 'out/film.mp4');
  assert.equal(r.skips[0].download, undefined);
});
test('an older page without the refused file still joins when the last piece is shorter', () => {
  assert.deepEqual(names(join(pieces('film.mp4', M, 1))), ['film.mp4=2']);
});
test('an exact multiple joins only when the refused file confirms the total', () => {
  assert.deepEqual(names(join(pieces('film.mp4', M, M))), ['film.mp4.001', 'film.mp4.002']);
  assert.deepEqual(names(join([whole('film.mp4', 2 * M), ...pieces('film.mp4', M, M)])), ['film.mp4=2']);
});
test('unsure pieces stay as they came', () => {
  const p = pieces('film.mp4', M, M, 5), apart = (skips, why) => assert.ok(join(skips).skips.every((s) => !s.parts), why);
  apart([p[0], p[2]], 'a piece in the middle is missing');
  apart(p.slice(1), 'the first piece is missing');
  apart([p[1], p[0], p[2]], 'out of order');
  apart(pieces('film.mp4', M), 'one piece only');
  apart(pieces('film.mp4', 90_000_000, 90_000_000, 5), 'not the size the host cuts');
  apart([...p, ...pieces('film.mp4', M, 5)], 'two files of one name');
  apart([whole('film.mp4', 507_000_000), ...p], 'the total is not the refused file');
  apart([whole('film.mp4', 2 * M + 5, 'a/film.mp4'), whole('film.mp4', 2 * M + 5, 'b/film.mp4'), ...p], 'two refused files fit');
  apart([p[0], { ...p[1], download: offer(1, M, { seat: 'd'.repeat(22) }) }, p[2]], 'another seat');
  apart([p[0], { ...p[1], download: undefined }, p[2]], 'a piece without a download');
  apart([{ name: 'notes.001', why: 'gone', bytes: 0 }, { name: 'notes.002', why: 'gone', bytes: 0 }], 'refusals');
});
test('the host\'s folder prefix and its shortened long names are recognised', () => {
  assert.deepEqual(names(join([whole('film.mp4', M + 5, 'a/film.mp4'), whole('film.mp4', M + 5, 'b/film.mp4'), ...pieces('a-film.mp4', M, 5), ...pieces('b-film.mp4', M, 5)])), ['a-film.mp4=2', 'b-film.mp4=2']);
  const long = 'n'.repeat(124) + '.mp4';
  assert.deepEqual(names(join([whole(long, M + 5), ...pieces(long.slice(0, 124), M, 5)])), [long + '=2']);
});
test('pieces stored with the page join too', () => {
  const items = [MIB25, 100].map((bytes, i) => ({ mid: String(i).repeat(22), name: `film.mp4.00${i + 1}`, mime: 'application/octet-stream', kind: 'file', bytes, ref: 'out/film.mp4' }));
  const other = { mid: 'z'.repeat(22), name: 'a.md', mime: 'text/markdown', kind: 'file', bytes: 5, ref: 'a.md' };
  const r = join([], [other, ...items]);
  assert.deepEqual(r.items, [other]);
  assert.deepEqual([names(r), r.skips[0].ref, r.skips[0].bytes], [['film.mp4=2'], 'out/film.mp4', MIB25 + 100]);
  assert.equal(join([], [items[0], { ...items[1], ref: 'out/other' }]).items.length, 2);
});
test('only a separator is a separator', () => {
  for (const s of [' · ', '、', ' | ', '，', ', ', ' / ', '\n', '']) assert.equal(wire.onlySeparator(s), true, JSON.stringify(s));
  for (const s of [' 和 ', '（', '）', '「', ' and ', '1', ' ✓ ']) assert.equal(wire.onlySeparator(s), false, JSON.stringify(s));
});
