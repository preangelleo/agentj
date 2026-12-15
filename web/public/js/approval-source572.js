// #572 / #541: display the host-owned source in the ordinary approval sheet.
// Text is quoted data. No source field changes admission or creates an action.
import { t, lang } from './t.js';
export function verifiedPlazaForward(p) {
  const e = p?.envelope, s = e?.source;
  return p?.approval_v === 2 && p.envelope_verified === true && p.tool === 'agentj plaza' && e?.action === 'agentj plaza' &&
    s?.source_type === 'same_owner' && s.source_trust === 'external' && s.verified_same_owner === true &&
    s.verified === false && !s.message_id && !s.root?.verified && !s.material_unknown && !s.material_verified &&
    typeof s.source_label === 'string' && Boolean(s.source_label);
}
// 0.31.18 (Jarvis A-only, 12-14): 「来自外部消息」 only for a source the host marked as outside — an outside-material record
// (role unknown_external / material_unknown) or a named channel. A source that simply cannot be found (the host's own
// default: channel 'unknown', no mark — e.g. an ssh-started `agentj sudo` with no terminal and no turn) says only
// 「找不到是谁发起的」, and is neither 「你」 nor 「外部消息」. Display only: the card stays unverified, admission never reads this.
export function sourceMissing(s) {
  if (s?.role === 'unknown_external' || s?.material_unknown) return false;
  return !s?.channel || s.channel === 'unknown';
}
export function sourceLines(e) {
  const s = e?.source || {}, root = s.root || {};
  const chain = Array.isArray(s.chain) ? s.chain.map(x => typeof x === 'string' ? x : [x?.kind,x?.agent || x?.unit || x?.task || x?.id].filter(Boolean).join(' ')).filter(Boolean).join(' → ') : '';
  return {root:typeof root.text === 'string' ? root.text : '', trigger:typeof s.text === 'string' ? s.text : '', chain,
    rootRef:String(s.root_message_id || root.message_id || ''), triggerRef:String(s.message_id || ''),
    reason:String((lang() === 'en' && e?.action_en) || e?.action || '')};
}
export function paint(p) {
  const box = document.getElementById('approvalSource572');
  if (!box) return;
  box.replaceChildren(); box.hidden = !p;
  if (!p) return;
  const row = (label,value) => {
    const line=document.createElement('p');
    if (label) { const strong=document.createElement('span');strong.className='source-label572';strong.textContent=label+'\n';line.append(strong); }
    line.append(document.createTextNode(value));box.append(line);
  };
  // 0.30.6: a card without a v2 source record says so plainly (was 「…未提供已绑定签名的来源记录」, read as an alarm); invalid stays a warning
  if (p.approval_v !== 2) row('',t(p.approval_invalid ? 'p572source.invalid' : 'p0306.sourceNone'));
  else {
    const e=p.envelope, s=e?.source || {}, lines=sourceLines(e);
    // #0281: #541 already renders the human quote and confirmation reason.
    // Keep only the optional provenance chain here, with no missing-data filler.
    if(lines.chain) row(t('p572source.chain'),lines.chain);
    // #0304 A2①: an owner turn quoting material is named by #541's warning line (channel + 「发起人是你」), not 「来源未经确认」
    const quoted = s.suspicious === true && s.root?.verified === true;
    const hostTyped = (s.source_trust === 'host' || s.source_trust === 'host_read' ||
      (p.envelope_verified === true && s.source_trust === 'owner' && s.source_type === 'owner_terminal' && s.channel === 'host')) && s.suspicious !== true;
    if (!quoted && !hostTyped && !verifiedPlazaForward(p) && (s.verified !== true || s.suspicious === true)) row('',t('p572source.external'));
    if (!p.envelope_verified) row('',t('p572source.invalid'));
  }
  box.hidden = !box.childNodes.length;
  if(p.approval_v===2)document.getElementById('action541')?.after(box);
  if (p.approval_invalid || (p.approval_v === 2 && !p.envelope_verified)) {
    document.getElementById('apprAllow').disabled=true;
    document.getElementById('apprBatch').hidden=true;
  }
  if (p.approval_v === 2) {
    // This narrow card signs one decision, without #541's separate question/plan lifecycle.
    document.getElementById('apprBatch').hidden=true;
    document.getElementById('cmdReason').hidden=true;
  }
}
