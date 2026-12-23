"""Source-only uLz0 journey: native process, elevate socket and loopback YouTube."""
import _hermetic  # noqa: F401
import asyncio
import json
import os
from pathlib import Path
import sys
from unittest import mock

from agentj import approval_review, codex_procs, doctor, main_identity, preferences, provenance
from _p541_device import Phone, _owner_host, finish_phone_touch
from test_l1 import _ready
from test_p436_google_all import Adapter, Base


class DirectUpload(Adapter):
    def test_the_owners_upload_runs_at_once_from_the_native_cli(self):
        _, connected = self.full('youtube-publish')
        self.assertEqual(connected['step'], 'ready')
        asyncio.run(self.upload_journey())

    async def upload_journey(self):
        sent = []
        host = _owner_host(self.st, sent)
        host.agent_cfg = {'kind': 'claude', 'dir': str(self.work)}
        _ready(host, Phone(self.st))
        original = self.work / 'fixture.mp4'
        video = b'\x00\x00\x00\x18ftypmp42' + b'fixture-frame' * 4096
        original.write_bytes(video)
        socket_path = str(self.d / 'elevate.sock')
        server = await asyncio.start_unix_server(host.elevate.on_client, path=socket_path)
        async with server:
            entry = host.hist_add({'k': 'phone', 'name': 'Owner', 'text': 'Upload fixture'}, '', 'done')
            origin = approval_review.remember(host, entry, provenance.phone())
            host.desktop_turn = origin['message_id']
            child = "import sys; from agentj.cli import main; sys.argv=sys.argv[1:]; sys.exit(main())"
            anchor = (
                "import subprocess,sys; sys.stdin.readline(); "
                "sys.exit(subprocess.call([sys.executable, '-c', sys.argv[1], *sys.argv[2:]]))"
            )
            env = {**os.environ, 'AGENTJ_STATE_DIR': str(self.st.root), 'AGENTJ_ELEVATE_SOCK': socket_path,
                   'PYTHONPATH': str(Path(__file__).resolve().parents[1])}
            proc = await asyncio.create_subprocess_exec(
                sys.executable, '-c', anchor, child, 'agentj', 'google', 'youtube', 'upload', str(original),
                '--title', 'Private fixture', '--json', env=env, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            host.agent.native_source = provenance.system()
            host.agent.cfg = host.agent_cfg
            host.agent.session = {'sessionId': 'ulz0', 'pid': proc.pid,
                                  'procStart': codex_procs.start_token(proc.pid)}
            try:
                out, err = await asyncio.wait_for(proc.communicate(b'go\n'), 20)
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
            result = json.loads(out)
            self.assertEqual((proc.returncode, result['ok'], result['privacy']), (0, True, 'private'), err)
            self.assertEqual(self.srv.uploads['bytes'], video)
            self.assertEqual(host.asks, {})
            self.assertEqual([o for _, o in sent if o.get('t') == 'ask'], [])
            from agentj.google_api import run
            read_back = await asyncio.to_thread(run, self.st, {'op': 'youtube_get', 'id': result['id']})
            self.assertEqual((read_back['video']['privacy'], read_back['video']['processing']), ('private', 'succeeded'))
            await finish_phone_touch(host)


class UploadReconciliation(Adapter):
    def test_lost_reply_is_read_back_without_resending_bytes(self):
        self.check_lost_reply('status_confirms', True)

    def test_unavailable_status_reports_unknown_without_resending_bytes(self):
        self.check_lost_reply('status_unavailable', False)

    def check_lost_reply(self, mode, confirmed):
        from agentj.google_api import open_file, run
        _, connected = self.full('youtube-publish')
        self.assertEqual(connected['step'], 'ready')
        clip = self.work / 'clip.mp4'
        payload = b'\x00\x00\x00\x18ftypmp42' + b'frames' * 20
        clip.write_bytes(payload)
        self.srv.mode['upload_reply'] = mode
        fd, why = open_file(self.st, str(self.work), str(clip), video=True)
        self.assertIsNone(why)
        try:
            result = run(self.st, {'op': 'youtube_upload', 'title': 'Private recovery fixture'}, fd)
        finally:
            os.close(fd[0])
        self.assertEqual(result['ok'], confirmed, result)
        if confirmed:
            self.assertEqual(result['id'], 'VID436abc')
            self.assertEqual(result['privacy'], 'private')
        else:
            self.assertEqual(result['why'], 'upload_outcome_unknown')
        self.assertEqual(self.srv.uploads['bytes'], payload)
        # the file once; then «how far did it get?», asked again while the answer is a 503 (vr-0333-integ2-1223)
        self.assertEqual([call[2] for call in self.srv.calls if call[0] == 'PUT'], [len(payload), *([0] if confirmed else [0, 0, 0])])


class IdentityDiagnosis(Base):
    def test_core_failure_and_root_configuration_failure_are_distinct(self):
        with mock.patch.object(preferences, 'effective', side_effect=preferences.ConfigError('fixture', 'invalid')):
            rows = doctor.check_main_identity(self.st)
        # 0387 (ticket NBX1): an owner settings fault is named but no longer an upgrade blocker; the work folder is
        # still checked from the host's own record.
        self.assertEqual([(r['id'], r['status']) for r in rows], [('main-core', 'ok'), ('main-config', 'warn'), ('work-root', 'warn')])
        self.assertEqual(rows[1]['config_reason'], 'settings_invalid')
        with mock.patch.object(main_identity, 'DATA', self.d / 'missing-package-assets'):
            rows = doctor.check_main_identity(self.st)
        self.assertEqual([(r['id'], r['status']) for r in rows], [('main-core', 'fail')])
        self.assertIn('trusted package', rows[0]['hint'])
