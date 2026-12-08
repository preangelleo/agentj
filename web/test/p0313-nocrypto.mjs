// 0.31.3 ios-camera-pair-0313 (chairman 2026-12-07): a friend's iPhone opened the pairing link from the Camera's yellow link
// and the page said 「这个浏览器不支持需要的加密算法。换最新版 Chrome、Safari 或 Firefox 再试。」 — advice that cannot work on an
// iPhone (every iOS browser is Safari's engine). Real page (real app.js / store.js / IndexedDB) against fakehost.mjs.
//   A. the page never misreports: host offline / link expired / link already used → each its own state, never error.noCrypto
//      (iPhone Safari, iPhone opened from the Camera, Huawei Browser)
//   B. a browser without WebCrypto X25519 (NotSupportedError, as on iOS ≤ 16 / old Chromium cores) → error.noCrypto worded
//      for its platform: iPhone → update iOS (no 「换浏览器」), Android / HarmonyOS → the latest Chrome / Edge / Firefox,
//      desktop → the original sentence
//   C. control: iPhone Safari with X25519 pairs normally (awaiting-approval → ready)
//   node web/test/p0313-nocrypto.mjs           checks + shots in reports/qa/p0313-nocrypto (P0313_OUT overrides)
//   P0313_REPORT_ONLY=1 …                                   record what each case shows, no assertions (the base tree)
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitState, evaluate, shoot, sleep } from './browser.mjs';

const ONLY = process.env.P0313_REPORT_ONLY === '1';
const out = process.env.P0313_OUT || 'reports/qa/p0313-nocrypto';
mkdirSync(out, { recursive: true });
const UA = {
  iphone: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.6 Mobile/15E148 Safari/604.1',
  iphone16: 'Mozilla/5.0 (iPhone; CPU iPhone OS 16_7_10 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/604.1',
  huawei: 'Mozilla/5.0 (Linux; Android 12; HarmonyOS; NOH-AN00; HMSCore 6.13.0.302) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.5735.196 HuaweiBrowser/15.0.4.312 Mobile Safari/537.36',
  desktop: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/118.0.0.0 Safari/537.36',
};
// A browser without X25519 in WebCrypto: generateKey / importKey / unwrapKey of X25519 reject the way such a browser does.
const NO_X25519 = `(() => { const S = SubtleCrypto.prototype, no = () => Promise.reject(new DOMException('Unrecognized name', 'NotSupportedError'));
  const isX = (a) => (typeof a === 'string' ? a : a && a.name) === 'X25519';
  for (const [m, i] of [['generateKey', 0], ['importKey', 2], ['unwrapKey', 4]]) { const f = S[m]; S[m] = function (...a) { return isX(a[i]) ? no() : f.apply(this, a); }; }
})()`;
const T = {
  zh: { offlineState: 'waiting-host', pairFail: '没有批准，或者链接过期了', badLink: '链接无效或已过期', old: '这个浏览器不支持需要的加密算法。换最新版 Chrome、Safari 或 Firefox 再试。',
    ios: '这台 iPhone 的系统太旧', iosUpdate: '软件更新', android: '这个浏览器的内核太旧' },
  en: { pairFail: "Not approved, or the link expired", old: "This browser doesn't support the encryption we need. Try the latest Chrome, Safari or Firefox.",
    ios: "This iPhone's iOS is too old", iosUpdate: 'Software Update', android: "This browser's engine is too old" },
};
const web = await startWebServer();
const fake = await startFakeHost(), browser = await launch();
const results = [];
const view = (p) => evaluate(p, `(() => { const v = document.getElementById('error-view');
  return { state: window.__ajState, error: !v.hidden && v.getClientRects().length > 0 ? document.getElementById('error-text').textContent : null,
    status: document.getElementById('status').textContent,
    pairError: document.getElementById('pair-error').hidden ? null : document.getElementById('pair-error').textContent }; })()`);
async function open(ua, link, { noX = false, width = 390 } = {}) {
  const p = await newPage(browser, width, width === 390 ? 844 : 900, 'light', { ua, touch: width === 390, allow: [web.url, fake.relay + '/'] });
  if (noX) await p.send('Page.addScriptToEvaluateOnNewDocument', { source: NO_X25519 });
  await navigate(p, 'about:blank'); await navigate(p, link);
  return p;
}
async function settle(p, want, ms = 8000) {
  for (let t = 0; t < ms; t += 100) { const v = await view(p); if (want(v)) return v; await sleep(100); }
  return view(p);
}
async function record(name, p, v, extra = {}) {
  await sleep(300); writeFileSync(join(out, name + '.png'), await shoot(p));
  results.push({ name, ...v, ...extra }); console.log(name, JSON.stringify(v));
}

// ---------------------------------------------------------------- A. host offline / expired / used: never noCrypto
for (const [who, ua] of [['iphone', UA.iphone], ['huawei', UA.huawei]]) {
  // host offline: a fresh valid link, the computer not connected (22:21 on 12-07) → waiting for the computer, no error page
  fake.reset(); fake.setUp(false);
  let p = await open(ua, fake.newPairing(web.url + '?lang=zh'));
  let v = await settle(p, (x) => x.state === 'waiting-host' || x.error);
  await record(`A-offline-${who}`, p, v);
  if (!ONLY) { assert.equal(v.error, null, `${who} offline: no error page`); assert.equal(v.state, 'waiting-host', `${who} offline: waiting for the computer`); }
  // the computer comes up → the same page goes on to the approval step (the link was never broken)
  fake.setUp(true);
  if (!ONLY) await waitState(p, 'awaiting-approval');
  await p.dispose();
  // expired link
  fake.reset(); fake.setUp(true);
  p = await open(ua, fake.newPairing(web.url + '?lang=zh', -30));
  v = await settle(p, (x) => !!x.error || !!x.pairError);
  await record(`A-expired-${who}`, p, v);
  if (!ONLY) { assert.equal(v.error, null, `${who} expired: no error page`); assert.ok(v.pairError && v.pairError.includes(T.zh.badLink), `${who} expired: ${v.pairError}`); assert.ok(!/加密算法/.test(v.pairError)); }
  await p.dispose();
  // used link: the computer already took this pairing id once
  const link = fake.newPairing(web.url + '?lang=zh');
  const first = await open(ua, link); await waitState(first, 'awaiting-approval'); await first.dispose();
  p = await open(ua, link);
  v = await settle(p, (x) => !!x.error);
  await record(`A-used-${who}`, p, v);
  if (!ONLY) { assert.ok(v.error && v.error.includes(T.zh.pairFail), `${who} used: ${v.error}`); assert.ok(!/加密算法/.test(v.error)); }
  await p.dispose();
}

// ---------------------------------------------------------------- B. no X25519 → per-platform words (zh + en)
for (const lang of ['zh', 'en']) {
  for (const [who, ua, width] of [['iphone16', UA.iphone16, 390], ['huawei', UA.huawei, 390], ['desktop', UA.desktop, 1280]]) {
    fake.reset(); fake.setUp(false);
    const p = await open(ua, fake.newPairing(web.url + '?lang=' + lang), { noX: true, width });
    const v = await settle(p, (x) => !!x.error);
    await record(`B-nocrypto-${who}-${lang}`, p, v);
    if (!ONLY) {
      assert.ok(v.error, `${who} ${lang}: error page`);
      const w = T[lang];
      if (who === 'iphone16') {
        assert.ok(v.error.includes(w.ios) && v.error.includes(w.iosUpdate), `${who} ${lang}: ${v.error}`);
        assert.ok(!/Chrome|Firefox|换最新版|latest Chrome/.test(v.error), `${who} ${lang}: no browser switch on iPhone — ${v.error}`);
      } else if (who === 'huawei') {
        assert.ok(v.error.includes(w.android) && /Chrome/.test(v.error), `${who} ${lang}: ${v.error}`);
        assert.ok(!/Safari/.test(v.error), `${who} ${lang}: no Safari on Android — ${v.error}`);
      } else assert.equal(v.error, w.old, `${who} ${lang}: the original sentence`);
    }
    await p.dispose();
  }
}

// ---------------------------------------------------------------- C. control: iPhone Safari (X25519 there) pairs
fake.reset(); fake.setUp(true);
{
  const p = await open(UA.iphone, fake.newPairing(web.url + '?lang=zh'));
  await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
  await record('C-iphone-pairs', p, await view(p));
  await p.dispose();
}

writeFileSync(join(out, 'results.json'), JSON.stringify({ reportOnly: ONLY, results }, null, 2) + '\n');
await browser.close(); await fake.stop(); await web.stop();
console.log(ONLY ? 'p0313-nocrypto: recorded' : 'p0313-nocrypto: PASS');
