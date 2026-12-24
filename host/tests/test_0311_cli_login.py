"""ADR-0311-cli-login: supply a synthetic Douyin 1.0.6 envelope, never a vendor process."""
import _hermetic  # noqa: F401
import argparse
import asyncio
import builtins
from contextlib import ExitStack, nullcontext, redirect_stdout
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import math
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from urllib.parse import quote, urlencode

import segno

from agentj import application_ingress, automation_grant, browser, browser_login, browser_sites, elevate, login_cli, provenance
from agentj.state import State
from agentj.serve import Host, Session

SITE = "douyin-open-cli"
CODE = "a0123456789b0123456789c012345678"
OUTER = "https://api.amemv.com/ucenter_web/app/aweme/scan_login/index/douyin_scan_code_login/cn/app/index.html"
INNER = "https://api.amemv.com/passport/open/scan_user_code/?user_code=" + CODE
QUERY = dict(_pia_="1", hide_nav_bar="1", loader_name="forest", qr_source_aid="1090048")
DIGEST = hashlib.sha256(CODE.encode("ascii")).digest()


def url(inner=INNER, **query):
    return OUTER + "?" + urlencode({**QUERY, **query, "verification_uri": inner})


def envelope(*, seconds=600, **data):
    expiry = datetime.now(timezone.utc) + timedelta(seconds=seconds)
    return json.dumps({"ok": True, "data": {"status": "pending", "expires_at": expiry.isoformat(),
                                           "verification_url": url(), **data}})


class ChallengeTests(unittest.TestCase):
    def test_real_shape_is_rebuilt(self):
        real_shape = OUTER + "?" + urlencode({"verification_uri": INNER, **QUERY})
        self.assertNotEqual(real_shape, url())
        rebuilt, _, digest = login_cli.challenge(envelope(verification_url=real_shape), datetime.now(timezone.utc))
        self.assertEqual((rebuilt, digest), (url(), DIGEST))

    def test_hostile_urls_are_rejected(self):
        valid = url()
        variants = {
            "dot path": valid.replace("/app/index.html", "/app/%2e%2e/app/index.html"),
            "escaped path": valid.replace("index.html", "%69ndex.html"),
            "extra param": valid + "&redirect=elsewhere",
            "duplicate param": valid + "&_pia_=1",
            "duplicate inner": valid.replace("_pia_=1", "verification_uri=" + quote(INNER, safe="")),
            "wrong value": url(_pia_="2"),
            "fragment": valid + "#",
            "userinfo": valid.replace("://", "://owner@"),
            "port": valid.replace("api.amemv.com/", "api.amemv.com:443/", 1),
            "uppercase code": url(INNER.replace(CODE, CODE.upper())),
            "longer code": url(INNER + "0"),
            "shorter code": url(INNER[:-1]),
            "elsewhere": url(INNER.replace("api.amemv.com", "example.invalid")),
            "inner fragment": url(INNER + "#"),
            "inner userinfo": url(INNER.replace("://", "://owner@")),
            "inner port": url(INNER.replace("api.amemv.com/", "api.amemv.com:443/")),
            "inner extra param": url(INNER + "&elsewhere=1"),
            "inner duplicate param": url(INNER + "&user_code=" + CODE),
            "non ASCII": valid.replace("forest", "森林"),
            "encoded Unicode": url(loader_name="森林"),
            "nested double encoding": url(quote(INNER, safe="")),
            "encoded inner code": url(INNER.replace(CODE, "%61" + CODE[1:])),
            "trailing newline": valid + "\n",
            "too long": valid + ("z" * 2048),
        }
        for name, candidate in variants.items():
            with self.subTest(name=name), self.assertRaisesRegex(login_cli.ChallengeError, "^bad_qr_url$"):
                login_cli.challenge(envelope(verification_url=candidate), datetime.now(timezone.utc))

    def test_envelope_shape_and_byte_cap(self):
        raw = envelope()
        exact = raw.ljust(login_cli.MAX_INPUT)
        self.assertEqual(login_cli.parse_envelope(exact)["status"], "pending")
        for invalid in ("{", "[]", '{"data": null}', raw.replace("true", "NaN"), exact + " ",
                        json.dumps({"data": {}, "ignored": "雪" * 22000}, ensure_ascii=False)):
            with self.subTest(size=len(invalid)), self.assertRaisesRegex(login_cli.ChallengeError, "^bad_input$"):
                login_cli.parse_envelope(invalid)

    def test_status_must_be_pending(self):
        for status in ("success", "done", "already", True, None, [], "Pending"):
            with self.subTest(status=status), self.assertRaisesRegex(login_cli.ChallengeError, "^not_pending$"):
                login_cli.parse_envelope(envelope(status=status, logged_in=True))

    def test_bilingual_copy_asks_for_owner_intent_and_permission_review(self):
        instructions = login_cli.SITES[SITE]["copy"]
        self.assertIn("只在你刚让 Agent 登录抖音时才扫", instructions["zh"]["warning"])
        self.assertIn("看清再同意", instructions["zh"]["kicker"])
        self.assertIn("全部默认权限", instructions["zh"]["consent"])
        self.assertIn("授权管理", instructions["zh"]["consent"])
        self.assertIn("Only scan if you just asked your Agent", instructions["en"]["warning"])
        self.assertIn("Review the permissions shown in Douyin before approving", instructions["en"]["kicker"])
        self.assertIn("every default scope", instructions["en"]["consent"])
        self.assertIn("Authorization management", instructions["en"]["consent"])
        self.assertIn("Agent J 无法核实这次授权给的是哪台电脑，扫码可能会授权给另一台电脑。", instructions["zh"]["warning"])
        self.assertIn("Agent J cannot verify which computer gets access. Scanning could authorize another computer.", instructions["en"]["warning"])
        self.assertIn("关闭卡片不会撤销抖音的扫码请求。", instructions["zh"]["consent"])
        self.assertIn("Closing the card does not revoke the code at Douyin.", instructions["en"]["consent"])
        for copy in instructions.values():
            self.assertTrue(all(0 < len(value) <= 240 for value in copy.values()))
        self.assertNotIn("这台", instructions["zh"]["kicker"])
        self.assertNotIn("this computer", instructions["en"]["kicker"])

    def test_owner_refusal_points_to_vendor_terminal_login(self):
        message = browser.CLI_LOGIN_MSG["not_owner_turn"]
        self.assertIn("只有主人在手机或主人渠道里发起的对话才能弹抖音登录卡；"
                      "主人在电脑前可以直接在终端运行 douyin-open-cli auth login 扫码。", message)
        self.assertIn("owner channel", message)
        self.assertIn("douyin-open-cli auth login in a terminal", message)

    def test_expiry_requires_offset_and_is_within_15_minutes(self):
        now = datetime(2026, 12, 4, 10, tzinfo=timezone.utc)
        def read(expiry):
            return login_cli.challenge(envelope(expires_at=expiry), now)
        self.assertEqual(read("2026-12-04T19:15:00+09:00"), (url(), 900.0, DIGEST))
        self.assertEqual(read("2026-12-04T10:00:01Z"), (url(), 1.0, DIGEST))
        for expiry in ("2026-12-04T10:00:00Z", "2026-12-04T09:59:59Z", "2026-12-04T10:15:01Z",
                       "2026-12-04T10:00:01", "2026-12-04T19:00:01+08:60", "2026-02-30T10:00:01Z", None):
            with self.subTest(expiry=expiry), self.assertRaisesRegex(login_cli.ChallengeError, "^bad_expiry$"):
                read(expiry)


class PhoneHost:
    channel = "channel"
    lang = "en"
    telegram = agent = None

    def __init__(self, st):
        self.st = st
        self.kp = SimpleNamespace(pub=b"h" * 32)
        self.hist = SimpleNamespace(epoch=1)
        self.sessions = {}
        self.sent = []
        self.received = asyncio.Event()
        self.stopping = asyncio.Event()
        self.elevate = elevate.Elevator(self)

    def add_phone(self, pub, key=None, live=True, cli=True):
        device = self.st.add_device(pub, "Phone", key) if live else "unpaired"
        cid = len(self.sessions) + 1
        phone = Session(cid, state="ready", device=device, pub=pub, sign_pub=key, login_qr_cli=cli)
        self.sessions[cid] = phone
        return phone

    def stopped(self):
        return False

    def _agent_pids(self):
        return []

    def _approvers(self):
        return [d for d in self.st.devices() if self.st.sign_key(d)]

    def _paired_live(self, phone):
        return self.sessions.get(phone.cid) is phone and self.st.is_allowed(phone.pub)

    def push_notify(self, _kind):
        pass

    async def _send_ready(self, make):
        for phone in self.sessions.values():
            if (msg := make(phone)) is not None:
                await self.send_app(phone, msg)

    async def send_app(self, phone, msg):
        if msg["t"] == "login_qr" and not self.elevate.login.claim_delivery(phone, msg):
            return False
        self.sent.append((phone.device, msg))
        if msg["t"] == "login_qr":
            self.received.set()
        return True


class CardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory(prefix="dyl-"))
        self.st = State(Path(tmp) / "s")
        self.st.root.mkdir(mode=0o700)
        self.host = PhoneHost(self.st)
        self.phone = self.host.add_phone(b"p" * 32, b"s" * 32)
        self.host.agent = SimpleNamespace(cur_send=SimpleNamespace(source=provenance.phone()))
        self.login = self.host.elevate.login
        self.tmp = Path(tmp)
        self.owner_facts = self.enterContext(patch.object(automation_grant, "owner_facts", return_value=(False, False)))

    async def asyncTearDown(self):
        self.login.end_all("gone")
        await asyncio.sleep(0)

    async def start_socket(self):
        self.enterContext(patch.dict(os.environ))
        # Fixture for the transport proof, using the real live-frame check in the gate.
        self.enterContext(patch.object(application_ingress, "native",
                                      side_effect=lambda host, writer, frame, *_: self.ingress(writer, frame)))
        await self.host.elevate.start()
        self.addAsyncCleanup(self.host.elevate.stop)

    def ingress(self, writer=None, frame=None, *, kind="paired"):
        return application_ingress._enter(self.host, writer, frame, lambda: self.host._paired_live(self.phone), kind)

    async def ask(self, raw=None, *, kind="paired"):
        req = {"t": "browser_login", "site": SITE, "qr_stdin": envelope() if raw is None else raw}
        with self.ingress(kind=kind) if kind else nullcontext():
            return await self.login.request_from_agent(req, os.getpid())

    def card(self):
        return next(msg for _, msg in self.host.sent if msg["t"] == "login_qr")

    def tap(self, kind="check", phone=None, **overrides):
        card = self.card()
        return self.login.on_phone(phone or self.phone, {"t": "login_qr_" + kind, "id": card["id"],
                                                          "n": card["n"], **overrides})

    def audit(self):
        return [json.loads(line) for line in (browser.bdir(self.st) / "login.log").read_text().splitlines()]

    async def command_with_stdin(self, stdin, *options):
        parser = argparse.ArgumentParser()
        browser.add_parser(parser.add_subparsers())
        args = parser.parse_args(["browser", "login", SITE, *options, "--json"])
        output = io.StringIO()
        with patch.object(browser, "State", return_value=self.st), patch("sys.stdin", stdin), redirect_stdout(output):
            rc = await asyncio.to_thread(browser.cmd, args)
        return rc, json.loads(output.getvalue())

    async def command(self, raw, *options):
        with tempfile.TemporaryFile() as stdin:
            stdin.write(raw if isinstance(raw, bytes) else raw.encode())
            stdin.seek(0)
            return await self.command_with_stdin(stdin, *options)

    async def test_full_stdin_to_scanned_without_any_subprocess(self):
        await self.start_socket()
        forbidden = AssertionError("the CLI card tried to start a process")
        with ExitStack() as stack:
            mocks = [
                stack.enter_context(patch.object(module, name, side_effect=forbidden))
                for module, name in ((subprocess, "Popen"), (subprocess, "run"),
                                     (os, "posix_spawn"), (asyncio, "create_subprocess_exec"))
            ]
            stack.enter_context(patch.object(browser_sites, "connection", side_effect=forbidden))
            make_qr = stack.enter_context(patch.object(segno, "make", wraps=segno.make))
            reordered = OUTER + "?" + urlencode({"verification_uri": INNER, **QUERY})
            task = asyncio.create_task(self.command(envelope(verification_url=reordered), "--qr-stdin", "--wait"))
            try:
                await asyncio.wait_for(self.host.received.wait(), 4)
                await self.tap()
                rc, result = await asyncio.wait_for(task, 5)
            finally:
                if not task.done():
                    task.cancel()
            self.assertEqual((rc, result["result"], result["reason"]), (0, "scanned", None))
            make_qr.assert_called_once_with(url(), micro=False)
            for mock in mocks:
                mock.assert_not_called()
        self.assertEqual(self.audit()[-1]["device"], self.phone.device)
        self.assertEqual(self.audit()[-1]["result"], "scanned")
        for file in (browser.bdir(self.st) / "login.log", self.login._results_path(), self.st.root / "host.log"):
            self.assertNotIn(CODE, file.read_text())

    async def test_ignores_supplied_png_path(self):
        sentinel = self.tmp / "douyin-login-0000.png"
        sentinel.write_bytes(b"sentinel")
        opened = []
        def observe(opener):
            def tracked(path, *args, **kwargs):
                opened.append(path)
                return opener(path, *args, **kwargs)
            return tracked
        with ExitStack() as stack:
            for module in (builtins, io, os):
                stack.enter_context(patch.object(module, "open", observe(module.open)))
            result = await self.ask(envelope(qr_image_path=str(sentinel)))
            self.assertEqual(result["result"], "sent")
            await self.tap()
            await asyncio.sleep(0)
        self.assertTrue(opened)
        self.assertNotIn(str(sentinel), [os.fsdecode(path) for path in opened if not isinstance(path, int)])
        self.assertEqual(sentinel.read_bytes(), b"sentinel")

    async def test_only_live_paired_approval_sessions_receive_qr(self):
        keyless = self.host.add_phone(b"k" * 32)
        unpaired = self.host.add_phone(b"u" * 32, b"x" * 32, live=False)
        stale = self.host.add_phone(b"t" * 32, b"t" * 32)
        stale.sign_pub = b"o" * 32
        result = await self.ask()
        self.assertEqual([d for d, msg in self.host.sent if msg["t"] == "login_qr"], [self.phone.device])
        old = self.host.add_phone(b"l" * 32, b"l" * 32, cli=False)
        for other in (keyless, unpaired, stale, old):
            self.assertFalse(self.login.open_msgs(other), "snapshot")
            await self.login.on_ready(other)
            self.assertFalse(self.login.claim_delivery(other, self.card()))
            await self.tap(phone=other)
        self.assertEqual(self.login.result(result)["result"], "pending")
        await self.login.on_ready(self.phone)
        self.assertEqual([d for d, msg in self.host.sent if msg["t"] == "login_qr"],
                         [self.phone.device, self.phone.device])
        self.assertEqual(self.login.open_msgs(self.phone)[0]["id"], result["id"])
        self.host.send_lock = asyncio.Lock()
        self.host._op = AsyncMock()
        self.assertFalse(await Host.send_app(self.host, old, self.card()))
        self.host._op.assert_not_awaited()

    async def test_legacy_only_remote_fails_before_qr_render(self):
        self.phone.login_qr_cli = False
        with patch.object(login_cli, "render") as draw:
            self.assertEqual(await self.ask(), {"result": "failed", "reason": "remote_too_old"})
            draw.assert_not_called()
        self.assertFalse(self.host.sent)
        self.assertIn("手机上的 Agent J 页面太旧，刷新或更新后再试", browser.CLI_LOGIN_MSG["remote_too_old"])
        self.assertIn("Refresh or update", browser.CLI_LOGIN_MSG["remote_too_old"])

    async def test_hello_negotiates_cli_renderer_per_connection(self):
        self.host._accept_resume = AsyncMock()
        for index, caps in enumerate((["p33"], ["p33", "login_qr_cli"], ["p33"], ["login_qr_cli"])):
            session = Session(index, state="hello", mode="resume", pub=self.phone.pub)
            await Host._app_frame(self.host, session, {"t": "hello", "caps": caps})
            self.assertEqual(session.login_qr_cli, index == 1)
        self.assertEqual(self.host._accept_resume.await_count, 4)

    async def test_actions_require_id_and_nonce_refresh_is_ignored(self):
        result = await self.ask()
        for action in ("check", "cancel"):
            await self.tap(action, id="f" * 32)
            await self.tap(action, n="f" * 32)
        await self.tap("refresh", site=SITE)
        await self.tap("refresh", site=SITE, id="")
        self.assertEqual(self.login.result(result)["result"], "pending")
        self.assertEqual([msg["t"] for _, msg in self.host.sent].count("login_qr"), 1)
        await self.tap("cancel")
        self.assertEqual(self.login.result(result)["result"], "cancelled")
        self.assertEqual(self.audit()[-1]["device"], self.phone.device)
        self.assertEqual(self.audit()[-1]["id"], result["id"])
        await self.tap()
        self.assertEqual(self.login.result(result)["result"], "cancelled")

    async def test_expiry_timer_and_replacement(self):
        # The host's clocks and the loop that runs the card's timer read the time from here: it only moves when told to,
        # so a slow machine cannot end the card early or late.
        now, wall = float(math.ceil(time.monotonic())), datetime(2026, 12, 4, 10, tzinfo=timezone.utc)

        def code_for(seconds, **data):
            return envelope(expires_at=(wall + timedelta(seconds=seconds)).isoformat(), **data)
        with (patch.object(asyncio.get_running_loop(), "time", lambda: now),
              patch.object(browser_login, "time", SimpleNamespace(monotonic=lambda: now, time=lambda: wall.timestamp())),
              patch.object(browser_login, "_dt", SimpleNamespace(datetime=SimpleNamespace(now=lambda tz=None: wall),
                                                                 timezone=timezone))):
            original = code_for(0.8)
            sent = await self.ask(original)
            self.assertEqual(sent["result"], "sent")
            card = self.login.cards[sent["id"]]
            self.assertEqual(card["deadline"], now + 0.8)       # the code's own end, not TTL_MAX
            self.assertEqual(await self.ask(), {"result": "failed", "reason": "busy"})
            now, wall = now + 0.75, wall + timedelta(seconds=0.75)
            for _ in range(3):                                  # loop turns, not time: a due timer runs within them
                await asyncio.sleep(0)
            self.assertEqual(self.login.result(sent)["result"], "pending")
            now, wall = now + 0.1, wall + timedelta(seconds=0.1)
            for _ in range(3):
                await asyncio.sleep(0)
            self.assertEqual(self.login.result(sent)["result"], "expired")
            for raw in (original, code_for(600)):
                self.assertEqual(await self.ask(raw), {"result": "failed", "reason": "challenge_reused"})
            fresh_url = url(INNER.replace(CODE, "f" * 32))
            after = await self.ask(code_for(600, verification_url=fresh_url))
            self.assertEqual(after["result"], "sent")
            self.assertNotEqual(after["id"], sent["id"])
            self.assertLessEqual(after["ttl"], browser_login.TTL_MAX)

    async def test_terminal_and_task_refused_and_owner_phone_can_open_card(self):
        with patch.object(login_cli, "parse_envelope", wraps=login_cli.parse_envelope) as parse:
            self.owner_facts.return_value = (True, False)
            self.assertTrue(automation_grant.owner_turn(self.host, None, (True, False)))
            self.assertEqual(await self.ask(kind=None), {"result": "failed", "reason": "not_owner_turn"})
            with self.ingress(kind="terminal"):
                self.assertTrue(application_ingress.allowed(self.host))
                self.assertEqual(await self.ask(kind=None), {"result": "failed", "reason": "not_owner_turn"})
            self.owner_facts.return_value = (False, True)
            self.assertEqual(await self.ask(), {"result": "failed", "reason": "not_owner_turn"})
            self.owner_facts.return_value = (False, False)
            with provenance.task_run(owner=True):
                self.assertEqual(await self.ask(), {"result": "failed", "reason": "not_owner_turn"})
            parse.assert_not_called()
            self.assertFalse(self.host.sent)
            result = await self.ask()
            self.assertEqual(result["result"], "sent")
            parse.assert_called_once()

    async def test_owner_ingress_refuses_non_owner_turn_shapes(self):
        """Review 1205 (merged on main's provenance): hook notices, system / chained host completions, native
        continuations without a send, and same-owner / friend / assist turns never open a Douyin card or parse a code."""
        phone = provenance.phone()
        shapes = {
            "hook notice": SimpleNamespace(cur_send=SimpleNamespace(source=phone, hook_notice=True)),
            "system turn": SimpleNamespace(cur_send=SimpleNamespace(source=provenance.system())),
            "chained host completion": SimpleNamespace(cur_send=SimpleNamespace(
                source=provenance.system(), owner_chain={"at": time.time()})),
            "native continuation without a send": SimpleNamespace(cur_send=None),
            "same-owner request": SimpleNamespace(cur_send=SimpleNamespace(source=phone),
                                                  pending_source=provenance.HostDelegated({"kind": "same_owner", "role": "task"})),
            "friend task": SimpleNamespace(cur_send=SimpleNamespace(source=phone),
                                           pending_source=provenance.HostDelegated({"kind": "friend_task", "role": "task"})),
            "official assist": SimpleNamespace(cur_send=SimpleNamespace(source=phone),
                                               pending_source=provenance.HostDelegated({"kind": "official_assist", "role": "task"})),
            "same-owner turn": SimpleNamespace(cur_send=SimpleNamespace(
                source=provenance.HostDelegated({"kind": "same_owner", "role": "task"}))),
            "friend turn": SimpleNamespace(cur_send=SimpleNamespace(
                source=provenance.HostDelegated({"kind": "friend_task", "role": "task"}))),
            "wechat task turn": SimpleNamespace(cur_send=SimpleNamespace(source=provenance.wechat_task("r1"))),
        }
        owner = self.host.agent
        with patch.object(login_cli, "parse_envelope", wraps=login_cli.parse_envelope) as parse:
            for name, agent in shapes.items():
                for kind in ("owner_local", "task_local", "native", None):
                    with self.subTest(name, frame=kind):
                        self.host.agent = agent
                        self.assertEqual(await self.ask(kind=kind), {"result": "failed", "reason": "not_owner_turn"})
            parse.assert_not_called()
            self.assertFalse(self.host.sent)
            self.host.agent = owner
            self.assertEqual((await self.ask())["result"], "sent")

    async def test_cancelled_challenge_cannot_redisplay(self):
        await self.ask()
        await self.tap("cancel")
        self.assertEqual(list(self.login.cli_requests.history), [DIGEST])
        self.assertEqual(self.login.cli_requests.history[DIGEST].outcome, "cancelled")
        reordered = OUTER + "?" + urlencode({"verification_uri": INNER, **QUERY})
        result = await self.ask(envelope(seconds=800, verification_url=reordered))
        self.assertEqual(result, {"result": "failed", "reason": "challenge_reused"})
        self.assertEqual([msg["t"] for _, msg in self.host.sent].count("login_qr"), 1)

    async def test_scanned_challenge_cannot_redisplay_with_later_expiry(self):
        await self.ask(envelope(seconds=60))
        await self.tap()
        self.assertEqual(self.login.cli_requests.history[DIGEST].outcome, "scanned")
        again = await self.ask(envelope(seconds=600))
        self.assertEqual(again, {"result": "failed", "reason": "challenge_reused"})

    @unittest.skipUnless(hasattr(socket, "SO_PEERCRED"), "exercise the Linux kernel peer path")
    async def test_preauth_refusals_are_unlogged_and_do_not_spend_owner_quota(self):
        await self.start_socket()
        now, peer = time.monotonic(), 1
        clock = SimpleNamespace(monotonic=lambda: now)
        peer_cred = SimpleNamespace(unpack=lambda *_: (peer, os.getuid(), os.getgid()))
        native = application_ingress.native
        native.side_effect = lambda host, writer, frame, pid, uid: (
            self.ingress(writer, frame) if pid == os.getpid() else nullcontext())
        async def request():
            return await asyncio.to_thread(elevate.client_request, self.st,
                                           {"t": "browser_login", "site": SITE, "qr_stdin": "{"})
        with (patch.object(login_cli, "time", clock), patch.object(elevate, "struct", peer_cred),
              patch.object(login_cli, "PREAUTH_LIMIT", 2), patch.object(login_cli, "PREAUTH_GLOBAL_LIMIT", 4)):
            with patch.object(login_cli, "parse_envelope", wraps=login_cli.parse_envelope) as parse, patch.object(self.st, "log") as log:
                for _ in range(2):
                    self.assertEqual(await request(),
                                     {"result": "failed", "reason": "not_owner_turn"})
                self.assertEqual(await request(),
                                 {"result": "failed", "reason": "rate_limited"})
                self.assertEqual(native.call_count, 2)
                self.assertEqual(self.owner_facts.call_count, 2)
                parse.assert_not_called()
                log.assert_not_called()
                self.assertFalse(self.login.cli_requests.recent)
                peer = os.getpid()
                self.assertEqual(await request(), {"result": "failed", "reason": "bad_input"})
                peer = 2
                self.assertEqual(await request(), {"result": "failed", "reason": "not_owner_turn"})
                peer = 3
                self.assertEqual(await request(), {"result": "failed", "reason": "rate_limited"})
                self.assertEqual(native.call_count, 4)
                now += 1
                self.assertEqual(await request(), {"result": "failed", "reason": "not_owner_turn"})
            for _ in range(5):
                self.assertEqual(await self.ask("{"), {"result": "failed", "reason": "bad_input"})
            self.assertEqual(await self.ask("{"), {"result": "failed", "reason": "rate_limited"})

    async def test_challenge_history_is_bounded_and_ages_out(self):
        now = time.monotonic()
        clock = SimpleNamespace(monotonic=lambda: now, time=time.time)
        with patch.object(browser_login, "time", clock), patch.object(login_cli, "HISTORY_LIMIT", 2):
            codes = [letter * 32 for letter in "xyz"]
            keys = [hashlib.sha256(code.encode("ascii")).digest() for code in codes]
            for code in codes:
                result = await self.ask(envelope(verification_url=url(INNER.replace(CODE, code))))
                self.assertEqual(result["result"], "sent")
                self.login.end_all("cancelled")
            self.assertEqual(list(self.login.cli_requests.history), keys[1:])
            now += 20 * 60 + 1
            self.assertEqual((await self.ask())["result"], "sent")
            self.assertEqual(list(self.login.cli_requests.history), [DIGEST])

    async def test_busy_and_rate_limit_skip_parsing_and_refusal_logs(self):
        # A whole second at or after the real clock (the card's end is scheduled on the loop): with uptime's fraction,
        # now + 599 + 1 can round to less than now + 600.
        now = float(math.ceil(time.monotonic()))
        clock = SimpleNamespace(monotonic=lambda: now, time=time.time)
        with patch.object(browser_login, "time", clock):
            self.assertEqual((await self.ask())["result"], "sent")
            with patch.object(login_cli, "challenge") as parse, patch.object(self.st, "log") as log:
                for _ in range(5):
                    self.assertEqual(await self.ask("{"), {"result": "failed", "reason": "busy"})
                for _ in range(3):
                    self.assertEqual(await self.ask("{"), {"result": "failed", "reason": "rate_limited"})
                parse.assert_not_called()
                log.assert_not_called()
            self.login.end_all("cancelled")
            now += 599
            self.assertEqual(await self.ask("{"), {"result": "failed", "reason": "rate_limited"})
            now += 1
            self.assertEqual(await self.ask("{"), {"result": "failed", "reason": "bad_input"})

    async def test_stdin_timeout_with_partial_input_and_writer_still_open(self):
        read_fd, write_fd = os.pipe()
        with os.fdopen(write_fd, "wb", buffering=0) as writer, os.fdopen(read_fd, "rb") as stdin:
            writer.write(b'{"data":')
            guard = asyncio.get_running_loop().call_later(1, writer.close)
            try:
                with patch.object(login_cli, "STDIN_TIMEOUT", 0.02), patch.object(elevate, "client_request") as client:
                    result = await self.command_with_stdin(stdin, "--qr-stdin")
                    client.assert_not_called()
            finally:
                guard.cancel()
        self.assertEqual(result, (125, {"result": "failed", "reason": "stdin_timeout"}))

    async def test_cli_stdin_errors_and_no_wait_receipt(self):
        await self.start_socket()
        for raw, opts, reason in (
            (envelope(), (), "bad_input"),
            (b"\xff", ("--qr-stdin",), "bad_input"),
            (envelope().ljust(login_cli.MAX_INPUT + 1), ("--qr-stdin",), "bad_input"),
            ("not json", ("--qr-stdin",), "bad_input"),
            (envelope(status="success"), ("--qr-stdin",), "not_pending"),
            (envelope(verification_url="https://example.invalid"), ("--qr-stdin",), "bad_qr_url"),
            (envelope(seconds=-1), ("--qr-stdin",), "bad_expiry"),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(await self.command(raw, *opts), (125, {"result": "failed", "reason": reason}))
        rc, sent = await self.command(envelope(), "--qr-stdin")
        self.assertEqual((rc, sent["result"]), (0, "sent"))
        self.assertEqual(self.login.result(sent)["result"], "pending")
