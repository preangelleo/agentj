import * as relayKeys from './keys.js';
// #427 · Settings → 备用 AI 账号: each harness (Claude Code, Codex) keeps several named accounts on the host; one tap makes one
// current. Wire (reports/design/harness-multi-account/CONTRACT.md): acct_get / acct_use / acct_rename / acct_del → acct_res
// {r, ok, view, why?}; adding an account = the AI 登录救援 flow (`auth_start {kind, route, account:{name}}`) writing into a new
// slot — the flow card itself is drawn by authrescue.js into #acct-flow. The view carries names, methods and quota readings
// only (never a token or a path). Everything is textContent.
import { t } from './t.js';
import { resetCreditText } from './reset-credits.js';
import { el, mk, toast, notify } from './ui.js';
import { ask1, gen, isReady } from './session.js';
import * as authrescue from './authrescue.js';
import { scrollToPkRow } from './pkassist.js';
import { approve, canAssert } from './faceid.js';
import { unb64u } from '../proto/wire.js';

/** The harnesses this page knows, in order: [view key, label, the login route a new account takes]. */
export const KINDS = [['claude', 'Claude Code', 'setup_token'], ['codex', 'Codex', 'device']];
export const NAME_MAX = 24, ITEMS_MAX = 8;
const LONG = 11 * 60 * 1000;   // auth_start answers after the passkey card (up to its 10 minutes)
const METHOD = { token: 'acct.mToken', login: 'acct.mLogin', device: 'acct.mDevice' };

let view = null;          // the host's last acct view
let open = false;         // true while Settings → 备用 AI 账号 is open
let form = null;          // {harness, id?} — the name field open for a new account (no id) or a rename
let adding = null;        // {harness, name, route, seen} — a login flow for a new account is running
let poll = null, loadId = 0, watching = false;
let addGeneration = 0;   // monotonic even after an attempt ends (adding returns to null)
let repairing = null;     // the current page's passkey request
let launchdRestart = null;  // this page is waiting for the host's reload
let launchdPoll = null, launchdRefresh = null;
let switching = null;     // {harness, id} — an acct_use switch is in flight
let renaming = null;      // {harness, id} — an acct_rename is in flight
let deleting = '';        // the id whose removal waits for the owner's answer on the host's confirmation card

const tw = (k, fb) => { const s = t(k); return s === k ? (fb || '') : s; };
function say(s, danger = false, why = '', again = null) {
  const m = el('acct-msg'); if (!m) return;
  m.textContent = s || ''; m.classList.toggle('ardanger', !!danger);
  if (why === 'passkey') {
    const actions = mk('span', 'mailbtns');
    actions.append(btn(t('p0300.pk.setup'), 'acct-pk-setup', () => scrollToPkRow()));
    m.append(actions);
  }
  if (again) { const p = mk('span', 'mailbtns'); p.append(btn(t('ar.retry'), 'aj-action--primary acctretry', again)); m.append(p); }
}
function whyText(why) { if (why === 'same_account') return t('acct.sameAccountHelp'); if (why === 'unregistered_login') return t('acct.loginMismatchHelp'); return tw('ar.why.' + why, tw('acct.why.' + why, t('acct.failed'))); }

/** Name rules shared with the host: trimmed, 1–24 characters, unique (case-insensitive) within the harness. → '' or an i18n key. */
export function nameProblem(name, items = [], exceptId = '') {
  const n = String(name || '').trim();
  if (!n) return 'acct.nameEmpty';
  if ([...n].length > NAME_MAX) return 'acct.nameLong';
  if (items.some((it) => it.id !== exceptId && String(it.name || '').trim().toLowerCase() === n.toLowerCase())) return 'acct.nameDup';
  return '';
}
/** `quota:{pct, window, at}` → one short line; anything missing → 「—」. Never estimated. `current`: an account in use — still
 * 「上次读到」 when the host says the number is `old`; `passed` = its week has reset since (vr-1224). */
export function quotaText(q, current) {
  const lead = t(current && !(q && (q.old || q.passed)) ? 'acct.quota' : 'acct.quotaLast');
  if (!q || typeof q.pct !== 'number' || !isFinite(q.pct)) return lead + ' —';
  const w = { '5h': 'acct.w5h', h5: 'acct.w5h', week: 'acct.wWeek', weekly: 'acct.wWeek', '7d': 'acct.wWeek' }[q.window];
  const parts = [w ? t(w) : (typeof q.window === 'string' && q.window.length <= 12 ? q.window : '')];
  if (typeof q.at === 'number' && q.at > 0) {
    const ms = q.at > 1e12 ? q.at : q.at * 1000;
    parts.push(new Date(ms).toLocaleString(document.documentElement.lang || undefined, { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }));
  }
  if (q.passed) parts.push(t('quota.passedWait'));
  const tail = parts.filter(Boolean).join(' · ');
  return lead + ' ' + t('acct.used', { p: String(Math.round(Math.min(100, Math.max(0, q.pct)))) }) + (tail ? ' · ' + tail : '');
}

function launchdPending(next = view) { return next?.claude_launchd_restart_pending === true; }

function stopLaunchdWatch() {
  clearInterval(launchdPoll); launchdPoll = null; launchdRestart = null;
}

function watchLaunchd() {
  launchdRestart = loadId;
  // Renew the 120 s offer ahead of a tap so native verification starts with a fresh challenge.
  launchdPoll ??= setInterval(() => refreshLaunchd(), 45000);
}

function preserveResetCredits(prev, next) {
  const prevItems = prev?.codex?.items;
  const nextItems = next?.codex?.items;
  if (!Array.isArray(prevItems) || !Array.isArray(nextItems)) return next;
  const known = new Map();
  for (const it of prevItems) {
    const rc = it?.reset_credits;
    if (it?.id && rc && rc.status === 'ok' && Number.isSafeInteger(rc.count) && rc.count >= 0) known.set(it.id, rc);
  }
  if (!known.size) return next;
  let changed = false;
  const items = nextItems.map((it) => {
    const rc = it?.reset_credits;
    if (it?.id && rc?.why === 'cache_miss' && known.has(it.id)) {
      changed = true;
      return { ...it, reset_credits: known.get(it.id) };
    }
    return it;
  });
  return changed ? { ...next, codex: { ...next.codex, items } } : next;
}

function acceptView(next, { skipRender = false } = {}) {
  const merged = preserveResetCredits(view, next);
  if (launchdPending(merged)) watchLaunchd();
  else if (launchdPending()) stopLaunchdWatch();
  view = merged;
  if (!skipRender) render();
}

export function onPush(m) {
  if (!open || !m || !m.view || typeof m.view !== 'object') return;
  acceptView(m.view, { skipRender: !!(form || switching || renaming || deleting) });
}

async function refreshLaunchd({ afterRequest = false, reconnect = false } = {}) {
  const owner = loadId, connection = gen();
  if (launchdRestart !== owner || !isReady()
      || (launchdRefresh?.owner === owner && launchdRefresh.connection === connection)
      || (!afterRequest && !reconnect && (document.hidden || repairing === owner || form || adding || switching || renaming || deleting))) return;
  const refresh = launchdRefresh = { owner, connection };
  if (launchdPending()) render();
  let m;
  try {
    m = await ask1({ t: 'acct_get' }, 'acct_res', 15000);
  } finally {
    if (launchdRefresh === refresh) launchdRefresh = null;
  }
  if (owner !== loadId || connection !== gen()) return;
  if (m?.ok && m.view && (reconnect || launchdPending() || launchdPending(m.view))) {
    if (reconnect && !launchdPending(m.view)) stopLaunchdWatch();
    acceptView(m.view);
    if (reconnect || !launchdPending(m.view)) say('');
  } else if (launchdPending()) render();
}

async function call(obj, ms = 15000) {
  if (!isReady()) { say(t('set.offline'), true); return null; }
  const owner = loadId;
  const m = await ask1(obj, 'acct_res', ms);
  if (owner !== loadId) return null;   // closing/reopening invalidates an older page response
  if (m.t !== 'acct_res') { say(m.t === 'timeout' ? t('acct.noAnswer') : t('set.offline'), true); return null; }
  if (m.view && typeof m.view === 'object') acceptView(m.view);
  if (!m.ok) say(m.why === 'conflict' && m.conflict?.length
    ? manualConflict(conflictDetail(m.conflict_sources, m.conflict), m.conflict_sources) : whyText(m.why), true);
  return m;
}

export async function load() {
  stop(); stopLaunchdWatch(); relayKeys.loadRelay(el('acct-relay-keys')).catch(() => {}); const id = ++loadId; open = true; view = null; form = null; switching = null; renaming = null; deleting = '';
  el('acct-list')?.replaceChildren(); el('acct-primary')?.replaceChildren(); say(t('ar.checking'));
  watchFlow();
  const m = await call({ t: 'acct_get' });
  if (id !== loadId) return;
  if (m && m.ok) say('');
  // Resume the account-owned flow; authrescue keeps rescue and account destinations separate.
  const attempt = adding, generation = addGeneration;   // a pre-add snapshot cannot finish a newer same-name attempt
  if (isReady()) ask1({ t: 'auth_get', check: false }, 'auth_res', 15000).then((r) => { if (id === loadId && generation === addGeneration && adding === attempt && r?.t === 'auth_res') authrescue.onPush(r); });
}
export function close() { relayKeys.unmount(el('acct-relay-keys')); ++loadId; open = false; stop(); stopLaunchdWatch(); form = null; switching = null; renaming = null; deleting = ''; }
export function onReady() { refreshLaunchd({ reconnect: true }); }
/** Settings' Esc / Back (layers.js owns Esc in the capture phase): an open name field is put away first → true. */
export function escape() {
  if (!form) return false;
  if (renaming) return true;
  const h = form.harness; form = null; render();
  el('acct-list')?.querySelector(`[data-kind="${h}"] .acctadd, [data-kind="${h}"] .acctren`)?.focus({ preventScroll: true });
  return true;
}
function stop() { clearInterval(poll); poll = null; }

function watchFlow() {
  if (watching) return; watching = true;
  document.addEventListener('visibilitychange', () => refreshLaunchd());
  authrescue.watch((v) => {
    if (!adding?.accepted) return;
    const f = v && v.flow;
    const account = typeof f?.account === 'string' ? f.account : f?.account?.name;
    const own = f?.kind === adding.harness && account === adding.name;
    if (own) adding.seen = true;
    const lost = v && !f && adding.seen;      // the service restarted: that run is gone
    const ended = own && adding.seen && (f.stage === 'done' || f.stage === 'failed');
    if (!ended && !lost) return;
    const ok = !lost && f.stage === 'done', { name, harness, route } = adding, why = lost ? t('ar.interrupted') : f.why || t('ar.failed');
    adding = null; stop(); render();
    say(ok ? '' : why, !ok, '', ok ? null : () => startAdd(harness, route, name));   // stays until the next step, with the way to try again
    notify({kind: ok ? 'success' : 'warn', shape:'rect', text: ok ? t('acct.added', {name}) : why, ms: authrescue.END_MS});
    if (ok) call({ t: 'acct_get' });   // Only this accepted account flow owns its one timed result notice.
  });
}

async function startAdd(harness, route, name) {
  if (adding || switching || renaming || deleting) return;
  form = null;
  if (!isReady()) { render(); say(t('set.offline'), true); return; }
  ++addGeneration;
  const attempt = adding = { harness, name, route, seen: false, accepted: false }; render();   // 添加账号 stays off while this login runs
  say(t('ar.confirm'));
  clearInterval(poll);
  poll = setInterval(() => {
    if (document.hidden || !isReady() || !attempt.accepted) return;
    ask1({ t: 'auth_get', check: false }, 'auth_res', 15000).then((r) => { if (adding === attempt && r?.t === 'auth_res') authrescue.onPush(r); });
  }, 5000);
  const m = await ask1({ t: 'auth_start', kind: harness, route, account: { name } }, 'auth_res', LONG);
  if (adding !== attempt) return;   // a terminal push or newer attempt already owns the result
  if (m.t !== 'auth_res') { adding = null; stop(); render(); say(m.t === 'timeout' ? t('ar.timeout') : t('set.offline'), true); return; }
  attempt.accepted = !!m.ok;
  if (m.view && typeof m.view === 'object') authrescue.onPush(m);
  if (!m.ok) { adding = null; stop(); render(); say(whyText(m.why), true, m.why); return; }
  if (adding === attempt) say(t('ar.started'));
}

async function use(harness, it) {
  if (switching || renaming || deleting) return;
  if (!isReady()) { say(t('set.offline'), true); return; }
  const owner = loadId;
  switching = { harness, id: it.id };
  say('');
  render();
  try {
    const m = await call({ t: 'acct_use', harness, id: it.id, defer_verify: true });
    if (owner === loadId && m && m.ok) toast(t('acct.switched', { name: it.name }), 5000);
  } finally {
    if (owner === loadId) { switching = null; render(); }
  }
}
async function repairLaunchd(id, offer) {
  if (launchdButtonBusy() || !isReady()) return;
  const owner = loadId, connection = gen();
  repairing = owner;
  say('');
  render();
  try {
    let fa;
    try {
      const { challenge, fa: credential } = offer;
      fa = await approve(unb64u(challenge), credential);
    } catch {
      if (owner === loadId) say(t('why.passkey_failed'), true);
      return;
    }
    if (owner !== loadId) return;
    if (connection !== gen()) {
      say(t('acct.why.launchd_override_changed'), true);
      if (isReady()) await call({ t: 'acct_get' });
      return;
    }
    const m = await call({ t: 'acct_use', harness: 'claude', id, repair_launchd: true, fa });
    if (m?.restart === 'requested') {
      watchLaunchd();
      if (m.ok && !launchdPending()) say(t('acct.launchdRestarting'));
      if (isReady() && connection !== gen()) onReady();
      else await refreshLaunchd({ afterRequest: true });
      if (m.ok && owner === loadId && launchdPending()) say('');
    }
  } finally {
    if (repairing === owner) repairing = null;
    if (owner === loadId) render();
  }
}

async function rename(harness, it, name) {
  if (renaming || switching || deleting) return;
  if (!isReady()) { say(t('set.offline'), true); return; }
  const owner = loadId;
  if (form && form.harness === harness && form.id === it.id) form = { ...form, draft: name };
  renaming = { harness, id: it.id };
  say('');
  render();
  try {
    const m = await call({ t: 'acct_rename', harness, id: it.id, name });
    if (owner === loadId && m && m.ok) { form = null; say(''); }
  } finally {
    if (owner === loadId) { renaming = null; render(); }
  }
}
// CEO 11-03: the host's own confirmation card is the one confirmation (no sheet here); the page waits as long as that card can.
async function remove(harness, it) {
  if (deleting || switching || renaming) return;
  if (!isReady()) { say(t('set.offline'), true); return; }
  const owner = loadId;
  deleting = it.id; render(); say(t('acct.delWait', { name: it.name }));
  try {
    const m = await call({ t: 'acct_del', harness, id: it.id }, LONG);
    if (owner === loadId && m && m.ok) { say(''); toast(t(m.leftover ? 'acct.deletedLeft' : 'acct.deleted', { name: it.name }), m.leftover ? 6000 : undefined); }
    else if (owner === loadId && m && m.why === 'io') say(t('acct.delKept', { name: it.name }), true);
  } finally {
    if (owner === loadId) { deleting = ''; render(); }
  }
}
const CONFLICT_SOURCES = {
  process: 'acct.conflictSource0',
  'environment.d': 'acct.conflictSource1',
  systemd: 'acct.conflictSource2',
  'launchd plist': 'acct.conflictSource3',
  'user settings.json': 'acct.conflictSource4',
  'project settings.json': 'acct.conflictSource5',
  'project settings.local.json': 'acct.conflictSource6',
  'launchd environment': 'acct.conflictSource7',
};

function credentialNames(names, login = true) {
  return Array.isArray(names) ? names.filter((n) => ['ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'apiKeyHelper'].includes(n)
    || (login && n === 'CLAUDE_CODE_OAUTH_TOKEN')) : [];
}

function conflictDetail(sources, fallback, login = true) {
  const labels = Object.entries(CONFLICT_SOURCES).flatMap(([source, key]) => {
    const names = credentialNames(sources?.[source], login);
    return names.length ? [t(key) + ' (' + names.join(', ') + ')'] : [];
  });
  return (labels.length ? labels : credentialNames(fallback, login)).join(' · ');
}

function manualConflict(detail, sources, login = true) {
  const names = credentialNames(sources?.['launchd environment'], login);
  const steps = names.map(name => 'launchctl unsetenv ' + name).join(' · ');
  return t(steps ? 'acct.launchdExternal' : 'acct.conflict', { n: detail, steps });
}

function btn(label, cls, fn) {
  const b = document.createElement('button'); b.setAttribute('data-aj-owner', 'aj-action'); b.setAttribute('data-aj-action-context','dialog');
  b.type = 'button'; b.className = 'aj-action aj-action--sm' + (cls ? ' ' + cls : ''); b.textContent = label;
  b.addEventListener('click', fn);
  return b;
}
const note = (text, cls) => mk('p', 'setnote' + (cls ? ' ' + cls : ''), text);

function launchdState(offer, login = true) {
  const pending = launchdPending();
  const names = credentialNames(view.managed_claude_launchd, false).join(', ');
  const blocked = conflictDetail(view.conflict_sources, view.conflict, login);
  const allowed = (pending || !!names) && typeof offer?.challenge === 'string' && !!offer.challenge
    && typeof offer.fa === 'string' && !!offer.fa && canAssert();
  const description = [
    pending ? t('acct.launchdPending') : names ? t(allowed ? 'acct.launchdManaged' : 'acct.launchdManual', { n: names }) : '',
    blocked ? manualConflict(blocked, view.conflict_sources, login) : '',
  ].filter(Boolean).join(' ');
  return { names, pending, blocked, allowed, description };
}

function launchdButtonBusy() {
  return repairing === loadId || launchdRefresh?.owner === loadId || (launchdRestart === loadId && !launchdPending());
}

function launchdButton(id, offer, { allowed, pending }) {
  const button = btn(t(pending ? 'acct.launchdRetry' : 'acct.launchdRepair'), 'aj-action--primary acctuse', () => repairLaunchd(id, offer));
  button.disabled = !allowed || launchdButtonBusy();
  button.setAttribute('aria-describedby', 'acct-cf-' + id);
  return button;
}


/** The inline name field (a new account, or a rename of `it`). Enter = go on, Esc = put it away. */
function nameForm(harness, label, route, items, it) {
  const isSaving = !!(it && renaming && renaming.harness === harness && renaming.id === it.id);
  const box = mk('div', 'acctform');
  const id = 'acct-name-' + harness + (it ? '-' + it.id : '');
  const lab = mk('label', 'setlab', t(it ? 'acct.renameLab' : 'p0269w4.nameLab')); lab.htmlFor = id;   // #452: a name for the NEW account
  const input = document.createElement('input'); input.setAttribute('data-aj-owner', 'aj-account');
  input.id = id; input.type = 'text'; input.className = 'aj-input'; input.autocomplete = 'off'; input.spellcheck = false;
  input.maxLength = NAME_MAX * 2; input.value = form?.draft ?? (it ? it.name : spareName(items));   // 0.26.9 #452: 「备用 1」 ready to go
  input.placeholder = t(harness === 'claude' ? 'acct.namePhClaude' : 'acct.namePh');
  input.disabled = isSaving;
  const err = mk('p', 'setnote ardanger acctform__err'); err.setAttribute('role', 'alert'); err.hidden = true;
  const go = () => {
    if (isSaving) return;
    const n = input.value.trim(), k = nameProblem(n, items, it ? it.id : '');
    if (k) { err.textContent = t(k, { n: String(NAME_MAX) }); err.hidden = false; input.focus(); return; }
    if (it) rename(harness, it, n); else startAdd(harness, route, n);
  };
  const cancel = () => { if (isSaving) return; form = null; render(); };
  input.addEventListener('input', () => { err.hidden = true; });
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); go(); } });   // Esc = escape() via the Settings layer
  const p = mk('p', 'mailbtns');
  const saveBtn = btn(isSaving ? t('acct.saving') : (it ? t('acct.save') : t('acct.next', { h: label })), 'aj-action--primary', go);
  saveBtn.disabled = isSaving;
  if (isSaving) saveBtn.setAttribute('aria-busy', 'true');
  const cancelBtn = btn(t('ar.cancel'), '', cancel);
  cancelBtn.disabled = isSaving;
  p.append(saveBtn, cancelBtn);
  box.append(lab, input, err);
  if (!it) box.append(note(t(harness === 'claude' ? 'acct.addNoteClaude' : 'acct.addNoteCodex')), note(t('acct.noOverwrite')));
  box.append(p);
  if (!isSaving) queueMicrotask(() => input.focus({ preventScroll: true }));
  return box;
}

/** 0.26.9 #452: the first free 「备用 N」 / "Backup N" (never the name of an account already saved). */
export function spareName(items = []) {
  const taken = new Set(items.map((it) => String(it.name || '').trim().toLowerCase()));
  for (let n = 1; n <= ITEMS_MAX + 1; n++) { const name = t('p0269w4.spare', { n: String(n) }); if (!taken.has(name.toLowerCase())) return name; }
  return '';
}
/** 0.26.9 #452: nothing saved yet — the login in use is listed at once as 「当前」 (view.in_use: method + quota, read-only). */
function inUseRow(use) {
  const li = mk('li', 'acctrow acctinuse'); li.dataset.active = '1';
  const head = mk('div', 'arhead');
  head.append(mk('b', 'acctname', t('p0269w4.inUseName')), mk('span', 'archip acctcur', t('acct.current')));
  li.append(head, note(t(METHOD[use.method] || 'acct.mOther') + ' · ' + quotaText(use.quota, true), 'acctmeta'), note(t('p0269w4.inUseNote'), 'acctinusenote'));
  return li;
}
function itemRow(harness, label, route, h, it) {
  const active = it.id === h.active;
  const li = mk('li', 'acctrow'); li.dataset.id = it.id; if (active) li.dataset.active = '1';
  const head = mk('div', 'arhead');
  head.append(mk('b', 'acctname', it.name));
  // vr-1224: `main` = the account the main chat really runs on, sent only when it is not `active` ('' = not known)
  const split = typeof h.main === 'string' && h.main !== h.active, onMain = split && h.main === it.id;
  if (onMain) head.append(mk('span', 'archip acctcur', t('acct.onMain')));
  if (active) head.append(mk('span', 'archip acctcur', t(split ? 'acct.onNew' : 'acct.current')));
  li.append(head);
  li.append(note(t(METHOD[it.method] || 'acct.mOther') + ' · ' + quotaText(it.quota, active || onMain), 'acctmeta'));
  if (active && split && !h.main) li.append(note(t('acct.mainUnknown'), 'acctmeta'));
  if (harness === 'codex') li.append(note(resetCreditText(it.reset_credits ?? it.quota?.reset_credits), 'acctcredits'));
  if (form && form.harness === harness && form.id === it.id) { li.append(nameForm(harness, label, route, h.items, it)); return li; }
  const p = mk('p', 'mailbtns');
  const launchd = harness === 'claude' ? launchdState(it.launchd_repair, it.method === 'login') : null;
  const saved = launchd && !active && credentialNames(view.managed_claude_api, false).join(', ');
  const description = launchd?.description || (saved ? t('acct.managedConflict', { n: saved }) : '');
  const isSwitchingThis = !!(switching && switching.harness === harness && switching.id === it.id);
  const isDeletingThis = deleting === it.id;
  const busyCard = isSwitchingThis || isDeletingThis;
  const busySwitch = !!switching || !!renaming || !!deleting;
  if (launchd?.names || launchd?.pending) p.append(launchdButton(it.id, it.launchd_repair, launchd));
  else if (!active) {
    const u = btn(t(isSwitchingThis ? 'acct.switching' : 'acct.use'), 'aj-action--primary acctuse', () => use(harness, it));
    u.disabled = !!launchd?.blocked || busySwitch;
    if (isSwitchingThis) u.setAttribute('aria-busy', 'true');
    if (description) u.setAttribute('aria-describedby', 'acct-cf-' + it.id);
    p.append(u);
  }
  const ren = btn(t('acct.rename'), 'acctren', () => { form = { harness, id: it.id }; say(''); render(); });
  ren.disabled = busyCard || !!renaming;
  p.append(ren);
  const del = btn(t(isDeletingThis ? 'acct.deleting' : 'acct.del'), 'aj-action--danger acctdel', () => remove(harness, it));
  if (active) { del.disabled = true; del.setAttribute('aria-describedby', 'acct-delnote-' + harness); }
  else if (deleting || isSwitchingThis || renaming) del.disabled = true;
  if (isDeletingThis) del.setAttribute('aria-busy', 'true');
  p.append(del);
  li.append(p);
  if (description) {
    const n = note(description, launchd?.blocked ? 'ardanger acctconflict' : 'acctconflict');
    n.id = 'acct-cf-' + it.id;
    li.append(n);
  }
  if (active && h.items.length > 1) { const n = note(t('acct.delActive'), 'acctdelnote'); n.id = 'acct-delnote-' + harness; li.append(n); }
  else if (active) { const n = note(t('acct.delOnly'), 'acctdelnote'); n.id = 'acct-delnote-' + harness; li.append(n); }
  return li;
}

function harnessCard([harness, label, route]) {
  const h = view[harness];
  const items = Array.isArray(h.items) ? h.items : [];
  const box = mk('div', 'setrow arrow acctgrp'); box.dataset.kind = harness;
  const head = mk('div', 'arhead'); head.append(mk('b', '', label));
  box.append(head);
  const primary = harness === 'claude' && !items.length ? launchdState(h.launchd_repair) : null;
  if (primary?.description) {
    const n = note(primary.description, primary.blocked ? 'ardanger acctconflict' : 'acctconflict');
    n.id = 'acct-cf-primary';
    box.append(n);
  } else if (!items.length && !view.primary && h.in_use && typeof h.in_use === 'object') { const ul = mk('ul', 'acctlist'); ul.append(inUseRow(h.in_use)); box.append(ul); }
  else if (!items.length) box.append(note(t('acct.none')));
  else {
    const ul = mk('ul', 'acctlist');
    for (const it of items) ul.append(itemRow(harness, label, route, { ...h, items }, it));
    box.append(ul);
  }
  if (form && form.harness === harness && !form.id) box.append(nameForm(harness, label, route, items));
  else {
    const p = mk('p', 'mailbtns');
    if (primary?.allowed || primary?.pending) p.append(launchdButton('primary', h.launchd_repair, primary));
    else {
      const isAddingThis = !!(adding && adding.harness === harness && !adding.accepted);
      const add = btn(isAddingThis ? t('acct.adding') : t(items.length || h.in_use || view.primary?.[harness]?.state === 'in' ? 'p0269w4.addAnother' : 'acct.add'), 'acctadd', () => { form = { harness }; say(''); render(); });   // #452: another account, not a re-login
      if (items.length >= ITEMS_MAX || adding || switching || renaming || deleting) add.disabled = true;
      if (isAddingThis) add.setAttribute('aria-busy', 'true');
      p.append(add);
    }
    box.append(p);
    if (items.length >= ITEMS_MAX) box.append(note(t('acct.full', { n: String(ITEMS_MAX) })));
  }
  return box;
}

function renderPrimary() {
  const box = el('acct-primary'); if (!box) return;
  box.replaceChildren(mk('b', '', t('acct.primary')), note(t('acct.primaryNote')));
  for (const [kind, label] of KINDS) {
    const r = view?.primary?.[kind];
    const row = mk('div', 'setrow acctprimary'); row.dataset.kind = kind;
    row.append(mk('b', '', label));
    if (!r || !['in', 'out'].includes(r.state)) row.append(note(t('acct.primaryUnknown')));
    else {
      row.append(note(t(r.state === 'in' ? 'p352.signedIn' : 'p352.signedOut')));
      if (['login', 'sub', 'key', 'cloud', 'helper', 'none'].includes(r.use)) {
        row.append(note(t('p362.use.' + r.use, { name: /^[A-Za-z_][A-Za-z0-9_]{0,63}$/.test(r.use_name || '') ? r.use_name : '' })));
      }
      if (r.pending === true) row.append(note(t('p362.pending')));
    }
    box.append(row);
  }
  const p = mk('p', 'mailbtns');
  p.append(btn(t('acct.primaryEdit'), 'acctprimaryedit', () => el('open-models')?.click()));
  box.append(p, mk('b', '', t('acct.backups')), note(t('acct.preserved')));
}

function render() {
  const list = el('acct-list');
  if (!list || !view) return;
  renderPrimary();
  const out = [];
  for (const k of KINDS) if (view[k[0]] && typeof view[k[0]] === 'object') out.push(harnessCard(k));
  if (!out.length) out.push(note(t('acct.noHarness')));
  list.replaceChildren(...out);
}
