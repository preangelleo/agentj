"""vr-cloud-pending-cards-1224 (PROTOCOL §10.2c): confirmations nobody dealt with stay in one list, kept by the host.

Five sources in, five ways out, what never enters, restart, two remotes at once (20 rounds each), pages that are gone."""
import _hermetic  # noqa: F401,I001  (never the real ~/.local/state; see _hermetic.py)
import asyncio
import json
import os
import pathlib
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from agentj import history, pair_card, pending_cards as pc, provenance, reply_cards, serve, wire  # noqa: E402

from test_l1 import Phone, _host, _state  # noqa: E402

ROUNDS = 20
OWNER = {"k": "phone", "text": "看一下"}
CONFIRM = '```agentj\n{"component":"confirm","title":"发布","message":"现在发布吗","choices":["发布","先不发"]}\n```'
CHOOSE = ('```agentj\n{"component":"choose","title":"选配色","questions":[{"label":"主色","type":"single","options":["灰","米"]}]}\n```')
FORM = '```agentj\n{"component":"form","title":"填地址","fields":[{"id":"addr","label":"地址","type":"text"}]}\n```'
RUN = "在 Agent J 主机上运行：\n\n```sh\nagentj doctor\n```"


def sid() -> str:
    return wire.b64u(os.urandom(16))


class _Agent:
    kind, halting, cur_send = "claude", False, None

    def __init__(self):
        self.got = []

    def submit(self, send):
        self.got.append(send)
        send.state = "delivered"

    def passthrough(self, name):
        return False


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.st = _state(self.tmp.name)
        self.ph, self.pad = Phone(self.st), Phone(self.st, "平板")

    def boot(self):
        sent = []
        host = _host(self.st, sent)
        host.agent = _Agent()
        for cid, p, name in ((11, self.ph, "手机"), (12, self.pad, "平板")):
            host.sessions[cid] = serve.Session(cid=cid, state="ready", device=p.did, name=name, pub=p.pub, p33=True,
                                                provenance=provenance.phone())
        return host, host.sessions[11], host.sessions[12], sent

    def ask(self, host, text="发布吗？\n[发布](reply:发布) [先不发](reply:先不发)", src=None, **kw):
        return host.hist_add(dict(src or OWNER), text, kw.pop("end", "done"), **kw)["id"]

    async def say(self, host, s, sent, x, text="发布", **extra):
        with mock.patch.object(host, "_setup_round_trip", new=mock.AsyncMock()), \
                mock.patch.object(host, "_model_set_flush", new=mock.AsyncMock()):
            await host.on_say(s, {"t": "say", "sid": x, "text": text, "ts": 0, **extra})
            for _ in range(20):
                await asyncio.sleep(0)
        return [o for _, o in sent if o.get("t") == "say_res" and o.get("sid") == x][-1]

    @staticmethod
    def ids(host):
        return [x["id"] for x in host.pend.rows()]


class Sources(Base):
    def test_each_source_is_one_row(self):
        async def go():
            host, *_ = self.boot()
            for text, kind, title in (
                    ("先说结论。\n要现在发布吗？\n\n[发布](reply:发布) · [先不发](reply:先不发)\n\n[改天](reply:改天)", "reply", "要现在发布吗？"),
                    (RUN, "run", "在 Agent J 主机上运行： agentj doctor"),
                    ("看看这个\n\n" + CONFIRM, "component", "看看这个"), (CHOOSE, "component", "选配色"), (FORM, "component", "填地址")):
                tid = self.ask(host, text)
                row = host.pend.rows()[-1]
                self.assertEqual((row["id"], row["kind"], row["title"]), (tid, kind, title))
            self.assertEqual(len(host.pend.rows()), 5, "one page is one row")
            tid = self.ask(host, "", form={"id": "f_1", "state": "open", "title": "出差单"})
            self.assertEqual((host.pend.rows()[-1]["kind"], host.pend.rows()[-1]["title"]), ("form", "出差单"))
            host.hist_update(tid, form={"id": "f_1", "state": "answered", "title": "出差单"})
            self.assertNotIn(tid, self.ids(host))
        asyncio.run(go())

    def test_open_question_and_put_away_approval(self):
        async def go():
            host, s, _, sent = self.boot()
            host.agent = None
            loop = asyncio.get_running_loop()
            q = serve.Question("ab" * 16, [{"q": "用哪套配色？", "h": "", "m": False, "o": [{"l": "灰", "d": ""}]}], "d", 1e12, loop.create_future())
            host.questions[q.qid] = q
            host.status_changed()
            self.assertEqual([(x["kind"], x["title"]) for x in host.pend.rows()], [("question", "用哪套配色？")])
            q.fut.set_result(("answer", [0], None, None, None))
            host.questions.pop(q.qid)
            host.status_changed()
            self.assertEqual(host.pend.rows(), [])

            def card(rid, **kw):
                a = serve.Ask(rid, kw.pop("tool", "Bash"), "rm build", "d", {}, "i", 1e12, loop.create_future(), **kw)
                host.asks[rid] = a
                return a
            a = card("r1")
            self.assertEqual(host.pend.rows(), [], "an open card nobody put away is still on the screen")
            await host.pend.on_phone(s, {"t": "pend_fold", "id": "r1"})
            self.assertEqual([x["id"] for x in host.pend.rows()], ["a:r1"])
            card("r2", require_passkey=True)
            card("r3", tool=pair_card.TOOL)
            card("r4", cred="read")
            for rid in ("r2", "r3", "r4", "nope", None, 7):
                await host.pend.on_phone(s, {"t": "pend_fold", "id": rid})
            self.assertEqual([x["id"] for x in host.pend.rows()], ["a:r1"], "fingerprint, pairing and key cards stay out")
            a.fut.set_result(("allow", None, None, None))
            self.assertEqual(host.pend.rows(), [])
        asyncio.run(go())

    def test_what_never_enters(self):
        async def go():
            host, *_ = self.boot()
            btn = "[好](reply:好)"
            for text, src in (("都做完了，没有问题要你定。", None), ("```\n" + btn + "\n```", None), ("> " + btn, None), ("用 `" + btn + "` 这种写法", None),
                              ("```sh\nagentj doctor\n```", None), ("不要在 Agent J 主机上运行：\n\n```sh\nagentj doctor\n```", None),
                              ("```agentj\n{\"component\":\"steps\",\"title\":\"进度\",\"items\":[{\"label\":\"测\",\"status\":\"done\"}]}\n```", None),
                              ("```agentj\n{\"component\":\"confirm\"}\n```", None), ("[修复](settings:do/repair)", None),
                              (btn, {"k": "sys", "text": ""}), (btn, {"k": "cmd", "text": "/x"}), (btn, {"k": "task", "text": ""}), (btn, {"k": "friend_report"}),
                              (RUN, {"k": "wechat", "text": "x"}), (RUN, {"k": "phone", "text": "x", "quote": {"id": 1}})):
                self.ask(host, text, src)
            self.ask(host, btn, end="open")
            self.assertEqual(host.pend.rows(), [])
            self.ask(host, btn, {"k": "task", "via": "same-owner", "text": ""})
            self.assertEqual(len(host.pend.rows()), 1, "the owner's other device: this Agent's own turn")
        asyncio.run(go())

    def test_old_pages_are_not_dug_up_and_streaming_waits_for_the_end(self):
        async def go():
            h = history.History(self.st)
            h.add(OWNER, "旧问题？\n[好](reply:好)", "done")
            host, *_ = self.boot()
            self.assertEqual(host.pend.rows(), [])
            tid = self.ask(host, "", end="open")
            host.hist_update(tid, append="要发吗？\n[发](reply:发)")
            self.assertEqual(host.pend.rows(), [])
            host.hist_update(tid, end="done")
            self.assertEqual(self.ids(host), [tid])
        asyncio.run(go())

    def test_title(self):
        long = "这件事" * 60
        for text, title in (("# 结论\n说明一句。要不要合并？还是等等。\n[合](reply:合)", "要不要合并？"), ("**第一行** 说明\n第二行\n[a](reply:a)", "第一行 说明"),
                            (long + "\n[a](reply:a)", long[:79] + "…"), ("[甲](reply:甲)", ""), ("看 [文档](https://a.b/c) 行吗?\n[行](reply:行)", "看 文档 行吗?")):
            self.assertEqual(pc.scan(text)["title"], title)


class WaysOut(Base):
    def test_tap_quote_dismiss_form_and_agent(self):
        async def go():
            host, s, t, sent = self.boot()
            a, b, c, d = (self.ask(host) for _ in range(4))
            e = self.ask(host, FORM)
            self.assertEqual((await self.say(host, s, sent, sid(), pend={"id": a, "g": "0"}, reply_to=a))["ok"], True)
            self.assertEqual(self.ids(host), [b, c, d, e])
            await self.say(host, s, sent, sid(), text="换个说法：等我回来再说", reply_to=b)      # a quote in any words
            self.assertEqual(self.ids(host), [c, d, e])
            await host.pend.on_phone(t, {"t": "pend_done", "id": c, "how": "dismiss"})
            self.assertEqual(self.ids(host), [d, e])
            await self.say(host, s, sent, sid(), text="填地址\n地址: 上海", pend={"id": e})       # the form the page wrote into the box
            self.assertEqual(self.ids(host), [d])
            got = [x.text for x in host.agent.got]
            self.assertEqual(got[0].split("\n")[-1], "发布")
            self.assertNotIn("pend", "".join(got))
            self.assertEqual(host.pend.on_ctl({"op": "done", "ids": [d, 999]}), {"ok": True, "done": [d], "skipped": [999]})
            self.assertEqual(self.ids(host), [])
        asyncio.run(go())

    def test_looking_and_unrelated_words_are_not_an_answer(self):
        async def go():
            host, s, _, sent = self.boot()
            a = self.ask(host)
            await self.say(host, s, sent, sid(), text="顺便查下天气")
            self.assertEqual(self.ids(host), [a])
            await self.say(host, s, sent, sid(), text="发布")          # no longer the first thing said after it, and it quotes nothing
            self.assertEqual(self.ids(host), [a])
            b = self.ask(host)
            await self.say(host, s, sent, sid(), text="发布")          # an older page, WeChat or Telegram: the plain words right after
            self.assertEqual(self.ids(host), [a])
            self.assertIn(b, host.pend.settled)
        asyncio.run(go())

    def test_filled_cards_are_known_by_their_words(self):
        """Held into the owner's own box first, or sent by an older page: no `card`, no `pend`."""
        async def go():
            host, s, _, sent = self.boot()
            late = self.ask(host, FORM)
            await self.say(host, s, sent, sid(), text="顺便看看")
            await self.say(host, s, sent, sid(), text="填地址：地址 上海\n尽快")
            self.assertIn(late, host.pend.settled)
            a, b, c = self.ask(host, CHOOSE), self.ask(host, FORM), self.ask(host)
            await self.say(host, s, sent, sid(), text="顺便查下天气")
            await self.say(host, s, sent, sid(), text="补一句：\n填地址\n地址: 上海")
            self.assertEqual(self.ids(host), [a, c])
            await self.say(host, s, sent, sid(), text="选配色：主色 灰", reply_to=c)
            self.assertEqual(self.ids(host), [], "a quote settles its page and the words settle theirs")
        asyncio.run(go())

    def test_a_submitted_form_or_chooser(self):
        """§29.4: `say.card`. The page of the reply says what was submitted; opened again, it waits again — a mark too."""
        async def go():
            host, s, t, sent = self.boot()
            trip = ('```agentj\n{"component":"form","title":"出差单","fields":[{"id":"n","label":"预算","type":"number","unit":"元"},'
                    '{"id":"why","label":"事由","type":"longtext","optional":true}]}\n```')
            a, b, c = self.ask(host, trip), self.ask(host, CHOOSE), self.ask(host)
            self.assertEqual(self.ids(host), [a, b, c], "the field types of this version count too")
            card = lambda turn, title, answers: {"turn": turn, "title": title, "n": 0, "answers": answers}      # noqa: E731
            self.assertFalse((await self.say(host, s, sent, sid(), text="x", card=card(a, "出差单", {})))["ok"])
            self.assertEqual(self.ids(host), [a, b, c], "refused: nothing was answered")
            r = await self.say(host, s, sent, sid(), text="出差单：预算 5 元", card=card(a, "出差单", {"n": 5}))
            self.assertTrue(r["ok"], r)
            self.assertEqual(self.ids(host), [b, c], "its words answer nothing else")
            again = await self.say(host, t, sent, sid(), text="出差单：预算 6 元", card=card(a, "出差单", {"n": 6}))
            self.assertEqual((again["ok"], again["why"]), (False, "card_answered"))
            self.assertTrue((await self.say(host, t, sent, sid(), text="选配色：主色 灰", card=card(b, "选配色", {"q0": "灰"})))["ok"])
            self.assertEqual(self.ids(host), [c])
            self.assertEqual([x.text.split("\n")[-1] for x in host.agent.got], ["出差单：预算 5 元", "选配色：主色 灰"])
            reply_cards.reopen(host, host.agent.got[0].turn)            # withdrawn, or never handed over
            self.assertEqual(self.ids(host), [a, c])
            host.hist_update(host.agent.got[0].turn, end="failed", text="没送到", card={})
            self.assertEqual(self.ids(host), [a, c], "the page of the lost message answers nothing")
            again = _host(self.st, [])
            self.assertEqual(self.ids(again), [a, c], "and after a restart")
        asyncio.run(go())

    def test_confirmed_but_never_handed_over_waits_again(self):
        """say_path: the phone heard ok, then the message could not go on (its phone was removed, 「全停」 …)."""
        async def go():
            host, s, t, sent = self.boot()
            a = self.ask(host)
            with mock.patch.object(host, "_accept", new=mock.AsyncMock(return_value=None)):
                r = await self.say(host, s, sent, sid(), reply_to=a, pend={"id": a, "g": "0"})
            self.assertEqual((r["ok"], host.hist.get(r["turn"])["end"]), (True, "failed"))
            self.assertEqual(self.ids(host), [a])
            self.assertEqual(self.ids(_host(self.st, [])), [a], "and after a restart")
            self.assertTrue((await self.say(host, t, sent, sid(), reply_to=a, pend={"id": a, "g": "0"}))["ok"], "either phone may answer")
            self.assertEqual((self.ids(host), len(host.agent.got)), ([], 1))
        asyncio.run(go())

    def test_withdrawn_answer_waits_again(self):
        async def go():
            host, s, _, sent = self.boot()
            a = self.ask(host)
            r = await self.say(host, s, sent, sid(), reply_to=a, pend={"id": a, "g": "0"})
            self.assertEqual(self.ids(host), [])
            host.hist_update(r["turn"], end="stopped", card={"withdrawn": True})
            self.assertEqual(self.ids(host), [a])
            self.assertTrue((await self.say(host, s, sent, sid(), reply_to=a, pend={"id": a, "g": "0"}))["ok"], "and can be answered again")
        asyncio.run(go())

    def test_agent_mark(self):
        async def go():
            host, s, _, sent = self.boot()
            tid = self.ask(host, "", end="open")
            host.cur_turn = tid
            self.assertTrue(host.pend.on_ctl({"op": "mark", "title": "预算\n要不要加到 5 万"})["ok"])
            self.assertEqual(host.pend.rows(), [], "not before the page is finished")
            host.hist_update(tid, append="预算方案如下。", end="done")
            self.assertEqual([(x["id"], x["title"], x["kind"]) for x in host.pend.rows()], [(tid, "预算 要不要加到 5 万", "mark")])
            other = self.ask(host, "普通报告第一行\n第二行")
            self.assertTrue(host.pend.on_ctl({"op": "mark", "id": other})["ok"])
            self.assertEqual(host.pend.rows()[-1]["title"], "普通报告第一行")
            self.assertEqual(host.pend.on_ctl({"op": "mark", "id": 9999})["error"], "no_page")
            self.assertEqual(host.pend.on_ctl({"op": "done", "ids": []})["error"], "args")
            await self.say(host, s, sent, sid(), text="加", reply_to=tid)
            self.assertEqual(self.ids(host), [other])
        asyncio.run(go())


class Lasting(Base):
    def test_restart_keeps_the_list_20(self):
        async def go():
            host, *_ = self.boot()
            want = []
            for n in range(ROUNDS):
                want.append(self.ask(host, f"第 {n} 件？\n[好](reply:好)"))
                if n % 3 == 0:
                    await host.pend.on_phone(host.sessions[11], {"t": "pend_done", "id": want.pop(0), "how": "dismiss"})
                before = host.pend.rows()
                host, *_ = self.boot()
                self.assertEqual(host.pend.rows(), before)
                self.assertEqual(self.ids(host), want)
            self.assertEqual(os.stat(self.st.root / "pending-cards.json").st_mode & 0o777, 0o600)
        asyncio.run(go())

    def test_two_remotes_at_once_20(self):
        async def go():
            host, s, t, sent = self.boot()
            for n in range(ROUNDS):
                a = self.ask(host)
                x, y = sid(), sid()
                got = len(host.agent.got)
                await asyncio.gather(self.say(host, s, sent, x, reply_to=a, pend={"id": a, "g": "0"}),
                                     self.say(host, t, sent, y, text="先不发", reply_to=a, pend={"id": a, "g": "0"}))
                res = {o["sid"]: o for _, o in sent if o.get("t") == "say_res"}
                self.assertEqual(sorted([res[x]["ok"], res[y]["ok"]]), [False, True])
                bad = res[x] if not res[x]["ok"] else res[y]
                self.assertIn(bad["why"], ("settled", "too_many"))
                late, by = (x, s) if not res[x]["ok"] else (y, t)
                self.assertEqual((await self.say(host, by, sent, late, reply_to=a, pend={"id": a, "g": "0"}))["why"], "settled")
                self.assertEqual(len(host.agent.got), got + 1, "the Agent hears one answer")
                self.assertEqual(self.ids(host), [])
                if n % 5 == 4:                                          # the same across a restart
                    host, s, t, sent = self.boot()
                    self.assertEqual((await self.say(host, t, sent, sid(), reply_to=a, pend={"id": a, "g": "0"}))["why"], "settled")
        asyncio.run(go())

    def test_resend_after_a_lost_answer_20(self):
        async def go():
            host, s, _, sent = self.boot()
            for _ in range(ROUNDS):
                a, x, got = self.ask(host), sid(), len(host.agent.got)
                for _again in range(3):
                    r = await self.say(host, s, sent, x, reply_to=a, pend={"id": a, "g": "0"})
                self.assertEqual(r["why"], "dup")
                self.assertEqual(len(host.agent.got), got + 1)
                self.assertEqual(self.ids(host), [])
        asyncio.run(go())

    def test_killed_between_the_receipt_and_the_agent_20(self):
        """The receipt is on disk, the Agent never got the words (P313: the same sid answers `dup`): the question has to wait on."""
        async def go():
            host, s, t, sent = self.boot()
            for n in range(ROUNDS):
                a, x = self.ask(host), sid()
                tag = {"id": a, "g": "0"}
                with mock.patch.object(host, "_accept", side_effect=asyncio.CancelledError), \
                        mock.patch.object(host.pend, "finish"):                            # the process is gone right there
                    await self.say(host, s, sent, x, reply_to=a, pend=tag)
                host, s, t, sent = self.boot()
                host.receipts_restart()
                self.assertEqual(self.ids(host), [a])
                self.assertEqual((await self.say(host, s, sent, x, reply_to=a, pend=tag))["why"], "dup")
                self.assertEqual(self.ids(host), [a], "nothing was answered yet")
                dev, y = t if n % 2 else s, sid()
                self.assertTrue((await self.say(host, dev, sent, y, reply_to=a, pend=tag))["ok"])
                serve._rcpt(host, dev.device, y, "done")                                   # this one the Agent did get
                self.assertEqual(len(host.agent.got), 1)
                self.assertEqual(self.ids(host), [])
        asyncio.run(go())

    def test_a_sealed_answer_goes_on_after_a_restart_or_waits_again(self):
        """say_path: a plain tap is sealed until the Agent gets it. A restart hands it on once; when it can not, the question is back."""
        from agentj import upgrade_messages
        from test_form_submit_1224 import Desk, quiet

        async def go():
            for lost in (False, True):
                with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
                    d = Desk(folder)
                    a = self.ask(d.host)
                    with quiet(d.host):
                        await d.host._app(d.phones[0], {"t": "say", "sid": sid(), "text": "发布", "ts": 0, "pend": {"id": a, "g": "0"}})
                    self.assertEqual((self.ids(d.host), len(d.agent.got)), ([], 1))
                    await d.close()                                                # queued, not handed over: the process ends here
                    d = Desk(folder, state=d.state, made=d.made)
                    self.assertEqual(self.ids(d.host), [])
                    with quiet(d.host), mock.patch.object(upgrade_messages, "MAX_AGE", -1 if lost else upgrade_messages.MAX_AGE):
                        await upgrade_messages.resume(d.host)
                        await d.finish()
                    self.assertEqual(sum("发布" in x for x in d.agent.heard), 0 if lost else 1)
                    self.assertEqual(self.ids(d.host), [a] if lost else [])
                    await d.close()
        asyncio.run(go())

    def test_killed_after_the_answer_has_its_page(self):
        """The page is written, the Agent was not handed the words: the host calls it unsure, the question waits again."""
        async def go():
            for tagged in (True, False):
                host, s, t, sent = self.boot()
                a = self.ask(host)
                tag = {"pend": {"id": a, "g": "0"}} if tagged else {}
                host.agent.submit = mock.Mock(side_effect=asyncio.CancelledError)
                with mock.patch.object(host.pend, "finish"):
                    await self.say(host, s, sent, sid(), reply_to=a, **tag)
                await asyncio.sleep(0.05)
                host, s, t, sent = self.boot()
                host.receipts_restart()
                self.assertEqual(self.ids(host), [a])
                self.assertTrue((await self.say(host, t, sent, sid(), reply_to=a, pend={"id": a, "g": "0"}))["ok"])
                self.assertEqual((self.ids(host), len(host.agent.got)), ([], 1))
        asyncio.run(go())

    def test_second_group_of_the_same_page_still_answers(self):
        async def go():
            host, s, t, sent = self.boot()
            a = self.ask(host, "发吗？\n[发](reply:发)\n\n署名？\n[我](reply:我)")
            self.assertTrue((await self.say(host, s, sent, sid(), text="发", reply_to=a, pend={"id": a, "g": "0"}))["ok"])
            self.assertTrue((await self.say(host, t, sent, sid(), text="我", reply_to=a, pend={"id": a, "g": "1"}))["ok"])
        asyncio.run(go())

    def test_a_refused_say_leaves_it_open(self):
        async def go():
            host, s, _, sent = self.boot()
            a = self.ask(host)
            host.agent = None
            self.assertEqual((await self.say(host, s, sent, sid(), pend={"id": a, "g": "0"}))["why"], "no_agent")
            self.assertEqual(self.ids(host), [a])
            self.assertEqual(host.pend.claims, {})
            for bad in ("x", {}, {"id": "1"}, {"id": True, "g": "0"}, {"id": a, "g": "A B"}):
                self.assertEqual((await self.say(host, s, sent, sid(), pend=bad))["why"], "no_agent")
        asyncio.run(go())

    def test_gone_pages_stay_and_can_be_dropped(self):
        async def go():
            host, s, _, sent = self.boot()
            a = self.ask(host)
            host.hist.reset("clear")
            host.hist_meta_all()
            self.assertEqual([(x["id"], x.get("gone")) for x in host.pend.rows()], [(a, True)])
            host, s, _, sent = self.boot()
            self.assertEqual([(x["id"], x.get("gone")) for x in host.pend.rows()], [(a, True)])
            host.hist.undo_reset()
            self.assertNotIn("gone", host.pend.rows()[0])
            host.hist.purge()
            host.pend.purge()
            self.assertEqual(host.pend.rows(), [])
            self.assertFalse((self.st.root / "pending-cards.json").exists())
        asyncio.run(go())

    def test_history_off_keeps_nothing_on_disk(self):
        async def go():
            host, *_ = self.boot()
            self.ask(host)
            history.set_enabled(self.st, False)
            host, *_ = self.boot()
            self.assertFalse((self.st.root / "pending-cards.json").exists())
            self.ask(host)
            self.assertEqual(len(host.pend.rows()), 1)
            self.assertFalse((self.st.root / "pending-cards.json").exists())
        asyncio.run(go())

    def test_broken_file_and_bound(self):
        (self.st.root / "pending-cards.json").write_text("{")

        async def go():
            host, *_ = self.boot()
            with mock.patch.object(pc, "KEEP", 5):
                for _ in range(12):
                    host.pend.on_ctl({"op": "done", "ids": [self.ask(host)]})
            self.assertEqual(len(host.pend.settled), 5)
            host.hist_emit(list(host.hist.turns.values()))
            self.assertEqual(host.pend.rows(), [], "a page long settled does not come back")
        asyncio.run(go())


class Command(Base):
    """`/pending` and `/待审批`: the owner's words from every channel arrive at the Agent with this computer's list."""

    def channels(self, s):
        from agentj.telegram import OWNER_PRIVATE
        ns = types.SimpleNamespace
        wx, tg, mail = provenance.wechat_owner(), provenance.telegram_owner(5), provenance.email_owner("a@b.c")
        return (("phone", s, ""),
                ("wechat", ns(device="wechat:owner", name="微信", cid=0, source_kind="wechat", provenance=wx), provenance.header(wx) + "\n"),
                ("telegram", ns(device="telegram:5:5", name="T", cid=0, source_kind="telegram", provenance=tg), OWNER_PRIVATE),
                ("email", ns(device="email:a", name="a", cid=0, source_kind="email", provenance=mail), provenance.header(mail) + "\n主题：\n"))

    async def accept(self, host, s, text):
        with mock.patch.object(host, "_setup_round_trip", new=mock.AsyncMock()), \
                mock.patch.object(host, "_model_set_flush", new=mock.AsyncMock()):
            await host._accept(s, text, None)
        return host.agent.got[-1].text

    def test_every_channel_with_and_without_something_waiting(self):
        async def go():
            for waits in (False, True):
                host, s, *_ = self.boot()
                a = self.ask(host, "报价定哪家？\n[甲](reply:甲) [乙](reply:乙)") if waits else None
                for name, ses, head in self.channels(s):
                    for cmd in ("/pending", "/待审批", "／待审批"):
                        with self.subTest(channel=name, cmd=cmd, waits=waits):
                            got = await self.accept(host, ses, head + cmd)
                            self.assertIn(head.strip(), got)
                            self.assertIn("agentj-pending", got)
                            self.assertNotIn(cmd + "\n", got.split("〕", 1)[-1])
                            if waits:
                                self.assertIn("待审批 1 件", got)
                                self.assertIn(f"- {a} · ", got)
                                self.assertIn("报价定哪家？", got)
                            else:
                                self.assertIn("清单现在是空的", got)
                    page = host.hist.turns[max(host.hist.turns)]
                    self.assertIn("待审批", page["src"]["text"], "the page keeps the words as the owner sent them")
                self.assertEqual(self.ids(host), [a] if waits else [], "asking for the list settles nothing")
        asyncio.run(go())

    def test_words_after_it_are_not_lost_and_other_messages_stay_as_they_are(self):
        async def go():
            host, s, *_ = self.boot()
            self.assertIn("主人还说：下午三点提醒我", await self.accept(host, s, "/pending 下午三点提醒我"))
            for text in ("待审批的有哪些", "看看 /pending 是什么", "/pendingx", "/web-page-report 只要定价"):
                self.assertTrue((await self.accept(host, s, text)).endswith(text), text)
            host.agent.init = {"skills": ["pending"]}
            self.assertTrue((await self.accept(host, s, "/pending")).endswith("/pending"), "a skill the owner made keeps its name")
            self.assertIn("agentj-pending", await self.accept(host, s, "/待审批"))
            guest = types.SimpleNamespace(device="telegram:-1:7", name="G", cid=0, source_kind="telegram",
                                          provenance=provenance.telegram_group(-1, 7, "proxy", 5))
            self.assertTrue((await self.accept(host, guest, "/pending")).endswith("/pending"), "only the owner's list is read out, to the owner")
        asyncio.run(go())

    def test_the_answer_is_not_one_more_item(self):
        async def go():
            host, *_ = self.boot()
            a = self.ask(host)
            for text in ("/pending", "／待审批"):
                self.ask(host, "共 1 件。\n[发布](reply:发布)", {"k": "phone", "text": text})
            self.assertEqual(self.ids(host), [a])
        asyncio.run(go())

    def test_english_and_long_lists(self):
        rows = [{"id": n, "ts": 0, "title": f"t{n}"} for n in range(40)]
        en = pc.agent_words(rows, "", "en")
        self.assertIn("40 waiting", en)
        self.assertIn("Only the first 30", en)
        self.assertNotRegex(en, "[\u4e00-\u9fff]")
        self.assertNotRegex(pc.agent_words([], "hi", "en"), "[\u4e00-\u9fff]")
        self.assertFalse(en.startswith("/"))


class Defaults(unittest.TestCase):
    def test_the_button_moves_to_pending_once_and_a_choice_stays(self):
        from agentj import config_migrations as m, menu, preferences as p, slash
        for raw, want in (("{}\n", "pending"),                                                  # never set
                          ("// mine\n{ui:{card_hot_action:'web-page-report'}}\n", "pending"),    # the former default, stored
                          ("{ui:{card_hot_action:'/web-page-report'}}\n", "pending"),
                          ("{ui:{card_hot_action:'compact'}}\n", "compact"),                     # the owner's own
                          ("{ui:{card_hot_action:'/status'}}\n", "/status")):
            new = m._hot_action(raw)
            self.assertEqual(p.get(p.validate(p.parse(new)), "ui.card_hot_action"), want, raw)
            self.assertEqual(new == raw, want != "pending" or raw == "{}\n", raw)
            self.assertEqual(m._hot_action(new), new)
        self.assertEqual(p.get(p.defaults(), "ui.card_hot_action"), "pending")
        chosen = p.validate({"ui": {"card_hot_action": "web-page-report"}})                    # picked again later: it stays
        self.assertEqual(p.get(chosen, "ui.card_hot_action"), "web-page-report")
        self.assertIn("// mine", m._hot_action("// mine\n{ui:{card_hot_action:'web-page-report'}}\n"))
        self.assertIn("202612241224", [x[0] for x in m.MIGRATIONS])
        self.assertIn("pending", slash.AGENT_CMDS)
        for lang, words in (("zh", "查看待审批的任务"), ("en", "See what is waiting for you")):
            self.assertEqual([x["desc"] for x in menu.defaults(lang) if x["cmd"] == "/pending"], [words])


class Wire(Base):
    def test_ready_and_changes_reach_every_remote_and_old_ones_hear_nothing(self):
        async def go():
            host, s, t, sent = self.boot()
            old = serve.Session(cid=13, state="ready", device=self.ph.did, name="旧", pub=self.ph.pub, p33=False)
            host.sessions[13] = old
            self.assertIn(pc.CAP, host._caps(s)["caps"])
            for name in ("pend_get", "pend_fold", "pend_done"):
                self.assertIn(name, serve.P33_ONLY)
            self.ask(host)
            for _ in range(20):
                await asyncio.sleep(0)
            got = [(c, o) for c, o in sent if o.get("t") == "pend_list"]
            who = {getattr(c, "cid", c) for c, _ in got}
            self.assertEqual(who, {11, 12})
            self.assertEqual(got[-1][1]["n"], 1)
            json.dumps(got[-1][1])
            with mock.patch.object(host, "_paired_live", return_value=False):
                await host.pend.on_phone(s, {"t": "pend_done", "id": self.ids(host)[0], "how": "dismiss"})
            self.assertEqual(len(self.ids(host)), 1, "a remote that was removed changes nothing")
        asyncio.run(go())

    def test_cli(self):
        from agentj import cli
        import contextlib
        import io
        calls = []

        def ctl(st, req, wait):
            calls.append(req)
            return {"list": {"ok": True, "items": [{"id": 7, "ts": 0, "kind": "reply", "title": "发布吗？"}]}, "mark": {"ok": True, "id": 7, "title": "x"},
                    "done": {"ok": True, "done": [7], "skipped": []}}[req["op"]]
        out = io.StringIO()
        with mock.patch.object(cli.names, "ctl_call", ctl), mock.patch.object(cli, "_need_init"), contextlib.redirect_stdout(out):
            for a in (dict(mode="list", ids=[], title=None), dict(mode="mark", ids=[], title="定预算"), dict(mode="done", ids=[7], title=None)):
                cli.cmd_pending(types.SimpleNamespace(json=False, **a))
            with self.assertRaises(SystemExit):
                cli.cmd_pending(types.SimpleNamespace(json=False, mode="done", ids=[], title=None))
        self.assertEqual(calls, [{"cmd": "pending", "op": "list"}, {"cmd": "pending", "op": "mark", "title": "定预算"}, {"cmd": "pending", "op": "done", "ids": [7]}])
        self.assertIn("发布吗？", out.getvalue())


if __name__ == "__main__":
    unittest.main()
