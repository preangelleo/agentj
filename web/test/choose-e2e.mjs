/** Real Chromium, actual Markdown/component code, fake local transport. No account or remote service. */
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdirSync, readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import test from 'node:test';
import { guardPlaywright } from './owner-shot-guard.mjs';

const assets = new URL('../public/', import.meta.url);
// The website ships these shared brand assets via symlinks in a checkout.
const brandSource = new URL('../../brand/', import.meta.url);
const html = `<!doctype html><html lang="zh" data-theme="light"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="/brand/palette.css"><link rel="stylesheet" href="/brand/base.css">
<link rel="stylesheet" href="/app.css"><script type="module" src="/fixture.js"></script>
<title>Agent J Reply Components</title>
<style>body{margin:16px;background:var(--bg,#faf9f5);color:var(--ink,#141414);font:16px system-ui, "Noto Sans CJK SC", sans-serif}main{max-width:760px;margin:auto}article{margin:0 0 16px}</style>
<main></main></html>`;
const fixture = `
import { RelayMD } from '/js/md.js';
import { t } from '/js/t.js';
import { parseComponent, upgradeComponents, wireComponents } from '/js/components.js';
const main = document.querySelector('main');
RelayMD.LABELS.choosePreparing = t('components.choosePreparing');
const f = globalThis.fixture = {log:[], wait:[], mode:'success', parse:parseComponent};
f.show = (id, input, opts = {}) => {
  const root = document.createElement('article');
  root.id = id;
  const prior = document.getElementById(id);
  if (prior) prior.replaceWith(root); else main.append(root);
  const dest = opts.quote ? root.appendChild(document.createElement('blockquote')) : root;
  const md = typeof input === 'string' ? input : '\\x60\\x60\\x60agentj\\n'+JSON.stringify(input)+'\\n\\x60\\x60\\x60';
  RelayMD.toDOM(RelayMD.parse(md, undefined, !!opts.streaming), document, dest);
  upgradeComponents(root);
  wireComponents(root, !opts.readOnly, () => { throw Error('choose must send, not draft'); }, words => {
    f.log.push(words);
    if (f.mode === 'hold') return new Promise(resolve => f.wait.push(resolve));
    return Promise.resolve(f.mode === 'success');
  }, 'fixture-host:'+id);
};
f.remove = id => document.getElementById(id).remove();
f.theme = theme => document.documentElement.dataset.theme=theme;
`;

async function start() {
  const server = createServer((req,res) => {
    const path = new URL(req.url,'http://127.0.0.1').pathname;
    if (req.method !== 'GET') {res.writeHead(405).end(); return;}
    res.setHeader('Content-Security-Policy', "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'none'; img-src 'self' data:; font-src 'self'");
    if (path === '/') {res.setHeader('Content-Type','text/html; charset=utf-8'); res.end(html); return;}
    res.setHeader('Content-Type',path.endsWith('.css')?'text/css; charset=utf-8':'text/javascript; charset=utf-8');
    if (path === '/fixture.js') {res.end(fixture); return;}
    if (!(path === '/app.css' || path === '/version.js' || /^\/(js|brand)\/(?:[a-z\d_-]+\/)*[a-z\d_.-]+\.(?:css|js)$/i.test(path))) {res.writeHead(404).end(); return;}
    try {
      res.end(readFileSync(new URL(path.slice(1), assets)));
    } catch {
      if (/^\/brand\/[a-z][a-z\d-]*\.(?:css|js)$/i.test(path)) {
        try {res.end(readFileSync(new URL(path.slice('/brand/'.length), brandSource))); return;} catch {}
      }
      res.writeHead(404).end();
    }
  });
  server.listen(0,'127.0.0.1');
  await once(server,'listening');
  return {server,origin:'http://127.0.0.1:'+server.address().port};
}

const choose = {component:'choose', title:'制作偏好', questions:[
  {label:'版式', type:'single', options:['横版','竖版','方形']},
  {label:'素材', type:'multi', options:['图表','照片','图标']},
]};
const stepStates = {component:'steps',title:'制作进度',items:[
  {label:'登记任务',status:'done'},{label:'检查素材',status:'done'},
  {label:'生成预览',status:'active',note:'检查不同尺寸的显示效果'},
  {label:'确认样式',status:'waiting'},{label:'交付文件',status:'pending'},
]};
const show = (p,id,data,opts={}) => p.evaluate(([id,data,opts])=>fixture.show(id,data,opts),[id,data,opts]);
const root = (p,id='sample') => p.locator('#'+id);
const radio = (p,name,id) => root(p,id).getByRole('radio',{name,exact:true});
const check = (p,name,id) => root(p,id).getByRole('checkbox',{name,exact:true});
const label = control => control.locator('..');
const send = (p,id) => root(p,id).getByRole('button',{name:'提交',exact:true});
const log = p => p.evaluate(()=>fixture.log);

test('offline Chromium choose and steps', {timeout:90_000}, async t=>{
  const require = createRequire(import.meta.url);
  const {chromium} = guardPlaywright(require('playwright'));
  const executablePath = process.env.CHROMIUM || await require('@sparticuz/chromium').executablePath();
  const {server,origin}=await start();
  let browser;
  try {
    browser=await chromium.launch({executablePath,headless:true,args:[
      '--disable-background-networking',
      '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1',
    ]});
    async function pageFor(fn,viewport={width:900,height:780},theme='light'){
      const ctx=await browser.newContext({viewport,colorScheme:theme,serviceWorkers:'block',reducedMotion:'reduce'});
      await ctx.route('**/*',r=>new URL(r.request().url()).origin===origin ? r.continue() : r.abort());
      const page=await ctx.newPage();
      const loadingErrors=[];
      page.on('pageerror',error=>loadingErrors.push(error.message));
      page.on('response',response=>{if(response.status()>=400 && response.request().resourceType()==='script')loadingErrors.push(response.status()+' '+new URL(response.url()).pathname);});
      page.setDefaultTimeout(4000);
      try{
        await page.goto(origin);
        try{await page.waitForFunction(()=>!!globalThis.fixture);}catch(error){
          if(loadingErrors.length)throw new Error('Failed to load loopback fixture: '+loadingErrors.join('; '),{cause:error});
          throw error;
        }
        await page.evaluate(theme=>fixture.theme(theme),theme);
        await fn(page);
      }finally{await ctx.close();}
    }
    await t.test('single/multi, keyboard, rapid submit, failed retry and reload',()=>pageFor(async p=>{
      await show(p,'sample',choose);
      assert.equal(await send(p).isDisabled(),true);
      const hor=radio(p,'横版'), vert=radio(p,'竖版');
      assert.ok((await label(hor).boundingBox()).height>=44);
      await label(hor).click();
      await hor.press('ArrowRight');
      assert.equal(await vert.isChecked(),true);
      assert.equal(await hor.isChecked(),false);
      assert.equal(await send(p).isDisabled(),true);
      await check(p,'图表').press('Space');
      await label(check(p,'照片')).click();
      await label(check(p,'照片')).click();
      assert.equal(await check(p,'照片').isChecked(),false);
      await label(check(p,'图标')).click();
      await p.evaluate(()=>{fixture.mode='hold'});
      assert.equal(await check(p,'图表').isChecked(),true);
      assert.equal(await check(p,'图标').isChecked(),true);
      assert.equal(await send(p).isDisabled(),false);
      await send(p).evaluate(button=>button.click());
      assert.deepEqual(await log(p),[],'programmatic activation sends no ordinary reply');
      await send(p).scrollIntoViewIfNeeded();
      const pt=await send(p).boundingBox();
      for(let i=0;i<3;i++)await p.mouse.click(pt.x+pt.width/2,pt.y+pt.height/2);
      await p.waitForFunction(()=>fixture.log.length>0);
      const expected='制作偏好：版式 竖版；素材 图表、图标';
      assert.deepEqual(await log(p),[expected]);
      assert.equal(await send(p).isDisabled(),true);
      await show(p,'sample',choose);
      assert.equal(await send(p).isDisabled(),true,'an in-flight repaint stays locked');
      await p.evaluate(()=>fixture.wait.shift()(false));
      await p.waitForFunction(()=>document.querySelector('#sample .rc-submit:not([disabled])') !== null);
      assert.equal(await check(p,'图表').isChecked(),true);
      assert.equal(await check(p,'图标').isChecked(),true);
      await p.evaluate(()=>{fixture.mode='success'});
      await send(p).click();
      await root(p).getByText(/已提交/).waitFor();
      assert.deepEqual(await log(p),[expected,expected]);
      const open=()=>root(p).locator('.rc-option input:not(:disabled),button:not(:disabled)').count();
      assert.equal(await open(),0,'sent: every option is really disabled, not only ignored');
      assert.equal(await root(p).locator('.rc-option input').count(),6);
      await p.reload();
      await p.waitForFunction(()=>!!globalThis.fixture);
      await show(p,'sample',choose);
      await root(p).getByText(/已提交/).waitFor();
      assert.equal(await open(),0,'still disabled after a reload');
      assert.deepEqual(await log(p),[]);
      const kept=await p.evaluate(()=>JSON.stringify(localStorage));
      for(const word of ['制作偏好','版式','竖版','图表'])assert.ok(!kept.includes(word),'no word of the reply is stored: '+word);
    }));
    await t.test('page navigation and content updates preserve intersecting choices only',()=>pageFor(async p=>{
      await show(p,'sample',choose);
      await label(radio(p,'横版')).click();
      await label(check(p,'图表')).click();
      await label(check(p,'照片')).click();
      await p.evaluate(()=>fixture.remove('sample'));
      await show(p,'other',choose);
      assert.equal(await check(p,'图表','other').isChecked(),false);
      await p.reload();
      await p.waitForFunction(()=>!!globalThis.fixture);
      await show(p,'sample',choose);
      assert.equal(await radio(p,'横版').isChecked(),true);
      assert.equal(await check(p,'照片').isChecked(),true);
      const updated=structuredClone(choose);
      updated.questions[1].options=['图表','图标','视频'];
      await show(p,'sample',updated);
      assert.equal(await check(p,'图表').isChecked(),true);
      assert.equal(await check(p,'视频').isChecked(),false);
      assert.equal(await check(p,'照片').count(),0);
    }));
    await t.test('streaming raw JSON suppressed; invalid closed fence becomes words; read-only and steps',()=>pageFor(async p=>{
      const partial='\x60\x60\x60agentj\n{"component":"choose","title":"not-yet-public"}';
      await show(p,'partial',partial,{streaming:true});
      await root(p,'partial').getByText(/正在准备选项/).waitFor();
      assert.doesNotMatch(await root(p,'partial').innerText(),/not-yet-public|component/);
      const invalids=[structuredClone(choose),structuredClone(choose)];
      invalids[0].questions[0].options=['repeat','repeat'];
      invalids[1].questions[1].options=Array.from({length:13},(_,i)=>'option '+i);
      for(const [i,invalid] of invalids.entries()){
        await show(p,'invalid'+i,invalid);
        assert.equal(await root(p,'invalid'+i).getByRole('radio').count(),0);
        const words=await root(p,'invalid'+i).innerText();   // vr-cloud-form-submit-1224: its words, never its source
        assert.match(words,/制作偏好/);assert.doesNotMatch(words,/[{}]|"component"/);
      }
      for(const id of ['friend','forwarded','reader','quote']){
        await show(p,id,choose,id==='quote' ? {quote:true} : {readOnly:true});
        assert.equal(await root(p,id).locator('.rc-submit:not(:disabled),.rc-option input:not(:disabled)').count(),0);
      }
      assert.deepEqual(await log(p),[]);
      await show(p,'progress',stepStates);
      assert.equal(await root(p,'progress').locator('[aria-current="step"]').count(),1);
      await root(p,'progress').getByText('检查不同尺寸的显示效果',{exact:true}).waitFor();
      await root(p,'progress').getByText(/等你/).waitFor();
      await show(p,'failed',{component:'steps',title:'检查进度',items:[{label:'重试检查',status:'failed'}]});
      await root(p,'failed').getByText(/没成功/).waitFor();
      await show(p,'old',{component:'steps',title:'Legacy',items:[{label:'Review',status:'active'},{label:'Deliver',status:'pending'}]});
      assert.equal(await root(p,'old').locator('li').count(),2);
      await root(p,'old').getByText(/Review/).waitFor();
      await root(p,'old').getByText(/Deliver/).waitFor();
    }));
    const screenshotDir=process.env.CHOOSE_SCREENSHOTS;
    if(screenshotDir){
      mkdirSync(screenshotDir,{recursive:true});
      for(const width of [390,1440]) for(const theme of ['light','dark']){
        await t.test(`screenshots ${width} ${theme}`,()=>pageFor(async p=>{
          const capture=name=>p.screenshot({path:join(screenshotDir,`choose-${width}-${theme}-${name}.png`),animations:'disabled'});
          await show(p,'sample',choose);
          const pt=await send(p).boundingBox();
          assert.ok(pt.y+pt.height<=844,'two questions and submit fit in one 844px mobile viewport');
          assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth <= innerWidth),true,'the card does not overflow horizontally');
          await label(radio(p,'横版')).click();
          await capture('single-selected');
          await label(check(p,'图表')).click();
          await label(check(p,'图标')).click();
          await capture('multi-selected');
          await send(p).click();
          await root(p).getByText(/已提交/).waitFor();
          await capture('submitted');
          await p.evaluate(()=>fixture.remove('sample'));
          await show(p,'progress',stepStates);
          await capture('progress');
        },{width,height:844},theme));
      }
    }
  }finally{try{if(browser)await browser.close();}finally{server.closeAllConnections(); await new Promise(resolve=>server.close(resolve));}}
});
