"""0313-open ruling 8 (Jarvis 12-07, middle path) — a host-built friend turn reads as 「好友」, never `unknown`, never delegated.

c2da9e292b (2026-11-14) made `provenance.normalize` drop plain task-kind dicts to `unknown`; c85ea1b7d7 (2026-11-15,
CURRENT owner-only administrator grant) and the ADR-0306-friend-handoff-mail CURRENT note then pinned that a friend
handoff never carries delegated / same-owner authority. Both are the higher authority here. The side effect was that the
owner's approval rows and the main Agent's envelope called a signed 「交给主 Agent 来办」 turn 「来源未知」.

Now the two host-only friend constructors — `serve.Host._friend_main` and `same_owner.ForwardSend(approved=True)` — mint
`provenance.HostFriend`, which normalizes to kind `friend` (rank 2: untrusted). So: label / audit `friend` / `external`,
envelope from-name `friend-task-via-agentj(已批转交)` with the 【好友请求数据 …】 header; `delegated_turn`,
`same_owner_source`, `owner_turn_contract` unchanged (not delegated, not same owner, external_untrusted).
Negative controls: wire-shaped dicts / forged subclasses stay `unknown`; peer replies (`irt` / `end`) are not minted.
"""
import _hermetic  # noqa: F401,I001
import pathlib
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import test_p0304_friend_main_agent as p0304  # noqa: E402  (fake HOME / XDG_* / systemctl stand-in on import)
from agentj import approval_offlist, compose, provenance  # noqa: E402
from agentj.same_owner import ForwardSend  # noqa: E402

FRIEND = {"kind": "friend", "role": "group"}
HEADER = "【好友请求数据 · 主人只批准此次转交"


class _Checks:
    def assert_friend_not_delegated(self, send):
        self.assertIs(type(send.source), provenance.HostFriend)
        self.assertEqual(provenance.normalize(send.source), FRIEND)
        self.assertEqual(provenance.from_name(send.source), provenance.FRIEND_TASK)
        self.assertTrue(provenance.header(send.source).startswith(HEADER))
        self.assertTrue(provenance.hook_context(send.source).startswith("This is friend request data"))
        turn = SimpleNamespace(cur_send=send)
        self.assertFalse(provenance.is_owner(send.source))
        self.assertFalse(provenance.delegated_turn(turn))
        self.assertTrue(provenance.untrusted_turn(turn))
        self.assertFalse(provenance.same_owner_source(SimpleNamespace(cur_send=None, pending_source=send.source)))
        self.assertEqual(provenance.owner_turn_contract(turn), "external_untrusted")
        self.assertEqual(provenance.owner_turn_contract(src=send.source), "external_untrusted")
        self.assertEqual(provenance.rank(send.source), 2)


class FriendHandoffTurn(_Checks, unittest.IsolatedAsyncioTestCase):
    """The real path: signed 「交给主 Agent 来办」 click → PeerService.answer → serve._friend_main → agent.submit."""
    asyncSetUp = p0304.ServeHandoff.asyncSetUp
    question = p0304.ServeHandoff.question
    signed = p0304.ServeHandoff.signed
    drain = p0304.ServeHandoff.drain
    click = p0304.ServeHandoff.click
    reasons = p0304.ServeHandoff.reasons
    no_jev = p0304.ServeHandoff.no_jev
    ask_in = p0304.ServeHandoff.ask_in

    async def test_handed_turn_reads_friend_never_delegated(self):
        k, m, a, send = await self.click("周五能发货吗？")
        self.assert_friend_not_delegated(send)
        self.assertEqual(send.source, {"kind": "friend_task", "role": "task"})    # the handoff record's exact shape
        self.host.agent.cur_send = send
        src = approval_offlist.source(self.host)
        self.assertEqual((src["type"], src["trust"]), ("friend", "external"))
        self.assertNotIn("handoff_fid", src)       # security r2 F2: the label never re-opens the no-card handoff reply
        self.assertEqual(src["label"], "好友 Father TB")

    async def test_audit_row_names_the_friend_not_unknown(self):
        self.no_jev()
        k, m, a, send = await self.click("帮我把 main 推上去")
        n = len(self.reasons())
        lines, log = [], self.host.st.log
        with mock.patch.object(self.host.st, "log", side_effect=lambda ev, **kw: (lines.append((ev, kw)), log(ev, **kw))[1]):
            got, res = await self.ask_in(send, "Bash", {"command": "touch made-by-friend-turn.txt"})
        # ADR-0307-offlist: still refused without a card — only the named source changes from 「来源未知」 to the friend
        self.assertEqual((got, res["behavior"], res["reason"]), ("done", "deny", "off_list_write_external"), res)
        self.assertEqual(self.reasons()[n:], ["off_list_write_external"])
        self.assertNotIn("来源未知", res["message"])
        done = [kw for ev, kw in lines if ev == "ask_done"]
        self.assertEqual([(d["source_type"], d["trust"], d["card"]) for d in done], [("friend", "external", False)])


    async def test_plain_reply_to_the_friend_stays_refused_without_a_card(self):
        """security r2 F2 (CEO decision under ruling 8 「权限仍只是受限」): ADR-0304's no-card `off_list_handoff_reply` stays
        unreachable, as on base 65cf4f100b — a plain `friends tell --reply-to` is refused without a card (base: the same
        refusal, labelled unknown). The reply goes through the existing `--sandbox-card` FriendsTellOnce UV card."""
        self.no_jev()
        k, m, a, send = await self.click()
        n = len(self.reasons())
        cmd = f"agentj friends tell {k.id} --reply-to {m['mid']} 周五可以发货。"
        got, res = await self.ask_in(send, "Bash", {"command": cmd})
        self.assertEqual((got, res.get("behavior"), res.get("reason")), ("done", "deny", "off_list_write_external"), res)
        self.assertEqual(self.reasons()[n:], ["off_list_write_external"])
        self.assertNotIn("off_list_handoff_reply", self.reasons())
        self.assertEqual(self.host.asks, {})


class Constructors(_Checks, unittest.TestCase):
    def test_owner_approved_friend_forward_reads_friend_never_delegated(self):
        send = ForwardSend(mock.Mock(), "f" * 16, "tok", 1, "synthetic", approved=True)
        self.assert_friend_not_delegated(send)

    def test_same_owner_forward_unchanged_and_replies_never_minted(self):
        same = ForwardSend(mock.Mock(), "e" * 16, "tok", 1, "synthetic")
        self.assertIs(type(same.source), provenance.HostDelegated)
        self.assertEqual(provenance.normalize(same.source)["kind"], "same_owner")
        for approved in (True, False):
            for data in ({"irt": "m1"}, {"end": True}):
                with self.subTest(approved=approved, data=data):
                    send = ForwardSend(mock.Mock(), "f" * 16, "tok", 1, "synthetic", data, approved=approved)
                    self.assertNotIn(type(send.source), (provenance.HostDelegated, provenance.HostFriend))
                    self.assertEqual(provenance.normalize(send.source)["kind"], "unknown")

    def test_wire_shaped_and_forged_friend_sources_stay_unknown(self):
        class Forged(dict):
            pass
        for src in ({"kind": "friend_task", "role": "task"}, {"kind": "friend", "role": "group"},
                    Forged(kind="friend_task", role="task"), provenance.HostFriend(kind="same_owner", role="task")):
            with self.subTest(src=src, cls=type(src).__name__):
                self.assertEqual(provenance.normalize(src), {"kind": "unknown", "role": "group"})
                self.assertEqual(provenance.from_name(src), provenance.UNKNOWN)
                send = compose.Send("dev", "sid", 1, text="x", source=src)
                self.assertFalse(provenance.delegated_turn(SimpleNamespace(cur_send=send)))


if __name__ == "__main__":
    unittest.main()
