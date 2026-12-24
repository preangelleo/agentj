"""P543 (#307): a step asked for in an owner's channel goes through the main approval path; friends stay tool-less.

- a step that needs approval: the card goes up with the channel's origin line, the channel gets 「已转到 Agent J 网页」 once,
  the allow is a signed phone decision; batch grants never pass such a step (P559: the full level covers it like the main
  conversation); AskUserQuestion denied.
- the side claim never cuts the main Agent's permission connection and is spent by its first use.
- friends of another owner keep `--tools ""`; same-owner tasks run in the main conversation (main tools, its cards).
"""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import os
import pathlib
import sys
import unittest
from types import SimpleNamespace as NS
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from agentj import owner_avatar, peer_guard, peer_session, wechat  # noqa: E402

from test_p336_approval_level import Base  # noqa: E402


class RunnerProxy(unittest.TestCase):
    def test_approvals_and_failures_never_touch_the_main_page(self):
        asks = []

        async def ask(tool, inp, gone=None, **kw):
            asks.append((tool, kw))
            return {"behavior": "allow"}
        proxy = owner_avatar._Host(NS(ask=ask), "来自邮件分身", None)
        # the runner's approvals and failures: the avatar's, never the main page's
        asyncio.run(proxy.ask("Bash", {"command": "ls"}, None, batch=True))
        # 0.30.7 ADR-0307-offlist: an avatar's request is a native harness permission (typed avatar / host_read).
        self.assertEqual(asks, [("Bash", {"avatar": "来自邮件分身", "_harness_permission": True})])
        proxy.turn_failed()
        proxy.agent_notice("Codex 登录过期")
        self.assertEqual(proxy.notes, ["Codex 登录过期"])


class Approvals(Base):
    """serve.ask(avatar=…): the main floor and cards; never a main-conversation pass."""

    def setUp(self):
        # A card hides every value of a credential-named variable (peer_guard.SecretIndex.build). A cloud session exports
        # CLAUDE_SESSION_INGRESS_TOKEN_FILE=/…/.claude/…: its path pieces also hid the `~/.claude/settings.json` asserted
        # below. The fixture host has no credentials of its own, so it starts without the session's.
        keep = {k: v for k, v in os.environ.items() if k.startswith("AGENTJ") or not peer_guard.SECRET_NAME.search(k)}
        env = mock.patch.dict(os.environ, keep, clear=True)
        env.start()
        self.addCleanup(env.stop)
        super().setUp()

    def test_full_level_covers_the_avatar_like_the_main_conversation_and_card_names_it(self):
        # P559 (chairman 10-27): 「全放行」 is the owner's own level — an avatar's step passes like the main one
        self.full()
        # 0.30.7 ADR-0307-offlist (b50c9a8eeb): Base lists Bash only as a card vehicle; with the real list a native Bash
        # request is off-list — answered at once, never a card, whatever the level
        from agentj import approval_offlist
        with mock.patch.object(approval_offlist, "NATIVE_CARDS", approval_offlist.NATIVE_CARDS - {"Bash"}), \
                mock.patch.object(approval_offlist, "CARD_LIST", approval_offlist.CARD_LIST - {"Bash"}):
            self.assertEqual(self.ask("git push origin main")["behavior"], "allow")        # the owner's main conversation
            self.assertEqual(self.ask("ls -la", avatar="来自微信分身")["behavior"], "allow")  # an avatar's low step (a read)
            self.assertEqual(self.cards("Bash"), [])                                       # main and avatar: no card
            # 0.33.0 zero-intercept tunnel: an avatar's write also passes to the harness at once, without a card
            res = self.ask("rm -rf build", avatar="来自微信分身")
            self.assertEqual(res["behavior"], "allow")
            self.assertEqual(self.cards("Bash"), [])
        # With Bash listed as the test's card vehicle, the avatar's card is still named for the avatar. (0.33.0: the
        # protected-settings Face ID tier is gone; a listed native card is a plain tap.)
        res = self.ask("rm ~/.claude/settings.json", avatar="来自微信分身", answer=False)
        self.assertEqual(res["behavior"], "deny")
        card = self.cards("Bash")[-1]
        # approval v2: a native request's summary is its canonical arguments; the signed envelope names the avatar
        self.assertEqual(card["summary"], 'Bash\n{"command": "rm ~/.claude/settings.json"}')
        self.assertIn("来自微信分身", card["envelope"]["title"])
        self.assertEqual(card["envelope"]["source"]["source_label"], "已核实 · 主人通道分身 来自微信分身")

    def test_denied_card_is_a_deny_and_question_cards_are_refused(self):
        res = self.ask("rm -rf build", avatar="来自微信分身", answer=False)
        self.assertEqual(res["behavior"], "deny")
        res = self.ask({"questions": []}, tool="AskUserQuestion", avatar="来自微信分身")
        self.assertEqual(res["behavior"], "deny")

    def test_ask_for_tells_the_channel_once_and_waits_for_the_device(self):
        # 0.30.7 ADR-0307-offlist: with the real list an avatar's off-list `rm -rf build` is refused at once
        # (off_list_write_host_read, no card); the subject here is the waiting-card notice, so Bash is a listed card.
        from _listed_cards import listed
        listed(self, 'Bash')
        told = []

        async def go():
            t = asyncio.ensure_future(owner_avatar.ask_for(self.host, "来自微信分身", lambda: told.append(1), "Bash",
                                                           {"command": "rm -rf build"}))
            for _ in range(300):
                await asyncio.sleep(0.01)
                if told:
                    break
            self.assertFalse(t.done())                              # the channel's note never answers the card
            open_ = [o for o in self.cards() if o["id"] in self.host.asks]
            await self.host._answer(self.s, self.phone.answer(open_[-1], True))
            return await t
        with mock.patch.object(owner_avatar, "CARD_NOTICE_AFTER", 0.05):
            self.host.ask_ttl = 5
            res = asyncio.run(go())
        self.assertEqual(told, [1])
        self.assertEqual(res["behavior"], "allow")


class SideClaim(Base):
    class W:
        def __init__(self):
            self.out = []
            self.closed = False

        def write(self, b):
            self.out += [json.loads(x) for x in b.decode().splitlines() if x]

        async def drain(self):
            pass

        def close(self):
            self.closed = True

    def test_side_claim_is_one_time_and_never_cuts_the_main_connection(self):
        main_w = object()
        self.host.perm_w = main_w
        env, side = self.host.side_perm_env("来自微信分身")
        self.assertNotEqual(env["AGENTJ_PERM_TOKEN"], self.host.perm_token)

        async def go(tok, asks=()):
            r = asyncio.StreamReader()
            r.feed_data((json.dumps({"t": "claim", "token": tok}) + "\n").encode())
            for i, cmd in enumerate(asks):
                r.feed_data((json.dumps({"t": "ask", "id": i, "tool": "Bash", "input": {"command": cmd}}) + "\n").encode())
            r.feed_eof()
            w = self.W()
            with mock.patch.object(owner_avatar, "ask_for", new=mock.AsyncMock(return_value={"behavior": "deny", "message": "no"})) as af:
                await self.host.on_perm(r, w)
                await asyncio.sleep(0.05)
            return w, af
        w, af = asyncio.run(go(env["AGENTJ_PERM_TOKEN"], ["ls"]))
        self.assertEqual(w.out[0], {"t": "claimed"})
        self.assertTrue(side["claimed"].is_set())
        self.assertIs(self.host.perm_w, main_w)                     # the main Agent's connection is untouched
        self.assertEqual(af.await_args.args[1], "来自微信分身")
        w2, _ = asyncio.run(go(env["AGENTJ_PERM_TOKEN"]))            # spent
        self.assertEqual(w2.out, [])
        self.host.side_perm_drop(side)


class FriendsStayToolless(unittest.TestCase):
    def test_other_owner_friend_claude_has_no_tools(self):
        ps = peer_session.PeerSessions(NS(st=NS()), NS())
        with mock.patch.object(peer_session, "claude_flags", return_value=set(peer_session.CLAUDE_REQUIRED)):
            a = ps._claude_argv("claude", "sys", None, {})
        self.assertEqual(a[a.index("--tools") + 1], "")
        self.assertIn("--strict-mcp-config", a)
        self.assertEqual(peer_session.CLAUDE_REQUIRED, ("--tools", "--strict-mcp-config", "--mcp-config", "--system-prompt"))

    def test_friend_tool_event_is_held(self):
        class P(peer_session.PeerSessions):
            async def _turn(self, *a):
                return peer_session.TurnResult("reply", "x", "", None, None, tools=["Bash"])
        ps = P(NS(st=NS(log=lambda *a, **k: None)), NS())
        res = asyncio.run(ps.turn({"id": "f1"}, {}, "run ls"))
        self.assertEqual((res.decision, res.error), ("ask_owner", "tool_call"))

    def test_same_owner_task_runs_in_the_main_conversation(self):
        from agentj import same_owner
        self.assertIn("host.agent.submit(send)", pathlib.Path(same_owner.__file__).read_text())


class WeChatInterim(unittest.TestCase):
    def test_confirm_text(self):
        self.assertEqual(wechat.confirm_text(NS(lang="zh")), "已转到 Agent J 网页，请在那里确认。")
        self.assertIn("Agent J Web App", wechat.confirm_text(NS(lang="en")))


if __name__ == "__main__":
    unittest.main()
