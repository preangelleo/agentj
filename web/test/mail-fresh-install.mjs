// Local Noise client, signed settings writes, synthetic host receipts. No mail or device accounts.
import assert from 'node:assert/strict';
import {mkdirSync, writeFileSync} from 'node:fs';
import {startWebServer} from './serve.mjs';
import {startFakeHost} from './fakehost.mjs';
import {launch, newPage, navigate, waitState, waitFor, evaluate, shoot} from './browser.mjs';

const before = process.env.MAIL_BEFORE_PUBLIC;
const out = new URL('../../../reports/qa/vr-mail-fresh-install-1218/' + (before ? 'before/' : 'after/'), import.meta.url);
mkdirSync(out, {recursive:true});
const web = await startWebServer({publicDir:before}), fake = await startFakeHost();
let browser;
try {
  browser = await launch({args:['--no-sandbox', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1']});
  for (const lang of ['zh','en']) for (const width of [390,1440]) for (const theme of ['light','dark']) {
    fake.reset();
    fake.st.prefs = {appearance:{language:lang,theme}};
    const p = await newPage(browser, width, 900, theme, {allow:[web.url, fake.relay + '/']});
    const ev = code => evaluate(p, code);
    const click = id => ev(`document.getElementById('${id}').click()`);
    const idle = () => waitFor(p, "!document.getElementById('mail-test').disabled");
    const label = () => ev("document.getElementById('mail-msg').textContent");
    const button = "document.getElementById('mail-enable-next')";
    const owner = 'mei@acme-studio.cn';
    const gmail = {id:'gmail', name:'Gmail', domains:['gmail.com'],
      imap:{host:'imap.gmail.com', port:993, security:'ssl'}, smtp:{host:'smtp.gmail.com', port:465, security:'ssl'}};
    const v = {config:{enabled:false, allow:[], poll_minutes:5, auth:'standard'}, presets:[gmail], has_password:false};
    const writes = [];
    let pending, checks = 0;
    const combined = width === 390, fails = theme === 'dark' && !combined;
    fake.st.onApp = async (c,m,send) => {
      if (m.t === 'policy_prepare') {
        pending = {...m.target, before:structuredClone(v.config)};
        await send({t:'policy_ready',r:m.r,target:pending,level:'tap'});
        return true;
      }
      if (!m.t.startsWith('mail_')) return false;
      if (m.t === 'mail_set' || m.t === 'mail_test') {
        assert.equal(pending.kind, m.t);
        assert.deepEqual(pending.cfg, m.cfg);
        assert.ok(await fake.verifyControl(c, 'host_write', m.authorization, pending));
        pending = null;
      }
      if (m.t === 'mail_set') {
        writes.push(m.cfg);
        Object.assign(v.config, m.cfg);
        if (m.cfg.preset) Object.assign(v.config, {username:m.cfg.address, imap:gmail.imap, smtp:gmail.smtp});
        if (m.cfg.enabled && combined) v.last_ok = Math.floor(Date.now()/1000);
      }
      if (m.t === 'mail_key') v.has_password = true;
      if (m.t === 'mail_check') {
        checks++;
        if (!fails) v.last_ok = Math.floor(Date.now()/1000);
      }
      const failure = fails && m.t === 'mail_check';
      await send({t:'mail_res',r:m.r,view:v,ok:!failure, ...(failure ? {why:'imap_network'} : {}),
        ...(m.t === 'mail_key' ? {verify:'ok'} : {})});
      return true;
    };
    try {
      await navigate(p, fake.newPairing(web.url + '?lang=' + lang));
      await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
      // The menu has its own palette, independent of the OS colour scheme.
      await fake.send(theme === 'light'
        ? {t:'theme',v:1,id:'qa-light',colors:{menu:{background:'#faf9f5',panel:'#f0eee6',text:'#141414',accent:'#141414',line:'#e3dacc'}}}
        : {t:'theme',v:1,factory:'robots'});
      await waitFor(p, `getComputedStyle(document.documentElement).getPropertyValue('--menu-bg').trim()==='${theme === 'light' ? '#faf9f5' : '#2c2b26'}'`);
      await ev("import('./js/session.js').then(s => s.peer.mailuv1=true)");
      await ev("import('./js/settings.js').then(s => s.openMail())");
      await waitFor(p, "document.getElementById('mail-preset').options.length>0");
      await ev(`{const a=document.getElementById('mail-addr'); a.value='studio@${gmail.domains[0]}'; a.dispatchEvent(new Event('change'));}`);
      await click('mail-key'); await idle();
      assert.equal(v.config.preset, 'gmail');
      assert.equal(v.has_password, true);
      const saved = await label();
      await click('mail-test'); await idle();
      assert.equal(v.config.enabled, false);
      const tested = await label();
      await ev(`{const a=document.getElementById('mail-add-addr'); document.getElementById('mail-allow-card').open=true;
        a.value='${owner}'; a.dispatchEvent(new Event('input')); a.scrollIntoView({block:'center'});}`);
      const name = [lang,width,theme].join('-');
      await waitFor(p, "!document.getElementById('toast').classList.contains('on')");
      writeFileSync(new URL(name+'.png',out), await shoot(p));
      if (before) {
        await click('mail-add'); await idle(); assert.equal(v.config.enabled,false);
        console.log('Before',name,saved,tested,await label());
        continue;
      }
      for (const text of [saved,tested]) assert.match(text, lang==='zh' ? /尚未开启/ : /still off/);
      assert.equal(await ev(button + ".closest('details')?.id"), 'mail-allow-card');
      assert.match(await ev(button + '.textContent'), lang==='zh' ? /添加并开启/ : /Add and turn on/);
      assert.ok(await ev(button + '.getBoundingClientRect().height >= 44 && '+button+'.scrollWidth <= '+button+'.clientWidth'));
      if (!combined) {
        await click('mail-add'); await idle();
        assert.equal(v.config.enabled, false);
        assert.equal(writes.at(-1).enabled, undefined);
        assert.match(await label(), lang==='zh' ? /尚未开启/ : /still off/);
        assert.equal(await ev(button + '.hidden'), false);
      }
      await click('mail-enable-next'); await idle();
      assert.deepEqual(writes.at(-1), combined ? {allow:[{addr:owner,role:'owner'}],enabled:true} : {enabled:true});
      assert.equal(v.config.enabled,true);
      assert.equal(checks,combined ? 0 : 1);
      assert.equal(await ev(button+'.hidden'),true);
      assert.match(await label(), fails ? (lang==='zh' ? /失败/ : /failed/i) : (lang==='zh' ? /新邮件/ : /new message/));
      writeFileSync(new URL(name+'-receipt.png',out), await shoot(p));
      // When the owner turned mail on before filling the key, a good login alone still isn't readiness.
      if (combined) {
        v.last_ok = null;
        v.error = 'imap_network';
        await click('mail-key'); await idle();
        assert.match(await label(), lang==='zh' ? /失败/ : /failed/i);
        v.error = null;
        for (const id of ['mail-test', 'mail-key']) {
          await click(id); await idle();
          assert.equal(checks,0, id + ' must never request full inbox processing');
          assert.match(await label(), lang==='zh' ? /立即检查/ : /Check now/);
        }
        await click('mail-check'); await idle();
        assert.equal(checks,1);
        await click('mail-test'); await idle();
        assert.match(await label(), lang==='zh' ? /新邮件/ : /new message/);
      }
      assert.equal(p.problems.length,0); assert.equal(p.offsite.length,0);
      console.log('PASS',name,combined?'combined':fails?'check failed':'add then enable');
    } finally { await p.dispose(); }
  }
} finally { if(browser) await browser.close(); await fake.stop(); await web.stop(); }
