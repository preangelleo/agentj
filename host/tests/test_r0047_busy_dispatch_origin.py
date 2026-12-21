"""R-0047 item 3 (chairman 11-18 「busy-run 派单按已验证来源归类，仅派单存活期间有效；不给 owner_dispatch、不免卡花钱」).

Observed path (real Host, before this change): a `agentj busy run -- codex exec` dispatch's approvals take two routes,
both through busy_native._runner_host's Proxy (never owner_avatar.ask_for):
  A. the runner's Codex app-server approval requests (CodexAgent._decide) → Host.ask(background="task") →
     approval_offlist.source → `unknown` (the customer's 「来源未知」 refusal of an owner-ordered write);
  B. the runner's PreToolUse control channel (shared_risk.NativePathGuard, full-access threads: fingerprint / protected
     calls) → Host.ask with NO background → source borrowed the MAIN thread's current turn (owner card, or a heartbeat
     turn's card-free `fingerprint_headless` charge).
Now both carry the dispatch's own host-held binding (busy_native.Dispatch, made in start()): its label is fixed at
dispatch time and used only while that exact dispatch is live.

Real Host + real busy_native.start / _runner_host / CodexAgent / NativePathGuard / list_approval; `policy` (the kernel
caller proof, covered by its own tests) and the Codex process are stand-ins. Synthetic state, HOME and device only.
"""
import _hermetic  # noqa: F401
import asyncio
import json
import os
import secrets
import shlex
import unittest
from types import SimpleNamespace
from unittest import mock

from agentj import approval_offlist, approvals, busy_native, compose, provenance
from agentj.agent_codex import CodexAgent
from agentj.same_owner import ForwardSend
from agentj.shared_risk import NativePathGuard
import test_heartbeat_readonly_cards_0306 as hb

CHARGE = 'stripe charges create --amount 100 --currency usd'


def _cfg(cwd):
    return {'kind': 'codex', 'dir': str(cwd), '_workflow_ceo': True, 'session_mode': 'independent',
            'follow_harness': False, '_native_permissions': {}}


class _Fixture(hb._Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.holds = []
        self.addAsyncCleanup(self._release)

    async def _release(self):
        for hold in self.holds:
            hold.set()
        for row in getattr(self.h, '_busy_native', {}).values():
            task = row.get('task')
            if task is not None and not task.done():
                task.cancel()
            await asyncio.gather(*([task] if task else []), return_exceptions=True)

    def owner(self):
        s = compose.Send(self.ph.did, 'sid', 1, text='owner order', by=None); s.source = provenance.phone()
        return s

    def verified(self):
        return {'verified': True, 'suspicious': False, 'channel': 'phone', 'session': str(self.h.hist.epoch),
                'text': '', 'chain': []}

    async def dispatch(self, main_send, origin, key=None, binding_pid=None):
        """busy_native.start for real; `policy` returns the given origin; the job waits until released."""
        self.h.agent.cur_send = main_send
        key = key or 'run:' + secrets.token_hex(6)
        started, hold = asyncio.Event(), asyncio.Event()
        self.holds.append(hold)
        async def job(host, cfg, text, mode, it):
            started.set()
            await hold.wait()
        with mock.patch.object(busy_native, 'policy', return_value=('task', _cfg(self.cwd), origin, 'danger-full-access', '42')), \
             mock.patch.object(busy_native, 'run', job):
            await busy_native.start(self.h, {'key': key, 'argv': ['codex', 'exec', 'task'], 'cwd': str(self.cwd)},
                                    binding_pid or os.getpid(), os.getuid())
        await asyncio.wait_for(started.wait(), 2)
        return self.h._busy_native[key]['dispatch']

    def runner(self, dispatch):
        proxy = busy_native._runner_host(self.h, dispatch)
        r = CodexAgent(proxy, _cfg(self.cwd), persist=False)
        r.thread = {'sandbox': {'type': 'dangerFullAccess'}}; r.tid = 'busy-' + secrets.token_hex(3); r.pending = {}; r.out = []
        r._send = lambda obj, r=r: r.out.append(obj)
        proxy.runner = r
        return r

    async def codex_approval(self, r, command):
        """Route A: the runner's Codex app-server approval request → ('accept'|'decline', ask_done row)."""
        rid = secrets.randbelow(10 ** 6)
        r._dispatch_request({'method': 'item/commandExecution/requestApproval', 'id': rid,
                             'params': {'command': '/bin/bash -lc ' + shlex.quote(command), 'cwd': str(self.cwd),
                                        'threadId': r.tid, 'turnId': 't', 'itemId': 'i'}})
        for _ in range(600):
            if self.h.asks or any(o.get('id') == rid for o in r.out):
                break
            await asyncio.sleep(.005)
        if self.h.asks:
            return 'card', None
        answer = next(o for o in r.out if o.get('id') == rid)['result']['decision']
        return answer, self.last_done()

    def guard(self, r, command):
        """Route B: the runner's PreToolUse control channel (full-access thread)."""
        return asyncio.create_task(NativePathGuard(r).hook_event({
            'hook_event_name': 'PreToolUse', 'tool_name': 'Bash', 'tool_input': {'command': command},
            'cwd': str(self.cwd), 'session_id': r.tid, '_agentj_path_authenticated': True}))

    def last_done(self):
        rows = [json.loads(line) for line in self.st.log_path.read_text().splitlines() if '"ask_done"' in line]
        return rows[-1] if rows else {}

    def reasons(self):
        return [json.loads(line).get('reason') for line in self.st.log_path.read_text().splitlines() if '"ask_done"' in line]

    def write(self):
        return 'echo synthetic > ' + str(self.cwd / ('out-' + secrets.token_hex(3) + '.txt'))


class Repro(_Fixture):
    async def test_unbound_runner_is_unknown_on_both_routes(self):
        # A runner with no live binding is labelled `unknown` whatever the main thread runs. vr-033-zero-intercept:
        # its ordinary harness calls are the tunnel (accept, reason harness, no card) and the PreToolUse guard adds
        # no gate, a charge included.
        for main in (self.owner(), self.heartbeat()):
            self.h.agent.cur_send = main
            r = self.runner(None)
            answer, row = await self.codex_approval(r, self.write())
            self.assertEqual('unknown', approval_offlist.source(self.h, background=('busy_dispatch', None))['type'])
            self.assertEqual(('accept', 'harness'), (answer, row['reason']))
            self.assertFalse(approval_offlist._dispatch_live(self.h, ('busy_dispatch', None)))
            self.assertEqual(('none', {}), await self.outcome(self.guard(r, CHARGE)))
        self.assertNotIn('fingerprint_headless', self.reasons())

    async def test_run_binds_the_registered_dispatch(self):
        from agentj import agent_codex, busy
        dispatch = await self.dispatch(self.owner(), self.verified())
        seen = []
        class Adapter:
            kind, tid = 'codex', 'synthetic-thread'
            def __init__(self, host, cfg, **kw):
                self.host, self.cfg, self.proc = host, cfg, None
            async def run_once(self, text):
                with mock.patch.object(self.host._h, 'ask', side_effect=lambda *a, **kw: seen.append(kw) or {'behavior': 'deny'}):
                    await self.host.ask('Bash', {'command': 'true'}, None, _harness_permission=True, background='task')
                return '', 0
        with mock.patch.object(agent_codex, 'CodexAgent', Adapter), mock.patch.object(busy, 'wait_capacity', return_value=True):
            await busy_native.run(self.h, _cfg(self.cwd), 'task', 'read-only', dispatch.item)
        self.assertEqual(('busy_dispatch', dispatch), seen[0]['background'])
        self.assertTrue(dispatch.ended)                       # the job is over: no authority afterwards
        self.assertEqual('unknown', approval_offlist.source(self.h, background=('busy_dispatch', dispatch))['type'])
        # An item that is not the registered one gets no binding.
        stray = dict(dispatch.item)
        with mock.patch.object(agent_codex, 'CodexAgent', Adapter), mock.patch.object(busy, 'wait_capacity', return_value=True):
            seen.clear()
            await busy_native.run(self.h, _cfg(self.cwd), 'task', 'read-only', stray)
        self.assertEqual(('busy_dispatch', None), seen[0]['background'])


class HuaweiFileJourney(_Fixture):
    async def test_file_change_writes_only_while_its_dispatch_is_live(self):
        # A local app-server stand-in applies exactly the file change accepted by the real adapter.
        # vr-033-zero-intercept: the live dispatch's call is the tunnel (reason harness) and its audit row carries the
        # dispatch label; a dead dispatch's native context still declines it (busy_native._runner_host).
        dispatch = await self.dispatch(self.owner(), self.verified())
        runner = self.runner(dispatch)
        runner.call = mock.AsyncMock()  # acknowledge the model's policy notice on decline
        payload = "# synthetic monitor\n"
        for rid, live in enumerate((True, False), start=1):
            with self.subTest(live=live):
                path = self.cwd / f"monitor-{rid}.py"
                item_id = f"create-{rid}"
                params = {"threadId": runner.tid, "turnId": "t", "itemId": item_id}
                item = {"id": item_id, "type": "fileChange", "changes": [
                    {"path": str(path), "kind": {"type": "add"}, "diff": payload}]}
                runner._on_note("item/started", {**params, "item": item})
                reply = asyncio.get_running_loop().create_future()
                def receive(response):
                    if response.get("id") == rid and "result" in response:
                        result = response["result"]["decision"]
                        if result == "accept":
                            path.write_text(payload)
                        reply.set_result(result)
                runner._send = receive
                runner._on_request({"id": rid, "method": "item/fileChange/requestApproval", "params": params})
                decision = await asyncio.wait_for(reply, 3)
                self.assertEqual("accept" if live else "decline", decision)
                self.assertEqual(live, path.exists())
                if live:
                    self.assertEqual(payload, path.read_text())
                    row = self.last_done()
                    self.assertEqual(("harness", "busy_dispatch"), (row["reason"], row["source_type"]))
                    self.holds[-1].set()
                    await asyncio.wait_for(dispatch.task, 2)
                    self.assertFalse(dispatch.live(self.h))


class Origins(_Fixture):
    async def test_owner_dispatch_keeps_its_label_when_the_main_turn_changes(self):
        dispatch = await self.dispatch(self.owner(), self.verified())
        label = dispatch.label
        self.assertEqual(('busy_dispatch', 'host'), (label['type'], label['trust']))
        self.assertNotIn('owner_dispatch', label)
        friend = ForwardSend(mock.Mock(), 'f' * 16, 'tok', 1, 'synthetic', approved=True)
        for main in (self.heartbeat(), friend, self.unknown(), None):
            with self.subTest(main=type(main).__name__):
                self.h.agent.cur_send = main
                answer, row = await self.codex_approval(self.runner(dispatch), self.write())
                self.assertEqual(('accept', 'harness', 'busy_dispatch'),
                                 (answer, row.get('reason'), row.get('source_type')))
        src = approval_offlist.source(self.h, background=('busy_dispatch', dispatch))
        self.assertNotIn('owner_dispatch', src)

    async def test_non_owner_origins_keep_their_own_trust(self):
        same_owner = ForwardSend(mock.Mock(), 'e' * 16, 'tok', 1, 'synthetic')
        guest = compose.Send('dev', 'sid', 1, text='x', by=None); guest.source = provenance.email_guest('guest@example.com')
        automation = compose.Send('dev', 'sid', 1, text='x', by='notify', source=provenance.automation('nightly-report'))
        cases = (('same_owner', same_owner, {}, 'external'),
                 ('automation', automation, {}, 'external'),
                 ('guest_mail', guest, {}, 'external'),
                 ('heartbeat', self.heartbeat(), {}, 'host_read'),
                 ('background_done', self.completion(), {}, 'host_read'),
                 ('unknown', self.unknown(), {}, 'unknown'),
                 # _main_peer admits an owner-turn descendant with an unverified / suspicious origin: never trusted.
                 ('owner_unverified', self.owner(), {}, 'unknown'),
                 ('owner_suspicious', self.owner(), dict(self.verified(), suspicious=True), 'unknown'),
                 ('owner_verified_not_true', self.owner(), dict(self.verified(), verified='yes'), 'unknown'))
        for name, main, origin, trust in cases:
            with self.subTest(origin=name):
                self.h.cur_turn = 41
                dispatch = await self.dispatch(main, origin)
                self.assertEqual(('busy_dispatch', trust), (dispatch.label['type'], dispatch.label['trust']))
                self.h.agent.cur_send = self.owner()               # an owner turn starts afterwards
                self.assertTrue(dispatch.live(self.h))
                command = self.write()
                detail = dict(turn=self.h.cur_turn, target_sha256=approvals.input_digest({'command': command}))
                self.h.cur_turn += 1  # neither pre-hook nor permission audit may borrow this number
                # vr-033-zero-intercept: every origin's ordinary call is the tunnel (accept, harness, no card); the
                # PreToolUse guard adds no gate and no native_request row. The audit row keeps the dispatch label.
                self.assertEqual({}, await self.guard(self.runner(dispatch), command))
                answer, row = await self.codex_approval(self.runner(dispatch), command)
                self.assertEqual(('accept', 'allow', 'harness', False), (answer, row['decision'], row['reason'], row['card']))
                self.assertEqual(('busy_dispatch', 'Bash'), (row['source_type'], row['tool']))
                self.assertEqual(row['detail'], detail)
                self.assertNotIn('owner_dispatch', dispatch.label)
        self.assertNotIn('fingerprint_headless', self.reasons())

    async def test_independent_terminal_origin(self):
        dispatch = await self.dispatch(self.unknown(), busy_native._TerminalOrigin(self.verified(), channel='terminal'))
        self.assertEqual(('busy_dispatch', 'host'), (dispatch.label['type'], dispatch.label['trust']))
        answer, row = await self.codex_approval(self.runner(dispatch), self.write())
        self.assertEqual(('accept', 'harness'), (answer, row.get('reason')))
        # A plain dict that only looks like the terminal origin is not one (and is unverified here → unknown).
        plain = await self.dispatch(self.unknown(), dict(self.verified(), channel='terminal'))
        self.assertEqual('unknown', plain.label['trust'])

    def test_independent_terminal_policy_keeps_its_sandbox_ceiling(self):
        from agentj import approval_material, busy_launch, ctl_auth
        agent = SimpleNamespace(kind='codex', cfg={'dir': '/w'}, thread={'sandbox': {'type': 'workspaceWrite'}}, human={})
        host = SimpleNamespace(agent=agent, hist=SimpleNamespace(epoch='e1'), _agent_pids=lambda: set())
        pid = os.getpid()
        with mock.patch.object(busy_launch, 'procs', return_value={pid: (1, 0, '7')}), \
             mock.patch.object(approval_material, 'verified_caller_origin', return_value=None), \
             mock.patch.object(busy_native, '_main_peer', return_value=False), \
             mock.patch.object(ctl_auth, 'refusal', return_value=None), mock.patch.object(ctl_auth, 'has_tty', return_value=True):
            req = {'argv': ['codex', 'exec', '--sandbox', 'danger-full-access', 'task'], 'cwd': '/w'}
            _, _, origin, mode, _ = busy_native.policy(host, req, pid, os.getuid())
            self.assertIs(type(origin), busy_native._TerminalOrigin)
            self.assertEqual('workspace-write', mode)             # requested full access, ceiling = the session's
            with self.assertRaises(ValueError):                   # no explicit --sandbox: refused as before
                busy_native.policy(host, {'argv': ['codex', 'exec', 'task'], 'cwd': '/w'}, pid, os.getuid())

    def test_friend_turn_dispatch_refused_at_policy(self):
        friend = ForwardSend(mock.Mock(), 'f' * 16, 'tok', 1, 'synthetic', approved=True)
        agent = SimpleNamespace(cur_send=friend, session={'pid': 1, 'procStart': '1'})
        self.assertFalse(busy_native._main_peer(SimpleNamespace(agent=agent), os.getpid(), {1: (0, 0, '1')}))


class Liveness(_Fixture):
    async def assert_dead(self, dispatch):
        # vr-033-zero-intercept: the PreToolUse guard adds no gate; the dead binding is `unknown` and its native
        # context still declines the runner's approval request.
        self.assertEqual({}, await self.guard(self.runner(dispatch), self.write()))
        self.assertEqual('unknown', approval_offlist.source(self.h, background=('busy_dispatch', dispatch))['type'])
        answer, row = await self.codex_approval(self.runner(dispatch), self.write())
        self.assertEqual('decline', answer)
        self.assertIn(row.get('reason'), ('native_context_changed', 'state_authority_changed', None))

    async def test_estop_then_resume_kills_the_binding(self):
        dispatch = await self.dispatch(self.owner(), self.verified())
        self.assertTrue(dispatch.live(self.h))
        await self.h.do_estop('terminal', '终端')
        await self.h.do_resume('terminal', '终端')
        self.assertFalse(self.h.stopped())
        self.assertFalse(dispatch.live(self.h))
        await self.assert_dead(dispatch)

    async def test_epoch_agent_task_epoch_and_end(self):
        for change in ('epoch', 'agent', 'task_epoch', 'folder', 'ended', 'task_done', 'unregistered', 'stopping'):
            with self.subTest(change=change):
                dispatch = await self.dispatch(self.owner(), self.verified())
                self.assertTrue(dispatch.live(self.h))
                undo = None
                if change == 'epoch':
                    old = self.h.hist.epoch; self.h.hist.epoch = 'other-epoch'; undo = lambda: setattr(self.h.hist, 'epoch', old)
                elif change == 'agent':
                    old = self.h.agent; self.h.agent = SimpleNamespace(**{**old.__dict__}); undo = lambda: setattr(self.h, 'agent', old)
                elif change == 'task_epoch':
                    self.h.__dict__['task_epoch'] = secrets.token_hex(8)
                elif change == 'folder':
                    old = self.h.agent_cfg; self.h.agent_cfg = {'dir': str(self.root)}; undo = lambda: setattr(self.h, 'agent_cfg', old)
                elif change == 'ended':
                    dispatch.ended = True
                elif change == 'task_done':
                    self.holds[-1].set(); await asyncio.sleep(0); await asyncio.gather(dispatch.task, return_exceptions=True)
                elif change == 'unregistered':
                    self.h._busy_native[dispatch.key]['dispatch'] = None
                elif change == 'stopping':
                    self.h.stopping.set(); undo = self.h.stopping.clear
                self.assertFalse(dispatch.live(self.h))
                self.assertEqual('unknown', approval_offlist.source(self.h, background=('busy_dispatch', dispatch))['type'])
                if change not in ('agent', 'stopping'):
                    await self.assert_dead(dispatch)
                if undo:
                    undo()

    async def test_key_reuse_never_inherits(self):
        key = 'run:' + secrets.token_hex(6)
        dispatch = await self.dispatch(self.owner(), self.verified(), key=key)
        self.holds[-1].set(); await asyncio.gather(dispatch.task, return_exceptions=True)
        dispatch.ended = True
        with mock.patch.object(busy_native, 'policy', return_value=('task', _cfg(self.cwd), self.verified(), 'danger-full-access', '42')):
            # The same binding gets the old receipt (no new job, the dead binding stays dead) …
            await busy_native.start(self.h, {'key': key, 'argv': ['codex', 'exec', 'task'], 'cwd': str(self.cwd)},
                                    os.getpid(), os.getuid())
            self.assertIs(self.h._busy_native[key]['dispatch'], dispatch)
            self.assertFalse(dispatch.live(self.h))
            # … another caller / payload is refused outright.
            with self.assertRaisesRegex(ValueError, 'already bound'):
                await busy_native.start(self.h, {'key': key, 'argv': ['codex', 'exec', 'other'], 'cwd': str(self.cwd)},
                                        os.getpid(), os.getuid())

    async def test_forged_bindings_are_unknown(self):
        dispatch = await self.dispatch(self.owner(), self.verified())
        look_alike = type('Dispatch', (), {'live': lambda self, host: True, 'label': dispatch.label})()
        for background in (('busy_dispatch', look_alike), ('busy_dispatch', dict(dispatch.label)), ('busy_dispatch', None),
                           ('busy_dispatch', dispatch, 'x'), 'busy_dispatch'):
            with self.subTest(background=background):
                self.assertEqual('unknown', approval_offlist.source(self.h, background=background)['type'])


class BusyStop(_Fixture):
    """security r1 (Codex F3 / Claude F4): `agentj busy stop run:<key>` ends a native dispatch at the Host — the real
    control-socket entrypoint (kernel peer credentials from a socketpair), not a test setting `ended`."""
    async def ctl_stop(self, key):
        return await self.ctl_stop_req({'key': key})

    async def ctl_stop_req(self, extra):
        import socket
        a, b = socket.socketpair()
        self.addCleanup(a.close); self.addCleanup(b.close)
        class Writer:
            def __init__(self):
                self.data = bytearray()
            def write(self, data):
                self.data.extend(data)
            async def drain(self):
                pass
            def close(self):
                pass
            def get_extra_info(self, name):
                return a if name == 'socket' else None
        reader, writer = asyncio.StreamReader(), Writer()
        reader.feed_data(json.dumps({'cmd': 'busy_native_stop', **extra}).encode() + b'\n')
        reader.feed_eof()
        await self.h.on_ctl(reader, writer)
        return json.loads(bytes(writer.data).splitlines()[0])

    async def test_stop_while_queued(self):
        dispatch = await self.dispatch(self.owner(), self.verified())
        answer = await self.ctl_stop(dispatch.key)
        self.assertEqual((True, True, True), (answer['ok'], answer['native'], answer['stopped']))
        await asyncio.gather(dispatch.task, return_exceptions=True)
        self.assertTrue(dispatch.task.cancelled())
        self.assertFalse(dispatch.live(self.h))
        answer, row = await self.codex_approval(self.runner(dispatch), self.write())
        self.assertEqual('decline', answer)
        self.assertNotIn(row.get('reason'), ('off_list', 'off_list_diag'))
        self.assertEqual({'ok': True, 'native': False}, await self.ctl_stop('run:' + 'f' * 12))
        self.assertFalse((await self.ctl_stop('cli:x'))['ok'])


    async def test_stop_caller_matrix(self):
        # Same uid may stop (as with `agentj stop`, the existing same-uid emergency-stop policy); another uid may not;
        # a stop only stops — extra fields (argv / cwd / owner flags / another key) are ignored.
        dispatch = await self.dispatch(self.owner(), self.verified())
        other = await self.dispatch(self.owner(), self.verified())
        refused = busy_native.stop(self.h, {'key': dispatch.key}, os.getpid(), os.getuid() + 1)
        self.assertEqual({'ok': False, 'error': 'invalid busy key'}, refused)
        self.assertTrue(dispatch.live(self.h))
        for bad in ({'key': None}, {'key': 'run:XYZ'}, {'key': dispatch.key + 'a'}, {}, {'key': ['run:' + 'a' * 12]}):
            with self.subTest(req=bad):
                self.assertFalse(busy_native.stop(self.h, bad, os.getpid(), os.getuid())['ok'])
        rows = set(self.h._busy_native)
        answer = await self.ctl_stop_req({'key': dispatch.key, 'argv': ['codex', 'exec', 'x'], 'cwd': '/', 'owner': True,
                                          'keys': [other.key], 'resume': True})
        self.assertEqual((True, True), (answer['ok'], answer['native']))
        self.assertFalse(dispatch.live(self.h))
        self.assertTrue(other.live(self.h))                  # only the named dispatch
        self.assertEqual(rows, set(self.h._busy_native))     # nothing started or re-bound
        self.assertFalse(self.h.stopped())                   # not an estop

    def test_cli_stops_at_the_host_before_removing_the_board_file(self):
        from agentj import busy, names
        order = []
        with mock.patch.object(names, 'ctl_call', side_effect=lambda st, req, timeout=None: order.append(req) or {'ok': True, 'native': True}), \
             mock.patch.object(busy, 'remove_item', side_effect=lambda root, key: order.append(('remove', key)) or False):
            rc = busy.cmd_busy(SimpleNamespace(busy_cmd='stop', key='run:0123456789ab', state_dir=str(self.st.root)))
        self.assertEqual(0, rc)
        self.assertEqual([{'cmd': 'busy_native_stop', 'key': 'run:0123456789ab'}, ('remove', 'run:0123456789ab')], order)
        with mock.patch.object(names, 'ctl_call') as call, mock.patch.object(busy, 'remove_item', return_value=True):
            self.assertEqual(0, busy.cmd_busy(SimpleNamespace(busy_cmd='stop', key='synthetic', state_dir=str(self.st.root))))
        call.assert_not_called()                          # cli: board items never reach the Host stop


if __name__ == '__main__':
    unittest.main()
