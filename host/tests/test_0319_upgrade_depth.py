"""0.31.19 S3 code:depth-0319 (audit 1214 「顺手」, Jarvis: do directly) — the upgrade part.

- elevate.sock is the fenced Agent's door to the unfenced upgrade host ops. Its `prepare` now names a rollback wheel only
  from a release-signed source (the stable store copy whose sidecar says signed, or the signed upgrade cache) — never the
  RECORD-verified repack of the installed files, never a download — and its `rollback` runs roll_back(signed_only=True).
- upgrade_friend.origin(): a peer whose process ancestry cannot be read (pid unknown) fails closed — it counts as the Agent.
- Unchanged: the owner's own `agentj update` (rollback_wheel / roll_back defaults) and a signed wheel's upgrade + rollback.
Fake HOME (_hermetic), a stand-in installer (Runner); nothing is installed.
"""
import _hermetic  # noqa: F401,I001
import os
import pathlib
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _testtmp import TEST_TMP  # noqa: E402
from agentj import __version__, auto_update, update, upgrade_friend  # noqa: E402
from test_l1 import _state  # noqa: E402
from test_p205_fenced_update import INFO, NEW, Runner, wheel  # noqa: E402

OLD_BYTES = b"old-wheel-bytes-0319"


class FencedHostOps(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="t0319d-", dir=TEST_TMP)
        self.addCleanup(self.tmp.cleanup)
        self.st = _state(self.tmp.name)
        for p in (mock.patch.object(update, "install_kind", return_value=INFO),
                  mock.patch.object(update, "new_argv", return_value=["agentj"]),
                  mock.patch.object(update, "market_managed", return_value=False)):
            p.start()
            self.addCleanup(p.stop)
        self.run_ = Runner(current=__version__)

    def op(self, mem, op):
        return update.host_op(self.st, {"op": op, "to": NEW}, mem, self.run_)

    def installs(self):
        return [c for c in self.run_.calls if c[-1] != "--version"]

    def test_prepare_ignores_unsigned_cache_and_never_repacks_or_downloads(self):
        wheel(self.st, __version__)                                      # RECORD-style receipt: not signed
        with mock.patch.object(auto_update, "cached_wheel", side_effect=AssertionError("repack / download")) as cw:
            mem = {}
            self.assertEqual(self.op(mem, "prepare"), {"ok": True, "rollback": False})
            cw.assert_not_called()
        self.assertEqual(self.op(mem, "rollback"), {"ok": True, "rollback": "unavailable"})
        self.assertEqual(self.installs(), [], "nothing installed from unsigned bytes")

    def test_unsigned_store_copy_is_not_used_by_the_socket_rollback(self):
        auto_update.pin_artifact(OLD_BYTES, __version__, update.artifact_store(self.st), signed=False)
        mem = {}
        self.assertEqual(self.op(mem, "prepare")["rollback"], False)
        self.assertEqual(self.op(mem, "rollback")["rollback"], "unavailable")
        self.assertEqual(self.installs(), [])

    def test_signed_store_copy_prepares_and_rolls_back(self):
        auto_update.pin_artifact(OLD_BYTES, __version__, update.artifact_store(self.st), signed=True)
        mem = {}
        self.assertEqual(self.op(mem, "prepare"), {"ok": True, "rollback": True})
        self.assertEqual(self.op(mem, "rollback"), {"ok": True, "rollback": "ok"})
        self.assertTrue(self.installs(), "the signed store copy was installed")
        self.assertTrue(any(str(auto_update.ARTIFACTS) in " ".join(c) for c in self.installs()), self.installs())

    def test_signed_cache_prepares(self):
        p = wheel(self.st, __version__)
        with mock.patch.object(auto_update, "signed_cached_wheel", return_value=p) as sc:
            self.assertEqual(self.op({}, "prepare"), {"ok": True, "rollback": True})
        sc.assert_called_once_with(self.st, __version__)

    def test_rollback_op_passes_signed_only(self):
        seen = []
        def fake(st, info, wheel_path, frm, run, *, signed_only=False):
            seen.append(signed_only)
            return False
        with mock.patch.object(update, "roll_back", side_effect=fake):
            self.op({}, "rollback")
        self.assertEqual(seen, [True])


class OwnerTerminalUnchanged(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="t0319o-", dir=TEST_TMP)
        self.addCleanup(self.tmp.cleanup)
        self.st = _state(self.tmp.name)

    def test_rollback_wheel_default_keeps_the_verified_repack(self):
        with mock.patch.object(auto_update, "cached_wheel", return_value="w") as cw:
            self.assertEqual(update.rollback_wheel(self.st), "w")
        cw.assert_called_once_with(self.st, __version__, require_signature=False)

    def test_terminal_roll_back_still_uses_an_unsigned_verified_store_copy(self):
        auto_update.pin_artifact(OLD_BYTES, __version__, update.artifact_store(self.st), signed=False)
        run = Runner(current=__version__)
        self.assertTrue(update.roll_back(self.st, INFO, None, __version__, run))
        self.assertTrue([c for c in run.calls if c[-1] != "--version"])
        run2 = Runner(current=__version__)
        self.assertFalse(update.roll_back(self.st, INFO, None, __version__, run2, signed_only=True))
        self.assertEqual(run2.calls, [])


def _host(kind="friend_task"):
    send = types.SimpleNamespace(source={"kind": kind}, fid="AJ-x")
    return types.SimpleNamespace(agent=types.SimpleNamespace(cur_send=send), _agent_pids=lambda: [])


class Origin(unittest.TestCase):
    def test_unknown_peer_fails_closed(self):
        h = _host()
        for pid in (None, 0, -1, True, "12"):
            with self.subTest(pid=pid):
                self.assertEqual(upgrade_friend.origin(h, pid), {"kind": "friend_task", "fid": "AJ-x"})
                self.assertEqual(upgrade_friend.origin(h, pid, caller="owner"), {"kind": "friend_task", "fid": "AJ-x"})

    def test_unreadable_ancestry_fails_closed(self):
        with mock.patch.object(upgrade_friend, "_agent_tree", return_value=None):
            self.assertIsNotNone(upgrade_friend.origin(_host(), 4242))

    def test_owner_terminal_outside_the_agent_tree_is_not_a_friend(self):
        with mock.patch.object(upgrade_friend, "_agent_tree", return_value=False):
            self.assertIsNone(upgrade_friend.origin(_host(), os.getpid()))
        with mock.patch.object(upgrade_friend, "_agent_tree", return_value=True):
            self.assertIsNotNone(upgrade_friend.origin(_host(), os.getpid()))

    def test_owner_turn_is_never_a_friend(self):
        h = types.SimpleNamespace(agent=types.SimpleNamespace(cur_send=types.SimpleNamespace(source={"kind": "terminal"})))
        self.assertIsNone(upgrade_friend.origin(h, None))
        self.assertIsNone(upgrade_friend.origin(h, None, caller="fenced"))


if __name__ == "__main__":
    unittest.main()
