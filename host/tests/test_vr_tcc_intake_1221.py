"""macOS privacy waits must never hold the phone's normal inbound frames."""
import _hermetic  # noqa: F401
import asyncio
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, patch

from agentj import directory_defaults, jcards_files, local_files, provenance, serve, starters, tasks, wizard, workflows
from test_audit1122_relay_lanes import _Phone
from test_l1 import Phone, _host, _state
from test_vr0323_say_early_receipt import _Agent, sid


class MacIntake(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.enterContext(patch.dict(os.environ, HOME=str(self.home)))
        self.downloads = self.home / 'Downloads'
        self.downloads.mkdir()
        self.work = self.downloads / 'sample-project'
        self.work.mkdir()
        self.st = _state(tmp.name)
        self.sent = []
        self.h = h = _host(self.st, self.sent)
        h.agent = _Agent(self.sent)
        h.agent_cfg = dict(kind='codex', session_mode='shared', dir=str(self.work))
        h.lang = 'zh'
        h.emit = lambda *a, **kw: None
        h._model_set_flush = AsyncMock()
        self.phones = []
        for cid in (1, 2):
            paired = Phone(self.st)
            ph = _Phone(h, cid, paired.did)
            ph.s.pub = paired.pub
            self.phones.append(ph)
        h.sessions[3] = serve.Session(3, state='ready', pub=b'x'*32, p33=True, provenance=provenance.phone())
        self.log = self.enterContext(patch.object(self.st, 'log', wraps=self.st.log))
        self.enterContext(patch.object(sys, 'platform', 'darwin'))
        if hasattr(serve, 'mac_folders'):
            self.enterContext(patch.object(serve.mac_folders, '_WAIT', .08))

    async def until(self, check, seconds=1):
        async def poll():
            while not check():
                await asyncio.sleep(.01)
        await asyncio.wait_for(poll(), seconds)

    def hints(self):
        return [(cid, m['turn']['reply']['text']) for cid, m in self.sent if m['t'] == 'hist_turn'
                and '允许 Agent J' in m['turn']['reply']['text']]

    def block(self, folder):
        entered, release = threading.Event(), threading.Event()
        original = os.scandir

        def scan(path):
            if not isinstance(path, int) and Path(path) == folder:
                entered.set()
                if not release.wait(8):
                    raise AssertionError('test did not release folder')
            return original(path)
        self.enterContext(patch.object(os, 'scandir', scan))
        return entered, release

    async def test_home_scans_skip_private_folders_and_aliases(self):
        for name in ('Desktop', 'Documents', 'Library'):
            (self.home / name).mkdir()
        (self.home / 'alias').symlink_to(self.work, target_is_directory=True)
        (self.home / 'project').mkdir()
        for parent in (self.home / 'project', self.downloads):
            (parent / 'documentation').mkdir()
            (parent / 'documentation/STRUCTURE.json').write_text('{"bible_version":1}')
            (parent / 'task.json').write_text('{}')
        with patch.object(os, 'scandir', wraps=os.scandir) as scan:
            names = workflows._folder_entries(str(self.home), [])
            opened = {Path(c.args[0]).name for c in scan.call_args_list}
        self.assertIn('project', names)
        self.assertFalse(opened & {'Desktop', 'Documents', 'Downloads', 'Library', 'alias'}, opened)
        self.assertEqual(starters.wdb_folders(self.home), ['project'])
        self.assertEqual(wizard._workflow_dirs(self.home), [self.home / 'project'])
        self.assertEqual([e['id'] for e in tasks.discover(str(self.home))], ['project'])
        with patch.object(sys, 'platform', 'linux'):
            self.assertIn('Downloads', workflows._folder_entries(str(self.home), []))
        (self.work / 'Downloads').mkdir()
        self.assertIn('Downloads', workflows._folder_entries(str(self.work), []))

    async def test_two_phones_accept_say_before_start_scan_returns(self):
        entered, release = self.block(self.work)
        startup = asyncio.create_task(self.h._wf_first_sweep())
        try:
            await self.until(entered.is_set)
            for ph in self.phones:
                await self.h._queue_relay_frame(ph.frame(dict(t='wf_list', r='list')))
            await asyncio.sleep(.02)
            for ph in self.phones:
                await self.h._queue_relay_frame(ph.frame(dict(t='say', text='hello '+str(ph.cid), sid=sid())))
            for _ in range(100):
                if sum(m['t'] == 'say_res' for _, m in self.sent) == 2:
                    break
                await asyncio.sleep(.01)
            accepted = {c.kwargs['cid'] for c in self.log.call_args_list if c.args[0] == 'msg_in'}
            self.assertEqual(accepted, {1, 2})
            self.assertEqual({cid for cid, m in self.sent if m['t'] == 'say_res' and m['ok']}, {1, 2})
            await self.until(lambda: len(self.h.agent.got) == 2)      # right behind the answers; the scan still waits
            await self.until(lambda: len(self.hints()) >= 2, 4)
            self.assertEqual(sorted(cid for cid, _ in self.hints()), [1, 2])
            self.assertTrue(all('下载' in hint and 'sample-project' not in hint for _, hint in self.hints()))
            self.assertFalse(startup.done())
            self.h.sessions.pop(2)
        finally:
            release.set()
            await startup
            await self.h._settle_relay_frames()
        await self.until(lambda: not getattr(self.h, "_folder_pending", {}))
        self.assertEqual({cid for cid, m in self.sent if m['t'] == 'wf_items'}, {1})

    async def test_explicit_import_wait_prompts_once_without_path(self):
        src = self.downloads / 'personal.txt'
        src.write_text('sample')
        self.h.question = AsyncMock(return_value=('answer', [[1]]))
        entered, release = threading.Event(), threading.Event()
        original = os.open

        def blocked(path, *args, **kwargs):
            if path == src:
                entered.set()
                release.wait(8)
            return original(path, *args, **kwargs)
        with patch.object(local_files.J, 'hidden', return_value=[str(self.st.root)]), \
                patch.object(self.st, 'agent_config', return_value={'dir': str(self.work)}), patch.object(os, 'open', blocked):
            op = asyncio.create_task(self.h.local_files.fetch({'path':str(src)}, owner_live=lambda: True))
            try:
                await self.until(entered.is_set)
                await self.until(lambda: len(self.hints()) >= 2, 4)
                self.assertTrue(all('下载' in hint and 'personal' not in hint for _, hint in self.hints()))
                self.assertEqual(len(self.hints()), 2)
            finally:
                release.set()
                result = await op
        self.assertTrue(result['ok'], result)

    async def test_upgrade_default_check_does_not_gate_startup(self):
        self.h.agent_cfg['dir'] = str(self.home)
        entered, release = threading.Event(), threading.Event()
        original = Path.resolve
        jobs = []
        self.h.preferences_msg = lambda s: dict(t="preferences", status=self.h._directory_defaults)

        def resolve(path, *a, **kw):
            if path == self.downloads:
                entered.set()
                release.wait(8)
            return original(path, *a, **kw)

        with patch.object(Path, 'resolve', resolve), patch.object(directory_defaults, '_temp', return_value=self.home/'T'), \
                patch.object(directory_defaults, 'platform', 'darwin'), patch.object(directory_defaults, '_merge', return_value=True), \
                patch.object(directory_defaults.harness_setup, 'enabled', return_value=True), \
                patch.object(directory_defaults.instance, 'current', return_value=1):
            try:
                await asyncio.wait_for(serve.mac_folders.startup(self.h, jobs, self.h._prepare_defaults()), 1)
                self.assertTrue(entered.is_set())
                self.assertFalse(jobs[0].done())
                await self.until(lambda: len(self.hints()) == 2)
            finally:
                release.set()
                await asyncio.gather(*jobs)
        self.assertEqual(self.h._directory_defaults, 'partial')  # home remains ineligible
        self.assertEqual({cid for cid, m in self.sent if m['t'] == 'preferences'}, {1, 2})

    async def test_file_card_wait_keeps_same_phone_live(self):
        entered, release = threading.Event(), threading.Event()
        ph = self.phones[0]
        original = jcards_files._open_dir

        def delayed(*args):
            entered.set()
            release.wait(8)
            return original(*args)

        with patch.object(jcards_files, '_open_dir', delayed), patch.object(jcards_files, 'hidden', return_value=[]), \
                patch.object(serve.jcards, 'find', return_value=dict(official=True, on=True)):
            try:
                await self.h._queue_relay_frame(ph.frame(dict(t='jcard_files', r='files', id='files')))
                await self.until(entered.is_set)
                await self.h._queue_relay_frame(ph.frame(dict(t='say', text='still connected', sid=sid())))
                await self.until(lambda: len(self.h.agent.got) == 1)
                await self.until(lambda: len(self.hints()) == 2)
            finally:
                release.set()
                await self.until(lambda: not getattr(self.h, "_folder_pending", {}))
        self.assertTrue(any(m['t'] == 'jcard_files' and m['ok'] for _, m in self.sent))

    async def test_no_hint_for_fast_access_slow_transfer_or_ordinary_project(self):
        import time

        def slow():
            with serve.mac_folders.access(self.downloads):
                pass
            with serve.mac_folders.access(self.home / 'project' / 'Downloads'):
                time.sleep(.2)
            time.sleep(.15)

        await serve.mac_folders.io(self.h, slow)
        self.assertEqual(self.hints(), [])

    async def test_tcc_notice_does_not_consume_login_or_grant_after_disconnect(self):
        live = True
        entered, release = threading.Event(), threading.Event()
        original = Path.lstat

        def delayed(path, *args, **kwargs):
            if path == self.downloads:
                entered.set()
                release.wait(5)
            return original(path, *args, **kwargs)

        self.h.turn_shown = False
        with patch.object(Path, 'lstat', delayed), patch.object(serve.login_flow, 'take_pending') as login:
            op = asyncio.create_task(self.h.local_files._grant(str(self.downloads), 0, lambda: live))
            try:
                await self.until(entered.is_set)
                await self.until(lambda: len(self.hints()) == 2)
                self.assertFalse(self.h.turn_shown)
                login.assert_not_called()
            finally:
                live = False
                release.set()
                with self.assertRaises(local_files.Refused):
                    await op
        self.assertEqual(local_files.grants(self.st), [])

    async def test_legacy_task_cannot_probe_private_counterpart(self):
        legacy = self.home / 'workflows' / 'downloads'
        legacy.mkdir(parents=True)
        (legacy / 'task.json').write_text('{}')
        with patch.object(tasks, '_task_dir', wraps=tasks._task_dir) as probe:
            rows = tasks.discover(str(self.home))
        self.assertNotIn(str(self.home / 'downloads'), [c.args[0] for c in probe.call_args_list])
        self.assertTrue(any(tasks.READ_FAILED in problem for problem in rows[0]['problems']))
        self.assertIsNone(rows[0]['tsha'])
