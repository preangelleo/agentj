"""0.31.1: every harness's failure in the owner's own turn is that turn's reply in the main chat.

The phone files a bare system notice under background activity (phone-activity.activityKind: k=sys), so a failed or
silent turn on the owner's page ended as 「（无文字回复）」 and looked stuck. 0.31.0 fixed the kernel harness only; here
Claude Code, Codex, OpenCode, Kimi and Qwen each fail through their own adapter's failure entry on the real Host (its
`_accept`, `agent_turn_start`, `agent_turn_end`, history). Same three review findings as the kernel version: the owner
page is an allow-list (src.k phone / host), the failure sentence is not proof that the Agent answered, and every other
source (channel guests, tasks, background) keeps the notice. The fixture HOME is throw-away (_hermetic)."""
import _hermetic  # noqa: F401
import unittest
from unittest import mock

import test_031_model_live as base



class EveryHarness(unittest.IsolatedAsyncioTestCase):
    asyncSetUp, accepted, paged = (base.FailureIsTheTurnsReply.asyncSetUp, base.FailureIsTheTurnsReply.accepted,
                                 base.FailureIsTheTurnsReply.paged)

    def host(self, kind, **cfg):
        from agentj import agent
        from test_l1 import _host
        h = _host(self.st, [])
        h.lang = "zh"
        h.agent = agent.make(h, {**h.agent_cfg, "kind": kind, "dir": str(self.work), "fence": False, **cfg})
        h.telegram = h.mail = h.wechat = None       # the reply outlets: test_031_model_live.test_channel_outlets_…
        return h

    async def turn(self, h, send, fire):
        """One turn on the real Host; `fire` is the harness's own failure entry. → (page, new non-turn pages, failed)."""
        h.agent.cur_send = send
        before = set(h.hist.turns)
        h.agent_turn_start(send.text, send)
        h.agent_said_at = 5.0
        r = fire(h.agent)
        if hasattr(r, "__await__"):
            await r
        failed = h.cur_failed
        h.agent_turn_end()
        h.agent.cur_send = None
        self.assertEqual(h.agent_said_at, 5.0, "the failure sentence is not proof that the Agent answered")
        extra = [(t["src"]["k"], t["reply"]["text"]) for i, t in h.hist.turns.items() if i not in before and i != send.turn]
        return h.hist.get(send.turn), extra, failed

    async def check(self, kind, fire, needle, **cfg):
        """Owner's phone and desktop pages: the sentence is the reply, the turn fails, no system page. A telegram guest and
        a task page: the reply stays empty and the sentence is a separate system notice, as before."""
        for who in ("phone", "host"):
            with self.subTest(kind=kind, page=who):
                h = self.host(kind, **cfg)
                send = await self.accepted(h) if who == "phone" else self.paged(h, {"k": "host", "name": "主机", "text": "hi"})
                page, extra, failed = await self.turn(h, send, fire)
                self.assertIn(needle, page["reply"]["text"])
                self.assertEqual((page["src"]["k"], page["end"], extra, failed), (who, "failed", [], True))
        from agentj import provenance
        for who in ("telegram", "task"):
            with self.subTest(kind=kind, page=who):
                h = self.host(kind, **cfg)
                send = (await self.accepted(h, "telegram", provenance.telegram_owner(7)) if who == "telegram"
                        else self.paged(h, {"k": "task", "text": "hi"}))
                page, extra, failed = await self.turn(h, send, fire)
                self.assertEqual((page["reply"]["text"], len(extra), failed), ("", 1, True))
                self.assertEqual(extra[0][0], "sys")
                self.assertIn(needle, extra[0][1])

    async def test_claude_code_result_error(self):
        def fire(a):
            with mock.patch.object(a, "_unsupported_model", return_value=False):
                a.on_event({"type": "result", "is_error": True, "subtype": "error_during_execution",
                            "result": "API Error: 429 rate_limit_error"})
        await self.check("claude", fire, "429")

    async def test_codex_failed_turn(self):
        def fire(a):
            a.tid = "thread-1"
            a._on_note("turn/completed", {"threadId": "thread-1", "turn": {
                "id": "t1", "status": "failed", "error": {"message": "unexpected status 503 Service Unavailable"}}})
        await self.check("codex", fire, "Codex")

    async def test_opencode_provider_error(self):
        def fire(a):
            a.sid = "ses_1"
            a.on_event({"type": "session.error", "properties": {"sessionID": "ses_1", "error": {
                "name": "APIError", "data": {"statusCode": 503, "message": "upstream unavailable"}}}})
        await self.check("opencode", fire, "", model="zhipuai/glm-5.3")

    async def test_kimi_quota_used(self):
        await self.check("kimi", lambda a: a._limit_hit("429 monthly quota exceeded"), a_hint("kimi"))

    async def test_qwen_login_needed_carries_the_login_mark_onto_the_owner_page(self):
        await self.check("qwen", lambda a: a._login_needed("401 Unauthorized"), a_hint("qwen"))
        import time
        from types import SimpleNamespace
        from agentj import provenance
        for who in ("phone", "telegram"):
            with self.subTest(page=who):
                h = self.host("qwen")
                h.auth_rescue = SimpleNamespace(signal=lambda *a, **k: None,      # the login rescue already classified it
                                                pending_login=({"agent": "qwen", "why": "expired"}, time.monotonic()))
                send = await self.accepted(h) if who == "phone" else await self.accepted(
                    h, "telegram", provenance.telegram_owner(7))
                before = set(h.hist.turns)
                page, extra, _ = await self.turn(h, send, lambda a: a._login_needed("401 Unauthorized"))
                marked = [t for i, t in h.hist.turns.items() if (i not in before or i == send.turn) and t.get("login")]
                self.assertEqual([t["id"] for t in marked], [send.turn] if who == "phone" else
                                 [i for i in h.hist.turns if i not in before and i != send.turn],
                                 "「重新登录」 sits under the page that says it")
                self.assertIsNone(h.auth_rescue.pending_login, "the mark is not left for an unrelated later notice")

    async def test_a_turn_that_ends_in_seconds_without_a_word(self):
        from agentj import provenance
        for who in ("phone", "telegram"):
            with self.subTest(page=who):
                h = self.host("codex")
                send = await self.accepted(h) if who == "phone" else await self.accepted(
                    h, "telegram", provenance.telegram_owner(7))
                page, extra, failed = await self.turn(h, send, lambda a: None)
                said = "一个字也没回"
                if who == "phone":
                    self.assertIn(said, page["reply"]["text"])
                    self.assertEqual((page["end"], extra, failed), ("failed", [], False))
                else:
                    self.assertEqual(page["reply"]["text"], "")
                    self.assertEqual(len(extra), 1)
                    self.assertIn(said, extra[0][1])

    async def test_a_recovery_notice_keeps_its_card(self):
        h = self.host("opencode")
        page, extra, _ = await self.turn(h, await self.accepted(h), lambda a: a.fail_notice("会话断了", recovery=True))
        self.assertEqual((page["reply"]["text"], [k for k, _ in extra]), ("", ["sys"]))


    async def test_background_runners_never_write_the_owners_page(self):
        """Security r1 H1: a scheduled task (persist=False), the owner's avatar (owner_avatar._Host) and a busy dispatch
        (its Proxy is that _Host) share the real Host while the owner's turn is open: their failures stay theirs."""
        from agentj import owner_avatar
        from agentj.agent_codex import CodexAgent
        failed = {"threadId": "thread-9", "turn": {"id": "t9", "status": "failed", "error": {"message": "upstream 500"}}}
        for who in ("task", "avatar"):
            with self.subTest(runner=who):
                h = self.host("codex")
                send = await self.accepted(h)
                h.agent.cur_send = send
                h.agent_turn_start(send.text, send)
                cfg = {**h.agent_cfg, "kind": "codex", "dir": str(self.work), "fence": False}
                wrapped = owner_avatar._Host(h, {"kind": "wechat", "role": "guest"}, None) if who == "avatar" else h
                runner = CodexAgent(wrapped, cfg, persist=False) if who == "task" else CodexAgent(wrapped, cfg)
                runner.tid = "thread-9"
                before = set(h.hist.turns)
                runner._on_note("turn/completed", failed)
                self.assertEqual(h.hist.get(send.turn)["reply"]["text"], "", "the owner's page is untouched")
                if who == "avatar":
                    self.assertFalse(h.cur_failed, "the owner's turn did not fail")
                    self.assertEqual(len(wrapped.notes), 1)
                    self.assertFalse(wrapped.owner_failure("x"))
                else:
                    self.assertEqual([t["src"]["k"] for i, t in h.hist.turns.items() if i not in before], ["sys"])
                h.agent_turn_end()

    async def test_a_live_send_from_someone_else_vetoes_the_page_label(self):
        """Security r1 L1: the page says phone, but the Host's own Send says a telegram guest — the notice path."""
        from agentj import provenance
        h = self.host("codex")
        send = await self.accepted(h)
        send.source = provenance.email_guest("guest@example.com")
        page, extra, _ = await self.turn(h, send, lambda a: a.fail_notice("Codex 没有接这条消息（x）。"))
        self.assertEqual((page["reply"]["text"], [k for k, _ in extra]), ("", ["sys"]))

    async def test_the_silent_turn_line_keeps_the_source_veto_in_production_order(self):
        """Security r2 N1: the queue loop clears agent.cur_send before agent_turn_end; the Host keeps the turn's Send."""
        from agentj import provenance
        for source, reply in ((provenance.email_guest("guest@example.com"), False), (provenance.phone(), True)):
            with self.subTest(source=source["kind"]):
                h = self.host("codex")
                send = await self.accepted(h)
                send.source = source
                before = set(h.hist.turns)
                h.agent.cur_send = send
                h.agent_turn_start(send.text, send)
                h.agent.cur_send = None                   # agent.py: `self.cur_send = None` then `host.agent_turn_end()`
                h.agent_turn_end()
                page = h.hist.get(send.turn)
                extra = [t["src"]["k"] for i, t in h.hist.turns.items() if i not in before and i != send.turn]
                self.assertEqual((bool(page["reply"]["text"]), extra), (reply, [] if reply else ["sys"]))
                self.assertIsNone(h.__dict__.get("_turn_send"))

    async def test_a_failed_turn_is_not_context_for_the_external_avatar(self):
        """Security r1 L2: channel_context hands main-window turns to the avatar's reviewer; a failed one is left out."""
        from types import SimpleNamespace
        from agentj import channel_context
        h = self.host("codex")
        page, _, _ = await self.turn(h, await self.accepted(h, words="ask one"), lambda a: a.fail_notice("Codex 退出了（1）"))
        ok = h.hist_add({"k": "phone", "text": "ask two"}, "answer two", "done")
        seen = []

        async def turn(_who, _auth, payload):
            seen.append(payload)
            return SimpleNamespace(error=True)
        ch = SimpleNamespace(h=h, store=None, clock=lambda: 1e10, closed=False, context_reviewer=SimpleNamespace(turn=turn))
        self.assertIsNone(await channel_context.request(ch, "what's up"))
        self.assertIn("answer two", seen[0])
        self.assertNotIn("Codex 退出了", seen[0])
        self.assertNotIn("ask one", seen[0])
        self.assertEqual((page["end"], ok["end"]), ("failed", "done"))


def a_hint(kind):
    return {"kimi": "Kimi", "qwen": "Qwen"}[kind]


if __name__ == "__main__":
    unittest.main()
