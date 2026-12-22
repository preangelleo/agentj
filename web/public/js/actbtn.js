// Settings buttons inside a reply: `[label](settings:do/<id>[=value])` → the registered button, run in place.
// Only ids of button-registry.json, only its names (the Agent's label is ignored), only a trusted tap on the main Agent's own
// finished reply. Every state is drawn on the button itself: nothing is added under it and its size never changes.
import { BUTTON_REGISTRY } from './button-registry.gen.js';
import { glyph } from './icons.js';
import { t } from './t.js';

const DAY = 86400000, STORAGE = 'aj.action-button.v2', OWNER = 'aj-reply-action';
const GROUPS = new Map(), RAM = new Map();            // one action runs once at a time, whichever reply it was tapped in
const KEPT = ['success', 'failed', 'unknown', 'offline', 'unsupported'];
const LOCKED = ['busy', 'success', 'unknown', 'unsupported'];
const REASON_MAX = 12, STEP_MAX = 14;                 // full-width characters that fit on the button
const wide = (s) => [...s].reduce((n, c) => n + (c.codePointAt(0) > 0x2e7f ? 1 : 0.5), 0);

export function actionFor(locator) {
  const m = typeof locator === 'string' && /^do\/([a-z][a-z0-9-]{0,39})(?:=([a-z0-9-]{1,24}))?$/.exec(locator);
  if (!m || m[0] !== locator || !Object.hasOwn(BUTTON_REGISTRY, m[1])) return null;
  const entry = BUTTON_REGISTRY[m[1]], value = m[2] ?? '';
  return entry.enabled && Object.hasOwn(entry.faces, value) ? { entry, value, face: entry.faces[value] } : null;
}

// ---------------------------------------------------------------- results: this phone only, one day, a state and one short line
const line = (s) => (typeof s === 'string' ? s.replace(/\s+/g, ' ').trim().slice(0, 200) : '');
function stored() {
  try {
    return new Map(Object.entries(JSON.parse(localStorage.getItem(STORAGE) || '{}')).filter(([, r]) => r &&
      Number.isSafeInteger(r.time) && Date.now() - r.time >= 0 && Date.now() - r.time < DAY && (r.state === 'busy' || KEPT.includes(r.state))));
  } catch { return new Map(); }
}
function saved(key) {
  const r = RAM.get(key) || stored().get(key);
  if (!r || Date.now() - r.time >= DAY) { RAM.delete(key); return { state: 'ready' }; }
  return r.state === 'busy' ? { state: 'unknown' } : { state: r.state, short: line(r.short), detail: line(r.detail) };   // left mid-run
}
function remember(key, res) {
  const all = stored(), now = Date.now();
  for (const [k, r] of RAM) if (now - r.time >= DAY) RAM.delete(k);
  if (KEPT.includes(res.state) || res.state === 'busy') {
    const r = { state: res.state, time: now, ...(res.short ? { short: line(res.short) } : {}) };
    RAM.set(key, { ...r, detail: line(res.detail) }); all.set(key, r);
  } else { RAM.delete(key); all.delete(key); }
  if (RAM.size > 400) RAM.delete(RAM.keys().next().value);
  try { localStorage.setItem(STORAGE, JSON.stringify(Object.fromEntries([...all].sort(([, a], [, b]) => a.time - b.time).slice(-200)))); } catch { /* private mode */ }
}
/** Unpaired: nothing a button remembered stays on this phone. */
export function forgetActions() { paired++; RAM.clear(); try { localStorage.removeItem(STORAGE); } catch { /* blocked storage */ } }
/** A signed write's answer → what the button may claim. No answer after it was sent is never 「没有执行」 and never re-sent. */
export function outcome(m, sent) {
  if (m?.ok === true) return { state: 'success' };
  const why = m?.why;
  if (why === 'cancel' || ['NotAllowedError', 'AbortError'].includes(m?.err)) return { state: 'cancel' };
  if (why === 'offline') return { state: sent ? 'unknown' : 'offline' };
  if (why === 'no_key') return { state: 'offline' };
  if (why === 'timeout' && !(m.code < 0)) return { state: 'unknown' };
  if (['shape', 'unsupported'].includes(why)) return { state: 'unsupported' };
  if (['no_passkey', 'passkey_failed'].includes(why)) return { state: 'failed', short: t('actbtn.noPasskey') };
  if (why === 'busy') return { state: 'failed', short: t('actbtn.otherRun') };
  return { state: 'failed' };
}

// ---------------------------------------------------------------- drawing
function words(state, face, now, lang) {
  if (state === 'busy') { const s = line(now.text); return s && wide(s) <= STEP_MAX ? s : face.busy[lang]; }
  if (state === 'success') return '✓ ' + face.done[lang];
  if (state === 'failed') {
    const s = line(now.short || now.detail).replace(/[。.]$/, '');
    return (s && wide(s) <= REASON_MAX ? s : t('actbtn.failed')) + ' · ' + t('actbtn.retry');
  }
  return ['finger', 'unknown', 'offline', 'unsupported'].includes(state) ? t('actbtn.' + state) : face.label[lang];
}
let live = null, paired = 0;                           // paired: goes up at every unpair
function announce(doc, text) {                        // one screen-reader line for the page; a button's own children are not read
  if (!live || !live.isConnected) {
    live = doc.createElement('p'); live.className = 'vh'; live.id = 'act-live';
    live.setAttribute('role', 'status'); live.setAttribute('data-aj-owner', OWNER); doc.body.append(live);
  }
  if (live.textContent !== text) live.textContent = text;
}
function draw(group) {
  for (const item of group.items) {
    const { button, body, fill, key, face, entry, lang } = item;
    if (!button.isConnected) { group.items.delete(item); continue; }
    // another button of the action that is running: greyed and off, its own words and state stay
    const held = !!group.run && group.run.key !== key, now = group.run && !held ? group.run.now : saved(key), state = now.state;
    const text = words(state, face, now, lang), pct = state === 'busy' && Number.isFinite(now.pct) ? Math.max(4, Math.min(100, now.pct)) : null;
    button.dataset.actionState = state;
    button.toggleAttribute('data-held', held);
    button.disabled = held || LOCKED.includes(state) || (state === 'finger' && !group.run.tap);
    button.setAttribute('aria-busy', String(state === 'busy'));
    const full = line(now.detail || now.text);
    button.setAttribute('aria-label', state === 'ready' ? face.label[lang] : face.label[lang] + ' · ' + text + (full && !text.includes(full) ? ' · ' + full : ''));
    button.title = full || text;
    button.toggleAttribute('data-known', pct !== null);
    fill.style.inlineSize = pct === null ? '' : pct + '%';
    const mark = state === 'finger' || (state === 'ready' && entry.fingerprint);
    if (body.textContent !== text || !!body.firstElementChild !== mark) body.replaceChildren(...(mark ? [glyph('finger', 'setting-action-mark')] : []), text);
    if (group.run?.key === key && group.said !== text) { group.said = text; announce(button.ownerDocument, face.label[lang] + ' · ' + text); }
  }
}

// ---------------------------------------------------------------- one run
async function run(group, item, context) {
  const { key, face, entry, value, lang, button } = item, doc = button.ownerDocument;
  const now = { state: 'busy', text: '', pct: null };
  const me = group.run = { key, now, tap: null }, since = paired;
  const set = (x) => { if (group.run === me) { me.now = { ...me.now, ...x }; draw(group); } };
  const ui = {
    busy: (text, pct) => set({ state: 'busy', text, pct }),
    keep: (state) => { if (since === paired) remember(key, { state }); },
    // The host asked for the fingerprint: the system sheet at once, inside this tap. Only when the browser says the tap has
    // already run out does the button wait for one more.
    faceId: async (res) => {
      set({ state: 'finger' });
      if (doc.defaultView.navigator.userActivation?.isActive === false) await new Promise((go) => { me.tap = go; draw(group); });
      me.tap = null; draw(group);
      const fa = await context.passkey(res);
      if (fa) set({ state: 'busy' });
      return fa;
    },
    settle: async (send) => outcome(await send(), ui.faceId.sent === true),
  };
  remember(key, { state: 'busy' }); draw(group);
  let res;
  try { res = await context.handlers[entry.handler](value, ui); } catch { res = null; }
  if (!KEPT.includes(res?.state) && res?.state !== 'cancel') res = { state: 'unknown' };
  group.run = null; group.said = '';
  if (since !== paired) return;                       // unpaired meanwhile: nothing is written back
  remember(key, res);
  draw(group);
  if (res.state !== 'cancel') announce(doc, face.label[lang] + ' · ' + words(res.state, face, res, lang));
}

/** context: {scope() → this host's history or null, allowed(), visible(node), reply(words), handlers, passkey(res), lang} */
export function paint(root, page, context) {
  for (const [key, group] of GROUPS) {
    for (const item of group.items) if (!item.button.isConnected) group.items.delete(item);
    if (!group.run && !group.items.size) GROUPS.delete(key);
  }
  const lang = context.lang === 'en' ? 'en' : 'zh', scope = context.scope(), id = page?.id, ts = page?.ts * 1000;
  for (const marker of root.querySelectorAll('span.rset[data-loc^="do/"]')) {
    const action = actionFor(marker.dataset.loc), doc = marker.ownerDocument;
    const nested = marker.parentElement?.closest('blockquote,a,pre,code,button,details');
    if (!action || (nested && nested !== root && root.contains(nested)) || !scope || !context.allowed() ||
        !Number.isSafeInteger(id) || id < 1 || !(ts > 0) || ts > Date.now() + 300000 || !Object.hasOwn(context.handlers, action.entry.handler)) {
      marker.replaceWith(doc.createTextNode(marker.textContent)); continue;
    }
    const { entry, value, face } = action, label = face.label[lang];
    if (Date.now() - ts >= DAY) {                     // an old reply: the name goes back to the Agent as the owner's words
      const old = doc.createElement('span');
      old.className = 'rlink'; old.dataset.say = label; old.textContent = label;
      marker.replaceWith(old); continue;
    }
    const make = (tag, cls) => { const n = doc.createElement(tag); n.className = cls; n.setAttribute('data-aj-owner', OWNER); return n; };
    const button = make('button', 'rbtn setting-action'), fill = make('i', 'setting-action-fill'), body = make('span', 'setting-action-copy');
    button.type = 'button'; button.dataset.act = entry.id; fill.setAttribute('aria-hidden', 'true');
    button.append(fill, body); marker.replaceWith(button);
    const groupKey = JSON.stringify([scope, entry.id]), group = GROUPS.get(groupKey) || { run: null, said: '', items: new Set() };
    const item = { button, body, fill, key: JSON.stringify([scope, id, entry.id, value]), face, entry, value, lang };
    GROUPS.set(groupKey, group); group.items.add(item); draw(group);
    button.addEventListener('click', (event) => {
      event.stopPropagation();
      if (!event.isTrusted || button.disabled || !root.contains(button) || !context.allowed() || context.scope() !== scope || !context.visible(body)) return;
      if (group.run) { if (group.run.key === item.key) group.run.tap?.(); return; }
      if (Date.now() - ts >= DAY) { context.reply(label); return; }
      run(group, item, context);
    });
  }
}
