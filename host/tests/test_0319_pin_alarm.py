"""0.31.19 S6: a local service whose installed source differs from the bundled SHA pin alarms the same day.

12-11..12-14 support-desk -> Jarvis notices failed ~15k times a day with only a desk-side log line.
Now the first mismatch of the day writes host.log + local-service-pin.json (heartbeat-readable) and
sends one host notice to the main Agent; matching pins never alarm; repeats the same day stay silent.
The refusal itself is unchanged (verified() still returns False). All paths live under a fake HOME.
"""
import hashlib
import json
import os
import pwd
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentj import local_service_notice as sn
from agentj import peer_origin

REAL_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()


class Host:
    def __init__(self, root, agent=True):
        self.st = SimpleNamespace(root=root, log=lambda ev, **kw: self.logs.append((ev, kw)))
        self.logs, self.sent, self.pages = [], [], []
        self.agent = SimpleNamespace(submit=self.sent.append) if agent else None

    def stopped(self):
        return False

    def hist_add(self, src, reply, end):
        self.pages.append(src)
        return {'id': len(self.pages)}


class PinAlarm(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / 'home'; self.home.mkdir()
        self.assertNotEqual(self.home.resolve(), REAL_HOME)   # state + desk files only ever under this temp tree
        self.state = self.home / '.local/state/agentj'; self.state.mkdir(parents=True)
        self.script = self.home / '.local/share/agentj-support-desk/app/support_desk.py'
        self.script.parent.mkdir(parents=True); self.script.write_text('# deployed support producer\n')
        self.proc = Path(tmp.name) / 'proc'; base = self.proc / '999'; base.mkdir(parents=True)
        uid = self.uid = os.getuid()
        (base / 'cgroup').write_text(f'0::/user.slice/user-{uid}.slice/user@{uid}.service/app.slice/support-desk.service\n')
        (base / 'cmdline').write_bytes(b'/usr/bin/python3\0' + os.fsencode(self.script) + b'\0run\0')
        (base / 'exe').symlink_to('/usr/bin/python3')
        (self.proc / 'uptime').write_text('1000 0')
        sn._TRIED.clear(); self.addCleanup(sn._TRIED.clear)

    def verify(self, pin, stale):
        run = lambda *a, **k: SimpleNamespace(returncode=0, stdout='MainPID=999\nActiveState=active\nLoadState=loaded\n')
        with patch.object(sn, 'SUPPORT_SHA256', pin), patch.object(peer_origin, '_stat', return_value=(999, 1, '99900')):
            return sn.verified(999, self.uid, proc=self.proc, home=self.home, run=run, stale=stale)

    def deployed(self):
        return hashlib.sha256(self.script.read_bytes()).hexdigest()

    def test_matching_pin_never_alarms(self):
        stale = []
        self.assertEqual(self.verify(self.deployed(), stale), 'support-desk.service')
        self.assertEqual(stale, [])

    def test_mismatch_still_refused_and_reported(self):
        stale = []
        self.assertFalse(self.verify('0' * 64, stale))
        self.assertEqual(stale, [{'unit': 'support-desk.service', 'file': 'support_desk.py',
                                  'pinned': '0' * 12, 'actual': self.deployed()[:12]}])

    def test_script_newer_than_process_still_refused_and_alarms(self):
        import time as _time
        os.utime(self.script, (_time.time() + 100, _time.time() + 100))
        stale = []
        self.assertFalse(self.verify(self.deployed(), stale))
        self.assertEqual(stale, [{'unit': 'support-desk.service', 'file': 'support_desk.py',
                                  'reason': 'script_newer_than_process',
                                  'pinned': self.deployed()[:12], 'actual': self.deployed()[:12]}])
        host = Host(self.state)
        self.assertTrue(sn.pin_alarm(host, stale[0], day='2026-12-22'))
        self.assertEqual(len(host.sent), 1)
        self.assertIn('systemctl --user restart support-desk.service', host.sent[0].text)
        rec = json.loads((self.state / 'local-service-pin.json').read_text())['support-desk.service']
        self.assertEqual(rec['reason'], 'script_newer_than_process')
        self.assertEqual(rec['told'], 'agent')

    def test_unrelated_process_never_reports(self):
        (self.proc / '999/cgroup').write_text('0::/user.slice/unrelated.service\n')
        stale = []
        self.assertFalse(self.verify('0' * 64, stale))
        self.assertEqual(stale, [])

    def test_mismatch_alarms_once_a_day(self):
        host, clock = Host(self.state), [100.0]
        stale = []; self.verify('0' * 64, stale)
        self.assertTrue(sn.pin_alarm(host, stale[0], day='2026-12-14', now=lambda: clock[0]))
        self.assertEqual(len(host.sent), 1)
        self.assertEqual(host.sent[0].source, {'kind': 'system', 'role': 'owner'})
        self.assertIn('support-desk.service', host.sent[0].text); self.assertIn(stale[0]['actual'], host.sent[0].text)
        rec = json.loads((self.state / 'local-service-pin.json').read_text())['support-desk.service']
        self.assertEqual((rec['day'], rec['told'], rec['file']), ('2026-12-14', 'agent', 'support_desk.py'))
        self.assertEqual([e for e, _ in host.logs], ['local_service_pin_mismatch'])
        for step in (1, 700, 86000):                       # same day: thousands of refusals, one alarm
            clock[0] += step
            self.assertFalse(sn.pin_alarm(host, stale[0], day='2026-12-14', now=lambda: clock[0]))
        self.assertEqual(len(host.sent), 1); self.assertEqual(len(host.logs), 1)
        self.assertTrue(sn.pin_alarm(host, stale[0], day='2026-12-15', now=lambda: clock[0]))
        self.assertEqual(len(host.sent), 2)

    def test_same_day_survives_host_restart(self):
        host = Host(self.state)
        info = {'unit': 'support-desk.service', 'file': 'support_desk.py', 'pinned': 'a' * 12, 'actual': 'b' * 12}
        self.assertTrue(sn.pin_alarm(host, info, day='2026-12-14'))
        sn._TRIED.clear()                                   # new serve process, same day
        self.assertFalse(sn.pin_alarm(Host(self.state), info, day='2026-12-14'))
        self.assertEqual(len(host.sent), 1)

    def test_agent_unreachable_keeps_disk_state_and_retries_later(self):
        clock = [0.0]; now = lambda: clock[0]
        info = {'unit': 'feedback-mail.service', 'file': 'mail_desk.py', 'pinned': 'a' * 12, 'actual': 'b' * 12}
        down = Host(self.state, agent=False)
        self.assertFalse(sn.pin_alarm(down, info, day='2026-12-14', now=now))
        rec = json.loads((self.state / 'local-service-pin.json').read_text())['feedback-mail.service']
        self.assertEqual(rec['told'], 'none')
        self.assertEqual(down.logs[0][1]['result'], 'none')
        clock[0] = 60; up = Host(self.state)
        self.assertFalse(sn.pin_alarm(up, info, day='2026-12-14', now=now)); self.assertEqual(up.sent, [])  # throttled
        clock[0] = 700
        self.assertTrue(sn.pin_alarm(up, info, day='2026-12-14', now=now)); self.assertEqual(len(up.sent), 1)
        clock[0] = 2000
        self.assertFalse(sn.pin_alarm(up, info, day='2026-12-14', now=now)); self.assertEqual(len(up.sent), 1)

    def test_units_are_deduplicated_separately(self):
        host = Host(self.state)
        for unit in ('support-desk.service', 'feedback-mail.service'):
            self.assertTrue(sn.pin_alarm(host, {'unit': unit, 'file': 'x.py', 'pinned': 'a' * 12, 'actual': 'b' * 12},
                                         day='2026-12-14'))
        self.assertEqual(len(host.sent), 2)
        self.assertEqual(set(json.loads((self.state / 'local-service-pin.json').read_text())),
                         {'support-desk.service', 'feedback-mail.service'})

    def test_corrupt_state_file_still_alarms_and_is_rewritten(self):
        info = {'unit': 'support-desk.service', 'file': 'support_desk.py', 'pinned': 'a' * 12, 'actual': 'b' * 12}
        for junk in ('not json', '[1, 2]', '{"support-desk.service": "x"}'):
            sn._TRIED.clear(); (self.state / 'local-service-pin.json').write_text(junk); host = Host(self.state)
            self.assertTrue(sn.pin_alarm(host, info, day='2026-12-14')); self.assertEqual(len(host.sent), 1)
            self.assertEqual(json.loads((self.state / 'local-service-pin.json').read_text())['support-desk.service']['told'], 'agent')

    def test_serve_wires_the_alarm_only_on_refusal(self):
        src = (Path(sn.__file__).with_name('serve.py')).read_text()
        block = src[src.index('if cmd == "local_service_notice":'):src.index('elif cmd == "ceo_data":')]
        self.assertIn('local_service_notice.verified, pid, puid, stale=stale', block)
        self.assertLess(block.index('if not service:'), block.index('local_service_notice.pin_alarm(self, stale[0])'))
        self.assertIn('"unverified_service"', block)        # the refusal answer to the service is unchanged


if __name__ == '__main__':
    unittest.main()
