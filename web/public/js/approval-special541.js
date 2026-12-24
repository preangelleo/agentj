import { stepTitle, stepReason, paintClose } from './approval-layout0281.js';
// Dedicated secret/elevation cards keep their sealed-value protocols. Only safe metadata is shared.
import { approvalEnvelopeDigest } from '../proto/wire.js';
import { channel } from './session.js';
import { approvalReview } from './api.js';
import { t } from './t.js';
import { toast } from './ui.js';
import { setApprovalAnchor } from './approval-anchor541.js';
// The 0319 host signs these suffixes inside effect / verify. Only translate
// the fixed labels, never rewrite the card fields or the canonical envelope.
const cwdLine = /(?:^|\n)执行目录 \/ runs in: (\/[^\n]*)$/;
const domainLine = / · 注意：([^\s/]+) 不在 Agent J 认识的服务里，认得它再填 \/ not a service Agent J knows$/;
export function sudoRows(effect, hostSignsCwd) {
  const match = hostSignsCwd === true && effect.split('执行目录 / runs in:').length === 2 && cwdLine.exec(effect);
  return match ? {effect: effect.slice(0, match.index), cwd: match[1]} : {effect};
}
export function verificationRows(value) {
  const match = domainLine.exec(value);
  return match ? {request: value.slice(0, match.index), warning: t('p0320.domain', {host:match[1]})} : {request:value};
}
function displayDetails(c, details) {
  if (c.kind === 'sudo') {
    const {cwd} = sudoRows(c.effect, c.hostSignsCwd);
    if (cwd && details.endsWith(c.effect)) return details.replace(cwdLine, () => '\n'+t('p0320.cwd')+' · '+cwd);
  } else if (c.kind === 'secret') {
    // The envelope can mask the request header, so only match the exact final warning.
    const {warning} = verificationRows(c.verify);
    if (warning && domainLine.exec(details)?.[1] === domainLine.exec(c.verify)[1]) {
      return details.replace(domainLine, () => '\n'+warning);
    }
  }
  return details;
}
/** The original message is known: a recorded channel with its text or its place in the history. */
export const sourceShown=s=>Boolean(s?.history_outside_window===true||(s?.channel&&s.channel!=='unknown'&&(s.text||s.message_id)));
const decorations=new WeakMap();
const expired=new Map();
const records=new Map();let normal='idle';
const node=(tag,cls,tx)=>{const n=document.createElement(tag);n.className=cls;n.setAttribute('data-aj-owner',/special-(?:question|allow|deny)541/.test(cls)?'aj-action':'aj-auth-card');if(/special-(?:question|allow|deny)541/.test(cls))n.setAttribute('data-aj-action-context','dialog');n.textContent=tx||'';return n;};
export function attachSpecial(m,c,repaint){
 if(m.approval_v!==2&&m.v!==2)return;
 expired.delete(c.id);Object.assign(c,{review_kind:'special',approval_v:2,envelope:m.envelope,envelope_sha256:m.envelope_sha256,revision:m.revision,review_state:m.review_state||'pending',envelope_verified:false,pickup_uv_allowed:m.pickup_uv_allowed===true});
 c.collapsed=c.review_state==='questioned';records.set(c.id,{c,repaint});
 c.envelopeReady=Promise.resolve().then(async()=>{
  const e=c.envelope;if(!e||e.v!==2||e.request_id!==c.id||e.channel!==channel()||e.revision!==c.revision||!Number.isInteger(e.revision)||e.revision<1)throw new Error('invalid envelope');
  if(await approvalEnvelopeDigest(e)!==c.envelope_sha256)throw new Error('envelope mismatch');
  c.envelope_verified=true;repaint();
 }).catch(()=>{c.envelope_verified=false;c.envelope_failed=true;repaint();});
}
export function canSpecialApprove(c){return c?.approval_v!==2||(c.envelope_verified===true&&c.review_state!=='questioned');}
export function forgetSpecial(id,result){
 const dialog = globalThis.document?.getElementById?.('auth-full541');
 if (dialog?.open && dialog.dataset.card === id) dialog.close();
 const entry=records.get(id);if(entry&&['expired','timeout'].includes(result)){entry.c.state='expired';entry.c.collapsed=true;expired.set(id,entry);while(expired.size>64)expired.delete(expired.keys().next().value);}else if(entry||!['expired','timeout'].includes(result))expired.delete(id);records.delete(id);refreshSpecialVisibility();}
export const specialApprovalById=id=>(records.get(id)||expired.get(id))?.c;
export function clearSpecialApprovals(){records.clear();expired.clear();refreshSpecialVisibility();}
export function refreshSpecialVisibility(){
 let count=0,expanded=false,target;
 for(const entry of records.values()){
  if (entry.c.chatInput && entry.c.collapsed && entry.c.review_state === 'pending') continue; // the reply has its own key-card button
  count++;if(entry.c.collapsed)target||=entry;else if(entry.root&&!entry.root.hidden)expanded=true;
 }
 setApprovalAnchor('special',{count,collapsed:!!target,expanded,open:()=>target&&reviewSpecial(target.c,'reopen')});
 if(expanded){if(document.body.dataset.approvalSpecial!=='1'&&['idle','working'].includes(document.body.dataset.status))normal=document.body.dataset.status;document.body.dataset.approvalSpecial='1';document.body.dataset.status='waiting';document.body.dataset.kind='permission';}
 else if(document.body.dataset.approvalSpecial==='1'){delete document.body.dataset.approvalSpecial;document.body.dataset.status=normal;delete document.body.dataset.kind;}
}
export async function reviewSpecial(c,op){
 const entry=records.get(c.id)||expired.get(c.id);if(!entry)return;
 // A local fold changes no request authority or nonce. Showing the pending card
 // again must not depend on the Agent's current task or rotate its UV challenge.
 if(op==='reopen'&&records.has(c.id)&&c.review_state==='pending'&&c.deadline>Date.now()){
  c.collapsed=false;entry.repaint();refreshSpecialVisibility();return;
 }
 const r=await approvalReview(c,op,innerWidth<500?'Face ID':'Touch ID');
 if(!r.ok){toast(t('p541.reviewFail'),3500);return;}
 if(op==='deny'||op==='dismiss')return;
 if(r.state==='restart_requested'){toast(t('p541.renewWaiting'),3500);return;}
 const fresh=records.get(c.id);if(!fresh)return;
 fresh.c.collapsed=op==='question';fresh.repaint();refreshSpecialVisibility();
}
export function specialQuestioned(m){const e=records.get(m.id);if(!e)return;if(m.ask)return; e.c.collapsed=true;e.c.review_state='questioned';e.repaint();refreshSpecialVisibility();}
export function restoreSpecial(root){
 const d=decorations.get(root);if(d){for(const [n,mark]of d.homes){mark.replaceWith(n);}d.ui.remove();d.actions.remove();d.action?.remove();d.allow.className=d.allowClass;d.deny.className=d.denyClass;decorations.delete(root);}
 root.classList.remove('approval-special541');
}
export function decorateSpecial(root,c,{title,metadata=[],allow,deny,fold,repaint,opened=false}){
 if(c?.approval_v!==2||opened){restoreSpecial(root);refreshSpecialVisibility();return;}
 const entry=records.get(c.id);if(entry)entry.root=root;
 root.classList.add('approval-special541');root.setAttribute('data-aj-owner','aj-auth-card');
 if(decorations.get(root)?.allow!==allow&&decorations.has(root))restoreSpecial(root);
 const box=root.querySelector('.box'),e=c.envelope||{},src=e.source||{};
 let ui=root.querySelector('.special-main541');
 if(!ui){
  ui=node('div','special-main541');if(title)title.after(ui);else box.insertBefore(ui,box.firstChild);
  const close=node('button','special-fold541 elev-hide');close.type='button';close.setAttribute('data-i18n-attr','aria-label=r.sheet.fold');close.append(document.querySelector('#sheetClose svg').cloneNode(true));ui.append(close);
  ui.append(node('p','special-status0282',t('p541.wait')));
  const warning=node('p','auth-warn541');ui.append(warning);
  const source=node('button','auth-source541');source.type='button';ui.append(source);
  ui.append(node('p','auth-action541'));
  const details=node('details','auth-details541');const summary=node('summary','',t('p541.details'));details.append(summary);const full=node('button','auth-full541',t('p541.full'));full.type='button';details.append(full);ui.append(details);
  const doubt=node('button','special-deny541 special-question541',t('p541.question'));doubt.type='button';
  const actions=node('div','special-buttons541');const homes=new Map();for(const n of [allow,deny,...metadata])if(n){const mark=document.createComment('541 dedicated control home');n.before(mark);homes.set(n,mark);}
  // 0317: the step's words go under the buttons; the folded details (the command) stay above them
  const action=ui.querySelector('.auth-action541');
  decorations.set(root,{homes,ui,actions,action,source,allow,deny,allowClass:allow.className,denyClass:deny.className});
  actions.append(allow,doubt,deny);box.append(actions);actions.after(action);
  allow.classList.add('special-allow541');deny.classList.add('special-deny541');for(const b of [allow,deny]){b.setAttribute('data-aj-owner','aj-action');b.setAttribute('data-aj-action-context','dialog');}
 }
 ui.hidden=false;box.querySelector('.special-buttons541').hidden=false;
 if (ui.dataset.card !== c.id) {
   ui.dataset.card = c.id;
   ui.querySelector('details').open = false;
   box.scrollTop = 0;
 }
 const close=ui.querySelector('.special-fold541');
 paintClose(close,c.kind==='sudo'&&c.envelope_verified===true&&e.close_intent===true&&!c.running&&!c.sending&&!c.started);
 close.onclick=()=>{c.collapsed=true;fold();refreshSpecialVisibility();};
 const trustedSource=c.envelope_verified===true&&src.verified===true&&!src.suspicious;
 // vr-cloud-pickup-source-1224: these cards show the message that started them when the host has it and nothing when it
 // does not; they never warn about a source. The one warning left is a card whose signed content does not check out.
 const warning=ui.querySelector('.auth-warn541');warning.hidden=c.envelope_failed!==true;warning.textContent=t('p541.invalid');
 const {source}=decorations.get(root);source.replaceChildren();if(sourceShown(src))warning.after(source);else source.remove();
 const ch=t('p541.channel.'+src.channel),tm=Number(src.time),stamp=tm>0?new Date(tm<1e12?tm*1000:tm).toLocaleTimeString('en-GB',{hour:'2-digit',minute:'2-digit',hour12:false}):'';
 source.append(node('span','auth-meta541',src.history_outside_window?t('p541.initiator',{name:src.initiator||'Agent J'}):[ch.startsWith('p541.')?src.channel:ch,src.sender||(trustedSource?t('p541.you'):''),stamp].filter(Boolean).join(' · ')),node('span','auth-text541',src.history_outside_window?t('p541.older'):src.text||''));
 if (src.history_outside_window || src.message_id) source.append(node('span','auth-id541',src.history_outside_window?t('p541.task',{task:src.task_record||''}):t('p541.triggerRef',{id:src.message_id})));
 source.disabled=!src.message_id||src.history_outside_window===true;source.onclick=()=>{c.collapsed=true;fold();dispatchEvent(new CustomEvent('approval541-locate',{detail:src}));refreshSpecialVisibility();};
 const action=box.querySelector('.auth-action541');
 action.textContent=stepReason(e);
 if(c.kind==='sudo'&&c.envelope_verified===true&&e.close_intent===true&&typeof e.confirmation_trigger==='string'){
  action.append(node('span','scope541',t('approval.adminTrigger',{trigger:e.confirmation_trigger})));
 }
 const details=ui.querySelector('details');for(const n of metadata)if(n)details.append(n);
 ui.querySelector('.auth-full541').onclick=()=>{let d=document.getElementById('auth-full541');if(!d){d=document.getElementById('full541').cloneNode(true);d.id='auth-full541';for(const n of [d,...d.querySelectorAll('*')]){if(n!==d)n.removeAttribute('id');n.setAttribute('data-aj-owner','aj-auth-card');}document.body.append(d);}d.dataset.card=c.id;d.querySelector('pre').textContent=[displayDetails(c,e.details||''),src.root_message_id?t('p541.rootRef',{id:src.root_message_id}):'',src.message_id?t('p541.triggerRef',{id:src.message_id}):'',src.task_record?t('p541.task',{task:src.task_record}):''].filter(Boolean).join('\n\n');c.collapsed=true;fold();d.addEventListener('close',()=>{if(records.get(c.id)?.c===c){c.collapsed=false;repaint();}},{once:true});d.showModal();d.querySelector('button').onclick=()=>d.close();};
 deny.textContent=t('r.appr.deny');
 const doubt=box.querySelector('.special-question541');doubt.onclick=()=>reviewSpecial(c,'question');doubt.disabled=!c.envelope_verified;
 if(title)title.textContent=stepTitle(e,title.textContent);
 if(!canSpecialApprove(c))allow.disabled=true;
 refreshSpecialVisibility();
}
