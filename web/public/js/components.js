// Inline components: bounded data → native DOM. No HTML parser, URL fetch, evaluator or tool callback.
import contract, {RENDERERS} from './components.gen.js';
import {t} from './t.js';
import {SVG} from './icons.js';
import {RelayMD} from './md.js';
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
  if(v.component==='choose'){
   const key=s=>s.trim().normalize('NFC');
   const oneLine=s=>!!key(s)&&!/[\r\n\t\u2028\u2029]/.test(s);
   const distinct=xs=>xs.every(oneLine)&&new Set(xs.map(key)).size===xs.length;
   if(!oneLine(v.title)||/^[\/／!！]/.test(v.title.trim())||!distinct(v.questions.map(q=>q.label))||!v.questions.every(q=>distinct(q.options)))return null;
  }
  if(v.component==='flowchart'){
   const ids=new Set(v.nodes.map(n=>n.id));
   if(ids.size!==v.nodes.length||!v.edges.every(e=>ids.has(e.from)&&ids.has(e.to)))return null;
  }
  if(v.component==='form'){
   if(new Set(v.fields.map(f=>f.id)).size!==v.fields.length)return null;
   if(v.fields.some(f=>!/^[a-z][a-z0-9_-]{0,23}$/.test(f.id)||/password|passphrase|secret|token|credential|api.?key|private.?key|密码|密钥|口令|验证码|私钥/i.test(f.id+' '+f.label)||(f.type==='select'?!f.options:f.options)))return null;
  }
  return v;
 }catch{return null;}
}
/** What a voice reads of a chooser (questions, options) or a step card (steps, states); '' for anything else. */
export function speakComponent(src){
 const v=parseComponent(src), zh=globalThis.AJLang?.get?.()!=='en', colon=zh?'：':': ', end=zh?'。':'. ';
 if(v?.component==='choose')return [v.title,...v.questions.map(q=>q.label+' '+t(q.type==='single'?'components.single':'components.multi')+colon+q.options.join(zh?'、':', ')+end)].join('\n');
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
const chooseInflight=new Map();
const CHOOSE_KEY='aj.choose.v2',CHOOSE_DAYS=30*86400000,CHOOSE_STALE=60000;
const tag=s=>{let a=0xdeadbeef,b=0x41c6ce57;for(let i=0;i<s.length;i++){const c=s.charCodeAt(i);a=Math.imul(a^c,2654435761);b=Math.imul(b^c,1597334677);}
 a=Math.imul(a^a>>>16,2246822507)^Math.imul(b^b>>>13,3266489909);b=Math.imul(b^b>>>16,2246822507)^Math.imul(a^a>>>13,3266489909);return (b>>>0).toString(36)+(a>>>0).toString(36);};
export const chooseStore={
 forget(store=globalThis.localStorage){chooseInflight.clear();try{store.removeItem(CHOOSE_KEY);}catch{/* blocked storage */}},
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
const chooseUI=new WeakMap();
let chooseGroup=0;
function chooseCard(v,doc,box){
 box.classList.add('rc-choose');
 const fields=[], submit=el(doc,'button',t('components.submit'),'rc-submit');
 const status=el(doc,'p',undefined,'rc-note rc-choose-status');
 status.setAttribute('role','status');
 submit.type='button';
 let scope=null, on=false, state={}, problem=false, watched=null;
 const window=doc.defaultView;
 const store=()=>{try{return window.localStorage;}catch{return null;}};
 const read=key=>chooseStore.read(store(),key,v.questions);
 const write=()=>{if(scope)chooseStore.write(store(),scope,state);};
 const compose=picked=>v.title+'：'+picked.map(([label,options])=>label+' '+options.join('、')).join('；');
 function apply(){
  for(const {q,inputs} of fields){
   const saved=(Array.isArray(state.answers)?state.answers:[]).find(a=>Array.isArray(a)&&a[0]===q.label)?.[1];
   const values=Array.isArray(saved)?q.options.filter(value=>saved.includes(value)):[];
   const selected=q.type==='single'?values.slice(0,1):values;
   for(const [value,input] of inputs)input.checked=selected.includes(value);
  }
 }
 function paint(){
  const locked=state.status==='pending'||state.status==='sent';
  const complete=fields.every(({inputs})=>inputs.some(([,input])=>input.checked));
  for(const {inputs} of fields)for(const [,input] of inputs)input.disabled=!on||locked;
  submit.disabled=!on||locked||!complete;
  if(on&&state.status==='sent')status.textContent=t('components.submitted',{message:compose(state.answers)});
  else if(on&&state.status==='pending')status.textContent=t('components.sending');
  else if(on&&problem)status.textContent=t('components.sendFailed');
  else status.textContent=on?t('components.chooseHint'):'';
 }
 function answers(){return fields.map(({q,inputs})=>[q.label,inputs.filter(([,input])=>input.checked).map(([value])=>value)]);}
 for(const q of v.questions){
  const question=el(doc,'fieldset',undefined,'rc-question');
  const legend=el(doc,'legend',q.label);legend.append(' ',el(doc,'small',t(q.type==='single'?'components.single':'components.multi')));question.append(legend);
  const options=el(doc,'div',undefined,'rc-options');
  const inputs=[],group='rc-choice-'+(++chooseGroup);
  for(const value of q.options){
   const label=el(doc,'label',undefined,'rc-option'),input=el(doc,'input');
   input.type=q.type==='single'?'radio':'checkbox';input.name=group;
   input.addEventListener('change',()=>{
    if(!on||state.status==='pending'||state.status==='sent'){apply();return;}
    state={answers:answers()};problem=false;write();paint();
   });
   label.append(input,el(doc,'span',value));options.append(label);inputs.push([value,input]);
  }
  fields.push({q,inputs});question.append(options);box.append(question);
 }
 box.append(submit,status);
 function watch(key,promise){
  if(watched===promise)return;
  watched=promise;
  promise.then(result=>{
   if(scope!==key)return;
   problem=result!==true;state=key?read(key):state;apply();paint();
  });
 }
 submit.addEventListener('click',async e=>{
  e.stopPropagation();
  const c=ctx.get(box);if(!e.isTrusted||!c?.on||!on||submit.disabled||state.status==='pending'||state.status==='sent')return;
  const selected=answers();if(selected.some(([,options])=>options.length===0))return;
  const message=compose(selected);
  const key=scope;
  if(key){
   const stored=read(key);
   if(stored.status==='pending'||stored.status==='sent'||chooseInflight.has(key)){state=stored;apply();paint();return;}
  }
  const pending={status:'pending',answers:selected};state=pending;problem=false;write();paint();
  // Register the in-flight send before transport can synchronously cause a repaint.
  const finish=Promise.resolve().then(()=>c.say(message)).then(Boolean,()=>false).then(ok=>{
   const result=ok?{status:'sent',answers:selected}:{answers:selected};
   if(key&&chooseInflight.get(key)===finish){            // not after an unpair
    chooseStore.write(store(),key,result);
    chooseInflight.delete(key);
   }
   if(scope===key){state=result;problem=!ok;apply();paint();}
   return ok;
  });
  if(key)chooseInflight.set(key,finish);
  await finish;
 });
 chooseUI.set(box,{title:v.title,bind(enabled,key){
  if(scope!==key){
   scope=key;state=key?read(key):{};problem=false;apply();
   // A removed question or option stays removed even if a later revision reintroduces it.
   if(key&&state.status!=='sent'&&state.status!=='pending'&&Array.isArray(state.answers)){
    state={answers:answers()};write();
   }
   if(state.status==='pending'&&!chooseInflight.has(key))setTimeout(()=>{if(scope===key&&!chooseInflight.has(key)){state=read(key);apply();paint();}},CHOOSE_STALE);
  }
  on=enabled;
  if(key&&chooseInflight.has(key)){state.status='pending';watch(key,chooseInflight.get(key));}
  paint();
 }});
 paint();
}

export function renderComponent(v,doc){
 if(RENDERERS[v.component]!==v.component)throw new Error('unregistered renderer');
 const box=el(doc,'section',undefined,'reply-component');box.dataset.component=v.component;box.append(el(doc,'h3',v.title));
 const action=(label,text,send=false)=>{const b=el(doc,'button',label,send?'rc-confirm':'rc-draft');b.type='button';b.disabled=true;
  if(send){
   let held=false,timer=0,start=0;
   const cancel=()=>{clearTimeout(timer);timer=0;};
   b.addEventListener('pointerdown',e=>{if(e.button!==0||b.disabled)return;held=false;start=Date.now();cancel();timer=setTimeout(()=>{timer=0;held=true;const c=ctx.get(box);if(c?.on)c.draft(t('components.prefix')+' '+text());},600);});
   for(const event of ['pointerup','pointercancel','pointerleave'])b.addEventListener(event,cancel);
   b.addEventListener('contextmenu',e=>{e.preventDefault();cancel();if(held)return;held=true;const c=ctx.get(box);if(c?.on)c.draft(t('components.prefix')+' '+text());});
   b.addEventListener('click',async e=>{e.stopPropagation();cancel();if(held||(start&&Date.now()-start>=600)){held=false;return;}const c=ctx.get(box);if(!c?.on||box.dataset.sent==='1'||box.dataset.sending==='1')return;box.dataset.sending='1';for(const choice of box.querySelectorAll('.rc-confirm'))choice.disabled=true;try{if(await c.say(text()))box.dataset.sent='1';}finally{delete box.dataset.sending;if(ctx.get(box)===c&&c.on&&box.dataset.sent!=='1')for(const choice of box.querySelectorAll('.rc-confirm'))choice.disabled=false;}});
  }else b.addEventListener('click',e=>{e.stopPropagation();const c=ctx.get(box);if(c?.on)c.draft(t('components.prefix')+' '+text());});return b;};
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
 }else if(v.component==='choose'){
  chooseCard(v,doc,box);
 }else if(v.component==='confirm'){
  box.append(el(doc,'p',v.message));for(const choice of v.choices)box.append(action(choice,()=>`${v.title}: ${choice}`,true));
 }else if(v.component==='form'){
  const fields=[];
  for(const f of v.fields){const label=el(doc,'label',f.label),input=el(doc,f.type==='select'?'select':'input');
   if(f.type==='select')for(const option of f.options)input.append(el(doc,'option',option));else{input.type=f.type;input.maxLength=1000;}
   input.disabled=true;fields.push([f,input]);label.append(input);box.append(label);
  }
  box.append(action(t('components.prepare'),()=>v.title+'\n'+fields.map(([f,i])=>f.label+': '+(f.type==='checkbox'?(i.checked?t('components.yes'):t('components.no')):i.value.slice(0,1000))).join('\n')));
 }
 if(v.component==='form'||v.component==='confirm')box.append(el(doc,'p',t(v.component==='confirm'?'components.confirmHint':'components.draftOnly'),'rc-note'));
 return box;
}
export function upgradeComponents(root){
 const marks=[...root.querySelectorAll('pre[data-lang="agentj"]')];
 let count=root.querySelectorAll('.reply-component').length;
 for(const pre of marks){if(count>=contract.maxComponents)break;const wrap=pre.closest('.codeblock');if(!wrap||wrap.closest('blockquote')&&wrap.closest('blockquote')!==root)continue;
  const v=parseComponent(pre.querySelector('code')?.textContent);if(!v)continue;
  try{wrap.replaceWith(renderComponent(v,root.ownerDocument));count++;}catch{/* A failed block keeps its source; the next block still renders. */}
 }
}
export function wireComponents(root,on,draft,say,scope,chooseSay=say){
 const occurrences=new Map();
 for(const box of root.querySelectorAll('.reply-component')){
  const inQuote=box.parentElement?.closest('blockquote');
  const enabled=!!on&&(!inQuote||inQuote===root);
  ctx.set(box,{on:enabled,draft,say});
  const choose=chooseUI.get(box);
  if(choose){
   const seen=occurrences.get(choose.title)||0;occurrences.set(choose.title,seen+1);
   const key=enabled&&typeof scope==='string'&&scope?JSON.stringify([scope,choose.title,seen]):null;
   ctx.set(box,{on:!!key,draft,say:chooseSay});
   choose.bind(!!key,key);continue;
  }
  for(const b of box.querySelectorAll('button,input,select'))b.disabled=!enabled||(b.classList.contains('rc-confirm')&&box.dataset.sent==='1');
 }
}
