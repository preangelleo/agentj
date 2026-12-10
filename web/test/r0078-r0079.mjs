// Paired browser regression. Chromium supplies a real paste event; the iOS viewport scenarios are simulated.
import assert from 'node:assert/strict';
import { generateKeyPairSync, randomBytes } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

import { evaluate, key, launch, navigate, newPage, shoot, sleep, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const baseline = process.env.SECRET_CARD_BASELINE_PUBLIC;
const out = process.env.SECRET_CARD_TEST_OUT ?? join(process.env.OLARES_RUN_OUT || 'reports/qa/r0078-r0079', baseline ? 'before' : 'after');
const ua = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.6 Mobile/15E148 Safari/604.1';
const loginUrl = 'https://claude.ai/oauth/authorize';
const hex = () => randomBytes(16).toString('hex');
const cards = {
  'secret request': { name: 'CALENDAR_CLIENT_KEY', purpose: 'Save the calendar integration key' },
  'AI account sign-in': {
    name: 'CLAUDE_AUTH_CODE', purpose: 'Save the Claude sign-in code',
    auth: { kind: 'claude', url: loginUrl, code: '', round: 1, rounds: 1, expires_at: 0 },
  },
  'mail password': {
    name: 'AGENTJ_MAIL_PASSWORD',
    purpose: 'Paste the mail app password\ncalendar@acmestudio.test\nOpen the mail provider to make an app password.\nIMAP: imap.acmestudio.test\nSMTP: smtp.acmestudio.test',
  },
};
const rows = [
  { width: 390, theme: 'light', lang: 'zh', mode: 'standalone' },
  { width: 390, theme: 'dark', lang: 'en', mode: 'safari' },
  { width: 1440, theme: 'light', lang: 'en', mode: 'desktop' },
  { width: 1440, theme: 'dark', lang: 'zh', mode: 'desktop' },
];
const failures = [];
const web = await startWebServer(baseline ? { publicDir: baseline } : {});
const fake = await startFakeHost();
const browser = await launch();
mkdirSync(out, { recursive: true });
const get = (id) => `document.getElementById('${id}')`;
let checks = 0;
async function check(label, run) {
  checks++;
  try { await run(); console.log(`PASS ${label}`); }
  catch (e) { failures.push(label); console.error(`FAIL ${label}: ${e.message}`); }
}

async function begin(page, fields) {
  const id = hex();
  const card = {
    t: 'elev', kind: 'secret', id, n: hex(),
    epk: generateKeyPairSync('x25519').publicKey.export({ format: 'jwk' }).x,
    ttl: 120, button_only: true, passkey_required: false,
    dest: 'env:/tmp/agentj-calendar#' + fields.name, verify: '', ...fields,
  };
  if (fields.auth) card.auth = { ...fields.auth, expires_at: Math.floor(Date.now() / 1000) + 120 };
  await fake.send(card);
  await waitFor(page, `${get('elev')}?.dataset.popupSystem === 'grow' && !${get('elev')}.hidden`);
  return id;
}
async function finish(page, id) {
  await fake.send({ t: 'elev_done', id, result: 'saved' });
  await waitFor(page, `${get('elev')}.hidden`);
  await evaluate(page, 'window.testVisualViewport?.restore()');
}
async function checkPaste(page, mode, id, screenshot) {
  const field = get('elev-input');
  await evaluate(page, `window.pasteTarget = ${field}; pasteTarget.focus(); pasteTarget.scrollIntoView({ block: 'center' });`);
  if (mode !== 'desktop') {
    await evaluate(page, `(() => {
      window.testVisualViewport.shrink();
      // When Settings or the chat reflows, its reading floor can sit outside the live viewport.
      document.getElementById('stage').getBoundingClientRect = () => ({ top: 70, bottom: 80, left: 0, width: 390, height: 10 });
      document.getElementById('m5h').getBoundingClientRect = () => ({ top: 68, height: 28 });
      document.getElementById('settings').getBoundingClientRect = () => ({ top: 68, bottom: 105, left: 0, width: 390, height: 37 });
      window.dispatchEvent(new Event('resize'));
      // The native edit menu can temporarily move focus. The short viewport still belongs to this card.
      pasteTarget.blur();
      window.testVisualViewport.dispatchEvent(new Event('scroll'));
    })()`);
    const room = await evaluate(page, `new Promise(resolve => requestAnimationFrame(() => resolve(
      document.querySelector('#elev-form').clientHeight)))`);
    writeFileSync(join(out, screenshot), await shoot(page, ''));
    assert.ok(room >= 200, `secret form remains in the live viewport through paste-menu blur (got ${room}px)`);
    await evaluate(page, 'pasteTarget.focus()');
  } else writeFileSync(join(out, screenshot), await shoot(page, ''));
  const text = 'calendar-value-' + randomBytes(6).toString('hex');
  await evaluate(page, `navigator.clipboard.writeText(${JSON.stringify(text)})`);
  await key(page, 'v', { ctrl: true });
  await waitFor(page, `${field}.value.length > 0`);
  assert.ok(await evaluate(page, `(() => {
    const field = ${field}, r = field.getBoundingClientRect(), view = window.visualViewport;
    return field === pasteTarget && document.activeElement === field && field.type === 'password' &&
      field.value === ${JSON.stringify(text)} && r.top >= view.offsetTop - 1 &&
      r.bottom <= view.offsetTop + view.height + 1 &&
      document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2) === field &&
      document.getElementById('input').value === 'Ordinary draft';
  })()`), 'the same masked input stays visible, takes the native paste and leaves the chat draft alone');
  await evaluate(page, `${get('elev-allow')}.click()`);
  for (let i = 0; i < 50 && !fake.log.some(m => m.t === 'elev_answer' && m.id === id); i++) await sleep(50);
  const answer = fake.log.find(m => m.t === 'elev_answer' && m.id === id);
  assert.ok(answer?.ok && answer.ct && answer.sig, 'save still sends a sealed, signed answer');
  assert.ok(!JSON.stringify(fake.log).includes(text), 'the host frames contain no pasted plaintext');
  assert.equal(await evaluate(page, `${field}.value.length`), 0, 'the field clears after sending');
}
async function checkCopy(page, selector, expected, lang, screenshot) {
  const b = `document.querySelector(${JSON.stringify(selector)})`;
  await evaluate(page, `${b}.scrollIntoView({block:'center'});${b}.click()`);
  await waitFor(page, `navigator.clipboard.readText().then(x => x === ${JSON.stringify(expected)})`);
  await sleep(100);
  if (screenshot) writeFileSync(join(out, screenshot), await shoot(page, ''));
  const result = await evaluate(page, `(() => {
    const b = ${b}, buttonBox = b.getBoundingClientRect(), style = getComputedStyle(b);
    const label = b.querySelector('.cc-result');
    const labelBox = label?.getBoundingClientRect();
    return {
      fill: style.backgroundColor, height: buttonBox.height, label: label?.textContent ?? b.textContent,
      aligned: labelBox ? Math.abs((labelBox.top + labelBox.bottom) - (buttonBox.top + buttonBox.bottom)) <= 2 : true,
    };
  })()`);
  assert.ok(['rgb(250, 249, 245)', 'rgb(44, 43, 38)'].includes(result.fill), 'copy control has a solid Lotion or Noir fill');
  assert.ok(result.height >= 44, 'copy control has a full touch target');
  assert.equal(result.label, lang === 'zh' ? '已复制' : 'Copied');
  assert.ok(result.aligned, 'copy feedback stays alongside the control or replaces its label');
}

try {
  for (const { width, theme, lang, mode } of rows) {
    const label = `${width}-${theme}-${mode}`;
    fake.reset();
    fake.st.prefs = { appearance: { language: lang, theme } };
    const page = await newPage(browser, width, 844, theme, {
      ua: mode === 'desktop' ? undefined : ua, touch: mode !== 'desktop', allow: [web.url, fake.relay + '/'],
    });
    try {
      if (mode !== 'desktop') await page.send('Page.addScriptToEvaluateOnNewDocument', {
        source: `(() => {
          Object.defineProperty(navigator, 'standalone', { value: ${mode === 'standalone'} });
          const box = new EventTarget();
          Object.assign(box, {
            height: 844, width: ${width}, offsetTop: 0, offsetLeft: 0, scale: 1,
            shrink() { Object.assign(this, { height: 385, offsetTop: 27 }); this.dispatchEvent(new Event('resize')); },
            restore() { Object.assign(this, { height: 844, offsetTop: 0 }); this.dispatchEvent(new Event('resize')); },
          });
          window.testVisualViewport = box;
          Object.defineProperty(window, 'visualViewport', { configurable: true, get: () => box });
        })()`,
      });
      await navigate(page, fake.newPairing(web.url + '?lang=' + lang));
      await waitState(page, 'awaiting-approval');
      await fake.approve();
      await waitState(page, 'ready');
      await evaluate(page, `${get('phone-env-dismiss')}?.click();${get('a2hs-ok')}?.click();${get('input')}.value = 'Ordinary draft';`);
      for (const [name, fields] of Object.entries(cards)) {
        await evaluate(page, `import('./js/settings.js').then(m => { if (${JSON.stringify(name)} === 'secret request') m.close(); else if (${JSON.stringify(name)} === 'mail password') m.openMail(); else m.openAuth(); })`);
        const id = await begin(page, fields);
        if (fields.auth) {
          await check(`${label} metadata copy`, () => checkCopy(page, '#elev-rows dd.mono .cc-btn', fields.name, lang));
          await check(`${label} sign-in copy`, () => checkCopy(page, '#elev-auth button', loginUrl, lang, `${label}-copy.png`));
        }
        await check(`${label} ${name} paste and save`,
          () => checkPaste(page, mode, id, `${label}-${name.replaceAll(' ', '-')}.png`));
        await finish(page, id);
      }
    } finally { await page.dispose(); }
  }
} finally {
  await browser.close();
  await fake.stop();
  await web.stop();
}
assert.equal(failures.length, 0, `${failures.length}/${checks} failed`);
console.log(`r0078-r0079 ${checks}/${checks} PASS`);
