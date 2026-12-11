"""R-0104 (chairman 12-11): on every harness the main Agent hands long work to the background and its turn ends.

Claude Code has native background tools. Codex / OpenCode main sessions get the Host's detached entry
(`agentj busy run --detach -- <harness> …` → busy_native) in their identity and per-turn reminder; OpenCode gains that
entry on the Host (same adapter class, cfg, fence and Host approvals as the main session), and every dispatch receipt
tells the Agent to end the turn. Kimi stays refused here: ACP keeps a config dict in `agent.session`, which the
approval code reads as a shared session, so a detached Kimi job could not carry the owner's verified origin (pending
chairman decision, see the R-0104 report). Live four-harness regression: reports/qa/r0104/live_dispatch.py.
"""
import _hermetic  # noqa: F401
import asyncio
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agentj import busy_dispatch, busy_native, main_identity


def _host(kind, d, **agent):
    return SimpleNamespace(agent=SimpleNamespace(kind=kind, cfg={'kind': kind, 'dir': d, 'fence': True, 'model': 'm0'},
                                                 **agent), _agent_pids=lambda: [])


class Parse(unittest.TestCase):
    def test_codex_and_opencode_have_one_detached_shape(self):
        self.assertEqual(busy_native.parse(['codex', 'exec', 'work']), ('work', {}))
        self.assertEqual(busy_native.parse(['opencode', 'run', 'work']), ('work', {'harness': 'opencode'}))

    def test_policy_widening_options_and_other_shapes_stay_refused(self):
        for argv in (['opencode', 'run', '--agent', 'build', 'work'], ['opencode', 'serve'], ['opencode', 'run', 'a', 'b'],
                     ['opencode', 'run', '--sandbox', 'danger-full-access', 'work'],
                     # security review F5: the detached job keeps the main session's model; nothing picks another
                     ['opencode', 'run', '--model', 'p/m', 'work'], ['opencode', 'run', '-m', 'p/m', 'work'],
                     # Kimi (ACP) cannot carry a verified owner origin yet: refused with the entry hint
                     ['kimi', '-p', 'work'], ['kimi', '--prompt=work']):
            with self.assertRaises(ValueError, msg=argv):
                busy_native.parse(argv)
        with self.assertRaisesRegex(ValueError, 'opencode run PROMPT'):
            busy_native.parse(['kimi', '-p', 'work'])
        with self.assertRaisesRegex(ValueError, 'Agent tool or Bash run_in_background'):
            busy_native.parse(['claude', '-p', 'work'])

    def test_detach_sends_opencode_to_the_host_never_a_manager(self):
        from agentj import names
        answer = {'ok': True, 'key': 'run:123456abcdef'}
        with tempfile.TemporaryDirectory() as tmp, patch.object(names, 'ctl_call', return_value=answer) as ipc, \
             patch.object(busy_dispatch, 'write_probe'), patch.object(busy_dispatch.subprocess, 'run') as manager, \
             patch.object(busy_dispatch.subprocess, 'Popen') as fallback:
            self.assertEqual(busy_dispatch.detach(Path(tmp), SimpleNamespace(), ['opencode', 'run', 'work'], answer['key']), 0)
        self.assertEqual(ipc.call_args[0][1]['cmd'], 'busy_native')
        manager.assert_not_called()
        fallback.assert_not_called()


class Policy(unittest.TestCase):
    def _policy(self, host, argv, cwd):
        from agentj import approval_material, busy_launch
        with patch.object(approval_material, 'verified_caller_origin', return_value={'verified': True}), \
             patch.object(busy_launch, 'procs', return_value={123: (1, 123, '42', 0)}):
            return busy_native.policy(host, {'argv': argv, 'cwd': cwd}, 123, os.getuid())

    def test_opencode_keeps_the_main_session_cfg(self):
        text, cfg, origin, mode, start = self._policy(_host('opencode', '/synthetic'), ['opencode', 'run', 'work'], '/synthetic')
        self.assertEqual((text, cfg['kind'], cfg['fence'], cfg['model'], cfg['dir'], start),
                         ('work', 'opencode', True, 'm0', '/synthetic', '42'))
        self.assertTrue(cfg['_workflow_ceo'])
        self.assertEqual(cfg['_native_permissions'], {})
        self.assertEqual(mode, 'session')

    def test_harness_must_match_the_live_main_session_and_its_folder(self):
        with self.assertRaisesRegex(ValueError, 'must match the verified current opencode session'):
            self._policy(_host('codex', '/synthetic', thread={'sandbox': {'type': 'readOnly'}}), ['opencode', 'run', 'w'], '/synthetic')
        with self.assertRaisesRegex(ValueError, 'must match the verified current Codex session'):
            self._policy(_host('opencode', '/synthetic'), ['codex', 'exec', 'w'], '/synthetic')
        with self.assertRaisesRegex(ValueError, 'working directory'):
            self._policy(_host('opencode', '/synthetic'), ['opencode', 'run', 'w'], '/elsewhere')
        # security review F6: a relative cwd is never resolved against the Host's own directory
        with self.assertRaisesRegex(ValueError, 'working directory'):
            self._policy(_host('opencode', 'synthetic'), ['opencode', 'run', 'w'], 'synthetic')

    def test_unknown_caller_is_refused_without_terminal_sandbox_escape(self):
        from agentj import approval_material, busy_launch, ctl_auth
        with patch.object(approval_material, 'verified_caller_origin', return_value=None), \
             patch.object(busy_launch, 'procs', return_value={123: (1, 123, '42', 0)}), \
             patch.object(busy_native, '_main_peer', return_value=False), \
             patch.object(ctl_auth, 'refusal', return_value=None), patch.object(ctl_auth, 'has_tty', return_value=True):
            with self.assertRaisesRegex(ValueError, 'unknown source'):
                busy_native.policy(_host('opencode', '/synthetic'), {'argv': ['opencode', 'run', 'w'], 'cwd': '/synthetic'}, 123, os.getuid())

    def test_kimi_main_session_has_no_verified_origin_yet(self):
        # security review N3 (a): pins today's fail-closed result. An ACP main session's config dict in `.session` is read
        # as a shared-session record, so a Kimi descendant never gets a verified owner origin (sudo / secret / dispatch).
        import subprocess
        from agentj import approval_material, busy
        from agentj.agent_kimi import KimiAgent
        with tempfile.TemporaryDirectory() as tmp:
            host = SimpleNamespace(st=SimpleNamespace(root=tmp), busy=busy.Board(tmp), hist=SimpleNamespace(epoch=1),
                                   _agent_pids=lambda: [])
            agent = KimiAgent(host, {'kind': 'kimi', 'dir': tmp}, persist=True)
            proc = subprocess.Popen(['sh', '-c', 'sleep 30 & echo $!; wait'], stdout=subprocess.PIPE, text=True)
            try:
                child = int(proc.stdout.readline())
                agent.proc, agent.session = proc, {'configOptions': [], 'modes': {'currentModeId': 'default'}}
                agent.cur_send = SimpleNamespace(approval_origin={'verified': True, 'channel': 'phone'}, created=0.0, turn='m1')
                host.agent = agent
                host.busy.set_context('kimi', harness='kimi', cwd=tmp, pid=proc.pid)
                self.assertIsNone(approval_material.verified_caller_origin(host, child))
                self.assertIsNone(approval_material.secret_request_origin(host, child))
            finally:
                proc.kill()
                proc.wait()
                proc.stdout.close()


class Receipt(unittest.TestCase):
    def test_receipt_tells_the_agent_to_end_the_turn(self):
        from agentj import busy, busy_launch
        with tempfile.TemporaryDirectory() as tmp:
            launch = busy_launch.Launch(tmp)
            host = SimpleNamespace(stopped=lambda: False, st=SimpleNamespace(root=tmp), busy=SimpleNamespace(launch=launch),
                                   agent=SimpleNamespace(kind='opencode', thread={}), hist=SimpleNamespace(epoch=1))
            cfg = {'kind': 'opencode', 'dir': tmp, '_native_permissions': {}}

            async def run(*_):
                return 0
            with patch.object(busy_native, 'policy', return_value=('work', cfg, {'verified': True}, 'session', '42')), \
                 patch.object(busy_native, 'run', run), patch.object(busy_launch, 'procs', return_value={}), \
                 patch.object(busy_native, 'Dispatch', side_effect=ValueError):
                receipt = asyncio.run(busy_native.start(host, {'key': 'run:123456abcdef', 'label': 'job'}, 123, os.getuid()))
            self.assertEqual((receipt['next'], receipt['harness'], receipt['sandbox']),
                             ('end_turn', 'opencode (main session adapter)', 'main session settings, Agent J fence'))
            self.assertIn('END THIS TURN', receipt['detail'])
            import json
            row = json.loads((busy.items_dir(tmp) / (busy._safe('run:123456abcdef') + '.json')).read_text())
            self.assertEqual(row['harness'], 'opencode')


class Containment(unittest.TestCase):
    def test_question_from_a_detached_non_codex_runner_is_refused(self):
        # security review F3/N1: a detached OpenCode runner's question never reaches the phone as a main card without the
        # dispatch label / stop binding; the adapter answers reject. Codex keeps its existing path.
        from agentj.agent_opencode import OpenCodeAgent

        async def question(*_a, **_k):
            raise AssertionError('forwarded to the main card')
        host = SimpleNamespace(question=question, st=SimpleNamespace(root='/nonexistent'))
        proxy = busy_native._runner_host(host)
        proxy.runner = OpenCodeAgent(proxy, {'kind': 'opencode', 'dir': '/synthetic'})
        self.assertEqual(asyncio.run(proxy.question([{'q': 'pick?'}])), ('refused', None))
        forwarded = []

        async def plain(card, gone=None, **_k):
            forwarded.append(card)
            return 'answer', [[1]]
        proxy = busy_native._runner_host(SimpleNamespace(question=plain))
        proxy.runner = SimpleNamespace(kind='codex')
        self.assertEqual(asyncio.run(proxy.question({'title': 'q'})), ('answer', [[1]]))
        self.assertEqual(forwarded, [{'title': 'q'}])

    def test_agentsrelay_refuses_non_codex_main_sessions(self):
        # security review F4: the relay profile is a Codex provider; an OpenCode policy never reaches it
        from agentj import agentsrelay_dispatch
        host = SimpleNamespace(stopped=lambda: False)
        with patch.object(busy_native, 'policy', return_value=('w', {'kind': 'opencode', 'dir': '/s'}, {}, 'session', '1')):
            with self.assertRaisesRegex(ValueError, 'relay_dispatch_refused'):
                asyncio.run(agentsrelay_dispatch.start(host, {'argv': ['opencode', 'run', 'w']}, 123, os.getuid()))


class Identity(unittest.TestCase):
    def test_codex_and_opencode_main_sessions_are_told_the_detached_entry(self):
        for kind, cmd in (('codex', 'codex exec'), ('opencode', 'opencode run')):
            for lang in ('zh', 'en'):
                cfg = {'kind': kind, 'language': lang}
                text = main_identity.prompt(cfg)
                self.assertIn('agentj busy run --detach --who', text)
                self.assertIn('-- ' + cmd + ' "', text)
                reminder = main_identity.turn_reminder(cfg)
                self.assertIn('--detach', reminder)
                self.assertIn('结束本轮' if lang == 'zh' else 'end the turn', reminder)
                self.assertTrue(reminder.endswith('）' if lang == 'zh' else ')'))
        # security review C2: a refused dispatch is reported, never worked around with a self-started harness
        for lang, words in (('zh', ('拒绝派单', 'nohup', 'busy start')), ('en', ('refuses', 'nohup', 'busy start'))):
            line = main_identity.dispatch_line({'kind': 'opencode', 'language': lang}, lang, 'opencode')
            for word in words:
                self.assertIn(word, line)

    def test_claude_and_kimi_text_is_unchanged(self):
        for lang in ('zh', 'en'):
            for kind, harness in (('claude', None), ('claude', 'claude'), ('kimi', None)):
                self.assertNotIn('--detach --who', main_identity.prompt({'kind': kind, 'language': lang}, harness=harness))
            for kind in ('claude', 'kimi'):
                self.assertEqual(main_identity.turn_reminder({'kind': kind, 'language': lang}),
                                 main_identity.IDENTITY_REMINDER[lang])
            self.assertEqual(main_identity.turn_reminder({'kind': 'codex', 'language': lang}, main=False),
                             main_identity.LANGUAGE_REMINDER[lang])


    def test_packaged_core_names_the_detached_entry_for_codex_and_opencode(self):
        # chairman 12-11 (R-0104 decision 2): the core sentence matches the Host line — no more in-turn multi-agent
        # tools or headless fallbacks for Codex/OpenCode; dispatch with --detach, then end the turn
        main_identity.verify_core()
        for lang, end in (('zh', '派完即结束本轮'), ('en', 'end the turn once dispatched')):
            core = (main_identity.DATA / f'core.{lang}.md').read_text().splitlines()[4]   # the triage line (test_p149)
            self.assertIn('Codex/OpenCode', core)
            self.assertIn('`agentj busy run --detach`', core)
            self.assertIn(end, core)
            for gone in ('headless', 'opencode run', 'codex exec', '多 Agent 工具', 'multi-Agent tool'):
                self.assertNotIn(gone, core)

if __name__ == '__main__':
    unittest.main()
