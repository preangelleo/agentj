// P115 (P92, ADR-A196) + P131: the first-run checklist. The host owns the journal and every check; this page only shows the
// host's snapshot (same revision on the phone and this computer's browser) and sends the owner's own taps:
//   Use / I won't use this / Later / start the leaving check / confirm Windows power settings / install or adopt a browser /
//   open a sign-in page → a signed `setup_mark` (agentjarvis-control-v1 over item, choice, revision — a
//   stale revision comes back `changed` and the page re-reads); "Check" → `setup_get` with check:true (a read-only re-probe:
//   the owner's word is a request to check, never proof). Nothing but the ✕ flag below is stored here; no secrets, QR codes or links ever appear.
//   The Ego Lite installation request is ordinary chat. Its dedicated profile uses the same UV card from chat or this page.
// P131 (Leo 10-11): it never covers the chat. A host snapshot only shows a thin banner above the chat (「首次准备 3/12 · 继续」);
// the checklist is its own page (banner or menu → page, ← back to chat). The banner's ✕ / the page's 「收起清单」 closes it at
// once (`setup_close`: every page hides it and it no longer comes back by itself); the menu reopens it (`setup_get` open).
// Every row says where it is done; a row that is not done shows the host's fact / effect / next step (`explain`).
// P131 追加2 (Leo 10-11 09:31 「关闭后还在反复弹」): ✕ on this device is permanent for this device (localStorage "aj.setup.hidden"):
// no snapshot, revision, check, resume or restart brings the banner back here — only the owner's own menu tap reopens it.
import { ask1, isReady, peer, sendApp, randHex } from './session.js';
import { estop, signedWrite, whyText } from './controls.js';
import { t, lang, onLang } from './t.js';
import { mk, toast, pageCopy } from './ui.js';
import { keysSet, newSid, say } from './api.js';
import * as browserProfile from './browser-profile-card.js';

const pick = (o) => (o && typeof o === 'object' ? String((lang() === 'en' ? o.en : o.zh) ?? '') : '');
// The checklist already owns the bilingual Ego Lite copy.
const EGO_INSTALL = 'setup.ego.install';
const EGO_RETRY = 'setup.ego.retry';

const GROUPS = ['core', 'machine', 'browser', 'google', 'privacy', 'optional'];
const WHERE = ['auto', 'local', 'phone'];
const STATES = ['verified', 'pending', 'waiting_local', 'attention', 'deferred', 'unsupported', 'not_applicable', 'stale'];
const EGO_REQUEST = 'request_ego_profile';
const WINDOWS_AWAKE_CONFIRM = 'confirm_windows_awake';
const NEXT = ['install_browser', 'adopt_browser', 'open_login', 'check'];
const stateText = (s) => (STATES.includes(s) ? t('setup.st.' + s) : String(s));
const el = (id) => document.getElementById(id);
let H = { openPanel: () => {}, view: () => null, syncCards: () => Promise.resolve(false) };
let initialization = [], installing = false;
let S = null, busy = false, wired = false, pendingClose = false;
let emptyMessage = 'setup.offline', pendingOpen = null;
let isolationIntro = null;
const HIDE_KEY = 'aj.setup.hidden';
const expanded = new Set();
function hiddenHere() { try { return localStorage.getItem(HIDE_KEY) === '1'; } catch { return false; } }
function hideHere(on) { try { if (on) localStorage.setItem(HIDE_KEY, '1'); else localStorage.removeItem(HIDE_KEY); } catch { /* blocked storage: host flag only */ } }

export function configure(hooks) { H = { ...H, ...hooks }; }

function valid(m) {
  return m && Number.isInteger(m.revision) && m.revision > 0 && Array.isArray(m.items) && m.items.length <= 64 &&
    m.items.every((i) => i && typeof i.id === 'string' && /^[a-z]{2,20}$/.test(i.id)) && m.counts && typeof m.counts === 'object';
}

function takeSnapshot(m) {
  if (!valid(m) || (S && m.revision < S.revision)) return false;
  S = m;
  return true;
}

function wire() {
  if (wired) return;
  wired = true;
  el('setup-banner-open')?.addEventListener('click', () => open(false));
  el('setup-banner-x')?.addEventListener('click', () => closeList());
  el('setup-close')?.addEventListener('click', () => { closeList(); H.openPanel('chat'); });
  onLang(() => render());
}

/** A host snapshot (`setup_card`). It never opens the page by itself: it only (re)draws the banner and an open page. */
export function card(m) {
  if (Array.isArray(m?.initialization) && m.initialization.length <= 25) {
    const incoming = m.initialization.filter(c => /^[a-z0-9][a-z0-9-]{1,39}$/.test(c?.name || '') && Array.isArray(c.rows) && c.rows.length <= 24);
    initialization = [...initialization.filter(c => !incoming.some(n => n.name === c.name)), ...incoming].slice(-25);
    wire(); render(); return;
  }
  if (!takeSnapshot(m)) return;
  wire();
  if (pendingClose && !S.closed && isReady()) { pendingClose = false; sendClose(); S = { ...S, closed: true }; }
  render();
}

export function setIsolation(state) {
  const key = typeof state?.target !== 'boolean' ? null
    : state.status === 'paused' ? 'isolation.prepPaused'
    : state.fresh === true && !state.target ? 'isolation.prepFresh'
    : state.target ? 'isolation.prepOn' : 'isolation.prepOff';
  if (isolationIntro === key) return;
  isolationIntro = key;
  if (H.view() === 'setup') renderPage();
}

export function clear() { isolationIntro = null; expanded.clear(); initialization = []; installing = false; S = null; busy = false; pendingClose = false; pendingOpen = null; emptyMessage = 'setup.offline'; render(); }
export const isOpen = () => H.view() === 'setup';

/** The page: from the banner (already have the snapshot) or the menu (reopen: a closed checklist shows again). */
export async function open(reopen) {
  wire();
  if (reopen) hideHere(false);                        // the owner's own tap: this device shows it again
  pendingClose = pendingClose && !reopen;
  const request = { t: 'setup_get', check: false, ...(reopen ? { open: true } : {}) };
  pendingOpen = request;
  const connected = isReady() && !peer.rescue;
  emptyMessage = connected ? 'mem.loading' : 'setup.offline';
  H.openPanel('setup');
  render();
  if (!connected) { if (!S) toast(t('setup.offline'), 3000); return; }
  await loadOpen(request);
}

async function loadOpen(request) {
  const m = await ask1(request, 'setup_card', 30000);
  if (pendingOpen !== request) return;
  if (m?.t === 'offline') {
    emptyMessage = 'setup.offline';
  } else {
    pendingOpen = null;
    if (takeSnapshot(m)) pendingClose = false;
    emptyMessage = m?.result === 'needs_setup' ? 'setup.legacyNeedsSetup' : 'setup.unreachable';
  }
  render();
}

export function onReady() {
  if (!isOpen() || pendingClose) { pendingOpen = null; return; }
  if (!pendingOpen) return;
  pendingOpen = { ...pendingOpen };                    // an earlier generation's reply cannot replace this one
  emptyMessage = 'mem.loading';
  render();
  void loadOpen(pendingOpen);
}

function sendClose() { sendApp({ t: 'setup_close', r: randHex(8) }); }

/** ✕: hidden at once on this page; the host hides it everywhere and stops showing it by itself. Offline: sent on reconnect. */
export function closeList() {
  pendingOpen = null;
  hideHere(true);
  if (S) S = { ...S, closed: true };
  if (isReady()) sendClose(); else pendingClose = true;
  render();
}

const btn = (cls, label, fn, id) => {
  const b = mk('button', 'aj-action ' + cls, label, 'aj-action'); b.type = 'button'; if (id) b.id = id;
  b.disabled = busy; b.addEventListener('click', () => { if (!busy) fn(); }); return b;
};

async function mark(item, choice) {
  if (!S || busy) return;
  busy = true; render();
  const r = await signedWrite('setup_mark', { item, choice, rev: S.revision }, { t: 'setup_mark', item, choice, rev: S.revision });
  busy = false;
  if (!r.ok) {
    if (r.why === 'changed') await refresh(false);
    else if (choice === EGO_REQUEST && r.why === 'no_passkey') toast(browserProfile.needKey(), 4000);
    else toast(pick(r.hint) || t('setup.notSaved', { why: whyText(r.why) }), 4000);
  } else if (choice === EGO_REQUEST && typeof r.offer_id === 'string') {
    await openEgoConsent(r.offer_id);
  }
  render();
}

async function askAgent(request) {
  if (busy) return;
  if (estop.on) { toast(t('r.say.stopped'), 3200); return; }
  busy = true; render();
  try {
    const result = await say({ sid: newSid(), text: t(request + '.prompt') });
    if (!result.ok) {
      const key = 'r.say.err.' + result.why;
      const error = result.why === 'stopped' ? t('r.say.stopped') : t(key);
      toast(error === key ? t('r.say.err.other') : error, 3000);
      return;
    }
    toast(t(request + '.sent'), 2200);
    if (H.view() === 'setup') H.openPanel('chat');
  } finally {
    busy = false; render();
  }
}

async function openEgoConsent(id) {
  if (!isReady()) { toast(t('setup.offline'), 4000); return; }
  if (await browserProfile.open(id)) return;
  await H.syncCards();
  if (isOpen() && S?.browser_source?.offer_id === id && !await browserProfile.open(id)) {
    toast(browserProfile.needKey(), 4000);
  }
}

function netHint() {
  const c = navigator.connection;
  const type = c && typeof c.type === 'string' ? c.type : '';
  return type === 'cellular' ? 'cellular' : type === 'wifi' ? 'wifi' : 'unknown';
}

async function micState() {
  try { const p = await navigator.permissions.query({ name: 'microphone' }); return ['granted', 'denied', 'prompt'].includes(p.state) ? p.state : null; } catch { return null; }
}

/** Ask the host for the snapshot; with check, a live read-only re-probe (optionally one item). */
export async function refresh(check, item) {
  if (!isReady()) { toast(t('setup.offline'), 3000); return; }
  busy = true; render();
  const req = { t: 'setup_get', check: !!check, net: netHint() };
  if (item) req.item = item;
  const mic = item === 'phonepermissions' || !item ? await micState() : null;
  if (mic) req.perm = { mic };
  const m = await ask1(req, 'setup_card', 90000);
  busy = false;
  if (m && m.t === 'setup_card' && valid(m)) takeSnapshot(m);
  else if (m && m.t === 'setup_card' && m.result === 'needs_setup' && !S) toast(t('setup.legacyNeedsSetup'), 4000);
  else if (m && m.t !== 'setup_card') toast(t('setup.unreachable'), 3000);
  render();
}

// ---------------------------------------------------------------- the chat banner
function renderBanner() {
  const b = el('setup-banner');
  if (!b) return;
  const show = !!S && !S.closed && !hiddenHere();
  b.hidden = !(show || initialization.length > 0 && !hiddenHere());
  if (b.hidden) return;
  if (!S) { const label = el('setup-banner-open'); if (label) label.textContent = t('setup.installLane.banner'); return; }
  const p = S.progress && Number.isInteger(S.progress.total) ? S.progress : { done: S.counts.verified, total: S.items.length };
  el('setup-banner-open').textContent = S.remote_ready ? t('setup.bannerReady') : t('setup.banner', { d: p.done, n: p.total });
}

// ---------------------------------------------------------------- the page
const needsEgoInstall = (i) => i.id === 'browser' && i.reason === 'ego_profile_required';
const hasEgoOffer = (i) => i.id === 'browser' && i.reason === 'ego_profile_offer';
const needsEgoRetry = (i) => i.id === 'browser' && i.reason === 'ego_profile_retry';
const needsEgoRequest = (i) => i.id === 'browser' && Array.isArray(i.explain?.next) && i.explain.next.includes(EGO_REQUEST);
const needsEgoHost = (i) => i.id === 'browser' && ['ego_not_running', 'ego_profile_unknown', 'ego_unreachable'].includes(i.reason);
const hasWindowsAwakeHint = (i) => i.id === 'awake' &&
  ['windows_readback_unavailable', 'windows_sleep_enabled', 'host_readback', 'owner_confirmed'].includes(i.reason);

function itemStateText(i) {
  if (i.id === 'awake' && i.state === 'verified' && ['host_readback', 'owner_confirmed'].includes(i.source)) {
    return pick(i.source_label) || stateText(i.state);
  }
  return stateText(i.state);
}

function whereTag(i) {
  if (i.state === 'unsupported') return t('setup.where.unsupported');
  if (needsEgoInstall(i)) return t(EGO_INSTALL + '.where');
  if (needsEgoHost(i) || hasWindowsAwakeHint(i)) return t('setup.where.local');
  if (hasEgoOffer(i) || needsEgoRetry(i) || needsEgoRequest(i)) return t(EGO_RETRY + '.where');
  const w = ['browser', 'phone', 'exit', 'google'].includes(i.id) ? 'phone' : i.where;   // placement follows the actual owner action, not a legacy state name
  return t('setup.where.' + (WHERE.includes(w) ? w : 'local'));
}

function sourceLine() {
  const s = S.browser_source;
  if (!s || typeof s !== 'object') return '';
  if (s.kind === 'adopted') return t(s.running === false ? 'setup.src.adoptedOff' : 'setup.src.adopted', { port: s.port });
  if (s.kind === 'own') return t('setup.src.own');
  if (s.kind === 'offer') return Number.isInteger(s.port) ? t('setup.src.offer', { port: s.port }) : '';
  return t('setup.src.none');
}

function actionNote() {
  const a = S.action;
  if (!a || typeof a !== 'object' || !NEXT.includes(a.choice)) return '';
  const port = S.browser_source?.port ?? '';
  if (a.state === 'running') return t('setup.act.running.' + a.choice);
  if (a.state === 'failed') return t('setup.act.failed', { why: String(a.reason || a.result || '') });
  if (a.result === 'connected') return t('setup.installLane.egoConnected');
  if (a.choice === 'open_login') {
    if (a.adopted) return t(a.raised ? 'setup.act.openedAdopted' : 'setup.act.openedAdoptedNoRaise', { port });
    return t(a.raised ? 'setup.act.opened' : 'setup.act.openedNoRaise');
  }
  return t('setup.act.done.' + a.choice, { port });
}

function nextButtons(row, i) {
  if (needsEgoInstall(i)) {
    row.append(btn('aj-action--primary', t(EGO_INSTALL + '.button'), () => askAgent(EGO_INSTALL), 'setup-ask-ego-install'));
    return true;
  }
  const ex = i.explain;
  const canConfirmAwake = i.id === 'awake' && i.state === 'waiting_local' && i.reason === 'windows_readback_unavailable' && !!pick(ex?.confirm_label);
  const list = (ex && Array.isArray(ex.next) ? ex.next : []).filter((n) =>
    (NEXT.includes(n) && !(n === 'adopt_browser' && S.browser_source?.backend === 'ego-lite')) ||
    (canConfirmAwake && n === WINDOWS_AWAKE_CONFIRM));
  list.forEach((n, k) => {
    const cls = k === 0 ? 'aj-action--primary' : '';
    if (n === 'check') row.append(btn(cls, t('setup.check'), () => refresh(true, i.id), 'setup-check'));
    else row.append(btn(cls, n === WINDOWS_AWAKE_CONFIRM ? pick(ex.confirm_label) : t('setup.next.' + n),
      () => mark(i.id, n), 'setup-' + n.replaceAll('_', '-')));
  });
  return list.length > 0;
}

function actions(box, i, inline = false) {
  const row = mk('div', 'ajrow setup-actions');
  const optional = i.need !== 'required';
  const egoConsent = hasEgoOffer(i) || needsEgoRetry(i) || needsEgoRequest(i);
  const unused = () => row.append(btn('', t('setup.unused'), () => mark(i.id, 'unused'), 'setup-unused'));
  if (egoConsent) {
    const id = S.browser_source?.offer_id;
    if (hasEgoOffer(i) && id) row.append(btn('aj-action--primary', browserProfile.title(), () => openEgoConsent(id), 'setup-adopt-browser'));
    else if (needsEgoRequest(i)) {
      row.append(btn('aj-action--primary', browserProfile.title(), () => mark(i.id, EGO_REQUEST), 'setup-adopt-browser'));
      if (i.explain.next.includes('check')) nextButtons(row, i);
      if (!needsEgoRetry(i) && optional) unused();
    } else row.append(btn('aj-action--primary', t(EGO_RETRY + '.button'), () => askAgent(EGO_RETRY), 'setup-ego-retry'));
  } else if (i.id === 'exit') {
    if (S.exit_armed) {
      box.appendChild(pageCopy(mk('p', 'setup-note', t('setup.exitNote'), 'aj-setup')));
      row.append(btn('aj-action--primary', t('setup.exitSent'), () => refresh(true, 'exit'), 'setup-check'));
    } else {
      row.append(btn('aj-action--primary', t('setup.exitStart'), () => mark('exit', 'start_exit'), 'setup-exit'));
    }
  } else if (i.state === 'deferred') {
    row.append(btn('aj-action--primary', t('setup.continue'), () => mark(i.id, 'selected'), 'setup-use'));
    if (optional) unused();
  } else if (nextButtons(row, i)) {
    if (optional) unused();
  } else if (i.choice === 'undecided') {
    row.append(btn('aj-action--primary', t('setup.use'), () => mark(i.id, 'selected'), 'setup-use'));
    if (optional) unused();
  } else {
    if (i.state !== 'unsupported') row.append(btn('aj-action--primary', t('setup.check'), () => refresh(true, i.id), 'setup-check'));
    if (optional) unused();
  }
  if (inline && !['exit', 'browser'].includes(i.id) && i.choice === 'undecided' && !row.querySelector('#setup-use')) row.prepend(btn('aj-action--primary', t('setup.use'), () => mark(i.id, 'selected'), 'setup-use'));
  if (!egoConsent && i.id !== 'exit' && (inline || i.state !== 'deferred')) row.append(btn('aj-action--quiet', t('setup.later'), () => mark(i.id, 'later'), 'setup-later'));
  if (inline) for (const b of row.querySelectorAll('[id]')) b.id += '-' + i.id;
  row.dataset.item = i.id;
  box.appendChild(row);
}

function instructions(box, i, current = false) {
  if (needsEgoInstall(i)) {
    const fact = pageCopy(mk('p', 'setup-fact', t(EGO_INSTALL + '.fact'), 'aj-setup'));
    if (current) fact.id = 'setup-fact';
    box.append(fact);
    return;
  }
  box.appendChild(pageCopy(mk('p', 'setup-hint', pick(i.hint), 'aj-setup')));
  const key = ['seat', 'harness', 'desktop', 'phone', 'passkey', 'phonepermissions', 'sudo', 'awake', 'service', 'network', 'updates', 'keyring', 'files', 'macfiles', 'browser', 'google', 'fda', 'accessibility', 'automation', 'screen', 'hardware', 'tg', 'wx', 'botkey', 'exit'].includes(i.id) ? i.id
    : ['gmail', 'youtube', 'bili', 'douyin', 'wechat', 'sites'].includes(i.id) ? 'login' : null;
  if (key && !hasWindowsAwakeHint(i) && !(key === 'browser' && S.browser_source?.backend === 'ego-lite'))
    box.appendChild(pageCopy(mk('p', 'setup-step', t('setup.step.' + key), 'aj-setup')));
  if (i.explain) for (const k of ['fact', 'effect']) {
    const text = pick(i.explain[k]);
    if (text) box.appendChild(pageCopy(mk('p', 'setup-' + k, text, 'aj-setup')));
  }
}

function overview(box) {
  const wrap = mk('div', 'setup-all');
  for (const g of GROUPS) {
    const rows = S.items.filter((i) => i.group === g);
    if (g === 'optional') rows.sort((a,b) => { const order = lang() === 'en' ? ['tg','wx'] : ['wx','tg']; return (order.includes(a.id) ? order.indexOf(a.id) : 2) - (order.includes(b.id) ? order.indexOf(b.id) : 2); });
    if (!rows.length) continue;
    const gt = (S.groups || []).find((x) => x.id === g);
    wrap.appendChild(mk('h3', 'setup-group', pick(gt?.title) || g, 'aj-setup'));
    if (g === 'browser' && sourceLine()) { const p = pageCopy(mk('p', 'setup-src', sourceLine(), 'aj-setup')); p.id = 'setup-src'; wrap.appendChild(p); }
    const ul = mk('ul', 'setup-list');
    for (const i of rows) {
      const li = mk('li', 'setup-row');
      const st = i.choice === 'unused' ? t('setup.st.unused')
        : needsEgoInstall(i) ? t(EGO_INSTALL + '.state')
        : hasEgoOffer(i) ? t('setup.installLane.egoPending')
        : i.choice === 'undecided' && i.state !== 'verified' && i.state !== 'not_applicable'
          ? t('setup.st.undecided') + (i.state === 'unsupported' ? ' · ' + stateText('unsupported') : '')
          : itemStateText(i);
      li.dataset.state = i.choice === 'unused' ? 'unused' : i.state;
      li.dataset.id = i.id;
      const name = mk('span', 'setup-name', pick(i.title));
      if (i.choice !== 'unused' && i.state !== 'verified' && i.state !== 'not_applicable') name.appendChild(mk('span', 'setup-tag', whereTag(i)));
      const status = mk('span', 'setup-st', st);
      const actionable = i.choice !== 'unused' && (i.choice === 'undecided' || !['verified', 'not_applicable'].includes(i.state));
      if (actionable) {
        const detail = mk('details', 'setup-detail');
        detail.open = expanded.has(i.id);
        const summary = mk('summary', 'setup-summary');
        summary.append(name, status);
        const body = mk('div', 'setup-detail-body');
        instructions(body, i);
        actions(body, i, true);
        detail.append(summary, body);
        detail.addEventListener('toggle', () => { if (!detail.isConnected) return; if (detail.open) expanded.add(i.id); else expanded.delete(i.id); });
        li.append(detail);
      } else li.append(name, status);
      ul.appendChild(li);
    }
    wrap.appendChild(ul);
  }
  box.appendChild(wrap);
}

async function runInstall() {
  if (!S || installing || !isReady()) return;
  installing = true; render();
  const target = { item: 'harness', op: 'ai.install', params: { cli: 'opencode', source: 'official' }, rev: S.revision };
  try {
    const r = await signedWrite('setup_run', target, { t: 'setup_run', ...target });
    toast(r.ok ? t('setup.installLane.openCodeInstalled') : whyText(r.why), 5000);
  } finally { installing = false; render(); }
}

function preparation(box) {
  for (const c of initialization) {
    const section = mk('section', 'setup-all');
    section.append(mk('h3', '', c.name + (t('setup.installLane.packagePreparation')), 'aj-setup'));
    for (const row of c.rows) {
      const status = { ready: 'setup.installLane.status.ready', missing: 'setup.installLane.status.missing', degraded: 'setup.installLane.status.degraded' }[row?.status];
      if (!status || typeof row.stage !== 'string') continue;
      section.append(pageCopy(mk('p', '', row.stage.slice(0, 300) + ' · ' + t(status), 'aj-setup')));
      if (row.status !== 'ready') section.append(pageCopy(mk('p', 'setup-note', String(row.if_missing || '').slice(0, 300) + ' · ' + String(row.degrade || '').slice(0, 300), 'aj-setup')));
    }
    section.append(pageCopy(mk('p', 'setup-note', t('setup.installLane.localFact'), 'aj-setup')));
    if (Array.isArray(c.config) && c.config.length) section.append(pageCopy(mk('p', '', 'Config: ' + c.config.slice(0, 24).map(String).join(', '), 'aj-setup')));
    for (const key of (Array.isArray(c.key_requests) ? c.key_requests.slice(0, 24) : [])) {
      if (!/^[A-Z][A-Z0-9_]{0,63}$/.test(key?.name || '')) continue;
      section.append(btn('', (t('setup.installLane.keyCard')) + key.name, async () => {
        const r = await keysSet(key.name); if (!r?.ok) toast(whyText(r?.why), 4000);
      }));
    }
    box.append(section);
  }
  if (S) {
    const section = mk('section', 'setup-all');
    section.append(pageCopy(mk('p', 'setup-note', installing ? (t('setup.installLane.openCodeProgress')) : (t('setup.installLane.openCodeFact')), 'aj-setup')));
    if (installing) {
      const cancel = mk('button', 'aj-action', t('setup.installLane.openCodeCancel'), 'aj-action');
      cancel.type = 'button';
      cancel.addEventListener('click', () => signedWrite('setup_cancel', {}, { t: 'setup_cancel' }));
      section.append(cancel);
    } else section.append(btn('aj-action--primary', t('setup.installLane.openCodeInstall'), runInstall));
    box.append(section);
  }
}

function renderPage() {
  const box = el('setup-main');
  if (!box) return;
  const sticky = el('setup-sticky');
  if (sticky) {
    sticky.textContent = S?.browser_source?.backend === 'ego-lite' ? t(EGO_INSTALL + '.sticky') : t('setup.sticky');
  }
  box.replaceChildren();
  if (S && isolationIntro) {     // about the whole checklist: once, right under the page note, never under a group title
    const iso = pageCopy(mk('p', 'setup-note', t(isolationIntro), 'aj-setup')); iso.id = 'setup-isolation';
    box.append(iso);
  }
  preparation(box);
  if (!S) {
    delete box.dataset.revision;
    box.appendChild(pageCopy(mk('p', 'setup-note', t(emptyMessage), 'aj-setup')));
    return;
  }
  const cur = S.items.find((i) => i.id === S.current);
  const kicker = S.remote_ready ? t('setup.kickerReady') : t('setup.kicker', { g: S.group, n: GROUPS.length });
  box.append(pageCopy(mk('p', 'setup-kicker', kicker, 'aj-setup')));
  const h = mk('h2', '', S.remote_ready ? t('setup.titleReady') : cur ? pick(cur.title) : t('setup.titleStart'), 'aj-setup');
  h.id = 'setup-title';
  box.appendChild(h);
  if (!isReady() && Number.isInteger(S.updated_at)) {     // the host is the authority: offline = its last known revision
    const at = new Date(S.updated_at * 1000).toLocaleTimeString(lang() === 'en' ? 'en-GB' : 'zh-CN', { hour: '2-digit', minute: '2-digit' });
    box.appendChild(pageCopy(mk('p', 'setup-note', t('setup.offlineAt', { at }), 'aj-setup')));
  }
  if (S.remote_ready) {
    box.appendChild(pageCopy(mk('p', 'setup-note', t('setup.readyNote'), 'aj-setup')));
    const un = S.items.filter((i) => i.choice === 'unused').map((i) => pick(i.title));
    if (un.length) box.appendChild(pageCopy(mk('p', 'setup-note', t('setup.notEnabled', { list: un.join(lang() === 'en' ? ', ' : '、') }), 'aj-setup')));
  } else if (cur) {
    const ego = needsEgoInstall(cur);
    const state = ego ? t(EGO_INSTALL + '.state') : itemStateText(cur);
    const where = pageCopy(mk('p', 'setup-where', whereTag(cur) + ' · ' + state, 'aj-setup')); where.id = 'setup-where';
    box.append(where);
    instructions(box, { ...cur, explain: null }, true);
    if (cur.explain && !ego) {
      const f = pageCopy(mk('p', 'setup-fact', pick(cur.explain.fact), 'aj-setup')); f.id = 'setup-fact';
      const e = pageCopy(mk('p', 'setup-effect', pick(cur.explain.effect), 'aj-setup')); e.id = 'setup-effect';
      box.append(f, e);
    }
    const note = actionNote();
    if (note && (S.action?.item === cur.id || (S.action?.item === 'browser' && cur.group === 'browser'))) {
      const n = pageCopy(mk('p', 'setup-act', note, 'aj-setup')); n.id = 'setup-act'; box.appendChild(n);
    }
    actions(box, cur);
  } else {
    box.appendChild(pageCopy(mk('p', 'setup-note', t('setup.nothing'), 'aj-setup')));
  }
  box.appendChild(pageCopy(mk('p', 'setup-counts', t('setup.counts', { v: S.counts.verified, u: S.counts.unused, t: S.counts.todo, a: S.counts.auto, d: S.counts.undecided }), 'aj-setup')));
  overview(box);
  box.dataset.revision = String(S.revision);
}

function render() {
  renderBanner();
  if (H.view() === 'setup') renderPage();
}
