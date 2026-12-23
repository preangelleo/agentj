// P458: the control sheet (public/controls.css) changes how no ordinary control looks, on every surface and in every state.
// No live host, account, command, password or external traffic.
// Self-contained since vr-cloud-red-touch-tail-1222: this used to read the pre-P448 stylesheets from git commit 718b90b57^, which
// is not in this repository's history, so every comparison read an empty stylesheet. P448 is the change that introduced controls.css,
// so the same page with that one sheet off IS the page without P448: each control is sampled twice in the same DOM, sheet off / on.
// Contract in force (controls.css 「P458 #223」 「P565 追加 C 补充」; styles/10-action.css 0322 r2, chairman approval):
//   - ordinary controls: identical in normal / hover / active / focus and focus with either, descendants included;
//   - the sudo card's allow button: one approved pair per state, Lotion / Noir at rest, hover and press, Noir / Lotion while focused, whatever the pointer does;
//   - 「长按批准」 keeps its resting colours under the finger; P457: an empty unread slot is hidden; #225: a hold never selects a control.
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {mkdirSync,writeFileSync} from 'node:fs';
import {generateKeyPairSync} from 'node:crypto';
import {fileURLToPath} from 'node:url';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {contrast} from '../public/js/palette-color.js';
import { guardPlaywright } from './owner-shot-guard.mjs';   // owner shots: placeholder words fail the capture
const pw=guardPlaywright(createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE||'/tmp/aj-webmcp-playwright/node_modules/playwright'));
const out=process.env.P458_OUT||fileURLToPath(new URL('../../../reports/qa/p458',import.meta.url));mkdirSync(out,{recursive:true});
const web=await startWebServer(),fake=await startFakeHost(),B=await pw.chromium.launch({...(process.env.CHROMIUM?{executablePath:process.env.CHROMIUM}:{}),args:['--no-sandbox']});
const NOIR='rgb(44, 43, 38)',LOTION='rgb(250, 249, 245)',STATES=['normal','hover','active','focus','focus+hover','focus+active'];
const PROPS=['backgroundColor','color','opacity','borderColor','borderWidth','boxShadow','transform','outlineColor','outlineStyle','outlineWidth','filter','fill','stroke'];
const CONTROLS='button,[role=button],a,input,textarea,select,[tabindex]:not([tabindex="-1"]),#orb';
const failures=[],results=[];let checks=0;
const ok=(v,msg)=>{if(v)checks++;else failures.push(msg);};
assert.ok(contrast('#2c2b26','#faf9f5')>=4.5,'the approved pair is readable');
try{for(const lang of ['zh','en'])for(const theme of ['light','dark']){
 const key=`390-${lang}-${theme}`,ctx=await B.newContext({viewport:{width:390,height:844},colorScheme:theme,hasTouch:true});
 try{
  await ctx.addInitScript(()=>{Object.defineProperty(navigator,'standalone',{get:()=>true});window.Audio=undefined;for(const k of ['play','pause','load'])HTMLMediaElement.prototype[k]=function(){return k==='play'?Promise.resolve():undefined};});
  const p=await ctx.newPage();p.setDefaultTimeout(60000);
  await p.route('**/*',route=>['127.0.0.1','localhost'].includes(new URL(route.request().url()).hostname)?route.continue():route.abort());
  fake.reset();fake.st.caps=['wf1','jcards1'];fake.setUp(true);fake.st.prefs={appearance:{language:lang,theme}};
  await p.goto(fake.newPairing(web.url+'?lang='+lang));await p.waitForFunction(()=>window.__ajState==='awaiting-approval');await fake.approve();await p.waitForFunction(()=>window.__ajState==='ready');
  await p.evaluate(()=>{document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click();
   const s=document.createElement('style');s.textContent='*,*::before,*::after{animation:none!important;transition:none!important;caret-color:transparent!important}';document.head.append(s);
   window.__p458=document.querySelector('link[rel=stylesheet][href^="controls.css"]').sheet;});
  await p.waitForFunction(theme=>document.documentElement.dataset.theme===theme,theme);
  await fake.addTurn({k:'phone',dev:'iphone',text:lang==='zh'?'帮我看一下这段代码':'Please check this code'},'Selectable message.\n\n```text\ncopy this code\n```');
  await p.waitForFunction(()=>document.getElementById('words').textContent.includes('Selectable')&&!!document.querySelector('#words pre'));
  // idle, with one background robot: since #579 the working state hides most of the chat's tools
  await fake.send({t:'status',s:'idle',agent:'claude',name:'Agent J'});
  await fake.send({t:'busy',by:'Agent J',load:0.6,tasks:[{id:'photos',who:'Mia',kind:'temp',label:lang==='zh'?'整理本周照片':'Sort this week’s photos',c:1,since:Math.floor(Date.now()/1000)}]});
  await p.waitForFunction(()=>document.body.dataset.status==='idle'&&!document.getElementById('busyDots').hidden);
  await p.evaluate(()=>{document.getElementById('om').dataset.unread='1';document.getElementById('omUnread').dataset.n='2';document.getElementById('omUnreadN').textContent='2';document.getElementById('omUnread').setAttribute('aria-disabled','false');document.getElementById('mailBtn').hidden=false;document.getElementById('cardPlus').hidden=false;});
  const cdp=await ctx.newCDPSession(p);await cdp.send('DOM.enable');await cdp.send('CSS.enable');
  // every control of the surface in one state: the same frame's computed looks with controls.css off and on (no reload between)
  const sample=ids=>p.evaluate(({ids,props})=>{const es=ids.map(id=>document.querySelector(`[data-p458="${id}"]`));
   const read=()=>es.map(e=>e&&[e,...e.querySelectorAll('*')].map(n=>{const s=getComputedStyle(n);return props.map(k=>s[k]);}));
   window.__p458.disabled=true;const off=read();window.__p458.disabled=false;const on=read();
   return es.map((e,i)=>e&&{same:JSON.stringify(off[i])===JSON.stringify(on[i]),off:off[i][0],on:on[i][0],bg:on[i][0][0],fg:on[i][0][1],n:on[i].length});},{ids,props:PROPS});
  const audit=async(surface,scope,least,must=[])=>{
   const items=await p.evaluate(({CONTROLS,scope})=>{document.activeElement?.blur();let n=0;const root=scope?document.querySelector(scope):document;
    return [...root.querySelectorAll(CONTROLS)].filter(e=>e.getClientRects().length&&!e.closest('[hidden]')&&getComputedStyle(e).visibility!=='hidden')
     .map(e=>{e.dataset.p458=String(n);return {n:String(n++),id:e.id,sudo:e.matches('#elev-allow'),hold:e.matches('.apprallow')};});},{CONTROLS,scope});
   ok(items.length>=least&&must.every(id=>items.some(i=>i.id===id)),`${key} ${surface}: the controls are on screen (${items.length}) ${items.map(i=>i.id)}`);
   await p.screenshot({path:`${out}/${key}-${surface}.png`,animations:'disabled'});
   const {root}=await cdp.send('DOM.getDocument');const nodes=[],rest=[];
   for(const item of items)nodes.push((await cdp.send('DOM.querySelector',{nodeId:root.nodeId,selector:`[data-p458="${item.n}"]`})).nodeId);
   const force=forcedPseudoClasses=>Promise.all(nodes.map(nodeId=>cdp.send('CSS.forcePseudoState',{nodeId,forcedPseudoClasses})));
   for(const s of STATES){
    await force({normal:[],hover:['hover'],active:['active','hover'],focus:['focus','focus-visible'],'focus+hover':['focus','focus-visible','hover'],'focus+active':['focus','focus-visible','hover','active']}[s]);
    const looks=await sample(items.map(i=>i.n));
    for(const [i,item]of items.entries()){
     const v=looks[i],name=`${key} ${surface} #${item.id||item.n} ${s}`;
     if(!v){ok(false,name+' left the page');continue;}
     if(s==='normal')rest[i]=v;
     if(item.sudo){const focused=s.startsWith('focus'),want=focused?[NOIR,LOTION]:[LOTION,NOIR];ok(v.bg===want[0]&&v.fg===want[1],`${name}: pair ${v.bg} / ${v.fg}`);
      ok(v.same===!focused,`${name}: controls.css decides the focus pair, and only that`);}   // also proves the off / on comparison sees a rule
     else ok(v.same,`${name}: controls.css changed it ${JSON.stringify(v.off)} → ${JSON.stringify(v.on)}`);
     if(item.hold)ok(v.bg===rest[i].bg&&v.fg===rest[i].fg,`${name}: 长按批准 changed colour`);
     results.push({key,surface,id:item.id||item.n,state:s,nodes:v.n});
    }
   }
   await force([]);
   await p.evaluate(()=>document.querySelectorAll('[data-p458]').forEach(e=>delete e.dataset.p458));
   console.log(`checked ${key} ${surface}: ${items.length} controls`);
  };
  await audit('chat',null,12,['slashBtn','webReportBtn','tDoc','tPhoto','setBtn','omUnread','busyDots']);
  for(const sel of ['#input','#words p','#words pre'])ok(await p.locator(sel).first().evaluate(e=>getComputedStyle(e).userSelect)!=='none',`${key} ${sel} selectable`);
  await p.evaluate(()=>import('./js/settings.js').then(m=>m.open()));await p.waitForFunction(()=>!document.getElementById('settings').hidden);await audit('settings','#settings',10);
  await p.evaluate(()=>import('./js/settings.js').then(m=>m.close()));await p.waitForFunction(()=>document.getElementById('settings').hidden);
  await p.evaluate(()=>import('./js/busy.js').then(m=>m.open()));await p.waitForFunction(()=>!document.getElementById('busyDlg').hidden);await audit('busy','#busyDlg',1,['busyClose']);
  await p.evaluate(()=>document.getElementById('busyClose').click());await p.waitForFunction(()=>document.getElementById('busyDlg').hidden);
  const epk=generateKeyPairSync('x25519').publicKey.export({format:'jwk'}).x;
  await fake.send({t:'elev',id:'a'.repeat(32),kind:'sudo',n:'b'.repeat(32),epk,ttl:600,tries:3,cmd:'systemctl status backup',why:lang==='zh'?'查看备份状态':'Check backup',effect:lang==='zh'?'只读取状态':'Read status'});
  await p.waitForFunction(()=>document.getElementById('elev-allow')?.getClientRects().length>0);await audit('sudo','#elev-form',2,['elev-allow']);
  await p.evaluate(()=>import('./js/elevate.js').then(m=>m.done({id:'a'.repeat(32),result:'denied'})));await p.waitForFunction(()=>!document.getElementById('elev-allow')?.getClientRects().length);
  await fake.ask({id:'c'.repeat(32),tool:'Bash',summary:'ls ~/Documents',ttl:600,cat:['read']});await p.waitForFunction(()=>document.body.dataset.sheet==='1'&&document.getElementById('apprAllow').getClientRects().length>0);await audit('permission','#sheet',2,['apprAllow']);
  await fake.askDone('c'.repeat(32),'deny');await p.waitForFunction(()=>document.body.dataset.sheet!=='1');
  // P457: the unread slot keeps its place and nothing to press
  await p.evaluate(()=>{document.getElementById('om').dataset.unread='0';});
  ok(await p.locator('#omUnread').evaluate(e=>{const s=getComputedStyle(e);return s.visibility==='hidden'&&s.pointerEvents==='none';}),`${key} empty unread hidden`);
  // #225 real trusted touch hold: 710 ms is the hold itself, past the 500 ms long press
  for(const id of ['webReportBtn','tDoc','tPhoto','slashBtn']){
   const loc=p.locator('#'+id);await loc.scrollIntoViewIfNeeded();const r=await loc.boundingBox();
   ok(await loc.evaluate(e=>getComputedStyle(e).userSelect)==='none',`${key} ${id} selection CSS`);
   await p.evaluate(()=>getSelection().removeAllRanges());
   await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x:r.x+r.width/2,y:r.y+r.height/2}]});await p.waitForTimeout(710);
   ok(await p.evaluate(()=>String(getSelection()))==='',`${key} ${id} native hold selected`);
   await cdp.send('Input.dispatchTouchEvent',{type:'touchCancel',touchPoints:[]});await p.keyboard.press('Escape');
  }
 }finally{await ctx.close();}
}}finally{await B.close();await fake.stop();await web.stop();}
writeFileSync(`${out}/results.json`,JSON.stringify({method:'same page, controls.css off / on; animations and transitions off; forced pseudo states',physical:false,checks,results,failures},null,2)+'\n');
console.log(`P458: ${checks} checks passed, ${failures.length} failed (${results.length} control states)`);assert.deepEqual(failures.slice(0,20),[]);
