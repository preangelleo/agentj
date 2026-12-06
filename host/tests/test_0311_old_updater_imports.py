"""0311-old-updater-imports: the new files stay importable inside the 0.30.21/0.30.22 updater's in-process health check.

Those versions install the new package and then run their old doctor in the same process: modules loaded before the
install (fence among them) stay old, modules imported afterwards come from the new files. The trusted-path helpers that
SECURITY-1205 added to fence are therefore missing there. The new files read them as fence attributes at call time, so
importing never fails; a trusted-path call in that old process still refuses (it raises before anything runs, no PATH
lookup). The one exception is binaries' owner PATH, which is the plain PATH when nothing hardened it.
"""
import importlib.util
import pathlib
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _hermetic  # noqa: E402,F401  (never the real ~/.local/state)
import agentj  # noqa: E402
from agentj import binaries, fence  # noqa: E402

PKG = pathlib.Path(agentj.__file__).parent


def _under_old_fence(name):
    """A fresh copy of agentj.<name> imported while agentj.fence is an old module without the new names."""
    old = types.ModuleType("agentj.fence")
    with mock.patch.dict(sys.modules, {"agentj.fence": old}), mock.patch.object(agentj, "fence", old):
        spec = importlib.util.spec_from_file_location(f"agentj.{name}", PKG / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        with mock.patch.dict(sys.modules, {f"agentj.{name}": mod}):
            spec.loader.exec_module(mod)
    return mod


class OldProcess(unittest.TestCase):
    def test_new_process_uses_the_fence_owner_path(self):
        self.assertIs(binaries.owner_path, fence.owner_path)

    def test_binaries_imports_and_reads_the_plain_path(self):
        mod = _under_old_fence("binaries")
        self.assertEqual(mod.owner_path({"PATH": "/opt/x/bin:/usr/bin"}), "/opt/x/bin:/usr/bin")
        # the old fence's check_fence → launch_environment reaches the new peer_session.clean_env
        env = _under_old_fence("peer_session").clean_env("claude", base={"PATH": "/opt/x/bin:/usr/bin", "HOME": "/h"})
        self.assertEqual(env["PATH"], "/opt/x/bin:/usr/bin")

    def test_trusted_path_calls_refuse_without_running(self):
        for name in ("codex_procs", "busy_probe", "turn_heal", "busy", "service", "service_recovery", "sysmigrate"):
            _under_old_fence(name)           # imports cleanly (was ImportError)
        mod = _under_old_fence("codex_procs")
        with mock.patch.object(mod, "_linux", return_value=False), mock.patch.object(mod.subprocess, "run") as run:
            with self.assertRaises(AttributeError):
                mod.start_token(1)
        run.assert_not_called()
        # callers that catch OSError (a refused Untrusted) do not catch this: no fallback to a bare program name
        run = mock.Mock()
        with self.assertRaises(AttributeError):
            _under_old_fence("busy").ps_parents(run=run)
        run.assert_not_called()
        mod = _under_old_fence("sysmigrate")
        with mock.patch.object(mod.subprocess, "run") as run, self.assertRaises(AttributeError):
            mod._run(["systemctl", "--user", "show-environment"])
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
