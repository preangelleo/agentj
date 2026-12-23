// Only Host-generated system metadata offers the existing allowlisted repair control.
import {mk} from './ui.js';
import {t} from './t.js';
import {copyable} from './copycode.js';
import {OLD_UPDATER_FIX} from './old-updater-line.js';
export function repairOf(page) {
 const s=page?.source,c=page?.card;
 if(!s||s.quote||s.via||s.forward||page.assist||page.end==='open')return false;
 if(s.k==='sys')return ['reconnect','upgrade_guide'].includes(s.repair);
 if(s.k!=='cmd'||c?.cmd!=='update')return false;
 return c.repair==='upgrade_guide'?c.kind==='error':c.repair==='reconnect'&&['ok','error'].includes(c.kind);
}
export const replyName=(page,normal)=>repairOf(page)?'AgentJ':normal;
const upgradeGuide = 'https://agentj.app/docs/install/#upgrade-failed';
const LEGACY_DOWNLOAD = [
 ['自动升级未完成，原因：download_failed','自动升级未完成，主机未能准备升级安装包'],
 ['Automatic update did not complete (download_failed)','Automatic update did not complete (could not prepare the release package)'],
];
const LEGACY_LAUNCH = [
 ['主机未能启动升级。 主机重新连上后，在这台遥控器发 /update。','主机未能启动后台升级任务。请稍后在这台遥控器再发 /update。'],
 ['The host could not start the upgrade. Once the host reconnects, send /update.','The host could not start the background upgrade job. Try /update again in a moment.'],
 ['主机尚未确认升级结果。 主机重新连上后，在这台遥控器发 /update。','主机尚未确认升级结果。请稍后在这台遥控器再发 /update。'],
 ['The host has not confirmed the upgrade result. Once the host reconnects, send /update.','The host has not confirmed the upgrade result. Try /update again in a moment.'],
];
function repairAction(page) {
 return page.source.k==='sys'?page.source.repair:page.card.repair;
}
export function legacyUpgradeWords(page) {
 if(!repairOf(page)||repairAction(page)!=='reconnect'||typeof page.reply!=='string')return null;
 if(page.source.k==='cmd'&&page.card.kind!=='error')return null;
 const pairs=page.source.k==='sys'?LEGACY_DOWNLOAD:LEGACY_LAUNCH;
 const swap=pairs.find(([before])=>page.reply.startsWith(before));
 return swap?swap[1]+page.reply.slice(swap[0].length):null;
}
export function upgradeGuideWords(page) {
 if(!repairOf(page))return null;
 const legacy=legacyUpgradeWords(page);
 if(!legacy&&repairAction(page)!=='upgrade_guide')return null;
 // Keep the fixed URL in the stored receipt for text-only clients. The browser has the guide button.
 return (legacy||page.reply||'')
  .replace(/\[([^\]\r\n]+)\]\(https:\/\/agentj\.app\/docs\/install\/#upgrade-failed\)/g,'$1')
  .replaceAll(': '+upgradeGuide,'.').replaceAll('：'+upgradeGuide,'。').replaceAll(upgradeGuide,'');
}
function guideLink() {
 const link=mk('a','aj-upgrade-repair-guide',t('p0353.repair.guide'),'aj-reply');
 link.href=upgradeGuide;link.target='_blank';link.rel='noopener noreferrer';
 return link;
}
function repairGuide(page) {
 const s=page.source;
 if(s.via||s.forward||page.reply?.includes(upgradeGuide))return null;
 if(s.k!=='sys'&&page.card?.kind!=='error')return null;
 return guideLink();
}
// 0.30.47-0.30.65 on Linux: the host's own updater wrote its dependency cache with the service umask (0002 on Ubuntu) and
// then refused those files, on every attempt. A newer package cannot change the updater that installs it, so this page
// (always the newest) shows the one terminal line. The host version is the connection's own; the words are that host's fixed
// vocabulary, used only to narrow the match. Those words read like tampering, so the card says in plain words what most
// likely happened (the page cannot see the sub-reason: never a promise) and keeps the host's own text one tap away.
// The line is a constant (old-updater-line.js). 「执行」 exists only behind that file's switch and while this remote may use
// the web terminal (termcommands.js fixedLine: the 「!」 path with `run`, the host's own signed confirm); otherwise copy
// only: nothing is sent to the host.
export {OLD_UPDATER_FIX};
export const OLD_UPDATER_WORDS=['install_artifact_changed','已校验的安装包在安装前被改动或替换','the verified package changed or was replaced before installing'];
export function oldUpdaterFixOf(page,hostVersion) {
 if(!repairOf(page)||page.source.via||page.source.forward)return false;
 if(page.source.k==='cmd'&&page.card.kind!=='error')return false;
 const m=/^0\.30\.(\d{1,3})$/.exec(typeof hostVersion==='string'?hostVersion:'');
 if(!m||+m[1]<47||+m[1]>65)return false;
 return typeof page.reply==='string'&&OLD_UPDATER_WORDS.some(w=>page.reply.includes(w));
}
// A card drawn this way stays this way while the page lives (memory only: page id → the host version it was drawn for). After
// the update the connection reports the new version; the same page must not turn back into the alarming sentence. The marks
// of the page are checked again with the remembered version, so memory alone never keeps a card.
const drawn=new Map();
function oldCardVersion(page,hostVersion) {
 if(oldUpdaterFixOf(page,hostVersion)){
  if(Number.isInteger(page.id)){drawn.delete(page.id);drawn.set(page.id,hostVersion);while(drawn.size>64)drawn.delete(drawn.keys().next().value);}
  return hostVersion;
 }
 const v=Number.isInteger(page?.id)?drawn.get(page.id):undefined;
 return v&&oldUpdaterFixOf(page,v)?v:null;
}
/** The card's own words instead of the old host's (relay.js: the page, reading aloud, the reader); null = the host's text. */
export function oldUpdaterWords(page,hostVersion) {
 const v=oldCardVersion(page,hostVersion);
 return v?t('p0371.oldfix.why',{v}):null;
}
function paintOldUpdaterFix(box,page,ctx) {
 // The reply's own code block: one line that scrolls sideways, so a wrap is never read as a space when typed by hand.
 // Its buttons stand at the end of the code's own row (the reply code block's bar), never on top of a character: a bar above it
 // cost 48 px, and with the 20 px page gutter (0.30.84 r2) the line fell under the fold of a phone's first screen.
 const fix=mk('div','cmdresume'),block=mk('div','codeblock'),bar=mk('div','bar'),pre=mk('pre'),code=mk('code','',OLD_UPDATER_FIX);
 const copy=copyable(code).querySelector('button');copy.classList.add('copy');
 fix.dataset.oldUpdaterFix='1';pre.dataset.lang='sh';pre.append(code);bar.append(pre,copy);block.append(bar);
 if(pre.style)Object.assign(pre.style,{flex:'1 1 0px',paddingLeft:'0'});   // the code takes what is left and scrolls inside it; the buttons keep their 44 px
 fix.append(block);box.append(fix);
 // 「执行」 only while the host is still one of those versions (live), and only if the terminal module offers it
 fix.dataset.run=oldUpdaterFixOf(page,ctx.hostVersion?.())&&ctx.runLine?.(block,page)===true?'1':'0';
 box.append(guideLink());
 // The host's own message, whole and unchanged (textContent): folded, never dropped.
 const raw=mk('details','cmdresume');raw.dataset.oldUpdaterRaw='1';
 raw.append(mk('summary','',t('p0371.oldfix.raw'),'aj-reply'),mk('p','',page.reply));box.append(raw);
}
function repairDetails(box,command,guide) {
 const more=mk('details','cmdresume');
 more.append(mk('summary','',t('p339.details'),'aj-reply'));
 if(guide)more.append(guide);
 more.append(copyable(mk('code','',command)));box.append(more);
}
export function paintRepair(box,page,ctx) {
 if(!repairOf(page))return false;
 // 「修复连接」 restarts the link to the relay; this failure is in the updater, with the link up: not offered on this card.
 if(oldCardVersion(page,ctx.hostVersion?.())){paintOldUpdaterFix(box,page,ctx);return true;}
 if(repairAction(page)==='upgrade_guide'||legacyUpgradeWords(page)){
  const b=mk('button','cmdundo',t('p0353.repair.guide'),'aj-reply');b.type='button';b.dataset.repair='upgrade_guide';
  b.addEventListener('click',()=>window.open(upgradeGuide,'_blank','noopener,noreferrer'));
  box.append(b);
  repairDetails(box,'agentj update check');
  return true;
 }
 const guide=repairGuide(page);
 if(guide&&page.source.k==='cmd')box.append(guide);
 const b=mk('button','cmdundo',t('p0284.repair.button'),'aj-reply');b.type='button';b.dataset.repair='reconnect';
 const blocked=!ctx.ready()?t('p0284.repair.offline'):!ctx.supported()?t('p0284.repair.unsupported'):'';
 b.disabled=!!blocked;
 b.addEventListener('click',()=>{if(ctx.ready()&&ctx.supported())ctx.run();});
 box.append(b);
 if(blocked)box.append(mk('p','small',blocked));
 repairDetails(box,'agentj doctor --reconnect',page.source.k==='sys'?guide:null);
 return true;
}
// 0.30.7: a Codex sandbox refusal caused by the owner's own config.toml carries the host's typed card.fix — never inferred
// from the page's text (the notice also shows the terminal commands). One button: the signed cmd_run by NAME + Face ID.
// 0311: the same for a start refused for the work folder (work_root_default).
export const FIX = 'codex_full_access';
const FIXES = { codex_full_access: 'p0307.fix', work_root_default: 'p0311.wr' };
export function fixName(page) {
 const s=page?.source,c=page?.card;
 if(!s||s.quote||s.via||s.forward||page.assist||page.end==='open')return false;
 return s.k==='sys'&&!!c&&typeof c==='object'&&Object.hasOwn(FIXES,c.fix)?c.fix:false;
}
export function fixOf(page) { return !!fixName(page); }
export function fixResultText(m,name=FIX) {
 const k=FIXES[name]||FIXES[FIX];
 if(m?.ok&&m.unchanged)return t(k+'.already');
 if(!m?.ok&&(m?.why==='not_needed'||m?.why==='not_offered')&&name==='work_root_default')return t('p0311.wr.notNeeded');
 if(m?.ok&&m.restart==='requested')return t(k+'.restarting');
 if(m?.ok)return t(k+'.manual');
 return t(k+'.failed');
}
export function paintFix(box,page,ctx) {
 const name=fixName(page);
 if(!name)return false;
 const k=FIXES[name];
 const b=mk('button','cmdundo',t(k+'.button'),'aj-reply');b.type='button';b.dataset.fix=name;
 const blocked=!ctx.ready()?t('p0284.repair.offline'):!ctx.supported(name)?t(k+'.unsupported'):'';
 b.disabled=!!blocked;
 b.addEventListener('click',async()=>{
  if(!ctx.ready()||!ctx.supported(name)||b.dataset.busy)return;
  b.dataset.busy='1';b.disabled=true;
  try{const m=await ctx.run(name);if(m?.why!=='cancel')ctx.say(fixResultText(m,name));}
  finally{delete b.dataset.busy;b.disabled=!ctx.ready()||!ctx.supported(name);}
 });
 box.append(b);
 if(blocked)box.append(mk('p','small',blocked));
 return true;
}
