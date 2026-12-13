"""0.31.17 (Jarvis ruling 3): the heartbeat pause reminder names a path that actually works.

`capability resume` only passes in an owner turn, so the reminder must not tell a heartbeat turn to run it."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentj import capability_pause as pause, provenance, self_compact, shared_hook


class PauseReminder(unittest.TestCase):
    def host(self, tmp):
        root = Path(tmp) / 'state'
        root.mkdir()
        agent = SimpleNamespace(cfg={'dir': tmp}, proc=SimpleNamespace(pid=42), thread_id='original')
        return SimpleNamespace(st=SimpleNamespace(root=root), agent=agent, stopped=lambda: False, task_label=None)

    def write(self, h, **row):
        p = h.st.root / 'capability-pause.json'
        p.write_text(json.dumps(row))
        os.chmod(p, 0o600)

    def test_reminder_sends_the_resume_to_the_owner_not_the_heartbeat(self):
        with tempfile.TemporaryDirectory() as tmp:
            h = self.host(tmp)
            self.write(h, paused=True, directory=tmp)
            text = pause.reminder(h)
            self.assertIn('.agentj/handover/pause.md', text)
            self.assertIn('主人从手机发一句话', text)
            self.assertNotIn('再用 agentj capability resume 接续', text)

    def test_the_heartbeat_turn_really_cannot_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            h = self.host(tmp)
            self.write(h, paused=True, directory=tmp)
            with patch.object(shared_hook, 'ancestors', return_value=[43, 42]), \
                    patch.object(provenance, 'owner_speaking', return_value=False):
                self.assertEqual(pause.handle(h, {'t': 'capability_resume'}, 43)['why'], 'source')

    def test_no_reminder_when_not_paused_or_another_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            h = self.host(tmp)
            self.assertEqual(pause.reminder(h), '')
            self.write(h, paused=True, directory=tmp + '/other')
            self.assertEqual(pause.reminder(h), '')
            self.write(h, paused=False, directory=tmp)
            self.assertEqual(pause.reminder(h), '')


if __name__ == '__main__':
    unittest.main()
