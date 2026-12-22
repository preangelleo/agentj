import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';

// Run the actual gesture bindings with a simulated recorder and a monotonic clock.
// A unit test of pttEnd alone misses the re-arm check at the next pointerdown.
const relay = readFileSync(new URL('../public/js/relay.js', import.meta.url), 'utf8');
function section(start, end) {
  const from = relay.indexOf(start), to = relay.indexOf(end, from);
  assert.ok(from >= 0 && to > from, start);
  return relay.slice(from, to);
}
const gestures = [
  section('const PTT_MIN_MS =', '// P182: a take is cut').replace('export function', 'function'),
  section('function pttLock(', '// P182: Screen Wake Lock'),
  section('function pttEnd(', '// A take longer than'),
  section('mic.addEventListener("pointerdown"', 'mic.addEventListener("contextmenu"'),
].join('\n');

test('lock, press again, slide out, release, press again at +100 ms', () => {
  const handlers = {}, takes = [];
  let now = 1000, stops = 0, releases = 0;
  const noop = () => {};
  runInNewContext(gestures + `
    function pttStart(id, y0) {
      ptt = {id, y0, t0: performance.now(), stream: {}, cancel: false, locked: false,
        rec: {state: 'recording', stop}, micLease: {release}};
      takes.push(ptt);
    }`, {
    mic: {addEventListener(name, fn) { handlers[name] = fn; }, setPointerCapture: noop,
      getBoundingClientRect: () => ({left: 0, top: 200, right: 64, bottom: 264, height: 64})},
    takes, performance: {now: () => now}, stop() { stops++; }, release() { releases++; },
    window: {addEventListener: noop}, document: {}, input: {}, navigator: {},
    clearTimeout: noop, clearInterval: noop, wakeOn: noop, wakeOff: noop, meterOff: noop,
    pttUI: noop, toast: noop, t: noop,
  });
  const fire = (name, pointerId, y = 232) => handlers[name]({
    pointerId, pointerType: 'touch', button: 0, isPrimary: true, preventDefault: noop, clientX: 32, clientY: y,
  });
  fire('pointerdown', 1);
  now += 60;
  fire('pointerup', 1);
  assert.equal(takes[0].locked, true);
  now += 600;
  fire('pointerdown', 2);
  fire('pointermove', 2, 50);
  assert.equal(takes[0].cancel, true);
  fire('pointerup', 2, 50);
  assert.equal(takes[0].send, false);
  assert.equal(stops, 1);
  assert.equal(releases, 1);
  now += 100;
  fire('pointerdown', 3);
  assert.equal(takes.length, 2);
  assert.equal(takes[1].id, 3);
  assert.equal(takes[1].locked, false);
  // A genuine finish still suppresses an accidental repeat tap during the next 400 ms.
  fire('pointerup', 3);
  now += 600;
  fire('pointerdown', 4);
  fire('pointerup', 4);
  assert.equal(takes[1].send, true);
  now += 100;
  fire('pointerdown', 5);
  assert.equal(takes.length, 2);
  now += 300;
  fire('pointerdown', 6);
  assert.equal(takes.length, 3);
});
