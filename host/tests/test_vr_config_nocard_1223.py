"""vr-cloud-config-nocard-1223: a setting change is written and takes effect at once, whoever asked.

The settings card used to go through Host.ask, which refuses an ordinary host command at once: the caller was told a card
was on its way while nothing was ever shown and nothing was ever applied. Only keys on the fingerprint list (uv_list) still
ask, and then the reply says what really happened. Real Host, real Host.ask, real control socket; the paired phone signs.
"""
import _hermetic  # noqa: F401
from _testtmp import TEST_TMP
import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from _p541_device import Phone, finish_phone_touch
from test_l1 import _ready, _review_owner_host
from agentj import ctl_auth, notify, notify_pending, preferences as p, uv_list
from agentj.state import State

NAME = "wechat-login-push"
PKG = str(Path(ctl_auth.__file__).parents[1])
CLAIMED = "已发卡片"
# Every ordinary key that used to ask: the value before → the value set.
# (security.danger_categories is locked at 5: validation refuses any other value, so there is nothing to apply.)
DIRECT = {
    "agent.approvals": (None, "strict"),
    "agent.disabled_harnesses": (None, ["kimi"]),
    "agent.fallback_skip": (["glm"], []),
    "agent.high_risk_warnings": (None, True),
    "human.danger_extra": (None, "deploy"),
    "human.report_hostname": (None, "studio"),
    "jev.cheap": (None, {"model": "x"}),
    "jev.mode": (None, "openrouter"),
    "notify.automations": (None, [{"id": NAME, "allow": True}]),
    "notify.card_reminders": (None, ["mail"]),
    "notify.digest_timezone": (None, "Asia/Shanghai"),
    "notify.enabled": (None, False),
    "notify.staging": (None, False),
    "updates.report_failures": (None, False),
}
# The three groups the owner took off the fingerprint list: one test per key ({ROOT} = this test's folder).
GROUPS = {
    "agent.working_root": "{ROOT}/work",
    "agent.default_agent": False,
    "agent.default_agent_region": "global",
    "agent.session_mode": "shared",
    "agent.private_instructions_file": "{ROOT}/mine.md",
    "proxy.https": "http://127.0.0.1:9",
    "proxy.http": "http://127.0.0.1:9",
    "proxy.no_proxy": "example.com",
    "proxy.https_env": "MY_HTTPS_PROXY",
    "proxy.http_env": "MY_HTTP_PROXY",
    "proxy.no_proxy_env": "MY_NO_PROXY",
    "updates.mode": "ask",
    "updates.auto_install": False,
    "updates.skill_categories": ["content"],
}
# What still asks, one test per key.
FINGERPRINT = {
    "agent.isolation": True,
    "agent.allow_docker": True,
    "approval.level": "harness",
    "approval.timeout": 90,
    "approval.jev_threshold": 0.9,
    "approval.goal_auto": False,
    "approval.goal_nocard": True,
    "channels.items": [{"id": "phone", "type": "phone", "disabled": True}],
    "telegram.forward": False,
    "telegram.private_domains": ["example.com"],
    "telegram.groups": [{"id": "-100", "members": [456], "profile": "family", "label": "Family"}],
    "telegram.owner_commands": [{"id": "promo", "cmd": "promo", "exec": "/usr/local/bin/x", "choices": ["a"], "per_hour": 5}],
    "human.fence": "off",
}
# On the list as well, and not writable by `config set` at all (pairing commands / locked floors).
CLOSED = ("human.devices", "human.remote_unbind", "human.relay", "human.web", "security.e2e", "security.signed_approvals")


class Real(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        t = tempfile.TemporaryDirectory(prefix="nocard-", dir=TEST_TMP)
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        env = patch.dict(os.environ, {"HOME": str(self.root), "XDG_CONFIG_HOME": str(self.root / ".config"),
                                      "AGENTJ_STATE_DIR": str(self.root / "s")})
        env.start()
        self.addCleanup(env.stop)
        self.st = State()
        self.st.init(relay="ws://127.0.0.1:1")
        p.ensure()
        self.sent = []
        self.host = _review_owner_host(self.st, self.sent)
        self.host.ask_ttl = 5
        self.server = await asyncio.start_unix_server(self.host.on_ctl, str(self.st.sock_path))

    async def asyncTearDown(self):
        for t in list(getattr(self.host, "_ctl_bg", ())):
            t.cancel()
        await asyncio.sleep(0)
        await finish_phone_touch(self.host)
        self.server.close()
        await self.server.wait_closed()

    def pair(self):
        self.phone = Phone(self.st, with_passkey=True)
        _ready(self.host, self.phone)

    async def ctl(self, req):
        r, w = await asyncio.open_unix_connection(str(self.st.sock_path))
        w.write((json.dumps(req) + "\n").encode())
        await w.drain()
        out = json.loads(await r.readline())
        w.close()
        await w.wait_closed()
        return out

    async def agent_set(self, key, value):
        """What an Agent's `agentj config set` sends: the whole file with one key edited, no owner claim."""
        return await self.ctl({"cmd": "config_apply", "raw": p.edit(p.read()[0], key, value)})

    async def request(self, name):
        """`agentj notify --request NAME`, over the same socket the CLI uses."""
        from agentj.elevate import client_request
        path = self.root / "elevate.sock"
        if not hasattr(self, "elevate"):
            self.elevate = await asyncio.start_unix_server(self.host.elevate.on_client, str(path))
            self.addAsyncCleanup(self.elevate.wait_closed)
            self.addCleanup(self.elevate.close)
        return await asyncio.to_thread(client_request, self.st, {"t": "notify_request", "name": name}, 30, None, path)

    def live(self, key):
        return p.get(self.host.preferences, key)

    def log(self, ev):
        return [json.loads(x) for x in self.st.log_path.read_text().splitlines() if f'"{ev}"' in x]

    async def cli(self, *args):
        """The real CLI in its own process, marked as an Agent's child."""
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-c", "from agentj.cli import main; main()", *args, cwd=PKG, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env={**os.environ, "CLAUDECODE": "1"})
        out, _ = await asyncio.wait_for(proc.communicate(), 60)
        return proc.returncode, out.decode()


class Reported(Real):
    """The two reported failures."""

    async def test_agent_notify_allow_takes_effect_and_claims_no_card(self):
        self.pair()
        code, out = await self.cli("notify", "--allow", NAME)
        self.assertNotIn(CLAIMED, out)
        self.assertEqual(code, 0, out)
        self.assertIs(notify.switch(self.host.preferences, NAME), True)
        self.assertEqual((self.log("ctl_config_card"), self.host.asks), ([], {}))

    async def test_owner_turn_notify_request_registers(self):
        self.pair()
        res = await self.request(NAME)
        self.assertEqual(res, {"ok": True, "registered": True})
        self.assertIs(notify.switch(self.host.preferences, NAME), True)
        self.assertEqual(self.host.asks, {})
        self.assertEqual(await self.request(NAME), {"ok": True, "registered": True})


class Direct(Real):
    async def test_every_ordinary_key_is_applied_at_once(self):
        self.pair()
        for key, (before, value) in DIRECT.items():
            with self.subTest(key=key):
                if before is not None:
                    self.assertTrue((await self.host.set_pref(key, before))["ok"])
                self.assertNotEqual(self.live(key), value)
                res = await self.agent_set(key, value)
                self.assertTrue(res.get("ok"), res)
                self.assertEqual(self.live(key), value)
                self.assertEqual(p.get(p.read()[1], key), value)
        self.assertEqual((self.log("ctl_config_card"), self.host.asks), ([], {}))

    def test_only_fingerprint_keys_are_carded(self):
        carded = {k for k in p.SCHEMA if k.startswith(ctl_auth.SECURITY_PREFIXES)}
        self.assertEqual(sorted(carded - set(uv_list.config_keys(carded))), [])
        # Not carded before either: this change must not add a card.
        self.assertEqual(set(uv_list.config_keys(p.SCHEMA)) - carded, {"support.auto_submit"})

    async def test_turning_the_review_off_without_the_signature_says_it_stays_on(self):
        from agentj import jev
        res = await self.agent_set("jev.mode", "off")
        self.assertEqual((res["ok"], res["applied"]), (True, False), res)
        self.assertIn("手机", res["verify"]["detail"])
        self.assertNotEqual(jev.resolve(st=self.st, prefs=self.host.preferences, env={}).mode, "off")

    async def test_no_owner_turn_and_no_phone_change_nothing(self):
        self.host.agent.cur_send = None
        self.assertTrue((await self.agent_set("notify.enabled", False))["ok"])
        self.assertIs(self.live("notify.enabled"), False)

    async def test_reload_applies_a_hand_edited_ordinary_key(self):
        p._write_private(p.path(), p.edit(p.read()[0], "agent.high_risk_warnings", True).encode())
        res = await self.host.reload_config(trusted=False, by="agent")
        self.assertTrue(res["ok"], res)
        self.assertEqual((res["pending"], res["changed"]), ([], ["agent.high_risk_warnings"]))
        self.assertIs(self.live("agent.high_risk_warnings"), True)


class Groups(Real):
    """Work folder / default AI / session / private instructions, network proxy, updates: applied at once, no card.
    One test per key, named after it (added below)."""

    async def direct(self, key):
        self.pair()
        value = GROUPS[key]
        if isinstance(value, str):
            value = value.replace("{ROOT}", str(self.root))
        if key == "agent.private_instructions_file":
            Path(value).write_text("mine\n")
        self.assertNotEqual(self.live(key), value)
        res = await self.agent_set(key, value)
        self.assertTrue(res.get("ok"), res)
        self.assertEqual((self.live(key), p.get(p.read()[1], key)), (value, value))
        self.assertEqual((self.log("ctl_config_card"), self.host.asks), ([], {}))
        self.assertFalse(uv_list.required("agentj config", {"changes": {key: value}}))

    async def test_a_stopped_host_takes_them_from_the_command_line(self):
        self.server.close()
        await self.server.wait_closed()
        self.st.sock_path.unlink(missing_ok=True)
        self.pair()
        for key, value in (("agent.working_root", str(self.root / "work")), ("proxy.https", "http://127.0.0.1:9"),
                           ("updates.auto_install", "false")):
            with self.subTest(key=key):
                code, out = await self.cli("config", "set", key, value)
                self.assertEqual(code, 0, out)
        code, out = await self.cli("config", "set", "agent.allow_docker", "true")
        self.assertNotEqual(code, 0)
        self.assertIsNone(p.get(p.read()[1], "agent.allow_docker"))

    async def test_a_bad_value_is_still_refused(self):
        self.pair()
        raw = p.read()[0]
        for key, value in (("agent.working_root", "relative/folder"), ("proxy.https", "http://user:pass@127.0.0.1:9"),
                           ("updates.skill_categories", ["nope"])):
            with self.subTest(key=key):
                res = await self.agent_set(key, value)
                self.assertEqual((res["ok"], res["key"]), (False, key), res)
        self.assertEqual((p.read()[0], self.host.asks), (raw, {}))


class Checks(Real):
    """The correctness checks stay."""

    async def test_invalid_value_is_refused_and_changes_nothing(self):
        raw = p.read()[0]
        bad = raw.rstrip()[:-1].rstrip().rstrip(",") + ',\n  "notify": {"enabled": "maybe"}\n}\n'
        res = await self.ctl({"cmd": "config_apply", "raw": bad})
        self.assertFalse(res["ok"])
        self.assertEqual((res["key"], p.read()[0]), ("notify.enabled", raw))

    async def test_write_failure_is_reported_and_rolled_back(self):
        raw = p.read()[0]
        with patch.object(p, "save_good", side_effect=OSError("disk full")):
            res = await self.agent_set("notify.enabled", False)
        self.assertFalse(res["ok"], res)
        self.assertEqual((self.live("notify.enabled"), p.read()[0]), (True, raw))
        with patch.object(p, "save_good", side_effect=OSError("disk full")):
            res = await self.request(NAME)
        self.assertEqual(res["ok"], False)
        self.assertIsNone(notify.switch(self.host.preferences, NAME))

    async def test_a_fingerprint_key_that_changed_while_waiting_for_the_lock_is_a_conflict(self):
        """An owner's un-applied hand edit on a fingerprint key never rides along with an ordinary change."""
        async with self.host.config_apply_lock:
            job = asyncio.ensure_future(self.agent_set("notify.enabled", False))
            await asyncio.sleep(.2)
            p.put(self.host.preferences, "approval.timeout", 90)
        res = await job
        self.assertEqual((res["ok"], res["code"], res["keys"]), (False, "conflict", ["approval.timeout"]))
        self.assertIs(self.live("notify.enabled"), True)

    async def test_two_writers_at_once_both_land(self):
        await asyncio.gather(self.cli("notify", "--allow", "one"), self.cli("notify", "--allow", "two"),
                             self.request("three"))
        self.assertEqual([notify.switch(self.host.preferences, n) for n in ("one", "two", "three")], [True] * 3)

    async def test_bad_name(self):
        self.assertEqual(await self.request("task.x"), {"ok": False, "why": "shape"})


class Fingerprint(Real):
    """Agent J's own fingerprints stay, and the reply says what happened."""

    async def carded(self, key):
        self.pair()
        old, value = self.live(key), FINGERPRINT[key]
        self.assertNotEqual(old, value)
        res = await self.agent_set(key, value)
        self.assertEqual(res.get("code"), "owner_approval", res)
        ask, = self.host.asks.values()
        self.assertEqual([r["keys"] for r in self.log("ctl_config_card")], [key])
        self.assertTrue(ask.require_passkey)
        self.assertEqual(self.live(key), old)

    async def closed(self, key):
        self.pair()
        raw = p.read()[0]
        section, leaf = key.split(".")
        value = "false" if section == "security" else '"x"'
        res = await self.ctl({"cmd": "config_apply", "raw": raw.rstrip()[:-1].rstrip().rstrip(",")
                              + f',\n  "{section}": {{"{leaf}": {value}}}\n}}\n'})
        self.assertEqual((res["ok"], res["key"], p.read()[0]), (False, key, raw), res)
        self.assertTrue(uv_list.required("agentj config", {"changes": {key: "x"}}))
        self.assertTrue(key.startswith(ctl_auth.SECURITY_PREFIXES))

    async def test_pairing_and_binding_actions_still_ask(self):
        for tool in ("pair_device", "agentj unlink", "agentj revoke", "owner_hosts_set", "agentj secret send"):
            with self.subTest(tool=tool):
                self.assertTrue(uv_list.required(tool, {}))

    async def test_without_a_phone_the_reply_does_not_claim_a_card(self):
        res = await self.agent_set("agent.allow_docker", True)
        self.assertEqual((res["ok"], res["code"]), (False, "not_approved"), res)
        self.assertNotIn(CLAIMED, res["error"])
        self.assertIn("没有改动", res["error"])
        code, out = await self.cli("config", "set", "agent.allow_docker", "true")
        self.assertNotEqual(code, 0)
        self.assertNotIn(CLAIMED, out)

    async def test_full_access_reports_applied(self):
        self.pair()
        from agentj import approval_level

        async def allow(host, tool, inp, cwd, grant, *, receipt, **kw):
            receipt.update(reason="level_harness", approval_card_shown=False)
            return {"behavior": "allow", "updatedInput": inp}
        with patch.object(approval_level, "zero_card", return_value="g"), patch("agentj.list_approval.full_access_allow", allow):
            res = await self.agent_set("agent.allow_docker", True)
        self.assertTrue(res["ok"], res)
        self.assertIs(self.live("agent.allow_docker"), True)

    async def test_reload_of_a_refused_key_is_not_pending(self):
        p._write_private(p.path(), p.edit(p.read()[0], "agent.allow_docker", True).encode())
        res = await self.host.reload_config(trusted=False, by="agent")
        self.assertEqual((res["ok"], res["pending"], res.get("key")), (False, [], "agent.allow_docker"), res)
        self.assertFalse(self.live("agent.allow_docker"))


def _per_key(cls, prefix, method, keys):
    for key in keys:
        async def test(self, key=key):
            await getattr(self, method)(key)
        test.__name__ = f"test_{prefix}_" + key.replace(".", "_")
        setattr(cls, test.__name__, test)


_per_key(Groups, "direct", "direct", GROUPS)
_per_key(Fingerprint, "still_asks", "carded", FINGERPRINT)
_per_key(Fingerprint, "stays_closed", "closed", CLOSED)


if __name__ == "__main__":
    unittest.main()
