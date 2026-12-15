"""Resource pressure admission and evidence-based oomd attribution."""
import _hermetic
import signal
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from agentj import busy, background_done
import test_0380_background_done as receipt


@patch.object(busy.sys, "platform", "linux")
class Admission(unittest.TestCase):
    def test_pressure_and_recovery(self):
        free = 'some avg10=0.00 avg60=45.0\nfull avg10=0.01 avg60=50.0'
        for high in ('some avg10=27.88 avg60=0', 'full avg10=10.00 avg60=0'):
            with patch.object(busy, '_mem_available_mib', return_value=30000), \
                 patch.object(busy.os, 'getloadavg', return_value=(0,0,0)), \
                 patch.object(busy.os, 'cpu_count', return_value=12), \
                 patch.object(Path, 'read_text', side_effect=[high, high, free]) as read:
                self.assertEqual(busy.capacity()['limited_by'], 'memory_pressure')
                self.assertTrue(busy.wait_capacity(threading.Event(), interval=0))
                self.assertEqual(read.call_count, 3)

    def test_absent_or_invalid(self):
        for v in (OSError(), 'some avg10=nan', 'some avg10=1234', 'full avg10=broken'):
            with patch.object(Path,'read_text',side_effect=[v]):
                self.assertFalse(busy._pressure_high())

    def test_exact_unit_only(self):
        line = 'agentj-work-42.scope: systemd-oomd killed 52 process(es) in this unit.'
        for output,expected in [(line,True),(line.replace('42','142'),False),('Failed with result oom-kill',False),('',False)]:
            with patch.object(busy.subprocess,'run',return_value=Mock(stdout=output,returncode=0)) as run:
                self.assertEqual(busy._oomd(42, 100, -signal.SIGKILL),expected)
                args = run.call_args.args[0]
                self.assertIn('USER_UNIT=agentj-work-42.scope',args)
                self.assertIn('_SYSTEMD_USER_UNIT=init.scope',args)
                for code in (137, 0, -15):
                    self.assertFalse(busy._oomd(42,100,code))
                run.assert_called_once()
        with patch.object(busy.subprocess,'run',side_effect=OSError()):
            self.assertFalse(busy._oomd(42,100,-9))

    def test_failure_notice(self):
        for trusted in (True, False):
            fixture=receipt.Completion()
            self.addCleanup(fixture.doCleanups)
            fixture.setUp()
            fixture.h.lang='zh'
            job=busy.item('run:0123456789ab','QA','ceo','QA',since=100,report='steps.md')
            job.update(busy.restart_meta({'stop_reason':'oomd'}))
            if trusted:
                fixture.h.busy.finish(dict(job,foreign=False), -9, 120)
            else:
                busy.write_finished(fixture.root,job,-9)
                fixture.h.busy.refresh_outside(units=False)
            n=fixture.h.background_done
            n.collect()
            send=fixture.restart().tick()
            self.assertIn('被系统内存保护杀掉',send.text)
            self.assertIn('续',send.text)
            self.assertFalse(getattr(send,'owner_chain',None))
            self.assertIn('systemd-oomd',background_done.status_line(next(iter(n.pending.values())),False))
