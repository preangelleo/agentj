"""fix/compact-queue-1129: a queued self-compaction survives the owner's next message, the handoff gate says exactly what
is missing, and `agentj capability compact status` reads back what ran with the context before and after.

M1 2026-11-29 (ark-code-latest / OpenCode v2): the 08:00 compaction ran (95.5k → ~37k on the next reply) but the phone
kept the old reading and the Agent, unable to look, told the owner the new message had cancelled it. Every journey here
uses the real Agent queue loop, the real capability socket handler and synthetic handoff files under a test HOME.
"""
import _hermetic  # noqa: F401
import argparse
import asyncio
import contextlib
import json
import os
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from agentj import capability, compact_status, compactprep, provenance, self_compact as S
from agentj.agent import Cmd
from agentj.compose import Send
from agentj.slash import Result
from test_p506_compact import Compact

HANDOFF = ('# Handoff\n- Written: synthetic\n\n## 1. The task (owner\'s own words)\n> Synthetic task.\n\n## 2. Progress\n- Done: none\n\n'
           '## 5. Pitfalls and failed attempts\n- none\n\n## 6. First thing after the compaction\n1. Continue.\n')


class Journey(Compact):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        (self.work/'.agentj/handover/compact.md').write_text(HANDOFF)
        self.host.meter_state = {}
        self.host.agent_turn_end = MagicMock()
        self.host.agent_turn_start = MagicMock()

    def ctx(self, used, at=None):
        self.host.meter_state['ctx'] = {'used': used, 'max': 128000, 'at': time.time() if at is None else at}

    async def drive(self, kind, after=None):
        """Queue during an owner turn, then the owner's next phone message arrives at once; run the real queue."""
        self.agent.kind = kind
        self.st.set_agent_session(kind, 'synthetic-session')
        self.ctx(95500, time.time() - 5)
        res = await self.queue()
        self.assertEqual(res['result'], 'queued', res)
        self.agent.cur_send = None                                   # the queueing turn ends
        order, done = [], asyncio.Event()
        msg = Send(device='synthetic-phone', sid='s1', turn=9, text='Synthetic owner follow-up', source=provenance.phone())
        self.agent.submit(msg)                                       # 「感觉没有压缩上下文啊」 right behind the queue

        async def compact(name, arg):
            order.append(('compact', name))
            if after is not None:
                self.ctx(after)
            return Result('compacted', 'ok')

        async def turn(text):
            order.append(('turn', text))
            done.set()
        self.agent.command = AsyncMock(side_effect=compact)
        self.agent.turn = turn
        self.agent.watched = lambda coro: coro
        self.agent._identity_refresh = AsyncMock()
        results = []
        self.host.cmd_done = lambda cmd, r: results.append((cmd.name, r.kind))
        task = asyncio.create_task(self.agent.run())
        try:
            await asyncio.wait_for(done.wait(), 3)
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        return order, results, msg

    async def test_new_owner_message_does_not_cancel_queued_compaction_every_harness(self):
        for kind in ('claude', 'codex', 'opencode'):
            with self.subTest(kind=kind):
                (self.work/'.agentj/handover/compact.md').write_text(HANDOFF + f'\n<!-- {kind} -->\n')
                order, results, msg = await self.drive(kind, after=36900)
                self.assertEqual([o[0] for o in order], ['compact', 'turn'], order)      # compaction first, message next
                self.assertEqual(order[1][1], 'Synthetic owner follow-up')               # the message is not lost
                self.assertEqual(results, [('compact', 'ok')])
                run = compact_status.load(self.st)['run']
                self.assertEqual(run['state'], 'done')
                self.assertEqual(run['before']['used'], 95500)
                self.assertEqual(run['after']['used'], 36900)
                self.agent.cur_send = SimpleNamespace(source=provenance.phone(), created=time.monotonic())
                compactprep.save(self.st, {})                                            # next harness starts clean

    async def test_status_after_reads_the_next_reply_when_the_harness_reports_nothing_yet(self):
        order, results, _ = await self.drive('opencode', after=None)
        self.assertEqual([o[0] for o in order], ['compact', 'turn'])
        run = compact_status.load(self.st)['run']
        self.assertTrue(run['after_pending'])
        self.assertNotIn('after', run and {k: v for k, v in run.items() if v})
        self.ctx(36900)                                              # the next reply's real usage
        compact_status.meter(self.host)
        run = compact_status.load(self.st)['run']
        self.assertEqual(run['after']['used'], 36900)
        self.assertEqual(run['after_source'], 'next_reply')
        text = compact_status.status(self.host)['detail']
        self.assertIn('95.5k', text)
        self.assertIn('36.9k', text)

    async def test_status_over_the_real_socket_and_cli(self):
        await self.drive('codex', after=40000)
        manager = capability.Capabilities.__new__(capability.Capabilities)
        manager.host = self.host
        path = self.root/'cap.sock'
        server = await asyncio.start_unix_server(manager.on_client, path=str(path))
        try:
            reader, writer = await asyncio.open_unix_connection(str(path))
            writer.write(b'{"t":"self_compact_status"}\n')
            await writer.drain()
            res = json.loads(await asyncio.wait_for(reader.readline(), 2))
            writer.close()
            await writer.wait_closed()
            reader, writer = await asyncio.open_unix_connection(str(path))
            writer.write(b'{"t":"self_compact_status","target":"other"}\n')
            await writer.drain()
            bad = json.loads(await asyncio.wait_for(reader.readline(), 2))
            writer.close()
            await writer.wait_closed()
        finally:
            server.close()
            await server.wait_closed()
        self.assertEqual(res['result'], 'ok', res)
        self.assertEqual(res['run']['state'], 'done')
        self.assertEqual((res['run']['before']['used'], res['run']['after']['used']), (95500, 40000))
        self.assertEqual(bad['why'], 'shape')
        blob = json.dumps(res, ensure_ascii=False)
        self.assertNotIn('Synthetic owner follow-up', blob)          # numbers and codes only, never message text
        parser = argparse.ArgumentParser()
        capability.add_parser(parser.add_subparsers())
        args = parser.parse_args(['capability', 'compact', 'status', '--json'])
        with patch.object(capability, 'client', return_value=res) as client, patch('builtins.print'):
            self.assertEqual(capability.cmd_capability(args), 0)
        client.assert_called_once_with({'t': 'self_compact_status'})
        args = parser.parse_args(['capability', 'compact', '--json'])
        with patch.object(capability, 'client', return_value={'result': 'queued'}) as client, patch('builtins.print'):
            capability.cmd_capability(args)
        client.assert_called_once_with({'t': 'self_compact'})

    async def test_previous_turn_handoff_is_accepted_used_one_is_refused_with_a_specific_reason(self):
        p = self.work/'.agentj/handover/compact.md'
        old = time.time() - 120
        os.utime(p, (old, old))                                      # written in the previous turn, still unused
        self.agent.cur_send = SimpleNamespace(source=provenance.phone(), created=time.monotonic())
        self.assertEqual((await self.queue())['result'], 'queued')
        self.agent.q.get_nowait()
        self.agent._self_compact_authorization = None
        key = compactprep.session_key(self.agent)
        compactprep.save(self.st, {key: {'at': time.time() - 60}})   # a compaction already used it
        res = await self.queue()
        self.assertEqual((res['why'], res['reason']), ('handoff', 'used'))
        self.assertIn(str(p), res['detail'])
        self.assertIn('format is fine', res['detail'])
        os.utime(p, (time.time() - compactprep.FRESH - 60,) * 2)
        compactprep.save(self.st, {})
        res = await self.queue()
        self.assertEqual(res['reason'], 'old')
        p.unlink()
        self.assertEqual((await self.queue())['reason'], 'missing')
        self.assertTrue(self.agent.q.empty())

    async def test_missing_sections_are_named_and_one_completion_rebinds_the_queued_request(self):
        p = self.work/'.agentj/handover/compact.md'
        p.write_text('# Handoff\n## 1. Task\n> Synthetic.\n## 2. Progress\n- none\n')
        res = await self.queue()
        self.assertEqual(res['result'], 'queued')
        self.assertEqual(res['handoff_missing_sections'], ['5', '6'])
        p.write_text(HANDOFF)                                        # the Agent completes it in the same turn
        res = await self.queue()
        self.assertEqual(res['result'], 'queued')
        self.assertNotIn('handoff_missing_sections', res)
        self.assertEqual(self.agent.q.qsize(), 1)
        cmd = self.agent.q.get_nowait()
        self.agent.cur_send = None
        self.assertIsNone(S.guard(self.agent, cmd))                  # before: refused as stale at run time

    async def test_rebind_extends_the_expiry_instead_of_dropping_it(self):
        with patch.object(S, 'AUTH_TTL', 0.05):
            await self.queue()
            await asyncio.sleep(0.03)
            (self.work/'.agentj/handover/compact.md').write_text(HANDOFF + '\nmore\n')
            await self.queue()
            await asyncio.sleep(0.04)                                # past the first deadline, inside the second
            self.assertIsNotNone(self.agent._self_compact_authorization)
            await asyncio.sleep(0.05)
            self.assertIsNone(self.agent._self_compact_authorization)

    async def test_a_different_sources_turn_still_cancels_and_status_says_why(self):
        await self.queue()
        cmd = self.agent.q.get_nowait()
        self.host.turn_t0 = 456.0                                    # a turn the queue did not order (e.g. a task)
        self.agent.cur_send = None
        res = S.guard(self.agent, cmd)
        self.assertEqual(res.kind, 'refused')
        self.assertIn('another turn', res.text)
        run = compact_status.load(self.st)['run']
        self.assertEqual((run['state'], run['why']), ('cancelled', 'turn'))

    async def test_stop_switch_withdrawal_is_recorded(self):
        await self.queue()
        cmd = self.agent.q.get_nowait()
        cmd.cancelled, cmd.cancel_why = True, 'stopped'
        self.agent.q.put_nowait(cmd)
        task = asyncio.create_task(self.agent.run())
        await asyncio.sleep(0.05)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        run = compact_status.load(self.st)['run']
        self.assertEqual((run['state'], run['why']), ('cancelled', 'stopped'))

    async def test_review_f1_shared_claude_handoff_used_by_a_compaction_is_refused(self):
        self.agent.cfg['session_mode'] = 'shared'
        self.agent.proc = None
        self.agent.session = {'sessionId': 'shared-session', 'pid': os.getpid()}
        folder = self.st.root/'handoff'
        folder.mkdir()
        (folder/'compact.md').write_text(HANDOFF)
        with patch.object(S.handoff, 'path', side_effect=lambda name: folder/name), \
             patch.object(S.shared_hook, 'ancestors', return_value=[os.getpid()]):
            self.agent.compacted_at = time.time() + 1                # a compaction after the file was written
            res = await self.queue()
            self.assertEqual((res['why'], res['reason']), ('handoff', 'used'))
            self.agent.compacted_at = None                           # unknown (serve restart): previous-turn file refused
            old = time.time() - 120
            os.utime(folder/'compact.md', (old, old))
            self.assertEqual((await self.queue())['reason'], 'used')
            os.utime(folder/'compact.md', None)
            self.agent.compacted_at = time.time() - 60                # written after the last compaction: accepted
            self.assertEqual((await self.queue())['result'], 'queued')

    async def test_review_f2_no_rebind_across_turns_without_a_send(self):
        self.agent.kind = 'opencode'
        self.st.set_agent_session('opencode', 'synthetic-session')
        self.agent.cur_send = None
        self.agent.out_src, self.agent.out_src_known = provenance.phone(), True
        self.assertEqual((await self.queue())['result'], 'queued')
        held = self.agent._self_compact_authorization
        self.host.turn_t0 = 999.0                                    # a later turn, both Sends None
        (self.work/'.agentj/handover/compact.md').write_text(HANDOFF + '\nlater\n')
        self.assertEqual((await self.queue())['result'], 'queued')
        self.assertEqual(held.marker[4], 123.0)                      # not re-bound to the later turn

    async def test_review_f3_unverified_refusal_never_hides_a_finished_run(self):
        await self.drive('claude', after=36900)
        with patch.object(S.shared_hook, 'ancestors', return_value=[99999]):
            self.assertEqual((await self.queue(pid=99999))['why'], 'caller')
        self.assertEqual(compact_status.load(self.st)['run']['state'], 'done')


class OpenCodeAfterCompaction(Compact):
    async def test_v2_reading_after_a_compaction_is_unknown_not_the_old_number(self):
        from agentj.agent_opencode2 import OpenCodeV2Agent
        a = OpenCodeV2Agent.__new__(OpenCodeV2Agent)
        before = {'type': 'assistant', 'tokens': {'input': 492, 'output': 17, 'cache': {'read': 95032, 'write': 0}},
                  'model': {'providerID': 'ark', 'id': 'synthetic-model'}}
        a._messages = AsyncMock(return_value=[{'type': 'compaction', 'tokens': {'input': 5170}}, before])   # newest first
        info = await a._last_assistant()
        self.assertIsNone(a._ctx(info))
        self.assertEqual(info['modelID'], 'synthetic-model')
        a._messages = AsyncMock(return_value=[before, {'type': 'compaction'}])
        self.assertEqual(a._ctx(await a._last_assistant()), 95541)

    async def test_v1_summary_message_is_not_the_new_usage(self):
        from agentj.agent_opencode import OpenCodeAgent
        a = OpenCodeAgent.__new__(OpenCodeAgent)
        a.sid = 'synthetic'
        msgs = [{'info': {'role': 'assistant', 'tokens': {'input': 90000, 'output': 10}, 'modelID': 'm', 'providerID': 'p'}},
                {'info': {'role': 'assistant', 'summary': True, 'tokens': {'input': 95000, 'output': 3000}, 'modelID': 'm', 'providerID': 'p'}}]
        a.client = SimpleNamespace(request=AsyncMock(return_value=(200, msgs)))
        info = await a._last_assistant()
        self.assertIsNone(a._ctx(info))
        self.assertEqual(info['modelID'], 'm')


for _cls in (Journey, OpenCodeAfterCompaction):
    for _name in dir(Compact):
        if _name.startswith('test_') and _name not in _cls.__dict__:
            setattr(_cls, _name, None)
del Compact
