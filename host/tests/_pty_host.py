"""Run a test as a process the managed terminal's helper accepts as a Host.

shared_pty's helper refuses a claimant that carries an Agent harness's environment (ctl_auth), and exits inside a
`.service` cgroup it cannot leave through the user manager. Both are product rules; a test runner is often one or both
(an Agent session, ssh.service). The test then runs in a child without either, against the real helper.
"""
import functools
import os
from pathlib import Path
import shutil
import subprocess
import sys

from agentj.ctl_auth import AGENT_ENV

MARK = "AJ_TEST_PTY_HOST"      # set in the child: never nest, a helper that still refuses is a real failure
BUS = ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")


def _in_service():
    try:
        return Path("/proc/self/cgroup").read_text().strip().endswith(".service")
    except OSError:
        return False


def prefix():
    """argv prefix giving the child its own cgroup view when this process sits in somebody's service."""
    return [shutil.which("unshare") or "unshare", "--user", "--map-current-user", "--cgroup"] if _in_service() else []


def child_env(**extra):
    return {**{k: v for k, v in os.environ.items() if k not in AGENT_ENV and k not in BUS}, MARK: "1", **extra}


def as_host(test):
    """Decorate an async test method: run it here when this process may be a Host, else alone in a clean child."""
    @functools.wraps(test)
    async def run(self):
        if os.environ.get(MARK) or not (set(AGENT_ENV) & set(os.environ) or _in_service()):
            return await test(self)
        here = Path(__file__).resolve().parent
        name = f"{Path(sys.modules[type(self).__module__].__file__).stem}.{type(self).__name__}.{test.__name__}"
        done = subprocess.run([*prefix(), sys.executable, "-m", "unittest", "-v", name], cwd=here, text=True,
                              env=child_env(PYTHONPATH=f"{here.parent}{os.pathsep}{here}"), capture_output=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-4000:])
        self.assertRegex(done.stderr, r"(?m)^Ran 1 test in ")
        self.assertNotIn("skipped", done.stderr)
    return run
