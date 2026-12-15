// Synthetic v2 cards, matching the 0319 host's signed metadata shape.
import assert from 'node:assert/strict';
import {mkdirSync,writeFileSync} from 'node:fs';
import {randomBytes} from 'node:crypto';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {approvalEnvelopeDigest,b64u} from '../../protocol/wire.js';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch,newPage,navigate,waitFor,waitState,evaluate as ev,shoot,sleep} from './browser.mjs';
const out = join(fileURLToPath(new URL('../../../reports/qa/vr0320-web',import.meta.url)),process.env.TAG||'after');
mkdirSync(out,{recursive:true});
const web=await startWebServer({port:0,publicDir:process.env.AJ_PUBLIC}),host=await startFakeHost(),browser=await launch(),fail=[];
const domain='voice.acme.test', path='/var/tmp/studio';
async function sendCard(kind,lang) {
  const id=randomBytes(16).toString('hex'), tr=(zh,en)=>lang==='zh'?zh:en;
  const source={message_id:null,root_message_id:null,session:String(host.st.epoch),channel:'unknown',time:null,sender:'',
    text:tr('找不到是谁发起的','Unknown source'),verified:false,suspicious:true,history_outside_window:false,initiator:'Agent J',
    task_record:'',chain:[],root:{text:'',message_id:null,channel:'unknown'}};
  const m={t:'elev',kind,id,n:randomBytes(16).toString('hex'),epk:b64u(randomBytes(32)),ttl:120,tries:3,
    passkey_required:kind==='secret',fa:'Y3JlZC0x',fa_s:'local',approval_v:2,revision:1,review_state:'pending'};
  if(kind==='sudo') Object.assign(m,{cmd:'timeout 60 systemctl restart nginx',why:tr('重启网站服务，最多等 60 秒','Restart the web server within a minute'),
    effect:tr('网站会短暂中断','Brief service interruption')+'\n执行目录 / runs in: '+path,interpreter:true,helper_uv:0,v:{has:0,vs:b64u(randomBytes(32))}});
  else Object.assign(m,{name:'AUDIO_SERVICE',purpose:tr('给有声书配音','Narrate a book'),dest:path,
    verify:'GET https://'+domain+'/me · 注意：'+domain+' 不在 Agent J 认识的服务里，认得它再填 / not a service Agent J knows'});
  const details=kind==='sudo'?[m.cmd,m.why,m.effect]:[m.name,m.purpose,m.dest,m.verify];
  m.envelope={v:2,channel:host.channel,session:String(host.st.epoch),request_id:id,revision:1,title:source.text,action:source.text,reason:m.why||m.purpose,
    details:details.join('\n'),effects:[],plan:null,cats:['credentials'],expires_at:Math.floor(Date.now()/1000)+120,source,
    close_intent:kind==='sudo',confirmation_trigger:m.cmd||'',special:{tool:kind==='sudo'?'AdminCommand':'Secret',fields_sha256:'a'.repeat(64)}};
  m.envelope_sha256=await approvalEnvelopeDigest(m.envelope);
  await host.send(m);
  return id;
}
try {
  for(const w of [390,1440]) for(const theme of ['dark','light']) for(const lang of ['zh','en']) {
    host.reset();host.st.prefSet=true;host.st.version='0.31.19';host.st.prefs={appearance:{language:lang,theme}};
    const p=await newPage(browser,w,844,theme,{touch:w===390,allow:[web.url,host.relay+'/']});
    try {
      await navigate(p,host.newPairing(web.url+'?lang='+lang));await waitState(p,'awaiting-approval');await host.approve();await waitState(p,'ready');
      await ev(p,"for(const id of ['phone-env-dismiss','a2hs-ok','confirm-no']){const b=document.getElementById(id);if(b?.offsetParent)b.click()}");
      if (w===390 && lang==='zh' && theme==='dark') {
        const trusted=await ev(p,`import('./js/approval-special541.js').then(m=>{
          const line='执行目录 / runs in: /var/tmp/other';
          return [m.sudoRows(line,false).cwd, m.sudoRows(line+'\\n'+line,true).cwd];
        })`);
        assert.deepEqual(trusted,[null,null],'a legacy host or duplicate marker cannot supply trusted cwd');
      }
      for(const kind of ['sudo','secret']) {
        const tag=[kind,lang,w,theme].join('-'),id=await sendCard(kind,lang);
        await waitFor(p,"document.querySelector('#elev .special-allow541')?.offsetWidth>0 || document.querySelector('#elev-run-main')?.offsetWidth>0");
        await ev(p,"if(!document.querySelector('#elev .special-allow541')?.offsetWidth)document.querySelector('#elev-run-main')?.click()");
        await waitFor(p,"document.querySelector('#elev .special-allow541')?.offsetWidth>0");
        await sleep(350);
        const check=(ok,msg)=>{if(!ok)fail.push(tag+' '+msg)};
        const shot=async name=>writeFileSync(join(out,tag+'-'+name+'.png'),await shoot(p));
        const bounds=await ev(p,`(()=>{
          const b=document.querySelector('#elev .special-allow541'),r=b.getBoundingClientRect();
          return [r.top,r.bottom,document.querySelector('.composer,#composer,#bar')?.getBoundingClientRect().top||innerHeight,
            b.contains(document.elementFromPoint(r.left+r.width/2,r.bottom-3))]})()`);
        check(bounds[0]>=0&&bounds[1]<=bounds[2]+1&&bounds[3],'allow '+bounds);
        if (kind==='sudo') {
          const actions=await ev(p,`(()=>{
            const area=document.querySelector('#elev .box'),clip=area.getBoundingClientRect();
            const bottom=Math.min(innerHeight,clip.top+area.clientTop+area.clientHeight,
              document.querySelector('.composer,#composer,#bar')?.getBoundingClientRect().top||innerHeight);
            return [...area.querySelectorAll('.special-buttons541 button')].map(b=>{
              const {left,right,top,width,height,bottom:y}=b.getBoundingClientRect();
              const x=left+width/2, mid=top+height/2, radius=height/2;
              // At each edge, plus the four corners just inside the rounded ends.
              const hits=[[x,top+2],[x,y-2],[left+2,mid],[right-2,mid],
                [left+radius,top+2],[right-radius,top+2],[left+radius,y-2],[right-radius,y-2]]
                .every(([px,py])=>b.contains(document.elementFromPoint(px,py)));
              return {width,height,top,y,bottom,hits,visible:top>=clip.top+area.clientTop&&y<=bottom&&left>=0&&right<=innerWidth};
            });
          })()`);
          console.log(tag,JSON.stringify(actions));
          check(actions.length===3,'all decisions available');
          actions.forEach((a,i)=>check(a.visible&&a.hits&&a.height>=(i===0?64:52)&&a.width>=44,'decision '+i+' '+JSON.stringify(a)));
        }
        await shot('first');
        await ev(p,"document.querySelector('#elev details').open=true; document.querySelector('#elev-rows').scrollIntoView({block:'center'})");await sleep(200);
        const details=await ev(p,`(()=>{
          const root=document.querySelector('#elev-rows'),warn=root.querySelector('.verify-warning');
          const rows=[...root.querySelectorAll('dt')].map(dt=>[dt.textContent,dt.nextElementSibling.innerText.trim()]);
          return {text:root.innerText, rows, warn:warn&&[warn.textContent,getComputedStyle(warn).color,getComputedStyle(root).color]};
        })()`);
        const local=text=>!(lang==='zh'?/runs in|not a service Agent J knows/i:/执行目录|不在 Agent J 认识/).test(text);
        check(local(details.text),'language');
        if(kind==='sudo') check(details.rows.some(([k,v])=>/^(执行目录|Working directory)$/.test(k)&&v===path),'cwd');
        else check(details.warn?.[0].includes(domain)&&details.warn[1]!==details.warn[2],'domain warning');
        await shot('details');
        await ev(p,"document.querySelector('#elev .auth-full541').click()");
        await waitFor(p,"document.querySelector('#auth-full541[open] pre')?.offsetWidth>0");
        const full=await ev(p,"document.querySelector('#auth-full541 pre').innerText");
        check(local(full)&&full.includes(kind==='sudo'?path:domain),'full text');
        await shot('full');
        await host.send({t:'elev_done',id,result:'denied'});await sleep(250);
        check(await ev(p,"!document.querySelector('#auth-full541[open]')"),'remote dismissal');
        await ev(p,"document.querySelector('#auth-full541[open]')?.close()");
      }
    } finally {await p.dispose();}
  }
} finally {await browser.close();await host.stop();await web.stop();}
console.log(fail.join('\n'));assert.deepEqual(fail,[]);console.log('p0320 cards PASS');
