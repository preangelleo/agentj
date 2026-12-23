import { descriptor, ensureForCeremony, isBinding, requestOffer } from './rosterbind.js';
import { createSameOwnerStart, install as installSameOwnerStart } from './sameowner-start.js';
import { copyButton } from './copycode.js';
import { S, touch, askDone, retryPairingPreparation } from './snap.js';
// Agent friends (PROTOCOL §17.7, 0.16): the /friends page and the two cards the host puts in the main chat.
// The page is READ-ONLY for conversations: there is no field that sends text to a friend (the host would refuse it anyway,
// `fr_send_refused`); the owner speaks to a friend only through the main Agent. What the page can do is what Leo asked for:
// see friends and their conversations, add a friend by ID, change a friend's group, see usage, block / unblock / delete,
// show / edit my card, edit policy groups. Reads are plain requests on the paired session (fr_list, fr_hist, fr_usage);
// every write carries the §8 control signature of this device's approval key (controls.signedWrite).
// Host data is untrusted display text: textContent only, lengths capped.
import { ask1, isReady, gen, sendApp, channel, peer } from './session.js';
import { b64u, friendAnswer, parseAgentId, friendLink, GROUP_ID_RE, FRIEND_CTX_MAX } from '../proto/wire.js';
import { sshScope, sshTarget } from './ssh-consent.js';
import { ownerConfirmChallenge, verifyBinding } from './ownergrant.js';
import { signKey } from './store.js';
import { myDeviceId } from './api.js';
import { signed, signedWrite, commandFa, whyText } from './controls.js';
import { qrSvg } from './qr.js';
import { t, locale, fillText } from './t.js';
import { el, mk, toast, toastAction, notify, confirmSheet, pageCopy } from './ui.js';
import { approve as passkeyApprove } from './faceid.js';
import { copyable } from './copycode.js';   // P292
import { offerSetupHere } from './pkassist.js';   // #0306 A5: no passkey yet → the 「在本机设置」 offer
import { mentionAt } from './five-pages.js';   // P426 #170: the same @ detection as the main chat's mentions
const cmdNote = (cls, key) => { const p = pageCopy(mk('p', cls, undefined, 'aj-friends')); fillText(p, t(key)); return p; };   // P292: `agentj friends on` as code + ⧉

let H = { openPanel: () => {}, agentName: () => 'Agent J', foldCard: () => {} };
export function configure(h) { H = { ...H, ...h }; }

const V = { view: 'list', friend: null, group: null, addId: '', addNote: '', sent: false };
let data = null;                  // the last fr_list_res (normalized)
let hist = { friend: null, items: [], more: false, loading: false };
let usage = null;                 // the last fr_usage_res for V.friend
let ctxText = { friend: null, text: null };   // P73: the last fr_ctx_res (this friend's 「补充设定」, the owner's own text)
let ctxDraft = { friend: null, text: null };  // P73: what is typed and not saved yet (survives a redraw)
let loadSeq = 0;
// P426 #170: 「我的设备」 — the owner's own Same owner devices as one group (fr_glog → fr_glog_res; posting = signed fr_gsay)
let glog = { items: [], members: [], me: null, more: false, loading: false };
let gDraft = '';
const BUILTIN = ['default', 'friend', 'colleague'];
const WIN = ['min', 'hour', 'day', 'month'];

// ---------------------------------------------------------------- small helpers
const rowIn = (box) => { const r = mk('div', 'ajrow'); box.append(r); return r; };
const str = (v, n = 200) => (typeof v === 'string' ? v.slice(0, n) : '');
const int = (v) => (Number.isInteger(v) ? v : null);
const q = (s) => t('fr.quote', { s });
const shortId = (id) => (typeof id === 'string' && id.length > 12 ? id.slice(0, 7) + '…' + id.slice(-4) : String(id ?? ''));
function btn(cls, text, on, id) {
  const b = mk('button', 'aj-action ' + (cls || ''), text, 'aj-action'); b.type = 'button';
  if (id) b.id = id;
  if (on) b.addEventListener('click', on);
  return b;
}
function when(ts) {
  if (!Number.isFinite(ts) || ts <= 0) return '';
  const d = new Date(ts), now = new Date();
  const same = d.toDateString() === now.toDateString();
  return d.toLocaleString(locale(), same ? { hour: '2-digit', minute: '2-digit', hour12: false } : { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
}
const nf = () => new Intl.NumberFormat(locale(), { notation: 'compact', maximumFractionDigits: 1 });
const num = (v) => (v == null ? '—' : nf().format(v));
export function groupName(g) {
  if (!g) return '';
  return g.builtin && BUILTIN.includes(g.id) ? t('fr.g.' + g.id) : str(g.name, 32) || String(g.id);
}
const groupById = (id) => (data ? data.groups.find((g) => g.id === id) : null);

function normGroup(g) {
  if (!g || typeof g !== 'object' || typeof g.id !== 'string' || !GROUP_ID_RE.test(g.id)) return null;
  const lim = g.limits && typeof g.limits === 'object' ? g.limits : {};
  const win = (o) => Object.fromEntries(WIN.map((w) => [w, int(o && o[w])]));
  const auto = g.auto && typeof g.auto === 'object' ? g.auto : {};
  const topics = (a) => (Array.isArray(a) ? a.filter((x) => typeof x === 'string').map((x) => x.slice(0, 80)).slice(0, 20) : []);
  return {
    id: g.id, name: str(g.name, 32), builtin: g.builtin === true,
    limits: { msg: win(lim.msg), tok: win(lim.tok), min_interval_s: int(lim.min_interval_s), max_len: int(lim.max_len) },
    auto: { mode: ['off', 'scoped', 'all'].includes(auto.mode) ? auto.mode : 'scoped', allow: topics(auto.allow), ask: topics(auto.ask),
      max_auto_rounds: int(auto.max_auto_rounds) ?? 6 },
  };
}
function normList(m) {
  const me = m.me && typeof m.me === 'object' ? m.me : {};
  const card = me.card && typeof me.card === 'object' ? me.card : {};
  const lastOf = (v) => (Number.isFinite(v) ? { ts: v, text: '' } : v && typeof v === 'object' ? { ts: Number(v.ts) || 0, text: str(v.text, 120) } : { ts: 0, text: '' });
  return {
    me: { id: parseAgentId(str(me.id, 64)) || str(me.id, 64), discoverable: me.discoverable !== false, on: me.on !== false,
      card: { name: str(card.name, 64), owner: str(card.owner, 32), intro: str(card.intro, 140) } },
    friends: (Array.isArray(m.friends) ? m.friends : []).filter((f) => f && typeof f.id === 'string').slice(0, 500).map((f) => ({
      id: f.id.slice(0, 64), remark: str(f.remark, 80), name: str(f.name, 64) || shortId(f.id), owner: str(f.owner, 32), intro: str(f.intro, 140), group: str(f.group, 32),
      ssh: sshScope(f), holdForOwner: f.hold_for_owner === true, sameOwner: ['active', 'pending'].includes(f.same_owner) ? f.same_owner : 'none',
      // P417 #186: the code shown in place (null = a host that does not send it), whether this side already said yes, why it ended
      soCode: typeof f.same_owner_code === 'string' ? (/^\d{6}$/.test(f.same_owner_code) ? f.same_owner_code : '') : null,
      // #0306 A5 R-F1: why this pending round cannot be confirmed here (the other computer's Agent J is too old / has no bound remote)
      soWhy: f.same_owner === 'pending' && SO_PEER_WHY.includes(f.same_owner_why) ? f.same_owner_why : '',
      soWait: f.same_owner_wait === true, soEnd: ['declined', 'expired', 'ended'].includes(f.same_owner_end) ? f.same_owner_end : '', state: str(f.state, 32), blocked: f.blocked === true, last: lastOf(f.last), unread: Number.isInteger(f.unread) ? f.unread : f.unread ? 1 : 0 })),
    pending: (Array.isArray(m.pending) ? m.pending : []).filter((p) => p && typeof p.id === 'string').slice(0, 100).map((p) => ({
      id: p.id.slice(0, 64), state: str(p.state, 32), ts: Number(p.ts) || 0, dir: p.dir === 'in' ? 'in' : 'out' })),
    groups: (Array.isArray(m.groups) ? m.groups : []).map(normGroup).filter(Boolean).slice(0, 64),
    global: m.global && typeof m.global === 'object' ? { used: int(m.global.used), limit: int(m.global.limit) } : null,
    devices: m.devices && typeof m.devices === 'object' ? { n: int(m.devices.n) ?? 0, unread: int(m.devices.unread) ?? 0,
      last: m.devices.last && typeof m.devices.last === 'object' ? { ts: Number(m.devices.last.ts) || 0, text: str(m.devices.last.text, 120) } : null } : null,
  };
}
const friendOf = (id) => (data ? data.friends.find((f) => f.id === id) : null);

// ---------------------------------------------------------------- navigation
/** Open the page at a view (list | chat | detail | card | add | groups | group), then the panel shows it and loads. */
export function open(view = 'list', arg = null) {
  V.view = view;
  if (view === 'chat' || view === 'detail') V.friend = arg;
  if (view === 'group') V.group = arg;
  if (view === 'add') { V.addId = typeof arg === 'string' ? arg : ''; V.addNote = ''; V.sent = false; }
  delete el('fr-main').dataset.key;                   // an explicit open always redraws (a new #add= prefill included)
  H.openPanel('friends');
}
function go(view, arg) {
  if (view === 'chat' && arg !== V.friend) { hist = { friend: arg, items: [], more: false, loading: false }; usage = null; }
  if (view === 'detail' && arg !== V.friend) usage = null;
  V.view = view;
  if (view === 'chat' || view === 'detail') V.friend = arg;
  if (view === 'group') V.group = arg;
  if (view === 'add') V.sent = false;
  render();
  if (view === 'chat') loadHist(true);
  if (view === 'chat' || view === 'detail') loadUsage();
  if (view === 'detail') loadCtx();
  if (view === 'devices') loadGlog();
  el('pages').scrollTop = 0;
}
export function back() {
  if (V.view === 'list') { if (H.leave) H.leave(); else H.openPanel('chat'); return; }   // P187: up one level (Settings when opened there)
  if (V.view === 'detail') go('chat', V.friend);
  else if (V.view === 'group') go('groups');
  else go('list');
  // The inner page is rebuilt; return focus to its stable, visible back control.
  el('fr-back').focus({preventScroll:true});
}
export function wire() {
  el('fr-back').addEventListener('click', back);
}

// ---------------------------------------------------------------- loading
/** Called whenever the panel opens (menu, reconnect, /friends): re-read the list and the current view's data. */
export function refresh() {
  render(false);
  if (!isReady()) return;
  const seq = ++loadSeq;
  ask1({ t: 'fr_list' }, 'fr_list_res').then((m) => {
    if (seq !== loadSeq) return;
    if (m.t !== 'fr_list_res') { status(m.t === 'timeout' ? t('fr.err.timeout') : t('fr.err.offline')); return; }
    data = normList(m);
    render(false);                                    // a form being filled in (add / card / group) keeps what was typed
    if (V.view === 'chat') loadHist(true);
    if (V.view === 'chat' || V.view === 'detail') loadUsage();
    if (V.view === 'detail' && ctxText.friend !== V.friend) loadCtx();
    if (V.view === 'devices') loadGlog();
  });
}
let changedTimer = 0;
/** host → device fr_changed: re-read within the same second (spec: the page refreshes ≤ 2 s after a change). */
export function changed() {
  if (document.body.dataset.view !== 'friends') return;
  clearTimeout(changedTimer);
  changedTimer = setTimeout(refresh, 250);
}
function loadHist(fresh) {
  const friend = V.friend;
  if (!friend || !isReady() || hist.loading) return;
  if (fresh) hist = { friend, items: [], more: false, loading: false };
  hist.loading = true;
  const before = fresh || !hist.items.length ? null : hist.items[0].ts;
  ask1({ t: 'fr_hist', friend, before }, 'fr_hist_res').then((m) => {
    hist.loading = false;
    if (hist.friend !== friend || m.t !== 'fr_hist_res') { if (V.view === 'chat') renderMain(); return; }
    const items = (Array.isArray(m.items) ? m.items : []).filter((x) => x && typeof x.text === 'string').slice(0, 50).map((x) => ({
      mid: str(x.mid, 32), dir: x.dir === 'out' ? 'out' : 'in', text: x.text.slice(0, 20000), ts: Number(x.ts) || 0, s: str(x.s, 32), auto: x.auto === true }));
    const known = new Set(hist.items.map((x) => x.mid));
    const older = items.filter((x) => !x.mid || !known.has(x.mid)).reverse();    // newest first on the wire → oldest first on screen
    hist.items = fresh ? older : older.concat(hist.items);
    hist.more = m.more === true;
    if (V.view === 'chat') renderMain();
  });
}
function loadUsage() {
  const friend = V.friend;
  if (!friend || !isReady()) return;
  ask1({ t: 'fr_usage', friend }, 'fr_usage_res').then((m) => {
    if (V.friend !== friend || m.t !== 'fr_usage_res') return;
    const u = m.used && typeof m.used === 'object' ? m.used : {};
    const lim = m.limits && typeof m.limits === 'object' ? m.limits : {};
    const win = (o, nullOk) => Object.fromEntries(WIN.map((w) => [w, o && Number.isInteger(o[w]) ? o[w] : nullOk ? null : 0]));
    usage = { group: str(m.group, 32), used: { msg: win(u.msg), tok: win(u.tok, true) }, limits: { msg: win(lim.msg, true), tok: win(lim.tok, true) },
      tokSource: m.tok_source === 'harness' ? 'harness' : null, blocked: int(m.blocked) ?? 0 };
    if (V.view === 'chat' || V.view === 'detail') renderMain();
  });
}

/** P73: this friend's 「补充设定」 (fr_ctx_get → fr_ctx_res). Only the owner's own text; read when the details open. */
function loadCtx() {
  const friend = V.friend;
  if (!friend || !isReady()) return;
  ask1({ t: 'fr_ctx_get', friend }, 'fr_ctx_res').then((m) => {
    if (V.friend !== friend || m.t !== 'fr_ctx_res') return;
    ctxText = { friend, text: typeof m.text === 'string' ? m.text.slice(0, FRIEND_CTX_MAX * 2) : '' };
    if (V.view === 'detail') renderMain();
  });
}
const cps = (s) => [...s].length;                 // characters as the host counts them (code points)
/** P426 #170: 「我的设备」 members and the newest messages. Host text is untrusted display text (textContent only). */
function loadGlog() {
  if (!isReady() || glog.loading) return;
  glog.loading = true;
  ask1({ t: 'fr_glog' }, 'fr_glog_res').then((m) => {
    glog.loading = false;
    if (m.t !== 'fr_glog_res') { if (V.view === 'devices') renderMain(); return; }
    const who = (x) => (x && typeof x.id === 'string' ? { id: x.id.slice(0, 64), name: str(x.name, 64) || shortId(x.id) } : null);
    glog = { loading: false, more: m.more === true, me: who(m.me),
      members: (Array.isArray(m.members) ? m.members : []).map(who).filter(Boolean).slice(0, 32),
      items: (Array.isArray(m.items) ? m.items : []).filter((x) => x && typeof x.text === 'string').slice(-50).map((x) => ({
        gid: str(x.gid, 16), self: x.self === true, name: str(x.name, 64) || shortId(x.from), by: x.by === 'phone' ? 'phone' : 'agent',
        text: x.text.slice(0, 20000), to: (Array.isArray(x.to) ? x.to : []).map(who).filter(Boolean).slice(0, 32),
        kind: x.kind === 'reply' ? 'reply' : 'msg', ts: Number(x.ts) || 0 })) };
    if (data && data.devices) data.devices.unread = 0;
    if (V.view === 'devices') renderMain();
    renderSide();
  });
}

// ---------------------------------------------------------------- rendering
function status(text) { const s = el('fr-status'); s.textContent = text; s.hidden = !text; }
export function relang() { if (document.body.dataset.view === 'friends') render(); }
function render(force = true) {
  const root = el('friends-view');
  root.dataset.fv = V.view;
  el('fr-title').textContent = title();
  status(!isReady() ? t('fr.connecting') : !data ? t('fr.loading') : '');
  renderSide();
  renderMain(force);
}
function title() {
  const f = friendOf(V.friend);
  switch (V.view) {
    case 'chat': return f ? f.name : shortId(V.friend);
    case 'detail': return t('fr.detail.title', { name: f ? f.name : shortId(V.friend) });
    case 'card': return t('fr.card.title');
    case 'add': return t('fr.add.title');
    case 'groups': return t('fr.groups.title');
    case 'group': return V.group ? t('fr.group.title', { name: groupName(groupById(V.group)) }) : t('fr.group.newTitle');
    case 'devices': return t('fr.dev.title');
    default: return t('fr.title');
  }
}

/** P426 #170: the 「我的设备」 group's own row at the top of 「我的设备」. */
function devicesItem() {
  const li = mk('li');
  const b = mk('button', 'fr-item fr-item--group', undefined, 'aj-friends'); b.type = 'button'; b.id = 'fr-open-devices';
  if (V.view === 'devices') b.setAttribute('aria-current', 'true');
  const d = data.devices || { n: 0, unread: 0, last: null };
  const top = mk('span', 'fr-item__top');
  top.append(mk('b', 'fr-item__name', t('fr.dev.title')), mk('span', 'tag', t('fr.dev.count', { n: d.n + 1 })));
  if (d.last) top.append(mk('span', 'fr-item__time', when(d.last.ts)));
  if (d.unread) { const dot = mk('span', 'fr-dot'); dot.setAttribute('aria-label', t('fr.unread', { n: d.unread })); top.append(dot); }
  b.append(top, mk('span', 'fr-item__sub small', (d.last && d.last.text) || t('fr.dev.sub')));
  b.addEventListener('click', () => go('devices'));
  li.append(b);
  return li;
}

// the list (left column on a wide screen; the whole page on a phone when view = list)
function renderSide() {
  const box = el('fr-side'); box.replaceChildren();
  const acts = mk('div', 'fr-acts');
  acts.append(btn('aj-action--sm', t('fr.card.btn'), () => go('card'), 'fr-open-card'),
    btn('aj-action--primary aj-action--sm', t('fr.add.btn'), () => go('add'), 'fr-open-add'),
    btn('aj-action--sm', t('fr.groups.btn'), () => go('groups'), 'fr-open-groups'));
  box.append(acts);
  if (!data) return;
  if (!data.me.on) box.append(cmdNote('note fr-off', 'fr.off'));
  const ul = mk('ul', 'fr-list'); ul.id = 'fr-list';
  let deviceHeading = false, friendHeading = false;
  for (const f of [...data.friends].sort((a,b) => Number(b.sameOwner === 'active') - Number(a.sameOwner === 'active'))) {
    if (f.sameOwner === 'active' && !deviceHeading) { ul.append(mk('li', 'small', t('p0284.so.devicesHeading'))); deviceHeading = true; ul.append(devicesItem()); }
    if (f.sameOwner !== 'active' && deviceHeading && !friendHeading) { ul.append(mk('li', 'small', t('p0284.so.friendsHeading'))); friendHeading = true; }
    const li = mk('li');
    const b = mk('button', 'fr-item', undefined, 'aj-friends'); b.type = 'button'; b.dataset.id = f.id;
    if (V.friend === f.id && (V.view === 'chat' || V.view === 'detail')) b.setAttribute('aria-current', 'true');
    const top = mk('span', 'fr-item__top');
    top.append(mk('b', 'fr-item__name', f.name));
    top.append(mk('span', 'tag', t(f.sameOwner === 'active' ? 'p0284.so.ownerLabel' : f.sameOwner === 'pending' ? 'p0284.so.pendingLabel' : 'fr.g.friend')));
    if (f.blocked) top.append(mk('span', 'tag tag-off', t('fr.blocked')));
    top.append(mk('span', 'fr-item__time', when(f.last.ts)));
    if (f.unread) { const d = mk('span', 'fr-dot'); d.setAttribute('aria-label', t('fr.unread', { n: f.unread })); top.append(d); }
    const sub = [f.owner, f.last.text || f.intro].filter(Boolean).join(' · ');
    b.append(top, mk('span', 'fr-item__sub small', sub || shortId(f.id)));
    b.addEventListener('click', () => go('chat', f.id));
    li.append(b); ul.append(li);
  }
  box.append(ul);
  if (!data.friends.length) box.append(pageCopy(mk('p', 'small fr-empty', t('fr.empty'), 'aj-friends')));
  if (data.pending.length) {
    box.append(mk('h2', 'fr-h', t('fr.pending', { n: data.pending.length }), 'aj-friends'));
    const pl = mk('ul', 'fr-pending'); pl.id = 'fr-pending';
    for (const p of data.pending) {
      const li = mk('li', 'fr-pend');
      li.dataset.state = p.state;
      li.append(mk('span', '', p.dir === 'in' ? t('fr.pend.in', { id: shortId(p.id) }) : t('fr.pend.out', { id: shortId(p.id) })),
        mk('span', 'small', p.dir === 'in' ? t('fr.pend.inHint') : p.state === 'expired' ? t('fr.pend.expired') : t('fr.pend.waiting')));
      pl.append(li);
    }
    box.append(pl);
  }
  if (data.global && data.global.limit != null) box.append(pageCopy(mk('p', 'small fr-global', t('fr.global', { used: num(data.global.used), limit: num(data.global.limit) }), 'aj-friends')));
}

const FORM_VIEWS = ['add', 'card', 'group'];
function renderMain(force = true) {
  const box = el('fr-main');
  const key = [V.view, V.friend, V.group, V.sent].join('|');
  if (!force && FORM_VIEWS.includes(V.view) && box.dataset.key === key && box.childElementCount) return;
  if (V.view === 'devices' && box.dataset.key === key && document.activeElement && document.activeElement.id === 'fr-gsay') {
    const list = el('fr-gmsgs'); if (list) { list.replaceWith(gMessages()); return; }   // keep the owner's typing and caret
  }
  // P73: never redraw the details under the owner's fingers while they type the 「补充设定」 (the draft is kept anyway)
  if (V.view === 'detail' && box.dataset.key === key && document.activeElement && document.activeElement.id === 'fr-ctx') return;
  box.replaceChildren();
  box.dataset.key = data ? key : '';
  if (!data) return;
  switch (V.view) {
    case 'chat': return viewChat(box);
    case 'detail': return viewDetail(box);
    case 'card': return viewCard(box);
    case 'add': return viewAdd(box);
    case 'groups': return viewGroups(box);
    case 'group': return viewGroup(box);
    case 'devices': return viewDevices(box);
    default: box.append(pageCopy(mk('p', 'small fr-pick', data.friends.length ? t('fr.pick') : t('fr.empty'), 'aj-friends')));
  }
}

// ---- a conversation (read only)
const S_KNOWN = ['pending', 'sent', 'got', 'replied', 'undelivered', 'queued_for_owner', 'limited', 'withheld', 'silent', 'blocked', 'report_pending'];
function viewChat(box) {
  const f = friendOf(V.friend);
  if (!f) { box.append(pageCopy(mk('p', 'small', t('fr.gone'), 'aj-friends'))); return; }
  const head = mk('div', 'fr-chathead');
  head.append(pageCopy(mk('p', 'fr-pair', t('fr.chat.pair', { me: H.agentName(), name: f.name }), 'aj-friends')));
  if (usage) head.append(pageCopy(mk('p', 'small fr-today', t('fr.chat.today', { n: usage.used.msg.day, nmax: usage.limits.msg.day == null ? t('fr.u.nolimit') : usage.limits.msg.day,
    tok: num(usage.used.tok.day), tmax: usage.limits.tok.day == null ? t('fr.u.nolimit') : num(usage.limits.tok.day) }), 'aj-friends')));
  head.append(btn('aj-action--sm', t('fr.chat.detail'), () => go('detail', f.id), 'fr-open-detail'));
  box.append(head);
  if (hist.more) box.append(btn('aj-action--sm fr-older', t('fr.chat.older'), () => loadHist(false), 'fr-older'));
  const ul = mk('ul', 'fr-msgs'); ul.id = 'fr-msgs';
  for (const x of hist.items) {
    const li = mk('li', 'fr-msg fr-msg--' + x.dir);
    li.dataset.mid = x.mid;
    const meta = [x.dir === 'in' ? f.name : H.agentName(), when(x.ts)];
    if (x.dir === 'out') meta.push(x.auto ? t('fr.s.auto') : t('fr.s.owner'));
    if (S_KNOWN.includes(x.s)) meta.push(t('fr.s.' + x.s));
    li.append(pageCopy(mk('p', 'fr-msg__meta small', meta.filter(Boolean).join(' · '), 'aj-friends')), pageCopy(mk('p', 'fr-msg__text', x.text, 'aj-friends')));
    if (x.s === 'blocked') li.append(pageCopy(mk('p', 'small fr-blocked-reason', t('p392.friendBlocked'), 'aj-friends')));
    if (x.s === 'blocked' || x.s === 'undelivered' || x.s === 'withheld') li.classList.add('fr-msg--bad');
    ul.append(li);
  }
  box.append(ul);
  if (!hist.items.length) box.append(pageCopy(mk('p', 'small fr-empty', hist.loading ? t('fr.loading') : t('fr.chat.none'), 'aj-friends')));
  const lock = mk('div', 'fr-lock');
  lock.append(pageCopy(mk('p', 'small', t('fr.chat.lock', { me: H.agentName() }), 'aj-friends')),
    btn('aj-action--sm', t('fr.chat.tell', { me: H.agentName() }), () => tellAgent(f.name), 'fr-tell'));
  box.append(lock);
}
// ---- 「我的设备」: the owner's own devices as one group chat (P426 #170)
const listSep = () => (String(locale()).startsWith('zh') ? '、' : ', ');
function gMessages() {
  const ul = mk('ul', 'fr-msgs fr-gmsgs'); ul.id = 'fr-gmsgs';
  for (const x of glog.items) {
    const li = mk('li', 'fr-msg fr-msg--' + (x.self ? 'out' : 'in'));
    li.dataset.gid = x.gid;
    const from = x.self ? t('fr.dev.thisOne', { name: x.name }) : x.name;
    const meta = [from, x.by === 'phone' ? t('fr.dev.byPhone') : t('fr.dev.byAgent'), when(x.ts)];
    if (x.kind === 'reply') meta.push(t('fr.dev.reply'));
    li.append(pageCopy(mk('p', 'fr-msg__meta small fr-gfrom', meta.filter(Boolean).join(' · '), 'aj-friends')), pageCopy(mk('p', 'fr-msg__text', x.text, 'aj-friends')));
    if (x.to.length && x.kind !== 'reply') li.append(pageCopy(mk('p', 'small fr-gto', t('fr.dev.to', { names: x.to.map((m) => m.name).join(listSep()) }), 'aj-friends')));
    ul.append(li);
  }
  return ul;
}
function viewDevices(box) {
  const head = mk('div', 'fr-chathead');
  const names = [glog.me ? t('fr.dev.thisOne', { name: glog.me.name }) : null, ...glog.members.map((m) => m.name)].filter(Boolean);
  head.append(pageCopy(mk('p', 'fr-pair', t('fr.dev.members', { names: names.join(listSep()) || '—' }), 'aj-friends')), pageCopy(mk('p', 'small', t('fr.dev.hint'), 'aj-friends')));
  box.append(head);
  box.append(gMessages());
  if (!glog.items.length) box.append(pageCopy(mk('p', 'small fr-empty', glog.loading ? t('fr.loading') : t('fr.dev.none'), 'aj-friends')));
  if (!(data.devices && data.devices.n) && !glog.members.length) { box.append(pageCopy(mk('p', 'small fr-empty', t('fr.dev.empty'), 'aj-friends'))); return; }
  const form = mk('div', 'fr-gcompose');
  const ta = mk('textarea', 'aj-textarea fr-gsay', undefined, 'aj-friends'); ta.id = 'fr-gsay'; ta.rows = 2; ta.placeholder = t('fr.dev.ph');
  ta.setAttribute('aria-autocomplete', 'list'); ta.setAttribute('aria-controls', 'fr-gmentions');
  ta.value = gDraft;
  const pop = mk('div', 'fr-gmentions'); pop.id = 'fr-gmentions'; pop.hidden = true; pop.setAttribute('role', 'listbox');
  pop.addEventListener('mousedown', (e) => e.preventDefault());
  const send = btn('aj-action--primary', t('fr.dev.send'), null, 'fr-gsay-send');
  let options = [], at = null, index = 0;
  const all = () => [...glog.members.map((m) => ({ text: '@' + m.name, label: m.name })), { text: '@' + t('fr.dev.allWord'), label: t('fr.dev.all') }];
  const paint = () => {
    pop.replaceChildren();
    options.forEach((o, i) => {
      const b = mk('button', 'fp-mention fr-gmention', o.label, 'aj-friends'); b.type = 'button'; b.addEventListener('click', () => choose(i));
      b.setAttribute('role', 'option'); b.setAttribute('aria-selected', String(i === index));
      pop.append(b);
    });
    pop.hidden = !options.length;
  };
  const suggest = () => {
    at = mentionAt(ta.value, ta.selectionStart ?? ta.value.length);
    const q0 = at ? at.query.toLowerCase() : null;
    options = q0 === null ? [] : all().filter((o) => o.text.slice(1).toLowerCase().includes(q0) || o.label.toLowerCase().includes(q0)).slice(0, 12);
    index = 0; paint();
  };
  const choose = (i) => {
    const o = options[i]; if (!o || !at) return;
    const caret = ta.selectionStart ?? ta.value.length;
    ta.value = ta.value.slice(0, at.start) + o.text + ' ' + ta.value.slice(caret);
    const pos = at.start + o.text.length + 1;
    try { ta.setSelectionRange(pos, pos); } catch { /* not focused */ }
    gDraft = ta.value; options = []; paint(); check(); ta.focus();
  };
  const check = () => { send.disabled = !ta.value.trim() || !isReady() || cps(ta.value) > 20000; };
  ta.addEventListener('input', () => { gDraft = ta.value; check(); suggest(); });
  ta.addEventListener('click', suggest);
  ta.addEventListener('keydown', (e) => {
    if (pop.hidden || !options.length) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); index = (index + (e.key === 'ArrowDown' ? 1 : options.length - 1)) % options.length; paint(); }
    else if (e.key === 'Enter' || e.key === 'Tab') { e.preventDefault(); choose(index); }
    else if (e.key === 'Escape') { e.preventDefault(); options = []; paint(); }
  });
  send.addEventListener('click', async () => {
    const text = ta.value.replace(/\r\n?/g, '\n');
    if (!text.trim()) return;
    send.disabled = true;
    const res = await write('fr_gsay', { text });
    if (res.ok) { gDraft = ''; ta.value = ''; toast(t('fr.dev.sent'), 2500, 'success'); loadGlog(); }
    else toast(t('fr.fail', { why: why(res.why) }), 3000);
    check();
  });
  form.append(fieldLabel(t('fr.dev.label'), ta), pop, ta);
  rowIn(form).append(send);
  box.append(form, pageCopy(mk('p', 'small fr-ghint', t('fr.dev.scope'), 'aj-friends')));
  check();
}
/** 「我来说」 / the conversation's button: back to the main chat, the field prefilled 「告诉 <name>：」 (the owner finishes it). */
export function tellAgent(name) {
  H.openPanel('chat');
  const input = el('input');
  const pre = t('fr.tellPrefix', { name });
  input.value = input.value.trim() ? input.value.replace(/\s+$/, '') + '\n' + pre : pre;
  input.dispatchEvent(new Event('input', { bubbles: true }));
  input.focus();
  try { input.setSelectionRange(input.value.length, input.value.length); } catch { /* not focusable yet */ }
}

// ---- details: group, usage, block / delete
/** P417 #186 (Leo 10-21): the Same-owner state in place on the page that started it — the read-only code and
 *  「等待另一台确认」, then 「已是同一个主人」; a declined / expired / ended round says so with the next step. Refreshes on
 *  fr_changed like the rest of the page. */
function sameOwnerState(box, f) {
  const so = mk('section', 'fr-so'); so.id = 'fr-so';
  if (f.sameOwner === 'active') {
    so.append(pageCopy(mk('p', 'fr-so__state', t('p417.so.done'), 'aj-friends')), pageCopy(mk('p', 'small', t('p417.so.undo'), 'aj-friends')));
  } else if (f.sameOwner === 'pending' && f.soCode === null) {
    so.append(pageCopy(mk('p', 'small', t('fr.sameOwner.pending'), 'aj-friends')));              // a host that does not send the code yet
  } else if (f.sameOwner === 'pending') {
    const verified = [...S.asks.values()].find(a => a.pq?.friend === f.id && a.pairing_scope_ok === true);
    const code = verified?.pairing_code || f.soCode;
    if (code) { const c = pageCopy(mk('p', 'fr-owner-code', code, 'aj-friends')); c.id = 'fr-so-code'; c.setAttribute('aria-label', t('p417.so.codeLabel') + ' ' + code.split('').join(' ')); so.append(c);
      if (!verified) so.append(pageCopy(mk('p', 'small', t('p574.referenceCode'), 'aj-friends')));
    }
    if (f.soWhy) so.append(pageCopy(mk('p', 'fr-so__state fr-so__peer', t(SO_PEER_KEY[f.soWhy]), 'aj-friends')));
    else if (f.soWait) so.append(pageCopy(mk('p', 'fr-so__state', t('p417.so.wait'), 'aj-friends')), pageCopy(mk('p', 'small', t(f.soCode ? 'p417.so.waitHint' : 'p417.so.reaching'), 'aj-friends')));
    else so.append(pageCopy(mk('p', 'fr-so__state', t('p417.so.yourTurn'), 'aj-friends')), pageCopy(mk('p', 'small', t('p417.so.onCard'), 'aj-friends')));
  } else if (f.soEnd) {
    so.append(pageCopy(mk('p', 'small', t('p417.so.end.' + f.soEnd), 'aj-friends')));
  } else return;
  so.setAttribute('role', 'status');
  box.append(so);
}
// Reuse the existing same-owner signed control and passkey ceremony. The
// checkbox reflects fr_list only, including after a failed or interrupted UV.
const changingSsh = new Set();
function sshSetting(box, scope) {
  const { friend, local, remote } = scope;
  const row = mk('label', 'fr-row');
  const toggle = mk('input', undefined, undefined, 'aj-friends');
  toggle.id = 'fr-ssh-keys';
  toggle.type = 'checkbox';
  toggle.checked = local;
  toggle.disabled = changingSsh.has(friend) || !isReady();
  const note = pageCopy(mk('p', 'small', t(local ? (remote ? 'fr.ssh.both' : 'fr.ssh.wait')
    : (remote ? 'fr.ssh.peer' : 'fr.ssh.off')), 'aj-friends'));
  note.id = 'fr-ssh-state';
  note.setAttribute('role', 'status');
  toggle.setAttribute('aria-describedby', note.id);
  row.append(mk('span', 'fr-row__label', t('fr.ssh.label')), toggle);
  box.append(row, note);
  toggle.addEventListener('change', async () => {
    toggle.checked = local;
    if (changingSsh.has(friend)) return;
    changingSsh.add(friend);
    toggle.disabled = true;
    const ch = channel();
    const current = () => {
      const live = friendOf(friend)?.ssh;
      return isReady() && channel() === ch && V.view === 'detail' && V.friend === friend
        && live?.relationship === scope.relationship && live.epoch === scope.epoch && live.local === local;
    };
    try {
      if (!ch || !current()) return;
      const entry = await descriptor(ch), dev = await myDeviceId();
      if (!entry || entry.dev !== dev || entry.rp !== location.hostname
          || entry.sign_pub !== b64u((await signKey()).pub) || !await verifyBinding(entry)) {
        toast(t('fr.ssh.failed'), 5000);
        return;
      }
      const target = await sshTarget(scope);
      const obj = await signed('fr_set', target, { t: 'fr_set', ...target });
      const challenge = await ownerConfirmChallenge(target, obj.n, ch, dev);
      if (!current() || !await confirmSheet(t('fr.ssh.label'), t(local ? 'fr.ssh.stop' : 'fr.ssh.risk', { friend }),
          t(local ? 'fr.ssh.disable' : 'fr.ssh.enable'), !local)) return;
      if (!current() || Date.now() - obj.ts > 90000) { toast(t('fr.ssh.failed'), 5000); return; }
      const fa = await passkeyApprove(challenge, entry.id);
      const res = current() && await commandFa({ ...obj, fa }, ch);
      toast(t(res?.ok ? 'fr.saved' : 'fr.ssh.failed'), 5000);
    } catch { toast(t('fr.ssh.failed'), 5000); }
    finally { changingSsh.delete(friend); refresh(); }
  });
}
function viewDetail(box) {
  const f = friendOf(V.friend);
  if (!f) { box.append(pageCopy(mk('p', 'small', t('fr.gone'), 'aj-friends'))); return; }
  const card = mk('section', 'fr-cardbox');
  card.append(pageCopy(mk('p', 'fr-cardbox__name', f.owner ? t('fr.nameOwner', { name: f.name, owner: f.owner }) : f.name, 'aj-friends')),
    pageCopy(mk('p', 'fr-id small', f.id, 'aj-friends')));
  if (f.intro) card.append(pageCopy(mk('p', 'small', f.intro, 'aj-friends')));
  box.append(card);
  if (peer.friendreport1) {
    const row = mk('label', 'fr-row'); row.append(mk('span', 'fr-row__label', t('p498.remark')));
    const input = mk('input', 'aj-input', undefined, 'aj-friends'); input.maxLength = 80; input.value = f.remark;
    input.setAttribute('aria-label', t('p498.remark')); row.append(input);
    const save = btn('aj-action--sm', t('p498.saveRemark'), async () => {
      const target = {friend:f.id, name:input.value};
      const res = await signedWrite('fr_report_remark', target, {t:'fr_report_remark', ...target});
      toast(t(res.ok ? 'p498.remarkSaved' : 'p498.refused'), 3200);
    });
    row.append(save); box.append(row);
  }
  // group
  const row = mk('label', 'fr-row');
  row.append(mk('span', 'fr-row__label', t('fr.detail.group')));
  const sel = groupSelect(f.group, 'fr-group');
  const ownerOption = mk('option', '', t('fr.sameOwner')); ownerOption.value = 'same-owner'; sel.insertBefore(ownerOption, sel.options[3] || null);
  if (f.sameOwner !== 'none') sel.value = 'same-owner';
  sel.addEventListener('change', async () => {
    if (sel.value === 'same-owner' && !await confirmSheet(t('fr.sameOwner'), t('fr.sameOwner.confirm'), t('fr.sameOwner.start'))) { refresh(); return; }
    if (f.sameOwner === 'active' && sel.value !== 'same-owner' && !await confirmSheet(t('fr.sameOwner'), t('p0284.so.endConfirm'), t('p0284.so.end'))) { refresh(); return; }
    sel.disabled = true;
    // #0306 A5: 「同一个主人」 goes through the start flow — a first-time remote binds once (one UV) and continues by itself
    const res = sel.value === 'same-owner' ? await sameOwnerStart.begin(f.id) : await write('fr_set', { friend: f.id, op: 'group', value: sel.value });
    sel.disabled = false;
    if (!res.quiet) toast(res.ok ? (sel.value === 'same-owner' ? t('p417.so.started') : t('fr.detail.groupDone', { group: groupName(groupById(sel.value)) })) : t('fr.fail', { why: why(res.why) }), 3000);
    refresh();
  });
  row.append(sel);
  box.append(row);
  sameOwnerState(box, f);
  if (f.ssh) sshSetting(box, f.ssh);
  const hold = mk('label', 'fr-row');
  const toggle = mk('input', undefined, undefined, 'aj-friends'); toggle.type = 'checkbox'; toggle.id = 'fr-hold-for-owner'; toggle.checked = f.holdForOwner;
  toggle.addEventListener('change', async () => {
    toggle.disabled = true;
    const res = await write('fr_set', { friend: f.id, op: 'hold-for-owner', value: toggle.checked ? 'on' : 'off' });
    if (!res.ok) toggle.checked = !toggle.checked;
    toggle.disabled = false;
    toast(res.ok ? t('fr.saved') : t('fr.fail', { why: why(res.why) }));
    refresh();
  });
  hold.append(mk('span', 'fr-row__label', t('fr.hold.label')), toggle);
  box.append(hold, pageCopy(mk('p', 'small', t('fr.hold.hint'), 'aj-friends')));
  // usage
  box.append(mk('h2', 'fr-h', t('fr.u.title'), 'aj-friends'));
  if (!usage) box.append(pageCopy(mk('p', 'small', t('fr.loading'), 'aj-friends')));
  else {
    // one row per window (每分钟 / 每小时 / 今天 / 本月), columns 条数 · tokens: fits a 360 px phone
    const tb = mk('table', 'fr-usage'); tb.id = 'fr-usage';
    const hr = mk('tr'); hr.append(mk('th', '', ''), mk('th', '', t('fr.u.msg')), mk('th', '', t('fr.u.tok')));
    const thead = mk('thead'); thead.append(hr); tb.append(thead);
    const body = mk('tbody');
    for (const w of WIN) {
      const tr = mk('tr'); tr.dataset.w = w;
      tr.append(mk('th', '', t('fr.u.w.' + w)));
      for (const k of ['msg', 'tok']) {
        const used = usage.used[k][w], lim = usage.limits[k][w];
        const u = k === 'tok' ? num(used) : String(used ?? '—');
        const td = mk('td', '', t('fr.u.of', { used: u, limit: lim == null ? t('fr.u.nolimit') : k === 'tok' ? num(lim) : lim }));
        td.dataset.k = k;
        tr.append(td);
      }
      body.append(tr);
    }
    tb.append(body);
    const wrap = mk('div', 'fr-usage-wrap'); wrap.append(tb); box.append(wrap);
    box.append(pageCopy(mk('p', 'small', t('fr.u.blocked', { n: usage.blocked }), 'aj-friends')));
    if (!usage.tokSource) box.append(pageCopy(mk('p', 'small fr-tok-none', t('fr.u.noTok'), 'aj-friends')));
  }
  ctxSection(box, f);
  const acts = mk('div', 'ajrow');
  acts.append(btn('', f.blocked ? t('fr.detail.unblock') : t('fr.detail.block'), () => blockFriend(f), 'fr-block'),
    btn('fr-danger', t('fr.detail.delete'), () => deleteFriend(f), 'fr-delete'));
  box.append(acts);
}
// P73 (ADR-A176): 「补充设定」 — the owner's own notes for this friend's peer session (signed fr_ctx, ≤ 4000 characters). Not a
// message: nothing here reaches the friend; it is the last layer of the peer session's prompt from the next message on.
function ctxSection(box, f) {
  box.append(mk('h2', 'fr-h', t('fr.ctx.title'), 'aj-friends'));
  box.append(pageCopy(mk('p', 'small fr-ctx-hint', t('fr.ctx.hint'), 'aj-friends')));
  const ta = mk('textarea', 'aj-textarea fr-ctx', undefined, 'aj-friends'); ta.id = 'fr-ctx'; ta.rows = 5; ta.placeholder = t('fr.ctx.ph');
  const loaded = ctxText.friend === f.id && ctxText.text !== null;
  ta.value = ctxDraft.friend === f.id && ctxDraft.text !== null ? ctxDraft.text : loaded ? ctxText.text : '';
  ta.disabled = !loaded;
  const count = pageCopy(mk('p', 'small fr-count', undefined, 'aj-friends')); count.id = 'fr-ctx-count';
  const save = btn('aj-action--primary', t('fr.ctx.save'), null, 'fr-ctx-save');
  const check = () => {
    const n = cps(ta.value);
    count.textContent = t('fr.ctx.count', { n, max: FRIEND_CTX_MAX });
    count.dataset.over = n > FRIEND_CTX_MAX ? '1' : '';
    save.disabled = !loaded || n > FRIEND_CTX_MAX || !isReady() || ta.value === (ctxText.text ?? '');
  };
  ta.addEventListener('input', () => { ctxDraft = { friend: f.id, text: ta.value }; check(); });
  save.addEventListener('click', async () => {
    const text = ta.value.replace(/\r\n?/g, '\n');
    if (cps(text) > FRIEND_CTX_MAX) { toast(t('fr.ctx.tooLong', { max: FRIEND_CTX_MAX }), 3000); return; }
    save.disabled = true;
    const res = await write('fr_ctx', { friend: f.id, text: text.trim() ? text : '' });
    if (res.ok) { ctxText = { friend: f.id, text: text.trim() ? text : '' }; ctxDraft = { friend: null, text: null }; toast(t('fr.ctx.saved'), 3000, 'success'); }
    else toast(t('fr.fail', { why: why(res.why) }), 3000);
    check();
  });
  box.append(fieldLabel(t('fr.ctx.label'), ta), ta, count);
  rowIn(box).append(save);
  check();
}
function groupSelect(value, id) {
  const sel = mk('select', 'aj-select', undefined, 'aj-friends'); if (id) sel.id = id;
  const gs = data ? data.groups : [];
  for (const g of gs) { const o = mk('option', '', groupName(g)); o.value = g.id; sel.append(o); }
  if (!gs.some((g) => g.id === value) && value) { const o = mk('option', '', value); o.value = value; sel.append(o); }
  sel.value = value || 'default';
  return sel;
}
async function blockFriend(f) {
  const on = !f.blocked;
  if (!await confirmSheet(t(on ? 'fr.block.title' : 'fr.unblock.title', { name: f.name }), t(on ? 'fr.block.text' : 'fr.unblock.text'), t(on ? 'fr.detail.block' : 'fr.detail.unblock'))) return;
  const res = await write('fr_set', { friend: f.id, op: on ? 'block' : 'unblock', value: '' });
  toast(res.ok ? t(on ? 'fr.block.done' : 'fr.unblock.done') : t('fr.fail', { why: why(res.why) }), 3000);
  refresh();
}
async function deleteFriend(f) {
  if (!await confirmSheet(t('fr.delete.title', { name: f.name }), t('fr.delete.text'), t('fr.detail.delete'))) return;
  const res = await write('fr_set', { friend: f.id, op: 'delete', value: '' });
  toast(res.ok ? t('fr.delete.done') : t('fr.fail', { why: why(res.why) }), 3000);
  if (res.ok) go('list');
  refresh();
}

// ---- my card: ID, link, QR, discoverable, owner name / intro
function viewCard(box) {
  const me = data.me;
  if (!me.on) box.append(cmdNote('note fr-off', 'fr.off'));
  const card = mk('section', 'fr-cardbox fr-mycard');
  card.append(pageCopy(mk('p', 'fr-cardbox__name', me.card.name || H.agentName(), 'aj-friends')));
  if (me.card.owner || me.card.intro) card.append(pageCopy(mk('p', 'small', [me.card.owner && t('fr.ownerIs', { owner: me.card.owner }), me.card.intro].filter(Boolean).join(' · '), 'aj-friends')));
  const idp = pageCopy(mk('p', 'fr-bigid', me.id || '—', 'aj-friends')); idp.id = 'fr-my-id';
  card.append(idp);
  const link = parseAgentId(me.id) ? friendLink(me.id) : '';
  const acts = mk('div', 'ajrow');
  acts.append(btn('aj-action--sm', t('fr.card.copy'), e => copy(me.id, e.currentTarget), 'fr-copy-id'),
    btn('aj-action--sm', t('fr.card.share'), () => share(link), 'fr-share'));
  card.append(acts);
  const svg = link ? qrSvg(link, t('fr.card.qrAria')) : null;
  if (svg) { const qr = mk('div', 'fr-qr'); qr.id = 'fr-qr'; qr.append(svg); card.append(qr, pageCopy(mk('p', 'small', t('fr.card.qrHint'), 'aj-friends'))); }
  box.append(card);
  // allow others to add me
  const sw = mk('div', 'fr-row');
  const lab = mk('span', 'fr-row__label', t('fr.card.discoverable'));
  const tg = mk('button', 'tgl', undefined, 'aj-friends'); tg.type = 'button'; tg.id = 'fr-discoverable'; tg.setAttribute('role', 'switch');
  tg.setAttribute('aria-checked', String(me.discoverable)); tg.setAttribute('aria-label', t('fr.card.discoverable')); tg.append(mk('i'));
  tg.addEventListener('click', async () => {
    const on = tg.getAttribute('aria-checked') !== 'true';
    tg.disabled = true;
    const res = await write('fr_discoverable', { on });
    tg.disabled = false;
    if (res.ok) { tg.setAttribute('aria-checked', String(on)); data.me.discoverable = on; }
    toast(res.ok ? t(on ? 'fr.card.discOn' : 'fr.card.discOff') : t('fr.fail', { why: why(res.why) }), 3000);
  });
  sw.append(lab, tg);
  box.append(sw, pageCopy(mk('p', 'small', t('fr.card.discHint'), 'aj-friends')));
  // owner display name + intro (shown to a friend only after both owners agreed)
  box.append(mk('h2', 'fr-h', t('fr.card.edit'), 'aj-friends'));
  const owner = mk('input', 'aj-input', undefined, 'aj-friends'); owner.id = 'fr-owner'; owner.maxLength = 32; owner.value = me.card.owner; owner.autocomplete = 'off';
  const intro = mk('textarea', 'aj-textarea fr-intro', undefined, 'aj-friends'); intro.id = 'fr-intro'; intro.maxLength = 140; intro.value = me.card.intro; intro.rows = 2;
  box.append(fieldLabel(t('fr.card.owner'), owner), owner, pageCopy(mk('p', 'small', t('fr.card.ownerHint'), 'aj-friends')), fieldLabel(t('fr.card.intro'), intro), intro);
  rowIn(box).append(btn('aj-action--primary', t('fr.save'), async (e) => {
    const b = e.currentTarget; b.disabled = true;
    const o = { owner: owner.value.trim().slice(0, 32), intro: intro.value.replace(/\s+/g, ' ').trim().slice(0, 140) };
    const res = await write('fr_card', o);
    toast(res.ok ? t('fr.saved') : t('fr.fail', { why: why(res.why) }), 3000, res.ok ? 'success' : 'error');
    if (res.ok && data) { Object.assign(data.me.card, o); renderMain(); }
    else b.disabled = false;
    refresh();
  }, 'fr-card-save'));
}
function fieldLabel(text, input) { const l = mk('label', 'label', text); l.htmlFor = input.id; return l; }
async function copy(text, button) { return copyButton(text, button); }
async function share(link) {
  if (!link) return;
  if (navigator.share) { try { await navigator.share({ url: link }); return; } catch (e) { if (e && e.name === 'AbortError') return; } }
  copy(link, document.getElementById('fr-share'));
}

// ---- add a friend: ID (format + check character checked here) + a note ≤ 280
function viewAdd(box) {
  if (V.sent) {
    const ok = mk('section', 'fr-sent'); ok.id = 'fr-sent';
    ok.append(pageCopy(mk('p', 'fr-sent__title', t('fr.add.sent'), 'aj-friends')), pageCopy(mk('p', 'small', t('fr.add.sentText'), 'aj-friends')));
    box.append(ok);
    rowIn(box).append(btn('', t('fr.add.backList'), () => go('list'), 'fr-sent-back'));
    return;
  }
  if (!data.me.on) box.append(cmdNote('note fr-off', 'fr.off'));
  const id = mk('input', 'aj-input fr-idin', undefined, 'aj-friends'); id.id = 'fr-add-id'; id.autocomplete = 'off'; id.spellcheck = false;
  id.setAttribute('autocapitalize', 'characters'); id.placeholder = 'AJ-XXXX-XXXX-XXXX-XXXX'; id.maxLength = 40; id.value = V.addId;
  const hint = pageCopy(mk('p', 'small fr-idhint', undefined, 'aj-friends')); hint.id = 'fr-add-hint'; hint.setAttribute('aria-live', 'polite');
  const note = mk('textarea', 'aj-textarea fr-note', undefined, 'aj-friends'); note.id = 'fr-add-note'; note.maxLength = 280; note.rows = 3; note.value = V.addNote || '';
  note.placeholder = t('fr.add.notePh');
  const count = pageCopy(mk('p', 'small fr-count', undefined, 'aj-friends'));
  const go1 = btn('aj-action--primary', t('fr.add.send'), null, 'fr-add-go');
  const check = () => {
    const p = parseAgentId(id.value);
    const typed = id.value.replace(/[\s-]/g, '').length;
    hint.textContent = p ? t('fr.add.ok', { id: p }) : typed >= 16 ? t('fr.add.bad') : t('fr.add.hint');
    hint.dataset.ok = p ? '1' : typed >= 16 ? '0' : '';
    id.setAttribute('aria-invalid', String(!p && typed >= 16));
    count.textContent = t('fr.add.count', { n: note.value.length });
    go1.disabled = !p || !isReady();
  };
  id.addEventListener('input', () => { V.addId = id.value; check(); });
  note.addEventListener('input', check);
  go1.addEventListener('click', async () => {
    const p = parseAgentId(id.value);
    if (!p) return;
    go1.disabled = true;
    if (!await sendAdd(p, note.value)) check();
  });
  box.append(fieldLabel(t('fr.add.id'), id), id, hint, fieldLabel(t('fr.add.note'), note), note, count);
  rowIn(box).append(go1);
  box.append(pageCopy(mk('p', 'small', t('fr.add.explain'), 'aj-friends')));
  check();
}

/** The one way a friend request leaves this phone (the page's button and `/add-friend`): the signed fr_add. → true = shown
 *  as sent. Q5: whatever happens on the other side looks the same; only a failure HERE (or a fact about this computer:
 *  my own ID, already a friend, friends off) is told. */
async function sendAdd(id, noteText) {
  const res = await write('fr_add', { id, note: String(noteText || '').replace(/\r\n?/g, '\n').trim().slice(0, 280) });
  if (!res.ok && ['offline', 'timeout', 'no_key', 'bad_signature', 'stale', 'replay', 'self', 'exists', 'off', 'bad_id', 'shape', 'seat'].includes(res.why)) {
    toast(t('fr.fail', { why: why(res.why) }), 4000);
    return false;
  }
  V.sent = true; V.addId = ''; V.addNote = '';
  if (document.body.dataset.view === 'friends' && V.view === 'add') renderMain();
  refresh();
  return true;
}
/** Split `/add-friend` arguments: the ID (also typed with spaces between its groups) and the note. */
export function splitAddArg(arg) {
  const a = String(arg || '').trim();
  if (!a) return { id: '', note: '' };
  const w = a.split(/\s+/);
  for (let n = Math.min(5, w.length); n > 1; n--) {
    let s = w.slice(0, n).join('').replace(/-/g, '').toUpperCase();
    if (s.startsWith('AJ')) s = s.slice(2);
    if (s.length === 16 && /^[0-9A-HJKMNP-TV-Z]+$/.test(s.replace(/[ILO]/g, '0'))) return { id: w.slice(0, n).join(' '), note: w.slice(n).join(' ') };
  }
  return { id: w[0], note: a.slice(w[0].length).trim() };
}
/** "format" | "check" (16 characters of the alphabet but the check character is off — one character copied wrong) | null. */
export function idProblem(text) {
  if (parseAgentId(text)) return null;
  let s = String(text || '').replace(/[\s-]/g, '').toUpperCase();
  if (s.startsWith('AJ')) s = s.slice(2);
  s = s.replace(/[IL]/g, '1').replace(/O/g, '0');
  return s.length === 16 && /^[0-9A-HJKMNP-TV-Z]{16}$/.test(s) ? 'check' : 'format';
}
/** P73 (ADR-A176) `/add-friend AJ-XXXX-XXXX-XXXX-XXXX [note]` typed in the main chat — intercepted here so it is the same
 *  signed fr_add as the page's button (the approval key never leaves this page). → true = handled (clear the field),
 *  false = keep the text (a wrong ID: the owner fixes one character). No ID → 「加好友」 opens. Not connected → the page
 *  opens prefilled and its button waits for the connection. */
export async function addFriendCmd(arg) {
  const { id, note } = splitAddArg(arg);
  if (!id) { open('add'); return true; }
  const why1 = idProblem(id);
  if (why1) { toast(t(why1 === 'check' ? 'fr.add.badCheck' : 'fr.add.badFormat', { id: id.slice(0, 40) }), 5000); return false; }
  const p = parseAgentId(id);
  if (!isReady()) { open('add', p); V.addNote = note.slice(0, 280); renderMain(); return true; }
  open('add', p);
  V.addNote = note.slice(0, 280);
  const ok = await sendAdd(p, note);
  if (!ok) renderMain();                                  // the form stays, prefilled, with the reason in the toast
  return true;
}
/** A friend command's answer (§8 cmd card `open`): "fr_card" → 我的名片, "fr_add" / "fr_add:<ID>" → 加好友 (prefilled). */
export function openFromCmd(o) {
  if (o === 'fr_card') return open('card');
  if (typeof o === 'string' && o.startsWith('fr_add')) {
    const p = parseAgentId(o.slice(7));
    return open('add', p || '');
  }
}

// ---- policy groups
function viewGroups(box) {
  box.append(pageCopy(mk('p', 'small', t('fr.groups.intro'), 'aj-friends')));
  const ul = mk('ul', 'fr-groups'); ul.id = 'fr-groups';
  for (const g of data.groups) {
    const li = mk('li');
    const b = mk('button', 'fr-gitem', undefined, 'aj-friends'); b.type = 'button'; b.dataset.id = g.id;
    const top = mk('span', 'fr-item__top');
    top.append(mk('b', '', groupName(g)));
    if (g.builtin) top.append(mk('span', 'tag', t('fr.g.builtin')));
    const n = data.friends.filter((f) => f.group === g.id).length;
    top.append(mk('span', 'fr-item__time', t('fr.g.count', { n })));
    b.append(top, mk('span', 'small fr-item__sub', t('fr.g.sum', { n: lim(g.limits.msg.day), tok: g.limits.tok.day == null ? t('fr.u.nolimit') : num(g.limits.tok.day), auto: t('fr.g.auto.' + g.auto.mode) })));
    b.addEventListener('click', () => go('group', g.id));
    li.append(b); ul.append(li);
  }
  box.append(ul);
  rowIn(box).append(btn('', t('fr.groups.new'), () => go('group', null), 'fr-group-new'));
}
const lim = (v) => (v == null ? t('fr.u.nolimit') : String(v));
function viewGroup(box) {
  const base = V.group ? groupById(V.group) : null;
  if (V.group && !base) { box.append(pageCopy(mk('p', 'small', t('fr.gone'), 'aj-friends'))); return; }
  const tpl = base || groupById('default') || normGroup({ id: 'default', limits: {}, auto: {} });
  const g = JSON.parse(JSON.stringify(tpl));
  const fields = {};
  const numIn = (key, value, label, extra = '') => {
    const i = mk('input', 'aj-input fr-num', undefined, 'aj-friends'); i.id = 'fr-g-' + key; i.type = 'text'; i.inputMode = 'numeric'; i.autocomplete = 'off';
    i.value = value == null ? '' : String(value); i.placeholder = extra || t('fr.u.nolimit');
    fields[key] = i;
    const row = mk('div', 'fr-numrow'); row.append(fieldLabel(label, i), i);
    return row;
  };
  const name = mk('input', 'aj-input', undefined, 'aj-friends'); name.id = 'fr-g-name'; name.maxLength = 32; name.value = base ? groupName(base) : ''; name.disabled = !!(base && base.builtin);
  box.append(fieldLabel(t('fr.group.name'), name), name);
  const sec = (title) => { box.append(mk('h2', 'fr-h', title, 'aj-friends')); const d = mk('div', 'fr-grid'); box.append(d); return d; };
  const m1 = sec(t('fr.group.msg'));
  m1.append(numIn('msg_min', g.limits.msg.min, t('fr.u.w.min')), numIn('msg_day', g.limits.msg.day, t('fr.u.w.day')), numIn('msg_month', g.limits.msg.month, t('fr.u.w.month')));
  const t1 = sec(t('fr.group.tok'));
  t1.append(numIn('tok_day', g.limits.tok.day, t('fr.u.w.day')), numIn('tok_month', g.limits.tok.month, t('fr.u.w.month')));
  box.append(mk('h2', 'fr-h', t('fr.group.auto'), 'aj-friends'));
  const seg = mk('div', 'seg fr-mode'); seg.id = 'fr-g-mode'; seg.setAttribute('role', 'group');
  let mode = g.auto.mode;
  for (const m of ['off', 'scoped', 'all']) {
    const b = mk('button', '', t('fr.g.auto.' + m), 'aj-friends'); b.type = 'button'; b.dataset.mode = m;
    b.setAttribute('aria-pressed', String(m === mode));
    b.addEventListener('click', () => { mode = m; for (const x of seg.children) x.setAttribute('aria-pressed', String(x.dataset.mode === m)); });
    seg.append(b);
  }
  box.append(seg);
  const topics = (key, list, label, hint) => {
    const ta = mk('textarea', 'aj-textarea fr-topics', undefined, 'aj-friends'); ta.id = 'fr-g-' + key; ta.rows = 3; ta.value = list.join('\n');
    fields[key] = ta;
    box.append(fieldLabel(label, ta), ta, pageCopy(mk('p', 'small', hint, 'aj-friends')));
  };
  topics('allow', g.auto.allow, t('fr.group.allow'), t('fr.group.allowHint'));
  topics('ask', g.auto.ask, t('fr.group.ask'), t('fr.group.askHint'));
  const more = mk('details', 'fr-more'); more.id = 'fr-g-more';
  more.append(mk('summary', '', t('fr.group.more'), 'aj-friends'));
  const m2 = mk('div', 'fr-grid');
  m2.append(numIn('msg_hour', g.limits.msg.hour, t('fr.group.msgHour')), numIn('tok_min', g.limits.tok.min, t('fr.group.tokMin')),
    numIn('tok_hour', g.limits.tok.hour, t('fr.group.tokHour')), numIn('min_interval_s', g.limits.min_interval_s, t('fr.group.interval')),
    numIn('max_len', g.limits.max_len, t('fr.group.maxLen')), numIn('max_auto_rounds', g.auto.max_auto_rounds, t('fr.group.rounds'), '1–100'));
  more.append(m2);
  box.append(more);
  const err = pageCopy(mk('p', 'error small', undefined, 'aj-friends')); err.id = 'fr-g-err'; err.hidden = true;
  box.append(err);
  const acts = mk('div', 'ajrow');
  acts.append(btn('aj-action--primary', t('fr.save'), async (e) => {
    const out = collectGroup(base, name.value, mode, fields);
    if (typeof out === 'string') { err.textContent = out; err.hidden = false; return; }
    err.hidden = true;
    const b = e.currentTarget; b.disabled = true;
    const res = await write('pg_set', { group: out });
    toast(res.ok ? t('fr.saved') : t('fr.fail', { why: why(res.why) }), 3000, res.ok ? 'success' : 'error');
    if (res.ok) { V.group = out.id; go('groups'); }
    else b.disabled = false;
    refresh();
  }, 'fr-g-save'));
  if (base && !base.builtin) acts.append(btn('fr-danger', t('fr.group.delete'), () => deleteGroup(base), 'fr-g-delete'));
  box.append(acts);
  if (base && base.builtin) box.append(pageCopy(mk('p', 'small', t('fr.group.builtinHint'), 'aj-friends')));
}
/** The form → a §17.9 Group object, or the message to show. Empty number = no limit (null). */
function collectGroup(base, nameText, mode, f) {
  const n = (k, { min = 0, max = 1e12, nullOk = true } = {}) => {
    const s = f[k].value.trim().replace(/[,\s]/g, '');
    if (s === '') return nullOk ? null : NaN;
    return /^\d+$/.test(s) && +s >= min && +s <= max ? +s : NaN;
  };
  const name = nameText.replace(/\s+/g, ' ').trim();
  if (!base && !name) return t('fr.group.errName');
  const v = {
    msg_min: n('msg_min'), msg_hour: n('msg_hour'), msg_day: n('msg_day'), msg_month: n('msg_month'),
    tok_min: n('tok_min'), tok_hour: n('tok_hour'), tok_day: n('tok_day'), tok_month: n('tok_month'),
    min_interval_s: n('min_interval_s', { max: 86400 }), max_len: n('max_len', { min: 1, max: 20000 }), max_auto_rounds: n('max_auto_rounds', { min: 1, max: 100, nullOk: false }),
  };
  if (Object.values(v).some((x) => Number.isNaN(x))) return t('fr.group.errNum');
  const lines = (k) => f[k].value.split('\n').map((s) => s.trim()).filter(Boolean);
  const allow = lines('allow'), askL = lines('ask');
  if (allow.length > 20 || askL.length > 20 || [...allow, ...askL].some((s) => s.length > 80)) return t('fr.group.errTopics');
  return {
    id: base ? base.id : 'g-' + Array.from(crypto.getRandomValues(new Uint8Array(4)), (b) => b.toString(16).padStart(2, '0')).join(''),
    name: base && base.builtin ? base.name : name.slice(0, 32),
    builtin: !!(base && base.builtin),
    limits: { msg: { min: v.msg_min, hour: v.msg_hour, day: v.msg_day, month: v.msg_month }, tok: { min: v.tok_min, hour: v.tok_hour, day: v.tok_day, month: v.tok_month },
      min_interval_s: v.min_interval_s, max_len: v.max_len },
    auto: { mode, allow, ask: askL, max_auto_rounds: v.max_auto_rounds },
  };
}
async function deleteGroup(g) {
  const n = data.friends.filter((f) => f.group === g.id).length;
  if (!await confirmSheet(t('fr.group.delTitle', { name: groupName(g) }), t('fr.group.delText', { n }), t('fr.group.delete'))) return;
  const res = await write('pg_del', { id: g.id });
  toast(res.ok ? t('fr.group.deleted') : t('fr.fail', { why: why(res.why) }), 3000);
  if (res.ok) go('groups');
  refresh();
}

// ---------------------------------------------------------------- signed writes (§8 control signature)
const WRITE_MSG = {
  fr_set: (o) => ({ t: 'fr_set', friend: o.friend, op: o.op, value: o.value }),
  pg_set: (o) => ({ t: 'pg_set', group: o.group }),
  pg_del: (o) => ({ t: 'pg_del', id: o.id }),
  fr_add: (o) => ({ t: 'fr_add', id: o.id, note: o.note }),
  fr_discoverable: (o) => ({ t: 'fr_discoverable', on: o.on }),
  fr_card: (o) => ({ t: 'fr_card', owner: o.owner, intro: o.intro }),
  fr_ctx: (o) => ({ t: 'fr_ctx', friend: o.friend, text: o.text }),
  fr_gsay: (o) => ({ t: 'fr_gsay', text: o.text }),                  // P426 #170: 「我的设备」
};
const write = (action, o) => signedWrite(action, o, WRITE_MSG[action](o));
// #0306 A5: the continuation ticket rides beside the signed {friend, op, value}; the host checks it against this device/session/friend
export const sameOwnerStart = installSameOwnerStart(createSameOwnerStart({
  write: (target, extra = {}) => signedWrite('fr_set', target, { ...WRITE_MSG.fr_set(target), ...extra }),
  bind: () => requestOffer(),
  binding: () => isBinding(),
  say: (key) => toast(t(key), 5000),
  sayRetry: (key, label, fn) => toastAction(t(key), t(label), fn, 15000),
  needPasskey: (friend) => { soAfterKey = { friend, until: Date.now() + SO_AFTER_KEY_MS }; offerSetupHere('p0306.so.needPasskey'); },
  fail: (code) => toast(t('fr.fail', { why: why(code) }), 5000),
  started: () => refresh(),
  settle: () => refresh(),
}));
// 0304 r2 (QA scene 6): 「同一个主人」 on a remote with no passkey → 「在本机设置」; once THIS page saved that passkey (pk_reg_res
// ok, app.js → passkeySaved) the same start runs once by itself — the owner's tap on 同一个主人 was the intent, the setup was
// the missing piece. Same friend, within 10 minutes (a peer approval of the new key may take a while), once; never a UV here.
const SO_AFTER_KEY_MS = 600000;
let soAfterKey = null;
export async function passkeySaved() {
  const p = soAfterKey; soAfterKey = null;
  if (!p || !p.friend || Date.now() > p.until || !isReady()) return;
  const res = await sameOwnerStart.begin(p.friend);
  if (!res.quiet) toast(res.ok ? t('p417.so.started') : t('fr.fail', { why: why(res.why) }), 5000);
  refresh();
}
const FR_WHY = ['not_friend', 'builtin', 'in_use', 'self', 'off', 'exists', 'too_many', 'too_long', 'bad_id', 'no_devices', 'gate', 'roster_binding_required', 'roster_changed', 'peer_too_old'];
const why = (code) => (FR_WHY.includes(code) ? t('fr.why.' + code) : whyText(code));

// ---------------------------------------------------------------- the two cards in the main chat (§17.7)
// friend_request: the requester's card + note + the group to put them in; 同意 signs friendAnswerMessage (+ the group line),
// 拒绝 = a plain deny. peer_question: the friend's words + the draft; 照草稿回 = allow, 不回 = deny, 我来说 = deny + the main
// chat field prefilled. The signature covers tool + summary (what the host composed), never the structured copy shown here.
const sentAsk = new Map();           // ask id → 'allow' | 'deny' | 'tell' (sent, waiting for ask_done)
const receiptTimers = new Map();
export function answerRefused(m) {
  if (!sentAsk.has(m.id)) return;
  sentAsk.delete(m.id);
  clearTimeout(receiptTimers.get(m.id)); receiptTimers.delete(m.id);
  toast(t('fr.ask.failed'), 5000);
}
/** P417 #186: a Same-owner confirm / reject that did not take effect says why and what to do next. A card whose code
 *  is no longer the current one (`expired`) is closed here — tapping it again can never work. */
const SO_WHY = { expired: 'p417.so.stale', phone_required: 'p417.so.thisPhone', peer_old: 'p417.so.peerOld', offline: 'p417.so.offline', io: 'p417.so.offline',
  roster_changed: 'p0304.so.rosterChanged', roster_binding_required: 'p0284.so.bindNeeded', scope_required: 'p0284.so.notReady',   // #0304 A1 v4
  peer_too_old: 'p0306.so.peerTooOld', peer_binding_required: 'p0306.so.peerBinding' };                                               // #0306 R-F1
/** #0306 A5 R-F1 (contract-a5 DEVIATION 3): the other computer cannot take part yet — the code is not confirmable here. */
const SO_PEER_WHY = ['peer_too_old', 'peer_binding_required'];
const SO_PEER_KEY = { peer_too_old: 'p0306.so.peerTooOld', peer_binding_required: 'p0306.so.peerBinding' };
const peerWhy = (p, friend) => (SO_PEER_WHY.includes(p.pairing_peer_why) ? p.pairing_peer_why : friendOf(friend)?.soWhy || '');
export function pairingRefused(p, code) {
  if (!sentAsk.has(p.id)) return;
  sentAsk.delete(p.id);
  clearTimeout(receiptTimers.get(p.id)); receiptTimers.delete(p.id);
  // #0304 A1: another remote of this host confirmed first — the host folds every card with ask_done. 0304 r2: the card goes
  // away at once (no greyed digits left behind) with the one short line that says where it was confirmed.
  if (code === 'already_confirmed') { H.foldCard(p.id, true); askDone({ id: p.id, result: 'gone' }); toast(t('p0304r2.so.elsewhere'), 4000); return; }
  if (SO_PEER_WHY.includes(code)) p.pairing_peer_why = code;   // R-F1: retrying here can never help — the card says so and Allow stays off
  const signer = code === 'wrong_remote' ? p.pairing_roster?.find((r) => r.here)?.remotes?.[0] : null;   // v3: the designated one
  const say = () => toast(signer ? t('p0304.so.wrongRemote', { remote: signer }) : t(SO_WHY[code] || 'p417.so.failed'), 8000);
  if (code !== 'expired') return say();
  H.foldCard(p.id);
  askDone({ id: p.id, result: 'gone' });
  setTimeout(say, 0);                   // after the closed card's own short note, so this reason is what stays on screen
}
export function answerDone(m) {
  clearTimeout(receiptTimers.get(m.id)); receiptTimers.delete(m.id);
  const mine = sentAsk.get(m.id);
  sentAsk.delete(m.id);
  // 0304 r2 (QA scene 1): a Same-owner card the host closed (`gone`: confirmed on one remote, a newer round, ended) never stays
  // on screen as greyed digits — it goes away at once. Called before snap.askDone, so the sheet never paints the ended card.
  // Answered here → the card's usual closing line (P417 #186 「这张卡已处理…」); not answered here → that line is replaced by
  // 「已在另一台遥控器确认」 when it is true, else nothing.
  const a = S.asks.get(m.id);
  // Any other ending (timed out, declined, stopped) folds too; only its own closing line is said, never the old digits again.
  // Not quiet, unlike `gone` below: here the generic line names the real ending (「超时了，这条没回」) and nothing else says it;
  // `gone` has only 「已处理」, which would be wrong for a card another remote confirmed, so soNotice speaks for it.
  if (m.result !== 'gone' && a && pqOf(a).pairing) { H.foldCard(m.id); return; }
  if (m.result !== 'gone' || !a || !pqOf(a).pairing) return;
  H.foldCard(m.id, !mine);
  if (!mine) soNotice(pqOf(a).friend).catch(() => {});
}
/** 0304 r2: after a folded Same-owner card this remote did not answer, one short line — only when the Agent J host's own list
 *  says this side said yes (so another remote confirmed; never a newer round or an ended one). */
async function soNotice(friend) {
  if (!friend || !isReady()) return;
  const m = await ask1({ t: 'fr_list' }, 'fr_list_res', 4000);
  if (m.t !== 'fr_list_res') return;
  const f = normList(m).friends.find((x) => x.id === friend);
  if (!f || !(f.sameOwner === 'active' || (f.sameOwner === 'pending' && f.soWait))) return;
  toast(t('p0304r2.so.elsewhere'), 4000);
}
function pending(p, action, ctx) {
  touch(p.id);
  sentAsk.set(p.id, action);
  clearTimeout(receiptTimers.get(p.id));
  receiptTimers.set(p.id, setTimeout(() => {
    p.answer_failed = true;
    if (pqOf(p).pairing) pairingRefused(p, 'offline'); else answerRefused(p);   // P417 #186: say why
    ctx.repaint();
  }, 10000));
  ctx.repaint();
}
const pickedGroup = new Map();       // ask id → the group chosen on the card
const pickedCtx = new Map();         // ask id → the 「补充设定」 typed on the card (P73)
export const askKind = (p) => (p && (p.tool === 'friend_request' || p.tool === 'peer_question') ? p.tool : null);
function frOf(p) {
  const f = p.fr && typeof p.fr === 'object' ? p.fr : null;
  if (!f) return null;
  const groups = (Array.isArray(f.groups) ? f.groups : []).filter((g) => g && typeof g.id === 'string' && GROUP_ID_RE.test(g.id)).slice(0, 64)
    .map((g) => ({ id: g.id, name: str(g.name, 32) }));
  return { id: str(f.id, 64), name: str(f.name, 64), owner: str(f.owner, 32), intro: str(f.intro, 140), note: str(f.note, 280), groups };
}
function pqOf(p) {
  const x = p.pq && typeof p.pq === 'object' ? p.pq : {};
  return { handover: x.handover === true, code: str(x.code, 6), challenge: str(x.challenge, 32), pairing: x.pairing === true, sameOwner: x.same_owner === true, friend: str(x.friend, 64), name: str(x.name, 64) || shortId(x.friend), text: str(x.text, 4000), draft: str(x.draft, 4000), reason: str(x.reason, 200) || str(p.why, 200) };
}
/** Fill #frAsk (and the sheet title) for a friend card. ctx: {open, sign, repaint(), dismiss()}. */
export function renderAsk(p, ctx) {
  const box = el('frAsk'); box.replaceChildren();
  const kind = askKind(p);
  // Peer and host gate explanations are not this Agent's own note, and a friend card never carries one: 0.30.6 (Jarvis's
  // 0.30.5 review) drops the always-empty 「Agent 说明：Agent 没说明理由」 line instead of printing a filler.
  const st = !ctx.open ? p.state : sentAsk.get(p.id) || 'open';
  const final = { approved: 'allow', main: 'main', denied: 'deny', timeout: 'timeout', ended: 'ended', stopped: 'stopped', terminal: 'ended' }[p.state];
  if (kind === 'friend_request') {
    const f = frOf(p);
    el('sheetTitle').textContent = t('fr.ask.title');
    const card = mk('div', 'fr-askcard');
    if (f) {
      card.append(mk('p', 'fr-askcard__name', f.owner ? t('fr.nameOwner', { name: f.name, owner: f.owner }) : f.name));
      if (f.intro) card.append(mk('p', 'small', f.intro));
      if (f.id) card.append(mk('p', 'fr-id small', f.id));
      if (f.note) card.append(mk('p', 'fr-askcard__note', t('fr.ask.note', { note: f.note })));
    } else card.append(copyable(mk('pre', 'fr-askcard__raw', p.summary, 'aj-friends'), { click: false }));   // P292
    box.append(card);
    if (st === 'open' && ctx.sign) {
      const row = mk('label', 'fr-row');
      row.append(mk('span', 'fr-row__label', t('fr.ask.group')));
      const sel = mk('select', 'aj-select', undefined, 'aj-friends'); sel.id = 'frAskGroup';
      const gs = f && f.groups.length ? f.groups : [{ id: 'default', name: '' }];
      for (const g of gs) { const o = mk('option', '', BUILTIN.includes(g.id) ? t('fr.g.' + g.id) : g.name || g.id); o.value = g.id; sel.append(o); }
      sel.value = pickedGroup.get(p.id) || (gs.some((g) => g.id === 'friend') ? 'friend' : gs[0].id);
      sel.addEventListener('change', () => pickedGroup.set(p.id, sel.value));
      row.append(sel);
      box.append(row, mk('p', 'small', t('fr.ask.groupHint')));
      // P73: 「同意」 may carry this friend's 「补充设定」 (optional; signed with the answer, editable later in the details)
      const more = mk('details', 'fr-askctx'); more.id = 'frAskCtxBox';
      more.append(mk('summary', '', t('fr.ask.ctx'), 'aj-friends'));
      const cta = mk('textarea', 'aj-textarea fr-ctx', undefined, 'aj-friends'); cta.id = 'frAskCtx'; cta.rows = 3; cta.placeholder = t('fr.ctx.ph');
      cta.value = pickedCtx.get(p.id) || '';
      if (cta.value) more.open = true;
      cta.addEventListener('input', () => pickedCtx.set(p.id, cta.value));
      more.append(cta, mk('p', 'small', t('fr.ask.ctxHint', { max: FRIEND_CTX_MAX })));
      box.append(more);
      const acts = mk('div', 'fr-askbtns');
      acts.append(btn('', t('fr.ask.deny'), () => answerFriend(p, false, null, ctx), 'frAskDeny'),
        btn('aj-action--primary', t('fr.ask.allow'), () => answerFriend(p, true, sel.value, ctx, cta.value), 'frAskAllow'));
      box.append(acts);
      box.append(mk('p', 'small fr-askfoot', t('fr.ask.foot')));
    }
  } else {
    const x = pqOf(p);
    if (x.pairing) {
      el('sheetTitle').textContent = t('p0304r2.so.title', { name: x.name });   // 0304 r2: the card front says what and with whom
      const more = mk('details', 'fr-owner-details');
      more.append(mk('summary', '', t('p339.details')));
      more.append(mk('p', 'fr-askcard__note', t('fr.sameOwner.request', { name: x.name })));
      const modern = p.pq?.pairing_scope !== undefined;
      box.append(mk('p', 'fr-owner-code', modern ? p.pairing_code || '' : x.code));
      if (p.pairing_roster?.v === 4) {
        // #0304 R-F4: v4 has no designated signer — every remote of BOTH ends (the six digits cover them all) is listed as one set
        const list = mk('div', 'fr-owner-signers'); list.id = 'frOwnerSigners';
        list.append(mk('p', 'fr-askcard__name fr-owner-signers__title', t('p0304.so.signers')));
        for (const roster of [...p.pairing_roster].sort((a, b) => Number(b.here) - Number(a.here))) {
          list.append(mk('p', 'fr-askcard__note fr-owner-signers__end', roster.here ? t('p0304.so.signersHere') : t('p0304.so.signersPeer', { name: x.name })));
          if (!roster.remotes.length) list.append(mk('p', 'fr-askcard__note fr-owner-signer', t('p574.rosterEmpty')));
          for (const label of roster.remotes) list.append(mk('p', 'fr-askcard__note fr-owner-signer', label));
        }
        more.append(list);
      } else if (p.pairing_roster) for (const roster of p.pairing_roster) {
        more.append(mk('p', 'fr-askcard__note', t(roster.here ? 'p574.rosterHere' : 'p574.rosterPeer', { remotes: roster.remotes.join(' · ') || t('p574.rosterEmpty') })));
        if (roster.pendingRemotes.length) more.append(mk('p', 'small', t('p574.rosterPending', { remotes: roster.pendingRemotes.join(' · ') })));
      }
      more.append(mk('p', 'small fr-owner-order', t('p417.so.order')));   // #186: one tap here finishes it
      box.append(more);
      const blocked = peerWhy(p, x.friend);
      if (st === 'open' && ctx.sign) {
        if (blocked) {
          box.append(mk('p', 'fr-askcard__note fr-owner-changed fr-owner-peer', t(SO_PEER_KEY[blocked])));
        } else if (modern && p.pairing_scope_ok !== true && p.pairing_roster_changed) {
          // #0304 A1 v4: retrying can never help — this round's roster was frozen before this remote was bound
          box.append(mk('p', 'fr-askcard__note fr-owner-changed', t('p0304.so.rosterChanged')));
        } else if (modern && p.pairing_scope_ok !== true) {
          more.append(mk('p', 'small', t(p.pairing_bind_needed ? 'p0284.so.bindNeeded' : p.pairing_prepare_failed ? 'p0284.so.notReady' : 'p0284.so.preparing')));
          box.append(btn('', t(p.pairing_bind_needed ? 'p0284.so.bind' : 'p0284.so.retry'), async () => {
            await ensureForCeremony(p); retryPairingPreparation();
          }, 'frOwnerRetry'));
        }
        const acts = mk('div', 'fr-askbtns');
        const decide = async (on) => {
          if (on && (p.pairing_scope_ok === false || peerWhy(p, x.friend))) return;
          const prepared = p.owner_confirm;
          if (on && modern && (!prepared || Date.now() - prepared.obj.ts > 90000)) return;
          // The prepared challenge and actual local credential are ready before this tap. No host challenge is signed.
          let assertion;
          try { if (on && modern) assertion = passkeyApprove(prepared.challenge, prepared.cred); }
          catch { toast(t('pkp.approveFail'), 5000); return; }
          pending(p, on ? 'allow' : 'deny', ctx);
          let res;
          try { res = on && modern ? await commandFa({ ...prepared.obj, fa: await assertion }, prepared.ch)
            : await write('fr_set', { friend: x.friend, op: on ? 'owner-confirm' : 'owner-reject', value: x.challenge }); }
          catch { res = { ok: false, why: 'passkey_failed' }; }
          if (!res.ok) { pairingRefused(p, res.why); ctx.repaint(); }
        };
        acts.append(btn('', t('fr.ask.deny'), () => decide(false), 'frOwnerDeny'),
          btn('aj-action--primary', t('fr.sameOwner.confirmAction'), () => decide(true), 'frOwnerAllow'));
        if ((modern && p.pairing_scope_ok !== true) || blocked) acts.querySelector('#frOwnerAllow').disabled = true;
        box.append(acts);
      }
      return;
    }
    if (x.handover) {
      el('sheetTitle').textContent = t('fr.hold.title', { name: x.name });
      box.append(mk('p', 'fr-askcard__note', x.text), mk('p', 'small', t('fr.hold.scope')));
      if (st === 'open' && ctx.sign) {
          const acts = mk('div', 'fr-askbtns');
        acts.append(btn('', t('fr.ask.deny'), () => answerQuestion(p, 'deny', x, ctx), 'frHoldDeny'),
          btn('aj-action--primary', t('fr.hold.allow'), () => answerQuestion(p, 'allow', x, ctx), 'frHoldAllow'));
        box.append(acts);
      }
      return;
    }
    el('sheetTitle').textContent = t('fr.q.title', { name: x.name });
    const card = mk('div', 'fr-askcard');
    if (x.text) card.append(mk('p', 'fr-askcard__note', q(x.text)));
    card.append(mk('p', 'small', t('fr.q.draft')));
    card.append(mk('p', 'fr-askcard__draft', x.draft ? q(x.draft) : t('fr.q.noDraft')));
    if (!p.pq) card.append(copyable(mk('pre', 'fr-askcard__raw', p.summary, 'aj-friends'), { click: false }));   // P292
    box.append(card);
    if (st === 'open' && ctx.sign) {
      const acts = mk('div', 'fr-askbtns fr-askbtns--3');
      const send = btn('aj-action--primary', t('fr.q.send'), () => answerQuestion(p, 'allow', x, ctx), 'frQSend');

      acts.append(send, btn('', t('fr.q.skip'), () => answerQuestion(p, 'deny', x, ctx), 'frQSkip'),
        btn('', t('fr.q.tell'), () => answerQuestion(p, 'tell', x, ctx), 'frQTell'));
      acts.append(btn('', t('fr.q.auto'), () => answerFriend(p, true, 'colleague', ctx), 'frQAuto'));
      // ADR-0304: every friend gets 「交给主 Agent 来办」; Same owner keeps its own route, others sign group:main-agent (one owner turn)
      acts.prepend(btn('', t('fr.q.main'), () => answerFriend(p, true, x.sameOwner ? 'main' : 'main-agent', ctx), 'frQMain'));

      box.append(acts);
    }
    if (x.reason) box.append(mk('p', 'small fr-askfoot', t('fr.q.reason', { why: x.reason })));
  }
  let text = '';
  if (p.answer_failed) text = t('fr.ask.failed');
  else if (ctx.open && !ctx.sign) text = t('ask.noSign');
  else if (ctx.open && st !== 'open') text = t('fr.ask.sent.' + st);
  else if (!ctx.open && final) text = t('fr.ask.done.' + (kind === 'friend_request' ? 'fr_' : 'pq_') + final);
  if (text) { const s = mk('p', 'askstate fr-askstate', text); s.id = 'frAskState'; s.setAttribute('role', 'status'); box.append(s); }
}
async function answerFriend(p, ok, group, ctx, ctxText0) {
  touch(p.id);
  const g = gen();
  const sk = await signKey();
  if (!g || !sk) { toast(t(sk ? 'r.appr.net' : 'ask.noSign'), 3000); return; }
  const note = ok && typeof ctxText0 === 'string' && ctxText0.trim() ? ctxText0.replace(/\r\n?/g, '\n') : '';
  if (cps(note) > FRIEND_CTX_MAX) { toast(t('fr.ctx.tooLong', { max: FRIEND_CTX_MAX }), 3000); return; }
  p.answer_failed = false;
  pending(p, ok ? 'allow' : 'deny', ctx);
  try {
    const grp = ok && group && GROUP_ID_RE.test(group) ? group : null;
    await sendApp(await signedAnswer(p, ok, sk, { group: grp, ctx: note || null }), g);
  } catch { answerRefused(p); }
  ctx.repaint();
}
// P424 (#152): every friend-card button goes through wire.friendAnswer — the signed bytes and the sent fields come from one place.
const signedAnswer = async (p, ok, sk, opts) => friendAnswer(channel(), await myDeviceId(), p, ok, opts,
  async (msg) => new Uint8Array(await crypto.subtle.sign({ name: 'Ed25519' }, sk.priv, msg)));
async function answerQuestion(p, action, x, ctx) {
  touch(p.id);
  p.answer_failed = false;
  pending(p, action, ctx);
  const g = gen(), sk = g && await signKey();
  let why = !g ? 'offline' : !sk ? 'no_key' : null;
  if (!why) { try { await sendApp(await signedAnswer(p, action === 'allow', sk, {}), g); } catch { why = 'offline'; } }
  if (why) { answerRefused(p); toast(why === 'offline' ? t('r.appr.net') : t('r.appr.fail'), 3000); ctx.repaint(); return; }
  ctx.repaint();
  if (action === 'tell') { ctx.dismiss(); tellAgent(x.name); }
}
/** Unpair / re-pair / revoke: nothing of the previous computer's friends stays on screen or in memory. */
export function forget() {
  for (const timer of receiptTimers.values()) clearTimeout(timer);
  receiptTimers.clear(); sentAsk.clear(); pickedGroup.clear(); pickedCtx.clear();
  data = null; usage = null; glog = { items: [], members: [], me: null, more: false, loading: false }; gDraft = ''; ctxText = { friend: null, text: null }; ctxDraft = { friend: null, text: null }; hist = { friend: null, items: [], more: false, loading: false };
  Object.assign(V, { view: 'list', friend: null, group: null, addId: '', addNote: '', sent: false });
}
export { V as _state };

// P574: the existing notice with one owner action; the holding host never opens an approval card.
export function ownerGrantNotice(m) {
  if (typeof m.peer !== 'string' || !/^[A-Za-z0-9_-]{1,64}$/.test(m.peer) || !/^[0-9a-f]{32}$/.test(m.grant || '')
      || typeof m.text !== 'string' || !m.text.trim() || m.text.length > 2000) return false;
  notify({ kind: 'confirm', text: m.text, ms: 0, actions: [{ label: t('p574.stop'), fn: async () => {
    const res = await write('fr_set', { friend: m.peer, op: 'owner-stop', value: m.grant });
    toast(res.ok ? t('p574.stopped') : t('fr.fail', { why: why(res.why) }), 5000);
    if (res.ok) changed();
  } }] });
  return true;
}
