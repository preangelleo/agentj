// P461: every notice text the page can show, through the real component in 390px strips + a real encrypted send.
// The corpus is read from the current source on every run (each toast / notify call and the dictionary keys in it), so a new notice
// is covered the day it is written and nothing depends on a kept report. The old P461 before / after strips were a one-time comparison.
import assert from 'node:assert/strict';
import {mkdirSync,readFileSync,readdirSync,writeFileSync} from 'node:fs';
import {join} from 'node:path';
import words from '../public/i18n.js';   // the dictionary the page ships
import {startWebServer,PUBLIC_DIR} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch,newPage,navigate,evaluate,waitState,waitFor,shoot,sleep} from './browser.mjs';
const out='reports/qa/p461';mkdirSync(out,{recursive:true});
/** The argument text of a call whose '(' is at `at`: brackets counted, quoted strings skipped. */
function argsOf(src,at){let depth=0,quote='';for(let i=at;i<src.length;i++){const c=src[i];if(quote){if(c==='\\')i++;else if(c===quote)quote='';continue;}if(c==='"'||c==="'"||c==='`')quote=c;else if('([{'.includes(c))depth++;else if(')]}'.includes(c)&&!--depth)return src.slice(at+1,i);}return '';}
function inventory(){
 const files=['app.js',...readdirSync(join(PUBLIC_DIR,'js')).filter(f=>f.endsWith('.js')&&!f.startsWith('locale-')).map(f=>'js/'+f)],rows=[];
 for(const file of files){const src=readFileSync(join(PUBLIC_DIR,file),'utf8');
  for(const m of src.matchAll(/(?<![\w$])(?:toast|notify|executionToast|toastAction|noticeSheet)\(/g)){
   if(/function\s+$/.test(src.slice(Math.max(0,m.index-12),m.index)))continue;
   const args=argsOf(src,m.index+m[0].length-1),keys=[...new Set([...args.matchAll(/['"]([A-Za-z][\w-]*(?:\.[\w-]+)+)['"]/g)].map(k=>k[1]))].filter(k=>typeof words.zh[k]==='string'&&typeof words.en[k]==='string');
   if(keys.length)rows.push({id:'N'+String(rows.length+1).padStart(3,'0'),site:file+':'+src.slice(0,m.index).split('\n').length,glance:/glance\s*:\s*true/.test(args)||m[0].startsWith('noticeSheet'),samples:keys.map(key=>({key,after:{zh:words.zh[key],en:words.en[key]}}))});
  }}
 return rows;
}
const rows=inventory();writeFileSync(out+'/inventory.json',JSON.stringify(rows,null,2)+'\n');
const cases=rows.flatMap(r=>r.samples.map(s=>({...s,id:r.id,site:r.site,glance:r.glance})));
// The scan itself is checked: known notices from two files are in it, and each is a whole sentence in both languages.
for(const key of ['elev.net','pk.failed','set.shotDenied'])assert.ok(cases.some(c=>c.key===key),'the corpus found '+key);
assert.ok(rows.length>=200&&cases.every(c=>c.after.zh.trim()&&c.after.en.trim()),`the corpus covers the page's notices (${rows.length} calls, ${cases.length} texts)`);
const after=await startWebServer(),fake=await startFakeHost(),B=await launch();
const results=[];let checks=0;const check=(v,m)=>{assert.ok(v,m);checks++;};
const q=JSON.stringify;
try{for(const theme of ['light','dark'])for(const lang of ['zh','en']){
 const phase='after',web=after;
 const tag=`${lang}-${theme}-${phase}`,p=await newPage(B,390,844,theme,{touch:true,allow:[web.url,fake.relay+'/']});
 try{
  fake.reset();fake.st.prefs={appearance:{language:lang,theme},voice:{speak_replies:false,wake_enabled:false},agent:{session_mode:'shared'}};
  await navigate(p,fake.newPairing(web.url+'?lang='+lang));await waitState(p,'awaiting-approval');await fake.approve();await waitState(p,'ready');
  await evaluate(p,`document.getElementById('phone-env-dismiss')?.click();document.getElementById('a2hs-ok')?.click();document.documentElement.dataset.theme=${q(theme)};`);
  await fake.addTurn({k:'phone',text:'P461 local send check'},'Choose: [Send](reply:好的就这么办)');
  await waitFor(p,`document.querySelector('#words .rbtn')`);
  await evaluate(p,`document.querySelector('#words .rbtn').click()`);
  await waitFor(p,`document.getElementById('toast').classList.contains('on')`);
  check(fake.st.says.some(m=>m.text==='好的就这么办'),tag+' actual Noise say received');
  const sent=await evaluate(p,`(()=>{const n=document.getElementById('toast'),r=n.getBoundingClientRect();return {text:n.textContent,shape:n.classList.contains('circle')?'circle':n.classList.contains('square')?'square':'rect',cx:r.x+r.width/2,cy:r.y+r.height/2};})()`);
  {check(sent.text===(lang==='zh'?'已发送':'Sent'),tag+' single sent status');check(sent.shape==='circle',tag+' sent circle');check(Math.abs(sent.cx-195)<2&&Math.abs(sent.cy-422)<2,tag+' sent centred');}
  writeFileSync(`${out}/${tag}-send.png`,await shoot(p));
  await waitFor(p,`!document.getElementById('toast').classList.contains('on')`,3000);
  // Exercise the current renderer on the actual reader and settings surfaces, preserving ownership and exact text.
  {
   const probes=await evaluate(p,`(async()=>{const u=await import('./js/ui.js');let out=[];for(const surface of ['body','settings','rd']){const page=surface==='body'?null:document.getElementById(surface);if(page)page.hidden=false;const n=u.notify({shape:'circle',text:'Keep this complete explanation for the owner.',ms:2200});const r=n.getBoundingClientRect();out.push({surface,parent:n.parentElement===document.body,shape:n.classList.contains('square'),text:n.textContent,w:r.width,h:r.height,cx:r.x+r.width/2,cy:r.y+r.height/2,sw:n.scrollWidth,cw:n.clientWidth,pe:getComputedStyle(n).pointerEvents,bg:getComputedStyle(n).backgroundColor,fg:getComputedStyle(n).color});if(page)page.hidden=true;}u.notify({shape:'circle',text:'x'.repeat(80)+' '+ 'details '.repeat(200),ms:2200});out.push({long:true,over:document.getElementById('toast').scrollWidth<=document.getElementById('toast').clientWidth});return out;})()`);
   for(const g of probes){if(g.long){check(g.over,tag+' long unbroken text wraps');continue;}check(g.parent&&g.shape&&Math.abs(g.cx-195)<2&&Math.abs(g.cy-422)<2&&g.w<=350&&g.sw<=g.cw,tag+' square centred '+JSON.stringify(g));check(g.pe==='none',tag+' ordinary square does not intercept underlying controls');check(g.text==='Keep this complete explanation for the owner.',tag+' no truncation');}
   await evaluate(p,`import('./js/ui.js').then(u=>u.notify({text:'A complete reason, without truncation.',shape:'circle',ms:1800}))`);
   await waitFor(p,`!document.getElementById('toast').classList.contains('on')`,2400);
   check(true,tag+' original auto dismissal');
  }
  // A 390px-wide component strip per case. Each row retains the real renderer/classes/tokens; only its coordinate
  // origin moves into a labelled 390px cell so every baseline/current call fits a reviewable contact sheet.
  // The page stays in the DOM, only unpainted: placing a notice asks the page which layer is on top.
  await evaluate(p,`(async()=>{for(const n of document.body.children)n.style.setProperty('display','none','important');document.body.style.cssText='display:block;overflow:auto;height:auto;min-height:0;margin:0';document.documentElement.style.cssText='overflow:auto;height:auto';window.U=await import('./js/ui.js');window.sourceToast=document.getElementById('toast');sourceToast.style.display='';sourceToast.style.visibility='hidden';})()`);
  for(let at=0;at<cases.length;at+=16){
   const chunk=cases.slice(at,at+16).map(c=>({id:c.id,key:c.key,text:c[phase][lang].replace(/\{\w+\}/g,'2'),glance:c.glance}));
   const facts=await evaluate(p,`(()=>{document.querySelectorAll('.p461-cell').forEach(n=>n.remove());const facts=[];for(const c of ${q(chunk)}){const n=U.notify({kind:'info',shape:'circle',text:c.text,glance:c.glance,ms:2200});clearTimeout(n._t);const cell=document.createElement('section');cell.className='p461-cell';cell.style.cssText='position:relative;width:390px;height:360px;box-sizing:border-box;border-bottom:1px solid var(--ink);overflow:hidden;background:var(--pg)';const label=document.createElement('div');label.textContent=c.id+' / '+c.key;label.style.cssText='padding:8px 12px;font:12px sans-serif;color:var(--ink);overflow-wrap:anywhere';cell.append(label);const copy=n.cloneNode(true);copy.id='';copy.style.removeProperty('visibility');copy.style.transition='none';copy.style.position='absolute';if(copy.classList.contains('rect')){copy.style.cssText+=';left:20px;top:auto;bottom:12px;width:350px';}else{copy.style.left='50%';copy.style.top='50%';}cell.append(copy);document.body.append(cell);const b=copy.querySelector('.nt-body');facts.push({id:c.id,key:c.key,text:b.textContent,shape:copy.classList.contains('circle')?'circle':copy.classList.contains('square')?'square':'rect',sw:copy.scrollWidth,cw:copy.clientWidth});}return facts;})()`);
   for(let i=0;i<facts.length;i++){const f=facts[i],c=chunk[i];check(f.text===c.text.replaceAll('`',''),tag+' full corpus text '+f.id+'/'+f.key);check(f.shape==='circle'||f.shape==='square',tag+' A placement '+f.id);check(f.sw<=f.cw+1,tag+' no horizontal clipping '+f.id);}
   const file=`${tag}-${String(at/16+1).padStart(2,'0')}.png`;
   writeFileSync(out+'/'+file,await shoot(p,null,{full:true}));
   results.push({tag,file,cases:chunk.map(c=>({id:c.id,key:c.key})),facts});
  }
  console.log('PASS',tag,cases.length,'cases');
 }finally{await p.dispose();}
}}finally{await B.close();await fake.stop();await after.stop();}
writeFileSync(out+'/results.json',JSON.stringify({combined:JSON.parse(readFileSync('web/public/version.json','utf8')).combined,checks,callSites:rows.length,cases:cases.length,scope:'390px isolated Chromium; contact strips replay real component, send uses paired fake host; no physical phone claim',results},null,2));
let html='<!doctype html><meta charset="utf-8"><title>P461 notices</title><style>body{font:16px sans-serif;background:#faf9f5;color:#252521}img{width:390px}h2{position:sticky;top:0;background:#faf9f5;padding:8px}</style><h1>P461 · 390px notices</h1><p>Each labelled row is one notice call / dictionary key of the current source, through the current component. Send screenshots use the real local encrypted send path.</p>';
for(const theme of ['light','dark'])for(const lang of ['zh','en']){html+=`<h2>${lang} / ${theme}</h2><img src="${lang}-${theme}-after-send.png">`;for(let i=1;i<=Math.ceil(cases.length/16);i++)html+=`<img loading="lazy" src="${lang}-${theme}-after-${String(i).padStart(2,'0')}.png">`;}
writeFileSync(out+'/index.html',html);console.log('P461',checks,'checks PASS');
