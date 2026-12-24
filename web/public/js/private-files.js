// Paired Noise controls; v2 files use authenticated ciphertext HTTPS, never plaintext HTTP.
import { ask1, peer, channel, gen, hostId, whenReady } from './session.js';
import { signed, estop } from './controls.js';
import { unb64u, sha256hex } from '../proto/wire.js';
import { t, onLang } from './t.js';
import { registerLayer } from './layers.js';
import { dbGet, signKey } from './store.js';
import { checkOffer, receiveFile, FILE_BUFFER_MAX } from './private-transfer.js';

const fileError = code => Object.assign(new Error(t('p0280.file.' + code)), { code });
export const downloadError = error => error?.code==='budget'?t('p578.file.budget',{mb:FILE_BUFFER_MAX/1_000_000}):error?.code==='claimed'?t('p578.file.claimed'):t('p0280.file.' + (['unsupported','unavailable','changed','invalid','expired'].includes(error?.code) ? error.code : 'failed'));
const transfers=new Map();let active=null;
// A piece can be claimed once, so a verified one stays here until the whole file is ready, it is revoked or the page goes.
const held=new Map();                       // piece card id → {blob, host, release}
let joining=null;                           // the numbered file being fetched: {ids, stop}
export const JOIN_MAX = 1_000_000_000;      // above this the browser is not asked to hold the whole file: save piece by piece
// What this page has learned about an offer: 'done' (it arrived here), 'revoked', 'claimed' or 'expired' (the computer said so).
const ended=new Map();let onEnd=()=>{};
/** Called whenever an offer ends. */
export function onOffers(fn){onEnd=fn;}
/** Why this offer can no longer be downloaded: the above, 'stale' (its time is up), or '' while it still can. */
export const offerEnd=card=>held.has(card.id)?'':ended.get(card.id)||(card.expires<=Date.now()/1000?'stale':'');
function endOffer(card,how){if(how==='done'||how==='revoked'||!ended.has(card.id))ended.set(card.id,how);onEnd();}
export function forgetDownloads(){for(const x of transfers.values())x.controller?.abort();transfers.clear();active=null;held.clear();ended.clear();if(joining)joining.stop=true;if(locator){wipeReady();locator.root.hidden=true;locator.seq++;}}

const readyAgain=card=>{if(!locator?.ready||locator.card?.id!==card.id||locator.ready.host!==hostId())return false;locator.root.hidden=false;return true;};
async function directDownload(card,name,onProgress){
  checkOffer(card);if(!peer.privatefiles2||card.seat!==channel()||!gen())throw fileError('unavailable');
  if(readyAgain(card))return {ready:true};
  if(joining||estop.on)throw fileError('unavailable');
  const kept=held.get(card.id);
  if(kept?.host===hostId()){held.delete(card.id);showReady(card,name,kept.blob);endOffer(card,'done');return {ready:true};}
  const {blob,release}=await pull(card,onProgress);
  showReady(card,name,blob);endOffer(card,'done');void release();
  return {ready:true};
}
/** Fetch the numbered pieces one after another and hand over the original file: each piece is verified on its own, and the
 *  pieces are consecutive ranges of one checked source. An error carries .part (the piece) and .kept (pieces already here);
 *  code 'memory' = this browser cannot hold the whole file, so the caller offers the pieces themselves. */
export async function downloadParts(cards,name,onProgress=()=>{}){
  for(const card of cards)if(!held.has(card.id))checkOffer(card);
  if(!peer.privatefiles2||cards.some(card=>card.seat!==channel())||!gen())throw fileError('unavailable');
  if(readyAgain(cards[0]))return {ready:true};
  if(joining||active||estop.on)throw fileError('unavailable');
  const total=cards.reduce((sum,card)=>sum+card.bytes,0),host=hostId(),run=joining={ids:cards.map(card=>card.id),stop:false};
  const mine=()=>cards.filter(card=>held.get(card.id)?.host===host);
  let part=0;
  try{
    if(total>JOIN_MAX)throw Object.assign(new Error('memory'),{code:'memory'});
    let before=0;
    for(;part<cards.length;part++){
      const card=cards[part];
      if(held.get(card.id)?.host!==host){
        onProgress(before,total,part);
        // The computer keeps two claims open at most: finish the earlier ones before the next.
        for(const done of mine())await held.get(done.id)?.release();
        if(run.stop)throw fileError('changed');
        const got=await pull(card,n=>onProgress(before+n,total,part));
        if(run.stop)throw fileError('changed');
        held.set(card.id,{...got,host});
      }
      before+=card.bytes;onProgress(before,total,Math.min(part+1,cards.length-1));
    }
    const last=held.get(cards.at(-1).id);
    let blob;
    try{blob=new Blob(cards.map(card=>held.get(card.id).blob),{type:'application/octet-stream'});await blob.slice(-1).arrayBuffer();}
    catch{throw Object.assign(new Error('memory'),{code:'memory'});}
    if(blob.size!==total||run.stop)throw fileError(run.stop?'changed':'invalid');
    for(const card of cards)held.delete(card.id);
    showReady(cards[0],name,blob);for(const card of cards)endOffer(card,'done');void last.release();
    return {ready:true};
  }catch(error){throw Object.assign(error,{part,kept:mine().length});}
  finally{if(joining===run)joining=null;}
}
/** Claim, fetch and verify one offer. → {blob, release: tells the computer it arrived (true once acknowledged)} */
async function pull(card,onProgress){
  if(active||estop.on)throw fileError('unavailable');
  const id=hostId(),generation=gen(),record=await dbGet('host'),keypair=await signKey();
  if(!record?.approved||record.channel!==card.seat||!keypair||generation!==gen()||hostId()!==id)throw fileError('changed');
  if(active||estop.on)throw fileError('unavailable');
  const old=transfers.get(card.id);
  if(old&&(old.host!==id||old.sha256!==card.sha256||old.bytes!==card.bytes))throw fileError('changed');
  if(old?.completed)throw fileError('claimed');
  for(const [key,value]of transfers)if(value.expires<=Date.now()/1000)transfers.delete(key);
  if(!old&&transfers.size>=64)throw fileError('unavailable');
  const state=old||{host:id,sha256:card.sha256,bytes:card.bytes,expires:card.expires,transfer:[...crypto.getRandomValues(new Uint8Array(16))].map(x=>x.toString(16).padStart(2,'0')).join('')};
  const controller=new AbortController();state.controller=controller;transfers.set(card.id,state);active=state;
  const timer=setTimeout(()=>controller.abort(),10*60*1000);
  const live=()=>generation===gen()&&hostId()===id&&channel()===card.seat&&!estop.on&&!controller.signal.aborted;
  let bytes;
  try{
    const request={id:card.id,seat:card.seat,claim:true,transfer:state.transfer,...(state.failed?{retry:true}:{})};let result;
    for(;;){
      if(!live())throw fileError('changed');
      result=await ask1(await signed('private_file_get',{request},{t:'private_file_get',request}),'private_file_res',30000);
      if(!live())throw fileError('changed');if(!result.ok&&(result.why==='claimed'||result.why==='gone'))endOffer(card,result.why==='claimed'?'claimed':'expired');if(!result.ok)throw fileError(result.retryable?'failed':result.why==='claimed'?'claimed':result.why==='changed'?'changed':'expired');
      if(!result.pending)break;onProgress(Math.min(card.bytes,Number(result.uploaded)||0)/2,card.bytes);await new Promise(r=>setTimeout(r,500));
    }
    bytes=await receiveFile(card,result,{transfer:state.transfer,keypair,relay:record.relay,live,onProgress:(n,total)=>onProgress(total/2+n/2,total),signal:controller.signal});
    if(!live())throw fileError('changed');
    // A downloaded HTML/SVG file must never execute with this page's paired origin.
    const pdf=card.mime==='application/pdf'&&new TextDecoder().decode(bytes.subarray(0,5))==='%PDF-';
    const blob=new Blob([bytes],{type:pdf?'application/pdf':'application/octet-stream'});bytes.fill(0);bytes=null;
    state.completed=true;
    // Cleanup is best effort after end-to-end verification; it cannot withhold this owner's verified copy.
    const complete={...request,complete:true};let released=false;
    const release=async()=>{
      if(released||hostId()!==id||channel()!==card.seat||!gen()||estop.on)return released;
      try{const answer=await ask1(await signed('private_file_get',{request:complete},{t:'private_file_get',request:complete}),'private_file_res',5000);
        released=answer.t==='private_file_res';}catch{/* the next piece asks again */}   // refused = the offer is already gone
      return released;
    };
    return {blob,release};
  }catch(error){
    state.failed=true;controller.abort();
    throw error instanceof RangeError?Object.assign(new Error('memory'),{code:'memory'}):error;   // no room for this piece; it is not used up
  }finally{clearTimeout(timer);if(bytes)bytes.fill(0);if(active===state)active=null;}
}

export async function downloadFile(card, name, onProgress = () => {}) {
  if(card.transport==='https1')return directDownload(card,name,onProgress);
  if ((!peer.privatefiles1&&!peer.privatefiles2) || card.seat !== channel()) throw fileError('unavailable');
  if (card.bytes > FILE_BUFFER_MAX) throw fileError('budget');
  if (typeof globalThis.showSaveFilePicker !== 'function') throw fileError('unsupported');
  const generation = gen();
  const handle = await showSaveFilePicker({ suggestedName: name });
  const sink = await handle.createWritable();
  const transfer = [...crypto.getRandomValues(new Uint8Array(16))].map(x => x.toString(16).padStart(2, '0')).join('');
  try {
    let offset = 0;
    while (offset < card.bytes) {
      if (!generation || generation !== gen() || card.seat !== channel()) throw fileError('changed');
      const request = { id: card.id, seat: card.seat, transfer, offset };
      const response = await ask1(await signed('private_file_get', { request }, { t: 'private_file_get', request }), 'private_file_res', 20000);
      if (generation !== gen() || !response.ok || response.offset !== offset) throw fileError('expired');
      const bytes = unb64u(response.d);
      if (bytes.length !== Math.min(45056, card.bytes - offset) || response.last !== (offset + bytes.length === card.bytes)
          || await sha256hex(bytes) !== response.sha256) throw fileError('invalid');
      await sink.write(bytes);
      offset += bytes.length;
      onProgress(offset, card.bytes);
    }
    await sink.close();
  } catch (error) {
    await sink.abort();
    throw error;
  }
}

export async function revokeFile(card) {
  if ((!peer.privatefiles1&&!peer.privatefiles2) || card.seat !== channel()) throw fileError('unavailable');
  const request = { id: card.id, seat: card.seat };
  const response = await ask1(await signed('private_file_revoke', { request }, { t: 'private_file_revoke', request }), 'private_file_res');
  if (!response.ok) {
    if(response.why==='gone'&&!held.has(card.id))endOffer(card,'expired');
    throw Object.assign(fileError('expired'), {answered: response.t==='private_file_res'});
  }
  const state=transfers.get(card.id);state?.controller?.abort();transfers.delete(card.id);endOffer(card,'revoked');
  if(locator?.card?.id===card.id){wipeReady();locator.root.hidden=true;}
}

/** Revoke every piece that is still on offer and drop the ones already fetched. */
export async function revokeParts(cards) {
  if ((!peer.privatefiles1&&!peer.privatefiles2) || cards.some(card=>card.seat!==channel())) throw fileError('unavailable');
  if(joining?.ids.includes(cards[0].id))joining.stop=true;
  let last=null,ok=0;
  for(const card of cards){
    // A piece that arrived, or was revoked by an earlier try, is no longer on offer: nothing is left to take back.
    try{await revokeFile(card);ok++;}catch(error){if(!error?.answered)throw error;last=error;if(held.delete(card.id)){ok++;endOffer(card,'revoked');}}
    held.delete(card.id);
  }
  if(!ok&&last)throw last;
}

// A fixed seat page plus opaque fragment is a private locator, never a public endpoint.
let locator;
function wipeReady(){if(locator?.ready){clearTimeout(locator.ready.timer);URL.revokeObjectURL(locator.ready.url);locator.ready=null;}if(locator?.open){locator.open.hidden=true;locator.open.removeAttribute('href');}}
function showReady(card,name,blob){
  const v=locatorView();wipeReady();v.seq++;v.card=card;v.name=name;v.error='';v.busy=false;
  v.ready={blob,url:URL.createObjectURL(blob),host:hostId(),timer:setTimeout(()=>{wipeReady();paintLocator();},120000)};
  v.root.hidden=false;paintLocator();v.save.focus({preventScroll:true});
}
function saveReady(){
  const v=locator,r=v?.ready;if(!r||!gen()||estop.on||v.card.seat!==channel()||r.host!==hostId()){wipeReady();throw fileError('changed');}
  const file=new File([r.blob],v.name,{type:r.blob.type||'application/octet-stream'});
  const ios=/iPhone|iPad|iPod/.test(navigator.userAgent)||(navigator.platform==='MacIntel'&&navigator.maxTouchPoints>1);
  const standalone=navigator.standalone===true||globalThis.matchMedia?.('(display-mode: standalone)').matches;
  if(ios&&standalone&&navigator.canShare?.({files:[file]})&&navigator.share){
    return navigator.share({files:[file],title:v.name}); // synchronous native call within this new explicit tap
  }
  const a=document.createElement('a');a.href=r.url;a.download=v.name;a.rel='noopener';document.body.append(a);a.click();a.remove();
}
function locatorView() {
  if (locator) return locator;
  const root = document.createElement('div'); root.id = 'private-file-locator'; root.className = 'gdlg'; root.setAttribute('data-aj-owner','aj-dialog'); root.hidden = true;
  root.setAttribute('role','dialog'); root.setAttribute('aria-modal','true'); root.setAttribute('aria-labelledby','private-file-title');
  const square = document.createElement('div'); square.className = 'sq'; square.setAttribute('data-aj-owner','aj-dialog');
  const title = document.createElement('h2'); title.id = 'private-file-title'; title.setAttribute('data-aj-owner','aj-dialog');
  const text = document.createElement('p'); text.setAttribute('role','status'); text.setAttribute('data-aj-owner','aj-dialog');
  const actions = document.createElement('div'); actions.className = 'gdlg-row';actions.setAttribute('data-aj-owner','aj-dialog');
  const close = document.createElement('button'); close.type = 'button';close.className='aj-dialog-action';close.setAttribute('data-aj-owner','aj-dialog-action');
  const save = document.createElement('button'); save.type = 'button'; save.className = 'aj-dialog-action aj-dialog-action--primary';save.setAttribute('data-aj-owner','aj-dialog-action'); save.hidden = true;
  const open=document.createElement('a');open.className='aj-dialog-action';open.setAttribute('data-aj-owner','aj-dialog-action');open.target='_blank';open.rel='noopener noreferrer';open.hidden=true;
  const hide = () => { root.hidden = true; locator.seq++;wipeReady();active?.controller?.abort(); };
  close.onclick = hide;
  root.addEventListener('click', e => { if (e.target === root) hide(); });
  const openRow=document.createElement('div');openRow.className='private-file-open';openRow.append(open);
  actions.append(close,save); square.append(title,text,openRow,actions); root.append(square); document.body.append(root);
  locator = {root,title,text,close,save,open,seq:0,card:null,name:'',error:'',busy:false,ready:null};
  registerLayer({element:()=>root,open:()=>!root.hidden,close:hide,rank:50,fallback:()=>document.getElementById('input')});
  save.onclick = async () => {
    if (!locator.card || locator.busy) return;
    if(locator.ready){try{await saveReady();}catch(error){locator.error=downloadError(error);paintLocator();}return;}
    const seq=locator.seq; locator.busy=true; paintLocator();
    try { const result=await downloadFile(locator.card,locator.name,n=>{if(locator.seq===seq){locator.progress=Math.floor(n/locator.card.bytes*100);paintLocator();}}); if(locator.seq===seq&&!result?.ready)hide(); }
    catch (error) { if(locator.seq===seq)locator.error=downloadError(error); }
    finally { if(locator.seq===seq){locator.busy=false;paintLocator();} }
  };
  return locator;
}
function paintLocator() {
  if(!locator)return;
  const v=locator;
  v.title.textContent=t('p0280.file.save'); v.close.textContent=t('p0280.file.close');
  v.text.textContent=(v.name?v.name+' · ':'')+t(v.ready?'p578.file.ready':'p0280.file.locator')+(v.error?' '+v.error:'');
  const supported=v.card?.transport==='https1'&&peer.privatefiles2||typeof globalThis.showSaveFilePicker==='function';
  if(v.card&&!supported)v.text.textContent+=' '+t('p0280.file.unsupported');
  v.save.textContent=v.ready?t('p578.file.saveReady'):v.busy?t('p578.file.preparing',{n:v.progress||0}):t('p0280.file.save'); v.save.disabled=v.busy; v.save.hidden=!v.card||!supported;
  v.open.hidden=!v.ready||v.ready.blob.type!=='application/pdf';if(v.ready){v.open.textContent=t('p578.file.open');v.open.href=v.ready.url;}
}
onLang(paintLocator);
async function openLocator() {
  const match = /^#file=([0-9a-f]{32})$/.exec(location.hash);
  if (!match || (locator && !locator.root.hidden)) return;
  const v=locatorView(),seq=++v.seq;
  Object.assign(v,{card:null,name:'',error:'',busy:false});v.root.hidden=false;paintLocator();v.close.focus({preventScroll:true});
  if (!await whenReady() || (!peer.privatefiles1&&!peer.privatefiles2) || v.seq!==seq) return;
  const request = { id: match[1], seat: channel(), info: true };
  let response;
  try { response = await ask1(await signed('private_file_get', { request }, { t: 'private_file_get', request }), 'private_file_res'); }
  catch { if(v.seq===seq){v.error=t('p0280.file.unavailable');paintLocator();}return; }
  if(v.seq!==seq)return;
  if(!response.ok){v.error=t('p0280.file.expired');paintLocator();return;}
  v.card=response.card;v.name=response.name;paintLocator();
}
if (globalThis.document && globalThis.location) {
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', openLocator, { once: true });
  else void openLocator();
  globalThis.addEventListener('hashchange', openLocator);
  globalThis.addEventListener('pagehide',forgetDownloads);
}
