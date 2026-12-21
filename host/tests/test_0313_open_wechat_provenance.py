"""0313-open ruling 9 — an owner-confirmed WeChat / held-channel transfer keeps its typed source.

c2da9e292b (2026-11-14) made `provenance.normalize` drop every task-kind source that is not the host-held
`HostDelegated` token to `unknown` (a wire / transcript dict cannot claim delegated authority). `provenance.wechat_task`
— whose only caller is the host's own `wechat.HandoffSend` — still returned a plain dict, so after the owner signed the
transfer card the main Agent's envelope said `untrusted-via-agentj(来源不明)` instead of `wechat-via-agentj(微信请求数据)`,
the 【微信请求数据 · 主人仅确认转交 …】 header was gone, and the prompt hook said "a source Agent J could not verify". That
is provenance information the product visibly lost, so per ruling 9 the product is restored (P501 contract: not the
owner, a delegated / untrusted turn).

Negative controls: a wire-shaped dict or a forged dict subclass with the same kind stays `unknown`; the autonomous
(level=harness) transfer stays automation data.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock

from agentj import approvals, compose, elevate_grant, google_api, provenance, trust_taint
from agentj.wechat import HandoffSend
import test_offlist_zero_cards_0307 as offlist

HEADER = "【微信请求 · 主人转交"   # 0.33.0 neutral header (was 【微信请求数据 · 主人仅确认转交 …】)


def _channel():
    return SimpleNamespace(store=SimpleNamespace(data={"generation": 1}))


class WechatHandoffSource(unittest.TestCase):
    def test_signed_transfer_is_typed_wechat_task(self):
        send = HandoffSend(_channel(), {"turn": 7, "id": "r1"}, "wechat_handoff synthetic")
        self.assertIs(type(send.source), provenance.HostDelegated)
        self.assertEqual(provenance.normalize(send.source), {"kind": "wechat_task", "role": "task"})
        self.assertEqual(provenance.from_name(send.source), provenance.WECHAT_TASK)
        self.assertTrue(provenance.header(send.source).startswith(HEADER))
        self.assertTrue(provenance.hook_context(send.source).startswith("WeChat request handed over by the owner."))
        self.assertIn('from-name="' + provenance.WECHAT_TASK + '"', provenance.envelope("main", "x", send.source))
        self.assertFalse(provenance.is_owner(send.source))
        self.assertIsNone(provenance.owner_channel(send.source))
        turn = SimpleNamespace(cur_send=send)
        self.assertTrue(provenance.delegated_turn(turn))
        self.assertTrue(provenance.untrusted_turn(turn))

    def test_mail_and_telegram_held_transfers_use_the_same_constructor(self):
        for via, by in (("mail", "Email"), ("telegram", "Telegram")):
            with self.subTest(via=via):
                send = HandoffSend(_channel(), {"turn": 9, "id": "r3", "source": via}, "x")
                self.assertEqual((send.by, provenance.from_name(send.source)), (by, provenance.WECHAT_TASK))

    def test_autonomous_transfer_stays_automation_data(self):
        send = HandoffSend(_channel(), {"turn": 8, "id": "r2"}, "x", autonomous=True)
        self.assertEqual(provenance.normalize(send.source), provenance.automation("held-channel-data"))
        self.assertFalse(provenance.delegated_turn(SimpleNamespace(cur_send=send)))

    def test_wire_shaped_and_forged_sources_stay_unknown(self):
        class Forged(dict):
            pass
        for src in ({"kind": "wechat_task", "role": "task"}, Forged(kind="wechat_task", role="task")):
            with self.subTest(cls=type(src).__name__):
                self.assertEqual(provenance.normalize(src), {"kind": "unknown", "role": "group"})
                self.assertEqual(provenance.from_name(src), provenance.UNKNOWN)
                self.assertEqual(provenance.owner_turn_contract(src=src), "external_untrusted")
                send = compose.Send("dev", "sid", 1, text="x", source=src)
                self.assertFalse(provenance.delegated_turn(SimpleNamespace(cur_send=send)))


# ---------------------------------------------------------------------------------------------------------------------
# 0313-open ruling 9 residual (Jarvis 12-07 accepted the surface the restored wechat_task source re-opens; pinned here so
# it cannot move silently). A held-channel handoff turn is delegated (`provenance.delegated_turn`) but never the owner:
# reads that the delegated gate admits run without a card; host-side changes go through the same-owner request; every
# outbound send stays refused / tainted exactly as today; an owner sudo grant is never reused. Real Host, real
# list_approval, synthetic state / HOME / device (the 0307 off-list matrix fixture).
SEND_CMDS = {"mail send": "agentj mail send --to someone@example.com --subject s --body b",
             "friends tell": "agentj friends tell " + "f" * 16 + " hello",
             "gmail send": "agentj google gmail send --to someone@example.com --subject s --body b"}


class WechatHandoffResidual(offlist._Matrix):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.send = HandoffSend(_channel(), {"turn": 7, "id": "r1"}, "wechat_handoff synthetic")
        self.h.agent.cur_send = self.send
        self.mark = trust_taint.turn_start(self.h, self.send)      # what Host.agent_turn_start does for this Send
        self.asked = []
        real = self.h.ask

        async def spy(tool, inp, *args, **kw):
            res = await real(tool, inp, *args, **kw)
            self.asked.append((tool, bool(kw.get("always_ask")), (res or {}).get("behavior"), (res or {}).get("reason")))
            return res
        self.h.ask = spy

    def test_turn_is_delegated_channel_data_never_the_owner(self):
        self.assertTrue(provenance.delegated_turn(self.h.agent))
        self.assertFalse(provenance.owner_speaking(self.h.agent))
        self.assertEqual(self.mark, {"state": "external_read", "kind": "channel"})

    async def test_gmail_read_only_runs_without_a_card(self):
        # ruling 9 residual: gmail_search / gmail_get pass google_api.refusal (delegated turn) and are not in TOOLS → no card
        for op, req in (("gmail_search", {"query": "synthetic"}), ("gmail_get", {"id": "m1"})):
            with self.subTest(op=op):
                self.assertNotIn(op, google_api.TOOLS)
                self.assertIsNone(google_api.refusal(self.h.agent, self.h, op, {"t": "google_api", "op": op, **req}))
                with mock.patch.object(google_api, "ready", return_value=True), \
                        mock.patch.object(google_api, "run", return_value={"ok": True, "synthetic": op}) as run:
                    got = await google_api.serve(self.h, self.st, {"t": "google_api", "op": op, **req})
                self.assertEqual((got, run.call_count, self.asked, self.h.asks), ({"ok": True, "synthetic": op}, 1, [], {}))

    async def test_contacts_read_runs_without_a_card_and_the_edit_card_gate_admits_the_turn(self):
        cs = self.h.elevate.contacts
        self.assertEqual(await cs.agent({"op": "list"}), {"ok": True, "count": 0, "contacts": []})
        self.assertEqual(await cs.agent({"op": "find", "q": "synthetic"}), {"ok": True, "q": "synthetic", "contacts": []})
        self.assertEqual(await cs.agent({"op": "get", "id": "nobody"}), {"ok": False, "why": "not_found"})
        self.assertEqual((self.asked, self.h.asks, cs.cards), ([], {}, {}))
        # contacts_serve.card's turn gate (owner_speaking or delegated_turn): the handed turn is not refused as
        # group_source; it opens the owner's own contact card (the owner saves or drops it), never an approval card.
        task = asyncio.create_task(cs.agent({"op": "card", "contact": {"name": "Synthetic Bob"}}))
        for _ in range(400):
            if cs.cards or task.done():
                break
            await asyncio.sleep(.005)
        self.assertFalse(task.done())
        self.assertEqual([c["mode"] for c in cs.cards.values()], ["new"])
        cs.end_all("stopped")
        self.assertEqual((await task).get("result"), "stopped")
        self.assertEqual((self.asked, self.h.asks), ([], {}))

    async def test_heartbeat_and_imessage_changes_take_the_same_owner_request(self):
        for svc, req, summary in ((self.h.heartbeat, {"op": "off"}, "Same owner: heartbeat off"),
                                  (self.h.imessage, {"op": "set", "key": "synthetic", "value": 1}, "Same owner: imessage set")):
            with self.subTest(summary=summary):
                calls = []
                ask = self.h.ask

                async def spy(tool, inp, **kw):
                    calls.append((tool, inp.get("summary"), inp.get("request")))
                    return await ask(tool, inp, **kw)
                with mock.patch.object(self.h, "ask", side_effect=spy):
                    got = await svc.handle(dict(req))
                self.assertEqual(calls, [("AgentJSameOwnerAction", summary, req)])
                # Host.ask answers it on the ordinary host-command path (ADR-0307: not on the card list): no live
                # authenticated application request → refused, nothing changed, no card.
                self.assertEqual((got["ok"], got["why"]), (False, "denied"))
                self.assertEqual(self.asked[-1], ("AgentJSameOwnerAction", False, "deny", "application_ingress_unverified"))
        self.assertEqual(self.h.asks, {})

    async def test_outbound_sends_stay_refused_and_tainted(self):
        # the turn carries the channel mark and every send shape is outbound for it (trust_taint.escalates' inputs)
        for name, cmd in SEND_CMDS.items():
            with self.subTest(taint=name):
                self.assertTrue(trust_taint.outbound("Bash", {"command": cmd}))
        self.assertEqual(trust_taint.ingress_kind(self.send), "channel")
        # the Agent's own command: native shell request audited, no card, every entry
        for name, cmd in SEND_CMDS.items():
            for entry in ("claude", "flagged", "unflagged"):
                with self.subTest(command=name, entry=entry):
                    n = len(approvals.read_log(self.st))
                    kind, behavior = await self.run_one(entry, self.send, None, "Bash",
                                                        {"command": "cd " + str(self.cwd) + " && " + cmd})
                    self.assertEqual((kind, behavior), ("none", "allow"))
                    self.assertEqual([r.get("reason") for r in approvals.read_log(self.st)[n:]], ["harness"])   # 0.33.0 tunnel
        # the host executors behind them still ask the owner (no ingress here → refused before any card or send)
        self.asked.clear()
        with mock.patch.object(google_api, "ready", return_value=True), \
                mock.patch.object(google_api, "run", return_value={"ok": True}) as run:
            got = await google_api.serve(self.h, self.st, {"t": "google_api", "op": "gmail_send", "to": ["someone@example.com"],
                                                           "subject": "s", "body": "b"})
        # vr-card-precheck-0313: Gmail send is refused before it reaches Host.ask, with its own reason
        self.assertEqual((got["ok"], got["why"], run.call_count), (False, "application_ingress_unverified", 0))
        cs = self.h.elevate.contacts
        cfg = {"address": "me@example.com", "smtp": {"host": "smtp.example.com"}}
        with mock.patch.object(cs, "mail_state", return_value=(cfg, "synthetic", None)):
            got = await cs.agent_send({"to": ["someone@example.com"], "subject": "s", "body": "b"})
        self.assertEqual((got["ok"], got["why"]), (False, "denied"))
        self.assertEqual(self.asked, [("agentj mail send", False, "deny", "application_ingress_unverified")])
        self.assertEqual(self.h.asks, {})

    def test_owner_sudo_grant_is_never_reused(self):
        self.assertIsNone(elevate_grant._owner_binding(self.h))


if __name__ == "__main__":
    unittest.main()
