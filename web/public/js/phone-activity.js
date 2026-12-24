// Presentation only: existing history provenance never becomes execution authority.
const BACKGROUND = new Set(['heartbeat','quota','hook','api','mcp','loop','task','background_done','auto']);
const MERGED = new Set(["这条和下一条回复一起回您。", "I'll answer this together with the next reply."]);
const CHECKS = new Set(['todo_due', 'calendar_due', 'background_reports', 'failed_work', 'avatar_review', 'failed_units',
  'friends_pending', 'friend_requests', 'quota_reminder', 'login_expiry', 'active_goal', 'trash_review', 'daily_schedule',
  'prompt_changed', 'manual']);

export function triggerOf(src) {
  const raw = src.trigger;
  if (src.k === 'agent' && src.via === 'heartbeat') {
    const reasons = raw?.kind === 'heartbeat' && Array.isArray(raw.reasons) ? [...new Set(raw.reasons.filter(x => CHECKS.has(x)))] : [];
    return { kind: 'heartbeat', reasons };
  }
  if (src.k === 'agent' && src.via === 'hook') {
    return raw?.kind === 'webhook' && typeof raw.ref === 'string' && /^[A-Za-z0-9_-]{22}$/.test(raw.ref) &&
      ['event', 'test'].includes(raw.reason) ? { kind: 'webhook', ref: raw.ref, reason: raw.reason } : { kind: 'webhook' };
  }
  if ((src.k === 'task' || src.k === 'sys') && !src.via && raw?.kind === 'scheduled_task' &&
      typeof raw.ref === 'string' && /^[a-z0-9][a-z0-9-]{0,39}$/.test(raw.ref) &&
      (src.k === 'sys' ? raw.reason === 'native' : ['schedule', 'catch_up'].includes(raw.reason))) {
    return { kind: 'scheduled_task', ref: raw.ref, reason: raw.reason };
  }
  return src.k === 'task' && !src.via ? { kind: 'scheduled_task' } : null;
}
export function mergedTurn(p){
  return ['phone','host'].includes(p?.source?.k) && p.end === 'done' &&
    (p.card?.merged === true || MERGED.has(p.reply?.trim()));
}
export function activityKind(p){
  const s=p?.source;
  if (!s || s.input_channel || p.card?.channel || s.k==='friend_report' || s.k==='support') return null;
  // Requests and recovery controls remain on their existing actionable surface.
  const keys=Object.keys(p.card || {});
  if (p.login || p.form || p.media?.length || s.local || s.repair || s.guide || keys.some(k=>!['merged','queued','wait','busy_stalled','notice','activity_failure'].includes(k))) return null;
  if (s.k==='sys') return 'system';
  if (s.k==='auto' || s.k==='task' || s.k==='agent' && BACKGROUND.has(s.via)) return 'background';
  return null;
}
// The history source records who triggered the turn. Its final reply can still be the main Agent's.
export function backgroundReport(p){
  if (p?.end !== 'done' || p.silent || !p.reply?.trim() || pendingAutomation(p)) return false;
  const source = p.source;
  if (source?.input_channel || p.card?.channel) return false;
  // 0394: a task from the same owner's other device is answered by the main Agent — its reply stays on the timeline.
  return source?.k === 'agent' && BACKGROUND.has(source.via) ||
    source?.k === 'task' && source.via === 'same-owner' ||
    source?.k === 'auto' && source.source_kind === 'automation' && source.source_role === 'data';
}
export function activityFailed(p){return p?.card?.activity_failure===true || p?.end==='failed' || Array.isArray(p?.card?.busy_stalled);}
export function mergeOwnerInputs(rows){
  const out = [];
  let pending = [];
  for (const turn of rows){
    if (mergedTurn(turn)){
      pending.push(out.length);
      out.push({...turn, reply:''});
      continue;
    }
    if (pending.length && ['phone','host'].includes(turn.source?.k)){
      const inputs = pending.map(i => out[i]);
      const sources = [...inputs.map(row => row.source), turn.source];
      for (const i of pending) out[i] = null;
      out.push({...turn, mergedIds:[...inputs.map(row => row.id),turn.id],
        source:{...turn.source,text:sources.map(s=>s?.text || '').filter(Boolean).join('\n\n'),att:sources.flatMap(s=>s?.att || [])}});
      pending = [];
    } else {
      // A completed background report can land between related owner messages.
      if (pending.length && !backgroundReport(turn)) pending = [];
      out.push(turn);
    }
  }
  return out.filter(Boolean);
}

// 0332: host-normalized provenance is presentation data, never execution authority.
const OWNER_KINDS = new Set(['phone','terminal','wechat','telegram','email']);
export function ownerInput(p){
  const s=p?.source;
  if (!s || s.via==='hook') return false;
  if (typeof s.source_kind==='string' || typeof s.source_role==='string')
    return s.source_role==='owner' && OWNER_KINDS.has(s.source_kind);
  // Old hosts identify paired phone and native terminal inputs unambiguously.
  // Channel kind alone also describes visitors, so it is insufficient.
  return s.k==='phone' || s.k==='host';
}
/** A chat page that counts as the owner speaking (it cuts a running reply card, or answers a reply's buttons), by the page's
    kind: hosts before 0332 and pictures drawn in a channel carry no role. Other people write in Telegram and mail too: there a
    page with a role counts only when the owner wrote it — also in a group, where the host adds owner_id — and one without a
    role not when it came from a group chat (its id is negative). */
export function ownerPage(p){
  const s=p?.source;
  if (!s || !OWNER_KINDS.has(s.k)) return false;
  if (s.k!=='telegram' && s.k!=='email') return true;
  if (typeof s.source_role==='string') return s.source_role==='owner' || s.k==='telegram' && s.owner_id===true;
  return !(s.k==='telegram' && /^telegram:-/.test(s.dev || ''));
}
/** What the owner wrote on such a page: the host puts one source line 【…】 before a group message. */
export function ownerWords(p){
  const s=p?.source, text=typeof s?.text==='string' ? s.text : '';
  return (s?.owner_id===true ? text.replace(/^【[^\n]*】\n/, '') : text).trim();
}
// 0378: the one place that reads the host's markers for an owner message that left the queue without a normal run.
// 'dropped' = the owner removed it (queue_drop), nothing was sent; 'undelivered' = the main session restarted before
// taking it; 'unconfirmed' = removed from the queue while a copy may still run. The last two carry the host's own words
// as the page's reply; only 'dropped' (no reply) gets a sentence from the page.
const GONE = [['dropped', ['stopped']], ['undelivered', ['failed', 'stopped']], ['unconfirmed', ['stopped']]];
export function queueGone(p){
  if (!ownerInput(p)) return null;
  const c = p.card || {};
  for (const [mark, ends] of GONE) if (c[mark] === true && ends.includes(p.end)) return mark;
  return null;
}
function pendingQueue(p){
  if (['failed','stopped'].includes(p?.end) || GONE.some(([mark]) => p?.card?.[mark] === true)) return false;
  return p?.card?.queued===true && p.end==='open' || p?.card?.held==='pending' || p?.card?.held?.state==='pending';
}
export function ownerQueue(p){return ownerInput(p) && pendingQueue(p);}
// vr-cloud-claude-steer-1222 (PROTOCOL §10.2a): the computer handed this message to a busy Claude Code, which has not read it
// yet. `card.inserting` = wait · confirm (its own question is open) · compact · next (the task ended first). Not queued, not
// the running turn; the page's one line says which. An unknown value reads as wait.
const INSERTING = ['wait', 'confirm', 'compact', 'next'];
export function insertingOf(p){
  const v = p?.end === 'open' ? p.card?.inserting : null;
  return typeof v !== 'string' || !v ? null : INSERTING.includes(v) ? v : 'wait';
}
export function pendingAutomation(p){
  if (ownerInput(p) || ['failed','stopped'].includes(p?.end)) return false;
  const c=p?.card || {};
  // Rejected requests and actionable recovery/approval cards retain their existing surface.
  if (p?.login || p?.form || p?.media?.length || p?.source?.repair || p?.source?.guide ||
      Object.keys(c).some(k=>!['queued','held','waited_s','stuck','wait','notice','detail','activity_failure','busy_stalled'].includes(k))) return false;
  const finishedSilent = p?.end === 'done' && p.silent === true;
  return pendingQueue(p) || !finishedSilent && ['open','done'].includes(p?.end) && !p?.reply?.trim();
}

// R-0005 (0.30.31, chairman approval pending — relay.js keeps it off by default): one line that says what a
// background record is about. Display only: it reads the same host-projected history text the row already shows on
// expansion, never a new field. Agent-started records lead with the Agent's words (their prompt is a fixed check
// text); system and automation records lead with the message that arrived. JSON, code fences and markup are skipped.
const MARKUP = /^(?:#{1,6}\s+|[-*+]\s+|>\s*|\d+[.)]\s+)+/;
function oneLine(v){
  const s = typeof v === 'string' ? v : typeof v?.text === 'string' ? v.text : '';
  let fence = false;
  for (const raw of s.split('\n')){
    if (raw.trim().startsWith('```')){ fence = !fence; continue; }
    if (fence || /^[-=*_\s]{3,}$/.test(raw.trim())) continue;
    const l = raw.replace(MARKUP, '').replace(/\*\*|__|`/g, '').replace(/\s+/g, ' ').trim();
    if (!l || /^\{|^\[\s*[[{"\d\]]/.test(l)) continue;
    return l.length > 160 ? l.slice(0, 159) + '…' : l;
  }
  return '';
}
export function activitySummary(p, clean = x => x){
  const text = p?.source?.text, reply = clean(typeof p?.reply === 'string' ? p.reply : p?.reply?.text || '');
  const order = p?.source?.k === 'agent' ? [reply, text] : [text, reply];
  for (const v of order){ const l = oneLine(v); if (l) return l; }
  return '';
}
