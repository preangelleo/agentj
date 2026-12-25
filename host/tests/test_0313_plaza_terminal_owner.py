"""Terminal and Agent J ingress into the same host, using synthetic packages and phone."""
import _hermetic  # noqa: F401,I001

import asyncio
import io
import os
import unittest
from types import SimpleNamespace
from unittest import mock

import market_fixtures as fx
import test_plaza_install_card as base
from agentj import application_ingress, approval_material, market, owner_channels, plaza_perms, provenance
from agentj.core import process_evidence
import test_plaza_host_install as host_tests


class TerminalInstall(base.CardFixture):
    INGRESS = "terminal"

    def test_confirmed_install_from_standalone_terminal_needs_no_phone(self):
        self.package()
        self.assertEqual(self.install_flow("timeout", _cli=True)[0], 0)
        self.assertEqual(self.cards(), [])
        installed = market.read_installed(self.st)[0]
        self.assertNotIn("perm_grant", installed)
        self.assertIs(installed["terminal_install"], True)

    def test_standalone_no_permission_delta_still_checks_origin(self):
        self.package(permissions={})
        rc, out = self.install_flow("timeout", _cli=True)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.replies, [{"ok": True, "terminal": True}])
        self.assertEqual(self.cards(), [])

    def test_standalone_terminal_remains_independent_of_an_active_task(self):
        async def go():
            self.host.agent.cur_send = SimpleNamespace(source=provenance.HostDelegated(kind="same_owner", role="task"))
            writer = mock.Mock()
            writer.is_closing.return_value = False
            req = {"name": "demo-flow", "version": "1.2.0", "sha256": "a" * 64, "digest": "b" * 16, "items": []}
            with mock.patch.object(application_ingress, "_process", return_value="cli"), \
                    mock.patch.object(application_ingress.ctl_auth, "refusal", return_value=None), \
                    mock.patch.object(application_ingress.ctl_auth, "has_tty", return_value=True):
                with application_ingress.native(self.host, writer, req, 503, os.getuid()):
                    # vr-cloud-owner-false-reject-1224: the owner's own terminal asks for itself, whatever turn is running
                    self.assertTrue(application_ingress.allowed(self.host))
                    return await plaza_perms.serve_card(self.host, req)
        self.assertEqual(asyncio.run(go()), {"ok": True, "terminal": True})
        self.assertEqual(self.cards(), [])

    def test_remote_replacement_does_not_reuse_local_permission_consent(self):
        self.package()
        rc, out = self.install_flow("timeout", _cli=True)
        self.assertEqual(rc, 0, out)
        self.INGRESS = "injected"
        self.host.agent.native_source = provenance.phone()
        self.package(version="1.3.0")
        rc, out = self.install_flow("allow", _cli=True, replace=True)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.requests[-1]["items"], [{"kind": "tool", "name": "WebFetch"}])
        self.assertEqual(len(self.cards()), 1)
        self.assertEqual(market.read_installed(self.st)[0]["perm_grant"]["device"], self.phone.did)

    def test_friend_and_webhook_cannot_install_with_an_empty_permission_delta(self):
        self.INGRESS = "injected"
        for name, source, notice in (("friend-flow", provenance.HostFriend(kind="friend_task"), None),
                                     ("hook-flow", provenance.system(), "synthetic-hook")):
            with self.subTest(name=name):
                self.host.agent.cur_send = SimpleNamespace(source=source, hook_notice=notice)
                self.package(name, permissions={})
                rc, out = self.install_flow("timeout", name, _cli=True)
                self.assertEqual(rc, 6, out)
                self.assertEqual(self.replies[-1]["why"], "group_source")
        self.assertEqual(self.cards(), [])
        self.assertEqual(market.read_installed(self.st), [])


class SharedClaudeRequest(base.CardFixture):
    def setUp(self):
        super().setUp()
        from agentj import plaza
        seat_gate = mock.patch.object(plaza, "seat_gate")
        seat_gate.start()
        self.addCleanup(seat_gate.stop)
        self.host.agent.session = {"pid": 501, "procStart": "anchor"}
        self.host.agent.turn_gen = 1

    async def framed(self, handler, req, *args, **kw):
        writer = mock.Mock()
        writer.is_closing.return_value = False
        rows = {501: (10, 90.0, "anchor"), 502: (501, 140.0, "shell"),
                503: (502, 145.0, "cli")}
        with mock.patch.object(application_ingress, "_process", return_value="cli"), \
                mock.patch.object(approval_material, "_unit", return_value=None), \
                mock.patch.object(process_evidence, "row", side_effect=rows.get), \
                mock.patch.object(application_ingress.ctl_auth, "refusal", return_value="agent"):
            with application_ingress.native(self.host, writer, req, 503, os.getuid()):
                return await handler(self.host, req, *args, **kw)

    def request(self, source, *, injected=False, hook_notice=None, name="demo-flow", outcome="allow",
                certified=True, **manifest_overrides):
        agent = self.host.agent
        agent.native_source = provenance.terminal()
        agent.cur_send = SimpleNamespace(source=source, hook_notice=hook_notice, turn=7) if injected else None
        agent.turn_gen += 1
        data, manifest = self.package(name, **manifest_overrides)
        key = fx.TestKey()
        if certified:
            self.srv.add(data, signature=key.sign_package(data, manifest), certified=True)
        return host_tests.HostRequest.run_host(self, host_tests.HostRequest.req(self, name, harness="claude_code"),
                                               outcome, keyring=key.keyring)

    def test_claude_code_terminal_plaza_request_installs_without_card(self):
        res, progress = self.request(provenance.terminal(), outcome="timeout")
        self.assertEqual(res["rc"], 0, res)
        self.assertEqual(self.cards(), [])
        self.assertFalse(any(e.get("stage") == "card" for e in progress))
        row = market.read_installed(self.st)[0]
        self.assertEqual(row["harness"], "claude_code")
        self.assertNotIn("perm_grant", row)

    def test_same_prompt_repeat_is_live_but_a_new_prompt_invalidates_it(self):
        agent = self.host.agent
        agent.turn_prompt_id = "terminal-one"

        async def inspect(host, req):
            live = application_ingress.terminal_request(host)
            self.assertIsNotNone(live)
            agent.turn_gen += 1
            host.desktop_turn = 42
            self.assertTrue(live())
            agent.turn_prompt_id = "terminal-two"
            self.assertFalse(live())

        asyncio.run(self.framed(inspect, {}))

    def test_unverified_terminal_request_requires_explicit_preview(self):
        res, _ = self.request(provenance.terminal(), certified=False)
        self.assertEqual(res["why"], "terminal_preview", res)
        self.assertIn("plaza install", res["out"])
        self.assertEqual(self.cards(), [])
        self.assertEqual(market.read_installed(self.st), [])

    def test_terminal_request_does_not_authorize_python_download(self):
        plan = {"uv": True, "system": False, "found": "3.9.6", "consent": {"want": "3.10"}}

        def sandboxed(st, m, files, sandbox, certified, sha, used):
            self.assertIsNone(sha)
            self.assertNotIn("consent", used)
            used.update(python_missing=True, found="3.9.6")
            return 127, ""

        with mock.patch.object(market, "sandbox_kind", return_value="bwrap"), \
                mock.patch.object(market, "_py_plan", return_value=plan), \
                mock.patch.object(market, "_sandboxed", side_effect=sandboxed) as verify:
            res, _ = self.request(provenance.terminal(), install={"post_install": [], "verify": "python3 --version"},
                                  requires={"harness": ["claude_code"], "cli": [{"name": "python3", "version": ">=3.10"}]})
        self.assertEqual(res["rc"], 0, res)
        verify.assert_called_once()
        record = market.read_installed(self.st)[0]["verify"]
        self.assertNotIn("python_prep", record)
        self.assertEqual(record["state"], "pending")
        self.assertEqual(record["python"]["prep"], "no_consent")
        self.assertEqual(self.cards(), [])

    def test_injected_web_and_wechat_turns_still_need_signed_card(self):
        # vr-cloud-owner-false-reject-1224: a WeChat turn is the owner's while WeChat is bound as it was when the message came.
        self.host._channel_received = {7: "binding"}
        self.enterContext(mock.patch.object(owner_channels, "bound", return_value="binding"))
        for name, source in (("web-flow", provenance.phone()), ("wx-flow", provenance.wechat_owner())):
            with self.subTest(name=name):
                res, progress = self.request(source, injected=True, name=name)
                self.assertEqual(res["rc"], 0, res)
                self.assertTrue(any(e.get("stage") == "card" for e in progress))
                self.assertEqual(market.read_installed(self.st)[-1]["perm_grant"]["device"], self.phone.did)
        self.assertEqual(len(self.cards()), 2)

    def test_friend_and_webhook_turns_still_refused(self):
        for name, source, notice in (("friend-flow", provenance.HostFriend(kind="friend_task", role="group"), None),
                                     ("hook-flow", provenance.system(), "synthetic-hook")):
            with self.subTest(name=name):
                res, _ = self.request(source, injected=True, hook_notice=notice, name=name, outcome="deny")
                self.assertEqual(res["rc"], market.EXIT_PERMISSION, res)
        self.assertEqual(self.cards(), [])
        self.assertEqual(market.read_installed(self.st), [])


class CardProgress(unittest.TestCase):
    def test_request_prints_phone_prompt_before_waiting_for_result(self):
        out = self.output()

        def call(st, req, timeout, progress):
            progress({"stage": "queued", "position": 2})
            self.assertNotIn("已发确认卡", out.getvalue())
            progress({"stage": "card", "online": True, "ttl": 73})
            self.assertIn("已发确认卡到手机 Agent J，请在 73 秒内点允许", out.getvalue())
            out.flush.assert_called()
            return {"rc": 6, "why": "timeout"}

        self.assertEqual(market.run_request("demo-flow", st=object(), out=out, call=call), 6)

    def test_install_prints_phone_prompt_before_waiting_for_result(self):
        out = self.output()

        def call(st, req, timeout, progress):
            progress({"stage": "card", "online": True, "ttl": 73})
            self.assertIn("已发确认卡到手机 Agent J，请在 73 秒内点允许", out.getvalue())
            out.flush.assert_called()
            return {"ok": False, "why": "timeout"}

        with mock.patch.object(plaza_perms, "_call", side_effect=call):
            got = plaza_perms.ask_owner(object(), "demo-flow", "1.2.0", "a" * 64,
                                        [{"kind": "tool", "name": "WebFetch"}], out=out)
        self.assertEqual(got["why"], "timeout")

    def output(self):
        out = io.StringIO()
        out.flush = mock.Mock()
        return out
