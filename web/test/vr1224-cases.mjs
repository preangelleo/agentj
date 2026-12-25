// vr-cloud-pending-cards-1224: every way in, every way out, what stays out, who holds the disc, old and cleared messages,
// and an older page or computer on either side.
//   node web/test/vr1224-cases.mjs sources|priority|command|old|late|compat    VR1224_OLD=<public/ of the base tree> for compat
import { world, suite, click, badge, waitBadge, onPage, words, toast, rowsOf, openList, pageNumber, row, answer, shot, clean, seen, evaluate, waitFor, waitState, sleep, reload, assert } from './vr1224-lib.mjs';

const which = process.argv[2], S = suite(), hex = (c) => c.repeat(32);
const CONFIRM = '看看这个方案。\n\n```agentj\n{"component":"confirm","title":"发布","message":"现在发布吗","choices":["发布","先不发"]}\n```';
const CHOOSE = '```agentj\n{"component":"choose","title":"选配色","questions":[{"label":"主色","type":"single","options":["灰","米"]}]}\n```';
const FORM = '```agentj\n{"component":"form","title":"填地址","fields":[{"id":"addr","label":"地址","type":"text"}]}\n```';
const RUN = '在 Agent J 主机上运行：\n\n```sh\nagentj doctor\n```';
const REPLY = '要合并吗？\n\n[合并](reply:合并) · [等等](reply:等等)';
const heard = async (W, re) => { let v; for (let n = 0; n < 80; n++) { v = await W.view(); if (re.test(v.got.at(-1) || '')) return; await sleep(50); } assert.match(v.got.at(-1) || '', re); };
const gone = async (W, p, id) => { await waitFor(p, `true`); for (let n = 0; n < 60; n++) { if (!(await W.ids()).includes(id)) return; await sleep(50); } throw new Error('still in the list: ' + id); };
const hidden = (p, id) => evaluate(p, `!(${seen(id)})`);
const more = (p) => evaluate(p, `[...document.querySelectorAll('#pendMore button')].map(b=>b.textContent)`);
const shutSheet = async (p) => { await click(p, '#pendClose'); await waitFor(p, `document.getElementById('pendMenu').hidden`); };
const QS = [{ q: '报告用哪种格式？', h: '格式', m: false, o: [{ l: '表格', d: '' }, { l: '文字', d: '' }] }];
const question = async (W, id) => { await W.op('question', { id, qs: QS }); await W.fake.send({ t: 'question', id, ttl: 180, qs: QS }); };
const card = async (W, id, summary, extra = {}) => { await W.op('ask', { id, summary, passkey: !!extra.passkey_required }); await W.fake.ask({ id, tool: 'Bash', summary, ttl: 300, ...extra }); };
const sheet = (p, up) => waitFor(p, `document.body.dataset.sheet==='${up ? 1 : 0}'`);

const groups = {
  async sources() {
    const W = await world();
    await S.check('ordinary reports and quoted or shown examples never enter', async () => {
      const p = await W.open();
      await W.add('都做完了，没有要你定的。'); await W.add('写法是这样：\n\n```\n[好](reply:好)\n```'); await W.add('> [好](reply:好)');
      await W.add('```sh\nagentj doctor\n```'); await W.add('最后一条普通报告。');
      await onPage(p, '最后一条普通报告'); await sleep(200);
      assert.equal(await badge(p), null); assert.deepEqual(await W.ids(), []); clean(p);
    });
    await S.check('reply button · confirm card · choose card: tapped, words unchanged, off the list', async () => {
      await W.reset(); const p = await W.open();
      const a = await W.add(REPLY); await onPage(p, '要合并吗'); await waitBadge(p, 1);
      await answer(p, '合并'); await gone(W, p, a); await heard(W, /合并$/);
      const b = await W.add(CONFIRM); await onPage(p, '看看这个方案'); await waitBadge(p, 1);
      await click(p, '#words .reply-component button', '发布'); await gone(W, p, b); await heard(W, /发布: 发布$/);
      const c = await W.add(CHOOSE); await waitBadge(p, 1); await waitFor(p, `!!document.querySelector('#words .reply-component')&&document.getElementById('words').textContent.includes('选配色')`);
      await waitFor(p, `!document.querySelector('#words .rc-option input').disabled`); await click(p, '#words .rc-option', '灰');
      await waitFor(p, `[...document.querySelectorAll('#words .rc-submit')].some(b=>!b.disabled)`); await click(p, '#words .rc-submit');
      await gone(W, p, c); await heard(W, /选配色：主色 灰/);
      assert.deepEqual(W.fake.st.says.map((m) => [m.pend?.g, m.card?.title]), [['0', undefined], ['c0', undefined], [undefined, '选配色']]);
      await waitBadge(p, null); clean(p);
    });
    const fill = async (p) => {
      await waitFor(p, `!!document.querySelector('#words .reply-component .fin')&&!document.querySelector('#words .rc-submit').disabled`);
      await evaluate(p, `(()=>{const i=document.querySelector('#words .reply-component .fin');i.value='上海';i.dispatchEvent(new Event('input',{bubbles:true}));return true})()`);
    };
    await S.check('a form is submitted from its card and leaves the list; the walk goes on to the next one', async () => {
      await W.reset(); const p = await W.open(), id = await W.add(FORM), next = await W.add(REPLY);
      await waitBadge(p, 2); await openList(p); await row(p, id); await fill(p); await click(p, '#words .rc-submit');
      await gone(W, p, id); await heard(W, /填地址：地址 上海$/); await onPage(p, '要合并吗'); await waitBadge(p, 1);
      await answer(p, '合并'); await gone(W, p, next); await waitBadge(p, null); clean(p);
      assert.deepEqual(W.fake.st.says.slice(-2).map((m) => [!!m.card, !!m.pend]), [[true, false], [false, true]]);
      const cut = await W.add(FORM); await waitBadge(p, 1); await fill(p);                        // without the link: once, later
      const heardBefore = (await W.view()).got.length;
      W.fake.setUp(false); await waitFor(p, `window.__ajState!=='ready'`); await click(p, '#words .rc-submit'); await waitBadge(p, null); await sleep(300);
      assert.deepEqual(await W.ids(), [cut]); W.fake.setUp(true); await waitState(p, 'ready', 20000);
      await gone(W, p, cut); await heard(W, /填地址：地址 上海$/); await sleep(300); assert.equal((await W.view()).got.length, heardBefore + 1); clean(p, [/WebSocket|ws:/]);
    });
    await S.check('a form held into the owner’s own box: a draft is no answer, sending it is', async () => {
      await W.reset(); const p = await W.open(), id = await W.add(FORM); await waitBadge(p, 1); await fill(p);
      await evaluate(p, `(document.querySelector('#words .rc-submit').dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true})),true)`);
      await waitFor(p, `document.getElementById('input').value.includes('填地址')`);
      assert.deepEqual(await W.ids(), [id], 'a draft is not an answer');
      await click(p, '#send'); await gone(W, p, id); await heard(W, /填地址：地址 上海/); await waitBadge(p, null); clean(p);
    });
    await S.check('「执行」 code: listed, and settled by the agent route', async () => {
      await W.reset(); const p = await W.open(), id = await W.add(RUN);
      await waitBadge(p, 1); assert.deepEqual((await W.view()).list.items.map((x) => [x.id, x.kind]), [[id, 'run']]);
      const run = await evaluate(p, `[...document.querySelectorAll('#words button')].filter(b=>b.getClientRects().length).map(b=>b.textContent.trim()+'|'+(b.getAttribute('aria-label')||''))`);
      await evaluate(p, `(()=>{const b=[...document.querySelectorAll('#words button')].find(b=>/执行/.test(b.textContent+(b.getAttribute('aria-label')||'')));if(!b)throw Error(${JSON.stringify('no run button: ')}+${JSON.stringify(JSON.stringify(run))});b.click();return true})()`);
      await sleep(300);
      if ((await W.ids()).length) await evaluate(p, `(()=>{const b=document.getElementById('confirm-yes');if(b&&b.getClientRects().length)b.click();return true})()`);
      await gone(W, p, id); await waitBadge(p, null);
    });
    await S.check('a question the Agent waits for, and an ordinary approval card that was put away', async () => {
      await W.reset(); const p = await W.open(), q = hex('a'), c = hex('b');
      await W.add('普通报告。'); await question(W, q); await sheet(p, true);
      await waitBadge(p, 1); assert.deepEqual((await W.view()).list.items.map((x) => [x.id, x.title]), [['q:' + q, '报告用哪种格式？']]);
      await click(p, '#sheetClose'); await sheet(p, false); await openList(p);
      assert.deepEqual((await rowsOf(p)).map((x) => [x.title, x.drop]), [['报告用哪种格式？', false]], 'the Agent waits for a choice: no 「不用办了」');
      await row(p, 'q:' + q); await sheet(p, true);
      await W.op('q_done', { id: q }); await W.fake.send({ t: 'question_done', id: q, result: 'answered' }); await waitBadge(p, null); await sheet(p, false);
      await card(W, c, 'rm -r build'); await sheet(p, true); await sleep(300);
      assert.deepEqual(await W.ids(), [], 'still on the screen: not in the list');
      await click(p, '#sheetClose'); await waitBadge(p, 1);
      assert.deepEqual((await W.view()).list.items.map((x) => [x.id, x.kind, x.title]), [['a:' + c, 'approval', 'rm -r build']]);
      await openList(p); await row(p, 'a:' + c); await sheet(p, true);
      assert.ok((await evaluate(p, `document.getElementById('sheet').textContent`)).includes('rm -r build'), 'the same card again');
      await W.op('answered', { id: c }); await W.fake.askDone(c, 'allow'); await waitBadge(p, null);
    });
    await S.check('fingerprint card: pops up, never a row, still reachable from the sheet', async () => {
      await W.reset(); const p = await W.open(), k = hex('c');
      await W.add(REPLY); await waitBadge(p, 1);
      await card(W, k, '改密钥', { passkey_required: true, fa: 'x' }); await sheet(p, true);
      await click(p, '#sheetClose'); await sheet(p, false); await waitBadge(p, 1);
      assert.equal((await W.ids()).length, 1);
      await openList(p); assert.equal((await rowsOf(p)).length, 1);
      const foot = await more(p); assert.ok(foot.some((x) => /展开待审批请求（1）/.test(x)), foot.join());
      await click(p, '#pendMore button', '展开待审批请求（1）'); await sheet(p, true);
      assert.ok((await evaluate(p, `document.getElementById('sheet').textContent`)).includes('改密钥'));
    });
    await S.check('quote · 「不用办了」 · marked and taken down by the Agent', async () => {
      await W.reset(); const p = await W.open();
      const a = await W.add(REPLY); await W.add(REPLY.replace('合并吗', '重跑吗')); const m = await W.add('预算方案写好了。');
      await W.op('ctl', { req: { op: 'mark', id: m, title: '预算加到 5 万吗' } }); assert.equal((await W.ids()).length, 3);
      await waitBadge(p, 3); await openList(p);
      const r = await rowsOf(p); assert.deepEqual(r.map((x) => x.title), ['要合并吗？', '要重跑吗？', '预算加到 5 万吗']);
      await click(p, `#pendList .pendrow[data-id="${r[1].id}"] .penddrop`); await waitBadge(p, 2);
      await row(p, a); await onPage(p, '要合并吗');
      await evaluate(p, `(document.getElementById('replyBtn').click(),true)`); await waitFor(p, `!document.getElementById('qbar').hidden`);
      await evaluate(p, `(()=>{const i=document.getElementById('input');i.value='先别动，等我回来';i.dispatchEvent(new Event('input',{bubbles:true}));return true})()`);
      await click(p, '#send'); await gone(W, p, a);
      await onPage(p, '预算方案写好了');                                                          // the walk goes on after a quote too
      await W.op('ctl', { req: { op: 'done', ids: [m] } }); await toast(p, '都处理完了'); await waitBadge(p, null); clean(p);
    });
    await S.check('one sentence that answers several: only the Agent takes them down', async () => {
      await W.reset(); const p = await W.open(), a = await W.add(REPLY), b = await W.add(CONFIRM); await waitBadge(p, 2);
      await evaluate(p, `(()=>{const i=document.getElementById('input');i.value='两件都同意';i.dispatchEvent(new Event('input',{bubbles:true}));return true})()`);
      await click(p, '#send'); await waitFor(p, `document.getElementById('input').value===''`); await sleep(400);
      assert.deepEqual(await W.ids(), [a, b]); await W.op('ctl', { req: { op: 'done', ids: [a, b] } }); await waitBadge(p, null);
    });
    await W.stop();
  },

  async priority() {
    const W = await world(), only = (p) => evaluate(p, `['stuck-recover','pendCardsBtn','main-thread-interrupt','ownerQueueBtn','webReportBtn','pending541'].filter(id=>{const e=document.getElementById(id);return e&&e.getClientRects().length>0})`);
    const MT = { enabled: true, available: true, busy: true, owner_waiting: true, waiting_s: 35, elapsed_s: 181, can_interrupt: true, turn: 1, session: 'a'.repeat(24) };
    for (const width of [390, 1024]) await S.check(`${width}: stuck → waiting → interrupt / queue → the plain stamp; what steps aside still works`, async () => {
      await W.reset(); W.fake.st.extraCaps = ['pend1', 'cardform1', 'queuedrop1']; const p = await W.open({ width });
      await W.add('普通报告。'); await onPage(p, '普通报告'); assert.deepEqual(await only(p), ['webReportBtn']);
      const id = await W.add(REPLY); await waitBadge(p, 1); assert.deepEqual(await only(p), ['pendCardsBtn']);
      await openList(p); const plain = await more(p); assert.equal(plain.length, 0, 'nothing had to step aside'); await shutSheet(p);
      await W.add('', { k: 'phone', source_kind: 'phone', source_role: 'owner', text: '正在做的事' }, { end: 'open' });
      await W.add('', { k: 'phone', source_kind: 'phone', source_role: 'owner', text: '排队的那条' }, { end: 'open', kw: { card: { queued: true } } });
      await W.fake.send({ t: 'status', s: 'working', agent: 'claude', name: 'Agent J', main_thread: MT });
      await waitFor(p, `!document.getElementById('main-thread-interrupt').hidden&&!document.getElementById('ownerQueueBtn').hidden`);
      assert.deepEqual(await only(p), ['pendCardsBtn']);
      await openList(p); const foot = await more(p); assert.equal(foot.length, 2, foot.join(' / ')); await shot(p, `priority-${width}`);
      await click(p, '#pendMore button', foot[1]); await waitFor(p, `document.getElementById('ownerQueueDialog').open`);
      assert.ok((await evaluate(p, `document.getElementById('ownerQueueList').textContent`)).includes('排队的那条'));
      await evaluate(p, `(document.getElementById('ownerQueueDialog').close(),true)`);
      await openList(p); await click(p, '#pendMore button', foot[0]);
      for (let n = 0; n < 80 && !W.fake.log.some((m) => m.t === 'main_thread_interrupt'); n++) await sleep(50);
      assert.ok(W.fake.log.some((m) => m.t === 'main_thread_interrupt'), 'the interrupt still goes out');
      await W.fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J', stuck: { why: 'dialog', s: 200 } });
      await waitFor(p, `!document.getElementById('stuck-recover').hidden`); assert.deepEqual(await only(p), ['stuck-recover']);
      await W.fake.send({ t: 'status', s: 'idle', agent: 'claude', name: 'Agent J' }); await waitBadge(p, 1);
      await W.op('ctl', { req: { op: 'done', ids: [id] } }); await waitFor(p, `document.getElementById('pendCardsBtn').hidden`);
      assert.deepEqual(await only(p), ['ownerQueueBtn'], 'the queue has the place again');
    });
    await S.check('Esc, the scrim and the × close the list; nothing is blocked while it waits', async () => {
      await W.reset(); const p = await W.open({ width: 1024 }); await W.add(REPLY); await waitBadge(p, 1);
      await openList(p); for (const type of ['keyDown', 'keyUp']) await p.send('Input.dispatchKeyEvent', { type, key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
      await waitFor(p, `document.getElementById('pendMenu').hidden`);
      await openList(p); await shutSheet(p);
      await openList(p); for (const type of ['mousePressed', 'mouseReleased']) await p.send('Input.dispatchMouseEvent', { type, button: 'left', clickCount: 1, x: 500, y: 90 });
      await waitFor(p, `document.getElementById('pendMenu').hidden`);
      await evaluate(p, `(()=>{const i=document.getElementById('input');i.value='别的事照样说';i.dispatchEvent(new Event('input',{bubbles:true}));return true})()`);
      await click(p, '#send'); await waitFor(p, `document.getElementById('input').value===''`); assert.equal(await badge(p), 1); clean(p);
    });
    await W.stop();
  },

  async command() {
    const W = await world(), DISC = '#webReportBtn';
    const field = (p) => evaluate(p, `document.getElementById('input').value`), said = () => W.fake.st.says.map((m) => m.text);
    const type = (p, v) => evaluate(p, `(()=>{const i=document.getElementById('input');i.value=${JSON.stringify(v)};i.dispatchEvent(new Event('input',{bubbles:true}));return true})()`);
    const label = (p) => evaluate(p, `document.querySelector('${DISC}').getAttribute('aria-label')`);
    const icon = (p) => evaluate(p, `[...document.querySelectorAll('${DISC} [data-ic]')].filter(g=>getComputedStyle(g).display!=='none').map(g=>g.dataset.ic).join()`);
    const open = (p) => waitFor(p, `!document.getElementById('pendMenu').hidden`);
    const press = async (p) => { await evaluate(p, `(document.activeElement?.blur(),true)`); for (const t of ['keyDown', 'keyUp']) await p.send('Input.dispatchKeyEvent', { type: t, key: 'W', code: 'KeyW', modifiers: 8, windowsVirtualKeyCode: 87, ...(t === 'keyDown' ? { text: 'W' } : {}) }); };
    const rowsIn = (p, sel) => evaluate(p, `[...document.querySelectorAll(${JSON.stringify(sel)})].map(b=>b.dataset.slash||b.dataset.hot)`);

    for (const [lang, name, desc] of [['zh', '待审批', '查看待审批的任务'], ['en', 'Waiting for you', 'See what is waiting for you']])
      await S.check(`${lang}: nothing waits: the stamp puts /pending in the box, never sends, keeps the words`, async () => {
        await W.reset(); const p = await W.open({ lang }); await W.add('普通报告。'); await onPage(p, '普通报告');
        assert.equal(await icon(p), 'pending'); assert.equal(await label(p), name);
        await click(p, DISC); await waitFor(p, `document.getElementById('input').value==='/pending '`);
        await click(p, DISC); await sleep(150); assert.equal(await field(p), '/pending ', 'never doubled');
        await type(p, '已经打好的字'); await click(p, DISC); await waitFor(p, `document.getElementById('input').value==='/pending 已经打好的字'`);
        await sleep(200); assert.deepEqual(said(), []); await shot(p, `cmd-${lang}-draft`);
        for (const [head, cmd] of [['/pen', '/pending'], ...(lang === 'zh' ? [['/待', '/待审批']] : [])]) {
          await click(p, '#input'); await type(p, head);
          await waitFor(p, `[...document.querySelectorAll('#sug button')].some(b=>b.textContent.includes(${JSON.stringify(cmd)})&&b.textContent.includes(${JSON.stringify(desc)}))`);
          await shot(p, `cmd-${lang}-suggest-${cmd.length}`);
        }
        clean(p);
      });
    await S.check('something waits: a tap or W opens the list, whatever the binding; what was typed stays', async () => {
      for (const hot of [undefined, 'status', 'agentj-recall']) {
        await W.reset(); const p = await W.open({ width: 1024, hot }); await W.add(REPLY); await waitBadge(p, 1); await type(p, '写到一半');
        await openList(p); await shutSheet(p); await press(p); await open(p); await shutSheet(p);
        assert.equal(await field(p), '写到一半'); assert.deepEqual(said(), []); assert.equal((W.fake.st.slashes || []).length, 0); clean(p);
      }
    });
    await S.check('rebound and nothing waits: the owner’s own command runs, with the same icon', async () => {
      await W.reset(); const p = await W.open({ hot: 'status' }); await W.add('普通报告。'); await onPage(p, '普通报告');
      assert.equal(await icon(p), 'pending'); assert.ok((await label(p)).includes('/status'));
      await click(p, DISC); for (let n = 0; n < 60 && !(W.fake.st.slashes || []).length; n++) await sleep(50);
      assert.deepEqual(W.fake.st.slashes.map((m) => m.cmd), ['status']); assert.equal(await field(p), ''); clean(p);
    });
    await S.check('bound back to /web-page-report by hand: kept, and it still drafts that skill', async () => {
      await W.reset(); const p = await W.open({ hot: 'web-page-report' }); await W.add('普通报告。'); await onPage(p, '普通报告');
      await click(p, DISC); await waitFor(p, `document.getElementById('input').value==='/web-page-report '`); assert.deepEqual(said(), []);
      await click(p, '#send'); for (let n = 0; n < 60 && !said().length; n++) await sleep(50);
      assert.deepEqual(said().map((x) => x.trim()), ['/web-page-report'], 'and the command itself still goes to the Agent'); clean(p);
    });
    await S.check('/pending · /待审批 sent with something waiting: the list opens here, no turn of the Agent', async () => {
      await W.reset(); const p = await W.open(), id = await W.add(REPLY); await waitBadge(p, 1);
      for (const words of ['/pending', '/待审批', '／待审批 ']) {
        await type(p, words); await click(p, '#send'); await open(p); assert.equal(await field(p), ''); await shutSheet(p);
      }
      await sleep(200); assert.deepEqual(said(), []); assert.deepEqual(await W.ids(), [id]);
      await type(p, '/pending 下午三点提醒我'); await click(p, '#send'); await heard(W, /主人还说：下午三点提醒我/);
      assert.deepEqual(said(), ['/pending 下午三点提醒我'], 'more words are for the Agent: nothing is swallowed'); clean(p);
    });
    await S.check('/pending · /待审批 sent with nothing waiting: the Agent gets it with the empty list', async () => {
      await W.reset(); const p = await W.open(); await W.add('普通报告。');
      for (const [n, words] of ['/pending', '/待审批'].entries()) {
        await type(p, words); await click(p, '#send'); for (let i = 0; i < 80 && (await W.view()).got.length <= n; i++) await sleep(50);
        const v = await W.view(); assert.equal(v.got.length, n + 1); assert.match(v.got[n], /agentj-pending[\s\S]*清单现在是空的/);
      }
      assert.equal(await badge(p), null); clean(p);
    });
    await S.check('the 「/」 list and the hot key sheet offer /pending; an older computer never gets the word', async () => {
      await W.reset(); const p = await W.open(); await W.add('普通报告。'); await onPage(p, '普通报告');
      await click(p, '#slashBtn'); await waitFor(p, `[...document.querySelectorAll('[data-slash]')].some(b=>b.dataset.slash==='/pending'&&b.getClientRects().length)`);
      await evaluate(p, `([...document.querySelectorAll('[data-slash="/pending"]')].find(b=>b.getClientRects().length).click(),true)`);
      await waitFor(p, `document.getElementById('input').value.startsWith('/pending')`); assert.deepEqual(said(), []); clean(p);
      const O = await world({ bridge: false }), q = await O.open(); O.fake.st.autoReply = false;
      await O.fake.addTurn({ k: 'phone', text: '看一下' }, REPLY); await onPage(q, '要合并吗');
      assert.equal(await icon(q), 'report'); assert.equal(await label(q), '分享成网页报告'); await shot(q, 'cmd-older-computer');
      await click(q, '#slashBtn'); await waitFor(q, `[...document.querySelectorAll('[data-slash]')].some(b=>b.getClientRects().length)`); assert.equal((await rowsIn(q, '[data-slash]')).includes('/pending'), false);
      await evaluate(q, `(document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true})),true)`); await sleep(200);
      await click(q, DISC); await waitFor(q, `document.getElementById('input').value.startsWith('/web-page-report')`);
      await type(q, '/待审批'); await click(q, '#send'); for (let n = 0; n < 60 && !O.fake.st.says.length; n++) await sleep(50);
      assert.deepEqual(O.fake.st.says.map((m) => m.text), ['/待审批'], 'typed by hand it is a message like any other'); clean(q); await O.stop();
    });
    void rowsIn; await W.stop();
  },

  async old() {
    const W = await world();
    await S.check('a message from long ago, not in this device’s cache, is fetched', async () => {
      const id = await W.add('很早的一条：要续费吗？\n\n[续](reply:续)');
      for (let n = 0; n < 260; n++) await W.add('报告 ' + n);
      const p = await W.open(); await waitBadge(p, 1);          // a device that never saw any of it
      assert.equal(await evaluate(p, `document.getElementById('words').textContent.includes('很早的一条')`), false);
      await openList(p); await row(p, id); await onPage(p, '很早的一条', 15000);
      const older = W.fake.log.filter((m) => m.t === 'hist_get' && m.before).map((m) => m.before);
      assert.ok(older.length >= 5 && Math.min(...older) <= id + 50, 'page by page from the computer, down to that message');
      await answer(p, '续'); await gone(W, p, id); await toast(p, '都处理完了'); clean(p);
    });
    await S.check('a cleared message says so in one line and the next one opens; it stays until 「不用办了」', async () => {
      await W.reset(); const p = await W.open(), a = await W.add(REPLY); await waitBadge(p, 1);
      await W.op('clear'); const b = await W.add('要重跑吗？\n\n[重跑](reply:重跑)'), c = await W.add('要关机吗？\n\n[关](reply:关)');
      await waitBadge(p, 3); await openList(p); assert.deepEqual((await rowsOf(p)).map((x) => Number(x.id)), [a, b, c]);
      await row(p, a); await toast(p, '已经清理掉'); await onPage(p, '要重跑吗');
      await answer(p, '重跑'); await onPage(p, '要关机吗'); await answer(p, '关');
      await waitFor(p, `document.getElementById('omText').textContent.includes('关')`); await waitBadge(p, 1);
      await openList(p); await click(p, '#pendList .penddrop'); await waitBadge(p, null); clean(p);
    });
    await S.check('older than 7 days: folded at the end, never removed', async () => {
      await W.reset(); const p = await W.open(), a = await W.add(REPLY), b = await W.add('要重跑吗？\n\n[重跑](reply:重跑)');
      await W.op('age', { ids: [a], ms: 8 * 86400000 }); await waitBadge(p, 2); await openList(p);
      assert.deepEqual((await rowsOf(p)).map((x) => Number(x.id)), [b]);
      await click(p, '.pendold'); assert.deepEqual((await rowsOf(p)).map((x) => Number(x.id)), [b, a]);
      await shot(p, 'old-folded'); await row(p, a); await onPage(p, '要合并吗'); clean(p);
    });
    await S.check('offline: a row that is not here says so, 「不用办了」 is kept and goes out later', async () => {
      await W.reset(); const p = await W.open(), a = await W.add(REPLY), b = await W.add('要重跑吗？\n\n[重跑](reply:重跑)');
      await waitBadge(p, 2); W.fake.setUp(false); await waitFor(p, `window.__ajState!=='ready'`);
      assert.equal(await badge(p), 2, 'the icon does not flicker away with the connection');
      await openList(p); await click(p, `#pendList .pendrow[data-id="${b}"] .penddrop`); await waitBadge(p, 1);
      assert.deepEqual(await W.ids(), [a, b]);
      W.fake.setUp(true); await waitState(p, 'ready', 20000); await gone(W, p, b); assert.deepEqual(await W.ids(), [a]); await waitBadge(p, 1);
    });
    await W.stop();
  },

  async compat() {
    const OLD = process.env.VR1224_OLD; assert.ok(OLD, 'VR1224_OLD = the base tree’s public folder');
    await S.check('new page + older computer: as today, no word of the list', async () => {
      const W = await world({ bridge: false }), p = await W.open(); W.fake.st.autoReply = false;
      await W.fake.addTurn({ k: 'phone', text: '看一下' }, REPLY); await onPage(p, '要合并吗'); await sleep(300);
      assert.equal(await badge(p), null); assert.equal(await hidden(p, 'webReportBtn'), false);
      W.fake.setUp(false); await waitFor(p, `window.__ajState!=='ready'`); await answer(p, '合并').catch(() => {});
      assert.equal(await evaluate(p, `document.querySelectorAll('#outbox > *').length`), 0, 'offline a tap says so, as before');
      W.fake.setUp(true); await waitState(p, 'ready', 20000); await waitFor(p, `!!document.elementFromPoint(innerWidth/2,innerHeight/2)?.closest('#deck,#rm,main')`, 12000);
      await answer(p, '合并');
      for (let n = 0; n < 60 && !W.fake.st.says.length; n++) await sleep(50);
      assert.deepEqual(W.fake.st.says.map((m) => [m.text, 'pend' in m]), [['合并', false]]);
      await W.fake.ask({ id: hex('d'), tool: 'Bash', summary: 'rm -r build', ttl: 300 }); await sheet(p, true); await click(p, '#sheetClose'); await sheet(p, false);
      await waitFor(p, seen('pending541')); assert.equal(await badge(p), null);
      assert.equal(W.fake.log.some((m) => /^pend_/.test(m.t)), false); clean(p); await W.stop();
    });
    await S.check('older page + new computer: works as today, and its answers leave the list', async () => {
      const W = await world({ publicDir: OLD }), p = await W.open(), a = await W.add(REPLY);
      await onPage(p, '要合并吗'); assert.deepEqual(await W.ids(), [a]); assert.equal(await evaluate(p, `!!document.getElementById('pendCardsBtn')`), false);
      await answer(p, '合并'); await gone(W, p, a); assert.equal('pend' in W.fake.st.says[0], false);
      const c = hex('e'); await card(W, c, 'rm -r build'); await sheet(p, true); await click(p, '#sheetClose'); await waitFor(p, seen('pending541')); clean(p); await W.stop();
    });
    await S.check('older page + older computer: the control', async () => {
      const W = await world({ publicDir: OLD, bridge: false }), p = await W.open(); W.fake.st.autoReply = false;
      await W.fake.addTurn({ k: 'phone', text: '看一下' }, REPLY); await onPage(p, '要合并吗'); await answer(p, '合并');
      for (let n = 0; n < 60 && !W.fake.st.says.length; n++) await sleep(50);
      assert.deepEqual(W.fake.st.says.map((m) => m.text), ['合并']); clean(p); await W.stop();
    });
    await S.check('an older page and a new page on one new computer: both lists follow', async () => {
      const W = await world(), p = await W.open(), a = await W.add(REPLY); await waitBadge(p, 1);
      await W.op('app', { dev: 'older-page', m: { t: 'say', sid: 'A'.repeat(21) + 'g', text: '合并', ts: 0, reply_to: a } });
      await waitBadge(p, null); assert.deepEqual(await W.ids(), []); await W.stop();
    });
  },
  async late() {
    const W = await world(), SAME = (what) => `${what}\n\n[批准](reply:批准) · [不要](reply:不要)`, link = [/WebSocket|ws:/];
    const down = async (p) => { W.fake.setUp(false); await waitFor(p, `window.__ajState!=='ready'`); };
    const back = async (p) => { W.fake.setUp(true); await waitState(p, 'ready', 20000); };
    const empty = (p) => waitFor(p, `document.querySelectorAll('#outbox > *').length===0`, 8000);
    const field = (p) => evaluate(p, `document.getElementById('input').value`), shielded = (p) => evaluate(p, `!!document.body.dataset.pendshield`);
    const quote = (p) => evaluate(p, `document.getElementById('qbar').hidden?'':document.getElementById('qbar').textContent`);
    const openPage = async (p) => { await click(p, '#qbar .qw,#qbar #qbJump'); await onPage(p, '发预览版'); };
    const tapNow = (p, sel, text) => click(p, sel, text, true), YES = '#words button.rbtn[data-say="批准"]';
    await S.check('tapped offline, the Agent asks something else with the same words: the answer names its own message', async () => {
      await W.reset(); const p = await W.open(), a = await W.add(SAME('要发预览版吗？')); await onPage(p, '发预览版'); await waitBadge(p, 1);
      await down(p); await answer(p, '批准'); await toast(p, '已记下');
      const b = await W.add(SAME('要删除生产库吗？')); await back(p); await gone(W, p, a); await empty(p);
      assert.deepEqual(W.fake.st.says.map((m) => [m.text, m.reply_to, m.pend]), [['批准', a, { id: a, g: '0', held: true }]]);
      assert.deepEqual(await W.ids(), [b], 'the later question still waits'); await waitBadge(p, 1); clean(p, link);
    });
    for (const how of ['another device', 'the Agent']) await S.check(`tapped offline, meanwhile dealt with by ${how}: not sent, and said so`, async () => {
      await W.reset(); const p = await W.open(), a = await W.add(SAME('要发预览版吗？')); await onPage(p, '发预览版'); await waitBadge(p, 1);
      await down(p); await answer(p, '批准'); await toast(p, '已记下');
      if (how === 'the Agent') await W.op('ctl', { req: { op: 'done', ids: [a] } });
      else await W.op('app', { dev: 'laptop', m: { t: 'say', sid: 'B'.repeat(21) + 'g', text: '不要', ts: 0, reply_to: a, pend: { id: a, g: '0' } } });
      await sleep(5200);                                                                      // more than the 5 s of two taps at once
      const b = await W.add(SAME('要删除生产库吗？')), heardBefore = (await W.view()).got.length;
      await back(p); await toast(p, '「批准」没有发出', 10000); await empty(p); await sleep(300);
      assert.equal((await W.view()).got.length, heardBefore); assert.deepEqual(await W.ids(), [b]);
      assert.equal(await field(p) + await quote(p), '', 'nothing goes into the field by itself'); await click(p, '#toast .undo');
      assert.equal(await field(p), '批准', 'the words are back'); assert.ok((await quote(p)).includes('要发预览版吗'), 'and say which message they were for');
      if (how === 'the Agent') { await openPage(p, a); assert.equal(await evaluate(p, `document.querySelector('#words .rb-note')?.textContent||''`), '', 'the page does not claim that it was answered'); assert.equal(await field(p), '批准'); }
      const n = W.fake.st.says.length; await click(p, '#send'); for (let i = 0; i < 60 && W.fake.st.says.length === n; i++) await sleep(50);
      const m = W.fake.st.says.at(-1); assert.deepEqual([m.text, m.reply_to, m.pend], ['批准', a, undefined], 'sent again only by the owner, still for its own message');
      assert.deepEqual(await W.ids(), [b]); clean(p, link);
    });
    await S.check('the same with a draft in the field: two taps on Send take the draft only; put back when asked; gone after a reload', async () => {
      await W.reset(); const p = await W.open(), a = await W.add(SAME('要发预览版吗？')); await onPage(p, '发预览版'); await waitBadge(p, 1);
      await down(p); await answer(p, '批准'); await evaluate(p, `(()=>{const i=document.getElementById('input');i.value='写到一半';i.dispatchEvent(new Event('input'));return true})()`);
      await W.op('ctl', { req: { op: 'done', ids: [a] } }); await back(p); await toast(p, '「批准」没有发出', 10000); await sleep(300);
      await click(p, '#toast .undo'); assert.equal(await field(p), '写到一半', 'the draft stays'); assert.equal(await quote(p), '');
      await evaluate(p, `(()=>{const b=document.getElementById('send');b.click();b.click();setTimeout(()=>b.click(),30);return true})()`); await waitFor(p, `document.getElementById('input').value===''`); await sleep(500);
      assert.deepEqual(W.fake.st.says.filter((m) => !m.pend).map((m) => [m.text, m.reply_to ?? null]), [['写到一半', null]]); assert.equal(await field(p), '');
      await toast(p, '「批准」没有发出', 6000); await click(p, '#toast .undo'); assert.equal(await field(p), '批准'); assert.ok((await quote(p)).includes('要发预览版吗'));
      await sleep(900); await evaluate(p, '(location.reload(),true)').catch(() => {}); await sleep(800); await waitState(p, 'ready', 20000); await sleep(500);
      assert.equal(await field(p), '', 'never the bare words without their message'); clean(p, link);
    });
    await S.check('a page the owner opens or turns to by hand takes a tap at once', async () => {
      await W.reset(); const p = await W.open({ width: 1024 }), a = await W.add(SAME('第一件？')), b = await W.add(SAME('第二件？')), c = await W.add(SAME('第三件？')); await waitBadge(p, 3);
      await openList(p); await row(p, a); await onPage(p, '第一件'); assert.equal(await shielded(p), false); await tapNow(p, YES); await onPage(p, '第二件');
      assert.equal(await shielded(p), true, 'this one came by itself'); await tapNow(p, '#pgNext'); await onPage(p, '第三件'); await tapNow(p, YES); await gone(W, p, c);
      assert.deepEqual(W.fake.st.says.map((m) => m.pend.id), [a, c]); assert.deepEqual(await W.ids(), [b]); clean(p);
    });
    for (const width of [390, 1024]) await S.check(`${width}: the next message opens by itself: a tap already on its way does nothing, the next one counts`, async () => {
      await W.reset(); const p = await W.open({ width }), a = await W.add(SAME('第一件？')), b = await W.add(SAME('第二件？')); await waitBadge(p, 2);
      await openList(p); await row(p, a); await onPage(p, '第一件'); await answer(p, '批准'); await onPage(p, '第二件');
      await tapNow(p, YES); await sleep(1000);
      assert.deepEqual(await W.ids(), [b]); assert.equal(W.fake.st.says.length, 1); assert.ok((await words(p)).includes('第二件'));
      await answer(p, '不要'); await gone(W, p, b); assert.deepEqual(W.fake.st.says.map((m) => [m.reply_to ?? b, m.text]), [[a, '批准'], [b, '不要']]); clean(p);
    });
    await S.check('an old message still loading when the owner went elsewhere: it takes no tap when it comes', async () => {
      await W.reset(); const a = await W.add(SAME('很早的一件？')); for (let n = 0; n < 60; n++) await W.add('普通的一条。');
      const b = await W.add(SAME('第二件？')), c = await W.add(SAME('第三件？')), p = await W.open(); await waitBadge(p, 3); W.fake.st.olderDelay = 2500;
      try {
        await openList(p); await row(p, b); await onPage(p, '第二件'); await answer(p, '批准'); await gone(W, p, b); await sleep(900);
        assert.ok((await words(p)).includes('第二件'), 'still loading'); await pageNumber(p); await waitFor(p, `!document.getElementById('words').textContent.includes('第二件')`);
        assert.ok(!(await words(p)).includes('很早'), 'the owner is on the newest page'); await onPage(p, '很早的一件');
        await tapNow(p, YES); await sleep(1000); assert.deepEqual(W.fake.st.says.map((m) => m.pend.id), [b]); assert.deepEqual(await W.ids(), [a, c]); clean(p);
      } finally { W.fake.st.olderDelay = 0; }
    });
    for (const width of [390, 1024]) await S.check(`${width}: the full-screen reader follows by itself: the same`, async () => {
      await W.reset(); const p = await W.open({ width }), a = await W.add(SAME('第一件？')), b = await W.add(SAME('第二件？')); await waitBadge(p, 2);
      await openList(p); await row(p, a); await onPage(p, '第一件'); await click(p, '#readBtn');
      await waitFor(p, `document.getElementById('rdWords').getClientRects().length>0&&document.getElementById('rdWords').textContent.includes('第一件')`); await sleep(900);
      await W.op('app', { dev: 'laptop', m: { t: 'say', sid: 'B'.repeat(21) + 'g', text: '不要', ts: 0, reply_to: a, pend: { id: a, g: '0' } } });
      await waitFor(p, `document.getElementById('rdWords').textContent.includes('第二件')`, 6000);
      await tapNow(p, '#rdWords button.rbtn[data-say="批准"]'); await sleep(1000);
      assert.deepEqual(W.fake.st.says, []); assert.deepEqual(await W.ids(), [b]);
      await click(p, '#rdWords button.rbtn[data-say="不要"]'); await gone(W, p, b); assert.deepEqual(W.fake.st.says.map((m) => [m.pend.id, m.text]), [[b, '不要']]); clean(p);
    });
    await S.check('an ordinary approval card that comes by itself: the same', async () => {
      await W.reset(); const p = await W.open({ width: 1024 }), a = await W.add(SAME('第一件？')), c = hex('d'); await waitBadge(p, 1);
      await card(W, c, 'rm -r build'); await sheet(p, true); await click(p, '#sheetClose'); await waitBadge(p, 2);
      const answers = () => W.fake.log.filter((m) => m.t === 'answer').length;
      await openList(p); await row(p, a); await onPage(p, '第一件'); await answer(p, '批准'); await sheet(p, true);
      await waitFor(p, `document.getElementById('apprAllow').getClientRects().length>0`);
      await tapNow(p, '#apprAllow'); await evaluate(p, `(document.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',ctrlKey:true,bubbles:true,cancelable:true})),true)`);
      await sleep(1000); assert.equal(answers(), 0, 'nothing was approved');
      await click(p, '#apprAllow'); for (let n = 0; n < 60 && !answers(); n++) await sleep(50);
      assert.equal(answers(), 1); clean(p);
    });
    await S.check('two questions on one message: it stays long enough for the second one', async () => {
      await W.reset(); const p = await W.open(), a = await W.add('发吗？\n\n[发](reply:发)\n\n署谁的名？\n\n[我](reply:我)'), b = await W.add(SAME('下一件？')); await waitBadge(p, 2);
      await openList(p); await row(p, a); await onPage(p, '署谁的名'); await answer(p, '发'); await waitBadge(p, 1); await sleep(900);
      assert.ok((await words(p)).includes('署谁的名'), 'still there'); await answer(p, '我'); await onPage(p, '下一件');
      assert.deepEqual(W.fake.st.says.map((m) => [m.reply_to, m.text]), [[a, '发'], [a, '我']]); assert.deepEqual(await W.ids(), [b]); clean(p);
    });
    await W.stop();
  },
};
void words;
await groups[which](); S.end();
