#!/usr/bin/env node
// A notice shown while a popup is open is fitted around that popup (above its text field, one tier over it). Once the popup closes,
// the notice goes back to the middle of the page and loses data-popup-notice / --aj-notice-popup-z, however that popup closes:
// `hidden`, body[data-sheet] (#sheet), `open` (a native <dialog>), or by leaving the page. With another popup still under it the
// notice hangs on that one instead. And opening / closing popups 20 times
// adds no listener and no observer. Real page, encrypted fake host, CHROMIUM.
//   node web/test/notice-popup-close.mjs
//   NOTICE_POPUP_PUBLIC=<another public/>   run the same checks against another tree (the pre-fix one → the red run)
import assert from 'node:assert/strict';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, evaluate, navigate, waitFor, waitState } from './browser.mjs';

const other = process.env.NOTICE_POPUP_PUBLIC;
const web = await startWebServer({ port: 0, relayCsp: 'ws://127.0.0.1:*', ...(other ? { publicDir: other } : {}) });
const fake = await startFakeHost(), B = await launch();
let failed = 0;
const J = JSON.stringify, $ = (id) => `document.getElementById(${J(id)})`;

// Every live MutationObserver / ResizeObserver registration of the page, counted from its first script on.
const COUNT = `(()=>{const live=window.__observers=new Map();for(const name of ['MutationObserver','ResizeObserver']){const C=window[name];
  window[name]=class extends C{observe(...a){live.set(this,(live.get(this)||new Set()).add(a[0]));return super.observe(...a)}
    unobserve(t){live.get(this)?.delete(t);return super.unobserve?.(t)} disconnect(){live.delete(this);return super.disconnect()}}}})()`;

async function paired() {
  fake.reset();
  const p = await newPage(B, 390, 844, 'light', { touch: true, allow: [web.url, fake.relay + '/'] });
  await p.send('Page.addScriptToEvaluateOnNewDocument', { source: COUNT });
  await navigate(p, fake.newPairing(web.url + '?lang=zh'));
  await waitState(p, 'awaiting-approval'); await fake.approve(); await waitState(p, 'ready');
  await evaluate(p, `for(const id of ['phone-env-dismiss','a2hs-ok'])document.getElementById(id)?.click()`);
  return p;
}
const notice = `(()=>{const n=${$('toast')},r=n.getBoundingClientRect();return{on:n.classList.contains('on'),square:n.classList.contains('square'),middle:r.top+r.height/2,
  mark:n.dataset.popupNotice??null,z:n.style.getPropertyValue('--aj-notice-popup-z')}})()`;
const HALF = 844 / 2;

const popups = {
  // `hidden` on the popup itself
  hidden: {
    open: (p) => evaluate(p, `import('./js/agentname.js').then(m=>m.open())`),
    shown: `!${$('nameDlg')}.hidden`,
    close: (p) => evaluate(p, `${$('nameCancel')}.click()`),
  },
  // #sheet: body[data-sheet] is its switch. Written alone, so this case cannot pass thanks to some other attribute.
  'body[data-sheet]': {
    first: async (p) => {
      await fake.send({ t: 'question', id: 'a'.repeat(32), ttl: 180, text_max: 2000,   // long enough to scroll
        qs: ['周报发给谁？', '用哪种格式？', '什么时候发？'].map((q, i) => ({ q, h: '问题' + (i + 1), m: false, o: [{ l: '甲', d: '第一种' }, { l: '乙', d: '第二种' }] })) });
      await waitFor(p, `document.body.dataset.sheet==='1'&&[...document.querySelectorAll('#sheet textarea')].some(n=>n.getClientRects().length)`);
      await waitFor(p, `(()=>{const n=document.querySelector('#sheet textarea');n.scrollIntoView({block:'center'});const r=n.getBoundingClientRect();return r.top>200&&r.top<${HALF}})()`);   // as an owner answering it
    },
    open: (p) => evaluate(p, `document.body.dataset.sheet='1'`),
    shown: `document.body.dataset.sheet==='1'&&!${$('sheet')}.hidden`,
    close: (p) => evaluate(p, `document.body.dataset.sheet='0'`),
  },
  // a native modal <dialog>: `open`. The queue panel has no field of its own; one is added so the notice has something to clear.
  'dialog[open]': {
    first: (p) => evaluate(p, `(()=>{const i=document.createElement('input');i.id='npc-field';i.style.cssText='display:block;height:44px';${$('ownerQueueDialog')}.prepend(i)})()`),
    open: (p) => evaluate(p, `${$('ownerQueueDialog')}.showModal()`),
    shown: `${$('ownerQueueDialog')}.open`,
    close: (p) => evaluate(p, `${$('ownerQueueClose')}.click()`),
  },
  // taken out of the page (the mail server popup)
  removed: {
    open: (p) => evaluate(p, `import('./js/mail-servers.js').then(m=>{const f=Object.values(m).find(v=>typeof v==='function');f({imap:{},smtp:{}});})`),
    shown: `!!${$('mail-servers')}`,
    close: (p) => evaluate(p, `document.querySelector('#mail-servers button[type=button]').click()`),
  },
};
const say = (p) => evaluate(p, `import('./js/ui.js').then(m=>{m.toastOff();m.notify({kind:'info',shape:'square',text:'这是一条说明，完整内容显示在居中圆角通知卡内。',ms:60000});})`);
async function openPopup(p, k) {
  await popups[k].open(p);
  await waitFor(p, `${popups[k].shown}&&document.querySelectorAll('.aj-shared-popup').length>0&&import('./js/layers.js').then(m=>m.activeLayer()?.element().classList.contains('aj-shared-popup'))`);
}
async function C(name, fn) {
  try { await fn(); console.log('  ✓ ' + name); } catch (e) { failed++; console.log(`  ✗ ${name}: ${e?.message || e}`); }
}

try {
  for (const k of Object.keys(popups)) await C(`${k}: the notice returns to the middle when the popup closes`, async () => {
    const p = await paired(), it = popups[k];
    try {
      await it.first?.(p); await openPopup(p, k); await say(p);
      await waitFor(p, `(()=>{const n=${notice};return n.on&&n.mark==='1'})()`);
      const during = await evaluate(p, notice);
      assert.ok(during.square && during.z !== '' && during.middle < HALF - 20, 'open: lifted over the field and one tier up ' + J(during));
      await it.close(p);
      await waitFor(p, `!(${it.shown})`);
      const back = `(()=>{const n=${notice};return Math.abs(n.middle-${HALF})<1.5&&n.mark===null&&n.z===''})()`;
      await waitFor(p, back, 5000).catch(() => {});
      const after = await evaluate(p, notice);
      assert.ok(after.on, 'the notice is still on screen');
      assert.ok(Math.abs(after.middle - HALF) < 1.5 && after.mark === null && after.z === '', `closed: middle ${HALF}, no mark, no tier; got ${J(after)} (open: ${during.middle})`);
      assert.deepEqual(p.problems, []);
    } finally { await p.dispose(); }
  });

  // Two popups, one over the other: closing only the upper one hangs the notice on the lower one, not back in the middle.
  // `fits` = where the notice belongs on the top popup now: 12 px above its highest field in view, at most the middle, one tier up.
  // (Read then, not remembered: #sheet scrolls back to its top when another popup covers it, so its field may have moved.)
  const fits = (which) => `import('./js/layers.js').then(m=>{const n=${$('toast')},r=n.getBoundingClientRect(),top=m.activeLayer()?.element();if(!top)return false;
    const f=[...top.querySelectorAll('input:not([type=hidden]),textarea,select')].map(e=>e.getBoundingClientRect()).filter(q=>q.height&&q.top>=0&&q.top<844).map(q=>q.top);
    const want=Math.min(${HALF},Math.min(844,...f)-12-r.height/2);
    return {ok:${which}&&n.classList.contains('on')&&n.dataset.popupNotice==='1'&&Math.abs(r.top+r.height/2-want)<1.5&&n.style.getPropertyValue('--aj-notice-popup-z')===String(Number(getComputedStyle(top).zIndex)+1),
      top:top.id,want,middle:r.top+r.height/2,mark:n.dataset.popupNotice??null,z:n.style.getPropertyValue('--aj-notice-popup-z'),tier:getComputedStyle(top).zIndex}})`;
  const settles = async (p, which, what) => {
    await waitFor(p, `${fits(which)}.then(x=>x.ok)`, 5000).catch(() => {});
    const x = await evaluate(p, fits(which));
    assert.ok(x.ok, what + ' ' + J(x));
  };
  for (const [lower, upper, first] of [['hidden', 'removed'], ['body[data-sheet]', 'hidden'], ['hidden', 'dialog[open]'],
    ['hidden', 'removed', true], ['body[data-sheet]', 'hidden', true], ['hidden', 'dialog[open]', true]]) await C(`${upper} over ${lower}${first ? ', opened under a notice already there' : ''}: closing the upper one hangs the notice on the lower one`, async () => {
    const p = await paired(), down = popups[lower], up = popups[upper], onLower = `(${down.shown}&&!(${up.shown}))`, onUpper = `(${down.shown}&&${up.shown})`;
    try {
      await down.first?.(p); await up.first?.(p);
      await openPopup(p, lower);
      if (first) { await say(p); await settles(p, onLower, 'on the lower popup before'); }
      await openPopup(p, upper);
      if (!first) await say(p);
      await settles(p, onUpper, 'over both: on the upper popup');
      await up.close(p); await waitFor(p, onLower);
      await settles(p, onLower, 'the upper one closed: on the lower popup');
      await down.close(p);
      await waitFor(p, `(()=>{const n=${notice};return n.on&&Math.abs(n.middle-${HALF})<1.5&&n.mark===null&&n.z===''})()`);
      assert.deepEqual(p.problems, []);
    } finally { await p.dispose(); }
  });

  await C('20 rounds of every popup add no listener and no observer', async () => {
    const p = await paired();
    try {
      const listeners = async () => {
        const n = {};
        for (const [name, expr] of Object.entries({ window: 'window', document: 'document', body: 'document.body', toast: $('toast'), sheet: $('sheet'), nameDlg: $('nameDlg'), queue: $('ownerQueueDialog'), viewport: 'visualViewport' })) {
          const { result } = await p.send('Runtime.evaluate', { expression: expr });
          n[name] = (await p.send('DOMDebugger.getEventListeners', { objectId: result.objectId })).listeners.length;
        }
        // on nodes that are still in the page: an observer of a removed node goes with it
        n.observers = await evaluate(p, `[...window.__observers.values()].reduce((a,s)=>a+[...s].filter(t=>t.isConnected!==false).length,0)`);
        return n;
      };
      const round = async () => {
        for (const k of Object.keys(popups)) { await openPopup(p, k); await say(p); await waitFor(p, `${$('toast')}.dataset.popupNotice==='1'`); await popups[k].close(p); await waitFor(p, `!(${popups[k].shown})`); }
        await evaluate(p, `import('./js/ui.js').then(m=>m.toastOff())`);
      };
      for (const k of Object.keys(popups)) await popups[k].first?.(p);
      await popups['body[data-sheet]'].close(p);
      await round();   // lazily built parts exist from here on
      const before = await listeners();
      for (let i = 0; i < 20; i++) await round();
      const after = await listeners();
      console.log('    ' + J(before) + ' → ' + J(after));
      assert.ok(before.observers > 0 && before.document > 0, 'the counters see the page');
      assert.deepEqual(after, before);
      assert.deepEqual(p.problems, []);
    } finally { await p.dispose(); }
  });
} finally { await B.close(); await fake.stop(); await web.stop(); }
console.log(failed ? `notice-popup-close: ${failed} FAILED` : 'notice-popup-close: all passed');
process.exit(failed ? 1 : 0);
