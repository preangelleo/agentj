import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

globalThis.window ??= {};
const {parseComponent,contract,chooseStore}=await import('../public/js/components.js');
const {RelayMD}=await import('../public/js/md.js');
const choice=()=>({component:'choose',title:'制作偏好',questions:[
  {label:'版式',type:'single',options:['横版','竖版','方形']},
  {label:'素材',type:'multi',options:['照片','图表','图标']},
]});
const parse=value=>parseComponent(JSON.stringify(value));
test('choose registry and renderer accept native radio and checkbox question schemas',()=>{
  assert.ok(contract.components.some(c=>c.name==='choose'));
  assert.deepEqual(parse(choice()),choice());
});
test('duplicate question/option, invisible input, command-like title and malformed types are rejected',()=>{
  for (const mutate of [
    c=>{c.questions.push(structuredClone(c.questions[0]))},
    c=>{c.questions[0].options=['横版',' 横版 ']},
    c=>{c.questions[0].options=['é','e\u0301']},
    c=>{c.questions[0].label+='\u200b'},
    c=>{c.title='/stop'},
    c=>{c.title='！run'},
    c=>{c.title+='\nother line'},
    c=>{c.questions[0].type='open'},
    c=>{c.questions[0].value=true},
  ]) {const c=choice();mutate(c);assert.equal(parse(c),null,JSON.stringify(c));}
});
test('choose exact limits, no extra keys, confirm cap reused',()=>{
  const spec=kind=>contract.components.find(x=>x.name===kind).schema;
  assert.equal(spec('choose').properties.title.maxLength,spec('confirm').properties.title.maxLength);
  for (const mutate of [
    c=>{c.questions=[]},
    c=>{c.questions=Array.from({length:6},(_,i)=>({label:'Q'+i,type:'single',options:['a','b']}))},
    c=>{c.questions[0].options=['only']},
    c=>{c.questions[0].options=Array.from({length:13},(_,i)=>'O'+i)},
    c=>{c.title='x'.repeat(spec('confirm').properties.title.maxLength+1)},
    c=>{c.command='x'},
  ]) {const c=choice();mutate(c);assert.equal(parse(c),null,JSON.stringify(c));}
});
test('steps accepts waiting, failure and bounded notes, preserving the legacy three states',()=>{
  const legacy={component:'steps',title:'工作',items:['done','active','pending'].map(status=>({label:status,status}))};
  assert.deepEqual(parse(legacy),legacy);
  const full={...legacy,items:[...legacy.items,{label:'等授权',status:'waiting',note:'请看现有审批入口'},
    {label:'复核',status:'failed',note:'x'.repeat(120)}]};
  assert.deepEqual(parse(full),full);
  full.items.at(-1).note+='x';assert.equal(parse(full),null);
});
test('known legacy fenced syntax stays visible on completion; only unfinished choose is a placeholder',()=>{
  const fence='\x60\x60\x60agentj\n', bad=fence+'{"title":"S","component":"choose","questions":';
  assert.match(JSON.stringify(RelayMD.parse(bad,undefined,true)),/rc-choose-preparing|choosePreparing|choosePending|componentpending|choose-pending/i);
  assert.match(JSON.stringify(RelayMD.parse(bad+'\n\x60\x60\x60',undefined,false)),/questions/);
  const old=fence+'{"component":"confirm"';
  assert.match(JSON.stringify(RelayMD.parse(old,undefined,true)),/confirm/);
});
test('both language dictionaries carry all chooser and note states with matching interpolation',()=>{
  const keys=['submit','submitted','sending','sendFailed','waiting','failed','choosePreparing'];
  for(const lang of ['zh','en']){
    const d=JSON.parse(readFileSync(new URL('../i18n/web.'+lang+'.json',import.meta.url),'utf8')).components;
    for(const k of keys)assert.equal(typeof d[k],'string',lang+' '+k);
    assert.match(d.submitted,/\{message\}/);
  }
});

const shelf=()=>{const m=new Map();return {m,getItem:k=>m.get(k)??null,setItem:(k,v)=>m.set(k,v),removeItem:k=>m.delete(k)};};
test('security review 2: this phone keeps no word of a chooser, forgets it on unpair, by age and by count',t=>{
  const s=shelf(),q=choice().questions,key=JSON.stringify(['host:1','制作偏好',0]),answers=[['版式',['竖版']],['素材',['照片','图标']]];
  chooseStore.write(s,key,{status:'sent',answers});
  const raw=[...s.m].flat().join('\n');
  for(const word of ['制作偏好','host:1','版式','素材','竖版','照片','图标'])assert.ok(!raw.includes(word),word);
  assert.deepEqual(chooseStore.read(s,key,q),{status:'sent',answers});
  assert.deepEqual(chooseStore.read(s,key+'x',q),{},'another card');
  q[1].options=['图标','视频'];
  assert.deepEqual(chooseStore.read(s,key,q).answers[1],['素材',['图标']],'only options still there come back');
  for(let i=0;i<230;i++)chooseStore.write(s,'k'+i,{answers});
  assert.equal(chooseStore.all(s).length,200);
  t.mock.timers.enable({apis:['Date'],now:Date.now()+31*86400000});
  assert.deepEqual(chooseStore.read(s,'k229',q),{},'31 days later');
  chooseStore.write(s,'k0',{answers});chooseStore.forget(s);
  assert.equal(s.m.size,0);
  for(const bad of ['{','null','[1]','{"a":1}']){s.setItem('aj.choose.v2',bad);assert.deepEqual(chooseStore.read(s,key,q),{},bad);}
  assert.deepEqual(chooseStore.read(null,key,q),{},'blocked storage');
});
test('a send cut off by a reload locks the card for a minute, never for good',t=>{
  const s=shelf(),q=choice().questions,answers=[['版式',['竖版']],['素材',['照片']]];
  chooseStore.write(s,'k',{status:'pending',answers});
  assert.equal(chooseStore.read(s,'k',q).status,'pending');
  t.mock.timers.enable({apis:['Date'],now:Date.now()+61000});
  assert.deepEqual(chooseStore.read(s,'k',q),{answers});
});
test('unpair forgets choosers and settings buttons with everything else',()=>{
  const relay=readFileSync(new URL('../public/js/relay.js',import.meta.url),'utf8');
  assert.match(relay,/export function forgetLocal\(\)\{[^}]*forgetActions\(\); chooseStore\.forget\(\);/);
});
