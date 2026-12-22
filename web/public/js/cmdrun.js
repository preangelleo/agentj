import {phoneConfirmation} from './tvremote.js';
// P361 (PROTOCOL §34) · Settings → 紧急修复 → 「Agent J 主机上的命令」: terminal commands on the Agent J host,
// each with ⧉ and 「执行」. Only the names the host lists in `host.run_cmds` (its whitelist, host/agentj/cmdrun.py) are shown;
// The phone sends a NAME, never a command line. Reads complete after a signed cmd_run. Repairs: the host answers passkey_required + the
// challenge → Face ID (started inside the tap of the sheet's button, iOS gesture rule) → the same signed object with `fa` →
// `ctl_pending` → `ctl_res {ok, cmd, code, out, cut?}`. The output is already masked on the computer; it is shown as text
// (textContent), never stored. A phone without a passkey is told so and offered the F20 「设置 Face ID」 — no fallback.
import { signedWriteFa, whyText } from './controls.js';
import { approve as faApprove, canAssert } from './faceid.js';
import { unb64u } from '../proto/wire.js';
import { isReady, whenReady } from './session.js';
import { glyph } from './icons.js';
import { longPress } from './longpress.js';
import { copyable } from './copycode.js';
import { t, onLang } from './t.js';
import { el, mk, toast, toastAction } from './ui.js';
import { pkSheet, paintPk } from './pkassist.js';   // P539: no own passkey here (the sheet) · why the tap failed (the result)
import { usable as termUsable, state as termState } from './termhook.js';   // P408: 「在终端里打开」 only while the terminal is on for this phone

const READ_CMDS = new Set(['doctor', 'version']);
export const CMDS = { doctor: 'doctor', reconnect: 'doctor --reconnect', status: 'status', service_status: 'service status',
  rescue_status: 'rescue status', update_check: 'update check', version: '--version',
  codex_full_access: 'codex-sandbox default', work_root_default: 'config set agent.working_root ~/coding' };
// 0.30.7: owner-only rows — the host runs them in process (codex_full_access: config.toml back to full access + restart,
// Face ID). Never matched from a code block's text (nameOf), never the reply 「执行」 (exec): Settings and the host's typed
// refusal-page button (fullAccess / ownerFix) only. 0311 work_root_default: agent.working_root → the default folder + restart.
export const OWNER_ONLY = new Set(['codex_full_access', 'work_root_default']);
// #555: switch names come only from the host's registry-backed whitelist.
const SWITCH_NAME = /^switch_([a-z][a-z0-9_-]{0,31})$/;
let harnesses = new Map();
const line = (name) => 'agentj ' + CMDS[name];
let H = { setupFaceId() {}, openTerminal() {}, showChat() {} }, names = [], R = null, term = false;   // R: the last run {name, st: run|done|fail, code, out, cut, why}

export function configure(h) { H = { ...H, ...h }; onLang(paint); }
/** settings.js render(): the host block decides which rows exist (an older host: the card stays hidden). */
export const supports = (name) => names.includes(name);
export function render(info) {
  const metadata = info && Array.isArray(info.run_harnesses) ? info.run_harnesses : [];
  harnesses = new Map(metadata.filter((h) => h && typeof h.name === 'string' && SWITCH_NAME.test('switch_' + h.name))
    .map((h) => [h.name, h]));
  const list = info && Array.isArray(info.run_cmds) ? [...new Set(info.run_cmds.filter((n) => {
    if (typeof n !== 'string') return false;
    const match = n.match(SWITCH_NAME);
    if (match) CMDS[n] = 'agent switch ' + match[1] + ' --force';
    return Object.hasOwn(CMDS, n);
  }))] : [];
  names = list; term = termUsable(); paint();
}
function row(name) {
  const li = mk('li', 'rscmd'); li.dataset.cmd = name;
  const main = mk('div', 'rscmdmain'), code = mk('code', '', line(name), 'aj-rescue');
  main.append(copyable(code, { variant: 'inline' }));
  const meta = mk('div', 'rscmdmeta'), note = mk('small', '', SWITCH_NAME.test(name) ? t('p555.switchNote', { name: String(harnesses.get(name.slice(7))?.label || name.slice(7)).slice(0, 64) }) : t('p361.cmd.' + name), 'aj-rescue');
  if (name === 'reconnect') note.append(' · ' + t('p438.recommended'));
  const acts = mk('div', 'rscmdbar rscmdacts', undefined, 'aj-rescue');
  const icon = (cls, label, shape) => {
    const b = mk('button', 'rscmdact ' + cls, undefined, 'aj-rescue'); b.type = 'button';
    b.setAttribute('aria-label', label); b.title = label; b.append(glyph(shape));
    longPress(b, () => toast(label, 4000));
    return b;
  };
  const b = icon('rscmdgo', t('p361.runAria', { cmd: line(name) }), 'run'); b.id = 'rs-cmd-' + name;
  b.disabled = !!(R && R.st === 'run');
  b.addEventListener('click', () => run(name));
  const reason = term ? '' : t(({os:'p417.os',phone:'p417.phone',off:'p567.termOff',notme:'p567.termNotAllowed',
    noweb:'p567.termWebNotAllowed'})[termState()] || 'p567.termUnavailable');
  const o = icon('rscmdterm', t('p408.inTermAria', { cmd: line(name) }) + (reason ? ' · ' + reason : ''), 'terminal');
  o.id = 'rs-cmd-term-' + name;
  o.setAttribute('aria-disabled', String(!term));
  o.addEventListener('click', () => { if (termUsable()) H.openTerminal(line(name)); else toast(reason, 4000); });
  acts.append(b, o); meta.append(note, acts); li.append(main, meta);
  return li;
}
function result() {
  if (!R) return [];
  const head = mk('p', 'rscmdhead', line(R.name)); head.id = 'rs-cmd-head';
  if (R.st === 'ask') return [head];
  if (R.st === 'run') return [head, mk('p', 'rsnow', t('p361.running'))];
  const out = [head];
  const bar = mk('div', 'rscmdstatus');
  const close = mk('button', 'menuicon rscmdclose', '×', 'aj-rescue'); close.type = 'button'; close.id = 'rs-cmd-close';
  close.setAttribute('aria-label', t('p380.closeResult')); close.title = t('p380.closeResult');
  close.addEventListener('click', () => { const name = R.name; R = null; paint(); el('rs-cmd-' + name)?.focus(); });
  if (R.why === 'restored') bar.append(mk('p', 'rsok', t('p392.restored')));   // P393: the 「连不上」 of a tap made offline turns green
  else if (R.fold) bar.append(mk('p', R.code === 0 ? 'rsok' : 'rsmsg rsfail', t(R.code === 0 ? 'p393.sumOk' : 'p393.sumFail', { time: R.hm || '' })));
  else if (Number.isInteger(R.code) && R.code >= 0) bar.append(mk('p', R.code === 0 ? 'rsok' : 'rsmsg rsfail', t(R.code === 0 ? 'p361.ok' : 'p361.fail', { code: R.code })));
  else if (!R.err) bar.append(mk('p', 'rsmsg rsfail', ['busy', 'timeout', 'no_passkey', 'dropped'].includes(R.why) ? t('p361.why.' + R.why) : whyText(R.why) || t('p361.failed')));
  bar.append(close); out.push(bar);
  if (R.err) {                         // P539: the passkey tap failed — why, 再试一次 (the same sheet again), 在本机设置通行密钥
    const pk = mk('div', 'pkassist rscmdpk'); pk.id = 'rs-cmd-pk'; pk.setAttribute('role', 'status');
    const name = R.name;
    paintPk(pk, { fa: R.fa_s, err: R.err, retry: () => run(name) });
    bar.prepend(pk);
  }
  if (R.fold) {                        // P393: Settings opened again — one line; the output stays under 「详情」
    if (!R.out) return out;
    const d = mk('details', 'rsmore'); d.id = 'rs-cmd-log'; d.append(mk('summary', '', t('p332.details'), 'aj-rescue'));
    const pre = mk('pre', 'rsout', R.out, 'aj-rescue'); pre.id = 'rs-cmd-out-text'; pre.setAttribute('data-aj-owner','aj-rescue'); pre.tabIndex = 0; d.append(copyable(pre, { variant: 'block', click: false }));
    out.push(d); return out;
  }
  if (R.out) { const pre = mk('pre', 'rsout', R.out, 'aj-rescue'); pre.id = 'rs-cmd-out-text'; pre.setAttribute('data-aj-owner','aj-rescue'); pre.tabIndex = 0; out.push(copyable(pre, { variant: 'block', click: false })); }
  if (R.cut) out.push(mk('p', 'rsnote', t('p361.cut')));
  if (R.out) out.push(mk('p', 'rsnote', t('p361.masked')));
  return out;
}
export function paint() {
  term = termUsable();
  const box = el('rs-cmds'), ul = el('rs-cmd-list'), res = el('rs-cmd-out');
  if (!box || !ul || !res) return;
  box.hidden = !names.length;
  ul.replaceChildren(...names.map(row));
  res.replaceChildren(...result());
  res.hidden = !R;
}
/** The Face ID step: one sheet; its button starts get() synchronously inside the tap. null = cancelled. */
async function faceId(res) {
  if (typeof res.fa !== 'string' || typeof res.fa_ch !== 'string' || !canAssert()) return Promise.reject(new Error('passkey_failed'));
  const yes = el('confirm-yes');
  let p = null;
  const grab = () => { p = faApprove(unb64u(res.fa_ch), res.fa); p.catch(() => {}); };
  yes.addEventListener('click', grab);
  const ok = await pkSheet(res.fa_s, t('p361.faTitle'), faWords(R.name), t('p361.faYes'));   // P539
  yes.removeEventListener('click', grab);
  if (!ok || !p) return null;
  R.st = 'run'; paint();
  return p;
}
/** The Face ID sheet's words: an owner fix says what it changes (0311: the work folder), a terminal row shows its line. */
function faWords(name) {
  return name === 'work_root_default' ? t('p0311.wr.faText') : OWNER_ONLY.has(name) ? t('p0307.fix.faText') : t('p361.faText', { cmd: line(name) });
}
/** The one place a cmd_run goes out (Settings and #584's code blocks): a NAME, never a command line. */
function send(name, faceId) { return signedWriteFa('cmd_run', { cmd: name }, { t: 'cmd_run', cmd: name }, faceId); }
export async function run(name) {
  // #515b: skill copies update automatically on the host. Never offer or send the retired
  // skill_replace_/skill_keep_ actions, including when an older host returns skill_conflicts.
  if (!Object.hasOwn(CMDS, name) || !names.includes(name) || (R && R.st === 'run')) return;
  if(!READ_CMDS.has(name)&&phoneConfirmation())return;
  R = { name, st: 'ask' };
  if (!isReady()) { R = { name, st: 'fail', why: 'offline', hm: new Date().toTimeString().slice(0, 5) }; return paint(); }
  paint();
  const pending = send(name, faceId);
  // Return immediately so the existing switch progress, introduction and rollback page are visible.
  if (SWITCH_NAME.test(name)) H.showChat();
  const m = await pending;
  if (m.why === 'cancel') { R = null; return paint(); }
  const str = (v) => (typeof v === 'string' ? v.slice(0, 20000) : '');
  // the link dropped while the computer ran it (doctor --reconnect may restart Agent J there): say so, not a bare failure
  if (m.why === 'offline' && R && R.st === 'run') m.why = 'dropped';
  R = { name, st: m.ok ? 'done' : 'fail', code: Number.isInteger(m.code) ? m.code : -1, out: str(m.out), cut: m.cut === true,
    why: m.ok ? '' : String(m.why || ''), hm: new Date().toTimeString().slice(0, 5), err: m.ok ? null : m.err || null, fa_s: m.fa_s || null };
  if (m.why === 'no_passkey' && phoneConfirmation(true)) { paint(); return; }
  if (m.why === 'no_passkey') toastAction(t('p361.why.no_passkey'), t('pkp.setupHere'), () => H.setupFaceId(), 8000);
  paint();
  if (SWITCH_NAME.test(name)) {
    if (!m.ok || R.code !== 0) toast(t('p555.switchFailed', { why: !m.ok ? whyText(R.why) || t('p361.failed') : t('p361.fail', { code: R.code }) }), 8000);
  } else el('rs-cmd-out')?.scrollIntoView({ block: 'nearest' });
}
/** #584: the name of the whitelisted command this exact text is (`agentj doctor --reconnect` → 'reconnect'), or null. Pure. */
export function nameOf(text) {
  const s = String(text || '').trim().replace(/\s+/g, ' ');
  for (const n of Object.keys(CMDS)) if (!SWITCH_NAME.test(n) && !OWNER_ONLY.has(n) && s === line(n)) return n;
  return null;
}
/** #584: a reply code block's 「执行」 for a whitelisted command — the same signed cmd_run as Settings (a NAME, never the
 *  text), its result returned to the caller instead of Settings' box: {ok, code, out, cut, ms, why}. */
export async function exec(name) {
  if (!Object.hasOwn(CMDS, name) || !names.includes(name) || SWITCH_NAME.test(name) || OWNER_ONLY.has(name)) return { ok: false, why: 'shape' };
  return execNamed(name);
}
/** 0.30.7: the refusal page's 「改回全放行并重启」 (repair-actions.js) — the same signed cmd_run + Face ID, by NAME only. */
export async function fullAccess() {
  const name = 'codex_full_access';
  if (!names.includes(name)) return { ok: false, why: 'unsupported' };
  return execNamed(name);
}
/** 0311: a host-typed owner fix by NAME (codex_full_access · work_root_default) — the same signed cmd_run + Face ID. */
export async function ownerFix(name) {
  // QA r1 D1: work_root_default comes only from the host's typed card.fix (a host that has it); the Settings list can lag
  // (60 s) — the host still answers not_offered when nothing needs fixing
  if (!OWNER_ONLY.has(name) || (name !== 'work_root_default' && !names.includes(name))) return { ok: false, why: 'unsupported' };
  return execNamed(name);
}
/** A reply button's 「修复连接」 (actbtn.js): the same signed cmd_run as `exec('reconnect')`, no sheet of our own. The run may
 *  drop this very link; the link coming back afterwards is the result it was asked for. */
export async function reconnectDirect(_value, ui) {
  if (!isReady()) return { state: 'offline' };
  if (!names.includes('reconnect')) return { state: 'unsupported' };
  if (phoneConfirmation()) return { state: 'cancel' };
  return ui.settle(async () => {
    const m = await send('reconnect', ui.faceId);
    return m.why === 'offline' && ui.faceId.sent && await whenReady(RECONNECT_BACK_MS) ? { ok: true } : m;
  });
}
const RECONNECT_BACK_MS = 120000;
async function execNamed(name) {
  if (!READ_CMDS.has(name) && phoneConfirmation()) return { ok: false, why: 'cancel' };
  if (!isReady()) return { ok: false, why: 'offline' };
  const fa = async (res) => {
    if (typeof res.fa !== 'string' || typeof res.fa_ch !== 'string' || !canAssert()) return Promise.reject(new Error('passkey_failed'));
    const yes = el('confirm-yes'); let p = null;
    const grab = () => { p = faApprove(unb64u(res.fa_ch), res.fa); p.catch(() => {}); };
    yes.addEventListener('click', grab);
    const ok = await pkSheet(res.fa_s, t('p361.faTitle'), faWords(name), t('p361.faYes'));
    yes.removeEventListener('click', grab);
    return ok && p ? p : null;
  };
  const m = await send(name, fa);
  const str = (v) => (typeof v === 'string' ? v.slice(0, 20000) : '');
  return { ok: !!m.ok, code: Number.isInteger(m.code) ? m.code : null, out: str(m.out), cut: m.cut === true,
    ms: Number.isInteger(m.ms) ? m.ms : null, why: m.ok ? '' : String(m.why || ''),
    restart: typeof m.restart === 'string' ? m.restart : '', unchanged: m.why === 'unchanged' };
}
/** P393 · settings.js open(): an ended result opens folded to one line (× still closes it). */
export function foldEnded() { if (R && (R.st === 'done' || R.st === 'fail') && !R.fold) { R.fold = true; paint(); } }
/** P393 · app.js onReady: a tap refused because the link was down now says the link is back. */
export function onReady() { if (R && R.st === 'fail' && R.why === 'offline') { R.why = 'restored'; paint(); } }
// tests
export const _debug = () => ({ names: [...names], R: R && { ...R } });
export function _reset() { names = []; R = null; paint(); }
