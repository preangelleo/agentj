"""R-0089 (paid ticket st_K1zM): an Agent's `agentj support ask|report|feedback` and `agentj feedback send` first put the
exact redacted text on the paired phone (signed question card: 提交 / 修改 / 取消); only 提交 sends.
`support.auto_submit` true keeps the old direct send. Real Host + real elevate socket + real CLI child, fake desk."""
import _hermetic  # noqa: F401
import asyncio
import json

from agentj import approvals, support, wire
from test_0311_support_always_send import SECRET, TICKET, AlwaysSend


class Preview(AlwaysSend):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.remote.p33 = True
        self.host.preferences.setdefault("support", {}).pop("auto_submit", None)

    def agent(self, mode, kind="claude"):
        a = super().agent(mode, kind)
        if mode != "shared":
            a.status = "idle"           # a real Agent has one; status_changed() reads it when the card opens
        return a

    def cards(self):
        return [o for _cid, o in self.events if isinstance(o, dict) and o.get("t") == "question"]

    async def card(self, n=1):
        for _ in range(400):
            if len(self.cards()) >= n:
                return self.cards()[n - 1]
            await asyncio.sleep(0.025)
        self.fail("no preview card reached the phone")

    def answer(self, card, picks):
        action = "cancel" if picks is None else "answer"
        sig = self.phone.sk.sign(approvals.question_message(self.phone.channel, self.phone.did, card["id"], action,
                                                            card["qs"], picks))
        obj = {"id": card["id"], "sig": wire.b64u(sig), **({"cancel": True} if picks is None else {"pick": picks})}
        self.host._q_answer(self.remote, obj)

    async def via_card(self, picks, *argv):
        task = asyncio.ensure_future(self.cli(*argv))
        card = await self.card(len(self.cards()) + 1)
        self.assertEqual(self.posts, [], "nothing reaches the desk while the card is open")
        self.answer(card, picks)
        return card, await task

    async def test_default_shows_card_and_cancel_sends_nothing(self):
        self.agent("independent")
        card, (rc, out, err) = await self.via_card([[3]], "support", "ask", "Synthetic question about relay", "--wait", "0")
        self.assertEqual(rc, support.EXIT_BLOCKED, out + err)
        self.assertIn("NOT SENT", out)
        self.assertIn("cancel", out)
        self.assertEqual([o["l"] for o in card["qs"][0]["o"]], ["提交", "修改", "取消"])
        _card, (rc, out, err) = await self.via_card(None, "support", "report", "--kind", "bug", "Synthetic bug", "--wait", "0")
        self.assertEqual(rc, support.EXIT_BLOCKED, out + err)
        self.assertEqual(self.posts, [])
        from agentj import support_outbox
        self.assertEqual(support_outbox.entries(self.st), [])

    async def test_edit_returns_the_owner_text_and_sends_nothing(self):
        self.agent("independent")
        _card, (rc, out, err) = await self.via_card(["Please drop the second paragraph"], "support", "feedback",
                                               "Synthetic feedback", "--wait", "0")
        self.assertEqual(rc, support.EXIT_BLOCKED, out + err)
        self.assertIn("Please drop the second paragraph", out)
        _card, (rc, out, err) = await self.via_card([[2]], "support", "feedback", "Synthetic feedback", "--wait", "0")
        self.assertEqual(rc, support.EXIT_BLOCKED, out + err)
        self.assertIn("chat", out)
        self.assertEqual(self.posts, [])

    async def test_submit_sends_exactly_the_previewed_redacted_text(self):
        self.agent("independent")
        card, (rc, out, err) = await self.via_card([[1]], "support", "ask", f"login fails, my key is token={SECRET} now",
                                              "--wait", "0")
        self.assertEqual(rc, support.EXIT_PENDING, out + err)
        self.assertIn(TICKET, out)
        self.assertEqual(len(self.posts), 1)
        shown = card["qs"][0]["h"]
        self.assertNotIn(SECRET, shown)
        self.assertNotIn(SECRET, json.dumps(self.posts))
        self.assertEqual(shown, self.posts[0]["body"])

    async def test_feedback_send_alias_is_previewed_too(self):
        self.agent("independent")
        from test_feedback import DRAFT
        draft = self.root / "draft.json"
        draft.write_text(json.dumps(DRAFT))
        card, (rc, out, err) = await self.via_card([[1]], "feedback", "send", str(draft))
        self.assertEqual(rc, support.EXIT_PENDING, out + err)
        self.assertEqual(card["qs"][0]["h"], self.posts[0]["body"])

    async def test_full_access_level_still_previews(self):
        from unittest.mock import patch
        self.agent("independent")
        with patch("agentj.approval_level.level", return_value="harness"):
            _card, (rc, out, err) = await self.via_card([[3]], "support", "ask", "Synthetic question", "--wait", "0")
        self.assertEqual(rc, support.EXIT_BLOCKED, out + err)
        self.assertEqual(self.posts, [])

    def test_agent_cannot_switch_the_preview_off_without_uv(self):
        from agentj import uv_list
        self.assertTrue(uv_list.required("agentj config", {"changes": {"support.auto_submit": True}}))

    async def test_auto_submit_setting_sends_without_card(self):
        self.agent("independent")
        self.host.preferences["support"]["auto_submit"] = True
        await self.sends_every_command("auto_submit")
        self.assertEqual(self.cards(), [])

    async def test_no_signing_device_sends_as_before(self):
        self.agent("independent")
        devices = json.loads(self.st.devices_path.read_text())
        for d in devices.values():
            d.pop("sk", None)
        self.st.devices_path.write_text(json.dumps(devices))
        self.assertEqual(self.host._approvers(), [])
        rc, out, err = await self.cli("support", "ask", "Synthetic question", "--wait", "0")
        self.assertEqual(rc, support.EXIT_PENDING, out + err)
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.cards(), [])

    async def test_product_fault_report_is_not_previewed(self):
        self.agent("independent")
        await self.cli("support", "ask", "product-fault config invalid-config at:heartbeat.interval_minutes", "--wait", "0")
        self.assertEqual(self.cards(), [])


def load_tests(loader, tests, pattern):          # only this file's cases, not the inherited always-send ones
    return loader.suiteClass(Preview(n) for n in sorted(vars(Preview)) if n.startswith("test_"))
