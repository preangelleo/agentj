// The actual remote UI and touch input, paired to an isolated fixture over Noise.
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { evaluate, launch, navigate, newPage, shoot, tap, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const json = path => JSON.parse(readFileSync(new URL(path, import.meta.url), 'utf8'));
const locale = json('../i18n/web.zh.json');
// The bundled poetry catalogue has remote references. Supply the two bodies shown in the screenshots offline.
const poetryBodies = new Map([
  ['spring-dawn', '春眠不觉晓，\n处处闻啼鸟。\n夜来风雨声，\n花落知多少。'],
  ['quiet-night', '床前明月光，\n疑是地上霜。\n举头望明月，\n低头思故乡。'],
]);
const courses = [
  ['../../host/agentj/cardpacks/tang-song-learning', 'lessons.json', 'light'],
  ['../../docs/examples/learning-card-english', 'words.json', 'dark'],
].map(([path, file, screenshotTheme]) => ({
  card: { ...json(`${path}/card.json`), on: true },
  lessons: json(`${path}/sample/${file}`).lessons,
  screenshotTheme,
}));
const out = process.env.LEARNING_AUTOADVANCE_OUT;
if (out) mkdirSync(out, { recursive: true });
const q = JSON.stringify;
const title = "document.querySelector('.jc-learning-lesson h2')?.textContent";
const mark = "document.querySelector('[data-learn-op=mark]')";
const status = "document.querySelector('.jc-learning-status')?.textContent";
const fail = [];

async function press(page, op) {
  const point = await evaluate(page, `(() => {
    const button = document.querySelector('[data-learn-op=${op}]');
    button.scrollIntoView({ block: 'nearest', behavior: 'instant' });
    const r = button.getBoundingClientRect();
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    return !button.disabled && button.contains(document.elementFromPoint(x, y)) ? { x, y } : null;
  })()`);
  assert.ok(point, `the ${op} button can receive a real touch`);
  await tap(page, point.x, point.y);
}

function shown(page, lesson, done) {
  return waitFor(page, `${title}===${q(lesson.title)} && ${mark}?.dataset.done===${q(String(done))} && !${mark}.disabled`, 1800);
}

const web = await startWebServer({ publicDir: process.env.LEARNING_AUTOADVANCE_PUBLIC_DIR });
const host = await startFakeHost();
const browser = await launch();
try {
  for (const { card, lessons, screenshotTheme } of courses) for (const theme of ['light', 'dark']) {
    host.reset();
    host.st.caps = ['jcards1'];
    host.st.prefs = { appearance: { language: 'zh', theme }, voice: { speak_replies: false, wake_enabled: false } };

    let position, completed, revision, requests, reject, hold;
    let reads = 0;
    function snapshot() {
      const lesson = lessons[position - 1];
      const entry = { subtitle: '', sources: [], body: poetryBodies.get(lesson.id) || '', ...lesson };
      return { ok: true, id: card.id, template: 'learning', anchors: [], actions: [], links: [],
        learning: { position, entry, total: lessons.length, completed: completed.size, done: completed.has(entry.id),
          today: revision ? position : null, reminder: false, due: false, revision: String(revision),
          unit_label: card.unit_label } };
    }
    host.st.onApp = async (_connection, m, send) => {
      const reply = async (type, result) => {
        await send({ t: type, r: m.r, ...result });
        return true;
      };
      if (m.t === 'jcard_list') return reply('jcard_items', { cards: [card] });
      if (m.id !== card.id) return false;
      if (m.t === 'jcard_get') {
        reads++;
        return reply(m.t, snapshot());
      }
      if (m.t !== 'jcard_learning') return false;
      requests.push(m);
      const currentEntry = lessons[position - 1].id;
      if (m.op === reject) return reply(m.t, { ok: false, id: card.id, why: 'unreadable' });
      if (m.revision !== String(revision)) return reply(m.t, { ok: false, id: card.id, why: 'conflict' });
      if (m.op === 'mark' && m.entry !== currentEntry) {
        return reply(m.t, { ok: false, id: card.id, why: 'bad_request' });
      }
      if (m.op === 'mark') {
        if (m.done) completed.add(m.entry);
        else completed.delete(m.entry);
      } else if (m.op === 'jump' && m.number >= 1 && m.number <= lessons.length) {
        position = m.number;
      } else {
        return reply(m.t, { ok: false, id: card.id, why: 'bad_request' });
      }
      revision++;
      const result = snapshot();
      if (!hold) return reply(m.t, result);
      const response = hold;
      hold = null;
      response.arrived();
      response.release.then(() => reply(m.t, result));
      return true;
    };

    const page = await newPage(browser, 390, 844, theme, { touch: true, allow: [web.url, host.relay + '/'] });
    try {
      await navigate(page, host.newPairing(web.url + '?lang=zh'));
      await waitState(page, 'awaiting-approval');
      await host.approve();
      await waitState(page, 'ready');
      await evaluate(page, "document.getElementById('phone-env-dismiss')?.click();if(!document.getElementById('a2hs').hidden)document.getElementById('a2hs-ok').click()");
      await host.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
      await waitFor(page, `document.documentElement.dataset.theme===${q(theme)} && innerWidth===390`);
      await evaluate(page, "import('./js/jcards.js').then(m=>m.refresh())");

      const saveShot = async phase => {
        if (out && theme === screenshotTheme) writeFileSync(join(out, `${theme}-390-${phase}.png`), await shoot(page));
      };
      async function check(name, start, done, run) {
        try {
          position = start;
          const entry = lessons[position - 1];
          completed = new Set(done ? [entry.id] : []);
          revision = 0;
          requests = [];
          reject = null;
          hold = null;
          const expectedReads = reads + 1;
          await evaluate(page, `import('./js/five-pages.js').then(m=>m.openTarget(${q(card.id)}))`);
          await shown(page, entry, done);
          assert.equal(reads, expectedReads, 'opening the card rendered a fresh host snapshot');
          await run(entry);
          console.log(`PASS ${card.id} ${theme} ${name}`);
        } catch (error) {
          fail.push(`${card.id} ${theme} ${name}: ${error.message}`);
          console.error(`FAIL ${fail.at(-1)}`);
        }
      }
      const writes = () => requests.map(({ op, entry, done, revision, number }) => op === 'mark'
        ? { op, entry, done, revision }
        : { op, number, revision });

      await check('save then advance', 1, false, async entry => {
        await evaluate(page, 'document.fonts.ready');
        await saveShot('before');
        const arrived = Promise.withResolvers();
        const release = Promise.withResolvers();
        hold = { arrived: arrived.resolve, release: release.promise };
        const timer = setTimeout(() => arrived.reject(new Error('mark request did not reach the host')), 1800);
        try {
          await press(page, 'mark');
          await arrived.promise;
          assert.deepEqual(writes(), [{ op: 'mark', entry: entry.id, done: true, revision: '0' }]);
          assert.equal(await evaluate(page, title), entry.title);
        } finally {
          clearTimeout(timer);
          release.resolve();
        }
        await shown(page, lessons[1], false);
        assert.deepEqual(writes(), [
          { op: 'mark', entry: entry.id, done: true, revision: '0' },
          { op: 'jump', number: 2, revision: '1' },
        ]);
        await saveShot('after');
      });

      await check('last lesson stays', lessons.length, false, async entry => {
        await press(page, 'mark');
        await shown(page, entry, true);
        assert.deepEqual(writes(), [{ op: 'mark', entry: entry.id, done: true, revision: '0' }]);
        assert.equal(await evaluate(page, "document.querySelector('[data-learn-op=next]').disabled"), true);
        assert.match(await evaluate(page, status), /已学完/);
      });

      await check('undo stays on a nonfinal lesson', 1, true, async entry => {
        await press(page, 'mark');
        await shown(page, entry, false);
        assert.deepEqual(writes(), [{ op: 'mark', entry: entry.id, done: false, revision: '0' }]);
      });

      await check('failed save stays', 1, false, async entry => {
        reject = 'mark';
        await press(page, 'mark');
        await waitFor(page, `${status}===${q(locale.p360.unreadable)}`);
        await shown(page, entry, false);
        assert.deepEqual(writes(), [{ op: 'mark', entry: entry.id, done: true, revision: '0' }]);
        assert.equal(completed.size, 0);
      });

      await check('failed next keeps the saved mark', 1, false, async entry => {
        reject = 'jump';
        await press(page, 'mark');
        await waitFor(page, `${status}===${q(locale.p360.unreadable)}`, 1800);
        await shown(page, entry, true);
        assert.deepEqual(writes(), [
          { op: 'mark', entry: entry.id, done: true, revision: '0' },
          { op: 'jump', number: 2, revision: '1' },
        ]);
        assert.deepEqual(completed, new Set([entry.id]));
        reject = null;
        // The same Next control remains usable without resubmitting the saved mark.
        await press(page, 'next');
        await shown(page, lessons[1], false);
        assert.deepEqual(writes().slice(2), [{ op: 'jump', number: 2, revision: '1' }]);
      });
      await check('390px body is fully visible and copyable', 1, false, async entry => {
        const body = entry.body ?? poetryBodies.get(entry.id);
        await evaluate(page, 'document.fonts.ready');
        const layout = await evaluate(page, `(() => {
          const text = document.querySelector('.jc-learning-lesson .codeblock code');
          const pre = text.parentElement, canvas = document.getElementById('five-page');
          const range = document.createRange();
          range.selectNodeContents(text);
          const fragments = [...range.getClientRects()].filter(rect => rect.width > 0);
          const bounds = pre.getBoundingClientRect();
          return {
            text: text.textContent,
            lines: new Set(fragments.map(rect => rect.top)).size,
            visible: fragments.every(rect => rect.left >= Math.max(0, bounds.left) - 1
              && rect.right <= Math.min(innerWidth, bounds.right) + 1
              && rect.top >= Math.max(0, bounds.top) && rect.bottom <= Math.min(innerHeight, bounds.bottom)),
            overflow: [pre, canvas, document.documentElement].map(el => el.scrollWidth - el.clientWidth),
          };
        })()`);
        assert.equal(layout.text, body, 'the body contains the complete source text');
        if (out) writeFileSync(join(out, `${card.id}-390-${theme}.png`), await shoot(page));
        assert.deepEqual(layout.overflow, [0, 0, 0], 'the body, card page and viewport have no horizontal overflow');
        assert.ok(layout.visible, 'all rendered text fits inside the body and viewport');
        assert.ok(layout.lines >= Math.max(2, body.split('\n').length), 'the body wraps and preserves authored line breaks');
        await evaluate(page, "document.querySelector('.jc-learning-lesson .codeblock .copy').click()");
        await waitFor(page, `navigator.clipboard.readText().then(text=>text===${q(body)})`);
      });

      assert.deepEqual(page.problems, [], `${card.id}: browser errors`);
      assert.deepEqual(page.offsite, [], `${card.id}: offsite requests`);
    } finally {
      await page.dispose();
    }
  }
  assert.deepEqual(fail, []);
} finally {
  await browser.close();
  await host.stop();
  await web.stop();
}
