// vr-cloud-red-popup-tail-1222 · evaluate() never loses a pending promise to the garbage collector (tests/lib/cdp-eval.mjs).
// With Runtime.evaluate {awaitPromise:true} older Chromium (seen on 123) answers "Promise was collected" for part 2; newer ones keep it.
// Part 1 pins the contract every browser test relies on: values by value, thrown and rejected errors as errors.
import assert from 'node:assert/strict';
import { startWebServer } from './serve.mjs';
import { launch, newPage, navigate, evaluate, sleep } from './browser.mjs';
import { launchBrowser } from '../../tests/lib/browser.mjs';

const web = await startWebServer(), B = await launch();
let pass = 0;
const contract = async (ev, name) => {
  for (const [expr, want] of [['1+1', 2], ['"x"', 'x'], ['null', null], ['void 0', undefined], ['({a:[1,{b:2}]})', { a: [1, { b: 2 }] }], ['[1,2]', [1, 2]], ['let q=1;q+1', 2],
    ['Promise.resolve({a:1})', { a: 1 }], ['(async()=>[3])()', [3]], ['Promise.resolve()', undefined], ["import('./js/i18n-none.js').then(()=>1,()=>'missing')", 'missing']]) assert.deepEqual(await ev(expr), want, name + ' ' + expr);
  await assert.rejects(ev('(()=>{throw new TypeError("sync")})()'), /TypeError: sync/); await assert.rejects(ev('Promise.reject(new Error("later"))'), /Error: later/); pass++;
};
try {
  const p = await newPage(B, 390, 844, 'light', { allow: [web.url] });
  try {
    await navigate(p, web.url);
    await contract((e) => evaluate(p, e), 'web');
    // 2. promises only the evaluation knows about, collected hard while they are pending
    let lost = [];
    for (let i = 0; i < 20; i++) evaluate(p, `import('./js/longrec.js').then(()=>new Promise(()=>{}))`).then((v) => lost.push(v), (e) => lost.push(e.message));
    await sleep(150);
    for (let i = 0; i < 6; i++) { await p.send('HeapProfiler.collectGarbage'); await sleep(80); }
    assert.deepEqual(lost, [], 'no pending promise is collected'); pass++;
  } finally { await p.dispose(); }
} finally { await B.close(); }
const H = await launchBrowser();
try { const q = await H.newPage(); await q.goto(web.url); await contract((e) => q.eval(e), 'host'); }
finally { await H.close(); await web.stop(); }
console.log('p1222-eval-held: PASS', pass);
