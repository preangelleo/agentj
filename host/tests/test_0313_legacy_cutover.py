"""Independent legacy cutover test from check-041, with both timing and survival controls."""
import _hermetic  # noqa: F401,I001

from pathlib import Path
from subprocess import CompletedProcess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agentj import names, resource_policy, restart_gate, service, service_recovery

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'release'))
import local_install


def setUpModule():     # 0.31.7 (co-086342): these cases pin the single-sample legacy gate; the re-sampling window
    patcher = patch.object(restart_gate, "LEGACY_RECHECK", 0)    # has its own tests (test_0317_legacy_gate_recheck)
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


class LegacyCutover(unittest.TestCase):
    unit = 'agentj.service'
    scope = 'agentj-work-23.scope'

    def test_legacy_scope_shape(self):
        with patch.object(resource_policy.Path, 'read_text', return_value='0::/user.slice/app.slice/agentj.service'), \
                patch.object(resource_policy.os, 'access', return_value=True), \
                patch.object(resource_policy.subprocess, 'run', return_value=CompletedProcess([], 1)) as manager:
            resource_policy._work_scope()
            resource_policy._work_scope(detached=True)
        legacy, detached = (call.args[0] for call in manager.call_args_list if 'StartTransientUnit' in call.args[0])
        self.assertIn('BindsTo', legacy)
        self.assertIn(self.unit, legacy)
        self.assertNotIn('BindsTo', detached)

    def cutover(self, entry, *, busy=False, migration_fails=False, owned_terminal=False):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self.model(entry, root, busy=busy, migration_fails=migration_fails, owned_terminal=owned_terminal)

    def model(self, entry, root, *, busy, migration_fails, owned_terminal):
        cg = root / 'app.slice' / self.scope
        cg.mkdir(parents=True)
        (cg / 'cgroup.procs').write_text('23\n24\n')
        (cg / 'cgroup.events').write_text('populated 1\nfrozen 0\n')
        for pid in ('23', '24'):
            process = root / 'proc' / pid
            process.mkdir(parents=True)
            (process / 'stat').write_text(f'{pid} (test work) S' + ' 0' * 18 + ' 12345\n')
            (process / 'cgroup').write_text(f'0::/app.slice/{self.scope}\n')
        fdinfo = root / 'proc/17/fdinfo'
        fdinfo.mkdir(parents=True)
        if owned_terminal:
            (fdinfo / '8').write_text('pos:\t0\ntty-index:\t4\n')
        st = SimpleNamespace(root=root, sock_path=root / 'control.sock', log=lambda *a, **k: None)   # 0.31.7: restart_systemd logs a refusal
        backend = local_install.Backend(state=root)
        events = []
        active = 'idle'
        old_scope_populated = True
        process_alive = True

        def ctl(request):
            nonlocal active
            if request['cmd'] == 'upgrade_ready':
                return {'ok': True, 'ready': active == 'idle'}
            self.assertEqual(request['cmd'], 'status')
            snapshot = {'ok': True, 'agent_status': active, 'asks': 0, 'task_running': None}
            events.append(('status', active))
            if busy:
                active = 'working'  # A turn starts after the first legacy idle snapshot.
            return snapshot

        def manager(*args, **kwargs):
            nonlocal process_alive, old_scope_populated
            if Path(args[0]).name == 'busctl':
                self.assertIn('StartTransientUnit', args)
                self.assertIn('23', args)
                self.assertIn('24', args)
                self.assertNotIn('BindsTo', args)
                self.assertNotIn('PartOf', args)
                if migration_fails == 'manager':
                    raise OSError('fixture migration failed')
                events.append(('migrate', active))
                detached = args[args.index('ssa(sv)a(sa(sv))') + 1]
                for pid in ('23', '24'):
                    (root / 'proc' / pid / 'cgroup').write_text(f'0::/app.slice/{detached}\n')
                if migration_fails == 'identity':
                    process = root / 'proc/23/stat'
                    process.write_text(process.read_text().replace('12345', '12346'))
                (cg / 'cgroup.events').write_text('populated 0\nfrozen 0\n')
                old_scope_populated = False
                return CompletedProcess(args, 0, '')
            if args[0] == 'show':
                if 'BoundBy' in args:
                    # Also exercise the reverse PartOf property and unrelated dependent unit filtering.
                    return CompletedProcess(args, 0, f'BoundBy={self.scope} unrelated.service\nConsistsOf={self.scope}\n')
                if 'ControlGroup' in args:
                    return CompletedProcess(args, 0, f'ControlGroup=/app.slice/{self.scope}\nSlice=app.slice\n')
                return CompletedProcess(args, 0, '17\n')
            self.assertEqual(args, ('restart', self.unit))
            events.append(('restart', active))
            if old_scope_populated:
                process_alive = False
            return CompletedProcess(args, 0, '')

        def gray_run(argv, **kwargs):
            if argv[0] == 'busctl':
                return manager(*argv).stdout
            self.assertEqual(argv[:2], ['systemctl', '--user'])
            return manager(*argv[2:]).stdout

        def restart():
            if entry == 'package':
                return service_recovery.restart_systemd(st, self.unit)
            return backend.restart()

        with patch.object(local_install, 'ctl', side_effect=lambda _path, request: ctl(request)), \
                patch.object(local_install, 'run', side_effect=gray_run), \
                patch.object(backend, 'properties', return_value={'ActiveState': 'active', 'MainPID': '17', 'NRestarts': '0'}), \
                patch.object(names, 'ctl_call', side_effect=lambda _st, request, _timeout: ctl(request)), \
                patch.object(service, '_systemctl', side_effect=manager), \
                patch.object(service_recovery.subprocess,
                             'run', side_effect=lambda argv, **kwargs: manager(*argv, **kwargs)), \
                patch.object(restart_gate, 'CGROUP_ROOT', root, create=True), \
                patch.object(restart_gate, 'PROC_ROOT', root / 'proc', create=True), \
                patch.object(local_install.restart_gate(), 'CGROUP_ROOT', root, create=True), \
                patch.object(local_install.restart_gate(), 'PROC_ROOT', root / 'proc', create=True):
            if busy or migration_fails or owned_terminal:
                error = service.ServiceError if entry == 'package' else local_install.RestartDeferred
                with self.assertRaises(error):
                    restart()
                self.assertFalse(any(action == 'restart' for action, _ in events), events)
                if busy:
                    self.assertIn(('migrate', 'working'), events)
            else:
                restart()
                self.assertEqual(events, [('status', 'idle'), ('migrate', 'idle'),
                                          ('status', 'idle'), ('restart', 'idle')])
            self.assertTrue(process_alive)

    def test_busy_after_legacy_idle_sample_defers_both_installers(self):
        for entry in ('package', 'gray'):
            with self.subTest(entry=entry):
                self.cutover(entry, busy=True)

    def test_idle_cutover_migrates_scope_before_both_restarts(self):
        for entry in ('package', 'gray'):
            with self.subTest(entry=entry):
                self.cutover(entry)

    def test_unverified_migration_defers_both_installers(self):
        for failure in ('manager', 'identity'):
            for entry in ('package', 'gray'):
                with self.subTest(entry=entry, failure=failure):
                    self.cutover(entry, migration_fails=failure)

    def test_old_host_owned_pty_cannot_be_migrated_by_moving_the_process(self):
        for entry in ('package', 'gray'):
            with self.subTest(entry=entry):
                self.cutover(entry, owned_terminal=True)


if __name__ == '__main__':
    unittest.main()
