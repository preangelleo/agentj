// Cross-upgrade source recovery. Real web client and local paired Noise peer, never a live Agent.
import assert from 'node:assert/strict';
import {mkdirSync, writeFileSync} from 'node:fs';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch, newPage, navigate, waitFor, waitState, evaluate, sleep, shoot, rect, tap} from './browser.mjs';

const out = new URL('../../../reports/qa/vr0322/phone/', import.meta.url);
mkdirSync(out, {recursive:true});
const web = await startWebServer(), fake = await startFakeHost(), browser = await launch();
const card = {recovery:'refresh_turn'}, sys = {k:'sys',text:'',name:'AgentJ'};
const selector = '#words button.rbtn';
const button = `document.querySelector('${selector}')`;
const expected = {
  zh: '请确认对话连接。只回复「已连接」，不要执行或重试任何操作。',
  en: 'Check this chat connection. Reply “Connected” only. Do not run or retry anything.',
};
const missing = [];
try {
  for (const lang of ['zh','en']) for (const width of [390,1440]) for (const theme of ['light','dark']) {
    fake.reset();
    const p = await newPage(browser, width, 844, theme, {touch:true,allow:[web.url,fake.relay + '/']});
    await navigate(p, fake.newPairing(web.url + '?lang=' + lang));
    await waitState(p, 'awaiting-approval');
    await fake.approve();
    await waitState(p, 'ready');
    await evaluate(p, `document.getElementById('phone-env-dismiss')?.click()`);
    const note = lang === 'zh' ? '没能确认这次操作来自你。点下方按钮恢复连接，也可以在这里发一条新消息。恢复后请再说一次要办的事。'
      : 'I couldn’t verify this request came from you. Tap below or send a new message here, then ask again.';
    const id = `${lang}-${width}-${theme}`;
    await fake.addTurn(sys, note, 'done', card);
    await waitFor(p, `document.querySelector('#words').textContent.includes(${JSON.stringify(note.slice(0,8))})`);
    await sleep(250);
    assert.equal(fake.st.says.length, 0, 'receiving a notice never sends');
    const found = await evaluate(p, `!!${button}`);
    writeFileSync(new URL(`${found?'after':'before'}-${id}.png`,out), await shoot(p,''));
    if (!found) { missing.push(id); await p.dispose(); continue; }
    assert.equal(await evaluate(p, `${button}.querySelector('small').textContent`), expected[lang]);
    const {x,y,w,h} = await rect(p,selector);
    assert.ok(h >= 56 && x >= w/2 && x+w/2 <= width, `visible touch target ${w} x ${h}`);
    await evaluate(p, `document.getElementById('input').value = 'Unsent draft'`);
    fake.st.sayWhy='too_many';
    await tap(p,x,y);
    for(let i=0;i<60 && !fake.st.says.length;i++) await sleep(50);
    assert.equal(fake.st.says.length,1,'first tap reaches host');
    // The failure toast briefly overlaps the button. Wait for the same visibility guard as a real tap.
    await waitFor(p, `import('./js/replybtn.js').then(m=>${button}?.getAttribute('aria-disabled')==='false'&&m.onScreen(${button}))`);
    await evaluate(p, `${button}.click(); ${button}.click()`);
    for(let i=0;i<80 && fake.st.says.length<2;i++) await sleep(50);
    await sleep(150);
    assert.equal(fake.st.says.length,2,'failure allows one retry, double tap does not send twice');
    for (const m of fake.st.says) {
      assert.deepEqual(Object.keys(m).sort(),['sid','t','text','ts']);
      assert.equal(m.t,'say');
      assert.equal(m.text,expected[lang]);
    }
    assert.equal(await evaluate(p, `document.getElementById('input').value`),'Unsent draft');
    assert.ok(!fake.log.some(m=>['answer','q_answer','rescue_do','slash','cmd_run'].includes(m.t)));
    const controls = await evaluate(p, `(async()=>{
      const {toPage}=await import('./js/snap.js');
      const sys=${JSON.stringify(sys)}, card=${JSON.stringify(card)};
      return [{src:sys},{src:{k:'unknown'}},{src:{k:'agent'}},{src:{...sys,via:'hook'}},
        {src:{...sys,forward:true}},{src:{...sys,quote:{id:1}}},{src:sys,end:'open'},
        {src:sys,card:{...card,text:'other'}},{src:sys,card:null}].map(m=>
          !!toPage({id:7,card,end:'done',reply:'refresh_turn',...m}).refreshTurn);
    })()`);
    assert.deepEqual(controls,[true,false,false,false,false,false,false,false,false]);
    assert.equal(p.offsite.length,0);
    await p.dispose();
    console.log(id,'PASS',Math.round(h)+'px');
  }
  assert.deepEqual(missing, [], 'paired sys recovery notice lacks one-tap reconnect');
} finally { await browser.close(); await fake.stop(); await web.stop(); }
