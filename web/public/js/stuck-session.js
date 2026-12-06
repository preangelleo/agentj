// 0311 (chairman 12-04): a shared session sat 24 min behind a native menu; only 紧急修复 → 一键修复 freed it. While the
// host's `status` carries `stuck` ({why, s}), the reply card's bottom-left disc becomes 「恢复会话连接」 and every owner Stop
// (api.slash('stop') — the one choke point) starts that same signed `rescue_do {action:"repair"}` instead: one tap, no
// confirm sheet (「点一下帮主人重启会话」); the repair's first step is the hard stop, so Stop keeps its meaning. Not stuck,
// not connected, another session generation or 全部停下 → the disc slot and Stop are exactly as before.
import {t,onLang} from './t.js';
import {isReady,gen} from './session.js';
export const WHYS=['menu','dialog','no_dequeue','idle_unconsumed'];
export const REPAIR='repair';          // what api.slash('stop') answers when Stop became 恢复会话连接
let state=null,generation=null,mine=false;
let H={ready:isReady,gen,estopOn:()=>false,repair:()=>'busy',repairRun:()=>({st:'idle',text:'',why:''}),whyLine:()=>'',toast(){}};
const $=id=>document.getElementById(id);
/** The host's `stuck` field → {why, s} or null. Malformed (not an object, no string `why`, `s` not an integer 0…86400) → not stuck. */
export function sanitize(x){
  if(!x||typeof x!=='object'||Array.isArray(x))return null;
  if(typeof x.why!=='string'||!Number.isSafeInteger(x.s)||x.s<0||x.s>86400)return null;
  return {why:WHYS.includes(x.why)?x.why:'other',s:x.s};
}
/** app.js `case 'status'`: every status says it again; absent = not stuck. */
export function set(x){state=sanitize(x);generation=H.gen();paint();}
export function connection(on){if(!on){state=null;paint();}}
export function isStuck(){
  if(state&&(!H.ready()||generation!==H.gen()))state=null;
  return !!state&&!H.estopOn();
}
export const view=()=>(isStuck()?{...state}:null);
function recover(fromStop){
  const r=H.repair();
  if(r==='started'){mine=true;H.toast(t(fromStop?'p0311.stuck.stop':'p0311.stuck.running'),'info');}
  else H.toast(t('p0311.stuck.busy'),'info');      // this repair (or another 紧急修复 run) is already going: never a second one
  paint();
}
/** api.js slash('stop'): stuck → the repair instead of a plain /stop (REPAIR, so callers skip their 「已请 Agent 停下」); else null. */
export function stopRedirect(){
  if(!isStuck())return null;
  recover(true);
  return REPAIR;
}
function tap(){const b=$('stuck-recover');if(!b||b.hidden||b.disabled||!isStuck())return;recover(false);}
/** rescue.js onChange: the repair moved on — the disc follows; a run started here ends with its own result line. */
export function refresh(){
  const r=H.repairRun();
  if(mine&&(r.st==='ok'||r.st==='fail')){
    mine=false;
    H.toast(r.st==='ok'?(r.text||t('p332.reset.back')):(r.text||H.whyLine(r.why)||t('p0311.stuck.fail')),r.st==='ok'?'info':'warn');
  } else if(mine&&r.st==='idle')mine=false;
  paint();
}
function paint(){
  const b=$('stuck-recover');if(!b)return;
  const run=H.repairRun().st==='run';
  // stays (disabled, turning) while its own repair runs: the restart drops the link, and with it the stuck state
  b.hidden=!(isStuck()||(mine&&run));
  b.disabled=run;
  b.dataset.state=run?'run':'idle';
  b.setAttribute('aria-busy',run?'true':'false');
  const label=t(run?'p0311.stuck.running':'p0311.stuck.recover');
  b.setAttribute('aria-label',label);b.title=label;
}
export function init(hooks={}){
  H={...H,...hooks};
  $('stuck-recover')?.addEventListener('click',tap);
  onLang(paint);paint();
  const tick=setInterval(paint,1000);tick?.unref?.();   // like main-thread.js: a new session generation drops the old word
}
// tests
export function _reset(){state=null;generation=null;mine=false;paint();}
