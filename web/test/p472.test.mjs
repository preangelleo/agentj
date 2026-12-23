import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const css=readFileSync(new URL('../public/app.css',import.meta.url),'utf8');
const rule=s=>s.match(/html\[data-ios="1"\]::before\{([^}]+)\}/)?.[1];
// What the sheet breaks of the contract; [] = one root layer owns the status pixels, whatever the state, theme or page.
const broken=s=>{
 const r=rule(s);if(!r)return ['layer'];
 return Object.entries({
  background:/background:#141414;/.test(r),minHeight:!/min-height/.test(r),transition:/transition:none!important/.test(r),
  top:/top:var\(--vvtop,0px\)/.test(r),height:/height:var\(--ios-safe-top\)/.test(r),
  stateIndependent:!/--(?:pg|state|c-noir|ios-chrome|ios-bottom)/.test(r),
  bodyBand:/html\[data-ios="1"\] \.satband\{display:none\}/.test(s),
 }).filter(([,ok])=>!ok).map(([k])=>k);
};
test('P472 one state-independent root layer owns iPhone status pixels',()=>{
 assert.deepEqual(broken(css),[]);
 // Negative controls: undo each part in the current sheet (the P469 one had no such layer at all).
 const r=rule(css),swap=(a,b)=>{const next=css.replace(a,b);assert.notEqual(next,css);return broken(next);};
 assert.deepEqual(swap('html[data-ios="1"]::before{'+r+'}',''),['layer']);
 assert.deepEqual(swap(r,r.replace('background:#141414','background:var(--state)')),['background','stateIndependent']);
 assert.deepEqual(swap(r,r.replace('transition:none!important','transition:background .2s')),['transition']);
 assert.deepEqual(swap(r,r.replace('var(--vvtop,0px)','0')),['top']);
 assert.deepEqual(swap('html[data-ios="1"] .satband{display:none}',''),['bodyBand']);
});
