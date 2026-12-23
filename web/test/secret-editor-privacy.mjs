// A secret typed into the page never outlives its card. The full-screen secret editor this file was written for was withheld with
// the other unapproved 0.30.22 UI (web/deferred/0.30.22/manifest.json; p0322-ui-release.test.mjs keeps it off): the active place to
// type a secret is the native password field of the card itself (js/elevate.js), so every check is made there, with real keys.
import assert from 'node:assert/strict';
import {randomBytes,webcrypto} from 'node:crypto';
import {writeFileSync,mkdirSync} from 'node:fs';
mkdirSync(process.env.OLARES_RUN_OUT||'reports/qa/secret-editor-privacy',{recursive:true});
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch,newPage,evaluate,navigate,waitState,waitFor,key} from './browser.mjs';
const web=await startWebServer({port:0,relayCsp:'ws://127.0.0.1:*'}),fake=await startFakeHost(),browser=await launch();
let page; const results=[];
const ev=s=>evaluate(page,s);
async function check(name,fn){try{await fn();results.push({name,pass:true});}catch(e){results.push({name,pass:false,error:e.name});console.error('FAIL '+name+' — '+String(e.message).replaceAll(await ev('window.__privacyCanary'),'<canary>').slice(0,600));await ev(`import('./js/elevate.js').then(m=>m.clear())`);}}
try{
 page=await newPage(browser,390,844,'light',{touch:true,allow:[web.url,fake.relay+'/']});
 await navigate(page,fake.newPairing(web.url));await waitState(page,'awaiting-approval');await fake.approve();await waitState(page,'ready');
 await fake.send({t:'status',s:'idle',agent:'claude',name:'Agent J'});
 await ev(`document.getElementById('phone-env-dismiss')?.click()`);
 await ev(`window.__privacyCanary='FAKE-privacy-'+crypto.randomUUID();`);
 const kp=await webcrypto.subtle.generateKey({name:'X25519'},true,['deriveBits']);
 const epk=Buffer.from(await webcrypto.subtle.exportKey('raw',kp.publicKey)).toString('base64url');
 const card=()=>({t:'elev',id:randomBytes(16).toString('hex'),n:randomBytes(16).toString('hex'),kind:'secret',epk,ttl:120,name:'FAKE_QA_VALUE',purpose:'Disposable browser privacy check',dest:'file:/tmp/fake-privacy-destination',verify:'',button_only:true,passkey_required:false});
 const field=`document.getElementById('elev-input')`,shut=`document.getElementById('elev').hidden`,value=()=>ev(field+'.value'),canary=()=>ev('window.__privacyCanary');
 const combo=(k)=>key(page,k,{ctrl:true});
 const openCard=async(c,filled=true)=>{await fake.send(c);await waitFor(page,`document.getElementById('elev-input')&&!${shut}&&document.getElementById('elev-title').textContent.includes(${JSON.stringify(c.name)})`);if(filled)await fill();};
 /** Real input into the empty field: focus, then the browser's own text insertion (it fills the undo stack like typing does). */
 const fill=async()=>{await ev(`${field}.value='';${field}.focus()`);await page.send('Input.insertText',{text:await canary()});assert.equal(await value(),await canary());};
 const end=async(c)=>{await fake.send({t:'elev_done',id:c.id,result:'gone'});await waitFor(page,shut);};
 // [what still holds the secret] — nowhere means no field, no markup, no storage, no draft
 const leaks=()=>ev(`(()=>{const v=window.__privacyCanary,at={composer:document.getElementById('input').value.includes(v),field:[...document.querySelectorAll('input,textarea')].some(i=>i.value.includes(v)),markup:document.documentElement.outerHTML.includes(v),localStorage:JSON.stringify({...localStorage}).includes(v),sessionStorage:JSON.stringify({...sessionStorage}).includes(v)};return Object.keys(at).filter(k=>at[k]);})()`);
 const clean=async()=>{assert.deepEqual(await leaks(),[]);return true;};
 /** Undo / redo in the emptied field must not bring the secret back. */
 const noUndo=async()=>{await ev(field+'.focus()');for(const k of ['z','z','y'])await combo(k);assert.notEqual(await value(),await canary());assert.ok(await clean());};
 await check('the leak probe sees a secret that is still in the field',async()=>{const c=card();await openCard(c);assert.deepEqual(await leaks(),['field']);await end(c);});
 await check('secret uses a native password control without login form identity',async()=>{const c=card();await openCard(c,false);assert.deepEqual(await ev(`(()=>{const i=${field};return {tag:i.tagName,type:i.type,autocomplete:i.autocomplete,spellcheck:i.spellcheck,autocapitalize:i.autocapitalize,name:i.hasAttribute('name'),form:i.form?.autocomplete,named:[...i.form.elements].filter(e=>e.name||/username|email/.test(e.autocomplete||'')).length,text:i.form.querySelectorAll('input:not([type=password]):not([type=checkbox])').length};})()`),{tag:'INPUT',type:'password',autocomplete:'off',spellcheck:false,autocapitalize:'none',name:false,form:'off',named:0,text:0});await end(c);});
 await check('metadata renders literal text without HTML or typed-secret disclosure',async()=>{const c={...card(),name:'<img src=x onerror=alert(1)>',purpose:'<svg onload=alert(1)>'};await openCard(c);assert.ok(await ev(`(()=>{const h=document.getElementById('elev');return h.querySelector('#elev-title').textContent.includes('<img src=x onerror=alert(1)>')&&h.querySelector('#elev-rows').textContent.includes('<svg onload=alert(1)>')&&!h.querySelector('img')&&!h.querySelector('[onload],[onerror]')&&!h.textContent.includes(window.__privacyCanary);})()`));await end(c);});
 await check('copy cut and drag cannot take the secret out',async()=>{const c=card();await openCard(c);await ev(`navigator.clipboard.writeText('qa-clipboard-before')`);
  for(const k of ['c','x']){await combo('a');await combo(k);assert.equal(await ev(`navigator.clipboard.readText()`),'qa-clipboard-before','Ctrl+'+k);assert.equal(await value(),await canary());}
  assert.ok(await ev(`(()=>{let seen='';addEventListener('dragstart',e=>{seen=e.dataTransfer?.getData('text/plain')||'';},{once:true});${field}.select();return !seen&&!String(getSelection()).includes(window.__privacyCanary);})()`));
  const r=await ev(`(()=>{window.__drag=[];addEventListener('dragstart',e=>window.__drag.push(e.dataTransfer?.getData('text/plain')||''));const r=${field}.getBoundingClientRect();return {x:r.left+24,y:r.top+r.height/2};})()`);
  await combo('a');for(const [type,x,y] of [['mousePressed',r.x,r.y],['mouseMoved',r.x+20,r.y-40],['mouseMoved',r.x+40,r.y-90],['mouseReleased',r.x+40,r.y-90]])await page.send('Input.dispatchMouseEvent',{type,x,y,button:'left',buttons:type==='mouseReleased'?0:1,clickCount:1});
  assert.ok(await ev(`!window.__drag.some(v=>v.includes(window.__privacyCanary))`));await end(c);});
 await check('trusted CDP value visibility does not exceed native password baseline',async()=>{const c=card();await openCard(c);const candidate=JSON.stringify(await page.send('Accessibility.getFullAXTree')).includes(await canary());await ev(`{const b=document.createElement('input');b.id='qa-ax-password-baseline';b.type='password';b.autocomplete='off';window.__privacyBaseline='FAKE-AXBASE-'+crypto.randomUUID();b.value=window.__privacyBaseline;document.getElementById('elev-form').append(b);}`);try{const baseline=JSON.stringify(await page.send('Accessibility.getFullAXTree')).includes(await ev(`window.__privacyBaseline`));assert.ok(!candidate||baseline);}finally{await ev(`document.getElementById('qa-ax-password-baseline').remove()`);await end(c);}});
 await check('secret cannot enter shared terminal kill ring',async()=>{const c=card();await openCard(c);for(const k of ['u','k','w'])await combo(k);assert.ok(await ev(`import('./js/termkeys.js').then(m=>!m.killed().includes(window.__privacyCanary))`));await end(c);});
 await check('secret clear offers no undo closure and removes input',async()=>{const c=card();await openCard(c);await combo('a');await key(page,'Backspace',{keyCode:8});assert.equal(await value(),'');assert.ok(await ev(`!document.querySelector('.toast .undo')`));await ev(`import('./js/elevate.js').then(m=>m.forgetInput())`);await noUndo();await end(c);});
 await check('cancel clears controls and preserves ordinary composer',async()=>{const c=card();await ev(`{const i=document.getElementById('input');i.value='ordinary draft';i.dispatchEvent(new Event('input'));}`);await openCard(c);await ev(`document.getElementById('elev-deny').click()`);await ev(`document.getElementById('elev-deny').click()`);await waitFor(page,`${field}.value===''`);assert.ok(await clean());assert.equal(await ev(`document.getElementById('input').value`),'ordinary draft');const sent=fake.log.filter(m=>m.t==='elev_answer'&&m.id===c.id);assert.equal(sent.length,1);assert.equal(sent[0].ok,false);assert.ok(!('ct' in sent[0]));await end(c);await ev(`{const i=document.getElementById('input');i.value='';i.dispatchEvent(new Event('input'));}`);});
 await check('folding the card away empties the field',async()=>{const c=card();await openCard(c);await ev(`document.getElementById('elev-hide').click()`);await waitFor(page,shut);assert.ok(await clean());await end(c);});
 await check('forget clears active secret while its card stays',async()=>{const c=card();await openCard(c);await ev(`import('./js/elevate.js').then(m=>m.forgetInput())`);assert.ok(await clean());assert.equal(await ev(shut),false);await noUndo();await end(c);});
 await check('subsequent ordinary editor is a textarea with no secret',async()=>{const c=card();await openCard(c);await end(c);await ev(`import('./js/fsedit.js').then(m=>m.open())`);assert.ok(await ev(`!document.getElementById('fsEd').hidden&&document.getElementById('fsText').tagName==='TEXTAREA'&&!document.getElementById('fsText').value.includes(window.__privacyCanary)`));await ev(`import('./js/fsedit.js').then(m=>m.close())`);});
 await check('private IndexedDB stores contain no canary',async()=>{assert.ok(await ev(`new Promise(resolve=>{const q=indexedDB.open('agentjarvis');q.onerror=()=>resolve(false);q.onsuccess=()=>{const db=q.result,names=[...db.objectStoreNames];if(!names.length){db.close();resolve(true);return;}let ok=true;const tx=db.transaction(names,'readonly');for(const n of names){const r=tx.objectStore(n).openCursor();r.onsuccess=()=>{const c=r.result;if(c){if(JSON.stringify(c.value).includes(window.__privacyCanary))ok=false;c.continue();}};}tx.oncomplete=()=>{db.close();resolve(ok)};};})`));});
 await check('real card completion clears active secret',async()=>{const c=card();await openCard(c);await fake.send({t:'elev_done',id:c.id,result:'saved'});await waitFor(page,shut);assert.ok(await clean());});
 await check('nonce replacement clears active secret',async()=>{const c=card();await openCard(c);c.n=randomBytes(16).toString('hex');await fake.send(c);await waitFor(page,`${field}.value===''`);assert.ok(await clean());assert.equal(await ev(shut),false,'the re-armed card asks again');await noUndo();await end(c);});
 await check('a later card of another request cannot undo back to an earlier secret',async()=>{
  const first=card();await openCard(first);await end(first);
  const next={...card(),name:'ANOTHER_VALUE'};await openCard(next,false);await noUndo();await end(next);
 });
 await check('undo in the message box does not refill the closed card',async()=>{
  const c=card();await openCard(c);await end(c);
  await ev(`document.getElementById('input').focus()`);for(let i=0;i<3;i++)await combo('z');assert.ok(await clean());
 });
 await check('unpair-style card clear removes active secret',async()=>{const c=card();await openCard(c);await ev(`import('./js/elevate.js').then(m=>m.clear())`);assert.ok(await clean());assert.ok(await ev(shut));});
 await check('native password stays secure without CSS text-security support or initial value',async()=>{const c={...card(),value:await canary()};await ev(`window.__supports=CSS.supports;CSS.supports=(a,b)=>a==='-webkit-text-security'?false:window.__supports.call(CSS,a,b)`);try{await openCard(c,false);assert.ok(await ev(`${field}.type==='password'&&${field}.value===''`));assert.ok(await clean());}finally{await ev(`CSS.supports=window.__supports`);await end(c);}});
 await check('CSS override cannot remove native password masking or accept initial secret',async()=>{const c={...card(),value:await canary()};await ev(`{const s=document.createElement('style');s.id='qa-unmask';s.textContent='#elev-input{-webkit-text-security:none!important}';document.head.append(s);}`);try{await openCard(c,false);assert.ok(await ev(`${field}.value===''`));assert.ok(await clean());assert.ok(await ev(`${field}.type==='password'&&getComputedStyle(${field}).webkitTextSecurity==='disc'`));}finally{await ev(`document.getElementById('qa-unmask').remove()`);await end(c);}});
 await check('late cancelled UV leaves the replacement nonce field alone and sends nothing',async()=>{
  const c={...card(),fa:randomBytes(32).toString('base64url'),fa_s:'local',passkey_required:true,button_only:false};
  await fake.send({t:'pk_state',s:'local'});
  await ev(`window.__privacyGet=navigator.credentials.get;navigator.credentials.get=()=>new Promise((resolve,reject)=>{window.__privacyUVWaiting=true;window.__privacyUVReject=reject;});`);
  await openCard(c);await new Promise(r=>setTimeout(r,250));await ev(`document.getElementById('elev-allow').click()`);
  await waitFor(page,`window.__privacyUVWaiting===true`);assert.ok(await ev(`${field}.disabled`),'no typing while the confirmation is open');
  c.n=randomBytes(16).toString('hex');await fake.send(c);await waitFor(page,`${field}.value===''`);assert.ok(await clean());
  await ev(`window.__privacyUVReject(new DOMException('','AbortError'));navigator.credentials.get=window.__privacyGet;`);await waitFor(page,`!${field}.disabled`);
  await fill();await new Promise(r=>setTimeout(r,300));
  assert.equal(await value(),await canary(),'the late answer of the old confirmation does not touch what is typed now');
  assert.ok(!fake.log.some(m=>m.t==='elev_answer'&&m.id===c.id));
  await ev(`import('./js/elevate.js').then(m=>m.clear())`);assert.ok(await clean());
 });
 await check('real network socket loss clears active secret before reconnect',async()=>{const c=card();await openCard(c);fake.muteNextResumes(1);fake.kick();await waitFor(page,`${field}.value===''`);assert.ok(await clean());await noUndo();});
}finally{
 writeFileSync((process.env.OLARES_RUN_OUT||'reports/qa/secret-editor-privacy')+'/privacy-results.json',JSON.stringify({results,pass:results.every(x=>x.pass)},null,2)+'\n');
 console.log(JSON.stringify({checks:results.length,failed:results.filter(x=>!x.pass).map(x=>x.name)}));
 if(page)await page.dispose();await browser.close();await fake.stop();await web.stop();
}
if(results.some(x=>!x.pass))process.exitCode=1;
