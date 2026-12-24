import { REMOTE_NAMES, renderRemoteNames } from './remote-names.js';
import {watchSettings} from './text-editor.js';
import * as heartbeatPrompt from './heartbeat-prompt.js';
import { keysSet } from './api.js';
import { menu as harnessMenu } from './api.js';
import { renderHarnessCommands } from './harness-commands.js';
import { ASR_KEYS, renderAsr, bindAsr } from './asr-settings.js';
import { copyButton } from './copycode.js';
import * as ttsSettings from './tts-settings.js';
// F13 · P171 · Settings (the top-right gear, `s`, ⌘, / Ctrl+,): ONE full-screen page for everything — the ≡ menu is gone and
// its rows live here, grouped in section cards (wide screens: side navigation + cards in columns; narrow: one column).
// Sub-pages: the iPhone Add-to-Home-Screen guide and 遥控器管理 (js/remotes.js). Works on every view but the camera.
// Host-side values go through `pref_set` → `pref_res` → the normal `preferences` broadcast (PROTOCOL §10, contract C6 /
// F14): optional risk warnings and session mode are phone-editable too. Reply size is phone-local.
// PR1: nothing here leaves the page except inside the Noise session (pref_set / push_off), and no customer text is shown.
import { longPress } from './longpress.js';
import VERSION from '../version.js';
import { RelayMD } from './md.js';
import { t, fillText, onLang } from './t.js';
import { el, noticeSheet, notify, confirmSheet, toast, toastAction } from './ui.js';
import { ask1, channel, done, gen, isReady, peer, randHex, request, sendApp } from './session.js';
import * as push from './push.js';
import * as sfx from './sfx.js';
import * as cues from './cues.js';   // P575: one switch per state / all-done sound (phone-local)
import * as shotclip from './shotclip.js';
import * as remotes from './remotes.js';
import * as mail from './mail.js';
import * as wechat from './wechat.js';
import * as authrescue from './authrescue.js';   // P258
import * as accounts from './accounts.js';       // #427: Settings → AI 账号
import * as contacts from './contacts.js';
import * as ctmanage from './ctmanage.js';   // P207 §3: Settings → 通讯录
import * as imsg from './imessage.js';      // P274: Settings → iMessage 助手 (Mac hosts only)
import * as webhooks from './webhooks.js';   // P366: Settings → Webhook
import { signedWriteFa, whyText } from './controls.js';
import { approve as faApprove, canAssert } from './faceid.js';
import { unb64u } from '../proto/wire.js';   // P336: approval level / goal without cards = signed approval_set
import * as toolsort from './toolsort.js';   // P340: Settings → 输入框按钮顺序 (drag / hold-drag / tap / ← →)
import * as toolorder from './toolorder.js';
import * as forwarding from './forward-choice.js';   // P554
import * as jcards from './jcards.js';   // P360: Settings → Cards (official cards default off + the owner's own)
import * as rescue from './rescue.js';     // P393: fold ended 紧急修复 results when Settings opens again
import * as cmdrun from './cmdrun.js';     // P361: 紧急修复 → Agent J 主机上的命令 (「执行」)
import * as termhook from './termhook.js'; // P408: 安全 → 网页终端 (row only; the page loads on first open)
import * as vaultrow from './vaultrow.js'; // P414 (§37.9): 安全 → 电脑密码
import * as pagefind from './pagefind.js';   // P363 (#70): in-place find on a Settings sub-page
import * as ntf from './notify.js';      // P365: Settings → 自动化消息 (`agentj notify`)
import * as localFiles from './local-files.js';
import * as news from './news.js';         // P374: 账号和帮助 → 「Daily AI News」 (news_get / news_set → news_res)
import { preauthItems, paintPreauth, pkSheet, failNotice, scrollToPkRow, automationGrantItems, paintAutomationGrants } from './pkassist.js';   // P539: 安全 → 「免问的动作」
import { resolve as resolveLoc, inlineable } from './setloc.js';   // 0389: Settings locators (go / inline)
import * as seatxfer from './seatxfer.js';   // P547: Agent 与遥控器 → 转移席位到另一台 Agent J 主机

let H = { agentName: () => 'Agent J', paired: () => false, connected: () => false, unpair: () => {}, reload: () => location.reload(),
  view: () => document.body.dataset.view, forget: () => {} };
let prefs = null;                                    // the last `preferences` value from the host (null = none yet / older host)
let hostInfo = null;                                 // its `host` block (host ≥ 0.15: version, settable keys, paired phones)
let noPrefSet = false;                               // the host never answered a pref_set → show commands
let prefFail = null;                                 // P302: why the last setPref returned false (old / fail / offline + text)
let sub = 'main';                                    // 'main' | 'ios' | 'remotes' | 'mail' | 'contacts' | 'imessage' | 'notify'

// ---------------------------------------------------------------- reply text size (phone-local)
const CHAN = 'Telegram';
export const FONT_STEPS = [0.8, 0.9, 1, 1.1, 1.25, 1.4, 1.6];
const FONT_KEY = 'aj.fontScale';
let fontAt = FONT_STEPS.indexOf(1);
try { const v = Number(localStorage.getItem(FONT_KEY)); const i = FONT_STEPS.indexOf(v); if (i >= 0) fontAt = i; } catch { /* blocked storage: default */ }
function applyFont() { document.documentElement.style.setProperty('--rs', String(FONT_STEPS[fontAt])); }
applyFont();
export function fontScale() { return FONT_STEPS[fontAt]; }
export function setFontStep(i) {
  fontAt = Math.min(FONT_STEPS.length - 1, Math.max(0, i));
  applyFont();
  try { localStorage.setItem(FONT_KEY, String(FONT_STEPS[fontAt])); } catch { /* blocked storage: this visit only */ }
  renderFont();
}
// #538c: a second tab for this seat can change the preference. Re-read only that seat's key;
// never write from a storage event (and never consume another seat or the legacy root's event).
addEventListener('storage', e => {
  if (e.key !== FONT_KEY + (window.AJSeat?.id ? '@' + window.AJSeat.id : '')) return;
  let v; try { v = Number(localStorage.getItem(FONT_KEY)); } catch { return; }
  const i = FONT_STEPS.indexOf(v);
  fontAt = i >= 0 ? i : FONT_STEPS.indexOf(1);
  applyFont(); renderFont();
});
// P157: Jev layer-2 threshold, 0.50–0.95 in steps of 0.05 (host validates the same range)
const JEV_MIN = 10, JEV_MAX = 19;        // in twentieths: 10/20 = 0.50 … 19/20 = 0.95
const jevAt = () => {
  const v = Number(pget('approval.jev_threshold', 0.7));
  return Math.min(JEV_MAX, Math.max(JEV_MIN, Math.round((Number.isFinite(v) ? v : 0.7) * 20)));
};
const jevStr = (n) => (n / 20).toFixed(2);
function renderJev() {
  const mode = hostInfo?.jev?.mode || '';
  el('set-jev-mode-row').hidden = !H.paired() || !signedKey('jev.mode');
  tgl('set-jev-enabled', mode !== 'off');
  let cheapButton = document.getElementById('set-jev-cheap-review');
  if (!cheapButton) {
    cheapButton = document.createElement('button'); cheapButton.id = 'set-jev-cheap-review';
    cheapButton.setAttribute('data-aj-owner','aj-action');cheapButton.setAttribute('data-aj-action-context','dialog');cheapButton.type = 'button'; cheapButton.className = 'aj-action';
    el('set-jev-mode-row').append(cheapButton);
    cheapButton.onclick = () => approvalSet('jev.mode', hostInfo?.jev?.candidate);
  }
  cheapButton.hidden = !hostInfo?.jev?.candidate;
  cheapButton.textContent = t('p0280.cheapReview');
  el('set-jev-source').value = ['typesafe', 'openrouter'].includes(mode) ? mode : 'typesafe';
  el('set-jev-source').disabled = mode === 'off';
  el('set-jev-current').textContent = t('p409.current', { mode: mode === 'cheap' ? t('p0280.cheapMode') : mode === 'off' ? t('p409.off') : mode === 'typesafe' ? 'TypeSafe' : mode === 'openrouter' ? 'OpenRouter' : t('p409.choose') });
  const needs = mode !== 'off' && mode !== 'cheap' && hostInfo?.jev?.ready !== true;
  const keyButton = el('set-jev-key');
  keyButton.hidden = !needs;
  keyButton.textContent = t('p527.fill', { provider: el('set-jev-source').value === 'openrouter' ? 'OpenRouter' : 'TypeSafe' });
  const n = jevAt();
  el('set-jev-val').textContent = jevStr(n);
  el('set-jev-minus').disabled = n <= JEV_MIN;
  el('set-jev-plus').disabled = n >= JEV_MAX;
}
function setJev(n) {
  n = Math.min(JEV_MAX, Math.max(JEV_MIN, n));
  el('set-jev-val').textContent = jevStr(n);
  setPref('approval.jev_threshold', Number(jevStr(n)));
}
function renderFont() {
  el('set-font-val').textContent = t('set.fontVal', { n: Math.round(FONT_STEPS[fontAt] * 100) });
  el('set-font-minus').disabled = fontAt === 0;
  el('set-font-plus').disabled = fontAt === FONT_STEPS.length - 1;
  el('set-font-reset').disabled = FONT_STEPS[fontAt] === 1;
}

// ---------------------------------------------------------------- P154 send-sound volume (phone-local, js/sfx.js)
function renderSfx() {
  const v = sfx.volume();
  el('set-sfx').value = String(v);
  el('set-sfx-val').textContent = v ? v + '%' : t('set.sfxOff');
  el('set-sfx-mute').setAttribute('aria-pressed', String(v === 0));
  el('set-sfx-test').disabled = v === 0;
  // P575: every sound shares this one volume — at 0 % the per-sound 试听 has nothing to play
  for (const b of document.querySelectorAll('#settings [data-cue-play]')) b.disabled = v === 0;
  for (const id of cues.CUE_IDS) tgl('set-cue-' + id, cues.enabled(id));
}
function setSfx(v, hear) {
  const now = sfx.setVolume(v);
  renderSfx();
  if (hear && now > 0) sfx.preview();
}

// P154 截图自动进附件: only where a page can read the clipboard (computer Chromium). P398 (#156, Leo 10-20: 「在设置里面我也
// 没找到这个按钮」 — he looked on his Android phone): the row is in 「网页版 App」 and always there; where it cannot work the
// switch steps aside and the row says where to turn it on or off (on the computer's Settings).
async function renderShot() {
  const ok = await shotclip.supported();
  el('set-shot-row').hidden = false;
  el('set-shot').hidden = !ok;
  el('set-shot-na').hidden = ok;
  if (ok) tgl('set-shot', shotclip.enabled());
}
/** P398 (#156): the auto-added screenshot's chip → Settings, on the 截图自动进附件 row. */
export function openShot() {
  if (!isOpen()) open(); else if (sub !== 'main') showSub('main');
  const row = el('set-shot-row');
  if (!isOpen() || !row) return;
  closeSearch();
  renderShot().then(() => flashRow(row));
}

// ---------------------------------------------------------------- Add to Home Screen (Android prompt / iOS guide)
let installEvt = null;
addEventListener('beforeinstallprompt', (e) => { e.preventDefault(); installEvt = e; if (isOpen()) renderA2hs(); });
addEventListener('appinstalled', () => { installEvt = null; if (isOpen()) { say(t('set.a2hsAccepted')); renderA2hs(); } });
function a2hsKind() {
  if (push.standalone()) return 'done';
  if (installEvt) return 'prompt';
  if (push.isIOS()) return 'ios';
  return 'menu';
}
function renderA2hs() {
  const k = a2hsKind(), b = el('set-a2hs');
  el('set-a2hs-row').hidden = k === 'done';                       // already opened from the Home Screen: nothing to add
  b.hidden = k === 'menu' || k === 'done';
  b.textContent = t(k === 'ios' ? 'set.a2hsHow' : 'set.a2hsBtn');
  b.dataset.kind = k;
  fillText(el('set-a2hs-text'), t(k === 'menu' ? 'set.a2hsDesktop' : 'set.a2hsNote'));
}
async function onA2hs() {
  const k = el('set-a2hs').dataset.kind;
  if (k === 'ios') return showSub('ios');
  if (k !== 'prompt' || !installEvt) return;
  const e = installEvt;
  installEvt = null;
  try {
    await e.prompt();
    const c = await e.userChoice;
    if (c && c.outcome === 'accepted') say(t('set.a2hsAccepted'));
  } catch { /* the browser refused to show it twice */ }
  renderA2hs();
}

// ---------------------------------------------------------------- host preferences (pref_set)
export const PREF_KEYS = ['appearance.language', 'appearance.theme', 'voice.speak_replies', 'voice.wake_enabled', 'agent.high_risk_warnings', 'agent.session_mode', 'agent.allow_docker'];
PREF_KEYS.push(...ASR_KEYS, ...ttsSettings.TTS_KEYS, REMOTE_NAMES);
PREF_KEYS.push('updates.mode', 'heartbeat.enabled', 'heartbeat.interval_minutes', 'approval.jev_threshold', 'approval.goal_auto', 'quota.auto_switch');
PREF_KEYS.push('agent.main_thread_guard','agent.main_thread_work_calls','agent.main_thread_seconds');
PREF_KEYS.push('updates.auto_install');                 // P203: half of the 升级方式 (自动 = install when idle) choice
PREF_KEYS.push(...imsg.PREF_KEYS);       // P274: the iMessage card's parameters (host lists them only on a Mac)
PREF_KEYS.push('heartbeat.quiet_enabled', 'heartbeat.quiet_start', 'heartbeat.quiet_end');
PREF_KEYS.push('support.auto_report', 'heartbeat.memory_tidy_enabled', 'heartbeat.memory_tidy_start', 'heartbeat.memory_tidy_end', 'heartbeat.memory_tidy_timezone');
PREF_KEYS.push('heartbeat.daily_at');   // P207 §3: 「每天固定时间唤醒」 "HH:MM" | "" (host ≥ 0.20.2 lists it in settable)
PREF_KEYS.push('ui.card_hot_action');   // P285: the reply card's bottom-left hot key (hotkey.js writes it from its own sheet)
PREF_KEYS.push(toolorder.TOOL_KEY);     // P340: the composer buttons' order (toolsort.js writes it; an older host: this device only)
PREF_KEYS.push(ntf.PREF_KEY);           // P365: 「允许自动化往这里发消息」 (notify.js; host ≥ P365 lists it in settable)
PREF_KEYS.push('inbox.voice_retention_hours');   // 0.30.6: 「语音原文件保留」 hours (0 = never); shown only when the host lists it
PREF_KEYS.push('agent.disabled_harnesses', 'agent.fallback_skip');   // 0390: 「停用的 AI」 / 「出错时的兜底诊断」 (host ≥ 0.30.90 lists them)
// 0390: the ids each list may hold, in the order the host's preferences.py checks them (a write is always the whole list, in this order)
export const HARNESS_IDS = ['claude', 'codex', 'opencode', 'kimi', 'qwen', 'dsh', 'core'];
export const FALLBACK_LAYERS = ['deepseek', 'glm', 'local'];
// P207 §3 (was P156's ⇄ stepper): the idle interval is a dropdown of these (minutes) + a custom number 5–1440; a value set
// elsewhere (agentj heartbeat set 45m) shows as 「自定义」 with that number
export const HB_STEPS = [30, 60, 120, 180, 240, 360, 480, 720, 1440];
export const HB_MIN = 5, HB_MAX = 1440;
const HHMM = /^([01]\d|2[0-3]):[0-5]\d$/;
function hbText(n) { return n % 60 === 0 ? t('set.heartbeatHour', { n: n / 60 }) : t('set.heartbeatMin', { n }); }
const pget = (key, dflt) => {
  let v = prefs;
  for (const p of key.split('.')) v = v && typeof v === 'object' ? v[p] : undefined;
  return v === undefined || v === null ? dflt : v;
};
const cmdFor = (key, value) => `agentj config set ${key} ${Array.isArray(value) ? `'${JSON.stringify(value)}'` : value}`;   // 0390: a list is JSON (config set parses it)
// P203: the one 「空闲时自动更新」 switch = updates.auto_install (night / idle install) + updates.mode (upgrade notices)
const autoUpdates = () => pget('updates.auto_install', true) !== false && pget('updates.mode', 'auto') !== 'ask';
function problemText(p) {
  const s = typeof p === 'string' ? p : p && typeof p === 'object' ? (p.error || p.message || p.code || '') : '';
  return String(s || '?').slice(0, 200);
}
/** → true when the host saved it. The `preferences` broadcast that follows re-renders the panel. */
export async function setPref(key, value) {
  prefFail = null;
  if (!PREF_KEYS.includes(key)) return false;
  if (!isReady()) { say(t('set.offline'), false, 'set.offline'); prefFail = { kind: 'offline' }; return false; }
  // a host that sent preferences without the `host` block (before 0.15), or one that does not list this key: no round
  // trip to wait for — show the command at once
  if ((prefs && !hostInfo) || (hostInfo && Array.isArray(hostInfo.settable) && !hostInfo.settable.includes(key))) {
    noPrefSet = true; say(''); showCmd(key, value); render(); prefFail = { kind: 'old', cmd: cmdFor(key, value) }; return false;
  }
  say(t('set.saving'), true);
  const m = await ask1({ t: 'pref_set', key, value }, 'pref_res', 8000);
  if (m.t === 'pref_res' && m.ok === true) { noPrefSet = false; hideCmd(); notify({ kind: 'success', shape: 'circle', text: t('set.saved') }); if (m.reload) offerReload(); return true; }   // P340 #22: only the Noir ✓ (the old bar is gone); P320: offer Reload
  if (m.t === 'pref_res') { say(t('set.saveFail', { why: problemText(m.problem) }), false, 'set.saveFail'); prefFail = { kind: 'fail', why: problemText(m.problem), cmd: cmdFor(key, value) }; }
  else if (m.t === 'timeout') { noPrefSet = true; say(''); showCmd(key, value); prefFail = { kind: 'old', cmd: cmdFor(key, value) }; }
  else { say(t('set.offline'), false, 'set.offline'); prefFail = { kind: 'offline' }; }
  render();
  return false;
}
// Reply buttons (actbtn.js) and Settings share these writes. A button's write opens no sheet and prints no command, and an
// uncertain send is never repeated: sent without an answer → `unknown`.
function prefDirect(key, value, g = gen()) {
  if (!g || gen() !== g) return Promise.resolve({ state: 'offline' });
  if (!prefSettable(key)) return Promise.resolve({ state: 'unsupported' });
  return new Promise((resolve) => {
    let sent = false, timer;
    const finish = (state, detail = '') => { clearTimeout(timer); if (r) done(r); resolve({ state, detail }); };
    const r = request({ t: 'pref_set', key, value }, (m) => {
      if (m.t === 'pref_res') finish(m.ok === true ? 'success' : 'failed', m.ok === true ? '' : problemText(m.problem));
      else if (m.t === 'offline') finish(sent ? 'unknown' : 'offline');
    }, g, () => { sent = true; });
    if (!r) finish('offline');
    else timer = setTimeout(() => finish('unknown'), 8000);
  });
}
const pickTheme = (value) => { applyThemeLocal(value); render(); return setPref('appearance.theme', value); };
export async function themeDirect(value) {
  const res = await prefDirect('appearance.theme', value);
  if (res.state === 'success') { applyThemeLocal(value); render(); }
  return res;
}
export const speakDirect = (value) => prefDirect('voice.speak_replies', value === 'on');
const pickUpdates = async (value) => { if (await setPref('updates.auto_install', value === 'auto')) await setPref('updates.mode', value); };
export async function updatesDirect(value) {
  const g = gen();
  if (g && !prefSettable('updates.mode')) return { state: 'unsupported' };
  const first = await prefDirect('updates.auto_install', value === 'auto', g);
  if (first.state !== 'success') return first;
  const last = await prefDirect('updates.mode', value, g);
  return last.state === 'success' ? last : { ...last, state: 'unknown' };   // the first key is saved: never 「没有执行」
}
/** 「检查并升级」 from a reply: this phone's own signed /update at once; the host's own page says how it went. */
export async function upgradeDirect() {
  if (!isReady() || !H.upgradeDirect) return { state: 'offline' };
  try { return { state: await H.upgradeDirect() ? 'success' : 'offline' }; } catch { return { state: 'offline' }; }   // it throws only before the socket
}
/** 「更新并刷新网页」 from a reply: the result is noted before the page goes away. */
export async function refreshDirect(_value, ui) {
  const ok = await refreshApp({ beforeReload: () => { ui.keep('success'); return true; } });
  return ok ? { state: 'success' } : { state: 'failed' };
}
/** P320: saved, but it takes effect after a reload (isolation, Docker, warnings …): one Noir notice — title on top, the
 *  words below, 「Reload」 on the right. Reload = the host's /reload (no serve restart); 「稍后」 leaves it for ≡ /reload. */
export async function offerReload() {
  if (!await confirmSheet(t('p320.needTitle'), t('p320.needText'), t('p320.reloadBtn'), false, t('p320.later'))) return false;
  try { await sendApp({ t: 'slash', cmd: 'reload', arg: '' }); } catch { say(t('set.chanOffline'), false, 'set.chanOffline'); return false; }
  say(t('p320.reloading'));
  return true;
}
/** P285: does the connected host take this key from the phone? (an older one lists no such key in `settable`) */
export const prefSettable = (key) => !!hostInfo && Array.isArray(hostInfo.settable) && hostInfo.settable.includes(key);
/** P302 (Leo 10-20: 「点了没反应」): a switch that did not change says why in a centred card, not only in a line far up the page. */
export function explainPrefFail() {
  const f = prefFail;
  prefFail = null;
  if (!f) return;
  const text = f.kind === 'offline' ? t('p302.prefOffline') : t(f.kind === 'old' ? 'p302.prefOld' : 'p302.prefFail', { cmd: f.cmd, why: f.why || '' });
  noticeSheet(t('p302.prefTitle'), text, t('p302.ok'));
}
function showCmd(key, value) {
  const box = el(key === 'appearance.language' ? 'set-lang-cmd' : 'set-pref-cmd');
  box.querySelector('code').textContent = cmdFor(key, value === '' ? '""' : value);
  box.hidden = false;
}
function hideCmd() { el('set-lang-cmd').hidden = true; el('set-pref-cmd').hidden = true; }

const curTheme = () => { const v = document.documentElement.getAttribute('data-theme'); return v === 'light' || v === 'dark' ? v : 'system'; };
/** Same storage as brand/ui.js's theme switch and brand/lang.js's pre-apply in <head> (localStorage "aj.theme", no flash). */
export function applyThemeLocal(want) {
  const de = document.documentElement;
  if (want === 'light' || want === 'dark') de.setAttribute('data-theme', want); else de.removeAttribute('data-theme');
  try { if (want === 'light' || want === 'dark') localStorage.setItem('aj.theme', want); else localStorage.removeItem('aj.theme'); } catch { /* blocked storage */ }
}

// ---------------------------------------------------------------- render
// P340 #22 (Leo 10-16: 「有了新的就不用旧的」): Settings' notices are the one Noir Notification (ui.js notify), not the old
// bar under the header. 「正在保存…」 holds until its answer replaces it; failures are the warn format; others fade after
// SAY_MS. say('') takes back only a notice this page put up (another module's toast stays).
export const SAY_MS = 4000;
const WARN_KEYS = ['set.saveFail', 'set.offline', 'set.chanOffline', 'set.refreshFail', 'p207set.hb.range', 'r.copy.fail'];
let said = '';
export function sayFormat(s, keep = false, key = '') {
  if (keep) return { kind: 'progress', text: s, ms: 0 };
  return { kind: WARN_KEYS.includes(key) ? 'warn' : 'info', text: s, ms: SAY_MS };
}
function say(s, keep = false, key = '') {
  const box = el('toast');
  if (!s) { if (said && box && box.classList.contains('on') && box.textContent === said) { clearTimeout(box._t); delete box.dataset.hold; box.classList.remove('on', 'act'); } said = ''; return; }
  notify(sayFormat(s, keep, key));
  said = box ? box.textContent : s;
}
const tgl = (id, on) => { el(id).setAttribute('aria-checked', String(!!on)); };
function renderPush() {
  const st = push.state(), b = el('set-push');
  let key;
  if (!push.pushSupported()) key = push.isIOS() && !push.standalone() ? 'set.pushStateIos' : 'set.pushStateNo';
  else key = { on: 'set.pushStateOn', offer: 'set.pushStateOff', ios: 'set.pushStateIos', denied: 'set.pushStateDenied', failed: 'push.failed' }[st] || 'set.pushStateWait';
  fillText(el('set-push-text'), t(key));
  b.hidden = !['on', 'offer', 'failed'].includes(st) || !push.pushSupported();
  b.textContent = t(st === 'on' ? 'set.pushDisable' : 'set.pushEnable');
  b.dataset.act = st === 'on' ? 'off' : 'on';
  const ks = push.kinds();                     // P204: the categories, only while alerts are on
  el('set-push-kinds').hidden = st !== 'on' || !push.pushSupported();
  for (const k of document.querySelectorAll('[data-push-kind]')) k.setAttribute('aria-checked', String(ks.includes(k.dataset.pushKind)));
}
/** P207 §3: a two-way switch — aria-checked = the RIGHT option; its two labels say which side is which (bold = current). */
function twoWay(id, right) {
  const sw = el(id);
  sw.setAttribute('aria-checked', String(!!right));
  for (const l of sw.parentElement.querySelectorAll('.tw-lab')) l.setAttribute('aria-current', String((l.dataset.side === 'right') === !!right));
}
// ---------------------------------------------------------------- P336 approval level + goal without cards
// Both keys change ONLY by the signed `approval_set` control (never pref_set); a host without `signed_prefs` hides the rows.
// P551 (#320): the `harness` level (P556: 「全放行」) — Agent J adds no cards of its own; the host always asks Face ID to switch to it (no passkey on
// this device → `no_passkey`, said in plain words).
// P552 (#325 ③): 「全放行」 and 「跟随 AI 编程工具」 are one switch (stored `harness`); a released signed `full` is the same switch.
// P556: its name is 「全放行」 / Full access again, and the host also starts the AI coding tool at its widest permissions.
// The page says it in one plain paragraph + 「了解更多」 (docs #approval-level); host.approval.max is not shown here.
const LEVELS = ['safe', 'standard', 'harness'];
const MERGED = { full: 'harness' };
const signedKey = (key) => !!hostInfo && Array.isArray(hostInfo.signed_prefs) && hostInfo.signed_prefs.includes(key);
// what is IN FORCE (host.approval: full only with a live signature) wins over the raw configuration value
const eff = () => (hostInfo && hostInfo.approval && typeof hostInfo.approval === 'object' ? hostInfo.approval : null);
const curLevel = () => { const raw = eff()?.level ?? pget('approval.level', 'standard'), v = MERGED[raw] || raw; return LEVELS.includes(v) ? v : 'standard'; };
/** P552 (#325 ①): host.approval.unsigned — what the configuration turns on that no live signature backs, and why. */
const unsignedOf = (key) => (Array.isArray(eff()?.unsigned) ? eff().unsigned : []).find((u) => u && u.key === key) || null;
const unsignedText = (u) => t('p552.off', { why: t('p552.why.' + (['missing', 'changed', 'unpaired', 'rekeyed'].includes(u.why) ? u.why : 'bad_sig'), { dev: u.by || '?' }) });
function paintUnsigned(id, key) {
  const u = unsignedOf(key);
  el(id).hidden = !u;
  if (u) el(id + '-why').textContent = unsignedText(u);
}
/** 「用本机重新确认」: the same signed approval_set (+ this remote's Face ID); no key here → the host says no_passkey → P547. */
export function resign(key) {
  const u = key ? unsignedOf(key) : unsignedOf('approval.level') || unsignedOf('approval.goal_nocard');
  if (u) approvalSet(u.key, u.value);
}
const curGnc = () => (typeof eff()?.goal_nocard === 'boolean' ? eff().goal_nocard : pget('approval.goal_nocard', false) === true);
async function revokeDirectories() {
  const button = el('set-dirs-revoke');
  if (button.disabled || !isReady() || !H.paired() || !['on', 'partial'].includes(hostInfo?.directory_defaults)) return;
  button.disabled = true;
  try {
    const res = await ask1({ t: 'directory_defaults_revoke' }, 'directory_defaults_res', 8000);
    if (res.t !== 'directory_defaults_res' || !res.ok) say(t('dirs.error'), false, 'dirs.error');
    else notify({ kind: 'success', shape: 'circle', text: t('dirs.off') });
  } finally { button.disabled = false; }
}

function renderLevel() {
  const paired = H.paired(), lv = curLevel();
  el('set-level-row').hidden = !paired || !signedKey('approval.level');
  const dirs = hostInfo?.directory_defaults;
  el('set-dirs-row').hidden = !paired || !['on', 'off', 'partial'].includes(dirs);
  el('set-dirs-revoke').hidden = dirs === 'off';
  el('set-dirs-note').textContent = dirs === 'off' ? t('dirs.off') : (dirs === 'partial' ? t('dirs.partial') + ' ' : '') + t('dirs.note');
  el('set-gnc-row').hidden = !paired || !signedKey('approval.goal_nocard');
  el('set-goal-safe').hidden = el('set-level-row').hidden;
  for (const b of document.querySelectorAll('[data-set-level]')) b.setAttribute('aria-pressed', String(b.dataset.setLevel === lv));
  el('set-level-note').textContent = t('p336.note.' + lv);
  tgl('set-gnc', curGnc());
  paintUnsigned('set-level-unsigned', 'approval.level');
  paintUnsigned('set-gnc-unsigned', 'approval.goal_nocard');
}
/** P336 addendum: a widening switch on a phone with a passkey → 「用 Face ID 确认」; the button tap starts Face ID
 *  synchronously inside the tap (iOS gesture rule), so it listens on the confirm button itself, before the sheet resolves.
 *  P551: `txt` = {title, text, yes} i18n keys for the same step elsewhere (unbinding another remote / WeChat). */
export async function faceIdStep(res, txt = {}) {
  if (typeof res.fa !== 'string' || typeof res.fa_ch !== 'string' || !canAssert()) return Promise.reject(new Error('passkey_failed'));
  const yes = el('confirm-yes');
  let p = null;
  const grab = () => { p = faApprove(unb64u(res.fa_ch), res.fa); p.catch(() => {}); };
  yes.addEventListener('click', grab);
  say('');
  const ok = await pkSheet(res.fa_s, txt.titleText ?? t(txt.title || 'p336.faTitle'),
    txt.textText ?? t(txt.text || 'p336.faText'), t(txt.yes || 'p336.faYes'), false, undefined, '', txt.presentation);
  yes.removeEventListener('click', grab);
  if (!ok || !p) return null;
  say(t('set.saving'), true);
  return p;
}
/** confirm → signed approval_set → ctl_res; ok = follow at once (the `preferences` broadcast confirms), else say why. */
async function approvalSet(key, value) {
  const jev = key === 'jev.mode';
  const cheap = jev && String(value).startsWith('cheap:');
  const harness = key === 'approval.level' && (value === 'harness' || value === 'full');
  if (harness) value = 'harness';                  // P552: one switch — a re-confirmation of a released `full` signs `harness`
  const full = (jev && (value === 'off' || cheap)) || harness, goal = key === 'approval.goal_nocard';
  const name = goal ? t('p336.goal') : harness ? t('p551.harnessName') : t('p336.' + value);
  const title = cheap ? t('p0280.cheapTitle') : jev ? t(value === 'off' ? 'p409.offTitle' : 'p409.onTitle') : goal ? t(value ? 'p336.goalOnTitle' : 'p336.goalOffTitle') : t('p336.confirmTitle', { name });
  const text = cheap ? JSON.stringify(prefs?.jev?.cheap, null, 2) + '\n' + t('p0280.cheapNote') : jev ? t('p409.note') : harness ? t('p336.note.harness') + ' ' + t('p551.harnessSign') : full ? t('p336.fullText') : goal ? t(value ? 'p336.goalOnText' : 'p336.goalOffText') : t('p336.note.' + value) + ' ' + t('p336.signNote');
  const yes = cheap ? t('p0280.cheapYes') : jev ? t(value === 'off' ? 'p409.offYes' : 'p409.onYes') : goal ? t(value ? 'p336.turnOn' : 'p336.turnOff') : harness ? t('p551.harnessYes') : full ? t('p336.fullYes') : t('p336.switch');
  const closeFull = key === 'approval.level' && curLevel() === 'harness' && (value === 'standard' || value === 'safe');
  if (!closeFull && !await confirmSheet(title, text, yes, full)) { if (jev) render(); return; }
  if (!isReady()) { say(t('set.offline')); return; }
  say(t('set.saving'), true);
  const m = await signedWriteFa('approval_set', { key, value }, { t: 'approval_set', key, value }, faceIdStep);
  if (m.why === 'cancel') { say(''); render(); return; }
  if (m.ok) {
    if (prefs) { const [a, b] = key.split('.'); prefs[a] = { ...(prefs[a] || {}), [b]: value }; }
    if (jev && hostInfo) hostInfo.jev = { ...(hostInfo.jev || {}), mode: cheap ? 'cheap' : value, ready: hostInfo.jev?.mode === value && hostInfo.jev?.ready === true };
    if (!jev && eff()) hostInfo.approval = { ...hostInfo.approval, [key === 'approval.level' ? 'level' : 'goal_nocard']: value };
    notify({ kind: 'success', shape: 'circle', text: t('set.saved') });
  } else {
    say('');
    // P550 (P551 待拍板 3, #318 ③): every widening needs this remote's own Face ID — the one way on is setting it up here
    if (m.why === 'no_passkey') toastAction(t('p551.noPasskey'), t('pkp.setupHere'), () => { close(); H.setupFaceId?.(); }, 10000);
    else if (m.err) failNotice(m.err, m.fa_s, () => approvalSet(key, value));   // P539: why the passkey tap failed + one way on
    else toast(m.why === 'passkey_failed' ? whyText(m.why) : t('p336.fail', { why: whyText(m.why) }), 4000);
  }
  render();
  if (jev && !cheap && m.ok && value !== 'off' && hostInfo?.jev?.ready !== true) await openJevKey();
}
async function openJevKey() {
  const name = el('set-jev-source').value === 'openrouter' ? 'OPENROUTER_API_KEY' : 'TYPESAFE_API_KEY';
  const res = await keysSet(name);
  if (!res.ok) toast(t('models.failed'), 4200);
}
// The signed setting reports the stored choice and the running process separately.
// A status this page does not know (a newer Host) stays a valid readback: the row says it is still checking, never 「in effect」.
const ISOLATION_STATUS = ['applied', 'next_message', 'shared', 'paused', 'override'];
let isolationWriting = false, isolationChecking = false, isolationMissingKey = false;
function isolationState(s) {
  return typeof s?.target === 'boolean' && (typeof s.effective === 'boolean' || s.effective === null)
    && typeof s.revision === 'string' && /^[0-9a-f]{64}$/.test(s.revision) && typeof s.status === 'string' && s.status ? s : null;
}
function renderIsolation(mode = pget('agent.session_mode', 'independent')) {
  const state = isolationState(hostInfo?.isolation);
  const configured = state?.target ?? (pget('agent.isolation', true) !== false);
  const active = state ? (state.status === 'shared' ? configured : state.effective === true) : configured;
  const sw = el('set-iso');
  tgl('set-iso', configured);
  sw.disabled = !state;
  sw.setAttribute('aria-disabled', String(!state || isolationWriting || isolationChecking));
  const shared = state ? state.status === 'shared' : mode === 'shared';
  el('set-iso-shared').hidden = !shared;
  sw.setAttribute('aria-describedby', shared ? 'set-iso-note set-iso-shared' : 'set-iso-note');
  const note = el('set-iso-note');
  // Runtime notes include the translated base copy. Let this painter own their text after first render.
  delete note.dataset.i18n;
  const receipt = isolationChecking || (state && !ISOLATION_STATUS.includes(state.status)) ? 'checking' : state?.status || 'readOnly';
  const lines = [t('set.isoNote')];
  if (receipt !== 'shared') lines.push(t('isolation.' + receipt));
  if (state?.conflict) lines.push(t('isolation.conflict'));
  if (state && isolationMissingKey) lines.push(t('isolation.noPasskey'));
  const text = lines.join(' ');
  if (note.textContent !== text) note.textContent = text;
  const dockerNote = el('set-docker-off');
  const dockerKey = state?.target && !active ? 'isolation.dockerWaiting' : 'set.dockerOff';
  dockerNote.hidden = active;
  dockerNote.dataset.i18n = dockerKey;
  dockerNote.textContent = t(dockerKey);
  el('set-docker').disabled = !active;
  el('set-docker').closest('.setrow').classList.toggle('setoff', !active);
}
async function changeIsolation() {
  const current = isolationState(hostInfo?.isolation);
  if (!current || isolationWriting || isolationChecking) return;
  if (!isReady()) { say(t('set.offline'), false, 'set.offline'); return; }
  const hostChannel = channel();
  const value = !current.target;
  const target = { value, revision: current.revision };
  const step = value ? 'on' : 'off';
  isolationWriting = true;
  isolationMissingKey = false;
  renderIsolation();
  const response = await signedWriteFa('isolation_set', target, { t: 'isolation_set', target }, res => {
    isolationMissingKey = res.fa_s === 'borrowed';
    return faceIdStep(res, {
      title: 'isolation.title.' + step,
      text: current.status === 'shared' ? 'set.isoShared' : 'isolation.text.' + step,
      yes: 'isolation.verify.' + step,
      presentation: 'center',
    });
  });
  isolationWriting = false;
  say('');
  // If the ready session changed hosts, its newer snapshot owns the switch.
  if (channel() && channel() !== hostChannel) { renderIsolation(); return; }
  const updated = isolationState(response.isolation);
  if (response.ok && updated) {
    if (hostInfo?.isolation?.revision === target.revision) hostInfo = { ...hostInfo, isolation: updated };
  } else if (response.ok || response.why === 'offline' || response.why === 'timeout') {
    isolationChecking = true;
    sendApp({ t: 'pref_get', r: randHex(8) }).catch(() => {});  // read only; reconnect also sends a fresh snapshot
  } else if (response.why === 'no_passkey') {
    isolationMissingKey = true;
    toastAction(t('isolation.noPasskey'), t('p539.pk.setup'), () => scrollToPkRow(), 10000);
  } else if (response.err) {
    failNotice(response.err, response.fa_s, changeIsolation);
  } else if (response.why !== 'cancel') {
    if (response.why === 'changed' || response.why === 'stale') sendApp({ t: 'pref_get', r: randHex(8) }).catch(() => {});
    const reason = ['changed', 'stale', 'estop'].includes(response.why) ? response.why : 'refused';
    toast(t('isolation.' + reason), 4000);
  }
  renderIsolation();
}
/** P207 §3: the heartbeat interval dropdown (+ custom minutes) and the daily wake-up time. */
function renderHb(on, n) {
  const sel = el('set-hb-every');
  for (const o of sel.options) if (o.value !== 'custom') o.textContent = hbText(Number(o.value));
  const preset = HB_STEPS.includes(n);
  // A repaint (the host's settings arriving) must not take the custom field away while the owner is typing in it.
  const custom = sel.value === 'custom' && !el('set-hb-custom').hidden && (!preset || document.activeElement === el('set-hb-custom-n'));
  if (document.activeElement !== sel && !custom) sel.value = preset ? String(n) : 'custom';
  el('set-hb-custom').hidden = sel.value !== 'custom';
  if (document.activeElement !== el('set-hb-custom-n')) el('set-hb-custom-n').value = String(n);
  sel.disabled = !on; el('set-hb-custom-n').disabled = !on;
  const dailyKnown = !!(hostInfo && Array.isArray(hostInfo.settable) && hostInfo.settable.includes('heartbeat.daily_at'));
  el('set-hb-daily-row').hidden = !dailyKnown;
  const quietKnown = ['quiet_enabled', 'quiet_start', 'quiet_end'].every(k => hostInfo?.settable?.includes('heartbeat.' + k));
  el('set-hb-quiet').hidden = !quietKnown;
  const quiet = pget('heartbeat.quiet_enabled', true) !== false;
  tgl('set-hb-quiet-enabled', quiet);
  el('set-hb-quiet-enabled').disabled = !on;
  for (const [k, fallback] of [['start', '23:00'], ['end', '07:00']]) {
    const input = el('set-hb-quiet-' + k);
    input.disabled = !on || !quiet;
    if (document.activeElement !== input) input.value = pget('heartbeat.quiet_' + k, fallback);
  }
  const at = String(pget('heartbeat.daily_at', '') || '');
  const daily = HHMM.test(at) || dailyOn;
  tgl('set-hb-daily', daily);
  el('set-hb-daily').disabled = !on;
  el('set-hb-time').hidden = !daily;
  el('set-hb-time').disabled = !on;
  if (HHMM.test(at) && document.activeElement !== el('set-hb-time')) el('set-hb-time').value = at;
}
let dailyOn = false;           // the daily switch turned on, time not picked / saved yet
function hbInterval(v) {
  const n = Math.round(Number(v));
  if (!Number.isFinite(n) || n < HB_MIN || n > HB_MAX) { say(t('p207set.hb.range', { min: HB_MIN, max: HB_MAX }), false, 'p207set.hb.range'); return; }
  setPref('heartbeat.interval_minutes', n);
}
// ---------------------------------------------------------------- 0390 「停用的 AI」 + 「出错时的兜底诊断」
// status.agent = the harness in use (app.js passes every status here). It cannot be turned off from the phone: its switch stays on
// and locked with 「正在使用」 — unless it is already off (set at the computer), then the owner may turn it back on.
let agentKind = null;
export function agentSeen(kind) {
  const k = HARNESS_IDS.includes(kind) ? kind : null;
  if (k === agentKind) return;
  agentKind = k;
  if (prefs) renderOffAi();
}
const listOf = (v, ids) => (Array.isArray(v) ? ids.filter((x) => v.includes(x)) : []);
function renderOffAi() {
  const showOff = H.paired() && prefSettable('agent.disabled_harnesses'), showFb = H.paired() && prefSettable('agent.fallback_skip');
  const off = listOf(pget('agent.disabled_harnesses', []), HARNESS_IDS), skip = listOf(pget('agent.fallback_skip', []), FALLBACK_LAYERS);
  el('set-off-ai').hidden = !showOff;
  for (const id of HARNESS_IDS) {
    const b = el('set-off-' + id), on = !off.includes(id), locked = on && id === agentKind;
    b.closest('.setrow').hidden = !showOff;
    tgl(b.id, on);
    b.disabled = locked;
    el('set-off-' + id + '-use').hidden = !locked;
  }
  el('set-fb-ai').hidden = !showFb;
  for (const id of FALLBACK_LAYERS) {
    const b = el('set-fb-' + id);
    b.closest('.setrow').hidden = !showFb;
    tgl(b.id, !skip.includes(id));
  }
}
/** The whole list as the switches show it now (two quick taps before the host's broadcast must not drop the first). */
const offFromSwitches = (pre, ids) => ids.filter((x) => el(pre + x).getAttribute('aria-checked') === 'false');
function bindOffAi() {
  for (const id of HARNESS_IDS) el('set-off-' + id).addEventListener('click', () => {
    const b = el('set-off-' + id), next = b.getAttribute('aria-checked') !== 'true';
    if (b.disabled || (!next && id === agentKind)) return;
    tgl(b.id, next);
    setPref('agent.disabled_harnesses', offFromSwitches('set-off-', HARNESS_IDS)).then((ok) => { if (!ok) explainPrefFail(); });
  });
  for (const id of FALLBACK_LAYERS) el('set-fb-' + id).addEventListener('click', () => {
    const b = el('set-fb-' + id);
    tgl(b.id, b.getAttribute('aria-checked') !== 'true');
    setPref('agent.fallback_skip', offFromSwitches('set-fb-', FALLBACK_LAYERS)).then((ok) => { if (!ok) explainPrefFail(); });
  });
}
export function render() {
  const lang = window.AJLang ? window.AJLang.get() : 'zh';
  for (const b of document.querySelectorAll('[data-set-lang]')) b.setAttribute('aria-pressed', String(b.dataset.setLang === lang));
  twoWay('set-lang', lang === 'en');                                    // P207: left 中文 · right English
  const theme = curTheme();
  for (const b of document.querySelectorAll('[data-set-theme]')) b.setAttribute('aria-pressed', String(b.dataset.setTheme === theme));
  tgl('set-speak', pget('voice.speak_replies', false) === true);
  tgl('set-wake', pget('voice.wake_enabled', false) === true);
  const vk = el('set-voice-keep');   // 0.30.6: voice-original retention (host enum 0/1/6/24/72/168/720, default 24)
  el('set-voice-keep-row').hidden = !H.paired() || !prefSettable('inbox.voice_retention_hours');
  if (document.activeElement !== vk) vk.value = String(pget('inbox.voice_retention_hours', 24));
  if (vk.selectedIndex < 0) vk.value = '24';
  renderRemoteNames(pget(REMOTE_NAMES, []), prefSettable(REMOTE_NAMES), setPref);
  renderAsr({ get: pget, paired: H.paired(), settable: prefSettable, t });
  renderFont();
  renderSfx();
  renderShot();
  renderPush();
  renderA2hs();
  el('set-webver').textContent = t('set.webVer', { v: VERSION.version });
  const hv = hostInfo && typeof hostInfo.version === 'string' && /^[0-9A-Za-z.+-]{1,32}$/.test(hostInfo.version) ? hostInfo.version : null;
  el('set-hostver').textContent = hv ? t('set.hostVer', { v: hv }) : t('set.hostVerNone');
  const paired = H.paired();
  el('settings').dataset.unpaired = paired ? '0' : '1';
  el('setBtn').setAttribute('aria-disabled', String(!paired));
  for (const n of el('settings').querySelectorAll('[data-paired]')) n.hidden = !paired;
  paintPre();   // P539
  el('keysBtn').hidden = !paired || H.view() !== 'chat';
  renderRemotesRow();
  const name = H.agentName();
  el('set-computer').textContent = !H.paired() ? t('set.computerNone') : t(H.connected() ? 'set.computerOn' : 'set.computerOff', { name });
  wechat.renderChannels();
  el('set-main-thread-row').hidden = !hostInfo?.settable?.includes('agent.main_thread_guard');
  tgl('set-main-thread',pget('agent.main_thread_guard',true)!==false);
  for(const [id,key,fallback] of [['set-main-thread-calls','agent.main_thread_work_calls',8],['set-main-thread-seconds','agent.main_thread_seconds',180]]){const input=el(id);if(document.activeElement!==input)input.value=pget(key,fallback);}
  const risk = pget('agent.high_risk_warnings', false) !== false;
  tgl('set-risk', risk);
  const goalAuto = pget('approval.goal_auto', true) !== false;          // P158: goal-mode 10-second countdown
  tgl('set-goal', goalAuto);
  const qSwitch = pget('quota.auto_switch', false) === true;            // P254: quota alarm → new tasks to another AI account
  tgl('set-qswitch', qSwitch);
  renderOffAi();
  renderJev();
  renderLevel();
  const mode = pget('agent.session_mode', 'independent') === 'shared' ? 'shared' : 'independent';   // P174: independent by default
  twoWay('set-updates', !autoUpdates());     // P207 two-way (left 自动 · right 先问我) over P203's two keys: 自动 = install when idle
  // Report the actual host fields, including a partial save / legacy mismatch, rather than guessing from the knob.
  const install = pget('updates.auto_install', null), notice = pget('updates.mode', null);
  const updateKey = typeof install === 'boolean' && ['auto', 'ask'].includes(notice)
    ? `p0322.update.${install ? 'on' : 'off'}.${notice}` : 'p0322.update.unknown';
  el('set-updates-state').dataset.i18n = updateKey;
  fillText(el('set-updates-state'), t(updateKey));
  twoWay('set-mode', mode === 'shared');                                // P207: left 独立 · right 共享
  tgl('set-docker', pget('agent.allow_docker', false) === true);
  renderIsolation(mode);
  // P156: a host before 0.20 has no heartbeat: the row stays hidden
  const hbKnown = !!(hostInfo && Array.isArray(hostInfo.settable) && hostInfo.settable.includes('heartbeat.enabled'));
  el('set-hb-row').hidden = !hbKnown;
  const hbOn = pget('heartbeat.enabled', true) !== false, hbN = Number(pget('heartbeat.interval_minutes', 60)) || 60;
  tgl('set-hb', hbOn);
  renderHb(hbOn, hbN);
  el('set-fault-row').hidden = !prefSettable('support.auto_report');
  tgl('set-fault', pget('support.auto_report', true));
  const tidy = pget('heartbeat.memory_tidy_enabled', true);
  el('set-tidy-row').hidden = !prefSettable('heartbeat.memory_tidy_enabled');
  tgl('set-tidy', tidy);
  el('set-tidy').disabled = !hbOn;
  for (const [k, fallback] of [['start', '03:00'], ['end', '05:00'], ['timezone', '']]) {
    const input = el('set-tidy-' + k);
    input.disabled = !hbOn || !tidy;
    if (document.activeElement !== input) input.value = pget('heartbeat.memory_tidy_' + k, fallback);
  }
  el('set-owner-nav').hidden = !contacts.forwardAvailable();   // P194: slot 0 needs a host with the address book
  el('set-contacts-nav').hidden = !contacts.forwardAvailable(); // P207: the address book page, same host support
  el('set-imsg-nav').hidden = !imsg.available();               // P274: only when the computer is a Mac
  el('set-cards-nav').hidden = !jcards.available();            // P360: a computer that answers jcard_*
  toolsort.render();                                            // P340
  termhook.render(hostInfo);                                    // P408: before cmdrun — its 「在终端里打开」 reads the state
  vaultrow.render(hostInfo);                                    // P414: after termhook — it hides P408's forget button
  cmdrun.render(hostInfo);                                      // P361: rows only for the host's whitelist
  news.render();                                                // P374
  if (sub === 'imessage') { if (imsg.available()) imsg.render(); else showSub('main'); }
  el('set-notify-nav').hidden = !ntf.available();              // P365: an older host has no `agentj notify`
  if (sub === 'notify') { if (ntf.available()) ntf.render(); else showSub('main'); }
}
/** 「遥控器管理」 row: 已用 N / 10 (from the last dev_list / devs, else the preferences host block). */
function renderRemotesRow() {
  const c = remotes.count();
  el('set-remotes-count').textContent = c ? t('set.remotesNote', { n: c.n, max: c.max }) : '';
  for (const badge of document.querySelectorAll('[data-remote-count]')) {
    badge.hidden = !H.paired() || !c || c.n < 1;
    badge.textContent = c ? String(c.n) : '';
  }
  // The digit is decorative; the button's accessible description carries its meaning.
  el('setBtn').setAttribute('aria-describedby', 'set-remotes-count');
}
/** P179: one paired remote as the host last described it ({id, name, label, named_by, self_name, …}), or null. */
export function deviceInfo(id) {
  if (!id || !hostInfo || !Array.isArray(hostInfo.devices)) return null;
  const d = hostInfo.devices.find((x) => x && x.id === id);
  if (!d) return null;
  const s = (v) => (typeof v === 'string' ? v.slice(0, 64) : '');
  return { id, name: s(d.name), label: s(d.label) || s(d.name), named_by: d.named_by === 'owner' ? 'owner' : 'device', self_name: s(d.self_name) };
}
/** app.js: every `preferences` message from the host (value + the host ≥ 0.15 `host` block). */
export function setRunCmds(names, harnesses) {
  if (!Array.isArray(names)) return;
  hostInfo = {...(hostInfo || {}), run_cmds:names, ...(Array.isArray(harnesses) ? {run_harnesses:harnesses} : {})};
  cmdrun.render(hostInfo);
}
export function setPrefs(value, host) {
  prefs = value && typeof value === 'object' ? value : null;
  ttsSettings.fromHost(prefs?.tts);
  hostInfo = host && typeof host === 'object' ? host : null;
  isolationChecking = false;
  cmdrun.render(hostInfo);                  // #514b: chat repair knows the host whitelist before Settings opens
  renderRemotesRow();
  toolorder.fromHost(prefs);              // P340: every remote repaints the composer buttons from the broadcast
  forwarding.fromHost(prefs, hostInfo);   // P554: 转发去向 is the host's, the same on every remote
  if (isOpen()) render();
}

// ---------------------------------------------------------------- open / close / sub-view
export const isOpen = () => !el('settings').hidden;
const SUB_TITLE = { main: 'set.title', ios: 'set.iosTitle', remotes: 'rm.title', mail: 'mail.nav', contacts: 'p207set.ct.nav', auth: 'ar.nav', imessage: 'imsg.nav', cards: 'p360.nav', notify: 'p365.nav', hooks: 'p366.nav', files: 'p478.nav', accts: 'acct.nav', tts: 'tts.title' };
function showSub(v, add = false) {
  if (!H.paired()) return;
  const from = sub;
  pagefind.close();
  sub = v;
  el('set-main').hidden = v !== 'main';
  el('set-ios').hidden = v !== 'ios';
  el('set-remotes').hidden = v !== 'remotes';
  el('set-mail').hidden = v !== 'mail';
  el('set-contacts').hidden = v !== 'contacts';
  el('set-auth').hidden = v !== 'auth';
  el('set-imessage').hidden = v !== 'imessage';
  el('set-cards').hidden = v !== 'cards';
  el('set-tts').hidden = v !== 'tts';
  el('set-notify').hidden = v !== 'notify';
  el('set-hooks').hidden = v !== 'hooks';
  el('set-local-files').hidden = v !== 'files';
  el('set-accts').hidden = v !== 'accts';
  el('set-back').hidden = v === 'main';
  el('set-title').dataset.i18n = SUB_TITLE[v];
  el('set-title').textContent = t(SUB_TITLE[v]);
  el('settings').dataset.sub = v;
  if (from === 'remotes' && v !== 'remotes') remotes.close();
  if (from === 'contacts' && v !== 'contacts') ctmanage.close();
  if (from === 'auth' && v !== 'auth') authrescue.close();
  if (from === 'accts' && v !== 'accts') accounts.close();
  if (from === 'hooks' && v !== 'hooks') webhooks.close();
  if (from === 'notify' && v !== 'notify') ntf.close();
  if (from === 'tts' && v !== 'tts') ttsSettings.leave();
  if (v === 'remotes') { remotes.open({add}); return; }
  const back = { ios: 'set-a2hs', remotes: 'set-remotes-open', mail: 'set-mail-nav', contacts: 'set-contacts-nav', auth: 'set-auth-nav', imessage: 'set-imsg-nav', cards: 'set-cards-nav', notify: 'set-notify-nav', hooks: 'set-hooks-nav', files: 'set-local-files-nav', accts: 'set-accts-nav', tts: 'set-tts-nav' }[from];
  (v === 'main' ? el(back || 'set-close') : el('set-back')).focus({ preventScroll: v === 'main' && !back });
  if (v === 'main') renderRemotesRow();
  if (v === 'mail') mail.load();   // P170
  if (v === 'auth') authrescue.load();   // P258
  if (v === 'accts') accounts.load();     // #427
  if (v === 'contacts') ctmanage.open();   // P207
  if (v === 'imessage') imsg.load();       // P274
  if (v === 'cards') {
    jcards.renderSettings(cardHooks);
    // The card subscription repaints changed rows. An unchanged reply must leave an active review in place.
    jcards.refresh();
  }
  if (v === 'notify') ntf.load();          // P365
  if (v === 'files') localFiles.load();
  if (v === 'tts') ttsSettings.open();
  if (v === 'hooks') webhooks.show(el('hooks-box'));   // P366
}
const cardHooks = { note: (text) => say(text, false, 'p360.setFailed') };
/** Opens Settings (any view but the camera); `page` = 'remotes' lands straight on 遥控器管理. */
export function open(page = 'main', add = false) {
  if (document.body.dataset.view === 'scan') return;
  H.stopSpeech?.();
  say('');
  if (!noPrefSet) hideCmd();
  render();
  const nativeBox = el('harness-commands');
  if (nativeBox) {
    nativeBox.replaceChildren(); nativeBox.hidden = true;
    harnessMenu().then(menu => {
      if (isOpen()) renderHarnessCommands(nativeBox, menu, cmd => H.nativeCommand?.(cmd), document.documentElement.lang || 'zh');
    }).catch(() => {});
  }
  wechat.refresh();   // P554
  if (inlineRow) inlineOff();   // 0389: a plain open is always the full page
  const box = el('settings');
  box.hidden = false; box.dataset.modalOpen = '1';
  for (const id of ['scanBtn', 'srchBtn', 'setBtn']) el('set-actions').append(el(id));
  sub = 'main'; el('set-main').hidden = false; el('set-ios').hidden = true; el('set-remotes').hidden = true; el('set-mail').hidden = true; el('set-auth').hidden = true; el('set-back').hidden = true;
  el('set-contacts').hidden = true;
  el('set-local-files').hidden = true;
  el('set-accts').hidden = true;
  el('set-imessage').hidden = true;
  el('set-cards').hidden = true;
  el('set-tts').hidden = true;
  el('set-notify').hidden = true;
  el('set-hooks').hidden = true;
  box.dataset.sub = 'main';
  el('set-title').dataset.i18n = 'set.title';
  el('set-title').textContent = t('set.title');
  el('setBtn').setAttribute('aria-expanded', 'true');
  el('srchBtn').setAttribute('aria-label', t('p264.search')); el('srchBtn').title = t('p264.search');
  el('set-main').scrollTop = 0;
  markSection(null);
  el('settings').querySelector('.setbox').focus();
  if (page === 'remotes' && H.paired()) showSub('remotes', add);
  else if (H.paired() && isReady()) remotes.refresh().then(renderRemotesRow);   // 已用 N / 10 from the computer itself
  if (H.paired() && isReady()) seatxfer.refresh();   // P547: the row shows once the host answers (an older host: hidden)
  else if (H.paired()) seatxfer.offline();          // 0.26.9 #434: host offline → the row stays findable and says where to go
  if (H.paired()) news.load();   // P374: one news_get per opening (the account may have changed it in between)
  if (H.paired() && isReady()) sendApp({ t: 'preauth_list' }).catch(() => {});   // P539: the host answers `preauth`
  if (H.paired() && isReady()) sendApp({ t: 'automation_grants' }).catch(() => {});   // #0304 A3: the host answers `automation_grants`
  rescue.foldEnded();            // P393: earlier repair results open as one line each (their log under 「详情」)
  cmdrun.foldEnded();
}
// ---------------------------------------------------------------- P539 「免问的动作」 (pre-authorization by action / remote)
let preItems = [];
function paintPre() { paintPreauth(el('set-preauth-row'), el('set-preauth-list'), H.paired() ? preItems : [], revokePre); }   // own visibility (not data-paired)
/** Host `{t:'preauth', items:[{action, device, name, at}]}`: the whole list; empty hides the block. */
export function preauth(m) { preItems = preauthItems(m); paintPre(); }
async function revokePre(item) {
  try {
    await sendApp({ t: 'preauth_revoke', action: item.action, ...(item.device ? { device: item.device } : {}) });
    preItems = preItems.filter((x) => !(x.action === item.action && x.device === item.device)); paintPre();
    toast(t('p539.pre.revoked'), 2600);
  } catch { toast(t('elev.fail'), 3000); }
}
onLang(paintPre);
// ---------------------------------------------------------------- #0304 A3 「自动化外发授权」 (webhook / task mail grants)
let agItems = null;   // null = the Agent J host has not answered (an older host: the row stays hidden)
let agRevoking = null;   // 0304 r2: {id, timer} — a revoke sent, waiting for the host's fresh list to show it revoked
const AG_CONFIRM_MS = 10000;
function paintAg() { paintAutomationGrants(el('set-autogrant-row'), el('set-autogrant-list'), el('set-autogrant-empty'), H.paired() ? agItems : null, revokeAg, agRevoking?.id ?? null); }
/** Host `{t:'automation_grants', items:[…]}`: the whole list (also the reply to a revoke). 0304 r2 (QA scene 4): 「已撤销」 is
 *  said only when this list shows the grant revoked (or gone) — never on sending. */
export function automationGrants(m) {
  agItems = automationGrantItems(m);
  const w = agRevoking, x = w && agItems.find((i) => i.id === w.id);
  if (w && (!x || x.state === 'revoked')) { clearTimeout(w.timer); agRevoking = null; toast(t('p0304.ag.revoked'), 2600); }
  paintAg();
}
async function revokeAg(item) {
  if (agRevoking) return;
  // Narrowing: a plain message on this paired remote's session, like preauth_revoke (no Face ID); the reply is the fresh list
  try { await sendApp({ t: 'automation_grant_revoke', id: item.id }); }
  catch { toast(t('elev.fail'), 3000); return; }
  const w = agRevoking = { id: item.id, timer: setTimeout(() => {
    if (agRevoking !== w) return;
    agRevoking = null; paintAg(); toast(t('p0304r2.ag.notConfirmed'), 6000);
  }, AG_CONFIRM_MS) };
  paintAg();
}
onLang(paintAg);
export function back() { if (inlineRow) { close(); return; } if (sub === 'accts' && accounts.escape()) return; if (sub !== 'main') showSub('main'); else close(); }   // 0389: the in-place popup closes whole   // #427: Esc / Back puts an open name field away first
/** P184: 「转发到邮箱」 with no mailbox yet → Settings → 邮件通道. */
export function openMail() { open(); if (isOpen()) showSub('mail'); }
export function openHookRule(ref) {
  open();
  if (isOpen()) {
    webhooks.focusOnNextShow(ref);
    showSub('hooks');
  }
}
/** P332: Settings → 紧急修复 (the offline card, the rescue banner, ≡ 重置连接, /reset): open on the block itself. */
export function openRescue() {
  if (!isOpen()) open(); else if (sub !== 'main') showSub('main');
  const s = el('set-s-rescue');
  if (!isOpen() || !s || s.hidden) return;
  closeSearch();
  s.scrollIntoView({ block: 'start' });
  markSection('set-s-rescue');
  jumpedAt = performance.now();
}
/** P258: an expired-login alert → Settings → AI 登录救援. */
export function openAuth() { open(); if (isOpen()) showSub('auth'); }
// ---------------------------------------------------------------- 0389 Settings locators (chairman 12-02)
// go(loc): a row / switch / field / button is shown IN PLACE over the chat (item 3) — Settings itself in its popup form
// (`#settings[data-inline]`, the .ajmodal card), filtered to that one row: the same element, handlers and data as the
// full page, so nothing is copied and nothing can disagree. 「打开全部设置」 leaves the popup at that row; 「完成」 / Esc close.
// A page, a section or a way into a sub-page opens Settings there, scrolled to it and highlighted (item 2).
// A row this computer does not have (an older host, an unsupported system) → Settings opens and says so.
const LOC_WAIT_MS = 1500;   // rows that appear once the host answers (remotes, seat move, cards …)
let inlineMarks = [], inlineRow = null;
const visibleNode = (sel) => { const n = document.querySelector(sel); return n && n.getClientRects().length && !n.closest('[hidden]') ? n : null; };
function inlineOff() {
  if (!inlineRow && !inlineMarks.length && !el('settings').dataset.inline) return;
  for (const n of inlineMarks) delete n.dataset.inlineOut;
  inlineMarks = []; inlineRow = null;
  const box = el('settings'); delete box.dataset.inline;
  el('set-inline-acts').hidden = true;
}
function inlineOn(row, node) {
  const box = el('settings'), page = row.closest('#set-main, .setsub');
  const keep = (x) => x.matches('h3.setg') && x.parentElement.classList.contains('setcard');   // the section's name stays as context
  for (let x = row; x && x !== page; x = x.parentElement)
    for (const sib of x.parentElement.children) if (sib !== x && !keep(sib) && !sib.dataset.inlineOut) { sib.dataset.inlineOut = '1'; inlineMarks.push(sib); }
  for (const id of ['set-actions', 'set-connection']) { const n = el(id); if (n) { n.dataset.inlineOut = '1'; inlineMarks.push(n); } }
  for (const n of box.querySelectorAll('.sethead .setesc, #set-find, .unpaired-links')) { n.dataset.inlineOut = '1'; inlineMarks.push(n); }
  box.dataset.inline = '1'; inlineRow = row;
  el('set-back').hidden = true;
  el('set-inline-acts').hidden = false;
  (node.matches('button, input, select, textarea, [tabindex]') ? node : el('set-inline-done')).focus({ preventScroll: true });
}
export const inlineShown = () => !!inlineRow;
/** 0389: the one entry for every 「去设置」 and the Agent's settings: links. → 'inline' · 'jump' · 'page' · 'missing' · 'unknown'. */
export async function go(loc, { jumpOnly = false } = {}) {
  const entry = resolveLoc(loc);
  if (!isOpen()) open(); else { inlineOff(); closeSearch(); }
  if (!isOpen()) return 'busy';
  if (!entry) return 'unknown';
  if (entry.page !== 'main' && !H.paired()) return 'missing';
  if (entry.page !== sub) showSub(entry.page);
  let node = visibleNode(entry.sel);
  for (const t0 = performance.now(); !node && performance.now() - t0 < LOC_WAIT_MS;) {
    await new Promise((r) => setTimeout(r, 100));
    if (!isOpen()) return 'busy';
    node = visibleNode(entry.sel);
  }
  if (!node) { say(t('loc.missing'), true, 'loc.missing'); return 'missing'; }
  if (entry.kind === 'page') return 'page';
  if (entry.kind === 'section') {   // like openRescue: at once (a smooth scroll right after opening can stop short)
    node.scrollIntoView({ block: 'start' }); markSection(node.id); jumpedAt = performance.now();
    const h = node.querySelector('h3'); if (h) { h.setAttribute('data-aj-owner', 'aj-settings'); h.tabIndex = -1; h.focus({ preventScroll: true }); }
    return 'jump';
  }
  const row = node.closest('.setrow, .setnav, .setid, details.setfold') || node;
  if (!jumpOnly && inlineable(entry)) { inlineOn(row, node); return 'inline'; }
  flashRow(row);
  if (node !== row && node.matches('button, input, select, textarea')) node.focus({ preventScroll: true });
  return 'jump';
}
export function close() {
  const box = el('settings');
  if (box.hidden) return;
  inlineOff();   // 0389
  if (sub === 'remotes') remotes.close();
  if (sub === 'contacts') ctmanage.close();
  if (sub === 'auth') authrescue.close();
  if (sub === 'accts') accounts.close();
  if (sub === 'tts') ttsSettings.leave();   // #427
  webhooks.close();   // P366
  toolsort.close();   // P340: a picked-up button is put down
  sub = 'main';
  say('');
  closeSearch();
  for (const id of ['scanBtn', 'srchBtn', 'setBtn']) document.querySelector('header').append(el(id));
  box.hidden = true; delete box.dataset.modalOpen;
  el('setBtn').setAttribute('aria-expanded', 'false');
  el('srchBtn').setAttribute('aria-label', t('r.find.btn')); el('srchBtn').title = t('r.find.btnTitle');
  if (document.activeElement && box.contains(document.activeElement)) document.activeElement.blur();
}

/** Update / refresh the app: ask the browser for a fresh service worker, unregister every one of ours, drop every Cache
 *  Storage entry, then reload (the page itself is `no-store`, so the reload fetches the new files). The metadata-only
 *  version notice checks version.json; this action remains an explicit owner choice. */
let guardedReload = null;
export function setReloadGuard(guard) { guardedReload = guard; }
// R-0103 (12-11 11:56–11:57: the M1 pressed 「更新并刷新」 and no new page reached the host): the clean-up before the reload is
// bounded — Safari can leave the service-worker registry or the cache storage pending — and the reload follows either way.
export const REFRESH_CLEANUP_MS = 3000;
export async function refreshApp({silent=false, beforeReload=null} = {}) {
  if (!silent) say(t('set.refreshGo'));
  let timer;
  try {
    await Promise.race([(async () => {
      if ('serviceWorker' in navigator) {
        for (const r of await navigator.serviceWorker.getRegistrations()) {
          try { await r.update(); } catch { /* offline: unregistering is still right */ }
          await r.unregister();
        }
      }
      if (globalThis.caches) for (const k of await caches.keys()) await caches.delete(k);
    })(), new Promise((done) => { timer = setTimeout(done, REFRESH_CLEANUP_MS); })]);   // still pending: reload anyway, no 「没刷新成功」
  } catch {
    if (!silent) say(t('set.refreshFail'), false, 'set.refreshFail');
  } finally { clearTimeout(timer); }
  if (beforeReload && !await beforeReload()) return false;
  return guardedReload ? guardedReload(silent ? 'version.follow' : 'settings.manual', {manual:!silent}) : (H.reload(), true);
}

// ---------------------------------------------------------------- side navigation (wide screens)
function markSection(id) {
  for (const b of document.querySelectorAll('[data-set-jump]')) b.setAttribute('aria-current', String(b.dataset.setJump === id));
}
function jump(id) {
  const target = el(id);
  if (!target || target.hidden) return;
  target.scrollIntoView({ block: 'start', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
  markSection(id);
  jumpedAt = performance.now();       // the smooth scroll that follows must not re-mark another section
  const h = target.querySelector('h3');
  if (h) { h.setAttribute('data-aj-owner','aj-settings'); h.tabIndex = -1; h.focus({ preventScroll: true }); }
}
let jumpedAt = -1e9;
function followScroll() {          // the side navigation marks the section at the top of the scrolled area
  if (performance.now() - jumpedAt < 1200) return;
  const main = el('set-main');
  const top = main.getBoundingClientRect().top + 24;
  let cur = null;
  for (const c of main.querySelectorAll('.setcard')) {
    if (c.hidden) continue;
    if (c.getBoundingClientRect().top <= top) cur = c.id; else if (!cur) cur = c.id;
  }
  markSection(cur);
}

let langPicks = 0;
/** The words of a language the owner just picked are still loading: a settings message sent before the tap must not undo it. */
export const pickingLanguage = () => langPicks > 0;
async function pickLang(l) {
  langPicks++;
  try { if (window.AJLang && await window.AJLang.set(l) !== l) return; } finally { langPicks--; }
  render();
  setPref('appearance.language', l);
}

/** hooks: { agentName(), paired(), connected(), myId(), unpair(), reload(), view(), forget(), hostDevices() } — app.js wires them. */
export function configure(hooks) {
  watchSettings(el('settings'));
  heartbeatPrompt.configure();
  H = { ...H, ...hooks };
  remotes.configure({ myId: () => (H.myId ? H.myId() : null), hostDevices: () => hostInfo, forget: () => { close(); H.forget(); },
    changed: renderRemotesRow });
  for (const b of document.querySelectorAll('[data-set-jump]')) b.addEventListener('click', () => jump(b.dataset.setJump));
  let raf = 0;
  el('set-main').addEventListener('scroll', () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(followScroll); }, { passive: true });
  el('set-remotes-open').addEventListener('click', () => showSub('remotes'));
  el('setBtn').addEventListener('click', () => { if (H.paired()) (isOpen() ? close() : open()); });
  // P340 #27: on release, not on the timer — the screenshot also writes the clipboard, which needs the user activation of the
  // lift (touchend / mouseup; Safari never counts a timer after touchstart). The vibration still marks the hold.
  longPress(el('setBtn'), () => { if (H.paired()) H.screenshot?.(); }, { at: 'release' }); // @ix app.screenshot
  el('setBtn').addEventListener('contextmenu', e => {
    e.preventDefault();
    // Touch browsers may emit contextmenu during a hold: the gear's hold is exclusively capture.
    if (e.pointerType === 'touch' || (!e.pointerType && matchMedia('(pointer:coarse)').matches)) return;
    if (H.paired()) H.gearHelp?.();
  });
  el('set-back').addEventListener('click', () => showSub('main'));
  el('settings').addEventListener('click', (e) => { if (e.target === el('settings')) close(); });
  // keysBtn: relay.js opens the shortcut page ABOVE Settings (P187: its back / Esc returns here)
  for (const b of document.querySelectorAll('[data-set-lang]')) b.addEventListener('click', () => pickLang(b.dataset.setLang));
  for (const b of document.querySelectorAll('[data-set-theme]')) b.addEventListener('click', () => pickTheme(b.dataset.setTheme));
  for(const [id,key,min,max] of [['set-main-thread-calls','agent.main_thread_work_calls',2,1000],['set-main-thread-seconds','agent.main_thread_seconds',30,3600]])el(id).addEventListener('change',()=>{const input=el(id),v=Number(input.value);if(Number.isInteger(v)&&v>=min&&v<=max)setPref(key,v).then(ok=>{if(!ok)explainPrefFail();});else{input.reportValidity();render();}});
  bindAsr({ set: setPref, failed: explainPrefFail, keysSet, t, notify });
  el('set-tts-nav').addEventListener('click', () => showSub('tts'));
  // 0389: the in-place popup's two buttons
  el('set-inline-done').addEventListener('click', () => close());
  el('set-inline-all').addEventListener('click', () => { const row = inlineRow; inlineOff(); el('set-back').hidden = sub === 'main'; if (row) flashRow(row); });
  ttsSettings.configure({ paired: H.paired, active: () => isOpen() && sub === 'tts',
    set: setPref, failed: explainPrefFail, updatePlayer: H.updateSpeech,
    assist: () => { close(); H.speechAssist?.(); } });
  bindOffAi();   // 0390
  el('set-iso').addEventListener('click', changeIsolation);
  for (const id of ['set-main-thread','set-speak', 'set-wake', 'set-risk', 'set-goal', 'set-qswitch', 'set-docker', 'set-hb']) el(id).addEventListener('click', () => {
    const b = el(id), next = b.getAttribute('aria-checked') !== 'true';
    tgl(id, next);
    setPref(b.dataset.pref, next).then((ok) => { if (!ok) explainPrefFail(); });
  });
  // P207 §3: two-way switches — the switch flips, a side label picks that side (a no-op when it is already chosen)
  const TW = {
    'set-lang': [() => (window.AJLang ? window.AJLang.get() : 'zh') === 'en', (right) => pickLang(right ? 'en' : 'zh')],
    // P203 + P207: 自动 (left) = updates.auto_install true + mode auto (install when idle); 先问我 (right) = both off
    'set-updates': [() => !autoUpdates(), (right) => pickUpdates(right ? 'ask' : 'auto')],
    'set-mode': [() => pget('agent.session_mode', 'independent') === 'shared', (right) => setPref('agent.session_mode', right ? 'shared' : 'independent')],
  };
  for (const [id, [isRight, pick]] of Object.entries(TW)) {
    el(id).addEventListener('click', () => { const next = !isRight(); twoWay(id, next); pick(next); });
    for (const l of el(id).parentElement.querySelectorAll('.tw-lab[data-tw]')) l.addEventListener('click', () => {
      const right = l.dataset.side === 'right';
      if (right !== isRight()) { twoWay(id, right); pick(right); }
    });
  }
  el('set-voice-keep').addEventListener('change', () => setPref('inbox.voice_retention_hours', Number(el('set-voice-keep').value)).then((ok) => { if (!ok) { explainPrefFail(); render(); } }));
  el('set-hb-every').addEventListener('change', () => {
    const v = el('set-hb-every').value;
    el('set-hb-custom').hidden = v !== 'custom';
    if (v === 'custom') { el('set-hb-custom-n').focus({ preventScroll: true }); return; }
    hbInterval(v);
  });
  el('set-hb-custom-n').addEventListener('change', () => hbInterval(el('set-hb-custom-n').value));
  el('set-hb-daily').addEventListener('click', () => {
    const next = el('set-hb-daily').getAttribute('aria-checked') !== 'true';
    tgl('set-hb-daily', next);
    el('set-hb-time').hidden = !next;
    dailyOn = next;
    if (next) { el('set-hb-time').focus({ preventScroll: true }); if (HHMM.test(el('set-hb-time').value)) setPref('heartbeat.daily_at', el('set-hb-time').value); }
    else setPref('heartbeat.daily_at', '');
  });
  el('set-hb-quiet-enabled').addEventListener('click', () => setPref('heartbeat.quiet_enabled', el('set-hb-quiet-enabled').getAttribute('aria-checked') !== 'true'));
  for (const k of ['start', 'end']) el('set-hb-quiet-' + k).addEventListener('change', () => {
    const v = el('set-hb-quiet-' + k).value;
    if (HHMM.test(v)) setPref('heartbeat.quiet_' + k, v);
  });
  for (const [id, key] of [['set-fault', 'support.auto_report'], ['set-tidy', 'heartbeat.memory_tidy_enabled']]) {
    el(id).addEventListener('click', () => setPref(key, el(id).getAttribute('aria-checked') !== 'true'));
  }
  for (const k of ['start', 'end', 'timezone']) {
    const input = el('set-tidy-' + k);
    input.addEventListener('change', async () => {
      if ((k === 'timezone' || HHMM.test(input.value)) && await setPref('heartbeat.memory_tidy_' + k, input.value.trim())) return;
      input.value = pget('heartbeat.memory_tidy_' + k, {start:'03:00', end:'05:00', timezone:''}[k]);
    });
  }
  el('set-hb-time').addEventListener('change', () => { const v = el('set-hb-time').value; if (HHMM.test(v)) setPref('heartbeat.daily_at', v); });
  el('set-hostupg').addEventListener('click', () => { if (H.upgradeHost) H.upgradeHost(); });   // P203: impact → card → /update @ix app.upgrade_host
  for (const b of document.querySelectorAll('[data-set-level]')) b.addEventListener('click', () => { if (b.dataset.setLevel !== curLevel()) approvalSet('approval.level', b.dataset.setLevel); });
  el('set-dirs-revoke').addEventListener('click', revokeDirectories);
  el('set-gnc').addEventListener('click', () => approvalSet('approval.goal_nocard', !curGnc()));
  el('set-level-resign').addEventListener('click', () => resign('approval.level'));       // P552 (#325 ①)
  el('set-gnc-resign').addEventListener('click', () => resign('approval.goal_nocard'));
  el('set-jev-key').addEventListener('click', openJevKey);
  el('set-jev-enabled').addEventListener('click', () => approvalSet('jev.mode', hostInfo?.jev?.mode === 'off' ? el('set-jev-source').value : 'off'));
  el('set-jev-source').addEventListener('change', () => approvalSet('jev.mode', el('set-jev-source').value));
  el('set-jev-minus').addEventListener('click', () => setJev(jevAt() - 1));
  el('set-jev-plus').addEventListener('click', () => setJev(jevAt() + 1));
  el('set-font-minus').addEventListener('click', () => setFontStep(fontAt - 1));
  el('set-font-plus').addEventListener('click', () => setFontStep(fontAt + 1));
  el('set-font-reset').addEventListener('click', () => setFontStep(FONT_STEPS.indexOf(1)));
  el('set-sfx').addEventListener('input', () => setSfx(el('set-sfx').value, false));
  el('set-sfx').addEventListener('change', () => setSfx(el('set-sfx').value, true));   // let go = hear it once
  el('set-sfx-mute').addEventListener('click', () => setSfx(sfx.volume() ? 0 : sfx.lastLevel(), true));
  el('set-sfx-test').addEventListener('click', () => sfx.preview());
  for (const id of cues.CUE_IDS) {
    el('set-cue-' + id).addEventListener('click', () => {
      const on = cues.setEnabled(id, el('set-cue-' + id).getAttribute('aria-checked') !== 'true');
      tgl('set-cue-' + id, on);
      if (on) sfx.previewCue(id);                         // switched on: hear what it is once
    });
  }
  for (const b of document.querySelectorAll('#settings [data-cue-play]')) b.addEventListener('click', () => sfx.previewCue(b.dataset.cuePlay));
  el('set-shot').addEventListener('click', async () => {
    const on = await shotclip.setEnabled(el('set-shot').getAttribute('aria-checked') !== 'true');
    tgl('set-shot', on);
    if (on) say(t('set.shotOn'));
  });
  el('set-push').addEventListener('click', async () => {
    if (el('set-push').dataset.act === 'off') { if (await push.disablePush()) say(t('set.pushOffDone')); }
    else await push.enablePush();
    renderPush();
  });
  push.onChange(() => { if (isOpen()) renderPush(); });
  for (const k of document.querySelectorAll('[data-push-kind]')) {
    k.addEventListener('click', async () => {
      const list = await push.setKind(k.dataset.pushKind, k.getAttribute('aria-checked') !== 'true');
      renderPush();
      if (!list.length) say(t('set.pushKindsNone'));
    });
  }
  el('set-refresh').addEventListener('click', () => refreshApp());   // @ix app.refresh_web
  el('set-a2hs').addEventListener('click', onA2hs);
  el('set-mail-nav').addEventListener('click', () => showSub('mail'));   // P170
  el('set-auth-nav').addEventListener('click', () => showSub('auth'));   // P258
  el('set-accts-nav').addEventListener('click', () => showSub('accts'));   // #427
  el('set-owner-nav').addEventListener('click', () => contacts.openOwner());   // P194: 我的联系方式 (slot 0)
  el('set-contacts-nav').addEventListener('click', () => showSub('contacts'));   // P207: 通讯录
  mail.configure();
  localFiles.configure();
  el('set-local-files-nav').addEventListener('click', () => showSub('files'));
  wechat.configure({connect: channel => { close(); H.assist?.(t('p536.' + channel + 'Prompt', {channel: CHAN})); }});
  el('set-imsg-nav').addEventListener('click', () => showSub('imessage'));   // P274
  el('set-cards-nav').addEventListener('click', () => showSub('cards'));   // P360
  el('set-cards-assist').addEventListener('click', () => { close(); if (H.assist) H.assist(t('p360.assistText')); });
  jcards.onChange(() => { if (isOpen() && sub === 'cards') jcards.renderSettings(cardHooks); });
  el('set-hooks-nav').addEventListener('click', () => showSub('hooks'));     // P366
  imsg.configure({ pget, setPref, hostInfo: () => hostInfo, assist: (text) => { close(); if (H.assist) H.assist(text); } });
  el('set-notify-nav').addEventListener('click', () => showSub('notify'));   // P365
  ntf.configure({ el, ready: isReady, ask: ask1, pget, setPref, settable: prefSettable, confirm: confirmSheet, explain: explainPrefFail });
  news.configure();   // P374
  seatxfer.configure({ setupFaceId: () => { close(); H.setupFaceId?.(); }, say: (text) => say(text) });   // P547
  toolsort.configure({ setPref, settable: () => prefSettable(toolorder.TOOL_KEY), explain: explainPrefFail });   // P340
  for (const b of document.querySelectorAll('[data-copy]')) b.addEventListener('click', async () => {
    await copyButton(el(b.dataset.copy).textContent, b);
  });
  onLang(() => { if (isOpen()) { render(); el('set-title').textContent = t(SUB_TITLE[sub]); } });
}

/** relay.js: the keyboard opens it (`s` outside a field, ⌘, / Ctrl+, anywhere on the chat screen). */
export function toggleFromKey() { if (isOpen()) close(); else open(); }
// for screens tests: what the panel would send
export const _debug = () => ({ prefs, hostInfo, noPrefSet, sub, font: FONT_STEPS[fontAt], sfx: sfx._debug(), remotes: remotes._debug() });
/** app.js: host → device §24 messages (devs without r, dev_pending, dev_pair_end). */
export function onRemotes(m) {
  if (m.t === 'devs') { remotes.onDevs(m); renderRemotesRow(); }
  else if (m.t === 'dev_pending') remotes.onPending(m);
  else if (m.t === 'dev_pair_end') remotes.onPairEnd(m);
}
/** app.js: `pair_ev` (P153 `pair_new`). P165: 添加遥控器 lives on the P171 遥控器管理 page (`dev_add`), whose own messages drive
 *  it; the P153 confirmation card still comes to every remote. Kept so an older host's `pair_ev` is ignored, not an error. */
export function onPairEv() {}
/** app.js (P165): a P153 pair card arrived — keep this remote's pending add alive while Settings steps aside. */
export function onPairCard() { remotes.onPairCard(); }

/** P265/P264 integration seam: the shortcut and gear hold invoke the same configured capture callback. */
export function screenshotFromKey() { if (!H.paired()) return; if (H.screenshot) return H.screenshot(); say(t('ixw.capturePending')); }

/** P265: the same configured owner action as the upgrade button, without a synthetic click. */
export function upgradeFromKey() { return H.upgradeHost?.(); }

/** P265 / P241 pairing key: reuse the existing signed Add flow and show its QR, never toggle it away. */
export function pairFromKey() { if (sub === 'remotes' && isOpen()) return remotes.open({add: true}); return open('remotes', true); }
// P264: only public labels / descriptions, never input values or secret cards, form the local search index.
export function closeSearch() { pagefind.close(); el('set-find').hidden = true; el('set-find-input').value = ''; el('set-find-results').replaceChildren(); filterMain(''); }
export function toggleSearch() {
  if (!isOpen()) return;
  if (!el('set-find').hidden) { closeSearch(); return; }
  // P363 (#70): a sub-page (遥控器管理, 邮件通道, AI 登录救援, 联系人, iMessage, iOS) searches itself, in place
  // P393: 通讯录 already has its own search over the whole address book (the computer searches name, nickname, pinyin and
  // address) — the magnifier goes to that field instead of marking only the rows loaded on screen
  if (sub === 'contacts' && el('ctm-q') && el('ctm-q').getClientRects().length) { el('ctm-q').focus(); el('ctm-q').select(); return; }
  if (sub !== 'main') { const page = el('set-' + sub); if (page && !page.hidden) { pagefind.openIn(page, 'p363.findSet'); return; } showSub('main'); }
  el('set-find').hidden = false; el('set-find-input').focus();
}
// P393 (#124 「搜 Telegram 只列出一行……下面整页不过滤、不跳转、不高亮」): typing filters the main page itself (rows that do not
// match step aside, a section whose title matches stays whole, every hit is marked, the first one scrolled into view); the list
// under the field names every matching row — the main page's and the sub-pages' (「邮件通道 › …」) — and a tap opens the
// right page and scrolls to + flashes that row. #set-main[data-find] switches the filter on, so measuring stays honest.
const unfiltered = (fn) => { const m = el('set-main'), was = m.dataset.find; delete m.dataset.find; try { return fn(); } finally { if (was) m.dataset.find = was; } };
const keywordsOf = (n) => [n, ...n.querySelectorAll('[data-keywords]')].map((x) => x.dataset?.keywords || '').join(' ');
function filterMain(q) {
  const main = el('set-main'), ts = pagefind.terms(q);
  for (const n of main.querySelectorAll('[data-find-out]')) delete n.dataset.findOut;
  delete main.dataset.find;
  if (!ts.length) { if (!pagefind.isOpen()) pagefind.clearMarks(); return 0; }
  let n = 0;
  for (const card of main.querySelectorAll('.setcards > .setcard')) {
    if (!card.getClientRects().length) continue;
    if (pagefind.matches(card.querySelector(':scope > h3')?.textContent || '', ts)) { n++; continue; }
    let any = false;
    for (const u of card.children) {
      if (u.matches('h3, img, template') || !u.getClientRects().length) continue;
      if (pagefind.matches(u.textContent + ' ' + keywordsOf(u), ts)) { any = true; n++; } else u.dataset.findOut = '1';
    }
    if (!any) card.dataset.findOut = '1';
  }
  for (const x of main.querySelectorAll('.setcards > :not(.setcard), .setmain > a.setnav')) if (x.getClientRects().length && !pagefind.matches(x.textContent, ts)) x.dataset.findOut = '1';
  for (const b of main.querySelectorAll('.setside [data-set-jump]')) if (el(b.dataset.setJump)?.dataset.findOut) b.dataset.findOut = '1';   // the wide screen's section list follows
  main.dataset.find = '1';
  const marks = pagefind.mark(main, q);
  if (marks) pagefind.step(1); else main.scrollTop = 0;
  return n;
}
export function searchItems(query) {
  const q = query.trim().toLocaleLowerCase(); if (!q) return [];
  return unfiltered(() => [...el('set-main').querySelectorAll('.setrow, .setnav, .setlinks')].filter(n => n.getClientRects().length &&
    [...n.querySelectorAll('.setlab, .setnote, b, small, a')].map(x => x.textContent).join(' ').concat(' ', n.dataset.keywords || '', n.closest('.setcard')?.querySelector('h3')?.textContent || '').toLocaleLowerCase().includes(q)));
}
// the sub-pages a main-page row opens (only those whose row is there for this computer)
const SUBS = [['ios', 'set-a2hs'], ['mail', 'set-mail-nav'], ['contacts', 'set-contacts-nav'], ['auth', 'set-auth-nav'], ['imessage', 'set-imsg-nav'], ['cards', 'set-cards-nav'], ['notify', 'set-notify-nav'], ['hooks', 'set-hooks-nav'], ['files', 'set-local-files-nav'], ['accts', 'set-accts-nav'], ['tts', 'set-tts-nav']];
const SUB_UNIT = '.setrow, .setnav, h3.setg, label.mailf, .setnote, .jc-setrow';
/** Rows of the Settings sub-pages that match (public labels / notes only, never input values) → [{sub, node, label}]. */
export function subItems(query) {
  const ts = pagefind.terms(query); if (!ts.length) return [];
  const out = [];
  unfiltered(() => {
    for (const [v, nav] of SUBS) {
      const page = el('set-' + v), b = el(nav);
      if (!page || !b || !b.getClientRects().length) continue;
      for (const u of page.querySelectorAll(SUB_UNIT)) {
        if (u.parentElement.closest(SUB_UNIT) || u.closest('template') || u.closest('[hidden]') !== page) continue;
        const text = u.textContent.replace(/\s+/g, ' ').trim();
        if (!text || !pagefind.matches(text + ' ' + keywordsOf(u), ts)) continue;
        const lab = (u.querySelector('b, .setlab')?.textContent || text).trim();
        out.push({ sub: v, node: u, label: lab.length > 60 ? lab.slice(0, 59) + '…' : lab });
      }
    }
  });
  return out;
}
/** Scroll a row to the middle, flash it and mark the words in it (cleared with the flash). */
function flashRow(row, q) {
  row.scrollIntoView({ block: 'center' });
  row.classList.remove('set-found'); void row.offsetWidth; row.classList.add('set-found');
  if (!row.matches('button, a, input, [tabindex]')) { row.setAttribute('data-aj-owner','aj-settings'); row.tabIndex = -1; }
  row.focus({ preventScroll: true });
  if (q && !pagefind.isOpen()) pagefind.mark(row, q);
  setTimeout(() => { row.classList.remove('set-found'); if (pagefind.markedIn() === row) pagefind.clearMarks(); }, 2400);
}
function hitButton(where, label, go) {
  const b = document.createElement('button'); b.setAttribute('data-aj-owner', 'aj-settings'); b.type = 'button'; b.className = 'setnav set-hit';
  const w = document.createElement('small'); w.setAttribute('data-aj-owner','aj-search'); w.textContent = where;
  const l = document.createElement('b'); l.textContent = label;
  const col = document.createElement('span'); col.append(l, w);
  b.append(col); b.addEventListener('click', go);
  return b;
}
function renderSearch() {
  const box = el('set-find-results'); box.replaceChildren();
  const q = el('set-find-input').value;
  const found = searchItems(q), more = subItems(q);
  for (const row of found) {
    const where = row.closest('.setcard')?.querySelector(':scope > h3')?.textContent || t('set.title');
    box.append(hitButton(where, (row.querySelector('.setlab, b, a')?.textContent || row.textContent).trim(), () => { closeSearch(); flashRow(row, q); }));
  }
  for (const h of more) {
    box.append(hitButton(t(SUB_TITLE[h.sub]), h.label, () => {
      closeSearch(); showSub(h.sub);
      requestAnimationFrame(() => { if (h.node.isConnected && h.node.getClientRects().length) flashRow(h.node, q); });
    }));
  }
  if (!found.length && !more.length && q.trim()) box.textContent = t('p264.noResults');
  filterMain(q);
}
el('set-find-input').addEventListener('input', renderSearch);
el('set-find-input').addEventListener('keydown', (e) => {   // Enter = the first result
  if (e.isComposing || e.keyCode === 229 || e.key !== 'Enter') return;
  const b = el('set-find-results').querySelector('button'); if (b) { e.preventDefault(); b.click(); }
});

// P392: this lives in the fixed Settings header, including every full-screen sub-page.
let countReady = false;
let connectionState = null, connectionRecovered = false, connectionPending = false;
/** P392 live dot; P393 `pending` = a drop still inside the five-second window (reconnect.js): an amber 「正在重新连接…」,
 *  no notice and no red — the red line and 「连接已断开」 only come once the window is over. */
export function connectionChanged(on, pending = false) {
  el('settings').dataset.unpaired = H.paired() ? '0' : '1';
  el('setBtn').setAttribute('aria-disabled', String(!H.paired()));
  if (!H.paired()) { hostInfo = null; isolationChecking = isolationMissingKey = false; ttsSettings.fromHost(null); remotes.reset(); }
  else ttsSettings.render();
  const refreshCount = on && !countReady;
  countReady = on;
  renderRemotesRow();
  if (refreshCount) remotes.refresh().then(renderRemotesRow);
  connectionPending = !on && pending;
  if (connectionPending) {
    const n = el('set-connection');
    if (n) { n.dataset.online = 'pending'; n.textContent = t('p393.reconnecting'); n.setAttribute('aria-label', n.textContent); n.title = n.textContent; }
    return;
  }
  const changed = connectionState !== null && connectionState !== on;
  if (changed && on) connectionRecovered = true;
  connectionState = on;
  const n = el('set-connection');
  if (n) {
    n.dataset.online = String(on);
    n.textContent = t(on ? (connectionRecovered ? 'p392.restored' : 'p392.connected') : 'p392.disconnected');
    n.setAttribute('aria-label', n.textContent); n.title = n.textContent;
  }
  // 1450 G: connection changes update the quiet status line only.
}
onLang(() => { if (connectionState !== null || connectionPending) connectionChanged(!!connectionState && !connectionPending, connectionPending); });

export const ttsKeySaved = ttsSettings.keySaved;
