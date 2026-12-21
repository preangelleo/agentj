"""A new Host, signed Settings requests, and the actual poll loop. Only loopback mail."""
import _hermetic  # noqa: F401
import asyncio
import email
import email.policy
import imaplib
import secrets
import smtplib
from types import SimpleNamespace
from unittest.mock import Mock, patch

from agentj import approval_jev, mail, provenance
from mailfake import FakeIMAP, FakeSMTP, mail as message
import test_p503_policy as policy

BOX = "inbox@example.test"
OWNER = "Owner@corp.example"
ALLOW = [{"addr": OWNER.lower(), "role": "owner"}]


class FreshInstall(policy.HostExecution):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.assertEqual(mail.read_config(self.st), mail.blank_config())
        self.h.agent_cfg = {"dir": self.tmp.name}
        self.h.agent = SimpleNamespace(kind="claude", status="idle", halting=False, submit=Mock())
        self.h.ask_ttl = .2
        self.enterContext(patch.object(self.h, "push_notify"))
        self.enterContext(patch.object(approval_jev, "available", return_value=False, create=True))
        self.value = secrets.token_hex(8)
        self.imap = FakeIMAP(BOX, self.value)
        self.smtp = FakeSMTP(BOX, self.value)
        self.addCleanup(self.imap.close)
        self.addCleanup(self.smtp.close)
        # Retain the Gmail preset, login, authentication pin, and all protocol operations.
        self.enterContext(patch.object(imaplib, "IMAP4_SSL",
                                       lambda *a, **kw: imaplib.IMAP4("127.0.0.1", self.imap.port, timeout=3)))
        self.enterContext(patch.object(smtplib, "SMTP_SSL",
                                       lambda *a, **kw: smtplib.SMTP("127.0.0.1", self.smtp.port,
                                                                     local_hostname="localhost", timeout=3)))
        self.poller = asyncio.create_task(self.h.mail.run())
        self.addAsyncCleanup(self.stop_loop)
        await asyncio.sleep(0)

    async def stop_loop(self):
        self.h.stopping.set()
        self.h.mail.wake.set()
        await asyncio.wait_for(self.poller, 5)

    def letter(self, tag, sender=OWNER):
        return self.imap.add(message(frm=sender, to=BOX, subject="test", body="test",
                                     ar="mx.google.com; dmarc=pass header.from=corp.example",
                                     msgid=f"<{tag}@corp.example>"))

    async def request(self, kind, cfg=None):
        rid = secrets.token_hex(8)
        obj = {"t": kind, "r": rid}
        if cfg is not None:
            obj["cfg"] = cfg
        if kind in ("mail_set", "mail_test"):
            obj["authorization"] = policy.MailPhoneUV.authorize(self, kind, cfg)
        await self.h.on_mail(self.session, kind, obj)
        async with asyncio.timeout(6):
            while True:
                for _, response in self.sent:
                    if response.get("t") == "mail_res" and response.get("r") == rid:
                        return response
                await asyncio.sleep(.01)

    async def wizard(self):
        self.letter("old")
        self.assertTrue((await self.request("mail_set", {"preset": "gmail", "address": BOX}))["ok"])

        await self.enter_key()
        result = await self.request("mail_test")
        self.assertTrue(result["ok"])
        self.assertEqual(result["view"]["config"]["auth_servid"], "mx.google.com")
        self.assertFalse(result["view"]["config"]["enabled"])
        self.assertFalse(self.smtp.sent)

    async def test_connection_and_allow_alone_stay_off_then_enable_ignores_history(self):
        await self.wizard()
        added = await self.request("mail_set", {"allow": ALLOW})
        self.assertTrue(added["ok"])
        self.assertFalse(added["view"]["config"]["enabled"])
        before = self.letter("while-off")
        self.assertEqual((await self.request("mail_check"))["why"], "off")
        self.assertIsNone(mail.read_state(self.st)["last_uid"])
        self.assertFalse(self.imap.fetched)
        enabled = await self.request("mail_set", {"enabled": True})
        self.assertTrue(enabled["view"]["last_ok"])
        self.assertEqual(mail.read_state(self.st)["last_uid"], before)
        self.assertFalse(self.imap.fetched)
        self.h.agent.submit.assert_not_called()

    async def test_first_owner_after_signed_enable_reaches_main_and_replies_once(self):
        await self.wizard()
        enabled = await self.request("mail_set", {"allow": ALLOW, "enabled": True})
        self.assertTrue(enabled["ok"])
        self.letter("unlisted", "owner+tag@corp.example")
        first = self.letter("first")
        # Advance the poll timer without reloading the Host or calling check by hand.
        self.h.mail.wake.set()
        async with asyncio.timeout(6):
            while mail.read_state(self.st)["last_uid"] != first:
                await asyncio.sleep(.01)
        self.h.agent.submit.assert_called_once()
        self.assertEqual(mail.read_state(self.st)["counts"]["not_allowed"], 1)
        send = self.h.agent.submit.call_args.args[0]
        self.assertEqual(send.source, provenance.email_owner(OWNER))
        turn = self.h.hist.get(send.turn)
        self.assertEqual(turn["src"]["k"], "email")
        self.h.hist.update(send.turn, text="Test received.", end="done")
        self.h.cur_turn = send.turn
        self.h.mail.completed(turn)
        self.assertEqual(await asyncio.gather(*self.h.mail.sending), ["sent"])
        self.h.mail.completed(turn)
        await self.request("mail_check")
        self.assertEqual(len(self.smtp.sent), 1)
        _, recipients, raw = self.smtp.sent[0]
        self.assertEqual(recipients, [OWNER])
        self.assertEqual(email.message_from_bytes(raw, policy=email.policy.default)["In-Reply-To"],
                         "<first@corp.example>")

    async def test_allow_signature_cannot_switch_on_receiving(self):
        await self.wizard()
        signed = policy.MailPhoneUV.authorize(self, "mail_set", {"allow": ALLOW})
        await self.h.on_mail(self.session, "mail_set", {"r": "a"*16, "authorization": signed,
                                                        "cfg": {"allow": ALLOW, "enabled": True}})
        self.assertFalse(self.sent[-1][1]["ok"])
        self.assertFalse(mail.read_config(self.st)["enabled"])
        self.assertFalse(mail.read_config(self.st)["allow"])

    async def test_bad_search_never_baselines_at_zero_or_replays_old_mail(self):
        await self.wizard()
        with patch.object(imaplib.IMAP4, "uid", return_value=("OK", [b"1 junk"])):
            result = await self.request("mail_set", {"allow": ALLOW, "enabled": True})
            self.assertEqual(result["view"]["error"], "imap_select")
            self.assertIsNone(result["view"]["last_ok"])
            self.assertIsNone(mail.read_state(self.st)["last_uid"])
        retry = await self.request("mail_test")
        self.assertTrue(retry["ok"])
        self.assertTrue(retry["view"]["last_ok"])
        self.assertIsNone(retry["view"]["error"])
        self.assertEqual(mail.read_state(self.st)["last_uid"], 1)
        self.assertFalse(self.imap.fetched)
        self.h.agent.submit.assert_not_called()

    async def test_account_change_during_first_check_discards_old_cursor(self):
        import threading
        await self.wizard()
        started, resume = threading.Event(), threading.Event()
        fetch = mail.fetch_new

        def delayed(*args):
            result = fetch(*args)
            started.set()
            if not resume.wait(5):
                raise TimeoutError
            return result

        with patch.object(mail, "fetch_new", delayed):
            pending = asyncio.create_task(self.request("mail_set", {"allow": ALLOW, "enabled": True}))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 4))
                other = await self.request("mail_set", {"enabled": False, "preset": "gmail",
                                                        "address": "another@example.test"})
                self.assertTrue(other["ok"])
            finally:
                resume.set()
            self.assertEqual((await pending)["why"], "stale")
        self.assertIsNone(mail.read_state(self.st)["last_uid"])
        self.assertIsNone(mail.read_state(self.st)["last_ok"])
        self.h.agent.submit.assert_not_called()


    async def enter_key(self):
        async def enter(card):
            return await asyncio.to_thread(card["sink"], bytearray(self.value.encode()))

        with patch.object(self.h.elevate, "request", side_effect=enter):
            result = await self.request("mail_key")
        self.assertEqual(result["verify"], "ok")
        return result

    async def test_enabled_before_key_empty_inbox_is_ready_on_key_receipt(self):
        self.assertTrue((await self.request("mail_set", {"preset": "gmail", "address": BOX}))["ok"])
        self.assertTrue((await self.request("mail_set", {"allow": ALLOW, "enabled": True}))["ok"])
        self.assertIsNone(mail.read_state(self.st)["last_uid"])
        saved = await self.enter_key()
        self.assertTrue(saved["view"]["last_ok"])
        self.assertEqual(mail.read_state(self.st)["last_uid"], 0)
        self.letter("after-key")
        self.assertTrue((await self.request("mail_check"))["ok"])
        self.h.agent.submit.assert_called_once()

    async def test_cli_on_waits_for_baseline_after_approval(self):
        from unittest.mock import AsyncMock
        await self.wizard()
        await self.request("mail_set", {"allow": ALLOW})
        with patch.object(self.h, "ask", new=AsyncMock(return_value={"behavior": "allow"})) as ask, \
                patch.object(self.h, "_ctl_send", new=AsyncMock()) as reply:
            await self.h._ctl_mail(None, {"cfg": {"enabled": True}}, claimed=True)
        self.assertTrue(ask.await_args.kwargs["always_ask"])
        self.assertTrue(reply.await_args.args[1]["applied"])
        self.assertEqual(mail.read_state(self.st)["last_uid"], 1)
        self.letter("after-cli")
        self.assertTrue((await self.request("mail_check"))["ok"])
        self.h.agent.submit.assert_called_once()

    async def test_connection_retry_only_establishes_cursor(self):
        await self.wizard()
        # Isolate the test request from the regular background poller's own work.
        await self.stop_loop()
        mail.save_config(self.st, dict(mail.read_config(self.st), enabled=True))
        with patch.object(self.h.mail, "recover") as recover, patch.object(self.h.mail, "reconcile_read") as mark:
            result = await self.request("mail_test")
            self.assertTrue(result["ok"])
            self.assertTrue(result["view"]["last_ok"])
            recover.assert_not_awaited()
            mark.assert_not_awaited()
        self.assertEqual(mail.read_state(self.st)["last_uid"], 1)
        self.assertFalse(self.imap.fetched)
        self.assertFalse(self.smtp.sent)
