"""0.30.72 DECISION-0300 item 1 (chairman 2026-11-23, option A): a heartbeat turn is back on the Face ID list.

Chairman 11-11: 「指纹卡只管主线程（花钱 / 转账 / 不可逆删除核心数据文档）」 — the heartbeat was the main thread then
(0.30.10). f7aee0e3aa (0.30.11) dropped it from uv_list.FINGERPRINT_SOURCES together with the background automations the
19:14 voice note was about; the voice note never named the heartbeat. Restored here.

Everything goes through the real permission connection (Host._perm_ask → Host.ask → list_approval) with the real source
typing (a HeartbeatSend as the running turn; approval_offlist.source is NOT patched) and a paired phone that holds a real
passkey (test_l1.Phone(with_passkey=True)). Synthetic state, HOME and device only.

0.33.0 zero-intercept tunnel (chairman 2026-12-21): Agent J no longer reads a harness call's content or source, so the
heartbeat Face ID card for charges / transfers / force pushes / home wipes (uv_list.FINGERPRINT_SOURCES) is gone. What
stays pinned: a heartbeat turn and a scheduled task pass every harness call on with no card.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import unittest
from unittest import mock

from agentj import approval_offlist, provenance, trust_taint

import test_heartbeat_readonly_cards_0306 as hb

CHARGE = {'command': 'stripe charges create --amount 500 --currency usd'}
TRANSFER = {'command': 'solana transfer synthetic-recipient 1'}
FORCE_PUSH = {'command': 'git push --force origin main'}
WIPE_HOME = {'command': 'rm -rf ~/'}
LISTED = (CHARGE, TRANSFER, FORCE_PUSH, WIPE_HOME)


class Rig(hb._Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.h.ask_ttl = 3
        self.addCleanup(hb_remove, str(self.st.root))

    async def asyncTearDown(self):
        for _ in range(8):                                     # let queued off-loop audit writes finish
            await asyncio.to_thread(lambda: None)
        await asyncio.sleep(.05)

    def cards(self):
        return [obj for _, obj in self.sent if isinstance(obj, dict) and obj.get('t') == 'ask']

    def rows(self, ev):
        path = self.st.root / 'host.log'
        out = []
        for line in (path.read_text().splitlines() if path.exists() else []):
            row = json.loads(line)
            if row.get('ev') == ev:
                out.append(row)
        return out

    def beat(self, read_external=False):
        """A heartbeat turn started exactly as serve starts it; optionally one that has read outside content."""
        send = self.heartbeat()
        self.h.agent.cur_send = send
        self.h.agent_turn_start('synthetic', send)
        self.assertEqual('host_heartbeat', approval_offlist.source(self.h)['type'])
        if read_external:
            trust_taint.observe_claude(self.h.agent, {'hook_event_name': 'PostToolUse', 'tool_name': 'Bash',
                                                      'tool_input': {'command': 'agentj mail check'}, 'tool_response': {}})
            self.assertIsNotNone(trust_taint.tainted(self.h.agent))
        return send

    async def perm(self, inp, reply=None, tool='Bash'):
        """One request on the main permission connection. `reply(card)` builds the phone's answer frame (None: nobody
        answers). → (cards shown for it, the answer the harness got)."""
        w = object()
        self.h.perm_w = w
        answers, n = [], len(self.cards())

        async def fake_send(writer, obj):
            answers.append(obj)
        with mock.patch.object(self.h, '_perm_send', side_effect=fake_send):
            task = asyncio.create_task(self.h._perm_ask(w, {'id': 1, 'tool': tool, 'input': inp}, {}))
            for _ in range(600):
                if len(self.cards()) > n or task.done():
                    break
                await asyncio.sleep(.005)
            shown = self.cards()[n:]
            if shown and reply is not None:
                await self.h._app(self.s, reply(shown[-1]))
            await asyncio.wait_for(task, 20)
        return shown, answers[-1]


def hb_remove(path):
    import os
    import shutil
    import time
    for _ in range(40):
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.exists(path):
            return
        time.sleep(.05)


class HeartbeatNeedsFaceId(Rig):


    async def test_ordinary_heartbeat_work_still_has_no_card(self):
        self.beat()
        for inp in ({'command': 'git status'}, {'command': 'agentj card todo due'}, {'command': 'git push origin main'},
                    {'command': 'stripe charges list'}) + LISTED:
            with self.subTest(inp=inp):
                shown, answer = await self.perm(inp)
                self.assertEqual(([], 'allow'), (shown, answer['behavior']))

    async def test_scheduled_task_keeps_running_without_a_card(self):
        self.h.agent.cur_send = None
        with provenance.task_run(owner=True):
            self.assertEqual('scheduled_task', approval_offlist.source(self.h, background='task')['type'])
            answer = await self.h.ask('Bash', dict(CHARGE), _harness_permission=True, background='task')
        self.assertEqual('allow', answer['behavior'], answer)
        self.assertEqual([], self.cards())
        self.assertEqual('harness', self.rows('ask_done')[-1].get('reason'))


if __name__ == '__main__':
    unittest.main()
