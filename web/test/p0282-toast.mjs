// Real client screenshots of the exact short/long text boundary. 0284 replaced the character thresholds (Chinese five/six, half-width
// ten/eleven) by the rendered font: a status is a circle exactly while its one line fits inside it (ui.js circleFits). So the
// boundary is found here by growing the same words letter by letter, and each side of it is measured apart from the product code.
import assert from 'node:assert/strict';
import {mkdirSync,writeFileSync} from 'node:fs';
process.env.P541_LIBRARY='1';const H=await import('./p541.mjs');const {sleep,shoot}=await import('./browser.mjs');
const out=process.env.P0282_TOAST_OUT||'reports/qa/p0282-air-web/toast';mkdirSync(out,{recursive:true});const rows=[];
const WORDS={zh:'已经全部完成可以回来看结果了',en:'Completed all of the tasks'},KNOWN={zh:'已完成发送',en:'Completed!'};
try{const p=await H.setup(390,844,'light');await H.fake.askDone(H.currentCard().id,'deny');await H.ev(p,`document.fonts.ready.then(()=>1)`);
 // the circle's inner width, from the sheet's own circle, and the words' width in the notice's font: neither uses circleFits
 const measure=async text=>{await H.ev(p,`import('./js/ui.js').then(m=>{m.toast(${JSON.stringify(text)},120000)})`);await sleep(180);
  return H.ev(p,`(()=>{const t=document.getElementById('toast'),b=t.querySelector('.nt-body'),r=t.getBoundingClientRect(),s=getComputedStyle(b);
   const w=document.createElement('span');w.textContent=b.textContent;w.style.cssText='position:fixed;left:-9999px;white-space:pre;letter-spacing:'+s.letterSpacing;w.style.font=s.font;document.body.append(w);const words=w.getBoundingClientRect().width;w.remove();
   const c=document.createElement('div');c.className='toast circle';c.style.cssText='visibility:hidden;transition:none';c.setAttribute('data-aj-owner','aj-notice');document.body.append(c);const k=getComputedStyle(c),inner=parseFloat(k.width)-(k.boxSizing==='border-box'?parseFloat(k.paddingLeft)+parseFloat(k.paddingRight):0);c.remove();
   return {circle:t.classList.contains('circle'),square:t.classList.contains('square'),nowrap:s.whiteSpace==='nowrap',center:r.x+r.width/2,width:r.width,height:r.height,words,inner,clipped:t.scrollWidth>t.clientWidth+1||t.scrollHeight>t.clientHeight+1,text:b.textContent};})()`);};
 const verify=(g,text,shape)=>{assert.equal(g.text,text,'the words are never cut');assert.equal(g[shape],true,JSON.stringify(g));assert.notEqual(g.circle,g.square);assert.equal(g.clipped,false,JSON.stringify(g));assert.ok(Math.abs(g.center-195)<2);
  if(shape==='circle'){assert.equal(g.nowrap,true);assert.ok(Math.abs(g.width-g.height)<1);assert.ok(g.words<=g.inner+.5,JSON.stringify(g));}else assert.ok(g.words>g.inner-.5,JSON.stringify(g));};
 for(const language of ['zh','en']){
  verify(await measure(KNOWN[language]),KNOWN[language],'circle');
  const letters=[...WORDS[language]],seen=[];
  for(let n=2;n<=letters.length;n++){const text=letters.slice(0,n).join('').trimEnd();if(seen.at(-1)?.text===text)continue;const g=await measure(text);verify(g,text,g.circle?'circle':'square');seen.push({...g,file:null});
   const edge=seen.length>1&&seen.at(-2).circle&&g.square;
   if(edge){for(const [row,shape] of [[seen.at(-2),'circle'],[g,'square']]){await measure(row.text);const file=out+'/'+language+'-'+shape+'.png';writeFileSync(file,await shoot(p));rows.push({language,shape,...row,file});}}
  }
  const flips=seen.filter((g,i)=>i&&g.circle!==seen[i-1].circle).length;
  assert.equal(seen[0].circle,true);assert.equal(seen.at(-1).square,true);assert.equal(flips,1,language+' one boundary: circles before it, squares after it');
 }await p.dispose();}finally{writeFileSync(out+'/result.json',JSON.stringify({rows},null,2));await H.B.close();await H.fake.stop();await H.web.stop();}
assert.equal(rows.length,4);
console.log('PASS p0282-toast 4 cases: the last circle and the first square, Chinese and half-width: '+rows.map(r=>r.text+'='+r.shape).join(' · '));
