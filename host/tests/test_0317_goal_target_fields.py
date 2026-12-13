"""0.31.17 code:goal-target-fields-0317 (chairman approved, Jarvis 12-13): a goal plan may say where it starts, where it
should end, what it may cost and when to stop, plus the one case the Agent most fears getting wrong. The opening card the
owner signs shows them; the done report opens with target vs actual. No new button; no 「许愿 / wish」 wording.
"""
import _hermetic  # noqa: F401
import json
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agentj import goal, goal_steps

SKILLS = Path(goal.__file__).resolve().parent / "skills"
FOUR = {"baseline": "转化率 3%", "target": "转化率 10%", "budget": "$5 和 2 小时", "stop_when": "连续两次实验没有提升"}
WORRY = {"worry_example": "把只领了优惠券的访客也算进转化", "expected_result": "只统计付费订单，转化率按付费/访问计"}
STEPS = [{"title": "核对口径", "acceptance": "口径文件列出分子分母", "output": "reports/a.txt", "contains": "ok",
          "idempotent": True},
         {"title": "出报告", "acceptance": "报告含转化率", "output": "reports/b.txt", "contains": "rate",
          "idempotent": True}]


def plan(**extra):
    return {"goal": "把转化率提上去", "deadline": "2h", **extra}


class OpeningCard(unittest.TestCase):
    def test_four_fields_and_the_worry_line_are_on_the_card_the_owner_signs(self):
        g = goal.validate(plan(**FOUR, **WORRY))
        zh = goal.card_text(g).split("\n")
        self.assertIn("现在 转化率 3% → 目标 转化率 10%，最多花 $5 和 2 小时", zh)
        self.assertIn("停止条件：连续两次实验没有提升", zh)
        self.assertIn("我最担心做错的是：把只领了优惠券的访客也算进转化 → 我认为对的结果是：只统计付费订单，转化率按付费/访问计", zh)
        self.assertEqual(zh.index("目标：把转化率提上去") + 1, zh.index("现在 转化率 3% → 目标 转化率 10%，最多花 $5 和 2 小时"))
        en = goal.card_text(g, "en").split("\n")
        self.assertIn("Now 转化率 3% → target 转化率 10%, spend at most $5 和 2 小时", en)
        self.assertIn("Stop when: 连续两次实验没有提升", en)
        self.assertTrue(any(x.startswith("What I fear getting wrong: ") and " → the result I expect: " in x for x in en))

    def test_stepped_plan_card_carries_them_and_step_one_checks_the_worry(self):
        g = goal.validate(plan(steps=STEPS, target="10%", **WORRY))
        text = goal.card_text(g)
        self.assertIn("\n目标 10%\n", text)
        self.assertIn("我最担心做错的是：把只领了优惠券的访客也算进转化", text)
        d = {"id": "g1", **g}
        runner = goal_steps.Runner(SimpleNamespace(lang=lambda: "zh"))
        first, second = runner._message(d, 0)[1], runner._message(d, 1)[1]
        self.assertIn("本步同时验收：我最担心做错的是：把只领了优惠券的访客也算进转化 → 我认为对的结果是：只统计付费订单", first)
        self.assertNotIn("我最担心", second)
        self.assertNotIn("我最担心", runner._message({"id": "g2", **goal.validate(plan(steps=STEPS))}, 0)[1])

    def test_missing_parts_are_left_out(self):
        cases = [({"target": "10", "budget": "$5"}, "目标 10，最多花 $5", "Target 10, spend at most $5"),
                 ({"baseline": "3", "target": "10"}, "现在 3 → 目标 10", "Now 3 → target 10"),
                 ({"budget": "$5"}, "最多花 $5", "Spend at most $5"),
                 ({"baseline": "3", "budget": "$5"}, "现在 3，最多花 $5", "Now 3, spend at most $5")]
        for extra, zh, en in cases:
            with self.subTest(extra=extra):
                g = goal.validate(plan(**extra))
                self.assertIn(zh, goal.card_text(g).split("\n"))
                self.assertIn(en, goal.card_text(g, "en").split("\n"))
        bare = goal.validate(plan())
        for lang in ("zh", "en"):
            text = goal.card_text(bare, lang)
            for word in ("现在 ", "→ 目标", "最多花", "停止条件", "我最担心", "Now ", "spend at most", "Stop when", "fear"):
                self.assertNotIn(word, text)

    def test_bad_values_are_refused_and_unknown_keys_still_are(self):
        bad = [{"target": "x" * 201}, {"budget": 5}, {"baseline": ["3"]}, {"stop_when": None}, {"target": ""},
               {"target": "a\x07b"}, {"worry_example": "只有担心"}, {"expected_result": "只有结果"},
               {"worry_example": "x" * 201, "expected_result": "y"}, {"wish": "x"}, {"Target": "10"}]
        for extra in bad:
            with self.subTest(extra=extra), self.assertRaises(goal.GoalError) as e:
                goal.validate(plan(**extra))
            self.assertEqual(e.exception.why, "shape")
        with self.assertRaises(goal.GoalError) as e:
            goal.validate(plan(target="用这个 key sk-ant-api03-" + "A" * 80))
        self.assertEqual(e.exception.why, "secret")
        self.assertEqual(goal.validate(plan(target="x" * 200))["target"], "x" * 200)

    def test_the_cli_refuses_before_anything_reaches_the_phone(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(plan(budget=5), f)
        a = SimpleNamespace(goal_cmd="propose", file=f.name, no_wait=False, json=True)
        with mock.patch.object(goal, "_client", side_effect=AssertionError("no socket")), \
                mock.patch("sys.stdout") as out:
            self.assertEqual(goal.cmd_goal(a), 2)
        self.assertIn("budget", "".join(c.args[0] for c in out.write.call_args_list))
        Path(f.name).unlink()

    def test_the_signature_binds_the_new_fields(self):
        g = goal.validate(plan(**FOUR, **WORRY), now=1000)
        for k in goal.AIM:
            with self.subTest(k=k):
                self.assertNotEqual(goal.digest(g), goal.digest({**g, k: g[k] + "!"}))
        import hashlib
        old = goal.validate(plan(steps=STEPS), now=1000)
        before = {k: old[k] for k in ("goal", "acceptance", "deadline", "grants", "escape_after", "steps") if k in old}
        self.assertEqual(goal.digest(old), hashlib.sha256(json.dumps(before, sort_keys=True, ensure_ascii=False)
                                                          .encode()).hexdigest(), "a plan without the fields signs as before")


class SignedStepPlan(unittest.IsolatedAsyncioTestCase):
    """The fields inside a signed stepped plan, on the real Runner (fixture from test_goal_steps)."""
    def setUp(self):
        import test_goal_steps
        fx = test_goal_steps.StepRecovery("test_dropped_send_does_not_wedge_retry")
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        fx.d.update(target="3 checks pass", worry_example="a stale file from yesterday", expected_result="only a file written now")
        fx.d["digest"] = goal.digest(fx.d)
        fx.sign_plan()
        fx.save()
        self.fx = fx

    def test_step_one_dispatch_carries_the_signed_worry(self):
        self.fx.runner.recover(self.fx.agent)
        self.assertEqual(len(self.fx.queue), 1)
        self.assertIn("Also pass: What I fear getting wrong: a stale file from yesterday → the result I expect: only a file "
                      "written now", self.fx.queue[0].text)

    def test_changing_the_target_after_signing_is_not_resumed(self):
        self.fx.d["target"] = "1 check passes"
        self.fx.d["digest"] = goal.digest(self.fx.d)
        self.fx.save()
        self.fx.restart()
        self.assertEqual(self.fx.queue, [])


class DoneReport(unittest.TestCase):
    def test_first_sentence_is_target_versus_actual(self):
        d = {"goal": "把转化率提上去", "ended": "achieved", "target": "转化率 10%",
             "summary": "实际 8.5%，离目标还差 1.5 个百分点。"}
        self.assertEqual(goal.result_text(d).split("\n")[1], "目标 转化率 10%；实际：实际 8.5%，离目标还差 1.5 个百分点。")
        self.assertEqual(goal.result_text(d, "en").split("\n")[1],
                         "Target 转化率 10%; actual: 实际 8.5%，离目标还差 1.5 个百分点。")
        miss = goal.result_text({**d, "ended": "not_achieved"}).split("\n")
        self.assertTrue(miss[1].startswith("目标 转化率 10%；实际："))
        self.assertTrue(miss[2].startswith("下一步："), "the summary comes before the next-step line")

    def test_without_a_target_the_summary_leads(self):
        d = {"goal": "整理文档", "ended": "achieved", "summary": "做完了 3 份。还没做第 4 份。"}
        self.assertEqual(goal.result_text(d).split("\n")[1], "做完了 3 份。还没做第 4 份。")
        no_summary = goal.result_text({"goal": "整理文档", "ended": "expired", "target": "4 份",
                                       "milestones": [{"text": "已整理 2 份"}]}).split("\n")
        self.assertEqual(no_summary[1], "目标 4 份；实际：当前进度：已整理 2 份")


class Words(unittest.TestCase):
    def test_skills_tell_the_agent_and_never_say_wish(self):
        g = (SKILLS / "agentj-goal" / "SKILL.md").read_text(encoding="utf-8")
        r = (SKILLS / "agentj-report" / "SKILL.md").read_text(encoding="utf-8")
        for k in goal.AIM:
            self.assertIn(f"`{k}`", g)
        self.assertIn("「现在 X → 目标 Y，最多花 Z」", g)
        self.assertIn("「我最担心做错的是：… → 我认为对的结果是：…」", g)
        for text in (g, r):
            self.assertIn("what was achieved / how far from the target", text)
            self.assertIn("what was done / what is not done yet", text)
        self.assertIn("达成了什么 / 离目标还差多少", r)
        self.assertIn("做完了什么 / 还没做什么", r)
        cards = goal.card_text(goal.validate(plan(**FOUR, **WORRY))) + goal.card_text(goal.validate(plan(**FOUR, **WORRY)), "en")
        for text in (g, r, cards):
            self.assertNotIn("许愿", text)
            self.assertIsNone(re.search(r"\bwish", text, re.I))


if __name__ == "__main__":
    unittest.main()
