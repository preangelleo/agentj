// P470: model Safari's exposed root canvas and independently panned visual viewport.
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {mkdirSync,readFileSync,writeFileSync} from 'node:fs';
import {execFileSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {decodePng} from '../tools/png-evidence.mjs';
import { guardPlaywright } from './owner-shot-guard.mjs';   // owner shots: placeholder words fail the capture
const BUILD=fileURLToPath(new URL('../build.mjs',import.meta.url));
const frozenHash=execFileSync(process.execPath,[BUILD,'--print-hash'],{encoding:'utf8'}).trim();
const pw=guardPlaywright(createRequire(import.meta.url)(process.env.AJ_PLAYWRIGHT_MODULE||'/tmp/aj-webmcp-playwright/node_modules/playwright'));
const out=process.env.P470_OUT||fileURLToPath(new URL('../../../reports/qa/p470/after',import.meta.url));
mkdirSync(out,{recursive:true});
// WebKitGTK (libgcrypt) rejects about 1 in 256 X25519 generateKey calls with OperationError (measured 18 of 5000; Chromium 0 of 5000),
// and the page rightly treats a failed handshake as a protocol error. Engine noise, not what this file judges: ask again.
const steadyKeys=()=>{const S=SubtleCrypto.prototype,make=S.generateKey;S.generateKey=async function(...a){for(let i=0;;i++)try{return await make.apply(this,a);}catch(e){if(e?.name!=='OperationError'||i>=20)throw e;}};};
const failures=[],matrix=[],ok=(v,s)=>{if(!v)failures.push(s)},noir=[44,43,38],sooty=[20,20,20];
// R-0001 / P593 r4 (js/ios-chrome.js, app.css): the status bar and theme-color are Sooty #141414 everywhere, overlays included; only
// the bottom band follows the layer it touches (Noir in the editor and reader). A Home Screen app keeps html Sooty and an
// image-painted body, so iOS always falls back to that Sooty; a Safari tab's html / body carry the bottom colour.
const web=await startWebServer(),fake=await startFakeHost(),browser=await pw.webkit.launch();
try{
 for(const device of ['safari','standalone']){
 const ctx=await browser.newContext({...pw.devices['iPhone 13'],viewport:{width:390,height:844},deviceScaleFactor:1,serviceWorkers:'block'});
 await ctx.addInitScript(steadyKeys);
 await ctx.addInitScript(standalone=>{
  Object.defineProperty(navigator,'standalone',{get:()=>standalone});window.Audio=undefined;
  const vv=new EventTarget();Object.assign(vv,{height:844,width:390,offsetTop:0,scale:1});Object.defineProperty(window,'visualViewport',{value:vv});
  window.__vv=(h,t)=>{vv.height=h;vv.offsetTop=t;vv.dispatchEvent(new Event('resize'));vv.dispatchEvent(new Event('scroll'))};
 },device==='standalone');
 const p=await ctx.newPage();
 await p.route('**/*',async r=>{
  const u=new URL(r.request().url());if(!['127.0.0.1','localhost'].includes(u.hostname))return r.abort();
  if(u.pathname.endsWith('.css')){
   let body=await(await r.fetch()).text();
   body=body.replace(/env\(safe-area-inset-(top|bottom|left|right)(?:\s*,[^)]*)?\)/g,(_,s)=>({top:'47px',bottom:'34px',left:'0px',right:'0px'}[s]));
   return r.fulfill({contentType:'text/css',body});
  }return r.continue();
 });
 fake.reset();fake.setUp(true);await p.goto(fake.newPairing(web.url+'?lang=en'));await p.waitForFunction(()=>window.__ajState==='awaiting-approval');await fake.approve();await p.waitForFunction(()=>window.__ajState==='ready');
 await p.evaluate(()=>{document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click();const s=document.createElement('style');s.textContent='*,*::before,*::after{animation:none!important;transition:none!important;caret-color:transparent!important}';document.head.append(s)});
 for(const waterMode of ['visible','zero','unknown'])for(const state of ['idle','working','waiting','question','offline'])for(const view of ['home','editor','reader'])for(const offset of (device==='safari'?[0,90,220]:[0])){
  const height=device==='standalone'?844:offset?450:744;
  await p.evaluate(async({state,view,offset,height,waterMode})=>{
   const fs=await import('./js/fsedit.js');fs.close();document.getElementById('rd').hidden=true;delete document.body.dataset.reader;
   const b=document.body;b.dataset.agent='running';b.dataset.conn=state==='offline'?'off':'on';b.dataset.status=state==='question'?'waiting':state==='offline'?'unknown':state;b.dataset.kind=state==='question'?'question':'';
   const w=document.getElementById('water');w.dataset.known=waterMode==='unknown'?'0':'1';w.style.setProperty('--lvl',waterMode==='zero'?'0':'.4');
   window.__vv(height,offset);if(view==='editor')fs.open();if(view==='reader'){document.getElementById('rd').hidden=false;b.dataset.reader='1'}
   // Safari may pan the visual viewport AND scroll its document while focusing an input.
   let spacer=document.getElementById('safari-scroll-fixture');if(!spacer){spacer=document.createElement('div');spacer.id='safari-scroll-fixture';spacer.style.cssText='position:absolute;top:1800px;width:1px;height:1px;pointer-events:none';document.documentElement.append(spacer)}
   document.documentElement.style.setProperty('overflow','auto','important');window.scrollTo({left:0,top:offset?160:0,behavior:'instant'});
   const {applyViewport}=await import('./js/viewport.js');applyViewport();const {paintIOSChrome}=await import('./js/ios-chrome.js');paintIOSChrome();
  },{state,view,offset,height,waterMode});await p.waitForFunction(y=>Math.abs(window.scrollY-y)<1,offset?160:0,{timeout:30000});
  // the band is repainted by observers: wait until three frames in a row read the same colour
  await p.evaluate(async()=>{const read=()=>getComputedStyle(document.getElementById('sabband')).backgroundColor+document.getElementById('water').getBoundingClientRect().top;let last='',same=0;for(const end=performance.now()+15000;same<3&&performance.now()<end;){await new Promise(r=>requestAnimationFrame(r));const now=read();same=now===last?same+1:0;last=now;}});
  const m=await p.evaluate(()=>{
   const cs=e=>getComputedStyle(e),w=document.getElementById('water'),wr=w.getBoundingClientRect(),ws=cs(w),edge=document.body.getBoundingClientRect().bottom,rgb=e=>{const c=document.createElement('canvas').getContext('2d');c.fillStyle=cs(e).backgroundColor;c.fillRect(0,0,1,1);return [...c.getImageData(0,0,1,1).data].slice(0,3)};
   return{waterRect:wr.toJSON(),waterVisible:ws.display!=='none'&&ws.visibility!=='hidden'&&Number(ws.opacity)>0&&wr.height>0&&wr.top<edge&&wr.bottom>=edge-1,meterTop:document.getElementById('m5h').getBoundingClientRect().top,root:rgb(document.documentElement),body:rgb(document.body),bodyBg:cs(document.body).backgroundColor,bodyImage:cs(document.body).backgroundImage,water:rgb(document.getElementById('water')),page:rgb(document.getElementById('chromeProbe')),bottom:cs(document.getElementById('sabband')).backgroundColor,scrollY,offsetTop:visualViewport.offsetTop,height:visualViewport.height,bandTop:document.getElementById('satband').getBoundingClientRect().top,meta:[...document.querySelectorAll('meta[name="theme-color"]')].map(e=>e.content),composerBottom:document.querySelector('.composer').getBoundingClientRect().bottom};
  });
  const label=`${device}-${waterMode}-${state}-${view}-${offset}`,path=`${out}/${label}.png`;await p.screenshot({path});
  const {width,rgba}=decodePng(readFileSync(path));const pixel=(x,y)=>[...rgba.subarray((y*width+x)*4,(y*width+x)*4+3)],same=(a,b)=>a.length===3&&a.every((v,i)=>Math.abs(v-b[i])<=1);
  const target=view==='home'?(m.waterVisible?m.water:m.page):noir;
  if(view==='home'&&waterMode!=='visible')ok(m.waterVisible&&m.waterRect.top<=m.meterTop+1,label+' approved zero/unknown visual floor remains above 5h');
  const topBad=Array.from({length:47},(_,i)=>i).filter(i=>[2,195,387].some(x=>!same(pixel(x,offset+i),sooty)));
  const exposed=pixel(2,offset+height+10);
  if(device==='safari')ok(same(m.root,target)&&same(m.body,target),label+' html/body root visible layer/Noir');
  else ok(same(m.root,sooty)&&m.bodyBg==='rgba(0, 0, 0, 0)'&&m.bodyImage.startsWith('linear-gradient'),label+' Home Screen root Sooty under an image-painted body');
  const band=await p.evaluate(()=>{const c=document.createElement('canvas').getContext('2d');c.fillStyle=getComputedStyle(document.getElementById('sabband')).backgroundColor;c.fillRect(0,0,1,1);return [...c.getImageData(0,0,1,1).data].slice(0,3)});
  ok(same(band,target),label+' bottom band matches visible layer');
  if(device==='safari')ok(same(exposed,target),label+' exposed toolbar/keyboard canvas');
  const bottomPixel=pixel(2,device==='standalone'?830:offset+height+10);
  ok(same(bottomPixel,target),label+' bottom visible pixels');ok(!topBad.length,label+' visible top47 Sooty');
  ok(m.meta.length===2&&m.meta.every(c=>c==='#141414'),label+' theme-color Sooty');
  if(offset)ok(m.scrollY>0&&m.offsetTop>0,label+' actual document scroll and visual pan exercised');
  if(view==='home')ok(Math.abs(m.composerBottom-offset-height)<1,label+' composer follows visual viewport');
  matrix.push({label,device,waterMode,state,view,offset,...m,band,bottomPixel,target,exposed,topBad,path});
 }
 await ctx.close();
 }
 assert.equal(execFileSync(process.execPath,[BUILD,'--print-hash'],{encoding:'utf8'}).trim(),frozenHash,'source must remain frozen during qualification');
 const result={combined:frozenHash,matrix,failures,model:'WebKit iPhone; actual window.scrollY=160, independent synthetic visualViewport.offsetTop=90/220; root canvas sampled beyond body; not physical Safari UI.'};
 writeFileSync(`${out}/results.json`,JSON.stringify(result,null,2)+'\n');console.log(JSON.stringify({cases:matrix.length,failures},null,2));assert.equal(failures.length,0);
}finally{await browser.close();await fake.stop();await web.stop()}
