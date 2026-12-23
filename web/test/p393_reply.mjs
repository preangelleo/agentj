// P393 #126 / #127 · real Chromium + real Noise to the local fake host.
// #126: a one-tap answer's label sits in the vertical middle of its pill — one and two lines, Chinese and English,
//       three font sizes, light and dark, every state. The 0.30.78 link contract uses underlined Lotion in reply cards
//       and the Noir reader. The one-tap answers and their positioning retain their own visual checks.
import assert from 'node:assert/strict';
import {mkdirSync,writeFileSync,cpSync,mkdtempSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {i18nModule} from '../build.mjs';
import {parityRecorder} from '../../parity/lib.mjs';
import {startWebServer,PUBLIC_DIR} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch,newPage,evaluate as ev,navigate,waitState,waitFor,sleep,shoot} from './browser.mjs';
const out=fileURLToPath(new URL('../../../reports/qa/p393/',import.meta.url));mkdirSync(out,{recursive:true});
const tmp=mkdtempSync(join(tmpdir(),'p393-reply-'));cpSync(process.env.P393_PUBLIC||PUBLIC_DIR,tmp,{recursive:true});writeFileSync(join(tmp,'i18n.js'),i18nModule());
const rec=parityRecorder('web/test/p393_reply.mjs');let passed=false,inked=0,blank=0,worst=0,caught=0;
const web=await startWebServer({publicDir:tmp}),fake=await startFakeHost(),B=await launch(),results=[];
// The long zh answer wraps even where no Chinese font is installed (a missing glyph's box is narrow).
const REPLY={
 zh:'选一个：\n\n[明天 16:00 单独升](reply:明天 16:00 单独升) [今天窗口一起升](reply:今天窗口一起升) [这一条按钮的文字故意写得很长很长很长，长到在窄屏上要折成两行才能放下，就算系统里没有中文字体、缺字的占位很窄，也一样要折行](reply:这一条按钮的文字故意写得很长很长很长，长到在窄屏上要折成两行才能放下，就算系统里没有中文字体、缺字的占位很窄，也一样要折行) [带说明的一条](reply:回复里实际发出去的那句话)\n\n[打开 Apple 开发者账号页](https://developer.apple.com/account)',
 en:'Pick one:\n\n[Upgrade alone at 16:00 tomorrow](reply:Tomorrow) [Today, in the window](reply:Today) [This answer is deliberately long enough that on a narrow phone it has to wrap onto a second line](reply:This answer is deliberately long enough that on a narrow phone it has to wrap onto a second line) [With a detail](reply:The words this answer really sends)\n\n[Open the Apple developer account page](https://developer.apple.com/account)'};
const rgb=x=>x.replace(/\s/g,'');
const lum=([r,g,b])=>{const f=v=>(v/=255)<=.04045?v/12.92:((v+.055)/1.055)**2.4;return .2126*f(r)+.7152*f(g)+.0722*f(b);};
const ratio=(a,b)=>{const[x,y]=[lum(a),lum(b)].sort((p,q)=>q-p);return (x+.05)/(y+.05);};
const nums=s=>{const m=s.match(/[\d.]+/g).map(Number);if(/^color\(srgb/.test(s))return m.slice(0,3).map(v=>v*255);return m.slice(0,3);};
// #126 is about what the eye sees, so it is measured on the screenshot, on fixed sample letters: every letter of the pill is
// replaced by H (and, in Chinese, a second time by 国) for the shot, then the real words come back. |gap above − gap below| is then
// the first line's capital top against the last line's baseline, which is what makes a label look centred. The real words are the
// wrong ruler: a g, p or y in the last line adds its descender to one side only, a label without one does not, and how far that
// tail reaches is up to the engine's hinting — the same page read 3 px on one Chromium and 5 px on another (151 headless shell).
// H has no tail and no overshoot, and the web font draws it on every system; 国 fills its em box, so it stands for the Chinese
// words (a system without a Chinese font draws nothing there: `inks` then holds H alone, and H is still measured).
// #330 (app.css `.words .rbtn:has(>small)`): an answer whose sent words differ from its label carries them as a second, smaller row
// under the label, and the two are centred as one block — so both rows are ink here. `lines` counts the real label's own lines.
// `box`: the gaps of the real text's line boxes (Range): where the style puts the words, free of any glyph.
const SAMPLES={en:['H'],zh:['H','国']};
async function inkGaps(p,lang){
 const n=await ev(p,`document.querySelectorAll('#words .rbtn').length`),out=[];
 for(let i=0;i<n;i++){
  const pill=await ev(p,`(()=>{const e=document.querySelectorAll('#words .rbtn')[${i}];e.scrollIntoView({block:'center'});const b=e.getBoundingClientRect();
   const g=document.createRange();g.selectNodeContents(e);const q=[...g.getClientRects()].filter(r=>r.height);
   const w=document.createTreeWalker(e,NodeFilter.SHOW_TEXT),tops=new Set(),nodes=[];
   for(let n;(n=w.nextNode());){nodes.push([n,n.data]);if(n.parentElement.closest('.rbtn-say')||!n.data.trim())continue;const g=document.createRange();g.selectNodeContents(n);for(const q of g.getClientRects())tops.add(Math.round(q.top));}
   window.__pill={e,nodes};
   return {box:[Math.min(...q.map(r=>r.top))-b.top,b.bottom-Math.max(...q.map(r=>r.bottom))],h:b.height,say:!!e.querySelector('.rbtn-say'),fs:parseFloat(getComputedStyle(e).fontSize),lines:tops.size,inks:{}};})()`);
  for(const c of SAMPLES[lang]){
   // a sentence of H: words of four, so that it wraps like the real one
   await ev(p,`(()=>{const {e,nodes}=window.__pill;for(const [n,was] of nodes)if(was.trim())n.data=${JSON.stringify(c)}==='H'?'HHHH '.repeat(Math.ceil(was.length/5)).trim():'国'.repeat(was.length);e.scrollIntoView({block:'center'});})()`);
   await sleep(60);
   const png=(await shoot(p)).toString('base64');
   const g=await ev(p,`(async()=>{const e=window.__pill.e,b=e.getBoundingClientRect(),im=new Image();
    im.src='data:image/png;base64,${png}';await im.decode();const c=document.createElement('canvas');c.width=im.width;c.height=im.height;
    const x=c.getContext('2d');x.drawImage(im,0,0);const L=Math.ceil(b.left+12),R=Math.floor(b.right-12),T=Math.round(b.top),B=Math.round(b.bottom);
    const d=x.getImageData(L,T,R-L,B-T).data,W=R-L;let top=-1,bot=-1;
    for(let y=0;y<B-T;y++){for(let k=0;k<W;k++){const o=(y*W+k)*4;if(d[o]>130&&d[o+1]>130&&d[o+2]>125){if(top<0)top=y;bot=y;break;}}}
    for(const [n,was] of window.__pill.nodes)n.data=was;
    return {above:top,below:B-T-1-bot};})()`);
   if(g.above>=0)pill.inks[c]={...g,d:Math.abs(g.above-g.below)};
  }
  out.push(pill);
 }
 return out;
}
// what is wrong with a set of pills, or null
function offCentre(o){
 for(const b of o){
  // its own lines are centred to the pixel (the large size used to sit 1 px high, box 11.5 / 13.5)
  if(!b.say&&Math.abs(b.box[0]-b.box[1])>1)return 'line box off-centre';
  if(!b.inks.H)return 'no ink at all';
  for(const [c,g] of Object.entries(b.inks))if(!(g.above>0&&g.d<=3))return `label off-centre by ${g.d}px (${c})`;
 }
 return null;
}
// the page's own type size step (relay.js FZ_KEY): #538c writes --fz inline, so data-fz alone no longer resizes anything
async function setFz(p,v){
 await ev(p,`(()=>{const k='aj.pageFz'+(window.AJSeat?.id?'@'+window.AJSeat.id:'');localStorage.setItem(k,${JSON.stringify(v)});dispatchEvent(new StorageEvent('storage',{key:k}));})()`);
 await waitFor(p,`document.documentElement.style.getPropertyValue('--fz')===${JSON.stringify({s:'0.85',m:'1',l:'1.2'}[v])}`);
}
async function pair(w,scheme,lang){
 fake.reset();await fake.addTurn({k:'phone',dev:'X',name:'Remote',text:'?'},REPLY[lang],'done');
 const p=await newPage(B,w,900,scheme,{allow:[web.url,fake.relay+'/'],touch:w<500});
 await navigate(p,fake.newPairing(web.url+'?lang='+lang));await waitState(p,'awaiting-approval');await fake.approve();await waitState(p,'ready');
 await waitFor(p,`document.querySelectorAll('#words .rbtn').length===4`);
 await ev(p,`document.getElementById('phone-env-dismiss')?.click();document.getElementById('input').blur()`);return p;
}
try{
 for(const w of [390,1440])for(const scheme of ['light','dark'])for(const lang of ['zh','en']){
  const p=await pair(w,scheme,lang);
  const sizes=[];for(const fz of ['s','m','l']){
   await setFz(p,fz);const o=await inkGaps(p,lang);sizes.push(o[0].fs);
   const bad=offCentre(o);assert.ok(!bad,`#126 ${w}/${scheme}/${lang}/${fz}: ${bad} `+JSON.stringify(o));
   for(const b of o){inked+=Object.keys(b.inks).length;if(lang==='zh'&&!b.inks['国'])blank++;for(const g of Object.values(b.inks))worst=Math.max(worst,g.d);}
   assert.ok(o.some(b=>b.say)&&o.some(b=>!b.say),'pills with and without the sent words: '+JSON.stringify(o));
   if(w===390)assert.ok(o.some(b=>b.lines>=2&&!b.say),'a two-line answer is measured too: '+JSON.stringify(o));
  }
  assert.ok(sizes[0]<sizes[1]&&sizes[1]<sizes[2],'three real type sizes were measured: '+sizes);
  // the ruler still sees the old faults: the 1.3 line height that put the large size 1 px high, and a label pushed 2 px down
  if(w===390&&scheme==='light')for(const [css,want] of [['line-height:1.3!important',/line box/],['padding-top:calc(.3em + 4px)!important;padding-bottom:.3em!important;min-height:0!important',/off-centre/]]){
   await ev(p,`(()=>{const s=document.createElement('style');s.id='old126';s.textContent='.words .rbtn{${css}}';document.head.append(s)})()`);
   const o=await inkGaps(p,lang),bad=offCentre(o);assert.match(String(bad),want,'the old fault goes unseen: '+css+' '+JSON.stringify(o));caught++;
   await ev(p,`document.getElementById('old126').remove()`);
  }
  await setFz(p,'m');
  const link=[];
  for(const status of ['idle','working','waiting','question','unknown']){
   await ev(p,`document.body.dataset.status=${JSON.stringify(status==='question'?'waiting':status)};document.body.dataset.kind=${JSON.stringify(status==='question'?'question':'')}`);await sleep(40);
   const c=await ev(p,`(()=>{const a=document.querySelector('#words a[href^="https://developer.apple.com"]'),s=getComputedStyle(a),
     bg=getComputedStyle(document.querySelector('.rm')).backgroundColor,rb=getComputedStyle(document.querySelector('#words .rbtn'));
     return {color:s.color,line:s.textDecorationLine,deco:s.textDecorationColor,bg,rbtn:rb.color};})()`);
   assert.match(c.line,/underline/);assert.equal(c.color,c.deco,'the underline is the link colour');
   assert.equal(nums(c.rbtn).map(Math.round).join(),'250,249,245','the one-tap answers keep their Lotion words');
   const got=nums(c.color).map(Math.round).join();
   assert.equal(got,'250,249,245',`#127 ${scheme}/${status}: reply-body links follow P477 Lotion`);
   const cr=ratio(nums(c.color),nums(c.bg));assert.ok(cr>=4.5,`#127 ${scheme}/${status} contrast ${cr.toFixed(2)}`);
   link.push({status,color:c.color,bg:c.bg,contrast:+cr.toFixed(2)});
   if(w===390&&lang==='zh'||w===1440&&lang==='en'){await ev(p,`document.getElementById('main').scrollTop=1e8`);await sleep(60);
    writeFileSync(join(out,`web-reply-${w}-${scheme}-${lang}-${status}.png`),await shoot(p));}
  }
  // The full-screen reader is Noir on every state → pure Peachy there.
  await ev(p,`document.body.dataset.status='idle';document.body.dataset.kind=''`);
  results.push({w,scheme,lang,link});console.log(`P393 reply ${w}/${scheme}/${lang} PASS`);await p.dispose();
 }
 // A reader page: Lotion on Noir.
 {const p=await pair(390,'light','zh');
  await ev(p,`(()=>{const r=document.getElementById('rdWords');r.innerHTML='<p><a href="https://example.com/x">外部</a></p>';})()`);
  assert.equal(nums(await ev(p,`getComputedStyle(document.querySelector('#rdWords a')).color`)).map(Math.round).join(),'250,249,245');await p.dispose();}
 writeFileSync(join(out,'web-reply-result.json'),JSON.stringify({ok:true,results},null,1)+'\n');
 passed=true;console.log(`P393 #126/#127 reply pills + external links PASS · ${inked} samples measured on ink, worst ${worst} px, ${blank} pills without a Chinese glyph on this system (H alone) · ${caught} old faults caught`);
}catch(e){console.error(e);process.exitCode=1;}finally{rec.record('p393-reply',passed);rec.write();await B.close();await fake.stop();await web.stop();rmSync(tmp,{recursive:true,force:true});}
