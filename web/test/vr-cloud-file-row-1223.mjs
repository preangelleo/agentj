// vr-cloud-file-row-1223: the files of one reply on the real paired page (fake host, real Noise + HTTPS ciphertext).
// One file = one row with one download; a separator between files is no line of its own; the claim terms show once; numbered
// pieces are one row and come back as the original file. Usage, from agentjarvis/web after build.mjs:
//   node test/vr-cloud-file-row-1223.mjs            AJ_ONLY=reply,words,states,join,memory  AJ_OUT=<folder>
//   AJ_PUBLIC=<another build's public/> AJ_BEFORE=1  = the same pictures of an older build, no assertions
import { ownershipAuditSource } from '../tools/ownership-audit.mjs';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, readFileSync, createReadStream, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createHash, randomBytes, webcrypto } from 'node:crypto';
import { deflateSync, crc32 } from 'node:zlib';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { fileAAD, fileNonce } from '../public/js/private-transfer.js';
import { guardPlaywright } from './owner-shot-guard.mjs';

const require = createRequire(import.meta.url);
const pw = guardPlaywright(require(process.env.AJ_PLAYWRIGHT_MODULE || 'playwright'));
const BEFORE = process.env.AJ_BEFORE === '1', OUT = process.env.AJ_OUT || join(tmpdir(), 'aj-file-row');
const ONLY = new Set((process.env.AJ_ONLY || 'reply,words,states,notice,terms,labels,stored,join,memory').split(','));
mkdirSync(OUT, { recursive: true });
const sha = (b) => createHash('sha256').update(b).digest('hex');
const PIECE = 100_000_000, results = [];
const pass = (name, detail = '') => { results.push({ name, detail }); console.log('PASS', name, detail); };

const tmp = mkdtempSync(join(tmpdir(), 'aj-row-')), key = join(tmp, 'k'), crt = join(tmp, 'c');
assert.equal(spawnSync('openssl', ['req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', key, '-out', crt, '-subj', '/CN=localhost', '-days', '1',
  '-addext', 'subjectAltName=DNS:localhost,IP:127.0.0.1'], { stdio: 'ignore' }).status, 0);
const tls = { key: readFileSync(key), cert: readFileSync(crt) };

function cover(w = 720, h = 405) {
  const raw = Buffer.alloc((w * 3 + 1) * h);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) raw.set([112 + (x * 40 / w) | 0, 128 + (y * 30 / h) | 0, 134], y * (w * 3 + 1) + 1 + x * 3);
  const chunk = (t, d) => { const n = Buffer.alloc(4), c = Buffer.alloc(4), td = Buffer.concat([Buffer.from(t), d]); n.writeUInt32BE(d.length); c.writeUInt32BE(crc32(td)); return Buffer.concat([n, td, c]); };
  const head = Buffer.alloc(13); head.writeUInt32BE(w, 0); head.writeUInt32BE(h, 4); head[8] = 8; head[9] = 2;
  return Buffer.concat([Buffer.from('\x89PNG\r\n\x1a\n', 'latin1'), chunk('IHDR', head), chunk('IDAT', deflateSync(raw)), chunk('IEND', Buffer.alloc(0))]);
}
/** Bytes that differ everywhere, so pieces in the wrong order cannot pass. */
function movie(size) {
  const block = randomBytes(1_000_003), out = Buffer.allocUnsafe(size);
  for (let o = 0; o < size; o += block.length) block.copy(out, o);
  for (let o = 0, n = 0; o + 4 <= size; o += 65536) out.writeUInt32BE(n++, o);
  return out;
}

const files = new Map(), claims = [];
let fake, web, origin = '', browser;
async function http(req, res) {
  const cors = { 'Access-Control-Allow-Origin': origin, 'Cache-Control': 'no-store' };
  if (req.method === 'OPTIONS') return res.writeHead(204, { ...cors, 'Access-Control-Allow-Methods': 'GET', 'Access-Control-Allow-Headers': 'X-AJ-File-Key,X-AJ-File-Signature,X-AJ-File-Time,X-AJ-File-Nonce,X-AJ-File-Transfer' }).end();
  const m = /^\/v1\/file\/[^/]+\/([a-f0-9]{32})\/chunk\/(\d+)$/.exec(req.url), f = m && files.get(m[1]);
  if (!f?.claim) return res.writeHead(403, cors).end();
  if (f.fail) return res.writeHead(503, cors).end();
  while (f.slow) await new Promise((r) => setTimeout(r, 50));
  const i = Number(m[2]), aes = await (f.aes ||= webcrypto.subtle.importKey('raw', f.key, 'AES-GCM', false, ['encrypt']));
  const body = Buffer.from(await webcrypto.subtle.encrypt({ name: 'AES-GCM', iv: fileNonce(f.prefix, i), additionalData: fileAAD(f.card, f.claim, i) }, aes, f.data.subarray(i * 65536, (i + 1) * 65536)));
  res.writeHead(200, { ...cors, 'Content-Length': String(body.length) }).end(body);
}
function offer(name, data, bytes = data.length, extra = {}) {
  const id = randomBytes(16).toString('hex');
  const card = { transport: 'https1', id, seat: fake.channel, bytes, expires: Math.floor(Date.now() / 1000) + 86000, chunk_size: 65536,
    sha256: data ? sha(data) : 'a'.repeat(64), mime: 'video/mp4', locator: `/abcdefgh/#file=${id}`, ...extra };
  const f = { name, data, card, key: randomBytes(32), prefix: randomBytes(8) };
  files.set(id, f);
  return f;
}
const refused = (f) => ({ name: f.name, why: 'too_big', bytes: f.card.bytes, download: f.card });
/** What attachment_rescue.py puts on the page: the refused file, then its numbered pieces. */
function split(name, ref, size, data = null) {
  const out = [];
  for (let o = 0; o < size; o += PIECE) {
    const n = Math.min(PIECE, size - o);
    out.push(offer(`${name}.${String(out.length + 1).padStart(3, '0')}`, data?.subarray(o, o + n), n, { mime: 'application/octet-stream' }));
  }
  return { pieces: out, skips: [{ name, ref, why: 'too_big', scope: 'file', used_bytes: 0, max_bytes: PIECE, bytes: size }, ...out.map(refused)] };
}

const IMG = cover(), DOC = Buffer.from('# 山谷纪行 · 文稿\n\n清晨六点，雾还没散。\n');
const stored = new Map();
const item = (name, mime, kind, data, ref) => { const mid = randomBytes(16).toString('base64url'); stored.set(mid, data); return { mid, name, mime, kind, bytes: data.length, sha256: sha(data), ref }; };
const TEXT = { zh: ['山谷纪行做好了，四个文件都在这里：', '手机版视频', '成片', '文稿', '封面', '发布前请先看一遍封面。'], en: ['The valley film is done. All four files:', 'Phone version', 'Full film', 'Script', 'Cover', 'Please check the cover before publishing.'] };
function sample(lang) {
  const [lead, phone, full, script, art, end] = TEXT[lang], small = offer('valley-phone.mp4', null, 94_000_000), big = split('valley-full.mp4', 'out/valley-full.mp4', 507_000_000);
  return {
    text: `${lead}\n\n[${phone}](out/valley-phone.mp4) · [${full}](out/valley-full.mp4) · [${script}](out/script.md) · [${art}](out/cover.png)\n\n${end}`,
    page: { media: [item('script.md', 'text/markdown', 'file', DOC, 'out/script.md'), item('cover.png', 'image/png', 'image', IMG, 'out/cover.png')],
      media_skip: [{ ...refused(small), ref: 'out/valley-phone.mp4', scope: 'file', used_bytes: 0, max_bytes: 52_428_800 }, ...big.skips] },
    small, big };
}

/** What a person sees between and under the files. */
const look = () => {
  const words = document.getElementById('words'), all = [words, document.getElementById('mstrip')].filter(Boolean);
  const seen = (n) => n.getClientRects().length > 0;
  const text = all.map((n) => n.innerText).join('\n');
  const rows = all.flatMap((n) => [...n.querySelectorAll('.mcard')]).filter(seen);
  const lone = [];
  const walk = document.createTreeWalker(words, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) if (/^[\s·、|，,]+$/.test(walk.currentNode.nodeValue) && walk.currentNode.nodeValue.trim()) {
    const r = document.createRange(); r.selectNodeContents(walk.currentNode); if (r.getClientRects().length) lone.push(walk.currentNode.nodeValue);
  }
  return { text, lone, rows: rows.map((c) => ({ name: c.querySelector('.mname').textContent, size: c.querySelector('.msize').textContent, count: c.querySelector('.msize').previousSibling.textContent, nameWide: Math.round(c.querySelector('.mname').getBoundingClientRect().width),
    downloads: [...c.querySelectorAll('.mact.dl')].filter(seen).length, metaTop: c.querySelector('.mmeta').getBoundingClientRect().top, dlTop: c.querySelector('.mact.dl').getBoundingClientRect().top,
    side: Math.round(c.querySelector('.mact.dl').getBoundingClientRect().width), tall: Math.round(c.querySelector('.mact.dl').getBoundingClientRect().height),
    metaTall: Math.round(c.querySelector('.mmeta').getBoundingClientRect().height), priv: c.dataset.privateFile === '1' })),
  wide: document.documentElement.scrollWidth > innerWidth };
};

async function open(width, lang) {
  const ctx = await browser.newContext({ viewport: { width, height: width < 600 ? 900 : 1000 }, deviceScaleFactor: 2, isMobile: width < 600, hasTouch: width < 600, ignoreHTTPSErrors: true, acceptDownloads: true, colorScheme: 'light' });
  const p = await ctx.newPage();
  p.on('pageerror', (e) => { console.error('page error', e.message); process.exitCode = 1; });
  fake.reset(); fake.st.extraCaps = ['privatefiles1', 'privatefiles2']; fake.st.prefs = { appearance: { theme: 'light', language: lang } };
  fake.st.onApp = answer;
  await p.goto(fake.newPairing(web.url + '?lang=' + lang));
  await p.waitForFunction(() => window.__ajState === 'awaiting-approval'); await fake.approve();
  await p.waitForFunction(() => window.__ajState === 'ready');
  await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
  await p.evaluate(() => document.getElementById('phone-env-dismiss')?.click());
  return { p, ctx };
}
async function answer(c, m, send) {
  if (m.t === 'media_get') {
    const b = stored.get(m.mid);
    for (let i = 0; i < 8 && m.o + i * 45056 < b.length; i++) { const o = m.o + i * 45056, d = b.subarray(o, o + 45056); await send({ t: 'media_chunk', mid: m.mid, o, d: d.toString('base64url'), last: o + d.length >= b.length }); }
    return true;
  }
  if (m.t !== 'private_file_get' && m.t !== 'private_file_revoke') return false;
  const r = m.request, f = files.get(r.id), reply = async (o) => { await send({ t: 'private_file_res', r: m.r, ...o }); return true; };
  while (f?.hold) await new Promise((r) => setTimeout(r, 50));
  if (m.t === 'private_file_revoke') { if (!f || f.gone) return reply({ ok: false, why: 'gone' }); f.gone = 'revoked'; return reply({ ok: true }); }
  if (!f || f.gone) return reply({ ok: false, why: 'gone' });
  if (f.other) return reply({ ok: false, why: 'claimed' });
  if (r.complete) { f.gone = 'complete'; return reply({ ok: true, complete: true }); }
  // The real host's rule: two open claims at most.
  if (!f.claim && [...files.values()].filter((x) => x.claim && !x.gone).length >= 2) return reply({ ok: false, why: 'busy' });
  if (!f.claim) { f.claim = r.transfer; claims.push(f.name); }
  if (f.claim !== r.transfer) return reply({ ok: false, why: 'claimed' });
  const pk = fake.devs.find((x) => x.id === c.devId).sk, total = f.card.bytes;
  return reply({ ok: true, direct: true, total, chunk_size: 65536, chunks: Math.ceil(total / 65536), card: f.card, key: f.key.toString('base64url'), nonce_prefix: f.prefix.toString('base64url'),
    endpoint: fake.relay.replace('wss:', 'https:') + '/v1/file/' + fake.channel + '/' + f.card.id, grant: { v: 1, offer: f.card.id, transfer: r.transfer, device_pk: pk, expires: f.card.expires } });
}
async function show(p, text, page) {
  const turn = await fake.addTurn({ k: 'agent' }, text);
  await fake.updateTurn(turn.id, { media: [], media_skip: [], ...page });
  await p.waitForFunction(() => document.querySelector('#words .mslot[data-mid],#words .mslot[data-skip]'));
  await p.waitForTimeout(400);
}
async function shot(p, name) {
  // the reply is taller than a phone: grow the window so that one picture holds all of it
  const size = p.viewportSize(), need = await p.evaluate(() => { const a = document.getElementById('words'); let n = a; while (n && n.scrollHeight <= n.clientHeight + 1) n = n.parentElement; return n ? n.scrollHeight - n.clientHeight : 0; });
  if (need > 0) { await p.setViewportSize({ width: size.width, height: Math.min(4000, size.height + need) }); await p.waitForTimeout(250); }
  if (!BEFORE) assert.deepEqual((await p.evaluate(ownershipAuditSource)).missing, [], name + ': every control has its owner');
  await p.screenshot({ path: join(OUT, name + '.png') });
  await p.setViewportSize(size); await p.waitForTimeout(100);
}
const row = (p, name) => p.locator(`[data-private-file][aria-label="${name}"]`).first();
const note = (r) => r.locator(':scope > .mskip').textContent();

async function saved(p, click) {
  const event = p.waitForEvent('download', { timeout: 120000 }); await click(); const d = await event;
  const path = join(tmp, randomBytes(4).toString('hex')); await d.saveAs(path);
  const h = createHash('sha256'); for await (const x of createReadStream(path)) h.update(x);
  rmSync(path); return { name: d.suggestedFilename(), sha: h.digest('hex') };
}
const ready = (p) => p.waitForFunction(() => { const d = document.getElementById('private-file-locator'); return d && !d.hidden; }, null, { timeout: 240000 });
const saveButton = (p) => p.locator('#private-file-locator button').last(), closeButton = (p) => p.locator('#private-file-locator button').first();

const scenes = {
  async reply() {
    for (const width of [360, 412, 1440]) for (const lang of ['zh', 'en']) {
      const { p, ctx } = await open(width, lang), s = sample(lang);
      await show(p, s.text, s.page);
      await p.waitForFunction(() => document.querySelector('.mbody img')?.complete);
      const v = await p.evaluate(BEFORE ? () => ({ text: document.getElementById('words').innerText }) : look);
      await shot(p, `${BEFORE ? 'before' : 'after'}-${width}-${lang}`);
      if (!BEFORE) {
        assert.deepEqual(v.lone, [], 'no separator stands alone');
        assert.deepEqual(v.rows.map((r) => r.name), ['valley-phone.mp4', 'valley-full.mp4', 'script.md', 'cover.png']);
        for (const r of v.rows) assert.equal(r.downloads, 1, r.name + ' has one download');
        for (const r of v.rows.filter((x) => x.priv)) { assert.ok(Math.abs(r.metaTop - r.dlTop) < 2, 'one line'); assert.ok(r.side >= 44 && r.tall >= 44 && r.metaTall >= 44); }
        const terms = lang === 'zh' ? '仅本人已配对设备可领取一次' : 'One claim by your paired device';
        assert.equal(v.text.split(terms).length - 1, 1, 'the claim terms show once');
        assert.doesNotMatch(v.text, /\.00\d|超过单个|limit for one file/);
        assert.deepEqual([v.rows[1].count, v.rows[1].size], [lang === 'zh' ? '共 6 段' : '6 parts', '507 MB']); assert.ok(v.rows[1].nameWide >= 75, 'the name stays readable: ' + v.rows[1].nameWide);
        assert.match(v.rows[0].size, /^94 MB$/);
        assert.equal(v.wide, false);
        pass(`reply ${width} ${lang}`);
      }
      await ctx.close();
    }
  },
  async words() {
    if (BEFORE) return;
    const { p, ctx } = await open(412, 'zh');
    const a = item('a.txt', 'text/plain', 'file', DOC, 'out/a.txt'), b = item('b.txt', 'text/plain', 'file', DOC, 'out/b.txt'), big = offer('c.mp4', null, 94_000_000);
    const page = { media: [a, b], media_skip: [{ ...refused(big), ref: 'out/c.mp4' }] };
    const plain = () => p.evaluate(() => { const w = document.getElementById('words').cloneNode(true); for (const s of w.querySelectorAll('.mslot')) s.replaceWith('▢'); return w.innerText || w.textContent; });
    const cases = [
      ['a link inside a sentence', '先看 [a](out/a.txt)，再看 [c](out/c.mp4)，最后回我。', ['先看 ', '，再看 ', '，最后回我。']],
      ['links in a list', '- 文稿：[a](out/a.txt)；\n- 视频：[c](out/c.mp4)。', ['文稿：', '；', '视频：', '。']],
      ['a full stop after a link', '都在这里：[a](out/a.txt)、[c](out/c.mp4)。', ['都在这里：', '。']],
      ['brackets around a link', '[a](out/a.txt)（[c](out/c.mp4)）', ['（', '）']],
    ];
    for (const [name, text, keep] of cases) {
      await show(p, text, page);
      const left = await plain(); let at = -1;
      for (const part of keep) { const i = left.indexOf(part.trim(), at + 1); assert.ok(i > at, `${name}: 「${part}」 kept, in ${left}`); at = i; }
      pass(name);
    }
    for (const sep of [' · ', '、', ' | ', '，', ' / ', ' ·\n']) {
      await show(p, `[a](out/a.txt)${sep}[c](out/c.mp4)${sep}[b](out/b.txt)`, page);
      assert.equal((await plain()).replace(/[▢\s]/g, ''), '', JSON.stringify(sep) + ' between files is hidden');
    }
    await show(p, '**[a](out/a.txt)** · **[c](out/c.mp4)**', page);
    assert.doesNotMatch(await plain(), /·/);
    pass('separators between files are hidden');
    // the full-screen reader shows the same rows
    await show(p, '[a](out/a.txt) · [c](out/c.mp4)', page);
    const reader = await p.evaluate(async () => { const m = await import('./js/media.js'); const w = document.createElement('div'); w.innerHTML = '<p><span class="mslot" data-ref="out/x.mp4" data-link="1"></span> · <span class="mslot" data-ref="out/y.mp4" data-link="1"></span></p>'; document.body.append(w);
      const d = (id) => ({ transport: 'https1', id: id.repeat(32), seat: 's'.repeat(22), bytes: 94e6, expires: Math.floor(Date.now() / 1000) + 9000 }); m.renderReader(w, { id: 9e6, end: 'done', media: [], mediaSkip: [{ name: 'x.mp4', why: 'too_big', bytes: 94e6, download: d('a') }, { name: 'y.mp4', why: 'too_big', bytes: 94e6, download: d('b') }] });
      const r = { rows: w.querySelectorAll('.mcard').length, notes: w.querySelectorAll('[data-private-note]').length, dot: w.textContent.includes('·') }; m.clearReader(); w.remove(); return r; });
    assert.deepEqual(reader, { rows: 2, notes: 1, dot: false });
    pass('the reader shows the same rows and one note');
    await ctx.close();
  },
  async states() {
    const { p, ctx } = await open(412, 'zh'), data = movie(9_000_000);
    const file = (name) => offer(name, data);
    const one = async (f) => { await show(p, `视频在这里：[片段](out/${f.name})`, { media_skip: [{ ...refused(f), ref: 'out/' + f.name }] }); };
    if (BEFORE) {
      const get = () => p.locator('[data-private-file] a,[data-private-file] button').last();
      let f = file('clip-1.mp4'); await one(f); await shot(p, 'state-before-1-download');
      f = file('clip-2.mp4'); await one(f); await p.locator('[data-private-file] button').first().click(); await p.waitForTimeout(500); await shot(p, 'state-before-2-revoked');
      f = file('clip-3.mp4'); f.other = true; await one(f); await get().click(); await p.waitForTimeout(500); await shot(p, 'state-before-3-claimed');
      f = file('clip-4.mp4'); f.card.expires = Math.floor(Date.now() / 1000) - 5; await one(f); await get().click(); await p.waitForTimeout(500); await shot(p, 'state-before-4-expired');
      f = file('clip-5.mp4'); await one(f); await fake.stop(); await p.waitForTimeout(2500); await get().click(); await p.waitForTimeout(500); await shot(p, 'state-before-5-offline');
      return;
    }
    const press = async (f) => { await row(p, f.name).locator('.mact.dl').click(); await p.waitForFunction((n) => { const x = document.querySelector(`[data-private-file][aria-label="${n}"]`); return x.querySelector('.mact.dl').dataset.state === 'idle'; }, f.name); };
    let f = file('clip-1.mp4'); f.slow = true; await one(f);
    assert.equal(await row(p, f.name).locator('.mact.dl').getAttribute('aria-label'), '私有下载');
    assert.equal(await row(p, f.name).locator('.mact.dl').getAttribute('href'), f.card.locator, 'the private locator stays on the icon');
    assert.equal(await p.getByText('撤销下载', { exact: true }).count(), 0, 'revoke is not on the first level');
    await shot(p, 'state-1-download');
    await row(p, f.name).locator('.mact.dl').click(); await p.waitForFunction(() => /正在准备/.test(document.querySelector('[data-private-file]').textContent)); await shot(p, 'state-1b-downloading');
    f.slow = false; await ready(p);
    assert.deepEqual(await saved(p, () => saveButton(p).click()), { name: f.name, sha: sha(data) }); await closeButton(p).click();
    pass('download: the saved file has the original SHA-256');
    f = file('clip-2.mp4'); await one(f); await row(p, f.name).locator('.mmeta').click();
    const undo = p.getByText('撤销下载', { exact: true }), box = await undo.boundingBox(); assert.ok(box.height >= 44 && box.width >= 44);
    await shot(p, 'state-2a-second-level'); await undo.click(); await p.waitForFunction(() => /私有下载已撤销/.test(document.querySelector('[data-private-file]').textContent));
    assert.equal(f.gone, 'revoked'); assert.equal(await row(p, f.name).locator('.mact.dl').isVisible(), false); await shot(p, 'state-2-revoked'); pass('revoke');
    f = file('clip-3.mp4'); f.other = true; await one(f); await press(f); assert.match(await note(row(p, f.name)), /已被领取/); await shot(p, 'state-3-claimed'); pass('claimed');
    f = file('clip-4.mp4'); f.card.expires = Math.floor(Date.now() / 1000) - 5; await one(f); await press(f); assert.match(await note(row(p, f.name)), /已过期/); await shot(p, 'state-4-expired'); pass('expired');
    // keyboard: Enter opens and closes the second level
    await row(p, f.name).locator('.mmeta').focus(); await p.keyboard.press('Enter'); assert.equal(await row(p, f.name).locator('.mmeta').getAttribute('aria-expanded'), 'true'); await p.keyboard.press(' '); assert.equal(await row(p, f.name).locator('.mmeta').getAttribute('aria-expanded'), 'false'); pass('keyboard');
    f = file('clip-5.mp4'); await one(f); await fake.stop(); await p.waitForTimeout(2500); await press(f); assert.match(await note(row(p, f.name)), /主机在线/); await shot(p, 'state-5-offline'); pass('offline');
    await ctx.close(); fake = null;
  },
  /** A reason written in the row is not said a second time by a notice that covers it. */
  async notice() {
    if (BEFORE) return;
    const { p, ctx } = await open(412, 'zh'), data = movie(200_000), failed = [];
    const times = (why) => p.evaluate((w) => document.body.innerText.split(w).length - 1, why);
    const once = async (name, why, act) => {
      await act(); await p.waitForFunction((w) => document.body.innerText.includes(w), why); await p.waitForTimeout(500);
      if (!(await note(row(p, name))).includes(why)) failed.push(name + ' not in the row: ' + why);
      if (await times(why) !== 1) failed.push(name + ' twice: ' + why);
    };
    const press = (name) => () => row(p, name).locator('.mact.dl').click();
    const one = (f) => show(p, `[${f.name}](out/${f.name})`, { media_skip: [{ ...refused(f), ref: 'out/' + f.name }] });
    let f = offer('n1.mp4', data); f.other = true; await one(f); await once(f.name, '此文件已被领取', press(f.name));
    f = offer('n2.mp4', data); f.gone = 'expired'; await one(f); await once(f.name, '文件已过期', press(f.name));
    f = offer('n3.mp4', data); f.gone = 'expired'; await one(f); await row(p, f.name).locator('.mmeta').click();
    await once(f.name, '文件已过期', () => p.getByText('撤销下载', { exact: true }).click());
    const big = split('n4.mp4', 'out/n4.mp4', 120_000_000); big.pieces[0].fail = true;
    await show(p, '[n4.mp4](out/n4.mp4)', { media_skip: big.skips }); await once('n4.mp4', '第 1 段没取到', press('n4.mp4'));
    // the row left the screen before the answer came: nothing would say it, so the notice does
    f = offer('n5.mp4', data); f.other = f.hold = true; await one(f); await press(f.name)(); await one(offer('n6.mp4', data)); f.hold = false;
    await p.waitForFunction(() => document.body.innerText.includes('此文件已被领取')); assert.equal(await row(p, 'n5.mp4').count(), 0);
    f = offer('n7.mp4', data); await one(f); await fake.stop(); await p.waitForTimeout(2500); await once(f.name, '私有下载暂不可用', press(f.name));
    await ctx.close(); fake = null;
    assert.deepEqual(failed, [], 'said by the row and by a notice too'); pass('a reason in the row is said once');
  },
  /** The claim terms stay only while a private file can still be downloaded. */
  async terms() {
    if (BEFORE) return;
    const { p, ctx } = await open(412, 'zh'), data = movie(200_000), failed = [];
    const shown = () => p.evaluate(() => /仅本人已配对设备可领取一次/.test(document.body.innerText));
    const check = async (name, want) => { await p.waitForTimeout(300); if (await shown() !== want) failed.push(name); };
    const page = (...list) => ({ media_skip: list.map((f) => ({ ...refused(f), ref: 'out/' + f.name })) });
    const links = (...list) => list.map((f) => `[${f.name}](out/${f.name})`).join(' · ');
    const revoke = async (name, last = true) => { await row(p, name).locator('.mmeta').click(); await p.getByText('撤销下载', { exact: true }).click(); await p.waitForFunction((n) => /已撤销/.test(document.querySelector(`[data-private-file][aria-label="${n}"]`).textContent), name); await check('revoke ' + name, !last); };
    let a = offer('t1.mp4', data), b = offer('t2.mp4', data); await show(p, links(a, b), page(a, b)); await check('two on offer', true);
    await revoke(a.name, false); await revoke(b.name);
    assert.equal(await p.locator('#mstrip').isVisible(), failed.length > 0, 'no empty strip is left');
    a = offer('t3.mp4', data); a.other = true; await show(p, links(a), page(a)); await check('on offer', true); await row(p, a.name).locator('.mact.dl').click(); await p.waitForFunction(() => /已被领取/.test(document.querySelector('[data-private-file]').textContent)); await check('claimed', false);
    const again = await p.evaluate(async (d) => { const m = await import('./js/media.js'), w = document.createElement('div'); document.body.append(w);
      m.renderReader(w, { id: 9e6, end: 'done', media: [], mediaSkip: [{ name: 't3.mp4', why: 'too_big', bytes: d.bytes, download: d }] });
      const r = [w.querySelectorAll('[data-private-note]').length, /已被领取/.test(w.textContent)]; m.clearReader(); w.remove(); return r; }, a.card);
    if (again.join() !== '0,true') failed.push('shown again: ' + again);
    a = offer('t4.mp4', data); a.gone = 'expired'; await show(p, links(a), page(a)); await row(p, a.name).locator('.mact.dl').click(); await p.waitForFunction(() => /已过期/.test(document.querySelector('[data-private-file]').textContent)); await check('gone at the computer', false);
    a = offer('t5.mp4', data); await show(p, links(a), page(a)); await row(p, a.name).locator('.mact.dl').click(); await ready(p); await closeButton(p).click(); await check('arrived here', false);
    a = offer('t6.mp4', data, data.length, { expires: Math.floor(Date.now() / 1000) + 5 }); await show(p, links(a), page(a)); await check('still five seconds', true); await p.waitForTimeout(6500); await check('time is up, nothing pressed', false);
    const big = split('t7.mp4', 'out/t7.mp4', 250_000_000); await show(p, links({ name: 't7.mp4' }), { media_skip: big.skips }); await check('pieces on offer', true); await revoke('t7.mp4');
    a = offer('t8.mp4', data); a.fail = true; await show(p, links(a), page(a)); await row(p, a.name).locator('.mact.dl').click(); await p.waitForFunction(() => /请重试/.test(document.querySelector('[data-private-file]').textContent)); await check('a failure that can be tried again', true);
    await ctx.close(); assert.deepEqual(failed, []); pass('the terms go with the last file on offer');
  },
  /** The words of the link stand above the file, like an ordinary attachment's. */
  async labels() {
    if (BEFORE) return;
    const { p, ctx } = await open(412, 'zh'), f = offer('v.mp4', null, 94_000_000), same = offer('same.mp4', null, 94_000_000), big = split('full.mp4', 'out/full.mp4', 250_000_000);
    const over = { name: 'huge.zip', ref: 'out/huge.zip', why: 'too_big', scope: 'file', used_bytes: 0, max_bytes: PIECE, bytes: 900_000_000 }, lost = { name: 'lost.txt', ref: 'out/lost.txt', why: 'gone', bytes: 0 };
    await show(p, '[手机版视频](out/v.mp4) · [same.mp4](out/same.mp4) · [成片](out/full.mp4) · [素材包](out/huge.zip) · [huge.zip](out/none.zip) · [旧稿](out/lost.txt) · [文稿](out/a.txt)',
      { media: [item('a.txt', 'text/plain', 'file', DOC, 'out/a.txt')], media_skip: [{ ...refused(f), ref: 'out/v.mp4' }, { ...refused(same), ref: 'out/same.mp4' }, ...big.skips, over, { ...over, ref: 'out/none.zip' }, lost] });
    const got = await p.evaluate(() => [...document.querySelectorAll('#words .mslot')].map((s) => { const l = s.querySelector('.mlabel'), n = l?.nextElementSibling;
      return [s.dataset.ref, l?.textContent || '', l ? l.getBoundingClientRect().bottom <= n.getBoundingClientRect().top + 1 : true, s.querySelector('.mname')?.textContent || '']; }));
    assert.deepEqual(got, [['out/v.mp4', '手机版视频', true, 'v.mp4'], ['out/same.mp4', '', true, 'same.mp4'], ['out/full.mp4', '成片', true, 'full.mp4'], ['out/huge.zip', '素材包', true, ''], ['out/none.zip', '', true, ''], ['out/lost.txt', '', true, ''], ['out/a.txt', '文稿', true, 'a.txt']]);
    await shot(p, 'labels'); await ctx.close(); pass('the link words stand above a private or over-limit file');
  },
  async join() {
    if (BEFORE) return;
    const { p, ctx } = await open(412, 'zh'), data = movie(507_000_000), big = split('valley-full.mp4', 'out/valley-full.mp4', data.length, data);
    big.pieces[2].fail = true;
    await show(p, '成片：[成片](out/valley-full.mp4)', { media_skip: big.skips });
    const r = row(p, 'valley-full.mp4');
    await r.locator('.mact.dl').click();
    await p.waitForFunction(() => /正在取第 2 段，共 6 段/.test(document.querySelector('[data-private-file]').textContent), null, { timeout: 120000 }); await shot(p, 'parts-1-progress');
    await p.waitForFunction(() => /没取到/.test(document.querySelector('[data-private-file]').textContent), null, { timeout: 120000 });
    assert.match(await note(r), /第 3 段没取到（共 6 段）.*已取到的 2 段还在/); await shot(p, 'parts-2-piece-failed');
    const before = claims.length; big.pieces[2].fail = false;
    await r.locator('.mact.dl').click(); await ready(p); await shot(p, 'parts-3-ready');
    assert.deepEqual(claims.slice(before), big.pieces.slice(3).map((x) => x.name), 'pieces 1 and 2 are not claimed again, piece 3 continues its own claim');
    assert.deepEqual(await saved(p, () => saveButton(p).click()), { name: 'valley-full.mp4', sha: sha(data) });
    assert.equal(big.pieces.every((x) => x.gone === 'complete'), true);
    await ctx.close(); pass('507 MB: six pieces join into the original SHA-256', sha(data));
  },
  async stored() {
    if (BEFORE) return;
    // no download slot was free: the host stored 25 MiB pieces with the page (attachment_rescue.py split_inline)
    const { p, ctx } = await open(412, 'zh'), size = 25 * 1048576, data = movie(size + 900_000);
    const parts = [data.subarray(0, size), data.subarray(size)].map((b, i) => item(`talk.mp4.00${i + 1}`, 'application/octet-stream', 'file', b, 'out/talk.mp4'));
    await show(p, '录像：[录像](out/talk.mp4)', { media: parts });
    const v = await p.evaluate(look);
    assert.deepEqual(v.rows.map((r) => [r.name, r.count, r.downloads]), [['talk.mp4', '共 2 段', 1]]);
    assert.doesNotMatch(v.text, /领取一次|撤销/, 'an ordinary attachment has no claim terms');
    assert.deepEqual(await saved(p, () => row(p, 'talk.mp4').locator('.mact.dl').click()), { name: 'talk.mp4', sha: sha(data) });
    await ctx.close(); pass('pieces stored with the page join into the original SHA-256');
  },
  async memory() {
    if (BEFORE) return;
    const { p, ctx } = await open(412, 'zh'), data = movie(PIECE + 3_000_000), big = split('long.mp4', 'out/long.mp4', data.length, data);
    await show(p, '成片：[成片](out/long.mp4)', { media_skip: big.skips });
    await p.evaluate(() => { const B = Blob; window.Blob = function (parts, o) { if (parts.length > 1 && parts[0] instanceof B) throw new RangeError('no room'); return new B(parts, o); }; window.Blob.prototype = B.prototype; });
    await row(p, 'long.mp4').locator('.mact.dl').first().click();
    await p.waitForFunction(() => document.querySelectorAll('[data-private-file] [data-private-file]').length === 2, null, { timeout: 120000 });
    assert.match(await note(row(p, 'long.mp4')), /没法直接拼好/); await shot(p, 'parts-4-no-room');
    const n = claims.length, got = [];
    for (const x of big.pieces) { await row(p, x.name).locator('.mact.dl').click(); await ready(p); got.push(await saved(p, () => saveButton(p).click())); await closeButton(p).click(); }
    assert.deepEqual(got, big.pieces.map((x) => ({ name: x.name, sha: sha(x.data) }))); assert.equal(claims.length, n, 'pieces already here are not claimed again');
    assert.equal(await p.locator('[data-private-note]').count(), 0, 'the terms go with the last piece');
    pass('no room to join: the pieces already fetched are saved one by one');
    const gone = split('undo.mp4', 'out/undo.mp4', 250_000_000); await show(p, '[成片](out/undo.mp4)', { media_skip: gone.skips });
    gone.pieces[1].gone = 'revoked';                              // an earlier try reached the computer
    await row(p, 'undo.mp4').locator('.mmeta').click(); await shot(p, 'parts-5-second-level'); await p.getByText('撤销下载', { exact: true }).click(); await p.waitForFunction(() => /私有下载已撤销/.test(document.querySelector('[data-private-file]').textContent));
    assert.ok(gone.pieces.every((x) => x.gone === 'revoked')); pass('revoke takes back every piece');
    await ctx.close();
  },
};
const start = async () => { fake = await startFakeHost({ tls, httpHandler: (q, s) => { void http(q, s).catch(() => s.destroy()); } });
  await web?.stop(); web = await startWebServer({ tls, ...(process.env.AJ_PUBLIC ? { publicDir: process.env.AJ_PUBLIC } : {}), relayCsp: fake.relay + ' ' + fake.relay.replace('wss:', 'https:') + '/v1/file/' }); origin = new URL(web.url).origin; };
try {
  browser = await pw.chromium.launch({ args: ['--ignore-certificate-errors'] });
  for (const [name, run] of Object.entries(scenes)) if (ONLY.has(name)) { files.clear(); await start(); await run(); await fake?.stop?.(); }
  writeFileSync(join(OUT, (BEFORE ? 'before-' : '') + 'result.json'), JSON.stringify(results, null, 1));
} finally { await browser?.close(); await web?.stop(); rmSync(tmp, { recursive: true, force: true }); }
console.log(results.length + ' checks passed');
process.exit(process.exitCode || 0);
