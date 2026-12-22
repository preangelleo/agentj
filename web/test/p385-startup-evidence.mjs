// Actual Python startup_help -> real phone renderer. Desktop Chromium simulation, not native Windows/iOS.
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {mkdirSync,writeFileSync,readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {resolve} from 'node:path';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch,newPage,navigate,waitFor,waitState,evaluate,shoot} from './browser.mjs';
const out='reports/qa/p385/startup-evidence';mkdirSync(out,{recursive:true});
const common=spawnSync('git',['rev-parse','--path-format=absolute','--git-common-dir'],{encoding:'utf8'});
assert.equal(common.status,0,common.stderr);
const sharedPython=resolve(common.stdout.trim(),'..','host/.venv/bin/python');
const py=spawnSync(sharedPython,['-c',`import json
from agentj.agent_opencode import startup_help
print(json.dumps({lang:{status:startup_help('models.dev SYNTHETIC_PRIVATE_SENTINEL',slow=status=='slow',lang=lang) for status in ('slow','failed')} for lang in ('zh','en')}))`],{env:{...process.env,PYTHONPATH:'agentjarvis/host'},encoding:'utf8'});
assert.equal(py.status,0,py.stderr);const notices=JSON.parse(py.stdout);
for(const lang of ['zh','en'])for(const kind of ['slow','failed']){assert.ok(!notices[lang][kind].includes('SYNTHETIC_PRIVATE_SENTINEL'));assert.ok(!notices[lang][kind].includes('models.dev'));}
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
const web=await startWebServer({port:0,relayCsp:'ws://127.0.0.1:*'}),fake=await startFakeHost(),B=await launch(),results=[];
try{for(const lang of ['zh','en'])for(const theme of ['light','dark'])for(const width of [390,1440]){
 fake.reset();fake.setUp(true);fake.st.prefs={appearance:{language:lang,theme}};
 const p=await newPage(B,width,width===390?844:900,theme,{touch:width===390,allow:[web.url,fake.relay+'/']});
 try{
  await navigate(p,fake.newPairing(web.url+'?lang='+lang));await waitState(p,'awaiting-approval');await fake.approve();await waitState(p,'ready');
  await fake.send({t:'status',s:'idle',agent:'opencode',name:'Acme Studio'});await evaluate(p,`document.getElementById('a2hs-ok')?.click();document.getElementById('phone-env-dismiss')?.click();true`);
  // Still starting: the host posts a plain notice (agent_opencode → agent_notice), a system record in 「后台动态」. Nothing on
  // the main page; the record keeps every line, so each command is copied on its own line.
  {const text=notices[lang].slow,t=await fake.addTurn({k:'sys'},text),file=`slow-${lang}-${theme}-${width}.png`,r=await backgroundRecord(p,t.id,`${out}/${file}`);
   assert.ok(r.reply.endsWith(text),'the whole notice is in the record '+JSON.stringify(r));assert.ok(text.includes('30')&&text.includes(lang==='zh'?'模型目录':'model catalog'));
   assert.ok(r.copied.replace(/\n+/g,'\n').endsWith(text.replace(/\n+/g,'\n').trim()),'copied with its line breaks '+JSON.stringify(r.copied));
   for(const cmd of ['agentj doctor','agentj service restart'])assert.ok(r.copied.split('\n').includes(cmd),'a command keeps its own line: '+cmd);
   {const main=await evaluate(p,`document.getElementById('words').textContent`);for(const line of text.split('\n').map(x=>x.trim()).filter(Boolean))assert.ok(!main.includes(line),'the system notice is not a main page: '+line);}assert.equal(await evaluate(p,`document.getElementById('pg').textContent`),'0 / 0');
   assert.equal(await evaluate(p,`document.documentElement.scrollWidth-innerWidth`),0);results.push({kind:'slow',width,lang,theme,surface:'background',file});}
  // Did not start: the host sends it with the recovery card (agent_recovery_notice), which stays on the main page.
  for(const kind of ['failed']){
   const text=notices[lang][kind];await fake.addTurn({k:'sys'},text,'done',{recovery:'restart_session'});
   assert.equal(await waitFor(p,`!!document.querySelector('#cmdx [data-recovery="restart_session"]')`),true);
   await waitFor(p,`document.getElementById('words').textContent.includes(${JSON.stringify(lang==='zh'?'未能启动':'did not start')})`);
   const code=await evaluate(p,`[...document.querySelectorAll('#words pre code')].map(n=>n.textContent.trim())`);assert.deepEqual(code,['agentj doctor','agentj service restart']);
   const rendered=await evaluate(p,`document.getElementById('words').textContent`);assert.ok(!rendered.includes('SYNTHETIC_PRIVATE_SENTINEL'));assert.ok(!rendered.includes('models.dev'));assert.ok(rendered.includes(lang==='zh'?'模型目录':'model catalog'));
   for(let i=0;i<2;i++){await evaluate(p,`document.querySelectorAll('#words .copy')[${i}].click();true`);await waitFor(p,`navigator.clipboard.readText().then(t=>t.trim()===${JSON.stringify(code[i])})`);}
   const m=await evaluate(p,`({lang:document.documentElement.lang,theme:document.documentElement.dataset.theme,overflow:document.documentElement.scrollWidth-innerWidth})`);assert.ok(m.lang.startsWith(lang));assert.equal(m.theme,theme);assert.equal(m.overflow,0);
   const file=`${kind}-${lang}-${theme}-${width}.png`;writeFileSync(`${out}/${file}`,await shoot(p,''));results.push({kind,width,...m,clipboard:2,file});
  }
 }finally{await p.dispose();}
}writeFileSync(`${out}/browser.json`,JSON.stringify({simulation:'Local desktop Chromium viewport/touch simulation. No Windows or iOS hardware.',origin:'Actual agentj.agent_opencode.startup_help with synthetic raw diagnostic sentinel',results},null,2));
 writeFileSync(`${out}/manifest.json`,JSON.stringify({files:[...results.map(r=>r.file),'browser.json'].map(name=>({name,sha256:createHash('sha256').update(readFileSync(`${out}/${name}`)).digest('hex')}))},null,2));
 console.log('PASS P385 startup-help evidence: 16 cases (8 background records, 8 recovery pages), 24 actual clipboard comparisons; raw diagnostic never rendered');
}finally{await B.close();await fake.stop();await web.stop();}
