// P494: before/after phone receipts, actual host-generated startup guidance, local Noise fixture only.
import assert from 'node:assert/strict';
import {mkdirSync,writeFileSync} from 'node:fs';
import {execFileSync} from 'node:child_process';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch,newPage,navigate,waitFor,waitState,evaluate,shoot} from './browser.mjs';
const out=process.env.P494_OUT?new URL(process.env.P494_OUT.replace(/\/$/,'')+'/',new URL('file://'+process.cwd()+'/')):new URL('../../../reports/qa/p494/',import.meta.url);mkdirSync(out,{recursive:true});
// ADR-P0331 / P0335 (0.30.21+): system and automation records left the main timeline for 「后台动态」 (command menu →
// /background). Opens that page, expands one record and copies its reply the way an owner does (select + Ctrl+C).
async function backgroundRecord(p,id,shot){
 await evaluate(p,`document.getElementById('slashBtn').click()`);await waitFor(p,`!!document.getElementById('backgroundCommandEntry')`);
 await evaluate(p,`document.getElementById('backgroundCommandEntry').click()`);
 await waitFor(p,`!document.getElementById('silent').hidden && !!document.querySelector('#silentList details[data-id="${id}"]')`);
 const r=await evaluate(p,`(()=>{const d=document.querySelector('#silentList details[data-id="${id}"]');if(!d.open)d.querySelector('summary').click();d.scrollIntoView({block:'nearest'});
  const said=d.querySelector('.rep:not(.pre)')||d.querySelector('.l'),g=document.createRange(),s=getSelection();g.selectNodeContents(said);s.removeAllRanges();s.addRange(g);
  return {title:document.getElementById('silentTitle').textContent,source:d.querySelector('.s').textContent,line:d.querySelector('.l').textContent,input:d.querySelector('.full')?.textContent??'',pre:d.querySelector('.rep.pre')?.textContent??'',reply:said.textContent}})()`);
 for(const type of ['keyDown','keyUp'])await p.send('Input.dispatchKeyEvent',{type,key:'c',code:'KeyC',windowsVirtualKeyCode:67,modifiers:2,...(type==='keyDown'?{commands:['copy']}:{})});
 r.copied=(await evaluate(p,`navigator.clipboard.readText()`)).replace(/\r\n/g,'\n');
 if(shot)writeFileSync(shot,await shoot(p,''));
 await evaluate(p,`document.getElementById('silentClose').click()`);await waitFor(p,`document.getElementById('silent').hidden`);
 return r;
}
const web=await startWebServer(),fake=await startFakeHost(),B=await launch();const checks=[];
try {
 for (const lang of ['zh','en']) {
  fake.reset();const p=await newPage(B,390,844,'light',{touch:true,allow:[web.url,fake.relay+'/']});
  await navigate(p,fake.newPairing(web.url+'?lang='+lang));await waitState(p,'awaiting-approval');await fake.approve();await waitState(p,'ready');
  for (const stage of ['before','after']) {
   const text=stage==='before' ? (lang==='zh'?'没清成：桌面终端未提供安全输入通道（no_exact_pane）':'No change: the desktop terminal has no safe input channel (no_exact_pane)') :
    (lang==='zh'?'没清成：无法安全控制这段桌面对话。请在 Agent J 主机上当前的 Claude Code 终端运行 /compact；以后可在手机设置中把「会话模式」改为「独立会话」，由 Agent J 管理新会话。':'No change: this desktop conversation cannot be controlled safely. Run /compact in its Claude Code terminal on the computer; for future phone controls, choose Use a separate session in Settings so Agent J manages the new session.');
   // A plain system notice is read in 「后台动态」; only the notices with a recovery button below stay on the main page.
   const t=await fake.addTurn({k:'sys',text:''},text,'done'),r=await backgroundRecord(p,t.id,new URL(`${stage}-compact-${lang}.png`,out));
   assert.ok(r.reply.endsWith(text)&&r.copied.endsWith(text),'the whole notice, readable and copyable '+JSON.stringify(r));
   assert.equal(r.reply.includes('no_exact_pane'),stage==='before');
   assert.equal(await evaluate(p,`document.getElementById('pg').textContent`),'0 / 0','no main page for it');
  }
  for (const stage of ['before','after']) {
   const note=stage==='before'?(lang==='zh'?'OpenCode 还没准备好，这条消息没有交给它。':'OpenCode is not ready. Your message was not delivered.'):
    execFileSync(process.env.AJ_PYTHON||'python3',['-c',`from agentj.startup_help import guidance; print(guidance('opencode','listen','${lang}'))`],{env:{...process.env,PYTHONPATH:'agentjarvis/host'}}).toString().trim();
   await fake.addTurn({k:'sys',text:''},note,'done',{recovery:'restart_session'});
   await waitFor(p,`document.getElementById('words').textContent.includes(${JSON.stringify(stage==='after'?'AJ_START_OPENCODE_LISTEN':lang==='zh'?'OpenCode 还没准备好':'OpenCode is not ready')})`,5000);
   const recoveryVisible=await evaluate(p,`!!document.querySelector('#cmdx [data-recovery="restart_session"]')`);
   if(!recoveryVisible)console.log('P494_RECOVERY_DIAGNOSTIC',JSON.stringify({lang,stage,turn:fake.st.turns.at(-1),dom:await evaluate(p,`({words:document.getElementById('words').textContent,cmdx:document.getElementById('cmdx').outerHTML,state:window.__ajState})`)}));
   assert.equal(recoveryVisible,true);

   if(stage==='after'){
    for(const wanted of ['PATH','HOME','AJ_START_OPENCODE_LISTEN','unknown']) assert.equal(await evaluate(p,`document.getElementById('words').textContent.includes(${JSON.stringify(wanted)})`),true,'unknown guidance retains '+wanted);
    // The Ark path is the registry's current one (ai_route.domestic_routes); `agentj provider ark` is no longer offered.
    for(const unwanted of ['agentj agent switch opencode --preset ark --plan agent','agentj provider bailian','Kimi']) assert.equal(await evaluate(p,`document.getElementById('words').textContent.includes(${JSON.stringify(unwanted)})`),false,'unknown cause never infers provider trouble: '+unwanted);
   }
   writeFileSync(new URL(`${stage}-startup-${lang}.png`,out),await shoot(p,''));
  }
  for(const reason of ['network','region','auth']){
   const note=execFileSync(process.env.AJ_PYTHON||'python3',['-c',`from agentj.startup_help import guidance; print(guidance('opencode','listen','${lang}',reason='${reason}'))`],{env:{...process.env,PYTHONPATH:'agentjarvis/host'}}).toString().trim();
   await fake.addTurn({k:'sys',text:''},note,'done',{recovery:'restart_session'});
   await waitFor(p,`document.getElementById('words').textContent.includes(${JSON.stringify(note.split('\n')[0])})`,5000);
   assert.equal(await evaluate(p,`!!document.querySelector('#cmdx [data-recovery="restart_session"]')`),true);
   for(const wanted of ['PATH','HOME'])assert.equal(await evaluate(p,`document.getElementById('words').textContent.includes(${JSON.stringify(wanted)})`),true);
   for(const provider of ['agentj agent switch opencode --preset ark --plan agent','agentj provider bailian','Kimi'])assert.equal(await evaluate(p,`document.getElementById('words').textContent.includes(${JSON.stringify(provider)})`),reason!=='auth','actual structured reason controls provider guidance: '+reason+'/'+provider);
   writeFileSync(new URL(`structured-${reason}-startup-${lang}.png`,out),await shoot(p,''));
  }
  checks.push(lang+': compact recovery, original unknown startup guidance, actual network/region provider guidance and auth negative visible');
 }
} finally {await B.close();await fake.stop();await web.stop();}
writeFileSync(new URL('phone.json',out),JSON.stringify({ok:true,checks},null,2)+'\n');console.log('P494 phone PASS',checks);

if(process.env.AJ_PARITY_OUT) writeFileSync(process.env.AJ_PARITY_OUT,JSON.stringify({suite:'web/test/p494.mjs',results:{'p494-mac-pane':'pass','p494-startup-guidance':'pass'}}));
