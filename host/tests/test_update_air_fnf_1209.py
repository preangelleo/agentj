"""vr-update-air-fnf-1209: Agent Air (macOS, 0.31.1) failed every nightly upgrade with FileNotFoundError at the download
step, its daily check read "unavailable", and /update answered only 「主机未能启动后台升级任务」 with nothing in host.log.

Cause: inside the service (AGENTJ_OWNER_PATH set) the host accepts only the pinned private uv or a root-owned system copy;
Agent Air has neither (its uv is the owner's own ~/.local/bin/uv, no repair seed), so `update.installer_binary('uv')` raised
`FileNotFoundError('verified uv unavailable')` — and 0.31.1 asked for uv already while checking the version.

These cases pin: the version check in the service needs no uv; a missing program is named (installer_missing + uv / git,
never "download failed / internal_error"); a failed /update start or nightly check leaves its cause in host.log and gives
the owner the reason, the failed step and a next step."""
import _hermetic  # noqa: F401
import json
import os
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import test_0313_daemon_update_tools as daemon
from agentj import auto_update, diskq, nightly_report, update, upgrade_diag
from test_p551_confirm_levels import Base

TARGET = daemon.TARGET


def rows(st, ev):
    diskq.flush()
    try:
        text = st.log_path.read_text()
    except FileNotFoundError:
        return []
    return [json.loads(x) for x in text.splitlines() if f'"{ev}"' in x]


class AirServiceEnvironment(unittest.TestCase):
    """The Agent Air facts: service env (AGENTJ_OWNER_PATH), uv only in the owner's ~/.local/bin, no repair seed,
    no uv in a root-owned system folder."""
    setUp = daemon.DaemonUpdateTools.setUp
    cache = daemon.DaemonUpdateTools.cache
    runner = daemon.DaemonUpdateTools.runner

    def nowhere(self):
        return patch.object(update, 'INSTALLER_PATH', str(self.home / 'no-system-uv'))

    def test_service_version_check_needs_no_installer(self):
        # 0.31.1: check() built the shell hint with installer_binary('uv') → FileNotFoundError in serve and the worker
        with self.nowhere():
            self.assertEqual(update.check()['status'], 'newer')
            midnight = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
            nightly_report.check(self.st, now=midnight + 4 * 3600, rand=lambda n: 0)
        rec = update.read_rec(self.st)
        self.assertEqual((rec.get('latest'), rec.get('why')), (TARGET, 'ok'))
        self.assertEqual(rows(self.st, 'update_check_failed'), [])

    def test_missing_uv_is_named_not_a_download_failure(self):
        with self.nowhere():
            with self.assertRaises(FileNotFoundError) as caught:
                update.installer_binary('uv')
            self.assertEqual(getattr(caught.exception, 'program', None), 'uv')
            # The 0.31.1 worker met it at its first step; any step before a job exists must still name it.
            result = auto_update.run(self.st, check_fn=lambda: update.installer_binary('uv'), cache=self.cache,
                                     runner=self.runner, restart=Mock())
        self.assertEqual(result['reason'], 'installer_missing')
        rec = auto_update.read(self.st)['result']
        self.assertEqual((rec['reason'], rec.get('missing_program'), rec.get('exception_type'), rec.get('failure_stage')),
                         ('installer_missing', 'uv', 'FileNotFoundError', 'download'))
        self.assertNotEqual(rec.get('subreason'), 'internal_error')
        for lang, words in (('zh', '找不到升级要用的程序 uv'), ('en', 'the program the upgrade needs (uv) was not found')):
            with self.subTest(lang=lang):
                msg = auto_update.notice(rec, lang)
                self.assertIn(words, msg)
                self.assertNotRegex(msg, r'download_failed|internal_error|verified uv unavailable|下载|download')

    def test_missing_git_is_named(self):
        with self.nowhere(), patch('agentj.fence.serving', return_value=True):
            with self.assertRaises(FileNotFoundError) as caught:
                update.installer_binary('git')
        self.assertEqual(getattr(caught.exception, 'program', None), 'git')
        self.assertEqual(upgrade_diag.plan_reason(caught.exception), 'installer_missing')
        self.assertEqual(upgrade_diag.exception_evidence(caught.exception, 'check')['missing_program'], 'git')

    def test_nightly_check_failure_lands_in_host_log(self):
        def broken():
            raise update.program_missing('uv')
        midnight = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
        nightly_report.check(self.st, now=midnight + 4 * 3600, rand=lambda n: 0, check_fn=broken)
        self.assertEqual(update.read_rec(self.st).get('why'), 'unavailable')
        [row] = rows(self.st, 'update_check_failed')
        self.assertEqual((row.get('upgrade_stage'), row.get('exception_type'), row.get('program')),
                         ('check', 'FileNotFoundError', 'uv'))
        self.assertIn('verified uv unavailable', row.get('detail', ''))


class LaunchFailure(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.base = Base()
        self.base.setUp()
        self.addCleanup(self.base.doCleanups)
        self.host = self.base.host

    async def update_reply(self, lang, **patches):
        self.host.lang = lang
        with patch('agentj.update.market_managed', return_value=False), \
                patch('agentj.update.check', **patches.get('check', {'return_value': {'status': 'newer'}})), \
                patch('agentj.phone_update.launch', **patches.get('launch', {'return_value': True})):
            await self.host.phone_upgrade(None, None)
        turn = self.host.hist.get(self.host.hist.meta()['last'])
        return turn['reply']['text']

    async def test_missing_uv_at_check_names_program_step_and_next_step(self):
        for lang, words in (('zh', ('找不到升级要用的程序 uv', '出错的步骤：查新版本', '下一步', '放好升级用的 uv')),
                            ('en', ('could not find the program the upgrade needs (uv)', 'Failed step: checking',
                                    'Next:', 'put the upgrade uv in place'))):
            with self.subTest(lang=lang):
                msg = await self.update_reply(lang, check={'side_effect': update.program_missing('uv')})
                for w in words:
                    self.assertIn(w, msg)
                # upgrade-uv-hotfix-1209 评审纠正 #5: the no-terminal fix, not host.log (a fenced Agent cannot read it)
                self.assertIn(upgrade_diag.UV_MISSING_GUIDE, msg)
                self.assertNotRegex(msg, r'/update|verified uv unavailable|host\.log|agentj update apply')
        row = rows(self.host.st, 'update_launch_failed')[-1]
        self.assertEqual((row.get('reason'), row.get('upgrade_stage'), row.get('exception_type'), row.get('program')),
                         ('launch_failed', 'check', 'FileNotFoundError', 'uv'))
        self.assertIn('verified uv unavailable', row.get('detail', ''))

    async def test_job_start_failure_keeps_its_original_error_in_host_log(self):
        msg = await self.update_reply('zh', launch={'side_effect': OSError(5, 'fixture launch refused')})
        self.assertIn('主机未能启动后台升级任务', msg)
        self.assertIn('出错的步骤：启动后台任务', msg)
        self.assertIn(upgrade_diag.UPGRADE_REPAIR_GUIDE, msg)
        self.assertNotIn('fixture launch refused', msg)       # the owner gets words; the original stays in host.log
        row = rows(self.host.st, 'update_launch_failed')[-1]
        self.assertEqual((row.get('upgrade_stage'), row.get('exception_type'), row.get('errno')), ('service', 'OSError', 5))
        self.assertIn('fixture launch refused', row.get('detail', ''))

    async def test_logged_cause_is_redacted_and_never_reaches_the_receipt(self):
        # 评审纠正 F1: the exception's own text is redacted before it is cut and logged; the owner gets words only
        home = '/home/' + 'fixtureowner'
        secret = 'Zq' + '7xK2' * 10
        raw = f'proxy https://fixuser:{secret}@example.com/x token={secret} at {home}/state/run.py'
        msg = await self.update_reply('zh', check={'side_effect': OSError(raw)})
        row = rows(self.host.st, 'update_launch_failed')[-1]
        for leak in (secret, 'fixuser:', home):
            self.assertNotIn(leak, row['detail'])
            self.assertNotIn(leak, msg)
        self.assertIn('OSError', row['detail'])
        self.assertNotIn('proxy', msg)
        with patch('agentj.privacy.redact', side_effect=RuntimeError('redactor down')):
            await self.update_reply('zh', check={'side_effect': OSError(raw)})
        self.assertEqual(rows(self.host.st, 'update_launch_failed')[-1]['detail'], 'OSError')

    async def test_installer_timeout_logs_program_name_not_its_argv(self):
        # 评审纠正 F3: a SubprocessError's str() carries the whole argv (busctl Environment K=V); only the file name stays
        import subprocess
        argv = ['/usr/bin/busctl', '--user', 'Environment', 'as', '1', 'FIXTURE_VALUE=' + 'Zq' + '7xK2' * 10]
        await self.update_reply('zh', launch={'side_effect': subprocess.TimeoutExpired(argv, 15)})
        row = rows(self.host.st, 'update_launch_failed')[-1]
        self.assertEqual(row['detail'], 'TimeoutExpired: busctl timeout=15')
        self.assertEqual(row.get('program'), None)


if __name__ == '__main__':
    unittest.main()
