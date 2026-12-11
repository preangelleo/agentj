// R-0086 item 1: 「保存二维码到相册」 on the sign-in QR card. The PNG the card already shows is handed to the phone's own share
// sheet (iOS: Save Image) or saved as a download (Android, or no file sharing) — never sent anywhere by the page.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { runInNewContext } from 'node:vm';
import DICT from '../public/i18n.js';

const source = readFileSync(new URL('../public/js/logincard.js', import.meta.url), 'utf8');
const zh = JSON.parse(readFileSync(new URL('../i18n/web.zh.json', import.meta.url), 'utf8'));
const en = JSON.parse(readFileSync(new URL('../i18n/web.en.json', import.meta.url), 'utf8'));
const src = JSON.parse(readFileSync(new URL('../i18n/web.zh.src.json', import.meta.url), 'utf8'));
const override = JSON.parse(readFileSync(new URL('../i18n/web.zh.override.json', import.meta.url), 'utf8'));
const NAME = /^agentj-login-mp-weixin-([01]\d|2[0-3])[0-5]\d\.png$/;   // site id + local HHMM only, no account data
const id = 'a'.repeat(32), nonce = 'b'.repeat(32), site = 'mp-weixin';
const PNG = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 13, 73, 72, 68, 82]);
const IOS = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1';
const ANDROID = 'Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36';

function fixture({ lang = 'zh', ua = IOS, canShare = true, share = async () => {} } = {}) {
  const nodes = new Map(), sent = [], toasts = [], shared = [], clicks = [], urls = [], revoked = [], timers = [];
  function mk(tag, cls, text, owner) {
    return {
      tag, className: cls || '', owner, dataset: {}, children: [], append(...n) { this.children.push(...n); },
      appendChild(n) { this.append(n); }, setAttribute(k, v) { this[k] = v; }, remove() { this.removed = true; },
      querySelector: s => nodes.get(s.slice(1)), set id(k) { nodes.set(k, this); },
      getAttribute(k) { return this[k] ?? null; }, removeAttribute(k) { delete this[k]; },
      addEventListener(k, handler) { this[k] = handler; }, click() { clicks.push(this); },
    };
  }
  const navigator = { userAgent: ua, share: async data => { shared.push(data); return share(data); } };
  if (canShare !== 'absent') navigator.canShare = data => canShare && Array.isArray(data?.files) && data.files.length === 1;
  const box = {
    Date, File, Blob, atob, Uint8Array, navigator, document: { body: mk('body') }, mk, lang: () => lang,
    t: (k, v = {}) => DICT[lang][k].replace(/\{(\w+)\}/g, (_, n) => v[n] ?? ''), registerLayer() {}, onLang() {}, TOP_RANK: 1,
    toast: (text) => toasts.push(text), gen: () => ({}), sendApp: async m => { sent.push(m); },
    URL: { createObjectURL: blob => { urls.push(blob); return 'blob:fixture/' + urls.length; }, revokeObjectURL: u => revoked.push(u) },
    setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length; }, clearTimeout() {},
    requestAnimationFrame: fn => fn(), getComputedStyle: () => ({}),
  };
  runInNewContext(source.replace(/^import .*$/gm, '').replace(/^export /gm, '') + '\nthis.api={add,done,clear}', box);
  const node = k => nodes.get('lqr' + (k ? '-' + k : ''));
  const show = (extra = {}) => box.api.add({ id, n: nonce, site, title: '微信公众号', ttl: 120, img: PNG.toString('base64'), ...extra });
  const settle = () => new Promise(r => setImmediate(r));
  return { api: box.api, node, show, settle, sent, toasts, shared, clicks, urls, revoked, timers };
}

test('the save action is one existing aj-action in the card actions, labelled in the current language only', () => {
  for (const lang of ['zh', 'en']) {
    const f = fixture({ lang });
    f.show();
    const save = f.node('save');
    assert.ok(save, 'lqr-save exists');
    assert.equal(save.tag, 'button');
    assert.equal(save.type, 'button');
    assert.equal(save.className, 'aj-action', 'reuses the secondary card action — no new class or style');
    assert.equal(save.owner, 'aj-action');
    const acts = f.node().children[0].children.find(n => n.className === 'lqr-acts');
    assert.equal(acts.children.indexOf(save) + 1, acts.children.indexOf(f.node('check')), 'in .lqr-acts right above 我扫好了');
    assert.equal(save.hidden, false);
    assert.equal(save.textContent, DICT[lang]['lqr.save']);
  }
  assert.equal(zh.lqr.save, '保存二维码到相册');
  assert.equal(en.lqr.save, 'Save QR to Photos');
  for (const k of ['save', 'saveHint']) {
    assert.equal(src.lqr[k], zh.lqr[k], `zh src ${k}`);
    assert.equal(override['lqr.' + k], zh.lqr[k], `zh override ${k}`);
    assert.ok(en.lqr[k] && !/[一-鿿]/.test(en.lqr[k]), `en ${k} has no Chinese`);
    assert.ok(!/[A-Za-z]{4,}/.test(zh.lqr[k].replace(/App|QR/g, '')), `zh ${k} has no English sentence`);
  }
});

test('share path: a PNG File of exactly the shown bytes goes to the system share sheet, nothing to the host', async () => {
  const f = fixture({ ua: IOS });
  f.show();
  await f.node('save').click();
  await f.settle();
  assert.equal(f.shared.length, 1);
  const [file] = f.shared[0].files;
  assert.equal(file.type, 'image/png');
  assert.match(file.name, NAME);
  assert.deepEqual(Buffer.from(await file.arrayBuffer()), PNG);
  assert.equal(f.clicks.length, 0, 'no download when the share sheet took it');
  assert.deepEqual(f.sent, [], 'the image never leaves the phone through the session');
  assert.deepEqual(f.toasts, [DICT.zh['lqr.saveHint']]);
});

test('share cancelled → no toast and no download; other share failure → download fallback', async () => {
  const cancel = fixture({ share: async () => { throw Object.assign(new Error('x'), { name: 'AbortError' }); } });
  cancel.show();
  await cancel.node('save').click();
  await cancel.settle();
  assert.equal(cancel.clicks.length, 0);
  assert.deepEqual(cancel.toasts, []);
  const denied = fixture({ share: async () => { throw Object.assign(new Error('x'), { name: 'NotAllowedError' }); } });
  denied.show();
  await denied.node('save').click();
  await denied.settle();
  assert.equal(denied.clicks.length, 1);
  assert.match(denied.clicks[0].download, NAME);
});

test('download fallback: no file sharing, or Android (its downloads land in the photo picker), saves through <a download>', async () => {
  for (const opts of [{ canShare: 'absent' }, { canShare: false }, { ua: ANDROID, canShare: true }]) {
    const f = fixture({ lang: 'en', ...opts });
    f.show();
    await f.node('save').click();
    await f.settle();
    assert.equal(f.shared.length, 0, JSON.stringify(opts));
    assert.equal(f.clicks.length, 1);
    const a = f.clicks[0];
    assert.equal(a.tag, 'a');
    assert.match(a.download, NAME);
    assert.equal(a.href, 'blob:fixture/1');
    assert.equal(a.removed, true, 'the link does not stay in the page');
    assert.equal(f.urls[0].type, 'image/png');
    assert.deepEqual(Buffer.from(await f.urls[0].arrayBuffer()), PNG);
    const keep = f.timers.find(t => t.ms === 60000);
    assert.ok(keep, 'the object URL is revoked after a minute');
    keep.fn();
    assert.deepEqual(f.revoked, ['blob:fixture/1']);
    assert.deepEqual(f.sent, []);
    assert.deepEqual(f.toasts, [DICT.en['lqr.saveHint']]);
  }
});

test('restricted, failed-image and ended cards offer no save; long-press stays on ordinary cards', async () => {
  const restricted = fixture();
  restricted.show({ shown_ack: true });
  assert.equal(restricted.node('save').hidden, true);
  await restricted.node('save').click();
  await restricted.settle();
  assert.equal(restricted.shared.length + restricted.clicks.length, 0, 'a restricted card cannot be saved by script either');
  assert.equal(restricted.node('img').draggable, false);

  const ordinary = fixture();
  ordinary.show();
  assert.equal(ordinary.node('img').draggable, true, 'long-press save on the picture keeps working');
  assert.equal(ordinary.node('img').contextmenu({ preventDefault() { throw new Error('long-press blocked'); } }), undefined);
  ordinary.api.done({ id, result: 'expired' });
  assert.equal(ordinary.node('save').hidden, true);
  await ordinary.node('save').click();
  await ordinary.settle();
  assert.equal(ordinary.shared.length + ordinary.clicks.length, 0);
});
