"""0313-open ruling 6: a dispatch whose harness binary is not the registered one runs with no card and no refusal
(what the harness does not block, Agent J does not block). The host writes ONE host.log audit line and tells the
owner ONCE per binary identity — never once per call, never a card, never a refusal, background jobs included.

Real Host.ask on the #469 fixture (test_p455_f3b.Dispatch469: mise install tree, F3 B registry, fake /proc for the
served session's PATH, the user manager's env stubbed). No real unit, user manager, state or live fence is touched.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import pathlib
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from agentj import approvals, peer_origin  # noqa: E402
import test_p455_f3b as f3b  # noqa: E402

NOTE_HEAD = "提醒：这次派出的 CEO 会话"   # peer_origin.NOTE: the owner notice (zh half first; agent_notice picks the language)


@unittest.skipUnless(f3b.sh.LINUX, "the dispatch proof reads /proc")
class HarnessBinaryNotice(f3b.Dispatch469):
    def setUp(self):
        super().setUp()
        self.notices = []
        real = self.host.agent_notice

        def spy(text, **kw):                  # only this notice (harness() also posts the level-change notice)
            if text.startswith(NOTE_HEAD):
                self.notices.append(text)
            return real(text, **kw)
        p = mock.patch.object(self.host, "agent_notice", side_effect=spy)
        p.start()
        self.addCleanup(p.stop)

    def replace(self, extra=b" swapped"):
        p = pathlib.Path(self.f.tree) / "2.1.316" / "claude"
        p.write_bytes(p.read_bytes() + extra)

    def audits(self):
        if not self.st.log_path.exists():
            return []
        rows = (json.loads(x) for x in self.st.log_path.read_text().splitlines() if x.strip())
        return [r for r in rows if r.get("ev") == "harness_unregistered"]

    def background(self, command):
        async def go():
            return await self.host.ask("Bash", {"command": command}, batch=False, background="order")
        return asyncio.run(go())

    def assert_ran_without_card(self, res, card, before):
        self.assertEqual((res["behavior"], card), ("allow", None))
        self.assertEqual(len(self.cards()), before, "no card at all")
        self.assertFalse(self.host.asks)
        # ADR-uv-list (230e3d150f) + ADR-0307-offlist: a dispatch is off the UV list → the ordinary off-list answer
        self.assertEqual({k: self.last()[k] for k in ("tool", "decision", "reason", "cats")},
                         {"tool": "Bash", "decision": "allow", "reason": "off_list", "cats": []})

    def test_replaced_binary_one_audit_one_notice_no_card(self):
        self.harness()
        self.replace()
        before = len(self.cards())
        for unit in ("agentj-p469-ceo", "agentj-p471-ceo", "agentj-p469-ceo"):   # same binary, three calls
            res, card = self.ask_card(self.f.today(unit))
            self.assert_ran_without_card(res, card, before)
        rows = self.audits()
        self.assertEqual(len(rows), 1, "one audit line per binary identity")
        self.assertEqual((rows[0]["harness"], rows[0]["reason"]), ("claude", "not_registered"))
        self.assertRegex(rows[0]["sha"], r"^[0-9a-f]{8}$")
        self.assertNotIn("path", rows[0], "host.log carries no paths")
        self.assertEqual(len(self.notices), 1, "the owner is told once, not per call")
        zh, en = self.notices[0].split(" / ")
        self.assertIn("不是 Agent J 启动时登记的那个 claude", zh)
        self.assertIn("2.1.316/claude", zh)
        self.assertIn("did not block it", en)

    def test_a_new_replacement_is_a_new_identity(self):
        self.harness()
        self.replace()
        self.ask_card(self.f.today())
        self.replace(b" again")
        res, card = self.ask_card(self.f.today())
        self.assertEqual((res["behavior"], card), ("allow", None))
        self.assertEqual(len(self.audits()), 2)
        self.assertEqual(len(self.notices), 2)

    def test_registered_binary_is_silent(self):
        self.harness()
        res, card = self.ask_card(self.f.today())
        self.assert_ran_without_card(res, card, 0)
        self.assertEqual((self.audits(), self.notices), ([], []))

    def test_ordinary_bash_never_runs_the_dispatch_proof(self):
        self.harness()
        self.replace()
        with mock.patch.object(peer_origin, "check_batch", side_effect=AssertionError("proof ran")) as proof:
            res, card = self.ask_card("git status")
        self.assertEqual((res["behavior"], card), ("allow", None))
        proof.assert_not_called()
        self.assertEqual((self.audits(), self.notices), ([], []))

    def test_background_job_gets_no_card_no_refusal_and_one_notice(self):
        self.replace()
        before = len(self.cards())
        for _ in range(2):
            res = self.background(self.f.today())
            self.assertEqual(res["behavior"], "allow", res)
        self.assertEqual(len(self.cards()), before)
        self.assertFalse(self.host.asks)
        self.assertEqual(approvals.read_log(self.st)[-1]["decision"], "allow")
        self.assertEqual(len(self.audits()), 1)
        self.assertEqual(len(self.notices), 1)

    def test_a_failing_proof_never_changes_the_answer(self):
        self.harness()
        self.replace()
        with mock.patch.object(peer_origin, "check_batch", side_effect=OSError("synthetic")):
            res, card = self.ask_card(self.f.today())
        self.assert_ran_without_card(res, card, 0)
        self.assertEqual((self.audits(), self.notices), ([], []))


def load_tests(loader, tests, pattern):   # inherits SameHost / Dispatch469 fixtures: run only its own tests here
    return unittest.TestSuite(HarnessBinaryNotice(n) for n in loader.getTestCaseNames(HarnessBinaryNotice)
                              if n in HarnessBinaryNotice.__dict__)


if __name__ == "__main__":
    unittest.main()
