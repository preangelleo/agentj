// Host-issued consent for the one dedicated Ego Lite profile. The chat and
// checklist use the same short-lived card and the same paired device proof.
import { b64u, unb64u } from '../proto/wire.js';
import { myDeviceId } from './api.js';
import { estop, signed } from './controls.js';
import { approve, canAssert, elevateChallenge } from './faceid.js';
import { ask1, channel, gen } from './session.js';
import { t } from './t.js';
import { closeConfirm, confirmOpen, confirmSheet, executionToast, toast } from './ui.js';

const ACTION = 'browser_profile_decide';
const ID = /^[0-9a-f]{32}$/;
const SCOPE = /^[0-9a-f]{64}$/;
const CREDENTIAL = /^[A-Za-z0-9_-]{4,1400}$/;
const CHALLENGE = /^[A-Za-z0-9_-]{43}$/;
const MAX_TTL = 300000;
export const title = () => t('setup.ego.consent.title');
export const needKey = () => t('setup.ego.consent.needKey');
const ended = () => t('setup.ego.consent.ended');
let card = null, checking = null, showing = null, alarm;

function live(c) {
  return !!c && card === c && c.g === gen() && !estop.on && performance.now() < c.deadline;
}

function finish(c) {
  if (!c || card !== c) return;
  clearTimeout(alarm);
  card = null;
  if (showing?.card === c) closeConfirm(showing.onAnswer);
}

export function done(m) {
  if (!ID.test(m?.id || '')) return;
  if (checking?.id === m.id) checking = null;
  if (card?.id !== m.id) return;
  const active = showing?.card === card || card.sending;
  finish(card);
  if (m.result === 'connected') executionToast(t('setup.ego.consent.connected'), 2800);
  else if (m.result === 'expired' && active) toast(ended(), 4000);
}

export const ids = () => card ? [card.id] : [];
export function prune(gone) {
  if (card && gone(card.id)) done({ id: card.id });
  if (checking && gone(checking.id)) checking = null;
}

export function clear() {
  checking = null;
  finish(card);
}

async function answer(c, allow) {
  if (!live(c) || c.sending) return;
  c.sending = true;
  let retry = false;
  try {
    // Start WebAuthn synchronously in the tap. Only then read the signing key.
    const fa = allow ? await approve(c.challenge, c.fa) : null;
    if (!live(c)) return;
    if (allow && fa?.id !== c.fa) throw new Error('wrong credential');
    const target = { id: c.id, scope: c.scope, decision: allow ? 'allow' : 'deny' };
    const obj = await signed(ACTION, target, { t: ACTION, ...target, ...(allow ? { fa } : {}) });
    if (!live(c)) return;
    const result = await ask1(obj, 'ctl_res');
    if (!live(c) || result.ok) return;
    retry = true;
    toast(t('setup.ego.consent.failed'), 4000);
  } catch {
    retry = live(c);
    if (retry) toast(t('setup.ego.consent.verifyFailed'), 4000);
  } finally {
    c.sending = false;
    if (retry) {
      c.dismissed = false;
      setTimeout(() => { void present(c); }, 0);
    }
  }
}

async function present(c) {
  if (!live(c) || c.dismissed || c.sending || c.presenting) return;
  c.presenting = true;
  try {
    while (live(c) && confirmOpen()) await new Promise(resolve => setTimeout(resolve, 200));
    if (!live(c) || c.dismissed || c.sending) return;
    c.dismissed = true;
    const onAnswer = (allow) => { void answer(c, allow); };
    showing = { card: c, onAnswer };
    await confirmSheet(title(), t('setup.ego.consent.description'), t('setup.ego.consent.confirm'), false, t('setup.ego.consent.deny'), '', 'center',
    onAnswer);
  } finally {
    if (showing?.card === c) showing = null;
    c.presenting = false;
  }
}

async function accept(c, m) {
  try {
    const device = await myDeviceId();
    const challenge = await elevateChallenge(c.channel, device, c.id, ACTION, c.id, c.scope);
    if (checking !== c || c.g !== gen() || estop.on || b64u(challenge) !== m.fa_ch || performance.now() >= c.deadline) return;
    if (card?.id === c.id && card.scope === c.scope && card.fa === c.fa) return;
    finish(card);
    card = { ...c, challenge };
    const current = card;
    alarm = setTimeout(() => done({ id: current.id, result: 'expired' }), current.deadline - performance.now());
    void present(current);
  } catch {
    // An unrecognised or stale proof never becomes an actionable card.
  } finally {
    if (checking === c) checking = null;
  }
}

export function add(m) {
  const g = gen();
  if (!g || !canAssert() || !ID.test(m.id) || !SCOPE.test(m.scope) || !CREDENTIAL.test(m.fa)
      || !CHALLENGE.test(m.fa_ch) || !Number.isInteger(m.ttl_ms) || m.ttl_ms < 1 || m.ttl_ms > MAX_TTL) return;
  try { if (!unb64u(m.fa).length) return; } catch { return; }
  const c = { g, channel: channel(), id: m.id, scope: m.scope, fa: m.fa, deadline: performance.now() + m.ttl_ms };
  checking = c;
  c.ready = accept(c, m);
}

export async function open(id) {
  if (!ID.test(id || '')) return false;
  if (checking?.id === id) await checking.ready;
  const c = card;
  if (!live(c) || c.id !== id) return false;
  c.dismissed = false;
  void present(c);
  return true;
}
