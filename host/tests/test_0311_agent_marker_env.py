"""0.31.1 (INCOMING-0311-macos-agent-marker-gap-1205, Jarvis 12-06): who counts as an Agent on control.sock.

`ctl_auth._environ` read only /proc/<pid>/environ, so on macOS (no /proc) every process read as "no harness marker": a
process that left serve's tree (double fork + setsid) but still carried CLAUDECODE & co. could claim and change security
settings without the owner's card. Now:

- macOS reads the peer's environment from the kernel (term_mac.LIB.args, KERN_PROCARGS2), Linux from /proc as before;
- "could not read" (None) is not "no marker": the claim is refused as `unreadable` and a security change becomes the owner's
  card — except on a host that was never paired (no phone could approve it: the owner keeps the terminal);
- a clean owner terminal still claims (rc 0 for `agentj config set`).

On Linux the macOS cases run with /proc hidden from ctl_auth and the kernel reader replaced by one that reads the same
process from /proc (same argv / environ shape as KERN_PROCARGS2); on a Mac they use the real term_mac.LIB. The M1 run of the
real KERN_PROCARGS2 path: .jarvis/REPORT-0311-isolation-followups-1206.md.
"""
import _hermetic  # noqa: F401
from _testtmp import TEST_TMP  # noqa: E402
import asyncio
import json
import os
from pathlib import Path
import pty
import sys
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, patch

from agentj import accounts, ctl_auth, term_mac
from agentj.state import State

from test_p139 import CLIENT, alive

DARWIN = types.SimpleNamespace(platform="darwin")
_open = open


def no_proc_open(path, *a, **kw):
    """macOS has no /proc: ctl_auth must not find one there either (the 0.31.0 reader silently read "no marker")."""
    if str(path).startswith("/proc/"):
        raise FileNotFoundError(path)
    return _open(path, *a, **kw)


def mac(lib):
    """ctl_auth as on macOS: no /proc, the kernel reader `lib` (term_mac.LIB)."""
    from contextlib import ExitStack
    stack = ExitStack()
    stack.enter_context(patch.object(ctl_auth, "sys", DARWIN))
    stack.enter_context(patch.object(ctl_auth, "open", no_proc_open, create=True))
    stack.enter_context(patch.object(term_mac, "LIB", lib))
    return stack


def procargs(pid):
    """Stand-in for term_mac.LIB.args on this Linux box: (argv, ["K=V", …]) of a live process, None when unreadable."""
    try:
        argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")[:-1]
        env = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    except OSError:
        return None
    return [a.decode("utf-8", "replace") for a in argv], [e.decode("utf-8", "replace") for e in env if e]


class Reader(unittest.TestCase):
    def test_linux_unreadable_is_none_not_empty(self):
        self.assertIsNone(ctl_auth._environ(2 ** 22 + 7))           # no such process
        self.assertIn("PATH", ctl_auth._environ(os.getpid()))

    def test_darwin_reads_the_kernel_environment(self):
        lib = types.SimpleNamespace(args=lambda pid: (["agentj"], ["PATH=/bin", "CLAUDECODE=1", "NOEQUALS"]))
        with mac(lib):
            self.assertEqual(ctl_auth._environ(4242), {"PATH", "CLAUDECODE"})
        for broken in (lambda pid: None, lambda pid: 1 / 0):
            with patch.object(ctl_auth, "sys", DARWIN), patch.object(term_mac, "LIB", types.SimpleNamespace(args=broken)):
                self.assertIsNone(ctl_auth._environ(4242))

    def test_refusal_reasons(self):
        chain = lambda pid: [pid, 77, 1]                             # not below serve (pid 99), no served session
        cases = {"marked": ({"CLAUDECODE"}, "agent"), "clean": ({"PATH"}, None), "unreadable": (None, "unreadable")}
        for name, (env, want) in cases.items():
            with self.subTest(name), patch.object(ctl_auth, "ancestors", chain), \
                    patch.object(ctl_auth, "_environ", lambda pid, env=env: env), \
                    patch.object(ctl_auth, "from_web_terminal", lambda pid: False):
                self.assertEqual(ctl_auth.refusal(4242, 99, ()), want)
                # a never-paired host keeps only the unreadable case open; a marker is still an Agent there
                self.assertEqual(ctl_auth.refusal(4242, 99, (), never_paired=True), None if env is None else want)
        with patch.object(ctl_auth, "ancestors", chain), patch.object(ctl_auth, "_environ", lambda pid: None):
            self.assertIsNone(ctl_auth.refusal(4242, 4242, ()))      # serve itself (non-dumpable) is never asked

    def test_darwin_web_terminal_token_still_recognised(self):
        from agentj.term_askpass import TOKEN_ENV
        lib = types.SimpleNamespace(args=lambda pid: (["zsh"], [f"{TOKEN_ENV}=x"]))
        with patch.object(ctl_auth, "sys", DARWIN), patch.object(term_mac, "LIB", lib), \
                patch("agentj.term_pty.in_web_cgroup", lambda pid: False):
            self.assertTrue(ctl_auth.from_web_terminal(4242))
        with patch.object(ctl_auth, "sys", DARWIN), patch.object(term_mac, "LIB", types.SimpleNamespace(args=lambda p: None)), \
                patch("agentj.term_pty.in_web_cgroup", lambda pid: False):
            self.assertFalse(ctl_auth.from_web_terminal(4242))


class AccountsTerminal(unittest.TestCase):
    """accounts.py `add` (owner's terminal only): the ancestors' markers are read on macOS too; an ancestor whose
    environment cannot be read (root's login / sshd) is not an Agent, so the owner's own terminal is not refused."""

    def run_check(self, envs, own=frozenset({"PATH"}), argv=None):
        chain = [500, 501, 502]
        with patch.object(accounts.sys, "stdin", types.SimpleNamespace(isatty=lambda: True)), \
                patch.object(ctl_auth, "ancestors", lambda pid: [os.getpid()] + chain), \
                patch.object(ctl_auth, "from_web_terminal", lambda pid: False), \
                patch.object(ctl_auth, "_environ", lambda pid: (None if own is None else set(own)) if pid == os.getpid() else envs.get(pid)), \
                patch.object(accounts, "_is_serve", lambda pid: bool(argv) and pid in argv):
            return accounts._terminal_only()

    def test_clean_terminal_with_unreadable_ancestors_passes(self):
        self.assertIsNone(self.run_check({500: {"PATH"}, 501: None, 502: None}))

    def test_marker_further_up_is_an_agent(self):
        self.assertEqual(self.run_check({500: {"PATH"}, 501: {"CODEX_SANDBOX"}, 502: None}), "agent")

    def test_own_environment_unreadable_is_refused(self):
        self.assertEqual(self.run_check({}, own=None), "agent")

    def test_darwin_is_serve_reads_kernel_argv(self):
        lib = types.SimpleNamespace(args=lambda pid: (["/x/bin/python", "/x/bin/agentj", "serve"], []) if pid == 7 else None)
        with patch.object(accounts, "sys", DARWIN), patch.object(term_mac, "LIB", lib):
            self.assertTrue(accounts._is_serve(7))
            self.assertFalse(accounts._is_serve(8))


class ClaimOverSocket(unittest.IsolatedAsyncioTestCase):
    """The real Host.on_ctl with real detached client processes (double fork + setsid, like a terminal or a `nohup`)."""

    async def asyncSetUp(self):
        t = tempfile.TemporaryDirectory(prefix="aj0311m-", dir=TEST_TMP)
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.env = patch.dict(os.environ, {"HOME": str(self.root), "XDG_CONFIG_HOME": str(self.root / ".config"),
                                           "AGENTJ_STATE_DIR": str(self.root / "s")})
        self.env.start()
        self.addCleanup(self.env.stop)
        from agentj import preferences as p
        self.p = p
        self.st = State()
        self.st.init()
        p.ensure()
        from agentj.serve import Host
        self.host = Host(self.st, read_stdin=False)
        self.server = await asyncio.start_unix_server(self.host.on_ctl, str(self.st.sock_path))
        self.pids = []

    async def asyncTearDown(self):
        self.server.close()
        await self.server.wait_closed()
        for pid in self.pids:
            for _ in range(50):
                if not alive(pid):
                    break
                await asyncio.sleep(.1)
        self.assertEqual([p for p in self.pids if alive(p)], [], "no client left behind")

    def pair(self):
        self.st.devices_path.write_text(json.dumps({"d" * 16: {"name": "phone"}}))
        self.assertTrue(self.st.paired_ever())

    async def outside(self, reqs, extra_env=None, tty=False, client=CLIENT):
        res = self.root / "client.json"
        res.unlink(missing_ok=True)
        env = {k: v for k, v in os.environ.items() if k not in ctl_auth.AGENT_ENV}
        env.update(extra_env or {})
        kw = {}
        if tty:
            master, slave = pty.openpty()
            self.addCleanup(os.close, master)
            kw = {"stdin": slave}
        p = await asyncio.create_subprocess_exec(sys.executable, "-c", client, str(Path(ctl_auth.__file__).parents[1]),
                                                 str(self.st.root), json.dumps(reqs), str(res), env=env, **kw)
        await p.wait()
        if tty:
            os.close(slave)
        for _ in range(200):
            if res.exists():
                break
            await asyncio.sleep(.05)
        d = json.loads(res.read_text())
        self.pids.append(d["pid"])
        return d["out"]

    def refused(self):
        return [json.loads(x).get("reason") for x in self.st.log_path.read_text().splitlines() if '"ctl_refused"' in x]

    async def test_darwin_detached_marked_processes_cannot_claim(self):
        """The M1 finding: every one of the 8 markers, detached, read through the kernel reader → refused as an Agent."""
        self.pair()
        from contextlib import nullcontext       # QA r1: on a real Mac the kernel reader itself (no /proc stand-in)
        with nullcontext() if sys.platform == "darwin" else mac(types.SimpleNamespace(args=procargs)):
            for marker in ctl_auth.AGENT_ENV:
                with self.subTest(marker):
                    out, = await self.outside([{"cmd": "claim"}], {marker: "1"})
                    self.assertEqual((out.get("error"), out.get("why")), ("claim_refused", "agent"))
                    out, = await self.outside([{"cmd": "claim"}], {marker: "1"}, tty=True)   # a real terminal does not help
                    self.assertEqual((out.get("error"), out.get("why")), ("claim_refused", "agent"))
            clean, = await self.outside([{"cmd": "claim"}])
            self.assertTrue(clean.get("ok"), clean)                  # the owner's clean terminal still claims
            clean, = await self.outside([{"cmd": "claim"}], tty=True)
            self.assertTrue(clean.get("ok"), clean)

    async def test_linux_detached_marked_processes_cannot_claim(self):
        self.pair()
        for marker in ctl_auth.AGENT_ENV:
            with self.subTest(marker):
                out, = await self.outside([{"cmd": "claim"}], {marker: "1"}, tty=True)
                self.assertEqual((out.get("error"), out.get("why")), ("claim_refused", "agent"))
        clean, = await self.outside([{"cmd": "claim"}], tty=True)
        self.assertTrue(clean.get("ok"), clean)

    @unittest.skipUnless(sys.platform.startswith("linux"), "prctl(PR_SET_DUMPABLE) is Linux")
    async def test_linux_non_dumpable_client_is_unreadable(self):
        """Security review r1 F2: on Linux a caller that makes itself non-dumpable hides /proc/<pid>/environ (EACCES);
        0.31.0 read that as "no marker" and let it claim. Real process, real /proc, no stand-in."""
        nodump = CLIENT.replace("sys.path.insert(0, sys.argv[1])",
                                "import ctypes; ctypes.CDLL(None, use_errno=True).prctl(4, 0, 0, 0, 0)\n"
                                "sys.path.insert(0, sys.argv[1])", 1)
        self.assertNotEqual(nodump, CLIENT)
        out, = await self.outside([{"cmd": "claim"}], {"CLAUDECODE": "1"}, client=nodump)
        self.assertTrue(out.get("ok"), out)                           # never paired: the exception
        self.pair()
        for env in ({"CLAUDECODE": "1"}, {}):
            out, = await self.outside([{"cmd": "claim"}], env, client=nodump)
            self.assertEqual((out.get("error"), out.get("why")), ("claim_refused", "unreadable"))
        self.assertEqual(self.refused().count("unreadable"), 2)

    async def test_unreadable_environment_is_an_agent_once_paired(self):
        unread = types.SimpleNamespace(args=lambda pid: None)
        with mac(unread):
            out, = await self.outside([{"cmd": "claim"}])
            self.assertTrue(out.get("ok"), out)                       # never paired: the owner is not locked out
            self.pair()
            out, = await self.outside([{"cmd": "claim"}])
            self.assertEqual((out.get("error"), out.get("why")), ("claim_refused", "unreadable"))
            # and a security change from such a process becomes the owner's card instead of applying
            self.host.ask = AsyncMock(return_value={"behavior": "deny"})
            raw = self.p.edit(self.p.read()[0], "agent.high_risk_warnings", True)
            out, = await self.outside([{"cmd": "config_apply", "raw": raw}])   # ctl_call claims first, is refused
            self.assertEqual(out.get("code"), "owner_approval", out)
        for _ in range(50):
            if self.host.ask.await_count:
                break
            await asyncio.sleep(.05)
        self.host.ask.assert_awaited_once()
        self.assertFalse(self.p.get(self.host.preferences, "agent.high_risk_warnings"))
        self.assertIn("unreadable", self.refused())


class Wording(unittest.TestCase):
    """Security review 1205: the two "turn isolation off" sentences say the real difference — with the fence off the
    Agent can read and write Agent J's own pairing and approval data (files outside the work folder it could reach
    either way). Same keys, no new interface element."""
    AJ = Path(__file__).resolve().parents[2]

    def test_card_effect_sentence(self):
        from agentj import serve
        zh, en = serve._CFG_EFFECT[("agent.isolation", False)]
        self.assertEqual(zh, "关掉后 Agent 能读写 Agent J 自己的配对与审批数据")
        self.assertEqual(en, "Off: the Agent can read and write Agent J's own pairing and approval data")
        self.assertNotIn("工作文件夹以外", zh)
        self.assertNotIn("outside", en)

    def test_passkey_confirmation_sentence(self):
        i18n = self.AJ / "web" / "i18n"
        want = {"web.zh.src.json": "包括读写 Agent J 自己的配对与审批数据", "web.zh.override.json": "包括读写 Agent J 自己的配对与审批数据",
                "web.zh.json": "包括读写 Agent J 自己的配对与审批数据",
                "web.en.json": "including reading and writing Agent J's own pairing and approval data"}
        for name, part in want.items():
            with self.subTest(name):
                self.assertIn(part, json.loads((i18n / name).read_text(encoding="utf-8"))["isolation.text.off"])
        built = (self.AJ / "web" / "public" / "i18n.js").read_text(encoding="utf-8")
        self.assertEqual(built.count("包括读写 Agent J 自己的配对与审批数据。\""), 1)


if __name__ == "__main__":
    unittest.main()
