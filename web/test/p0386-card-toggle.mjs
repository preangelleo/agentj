// Settings card switches via browser touch input on an isolated paired Noise session.
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { evaluate, launch, navigate, newPage, rect, shoot, tap, waitFor, waitState } from './browser.mjs';
import { startFakeHost } from './fakehost.mjs';
import { startWebServer } from './serve.mjs';

const q = JSON.stringify;
const json = path => JSON.parse(readFileSync(new URL(path, import.meta.url), 'utf8'));
const tang = json('../../host/agentj/cardpacks/tang-song-learning/card.json');
const english = json('../../docs/examples/learning-card-english/card.json');
const stock = json('../../host/tests/fixtures/p360_cards.json').list.cards.filter(card => card.official);
// The 0.30.87 Fitness V0 manifest is on its own branch. Exercise its phone row here.
const fitness = { id: 'official-fitness', name: { zh: '健身卡', en: 'Fitness' },
  description: { zh: '设定周计划，记录练习，查看本周进度。', en: 'Set a weekly plan, log activity, and see your progress.' },
  icon: 'bolt', accent: 'emerald-oasis', template: 'fitness' };
const plaza = { id: 'plaza-checklist', name: { zh: '广场清单', en: 'Plaza Checklist' },
  description: { zh: '记录清单进度。', en: 'Track checklist progress.' },
  icon: 'checklist', accent: 'windstorm', template: 'checklist' };
const switchFor = id => `#set-cards-list [data-card=${q(id)}] [role=switch]`;
const poetryPermission = { digest: '0123456789abcd00', text: [
  '数据：主机上这张卡自己的文件 lessons.json',
  ...tang.learningSources.map(({credit, license, repo, commit, path, sha256}) =>
    `学习数据由主机下载并校验 SHA-256：「${credit}」 (${license}) · raw.githubusercontent.com/${repo}/${commit}/${path}\nSHA-256: ${sha256}`),
  '空白解读可以由你的 Agent 补充并存在主机上。',
  '学习进度和每日提醒设置存在主机上，只供这台遥控器使用。',
  '没有按钮',
  '卡片拿不到密钥，按钮只会变成你确认后才发的消息，或调用上面列出的本机服务。',
].join('\n') };
const permissions = new Map([[tang.id, poetryPermission], [plaza.id, { text: '数据：主机上这张卡自己的文件 items.json', digest: '0123456789abcdef' }]]);
const out = process.env.AJ_CARD_TOGGLE_SHOTS;
if (out) mkdirSync(out, { recursive: true });

async function click(page, selector) {
  await waitFor(page, `document.querySelector(${q(selector)})?.getClientRects().length > 0`);
  await evaluate(page, `document.querySelector(${q(selector)}).scrollIntoView({block:'center',behavior:'instant'})`);
  await waitFor(page, `(() => {
    const target = document.querySelector(${q(selector)});
    if (!target) return false;
    const {x,y,width,height} = target.getBoundingClientRect();
    return target.contains(document.elementFromPoint(x + width / 2, y + height / 2));
  })()`);
  const { x, y } = await rect(page, selector);
  await tap(page, x, y);
}

async function awaitHostRequest(request, message) {
  const timeout = Promise.withResolvers();
  const timer = setTimeout(() => timeout.reject(new Error(message)), 8000);
  try {
    return await Promise.race([request.promise, timeout.promise]);
  } finally {
    clearTimeout(timer);
  }
}

const web = await startWebServer({ publicDir: process.env.AJ_CARD_TOGGLE_PUBLIC });
const host = await startFakeHost();
const browser = await launch();
const unexpected = [];
try {
  for (const theme of ['light', 'dark']) {
    host.reset();
    host.st.caps = ['jcards1'];
    host.st.prefs = { appearance: { theme, language: 'zh' }, approval: { level: theme === 'light' ? 'standard' : 'full' } };
    const cards = [...stock, ...[tang, english, fitness, plaza].map(card => ({
      id: card.id, name: card.name, desc: card.description, icon: card.icon, accent: card.accent, template: card.template,
      official: card !== plaza, on: false,
      ...(card === plaza ? { src: 'plaza' } : {}),
      ...(card.learningSources ? { downloads: true } : {}),
    }))];
    const sets = [];
    const closingReview = Promise.withResolvers();
    let pendingPoetry = closingReview;
    let pendingList;
    let refuse = false;
    permissions.set(tang.id, poetryPermission);
    host.st.onApp = async (_connection, message, send) => {
      const { t, r, id, on, seen } = message;
      if (t === 'jcard_list') {
        const reply = () => send({ t: 'jcard_items', r, cards });
        if (pendingList) {
          pendingList.resolve(reply);
          pendingList = undefined;
        } else await reply();
      } else if (t === 'jcard_perm') {
        const permission = permissions.get(id);
        const reply = () => send({ t, r, id, ok: !!permission, ...permission });
        if (id === tang.id && pendingPoetry) {
          pendingPoetry.resolve(reply);
          pendingPoetry = undefined;
        } else await reply();
      } else if (t === 'jcard_set') {
        sets.push({ id, on, seen });
        const card = cards.find(card => card.id === id);
        const ok = !refuse && !!card && (!on || !permissions.has(id) || seen === permissions.get(id).digest);
        if (ok) card.on = on;
        await send({ t: 'jcard_res', r, id, ok, on: card?.on });
      } else return false;
      return true;
    };

    const page = await newPage(browser, 390, 844, theme, { touch: true, allow: [web.url, host.relay + '/'] });
    try {
      await navigate(page, host.newPairing(web.url + '?lang=zh'));
      await waitState(page, 'awaiting-approval');
      await host.approve();
      await waitState(page, 'ready');
      await evaluate(page, "document.getElementById('phone-env-dismiss')?.click(); if(!document.getElementById('a2hs').hidden) document.getElementById('a2hs-ok').click()");
      await host.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' });
      await waitFor(page, `document.documentElement.dataset.theme === ${q(theme)}`);
      await click(page, '#setBtn');
      await click(page, '#set-cards-nav');
      await waitFor(page, `document.querySelectorAll('#set-cards-list [role=switch]').length === ${cards.length}`);
      const visiblePopup = "Array.from(document.querySelectorAll('[aria-modal=true],dialog[open]')).some(e=>e.id!=='settings' && e.getClientRects().length)";
      const state = (id, on) => `document.querySelector(${q(switchFor(id))})?.matches('[aria-checked="${on}"]:not(:disabled)')`;
      const poetryRow = '#set-cards-list [data-card=' + q(tang.id) + ']';
      const poetrySwitch = switchFor(tang.id);
      await evaluate(page, `document.querySelector(${q(poetrySwitch)}).scrollIntoView({block:'center',behavior:'instant'})`);
      await click(page, poetrySwitch);
      const sendClosedReview = await awaitHostRequest(closingReview, 'The first poetry opening did not ask the Host for permissions');
      await waitFor(page, `document.querySelector(${q(poetrySwitch)})?.disabled`);
      await click(page, poetrySwitch);
      await evaluate(page, "import('./js/settings.js').then(m => m.close())");
      await sendClosedReview();
      assert.equal(sets.length, 0, 'unseen terms or closing Settings cannot enable an external source');
      await click(page, '#setBtn');
      await evaluate(page, "import('./js/jcards.js').then(m => m.refresh())");
      const unchangedCatalogue = Promise.withResolvers();
      const inFlightReview = Promise.withResolvers();
      pendingList = unchangedCatalogue;
      pendingPoetry = inFlightReview;
      await click(page, '#set-cards-nav');
      const sendCatalogue = await awaitHostRequest(unchangedCatalogue, 'Cards did not refresh its catalogue on entry');

      for (const card of [tang, english, fitness, plaza]) {
        for (const on of [true, false]) {
          const target = cards.find(({ id }) => id === card.id);
          const prior = sets.length;
          const selector = switchFor(card.id);
          await evaluate(page, `document.querySelector(${q(selector)}).scrollIntoView({block:'center',behavior:'instant'})`);
          await waitFor(page, state(card.id, !on));
          if (on && permissions.has(card.id)) {
            await click(page, selector);
            if (card === tang) {
              const sendReview = await awaitHostRequest(inFlightReview, 'The reopened poetry row did not request permissions');
              await sendCatalogue();
              await evaluate(page, "import('./js/jcards.js').then(m => m.refresh())");
              await sendReview();
            }
            const summary = '#set-cards-list [data-card=' + q(card.id) + '] .jc-src';
            await waitFor(page, `document.querySelector(${q(summary)})?.getClientRects().length > 0
              && document.querySelector(${q(summary)})?.textContent.includes(${q(permissions.get(card.id).text)})
              && (${state(card.id, false)})`);
            assert.equal(sets.length, prior, 'review does not enable the card');
          }
          await click(page, selector);
          await waitFor(page, `(${visiblePopup}) || (${state(card.id, on)})`);
          const popup = await evaluate(page, visiblePopup);
          if (card === tang && on && out) writeFileSync(join(out, `390-${theme}.png`), await shoot(page));
          if (popup) {
            unexpected.push(`${theme} ${card.name.zh} ${on ? 'on' : 'off'}`);
            await click(page, '#confirm-yes');
          }
          await waitFor(page, state(card.id, on));
          assert.equal(target.on, on, `${theme} ${card.id}: host switch saved`);
          assert.deepEqual(sets.slice(prior), [{ id: card.id, on, seen: on ? permissions.get(card.id)?.digest : undefined }]);
          assert.equal(await evaluate(page, visiblePopup), false);
        }
      }
      await evaluate(page, `document.querySelector(${q(poetrySwitch)}).scrollIntoView({block:'center',behavior:'instant'})`);
      await waitFor(page, state(tang.id, false));
      await click(page, poetrySwitch);
      await waitFor(page, `document.querySelector(${q(poetryRow + ' .jc-src')})?.textContent.includes(${q(poetryPermission.text)}) && (${state(tang.id, false)})`);
      const changed = { ...poetryPermission, digest: 'fedcba9876543210', text: poetryPermission.text + '\n来源摘要更新' };
      permissions.set(tang.id, changed);
      const before = sets.length;
      await click(page, poetrySwitch);
      await waitFor(page, `document.querySelector(${q(poetryRow + ' .jc-src')})?.textContent.includes(${q(changed.text)})
         && (${state(tang.id, false)})`);
      assert.deepEqual(sets.slice(before), [{ id: tang.id, on: true, seen: poetryPermission.digest }]);
      assert.equal(cards.find(card => card.id === tang.id).on, false, 'changed terms require a new owner tap');
      assert.equal(await evaluate(page, visiblePopup), false);
      await waitFor(page, `!document.querySelector('#toast.on')`);
      await click(page, poetrySwitch);
      await waitFor(page, state(tang.id, true));
      assert.deepEqual(sets.slice(before + 1), [{ id: tang.id, on: true, seen: changed.digest }]);
      console.log(`PASS ${theme}: pre-decision disclosure, closed Settings, stale terms and new owner tap`);

      refuse = true;
      const prior = sets.length;
      await click(page, switchFor(fitness.id));
      await waitFor(page, `(${state(fitness.id, false)}) && document.querySelector('#toast.on')?.textContent.length > 0`);
      assert.equal(sets.length, prior + 1);
      assert.equal(await evaluate(page, visiblePopup), false);
      assert.deepEqual(page.problems, []);
    } finally {
      await page.dispose();
    }
  }
  assert.deepEqual(unexpected, [], 'Card switches must never open a dialog');
  console.log('PASS: 390 px light and dark, four card types on/off, host digest and refusal');
} finally {
  await browser.close();
  await host.stop();
  await web.stop();
}
