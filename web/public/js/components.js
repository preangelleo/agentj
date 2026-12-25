// Inline components: bounded data → native DOM. No HTML parser, URL fetch, evaluator or tool callback.
import contract, {RENDERERS} from './components.gen.js';
import {t} from './t.js';
import {SVG} from './icons.js';
import {RelayMD} from './md.js';
import {cardFields} from './forms.js';
import {cardSpec,cardRows,cardSay,rowsOf,questions,check,empty} from './formwire.js';
export {contract};
const specs=new Map(contract.components.filter(x=>x.schema).map(x=>[x.name,x.schema]));
// 0.31.1 S1: a confirm sends `${title}: ${choice}` and a form drafts its labels as the owner's words — their strings also
// refuse md.js's closed set (RelayMD.unseen: HIDDEN + stray combining marks); display-only components keep the bidi / control rule.
function valid(v,s,depth=0,strict=false){
 if(depth>10)return false;
 if(s.enum)return s.enum.includes(v);
 if(s.type==='string')return typeof v==='string' && v.length>0 && v.length<=s.maxLength && !/[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]/.test(v) && !(strict && RelayMD.unseen(v));
 if(s.type==='number')return typeof v==='number' && Number.isFinite(v) && v>=s.minimum && v<=s.maximum;
 if(s.type==='array')return Array.isArray(v) && v.length>=s.minItems && v.length<=s.maxItems && v.every(x=>valid(x,s.items,depth+1,strict));
 if(s.type==='object')return v!==null && typeof v==='object' && !Array.isArray(v) && s.required.every(k=>Object.hasOwn(v,k)) && Object.keys(v).every(k=>Object.hasOwn(s.properties,k) && valid(v[k],s.properties[k],depth+1,strict));
 return false;
}
export function parseComponent(src){
 if(typeof src!=='string'||src.length>contract.maxChars)return null;
 try{
  const v=JSON.parse(src), spec=specs.get(v?.component);if(!spec||!valid(v,spec,0,v.component==='confirm'||v.component==='form'||v.component==='choose'))return null;
  const key=s=>s.trim().normalize('NFC');
  const oneLine=s=>!!key(s)&&!/[\r\n\t\u2028\u2029]/.test(s);
  if((v.component==='choose'||v.component==='form')&&(!oneLine(v.title)||/^[\/／!！]/.test(v.title.trim())))return null;
  if(v.component==='choose'){
   const distinct=xs=>xs.every(oneLine)&&new Set(xs.map(key)).size===xs.length;
   if(!distinct(v.questions.map(q=>q.label))||!v.questions.every(q=>distinct(q.options)))return null;
  }
  if(v.component==='flowchart'){
   const ids=new Set(v.nodes.map(n=>n.id));
   if(ids.size!==v.nodes.length||!v.edges.every(e=>ids.has(e.from)&&ids.has(e.to)))return null;
  }
  if(v.component==='form'){
   if(new Set(v.fields.map(f=>f.id)).size!==v.fields.length)return null;
   if(v.fields.some(f=>!oneLine(f.label)||f.min>f.max||!/^[a-z][a-z0-9_-]{0,23}$/.test(f.id)||/password|passphrase|secret|token|credential|api.?key|private.?key|密码|密钥|口令|验证码|私钥/i.test(f.id+' '+f.label)||(f.type==='select'?!f.options:f.options)))return null;
  }
  return v;
 }catch{return null;}
}
/** What a voice reads of a chooser, a form, a step card or a block that can not be drawn; '' for anything else. */
export function speakComponent(src){
 const v=parseComponent(src);if(!v)return '';
 const zh=globalThis.AJLang?.get?.()!=='en', colon=zh?'：':': ', end=zh?'。':'. ';
 if(v?.component==='choose')return [v.title,...v.questions.map(q=>q.label+' '+t(q.type==='single'?'components.single':'components.multi')+colon+q.options.join(zh?'、':', ')+end)].join('\n');
 if(v?.component==='form')return [v.title,...v.fields.map(f=>f.label+(f.options?colon+f.options.join(zh?'、':', '):'')+end)].join('\n');
 if(v?.component==='steps')return [v.title,...v.items.map(x=>x.label+colon+t('components.'+x.status)+(x.note?(zh?'，':', ')+x.note:'')+end)].join('\n');
 return '';
}
const ctx=new WeakMap();
function el(doc,tag,text,cls){const n=doc.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;n.setAttribute('data-aj-owner','aj-inline-component');return n;}
function svg(doc,tag,attrs,text){const n=doc.createElementNS(SVG,tag);for(const [k,v]of Object.entries(attrs))n.setAttribute(k,String(v));if(text!==undefined)n.textContent=text;return n;}
function graph(v,doc){
 const flow=v.component==='flowchart', w=flow?360:600,h=flow?v.nodes.length*64+20:280;
 const g=svg(doc,'svg',{viewBox:`0 0 ${w} ${h}`,role:'img','aria-label':v.title,'font-size':flow?20:26});
 if(flow){
  const positions=new Map(v.nodes.map((n,i)=>[n.id,35+i*64]));
  // A vertical node lane plus edge labels keeps arbitrary graphs legible in a narrow reply.
  for(const n of v.nodes){const y=positions.get(n.id),letters=Array.from(n.label);g.append(svg(doc,'rect',{x:30,y:y-22,width:260,height:44,rx:8,fill:'none',stroke:'currentColor'}),svg(doc,'text',{x:160,y:y+5,'text-anchor':'middle'},letters.length>12?letters.slice(0,11).join('')+'…':n.label));}
  for(const e of v.edges){const a=positions.get(e.from),b=positions.get(e.to);g.append(svg(doc,'path',{d:`M290 ${a} L${310+v.edges.indexOf(e)%4*10} ${a} L${310+v.edges.indexOf(e)%4*10} ${b} L290 ${b}`,fill:'none',stroke:'currentColor'}),svg(doc,'text',{x:290,y:b+5},'◀'));}
 }else{
  const max=Math.max(1,...v.items.map(x=>Math.abs(x.value))), step=540/v.items.length;
  const points=[];
  v.items.forEach((x,i)=>{const px=30+step*(i+.5),y=130-x.value/max*95;points.push(`${px},${y}`);
   if(v.kind==='bar')g.append(svg(doc,'rect',{x:px-step*.35,y:Math.min(130,y),width:step*.7,height:Math.max(1,Math.abs(130-y)),fill:'currentColor',opacity:.65}));
   if(v.items.length<=8)g.append(svg(doc,'text',{x:px,y:(x.value<0?y+28:Math.max(25,y-8)),'text-anchor':'middle'},String(x.value)));
  });
  g.append(svg(doc,'path',{d:'M20 130 H580',stroke:'currentColor'}));
  if(v.kind==='line')g.append(svg(doc,'polyline',{points:points.join(' '),fill:'none',stroke:'currentColor','stroke-width':3}));
 }
 return g;
}
// What a chooser remembers on this phone: hashes, never a word of the reply (localStorage holds no chat text), for 30 days and
// 200 cards; `forget` (relay.forgetLocal) drops it when the phone is unpaired. A send cut off by a reload may be tried again after a minute.
const inflight=new Map();
const CHOOSE_KEY='aj.choose.v2',CHOOSE_DAYS=30*86400000,CHOOSE_STALE=60000;
const tag=s=>{let a=0xdeadbeef,b=0x41c6ce57;for(let i=0;i<s.length;i++){const c=s.charCodeAt(i);a=Math.imul(a^c,2654435761);b=Math.imul(b^c,1597334677);}
 a=Math.imul(a^a>>>16,2246822507)^Math.imul(b^b>>>13,3266489909);b=Math.imul(b^b>>>16,2246822507)^Math.imul(a^a>>>13,3266489909);return (b>>>0).toString(36)+(a>>>0).toString(36);};
export const chooseStore={
 forget(store=globalThis.localStorage){inflight.clear();try{store.removeItem(CHOOSE_KEY);}catch{/* blocked storage */}},
 all(store){
  try{return Object.entries(JSON.parse(store.getItem(CHOOSE_KEY))||{}).filter(([,r])=>r&&Number.isSafeInteger(r.time)&&r.time<=Date.now()&&Date.now()-r.time<CHOOSE_DAYS&&r.picks&&typeof r.picks==='object');}catch{return [];}
 },
 read(store,key,questions){
  const r=this.all(store).find(([k])=>k===tag(key))?.[1];if(!r)return {};
  const status=r.status==='sent'||(r.status==='pending'&&Date.now()-r.time<CHOOSE_STALE)?{status:r.status}:{};
  return {...status,answers:questions.map(q=>{const had=r.picks[tag(q.label)];return [q.label,Array.isArray(had)?q.options.filter(o=>had.includes(tag(o))):[]];})};
 },
 write(store,key,state){
  const row={time:Date.now(),...(state.status?{status:state.status}:{}),picks:Object.fromEntries((state.answers||[]).map(([q,options])=>[tag(q),options.map(tag)]))};
  try{store.setItem(CHOOSE_KEY,JSON.stringify(Object.fromEntries([...this.all(store).filter(([k])=>k!==tag(key)),[tag(key),row]].sort(([,a],[,b])=>a.time-b.time).slice(-200))));}catch{/* private-mode storage may be unavailable */}
 },
};
/** Hold (or right-click) puts the words into the message box instead. → "this click only ends a hold". */
function hold(b,draft){
 let held=false,timer=0,start=0;
 const cancel=()=>{clearTimeout(timer);timer=0;}, go=()=>{held=true;draft();};
 b.addEventListener('pointerdown',e=>{if(e.button!==0||b.disabled)return;held=false;start=Date.now();cancel();timer=setTimeout(go,600);});
 for(const event of ['pointerup','pointercancel','pointerleave'])b.addEventListener(event,cancel);
 b.addEventListener('contextmenu',e=>{e.preventDefault();cancel();if(!held)go();});
 return ()=>{cancel();const was=held||(start&&Date.now()-start>=600);if(was)held=false;return was;};
}
const cardUI=new WeakMap();
let cards=0, typing=null;           // typing: the field with the keyboard, given back when a repaint replaces the card
/** A form or a chooser. Fields, checks and drafts are those of forms.js; what was submitted comes from the reply's own page
 *  (`state`, relay.cardState), so it is the same after a reload and on every phone. */
function answerCard(v,doc,box){
 const form=v.component==='form', spec=cardSpec(v), qs=questions(spec), id=++cards, touched=new Set();
 box.classList.add(form?'rc-form':'rc-choose');
 const body=el(doc,'div',undefined,'rc-fields'), said=el(doc,'dl',undefined,'rc-said'), submit=el(doc,'button',t('components.submit'),'rc-submit');
 const status=el(doc,'p',undefined,'rc-note rc-choose-status');
 status.setAttribute('role','status');submit.type='button';
 box.append(body,said,submit,status);
 let key=null, n=0, on=false, st={answers:{}}, own, picks=[], problem=false, tried=false, timer=0, watched=null;
 const store=()=>{try{return doc.defaultView.localStorage;}catch{return null;}};
 const read=()=>chooseStore.read(store(),key,v.questions);
 function keep(){
  if(!key)return;
  if(!form)return chooseStore.write(store(),key,{status:own,answers:qs.map(q=>[q.label,[].concat(st.answers[q.id]??[])])});
  st.at=Date.now();const k=key;clearTimeout(timer);timer=setTimeout(()=>cardFields.save(k),own?0:300);
 }
 function load(){
  if(form){
   st=key?cardFields.state(key,spec,()=>{build();paint();}):{answers:Object.fromEntries(qs.filter(q=>'default' in q).map(q=>[q.id,q.default]))};
   own=st.own;return;
  }
  const had=key?read():{};own=had.status;st={answers:{}};
  (had.answers||[]).forEach(([,xs],i)=>{if(xs.length)st.answers[qs[i].id]=qs[i].type==='single'?xs[0]:xs;});
  if(had.answers&&!own)keep();      // a removed question or option stays removed even if a later revision reintroduces it
 }
 const live=()=>ctx.get(box)?.state?.(spec.title,n);
 function now(){                    // open | saved | sending | sent
  const l=live();
  if(l&&l.s!=='open')return l.s;
  if(inflight.has(key))return 'sending';
  if(l)return 'open';
  return own==='sent'?'sent':own==='pending'&&!ctx.get(box)?.state?'sending':'open';
 }
 function changed(q){touched.add(q);problem=false;keep();paint();}
 function options(q){
  const many=q.type==='multi', set=el(doc,'fieldset',undefined,'rc-question fq'), legend=el(doc,'legend',q.label), row=el(doc,'div',undefined,'rc-options');
  set.dataset.q=q.id;set.dataset.type=q.type;
  if(!many||!form)legend.append(' ',el(doc,'small',t(many?'components.multi':'components.single')));
  if(form&&!many&&!q.required)legend.append(' ',el(doc,'small',t('components.optional')));
  for(const {value,label:words} of q.options){
   const label=el(doc,'label',undefined,'rc-option'),input=el(doc,'input');
   input.type=many?'checkbox':'radio';input.name=`rc-choice-${id}-${q.id}`;
   const put=x=>{if(empty(x))delete st.answers[q.id];else st.answers[q.id]=x;changed(q.id);};
   input.addEventListener('change',()=>{
    if(!on||now()!=='open')return paint();
    const had=st.answers[q.id]||[];
    put(many?q.options.map(o=>o.value).filter(o=>o===value?input.checked:had.includes(o)):value);
   });
   if(!many&&!q.required)input.addEventListener('click',()=>{if(st.answers[q.id]===value)put();});      // an optional choice can be taken back
   label.append(input,el(doc,'span',words));row.append(label);picks.push([q,value,input]);
  }
  set.append(legend,row,el(doc,'div',undefined,'ferr'));
  return set;
 }
 function build(){
  picks=[];
  body.replaceChildren(...qs.map(q=>q.options?options(q):cardFields.question(q,st,changed,{card:true,fid:'rc'+id},0)));
  if(typing&&typing.key===key&&!typing.node.isConnected){
   const f=body.querySelector(`[data-q="${typing.q}"] .fin`), {selectionStart:a,selectionEnd:b}=typing.node;
   f?.focus({preventScroll:true});if(f&&a!=null)f.setSelectionRange(a,b);
  }
 }
 body.addEventListener('focusin',e=>{typing=key&&e.target.matches('.fin')?{key,q:e.target.closest('[data-q]').dataset.q,node:e.target}:null;});
 body.addEventListener('focusout',e=>{if(e.target.isConnected&&doc.hasFocus())typing=null;});
 function paint(){
  const s=now(), l=live(), locked=s!=='open', res=check(spec,l?.answers||st.answers);
  const rows=l?.rows||l?.text&&rowsOf(spec,l.text)||cardRows(v,spec,res.clean), miss=Object.values(res.errs).filter(e=>e.k==='form.err.required').length;
  if(form&&locked)said.replaceChildren(...rows.map(([a,b])=>{const r=el(doc,'div');r.append(el(doc,'dt',a),el(doc,'dd',b));return r;}));
  body.hidden=submit.hidden=form&&locked;said.hidden=!(form&&locked);
  for(const [q,value,input] of picks){
   const has=l?.rows?.find(r=>r[0]===q.label.trim())?.[1], a=has===undefined?(l?.answers||st.answers)[q.id]:has===value||q.type==='single'?has:has.split('、');
   input.checked=Array.isArray(a)?a.includes(value):a===value;
  }
  for(const f of body.querySelectorAll('input,textarea'))f.disabled=!on||locked;
  submit.disabled=!on||locked||(!form&&res.why!=='ok');
  if(form)cardFields.paintErrs(body,on&&!locked?res.errs:{},tried||touched);
  status.classList.toggle('rc-done',form&&s==='sent');
  status.textContent=s==='sent'?(form?t('components.submittedForm'):t('components.submitted',{message:cardSay(spec,rows)})):s==='saved'?t('components.saved'):!on?''
   :s==='sending'?t('components.sending'):problem?t('components.sendFailed'):tried&&res.why!=='ok'?(miss?t('form.missing',{n:miss}):t('form.fix')):form?'':t('components.chooseHint');
 }
 const drafted=form&&hold(submit,()=>{const c=ctx.get(box);if(c?.on)c.draft(cardSay(spec,cardRows(v,spec,check(spec,st.answers).clean)));});
 submit.addEventListener('click',e=>{
  e.stopPropagation();
  const c=ctx.get(box);if(drafted&&drafted()||!e.isTrusted||!c?.on||!on||submit.disabled||now()!=='open')return;
  if(!form){                        // another tab of this phone may have sent it
   const s=read().status;
   if(s==='sent'&&!live()||s==='pending'&&!c.state){load();paint();return;}
  }
  const {why,clean}=check(spec,st.answers), k=key;
  if(why!=='ok'){tried=true;paint();body.querySelector('.bad :is(input,textarea)')?.focus();return;}
  const settle=s=>{own=s;if(form)st.own=s;};
  // Registered before the transport can cause a repaint.
  const done=Promise.resolve().then(()=>c.say(cardSay(spec,cardRows(v,spec,clean)),{title:spec.title,n,answers:clean})).then(Boolean,()=>false).then(ok=>{
   if(inflight.get(k)!==done)return ok;                  // unpaired meanwhile
   inflight.delete(k);settle(ok?'sent':undefined);
   if(key===k){keep();problem=!ok;paint();}
   return ok;
  });
  inflight.set(k,done);watched=done;settle('pending');problem=false;keep();paint();
 });
 cardUI.set(box,{title:spec.title,paint,bind(enabled,k,seen){
  n=seen;
  if(k!==key){
   key=k;problem=tried=false;touched.clear();load();build();
   if(!form&&own==='pending'&&!inflight.has(k))setTimeout(()=>{if(key===k&&!inflight.has(k)){load();paint();}},CHOOSE_STALE);
  }
  on=enabled;
  const going=key&&inflight.get(key);
  if(going&&watched!==going){watched=going;going.then(ok=>{if(key===k){load();problem=!ok;paint();}});}
  paint();
 }});
 load();build();paint();
}

export function renderComponent(v,doc){
 if(RENDERERS[v.component]!==v.component)throw new Error('unregistered renderer');
 const box=el(doc,'section',undefined,'reply-component');box.dataset.component=v.component;box.append(el(doc,'h3',v.title));
 const action=(label,text)=>{const b=el(doc,'button',label,'rc-confirm');b.type='button';b.disabled=true;
  const drafted=hold(b,()=>{const c=ctx.get(box);if(c?.on)c.draft(t('components.prefix')+' '+text());});
  b.addEventListener('click',async e=>{e.stopPropagation();if(drafted())return;const c=ctx.get(box);if(!c?.on||box.dataset.sent==='1'||box.dataset.sending==='1')return;box.dataset.sending='1';for(const choice of box.querySelectorAll('.rc-confirm'))choice.disabled=true;try{if(await c.say(text()))box.dataset.sent='1';}finally{delete box.dataset.sending;if(ctx.get(box)===c&&c.on&&box.dataset.sent!=='1')for(const choice of box.querySelectorAll('.rc-confirm'))choice.disabled=false;}});return b;};
 if(v.component==='flowchart'||v.component==='chart'){
  box.append(graph(v,doc));
  if(v.component==='flowchart'){const nodes=el(doc,'ul');for(const n of v.nodes)nodes.append(el(doc,'li',n.label));box.append(nodes);}
  const list=el(doc,'ul');
  for(const x of v.component==='chart'?v.items:v.edges){const a=v.component==='chart'?`${x.label}: ${x.value}`:`${v.nodes.find(n=>n.id===x.from).label} → ${v.nodes.find(n=>n.id===x.to).label}`;list.append(el(doc,'li',a));}box.append(list);
 }else if(v.component==='steps'){
  const list=el(doc,'ol',undefined,'rc-steps');for(const x of v.items){
   const li=el(doc,'li',undefined,'rc-step');li.dataset.status=x.status;li.append(el(doc,'span',x.label),' ',el(doc,'small',t('components.'+x.status)));
   if(x.status==='active')li.setAttribute('aria-current','step');
   if(x.note)li.append(el(doc,'div',x.note,'rc-step-note'));
   list.append(li);
  }box.append(list);
 }else if(v.component==='choose'||v.component==='form'){
  answerCard(v,doc,box);
 }else if(v.component==='confirm'){
  box.append(el(doc,'p',v.message));for(const choice of v.choices)box.append(action(choice,()=>`${v.title}: ${choice}`));
  box.append(el(doc,'p',t('components.confirmHint'),'rc-note'));
 }
 return box;
}
/** What a block that can not be drawn still says: its titles, labels and options, never its JSON (host reply_cards.salvage). */
export function salvage(src){
 const out=[], zh=globalThis.AJLang?.get?.()!=='en', word=/"(?:title|message|label|note|question|text|options|choices)"\s*:\s*(?:"((?:[^"\\]|\\.)*)"|\[([^\]]*)\]?)/g;
 const plain=s=>{try{return JSON.parse(`"${s}"`);}catch{return s.replace(/\\./g,' ');}};
 for(const [,s,many] of String(src).slice(0,4*contract.maxChars).matchAll(word)){
  const xs=(s!==undefined?[s]:[...many.matchAll(/"((?:[^"\\]|\\.)*)"/g)].slice(0,12).map(m=>m[1])).map(x=>plain(x).replace(/\s+/g,' ').trim()).filter(Boolean).join(zh?'、':', ');
  if(!xs)continue;
  if(s===undefined&&out.length)out[out.length-1]+=(zh?'：':': ')+xs;else out.push(xs);
  if(out.length>=40)break;
 }
 return out.join('\n')||t('components.broken');
}
export function upgradeComponents(root){
 const marks=[...root.querySelectorAll('pre[data-lang="agentj"]')];
 let count=root.querySelectorAll('.reply-component').length;
 for(const pre of marks){const wrap=pre.closest('.codeblock');if(!wrap||wrap.closest('blockquote')&&wrap.closest('blockquote')!==root)continue;
  const src=pre.querySelector('code')?.textContent||'', v=count<contract.maxComponents&&parseComponent(src);
  let box;try{box=v&&renderComponent(v,root.ownerDocument);count+=box?1:0;}catch{/* the next block still renders */}
  wrap.replaceWith(box||el(root.ownerDocument,'p',salvage(src),'rc-plain'));
 }
}
/** The state of the cards on screen may have changed: the outbox, the connection, the reply's page. */
export const repaintCards=root=>{for(const box of root.querySelectorAll('.reply-component'))cardUI.get(box)?.paint();};
/** cardSay(words, {title, n, answers}) → sent?; cardState(title, n) → {s: open | saved | sending | sent, rows, answers} or null. */
export function wireComponents(root,on,draft,say,scope,cardSay=say,cardState=null){
 const occurrences=new Map();let asks=0;
 for(const box of root.querySelectorAll('.reply-component')){
  const inQuote=box.parentElement?.closest('blockquote');
  const enabled=!!on&&(!inQuote||inQuote===root);
  // the n-th card of the reply that asks something: two devices tapping the same one reach the Agent once (§10.2c)
  const g=(!inQuote||inQuote===root)&&/^(confirm|choose|form)$/.test(box.dataset.component)?'c'+asks++:null;
  ctx.set(box,{on:enabled,draft,say:words=>say(words,g)});
  const card=cardUI.get(box);
  if(card){
   const seen=occurrences.get(card.title)||0;occurrences.set(card.title,seen+1);
   const key=enabled&&typeof scope==='string'&&scope?JSON.stringify([scope,card.title,seen]):null;
   ctx.set(box,{on:!!key,draft,say:cardSay,state:cardState});
   card.bind(!!key,key,seen);continue;
  }
  for(const b of box.querySelectorAll('button'))b.disabled=!enabled||(b.classList.contains('rc-confirm')&&box.dataset.sent==='1');
 }
}
