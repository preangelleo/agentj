// A secret field that the page empties by script must stay empty: the browser keeps the typed text in its undo history, so undo + redo
// could write a password or a one-time code back, also into the same field when a later card reuses it.
// Real phone page + local fake host, real keys, Chromium and WebKit. Every value is made up.
//   node web/test/secret-undo.mjs
// env: SECRET_UNDO_PUBLIC=<dir> another public/ (the tree before the fix → the red run) · SECRET_UNDO_ENGINE=chromium|webkit
//      SECRET_UNDO_ONLY=a,b surfaces · AJ_PLAYWRIGHT_MODULE=<dir>
import assert from 'node:assert/strict';
import { resolve } from 'node:path';
import { generateKeyPairSync, randomBytes } from 'node:crypto';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { b64u } from '../../protocol/wire.js';
import { retryWebkitKeygen } from './webkit-keygen.mjs';
import { engines, launchEngine, staysEmpty, ordinaryUndo, typeInto, pasteInto, retype, recorder } from './secret-undo-kit.mjs';

const hex = (n) => randomBytes(n).toString('hex'), now = () => Math.floor(Date.now() / 1000);
const epk = () => generateKeyPairSync('x25519').publicKey.export({ format: 'jwk' }).x;
const PIXEL = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQImWP4z8DwHwAFgAI/ScLbtAAAAABJRU5ErkJggg==';
const only = (process.env.SECRET_UNDO_ONLY || '').split(',').filter(Boolean);
const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*', ...(process.env.SECRET_UNDO_PUBLIC ? { publicDir: resolve(process.env.SECRET_UNDO_PUBLIC) + '/' } : {}) });
const fake = await startFakeHost(), HOME = web.url.replace('127.0.0.1', 'localhost');
const R = recorder();

const mod = (p, file, fn, arg) => p.evaluate(`import('./js/${file}').then(m => (${fn})(m, ${JSON.stringify(arg ?? null)})).then(() => true)`);
const click = async (p, sel) => { const n = p.locator(sel); await n.waitFor({ state: 'visible', timeout: 10000 }); await n.evaluate((b) => b.click()); };
const ready = (p, sel) => p.locator(sel).and(p.locator(':enabled')).waitFor({ state: 'visible', timeout: 10000 });
const emptied = (p, sel) => p.waitForFunction((s) => document.querySelector(s)?.value === '', sel, { timeout: 10000 });

// Each surface: open() shows the field, clear() makes the page empty it the way it does for the owner, again() brings the field back
// for the next request. `answered(m)` = what the page sent for the typed text.
const loginCard = (gid) => ({ t: 'elev', kind: 'login', id: hex(16), n: hex(16), epk: epk(), ttl: 120, tries: 3, fa: b64u(randomBytes(16)), ...(gid ? { assist_gid: gid, term: gid.slice(0, 16) } : {}) });
const SURFACES = {
  'secret-card': () => ({ sel: '#elev-input',
    open: (p) => fake.send({ t: 'elev', id: hex(16), n: hex(16), kind: 'secret', name: 'FAKE_QA_VALUE', purpose: 'QA', dest: 'file:/tmp/fake', verify: '', epk: epk(), ttl: 120, button_only: true, passkey_required: false }),
    clear: (p) => mod(p, 'elevate.js', 'm => m.forgetInput()'),
    async again(p) { await mod(p, 'elevate.js', 'm => m.clear()'); await this.open(p); } }),
  'terminal-password': () => {
    const H = { fa: b64u(randomBytes(16)), n: 0 };
    fake.st.onApp = async (c, m, send) => {
      if (m.t === 'term_open' && !m.sig) { await send({ t: 'ctl_res', r: m.r, action: 'term_open', ok: false, why: 'passkey_required', n: hex(16), fa: H.fa, fa_ch: b64u(randomBytes(32)), salt: b64u(randomBytes(32)), epk: epk() }); return true; }
      if (m.t === 'term_open') { H.r = m.r; await send({ t: 'ctl_pending', r: m.r, action: 'term_open', timeout_ms: 180000 }); await send({ ...loginCard(), fa: H.fa, term: m.r }); return true; }
      if (m.t === 'elev_answer') { H.n++; if (m.ok) await send({ ...loginCard(), fa: H.fa, term: H.r, bad: H.n, tries: 3 - H.n }); return true; }   // wrong → asks again
      return /^term_/.test(m.t);
    };
    return { sel: '#term-sh-pw', reused: true,
      async open(p) {
        await mod(p, 'settings.js', 'm => m.open()');
        fake.st.terminal = { mobile: true, resume: true, prefill: true, kind: 'phone', on: true, os: true, me: false, web_ok: true, sudo: null, minutes: 15, idle_s: 300, open: false, modes: ['line', 'pty'] };
        await fake.send(fake.prefsMsg()); await p.waitForTimeout(300); await mod(p, 'settings.js', 'm => m.render()');
        await click(p, '#set-term-enable');
        await p.waitForFunction(() => document.getElementById('term-sheetwrap')?.dataset.kind === 'intro' && !document.getElementById('term-sh-yes').disabled, null, { timeout: 10000 });
        await click(p, '#term-sh-yes'); await ready(p, '#term-sh-pw'); await p.waitForTimeout(300);
      },
      // a real submit: the field is emptied, the host says the password was wrong, the same field asks again
      async clear(p) { const n = H.n; await click(p, '#term-sh-yes'); await emptied(p, this.sel); await p.waitForFunction(() => !document.getElementById('term-sh-bad').hidden, null, { timeout: 10000 }); assert.equal(H.n, n + 1, 'submitted once'); await p.waitForTimeout(200); },
      again: async () => {} };
  },
  'assist-login': () => {
    const gid = hex(16);
    const card = (p) => mod(p, 'assist-terminal.js', 'async (m, a) => { await m.onElev(a); }', loginCard(gid));
    return { sel: '#ast-login-password',
      async open(p) { await mod(p, 'assist-terminal.js', 'm => m.onState({scope:"terminal",active:true,id:' + JSON.stringify(gid) + ',until:Date.now()+600000})'); await card(p); },
      async clear(p) { await click(p, '#ast-close'); await emptied(p, this.sel); await mod(p, 'assist-terminal.js', 'm => m.onEvent({gid:' + JSON.stringify(gid) + ',event:{t:"term_ready",id:"qa"}})'); await card(p); await ready(p, this.sel); },
      again: card };
  },
  'wechat-code': () => {
    const sent = []; fake.st.onApp = async (c, m) => { if (m.t !== 'wechat') return false; if (m.op === 'verify') sent.push(m.code); return true; };
    const show = (p) => mod(p, 'wechat.js', 'm => { m.show(); m.route({t:"wechat_state",bound:false,qr:{id:"qa",img:"' + PIXEL + '",status:"need_verifycode"}}); }');
    return { sel: '#wc-code', typed: '80315726', open: show,
      async clear(p, secret) { await click(p, '#wc-verify'); await emptied(p, this.sel); for (let i = 0; i < 50 && !sent.length; i++) await p.waitForTimeout(100); assert.equal(sent.pop(), secret, 'submitted as typed'); },
      async again(p) { await click(p, '#wc-close'); await show(p); } };
  },
  'passkey-pairing-password': () => ({ sel: '#pkp input[type=password]',
    // the request runs out while its card is still on screen: the page empties the field and leaves the card
    async open(p) { this.exp = now() + 6; await mod(p, 'pkpeer.js', '(m, a) => m.onAsk(a)', { id: hex(16), code: '123456', needs_setup: true, bootstrap: true, fa_ch: 'YQ', name: 'QA', exp: this.exp, epk: epk(), n: 'n', digest: 'd' }); },
    async clear(p) { await p.waitForTimeout(Math.max(0, this.exp * 1000 - Date.now()) + 50); await p.evaluate(() => { window.__qaPkp = document.querySelector('#pkp input[type=password]'); }); await click(p, '#pkp-bootstrap'); await emptied(p, this.sel); },
    async again(p) { await p.evaluate(() => import('./js/pkpeer.js').then((m) => m._reset())); await this.open(p); } }),
  'remote-pairing-code': () => {
    fake.remotes({ limit: 10, items: [{ id: 'ME', name: 'QA', me: true }], link: 'https://example.invalid/' });
    const add = async (p) => { await click(p, '#rm-add'); await p.locator('#rm-addbox').waitFor({ state: 'visible' }); await fake.remotePending('fixture2update01', 'QA two'); };
    return { sel: '#rm-code', typed: '803157', other: '#input',
      async open(p) { await mod(p, 'settings.js', 'm => m.open("remotes")'); await add(p); },
      async clear(p) { await click(p, '#rm-deny'); await emptied(p, this.sel); await p.waitForFunction(() => !document.getElementById('rm-add').disabled); await add(p); await ready(p, this.sel); },
      again: async () => {} };
  },
  'newsletter-code': () => {
    fake.st.onApp = async (c, m, send) => { if (!['news_get', 'news_email'].includes(m.t)) return false; await send({ t: 'news_res', r: m.r, ok: true, on: false, need_email: true }); return true; };
    const resend = async (p) => { await mod(p, 'news.js', 'm => m._rewind(61000)'); await click(p, '#set-news-resend'); await emptied(p, '#set-news-code'); await p.waitForFunction(() => document.activeElement?.id === 'set-news-code'); };
    return { sel: '#set-news-code', typed: '803157', other: '#set-asr-model',
      async open(p) { await mod(p, 'settings.js', 'm => m.open()'); await p.locator('#set-news-email').waitFor({ state: 'visible' }); await p.locator('#set-news-email').fill('sample@example.invalid'); await click(p, '#set-news-send'); },
      clear: resend, again: async () => {} };
  },
  'help-card-answer': () => {
    let id; const send = () => fake.send({ t: 'help_card', id: (id = hex(16)), n: hex(16), kind: 'screen', reply: 'text', ttl: 600, mime: 'image/png', img: PIXEL });
    return { sel: '#hlp-input', typed: '80315726', open: send,
      async clear(p) { await fake.send({ t: 'help_end', id, result: 'done' }); await p.locator('#hlp').waitFor({ state: 'hidden' }); await send(); await emptied(p, this.sel); await ready(p, this.sel); },
      again: async () => {} };
  },
  'relogin-code': () => {
    const codes = [];
    fake.st.onApp = async (c, m, send) => { if (m.t !== 'auth_rescue') return false;
      if (m.action === 'code') codes.push(m.code);
      await send({ t: 'auth_rescue', r: m.r, view: { agent: 'claude', step: 'url', url: 'https://example.invalid/authorize', paste: true, ...(m.action === 'code' ? { again: 'bad_code' } : {}) } }); return true; };
    return { sel: '#lgs-code', replaced: true,
      open: (p) => mod(p, 'loginsheet.js', 'm => m.open("claude")'),
      async clear(p, secret) { await click(p, '#lgs-submit'); await p.locator('#lgs-host.lgs-fail').waitFor({ state: 'visible', timeout: 10000 }); assert.equal(codes.pop(), secret, 'submitted as typed'); assert.equal(await p.locator('#lgs-code').inputValue(), ''); },
      again: async () => {} };
  },
  // the link holds the one-time pairing key; a pairing that ends brings the same box back
  'pairing-link': () => ({ sel: '#pair-link', open: async () => {},
    async clear(p) {
      await click(p, '#pair-go'); await emptied(p, this.sel);
      await p.waitForFunction(() => window.__ajState === 'awaiting-approval', null, { timeout: 20000 });
      fake.kick(); await click(p, '#retry'); await ready(p, this.sel);
    },
    again: async () => {}, get typed() { return fake.newPairing(HOME); }, get next() { return fake.newPairing(HOME); } }),
};

function pageScript() {
  // no platform authenticator in these browsers: a stand-in that answers with the asked credential
  const ab = (s) => new TextEncoder().encode(s).buffer;
  if (!navigator.credentials) Object.defineProperty(navigator, 'credentials', { configurable: true, value: {} });
  if (!window.PublicKeyCredential) window.PublicKeyCredential = function PublicKeyCredential() {};
  navigator.credentials.get = (o) => Promise.resolve({ rawId: o.publicKey.allowCredentials?.[0]?.id || ab('qa'), type: 'public-key',
    response: { clientDataJSON: ab('{}'), authenticatorData: ab('a'.repeat(37)), signature: ab('sig'), userHandle: null } });
}
async function open(B, engine, { pair = true } = {}) {
  fake.reset(); fake.setUp(true); fake.st.prefs = { appearance: { language: 'en', theme: 'light' } }; fake.st.terminal = null; fake.st.onApp = null;
  const ctx = await B.newContext({ viewport: { width: 1440, height: 960 }, serviceWorkers: 'block' });
  await ctx.route(/^https?:/, (r) => (new URL(r.request().url()).origin === new URL(HOME).origin ? r.continue() : r.abort()));
  await ctx.addInitScript(pageScript);
  if (engine === 'webkit') await retryWebkitKeygen(ctx);
  const p = await ctx.newPage();
  if (!pair) { await p.goto(HOME + '?lang=en'); return p; }
  await p.goto(fake.newPairing(HOME + '?lang=en'));
  await p.waitForFunction(() => window.__ajState === 'awaiting-approval', null, { timeout: 20000 });
  await fake.approve();
  await p.waitForFunction(() => window.__ajState === 'ready', null, { timeout: 20000 });
  await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
  await p.evaluate(() => { document.getElementById('phone-env-dismiss')?.click(); if (!document.getElementById('a2hs')?.hidden) document.getElementById('a2hs-ok')?.click(); });
  return p;
}
const SECRET = 'fake-Secret-7Q', NEXT = 'other-Value-9Z';

for (const [engine, type] of engines) {
  const B = await launchEngine(type);
  try {
    for (const [name, make] of Object.entries(SURFACES)) {
      if (only.length && !only.includes(name)) continue;
      const p = await open(B, engine, { pair: name !== 'pairing-link' }), tag = `${engine} ${name}: `;
      try {
        const s = make(), opts = { native: s.replaced }, secret = s.typed || SECRET, next = s.next || (s.typed ? [...secret].reverse().join('') : NEXT);
        const field = p.locator(s.sel), other = p.locator(s.other || '#input');
        await R.check(tag + 'typing, deleting and pasting work', async () => {
          await s.open(p); await ready(p, s.sel); await typeInto(p, field, secret, opts); await pasteInto(p, field, secret); await retype(p, field, secret, opts);
        });
        await R.check(tag + 'emptied by the page, undo and redo do not bring it back', async () => {
          await s.clear(p, secret); assert.equal(await field.inputValue(), ''); await staysEmpty(p, secret, field, other);
        });
        await R.check(tag + 'the next use of the field does not bring back the earlier value', async () => {
          await s.again(p); await ready(p, s.sel);
          assert.equal(await field.inputValue(), ''); await staysEmpty(p, secret, field, other);
          await typeInto(p, field, next, opts); await s.clear(p, next);
          await staysEmpty(p, secret, field, other); await staysEmpty(p, next, field, other);
        });
      } finally { await p.context().close(); }
    }
    if (!only.length || only.includes('ordinary')) {
      const p = await open(B, engine);
      try {
        await R.check(`${engine} message box: undo and redo still work after a secret was typed and emptied`, async () => {
          const s = SURFACES['secret-card'](), field = p.locator(s.sel), box = p.locator('#input');
          await box.focus(); await p.keyboard.type('plain words');
          await s.open(p); await ready(p, s.sel); await typeInto(p, field, SECRET); await s.clear(p); await staysEmpty(p, SECRET, field);
          await mod(p, 'elevate.js', 'm => m.clear()'); await p.locator('#elev').waitFor({ state: 'hidden' });
          await ordinaryUndo(p, box, 'plain words');
        });
      } finally { await p.context().close(); }
    }
  } finally { await B.close(); }
}
await fake.stop(); await web.stop();
R.end();
