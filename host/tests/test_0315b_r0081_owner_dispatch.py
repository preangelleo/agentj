"""R-0081 on a real Host: a registered owner channel's own forward is an owner turn that may register a busy dispatch
ticket (12-09 17:35: 「评估派单被拒」); an ordinary hook notice may not; fingerprint operations still open the owner's card;
ending the registration ends the ticket. Real Ed25519 + WebAuthn registration proof (test_p57 Authenticator)."""
import _hermetic  # noqa: F401,I001
import json
import tempfile
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

from cryptography.hazmat.primitives.asymmetric import ed25519

from agentj import approvals, automation_grant, hook_service, hooks, provenance
import test_0313_dispatch_binding as binding
from test_0315b_r0081_owner_channel import MAIN, SENDER, cgroup, default_secret, sign_card, unit_file, unit_props
from _testtmp import TEST_TMP
from test_p57_passkey import Authenticator, pk_record

TOOL = "agentj hook owner-channel"


class OwnerChannelDispatch(binding.Binding):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.end_turn()
        st, auth, ed = self.host.st, Authenticator(), ed25519.Ed25519PrivateKey.generate()
        sign_key, passkey_of = st.sign_key, st.passkey_of_device
        st.sign_key = lambda d: ed.public_key().public_bytes_raw() if d == "owner-phone" else sign_key(d)
        st.passkey_of_device = lambda d: pk_record(auth) if d == "owner-phone" else passkey_of(d)
        channel, ask = st.config()["channel"], self.host.ask

        async def card(tool, inp, **kw):
            if tool != TOOL:
                return await ask(tool, inp, **kw)
            info, rec = sign_card(ed, auth, "rid-owner-channel-%d" % len(self.signed), "owner-phone", inp["summary"], channel=channel)
            self.signed.append(info["rid"])
            approvals.record(st, **rec)
            return {"behavior": "allow", "grant_info": info}
        self.signed = []
        tmp = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.proc = Path(tmp.name) / "proc"
        unit_file()
        cgroup(self.proc, MAIN, SENDER, ppid=1)
        cgroup(self.proc, 5151, SENDER)
        self.host.ask = card
        self.svc = self.host.hooks = hook_service.HookService(self.host)
        self.svc.ensure_net = lambda: None
        self.svc.main_up = AsyncMock(return_value=True)
        for p in (patch.object(automation_grant, "owner_facts", return_value=(True, False)),
                  patch.object(automation_grant, "owner_turn", return_value=True),
                  patch.object(hook_service, "PROC", str(self.proc), create=True),
                  patch.object(hook_service, "_unit_show", lambda unit, run=None: unit_props(), create=True),
                  patch.object(hook_service, "_pidfd_alive", lambda fd: fd == "fixture-pidfd", create=True),
                  patch.object(hook_service, "_outside_agent", return_value=True, create=True)):
            p.start()
            self.addCleanup(p.stop)
        res = await self.svc.cli({"t": "create", "hook": {"preset": "hmac", "name": "x-chat-inbox", "life": "ttl",
                                                          "target": "main", "e2e": True}})
        self.assertTrue(res["ok"], res)
        self.hook, self.key = self.svc.store.get(res["hook"]["id"]), res["secret"].encode()
        default_secret(self.hook, self.key)

    async def deliver(self):
        """The X Bot's `agentj hook forward`: the Send it produces becomes the current turn."""
        self.agent.cur_send = None
        body = json.dumps({"text": "这篇长文值得做，派单给衔书评估", "at": time.time()}).encode()
        hd, _ = hooks.sign_test(self.hook, self.key, body, time.time())
        hook_service._PEER.set(5151)
        if hasattr(hook_service, "_PEER_FD"):
            hook_service._PEER_FD.set("fixture-pidfd")
        res = await self.svc.cli({"t": "forward", "id": self.hook["id"], "body": body.decode(), "headers": hd})
        self.assertEqual(res["status"], 200, res)
        send = self.agent.cur_send
        self.assertIsNotNone(send, "the delivery was handed to the main Agent")
        self.host.agent_turn_start(send.text, send)
        self.table[901] = 900, 900, "3", self.host.busy.launch.open[0] + .1
        return send

    async def test_owner_channel_delivery_can_dispatch(self):
        self.assertTrue((await self.svc.cli({"t": "owner", "id": "x-chat-inbox", "on": True, "sender": SENDER}))["ok"])
        send = await self.deliver()
        src = provenance.normalize(send.source)
        self.assertEqual((src.get("kind"), src.get("name")), ("hook", "x-chat-inbox"))
        self.assertIsNone(getattr(send, "hook_notice", None))
        _, result = await self.call("Bash", {"command": "~/bin/dispatch-ceo --unit review --prompt-file brief.md"})
        self.assertEqual("allow", result["behavior"])
        ticket = self.register()
        self.assertTrue(ticket["ok"], ticket)
        self.spawn(902)
        self.assertTrue(self.claim(ticket)["ok"])

    async def test_ordinary_hook_notice_dispatch_is_refused(self):
        self.assertTrue((await self.svc.cli({"t": "owner", "id": "x-chat-inbox", "on": True, "sender": SENDER}))["ok"])
        await self.deliver()
        self.assertTrue(self.register()["ok"], "positive control")
        self.end_turn()
        self.assertTrue((await self.svc.cli({"t": "owner", "id": "x-chat-inbox", "on": False}))["ok"])
        self.svc._to_agent(hooks.envelope("zh", self.hook, {"id": "d000000000001", "enc": "utf8", "body": "{}"}, "main"),
                           self.hook["id"], hooks.input_source(self.hook, {"enc": "utf8", "body": "{}"}))
        send = self.agent.cur_send
        self.assertTrue(getattr(send, "hook_notice", None))
        self.host.agent_turn_start(send.text, send)
        self.table[901] = 900, 900, "4", self.host.busy.launch.open[0] + .1
        self.assertFalse(self.register()["ok"])

    async def test_fingerprint_operation_still_opens_the_owner_card(self):
        self.assertTrue((await self.svc.cli({"t": "owner", "id": "x-chat-inbox", "on": True, "sender": SENDER}))["ok"])
        await self.deliver()
        self.host.ask_ttl = 0.05
        before = len(self.cards())
        typed, result = await self.call("Bash", {"command": "stripe charges create --amount 100 --currency usd"})
        self.assertEqual(typed["type"], "owner_channel")
        self.assertEqual("deny", result["behavior"])           # nobody answered within ask_ttl
        self.assertEqual(before + 1, len(self.cards()), "a fingerprint card was opened")
        self.assertTrue(self.cards()[-1]["passkey_required"])

    async def test_ending_the_registration_ends_its_ticket(self):
        self.assertTrue((await self.svc.cli({"t": "owner", "id": "x-chat-inbox", "on": True, "sender": SENDER}))["ok"])
        await self.deliver()
        ticket = self.register()
        self.assertTrue(ticket["ok"], ticket)
        await self.svc.cli({"t": "rotate", "id": self.hook["id"], "grace": 0})      # the secret changed: registration void
        self.spawn(902)
        self.assertFalse(self.claim(ticket)["ok"])
        self.assertFalse(self.register()["ok"])


for _name in [n for n in vars(binding.Binding) if n.startswith("test_")]:
    setattr(OwnerChannelDispatch, _name, None)        # only this module's cases (the parent's run in their own module)


if __name__ == "__main__":
    import unittest
    unittest.main()
