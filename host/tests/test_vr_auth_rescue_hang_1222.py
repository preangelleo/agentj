"""vr-auth-rescue-hang-1222: 「重新登录 Claude Code」 turned for ever on a phone (two hosts, 12-22).

① With isolation on, the sign-in command starts (its folder is its own, never the hidden temp folder itself) — Claude
(both routes), Codex, Kimi, MCP. ② Whatever goes wrong at the start, and every stage that takes too long, ends the run on
the page with a reason; an ended run never touches a later one; a restart leaves nothing. ③ Both generations of Claude's
authorize link are recognised, a cut one is never handed over. ④ A switch that stopped at the sign-in is offered again.
⑤ A Codex account slot of any depth is removed; leftovers never keep the row, a remaining login does.
Only stand-in programs and made-up links; never a real login.
"""
import _hermetic  # noqa: F401
import asyncio
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from agentj import accounts, auth_rescue as ar, fence, login_flow, switch_harness
import _rescue_phone
import test_0311_codex_slot_fence as t311
import test_harness_accounts as t427
import test_p258_auth_rescue as t258
import test_p352_keys as t352

V43 = "Ab-_" * 10 + "xyz"
OLD = ("https://claude.com/cai/oauth/authorize?code=true&client_id=9d1c250a-0000-4000-8000-000000000000&response_type=code"
       "&redirect_uri=https%3A%2F%2Fplatform.claude.com%2Foauth%2Fcode%2Fcallback&scope=user%3Ainference"
       f"&code_challenge={V43}&code_challenge_method=S256&state={V43}")
SHORT = "https://claude.ai/oauth/authorize?A" + V43            # 78 characters: `claude setup-token` ≥ 2.1.336
SHORT_LOGIN = "https://claude.ai/oauth/authorize?a-" + V43     # 79: `claude auth login`


def osc8(url, text=None):
    return f"\x1b]8;id=x1;{url}\x07\x1b[94m{text or url}\x1b[39m\x1b]8;;\x07\r\n"


# ------------------------------------------------------------------ ③ links
class Links(unittest.TestCase):
    def find(self, raw, cols=1000):
        m = ar.ClaudeLink(cols).search(raw)
        return m and m.group(0)

    def test_both_generations(self):
        self.assertEqual((len(SHORT), len(SHORT_LOGIN)), (78, 79))
        for url in (OLD, SHORT, SHORT_LOGIN):
            with self.subTest(n=len(url)):
                self.assertTrue(ar.claude_url_ok(url))
                self.assertEqual(self.find("visit:\r\n" + url + "\r\nPaste code"), url)
                self.assertEqual(self.find(osc8(url)), url)

    def test_no_cut_link_is_ever_taken(self):
        cut = [OLD[:n] for n in range(20, OLD.index("&state=") + 8)] + [SHORT[:n] for n in range(20, 77)]
        for url in cut:
            self.assertFalse(ar.claude_url_ok(url), len(url))
            self.assertFalse(self.find(url + "\r\n"), len(url))
        self.assertFalse(ar.claude_url_ok(OLD[:80]))                 # what an 80-column screen leaves of an old link

    def test_a_link_still_being_read_is_not_taken(self):
        for n in range(1, len(SHORT) + 1):
            self.assertIsNone(self.find("visit: " + SHORT[:n]))      # nothing after it yet: may go on in the next read
        self.assertIsNone(self.find("\x1b]8;id=x1;" + OLD))

    def test_wrapped_text_uses_the_link_target(self):
        self.assertEqual(self.find(osc8(OLD, OLD[:80] + "\r\n" + OLD[80:]), cols=80), OLD)
        self.assertIsNone(self.find(OLD[:80] + "\r\n" + OLD[80:] + "\r\n", cols=80))
        full = OLD + "x" * (400 - len(OLD))                          # cut inside the last parameter: as long as the screen is wide
        self.assertIsNone(self.find(full + "\r\nrest\r\n", cols=400))

    def test_a_link_split_by_the_terminal_is_not_whole(self):
        cut = OLD[:-20]                                              # inside `state`: every parameter is there
        for raw in (cut + "\x1b[39m" + OLD[-20:] + "\r\n", cut + "\x1b[39m", cut + "\x1b[", cut + "\x1b]8;;\x07" + OLD[-20:]):
            self.assertIsNone(self.find("visit: " + raw), raw[-30:])
        for end in ("\x1b[39m\r\n", "\x1b[39m\x1b]8;;\x07 ", "\x1b[1B", "\x1b[0;1m\x1b[2K"):
            self.assertEqual(self.find("visit: " + OLD + end), OLD, end)

    def test_other_hosts_and_shapes(self):
        for url in (SHORT.replace("claude.ai", "claude.ai.example.com"), SHORT.replace("https", "http"), SHORT + "#x",
                    SHORT.replace("claude.ai", "user@claude.ai"), "https://example.com/?u=" + SHORT, SHORT + "/../x", None, 7,
                    OLD + "&redirect_uri=https%3A%2F%2Fexample.com",
                    OLD.replace("client_id=9d1c250a-0000-4000-8000-000000000000", "client_id=")):
            self.assertFalse(ar.claude_url_ok(url), url)


# ------------------------------------------------------------------ ① the fence
CLI = r'''#!{py}
import os, sys, time
with open({out!r}, "a") as f:
    f.write(" ".join(sys.argv[1:3]) + "|" + os.environ.get("AGENTJ_FENCED", "no") + "|" + os.getcwd() + "\n")
a = sys.argv[1:]
if a[:1] == ["mcp"]:
    print("open https://auth.example.com/authorize?x=1\r\n", flush=True); time.sleep(20)
elif a[:2] == ["login", "--device-auth"]:
    print("https://auth.openai.com/codex/device\nABCD-12345 (expires in 15 minutes)", flush=True); time.sleep(20)
elif a[:2] == ["login", "--region"]:
    sys.stdout.write("open https://auth.kimi.com/dev"); sys.stdout.flush(); time.sleep(.5)
    print("ice/authorize\nenter code: WXYZ-1234\nexpires in 600s", flush=True); time.sleep(20)
else:
    url = {url!r}
    sys.stdout.write("visit:\r\n" + url[:40]); sys.stdout.flush(); time.sleep(.5)
    sys.stdout.write(url[40:] + "\r\nPaste code here > "); sys.stdout.flush(); time.sleep(20)
'''

# says where it runs and whether it sees `{probe}` (a folder of the test in the real /tmp), then: MCP link | the ready screen
WHERE = r'''#!{py}
import os, sys, time
with open({out!r}, "a") as f:
    f.write("|".join((sys.argv[1] if sys.argv[1:] else "screen", os.environ.get("AGENTJ_FENCED", "no"), os.getcwd(),
                      str(os.path.exists({probe!r})))) + "\n")
print("open https://auth.example.com/authorize?x=1\r\n" if sys.argv[1:2] == ["mcp"] else "? for shortcuts\r\n", flush=True)
time.sleep(60)
'''


class Fenced(t311._Served):
    def setUp(self):
        super().setUp()
        self.out.parent.mkdir(exist_ok=True)
        p = mock.patch.object(tempfile, "tempdir", "/tmp")           # the two hosts' setting: TMPDIR unset
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("XDG_CACHE_HOME", None)

    def cli(self, kind, url=SHORT):
        exe = self.cargo / kind
        exe.write_text(CLI.format(py=os.path.realpath("/usr/bin/python3"), out=str(self.out), url=url))
        exe.chmod(0o755)
        fence.harden_path()
        p = mock.patch.object(ar, "binary", return_value=str(exe))
        p.start()
        self.addCleanup(p.stop)

    def ran(self):
        return [x.split("|") for x in self.out.read_text().splitlines()]

    def test_the_fence_still_refuses_the_whole_temp_folder(self):
        self.fenced()
        with self.assertRaisesRegex(OSError, "fence mount order"):
            fence.wrap(self.st, ["/bin/true"], "/tmp")

    def test_a_workdir_that_is_the_temp_folder(self):
        """vr-cloud-integ1-leftovers-1222: local-scope MCP and the screen check run in the owner's workdir. When that is /tmp
        itself they start there, at the same path, in the fence's own empty one: the real folder stays hidden."""
        self.fenced()
        beside = tempfile.TemporaryDirectory(prefix="aj-1222-", dir="/tmp")
        self.addCleanup(beside.cleanup)
        self.cli("claude")
        (self.cargo / "claude").write_text(WHERE.format(py=os.path.realpath("/usr/bin/python3"), out=str(self.out), probe=beside.name))
        for work in ("/tmp", "/var/tmp"):
            with self.subTest(work=work, what="mcp"):
                f = ar.McpFlow("srv", work)
                try:
                    self.assertEqual(f.start(), "https://auth.example.com/authorize?x=1")
                finally:
                    f.close()
                self.assertEqual(self.ran()[-1], ["mcp", "1", work, "False"])
            with self.subTest(work=work, what="screen"):
                got = ar.screen_check("claude", work)
                self.assertEqual((got["ready"], got["blocker"]), (True, None))
                self.assertEqual(self.ran()[-1], ["screen", "1", work, "False"])
        # a build machine's /tmp holds thousands of entries: not the size limit but the order check has to refuse here
        with self.assertRaisesRegex(OSError, "fence mount order"), mock.patch.dict(os.environ, HOME="/tmp"), \
                mock.patch.object(fence, "VIEW_MAX", 10 ** 6):
            fence.unfenced([str(self.cargo / "claude")], "/tmp")      # a HOME there would have to be shown whole

    def test_claude_gets_its_link(self):
        self.fenced()
        for route, url in (("setup_token", SHORT), ("login", OLD)):
            with self.subTest(route=route):
                self.cli("claude", url)
                f = ar.ClaudeFlow(route)
                try:
                    self.assertEqual(f.start(), url)
                    folder = f.cwd
                finally:
                    f.close()
                self.assertEqual(self.ran()[-1][1:], ["1", folder])          # fenced, in its own folder …
                self.assertNotIn(os.path.realpath(folder), ("/tmp", "/var/tmp"))
                self.assertFalse(os.path.exists(folder))                     # … which goes with the run

    def test_claude_without_isolation(self):
        self.cli("claude")
        with mock.patch.object(fence, "isolation_off", return_value=True):
            f = ar.ClaudeFlow("setup_token")
            try:
                self.assertEqual(f.start(), SHORT)
            finally:
                f.close()
        self.assertEqual(self.ran()[-1][1], "no")

    def test_codex_kimi_and_mcp_start(self):
        for off in (False, True):
            if not off:
                self.fenced()
            with self.subTest(off=off), mock.patch.object(fence, "isolation_off", return_value=off):
                self.cli("codex")
                f = ar.CodexFlow()
                self.assertEqual(f.start(), ("https://auth.openai.com/codex/device", "ABCD-12345", 900))
                f.close(restore=False)
                self.cli("kimi")
                f = ar.KimiFlow()
                self.assertEqual(f.start(), ("https://auth.kimi.com/device/authorize", "WXYZ-1234", 600))   # read in two halves
                f.close(restore=False)
                self.cli("claude")
                for cwd in ("/", str(self.home)):
                    f = ar.McpFlow("srv", cwd)
                    self.assertEqual(f.start(), "https://auth.example.com/authorize?x=1")
                    f.close()
                self.assertEqual({x[1] for x in self.ran()[-4:]}, {"no" if off else "1"})

    def test_a_link_that_stays_cut_is_refused_by_name(self):
        self.cli("claude", OLD[:80])
        with mock.patch.object(fence, "isolation_off", return_value=True), mock.patch.object(ar, "BAD_LINK_WAIT", .5):
            f = ar.ClaudeFlow("setup_token")
            with self.assertRaisesRegex(ar.RescueError, "^bad_link$"):
                f.start()
        self.assertIsNone(f.pty)


# ------------------------------------------------------------------ ② every run ends on the page
class Runs(t258.Base, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        t258.Base.setUp(self)
        self.st = t258.State()
        self.st.init(relay="ws://127.0.0.1:1")
        self.host = t258._Host(self.st, self.work)
        self.r = ar.Rescue(self.host)
        self.remote = _rescue_phone.pair(self, self.host)
        p = mock.patch("agentj.harness_setup.enabled", return_value=False)
        p.start()
        self.addCleanup(p.stop)

    async def run_out(self, secs=20):
        await asyncio.wait_for(asyncio.gather(*self.host.tasks, return_exceptions=True), secs)
        self.host.tasks.clear()

    def row(self, kind="claude"):
        return next(h for h in self.r.view()["harnesses"] if h["kind"] == kind)

    async def test_an_oserror_at_the_start_is_a_failure_with_a_reason(self):
        for kind, route, flow in (("claude", "setup_token", "Pty"), ("claude", "login", "Pty"), ("codex", "device", "CodexFlow.start"),
                                  ("kimi", "device", "KimiFlow.start")):
            with self.subTest(kind=kind, route=route):
                target = mock.patch.object(ar, "Pty", side_effect=OSError("fence mount order")) if flow == "Pty" else \
                    mock.patch.object(getattr(ar, flow.split(".")[0]), "start", side_effect=OSError("fence mount order"))
                with target:
                    self.assertTrue((await self.r.start(kind, route, remote=self.remote))["ok"])
                    await self.run_out()
                v = self.r.view()
                self.assertEqual((v["flow"]["stage"], v["flow"]["why"]), ("failed", ar.WHY["zh"]["start_failed"]))
                last = self.row(kind)["last"]
                self.assertEqual((last["result"], last["why"], last["route"]), ("failed", "start_failed", route))
                self.assertFalse(self.r._busy())                    # 「重试」 starts at once
        self.assertNotIn("fence mount order", self.st.log_path.read_text())

    async def test_any_other_error_ends_the_run_too(self):
        with mock.patch.object(self.r, "_codex", side_effect=None) as codex:
            async def broken():
                self.r.flow.update(stage="verifying")
                raise ValueError("secret text")
            codex.side_effect = broken
            await self.r.start("codex", "device", remote=self.remote)
            await self.run_out()
        self.assertEqual((self.r.flow["stage"], self.r.last["codex"]["why"]), ("failed", "internal"))
        self.assertNotIn("secret text", self.st.log_path.read_text())

    async def test_an_error_after_the_login_was_saved_says_so(self):
        """vr-cloud-integ1-leftovers-1222: the login is in place; only the check (or the card's receipt) broke."""
        def said(kind):
            last = self.row(kind)["last"]
            self.assertEqual((self.r.flow["stage"], last["result"], last["why"]), ("failed", "partial", "verify_error"))
            self.assertEqual(self.r.view()["flow"]["why"], ar.WHY["zh"]["verify_error"])
            self.assertFalse(self.r._busy())

        with self.subTest(at="check"), mock.patch.object(ar.CodexFlow, "wait", return_value="ok"), \
                mock.patch.object(ar.CodexFlow, "start", return_value=("https://auth.openai.com/codex/device", "AAAA-11111", 900)), \
                mock.patch.object(ar, "health_check", side_effect=OSError("fence mount order")):
            await self.r.start("codex", "device", remote=self.remote)
            await self.run_out()
            said("codex")

        async def request(card):
            got = await asyncio.to_thread(card["sink"], bytearray(b"code"))
            self.assertEqual(got["result"], "saved")
            raise OSError("no receipt")

        def store(tok, outcome):
            outcome["ok"] = True
            return {"result": "saved", "receipt": {}}
        self.host.elevate = mock.Mock(request=request)
        for route in ("login", "setup_token", "paste"):
            with self.subTest(at="receipt", route=route), mock.patch.object(ar.ClaudeFlow, "start", return_value=SHORT), \
                    mock.patch.object(ar.ClaudeFlow, "submit", return_value=None), mock.patch.object(self.r, "_store_token", store):
                self.r.last.clear()
                await self.r.start("claude", route, remote=self.remote)
                await self.run_out()
                said("claude")

        with self.subTest(at="press"), mock.patch.object(self.r, "_confirm", mock.AsyncMock(return_value=True)), \
                mock.patch.object(ar, "screen_check", side_effect=OSError("fence mount order")):
            self.r.last.clear()
            self.assertTrue((await self.r.press("codex", "approval"))["ok"])       # its login was saved by the run before
            await self.run_out()
            said("codex")

    async def test_an_error_before_the_login_was_saved_is_a_failure(self):
        async def request(_card):
            raise OSError("no card")
        self.host.elevate = mock.Mock(request=request)
        for route in ("login", "paste"):
            with self.subTest(route=route), mock.patch.object(ar.ClaudeFlow, "start", return_value=SHORT):
                await self.r.start("claude", route, remote=self.remote)
                await self.run_out()
                self.assertEqual((self.row()["last"]["result"], self.row()["last"]["why"]), ("failed", "internal"))

    async def test_a_start_that_never_answers_ends_and_never_touches_the_next_run(self):
        go, closed = threading.Event(), []

        def hang(flow):
            go.wait(15)
            return SHORT
        with mock.patch.dict(ar.STAGE_LIMIT, starting=.4), mock.patch.object(ar.ClaudeFlow, "start", hang), \
                mock.patch.object(ar.ClaudeFlow, "close", lambda f: closed.append(f)):
            await self.r.start("claude", "setup_token", remote=self.remote)
            t0 = time.monotonic()
            while self.r.flow["stage"] != "failed" and time.monotonic() - t0 < 5:
                await asyncio.sleep(.02)
            self.assertEqual(self.r.last["claude"]["why"], "start_timeout")
            old, self.host.tasks = self.host.tasks, []
            with mock.patch.object(ar.CodexFlow, "start", side_effect=ar.RescueError("no_code")):
                self.assertTrue((await self.r.start("codex", "device", remote=self.remote))["ok"])
                await self.run_out()
            now = dict(self.r.flow)
            go.set()                                                # the first command answers after all
            await asyncio.wait_for(asyncio.gather(*old), 5)
        self.assertEqual(self.r.flow, now)
        self.assertEqual((now["kind"], now["stage"]), ("codex", "failed"))
        self.assertTrue(closed)                                     # its program is ended, its link is shown to nobody
        self.assertNotIn(SHORT, str(self.r.view()))

    async def test_a_check_that_never_ends(self):
        for saved, result, why in ((False, "failed", "timeout"), (True, "partial", "verify_timeout")):
            async def stuck():
                self.r._step(stage="verifying", saved=saved)
                await asyncio.sleep(3)
                self.r._end("codex", "recovered")                   # late: the page already said it failed
            with self.subTest(saved=saved), mock.patch.dict(ar.STAGE_LIMIT, starting=.4, verifying=.4), \
                    mock.patch.object(self.r, "_codex", stuck):
                await self.r.start("codex", "device", remote=self.remote)
                await self.run_out()
                self.assertEqual((self.r.flow["stage"], self.r.last["codex"]["result"], self.r.last["codex"]["why"]),
                                 ("failed", result, why))

    async def test_cancel_then_start_again_at_once(self):
        go = threading.Event()

        def slow(flow):
            go.wait(10)
            return "https://auth.openai.com/codex/device", "OLD1-11111", 900
        closed = []
        with mock.patch.object(ar.CodexFlow, "start", slow), \
                mock.patch.object(ar.CodexFlow, "close", lambda f, restore, keep=False: closed.append(restore)):
            await self.r.start("codex", "device", remote=self.remote)
            await asyncio.sleep(.05)
            await self.r.cancel_flow()
            old, self.host.tasks = self.host.tasks, []
            hold = asyncio.Event()

            async def second():
                await hold.wait()
            with mock.patch.object(self.r, "_claude_pty", second):
                self.assertTrue((await self.r.start("claude", "setup_token", remote=self.remote))["ok"])
            go.set()
            await asyncio.wait_for(asyncio.gather(*old), 5)
            self.assertEqual((self.r.flow["kind"], self.r.flow["stage"], self.r.flow.get("code")), ("claude", "starting", None))
            self.assertEqual(closed, [True])
            hold.set()
            await self.run_out()

    async def test_a_cancelled_run_gives_up_its_card_and_stores_nothing(self):
        """Review 1: the code card of a cancelled 「添加账号」 must not put its token into the login in use."""
        from agentj import provenance
        cards, gone = [], []

        async def request(card):
            cards.append((card, provenance._PAIRED_REQUEST.get()[1]))
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                gone.append(card["name"])
                raise
        self.host.elevate = mock.Mock(request=request)
        for route, name in (("setup_token", "CLAUDE_AUTH_CODE"), ("paste", "CLAUDE_CODE_OAUTH_TOKEN")):
            with self.subTest(route=route), mock.patch.object(ar.ClaudeFlow, "start", lambda f: SHORT), \
                    mock.patch.object(ar.ClaudeFlow, "close") as close:
                self.assertTrue((await self.r.start("claude", route, remote=self.remote))["ok"])
                while not cards:
                    await asyncio.sleep(.01)
                card, live = cards.pop()
                self.assertTrue(live())
                await self.r.cancel_flow()
                self.assertEqual((live(), gone), (False, [name]))    # the card is gone by the time the page says 「已取消」
                old, self.host.tasks = self.host.tasks, []
                hold = asyncio.Event()
                with mock.patch.object(self.r, "_codex", hold.wait):
                    self.assertTrue((await self.r.start("codex", "device", remote=self.remote))["ok"])
                await asyncio.wait_for(asyncio.gather(*old), 5)
                self.assertEqual((gone.pop(), self.r.flow["kind"], self.r.flow["stage"], self.r.flow.get("saved")),
                                 (name, "codex", "starting", None))
                self.assertEqual(close.called, route != "paste")     # its program is ended
                hold.set()
                await self.run_out()
                self.r.flow = None

    async def test_a_cancelled_codex_run_never_undoes_the_next_one(self):
        """Review 2: the first run waited up to 45 s for a code, then put the old auth.json over the new login."""
        home = self.tmp / "codex-home-1222"
        home.mkdir()
        auth = home / "auth.json"
        auth.write_text("old")
        exe = self.tmp / "codex-stand-in"
        exe.write_text("#!/bin/sh\n: > \"$CODEX_HOME/auth.json\"\nsleep 30\n")   # clears the file, prints no code
        exe.chmod(0o755)
        with mock.patch.dict(os.environ, CODEX_HOME=str(home)), mock.patch.object(ar, "binary", return_value=str(exe)), \
                mock.patch.object(fence, "unfenced", lambda argv, *a, **k: argv):
            await self.r.start("codex", "device", remote=self.remote)
            t0 = time.monotonic()
            while auth.read_text() and time.monotonic() - t0 < 5:
                await asyncio.sleep(.02)
            await self.r.cancel_flow()

            def second(flow):
                self.assertEqual(auth.read_text(), "old")            # the first run has put it back already
                return "https://auth.openai.com/codex/device", "NEW1-11111", 900

            def signed_in(flow, cancel):
                auth.write_text("new")
                return "ok"
            with mock.patch.object(ar.CodexFlow, "start", second), mock.patch.object(ar.CodexFlow, "wait", signed_in), \
                    mock.patch.object(ar, "health_check", return_value={"ok": True}), mock.patch.object(accounts, "on_codex_rescue"), \
                    mock.patch.object(self.r, "recover", mock.AsyncMock()) as done:
                self.assertTrue((await self.r.start("codex", "device", remote=self.remote))["ok"])
                await self.run_out()
            done.assert_awaited_once_with("codex")
        self.assertLess(time.monotonic() - t0, 12)
        self.assertEqual(auth.read_text(), "new")

    async def test_an_older_codex_check_leaves_the_newer_login_alone(self):
        run, flow = threading.Event(), mock.Mock()
        flow.start.return_value, flow.wait.return_value = ("https://auth.openai.com/codex/device", "AAAA-11111", 900), "ok"

        def check(_kind):
            self.r._codex_run = object()                             # a newer sign-in began while this check ran
            return {"ok": False, "cls": "login"}
        self.r.flow, self.r.cancel = {"kind": "codex", "route": "device", "stage": "starting"}, run
        with mock.patch.object(ar, "CodexFlow", return_value=flow), mock.patch.object(ar, "health_check", check):
            await self.r._codex()
        flow.restore.assert_not_called()

    async def test_a_press_confirmed_during_a_sign_in_keeps_that_runs_cancel(self):
        """Review 3."""
        async def confirm(kind, **k):
            self.r.flow = {"kind": "claude", "route": "setup_token", "stage": "url"}
            return True
        mine = self.r.cancel
        with mock.patch.object(self.r, "_confirm", confirm), mock.patch.object(ar, "confirm_keys", return_value=("x",)):
            self.assertEqual(await self.r.press("codex", "trust"), {"ok": False, "why": "busy"})
        self.assertIs(self.r.cancel, mine)

    async def test_the_chat_sheet_cancelled_during_the_code_check_stores_nothing(self):
        flow = login_flow.Login(self.r)
        flow.active = {"device": "d", "agent": "claude", "r": "r", "cancel": threading.Event(), "code": None, "shown": {},
                       "deadline": time.monotonic() + 60, "bound_live": None}
        self.r.flow, token = {"kind": "claude", "stage": "starting"}, bytearray(b"stand-in")

        def submit(_flow, _code):
            flow.active["cancel"].set()
            return token
        with mock.patch.object(login_flow, "_plan_claude", return_value={"route": "setup_token", "where": "owned", "ctx": {}}), \
                mock.patch.object(ar.ClaudeFlow, "start", lambda f: SHORT), mock.patch.object(ar.ClaudeFlow, "submit", submit), \
                mock.patch.object(flow, "_send", mock.AsyncMock()), mock.patch.object(flow, "_wait_code", mock.AsyncMock(return_value="c")), \
                mock.patch.object(self.r, "_store_token") as store:
            self.assertEqual(await flow._claude(), {"ok": False, "why": "cancelled"})
        store.assert_not_called()
        self.assertEqual(token, bytes(8))
        # … and while the new token is being checked: nothing is written either
        flow.active["cancel"], good = threading.Event(), bytearray(b"sk-ant-oat01-" + b"A" * 60)

        def check(_tok):
            flow.active["cancel"].set()
            return True
        with mock.patch.object(login_flow, "_plan_claude", return_value={"route": "setup_token", "where": "owned", "ctx": {}}), \
                mock.patch.object(ar.ClaudeFlow, "start", lambda f: SHORT), mock.patch.object(ar.ClaudeFlow, "submit", lambda f, c: good), \
                mock.patch.object(flow, "_send", mock.AsyncMock()), mock.patch.object(flow, "_wait_code", mock.AsyncMock(return_value="c")), \
                mock.patch.object(ar, "live_claude", check), mock.patch("agentj.elevate.write_secret") as write:
            self.assertEqual(await flow._claude(), {"ok": False, "why": "cancelled"})
        write.assert_not_called()
        self.assertEqual(good, bytes(len(good)))

    async def test_the_chat_sheet_waiting_for_an_older_codex_run_can_be_cancelled(self):
        flow = login_flow.Login(self.r)
        flow.active = {"device": "d", "agent": "codex", "r": "r", "cancel": threading.Event(), "code": None, "shown": {},
                       "deadline": time.monotonic() + 60, "bound_live": None}
        async with self.r._codex_lock:                               # an older run whose program will not end
            with mock.patch.object(ar.CodexFlow, "start") as start:
                run = asyncio.ensure_future(flow._codex())
                await asyncio.sleep(.05)
                self.assertFalse(run.done())
                flow.active["cancel"].set()
                self.assertEqual(await asyncio.wait_for(run, 3), {"ok": False, "why": "cancelled"})
            start.assert_not_called()

    async def test_nothing_is_left_after_a_service_restart(self):
        self.r.flow = {"kind": "claude", "route": "setup_token", "stage": "starting", "_remote": self.remote}
        fresh = ar.Rescue(self.host)
        self.assertIsNone(fresh.view()["flow"])
        self.assertFalse(fresh._busy() or fresh.needs_dot())

    def test_every_new_reason_has_words(self):
        for why in ("start_failed", "start_timeout", "bad_link", "verify_timeout", "verify_error", "internal"):
            self.assertNotEqual(ar.WHY["zh"][why], ar.WHY["en"][why])

    async def test_the_chat_sheet_gets_the_same_reason(self):
        flow = login_flow.Login(self.r)
        flow.active = {"device": "d", "agent": "claude", "r": "r", "cancel": threading.Event(), "code": None, "shown": {},
                       "deadline": time.monotonic() + 60, "bound_live": None}
        with mock.patch.object(login_flow, "_plan_claude", return_value={"route": "setup_token", "where": "owned", "ctx": {}}), \
                mock.patch.object(ar, "Pty", side_effect=OSError("fence mount order")):
            self.assertEqual(await flow._claude(), {"ok": False, "why": "start_failed"})
        flow.active["agent"] = "codex"
        with mock.patch.object(ar.CodexFlow, "start", side_effect=OSError("x")):
            self.assertEqual(await flow._codex(), {"ok": False, "why": "start_failed"})

    # ------------------------------------------------------------------ ④ go on with the switch
    async def test_the_switch_that_stopped_at_the_sign_in_is_offered_again(self):
        class Agent(t258._Agent):
            kind = "codex"
        self.host.agent = Agent()
        now = int(time.time())
        base = {"status": "failed", "target": "claude", "from": "codex", "reason": "auth", "at": now - 60}

        def offered(rec, last=None):
            self.r.last = {"claude": last or {"result": "recovered", "at": now}}
            with mock.patch.object(switch_harness, "read_receipt", return_value=rec):
                return self.r.view().get("resume_switch")
        for rec in (base, {**base, "reason": "not_logged_in", "status": "rolled_back"}, {**base, "reason": "call_failed", "err": "auth"}):
            self.assertEqual(offered(rec), "claude", rec)
        for rec in (None, {**base, "status": "ok"}, {**base, "reason": "network"}, {**base, "at": now - 3 * 3600},
                    {**base, "target": "codex"}, {**base, "target": 7}, {**base, "at": now + 600}):
            self.assertIsNone(offered(rec), rec)
        self.assertIsNone(offered(base, {"result": "failed", "at": now}))
        self.assertIsNone(offered(base, {"result": "recovered", "at": now - 900}))     # signed in before that switch failed

    async def test_the_result_notice_says_how_to_go_on(self):
        class Agent(t258._Agent):
            kind = "codex"
        self.host.agent = Agent()
        rec = {"status": "failed", "target": "claude", "from": "codex", "reason": "auth", "at": time.time() - 5}
        os.environ["FAKE258_SCREENS"] = "ready"
        with mock.patch.object(switch_harness, "read_receipt", return_value=rec), \
                mock.patch("agentj.harness.probe", return_value={"harnesses": [{"name": "claude", "callable": True}]}):
            self.assertEqual(await self.r.recover("claude"), {"ok": True})
        self.assertIn("切换到 Claude Code", self.host.notices[-1])


class RealCard(t352.Base):
    """Review 1 on the real Elevator: a cancelled run's card is ended there, so a late code and its write are refused."""

    def test_cancel_ends_the_card_before_it_answers(self):
        async def go():
            self.host.push_notify = lambda *_: None
            r = self.host.auth_rescue
            r.flow = {"kind": "claude", "route": "paste", "stage": "starting", "_remote": self.s}
            r.cancel = threading.Event()
            run = asyncio.ensure_future(r._guarded(r._claude_paste(), "claude"))
            try:
                for _ in range(300):
                    if self.host.elevate.cards:
                        break
                    await asyncio.sleep(.01)
                (card,) = self.host.elevate.cards.values()
                self.assertEqual((card["name"], card["review_adapter"].terminal), ("CLAUDE_CODE_OAUTH_TOKEN", False))
                await r.cancel_flow()
                self.assertFalse(self.host.elevate.cards)
                self.assertTrue(card["review_adapter"].terminal)
                self.assertFalse(self.host.elevate._source_allows(card))
                await asyncio.wait_for(run, 5)
                self.assertEqual((r.flow["stage"], r.last["claude"]["why"]), ("failed", "cancelled"))
            finally:
                self.host.elevate.cancel_all("stopped")
        asyncio.run(go())


# ------------------------------------------------------------------ ⑤ removing an account
class Removal(t427.Base):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / "st"
        self.root.mkdir(exist_ok=True)
        with accounts._locked(self.root):
            d = accounts.load(self.root)
            iid = "0a1b2c3d"
            d["harness"]["codex"]["items"] = [{"id": iid, "name": "备用", "method": "device", "added": 1, "last_quota": None}]
            accounts._save(self.root, d)
        self.slot = self.root / "accounts" / "codex" / iid
        self.slot.mkdir(parents=True)
        (self.slot / "auth.json").write_text("{}")

    def names(self):
        return [i["name"] for i in accounts.load(self.root)["harness"]["codex"]["items"]]

    def deep(self, n):
        fd = os.open(self.slot, os.O_RDONLY)
        for i in range(n):
            os.mkdir(f"d{i}", dir_fd=fd)
            nfd = os.open(f"d{i}", os.O_RDONLY, dir_fd=fd)
            os.close(os.open("f", os.O_CREAT | os.O_WRONLY, 0o600, dir_fd=nfd))
            os.close(fd)
            fd = nfd
        os.close(fd)

    def test_any_depth(self):
        for n in (12, 3000):                                         # 3000: deeper than the open-file limit and PATH_MAX
            with self.subTest(n=n):
                self.setUp() if not self.slot.exists() else None
                self.deep(n)
                self.assertEqual(accounts.remove_sync(self.root, "codex", "备用"), {"ok": True, "id": "0a1b2c3d", "name": "备用"})
                self.assertFalse(self.slot.exists())
                self.assertEqual(self.names(), [])

    def test_links_are_removed_not_followed(self):
        outside = self.tmp / "outside"
        (outside / "sub").mkdir(parents=True)
        (outside / "sub" / "keep").write_text("mine")
        self.deep(12)
        (self.slot / "d0" / "dir").symlink_to(outside)
        (self.slot / "d0" / "d1" / "file").symlink_to(outside / "sub" / "keep")
        (self.slot / "plugins").symlink_to(outside / "sub")
        self.assertTrue(accounts.remove_sync(self.root, "codex", "备用")["ok"])
        self.assertFalse(self.slot.exists())
        self.assertEqual((outside / "sub" / "keep").read_text(), "mine")

    def test_a_slot_that_is_a_link(self):
        import shutil
        outside = self.tmp / "outside"
        shutil.move(self.slot, outside)
        self.slot.symlink_to(outside)
        self.assertTrue(accounts.remove_sync(self.root, "codex", "备用")["ok"])
        self.assertFalse(os.path.lexists(self.slot))
        self.assertTrue((outside / "auth.json").exists())

    def test_read_only_cache_folders(self):
        self.deep(4)
        for p in (self.slot / "d0" / "d1", self.slot / "d0"):
            p.chmod(0o500)
        self.assertNotIn("leftover", accounts.remove_sync(self.root, "codex", "备用"))
        self.assertFalse(self.slot.exists())

    def test_leftovers_never_keep_the_row(self):
        self.deep(3)
        with mock.patch.object(accounts, "_drop_at", return_value=False):
            res = accounts.remove_sync(self.root, "codex", "备用")
        self.assertEqual((res["ok"], res["leftover"], self.names()), (True, True, []))
        self.assertFalse((self.slot / "auth.json").exists())         # the login went first

    def test_a_login_that_stays_keeps_the_row(self):
        real = accounts._unlink_at

        def refuse(fd, name):
            if name == "auth.json":
                raise PermissionError(name)
            real(fd, name)
        with mock.patch.object(accounts, "_unlink_at", refuse), mock.patch.object(accounts, "_drop_at", return_value=False):
            self.assertEqual(accounts.remove_sync(self.root, "codex", "备用"), {"ok": False, "why": "io"})
        self.assertEqual(self.names(), ["备用"])

    def test_a_copy_of_the_login_counts_as_a_login(self):
        """Review 5: 「登录文件已删」 is only said when no login-like name is left."""
        for name in ("auth.json.bak", ".credentials.json", "secrets", ".auth-x1"):
            self.assertTrue(accounts._is_cred(name), name)
        for name in ("plugins", "config.toml", ".rm-0a", "log"):
            self.assertFalse(accounts._is_cred(name), name)

    def test_a_new_account_that_cannot_be_registered_leaves_no_login(self):
        """Review 4."""
        iid, slot = accounts.new_codex_slot(self.root)
        (slot / "auth.json").write_text("{}")
        with mock.patch.object(accounts, "_save", side_effect=OSError("disk full")), self.assertRaises(OSError):
            accounts.commit_codex(self.root, iid, "第二个")
        self.assertFalse(slot.exists())
        self.assertEqual(self.names(), ["备用"])

    def test_an_empty_shell_left_by_an_older_version_can_go(self):
        (self.slot / "auth.json").unlink()
        self.deep(12)
        self.assertTrue(accounts.remove_sync(self.root, "codex", "备用")["ok"])
        self.assertEqual(self.names(), [])


if __name__ == "__main__":
    unittest.main()
