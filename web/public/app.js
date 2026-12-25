import { mountCall } from './js/call.js';
import { forgetDownloads } from './js/private-files.js';
import { specialQuestioned, clearSpecialApprovals } from './js/approval-special541.js';
import * as sessionHelp from './js/session-help.js';
import * as wechat from './js/wechat.js';
import { floatAuthAsk } from './js/auth-overlay.js';
import { pkTestBrowserError, pkTestResult } from './js/pk-test-result.js';
import { showPairGuide, noteRemotes } from './js/pair-guide.js';
import { copyButton } from './js/copycode.js';

import {initControlGestures} from './js/control-gestures.js';
import {initPullRefresh} from './js/pull-refresh.js';
import {initRemote} from './js/tvremote.js';
import {longPress} from './js/longpress.js';
import { capturePage } from './js/pageshot.js';
import * as shotcopy from './js/shotcopy.js';   // P340 #27: the screenshot also goes to the clipboard
import * as fivePages from './js/five-pages.js';
import { fitnessNotice } from './js/jcard-fitness.js';
import * as search from './js/search.js';
import * as pagefind from './js/pagefind.js';   // P363 (#70): the magnifier searches the page on screen
import { describeDevice } from './js/device-label.js';
// agentj web client. Spec: agentjarvis/protocol/PROTOCOL.md §2–§4, §8–§10; design agentjarvis/parity/DESIGN.md (PROMPT-33).
// The chat screen is relay's phone page (js/relay.js) on Agent J's end-to-end session; this module boots the page and owns
// Agent J's own screens: pairing (QR / link + 6-digit code typed on the computer), resume, removed / error, the Agent's
// name, the security badge, language, memory / activity / scheduled tasks, 全部停下, Web Push.
// PR1: every human-typed byte leaves this page only inside a Noise transport message; host / Agent text is rendered with
// textContent only (Markdown through js/md.js, DOM nodes only); the device's X25519 and Ed25519 private keys are
// non-extractable CryptoKeys in IndexedDB; drafts and input history are sealed (AES-GCM, non-extractable key); chat
// history is kept in memory only.
import { parsePairing as parseLink } from './proto/wire.js';
import VERSION from './version.js';
import {probeEnvironment, publicPhoneLink, noCryptoKey} from './js/phone-env.js';
import { t, lang, fillText, plain, applyStatic, onLang } from './js/t.js';
import { el, toast, toastOff, toastAction, executionToast, notify, noticeSheet, confirmSheet, closeConfirm, reloadStoppedNotice } from './js/ui.js';
import { dbGet, dbPut, dbDel, dbEditHost, deviceKey, signKey, wipeLocal, installId, markPaired, wasPaired, askPersist, adoptRootStore, rootHost, markRootMoved, dropRootPairing, dropOwnPairing, pairingTag, isTag, pairingHere, setPairingHere, copyToSeat, dropSeatCopy, keepKeys, saveHost, settlePairing, untilStored, expectRecords, persists, isStorageError, resetDeviceIdentity, lastHost } from './js/store.js';
import * as seats from './js/seats.js';         // P545 (§40): m.agentj.app/<seat id> — this seat's own page
import { b64u, unb64u } from './proto/wire.js';
import * as session from './js/session.js';
import * as snap from './js/snap.js';
import * as api from './js/api.js';
import * as rosterbind from './js/rosterbind.js';
import { bindRegistration, introductionChallenge } from './js/ownergrant.js';
import { createAsrSetup } from './js/asr-setup.js';
import * as blobs from './js/blobs.js';
import * as media from './js/media.js';       // F21: files the Agent shows (§13)
import * as controls from './js/controls.js';
import * as setkeys from './js/setkeys.js';   // P561 追加 16: Settings shows a button's key from the shortcut table
import * as push from './js/push.js';
import * as twoid from './js/twoid.js';            // 0.30.7: Safari + Home Screen app = two remotes that push each other out
import * as relay from './js/relay.js';
import * as pendingCards from './js/pending-cards.js';   // §10.2c: 待审批
import * as sfx from './js/sfx.js';   // P575: the first tap / key unlocks the sounds (see unlockSounds)
import * as settings from './js/settings.js';
import * as accounts from './js/accounts.js';
import { createReloadGuard } from './js/reload-guard.js';
import { watchPreviewFailure } from './js/preview-failure.js';
const reloadGuard = createReloadGuard({
  notice: () => reloadStoppedNotice(),   // 0.30.7: 15 s · Esc · its own close button (ui.js)
  report: reason => session.sendApp({t:'web_reload_stopped', reason}).catch(() => {})
});
settings.setReloadGuard(reloadGuard);
import { createRegrant } from './js/permregrant.js';   // 0388: a refused microphone / camera → 「重新允许」 (one tap)
const permRegrant = createRegrant({ t: (k, v) => t(k, v), toast: (x, ms) => toast(x, ms), toastAction: (...a) => toastAction(...a),
  reload: () => reloadGuard('perm_regrant', { manual: true }), standalone: () => push.standalone() });
import {compareVersion,initVersionNotice,setHostVersion,offerVersion} from './js/version-notice.js';
import * as conndlg from './js/conn-dlg.js';   // 0.30.6: the offline notice = the centred dialog after 10 s (no row under the header)
import {initShare, onShareReady, forgetShare} from './js/share.js';
import * as elevate from './js/elevate.js';     // F17: sudo / secret cards (§11)
import * as authrescue from './js/authrescue.js';   // P258: AI 登录救援 (red dot + pushes)
import * as loginsheet from './js/loginsheet.js';   // 0.26.9 (#464): 「重新登录」 over the chat
import * as webhooks from './js/webhooks.js';   // P366: Settings → Webhook re-reads on hook_changed
import * as qresume from './js/qresume.js';         // P314 (§32): 「额度用完，预计 HH:MM 自动继续」 banner
import * as rescue from './js/rescue.js';           // P332 (§33): Settings → 紧急修复 + the rescue-mode banner
import { setCacheBytes } from './js/layout-diag.js';   // render counters: rescue.js already loaded it (module order unchanged)
import { registerMailForward } from './js/mailfwd.js';   // P189: file card → the dialog below
import * as forms from './js/forms.js';         // P212 (§29): Quick Pick / Deep Dive
import * as contacts from './js/contacts.js';   // P184 (§25): contact cards + 「转发到邮箱」
import * as secretout from './js/secretout.js'; // F32: secret pickup cards (§18)
import * as cmdrun from './js/cmdrun.js';     // P361: Settings 「执行」
import * as termhook from './js/termhook.js'; // P408 (§38): Settings → 安全 → 网页终端 (the page itself loads on first open)
import * as ownerHosts from './js/owner-hosts.js';
import * as budget from './js/budget.js';   // 0.26.9 §E3: Settings → 安全 → 预算 (budget_state / signed budget_set)
import * as assistTerminal from './js/assist-terminal.js';
import * as assist from './js/assist.js';     // 0.26.9 #468 (§B3): official remote assist — grant in 紧急修复 ②, banner, read-only task feed
import * as bang from './js/bang.js';         // P414 (§38.12): 「!」 commands + their result card
import * as pkassist from './js/pkassist.js';   // P539 (#300 / #299): own passkey state, card hints, pre-authorization, draft_restore
import * as vaultrow from './js/vaultrow.js'; // P414 (§38.9): Settings → 安全 → 电脑密码
import * as keys from './js/keys.js';         // P352: 「模型和 API Key」 key manager
import * as longtask from './js/longtask.js';   // 0.18: opening card + 「我的 Agent 会什么」 (§20)
import * as logincard from './js/logincard.js'; // P114: sign-in QR cards (ADR-A194)
import * as helpcard from './js/helpcard.js'; // P411: screen-help cards (`agentj qr push` / `agentj screen ask`)
import * as passkey from './js/faceid.js';     // F20: the same phone without a second pairing (§12)
import * as renew from './js/renew.js';        // P122: …and after the browser deleted this page's storage (§12.1)
import * as seatxfer from './js/seatxfer.js';   // P547: Settings → 转移席位 (row state pushed by the host)
import * as pkhandin from './js/pkhandin.js';
import * as pkpeer from './js/pkpeer.js';       // P547: this remote's own key, approved by another remote (#315 / #317)
import { parseHostMoved, movedRecord, movedAt, moveKey, stayedHere, withStay } from './js/hostmove.js';   // P547: the seat moved to a new host → follow it
import * as bots from './js/bots.js';
import * as friends from './js/friends.js';    // §17.7: /friends + the friend cards
import * as setupcard from './js/setup.js';   // P115: the first-run checklist card
import * as browserProfile from './js/browser-profile-card.js';
import * as devRename from './js/dev-rename.js';   // P179: long-press the source label → rename this remote
import * as mainThread from './js/main-thread.js';
import * as stuckSession from './js/stuck-session.js';   // 0311: 「恢复会话连接」 while the shared session is stuck
import * as busy from './js/busy.js';         // P150 (§22): 「在办事项」 dots + the centred dialog
import * as agentname from './js/agentname.js';   // P181 (§22.2): long-press the header name → rename
import { paintHeader, initHeaderLogo } from './js/logo.js';
import { applyTheme } from './js/theme.js';  // P169 (§23): the owner's theme (colours, logo, Send glyph, robots / dots)
import * as shotclip from './js/shotclip.js'; // P154: a screenshot copied on a computer → the attachment tray
import { hintKey, hostKind, HINT_AFTER_MS } from './js/offhint.js';   // P287: the offline line under 「电脑离线」
import { createGate, DOWN_DEBOUNCE_MS } from './js/reconnect.js';   // P393: the five-second rule (one constant for every 「连不上」)
import { parseAgentId } from './proto/wire.js';
import { SCAN_CONSTRAINTS, SCAN_FALLBACK, SCAN_SLOW_MS, scanFrame, loadQrDecoder } from './js/scan.js';   // F29 (ADR-A177)
import { hiddenTooLong } from './js/microphone.js';   // security r1 L3: the bounded wait behind a permission dialog
import { classifyScan, RV_PREFIX } from './proto/wire.js';
import * as rvpair from './js/rvpair.js';   // P190 (§27): be scanned on the pairing screen; scan a new device from a paired one
import * as cardsync from './js/cardsync.js';   // P203 (§29.1): rebuild the cards from the computer's snapshot
import * as cardReceipt from './js/card-receipt.js';
import * as upgcard from './js/upgcard.js';     // P203 (§29.2): the upgrade confirmation card
import * as copycode from './js/copycode.js';   // P292: one copy behaviour for every code / pre
import * as pairpage from './js/pairpage.js'; // P210: the numbered method cards of 「连上你的电脑」

import { registerLayer, initLayers, TOP_RANK } from './js/layers.js';
import { initOntop } from './js/ontop.js';   // P551: confirmation cards on the top tier, with focus
import { initCardPlace } from './js/cardplace.js';   // 0.26.9 #472: every popped card under the reply card
import { initEdgeBack } from './js/edgeback.js';   // P302: left-edge swipe = back on every sub-page
import { wireTopFit } from './js/topfit.js';      // P340: header icon gaps follow the gear's margin on narrow screens
import { applyViewport, watchViewport } from './js/viewport.js';

const $ = el;
initControlGestures();

// ---------------------------------------------------------------- Agent display name (host → device {"t":"status",…,"name"})
// The name the owner gave this Agent: in the reply card's header (where relay named its target), in the menu
// (#brand-name) and as the tab title; "Agent J" when the host sends none. Untrusted display text: textContent only;
// format / surrogate / private-use / unassigned characters dropped, whitespace folded to one space, other control
// characters dropped, ≤ 32 code points. Cached in the host record (IndexedDB "host") for cold starts.
const DEFAULT_NAME = 'Agent J';
const NAME_MAX = 32;
let agentName = null;                                // null = the default
function cleanName(v) {
  if (typeof v !== 'string') return null;
  const s = v.slice(0, 512).replace(/[\p{Cf}\p{Cs}\p{Co}\p{Cn}]/gu, '').replace(/\s+/gu, ' ').replace(/\p{Cc}/gu, '').replace(/ {2,}/g, ' ').trim();
  const cps = Array.from(s);
  return (cps.length > NAME_MAX ? cps.slice(0, NAME_MAX).join('').trimEnd() : s) || null;
}
export function displayAgentName(name = agentName) {
  const raw = typeof name === 'string' ? name.trim() : '';
  if (!raw || raw.replace(/\s/gu, '').toLowerCase() === 'agentj') return DEFAULT_NAME;
  return raw.toLowerCase().startsWith('agent j - ') ? raw : `Agent J - ${raw}`;
}
function renderName() {
  $('brand-name').textContent = displayAgentName();
  $('agent').textContent = displayAgentName();
  document.title = agentName ? displayAgentName() : t('meta.title');
}
function setAgentName(v, save = true) {
  const n = cleanName(v);
  const changed = n !== agentName;
  agentName = n;
  renderName();
  if (save && seats.SEAT) { seats.setInstallHints({ name: n || '' }); if (state === 'ready' && persists()) seats.remember(seats.SEAT, n || ''); }
  if (save && changed && session.channel()) saveName(session.channel(), n).catch(() => { /* only a cache */ });
}
async function saveName(channel, name) {
  await dbEditHost((h) => h && h.approved && h.channel === channel && (h.name ?? null) !== name && { ...h, name });
}

// Read the pairing fragment first thing and strip it from the URL / history (it carries the one-time PSK).
let pendingLink = null;
if (location.hash.startsWith('#p=')) {
  pendingLink = location.hash;
  history.replaceState(null, '', location.pathname + location.search);
}
// §17.1 / §17.7: m.agentj.app/friends opens the friends page on this phone's paired session; `#add=AJ-…` (a friend's share
// link or QR) prefills 「加好友」 and is stripped from the address bar at once. Nothing of it is sent anywhere until the owner taps.
const FRIENDS_PATH = '/friends';
let wantFriends = seats.routeOf() === FRIENDS_PATH;
let pendingAdd = null;
let pendingCard = false;           // P73: `/friends#card` (the /my-agent-id answer's link) opens 「我的名片」
function takeAddHash() {
  if (location.hash === '#card') { pendingCard = true; history.replaceState(null, '', location.pathname + location.search); return true; }
  if (!location.hash.startsWith('#add=')) return false;
  let raw = '';
  try { raw = decodeURIComponent(location.hash.slice(5)); } catch { /* a broken escape: keep it empty */ }
  pendingAdd = parseAgentId(raw) || raw.slice(0, 40);
  history.replaceState(null, '', location.pathname + location.search);
  return true;
}
if (takeAddHash()) wantFriends = true;
// P190 (§27): a new device's code opened by the system camera (`#j=…`): this page approves it once it is paired and ready.
let pendingRv = null;
function takeRvHash() {
  if (!location.hash.startsWith(RV_PREFIX)) return false;
  pendingRv = location.origin + '/' + location.hash;
  history.replaceState(null, '', location.pathname + location.search);
  return true;
}
takeRvHash();
function openFriendsWanted() {
  if (!wantFriends) return false;
  wantFriends = false;
  $('pair-friends').hidden = true;
  const add = pendingAdd; pendingAdd = null;
  const card = pendingCard; pendingCard = false;
  friends.open(add ? 'add' : card ? 'card' : 'list', add);
  return true;
}
// P73: a link to this page's own friends screens inside a reply (the /my-agent-id answer: …/friends#add=… · …/friends#card)
// opens the screen in place — no reload, no new tab, nothing sent.
const OWN_FRIENDS = /^https:\/\/m\.agentj\.app\/friends(?:\?[^#]*)?#(card|add=[A-Za-z0-9-]{1,40})$/;   // brand/lang.js may add ?lang=
document.addEventListener('click', (e) => {
  const a = e.target instanceof Element ? e.target.closest('a[href]') : null;
  if (!a || state !== 'ready') return;
  const href = a.getAttribute('href') || '';
  const own = OWN_FRIENDS.exec(href) || (href.startsWith(location.origin + '/friends#') ? OWN_FRIENDS.exec('https://m.agentj.app' + href.slice(location.origin.length)) : null);
  if (!own) return;
  e.preventDefault();
  if (own[1] === 'card') friends.open('card');
  else { let raw = own[1].slice(4); try { raw = decodeURIComponent(raw); } catch { /* keep */ } friends.open('add', parseAgentId(raw) || raw.slice(0, 40)); }
}, true);

// P575 (#390): the state-change / 全部完成 sounds come with no gesture of their own; iOS (and Chrome's autoplay rule) only
// lets a page play after the owner touched it. The page's first tap or key builds and unlocks the players (js/sfx.js
// unlock, the same one Send calls) — once.
const UNLOCK_EVENTS = ['pointerup', 'touchend', 'keydown'];
function unlockSounds() { sfx.unlock(); for (const e of UNLOCK_EVENTS) removeEventListener(e, unlockSounds, true); }
for (const e of UNLOCK_EVENTS) addEventListener(e, unlockSounds, true);

// ---------------------------------------------------------------- state / views
let state = 'idle';
Object.defineProperty(window, '__ajState', { get: () => state, enumerable: false, configurable: false });
let statusKey = ['st.idle'];
// P129: a drop from a ready session is first retried silently. For up to QUIET_MS the screen keeps looking connected (no
// grey page, no 「正在恢复连接…」, no stale line) while the session reconnects underneath; sends already go to the offline
// queue (connected() reads `state`, which is updated at once). Only a reconnect that takes longer is shown.
// P393: the window is the link gate (js/reconnect.js): DOWN_DEBOUNCE_MS of foreground time, started again when the page
// comes back to the front; the relay's 「Agent J 主机离线」 waits it out too. During it only the dots say so (data-relink).
const QUIET_MS = DOWN_DEBOUNCE_MS;
let quietPaint = false, painted = 'idle';
const link = createGate({ ms: QUIET_MS, onChange: (v) => {
  clearInterval(followTick); followTick = v === 'up' ? 0 : setInterval(followSession, 1000);
  document.body.toggleAttribute('data-relink', v === 'quiet');
  if (v === 'down') { quietPaint = false; paintStatus(); rescue.onLinkDown(); }
  else settings.connectionChanged(state === 'ready', v === 'quiet');
  conndlg.update();
} });
/** Foreground / resume / network change: a drop that is not over gets a fresh silent window (no flash on unlock). */
function wakeLink() { link.restart(); followSession(); }
// R-0103 (chairman 12-11 「为啥要用户手动刷新啊」): the screen follows the session, never the other way round. A ready session
// is shown connected — on every frame it hears (session onLive, the heartbeat's pong included) and once a second while the
// link gate is not up — whatever a late or superseded path painted last. Nothing to click, nothing to reload.
let followTick = 0;
function followSession() { if (state !== 'ready' && session.isReady()) setStatus('ready', 'st.ready'); }
let downSince = 0, hintTimer = 0, knownHost = { plat: null, boot: null };   // P287: see paintOffHint
// 0.31.2 clone-guard (SPEC §5): the relay said the host is down because a copy of it on another computer reported itself
// (session.js onHostCloned). Only the words change: #connDlg says why (conn-dlg.js `cloned`), the P287 「电脑睡着了？」 line
// stays away (wrong advice for a copy). Any later status without the reason clears it.
let hostCloned = false;
function setStatus(s, key, vars) {
  state = s;
  statusKey = [key, vars];
  if (s === 'ready' || s === 'idle' || s === 'revoked') downSince = 0;
  else if (s === 'waiting-host' && key === 'st.hostDown' && !downSince) downSince = Date.now();
  // P393: the relay saying the computer itself is offline (st.hostDown) waits out the window like our own drop does (a
  // relay deploy, a phone back from the lock screen: the computer is back a second later).
  const down = s === 'connecting' || s === 'waiting-host';
  if (down && (painted === 'ready' || quietPaint)) {
    if (link.drop()) { quietPaint = true; elevate.forgetInput(); relay.connLost(); stuckSession.connection(false); }
    if (quietPaint) return;
  }
  if (down && PAIRED_VIEWS.includes(view)) link.drop();   // a paired page starting without a link
  if (!down) { quietPaint = false; link.up(); }
  paintStatus();
}
function paintStatus() {
  const s = state, key = statusKey[0], vars = statusKey[1];
  painted = s;
  const st = $('status');
  st.dataset.state = s;
  st.textContent = plain(t(key, vars));
  const on = s === 'ready';
  mainThread.connection(on);
  stuckSession.connection(on);
  onShareReady(on);
  snap.S.conn = on;
  $('meta').hidden = !on;
  relay.setConn(on, st.textContent);
  settings.connectionChanged(on, !on && link.state() === 'quiet');
  paintOffHint();
  renderLogo();
  rerender();
  conndlg.update();
}
// P287: 「电脑离线」 for a while → one line in the page's own words on why and what to do (js/offhint.js). Only the relay's
// "computer offline" counts (our own network drop is 「正在恢复连接…」), only on the chat screen, never while connected.
function paintOffHint() {
  clearTimeout(hintTimer); hintTimer = 0;
  const box = $('offHint');
  const down = state === 'waiting-host' && statusKey[0] === 'st.hostDown' && view === 'chat' && downSince && !hostCloned;
  const key = down ? hintKey(knownHost, Date.now() - downSince) : null;
  box.hidden = !key;
  box.textContent = key ? plain(t(key)) : '';
  if (down && !key) hintTimer = setTimeout(paintOffHint, Math.max(250, downSince + HINT_AFTER_MS - Date.now()));
}
async function learnHost() {
  const k = hostKind(session.peer);
  if (!k.plat) return;                                 // an older computer says nothing: keep what we knew
  knownHost = k;
  await dbEditHost((h) => h && h.approved && h.channel === session.channel() && (h.plat !== k.plat || h.boot !== k.boot) && { ...h, ...k });
}
dbGet('host').then((h) => { if (h && h.approved && !knownHost.plat) knownHost = hostKind(h); }).catch(() => { /* no storage: the general line */ });
onLang(() => paintOffHint());
let view = null;
let backToSettings = false;   // P187: see leavePage()
const VIEWS = { pair: 'pair-view', scan: 'scan-view', models: 'models-view', sas: 'sas-view', mem: 'mem-view', act: 'act-view', tasks: 'tasks-view', friends: 'friends-view', bots: 'bots-view', setup: 'setup-view', revoked: 'revoked-view', error: 'error-view' };
const PAIRED_VIEWS = ['chat', 'mem', 'act', 'tasks', 'models', 'friends', 'bots', 'setup'];
function show(v) {
  if (v !== view) relay.stopSpeech();
  view = v;
  pagefind.close();
  if (v !== 'pair') rvpair.stopCode();
  if (v === 'chat') backToSettings = false;
  document.body.dataset.view = v;
  for (const [k, id] of Object.entries(VIEWS)) $(id).hidden = k !== v;
  $('unpair').hidden = !PAIRED_VIEWS.includes(v);
  $('scan-repair').hidden = $('unpair').hidden;
  for (const id of ['open-mem', 'open-act', 'open-tasks', 'open-models', 'open-friends', 'open-bots', 'open-setup']) $(id).hidden = !PAIRED_VIEWS.includes(v);
  // the address follows the friends page (m.agentj.app/friends can be bookmarked); leaving it for another paired view goes back to /
  // P545: on a seat's page the same routes live under /<seat id>/ (seats.routePath / routeOf)
  if (v === 'bots') history.replaceState(history.state, '', seats.routePath('/bots')+location.search);
  else if (v !== 'bots' && PAIRED_VIEWS.includes(v) && seats.routeOf() === '/bots') history.replaceState(history.state, '', seats.BASE+location.search);
  if (v === 'friends' && seats.routeOf() !== FRIENDS_PATH) history.replaceState(history.state, '', seats.routePath(FRIENDS_PATH) + location.search);
  else if (v !== 'friends' && PAIRED_VIEWS.includes(v) && seats.routeOf() === FRIENDS_PATH) history.replaceState(history.state, '', seats.BASE + location.search);
  push.renderA2hs(v);
  renderPhoneEnvironment();
  renderLogo();
  conndlg.update();
}
function renderLogo() { paintHeader(); if (view === "chat") rerender(); }
let renderQueued = false;
function rerender() {
  if (renderQueued) return;
  renderQueued = true;
  queueMicrotask(() => { renderQueued = false; relay.render(snap.snapshot()); sessionHelp.render({connected:state === 'ready', status:snap.S.status, agent:snap.S.agent}); });
}

function deviceLabel() {
  return describeDevice(navigator.userAgent, push.standalone(), t);
}

// The client only ever talks to our relay: relay.agentj.app, or the legacy alpha-relay.agentjarvis.net that pairing links
// from not-yet-updated hosts still carry (one version cycle). A pasted link cannot move this device to somebody else's
// relay + host (CSP connect-src enforces the same on this origin). A page served from 127.0.0.1 exists only in tests.
const RELAY_HOSTS = ['relay.agentj.app', 'alpha-relay.agentjarvis.net'];
function allowRelay(url) {
  const u = new URL(url);
  const ours = u.protocol === 'wss:' && !u.port && RELAY_HOSTS.includes(u.hostname);
  // localhost too (F20): WebAuthn refuses an IP address as rp id, so the passkey tests serve the page as localhost
  if (['127.0.0.1', 'localhost'].includes(location.hostname)) return ours || (['ws:','wss:'].includes(u.protocol) && u.hostname === '127.0.0.1');
  return ours;
}

// The legacy web host (alpha-web.agentjarvis.net) still serves this page for one version cycle: a phone paired there keeps
// its keys in that origin's IndexedDB and keeps working there. A visitor with no pairing there goes to the new origin with
// path + query + fragment intact (a #p= pairing link arrives whole; it was only stripped from this page's history).
const LEGACY_WEB_HOST = 'alpha-web.agentjarvis.net';
const WEB_ORIGIN = 'https://m.agentj.app';
async function leaveLegacyHost() {
  if (location.hostname !== LEGACY_WEB_HOST) return false;
  let paired = false;
  try { const h = await dbGet('host'); paired = !!(h && h.approved); } catch (e) { if (isStorageError(e)) return false; /* unknown: stay (N-W1); no storage at all → nothing to keep here */ }
  if (paired) return false;
  reloadGuard('seat.origin', {mode:'replace', url:WEB_ORIGIN + location.pathname + location.search + (pendingLink ?? location.hash)});
  return true;
}
const parsePairing = (input) => parseLink(input, undefined, allowRelay);

// ---------------------------------------------------------------- session hooks
let lastSeq = 0;
function onHostGone() {
  cardReceipt.clear();
  voiceCall.reset();
  snap.S.asks.clear(); snap.S.qs.clear(); snap.S.order = [];   // the host re-sends every request still open after ready
  controls.clearGrants();
  // P392: retain pending/running ids until authoritative cards sync or a terminal receipt.
  contacts.clear({ keepForward: true });              // P184: open contact cards come again after ready
  secretout.clear({ keepOpened: true });              // F32: and open pickup cards (a value on screen stays)
  longtask.clear();                                   // 0.18: the host re-sends open opening cards after ready
  clearSpecialApprovals();
  logincard.clear();
  browserProfile.clear();
  wechat.reset();                                  // P114: the host re-sends open sign-in cards after ready
  helpcard.clear();                                   // P411: … and open screen-help cards
  assistTerminal.gone();
  termhook.gone();                                    // P408: the terminal rode that session — the host has closed it
  pkpeer.gone();                                      // P547: open approval cards come again after ready
}
session.configure({
  setStatus,
  deviceLabel,
  resume,
  loginQrCli: logincard.CLI_CAP,
  helloExtra: () => {
    const x = { since: lastSeq };
    if (snap.S.hist.last) x.hist = { epoch: snap.S.hist.epoch, last: snap.S.hist.last };
    return x;
  },
  onSas: (code) => { $('sas').textContent = code; delete $('sas-view').dataset.mode; sasWords(reversePairing); show('sas'); setStatus('awaiting-approval', 'st.awaiting'); },
  // P153 (§3.3): the host put a card on the paired remotes — nothing to type; the code stays as the one to compare
  onPairWait: () => { $('sas-view').dataset.mode = 'card'; setStatus('awaiting-approval', 'st.awaitingRemote'); },
  async onApproved(ctx) {
    knownHost = { plat: null, boot: null };           // P287: a new computer; its ready says what it is
    // dk = this browser's device public key: a later page that finds the pairing but another device key knows the browser
    // lost the key (0.15.1) instead of failing the resume and calling it "removed"
    const host = { relay: ctx.relay, channel: ctx.channel, hostPub: ctx.hostPub, approved: true, dk: b64u((await deviceKey()).pub), pairedAt: Date.now(),
      pn: b64u(crypto.getRandomValues(new Uint8Array(12))) };   // which pairing this is (store.js pairingTag); never leaves this browser
    const live = () => session.current()?.ctx === ctx;
    if (!live()) throw new Error('superseded');
    if (restoringPasskey) host.pk = true;         // P198: restored with a passkey, so the taken-over page can offer it again
    if (restoringPasskey && pkCred) seats.setInstallHints({ pk: pkCred });   // P545: the installed seat app asks for this one
    setPairingHere(null);
    await forgetLocal();                              // a new pairing starts empty: nothing of the previous computer goes to it
    // the computer has approved: a store that is busy for a moment must not cost the pairing. But a late save never lands on the
    // computer paired after this one
    const how = await bootRead(() => saveHost(host, live, undone), false);
    if (how === 'superseded') throw new Error('superseded');
    setPairingHere(host);
    if (how === 'saved') {                            // 'newer': the marks belong to the pairing that stays stored, not to this one
      markPaired(true);
      dropOldCopy(seats.unpaired());
      seats.pairedAnew();                             // a new pairing: the only thing that ends 「本席位已解绑」 …
      seats.seatId(ctx.channel).then(seats.reopened).catch(() => {});   // … also for the seat it belongs to, when made on the root page
    }
    ticketComing = true; ticketQueue(renew.clear);   // P122: the host sends this pairing's ticket right after (an old host: none)
    // Persistence permission is optional: never hold the pairing handshake on it.
    askPersist().then(() => checkPhoneEnvironment(true)).catch(() => {});
    $('pair-wiped').hidden = true;
    $('pair-error').hidden = true;
    setAgentName(null, false);                        // a new pairing: its name comes with the host's first status
    snap.synthReset(); snap.S.hist = { epoch: 0, first: 0, last: 0, count: 0 }; relay.historyReset(0);
    fivePages.clear();
    lastSeq = 0; controls.panel !== 'chat' && controls.openPanel('chat');
    return host;
  },
  onReady() {
    session.onGenEnd(session.gen(), relay.speechOffline);
    backfillPairing().catch(() => { /* only a hint for later */ });
    staleMark().catch(() => { /* only a mark */ });
    learnHost().catch(() => { /* only a hint for later */ });
    restoringPasskey = false; pkTakeover = false; outageRestore = false; outageRecovery = null;
    if (movePending) { movePending = false; clearTimeout(moveTimer); toastAction(t('sxf.bound'), t('p574.aiLogin'), () => settings.openAuth(), 20000); }   // P547: followed the seat to the new host
    if (!ticketComing) ticketCheck().catch(() => {});
    ticketComing = false;
    onHostGone();
    controls.openPanel(controls.panel);
    setStatus('ready', 'st.ready');
    if(seats.routeOf()==='/bots') bots.open();
    seatReady().catch(() => { /* the seat address is a convenience */ });
    openFriendsWanted();
    reversePairing = false;
    if (pendingRv) { const c = pendingRv; pendingRv = null; rvpair.approve(c).catch(() => {}); }
    if (readyCh && readyCh !== session.channel()) { snap.clearSettledApprovals(); controls.resetHold(); }
    passkey.setChannel(session.channel());            // P566 (#350): own-key get() asks only for this computer's keys
    readyCh = session.channel();                      // P566 review N1: the computer the cards on screen came from
    if (!api.canSign()) api.initSign().catch(() => {});   // N-W2: the approval key could not be read at load — read it now
    pkhandin.again();                                 // P565 追加 A: a passkey result whose answer the last drop swallowed
    api.myDeviceId().then((id) => { pkpeer.onReady(id); rerender(); });   // P561 追加 11: a replaced remote id drops its old request
    relay.onReady();
    cmdrun.onReady();                                 // P393: 「连不上」 on the command card turns into 「已恢复连接」
    paintPkRow();                                     // P539: the stored 本机通行密钥 state of THIS computer
    rescue.onReady();                                 // P332: rescue mode on / off; a repair that dropped the link and came back
    if (!session.peer.rescue) {                       // P332: the rescue watchdog answers nothing else — ask it nothing else
      fivePages.refresh();
      setupcard.onReady();
      accounts.onReady();
      authrescue.onReady();                           // a sign-in run that a restarted service no longer knows
      setTimeout(() => cardsync.sync(true), 1200);    // P203: after the host's own replay — fills gaps, drops cards that ended
    }
    // P189: the file cards' 「转发到邮箱」 icon (P183, mailfwd.js) opens P184's dialog — only on a host with `contacts`
    registerMailForward(contacts.forwardAvailable() ? (req) => contacts.openForward({ mid: req.mid, name: req.name }) : null);
    blobs.onReconnect([]);
  },
  onApp,
  onUiError: (e, t) => { document.body.dataset.uiError = `${t}: ${e && e.message}`; },
  onHostDown: onHostGone,
  onLive: followSession,
  onHostCloned: (on) => { hostCloned = on === true; paintOffHint(); conndlg.update(); },
  onRevoked: revoked,
  onPairFailed: pairFailed,
  onRestoreFailed: pkFailed,
  onProtocolFail(wasPair, e, phase) {
    noteFailure(`${wasPair ? 'pair' : 'resume'}/${phase}`, e);
    if (e && e.name === 'NotSupportedError') return fatal(noCrypto());
    if (keyUnusable(e)) return fatalKey();
    setStatus('error', 'st.error');
    showError(wasPair ? 'error.pairBad' : 'error.dataBad', wasPair ? 'error.back' : 'error.reconnect', wasPair ? 'idle' : 'resume');
  },
});
snap.configure({
  prepareOwnerConfirm: (target) => controls.signed('fr_set', target, { t: 'fr_set', ...target }),
  onHistoryHint: (hint) => relay.historyHint(hint),
  onChange: (reset) => { if (reset) relay.historyReset(snap.S.hist.epoch); rerender(); },
  onTurn: (p) => { relay.upsertTurn(p); assist.onTurn(p); },   // 0.26.9 #468: a task's reply grows in the assist feed too
});
api.onState((m) => relay.onSayState(m));
controls.configure({ faceId: settings.faceIdStep, show, estopChanged: () => { relay.onEstop(); rerender(); rescue.onEstopChange(); stuckSession.refresh(); }, friends: () => friends.refresh(), bots: () => bots.refresh() });
setkeys.configure();
bots.configure({openPanel:controls.openPanel});
setupcard.configure({ openPanel: controls.openPanel, view: () => view, syncCards: () => cardsync.sync(true) });
friends.configure({ openPanel: controls.openPanel, leave: () => leavePage(), agentName: () => displayAgentName(), foldCard: (id, quiet) => relay.foldEnded(id, quiet) });
api.configureKeyCards({ open: elevate.openSecret, reopen: elevate.reopenSecret });
elevate.configure({ onSecretSaved: (name, verified) => {
  keys.saved(name, verified);
  settings.ttsKeySaved(name);
}, recover: () => cardsync.sync() });
contacts.configure({ openSettingsMail: () => settings.openMail() });   // P184: no mailbox yet → Settings → 邮件通道
upgcard.configure({ upgrade: () => api.upgradeNow() });   // P203: 「现在升级」 = this phone's signed /update
authrescue.configure({ openAuth: () => settings.openAuth(), resumeSwitch: (label) => { settings.close(); if (controls.panel !== 'chat') controls.openPanel('chat'); relay.saySwitchTo(label); } });   // P288: the chat's 「现在续期」 banner → Settings → AI 登录救援
loginsheet.configure({ openAuth: () => settings.openAuth() });   // 0.26.9 (#464): the chat's login sheet → 其他登录方式
qresume.configure();                                           // P314: ✕ on the quota banner = qr_cancel
assist.configure({ turns: () => relay.loadedTurns(), reply: () => relay.replyCtx() });          // 0.26.9 #468 (§B3): the feed reads a task's reply from the loaded history
ownerHosts.init();
budget.init();                                                      // 0.26.9 §E3: Settings → 安全 → 预算
setCacheBytes(media.cacheSize);                                // layout diagnostic: the media cache's size, a number, nothing else
rescue.configure({                                             // P332: 紧急修复 — the block, ≡ 重置连接, /reset, the banner
  openSettings: () => settings.openRescue(),
  linkState: () => (session.isReady() ? 'up' : link.state() === 'quiet' ? 'quiet' : 'down'),   // P393: wait out a blink
  toChat: () => { settings.close(); if (controls.panel !== 'chat') controls.openPanel('chat'); },
});
api.configureApprovalReview(onApp);
api.setUpgradeFlow(() => upgcard.start());                 // ≡ /update and Settings ask the computer first
stuckSession.init({ estopOn: () => controls.estop.on, repair: rescue.repairNow, repairRun: rescue.repairRun, whyLine: rescue.whyLine,
  toast: (text, kind) => executionToast(text, 4200, kind) });   // 0311: the reply card's disc + Stop while stuck
rescue.onChange(stuckSession.refresh);
api.setStopRedirect(stuckSession.stopRedirect);

const voiceCall = mountCall({send: m => session.sendApp(m), ready: () => session.isReady(), lang});

// Only hosts since 0.31.19 reserve the cwd marker and reject agent-supplied copies.
let hostSignsCwd = false;
function onApp(m) {
  if (m.t === 'call_capability') { voiceCall.capability(m); return; }
  if (m.t === 'call_event') { voiceCall.event(m); return; }
  if (api.route(m) || blobs.handle(m) || media.handle(m)) return;
  if (m.t === 'assist_state') { assistTerminal.onState(m); if (m.scope === 'terminal') return; }
  if (m.assist === true && typeof m.t === 'string' && m.t.startsWith('term_')) return;   // 0.26.9 #468 (§B3): nothing terminal-shaped from the helper — never the owner's terminal
  switch (m.t) {
    case 'pair_guide': showPairGuide(m.kind); return;
    case 'cmds_state': settings.setRunCmds(m.names, m.harnesses); rerender(); return;
    case 'preferences': hostSignsCwd = [0,1].includes(compareVersion(m.host?.version, '0.31.19')); ownerHosts.capability(m.host); setHostVersion(m.host?.version); relay.hostVersionIs(m.host?.version, m.host?.platform); relay.applyPreferences(m.value); settings.setPrefs(m.value, m.host); setupcard.setIsolation(m.host?.isolation); rerender(); if(m.problem)relay.configProblem(m.problem.error); return;
    case 'status': mainThread.set(m.main_thread); setAgentName(m.name); document.body.dataset.goalActive = m.goal_active === true ? '1' : '0'; wechat.channelStatus(m); snap.setStatus(m); stuckSession.set(m.stuck); settings.agentSeen(m.agent); renderTg(); return;   // 0390: the harness in use stays on in 「停用的 AI」
    // P150 (§22): who works in the background (display only)
    // P575: 在办 empty → 全部完成
    case 'busy': busy.setBusy(m); relay.cueTasks(busy.currentCounts().task_count); return;
    case 'res': busy.setRes(m); return;              // P181 (§22.1): the load card's five resources (only while it is open)
    case 'theme': applyTheme(m); rerender(); relay.paintChrome(); return;   // P169 (§23): repaint now (logo, status bar)
    case 'ask': {
      const newCard = snap.addAsk(m);
      if (newCard) { frontAsk(m); rosterbind.ensureForCeremony(m).catch(() => {}); }
      cardReceipt.observe(m, snap.S.asks.get(m.id), newCard);
      return;
    }
    case 'approval_questioned': specialQuestioned(m); snap.approvalQuestioned(m); relay.approvalQuestioned(m); return;
    case 'ask_done': {
      const card = snap.S.asks.get(m.id);
      relay.approvalEnded(m.id); friends.answerDone(m); snap.askDone(m, true); relay.approvalResult(card);
      if (!snap.S.asks.has(m.id)) passkey.endPrompt('ask:' + m.id);
      cardReceipt.drop('ask', m.id); pkhandin.answered('ask:' + m.id); rosterbind.grantEnded(m.id);
      return;
    }
    case 'answer_refused': {
      // 0304 R-F5: a same-owner grant from a remote not on the roster yet — the binding prompt, the card stays open (never 「没生效」)
      const bind=m.why==='roster_binding_required'&&(snap.S.asks.get(m.id)?.tool||m.ask?.tool)==='agentj secret grant'?rosterbind.grantRefused(m):null;
      pkhandin.answered('ask:' + m.id);
      const text=relay.answerRefused(m,bind?.text);friends.answerRefused(m);snap.answerRefused(m);if(!bind?.quiet)toast(text,5000);return;}
    case 'pair_ev': settings.onPairEv(m); return;    // P153 (§3.3): how the pairing this remote opened went
    case 'bots_tool_request': bots.toolRequest(m); return;
    case 'bots_proposal': bots.proposal(m); return;
    case 'jcard_fitness_notice': fitnessNotice(m); return;
    case 'jcard_open': fivePages.pushOpen(m.id, m.at); return;   // P360 (§34): `agentj card open` — go to that card / place
    case 'roster_bind_offer': rosterbind.offer(m).catch(() => {}); return;
    case 'roster_bind_res': { const g = rosterbind.grantWaiting(); rosterbind.result(m); if (m.ok === true) { snap.retryPairingPreparation(); if (g) relay.clearRefusal(g); } return; }
    case 'owner_grant_notice': friends.ownerGrantNotice(m); return;
    case 'fr_changed': friends.changed(m); return;   // §17.7: something changed on the computer → the friends page re-reads
    case 'hook_changed': webhooks.changed(); return;   // P366: a webhook changed on the computer → the open Webhook page re-reads
    case 'elev': if (m.kind === 'login' && m.assist_gid) { assistTerminal.onElev(m); return; } if (m.kind === 'login') termhook.msg(m); else elevate.add(m, hostSignsCwd); return;   // F17 (§11) · P408: the terminal's login card stays in its page
    case 'auth_rescue': authrescue.onPush(m); return;   // P258 (§31)
    case 'acct_view': accounts.onPush(m); return;       // 0.31.22: background Codex reset_credits refresh after fast-view write
    case 'quota_resume': qresume.onPush(m); return;     // P314 (§32)
    case 'rescue': rescue.onRescue(m); return;          // P332 (§33): the rescue watchdog answers instead of Agent J
    case 'ark_plan': rescue.onArkPlan(m); return;
    case 'reset_done': rescue.onDone(m); return;        // P332: a repair's end that reached this remote without its request
    case 'reset_step': return;                          // (steps of another remote's repair: its own card shows them)
    case 'elev_progress': if (m.state === 'running' && m.phase === 'started') passkey.endPrompt('elev:' + m.id); elevate.progress(m); pkhandin.answered('elev:' + m.id); return;   // P566: the host took the handed-in answer
    case 'elev_out': elevate.output(m); return;        // P406 (§11.2): a running sudo command's masked output (the strip)
    case 'elev_done': passkey.endPrompt('elev:' + m.id); if (assistTerminal.onElevResult(m)) { pkhandin.answered('elev:' + m.id); return; } termhook.msg(m); elevate.done(m); pkhandin.answered('elev:' + m.id); return;
    case 'elev_refused': if (assistTerminal.onElevResult(m)) { pkhandin.answered('elev:' + m.id); return; } termhook.msg(m); elevate.refused(m); pkhandin.answered('elev:' + m.id); return;   // ADR-A163: Face ID not accepted, the card stays open
    case 'assist_term_event': assistTerminal.onEvent(m); return;
    case 'assist_report': assistTerminal.onReport(m); return;
    case 'assist_state': assist.onState(m); return;      // 0.26.9 #468 (§B2): a grant is active / over → the banner on every page
    case 'assist_notice': assistTerminal.onNotice(m); assist.onNotice(m); return;    // 0.26.9 #468: granted / connected / closed / expired / taken back / blocked
    case 'assist_task': assist.onTask(m); return;        // 0.26.9 #468 (§B3): a task the helper sent to this Agent, as it moves → the read-only feed
    case 'owner_hosts_state': ownerHosts.onState(m); return;
    case 'budget_state': budget.onState(m); return;     // 0.26.9 §E3: the day / month budget (Settings → 安全 → 预算)
    case 'msg_steered': relay.onSteered(m); return;      // 0.26.9 #471 (§D): an owner message went into the running turn → 「已插入当前这一轮」
    case 'term_prefill_res': case 'term_out': case 'term_confirm': case 'term_sudo': case 'term_close': termhook.msg(m); return;   // P408 (§38)
    case 'term_bang': case 'term_go': termhook.msg(m); return;   // P414 (§38.12 / §38.13): a 「!」 line's answer · the Agent opens the terminal
    case 'elev_grants': elevate.grants(m); return;     // #116 (§11.1): 10-minute same-class approvals + 「收回授权」
    case 'elev_auto': elevate.auto(m); return;         // #116: ran under that approval, no card
    case 'ct_card': contacts.card(m); return;         // P184 (§25): save / complete a contact (the owner's tap)
    case 'ct_card_done': contacts.cardDone(m); return;
    case 'ct_card_err': contacts.cardErr(m); return;
    case 'form_draft_res': forms.onDraftRes(m); return;   // P212 (§29): the computer kept a Deep Dive draft
    case 'pk_offer': offerPasskey(m).catch(() => {}); return;    // F20 (§12)
    case 'pk_peer_done': case 'pk_peer_ask': case 'pk_peer_close': case 'pk_peer_answer_res': pkpeer.handle(m); if (m.t === 'pk_peer_close') passkey.endPrompt('peer:' + m.id); if (m.t === 'pk_peer_answer_res') pkhandin.answered('peer:' + m.id); return;   // P547: another remote approves · P566: its handed-in answer
    case 'seat_xfer_state': seatxfer.onState(m); return;   // P547: the transfer code was issued / revoked / used
    case 'host_moved': hostMoved(m).catch(() => {}); return;    // P547: the seat moved to a new Agent J host
    case 'setup_card': setupcard.card(m); return;     // P115: the first-run checklist (host snapshot)
    case 'browser_profile_card': browserProfile.add(m); return;
    case 'browser_profile_done': browserProfile.done(m); return;
    case 'devs': case 'dev_pending': case 'dev_pair_end': if (m.t === 'devs') noteRemotes(m); if (!rvpair.onRemotes(m)) settings.onRemotes(m); return;   // P171 (§24) · P190 (§27)
    case 'secret_out': secretout.add(m); return;       // F32 (§18): a pickup card (no value)
    case 'secret_out_val': secretout.value(m); pkhandin.answered('sout:' + m.id); return; // the value, after Face ID, to this session only
    case 'secret_out_done': passkey.endPrompt('sout:' + m.id); secretout.done(m); pkhandin.answered('sout:' + m.id); return;
    case 'secret_out_err': secretout.failed(m); pkhandin.answered('sout:' + m.id); return;
    case 'wechat_state': wechat.route(m); relay.onForwardChanged(); return;
    case 'login_qr': logincard.add(m); return;          // P114: a sign-in QR card (only the QR, never chat history)
    case 'login_qr_done': logincard.done(m); return;
    case 'login_qr_state': logincard.state(m); return;
    case 'login_qr_err': logincard.failed(m); return;
    case 'help_card': helpcard.add(m); return;          // P411: a screen-help card (QR / screenshot, never chat history)
    case 'help_end': helpcard.end(m); return;
    case 'help_err': helpcard.failed(m); return;
    case 'pk_reg_res': pkSaved(m).catch(() => {}); return;
    // P552 (#325 ①): this remote just got its key while 「全放行」 is set but not in force → one tap confirms it again
    case 'approval_resign': if (typeof m.text === 'string') toastAction(m.text.slice(0, 300), t('p552.resign'), () => settings.resign(), 12000); return;
    case 'pk_state': pkStateGot(m).catch(() => {}); return;   // P539: this remote's own passkey — none / local / borrowed / unknown
    case 'preauth': settings.preauth(m); return;              // P539: Settings → 安全 → 「免问的动作」
    case 'automation_grants': settings.automationGrants(m); return;   // #0304 A3: Settings → 安全 → 「自动化外发授权」
    case 'draft_restore': draftBack(m); return;               // P539 (#299): 「改一改再发」 — the words go back into the box (never logged)
    case 'lt_card': longtask.add(m); return;          // 0.18 (§20): the one opening card
    case 'lt_done': longtask.done(m); return;
    case 'lt_res': longtask.res(m); return;
    case 'lt_caps': longtask.showCaps(m); return;      // 「我的 Agent 会什么」
    case 'rt': gotTicket(m); return;                  // P122 (§12.1): this phone's renewal ticket → the HttpOnly cookie
    case 'question': {
      const newCard = !snap.S.qs.has(m.id);
      snap.addQuestion(m);
      cardReceipt.observe(m, snap.S.qs.get(m.id), newCard);
      return;
    }
    case 'upg_target_card':
    case 'upg_card': upgcard.add(m); return;         // P203 (§29.2): what an upgrade now would interrupt — the owner decides
    case 'upg_card_done': upgcard.done(m); return;
    case 'question_done': snap.questionDone(m); cardReceipt.drop('question', m.id); return;
    case 'auto': controls.showAuto(m); return;        // #562: legacy host event, audit-only, no notice/unread
    case 'grant': controls.setGrant(m); return;
    case 'grant_end': controls.endGrant(m.id, m.why); return;
    case 'push_key': push.gotPushKey(m.k); return;
    case 'push_state': push.gotPushStatus(m.on, m.r, m.restore_existing); return;
    case 'estop_state': controls.setEstop(m); if(m.on===true)forgetDownloads(); snap.S.estop = { ...controls.estop }; return;
    case 'hold_state': controls.setHold(m); return;
    case 'hist_read': relay.ownerRead(m); return;
    case 'hist_meta': snap.setMeta(m); relay.historyMeta(); relay.ownerRead(m); return;
    case 'hist_turn': snap.pushTurn(m); return;
    case 'pend_list': case 'pend_res': pendingCards.onMessage(m); return;   // §10.2c: the 待审批 list
    case 'meter': snap.setMeter(m); return;
    case 'models': snap.setModels(m); if (view === 'models') renderModels(); return;
    case 'msg':                                       // a host without p33 (§8): chat entries become in-memory pages
      if (Number.isInteger(m.seq)) lastSeq = m.seq;
      snap.synthMsg(m, api.myIdSync());
      return;
    default:                                          // unknown app message types are ignored (forward compatible)
  }
}

// error view: texts are keys so a language switch re-renders them
let errorKeys = null;
// coldstart-1222: what led to an error page, kept on the page (<body data-fail>) for whoever looks at it next: where in the
// start-up, after how long, in front or not, and the error's own name. Names only: nothing the computer or the owner said.
const failures = [];
function noteFailure(stage, e) {
  failures.push({ stage, ms: Math.round(performance.now()), fg: document.visibilityState !== 'hidden', net: navigator.onLine !== false,
    err: e?.name || typeof e, ...(e?.why ? { why: e.why } : {}), ...(e?.cause?.name ? { cause: e.cause.name } : {}) });
  if (failures.length > 8) failures.splice(4, 1);          // the first ones tell the cause, the last ones how it stands
  document.body.dataset.fail = JSON.stringify(failures);
}
function renderError() {
  if (!errorKeys) return;
  fillText($('error-text'), t(errorKeys[0]));
  $('retry').textContent = t(errorKeys[1]);
}
function showError(textKey, btnKey, action) {
  errorKeys = [textKey, btnKey];
  renderError();
  $('retry').dataset.action = action;
  show('error');
}
function pairFailed() {
  setStatus('error', 'st.pairFail');
  showError('st.pairFail', 'error.back', 'idle');
}
// Removed by the computer (§10.14, P33-X13): the session ends, and the drafts, the input history, the key that sealed them,
// the tray and anything queued are deleted from this phone at once; the screen says so when there was an unsent draft.
/** A phone paired before 0.15.1 has neither the marker nor `dk`: the first ready resume proved its key, record both. */
async function backfillPairing() {
  if (!wasPaired()) markPaired(true);
  const dk = b64u((await deviceKey()).pub);
  const h = await dbEditHost((h) => h && h.approved && typeof h.dk !== 'string' && h.channel === session.channel() && { ...h, dk });
  if (isTag(h, pairingTag(pairingHere()))) setPairingHere(h);
}
/** Connected on a seat's page with a pairing made by an older version of this page (which does not know the marks): its
 *  「本席位已解绑」 is over. A record found with that mark there is a new pairing: '1' is only written after the old one is gone. */
async function staleMark() {
  const m = seats.unpaired();
  if (!seats.SEAT || m[0] !== '1') return;
  const h = await dbGet('host');
  if (h && h.approved && h.channel === session.channel() && !undone(h) && seats.unpaired() === m) seats.pairedAnew();
}
// why (0.15.1, PROTOCOL §3 `removed`): 'replaced' = a newer pairing took this phone's place on a full computer.
async function revoked(why = 'revoked', moved = false) {
  session.closeSession();
  relay.stopSpeech();                                 // no reading falls back to the device once this computer is gone
  setStatus('idle', 'p392.disconnected');             // before any wait: a slow storage never leaves "connected" on the screen
  const own = pairingHere() || lastHost() || await dbGet('host').catch(() => null), tag = pairingTag(own), gone = why !== 'replaced';
  const hadDraft = !!$('input').value.trim() || !!(await dbGet('draft').catch(() => null));
  let kept = await forgetLocal();
  // this computer no longer knows the phone: the record stays only to say so after a reload (no resume, no network);
  // a new QR for the same computer pairs again (main() resumes instead only for a still-approved pairing)
  const h = await dbEditHost((cur) => isTag(cur, tag)   // another tab's new pairing stays, with this computer too
    && (cur.approved || cur.removed !== why || !!cur.removedMoved !== moved) && { ...cur, approved: false, removed: why, removedMoved: moved }).catch(() => { kept = false; return own; });
  takeoverWith = null;
  // P545: as in forgetHost() — the root's moved copy goes BEFORE the page says it was removed
  const mine = isTag(h, tag);
  let note = '';
  if (mine || !h) { markPaired(false); ticketQueue(renew.clear); }   // P122: a removed / replaced phone's ticket is dead on the host anyway
  if (gone && (mine || !h)) { const m = leftover(own); seats.setUnpaired(m); if (seats.SEAT) seats.forgetSeat(seats.SEAT); note = await endUnpair(kept, m); }
  else if (gone) note = !kept ? 'unpair.leftover' : h.approved ? 'unpair.other' : '';   // another tab has paired anew: say that it stays
  const replaced = why === 'replaced';
  setStatus('revoked', replaced ? 'st.replaced' : 'st.revoked');
  $('revoked-title').dataset.i18n = replaced ? 'revoked.replacedTitle' : 'revoked.title';
  $('revoked-lead').dataset.i18n = replaced ? 'revoked.replacedLead' : 'revoked.lead';
  applyStatic($('revoked-view'));
  show('revoked');
  $('revoked-draft').hidden = !hadDraft;
  twoid.paint($('revoked-twoid'), why, moved);
  $('takeover-note').hidden = true;
  $('takeover-pk').hidden = true;
  if (note) takeoverNote(note);
  if (replaced) renderTakeover(mine && { ...h, approved: false, removed: why }).catch(() => { $('takeover-pk').hidden = true; });
}
// An enrollment receipt can be lost after the host has saved the credential. Let the owner explicitly
// ask the platform authenticator. The host verifies the assertion before approving the recovery.
let takeoverWith = null;
async function renderTakeover(h) {
  const b = $('takeover-pk'), lead = $('revoked-lead');
  const ok = !!h && h.removed === 'replaced' && !!(await signKey()) && (await passkey.supported());
  if (view !== 'revoked' || state !== 'revoked') return;
  takeoverWith = ok ? h : null;
  if (ok) pkPrep = await passkey.prepareRestore((await deviceKey()).pub, (await signKey()).pub);
  b.hidden = !ok;
  lead.dataset.i18n = ok ? 'revoked.takeoverLead' : 'revoked.replacedLead';
  fillText(lead, t(lead.dataset.i18n));
}
function takeoverNote(key) {
  const n = $('takeover-note');
  n.dataset.k = key;
  n.textContent = t(key);
  n.hidden = false;
}
/** Unpair / re-pair / revoke / a new pairing (§10.14, P33-X02 / X13). In-memory first, in the same tick (no await before it):
 *  uploads, queued and in-flight sends, the tray, the quote, the field and ↑↓ history; then the sealed records and their key.
 *  → false = the sealed records may still be there. */
async function forgetLocal() {
  cardReceipt.clear();
  snap.clearSettledApprovals();
  showPairGuide(null);
  pkhandin.reset();                                   // P566 review N3: no hand-in of the old pairing goes out after it
  forgetShare();
  relay.forgetLocal();
  friends.forget();
  snap.S.touched.clear(); snap.S.handledWaiting = false;
  blobs.forgetAll();
  hostSignsCwd = false;
  elevate.clear();
  contacts.clear();
  secretout.clear();
  longtask.clear();
  clearSpecialApprovals();
  logincard.clear();
  wechat.reset();
  helpcard.clear();
  setupcard.clear();
  browserProfile.clear();
  return await wipeLocal();
}
// ios-camera-pair-0313: no WebCrypto X25519 → the words for this platform (an iPhone needs iOS 17, not another browser)
const noCrypto = () => noCryptoKey(navigator.userAgent, navigator.maxTouchPoints);
function fatal(key) {
  session.closeSession();
  setStatus('error', 'st.unusable');
  showError(key, 'error.retry', 'reload');
}
// 0.30.84 M4 (chairman 2026-11-22): the device key record is there but cannot be used (store.js StorageError
// 'device-unusable' — never a timeout, never a failed read). Reloading cannot mend it, so the error page's one button becomes
// 「重置本机密钥」 (the same #retry, no new element): only after the owner confirms in the shared confirm sheet does
// store.resetDeviceIdentity() re-check and delete this page's broken key and pairing record; the page then loads again as an
// unpaired browser (the normal pairing screen). Cancel changes nothing.
const keyUnusable = (e) => isStorageError(e) && e.why === 'device-unusable';
function fatalKey() {
  session.closeSession();
  setStatus('error', 'st.unusable');
  showError('error.keyBad', 'error.keyReset', 'keyreset');
}
async function onKeyReset() {
  if (!await confirmSheet(t('error.keyResetTitle'), t('error.keyResetText'), t('error.keyResetYes'))) return;
  try { await resetDeviceIdentity(); } catch (e) {
    // refused because the state is no longer "present but unusable" (another tab reset or paired first): the reload shows
    // what is there now; a read that failed or timed out: nothing was deleted, say so and stay
    if (!(isStorageError(e) && e.why === 'reset-refused')) { toast(t('fr.ask.failed'), 5000, 'error'); return; }
  }
  reloadGuard('key.reset', {manual:true});
}
// N-W1 (audit 2026-11-22): the pairing screen only when the read COMPLETED and found no approved pairing. A read that failed
// or timed out (StorageError) says nothing about the pairing: the page stays where it is and the reconnect ladder tries
// again — each rung reads the store afresh (store.js opens a new connection after a failure).
async function resume() {
  // unpaired here (maybe in another tab), the old record is only not deleted yet: never connect with it, and say so
  const stay = (key) => { if (!unpairing) stayUnpaired(key); };
  const mem = pairingHere() || lastHost(), old = seats.markTag(seats.unpaired());   // (another one in memory: a newer pairing, read below)
  if (unpairing || seats.unpairPending() && (!old || !mem?.approved || isTag(mem, old))) return stay();
  let host, remembered = false;
  try { host = await dbGet('host'); } catch (e) {
    if (!isStorageError(e)) throw e;
    remembered = true;   // 0311: the pairing this page held a moment ago (store.js), only while the paired marker stands (unpair / removal clears it)
    host = lastHost();
    if (!host?.approved || host.movedTo || !wasPaired()) { if (!session.current() && !session.retryInfo().nextAt) session.scheduleReconnect(); return; }
  }
  if (!host || !host.approved) { showIdle(); return; }
  const copy = await unpairedCopy(host, remembered);  // the root page: unpaired on its seat's page, this is what is left of it
  if (unpairing || undone(host)) return stay();
  if (copy === 'gone') { if (!session.current() && !session.retryInfo().nextAt) session.scheduleReconnect(); return; }   // until storage says what there is now
  if (copy) return stay(copy);
  if (movedAway(host)) return followSeat(host.movedTo);
  setPairingHere(host);
  prepareOutageRecovery(host).catch(() => {});
  setAgentName(host.name, false);                     // the cached name, shown before the connection is up
  show(controls.panel === 'chat' ? 'chat' : controls.panel);
  session.openSession('resume', { relay: host.relay, channel: host.channel, hostPub: new Uint8Array(host.hostPub) });
}

// ---------------------------------------------------------------- pairing input
let pairBegun = false;                                // a pairing was started on this page (main() must not end it)
function startPairing(input) {
  let p;
  try { p = parsePairing(input); } catch {
    showIdle();
    const err = $('pair-error');
    delete err.dataset.k;
    fillText(err, t('pair.badLink'));   // P292: `agentj pair` → code + ⧉
    err.hidden = false;
    return;
  }
  pairBegun = true;
  $('pair-link').value = '';                          // the link carries the one-time PSK
  $('pair-error').hidden = true;
  rvpair.stopCode();
  show('pair');
  if (!seats.SEAT) { session.openSession('pair', p); return; }
  // P545: a seat's page pairs only its own seat; another computer's link opens that seat's page (the link goes along)
  const raw = String(input).trim(), at = raw.indexOf('#p=');
  linkOpening = true;
  Promise.all([seats.seatId(p.channel), ownHost().catch(() => null)]).then(([id, own]) => {
    // the same 8 letters but another channel (40 bits can be searched for): never replaces this seat's pairing
    if (id === seats.SEAT && own && own.approved && own.channel !== p.channel) { pairFailed(); return; }
    if (id === seats.SEAT) return openPairing('pair', p);
    else reloadGuard('seat.pair', {mode:'assign', url:seats.seatHref(id) + (at >= 0 ? raw.slice(at) : '#p=' + raw)});
  }, () => pairFailed()).finally(() => { linkOpening = false; });
}
/** A pairing (or a passkey sign-in) starts. On a seat's page its device key stays what it is until that is through: another tab may be
 *  about to take the root page's pairing over, key and all. */
function openPairing(mode, ctx) {
  if (!seats.SEAT) { session.openSession(mode, ctx); return; }
  linkOpening = true;
  return new Promise((begun, no) => {
    keepKeys(() => { api.initSign().catch(() => {}); session.openSession(mode, ctx); linkOpening = false; begun(); }, session.pairing).catch(no);
  });
}
// P190 (§27): this page was scanned by a paired remote, which handed it the pairing link: same pairing, other words on the
// code screen (compare the 6 digits with the remote's card instead of typing them on the computer).
let reversePairing = false;
function sasWords(rv) {
  for (const [id, k] of [['sas-title', 'title'], ['sas-lead', 'lead'], ['sas-note', 'note']]) {
    const n = $(id);
    n.dataset.i18n = (rv ? 'sas.rv' : 'sas.') + (rv ? k[0].toUpperCase() + k.slice(1) : k);
    fillText(n, t(n.dataset.i18n));
  }
}
function pairFromRemote(link) {
  reversePairing = true;
  startPairing(link);
}
function showIdle() {
  session.closeSession();
  setAgentName(null, false);
  show('pair');
  setStatus('idle', 'st.idle');
  controls.resetHold();
  reversePairing = false;
  rvpair.showCode().catch(() => {});
  $('pair-rv').hidden = !pendingRv;
  $('pair-friends').hidden = !wantFriends;
  renderPk().catch(() => { $('pk-restore').hidden = true; });
  renderSeatPick();
}

// ---------------------------------------------------------------- F20 passkey (PROTOCOL §12): no second pairing
// Register: once, after a pairing (the host sends pk_offer only then), one sheet; 「以后再说」 changes nothing and the
// question never comes back for this pairing (host record `pkAsked`). The system Face ID sheet must follow the tap, so
// nothing slow runs between 「保存」 and navigator.credentials.create.
// F32: 「设置 Face ID」 on a pickup card asks for an offer even after 「以后再说」 (pkForce, one offer).
let pkForce = false;
let readyCh = null;                                   // P566: the channel of the last ready session (null until the first)
/** P555: this remote's key is on the Agent J host's record but not placed (pk_state unknown + a self-check challenge):
 *  one Face ID tap proves it here — no other remote. NOT async before get() (iOS gesture rule). → null when there is
 *  nothing to check, else a promise: true = 已设好, false = go on to a new key. */
function selfCheck() {
  const c = pkNow && pkNow.ch === session.channel() && pkNow.s === 'unknown' ? pkNow.chk : null;
  if (!c || !passkey.canAssert()) return null;
  const ch0 = pkNow.ch;
  pkNow.chk = null;                                   // one challenge, one try (the host sends a fresh one with pk_state)
  let p;
  try { p = passkey.approve(unb64u(c.fa_ch), c.fa, true, 'local'); } catch (e) { p = Promise.reject(e); }   // 'local': is it HERE (no QR)
  return p.then(async (fa) => {
    const { aa, ...proof } = fa;
    let m = await session.ask1({ t: 'pk_check', n: c.n, fa: proof, ...(aa ? { aa } : {}) }, 'pk_check_res', 10000);
    // P566 (#364): the sheet cost the socket — the Agent J host keeps the challenge per device, so it is answered on the next one
    if (m.t === 'offline' && await session.whenReady(30000) && session.channel() === ch0) m = await session.ask1({ t: 'pk_check', n: c.n, fa: proof, ...(aa ? { aa } : {}) }, 'pk_check_res', 10000);   // review N2: the same computer
    if (m.ok === true && m.s === 'local') { toast(pkassist.withBio('p555.pk.checked'), 4000); return true; }
    return false;
  }, () => false);
}
// P566 (#346, 董事长 10-28 18:5x: 「已设好」 had no way to check or redo it): 「测试一下」 = one Face ID tap over the Agent J
// host's check challenge (pk_check, the P555 self-check — kept per device, so a drop of the socket behind the sheet does not
// lose it); a pass changes nothing. A rejected credential can use the same set-up, without unpairing.
let testingFaceId = false;
function testFaceId() {
  if (testingFaceId) return;
  const ch0 = session.channel();
  if (!ch0 || !pkNow || pkNow.ch !== ch0 || pkNow.s !== 'local' || !passkey.canAssert()) {
    testPkNotice('p566.pk.testNone'); return;
  }
  const reset = () => { setupFaceId().catch(() => {}); };
  testingFaceId = true;
  (async () => {
    let m = { t: 'timeout' };
    for (let attempt = 0; attempt < 2; attempt++) {
      // Never use pk_state's prefetch: a Settings page can stay open beyond CHECK_TTL.
      const c = await session.ask1({ t: 'pk_check_ch' }, 'pk_check_ch_res', 10000);
      if (c.t !== 'pk_check_ch_res' || !c.n || !c.fa || !c.fa_ch || session.channel() !== ch0) break;
      let fa;
      try { fa = await passkey.approve(unb64u(c.fa_ch), c.fa, true, 'local'); }
      catch (e) {
        const result = pkTestBrowserError(pkassist.errName(e));
        testPkNotice(result.key, false, result.retry ? testFaceId : null);
        return; // A cancelled or missing credential is not an expired host challenge.
      }
      if (session.channel() !== ch0) break;
      const { aa, ...proof } = fa;
      const answer = { t: 'pk_check', n: c.n, fa: proof, ...(aa ? { aa } : {}) };
      m = await session.ask1(answer, 'pk_check_res', 10000);
      if (m.t === 'offline' && await session.whenReady(30000) && session.channel() === ch0)
        m = await session.ask1(answer, 'pk_check_res', 10000); // Same device, same assertion, unchanged verifier.
      if (session.channel() !== ch0) return;
      if (m.why !== 'no_check') break; // Only explicit expiry warrants another biometric prompt, once.
    }
    const result = pkTestResult(m);
    testPkNotice(result.key, result.success, result.setup ? reset : result.retry ? testFaceId : null, result.setup);
  })().catch(() => testPkNotice('p566.notSent', false, testFaceId)).finally(() => { testingFaceId = false; });
}
function testPkNotice(key, success = false, action = null, setup = false) {
  const wide = !!action || key === 'p0378.pk.testOrigin';
  const box = notify({kind:success?'success':'warn', text:pkassist.withBio(key), shape:wide?'rect':'circle',
    ms:wide?10000:5000, actions:action?[{label:t(setup?'p0300.pk.setup':'p539.fail.retry'),fn:action}]:[]});
  if (!box) return;
  document.body.appendChild(box); // Settings' transformed scroll container cannot clip this viewport notice.
  box.dataset.pkTest = '1';
  if (wide) { box.classList.remove('rect'); box.classList.add('square'); }
}
// P561 追加 11/12: 「这个浏览器不支持 Face ID」 only when this browser cannot make a key at all (passkey.setupSupport) — never the
// pickup card's 「请到…手机上领取」 (sout.noFaceId), never a word that the owner said no
async function setupFaceId() {
  const checked = selfCheck();
  if (checked && (await checked)) return;
  if ((await passkey.setupSupport()) !== 'yes') { await checkPhoneEnvironment(); renderPhoneEnvironment(true); toast(t('p561.pk.unsupported'), 5000); return; }
  pkForce = true;                                     // P547: a "direct" answer (the owner's first device) is followed by pk_offer
  const how = await pkpeer.startPeerSetup();
  if (how !== 'direct' && how !== 'legacy') pkForce = false;   // peer offers carry `peer` and never need the force
}
/** A host from before P547 answers no pk_peer_req: the direct offer as before. */
function legacyOffer() {
  pkForce = true;
  session.sendApp({ t: 'pk_offer_req' }).catch(() => { pkForce = false; toast(t('elev.fail'), 3000); });
}
/** P564: this remote's 8-byte passkey tag (the head of its install id for the channel) — one user handle per remote. */
const bindRosterRegistration = async (reg, ch = session.channel()) => {
  const dev = await api.myDeviceId();
  const signed = await bindRegistration(reg, dev, await signKey(), location.hostname);
  await rosterbind.remember(signed, dev, ch, location.hostname);
  return signed;
};
const pkTag = async (ch) => unb64u(await installId(ch)).slice(0, passkey.TAG_LEN);
/** What register() needs, read before the 「保存」 tap (P547 peer offers: create() must follow the tap with nothing slow). */
async function regOpts() {
  const h = await dbGet('host');
  if (!h || !h.approved || h.channel !== session.channel()) return null;
  const ri = passkey.relayIndex(h.relay);
  if (ri < 0 || (await passkey.setupSupport()) !== 'yes') return null;   // P561 追加 11: the same test as 「在本机设置」
  return { relayIndex: ri, channel: h.channel, hostPub: h.hostPub, tag: await pkTag(h.channel), name: agentName ?? DEFAULT_NAME, displaySuffix: t('pk.computer') };
}
pkpeer.configure({
  openSettings: () => pkassist.scrollToPkRow({ setupFallback: false }),
  channel: () => session.channel(), device: () => api.myDeviceId(), sendBootstrap: (o) => session.sendApp(o),
  ask: (o, want, ms) => session.ask1(o, want, ms), send: (o) => (o && o.t === 'pk_reg' ? pkhandin.handIn(o)   // P565 追加 A: a made key is handed in, never lost with the socket
    // P566 (#364): an approval of another remote's set-up carries this remote's Face ID — handed in the same way (≤ 2 min)
    : o && o.t === 'pk_peer_answer' && o.ok ? pkhandin.put('peer:' + o.id, { send: (g) => session.sendApp(o, g), until: Date.now() + 120000, ch: readyCh }).then((ok) => { if (!ok) throw new Error('offline'); })   // review N1: the computer the card came from
    : session.sendApp(o)),
  approve: (ch, fa, id) => passkey.approve(passkey.forCard(ch, 'peer:' + id), fa),
  prepareAsk: async (m) => introductionChallenge(m, session.channel(), await api.myDeviceId()),
  // P550 (P545 × P547): a key made after another remote's approval is this seat's Home Screen passkey hint too (pkSaved);
  // register() still reaches navigator.credentials.create in the tap's tick (no await before it)
  register: (n, o) => passkey.register(n, o).then(reg => bindRosterRegistration(reg, o.channel)).then((reg) => { pkRegId = reg.id; return reg; }),
  notSaved: () => pkassist.osKey('pk.notSaved'),   // P550: P539's per-system steps on the peer path too
  supported: async () => (await passkey.setupSupport()) === 'yes', canAssert: passkey.canAssert, regOpts, legacy: legacyOffer,
  unsupported: () => toast(t('p561.pk.unsupported'), 5000),   // P561 追加 11: setting up, not picking up (sout.noFaceId)
  restart: () => setupFaceId(),                       // P547: pk_reg_res peer_required → the same entry as 「设置 Face ID」
});
secretout.configure({ setupFaceId });
keys.configure({ setupFaceId });   // P352: 拷贝 / 删除 on a phone without a passkey offer the same F20 setup
sessionHelp.configure({ repair: () => { settings.openRescue(); cmdrun.run('reconnect'); }, supported: () => cmdrun.supports('reconnect') });
cmdrun.configure({ setupFaceId, openTerminal: (cmd) => termhook.open(cmd), showChat: () => { settings.close(); controls.openPanel('chat'); } }); // P361: 「执行」 on a phone without a passkey — the same F20 offer · P408: 「在终端里打开」
termhook.configure({ setupFaceId, openSettings: () => { if (!settings.isOpen()) settings.open(); }, openRescue: () => settings.openRescue(), changed: () => { cmdrun.paint(); relay.repairChanged(); },
  attach: (f) => relay.attachShot(f, true), insert: (s) => relay.insertText(s), goChat: () => { if (settings.isOpen()) settings.close(); } });   // P408 · P414: 截屏发到聊天 / 放回输入框
vaultrow.configure({ setupFaceId });   // P414
pkassist.configure({ setupFaceId, openSettings: () => { if (!settings.isOpen()) settings.open(); } });   // P539: 「在本机设置」 — the same F20 offer · P561 追加 14/17: scrollToPkRow
// P539: the computer's word on this remote's passkey; kept with the host record (like h.pk) so Settings shows it at once
let pkNow = null;   // {ch, s}: only shown for the computer that said it
function paintPkRow() {
  const here = pkNow && pkNow.ch === session.channel();
  pkassist.paintPkRow(here ? pkNow.s : null, { row: $('set-pk-row'), label: $('set-pk-state'), note: $('set-pk-note'), setupBtn: $('set-pk-setup'), oldBtn: $('setup-faceid'), failed: passkey.failedHere(),
    acts: $('set-pk-acts'), testBtn: $('set-pk-test'), canTest: !!(here && pkNow.s === 'local') && passkey.canAssert() });   // P566 (#346)
  renderPhoneEnvironment();
}
// P550 (p198): the host record's passkey fields are read-modify-written one at a time — pk_state arrives right after pk_reg_res
// and an older snapshot must not put pk:true back to false
let hostQ = Promise.resolve();
function updHost(fn) {
  const r = hostQ.then(() => dbEditHost(fn));
  hostQ = r.catch(() => {});
  return r;
}
async function pkStateGot(m) {
  const s = pkassist.pkState(m.s);
  if (!s) return;
  passkey.setOwnState(s);   // P555 d: every own-key get() says where to look (Touch ID here, not a phone QR)
  const chk = (s === 'unknown' || s === 'local') && typeof m.fa === 'string' && typeof m.fa_ch === 'string' && typeof m.n === 'string' ? { fa: m.fa, fa_ch: m.fa_ch, n: m.n } : null;
  pkNow = { ch: session.channel(), s, chk }; paintPkRow();   // P555: chk = the one-tap self-check (memory only) · P566: 「测试一下」 too
  await updHost((h) => h && h.approved && h.channel === session.channel() && h.pkState !== s && { ...h, pkState: s });
}
function draftBack(m) {
  const r = pkassist.draftRestore(m);
  if (r.text !== null) { if (settings.isOpen()) settings.close(); show('chat'); relay.putBackDraft(r.text); }
  toast(t(r.key), 3600);
}
let phoneEnvironment = null, phoneHintAfterPair = false, phoneHintDismissed = false;
function renderPhoneEnvironment(force = false) {
  const e = phoneEnvironment;
  const hint = $('phone-env');
  hint.hidden = !(e?.warn && (view === 'pair' || view === 'error' || force || (phoneHintAfterPair && !phoneHintDismissed && state === 'ready')));
  if (e) $('phone-env-text').textContent = t('phoneEnv.' + e.platform) + (e.platform === 'ios' && !e.platformAuth ? '\n\n' + t('phoneEnv.iosAuth') : '');
  $('phone-env-dismiss').hidden = view === 'pair' || view === 'error';
  $('setup-faceid').hidden = !PAIRED_VIEWS.includes(view) || $('setup-faceid').dataset.pkRow === '1';   // P539: the 本机通行密钥 row has its own button
}
async function checkPhoneEnvironment(afterPair = false) {
  phoneEnvironment = await probeEnvironment({ua: navigator.userAgent, touch: navigator.maxTouchPoints,
    storage: navigator.storage, supported: passkey.supported, probe: async () => {
      const key = 'p98-storage-probe';
      try { await dbPut(key, true); return await dbGet(key) === true; }
      finally { await dbDel(key).catch(() => {}); }
    }});
  if (afterPair) { phoneHintAfterPair = true; phoneHintDismissed = false; }
  renderPhoneEnvironment();
}
async function offerPasskey(m) {
  if (pkhandin.busy()) return;                        // P565 追加 A: a made key is being handed in — no second sheet over it
  if (m.peer) { pkForce = false; await pkpeer.onOffer(m); return; }   // P547: approved by another remote — no re-ask, no replace
  const forced = pkForce; pkForce = false;
  // P198: the computer offers this only to a device without a passkey (after a pairing, a ticket restore): remember that
  const h = await updHost((h) => h && h.approved && !forced && h.pk !== false && h.channel === session.channel() && { ...h, pk: false });
  if (!h || !h.approved || (h.pkAsked && !forced) || h.channel !== session.channel()) return;
  const ri = passkey.relayIndex(h.relay);
  const nonce = unb64u(m.n);
  if (ri < 0 || nonce.length !== 32 || (await passkey.setupSupport()) !== 'yes') return;   // P561 追加 11
  await updHost((c) => c && { ...c, pkAsked: true });
  const name = agentName ?? DEFAULT_NAME;
  const tag = await pkTag(h.channel);
  const yes = await confirmSheet(t('pk.askTitle'), t('pk.askText'), t('pk.save'), false, t('pk.later'), '', 'grow');
  if (!yes) return;
  let reg;
  // cancelled / refused by the system (iPhone: no iCloud Keychain → no passkey can be saved): nothing changes; say why once
  try { reg = await passkey.register(nonce, { relayIndex: ri, channel: h.channel, hostPub: h.hostPub, tag, name, displaySuffix: t('pk.computer'), replace: m.replace || null }); } catch { toast(t(pkassist.osKey('pk.notSaved')), 8000); return; }   // P539: Android / Mac / Windows get their own steps
  try { reg = await bindRosterRegistration(reg, h.channel); } catch { toast(t('pk.saveFail'), 7000); return; }
  pkRegId = reg.id;
  pkhandin.handIn(reg, Date.now(), h.channel);        // P566 (#363): bound to the computer it was made for, never to a gap's null
}
// P565 追加 A: create()'s result survives the socket the system drops behind the fingerprint sheet (js/pkhandin.js)
let approveHanding = false;                           // P566 (#364): the held 「正在补交…」 of an approval hand-in
api.configureApprove({ handing: () => { approveHanding = true; notify({ kind: 'progress', text: t('p566.handing'), ms: 0 }); },
  handed: () => { if (approveHanding) { approveHanding = false; toastOff(); } } });
pkhandin.configure({ gen: () => session.gen(), channel: () => session.channel(), send: (reg, g) => session.sendApp(reg, g),
  waiting: () => notify({ kind: 'progress', text: pkassist.withBio('p565.pk.handing'), ms: 0 }), failed: () => toast(t('pk.saveFail'), 8000) });
async function pkSaved(m) {
  const handed = !!(pkhandin.answered() || {}).waited; if (handed) toastOff();   // P565 追加 A: it waited for a reconnect → 「已设好」
  if (pkpeer.onRegRes(m)) return;                     // P547: peer_required → the 「另一台批准」 flow starts by itself
  const first = pkpeer.saved(m.ok === true);          // P547 (§5): the account's first key → 「再在另一台设备加一把」
  if (m.ok !== true) {
    // P550 (#323 补): the system made the key but the computer did not take it — say why and the one way on (another remote
    // approves, then this device makes it again; the same user handle replaces the key left behind in the password manager)
    pkRegId = null;
    return toastAction(t(pkassist.regWhy(m.why)), t('pkp.setupHere'), () => { setupFaceId().catch(() => {}); }, 12000);
  }
  passkey.clearFailed(pkRegId);                       // P561: a new key of this device's own — asked for first; 「钥匙找不到了」 goes with the old one
  toast((handed ? pkassist.withBio('p565.pk.handedIn') : t('pk.saved')) + (first ? ' ' + t('pkp.addAnother') : ''), first || handed ? 9000 : undefined);
  if (m.ok && pkRegId) seats.setInstallHints({ pk: pkRegId });   // P545: this seat's passkey, for its Home Screen app (P547 peer keys too)
  pkRegId = null;
  await updHost((h) => h && h.approved && h.channel === session.channel() && { ...h, pk: true });
  friends.passkeySaved().catch(() => {});   // 0304 r2: a 「同一个主人」 start that was waiting for this passkey goes on by itself
}
// P547 (PASSKEY-SEAT-MODEL §3 ④): the old host checked the new host's arrival with the transfer code and says where this
// remote goes now. Same device keys (the new host took them over with the handover list); a new computer, no passkey there
// yet. Not connected within MOVE_MS → one notice with 「扫码配对新主机」 (the pairing screen).
// P547 review M2: never silent — each remote asks first 「席位已转到新主机「名」（HH:MM）。让这台遥控器切过去吗？」. Only
// 「切过去」 rewrites the stored pairing and reconnects; 「留在这里」 changes nothing (the old host keeps serving until its seat
// certificate ends) and the same move is not asked again (0.26.9 #434: kept in the stored pairing, so not after a reload either).
const MOVE_MS = 25000;
let movePending = false, moveTimer = 0, moveAsking = '';
const moveStayed = new Set();
async function hostMoved(m) {
  const mv = parseHostMoved(m, allowRelay);
  const h0 = await dbGet('host');
  if (!mv || !h0 || !h0.approved || h0.channel !== session.channel() || mv.channel === h0.channel) return;
  const key = moveKey(h0.channel, mv.channel);
  if (moveAsking === key || moveStayed.has(key) || stayedHere(h0, key)) return;   // the host may say it again (reconnect): one sheet, one answer; 0.26.9 #434: also after a reload
  moveAsking = key;
  let go = false;
  try {
    go = await confirmSheet(t('hmv.askTitle'), t('hmv.ask', { name: displayAgentName(mv.name || null), time: movedAt(mv.at ? mv.at * 1000 : Date.now()) }), t('hmv.go'), false, t('hmv.stay'));
  } finally { moveAsking = ''; }
  if (!go) { moveStayed.add(key); await updHost((h) => h && h.channel === h0.channel && withStay(h, key)).catch(() => {}); return; }
  const h = await dbGet('host');                      // re-read: the pairing may have changed while the sheet was open
  // … and it may change (unpaired here or in another tab) at every wait below: both writes check the record they replace
  const same = (cur) => cur && cur.approved && cur.channel === h.channel;
  if (!h || !h.approved || h.channel !== h0.channel || h.channel !== session.channel()) return;
  // P550 (P545 × P547): a seat's page is named by its channel; the new host's channel names another seat → its records go to
  // that seat's page (this one remembers where, like the root page's movedTo) and that page connects, with the same wait
  if (seats.SEAT) {
    const nid = await seats.seatId(mv.channel);
    const moving = Date.now();
    let copied = false, wrote = false;
    const copy = { ...movedRecord(h, mv), moving };
    try { if (nid !== seats.SEAT) { wrote = await copyToSeat(nid, copy, seats.unpairPending(nid) ? seats.markTag(seats.unpaired(nid)) : null); copied = true; } } catch { copied = false; }   // storage refused: in place, as on the root page
    if (copied) {
      // unpaired meanwhile: the copy just written to the new seat must not connect it again; one that will not go is marked there
      // (and this seat no longer points there: a page sent to a seat without a pairing could not connect at all)
      const back = ({ movedTo, ...rest }) => ('movedTo' in h ? { ...rest, movedTo: undefined } : rest);   // (the key itself says something: leftover)
      const undo = async () => {
        if (wrote) await dropSeatCopy(nid, moving).catch(() => seats.setUnpaired(leftover(copy), nid));
        await dbEditHost((cur) => cur && cur.movedTo === nid && back(cur)).catch(() => {});
      };
      let now;
      try { now = await dbEditHost((cur) => same(cur) && { ...cur, movedTo: nid }); } catch (e) { await undo(); throw e; }   // it stays with the old computer: no second pairing on the new seat
      if (!now || now.movedTo !== nid) return undo();
      await ticketQueue(renew.clear);                 // this seat's renewal ticket was the old computer's
      if (seats.unpaired()) return undo();
      if (wrote) seats.pairedAnew(nid);         // the new seat is paired now
      seats.forgetSeat(seats.SEAT); seats.remember(nid, mv.name || '');
      reloadGuard('seat.move', {mode:'replace', url:seats.seatHref(nid)});
      return;
    }
  }
  const now = await dbEditHost((cur) => same(cur) && movedRecord(cur, mv));
  if (!now || now.channel !== mv.channel) return;     // unpaired or paired elsewhere meanwhile: nothing moves
  setPairingHere(now);
  ticketQueue(renew.clear);                           // the old computer's renewal ticket is void; the new one issues its own
  knownHost = { plat: null, boot: null };
  toast(t('hmv.moved', { name: displayAgentName(mv.name || null) }), 5000);
  setAgentName(mv.name || null, false);
  snap.synthReset(); snap.S.hist = { epoch: 0, first: 0, last: 0, count: 0 }; relay.historyReset(0);
  fivePages.clear();
  lastSeq = 0;
  onHostGone();
  movePending = true;
  clearTimeout(moveTimer);
  moveTimer = setTimeout(moveFailed, MOVE_MS);
  await resume();
}
function moveFailed() {
  if (!movePending) return;
  movePending = false;
  if (state === 'ready' || state === 'revoked') return;
  confirmSheet(t('hmv.failTitle'), t('hmv.failed'), t('hmv.rescan')).then((yes) => { if (yes) forgetHost().catch(() => {}); });
}
// Restore: on the empty pairing screen, one button when this browser has Face ID / a platform authenticator. The new
// device key + approval key exist already (main() made them); the challenge binds the passkey's answer to them.
let pkPrep = null;
let outageRecovery = null, outagePrompt = false, outageRestore = false;
async function prepareOutageRecovery(host) {
  if (!session.repeatedRefusals()) { outageRecovery = null; return; }
  if (outageRecovery && outageRecovery.host.channel === host.channel && Date.now() - outageRecovery.prep.ts < 180000) return;
  const sk = await signKey();
  if (!sk || !(await passkey.supported())) return;
  const prep = await passkey.prepareRestore((await deviceKey()).pub, sk.pub);
  outageRecovery = { host, prep };
  conndlg.update();
}
let pkCred = null;
let pkRegId = null;                                   // P545: the passkey just registered (pk_reg_res says whether it was saved)
let pkAny = false;                                    // P545: this seat's own passkey was not on this device: the next tap asks for any
async function renderPk() {
  const b = $('pk-restore');
  const sk = await signKey();
  if (view !== 'pair' || state !== 'idle' || !sk || !(await passkey.supported())) { b.hidden = true; return; }
  pkPrep = await passkey.prepareRestore((await deviceKey()).pub, sk.pub);
  // P545: the root page of a browser that has opened two or more seats lists them (「选择要连接的席位」) instead of asking
  // the system for any passkey — each seat's page then asks for its own one
  b.hidden = view !== 'pair' || state !== 'idle' || (!seats.SEAT && seats.knownSeats().length >= 2);
}
async function pkRestore(takeover = false, outage = null) {
  pkTakeover = takeover;
  let prep = outage ? outage.prep : pkPrep;
  if (!prep || Date.now() - prep.ts > 4 * 60 * 1000) prep = await passkey.prepareRestore((await deviceKey()).pub, (await signKey()).pub);
  pkPrep = null;
  let a;
  const allow = pkAny ? [] : seats.passkeyHint();   // P545: a seat's page asks only for its own passkey when it knows it
  try { a = await passkey.assert(prep.challenge, allow); } catch (e) {          // cancelled / no passkey here / not focused
    document.body.dataset.pkErr = (e && e.name) || 'error';                       // diagnostics only (tests read it)
    if (allow.length) pkAny = true;
    if (outage) { toast(t(pkassist.osKey('pk.none')), 5000); return; }
    if (takeover) {                                   // P198: stay on the taken-over page; the button stays for another tap
      if (e && e.name === 'NotAllowedError') takeoverNote('revoked.takeoverNone');
      return renderTakeover(takeoverWith);
    }
    if (e && e.name === 'NotAllowedError') pairNote(pkassist.osKey('pk.none'));   // P539: never iCloud words on Android
    return renderPk();
  }
  let to;
  try {
    to = passkey.decodeHandle(a.uh, { testRelay: new URLSearchParams(location.search).get('relay') });
    if (!allowRelay(to.relay)) throw new Error('relay');
  } catch {
    if (outage) { toast(t('pk.failed'), 5000); return; }
    return pkFailed('bad');
  }
  if (outage && (session.isReady() || !PAIRED_VIEWS.includes(view))) return;
  // Recovery from a paired page is bound to that pairing, including on the unscoped root URL.
  const expected = outage ? outage.host : takeover ? takeoverWith : null;
  if (expected && (to.channel !== expected.channel || b64u(to.hostPub) !== b64u(new Uint8Array(expected.hostPub)))) {
    if (takeover) return pkFailed('bad');
    toast(t('pk.failed'), 5000);
    return;
  }
  // P545: a seat's page signs in only as its own seat — another seat's passkey is refused here, with that seat's address
  if (seats.SEAT) {
    const other = await seats.seatId(to.channel);
    if (other !== seats.SEAT) { pkRestoreOther(other); return renderPk(); }
  }
  pkCred = a.id;
  outageRestore = !!outage;
  restoringPasskey = true;
  $('pk-restore').hidden = true;
  $('takeover-pk').hidden = true;
  $('takeover-note').hidden = true;
  $('pair-error').hidden = true;
  await openPairing('restore', { relay: to.relay, channel: to.channel, hostPub: to.hostPub,
    pk: { id: a.id, cd: a.cd, ad: a.ad, sig: a.sig, uh: b64u(a.uh), ts: prep.ts, nonce: b64u(prep.nonce), ...(a.att ? { att: a.att } : {}) } });   // P539: att = where the passkey answered from
}
/** One plain line under the pairing field (pair-error), by dictionary key. */
function pairNote(key) {
  const err = $('pair-error');
  err.dataset.k = key;
  err.textContent = t(key);
  err.hidden = false;
}

// ---------------------------------------------------------------- P545 (FEEDBACK #309, PROTOCOL §40): one address per seat
// m.agentj.app/<seat id>/ is one seat's page: its own storage (js/seatscope.js), its own Home Screen app (worker.ts manifest),
// its own renewal cookie and passkey. The root page m.agentj.app/ works as before for a phone paired there; a new pairing
// opened from a link in a browser tab goes to its seat's page, and a phone paired on the root page can move there (Settings
// 「改用本席位专属网址」) without pairing again: the seat's page copies the root page's records (the root keeps them, marked
// movedTo, and opens the seat's page from then on — one page per device key talking to the computer).
/** This record is the pairing this page has unpaired (another tab maybe), only not deleted yet or read just before it was. */
function undone(h) {
  const m = seats.unpaired(), tag = seats.markTag(m);
  if (h && h.approved && h.pn && rootUnpaired(h)) return true;
  if (!h || !h.approved || !m || m[0] === '1' && !h.pn) return false;
  return tag ? isTag(h, tag) : seats.unpairPending();
}
/** The owner has unpaired this pairing on the root page: a copy of it on a seat's page is over too. */
const rootUnpaired = (h) => [seats.unpaired(''), ...seats.oldMarks('')].some((x) => /^[12]\./.test(x) && isTag(h, seats.markTag(x)));
/** This page's pairing — not the one the owner has unpaired and storage would not delete yet. */
async function ownHost() {
  const h = await dbGet('host');
  return undone(h) ? undefined : h;
}
/** The mark for "unpaired, old records still there": with the pairing's tag, so a copy of it can be told from another pairing.
 *  '!' = the root page has no copy: this seat's page was paired itself (adoptRootStore writes a `movedTo` key into what it
 *  copies), and there is no pairing number that would tell the root page's own pairing from a copy. */
const leftover = (own) => (own ? '2.' + pairingTag(own) + (seats.SEAT && !own.pn && !('movedTo' in own) ? '!' : '') : '2');
/** The last step of an unpair or a removal: the root page's copy, then the mark (`m` = leftover() of that pairing). `ok` = this
 *  page's own records are gone. → '' when nothing is left, else what to say (a dictionary key); 'unpair.leftover' = the next load tries again. */
async function endUnpair(ok, m) {
  const tag = seats.markTag(m), old = tag[0] === '~';         // old = made before there were pairing numbers
  let kept = false;
  if (ok && seats.SEAT) try { kept = await dropRootPairing(seats.SEAT, tag) && !m.endsWith('!'); } catch { ok = false; }
  // the tag stays: the root page may still have that pairing, stored or in the memory of an open tab. ('?': a record WITHOUT a
  // number found there later is a new pairing, made by an older version of the page.) (A pairing made meanwhile has taken the mark away)
  if (ok && seats.unpairPending()) seats.setUnpaired(!tag || m.endsWith('!') ? '1' : '1.' + tag + (old && !kept ? '?' : ''));
  return !ok ? 'unpair.leftover' : kept ? 'unpair.kept' : '';
}
/** Start of a page whose last unpair left records behind (F4): one more try. */
async function finishUnpair() {
  const m = seats.unpaired();
  const ok = await dropOwnPairing(seats.markTag(m)).catch(() => null);
  if (ok === false) { seats.pairedAnew(); markPaired(true); return; }   // paired anew since in another tab
  if (ok && m[0] === '3') { seats.setUnpaired(''); return; }               // … from the root page: that pairing may be taken over
  if (ok) { markPaired(false); if (seats.SEAT) seats.forgetSeat(seats.SEAT); }
  await endUnpair(!!ok, m);
}
/** Paired anew while the root page still holds a copy of the old pairing: one more try at it, by that pairing's tag. */
function dropOldCopy(mark) {
  if (seats.SEAT && mark.startsWith('2.')) dropRootPairing(seats.SEAT, seats.markTag(mark)).catch(() => {});
}
/** The root page: this record is (or is a copy of) the pairing the owner has unpaired on its seat's page — never connected with
 *  again, whether it is read from storage or remembered by this tab. → what to say, 'gone' = only remembered, '' = it is not. */
async function unpairedCopy(h, remembered = false) {
  if (seats.SEAT || !h || !h.approved) return '';
  const id = await seats.seatId(h.channel).catch(() => '');
  if (!id) return '';
  if (seats.unpaired(id)[0] === '2' && h.movedTo === id) return 'unpair.leftover';
  const m = [seats.unpaired(id), ...seats.oldMarks(id)].find((x) => /^[12]\../.test(x) && !x.endsWith('!') && isTag(h, seats.markTag(x)));
  if (!m) return '';
  if (m[0] === '1' && remembered) return 'gone';
  if (m.endsWith('?')) return '';
  return h.pn ? 'unpair.leftover' : 'unpair.kept';
}
/** The root page starts: such a copy goes now. One without a pairing number stays (it may be a pairing of its own); resume() and
 *  main() do not connect with it. */
async function dropUnpairedCopy(r) {
  if (!r || !r.pn || r.movedTo || !await unpairedCopy(r)) return r;
  seats.setUnpaired(leftover(r));                     // this page is unpaired too, whether or not the delete works
  await finishUnpair();
  return null;
}
/** The root page's pairing now lives on its seat's page: used from there only. */
const movedAway = (h) => !seats.SEAT && !!h?.approved && seats.SEAT_RE.test(h.movedTo || '');
const followSeat = (to) => { reloadGuard('seat.follow', {mode:'replace', url:seats.seatHref(to) + location.pathname.replace(/^\/+/, '') + location.search + location.hash}); };
// coldstart-1222: a record that could not be read = unknown, never "nothing here": the first look (before the page is drawn) then
// decides nothing and says so in seatUnread; main() looks again, for as long as it takes, before it uses or offers anything.
let seatUnread = false;
async function seatRoute(again = false) {
  seatUnread = false;
  const ask = (fn) => (again ? bootRead(fn) : fn().catch(() => { seatUnread = true; return null; }));
  let link = null;
  if (pendingLink) { try { link = parseLink(pendingLink, 0, allowRelay); } catch { link = null; } }
  const root = seats.SEAT || seats.unpairPending() ? null : await ask(() => rootHost().then(dropUnpairedCopy));
  if (seatUnread || (again && underway())) return false;
  if (link && seats.SEAT) {                           // the root page pairs any link it is given, exactly as before
    const id = await seats.seatId(link.channel);
    if (id !== seats.SEAT) { reloadGuard('seat.link', {mode:'replace', url:seats.seatHref(id) + location.search + pendingLink}); return true; }
    const own = await ownHost().catch(() => null);      // same 8 letters, another channel: refused (see startPairing)
    if (own && own.approved && own.channel !== link.channel) { pendingLink = null; toast(t('pair.badLink'), 6000); }
    return false;
  }
  if (!seats.SEAT) {
    // the root page opens a seat's page when its pairing moved there, or — with no record of its own and no link — when this
    // browser knows exactly one seat (a phone paired from a new host's link, reopened at m.agentj.app); two or more: the list
    const known = seats.knownSeats();
    const to = movedAway(root) ? root.movedTo
      : !root && !pendingLink && known.length === 1 ? known[0].s : null;
    if (to) { followSeat(to); return true; }
    return false;
  }
  // a seat's page with no pairing of its own: the root page's pairing, when it is this seat's, moves here (a copy)
  const own = await ask(async () => {
    const h = await dbGet('host');
    if (!undone(h)) return h;
    if (!seats.unpaired() && await dropCopy(pairingTag(h))) { markPaired(false); seats.forgetSeat(seats.SEAT); }   // unpaired on the root page
  });
  if (seatUnread || (again && underway())) return false;
  if (own && own.approved) {
    // P550 (P545 × P547): this seat moved to a new host = another seat's page (hostMoved copied the records there)
    if (seats.SEAT_RE.test(own.movedTo || '') && own.movedTo !== seats.SEAT) { reloadGuard('seat.moved', {mode:'replace', url:seats.seatHref(own.movedTo) + location.search}); return true; }
    const age = Date.now() - (Number(own.moving) || 0);   // just arrived from the old seat's page: the same 「扫码配对新主机」 wait
    if (own.moving && age >= 0 && age < MOVE_MS) { movePending = true; clearTimeout(moveTimer); moveTimer = setTimeout(moveFailed, MOVE_MS - age); }
    return false;
  }
  // This page's own store has to answer (above). The root page's can be held by another tab for as long as that one likes: this page
  // then starts without it, and takes the pairing over as soon as it can be read (takeRootLater)
  await takeRoot(again ? (fn) => (rootHeld ? Promise.reject(rootHeld) : bootRead(fn, false)).catch(() => { rootLater = true; return null; }) : ask);
  return false;
}
/** A copy of a pairing the owner has unpaired on the root page: gone, or marked: not connected with, and tried again (finishUnpair). */
async function dropCopy(tag) {
  const mark = seats.unpaired() ? '' : '2.' + tag;    // unpaired here too (another tab): that mark stays
  if (mark) seats.setUnpaired(mark);
  const gone = await dropOwnPairing(tag).then(() => true, () => false);
  if (gone && mark && seats.unpaired() === mark) seats.setUnpaired('');
  return gone;
}
let rootHeld = null, rootLater = false;
/** The root page's pairing → this seat's page, when it is this seat's. `ask` = how to wait for the storage. → true = taken over. */
async function takeRoot(ask) {
  if (seats.unpaired()) return false;                 // the owner unpaired this seat here: only a new pairing connects it again
  if (seats.unpairPending('')) return false;          // the root page's record is one it has unpaired and could not delete yet
  // looked at again when the records have been read, and in the transaction that writes them: unpaired in another tab meanwhile
  const over = (h) => seats.unpaired() || seats.unpairPending('') || seats.unpaired('') === '1' || rootUnpaired(h);
  const got = await ask(async () => {                 // asked again as a whole: the root page may have been paired anew meanwhile
    const r = await rootHost().catch((e) => { if (['timeout', 'open-timeout', 'blocked'].includes(e.why)) rootHeld = e; throw e; });
    // once: a root record already marked movedTo was moved before — a seat page that unpaired since must stay unpaired
    if (!r || !r.approved || r.movedTo || (await seats.seatId(r.channel)) !== seats.SEAT || underway()) return null;
    if (over(r)) return null;
    return adoptRootStore(pairingTag(r), () => over(r) || underway());
  });
  if (!got) return false;
  // the owner may have unpaired the root page while the records were on their way: then they go again. Only when the root page's
  // record is known to be gone or another pairing, or its mark says so; a read that failed says nothing (null). A timeout is not
  // tried again
  const tag = pairingTag(got);
  const now = await bootRead(() => markRootMoved(seats.SEAT, tag).catch((e) => { if (e.why === 'timeout') return null; throw e; }), false).catch(() => rootHost().catch(() => null));
  if (now !== null && !isTag(now, tag) || /^[123]$/.test(seats.unpaired('')) || rootUnpaired(got)) { await dropCopy(tag); return false; }
  seats.adoptRootMarkers();
  return true;
}
/** The pairing page is up; the root page's store did not answer in time: asked on and on (untilStored's pauses), then this page starts anew. */
async function takeRootLater() {
  if (await takeRoot(untilStored).catch(() => false) && !underway()) reloadGuard('seat.adopted', {mode:'replace', url:location.pathname + location.search});
}
/** Ready: this seat on the browser's seat list and its address in Settings (no sheet: the address also stands in the Home
 *  Screen hint of a seat's page — paintSeatHint). */
async function seatReady() {
  const id = await seats.seatId(session.channel());
  if (seats.SEAT === id && persists()) seats.remember(id, agentName || '');
  paintSeatRow(id);
}
/** A seat's page: its own address in the 「添加到主屏幕」 hint (pairing screen and after pairing alike). */
function paintSeatHint() {
  const p = $('a2hs-seat');
  p.hidden = !seats.SEAT;
  p.textContent = seats.SEAT ? t('seat.hint', { url: seats.seatShown(seats.SEAT) }) : '';
}
function paintSeatRow(id) {
  const row = $('set-seat-row');
  if (!row) return;
  row.hidden = !id;
  $('set-seat-url').textContent = id ? seats.seatShown(id) : '';
  $('set-seat-move').hidden = !!seats.SEAT || !id;
  $('set-seat-move').dataset.seat = id || '';
  const note = $('set-seat-note');
  note.dataset.i18n = seats.SEAT ? 'seat.setNote' : 'seat.setNoteRoot';
  fillText(note, t(note.dataset.i18n));
}
function copySeatUrl(id, btn = null) {
  if (btn) { copyButton(seats.seatHref(id), btn); return; }
  copycode.copyNow(seats.seatHref(id)).then((ok) => toast(ok ? t('seat.copied') : seats.seatHref(id), ok ? 2000 : 6000));
}
/** Root page → this seat's page (the seat's page takes the pairing over; seatRoute above). */
function moveToSeat(id) {
  if (!seats.SEAT_RE.test(id || '')) return;
  session.closeSession();
  seats.reopened(id);                                 // the owner asks for this pairing on that page: an unpair there before does not count
  reloadGuard('seat.open', {mode:'assign', url:seats.seatHref(id)});
}
/** The root page's 「选择要连接的席位」: the seats this browser has opened, newest first; a tap opens that seat's page. */
function renderSeatPick(extra = null) {
  const box = $('seat-pick'), list = $('seat-list');
  const known = seats.knownSeats();
  if (extra && !known.some((e) => e.s === extra)) known.unshift({ s: extra, n: '', t: 0 });
  const show = view === 'pair' && state === 'idle' && known.length > 0 && (!seats.SEAT || !!extra);
  box.hidden = !show;
  if (!extra) $('seat-pick-note').hidden = true;
  list.replaceChildren();
  if (!show) return;
  for (const e of known) {
    if (e.s === seats.SEAT) continue;
    const a = document.createElement('a'); a.setAttribute('data-aj-owner', 'aj-pairing');
    a.className = 'seatpick__item';
    a.href = seats.seatHref(e.s);
    const b = document.createElement('b');
    b.textContent = e.n ? displayAgentName(e.n) : t('seat.noName');
    const small = document.createElement('small'); small.setAttribute('data-aj-owner','aj-pairing');
    small.textContent = seats.seatShown(e.s);
    a.append(b, small);
    const li = document.createElement('li');
    li.append(a);
    list.append(li);
  }
}
/** A seat's page got another seat's passkey: refused, with the right page to open. */
function pkRestoreOther(id) {
  restoringPasskey = false;
  $('pair-error').hidden = true;
  renderSeatPick(id);
  $('seat-pick-note').hidden = false;
  $('seat-pick').scrollIntoView({ block: 'start' });
}
function initSeatUi() {
  $('set-seat-move').addEventListener('click', () => moveToSeat($('set-seat-move').dataset.seat));
  $('set-seat-copy').addEventListener('click', () => { const id = $('set-seat-move').dataset.seat; if (id) copySeatUrl(id, $('set-seat-copy')); });
  paintSeatHint();
  onLang(() => { renderSeatPick(); paintSeatHint(); const id = $('set-seat-move').dataset.seat; if (id) paintSeatRow(id); });
}

// ---------------------------------------------------------------- P122 renewal ticket (PROTOCOL §12.1): stay signed in
// The host issues one ticket per pairing / restore (and on rt_req); renew.save() turns it into the HttpOnly cookie at once.
// An unpaired browser stays on the pairing page until the owner acts. A ticket never grants new keys access.
const RT_REFRESH_MS = 30 * 86400 * 1000;              // a ready phone renews a ticket older than this (rt_req)
let ticketComing = false;                             // a pairing / restore: the host sends the ticket by itself
let restoringPasskey = false;
let rtChain = Promise.resolve();
const ticketQueue = (fn) => { rtChain = rtChain.then(fn).catch(() => {}); return rtChain; };   // saves / clears in order
async function ticketCheck() {
  const h = await dbGet('host');
  if (!h || !h.approved || h.channel !== session.channel() || passkey.relayIndex(h.relay) < 0) return;
  if (typeof h.rtAt === 'number' && Date.now() - h.rtAt < RT_REFRESH_MS && (await renew.has()) !== false) return;
  await session.sendApp({ t: 'rt_req' });
}
function gotTicket(m) {
  const ch = session.channel();
  ticketQueue(async () => {
    const h = await dbGet('host');
    const ri = h ? passkey.relayIndex(h.relay) : -1;
    if (!h || !h.approved || h.channel !== ch || ri < 0) return;
    if (!(await renew.save({ relayIndex: ri, channel: h.channel, hostPub: new Uint8Array(h.hostPub) }, m.i, m.k))) return;
    await dbEditHost((cur) => cur && cur.approved && cur.channel === ch && { ...cur, rtAt: Date.now() });
  });
}
let pkTakeover = false;                                // P198: the restore in flight started on the taken-over page
function pkFailed(why) {
  restoringPasskey = false;
  if (outageRestore) { outageRestore = false; toast(t('pk.failed'), 5000); return resume().catch(() => {}); }
  const dead = why === 'unknown' || why === 'revoked';
  if (dead && pkCred) passkey.forgetDead(pkCred);
  if (pkTakeover) {
    pkTakeover = false;
    // the computer unreachable / busy: still taken over here, the button stays; a passkey the computer no longer knows can
    // never bring this pairing back — forget the record (no more taken-over page) and say so on the pairing screen
    if (!dead) { setStatus('revoked', 'st.replaced'); show('revoked'); takeoverNote('pk.failed'); return renderTakeover(takeoverWith).catch(() => {}); }
    dbDel('host').catch(() => {});
  }
  showIdle();
  const err = $('pair-error');
  err.dataset.k = dead ? 'pk.dead' : 'pk.failed';
  err.textContent = t(err.dataset.k);
  err.hidden = false;
}
/** The 解除配对 sheet; it names an unsent recording only when there is one. */
const unpairSure = async () => confirmSheet(t('menu.unpairTitle'), t(await relay.unsentRecording() ? 'menu.unpairTextRec' : 'menu.unpairText'), t('menu.unpairYes'), true);
/** 重新配对 / 解除配对: forget the computer, and with it the sealed drafts and input history. Keeps the device key. */
async function forgetHost() {
  session.closeSession();
  setStatus('idle', 'p392.disconnected');             // before any wait: a slow storage never leaves "connected" on the screen
  unpairing = true;
  // the pairing this page shows, not the one stored now: another tab may have paired anew since, and that one stays
  let own = pairingHere() || lastHost(), m = leftover(own);
  seats.pairedAnew();                                 // the mark another tab's unpair left here is kept beside this one, not overwritten
  seats.setUnpaired(m);                               // from here on this page never connects with the old record again
  const wiped = forgetLocal();
  if (!own && (own = await dbGet('host').catch(() => null))) seats.setUnpaired(m = leftover(own));
  const gone = await dropOwnPairing(seats.markTag(m), true).catch(() => null);
  let note;
  if (gone === false) {                               // its paired marker, renewal ticket and place on the seat list stay too
    if (seats.unpaired() === m) seats.pairedAnew();
    note = 'unpair.other';
  } else {
    markPaired(false);
    if (seats.SEAT) seats.forgetSeat(seats.SEAT);
    ticketQueue(renew.clear);                         // P122: unpaired here = no automatic sign-in either
    // P545: the root's moved copy goes BEFORE the pairing page says it is done — a page closed right then lost the delete
    note = await endUnpair(await wiped && gone, m);
  }
  setPairingHere(null);
  unpairing = false;
  $('pair-wiped').hidden = true;
  snap.synthReset(); snap.S.hist = { epoch: 0, first: 0, last: 0, count: 0 }; relay.historyReset(0);
  $('input').value = '';
  showIdle();
  if (note) sayLeftover(note);
}
let unpairing = false;
function stayUnpaired(key) { showIdle(); sayLeftover(key); }
/** What an unpair left behind: said on the pairing page. By default: not deleted, tried again at the next load. */
function sayLeftover(key = 'unpair.leftover') {
  const err = $('pair-error');
  err.dataset.k = key;
  err.textContent = t(key);
  err.hidden = false;
}

// In-app scanner keeps the pairing keys in this standalone app's own storage.
// P190: three modes. 'pair' = the unpaired page scans a computer's code (as before: tap 「扫描」). 'any' = a paired page's scan
// icon / the camera button held: scanning starts at once; a new device's code → the add-remote card, a friend's link → 加好友,
// a computer's pairing link → a hint (it carries a secret: never into the chat), anything else → the message field as text
// (never opened, never sent). 'rv' = 遥控器管理's 「扫码添加遥控器」: only a new device's code counts.
let scanStream = null;
let scanGeneration = 0;
let scanActive = false;
let scanHidAt = 0;   // security r1 L3: when the page went hidden while the scanner was still asking for the camera
let scanMode = 'pair';
let scanBack = null;          // where a paired scan returns: 'chat' | 'remotes'
async function startScan(mode = 'pair') {
  if (view === "scan" && scanStream) return;
  stopScan(false);
  scanMode = mode;
  const generation = scanGeneration;
  if (mode !== 'pair') { scanBack = settings.isOpen() ? 'remotes' : (scanBack || 'chat'); settings.close(); }
  show("scan");
  document.body.dataset.scan = mode;
  if (!history.state?.ajScan) history.pushState({ajScan:true}, "");
  const hint = $('camera-hint');
  fillText(hint, t(mode === 'pair' ? 'camera.aim' : mode === 'rv' ? 'scan.aimRv' : 'scan.aim')); hint.hidden = false;
  scanActive = true; paintScanTrigger();   // P207 §3: every mode scans at once (no 「扫描」 tap first)
  let det = null;
  try {
    if (window.BarcodeDetector && (await window.BarcodeDetector.getSupportedFormats()).includes('qr_code'))
      det = new window.BarcodeDetector({ formats: ['qr_code'] });
  } catch { /* bundled decoder below */ }
  if (navigator.mediaDevices?.getUserMedia && !det && !window.jsQR) {
    await loadQrDecoder();
  }
  if (generation !== scanGeneration) return;
  if (!navigator.mediaDevices?.getUserMedia || (!det && !window.jsQR)) {
    fillText(hint, t('pair.scanHint')); hint.hidden = false; stopScan(false); return;
  }
  let stream;
  try {
    // F29: ask for 1080p (iOS gives ~640×480 otherwise); a camera that fails on it (not a refusal) gets the old request
    try { stream = await navigator.mediaDevices.getUserMedia(SCAN_CONSTRAINTS); }
    catch (e) { if (e?.name === 'NotAllowedError' || e?.name === 'SecurityError') throw e; stream = await navigator.mediaDevices.getUserMedia(SCAN_FALLBACK); }
  } catch (e) {
    if (generation !== scanGeneration) return;
    fillText(hint, t('pair.scanNoCam')); hint.hidden = false; stopScan(false);
    if (e?.name === 'NotAllowedError' || e?.name === 'SecurityError') permRegrant.denied('cam');   // 0388: 「重新允许」
    return;
  }
  if (generation !== scanGeneration) { stream.getTracks().forEach(tr => tr.stop()); return; }
  if (document.hidden || hiddenTooLong(scanHidAt)) { stream.getTracks().forEach(tr => tr.stop()); stopScan(); return; }   // 0.30.8: never live while hidden; L3: nor after a long hide
  scanStream = stream; paintScanTrigger();
  const video = $('scan-video');
  video.srcObject = stream;
  $('scan-box').hidden = false;
  try { await video.play(); } catch { if(generation !== scanGeneration) return; stopScan(false); fillText(hint, t('pair.scanNoCam')); hint.hidden = false; return; }
  const canvas = document.createElement('canvas');
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  let attempt = 0, since = 0, slowShown = false;
  const tick = async () => {
    if (scanStream !== stream) return;
    if (!scanActive) { setTimeout(tick, 250); return; }
    // F29: 10 s of scanning without a result → say what else works (the home-screen app pairs from a pasted link; a Safari
    // tab can use the system camera, which opens the pairing page itself)
    if (!since) since = Date.now();
    else if (!slowShown && Date.now() - since >= SCAN_SLOW_MS) {
      slowShown = true;
      fillText(hint, t(push.standalone() ? 'camera.slowApp' : 'camera.slow')); hint.hidden = false;
    }
    let link;
    try {
      if (det) {
        const hits = await det.detect(video);
        const want = scanMode === 'pair' ? (c) => c.rawValue.includes('#p=') : () => true;
        link = hits.find(c => typeof c.rawValue === 'string' && c.rawValue && want(c))?.rawValue;
        if (!link && scanMode === 'pair' && hits.some(c => classifyScan(c.rawValue) === 'reverse')) fillText(hint, t('rv.scanUnpaired'));
      } else if (video.readyState >= 2 && video.videoWidth) {
        link = scanFrame(ctx, video, video.videoWidth, video.videoHeight, attempt++, window.jsQR);
      }
      if (scanStream !== stream) return;
      if (link && scanMode !== 'pair') { stopScan(); scanned(link, generation); return; }
      if (link && scanMode === 'pair' && classifyScan(link) === 'reverse') { fillText(hint, t('rv.scanUnpaired')); link = null; }
      if (link) { parseLink(link); stopScan(); await startPairing(link); return; }
    } catch { /* an unreadable frame or unrelated QR: keep scanning */ }
    if (scanStream === stream) setTimeout(tick, 250);
  };
  tick();
}
/** P207 §3: the round pause / resume icon (aria-pressed = paused; the word lives in aria-label + title). No stream = retry. */
function paintScanTrigger() {
  const b = $('scan-trigger'), paused = !scanActive;
  const label = t(scanStream && scanActive ? 'camera.pause' : 'camera.scan');
  b.setAttribute('aria-pressed', String(!!scanStream && paused));
  b.setAttribute('aria-label', label); b.title = label;
  if (scanStream && paused) document.body.dataset.scanPaused = '1'; else delete document.body.dataset.scanPaused;
}
function stopScan(leave = true) {
  ++scanGeneration; scanHidAt = 0;
  if (scanStream) for (const tr of scanStream.getTracks()) tr.stop();
  scanStream = null;
  $('scan-video').srcObject = null;
  $('scan-box').hidden = true;
  scanActive = false;
  paintScanTrigger();
  delete document.body.dataset.scan;
  if (leave) {
    if (view === 'scan') {
      if (scanMode === 'pair') show('pair');
      else { const back = scanBack; scanBack = null; controls.openPanel('chat'); if (back === 'remotes') settings.open('remotes'); }
    }
    // Avoid a queued popstate overriding a successful QR pairing approval page.
    if (history.state?.ajScan) history.replaceState(null, '');
  }
}
/** P190: what a paired scan found. Scanned text is data: shown or inserted, never opened, never sent by itself. */
function scanned(text, generation) {
  const kind = classifyScan(text);
  if (kind === 'reverse') { rvpair.approve(text).catch(() => {}); return; }
  if (scanMode === 'rv') { toast(t(kind === 'pair' ? 'scan.pairLink' : 'rv.notCode'), 5000); return; }
  if (kind === 'pair') { toast(t('scan.pairLink'), 6000); return; }
  if (kind === 'friend') {
    let raw = text.slice(text.indexOf('#add=') + 5);
    try { raw = decodeURIComponent(raw); } catch { /* keep */ }
    friends.open('add', parseAgentId(raw) || raw.slice(0, 40));
    return;
  }
  const clean = String(text).replace(/\r\n?/g, '\n').replace(/[\u0000-\u0008\u000B-\u001F\u007F]/g, '').slice(0, 4000);
  if (!clean.trim()) return;
  relay.insertText(clean);
  toast(t('scan.inserted'), 3500);
}
/** The header scan icon: paired → scan anything; on the pairing screen → a computer's code. */
function scanIcon() {
  if (state === 'ready' || PAIRED_VIEWS.includes(view)) { scanBack = null; startScan('any'); }
  else startScan('pair');
}
// 0.30.8: a scanner still asking for the camera (no stream yet) waits out a system permission dialog that hides the page;
// a grant landing while hidden is stopped in startScan. A live scan stops as before; pagehide always stops.
// Security r1 L3: that wait is bounded — back after more than PROMPT_HIDE_MAX_MS, a scanner still asking closes quietly.
document.addEventListener('visibilitychange', () => {
  const asking = view === 'scan' && scanActive && !scanStream;
  if (document.hidden) { if (!asking) stopScan(); else if (!scanHidAt) scanHidAt = Date.now(); return; }
  const long = hiddenTooLong(scanHidAt); scanHidAt = 0;
  if (long && asking) stopScan();
});
window.addEventListener('pagehide', () => { stopScan(); cardReceipt.clear(); });
window.addEventListener('popstate', () => { if(view === 'scan') stopScan(); });
function fitPairViewport() {
  applyViewport();          // P142: the same rule as the chat (keyboard up → visual viewport, else full height)
  // P218: since P210 the link box sits under a title, a note and the command, so the block's top no longer keeps the box
  // and 「开始配对」 above a 300 px keyboard on a 360×640 phone — start the scroll at the box's own label instead
  if (document.activeElement === $('pair-link')) ($('pair-link').labels?.[0] || $('pair-link')).scrollIntoView({ block: 'start' });
}
document.addEventListener('focusin', () => { fitPairViewport(); setTimeout(fitPairViewport, 300); });
document.addEventListener('focusout', () => setTimeout(fitPairViewport, 300));
watchViewport(fitPairViewport);

// ---------------------------------------------------------------- language switch: re-render everything that is ours
// P129: the host's Telegram channel is really down (≥3 failures / ≥2 min): one line in the chat's status area, in the page's
// language; it disappears with the next status that does not say so.
function renderTg() {
  const n = $('tgdown');
  if (!n) return;
  n.hidden = !snap.S.tg;
  n.textContent = snap.S.tg ? t('r.channelDown', { name: 'Telegram' }) : '';   // the channel's name is data, not dictionary copy
}
function relang() {
  applyStatic();
  renderTg();
  renderName();
  setStatus(state, statusKey[0], statusKey[1]);
  push.pushUi();
  controls.renderGrants();
  controls.renderEstop();
  renderError();
  push.renderA2hs(view);
  if (!$('scan-hint').hidden) fillText($('scan-hint'), t('pair.scanHint'));
  if (!$('pair-error').hidden) fillText($('pair-error'), t($('pair-error').dataset.k || 'pair.badLink'));
  if (!$('takeover-note').hidden) $('takeover-note').textContent = t($('takeover-note').dataset.k);
  controls.reloadPanel();
  friends.relang();
  push.reregister();
}

async function openModels() {
  closeMenu(); show('models');
  const modelBox = $('model-options');
  modelBox.replaceChildren();
  keys.load($('keys-box')).catch(() => {});   // P352: the key manager (names / states only; values never on the page)
  const catalog = await api.models();
  if (view !== 'models') return;
  if (catalog) snap.setModels(catalog);
  renderModels();
}
function renderModels() {
  const modelBox = $('model-options');
  modelBox.replaceChildren();
  const title = document.querySelector('#models-view h1');
  if (title) title.textContent = [snap.S.models?.harness, t('models.title')].filter(Boolean).join(' · ');
  const c = snap.snapshot().switch;
  for (const m of c?.models || []) {
    const b = document.createElement('button'); b.setAttribute('data-aj-owner', 'aj-action'); b.type = 'button'; b.className = 'aj-action'; b.dataset.modelId = m.id; b.textContent = m.name && m.name !== m.id ? `${m.name} · ${m.id}` : m.id;
    b.disabled = m.disabled === true;
    b.addEventListener('click', async () => {
      b.disabled = true;
      const result = await api.model({model:m.id, effort:m.efforts?.[0] || null});
      b.disabled = m.disabled === true; toast(t(result.ok ? 'models.changed' : 'models.failed'));
    }); modelBox.append(b);
  }
  if (!c?.models?.length) modelBox.textContent = t('r.pill.unsupported');
}
const asrSetup = createAsrSetup({t, notify,
  confirm: () => confirmSheet(t('asrFix.title'), t('asrFix.note'), t('asrFix.install')),
  install: api.asrInstall,
  ready: () => { session.peer.asr = 'ready'; },
  repaint: () => relay.paintVoiceReadiness(),
});
const installAsr = () => asrSetup.run();

// ---------------------------------------------------------------- wiring
// P171: the ≡ menu is gone — its rows live in the full-screen Settings page; leaving it for a sub-view closes it first.
// P187: a page opened from a Settings row is its second level — its back icon and Esc return to Settings, not the chat.
const closeMenu = () => settings.close();
let backFocus = null;
const fromSettings = (fn) => (e) => { backToSettings = settings.isOpen(); backFocus = e?.currentTarget?.id || null; settings.close(); fn(); };
// P165: a new remote asks to pair (P153 card) while this remote's own 遥控器管理 is open — step aside so the card
// (hold to confirm, no typing) is in front; the page's code field stays one tap away.
// P417 #186: every NEW 「请你点头」 card does the same — Settings never hides one. A Same-owner card (its six-digit code)
// also leaves the friends page / any other page for the chat, where the card is.
function frontAsk(m) {
  // 0.26.9 #454: an AuthRescue card (sign in again, add / remove an AI account, emergency repair) is the owner's own action on a
  // Settings page — it is answered right there, above that page, and Settings stays where he was (any Settings sub-page)
  if (m.tool === 'AuthRescue' && m.host_tool === true && settings.isOpen()) { floatAuthAsk(); return; }   // security C-2: the host's marker
  if (document.querySelector('.gdlg:not([hidden])')) { floatAuthAsk(); return; }   // P549 (#316): above an open dialog, focused
  relay.remoteReader(false);
  if (m.tool === 'pair_device' && settings.isOpen()) settings.onPairCard();
  if (settings.isOpen()) settings.close();
  if (view !== 'chat' && PAIRED_VIEWS.includes(view)) controls.openPanel('chat');
}
function leavePage() {
  const again = backToSettings;
  backToSettings = false;
  controls.openPanel('chat');
  if (!again) return;
  settings.open();
  const row = backFocus && $(backFocus);
  if (row && !row.closest('[hidden]')) row.focus();         // back on the row that opened the page
}
function toggleBadge(open) {
  const p = $('badge-panel');
  p.hidden = !(open ?? p.hidden);
  if (p.hidden) delete p.dataset.modalOpen; else p.dataset.modalOpen = '1';
  $('menu-about').setAttribute('aria-expanded', String(!p.hidden));
  if (!p.hidden) $('badge-close').focus();
}
function wire() {
  $('version-hash').textContent = VERSION.combined;
  $('badge-close').addEventListener('click', () => toggleBadge(false));
  $('badge-panel').addEventListener('click', (e) => { if (e.target === $('badge-panel')) toggleBadge(false); });
  $('setup-faceid').addEventListener('click', () => { closeMenu(); setupFaceId().catch(() => {}); });
  $('set-pk-setup').addEventListener('click', () => { setupFaceId().catch(() => {}); });   // P539
  $('set-pk-test').addEventListener('click', () => testFaceId());                          // P566 (#346): straight from the tap
  $('set-pk-reset').addEventListener('click', () => { setupFaceId().catch(() => {}); });   // P566 (#346): no unpairing first
  dbGet('host').then((h) => { if (h && h.approved && pkassist.pkState(h.pkState)) { pkNow = { ch: h.channel, s: h.pkState }; paintPkRow(); } }).catch(() => {});
  $('phone-env-dismiss').addEventListener('click', () => { phoneHintDismissed = true; renderPhoneEnvironment(); });
  $('phone-env-copy').addEventListener('click', async () => {
    const link = publicPhoneLink(location.href);
    if (!await copyButton(link, $('phone-env-copy'))) { $('phone-env-link').value = link; $('phone-env-link').hidden = false; $('phone-env-link').select(); }
  });
  onLang(() => { renderPhoneEnvironment(); paintPkRow(); });
  window.addEventListener('agentj-pk-failed-change', paintPkRow);   // P560: a pass / a second failure repaints 已设好 ⇔ 上次没有通过
  $('menu-about').addEventListener('click', () => toggleBadge(true));   // above Settings; closing it returns there
  initRemote({card:fivePages.remoteStep,message:relay.remoteMessage,reader:relay.remoteReader,reading:relay.remoteReading,scroll:relay.remoteScroll});
  initLayers({onEscape:relay.resetEscape});
  initOntop();
  initCardPlace(t);   // 0.26.9 #472: after ontop.js (it calls cardplace.sync on every pass; the sheet moves home here)
  initEdgeBack();
  wireTopFit();
  const layer = (id, close, fallback, rank = 20, trap = true) => registerLayer({element: () => $(id), open: () => !$(id).hidden, close, fallback: () => $(fallback), rank, trap});
  layer('confirm', closeConfirm, 'setBtn', TOP_RANK);
  layer('badge-panel', () => toggleBadge(false), 'menu-about', 40);
  layer('settings', settings.back, 'setBtn', 40);
  // P363 (#70): one magnifier, the page on screen as its scope — a five page / document (five-pages.js), a menu page (记忆 /
  // 活动 / 后台任务 / 模型和 API Key / 好友 / Bot / 首次准备: in-text find), else the chat's 搜索聊天记录
  search.setScope(() => fivePages.find() || (['mem','act','tasks','models','friends','bots','setup'].includes(view) && pagefind.openIn($(VIEWS[view]))));
  pagefind.initLayer(registerLayer, () => $('srchBtn'));
  registerLayer({element: () => $(VIEWS[view]), open: () => ['mem','act','tasks','models','friends','bots','setup','scan'].includes(view),
    close: () => { if(view === 'scan') stopScan(); else if(view === 'friends') friends.back(); else leavePage(); },
    trigger: () => $('setBtn'), fallback: () => $('setBtn'), rank: 1, trap: false});
  $('a2hs-ok').addEventListener('click', () => push.dismissA2hs(view));
  $('scan').hidden = false;
  $('pair-link').addEventListener('focus', () => { stopScan(); fitPairViewport(); setTimeout(fitPairViewport, 300); });
  $('pair-go').addEventListener('click', () => startPairing($('pair-link').value));
  pairpage.init(() => startScan());
  $('scanBtn').addEventListener('click', () => { settings.close(); closeMenu(); scanIcon(); });
  $('rm-scan-icon').addEventListener('click', () => startScan('rv'));   // P207 §3: the scan icon right of 「添加遥控器」
  $('pk-restore').addEventListener('click', () => { stopScan(); pkRestore().catch(() => pkFailed('bad')); });
  $('takeover-pk').addEventListener('click', () => { pkRestore(true).catch(() => pkFailed('bad')); });   // P198
  $('scan-stop').addEventListener('click', () => stopScan());
  $('scan-back').addEventListener('click', () => stopScan());
  $('scan-trigger').addEventListener('click', () => { if (view !== 'scan') return; if (!scanStream) { startScan(scanMode); return; } scanActive = !scanActive; paintScanTrigger(); });
  $('open-models').addEventListener('click', fromSettings(openModels));
  $('models-back').addEventListener('click', leavePage);
  $('grant-off').addEventListener('click', controls.revokeGrants);
  $('open-mem').addEventListener('click', fromSettings(() => controls.openPanel('mem')));
  $('open-act').addEventListener('click', fromSettings(() => controls.openPanel('act')));
  $('open-tasks').addEventListener('click', fromSettings(() => controls.openPanel('tasks')));
  $('open-friends').addEventListener('click', fromSettings(() => friends.open('list')));
  $('open-bots').addEventListener('click', fromSettings(() => bots.open()));
  $('open-setup').addEventListener('click', fromSettings(() => setupcard.open(true)));
  friends.wire();
  for (const b of document.querySelectorAll('[data-back]')) b.addEventListener('click', leavePage);
  $('act-more').addEventListener('click', () => controls.loadActivity(false));
  $('resume').addEventListener('click', controls.onBannerResume);
  $('set-hold').addEventListener('click', controls.onHold);
  const unpairAsk = async () => {
    closeMenu();
    if (await unpairSure()) forgetHost();
  };
  $('unpair').addEventListener('click', unpairAsk);
  // R-0103: a page that has not reached its computer for the whole quiet window (the offline card offers 「更新并刷新」) follows a
  // newer web page by itself too, after the same 10 s idle, draft saved first — an old page may be why it cannot connect.
  initVersionNotice(settings.refreshApp, {blocked: () => relay.refreshBlocked({offline: link.state() === 'down'}), save: relay.saveDraft});
  conndlg.init({
    link: () => link.state(), elapsed: () => link.elapsed(), painted: () => painted, paired: () => PAIRED_VIEWS.includes(view),
    cloned: () => hostCloned,
    offer: offerVersion, refresh: () => settings.refreshApp(),
    passkey: () => !!outageRecovery && session.repeatedRefusals() && !restoringPasskey,
    restore: () => {
      if (outagePrompt || !outageRecovery || session.isReady()) return;
      outagePrompt = true;
      pkRestore(false, outageRecovery).catch(() => toast(t('pk.failed'), 5000)).finally(() => { outagePrompt = false; });
    },
    retry: () => { if (session.retryInfo().nextAt) session.reconnectNow('manual'); else resume().catch(() => {}); },
  });
  mainThread.init();
  busy.init({ name: () => displayAgentName(), prompt: (k) => relay.sayPreset(k), detail: api.busyDetail, file: media.openFile, mention: (text) => relay.insertText(text), orderMain: relay.sayOrder, orderStopped: () => controls.estop.on });   // P160: a row → its read-only card
  agentname.init({ name: () => agentName ?? DEFAULT_NAME, canRename: () => session.isReady() });
  shotclip.init({ attach: (f) => relay.attachShot(f, false, true), say: () => toast(t('set.shotDenied'), 4000) });   // P398: auto
  devRename.init({ myDev: api.myIdSync });
  let shotBusy = false;
  // P340 #27: the screenshot goes into the attachments AND the system clipboard. Synchronous up to copyImage(): it must
  // run inside the gesture (the gear's release / Alt+Shift key), with the picture still a promise (Safari's rule).
  const screenshot = () => {
    if (shotBusy || !PAIRED_VIEWS.includes(view)) return;
    shotBusy = true;
    const shot = capturePage();
    const clip = shotcopy.copyImage(shot);
    shot.then(async (file) => {
      settings.close(); show('chat');
      const tray = await relay.attachShot(file, true);
      const r = await clip;
      if (r === 'ok') shotclip.remember();
      shotNotice(file, r, tray);
    }, () => toast(t('p264.shotFail'), 2400)).finally(() => { shotBusy = false; });
  };
  // the notice is the screenshot's preview: its picture, what happened, and the fallbacks (each a fresh tap = a fresh
  // user activation, so 「复制图片」 can succeed where the first try was refused)
  const shotNotice = (file, r, tray) => {
    const plan = shotcopy.shotNoticePlan(r, { added: tray.added, canClip: shotcopy.clipSupport(), canShare: shotcopy.canShareFile(file) });
    const url = URL.createObjectURL(file), img = document.createElement('img');
    img.src = url; img.alt = ''; setTimeout(() => URL.revokeObjectURL(url), 60_000);
    const actions = plan.actions.map((a) => a === 'copy'
      ? { label: t('p340a.copyImg'), fn: (button) => copyButton(file, button, async value => { const x = await shotcopy.copyImage(value); if (x === 'ok') shotclip.remember(); return x === 'ok'; }) }
      : { label: t('p340a.share'), fn: () => shotcopy.shareFile(file).then((x) => { if (x === 'failed') toast(t('p340a.shareFail'), 3000, 'warn'); }) });
    notify({ kind: plan.kind, text: t(plan.key, { n: tray.n, max: tray.max }), media: img, actions, ms: actions.length ? 8000 : 3000 });
  };
  const assist = kind => {
    settings.close(); show('chat');
    relay.prepareSetupDraft(t('p264.' + kind));
  };
  for (const kind of ['friends', 'bots']) $('assist-' + kind).addEventListener('click', () => assist(kind));
  // P387 #98: same sealed-draft and busy guards as automatic refresh; a hold suppresses its tap.
  const guardedRefresh=async({allowSettings=false}={})=>{
    const ready=async()=>!relay.refreshBlocked({allowSettings})&&await relay.saveDraft()&&!relay.refreshBlocked({allowSettings});
    if(!await ready()){toast(t('p387.refreshBusy'),4000);return false;}
    return settings.refreshApp({silent:true,beforeReload:ready});
  };
  longPress($('srchBtn'), () => guardedRefresh({allowSettings:settings.isOpen()})); // @ix app.refresh_hold
  initPullRefresh($('main'), {blocked:relay.refreshBlocked,refresh:guardedRefresh}); // @ix app.refresh_pull
  $('srchBtn').addEventListener('click', () => { if (settings.isOpen()) settings.toggleSearch(); });
  document.addEventListener('keydown', e => {
    if (e.isComposing || e.repeat || !PAIRED_VIEWS.includes(view)) return;
    // @ix app.screenshot app.friends app.bots
    if (e.altKey && e.shiftKey && !e.metaKey && !e.ctrlKey && ['KeyY','KeyG','KeyB'].includes(e.code)) {
      e.preventDefault(); e.stopImmediatePropagation();
      if (e.code === 'KeyY') screenshot();
      else { settings.close(); if (e.code === 'KeyG') friends.open('list'); else bots.open(); }
    }
    if (settings.isOpen() && (e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.code === 'KeyK') {
      e.preventDefault(); e.stopImmediatePropagation(); settings.toggleSearch();
    }
  }, true);
  settings.configure({                                // F13: the gear, before relay.init so its Esc runs first
    nativeCommand: (cmd) => { if (api.slash(cmd)) { settings.close(); show('chat'); } },
    screenshot,
    gearHelp: () => noticeSheet(t('set.btn'), t('p264.gearHelp')),
    agentName: () => displayAgentName(),
    paired: () => !['idle', 'pairing', 'awaiting-approval', 'revoked'].includes(state),
    connected: () => state === 'ready',
    myId: api.myIdSync,
    unpair: unpairAsk,
    reload: async () => { if (await relay.saveDraft()) reloadGuard('conn.manual', {manual:true}); else toast(t('set.refreshFail'), 3200); },
    view: () => view,
    forget: forgetHost,                               // P171: this remote unbound itself from 遥控器管理
    setupFaceId: () => { setupFaceId().catch(() => {}); },   // P547: 转移席位 on a remote without Face ID
    stopSpeech: relay.stopSpeech,
    updateSpeech: relay.applySharedSpeech,
    speechAssist: () => { fivePages.go('chat'); relay.sayVoiceAssist(); },
    assist: (text) => { show('chat'); relay.insertText(text); },   // P274: 「让 Agent J 帮我改」 → a draft, never sent
    upgradeHost: async () => {                        // P203: Settings → 升级电脑上的 Agent J (the same path as ≡ /update)
      if (!session.isReady()) { toast(t('set.offline'), 2400); return; }
      if (await api.slash('update')) { settings.close(); executionToast(t('upg.started'), 2600); }
    },
    upgradeDirect: () => api.upgradeNow(),            // a reply's 「检查并升级」: the tap is the go-ahead
  });
  $('scan-repair').addEventListener('click', async () => {
    closeMenu();
    if (await unpairSure()) { await forgetHost(); await startScan(); }
  });
  $('repair').addEventListener('click', forgetHost);   // keeps the device key
  $('retry').addEventListener('click', () => {
    const a = $('retry').dataset.action;
    if (a === 'keyreset') { onKeyReset().catch(() => {}); return; }
    if (a === 'resume') resume(); else if (a === 'reload') reloadGuard('retry.manual', {manual:true}); else showIdle();
  });
  addEventListener('hashchange', () => {             // a QR opened while this page is already open
    if (takeAddHash()) {                              // a friend's link opened while the page is open
      wantFriends = true;
      if (state === 'ready') openFriendsWanted(); else if (view === 'pair') $('pair-friends').hidden = false;
      return;
    }
    if (takeRvHash()) {                               // P190: a new device's code opened while this page is open
      if (state === 'ready') { const c = pendingRv; pendingRv = null; rvpair.approve(c).catch(() => {}); }
      else if (view === 'pair') $('pair-rv').hidden = false;
      return;
    }
    if (!location.hash.startsWith('#p=')) return;
    const l = location.hash;
    history.replaceState(null, '', location.pathname + location.search);
    startPairing(l);
  });
  // relay's revive: back online or back in the foreground → reconnect at once (no waiting out the backoff)
  addEventListener('online', () => { wakeLink(); session.reconnectNow(); });
  window.addEventListener('pageshow', (e) => { wakeLink(); if (e.persisted) session.reconnectNow(); });
  document.addEventListener('resume', () => { wakeLink(); session.reconnectNow(); });   // P393: a frozen page thawed
  navigator.connection?.addEventListener?.('change', () => { if (!document.hidden) { wakeLink(); session.reconnectNow(); } });   // P393: Wi-Fi ↔ mobile data
  document.addEventListener('visibilitychange', () => {
    const fg = document.visibilityState === 'visible';
    if (fg) wakeLink();                                // P393: back in front — reconnect silently for a fresh five seconds
    if (fg) session.reconnectNow();
    if (fg && session.isReady()) cardsync.sync();   // P203: back in front on a live session — cards sent while frozen
    if (fg && view === 'pair' && state === 'idle') renderPk().catch(() => {});   // a fresh challenge timestamp
  });
  onLang(relang);
  onLang(() => paintScanTrigger());   // P207: the scan icon's words follow the language
}

// N-W1: a boot-time read the store could not answer is tried again (store.js untilStored) before the page gives up with its reload
// button. Never "no record": nothing is cleared, no key is made, the pairing screen is not shown. coldstart-1222: behind that
// error page it goes on asking, so a store that was only busy or frozen brings the page back by itself. `keep` false = it rejects.
const bootRead = (fn, keep = true) => untilStored(fn, { keep, onFail: waitingForStore, onStuck: () => { if (!underway()) fatal('error.noStore'); } });
function waitingForStore(e) {
  noteFailure('store', e);
  if (state === 'idle') setStatus('connecting', 'st.connecting');   // not known yet: the header must not say 「还没配对」
}
// Somebody opened a pairing link while the start-up was still waiting: that goes first, the start-up connects nothing any more.
let linkOpening = false;
const underway = () => linkOpening || session.underway();
async function main() {
  if (await leaveLegacyHost()) return;
  if (seats.usedBefore()) expectRecords();
  if (seats.unpairPending()) await finishUnpair();    // the last unpair here could not delete everything
  if (await seatRoute()) return;                      // P545: this pairing / this record belongs on a seat's own page
  copycode.init();   // P292: every code / pre on the page can be copied (the static ones in index.html, then all later)
  applyStatic();
  watchPreviewFailure();
  renderName();
  wire();
  initSeatUi();
  checkPhoneEnvironment().catch(() => {});
  if (!globalThis.crypto?.subtle || !globalThis.WebSocket) return fatal('error.missing');
  if ('serviceWorker' in navigator && window.isSecureContext) push.registration().catch(() => {});
  try { await bootRead(deviceKey); } catch (e) {
    noteFailure('device-key', e);
    if (keyUnusable(e)) return fatalKey();
    return fatal(e && e.name === 'NotSupportedError' ? noCrypto() : 'error.noStore');
  }
  if (seatUnread && persists() && !underway() && await seatRoute(true)) return;
  await api.initSign();
  rvpair.configure({ allowRelay, pair: pairFromRemote,
    testRelay: () => (['127.0.0.1', 'localhost'].includes(location.hostname) ? new URLSearchParams(location.search).get('relay') : null) });
  relay.init({
    paired: () => !['idle', 'pairing', 'awaiting-approval', 'revoked'].includes(state),
    pairAdd: settings.pairFromKey,
    screenshot: () => settings.screenshotFromKey(),
    friends: () => { settings.close(); friends.open('list'); },
    bots: () => { settings.close(); bots.open(); },
    setup: () => { settings.close(); setupcard.open(true); },
    menuPages: fivePages.toggleMenu,
    goChat: () => fivePages.go('chat'),
    scan: () => { scanBack = null; startScan('any'); },
    api,
    myDev: api.myIdSync,
    agentName: () => displayAgentName(),
    // P424 (#145): the rescue watchdog answers no `say` — a message sent while it holds the line waits in the offline queue
    // and goes out once Agent J itself is back (the next ready)
    connected: () => state === 'ready' && !session.peer.rescue,
    estopOn: () => controls.estop.on,
    estop: (stop) => (stop ? controls.onEstop() : controls.onResume()),
    canSign: api.canSign,
    openCount: snap.openCount,
    raiseCard: snap.raiseCard,
    rerender,
    textMax: session.textMax,
    asr: () => session.peer.asr,
    p33: () => session.peer.p33,
    saidOld: (text) => snap.synthSaid(text, api.myIdSync()),
    settings: settings.toggleFromKey,
    openSettings: () => settings.open(),
    openNotificationTrigger: ({ kind, ref, reasons }) => {
      if (kind === 'heartbeat') {
        const loc = reasons.includes('daily_schedule') ? 'hb-daily' : reasons.includes('prompt_changed') ? 'hb-prompt' : 'hb-row';
        settings.go(loc, { jumpOnly: true });
      } else if (kind === 'webhook') settings.openHookRule(ref);
      else if (kind === 'scheduled_task') {
        settings.close();
        controls.openPanel('tasks', ref);
      }
    },
    openShotSetting: () => settings.openShot(),     // P398 (#156): the 「自动放入 · 设置里可关」 chip
    repairSupported: () => cmdrun.supports('reconnect'),
    repairConnection: () => { settings.openRescue(); cmdrun.run('reconnect'); },
    resetConn: rescue.resetFromCommand,              // P332: ≡ 重置连接 and /reset
    upgradeHost: settings.upgradeFromKey,
    refreshApp: settings.refreshApp,
    models: openModels,
    asrInstall: installAsr,
    bang: bang.take,                                // P414 (§37.12): 「!」 lines go to the web terminal
    termCard: bang.paintCard,
    permDenied: kind => permRegrant.denied(kind),
    goSetting: loc => settings.go(loc),   // 0389: 「去设置」 and the Agent's settings: links → in place / located
  });
  permRegrant.resume().catch(() => {});   // 0388: the one ask left by 「重新允许」 before its reload
  fivePages.init({ chat: () => controls.openPanel('chat'), memory: () => controls.openPanel('mem'), insert: relay.insertText, send: () => $('send').click(),
    stopSpeech: relay.stopSpeech, sayReviewedLearning: relay.sayReviewedLearning });
  let host;
  try { host = await bootRead(() => dbGet('host')); } catch { return fatal('error.noStore'); }   // N-W1: unknown is not "deleted"
  // 0.15.1: the browser deleted this phone's pairing (Safari private tab closed, site data cleared, …) — say so, not "removed"
  let lost = !host && wasPaired();
  const copy = await unpairedCopy(host);
  if (undone(host) && !seats.unpaired()) await dropCopy(pairingTag(host));   // taken over just before the unpair, or by a write given up as timed out that landed
  if (copy || undone(host)) host = undefined;         // unpaired (here, or on this pairing's seat page), only still stored
  else ({ host, lost } = await settlePairing(host, { ask: bootRead, stop: underway }));   // the pairing can outlive its device key
  if (lost && !underway()) { markPaired(false); $('pair-wiped').hidden = false; }
  await initShare(!!host?.approved && !lost);
  if (underway()) return;
  if (pendingLink) {
    const l = pendingLink; pendingLink = null;
    // 0.15.1: a QR link of the computer this phone is already paired with (reopened from history / a bookmark, or the
    // camera again): the link is one-time and probably spent — keep the pairing and resume. A removed phone has no host
    // record any more (revoked()), so scanning a new QR after a removal still pairs.
    let same = false;
    try {
      const q = parseLink(l, 0, allowRelay);
      same = !!host && host.approved && !lost && q.channel === host.channel && b64u(q.hostPub) === b64u(new Uint8Array(host.hostPub));
    } catch { /* a bad link: startPairing says so */ }
    if (!same) return startPairing(l);
    toast(t('pair.already'));
  }
  if (host && host.approved && !lost) { askPersist(); show('chat'); resume(); openFriendsWanted(); return; }
  if (host && !host.approved && ['replaced', 'revoked'].includes(host.removed)) return revoked(host.removed, host.removedMoved === true);
  if (pairBegun) return;                              // a link pasted while the page was still starting: its pairing goes on
  if (seats.unpairPending()) stayUnpaired(); else if (copy) stayUnpaired(copy); else showIdle();
  if (rootLater) takeRootLater();
}

main();

initHeaderLogo();
