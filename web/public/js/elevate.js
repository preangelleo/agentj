import { observeSpecial, visible, visibleText } from './card-receipt.js';
import { sudoRows, verificationRows, attachSpecial, canSpecialApprove, decorateSpecial, forgetSpecial, refreshSpecialVisibility } from './approval-special541.js';
import { authOf, paintAuth } from './authcard.js';
import {phoneConfirmation} from './tvremote.js';
// F17 (PROTOCOL §11): the sudo card and the secret card. The Agent asked for an admin password (to run one exact command)
// or for an API key (to be saved on the computer); the human types it here into a masked field. It is sealed to the card's
// one-time host key and signed with this device's approval key, then the field and the bytes are cleared. Nothing of it is
// kept, logged, drafted or shown again — the Agent only ever gets the command's output or a receipt.
import { sendApp, gen, channel, randHex } from './session.js';
import { elevateFields, elevateDigest, elevateMessage, sealValue, controlMessage, sha256hex, b64u, unb64u } from '../proto/wire.js';
import { SVG } from './icons.js';
import { signKey } from './store.js';
import { myDeviceId, myIdSync, approvalReview } from './api.js';
import { t, lang, onLang } from './t.js';
import { mk, executionToast as toast, notify, replyNotice, noUndo } from './ui.js';
import { registerLayer, TOP_RANK } from './layers.js';
import { copyable } from './copycode.js';   // P292
import { paintMailPassword } from './mail-password.js';
import { elevateChallenge, canAssert, approve, forCard } from './faceid.js';
import { offerLocalSetup, paintPk, errName } from './pkassist.js';   // P539: no own passkey here · why a passkey tap failed
import { put as handIn } from './pkhandin.js';
import { paintScope } from './cardplace.js';   // 0.26.9 #472 ②   // P566 (#364): the answer outlives the socket the sheet drops
// P414 (PROTOCOL §37.10 / §37.11, ADR-P414-bang): the computer-password vault on sudo cards — 「用 Face ID 填入电脑密码」 (the
// PRF value sealed with kind `vault`, answer `vault:1`), a typed answer that also remembers it (`pepk`/`pct`, kind `vault_save`,
// signed `save:` tail, M2), 「记住的电脑密码不对了」 after `stale`, and the `vshare` card (another remote asks to use it; 「同意」 =
// Face ID + PRF over this remote's wrap salt, sealed kind `vshare`). PRF eval.second = the host's next salt `vn` (M3).
import { assertPrf, sealPrf, salt32, prfSupport } from './vault.js';
let prfCap = null;
prfSupport().then((v) => { prfCap = v; }, () => {});

const cards = new Map();           // id → card (in arrival order)
const completed = new Set();
let recoveryTimer = 0;
let recoverCards = () => Promise.resolve();
let secretSaved = () => {};
export function configure({ recover, onSecretSaved }) { if (typeof recover === 'function') recoverCards = recover; if (typeof onSecretSaved === 'function') secretSaved = onSecretSaved; }
function recoverRunning() {
  if (recoveryTimer || ![...cards.values()].some(c => c.running)) return;
  recoveryTimer = setTimeout(async () => {
    recoveryTimer = 0;
    // A terminal event may be lost while the page stays foregrounded. Ask for authoritative ids/receipts.
    try { await recoverCards(); } catch { /* a disconnected session retries on the next tick */ }
    recoverRunning();
  }, 15000);
}
let root = null, timer = 0, busy = false, shownId = null, denyArmed = 0;
const MAX_FIELD = 8192;
const ENV_NAME = /^[A-Za-z_][A-Za-z0-9_]{0,127}$/;
let inputScope = 0;

function secretInput(input) {
  Object.assign(input, { type: 'password', autocomplete: 'off', spellcheck: false });
  for (const [k, v] of [['autocapitalize', 'off'], ['autocorrect', 'off'], ['enterkeyhint', 'done']]) input.setAttribute(k, v);
  noUndo(input).addEventListener('input', () => { $('elev-empty').hidden = true; paintButtons(); });
  input.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' || e.isComposing) return;
    e.preventDefault(); e.stopPropagation();
    decide(true);
  });
  return input;
}

function paintExtraFields(names) {
  names?.slice(1).forEach((name, i) => {
    const label = mk('label', 'elev-label', t('elev.secret.label', { name }), 'aj-auth-card', 'dialog');
    const input = secretInput(mk('input', 'elev-input', undefined, 'aj-auth-card', 'dialog'));
    input.id = 'elev-input-' + (i + 2);
    label.htmlFor = input.id;
    $('elev-empty').before(label, input);
  });
}

function build() {
  if (root) return root;
  root = mk('div', 'ajmodal dlgcard elev');
  root.id = 'elev';
  // P142 (A16) → P406 #173: a layer — ESC collapses the card (never a deny: it stays open and the status strip reopens it)
  registerLayer({ element: () => root, open: () => !!root && !root.hidden, rank: TOP_RANK, fallback: () => document.getElementById('input') || document.getElementById('setBtn'),
    close: () => collapse() });
  root.hidden = true;
  root.setAttribute('role', 'dialog');
  root.setAttribute('aria-modal', 'true');
  root.setAttribute('aria-labelledby', 'elev-title');
  const form = mk('form', 'box');
  form.id = 'elev-form'; form.autocomplete = 'off'; form.noValidate = true;
  const node = (tag, id, cls) => { const n = mk(tag, cls, undefined, cls?.split(/\s+/).includes('aj-action') ? 'aj-action' : 'aj-auth-card', 'dialog'); n.id = id; return n; };
  const input = secretInput(node('input', 'elev-input', 'elev-input'));
  const label = node('label', 'elev-label', 'elev-label');
  label.htmlFor = 'elev-input';
  const bad = node('p', 'elev-bad', 'elev-bad');
  bad.hidden = true;
  const empty = node('p', 'elev-empty', 'elev-bad');
  empty.hidden = true;
  // P566 (#354): why the last 保存 / 同意 did not go through, on the card itself (never only a notice behind the card's scrim)
  const err = node('p', 'elev-err', 'elev-bad elev-err'); err.hidden = true; err.setAttribute('role', 'alert');
  // P414: 「用 Face ID 填入电脑密码」 first (the typed field below it is the second way), 「用 Face ID 记住」 under the field
  const vault = node('button', 'elev-vault', 'aj-action aj-action--primary elev-vault'); vault.type = 'button'; vault.hidden = true;
  const stale = node('p', 'elev-stale', 'elev-bad'); stale.hidden = true;
  const saveOpt = node('label', 'elev-save-opt', 'elev-grant-opt elev-save-opt'); saveOpt.hidden = true;
  const saveBox = node('input', 'elev-save-on', 'elev-grant-on'); saveBox.type = 'checkbox';
  saveOpt.append(saveBox, node('span', 'elev-save-text'));
  // 0322 r3 chairman decision: save and decline form an equal-width action pair inside the card.
  // The keyboard's Enter / 完成 key only ever submits.
  const acts = mk('div', 'ajrow confirm-row elev-acts');
  const allow = node('button', 'elev-allow', 'aj-action aj-action--primary'); allow.type = 'submit';
  acts.append(allow);
  const deny = node('button', 'elev-deny', 'aj-action aj-action--quiet elev-deny'); deny.type = 'button';
  acts.append(deny);
  // #116: the 10-minute toggle, off by default, shown only when the host offers it for this exact command format
  const opt = node('label', 'elev-grant-opt', 'elev-grant-opt'); opt.hidden = true;
  const box = node('input', 'elev-grant-on', 'elev-grant-on'); box.type = 'checkbox';
  const optText = mk('span', 'elev-grant-opt-text');
  optText.append(node('span', 'elev-grant-opt-main'), node('small', 'elev-grant-opt-fmt'));
  opt.append(box, optText);
  // P406 #173: 「收起」 (down arrow) at every stage — the card leaves the screen, nothing is declined, the strip brings it back
  const hide = node('button', 'elev-hide', 'elev-hide'); hide.type = 'button';
  hide.append(chevron());
  form.append(hide, node('p', 'elev-kicker', 'elev-kicker'), node('h2', 'elev-title'), node('dl', 'elev-rows', 'elev-rows'), node('section', 'elev-auth', 'elev-auth'), bad, stale, vault, label, input,
    empty, opt, saveOpt, node('p', 'elev-left', 'elev-left'), err, acts);
  // P539: assist remains directly under the existing decision row · 0317: the scope line and the note go under both
  acts.after(node('div', 'elev-pk', 'pkassist'), node('p', 'elev-scope', 'cp-scope'), node('p', 'elev-note', 'elev-note'));
  root.appendChild(form);
  document.body.appendChild(root);
  root.querySelector('#elev-form').addEventListener('submit', (e) => { e.preventDefault(); decide(true); });
  root.querySelector('#elev-deny').addEventListener('click', () => askDeny());
  hide.addEventListener('click', () => collapse());
  root.querySelector('#elev-vault').addEventListener('click', () => decide(true, 'vault'));   // P414
  root.querySelector('#elev-save-on').addEventListener('change', (e) => { $('elev-note').textContent = t(e.target.checked ? 'p414.e.saveNote' : 'elev.sudo.note'); });
  onLang(() => paintErr(cards.get(shownId)));
  onLang(() => { shownId = null; render(); });
  return root;
}
const $ = (id) => root.querySelector('#' + id);
const inputs = () => [...root.querySelectorAll('.elev-input')];
const wipeFields = (fields) => fields.forEach(input => { input.value = ''; });
// Also invalidate any submit that is still waiting to read the form.
function dropFields() {
  inputScope++;
  if (root) wipeFields(inputs());
}
/** The connection dropped: what was typed is gone (0.30.22), and the card that stays says it has to be filled in again. */
export function forgetInput() {
  const c = cards.get(shownId), typed = !!root && inputs().some((i) => i.value);
  dropFields();
  if (typed && c && !c.running && !root.hidden) askField(c);
}
/** The card's own line under the field: which value is missing; without `i` every one of them. */
function askField(c, i) {
  const e = $('elev-empty'), secret = c.kind === 'secret';
  const name = c.names?.[i] || (c.name === 'AGENTJ_MAIL_PASSWORD' ? $('elev-label').textContent : c.name || '');
  e.textContent = t(secret ? 'elev.secret.empty' : 'elev.sudo.empty', { name });
  e.hidden = false;
}
function resetFields() {
  dropFields();
  for (const extra of inputs().slice(1)) {
    extra.previousElementSibling.remove();
    extra.remove();
  }
}

const str = (v, n) => (typeof v === 'string' && v.length <= n ? v : null);
/** A card from the host (§11 `elev`); a re-sent one (wrong password → new nonce and key) replaces the old. */
export function add(m, hostSignsCwd = false) {
  if (typeof m.id !== 'string' || !/^[0-9a-f]{32}$/.test(m.id) || !['sudo', 'secret', 'vshare'].includes(m.kind)) return;
  if (completed.has(m.id)) return;
  if ((m.state !== 'running' && !/^[0-9a-f]{32}$/.test(m.n || '')) || typeof m.epk !== 'string') return;
  let epk;
  try { epk = unb64u(m.epk); } catch { return; }
  if (epk.length !== 32) return;
  const ttl = Number.isInteger(m.ttl) && m.ttl >= 0 && m.ttl <= 600 ? m.ttl : 120;
  const c = { id: m.id, kind: m.kind, n: m.n, epk, passkey_required: m.passkey_required === true, deadline: Date.now() + ttl * 1000, bad: Number.isInteger(m.bad) ? m.bad : 0,
    tries: Number.isInteger(m.tries) ? m.tries : 3 };
  c.cls = typeof m.cls === 'string' ? m.cls : ''; c.why_scope = typeof m.why_scope === 'string' ? m.why_scope : '';   // 0.26.9 #472 ② (optional)
  if (m.kind === 'sudo') {
    c.cmd = str(m.cmd, 2000); c.why = str(m.why, 300); c.effect = str(m.effect ?? '', 300);
    if (c.cmd === null || c.why === null || c.effect === null) return;
    c.hostSignsCwd = hostSignsCwd;
    c.interpreter = m.interpreter === true;
    // P573: a sudo card is a button (passkey_required false); `helper_uv` 1 = the helper's approve-only path still needs Face ID.
    // A host that sends `helper_uv` (0 | 1) speaks this tier; an older one keeps ADR-A163 (Face ID whenever it names our passkey).
    c.tier573 = 'helper_uv' in m; c.helperUv = m.helper_uv === 1 || m.helper_uv === true;
    c.helper = Array.isArray(m.helper) ? m.helper.filter((x) => typeof x === 'string' && x.length <= 64).slice(0, 64) : [];
    // #116 (§11.1): the host's opt-in toggle — program, fixed options, class hash. Off until the owner switches it on.
    const g = m.grant;
    c.grant = !c.interpreter && g && typeof g === 'object' && Number.isInteger(g.secs) && g.secs > 0 && g.secs <= 3600
      && str(g.prog, 64) && str(g.fmt, 400) && /^[0-9a-f]{64}$/.test(g.h || '') ? { secs: g.secs, prog: g.prog, fmt: g.fmt, h: g.h } : null;
    c.v = vaultOf(m.v); c.stale = m.stale === 1 || m.stale === true;   // P414 (§37.10)
  } else if (m.kind === 'vshare') {
    // P414 (§37.11, M4): who asks — its id, passkey credential id, pairing date, flags; all of it inside the signed digest
    // name: the host's label is ≤ 64 code points (an emoji = 2 UTF-16 units here)
    c.dev = str(m.dev, 64); c.name = str(m.name ?? '', 128); c.cred = str(m.cred, 1400);
    c.paired = Number.isInteger(m.paired) && m.paired >= 0 ? m.paired : null;
    c.flags = Array.isArray(m.flags) && m.flags.length <= 4 && m.flags.every((f) => typeof f === 'string' && f.length <= 16 && !f.includes(',')) ? m.flags.slice() : null;
    c.v = vaultOf(m.v);
    if (!c.dev || !c.cred || c.paired === null || !c.flags || c.name === null || !c.v || !c.v.has) return;
  } else {
    c.buttonOnly = m.button_only === true && m.passkey_required === false;
    if (Object.hasOwn(m, 'names')) {
      const names = m.names;
      // The existing signed name binds both the spelling and order of the displayed fields.
      if (!Array.isArray(names) || names.length < 2 || names.length > 8 ||
          names.some(n => typeof n !== 'string' || !ENV_NAME.test(n)) ||
          new Set(names).size !== names.length || names.join(', ') !== m.name || m.auth || m.verify) return;
      c.names = names.slice();
    }
    c.name = c.names ? m.name : str(m.name, 128); c.purpose = str(m.purpose, m.name === 'AGENTJ_MAIL_PASSWORD' ? 2000 : 300); c.dest = str(m.dest, 1100); c.verify = str(m.verify ?? '', 800);
    if (!c.name || c.purpose === null || c.dest === null || c.verify === null) return;
    if (m.auth) { c.auth = authOf(m.auth); if (!c.auth) return; }
  }
  const signed = c.kind === 'sudo' ? c.why : c.kind === 'secret' ? c.purpose : '';
  c.reason = typeof m.reason === 'string' && m.reason.trim() === signed.trim() ? signed.trim() : '';
  attachSpecial(m,c,render);
  // ADR-A163: this device saved a passkey (F20) → 「同意」 needs Face ID. The host names our own credential id; the challenge
  // (card id + this arming's nonce + what is shown) is made now, so the tap can go straight to the system sheet.
  if (m.state !== 'running' && typeof m.fa === 'string' && m.fa.length > 0 && m.fa.length <= 1400) {
    c.fa = m.fa;
    c.fa_s = ['local', 'borrowed', 'unknown'].includes(m.fa_s) ? m.fa_s : null;   // P539: does this remote hold that passkey itself (= pkrules faState, inline: test/p414_contract_phone.mjs runs add() from source)
    (async () => {
      await c.envelopeReady;
      const digest = await elevateDigest(c.kind, elevateFields(c));
      c.faCh = await elevateChallenge(channel(), await myDeviceId(), c.id, c.kind, c.n, digest);
    })().catch(() => { c.faCh = null; });
  }
  c.running = m.state === 'running';
  // P406 (§11.2): the command already runs (a replay after a reconnect) → straight to the strip, never the card
  c.started = c.running && m.phase === 'started';
  if (c.started) c.t0 = Date.now() - (Number.isInteger(m.elapsed) ? m.elapsed : 0) * 1000;
  const old = cards.get(m.id);
  // An incoming chat request belongs below the reply. Settings flows that own the input still open it immediately.
  c.chatInput = old?.chatInput ?? (c.kind === 'secret' && c.approval_v === 2 && !c.auth && !m.request && document.getElementById('settings')?.hidden === true);
  if (c.chatInput) c.collapsed = true;
  if (old) { c.out = old.out || ''; if (old.n === c.n) c.collapsed = old.collapsed; if (old.started && c.started) c.t0 = old.t0; }
  // P566 (#364 / #354): the Agent J host re-sends every open card after a reconnect — the one the Face ID sheet's drop cost.
  // The same arming (same nonce) is the same card: its typed field, its 「正在补交…」 and its reason stay; only a new nonce
  // (for example, a card reopened after a question) replaces the old one.
  const same = !!old && old.n === c.n && !c.running;
  if (same) { c.sending = old.sending; c.err = old.err; c.faErr = old.faErr; c.faHow = old.faHow; c.wantSave = old.wantSave; }
  // P414 (§37.10, host build): the same card re-armed after this remote's 「用 Face ID 填入电脑密码」 with `v.has` 0 and no
  // `stale` = the remembered password did not open with this Face ID (nothing counted); say so above the field
  if (c.kind === 'sudo' && c.v && !c.v.has && !c.stale && old && (old.sentVault || old.vaultMiss)) c.vaultMiss = true;
  cards.set(m.id, c);
  if (c.started && old?.watching && runShown === c.id && panelOpen) watch(c, true);   // a reconnect: ask again (a new session)
  if (old && shownId === m.id && !same) { shownId = null; busy = false; }
  render();
  if (c.kind === 'sudo' && !c.running && m.delivery) {
    observeSpecial(m, () => {
      const active = cards.get(m.id);
      return active?.n === m.n && !active.running && active.review_state !== 'questioned' && active.deadline > Date.now();
    }, () => {
      const active = cards.get(m.id);
      const action = root.querySelector(active?.approval_v === 2 ? '.auth-action541' : '#elev-rows .purpose');
      return shownId === m.id && canSpecialApprove(active) && visibleText($('elev-title')) && visible(action);
    });
  }
}
/** P527: a settings tap owns the visible input, even if an older card was collapsed or waiting. */
export function openSecret(m) {
  add(m);
  const c = cards.get(m.id);
  if (!c || c.kind !== 'secret' || c.name !== m.name) return false;
  for (const other of cards.values()) other.collapsed = other !== c;
  render();
  return shownId === c.id && !root.hidden;
}
/** Repeating a settings tap reopens its existing live card instead of stranding it behind the page. */
export function reopenSecret(name) {
  const c = [...cards.values()].find(c => c.kind === 'secret' && c.name === name && c.deadline > Date.now());
  if (!c) return false;
  for (const other of cards.values()) other.collapsed = other !== c;
  render();
  return shownId === c.id && !root.hidden;
}
/** Reopen a collapsed rescue card from the Settings page that still owns the flow. */
export function reopenAuth() {
  const c = [...cards.values()].find(c => c.auth);
  if (c) { c.collapsed = false; render(); }
}
/** P414 (§37.10): `v` of a sudo / vshare card → {has, vs, vn} (vs / vn = 32-byte salts) or null. Pure. */
export function vaultOf(v) {
  if (!v || typeof v !== 'object') return null;
  const vs = salt32(v.vs);
  return vs ? { has: v.has === 1 || v.has === true, vs, vn: salt32(v.vn) } : null;
}
const SUDO_VERIFICATION = new Set(['passkey_missing', 'passkey_rejected', 'passkey_incomplete', 'vault_unlock_failed',
  'password_rejected', 'saved_password_rejected', 'sudo_authentication']);
const RESULT = { dismissed: 'approval.result.dismissed', verification_failed: 'approval.result.passkey_rejected', done: 'elev.r.done', saved: 'elev.r.saved', denied: 'elev.r.denied', timeout: 'elev.r.timeout', gone: 'elev.r.gone',
  stopped: 'elev.r.stopped', locked: 'elev.r.locked', bad_password: 'elev.r.badPassword', failed: 'elev.r.failed' };
/** 0.30.7 N4b: typed host reasons (approval_special.LiveContextMoved.REASONS) → one clear sentence each. */
export const NEW_TASK = { new_task: 'p0307.secret.newTask', new_task_during_validation: 'p0307.secret.newTaskValidated' };
/** The card ended (§11 `elev_done`). */
export function done(m) {
  forgetSpecial(m.id,m.result);
  if (completed.has(m.id)) return;
  const c = cards.get(m.id);
  completed.add(m.id);
  if (completed.size > 100) completed.delete(completed.values().next().value);
  cards.delete(m.id);
  if (c?.kind === 'secret' && ['saved','done'].includes(m.result)) secretSaved(c.name, m.verify);
  if (shownId === m.id) { shownId = null; busy = false; }
  if (c?.started) {                               // P406: the strip shows the result (+ the masked output tail) a while
    finished = { id: c.id, kind: c.kind, cmd: c.cmd, result: m.result, code: m.code, tail: str(m.tail, 20000) ?? c.out ?? '',
      until: Date.now() + 12000 };
  }
  const verification = c?.kind === 'sudo' && SUDO_VERIFICATION.has(m.why);
  const key = verification && m.result !== 'locked' ? 'approval.result.' + m.why : RESULT[m.result];
  // 0.30.7 N4b: the host refused the write because a new task started between the confirmation and the save
  if (c && m.result === 'unknown' && NEW_TASK[m.why]) notify({ kind: 'error', text: t(NEW_TASK[m.why]), ms: 8000, shape: 'rect' });
  if (key && c) {
    let text = t(key, { code: m.code ?? '' });
    if (m.result === 'done' && Number.isInteger(m.code) && m.code !== 0) text = t('elev.r.doneFail', { code: m.code }) + (typeof m.summary === 'string' && m.summary ? ' ' + m.summary.slice(0,600) : '');
    if (c.name === 'AGENTJ_MAIL_PASSWORD' && m.result === 'saved') text = t('mail.passwordSaved');
    if (c.kind === 'secret' && m.result === 'done') text = t('elev.r.saved');
    if (c.kind === 'vshare' && (m.result === 'saved' || m.result === 'done')) text = t('p414.e.vsDone');   // P414: the host ends it `saved`
    if (m.elsewhere === 1) text = t('p549.elsewhere') + ' ' + text;          // P549 (#314): saved through another card
    if (m.saved === 1 || m.saved === true) text += ' ' + t('p414.e.saved');       // P414 (§37.10): the typed password is remembered
    // 0.26.9 #482: ticked but not remembered (no PRF here, or the host did not keep it) is said, never silent; the no-PRF words name no biometric
    else if (c.kind === 'sudo' && c.wantSave && m.result === 'done') text += ' ' + t(c.wantSave === 'prf' ? 'p0269s.e.noPrfSave' : 'p0269s.e.notSaved');
    if (m.verify === 'ok') text += ' ' + t('elev.r.verifyOk');
    if (m.verify === 'fail') text += ' ' + t('elev.r.verifyFail');
    if (c.kind === 'secret' && m.key_hint === 'short') text += ' ' + t('elev.r.keyShort');   // P163: from the length only
    // P318: a clean save / run is the success format (the mail key: the centred ✓ circle, P256's place); a refusal is error
    const fail = verification || ['denied', 'bad_password', 'failed', 'locked'].includes(m.result) || (m.result === 'done' && Number.isInteger(m.code) && m.code !== 0) || m.verify === 'fail';
    const ok = !fail && (m.result === 'saved' || m.result === 'done') && m.key_hint !== 'short';
    const mailSaved = c.name === 'AGENTJ_MAIL_PASSWORD' && m.result === 'saved';
    notify({ kind: fail ? 'error' : ok ? 'success' : 'info', text, ms: m.key_hint === 'short' ? 8000 : 3600, shape: c.kind === 'secret' && ok ? 'circle' : 'rect' });
  }
  render();
}
/** The computer did not accept this approval's Face ID (§16.1 `elev_refused`): the card stays open, nothing was done. */
export function refused(m) {
  const c = cards.get(m.id);
  if (!c) return;
  c.running = false; c.sending = false;
  // P566 (#354): every refusal says why, on the card and above it (was: Face ID only — the rest were only in host.log)
  const key = REFUSED[m.why] || 'elev.fa.refused';
  setErr(c, key);
  if (shownId === m.id) { busy = false; paintButtons(); paintLeft(c); }
  toast(t(key), 5000, 'error');
  if (m.why === 'late' || m.why === 'gone') done({ id: c.id, result: m.why === 'late' ? 'timeout' : 'gone' });
  // P592 (chairman 0323 ⑥): the host will never accept this card again — close it now (the notice above says why) rather
  // than leave a counting-down, tappable card. `context` has no result line of its own, so no 「已撤回」 notice follows.
  else if (m.why === 'context') done({ id: c.id, result: 'context' });
}
const REFUSED = { passkey: 'elev.fa.refused', late: 'p566.r.late', stale: 'p566.r.clock', replay: 'p566.r.replay', gone: 'p566.r.gone',
  bad_signature: 'p566.r.sig', no_key: 'p566.r.sig', shape: 'p566.r.shape', context: 'p0284.refusal.context' };
/** P566: the card's own reason line (key + vars; null clears it). */
function setErr(c, key, vars) {
  if (!c) return;
  c.err = key ? { key, vars: vars || null } : null;
  if (shownId === c.id) paintErr(c);
}
function paintErr(c) {
  if (!root) return;
  const e = $('elev-err');
  e.hidden = !(c && c.err);
  e.textContent = c && c.err ? t(c.err.key, c.err.vars || undefined) : '';
}
/** P566 (#357, 董事长 10-28 18:4x 「过期了，这个卡就应该自动消失」): at 0 the card goes by itself — never left to be filled in and
 *  refused in silence. The chat keeps the line the Agent J host writes (「这张卡已过期，请让 Agent 重发」); the notice says it now. */
function expire(c) {
  if (!c || !cards.has(c.id) || c.running) return;
  if (root && shownId === c.id) dropFields();
  done({ id: c.id, result: 'timeout' });
  notify({ kind: 'warn', text: t('p566.expired'), ms: 6000, shape: 'rect' });
}
/** Unpair / revoke / a new pairing: forget every card at once. */
export function clear() {
  clearTimeout(recoveryTimer); recoveryTimer = 0;
  grants([]);
  for(const id of cards.keys())forgetSpecial(id);
  completed.clear(); cards.clear(); shownId = null; busy = false; finished = null; panelOpen = false;
  if (runEl) paintRun();
  if (root) { resetFields(); root.hidden = true; }
  clearTimeout(timer);
}
export const openCount = () => cards.size;
export const isOpen = () => !!root && !root.hidden;
export const ids = () => [...cards.keys()];                                                          // P203 (§29.1)
export function prune(gone) { const now = Date.now(); for (const c of [...cards.values()]) if (gone(c.id)) done({ id: c.id, result: c.running ? 'gone' : c.deadline <= now ? 'timeout' : 'gone' }); }
/** Metadata only: execution cannot renew or grant an approval. */
export function progress(m) {
  const c = cards.get(m.id);
  if (!c || m.state !== 'running') return;
  c.running = true; c.sending = false; c.err = null;
  if (m.phase === 'started' && !c.started) {     // P406 (§11.2): the password was accepted and the command runs — the card goes
    c.started = true;
    c.t0 = Date.now() - (Number.isInteger(m.elapsed) ? m.elapsed : 0) * 1000;
    if (shownId === c.id) { shownId = null; busy = false; }
    render();
    return;
  }
  if (shownId === c.id) { busy = true; clearTimeout(timer); paintButtons(); paintLeft(c); }
}
/** P406 (§11.2) `elev_out`: the running command's output, masked on the host; `full` replaces what this page has. */
export function output(m) {
  const c = cards.get(m.id);
  const text = str(m.text, 20000);
  if (!c || text === null) return;
  c.out = ((m.full ? '' : c.out || '') + text).slice(-OUT_KEEP);
  if (runShown === c.id && panelOpen) paintOut(c.out);
}

function row(dl, label, value, cls) {
  if (!value) return;
  dl.appendChild(mk('dt', '', label));
  const dd = mk('dd', cls || '', value);
  dl.appendChild(cls === 'mono' ? copyable(dd, { variant: 'block' }) : dd);   // P292: a command / path / name can be copied (⧉ inside)
}
function render() {
  build();
  const c = [...cards.values()].find((x) => !x.started && !x.collapsed);   // P406: running / collapsed ones live in the strip
  clearTimeout(timer);
  paintRun();
  if (!c) { root.hidden = true; $('elev-auth').replaceChildren(); resetFields(); document.body.dataset.elev = '0'; shownId = null; refreshSpecialVisibility(); return; }
  document.body.dataset.elev = '1';
  if (shownId !== c.id) {
    shownId = c.id; busy = false;
    resetFields();
    root.toggleAttribute('data-multi-secret', !!c.names);
    const sudo = c.kind === 'sudo', vs = c.kind === 'vshare';
    root.toggleAttribute('data-sudo', sudo);
    const nopw = viaHelper(c) || vs;
    root.classList.toggle('nopw', nopw);
    root.classList.toggle('interpreter', !!c.interpreter);
    $('elev-label').hidden = nopw; $('elev-input').hidden = nopw;
    root.classList.toggle('secret', c.kind === 'secret');
    $('elev-kicker').textContent = t(sudo ? 'elev.sudo.kicker' : vs ? 'p414.e.vsKicker' : 'elev.secret.kicker');
    $('elev-title').textContent = sudo ? t('elev.sudo.title') : vs ? t('p414.e.vsTitle', { name: c.name || c.dev }) : t('elev.secret.title', { name: c.name });
    paintScope($('elev-scope'), c, t);   // 0.26.9 #472 ②: the card's class + why the task scope does not cover it
    paintAuth($('elev-auth'), c.auth);
    const dl = $('elev-rows'); dl.replaceChildren();
    if (vs) {   // P414 (§37.11, M4): the requesting remote, as the digest covers it
      row(dl, t('p414.e.vsDev'), c.dev, 'mono');
      row(dl, t('p414.e.vsCred'), c.cred.length > 16 ? c.cred.slice(0, 16) + '…' : c.cred, 'mono');
      row(dl, t('p414.e.vsPaired'), c.paired ? new Date(c.paired * 1000).toLocaleDateString(lang() === 'en' ? 'en' : 'zh-CN') : t('p414.e.vsUnknown'));
      const fl = c.flags.filter((f) => f === 'web' || f === 'account').map((f) => t('p414.e.flag.' + f));
      row(dl, t('p414.e.vsKind'), fl.length ? fl.join(' · ') : t('p414.e.flag.app'));
    } else if (sudo) {
      // P339 (backlog #44 ④): what it is for comes first and largest, right under the title; the command after it
      row(dl, t('elev.sudo.why') + ' · ' + t('elev.agentClaim'), c.why, 'purpose');
      row(dl, t('elev.sudo.cmd'), c.cmd, 'mono');
      const {cwd, effect} = sudoRows(c.effect, c.hostSignsCwd);
      row(dl, t('p0320.cwd'), cwd, 'mono');
      row(dl, t('elev.sudo.effect') + ' · ' + t('elev.agentClaim'), effect);
    } else {
      row(dl, t('elev.secret.name'), c.name, 'mono');
      row(dl, t('elev.secret.purpose'), c.purpose);
      row(dl, t('elev.secret.dest'), c.dest, 'mono');
      const {request, warning} = verificationRows(c.verify);
      row(dl, t('elev.secret.verify'), request, 'mono');
      if (warning) dl.append(mk('dd', 'verify-warning', warning));
    }
    row(dl, t('p572.label'), c.reason.length > 400 ? t('p572.longReason') : c.reason || t('p572.noReason'));
    $('elev-label').textContent = t(sudo || vs ? 'elev.sudo.label' : 'elev.secret.label', { name: c.names?.[0] || c.name || '' });
    paintExtraFields(c.names);
    const mail = paintMailPassword(c, $('elev-label'), $('elev-input'), $('elev-rows'));
    if (mail) { $('elev-title').textContent = c.purpose.split('\n')[0]; $('elev-kicker').textContent = t('mail.key'); }
    $('elev-input').setAttribute('aria-label', $('elev-label').textContent);
    $('elev-note').textContent = vs ? t('p414.e.vsNote') : (c.interpreter ? t('elev.interpreter') + ' ' : '') + t(nopw ? 'elev.sudo.noteHelper' : sudo ? 'elev.sudo.note' : c.names ? 'elev.secret.multiNote' : 'elev.secret.note');
    // P414 (§37.10): 「用 Face ID 填入电脑密码」 when this remote holds the vault (the field stays as the second way); else, when
    // it could hold it, 「用 Face ID 记住」 (on by default); `stale` says the remembered one stopped working
    const useV = useVault(c);
    $('elev-vault').hidden = !useV;
    $('elev-vault').textContent = t('p414.e.use');
    // 0.26.9 #482 (chairman: 以后只刷 Face ID): no field and no 同意 beside it; a Face ID that cannot open it (vaultMiss) or a
    // `stale` re-arm (has 0) brings the field back
    if (!nopw) { $('elev-label').hidden = useV; $('elev-input').hidden = useV; }
    $('elev-allow').hidden = useV;
    $('elev-allow').classList.toggle('aj-action--primary', !useV);
    if (useV) $('elev-label').textContent = t('p414.e.orType');
    const save = offerSave(c);
    $('elev-save-opt').hidden = !save; $('elev-save-on').checked = save;
    if (useV) $('elev-note').textContent = t('p414.e.useNote');
    else if (save) $('elev-note').textContent = t('p414.e.saveNote');   // 「只用这一次，不保存」 is not true when it remembers
    $('elev-save-text').textContent = t('p414.e.save');
    $('elev-stale').hidden = !(sudo && (c.stale || c.vaultMiss));
    $('elev-stale').textContent = c.stale ? t('p414.e.stale') : c.vaultMiss ? t('p414.e.noPrf') : '';
    const offer = sudo && !nopw && c.grant;   // #116: off by default on every card shown
    $('elev-grant-opt').hidden = !offer; $('elev-grant-on').checked = false;
    if (offer) {
      $('elev-grant-opt-main').textContent = t('elevGrant.toggle', { n: Math.round(c.grant.secs / 60), prog: c.grant.prog });
      $('elev-grant-opt-fmt').textContent = t('elevGrant.toggleFmt', { fmt: c.grant.fmt });
    }
    if (mail) $('elev-note').textContent = t('mail.sealNote');
    denyArmed = 0;
    $('elev-empty').hidden = true;
    $('elev-deny').textContent = t(sudo || vs ? 'elev.deny' : 'elev.secret.cancel');
    $('elev-allow').textContent = vs ? t('p414.e.vsAllow') : t(nopw ? 'elev.sudo.allowHelper' : sudo ? 'elev.sudo.allow' : 'elev.secret.allow');
    $('elev-hide').setAttribute('aria-label', t('r.sheet.fold')); $('elev-hide').title = t('p406.sudo.hide');
    root.hidden = false;
    if (!nopw && !useV) setTimeout(() => { try { $('elev-input').focus({ preventScroll: true }); } catch { /* old browsers */ } }, 60);
    else if (document.querySelector('.gdlg:not([hidden])')) setTimeout(() => $('elev-allow')?.focus({ preventScroll: true }), 60);   // P549 (#316)
  }
  const bad = $('elev-bad');
  bad.hidden = !c.bad;
  bad.textContent = c.bad ? t('elev.sudo.bad', { n: c.tries }) : '';
  paintButtons();
  paintLeft(c);
  paintPkFor(c);
  paintErr(c);
  decorateSpecial(root,c,{title:$('elev-title'),metadata:[$('elev-scope'),$('elev-rows'),$('elev-note')],allow:useVault(c)?$('elev-vault'):$('elev-allow'),deny:$('elev-deny'),repaint:render,fold:collapse});
}
/** P539: under 「同意」 — the quiet line when this remote has no passkey of its own, or why the last tap failed + 再试一次. */
function paintPkFor(c) {
  if (!root) return;
  paintPk($('elev-pk'), c && c.fa && !c.running ? { fa: c.fa_s, err: c.faErr || null, retry: () => decide(true, c.faHow) } : {});
}
/** P414: this remote holds the vault for its passkey (M5: `prf` wraps only) and the card asks for a typed password. */
const useVault = (c) => c.kind === 'sudo' && !!c.v && c.v.has && !!c.fa && !viaHelper(c) && !c.vaultMiss;
/** P414: it could remember a typed one (a passkey; the browser does not say it lacks PRF). */
const offerSave = (c) => c.kind === 'sudo' && !!c.v && !c.v.has && !!c.fa && !viaHelper(c) && prfCap !== false;
/** The computer's admin helper accepts this phone's signature: 同意 alone, no password (elevate_helper on the host). */
const viaHelper = (c) => c.kind === 'sudo' && !c.interpreter && !c.bad && c.helper && c.helper.length > 0 && c.helper.includes(myIdSync());
function paintButtons() {
  if (!root) return;
  const c = cards.get(shownId);
  const v = $('elev-input').value;
  const pending = busy || !!c?.running || !!c?.sending;
  if (c) $('elev-allow').textContent = c.running ? t('p392.executing') : c.kind === 'vshare' ? t('p414.e.vsAllow') : t(viaHelper(c) ? 'elev.sudo.allowHelper' : c.kind === 'sudo' ? 'elev.sudo.allow' : 'elev.secret.allow');
  $('elev-allow').disabled = pending || !c || (!viaHelper(c) && !c.names && v.length > MAX_FIELD);   // empty: enabled, says what is missing
  $('elev-deny').disabled = pending;
  for (const input of inputs()) input.disabled = pending;
  $('elev-grant-on').disabled = pending;
  $('elev-vault').disabled = pending; $('elev-save-on').disabled = pending;   // P414
}
function paintLeft(c) {
  if (c.running) { recoverRunning(); $('elev-left').textContent = t('p392.executing'); return; }
  const deadline = c.auth ? Math.min(c.deadline, c.auth.expires_at * 1000) : c.deadline;
  const left = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
  $('elev-left').textContent = left > 0 ? t('elev.left', { n: left }) : t('elev.timeUp');
  if (c.deadline <= Date.now() && !c.sending) { expire(c); return; }   // P566 (#357): a card at 0 goes — it never stays to be filled in
  if (c.auth) {
    $('elev-left').textContent += ' · ' + t('ar.round', { n: c.auth.round, max: c.auth.rounds });
    for (const n of $('elev-auth').querySelectorAll('a,button')) { if (!left) { n.removeAttribute('href'); n.setAttribute('aria-disabled','true'); if (n.tagName === 'BUTTON') n.disabled = true; } }
  }
  if (left > 0) timer = setTimeout(() => { if (cards.get(c.id) === c) paintLeft(c); }, 1000);
}

/** 「不提供」 on a secret card needs a second tap within 4 s (the label asks 「确定不提供？」); sudo's 拒绝 is one tap. */
function askDeny() {
  const c = cards.get(shownId);
  if (!c || busy || c.running) return;
  if (c.kind === 'secret' && c.approval_v!==2 && Date.now() > denyArmed) {
    denyArmed = Date.now() + 4000;
    $('elev-deny').textContent = t('elev.secret.cancelSure');
    setTimeout(() => { if (Date.now() >= denyArmed && cards.get(shownId) === c) { denyArmed = 0; $('elev-deny').textContent = t('elev.secret.cancel'); } }, 4100);
    return;
  }
  denyArmed = 0;
  decide(false);
}

/** `how` (P414): 'vault' = 「用 Face ID 填入电脑密码」 (no field). A `vshare` card's 「同意」 is the same Face ID + PRF. */
async function decide(ok, how) {
  let c = cards.get(shownId);
  if (!c || ok && !canSpecialApprove(c)) return;
  // P566 (#354, elevate.js:413): a tap while the last one is still under way says so (was: nothing at all)
  if (busy || c.running || c.sending) { toast(t(c.sending ? 'p566.handing' : 'p566.busy'), 3000); return; }
  if (Date.now() >= c.deadline) { expire(c); return; }   // P566 (#357): never sent to be refused in silence
  setErr(c, null);
  const fields = inputs();
  const scope = inputScope;
  const currentForm = () => scope === inputScope && shownId === c.id && cards.get(c.id)?.n === c.n;
  const nopw = viaHelper(c);
  const vaultUse = ok && (c.kind === 'vshare' || (how === 'vault' && useVault(c)));   // P414: the PRF value instead of a typed one
  const typed = ok && !nopw && !vaultUse && c.kind !== 'vshare';
  const secret = c.kind === 'secret';
  const emptyField = typed ? fields.findIndex(i => !(secret ? i.value.trim() : i.value)) : -1;
  if (emptyField !== -1) {   // An empty field only focuses it; never send false.
    askField(c, emptyField);
    try { fields[emptyField].focus({ preventScroll: !c.names }); } catch { /* old browsers */ }
    return;
  }
  const g = gen();
  if (!g) { setErr(c, 'elev.net'); toast(t('elev.net'), 3000); return; }
  const ch0 = channel();   // P566 (#363): the computer this card came from — channel() is null in a drop-reconnect gap
  // ADR-A163: Face ID first, straight from the tap (before any await). Cancel / failure → nothing sent, the card stays.
  // P414: the same assertion carries the PRF — over the wrap salt (+ the next salt) to use the vault, over `vs` to remember a
  // typed password (「用 Face ID 记住」 ticked).
  const save = typed && c.kind === 'sudo' && offerSave(c) && $('elev-save-on').checked;
  let fa = null, prf = null;
  if (ok && c.passkey_required && !c.fa) { setErr(c, 'ask.passkeyRequired'); toast(t('ask.passkeyRequired'), 6000); return; }
  // 0.26.9 #482: `save` needs the assertion — the PRF over `vs` IS what remembers the password (P573 dropped it: no pct, ever)
  const needFa = vaultUse || save || (c.tier573 ? c.passkey_required || (nopw && c.helperUv) : !c.buttonOnly && !!c.fa);   // P573: password + 同意 = one tap
  if (ok && needFa) {
    if (offerLocalSetup(c.fa_s)) return;
    if (!canAssert() && phoneConfirmation()) return;
    if (!canAssert() || !c.fa) { setErr(c, 'elev.fa.none'); toast(t('elev.fa.none'), 5000); return; }
    if (!c.faCh) { setErr(c, 'elev.fail'); toast(t('elev.fail'), 3000); return; }
    busy = true; paintButtons();
    forCard(c.faCh, 'elev:' + c.id);
    let faErr = null;
    try {
      if (vaultUse || save) { const r = await assertPrf(c.faCh, c.fa, c.v.vs, vaultUse ? c.v.vn : null); fa = r.fa; prf = r.prf; }
      else fa = await approve(c.faCh, c.fa);
    } catch (e) { if (e?.name === 'CardEnded') return; fa = null; faErr = errName(e); }
    // P566 (#364): the sheet may have cost the socket and the Agent J host re-sent the card meanwhile (a new object, the same
    // arming): go on with it. Gone, or re-armed (a new nonce the assertion does not cover): say so, nothing sent.
    const now = cards.get(c.id), same = !!now && now.n === c.n;
    if (!fa || !same) {
      prf?.fill(0);
      if (!fa && same && now.kind === 'sudo' && now.envelope_verified === true && now.envelope.close_intent === true) {
        const cancelled = await approvalReview(now, 'verify_failed');
        if (cancelled.ok || !cards.has(now.id)) {
          busy = false; paintButtons();
          return;
        }
      }
      busy = false; paintButtons();
      if (!fa && now) { now.faErr = faErr || 'Error'; now.faHow = how; paintPkFor(now); toast(t('elev.fa.cancel'), 3000); }
      else if (now) { setErr(now, 'p566.rearmed'); toast(t('p566.rearmed'), 5000, 'error'); }
      else toast(t('p566.r.gone'), 5000, 'error');
      return;
    }
    c = now;
    if (c.faErr) { c.faErr = null; paintPkFor(c); }
    if (vaultUse && !prf) {   // this authenticator gave no PRF: nothing sent, the typed field is the way
      busy = false; paintButtons();
      toast(t(c.kind === 'vshare' ? 'p414.e.vsNoPrf' : 'p414.e.noPrf'), 5000);
      if (c.kind === 'sudo') { c.vaultMiss = true; shownId = null; render(); }   // #482: the field comes back (it was hidden)
      return;
    }
  }
  if (typed && !currentForm()) {
    prf?.fill(0);
    if (shownId === c.id) { busy = false; paintButtons(); setErr(c, 'p566.notSent'); }   // the drop wiped the field while the sheet was up: never silent
    return;
  }
  busy = true; paintButtons();
  let value = null, tooLarge = false;
  try {
    const sk = await signKey();
    if (!sk) { busy = false; paintButtons(); setErr(c, 'elev.noSign'); toast(t('elev.noSign'), 3600); return; }
    const ch = ch0, dev = await myDeviceId();
    const digest = await elevateDigest(c.kind, elevateFields(c));
    if (typed && (!currentForm() || fields.some(i => !(secret ? i.value.trim() : i.value)))) {
      if (shownId === c.id) { busy = false; paintButtons(); setErr(c, 'p566.notSent'); }
      return;
    }
    const ts = Date.now();
    const m = { t: 'elev_answer', id: c.id, ok, n: c.n, ts };
    let ctSha = null, saveSha = null;
    const grant = ok && !nopw && c.grant && $('elev-grant-on').checked ? c.grant.h : null;   // #116: only when switched on
    if (vaultUse) {
      // §37.10 / §37.11: the PRF value (prf1, or prf1 ‖ prf2 with the next salt) sealed kind `vault` / `vshare`; zeroed
      const s = await sealPrf(c.epk, prf, ch, dev, c.id, c.kind === 'vshare' ? 'vshare' : 'vault', c.n, digest);
      prf = null;
      m.epk = b64u(s.epk); m.ct = b64u(s.ct); ctSha = s.ctSha;
      if (c.kind === 'sudo') m.vault = 1;
    } else if (typed) {
      value = new TextEncoder().encode(c.names
        ? JSON.stringify(fields.map(i => i.value.trim()))
        : secret ? fields[0].value.trim() : fields[0].value);
      if (c.names && value.length > MAX_FIELD) {
        tooLarge = true;
        busy = false; paintButtons(); setErr(c, 'elev.secret.multiTooLarge');
        return;
      }
      if (c.names) m.values_v = 2;
      wipeFields(fields);
      const s = await sealValue(c.epk, value, ch, dev, c.id, c.kind, c.n, digest);
      value.fill(0);
      m.epk = b64u(s.epk); m.ct = b64u(s.ct); ctSha = s.ctSha;
      if (prf) {   // M2: 「用 Face ID 记住」 — bound to this answer (AAD digest|sha256(ct)) and signed (save:<sha256(pct)>)
        const p2 = await sealPrf(c.epk, prf, ch, dev, c.id, 'vault_save', c.n, digest + '|' + ctSha);
        prf = null;
        m.pepk = b64u(p2.epk); m.pct = b64u(p2.ct); saveSha = await sha256hex(p2.ct);
      }
    }
    if (currentForm()) wipeFields(fields);
    const sig = new Uint8Array(await crypto.subtle.sign({ name: 'Ed25519' }, sk.priv, elevateMessage(ch, dev, c.id, c.kind, ok ? 'allow' : 'deny', c.n, ts, digest, ctSha, grant, saveSha)));
    m.sig = b64u(sig);
    if (fa) m.fa = fa;
    if (grant) m.grant = grant;   // #116: inside the signature too — the audit proves the owner chose it
    // P566 (#364): on this connection, or on the first one after the drop the Face ID sheet caused (「正在补交…」 on the card);
    // again after a reconnect that swallowed its answer, while this arming is open. The host checks it all as before.
    const id = c.id, n = c.n;
    if (save) c.wantSave = m.pct ? 'host' : 'prf';
    if (save && !m.pct) prfCap = false;   // #482: this device gives no PRF — no box (and no extra Face ID) on later cards   // #482: ticked — done() says it when this did not end remembered
    c.sending = true; paintButtons();
    const sent = await handIn('elev:' + id, { send: (g2) => sendApp(m, g2), until: c.deadline, ch,
      live: () => { const x = cards.get(id); return !!x && x.n === n && !completed.has(id); },
      waiting: () => { const x = cards.get(id); if (x) { x.sending = true; setErr(x, 'p566.handing'); } } });
    c = cards.get(id) || c;
    if (!sent) { c.sending = false; throw new Error(Date.now() >= c.deadline ? 'late' : 'offline'); }
    if (c.err && c.err.key === 'p566.handing') setErr(c, null);
    if (m.vault) c.sentVault = true;   // P414: a re-armed copy without `stale` then means this Face ID did not open it
    if (ok) {
      c.running = true;
      if (shownId === c.id) { clearTimeout(timer); paintButtons(); paintLeft(c); }
    }
    toast(t(!ok ? 'elev.sent.deny' : c.kind === 'vshare' ? 'p414.e.vsSent' : c.kind === 'sudo' ? 'elev.sent.sudo' : 'elev.sent.secret'), 2600);
  } catch (e) {
    if (shownId === c.id) busy = false;
    c.sending = false;
    const key = !cards.has(c.id) ? null : e && e.message === 'late' ? 'p566.r.late' : e && e.message === 'offline' ? 'p566.notSent' : 'elev.fail';
    if (key) { setErr(c, key); paintButtons(); toast(t(key), 5000, 'error'); if (key === 'p566.r.late') expire(c); }
  } finally {
    if (value) value.fill(0);
    prf?.fill(0);
    if (!tooLarge && currentForm()) wipeFields(fields);
  }
}

// #116 (PROTOCOL §11.1): the host's 10-minute same-class approvals. One quiet bar while any is active, with
// 「收回授权」; a command that ran under it is announced (the chat keeps the host's own record).
let grantList = [], grantBar = null, grantTimer = 0;
function bar() {
  if (grantBar) return grantBar;
  grantBar = mk('div', 'elev-grant'); grantBar.id = 'elev-grant'; grantBar.hidden = true;
  grantBar.setAttribute('role', 'status');
  const text = mk('span', 'elev-grant-text'); text.id = 'elev-grant-text';
  const btn = mk('button', 'aj-action aj-action--quiet elev-grant-revoke', undefined, 'aj-action'); btn.id = 'elev-grant-revoke'; btn.type = 'button';
  btn.addEventListener('click', () => revokeAll());
  grantBar.append(text, btn);
  replyNotice(grantBar);
  onLang(() => paintGrants());
  return grantBar;
}
function paintGrants() {
  clearTimeout(grantTimer);
  const now = Date.now();
  grantList = grantList.filter((x) => x.until > now);
  const b = bar();
  if (!grantList.length) { b.hidden = true; return; }
  const left = Math.max(...grantList.map((x) => x.until)) - now;
  const names = [...new Set(grantList.map((x) => x.exe))].join(', ');
  b.querySelector('#elev-grant-text').textContent = t('elevGrant.active', { exe: names, n: Math.max(1, Math.ceil(left / 60000)) });
  b.querySelector('#elev-grant-revoke').textContent = t('elevGrant.revoke');
  b.hidden = false;
  grantTimer = setTimeout(paintGrants, Math.min(15000, left + 50));
}
/** `elev_grants`: the whole current list (an empty list hides the bar). */
export function grants(m) {
  const items = Array.isArray(m) ? m : Array.isArray(m?.items) ? m.items : [];
  const now = Date.now();
  grantList = items.filter((x) => x && typeof x.g === 'string' && /^[0-9a-f]{16}$/.test(x.g) && typeof x.exe === 'string' && x.exe.length <= 128
    && Number.isInteger(x.left) && x.left > 0 && x.left <= 3600).map((x) => ({ g: x.g, exe: x.exe, until: now + x.left * 1000 }));
  if (grantBar || grantList.length) paintGrants();
}
export const grantIds = () => grantList.map((x) => x.g);
async function revokeAll() {
  const g = gen();
  if (!g) { toast(t('elev.net'), 3000); return; }
  try {
    await sendApp({ t: 'elev_revoke' }, g);
    grants([]);
    toast(t('elevGrant.revoked'), 3600);
  } catch { toast(t('elev.fail'), 3000); }
}
/** `elev_auto`: audit-only execution under an existing approval (#562), never an owner action. */
export function auto(m) {
  if (typeof m?.id !== 'string' || !/^[0-9a-f]{32}$/.test(m.id) || completed.has(m.id) || typeof m.exe !== 'string') return;
  completed.add(m.id);
  if (completed.size > 100) completed.delete(completed.values().next().value);
  // Keep completion deduplication; successes and failures stay in the host's record.
  // A new request requiring owner action arrives separately as an `elev` card.
}

// P406 #173 (PROTOCOL §11.2): collapse never declines. A collapsed card, a command that runs and a just-finished result live in
// one status strip above the composer: tap → the card again (asking / checking) or the masked output (running / finished);
// 「停止」 (two taps) sends a signed `elev_stop`; the result stays a while with its output tail.
const OUT_KEEP = 16000;
let runEl = null, runShown = null, panelOpen = false, finished = null, runTimer = 0, stopArmed = 0;
function chevron() {
  const v = document.createElementNS(SVG, 'svg');
  v.setAttribute('viewBox', '0 0 24 24'); v.setAttribute('aria-hidden', 'true'); v.setAttribute('fill', 'none');
  v.setAttribute('stroke', 'currentColor'); v.setAttribute('stroke-width', '2'); v.setAttribute('stroke-linecap', 'round');
  v.setAttribute('stroke-linejoin', 'round');
  const p = document.createElementNS(SVG, 'path'); p.setAttribute('d', 'm6 9 6 6 6-6'); v.appendChild(p);
  return v;
}
function collapse() {
  const c = cards.get(shownId);
  if (!c) return;
  c.collapsed = true;
  try { document.activeElement?.blur?.(); } catch { /* old browsers */ }
  render();
  toast(t('p406.sudo.collapsed'), 3000);
}
function runBar() {
  if (runEl) return runEl;
  runEl = mk('div', 'elev-run'); runEl.id = 'elev-run'; runEl.hidden = true;
  runEl.setAttribute('role', 'status');
  const panel = mk('div', 'elev-run-panel'); panel.id = 'elev-run-panel'; panel.hidden = true;
  const out = mk('pre', 'elev-run-out'); out.id = 'elev-run-out'; out.setAttribute('data-aj-owner','aj-recovery'); out.tabIndex = 0;
  const note = mk('p', 'elev-run-note'); note.id = 'elev-run-note';
  panel.append(copyable(out, { variant: 'block', click: false }), note);   // P292: the masked output can be copied (⧉)
  const row = mk('div', 'elev-run-row');
  const main = mk('button', 'elev-run-main', undefined, 'aj-recovery'); main.id = 'elev-run-main'; main.type = 'button';
  const text = mk('span', 'elev-run-text'); text.id = 'elev-run-text';
  const ch = mk('span', 'elev-run-ch'); ch.append(chevron());
  main.append(mk('span', 'elev-run-dot'), text, ch);
  const stop = mk('button', 'aj-action aj-action--quiet elev-run-stop', undefined, 'aj-action'); stop.id = 'elev-run-stop'; stop.type = 'button';
  const x = mk('button', 'aj-action aj-action--quiet elev-run-x', undefined, 'aj-action'); x.id = 'elev-run-x'; x.type = 'button';
  row.append(main, stop, x);
  runEl.append(panel, row);
  main.addEventListener('click', () => tapRun());
  stop.addEventListener('click', () => stopRun());
  x.addEventListener('click', () => { finished = null; panelOpen = false; paintRun(); });
  replyNotice(runEl);
  // the open output panel is a layer: ESC / Back folds it (the command keeps running)
  registerLayer({ element: () => runEl, open: () => !!runEl && !runEl.hidden && panelOpen, rank: 54, trap: false,
    fallback: () => document.getElementById('input'), close: () => fold() });
  onLang(() => paintRun());
  return runEl;
}
const clock = (ms) => { const s = Math.max(0, Math.floor(ms / 1000)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };
function resultText(f) {
  if (f.result === 'done') return Number.isInteger(f.code) && f.code !== 0 ? t('p406.sudo.doneFail', { code: f.code }) : t('p479.sudo.done', { code: f.code ?? '—' });
  return t({ stopped: 'p406.sudo.stopped', timeout: 'p406.sudo.timeout' }[f.result] || 'p406.sudo.failed');
}
function paintOut(text) {
  const out = runEl.querySelector('#elev-run-out');
  const end = out.scrollHeight - out.scrollTop - out.clientHeight < 24;
  out.textContent = text || t('p406.sudo.noOutput');
  if (end) out.scrollTop = out.scrollHeight;
}
function paintRun() {
  const b = runBar();
  clearTimeout(runTimer);
  const list = [...cards.values()].filter((c) => c.started || c.collapsed && (c.approval_v !== 2 || c.chatInput && c.review_state === 'pending'));
  const it = list.find((c) => c.collapsed && !c.running) || list.find((c) => c.started) || list[0] || null;
  const fin = !it && finished && (panelOpen && runShown === finished.id || Date.now() < finished.until) ? finished : null;
  if (!it && !fin) { b.hidden = true; panelOpen = false; runShown = null; document.body.dataset.elevrun = '0'; return; }
  const id = it ? it.id : fin.id;
  if (runShown !== id) { panelOpen = false; stopArmed = 0; }
  runShown = id;
  const state = it ? (it.started ? (it.stopping ? 'stopping' : 'running') : it.running ? 'verify' : 'ask') : 'done';
  b.dataset.state = state;
  if (fin) b.dataset.ok = fin.result === 'done' && fin.code === 0 ? '1' : '0'; else delete b.dataset.ok;
  let text = state === 'ask' ? t(it.kind === 'sudo' ? 'p406.sudo.waiting' : 'p406.secret.waiting')
    : state === 'verify' ? t('p406.sudo.verifying')
    : state === 'running' ? t('p406.sudo.running', { time: clock(Date.now() - (it.t0 || Date.now())) })
    : state === 'stopping' ? t('p406.sudo.stopping') : resultText(fin);
  if (list.length > 1) text += ' ' + t('p406.sudo.more', { n: list.length - 1 });
  b.querySelector('#elev-run-text').textContent = text;
  const main = b.querySelector('#elev-run-main');
  // P406 F1: output only after this phone asked for it (signed elev_watch); a result nobody watched has no tail to show
  const outputs = state === 'running' || state === 'stopping' || (state === 'done' && !!fin.tail);
  main.setAttribute('aria-expanded', outputs && panelOpen ? 'true' : 'false');
  main.setAttribute('aria-label', text + ' · ' + t(outputs ? 'p406.sudo.expand' : 'p406.sudo.open'));
  const stop = b.querySelector('#elev-run-stop');
  stop.hidden = !(state === 'running' || state === 'stopping') || it.kind !== 'sudo';
  stop.disabled = state === 'stopping';
  stop.textContent = Date.now() < stopArmed ? t('p406.sudo.stopSure') : t('p406.sudo.stop');
  const x = b.querySelector('#elev-run-x');
  x.hidden = state !== 'done'; x.textContent = t('p406.sudo.dismiss');
  const panel = b.querySelector('#elev-run-panel');
  panel.hidden = !(outputs && panelOpen);
  b.classList.toggle('open', !panel.hidden);
  b.querySelector('.elev-run-ch').hidden = !outputs && state === 'done';
  if (!panel.hidden) {
    paintOut(it ? it.out : fin.tail);
    b.querySelector('#elev-run-note').textContent = ((it || fin).cmd ? (it || fin).cmd + ' · ' : '') + t('p406.sudo.masked');
  }
  b.hidden = false;
  document.body.dataset.elevrun = '1';
  if (state === 'running' || state === 'stopping' || state === 'verify') recoverRunning();   // P392: a lost elev_done is re-read
  if (state === 'running' || state === 'stopping') runTimer = setTimeout(paintRun, 1000);
  else if (state === 'done' && !panelOpen) runTimer = setTimeout(paintRun, Math.max(50, finished.until - Date.now() + 20));
}
function tapRun() {
  const c = cards.get(runShown);
  if (c && !c.started) { c.collapsed = false; render(); return; }   // the card again, exactly as it was (nothing was declined)
  if (!c && !(finished && finished.tail)) return;
  if (panelOpen) return fold();
  panelOpen = true;
  if (c) watch(c, true);
  paintRun();
}
function fold() {
  panelOpen = false;
  const c = cards.get(runShown);
  if (c?.watching) watch(c, false);
  if (finished) finished.until = Date.now() + 4000;
  paintRun();
}
/** P406 F1 (§11.2): ask the host for this command's masked output (on) or stop it (off) — a signed `elev_watch`. */
async function watch(c, on) {
  c.watching = on;
  try { await sendApp(await signedCtl('elev_watch', { id: c.id, on }, { t: 'elev_watch', id: c.id, on })); }
  catch { if (on) { c.watching = false; toast(t('elev.fail'), 3000); } }
}
async function signedCtl(action, target, extra) {
  const g = gen(), sk = await signKey();
  if (!g) throw new Error('offline');
  if (!sk) throw new Error('no_key');
  const n = randHex(16), ts = Date.now();
  const msg = await controlMessage(channel(), await myDeviceId(), action, n, ts, target);
  return { ...extra, n, ts, sig: b64u(new Uint8Array(await crypto.subtle.sign({ name: 'Ed25519' }, sk.priv, msg))) };
}
async function stopRun() {
  const c = cards.get(runShown);
  if (!c || !c.started || c.stopping || c.kind !== 'sudo') return;
  if (Date.now() >= stopArmed) { stopArmed = Date.now() + 4000; paintRun(); setTimeout(() => { if (Date.now() >= stopArmed) paintRun(); }, 4100); return; }
  stopArmed = 0;
  const g = gen();
  if (!g) { toast(t('elev.net'), 3000); return; }
  const sk = await signKey();
  if (!sk) { toast(t('elev.noSign'), 3600); return; }
  try {
    const n = randHex(16), ts = Date.now();
    const msg = await controlMessage(channel(), await myDeviceId(), 'elev_stop', n, ts, { id: c.id });
    const sig = b64u(new Uint8Array(await crypto.subtle.sign({ name: 'Ed25519' }, sk.priv, msg)));
    await sendApp({ t: 'elev_stop', id: c.id, n, ts, sig }, g);
    c.stopping = true;
    paintRun();
    toast(t('p406.sudo.stopSent'), 2600);
  } catch { toast(t('elev.fail'), 3000); }
}
