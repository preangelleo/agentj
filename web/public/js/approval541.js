import { friendsTellCard } from './friends-tell-card.js';
// #541: presentation consumes the host-owned canonical envelope; it cannot grant authority.
import { t, lang } from './t.js';
import { el, toast } from './ui.js';
import { specialApprovalById, reviewSpecial } from './approval-special541.js';
import { setApprovalAnchor } from './approval-anchor541.js';
import { approvalReview } from './api.js';
import { stepTitle, stepReason, paintClose } from './approval-layout0281.js';
import { verifiedPlazaForward, sourceMissing } from './approval-source572.js';
const detailIds=['cmdBox','why','apprScope','cmdReason'];
const homes=new Map();
let key='', current=null, hooks=null, active=false;
const text=(tag,cls,value)=>{const n=document.createElement(tag);n.className=cls.replace(/\baj-btn(?=\b|--)/g,'aj-action');n.setAttribute('data-aj-owner',cls.includes('aj-btn')?'aj-action':'aj-approval');if(cls.includes('aj-btn'))n.setAttribute('data-aj-action-context','dialog');n.textContent=value||'';return n;};
export function safeDetails(e){
 const source=e?.source||{},chain=Array.isArray(source.chain)?source.chain.map(item=>typeof item==='string'?item:String(item?.agent||item?.unit||item?.task||[item?.kind,item?.id].filter(Boolean).join(' '))).filter(Boolean).join(' → '):'';
 return [String(e?.details||''),source.root_message_id?t('p541.rootRef',{id:source.root_message_id}):'',source.message_id?t('p541.triggerRef',{id:source.message_id}):'',source.root?.text?t('p541.rootText',{text:source.root.text}):'',chain?t('p541.chain',{chain}):'',source.task_record?t('p541.task',{task:source.task_record}):''].filter(Boolean).join('\n\n');
}
export const enabled=p=>p?.approval_v===2;
export const renderedApproval=p=>active&&current===p;
// #0304 A2①: the owner's own (verified) turn quoted outside material — say where the material came from, not 「外部消息」.
// Guest / group / unknown roots (root missing or not verified) keep #541's wording. Display only: Allow rules do not read this.
const QUOTE_CH=new Set(['email','wechat','telegram','friend_report','support']);
export const quotedMaterial=src=>src?.suspicious===true&&src?.root?.verified===true;
export function warnText(src){
 if(!quotedMaterial(src))return t(src?.suspicious&&!sourceMissing(src)?'p541.suspicious':'p541.unknown');   // 0.31.18: no source found ≠ outside
 return t('p0304.quote',{ch:t('p0304.qch.'+(QUOTE_CH.has(src.channel)?src.channel:'other'))});
}
export function reset(){
 el('apprAllow').setAttribute('aria-label',t('r.appr.allowAria'));
 active=false;current=null;el("sheet").removeAttribute("data-approval-v");
 paintClose(el('sheetClose'),false);
 el('sheet').removeAttribute('data-youtube-upload');
 for(const id of ['warn541','source541','action541','details541','doubt541c'])el(id).hidden=true;
 el('apprBtns').classList.remove('buttons541c');
 for(const [id,mark] of homes){const n=el(id);if(n.parentNode===el('details541'))mark.after(n);}
 const other=el('sheet').querySelector('.elsewhere');if(other)other.hidden=false;
}
export function paint(p, options){
 if(!enabled(p)){reset();return;}
 active=true;current=p;hooks=options;el("sheet").dataset.approvalV="2";
 const e=p.envelope||{},src=e.source||{},outside=src.history_outside_window===true;
 if(p.envelope_verified===true&&p.tool==='agentj google youtube upload'&&e.action===p.tool)el('sheet').setAttribute('data-youtube-upload','');
 else el('sheet').removeAttribute('data-youtube-upload');
 // 0.30.7 ADR-0307-offlist: the host's typed label. A host turn (heartbeat, system notice, own scheduled task) is
 // 「已核实 · 主机」: never painted as an external / unknown source. Display only — Allow rules never read it.
 const typed=typeof src.source_label==='string'&&src.source_label?((lang()==='en'&&src.source_label_en)||src.source_label):'';
 const hostTyped=src.source_trust==='host'||src.source_trust==='host_read';
 const ownerTerminal=p.envelope_verified===true&&src.source_trust==='owner'&&src.source_type==='owner_terminal'&&src.channel==='host'&&src.suspicious!==true;
 const trustedTyped=hostTyped||ownerTerminal;
 const devicePlaza=verifiedPlazaForward(p);
 const suspect=!hostTyped&&(src.suspicious===true||src.verified!==true)&&!ownerTerminal,quoted=quotedMaterial(src);
 const goalPlan=p.envelope_verified===true&&p.host_tool===true&&p.tool==='agentj goal'&&e.action===p.tool;
 if(key!==p.id){key=p.id;el('details541').open=false;}
 for(const id of detailIds){const n=el(id);if(!homes.has(id)){const mark=document.createComment('541 details home');n.before(mark);homes.set(id,mark);}el('details541').append(n);}
 el('details541').hidden=false;
 const warn=el('warn541');warn.hidden=!suspect||devicePlaza;warn.textContent=warnText(src);warn.dataset.quote=quoted?'1':'';
 const source=el('source541');source.hidden=false;source.replaceChildren();
 const channel=t('p541.channel.'+src.channel),label=channel.startsWith('p541.')?String(src.channel||''):channel;
 const tm=Number(src.time),time=Number.isFinite(tm)&&tm>0?new Date(tm<1e12?tm*1000:tm).toLocaleTimeString(lang()==='zh'?'zh-CN':'en-GB',{hour:'2-digit',minute:'2-digit',hour12:false}):'';
 const who=quoted?t('p541.you'):suspect?(sourceMissing(src)?'':t('p541.external')):String(src.sender||t('p541.you'));   // #0304 A2①: the owner's own turn quoting material still started with the owner
 const meta=text('span','srcmeta541','');meta.append(text('span','srcsender541',outside?t('p541.initiator',{name:src.initiator||src.sender||'Agent J'}):(typed&&(hostTyped||src.verified!==true)?typed:[label,who].filter(Boolean).join(' · '))+(time?' · '+time:'')));
 if(!outside&&src.message_id)meta.append(text('span','',t('p541.source')));
 source.append(meta);
 if(!devicePlaza){
  const body=outside?t('p541.older'):src.text||t('p541.unknown');
  const dupTyped=trustedTyped&&!outside&&(body===typed||body===src.source_label);
  if(!dupTyped)source.append(text('span','srctext541',body));
  if(outside||src.message_id||!trustedTyped)source.append(text('span','srcid541',outside?t('p541.task',{task:src.task_record||''}):t('p541.triggerRef',{id:src.message_id||'—'})));
 }
 // @ix appr.source
 source.disabled=outside||!src.message_id;
 source.onclick=async()=>{if(!source.disabled){options.fold();await options.locate(src);}};
 paintClose(el('sheetClose'),p.envelope_verified===true&&e.close_intent===true);
 const action=el('action541');action.hidden=false;action.textContent=goalPlan?'':stepReason(e,p);
 if(goalPlan)action.append(text('span','scope541',String(e.details||'')));
 else if(e.plan?.display){action.append(text('span','scope541','\n'+((lang()==='en'&&e.plan.display_en)||e.plan.display)));}
 el('sheetTitle').textContent=goalPlan?(lang()==='en'?'Confirm plan':'确认执行计划'):stepTitle(e,t('p336.faTitle'),p);
 if(friendsTellCard(e,p))el('apprAllowLbl').textContent=lang()==='en'?'Verify · send once':'验证并仅发送这一次';
 el('apprAllow').setAttribute('aria-label',friendsTellCard(e,p)?el('apprAllowLbl').textContent:t('r.appr.allowAria'));
 el('askText').textContent=options.actionable===false?'':t('p541.wait');el('askTags').hidden=true;el('cmdToggle').hidden=true;el('goalInfo').hidden=true;
 for(const id of ['apprBatch','apprGoalAdd','apprKbd','cmdCopy'])el(id).hidden=true;
 const task=el('apprTask');if(task)task.hidden=true;
 const other=el('sheet').querySelector('.elsewhere');if(other)other.hidden=true;
 if(options.actionable===false)el('apprBtns').classList.remove('buttons541c');else el('apprBtns').classList.add('buttons541c');
 el('doubt541c').hidden=options.actionable===false;el('doubt541c').disabled=options.busy||options.actionable===false;
 // @ix appr.question
 el('doubt541c').onclick=()=>review(p,'question',options);
 if(p.envelope_verified!==true||p.review_state==='questioned')el('apprAllow').disabled=true;
 if(p.envelope_verified!==true){el('askState').textContent=t('p541.invalid');el('askState').hidden=false;}
 // @ix appr.details_full
 el('details541').ontoggle=()=>{}; // @ix appr.details
 el('detailsFull541').onclick=()=>{const d=el('full541');d.dataset.card=p.id;d.querySelector('pre').textContent=safeDetails(e);options.fold();d.addEventListener('close',()=>{if(p.state==='open')options.open();},{once:true});d.showModal();d.querySelector('button').focus();};
 el('full541').querySelector('button').onclick=()=>el('full541').close();
}
export function updateAnchor(count,folded,open,fallback){
 setApprovalAnchor('ordinary',{count,collapsed:folded,expanded:open,open:()=>active&&current?review(current,'reopen',hooks):fallback?.()});
}
export function renewalReceiptKey(result){
 return result.original_call_waiting===true?'rtaj.renewOriginalWaiting':'p541.renewWaiting';
}
export async function review(p,op,options=hooks){
 if(!p||!options)return;
 if(op==='reopen'&&p.review_state==='pending'&&p.state!=='expired'){
  options.open();return;
 }
 const result=await approvalReview(p,op,innerWidth<500?'Face ID':'Touch ID');
 if(!result.ok){toast(t('p541.reviewFail'),3500);return;}
 if(op==='question'){options.fold();options.questioned?.();}else if(result.state==='restart_requested'){toast(t(renewalReceiptKey(result)),3500);options.fold();}else options.open();
}
export function reopenButton(box,page,lookup,options){
 // Reply text can be cached while request lifecycle changes. Clear the previous control before all early returns.
 box.querySelectorAll('#reopen541').forEach(button=>button.remove());
 const ref=page.card?.approval_reopen,id=typeof ref==='string'?ref:ref?.id;
 if(!/^[a-f0-9]{32}$/.test(id||''))return false;
 const p=lookup(id)||specialApprovalById(id);if(!p||['denied','approved','terminal','stopped','ended'].includes(p.state))return false;
 if(p.state==='timeout'&&!p.renewable)return false;
 const op=p.state==='expired'||p.state==='timeout'?'renew':'reopen';
 if(box.id!=='words')box.replaceChildren();box.hidden=false;
 const b=text('button','aj-btn aj-btn--primary',t('p541.reopen'));b.type='button';b.id='reopen541';
 // @ix appr.reopen
 b.onclick=()=>p.review_kind==='special'?reviewSpecial(p,op):review(p,op,options);box.append(b);return true;
}
