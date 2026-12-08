"""Regression for the direct LaunchAgent override missed by fix2."""
import asyncio
import os
import plistlib
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from agentj import accounts, agent, claude_auth, peer_session, service, wire
import test_0313_credit_low_fix2 as prior
from test_p57_passkey import Authenticator, pk_record


KEY = prior.API_KEY
BEARER = prior.AUTH_TOKEN
FIXTURE = prior.SENTINEL
SLOT = "1234abcd"
PASSKEY = {"id": "fixture-passkey"}


class LaunchAgentOverride(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        prior.ClaudeSources.setUp(self)
        self.enterContext(patch.object(service, "platform", return_value="macos"))
        self.commands = []
        self.launchd_user_names = set()
        self.launchd_pid = os.getpid()
        self.enterContext(patch.object(service, "_launchctl", side_effect=self.launchctl))
        self.plist = self.home / "Library" / "LaunchAgents" / (service.name() + ".plist")
        self.plist.parent.mkdir(parents=True)
        registry = accounts._blank()
        registry["harness"]["claude"]["items"] = [{"id": SLOT, "name": "Subscription", "method": "login"}]
        accounts._save(self.home, registry)
        self.remote = SimpleNamespace(device="paired-fixture")
        self.host = SimpleNamespace(st=self.state, preferences=None, channel="fixture", ask_ttl=1,
                                    _paired_live=lambda s: s is self.remote, stopped=lambda: False,
                                    new_perm_env=lambda **_: {}, perm_claimed=asyncio.Event())
        self.host.perm_claimed.set()
        self.enterContext(patch.object(type(self.state), "passkey_of_device", return_value=PASSKEY))
        self.enterContext(patch.object(type(self.state), "passkey_count"))
        self.enterContext(patch.object(accounts, "phone_view", side_effect=lambda host: accounts.view(host.st.root)))

    def launchctl(self, *args, **kwargs):
        self.commands.append(args)
        if len(args) == 2 and args[0] == "getenv" and args[1] in self.launchd_user_names:
            return subprocess.CompletedProcess(args, 0, FIXTURE + "\n", "")
        if args[0] == "print":
            return subprocess.CompletedProcess(args, 0, f"fixture = {{\n\tpath = {self.plist}\n\tpid = {self.launchd_pid}\n}}\n", "")
        return subprocess.CompletedProcess(args, 1, "", "")

    def install_plist(self, fmt=plistlib.FMT_XML):
        doc = plistlib.loads(service.plist_bytes(service.name(), service.agentj_argv(), {}, str(self.home / "service.log")))
        doc["EnvironmentVariables"].update({KEY: FIXTURE, BEARER: FIXTURE, "OWNER_SETTING": "retain"})
        self.plist.write_bytes(plistlib.dumps(doc, fmt=fmt))
        return doc

    async def child(self):
        a = agent.ClaudeAgent(self.host, self.config)
        self.host.agent = a
        with (patch.object(agent, "_bin", return_value="/fixture/claude"),
              patch.object(agent, "hooks_blocked", return_value=None),
              patch.object(a, "start_refused", return_value=False),
              patch.object(a, "argv", return_value=["/fixture/claude"]),
              patch.object(a, "authorized_launch_argv", AsyncMock(return_value=["/fixture/claude"])),
              patch.object(a, "_read", AsyncMock()),
              patch.object(a, "_drain_err", AsyncMock()),
              patch.object(agent.main_identity, "audit"),
              patch.object(asyncio, "create_subprocess_exec", AsyncMock(return_value=SimpleNamespace(returncode=None))) as spawn):
            self.assertTrue(await a._spawn())
        return spawn.call_args.kwargs["env"]

    async def test_selected_subscription_filters_plist_and_inherited_api_at_spawn(self):
        self.install_plist()
        os.environ.update({KEY: FIXTURE, BEARER: FIXTURE, service.TOKEN_ENV: "oauth-fixture"})
        claude_auth.select_subscription(self.home)
        main = await self.child()
        peer = peer_session.PeerSessions(self.host, None).execution_env("claude", self.config)
        for child in (main, peer):
            self.assertFalse({KEY, BEARER}.intersection(child))
            self.assertIn(service.TOKEN_ENV, child)
        self.plist.unlink()
        self.assertFalse({KEY, BEARER}.intersection(await self.child()), "inherited API credentials are filtered too")
        self.assertIn(KEY, os.environ, "the service environment stays intact")

    async def test_paired_button_disables_only_own_plist_override_and_restarts(self):
        original = self.install_plist(plistlib.FMT_BINARY)
        os.environ.update({KEY: FIXTURE, BEARER: FIXTURE})
        claude_auth.select_subscription(self.home)
        page = await accounts.phone(self.host, self.remote, "acct_get", {})
        view = page["view"]
        self.assertIn(KEY, view.get("managed_claude_launchd", []))
        self.assertEqual(view.get("conflict"), [])
        self.assertFalse(FIXTURE in str(page))
        request = {"id": SLOT, "harness": "claude", "repair_launchd": True}
        authenticator = Authenticator()
        with (patch.object(type(self.state), "passkey_of_device", return_value=pk_record(authenticator)),
              patch.object(service, "schedule_launchd_claude_restart") as restart):
            for flags in (0x01, 0x05):  # user presence alone is insufficient
                listing = await accounts.phone(self.host, self.remote, "acct_get", {})
                offer = listing["view"]["claude"]["items"][0]["launchd_repair"]
                challenge = wire.unb64u(offer["challenge"])
                assertion = authenticator.assert_(challenge, b"", flags=flags, nonce=b"")
                handset = {key: assertion[key] for key in ("id", "cd", "ad", "sig")}
                result = await accounts.phone(self.host, self.remote, "acct_use", {**request, "fa": handset})
                self.assertEqual(result["ok"], flags == 0x05)
                if flags == 0x01:
                    self.assertEqual(result.get("why"), "passkey")
                    restart.assert_not_called()
            restart.assert_called_once_with(self.state)
            replay = await accounts.phone(self.host, self.remote, "acct_use", {**request, "fa": handset})
            self.assertFalse(replay["ok"])
            restart.assert_called_once()
        self.assertEqual(result.get("restart"), "requested")
        self.assertEqual(accounts.load(self.home)["harness"]["claude"]["active"], SLOT)
        for name in (KEY, BEARER):
            original["EnvironmentVariables"].pop(name)
        self.assertTrue(plistlib.loads(self.plist.read_bytes()) == original, "only the approved entries changed")
        self.assertTrue(self.plist.read_bytes().startswith(b"bplist00"))
        self.assertFalse(FIXTURE in str(result))

    async def test_external_launchd_with_the_same_value_is_still_manual(self):
        self.install_plist()
        self.launchd_user_names.add(KEY)
        os.environ[KEY] = FIXTURE
        view = (await accounts.phone(self.host, self.remote, "acct_get", {}))["view"]
        self.assertEqual(view.get("conflict_sources"), {"launchd environment": [KEY]})
        with (patch("agentj.passkey.approval_fields", return_value=PASSKEY),
              patch("agentj.passkey.verify_assertion", return_value=7),
              patch.object(service, "schedule_launchd_claude_restart") as restart):
            result = await accounts.phone(self.host, self.remote, "acct_use",
                                          {"id": SLOT, "harness": "claude", "repair_launchd": True, "fa": {}})
        self.assertTrue(result["ok"])
        restart.assert_called_once()
        self.assertIsNone(accounts.load(self.home)["harness"]["claude"]["active"])
        self.assertEqual(self.launchd_user_names, {KEY})
        self.assertFalse(any(args[0] == "unsetenv" for args in self.commands))

    async def test_repair_refuses_foreign_plist_and_modified_snapshot(self):
        doc = self.install_plist()
        page = await accounts.phone(self.host, self.remote, "acct_get", {})
        self.assertIn("launchd_repair", page["view"]["claude"]["items"][0])
        doc["ProgramArguments"] = ["/fixture/owner-launcher"]
        foreign = plistlib.dumps(doc)
        self.plist.write_bytes(foreign)
        request = {"id": SLOT, "harness": "claude", "repair_launchd": True, "fa": {}}
        with (patch("agentj.passkey.approval_fields", return_value=PASSKEY),
              patch("agentj.passkey.verify_assertion", return_value=7),
              patch.object(service, "schedule_launchd_claude_restart") as restart):
            result = await accounts.phone(self.host, self.remote, "acct_use", request)
            self.assertEqual(result.get("why"), "launchd_override_changed")
            restart.assert_not_called()
        self.assertTrue(self.plist.read_bytes() == foreign, "owner-managed file stayed intact")
        self.assertEqual(result["view"].get("conflict_sources"), {"launchd plist": [BEARER, KEY]})
        self.assertFalse(FIXTURE in str(result))

    async def test_untrusted_switch_refuses_owned_plist_before_selection(self):
        self.install_plist()
        result = accounts.switch_sync(self.home, "claude", SLOT)
        self.assertFalse(result["ok"])
        self.assertEqual(result.get("conflict_sources"), {"launchd plist": [BEARER, KEY]})
        self.assertFalse(claude_auth.subscription_selected(self.home))

    async def test_manual_shell_with_same_value_is_still_named(self):
        self.install_plist()
        self.launchd_pid = os.getpid() + 1
        os.environ[KEY] = FIXTURE
        view = (await accounts.phone(self.host, self.remote, "acct_get", {}))["view"]
        self.assertEqual(view.get("conflict_sources"), {"process": [KEY]})

    async def test_selected_primary_without_saved_slots_can_repair(self):
        self.install_plist()
        accounts._save(self.home, accounts._blank())
        claude_auth.select_subscription(self.home)
        page = await accounts.phone(self.host, self.remote, "acct_get", {})
        self.assertIn("launchd_repair", page["view"]["claude"])
        request = {"id": "primary", "harness": "claude"}
        plain = await accounts.phone(self.host, self.remote, "acct_use", request)
        self.assertFalse(plain["ok"])
        with (patch("agentj.passkey.approval_fields", return_value=PASSKEY),
              patch("agentj.passkey.verify_assertion", return_value=7),
              patch.object(service, "schedule_launchd_claude_restart") as restart):
            result = await accounts.phone(self.host, self.remote, "acct_use",
                                          {**request, "repair_launchd": True, "fa": {}})
        self.assertEqual(result, {"ok": True, "restart": "requested"})
        restart.assert_called_once_with(self.state)
        self.assertNotIn(KEY, service.launchd_api_names(str(self.plist)))
        self.assertEqual(accounts.load(self.home)["harness"]["claude"]["items"], [])
