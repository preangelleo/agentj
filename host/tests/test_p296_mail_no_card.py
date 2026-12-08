"""P296 (Leo, 10-15): mail to the owner / to the allowlist goes without a phone card; everyone else still needs one.

- the owner's own addresses only → no card (approvals.log reason `owner_direct`); a second, non-allowlisted recipient → card;
- every recipient on the e-mail allowlist (any role) → no card (reason `allowlist`), outward filter unchanged;
- the attachment floor still refuses a credential file, card or no card;
- declined / timed out → `why: denied`, the CLI exits 1 and prints one plain sentence on stderr;
- the card offers non-allowlisted recipients as unticked boxes; ticked ones ride in the SAME signature (allow_add) and join
  the allowlist as guests; picks outside the offer, or unsigned, are refused (0313-open ruling 1: since ADR-uv-list the
  real Host raises no mail card and carries no offer — SignedPicks pins that; the friend-handoff UV card offers nothing);
- `agentj mail allow <address>` from inside an Agent waits for its card: not signed / declined → nothing changes, exit 1;
  allowed → applied, exit 0.
Local fake SMTP only (tests/mailfake.py).
"""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock
from unittest.mock import AsyncMock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from agentj import approvals, mail as M, wire  # noqa: E402
from mailfake import FakeSMTP  # noqa: E402
from test_p194_owner_direct import AGENT, ALLOW_ME, CODE, _Svc, body_of  # noqa: E402
from _testtmp import TEST_TMP  # noqa: E402

FRIEND = "friend@partner.example"
OTHER = "stranger@else.example"


def reasons(st):
    return [r["reason"] for r in approvals.read_log(st) if r["tool"] == "agentj mail send"]


class NoCard(_Svc):
    def allow(self, *rows):
        cfg = M.read_config(self.st)
        cfg["allow"] = cfg["allow"] + [{"addr": a, "role": "guest"} for a in rows]
        M.save_config(self.st, M.validate(cfg))

    async def test_owner_only_sends_without_a_card(self):
        res = await self.svc.agent_send({"to_owner": True, "subject": "报告", "body": "done"})
        self.assertTrue(res["ok"] and res["owner_direct"] and res["no_card"], res)
        self.ask.assert_not_awaited()      # P573 (#386-3, replaces P551 here): the owner mailing self needs no card
        self.assertEqual(self.smtp.sent[-1][1], [ALLOW_ME])

    async def test_a_second_recipient_brings_the_card_back(self):
        res = await self.svc.agent_send({"to": [OTHER], "to_owner": True, "subject": "s", "body": "b"})
        self.assertTrue(res["ok"], res)
        self.ask.assert_awaited_once()
        self.assertFalse(self.ask.await_args.kwargs.get("require_passkey", False))
        self.assertFalse(res["no_card"])

    async def test_allowlisted_recipient_needs_no_card_but_stays_outward(self):
        self.allow(FRIEND)
        res = await self.svc.agent_send({"to": [FRIEND], "subject": "s", "body": "电话 13812345678"})
        self.assertTrue(res["ok"] and not res["no_card"] and not res["owner_direct"], res)
        self.ask.assert_awaited_once()
        self.assertNotIn("13812345678", body_of(self.smtp.sent[-1][2]), "not the owner: still masked")
        self.assertFalse(self.ask.await_args.kwargs.get("require_passkey", False))
        self.ask.reset_mock()
        # one recipient off the list → the card again
        await self.svc.agent_send({"to": [FRIEND, OTHER], "subject": "s", "body": "b"})
        self.ask.assert_awaited_once()
        self.assertFalse(self.ask.await_args.kwargs.get("require_passkey", False))

    async def test_credential_attachment_still_refused_without_a_card(self):
        key = self.work / ".env"                 # a credential file by name (media.check key_file), as in test_p184
        key.write_text("K=v")
        res = await self.svc.agent_send({"to_owner": True, "subject": "s", "body": "b", "files": [str(key)]})
        self.assertEqual((res["ok"], res["why"]), (False, "file"), res)
        self.assertIn("key_file", res["detail"])
        self.ask.assert_not_called()
        self.assertEqual(self.smtp.sent, [])

    async def test_denied_says_so_plainly(self):
        self.ask.return_value = {"behavior": "deny"}
        res = await self.svc.agent_send({"to": [OTHER], "subject": "s", "body": "b"})
        self.assertEqual((res["ok"], res["why"]), (False, "denied"))
        self.assertIn("主人没在手机上确认", res["detail"])
        self.assertEqual(self.smtp.sent, [])

    async def test_ticked_recipients_join_the_allowlist_and_next_time_no_card(self):
        self.ask.return_value = {"behavior": "allow", "allow_add": [OTHER]}
        res = await self.svc.agent_send({"to": [OTHER], "subject": "s", "body": "b"})
        self.assertEqual(res["allowlisted"], [OTHER], res)
        row = next(r for r in M.read_config(self.st)["allow"] if r["addr"] == OTHER)
        self.assertEqual(row["role"], "guest")
        self.ask.reset_mock()
        res = await self.svc.agent_send({"to": [OTHER], "subject": "s2", "body": "b"})
        self.assertFalse(res["no_card"], res)
        self.ask.assert_awaited_once()
        self.assertFalse(self.ask.await_args.kwargs.get("require_passkey", False))

    async def test_unticked_stays_off_the_list(self):
        res = await self.svc.agent_send({"to": [OTHER], "subject": "s", "body": "b"})
        self.assertNotIn("allowlisted", res)
        self.assertFalse(any(r["addr"] == OTHER for r in M.read_config(self.st)["allow"]))


class SignedPicks(unittest.TestCase):
    """The real Host: `allow_add` must be signed with the allow and be an ordered subset of the card's own offer.

    0313-open ruling 1: ADR-uv-list (230e3d150f) and `uv_list.required()` — `agentj mail send` is not on the fingerprint
    list, so the explicit-list Host.ask raises no card for it (no UV, no 「加入白名单」 offer: Host.ask no longer carries
    `allow_offer`, the legacy engine that showed it was deleted in 23bf732d6a). The one listed exception is a handed
    friend turn's mail (`friend_handoff`, set host-side by agent_send): a UV card whose offer is empty, so every signed pick
    on it is refused like a pick outside the offer."""

    SUMMARY = "发邮件给：a@x.example、b@x.example\n标题：s"

    def setUp(self):
        from test_l1 import _state
        self.tmp = tempfile.TemporaryDirectory(prefix="p296s-", dir=TEST_TMP)
        self.addCleanup(self.tmp.cleanup)
        self.st = _state(self.tmp.name)
        self.sent = []

    def frames(self, t):
        return [o for _, o in self.sent if o.get("t") == t]

    def host_phone(self):
        from test_l1 import Phone, _owner_host as _host, _ready
        ph = Phone(self.st)
        from test_p57_passkey import Authenticator, pk_record
        self.auth = Authenticator(); self.st.set_passkey(ph.pub, pk_record(self.auth))
        host = _host(self.st, self.sent)
        s = _ready(host, ph)
        host.ask_ttl = 1
        return host, ph, s

    def run_card(self, answer):
        """The listed exception: a friend-handoff mail card (UV); `answer` replies to it."""
        from agentj import passkey
        host, ph, s = self.host_phone()

        async def go():
            t = asyncio.create_task(host.ask("agentj mail send", {"summary": self.SUMMARY, "friend_handoff": "一位好友"},
                                             batch=False, allow_offer=["a@x.example", "b@x.example"]))
            while not self.frames("ask") and not t.done():
                await asyncio.sleep(0.01)
            ask = self.frames("ask")[-1]
            self.assertIs(ask["passkey_required"], True)        # uv_list.required: friend_handoff mail keeps UV
            self.assertNotIn("allow_offer", ask)                # the offer is never carried to the card
            self.assertEqual(ask["envelope"]["controls"]["allow_offer"], [])
            obj = answer(ph, ask)
            if obj.get('ok'):
                card = next(a for a in host.asks.values() if a.rid == ask['id'])
                challenge = passkey.elevate_challenge(host.channel, ph.did, card.rid, card.pk_kind, card.rid, card.digest)
                obj['fa'] = self.auth.assert_(challenge, b'0', nonce=b'0')
            await host._app(s, obj)
            return await t
        return asyncio.run(go())

    @staticmethod
    def signed(ph, ask, picks, sign_picks=None):
        d = approvals.shown_digest(ask["tool"], ask["summary"])
        msg = approvals.signed_message(ph.channel, ph.did, ask["id"], "allow", d)
        msg += ("\n" + approvals.allow_add_line(picks if sign_picks is None else sign_picks)).encode()
        return {"t": "answer", "id": ask["id"], "ok": True, "allow_add": picks, "sig": wire.b64u(ph.sk.sign(msg))}

    TIMEOUT = {"behavior": "deny", "reason": "timeout", "outcome": "timeout",
               "message": "确认已过期，未执行 / Approval expired; no operation executed."}

    def test_signed_picks_come_back_and_verify_in_the_log(self):
        # 0313-open ruling 1: ADR-uv-list (230e3d150f) — mail send is not on the list: no card, so no picks come back.
        # Outside a live application request the ordinary Host command is refused without a card (ADR-0300); inside
        # one it runs without a card. Either way no UV and no offer.
        host, _ph, _s = self.host_phone()
        receipt = {}
        res = asyncio.run(host.ask("agentj mail send", {"summary": self.SUMMARY}, batch=False,
                                   allow_offer=["a@x.example", "b@x.example"], _receipt=receipt))
        self.assertEqual(res, {"behavior": "deny", "reason": "application_ingress_unverified",
                               "message": "No live authenticated application request; no operation executed."})
        self.assertEqual((receipt["reason"], receipt["approval_card_shown"]), ("application_ingress_unverified", False))
        self.assertEqual(self.frames("ask"), [])
        rec = approvals.read_log(self.st)[-1]
        self.assertEqual((rec["tool"], rec["decision"], rec["reason"], rec["device"]),
                         ("agentj mail send", "deny", "application_ingress_unverified", None))
        self.assertEqual(approvals.check_record(self.st, rec), "unsigned")
        from agentj import application_ingress
        from types import SimpleNamespace

        async def framed():
            with application_ingress._enter(host, SimpleNamespace(is_closing=lambda: False), b'', lambda: True, 'native'):
                return await host.ask("agentj mail send", {"summary": self.SUMMARY}, batch=False,
                                      allow_offer=["a@x.example"], _receipt=receipt)
        res = asyncio.run(framed())
        self.assertEqual(res, {"behavior": "allow", "updatedInput": {"summary": self.SUMMARY}})
        self.assertEqual((receipt["reason"], receipt["approval_card_shown"]), ("harness", False))
        self.assertEqual(self.frames("ask"), [])

    def test_picks_outside_the_offer_are_refused(self):
        # 0313-open ruling 1: on the only mail card left (friend_handoff, UV) the offer is empty — any pick is outside it.
        res = self.run_card(lambda ph, ask: self.signed(ph, ask, ["evil@x.example"]))
        self.assertEqual(res, self.TIMEOUT, "refused answer → the card times out")
        self.assertEqual([f["why"] for f in self.frames("answer_refused")], ["allow_add"])

    def test_picks_signed_differently_are_refused(self):
        res = self.run_card(lambda ph, ask: self.signed(ph, ask, ["a@x.example", "b@x.example"], sign_picks=["a@x.example"]))
        self.assertEqual(res, self.TIMEOUT)
        self.assertEqual([f["why"] for f in self.frames("answer_refused")], ["allow_add"])

    def test_plain_allow_without_picks_adds_nobody(self):
        res = self.run_card(lambda ph, ask: ph.answer(ask, True))
        self.assertEqual(res["behavior"], "allow")
        self.assertNotIn("allow_add", res)
        rec = approvals.read_log(self.st)[-1]
        self.assertEqual((rec["tool"], rec["reason"], rec.get("scope_sha256")), ("agentj mail send", "device", None))
        self.assertEqual(approvals.check_record(self.st, rec), "ok")


class AllowFromAgent(unittest.IsolatedAsyncioTestCase):
    """8': `agentj mail allow <address>` from inside an Agent only takes effect after the owner's signed card."""

    async def asyncSetUp(self):
        from test_l1 import _owner_host as _host, _state
        self.tmp = tempfile.TemporaryDirectory(prefix="p296a-", dir=TEST_TMP)
        self.addCleanup(self.tmp.cleanup)
        self.st = _state(self.tmp.name)
        self.host = _host(self.st, [])
        self.host.mail = M.Mail(self.host)
        self.base = M.blank_config()
        self.base.update(address=AGENT, allow=[{"addr": ALLOW_ME, "role": "owner"}])
        self.host.mail.set_config(self.base)
        self.out = []
        out = self.out

        class W:
            def write(self, b): out.append(json.loads(b))
            async def drain(self): pass
        self.w = W()
        self.wider = {**self.base, "allow": self.base["allow"] + [{"addr": FRIEND, "role": "guest"}]}

    def listed(self):
        return [r["addr"] for r in M.read_config(self.st)["allow"]]

    async def test_not_signed_does_not_apply(self):
        for ans in ({"behavior": "deny", "message": "timeout"}, {"behavior": "deny"}):
            self.host.ask = AsyncMock(return_value=ans)
            await self.host._ctl_mail(self.w, {"cfg": self.wider}, claimed=False)
            self.assertEqual((self.out[-1]["ok"], self.out[-1]["why"]), (False, "denied"))
            self.assertNotIn(FRIEND, self.listed())
        params=self.host.ask.await_args.args[1]
        self.assertIn(FRIEND,[r['addr'] for r in params['after']['allow']])
        self.assertTrue(self.host.ask.await_args.kwargs['always_ask'])   # P573: a button 全放行 still asks (was Face ID)

    async def test_signed_applies(self):
        self.host.ask = AsyncMock(return_value={"behavior": "allow"})
        await self.host._ctl_mail(self.w, {"cfg": self.wider}, claimed=False)
        self.assertTrue(self.out[-1]["ok"] and self.out[-1]["applied"], self.out[-1])
        self.assertIn(FRIEND, self.listed())

    async def test_owner_terminal_applies_without_a_card(self):
        self.host.ask = AsyncMock()
        await self.host._ctl_mail(self.w, {"cfg": self.wider}, claimed=True)
        self.assertFalse(self.out[-1]["ok"])
        self.assertNotIn(FRIEND,self.listed())
        self.host.ask.assert_awaited_once()
        self.assertTrue(self.host.ask.await_args.kwargs['always_ask'])   # P573: a button 全放行 still asks (was Face ID)


class CliExit(unittest.TestCase):
    """The CLI: declined → exit 1 + one plain sentence on stderr (both `send` and `allow`)."""

    def run_cli(self, argv, fake):
        from agentj import cli
        outb, errb = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory(prefix="p296c-", dir=TEST_TMP) as d, \
                mock.patch.dict(os.environ, {"AGENTJ_STATE_DIR": str(pathlib.Path(d) / "s")}), \
                contextlib.redirect_stdout(outb), contextlib.redirect_stderr(errb), \
                mock.patch.object(sys, "argv", ["agentj", *argv]), fake:
            try:
                cli.main()
                code = 0
            except SystemExit as e:
                code = e.code
        return code, json.loads(outb.getvalue()), errb.getvalue()

    def test_send_denied_exits_1_with_a_sentence(self):
        for detail, expected in ((None, "主人没在手机上确认，邮件没有发出"), ("x", "x")):
            with self.subTest(detail=detail):
                reply={"ok":False,"why":"denied", **({"detail":detail} if detail is not None else {})}
                fake=mock.patch("agentj.elevate.client_request",return_value=reply)
                code,res,err=self.run_cli(["mail","send","--to",OTHER,"--subject","s","--body","b","--json"],fake)
                self.assertEqual((code,res["why"]),(1,"denied"))
                self.assertIn(expected,err)

    def test_send_ok_exits_0(self):
        fake = mock.patch("agentj.elevate.client_request", return_value={"ok": True, "sent": [ALLOW_ME], "owner_direct": True})
        code, res, err = self.run_cli(["mail", "send", "--to-owner", "--subject", "s", "--body", "b", "--json"], fake)
        self.assertEqual((code, err), (0, ""))

    def test_allow_denied_exits_1(self):
        fake = mock.patch("agentj.names.ctl_call", return_value={"ok": False, "why": "denied", "keys": ["allow+" + FRIEND]})
        code, res, err = self.run_cli(["mail", "allow", FRIEND, "--guest", "--json"], fake)
        self.assertEqual(code, 1)
        self.assertIn("白名单", err)

    def test_allow_applied_exits_0(self):
        fake = mock.patch("agentj.names.ctl_call", return_value={"ok": True, "applied": True})
        code, res, _ = self.run_cli(["mail", "allow", FRIEND, "--guest", "--json"], fake)
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
