// Replay the synthetic host recovery test's actual wire page and verified MP4 in a paired browser.
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFileSync, writeFileSync} from 'node:fs';
import {join} from 'node:path';
import {startFakeHost} from './fakehost.mjs';
import {startWebServer} from './serve.mjs';
import {launch, newPage, navigate, evaluate, waitFor, waitState, shoot} from './browser.mjs';
import {CHUNK, WINDOW} from '../public/js/mediawire.js';

const out = process.env.OLARES_RUN_OUT || process.argv[2];
assert.ok(out, 'Pass the host recovery test output directory');
const page = JSON.parse(readFileSync(join(out, 'reply.json'), 'utf8'));
const video = page.media.find(item => item.kind === 'video');
const mp4 = readFileSync(join(out, 'reply.mp4'));
const sha = bytes => createHash('sha256').update(bytes).digest('hex');
assert.equal(sha(mp4), video.sha256);
assert.equal(mp4.length, video.bytes);
assert.ok(page.reply.text);
const html = Buffer.alloc(2_200_000, 32);
html.write('<!doctype html><p>角色试听</p><script>top.bad=1</script>');
html.write('<p>All bytes received</p>', html.length - 30);
const preview = {mid: 'h'.repeat(22), kind: 'html', mime: 'text/html', name: '角色试听.html',
  bytes: html.length, sha256: sha(html), ref: 'output/角色试听.html'};
const bytes = new Map([[video.mid, mp4], [preview.mid, html]]);
const fake = await startFakeHost(), web = await startWebServer(), browser = await launch();
try {
  for (const width of [390, 1440]) for (const theme of ['light', 'dark']) {
    fake.reset();
    fake.st.prefs = {appearance: {theme, language: 'zh'}};
    fake.st.extraCaps = ['privatefiles2'];
    fake.st.onApp = async (conn, req, send) => {
      if (req.t !== 'media_get') return false;
      const file = bytes.get(req.mid);
      assert.ok(file);
      for (let i = 0; i < WINDOW && req.o + i * CHUNK < file.length; i++) {
        const o = req.o + i * CHUNK, data = file.subarray(o, o + CHUNK);
        await send({t: 'media_chunk', mid: req.mid, o, d: data.toString('base64url'), last: o + data.length === file.length});
      }
      return true;
    };
    const p = await newPage(browser, width, 900, theme, {allow: [web.url, fake.relay + '/']});
    try {
      await navigate(p, fake.newPairing(web.url + '?lang=zh'));
      await waitState(p, 'awaiting-approval');
      await fake.approve();
      await waitState(p, 'ready');
      await fake.send({t: 'status', s: 'idle', agent: 'claude', name: 'Agent J'});
      await evaluate(p, "document.getElementById('phone-env-dismiss')?.click()");
      const turn = await fake.addTurn(page.src, page.reply.text);
      await fake.updateTurn(turn.id, {media: page.media, media_skip: page.media_skip || []});
      await waitFor(p, "!!document.querySelector('.mcard[data-kind=video]')");
      await evaluate(p, "document.querySelector('.mcard[data-kind=video] .mtap')?.click()");
      await waitFor(p, "!!document.querySelector('.mcard[data-state=ready] video')");
      assert.equal(await evaluate(p, "document.querySelectorAll('.mskip').length"), 0);
      assert.equal(await evaluate(p, 'document.documentElement.scrollWidth > innerWidth'), false);
      await evaluate(p, 'document.fonts.ready.then(() => true)');
      writeFileSync(join(out, 'reply-' + width + '-' + theme + '.png'), await shoot(p));

      const folder = await fake.addTurn({k: 'agent'}, '[代码视频工程](out/project/)');
      const limit = {name: 'project.zip', ref: 'out/project/', why: 'too_big', scope: 'page',
        used_bytes: 94 * 1048576, max_bytes: 100 * 1048576, bytes: 17_400_000};
      const download = {transport: 'https1', seat: fake.channel, id: 'a'.repeat(32), bytes: limit.bytes,
        expires: Math.floor(Date.now()/1000) + 3600, sha256: 'a'.repeat(64), chunk_size: 65536};
      await fake.updateTurn(folder.id, {media_skip: [{...limit, download}]});
      await waitFor(p, "!!document.querySelector('.mslot [data-private-file]')");
      // The reason is on the second level of the file's row; the download is an icon, its words are the label.
      await evaluate(p, "document.querySelector('.mslot [data-private-file] .mmeta').click()");
      const label = await evaluate(p, "(row => row.textContent + row.querySelector('.mact.dl').getAttribute('aria-label'))(document.querySelector('.mslot [data-private-file]'))");
      assert.match(label, /本页.*94 MiB.*100 MiB.*私有下载/);
      assert.doesNotMatch(label, /打不开|没有发到手机/);
      const doc = await fake.addTurn({k: 'agent'}, '[角色试听](output/角色试听.html)');
      await fake.updateTurn(doc.id, {media: [preview]});
      await waitFor(p, "!!document.querySelector('.mcard[data-kind=html] .pv')");
      await evaluate(p, "document.querySelector('.mcard[data-kind=html] .pv').click()");
      await waitFor(p, "document.querySelector('iframe.mframe')?.srcdoc.includes('All bytes received')", 20_000);
      assert.equal(await evaluate(p, "document.querySelector('iframe.mframe').getAttribute('sandbox')"), '');
      assert.equal(await evaluate(p, "document.querySelector('iframe.mframe').srcdoc.includes('<script>')"), false);
      assert.deepEqual(p.offsite, []);
      console.log('PASS recovered MP4, folder ZIP and 2.2 MB sandboxed HTML', width, theme);
    } finally { await p.dispose(); }
  }
} finally { await browser.close(); await fake.stop(); await web.stop(); }
