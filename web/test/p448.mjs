// P448 #223 / #225 on the real page (local fake host, own headless Chromium from $CHROMIUM, no external traffic).
// This file used to import p458.mjs, which compared every control with the stylesheets of git commit 718b90b57^. That commit is
// not in this repository's history, so every comparison read an empty stylesheet and the two rules below were never judged.
// They are now asserted directly from the contract in force:
//   #223 (ARCHITECTURE ADR-P448; controls.css 「P458 #223: only approval actions change both colours together」 and 「P565 追加 C 补充」):
//        the sudo card's allow button takes a palette pair, never a mix: Lotion / Noir at rest and — since 0322 r2 (app.css 「the same
//        two approved palette pairs」, the grown sheet's `.aj-action--primary:is(:hover,:active)`, which outranks controls.css) — under
//        hover / press; Noir / Lotion on focus (controls.css); 「长按批准」 keeps its resting colours; the
//        global state palette P458 revoked stays revoked — a chat control keeps its resting words colour, readable all the time
//   #225 (control-gestures.js): a hold on a control never selects its label nor opens the browser's menu; the message field,
//        the reply's words and its code stay selectable
// zh / en × light / dark at 390 px. Shots → reports/qa/p448/.
import assert from 'node:assert/strict';
import {mkdirSync,writeFileSync} from 'node:fs';
import {generateKeyPairSync} from 'node:crypto';
import {fileURLToPath} from 'node:url';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch,newPage,navigate,evaluate as ev,waitFor,waitState,shoot,sleep} from './browser.mjs';
const out=fileURLToPath(new URL('../../../reports/qa/p448/',import.meta.url));mkdirSync(out,{recursive:true});
const NOIR='rgb(44, 43, 38)',LOTION='rgb(250, 249, 245)';
const web=await startWebServer({port:0,relayCsp:'ws://127.0.0.1:*'}),fake=await startFakeHost(),B=await launch();
let checks=0;const failures=[];
const ok=(v,label)=>{if(v)checks++;else failures.push(label);};
const LOOK=`(e)=>{const s=getComputedStyle(e);return {bg:s.backgroundColor,fg:s.color,opacity:s.opacity};}`;
try{for(const lang of ['zh','en'])for(const theme of ['light','dark']){
 const key=`390-${lang}-${theme}`;
 fake.reset();fake.setUp(true);fake.st.prefs={appearance:{language:lang,theme},voice:{speak_replies:false,wake_enabled:false}};
 const p=await newPage(B,390,844,theme,{touch:true,allow:[web.url,fake.relay+'/']});
 try{
  await navigate(p,fake.newPairing(web.url+'?lang='+lang));await waitState(p,'awaiting-approval');await fake.approve();await waitState(p,'ready');
  await ev(p,`document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click()`);
  await ev(p,`(()=>{const s=document.createElement('style');s.textContent='*,*::before,*::after{animation:none!important;transition:none!important}';document.head.append(s)})()`);
  await fake.addTurn({k:'phone',dev:'iphone',text:lang==='zh'?'帮我看一下这段代码':'Please check this code'},'Selectable message.\n\n```text\ncopy this code\n```');
  await waitFor(p,`document.getElementById('words').textContent.includes('Selectable')&&!!document.querySelector('#words pre')`);
  await fake.send({t:'status',s:'idle',agent:'claude',name:'Agent J'});
  await waitFor(p,`document.body.dataset.status==='idle'`);
  await p.send('DOM.enable');await p.send('CSS.enable');
  // one control in each state; hover / press are forced on the element itself (a finger leaves no pointer to hover with)
  const look=async(sel,state)=>{
   const {root}=await p.send('DOM.getDocument'),{nodeId}=await p.send('DOM.querySelector',{nodeId:root.nodeId,selector:sel});
   await p.send('CSS.forcePseudoState',{nodeId,forcedPseudoClasses:{normal:[],hover:['hover'],active:['active','hover'],focus:['focus']}[state]});
   const v=await ev(p,`(${LOOK})(document.querySelector(${JSON.stringify(sel)}))`);
   await p.send('CSS.forcePseudoState',{nodeId,forcedPseudoClasses:[]});return v;
  };
  const four=async sel=>{const r={};for(const s of ['normal','hover','active','focus'])r[s]=await look(sel,s);return r;};

  // ---- #223 on the chat: every visible control with an id
  const ids=await ev(p,`[...document.querySelectorAll('button[id],[role=button][id]')].filter(e=>e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden'&&!e.disabled&&e.getAttribute('aria-disabled')!=='true').map(e=>e.id)`);
  ok(ids.length>=10&&['slashBtn','webReportBtn','tDoc','tPhoto','setBtn'].every(i=>ids.includes(i)),`${key} the chat's controls are on screen ${ids}`);
  for(const id of ids){const r=await four('#'+id);for(const s of ['hover','active','focus'])
   ok(r[s].fg===r.normal.fg&&r[s].opacity===r.normal.opacity,`${key} #${id} ${s}: words changed ${JSON.stringify([r.normal,r[s]])}`);}

  // ---- #225: a real touch hold on a control
  for(const [sel,want]of [['#input',true],['#words p',true],['#words pre code',true],['#webReportBtn',false],['#tDoc',false],['#tPhoto',false],['#slashBtn',false]]){
   const r=await ev(p,`(()=>{const e=document.querySelector(${JSON.stringify(sel)}),sel=new Event('selectstart',{bubbles:true,cancelable:true});return {css:getComputedStyle(e).userSelect,start:e.dispatchEvent(sel)};})()`);
   ok((r.css!=='none')===want&&r.start===want,`${key} ${sel} selectable=${want} ${JSON.stringify(r)}`);
  }
  for(const id of ['webReportBtn','tDoc','tPhoto','slashBtn']){
   await ev(p,`(()=>{const e=document.getElementById(${JSON.stringify(id)});e.scrollIntoView({block:'nearest'});getSelection().removeAllRanges();window.__menu=[];
     if(!window.__menuOn){window.__menuOn=1;addEventListener('contextmenu',x=>window.__menu.push(x.defaultPrevented));}})()`);
   const r=await ev(p,`(()=>{const r=document.getElementById(${JSON.stringify(id)}).getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2};})()`);
   await p.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[r]});await sleep(710);   // the hold itself: past the 500 ms long press
   const g=await ev(p,`({text:String(getSelection()),menu:window.__menu})`);
   await p.send('Input.dispatchTouchEvent',{type:'touchCancel',touchPoints:[]});
   ok(g.text===''&&g.menu.every(Boolean),`${key} ${id} hold: ${JSON.stringify(g)}`);
   ok(await ev(p,`!document.getElementById(${JSON.stringify(id)}).dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true}))`),`${key} ${id}: the browser menu is kept away`);
   await p.send('Input.dispatchKeyEvent',{type:'keyDown',key:'Escape',code:'Escape',windowsVirtualKeyCode:27});await p.send('Input.dispatchKeyEvent',{type:'keyUp',key:'Escape',code:'Escape',windowsVirtualKeyCode:27});
  }

  // ---- #223: the sudo card's allow button: one approved pair per state
  const epk=generateKeyPairSync('x25519').publicKey.export({format:'jwk'}).x;
  await fake.send({t:'elev',id:'a'.repeat(32),kind:'sudo',n:'b'.repeat(32),epk,ttl:600,tries:3,cmd:'systemctl status backup',why:'Check backup',effect:'Read status'});
  await waitFor(p,`document.getElementById('elev-allow')?.getClientRects().length>0`);
  // The card first gives focus to this very button (ontop.js: the first control of a new top card) and moves it to the password
  // field 60 ms later (elevate.js render). In between the button rightly wears its focus pair, so its resting pair is read only
  // once the focus has arrived where the card leaves it.
  await waitFor(p,`document.activeElement?.id==='elev-input'`,30000);
  const sudo=await four('#elev-allow');
  for(const s of ['normal','hover','active'])ok(sudo[s].bg===LOTION&&sudo[s].fg===NOIR,`${key} sudo allow ${s} ${JSON.stringify(sudo[s])}`);
  ok(sudo.focus.bg===NOIR&&sudo.focus.fg===LOTION,`${key} sudo allow focus ${JSON.stringify(sudo.focus)}`);
  writeFileSync(out+`${key}-sudo.png`,await shoot(p,''));
  await ev(p,`import('./js/elevate.js').then(m=>m.done({id:'${'a'.repeat(32)}',result:'denied'}))`);
  await waitFor(p,`!document.getElementById('elev-allow')?.getClientRects().length`);

  // ---- #223: 「长按批准」 on an approval card keeps its resting colours
  await fake.ask({id:'c'.repeat(32),tool:'Bash',summary:'ls ~/Documents',ttl:600,cat:['read']});
  await waitFor(p,`document.body.dataset.sheet==='1'&&document.getElementById('apprAllow').getClientRects().length>0`);
  const hold=await four('#apprAllow');
  for(const s of ['hover','active','focus'])ok(hold[s].bg===hold.normal.bg&&hold[s].fg===hold.normal.fg,`${key} 长按批准 ${s} ${JSON.stringify([hold.normal,hold[s]])}`);
  writeFileSync(out+`${key}-approval.png`,await shoot(p,''));
  ok(!p.problems.length,`${key} no console errors ${p.problems.join(' | ')}`);
  console.log('checked '+key);
 }finally{await p.dispose();}
}}finally{await B.close();await fake.stop();await web.stop();}
writeFileSync(out+'results.json',JSON.stringify({physical:false,checks,failures},null,2)+'\n');
console.log(`P448: ${checks} checks passed, ${failures.length} failed`);assert.deepEqual(failures,[]);
