"""Legacy unattended hand-off only. No live service manager or support report."""
import _hermetic  # noqa: F401
import contextlib
import io
import os
from types import SimpleNamespace
from unittest.mock import patch

from agentj import __version__, auto_update, cli, fence, service, service_recovery as sr
from test_p277_upgrade_diag import _Env


AUTO = 'net.agentj.autoupdate.' + 'a' * 32
JOB = {'from': '0.31.3', 'to': __version__, 'phase': 'installed', 'when': 'idle'}


class LegacyReceipt(_Env):
    def invoke(self, launch, *, label=AUTO, job=JOB, peer=None):
        auto_update.write(self.st, job, auto_update.JOB)
        args = SimpleNamespace(mode='install', deferred=__version__, peer_upgrade_job=peer)
        err = io.StringIO()
        self.t = 0

        def sleep(t):
            self.t += t

        with patch.dict(os.environ, AGENTJ_JOB_LABEL=label), patch.object(fence, 'inside', return_value=False), \
                patch.object(sr, 'launch_job', side_effect=launch), patch.object(sr.time, 'sleep', sleep), \
                patch.object(sr.time, 'monotonic', lambda: self.t), contextlib.redirect_stderr(err), \
                contextlib.redirect_stdout(io.StringIO()):
            try:
                cli.cmd_service(args)
            except SystemExit as e:
                return e.code, err.getvalue()
            return 0, err.getvalue()

    def test_async_drift_phone_new_or_unrelated_job(self):
        for kw in ({'label': ''}, {'label': 'net.agentj.update.' + 'b' * 32}, {'peer': 'a' * 32},
                   *({'job': {**JOB, **diff}} for diff in [{'from': '0.31.13'}, {'from': '0.31.20'}, {'from': []},
                       {'phase': 'rollback'}, {'phase': 'done'}, {'to': '9.9.9'}]), {'job': {}}):
            with self.subTest(kw=kw):
                calls = []
                self.assertEqual(self.invoke(lambda st, argv: calls.append(argv), **kw), (0, ''))
                self.assertEqual(len(calls), 1)
                self.assertEqual(self.t, 0)

    def test_same_version_foreign_success_and_wrong_target_never_win(self):
        for wrong in ('label', 'target'):
            def launch(st, argv, *, label):
                with patch.dict(os.environ, AGENTJ_JOB_LABEL=label if wrong == 'target' else 'net.agentj.recovery.' + 'c' * 32):
                    sr.record(st, 'ok', __version__ if wrong == 'label' else '9.9.9')
            with self.subTest(wrong=wrong):
                self.assertEqual(self.invoke(launch), (1, 'restart_refused code=receipt_timeout gate=unknown where=wait\n'))
                self.assertEqual(self.t, 660)

    def test_accept_current_receipt_after_foreign_success(self):
        def launch(st, argv, *, label):
            self.label = label
        def receipt(st):
            return {'target': __version__, 'status': 'failed' if self.t else 'ok',
                    'worker': self.label if self.t else 'net.agentj.recovery.' + 'f' * 32,
                    'reason': 'maintenance_busy', 'gate': 'not_bridged:impact', 'where': 'final'}
        with patch.object(sr, 'read', receipt):
            self.assertEqual(self.invoke(launch), (1, 'restart_refused code=maintenance_busy gate=not_bridged:impact where=final\n'))
        self.assertGreater(self.t, 0)

    def test_untrusted_fields_cannot_reach_stderr(self):
        def launch(st, argv, *, label):
            self.label = label
        with patch.object(sr, 'read', lambda st: {'target': __version__, 'status': 'failed', 'worker': self.label,
                                                'reason': 'not allowed', 'gate': ['raw'], 'where': 'wait\ninjected'}):
            self.assertEqual(self.invoke(launch), (1, 'restart_refused code=recovery_failed gate=unknown where=worker\n'))
        rec = sr.record(self.st, 'failed', __version__, 'maintenance_busy', gate='not_bridged:injected', where='private')
        self.assertNotIn('gate', rec)
        self.assertNotIn('where', rec)

    def test_systemd_commit_refusal_cannot_reuse_a_previous_bridge_miss(self):
        from subprocess import CompletedProcess
        with patch.object(service, '_systemctl', return_value=CompletedProcess([], 0, '42\n')), \
                patch.object(sr.restart_gate, 'commit', return_value=False), \
                patch.object(sr, '_bridge_reason') as reason:
            reason.get.return_value = 'not_bridged:window'
            with self.assertRaises(service.ServiceError) as ctx:
                sr.restart_systemd(self.st, 'test.service')
        self.assertEqual((ctx.exception.gate, ctx.exception.where), ('commit_refused', 'commit'))

    def test_launch_failure_is_one_line(self):
        def launch(st, argv, *, label):
            raise service.ServiceError('recovery_launch_failed', 'raw\noutput')
        self.assertEqual(self.invoke(launch), (1, 'restart_refused code=launch_failed gate=unknown where=launch\n'))
