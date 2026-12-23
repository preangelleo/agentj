// P472: the root layer that owns the iPhone status pixels changes nothing else on the page. Every main surface is shot twice in the
// same paired page — with the layer, then with that one layer switched off — and must be pixel-identical where the safe area is 0.
// (It used to replay the P469 commit next to the P472 candidate; every later release changed those screens on purpose.)
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {mkdirSync,readFileSync,writeFileSync} from 'node:fs';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {retryWebkitKeygen} from './webkit-keygen.mjs';
import {pngRgb} from './png-rgb.mjs';
import { guardPlaywright } from './owner-shot-guard.mjs';   // owner shots: placeholder words fail the capture
const pw=guardPlaywright(createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE||'/tmp/aj-webmcp-playwright/node_modules/playwright'));
const out='reports/qa/p472',combined=JSON.parse(readFileSync('web/public/version.json')).combined;
mkdirSync(out+'/screens',{recursive:true});
const web=await startWebServer(),fake=await startFakeHost(),wk=await pw.webkit.launch(),ch=await pw.chromium.launch({executablePath:process.env.CHROMIUM||'/usr/bin/chromium',args:['--no-sandbox']});
const LAYER_OFF='html[data-ios="1"]::before{content:none!important}';
/** Pixels that differ between two shots of one page, and where. */
function compare(a,b){assert.equal(a.rgb.length,b.rgb.length);let changed=0,minX=1e9,minY=1e9,maxX=-1,maxY=-1;for(let i=0;i<a.rgb.length;i+=3)if(a.rgb[i]!==b.rgb[i]||a.rgb[i+1]!==b.rgb[i+1]||a.rgb[i+2]!==b.rgb[i+2]){changed++;const n=i/3,x=n%a.width,y=Math.floor(n/a.width);minX=Math.min(minX,x);maxX=Math.max(maxX,x);minY=Math.min(minY,y);maxY=Math.max(maxY,y);}return {changed,bounds:changed?{minX,minY,maxX,maxY}:null};}
const rows=[],failures=[],controls=[];
try{for(const device of ['safari','desktop'])for(const theme of ['light','dark']){
 {
 const ctx=await(device==='safari'?wk:ch).newContext({...(device==='safari'?pw.devices['iPhone 13']:{}),viewport:{width:device==='safari'?390:1280,height:844},deviceScaleFactor:1,colorScheme:theme,serviceWorkers:'block'});
 if(device==='safari')await retryWebkitKeygen(ctx);
 await ctx.addInitScript(()=>{window.Audio=undefined;Object.defineProperty(navigator,'standalone',{get:()=>false})});
 const p=await ctx.newPage();console.log('START',device,theme);const errors=[];p.on('pageerror',e=>errors.push(e.message));
 await p.route('**/*',async r=>{
  const u=new URL(r.request().url());if(!['127.0.0.1','localhost'].includes(u.hostname))return r.abort();
  if(u.pathname.startsWith('/.aj/'))return r.continue();
  return r.continue();
 });
 try{
 fake.reset();fake.setUp(true);fake.st.caps=['jcards1'];fake.st.prefs={appearance:{language:'en',theme},voice:{speak_replies:false,wake_enabled:false},agent:{session_mode:'shared'}};
 fake.remotes({limit:10,items:Array.from({length:10},(_,i)=>({id:'remote'+i,name:'Remote '+(i+1),paired_at:1700000000-i,online:i===0,me:i===0,source:'phone'}))});
 fake.st.onApp=async(c,m,send)=>{if(m.t==='jcard_list'){await send({t:'jcard_items',r:m.r,cards:[{id:'todo',name:{en:'To-do',zh:'待办'},on:true,official:true,accent:'windstorm'}]});return true;}if(m.t==='jcard_get'){await send({t:'jcard_get',r:m.r,ok:true,id:m.id,revision:'p472',template:'checklist',items:[{id:'t1',text:'Prepare project notes for the next discussion',owner:'agent',status:'pending',note:'Review details with the owner',acts:[]},{id:'t2',text:'Completed item',owner:'owner',status:'done',done:true}],todo:{counts:{all:2,agent:1,owner:1}}});return true;}return false;};
 await p.goto(fake.newPairing(web.url+'?lang=en'));try{await p.waitForFunction(()=>['awaiting-approval','error'].includes(window.__ajState));if(await p.evaluate(()=>window.__ajState==='error'))throw new Error('fixture startup');}catch(e){console.log('PAIR DIAG',JSON.stringify(await p.evaluate(()=>({state:window.__ajState,view:document.body.dataset.view,error:document.getElementById('error-text')?.textContent}))),errors);throw e;}await fake.approve();await p.waitForFunction(()=>window.__ajState==='ready');
 await fake.addTurn({k:'phone',text:'Review the project notes'},'Project notes are ready.\n\n- Review the checklist\n- Prepare the next discussion','done');
 await p.evaluate(theme=>{document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click();document.documentElement.dataset.theme=theme;const s=document.createElement('style');s.textContent='*,*::before,*::after{animation:none!important;transition:none!important;caret-color:transparent!important}';document.head.append(s)},theme);
 const shoot=async(view)=>{
  await p.evaluate(async()=>{document.getElementById('toast').classList.remove('on');await document.fonts.ready;await Promise.all([...document.images].map(i=>i.decode().catch(()=>{})))});await p.mouse.move(1,400);await p.waitForTimeout(180);
  const key=`${device}-${theme}-${view}`,file=phase=>`screens/${key}-${phase}.png`,snap=async()=>{const png=await p.screenshot();return {png,...pngRgb(png)};};
  // two equal shots in a row first: whatever is still settling on the surface is not the layer's doing
  let on=await snap();for(let i=0;i<20;i++){await p.waitForTimeout(150);const next=await snap(),same=!compare(on,next).changed;on=next;if(same)break;assert.ok(i<19,key+' never settles');}
  const style=await p.addStyleTag({content:LAYER_OFF});const off=await snap();await style.evaluate(n=>n.remove());const again=await snap();
  assert.equal(compare(on,again).changed,0,key+' the surface moved by itself between the shots');
  writeFileSync(out+'/'+file('after'),on.png);writeFileSync(out+'/'+file('before'),off.png);
  const diff=compare(off,on),row={key,device,theme,view,before:file('before'),after:file('after'),changedPixels:diff.changed,bounds:diff.bounds};rows.push(row);if(diff.changed)failures.push(row);
 };
 for(const state of ['idle','working','waiting','question','offline']){
  await fake.send({t:'status',s:state==='question'?'waiting':state==='offline'?'unknown':state,kind:state==='question'?'question':state==='waiting'?'permission':undefined,agent:'claude',name:'Agent J'});
  await p.waitForFunction(s=>document.getElementById('orb').dataset.v===s,state);await shoot('home-'+state);
 }
 if(device==='safari'){   // negative control: give the page an iPhone's 47px safe area and the same comparison sees the layer, and only there
  await p.evaluate(()=>document.documentElement.style.setProperty('--ios-safe-top','47px'));await shoot('control');await p.evaluate(()=>document.documentElement.style.removeProperty('--ios-safe-top'));
  const row=rows.pop();assert.equal(failures.pop(),row,'the control pair differs');assert.equal(row.changedPixels,390*47,JSON.stringify(row));assert.deepEqual(row.bounds,{minX:0,minY:0,maxX:389,maxY:46});controls.push(row);
 }
 await fake.send({t:'status',s:'idle',agent:'claude',name:'Agent J'});await p.waitForFunction(()=>document.getElementById('orb').dataset.v==='idle');
 await p.evaluate(async()=>{document.getElementById('input').value='Draft for the next discussion';(await import('./js/fsedit.js')).open();document.activeElement?.blur()});await shoot('editor');
 await p.evaluate(async()=>{(await import('./js/fsedit.js')).close();document.getElementById('rd').hidden=false;document.body.dataset.reader='1';document.querySelector('#rd .words').textContent='Project notes are ready.\n\nReview the checklist and prepare the next discussion.'});await shoot('reader');
 await p.evaluate(async()=>{document.getElementById('rd').hidden=true;delete document.body.dataset.reader;await(await import('./js/jcards.js')).refresh();await(await import('./js/five-pages.js')).openTarget('todo')});await p.locator('.jc-body[data-card=todo]').waitFor();await shoot('todo');
 await p.evaluate(async()=>{await(await import('./js/five-pages.js')).openTarget('chat')});await p.locator('#setBtn').click();await shoot('settings');
 await p.locator('#set-remotes-open').click();await p.waitForFunction(()=>document.querySelectorAll('#rm-list .rmitem').length===10);await shoot('remotes');
 }finally{await ctx.close()}
 }
}}finally{await wk.close();await ch.close();await fake.stop();await web.stop()}
assert.equal(rows.length,40);assert.equal(controls.length,2);
writeFileSync(out+'/comparison.json',JSON.stringify({combined,model:'One paired page per device and theme, root status layer off / on; Safari=desktop WebKit iPhone 390, desktop=Chromium 1280; no physical system chrome claim',rows,controls,failures},null,2)+'\n');
let html='<!doctype html><meta charset="utf-8"><title>P472 status layer off / on</title><style>body{font:16px system-ui;background:#faf9f5;color:#2c2b26;margin:24px}article{display:grid;grid-template-columns:1fr 1fr;gap:16px}img{width:100%;border:1px solid #999}h2{margin-top:40px}</style><h1>P472 root status layer: off → on</h1><p>Same paired page, same content, English, light/dark. iPhone Safari: WebKit 390px; desktop: Chromium 1280px. These are page screenshots, not physical iPhone system UI.</p><p><a href="../p461/index.html">P461 notice corpus</a> · <a href="comparison.json">Pixel results</a></p>';
for(const row of [...rows,...controls])html+=`<h2>${row.key} · changed pixels: ${row.changedPixels}</h2><article><div>Off<img loading="lazy" src="${row.before}"></div><div>On<img loading="lazy" src="${row.after}"></div></article>`;
writeFileSync(out+'/index.html',html);console.log(JSON.stringify({pairs:rows.length,controls:controls.length,failures},null,2));assert.deepEqual(failures,[],'non-notification main surfaces must remain pixel-identical');
