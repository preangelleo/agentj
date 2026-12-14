// 0.31.18 text-only fixes, real client against the local fake host (no serve, synthetic data only):
//  #18 load card disk row 「繁忙度 98%」 / "busy 98%" beside the unchanged free space,
//  #15 owner SSH confirm review shows `expires` as a local date and time,
//  #16 English command confirm title is not cut at 19 characters; the Chinese card title stays the same,
//  item 5 the email confirm (controls.js signed('host_write') → policy_ready, the shared #confirm sheet) with its 详情 opened on
//  a long request JSON: the JSON scrolls inside, 「确认」 stays whole on the first screen.
// 390 × 844 and 1440 × 900, light / dark. `P0318_BEFORE=<public/ of the base tree>` = shots only into before/.
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { randomBytes, generateKeyPairSync, createHash } from 'node:crypto';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitState, waitFor, evaluate, shoot, sleep, key } from './browser.mjs';
import { approvalEnvelopeDigest, b64u } from '../../protocol/wire.js';
import { elevateChallenge } from '../public/js/faceid.js';

const BEFORE = process.env.P0318_BEFORE || '', CHECK = !BEFORE;
const out = (process.env.P0318_OUT || new URL('../../../reports/qa/vr0318-ui/', import.meta.url).pathname) + (BEFORE ? 'before/' : 'after/');
mkdirSync(out, { recursive: true });
const web = await startWebServer(BEFORE ? { publicDir: BEFORE.replace(/\/?$/, '/') } : {});
web.url = web.url.replace('127.0.0.1', 'localhost');
const fake = await startFakeHost(), B = await launch(), results = [];
const EXPIRES = Math.floor(Date.now() / 1000) + 30 * 86400;
function sshRow(alias, seed) {
  const blob = Buffer.concat([Buffer.from([0, 0, 0, 11]), Buffer.from('ssh-ed25519'), Buffer.from([0, 0, 0, 32]), Buffer.alloc(32, seed)]);
  return { alias, hostname: alias + '.acme-studio.cn', user: 'dev', port: 22, public_key: 'ssh-ed25519 ' + blob.toString('base64'),
    fingerprint: 'SHA256:' + createHash('sha256').update(blob).digest('base64').replace(/=+$/, ''), owner: 'self', peer: '', expires: EXPIRES };
}
async function paired(w, scheme, lang) {
  fake.reset(); fake.st.prefs = { appearance: { theme: scheme, language: lang }, voice: { speak_replies: false } };
  const p = await newPage(B, w, w < 500 ? 844 : 900, scheme, { allow: [web.url, fake.relay + '/'], touch: w < 500 });
  await navigate(p, fake.newPairing(web.url + '?lang=' + lang)); await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
  await evaluate(p, `document.getElementById('phone-env-dismiss')?.click();document.getElementById('confirm-no')?.click();document.getElementById('a2hs-ok')?.click();`);
  await fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
  return p;
}
async function loadCard(w, scheme, lang) {
  const p = await paired(w, scheme, lang);
  try {
    fake.st.res = { cpu: .21, mem: .46, gpu: { pct: .08, name: 'Synthetic GPU' }, disk: { busy: .98, free: .33, free_gb: 334, total_gb: 1000, scope: 'home' }, net: { rx: 820000, tx: 96000 } };
    await evaluate(p, `document.getElementById('loadHit').click()`);
    await waitFor(p, `document.querySelector('#resList [data-k=disk] small').textContent.includes('334')`); await sleep(300);
    const a = await evaluate(p, `(()=>{const li=document.querySelector('#resList [data-k=disk]'),sq=document.querySelector('#loadDlg .sq');return {value:li.querySelector('.v').textContent,sub:li.querySelector('small').textContent,bar:li.querySelector('.resbar i').style.width,overflow:sq.scrollWidth>sq.clientWidth,rowOverflow:li.scrollWidth>li.clientWidth+1};})()`);
    if (CHECK) {
      assert.equal(a.value, lang === 'zh' ? '繁忙度 98%' : 'busy 98%');
      assert.match(a.sub, lang === 'zh' ? /剩余 334 GB（33%）/ : /334 GB free \(33%\)/);
      assert.equal(a.bar, '98%'); assert.equal(a.overflow, false); assert.equal(a.rowOverflow, false);
    }
    writeFileSync(`${out}load-${lang}-${w}-${scheme}.png`, await shoot(p, ''));
    await key(p, 'Escape'); await waitFor(p, `document.getElementById('loadDlg').hidden`);
    results.push({ case: 'load', lang, w, scheme, ...a });
  } finally { await p.dispose(); }
}
async function sshConfirm(w, scheme) {
  const p = await paired(w, scheme, 'zh');
  try {
    const id = randomBytes(16), kp = generateKeyPairSync('ec', { namedCurve: 'P-256' }), cred = id.toString('base64url');
    const rows = [sshRow('studio', 5)];
    const state = () => ({ t: 'owner_hosts_state', scope: { channel: fake.channel, host: 'example-host', seat: 'example-seat' }, rev: 'rev-1', valid: true,
      rows: rows.map(r => ({ ...r, status: 'active', ssh: 'ssh studio', scp: 'scp studio' })), candidates: [] });
    fake.st.onApp = async (c, m, send) => {
      if (m.t === 'owner_hosts_get') { await send({ ...state(), r: m.r }); return true; }
      if (m.t !== 'owner_hosts_set') return false;
      const challenge = await elevateChallenge(fake.channel, c.devId, m.n, 'owner_hosts_set', m.n, createHash('sha256').update('x').digest('hex'));
      await send({ t: 'ctl_res', r: m.r, action: 'owner_hosts_set', ok: false, why: 'passkey_required', fa: cred, fa_s: 'local', fa_ch: b64u(challenge) });
      return true;
    };
    await p.send('WebAuthn.enable', { enableUI: false });
    const { authenticatorId } = await p.send('WebAuthn.addVirtualAuthenticator', { options: { protocol: 'ctap2', transport: 'internal', hasResidentKey: true, hasUserVerification: true, isUserVerified: true, automaticPresenceSimulation: true } });
    await p.send('WebAuthn.addCredential', { authenticatorId, credential: { credentialId: id.toString('base64'), isResidentCredential: true, rpId: 'localhost', privateKey: kp.privateKey.export({ type: 'pkcs8', format: 'der' }).toString('base64'), userHandle: Buffer.from('synthetic-owner').toString('base64'), signCount: 0 } });
    await evaluate(p, `import('./js/settings.js').then(m=>m.open())`);
    const prefs = fake.prefsMsg(); prefs.host.owner_hosts = 1; await fake.send(prefs);
    await waitFor(p, `document.querySelectorAll('#owner-hosts-list .owner-hosts__item').length>=1`);
    await evaluate(p, `document.getElementById('owner-hosts-add').click();for(const[k,v]of Object.entries(${JSON.stringify(sshRow('lab', 6))})){const f=document.getElementById('owner-hosts-'+k);if(f)f.value=v;}document.getElementById('owner-hosts-form').dispatchEvent(new Event('submit',{cancelable:true,bubbles:true}));`);
    await waitFor(p, `document.querySelectorAll('#owner-hosts-drafts input').length===1`);
    await evaluate(p, `document.getElementById('owner-hosts-batch').click()`);
    await waitFor(p, `!document.getElementById('confirm').hidden&&!!document.querySelector('#confirm-text .owner-hosts__review')`); await sleep(250);
    const a = await evaluate(p, `(()=>{const r=document.querySelector('#confirm-text .owner-hosts__review');return {review:r.textContent,overflow:document.documentElement.scrollWidth>innerWidth};})()`);
    const shown = new Date(EXPIRES * 1000).toLocaleString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
    if (CHECK) { assert.ok(!a.review.includes(String(EXPIRES)), a.review); assert.ok(a.review.includes(shown), a.review); assert.equal(a.overflow, false); }
    writeFileSync(`${out}ssh-confirm-zh-${w}-${scheme}.png`, await shoot(p, ''));
    await evaluate(p, `document.getElementById('confirm-no').click()`);
    results.push({ case: 'ssh-confirm', w, scheme, epochShown: a.review.includes(String(EXPIRES)), dateShown: a.review.includes(shown) });
  } finally { await p.dispose(); }
}
async function commandCard(w, scheme, lang) {
  const p = await paired(w, scheme, lang);
  try {
    const owner = lang === 'en' ? 'clean up my old exports' : '清理旧的导出文件';
    await fake.addTurn({ k: 'phone', name: lang === 'en' ? 'You' : '你', text: owner }, lang === 'en' ? 'Found three synthetic export files.' : '找到三个合成导出文件。');
    const id = 'c'.repeat(32), envelope = { v: 2, channel: fake.channel, session: String(fake.st.epoch), request_id: id, revision: 1, nonce: 'synthetic-0318',
      source: { channel: 'phone', verified: true, suspicious: false, text: owner, sender: lang === 'en' ? 'You' : '你', message_id: 1 },
      action: '删除下载文件夹里的三个旧导出文件', action_en: 'Delete 3 old exports in Downloads',
      details: 'rm ~/Downloads/export-1.zip ~/Downloads/export-2.zip ~/Downloads/export-3.zip', effects: ['delete'], plan: null, expires_at: Math.floor(Date.now() / 1000) + 600 };
    const digest = await approvalEnvelopeDigest(envelope);
    await fake.ask({ id, tool: 'Bash', summary: envelope.details, ttl: 600, cat: ['delete'], passkey_required: true, fa_s: 'ready', fa: 'c3ludGhldGlj', pk_kind: 'sandbox',
      fa_ch: b64u(await elevateChallenge(fake.channel, fake.devs.at(-1).id, id, 'sandbox', id, digest)), approval_v: 2, envelope, envelope_sha256: digest, revision: 1, review_state: 'pending' });
    await waitFor(p, `import('./js/snap.js').then(m=>m.S.asks.get('${id}')?.envelope_verified===true)`);
    await waitFor(p, `document.getElementById('sheetTitle').textContent.length>0`); await sleep(300);
    const a = await evaluate(p, `(()=>{const n=document.getElementById('sheetTitle');return {title:n.textContent,clipped:n.scrollWidth>n.clientWidth+1,lines:n.getBoundingClientRect().height/parseFloat(getComputedStyle(n).lineHeight),overflow:document.documentElement.scrollWidth>innerWidth};})()`);
    if (CHECK) {
      assert.equal(a.title, lang === 'en' ? 'Delete 3 old exports in Downloads' : '删除下载文件夹里的三个旧导出文件');
      assert.equal(a.clipped, false, 'title fits its line'); assert.ok(a.lines <= 1.01); assert.equal(a.overflow, false);
    }
    writeFileSync(`${out}command-${lang}-${w}-${scheme}.png`, await shoot(p, ''));
    results.push({ case: 'command', lang, w, scheme, ...a });
  } finally { await p.dispose(); }
}
async function emailConfirm(w, scheme, lang) {
  const p = await paired(w, scheme, lang);
  try {
    const J = JSON.stringify, allow = Array.from({ length: 60 }, (_, i) => `client${i + 1}@acme-studio.cn`);
    const details = 'host_write\n' + J({ kind: 'mail_set', cfg: { address: 'demo@acme-studio.cn', poll_minutes: 5, allow } }, null, 2) + '\nRequest SHA-256: ' + 'a'.repeat(64);
    const summary = lang === 'zh' ? '保存邮件通道设置\n新增 60 个可回复的地址\n轮询间隔：10 分钟 → 5 分钟' : 'Save mail channel settings\nAdd 60 reply-allowed addresses\nPoll every: 10 min → 5 min';
    fake.st.onApp = async (c, m, send) => {
      if (m.t !== 'policy_prepare') return false;
      await send({ t: 'policy_ready', r: m.r, n: 'c'.repeat(32), target: m.target, level: 'uv', summary, details, fa: 'Y3JlZC0x', fa_ch: Buffer.alloc(32, 3).toString('base64url') });
      return true;
    };
    await evaluate(p, `import('./js/session.js').then(s=>{s.peer.mailuv1=true;return true})`);
    await evaluate(p, `import('./js/controls.js').then(c=>{c.signed('host_write',{kind:'mail_set',cfg:{address:'demo@acme-studio.cn'}}).catch(()=>{});return true})`);
    await waitFor(p, `!document.getElementById('confirm').hidden`);
    await evaluate(p, `document.querySelector('#confirm-details summary').click()`);
    await waitFor(p, `document.getElementById('confirm-details').open`); await sleep(400);
    const a = await evaluate(p, `(()=>{const b=document.getElementById('confirm-yes'),n=document.getElementById('confirm-no'),r=b.getBoundingClientRect(),rn=n.getBoundingClientRect(),hit=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2),raw=document.getElementById('confirm-raw');
      const scrolled=[...document.querySelectorAll('*')].some(x=>x.scrollTop>0&&x.contains(b))||scrollY>0;
      return {yesTop:Math.round(r.top),yesBottom:Math.round(r.bottom),noBottom:Math.round(rn.bottom),vh:innerHeight,onTop:!!hit&&(hit===b||b.contains(hit)),scrolled,rawH:Math.round(raw.getBoundingClientRect().height),rawScroll:raw.scrollHeight>raw.clientHeight+1,rawFull:raw.textContent.includes('client60@')&&raw.textContent.includes('Request SHA-256'),overflow:document.documentElement.scrollWidth>innerWidth};})()`);
    if (CHECK) {
      assert.ok(a.yesTop >= 0 && a.yesBottom <= a.vh && a.noBottom <= a.vh && a.onTop && !a.scrolled, 'buttons whole on the first screen ' + JSON.stringify(a));
      assert.equal(a.rawScroll, true, 'the long JSON scrolls inside'); assert.equal(a.rawFull, true, 'nothing dropped from the details'); assert.equal(a.overflow, false);
    }
    writeFileSync(`${out}email-confirm-${lang}-${w}-${scheme}.png`, await shoot(p, ''));
    await evaluate(p, `import('./js/ui.js').then(m=>{m.closeConfirm();return true})`);
    results.push({ case: 'email-confirm', lang, w, scheme, ...a });
  } finally { await p.dispose(); }
}
try {
  for (const w of [390, 1440]) for (const scheme of ['light', 'dark']) {
    for (const lang of ['zh', 'en']) { await loadCard(w, scheme, lang); await commandCard(w, scheme, lang); }
    await sshConfirm(w, scheme);
    for (const lang of ['zh', 'en']) await emailConfirm(w, scheme, lang);
    console.log('PASS p0318', w, scheme);
  }
} finally {
  writeFileSync(out + 'results.json', JSON.stringify({ mode: BEFORE ? 'before' : 'after', rows: results }, null, 2));
  await B.close(); await fake.stop(); await web.stop();
}
console.log(JSON.stringify({ passed: true, cases: results.length, out }));
