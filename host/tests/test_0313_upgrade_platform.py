import os
import sys
import unittest
from unittest.mock import Mock, patch

from agentj import olares_supervisor, service, service_recovery


class UpgradePlatform(unittest.TestCase):
    def test_native_win32_upgrade_worker_returns_unsupported_os(self):
        state = Mock(root="fixture-state")
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(sys, "platform", "win32"),
            patch.object(olares_supervisor, "enabled", return_value=False),
            patch.object(service, "service_env", return_value=({}, [])),
            patch.object(service, "_launchctl") as launchctl,
            patch.object(service_recovery.subprocess, "run") as subprocess_run,
        ):
            for purpose, restart in (("update", False), ("autoupdate", True)):
                with self.subTest(purpose=purpose):
                    with self.assertRaises(service.ServiceError) as error:
                        service_recovery.launch_job(
                            state, [sys.executable, "worker.py"], purpose, restart=restart
                        )
                    self.assertEqual(error.exception.reason, "unsupported_os")

        launchctl.assert_not_called()
        subprocess_run.assert_not_called()
        state.write_private.assert_not_called()
