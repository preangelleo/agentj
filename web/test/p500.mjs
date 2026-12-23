// P500 #264: iOS Home Screen installation fields, and the page paint around them. Synthetic safe areas / keyboard, desktop WebKit:
// not physical iOS compositor evidence nor a diagnosis of #264. env() substitution models page insets only; navigator.standalone
// does not launch an iOS Web.app.
// Self-contained since vr-cloud-red-touch-tail-1222: it used to compare pixels with pages and stylesheets read from git commits
// d3ca5aed3 / 850e08209 / c97096e917, none of which is in this repository's history. What those comparisons stood for is now judged
// on the current page itself, still with zero pixel tolerance where two pictures must agree:
//   - install metadata: status-bar style `default` everywhere, `manifest.webmanifest` on iOS, the scheme's manifest elsewhere;
//   - R-0001 / P593 r4: status bar and theme-color Sooty #141414 in every view; the bottom band is the water / page colour the
//     page really shows, Noir under the editor and the reader;
//   - keyboard, editor and reader follow the visual viewport, and leaving them gives back the very same picture;
//   - iOS rules stay on iOS: Android and desktop render byte-identically with every iOS-only rule emptied;
//   - pageshow restores the full height, and a dropped connection comes back.
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
import {mkdirSync,writeFileSync} from 'node:fs';
import {startWebServer} from './serve.mjs';import {startFakeHost} from './fakehost.mjs';
import {decodePng} from '../tools/png-evidence.mjs';
import { guardPlaywright } from './owner-shot-guard.mjs';   // owner shots: placeholder words fail the capture
const pw=guardPlaywright(createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE||'/tmp/aj-webmcp-playwright/node_modules/playwright'));
const out=process.env.P500_OUT||fileURLToPath(new URL('../../../reports/qa/p500/visual',import.meta.url));mkdirSync(out,{recursive:true});
const SOOTY=[20,20,20],NOIR=[44,43,38],INSET=68,KEYBOARD=510;
const web=await startWebServer(),fake=await startFakeHost(),wk=await pw.webkit.launch(),ch=await pw.chromium.launch({...(process.env.CHROMIUM?{executablePath:process.env.CHROMIUM}:{}),args:['--no-sandbox','--disable-gpu','--force-color-profile=srgb']}),rows=[],recoveries=[];
let checks=0;const ok=(v,label)=>{assert.ok(v,label);checks++;};
// WebKitGTK (libgcrypt) rejects about 1 in 256 X25519 generateKey calls with OperationError (measured 18 of 5000; Chromium 0 of 5000),
// and the page rightly treats a failed handshake as a protocol error. Engine noise, not what this file judges: ask again.
const steadyKeys=()=>{const S=SubtleCrypto.prototype,make=S.generateKey;S.generateKey=async function(...a){for(let i=0;;i++)try{return await make.apply(this,a);}catch(e){if(e?.name!=='OperationError'||i>=20)throw e;}};};
const near=(a,b)=>a.length===3&&a.every((v,i)=>Math.abs(v-b[i])<=1);
// Paint settled: the picture is taken only once two in a row are the same bytes.
// `rest`: on a desktop, leaving the editor hands the caret to the message field a moment later; the page at rest has no caret.
async function settled(p,path,rest=false){let last=null;for(const end=Date.now()+60000;Date.now()<end;){if(rest)await p.evaluate(()=>document.activeElement?.blur());const now=await p.screenshot();if(last&&now.equals(last)){writeFileSync(path,now);return now;}last=now;}throw Error('page never settled: '+path);}
try{for(const mode of ['safari','crios','standalone','android','desktop'])for(const scheme of ['light','dark']){
 const ios=['safari','crios','standalone'].includes(mode),width=mode==='desktop'?1280:ios?420:390,height=ios?912:844,safari=pw.devices['iPhone 13'].userAgent;
 const ctx=await(ios?wk:ch).newContext({...(ios?pw.devices['iPhone 13']:mode==='android'?pw.devices['Pixel 7']:{}),viewport:{width,height},deviceScaleFactor:1,colorScheme:scheme,serviceWorkers:'block',...(mode==='crios'?{userAgent:safari.replace(/Version\/[\d.]+/,'CriOS/131.0')}: {})});
 if(ios)await ctx.addInitScript(steadyKeys);
 await ctx.addInitScript(({standalone,height,width})=>{
  Object.defineProperty(navigator,'standalone',{get:()=>standalone});window.Audio=undefined;
  // the wall clock stands still only while pictures are compared: reconnect timers read it, so pairing and recovery run on real time
  const D=Date;let at=0;window.__clock=stop=>{at=stop?D.now():0;};window.Date=class extends D{constructor(...a){super(...(a.length||!at?a:[at]));}static now(){return at||D.now();}};
  const vv=new EventTarget();Object.assign(vv,{height,width,offsetTop:0,scale:1});Object.defineProperty(window,'visualViewport',{value:vv});window.__vv=h=>{vv.height=h;vv.dispatchEvent(new Event('resize'));};
 },{standalone:mode==='standalone',height,width});
 const p=await ctx.newPage();p.setDefaultTimeout(60000);
 let frameAt=Date.now();p.on('websocket',w=>{for(const e of ['framesent','framereceived'])w.on(e,()=>{frameAt=Date.now();});});
 await p.route('**/*',async r=>{
  const u=new URL(r.request().url());if(!['127.0.0.1','localhost'].includes(u.hostname))return r.abort();
  if(ios&&u.pathname.endsWith('.css')){const body=await(await r.fetch()).text();return r.fulfill({contentType:'text/css',body:body.replace(/env\(safe-area-inset-(top|bottom|left|right)(?:\s*,[^)]*)?\)/g,(_,s)=>/top|bottom/.test(s)?INSET+'px':'0px')});}
  return r.continue();
 });
 fake.reset();fake.setUp(true);await p.goto(fake.newPairing(web.url+'?lang=en'));await p.waitForFunction(()=>window.__ajState==='awaiting-approval');await fake.approve();await p.waitForFunction(()=>window.__ajState==='ready');
 await p.evaluate(async()=>{document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click();await document.fonts.ready;const s=document.createElement('style');s.textContent='*,*::before,*::after{animation:none!important;transition:none!important;caret-color:transparent!important}';document.head.append(s);window.__clock(true);});
 const enter=(view,h=height)=>p.evaluate(async({view,h,keyboard})=>{const fs=await import('./js/fsedit.js');fs.close();document.getElementById('rd').hidden=true;delete document.body.dataset.reader;document.activeElement?.blur();window.__vv(h);if(view==='editor')fs.open();if(view==='reader'){document.getElementById('rd').hidden=false;document.body.dataset.reader='1';}if(view==='keyboard'){document.getElementById('input').focus();window.__vv(keyboard);}window.dispatchEvent(new Event('resize'));},{view,h,keyboard:KEYBOARD});
 for(const level of ios?[0,null,12,80]:[12]){
  await fake.send({t:'preferences',value:{appearance:{theme:scheme,language:'en'}}});await fake.send({t:'status',s:'idle',agent:'claude',name:'Agent Air'});await fake.send({t:'meter',ctx:level===null?null:{pct:level},h5:{pct:4},week:{pct:68}});
  // Water that is known but empty, or unknown, is still a floor above the 5h line; a level is a height.
  await p.waitForFunction(({scheme,level})=>document.documentElement.dataset.theme===scheme&&document.body.dataset.status==='idle'&&document.getElementById('water').dataset.known===(level===null?'0':'1')&&(level===null||Number(document.getElementById('water').dataset.lvl)===level),{scheme,level});
  let home=null;
  for(const view of ios?['page','keyboard','editor','reader']:['page','editor']){
   await enter(view);await p.mouse.move(200,300);
   const label=`${mode}-${scheme}-${level??'unknown'}-${view}`,path=`${out}/${label}.png`,png=await settled(p,path,view==='page');
   const diag=await p.evaluate(async()=>{const {capture}=await import('./js/layout-sample.js');const box=id=>{const r=document.querySelector(id).getBoundingClientRect();return {top:r.top,bottom:r.bottom,width:r.width};};
    const rgb=e=>{const c=document.createElement('canvas').getContext('2d');c.fillStyle=getComputedStyle(e).backgroundColor;c.fillRect(0,0,1,1);return [...c.getImageData(0,0,1,1).data].slice(0,3);};
    const w=document.getElementById('water'),wr=w.getBoundingClientRect(),ws=getComputedStyle(w),edge=document.body.getBoundingClientRect().bottom;
    return {...await capture(),installManifest:document.querySelector('link[rel=manifest]').getAttribute('href'),installStatus:document.querySelector('meta[name=apple-mobile-web-app-status-bar-style]').content,theme:[...document.querySelectorAll('meta[name="theme-color"]')].map(e=>e.content),
     composer:box('.composer'),editor:box('#fsEd'),reader:box('#rd'),bodyBottom:edge,shown:ws.display!=='none'&&ws.visibility!=='hidden'&&Number(ws.opacity)>0&&wr.height>0&&wr.top<edge&&wr.bottom>=edge-1?rgb(w):rgb(document.getElementById('chromeProbe'))};});
   assert.equal(diag.installStatus,'default');assert.equal(diag.installManifest,ios?'manifest.webmanifest':`manifest-${scheme}.webmanifest`);
   assert.deepEqual(diag.theme,['#141414','#141414'],label+' theme-color stays Sooty');checks+=3;
   if(ios){
    const px=decodePng(png),at=(x,y)=>[...px.rgba.subarray((y*px.width+x)*4,(y*px.width+x)*4+3)];
    ok(Array.from({length:INSET},(_,y)=>y).every(y=>[2,width>>1,width-3].every(x=>near(at(x,y),SOOTY))),label+' the whole status bar is Sooty');
    const floor=view==='editor'||view==='reader'?NOIR:diag.shown,bottom=(view==='keyboard'?KEYBOARD:height)-2;
    ok(near(at(2,bottom),floor),`${label} bottom edge is the layer it touches: ${at(2,bottom)} / ${floor}`);
    if(view==='page')ok(Math.abs(diag.composer.bottom-height)<1,`${label} composer on the bottom edge ${diag.composer.bottom}`);
    if(view==='keyboard')ok(Math.abs(diag.composer.bottom-KEYBOARD)<1,`${label} composer above the keyboard ${diag.composer.bottom}`);
   }else ok(!diag.ios&&diag.bottom===null,label+' no iOS chrome outside iOS');
   if(view==='editor')ok(diag.editor.top<=0&&Math.abs(diag.editor.bottom-height)<1&&diag.editor.width===width,label+' editor fills the screen '+JSON.stringify(diag.editor));
   if(view==='reader')ok(diag.reader.top<=0&&Math.abs(diag.reader.bottom-height)<1&&diag.reader.width===width,label+' reader fills the screen '+JSON.stringify(diag.reader));
   if(view==='page')home=png;
   if(!ios){
    // Zero-tolerance: same page, same compositor, every iOS-only rule emptied. (A rule that merely excludes iOS stays.)
    const emptied=await p.evaluate(()=>{const kept=window.__p500=[];const walk=rules=>{for(const r of rules){if(r.selectorText&&/\[data-ios/.test(r.selectorText)&&!/:not\(\[data-ios/.test(r.selectorText)&&r.style){kept.push([r,r.style.cssText]);r.style.cssText='';}if(r.cssRules?.length)walk(r.cssRules);}};
     for(const s of document.styleSheets)walk(s.cssRules);return kept.length;});
    ok(emptied>=20,`${label} iOS-only rules found (${emptied})`);
    const without=await settled(p,`${out}/${label}-without-ios-rules.png`,view==='page');await p.evaluate(()=>{for(const [r,css]of window.__p500)r.style.cssText=css;});
    ok(without.equals(png),label+' iOS rules leave other platforms byte-identical');
   }
   rows.push({label,path,diag});
  }
  await enter('page');ok((await settled(p,`${out}/${mode}-${scheme}-${level??'unknown'}-back.png`,true)).equals(home),`${mode}-${scheme}-${level??'unknown'} leaving keyboard / editor / reader gives back the same picture`);
 }
 // Resume handlers see restored visual viewport, without injecting host credentials.
 await p.evaluate(async height=>{window.__clock(false);(await import('./js/fsedit.js')).close();document.getElementById('rd').hidden=true;delete document.body.dataset.reader;document.activeElement?.blur();window.__vv(height);window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));document.dispatchEvent(new Event('visibilitychange'));},height);
 await p.waitForFunction(height=>Math.abs(document.body.getBoundingClientRect().height-height)<.1,height);checks++;   // within a layout subpixel
 // The computer goes away between frames: the fake host's `down` line is not queued behind an answer it is still sealing, as the real
 // relay's is, and a sealed frame after `down` is a protocol error on the page. So wait until the resume's own requests are answered.
 for(const end=Date.now()+60000;Date.now()-frameAt<1500&&Date.now()<end;)await new Promise(r=>setTimeout(r,100));
 fake.setUp(false);await p.waitForFunction(()=>window.__ajState!=='ready');fake.setUp(true);await p.waitForFunction(()=>window.__ajState==='ready'&&document.body.dataset.conn==='on');checks++;
 const recovery=await p.evaluate(()=>({state:window.__ajState,conn:document.body.dataset.conn,bottom:document.documentElement.style.getPropertyValue('--ios-bottom')}));
 await p.screenshot({path:`${out}/${mode}-${scheme}-reconnected.png`});recoveries.push({mode,scheme,...recovery});
 console.log('checked '+mode+' '+scheme);await ctx.close();
}}finally{await wk.close();await ch.close();await fake.stop();await web.stop();}
writeFileSync(out+'/results.json',JSON.stringify({checks,rows,recoveries,model:'Desktop WebKit iPhone Air-sized 420x912 / Chromium Android 390x844 and desktop 1280x844; synthetic 68px insets, keyboard 510px; no physical phone'},null,2)+'\n');
console.log(`PASS p500: ${checks} checks, ${rows.length} screens; ${recoveries.length} viewport restorations and encrypted connection recoveries`);
