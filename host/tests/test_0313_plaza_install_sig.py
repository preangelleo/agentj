"""0313 plaza-install-sig (Jarvis dispatch 2026-12-07): the owner signs the plaza card once and the package installs.

M1 2026-12-07 17:50 / 17:52 JST: the owner signed both `agentj plaza` cards on the paired phone (approvals.log: device,
sign_pub, sig, approval_v 2), yet the install logged `permission_no_signature`. The signature was fine; the CLI caller was
not admitted as the owner's session. The card path raised a card it would refuse after the signature and reported
`no_signature`. Why the caller was not admitted (its helper process was born in a non-owner turn) no longer counts:
vr-cloud-owner-false-reject-1224 removed that rule, and the PTY-daemon exception to it.

Covered here: (1) no plaza card goes out when the request could not count, with the existing words for it; (2) a signed
allow whose asking session lapsed says `authority_changed`, not `no_signature`. Fake HOME via the market fixtures
(_hermetic); no network.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import unittest
from unittest import mock

import test_plaza_install_card as base
from agentj import application_ingress, humane, market, plaza_perms


class PlazaCard(base.CardFixture):
    """The CLI's `plaza_perm` request through serve_card, a real Host.ask and a signed synthetic phone."""
    INGRESS = "owner"

    def setUp(self):
        super().setUp()
        self.live = {"on": True}

    def req(self):
        return {"cmd": "plaza_perm", "name": "workflow-slim", "version": "1.0.0", "sha256": "c" * 64,
                "items": [{"kind": "tool", "name": "Bash"}, {"kind": "exec", "name": "Bash"}], "under": False}

    async def framed(self, handler, req, *args, **kw):
        if self.INGRESS is None:
            return await handler(self.host, req, *args, **kw)
        writer = mock.Mock()
        writer.is_closing.return_value = False
        with application_ingress._enter(self.host, writer, {}, lambda: self.live["on"], "native"):
            return await handler(self.host, req, *args, **kw)

    def run_card(self, before_answer=None):
        async def go():
            task = asyncio.create_task(self.framed(plaza_perms.serve_card, self.req()))
            for _ in range(200):
                await asyncio.sleep(0.002)
                if self.cards() or task.done():
                    break
            if self.cards() and not task.done():
                if before_answer:
                    before_answer()
                await self.host._app(self.s, self.phone.answer(self.cards()[-1], True))
            return await asyncio.wait_for(task, 2)
        self.host.ask_ttl = 1.0
        return asyncio.run(go())

    def test_signed_allow_counts_in_the_owner_frame(self):
        res = self.run_card()
        self.assertEqual(len(self.cards()), 1)
        self.assertIs(res["ok"], True, res)
        self.assertEqual(res["device"], self.phone.did)

    def test_no_card_when_the_request_could_not_count(self):
        self.INGRESS = None                                  # no live ingress frame: the M1 caller
        res = self.run_card()
        self.assertEqual(self.cards(), [], "no card the host would refuse after the owner signs")
        self.assertEqual(res, {"ok": False, "why": "application_ingress_unverified"})

    def test_signed_allow_after_the_session_lapsed_says_so(self):
        res = self.run_card(before_answer=lambda: self.live.update(on=False))
        self.assertEqual(len(self.cards()), 1)
        self.assertEqual(res, {"ok": False, "why": "authority_changed"}, "never 'no_signature' for a signed allow")

    def test_cli_words_for_both_refusals(self):
        for why in ("application_ingress_unverified", "authority_changed"):
            text = market._perm_refusal("workflow-slim", {"ok": False, "why": why})
            self.assertEqual(text, humane.template("plaza.install." + why, "zh") + " / "
                             + humane.template("plaza.install." + why, "en"))
            self.assertNotIn("权限确认没完成", text)
        self.assertIn("请主人自己说一次", humane.template("plaza.install.application_ingress_unverified", "zh"))


if __name__ == "__main__":
    unittest.main()
