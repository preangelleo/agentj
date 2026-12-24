"""vr-cloud-progress-card-1223: a long job's own progress card in the background list (PROTOCOL §22.2).

Why it is built this way (the module itself stays short):
- Only the program that does the work writes steps: `agentj busy run` gives it the job id and the run number, `agentj busy
  step` appends one line and counts the number under the file lock. The host merges lines; it never infers a step and no
  timer moves one. The wrapper alone writes the end line, from the exit code.
- The file lives under agentperm/busy/progress because that is the only part of the state a fenced job can write. What the
  host has taken in (position, run, number, steps, file card) is in busy/cards.json, which a fenced job cannot see.
- Order is run first, then number, never the clock. A line for another job, a broken line and a repeated one are dropped
  and logged; the job is not told and does not stop.
- 「等你」 needs a question that is open on the host now. A job that is gone without an end line is unconfirmed.
- An ended card is a separate `ended` list, so counts, robots, capacity and the restart gate see running work only.

Before the change every test here is red: `busy step` / `--redo` are unknown words and Board has no refresh_cards."""
import _hermetic  # noqa: F401
import json
import os
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

from agentj import busy, media, state

T, U = "run:0123456789ab", "run:ba9876543210"
CLI = [sys.executable, "-m", "agentj.cli", "busy"]
STEP = f"{sys.executable} -m agentj.cli busy step"
# The real CLI with room on the machine: a second job is otherwise queued whenever the test computer is busy (as it should be).
ROOM = [sys.executable, "-c", "from agentj import busy, cli\nreal = busy.capacity\n"
        "busy.capacity = lambda *a, **k: {**real(*a, **k), 'can_start': 9, 'first_slot': False}\nraise SystemExit(cli.main())", "busy"]
PLAN = [{"id": "cut", "label": "剪辑"}, {"id": "check", "label": "检查"}, {"id": "out", "label": "成品"}]


class Base(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.root, self.work = self.home / "state", self.home / "work"
        self.root.mkdir()
        self.work.mkdir()
        self.log = mock.Mock()
        self.asking = set()
        self.board = self.fresh()
        self.env = {**os.environ, "AGENTJ_STATE_DIR": str(self.root), "AGENTJ_TEST": "1",
                    "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
        for k in ("AGENTJ_BUSY_TASK", "AGENTJ_BUSY_RUN"):
            self.env.pop(k, None)

    def fresh(self):
        board = busy.Board(self.root)
        board.asking = lambda: self.asking
        return board

    # ---- lines by hand (the merge rules)
    def live(self, task=T, label="新品短片", **more):
        busy.write_item(self.root, {**busy.item(task, "", "temp", label, pid=os.getpid(), ns=busy.pidns()), **more})

    def gone(self, task=T):
        busy.remove_item(self.root, task)

    def line(self, seq, task=T, run=1, at=None, into=None, **more):
        p = busy.progress_path(self.root, into or task)
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"v": 1, "task": task, "run": run, "seq": seq, "at": at or int(time.time() * 1000), **more}) + "\n")

    def merge(self, board=None, now=None, attach=lambda path: None):
        board = board or self.board
        board.refresh_outside(units=False)
        board.refresh_cards(attach, self.log, now)
        with mock.patch.object(busy.time, "time", return_value=now or time.time()):
            return board.msg()

    def card(self, m, task=T):
        return next((x["card"] for x in [*m["tasks"], *m.get("ended", [])] if x.get("card", {}).get("task") == task), None)

    def states(self, m, task=T):
        return [s["status"] for s in self.card(m, task)["steps"]]

    def dropped(self):
        return [c.kwargs["reason"] for c in self.log.call_args_list if c.args == ("busy_step_dropped",)]

    # ---- the real program
    def script(self, text):
        p = self.work / f"job-{time.monotonic_ns()}.sh"
        p.write_text(text.replace("STEP", STEP), encoding="utf-8")
        return ["bash", str(p)]

    def run_job(self, text, *args, wait=True):
        cmd = [*ROOM, "run", "--who", "剪辑师", "--label", "新品短片", *args, "--", *self.script(text)]
        p = subprocess.Popen(cmd, cwd=self.work, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if wait:
            out, err = p.communicate(timeout=60)
            return p.returncode, out, err
        self.addCleanup(p.communicate)
        self.addCleanup((self.work / "go").touch)       # also after a failed assertion: nothing keeps waiting
        return p

    def until(self, ok, seconds=30):
        end = time.time() + seconds
        while time.time() < end:
            m = self.merge()
            if ok(m):
                return m
            time.sleep(0.1)
        self.fail("not reached")


class RealJob(Base):
    def test_a_real_job_from_start_to_end(self):
        p = self.run_job("STEP plan cut=剪辑 check=检查 out=成品\nSTEP cut active '12 / 30 段'\nwhile [ ! -e go ]; do sleep .05; done\n"
                         "STEP cut done\nSTEP check -- true\necho video > a.txt\nSTEP out done --file a.txt\n", wait=False)
        m = self.until(lambda m: self.card(m) or any(t.get("card") for t in m["tasks"]) and "12 / 30 段" in json.dumps(m, ensure_ascii=False))
        row = m["tasks"][0]
        task = row["card"]["task"]
        self.assertEqual((row["id"], row["label"], row["card"]["state"], m["task_count"]), (task, "新品短片", "active", 1))
        self.assertEqual(row["card"]["steps"][0], {"label": "剪辑", "status": "active", "note": "12 / 30 段"})
        self.assertNotIn("ended", m)
        (self.work / "go").touch()
        self.assertEqual(p.wait(30), 0)
        color, m = row["c"], self.merge()
        self.assertEqual((m["tasks"], m["task_count"], len(m["ended"])), ([], 0, 1))
        self.assertEqual((color, color), (m["ended"][0]["c"], self.merge(self.fresh())["ended"][0]["c"]))      # the same robot
        row = m["ended"][0]
        self.assertEqual((row["id"], row["who"], row["label"], row["card"]["state"], self.states(m, task)),
                         (task, "剪辑师", "新品短片", "done", ["done"] * 3))
        self.assertEqual(row["card"]["steps"][2]["file"], {"name": "a.txt"})
        self.assertNotIn(str(self.work), json.dumps(m))         # a name, never a path

    def test_failure_by_exit_code_and_the_check_keeps_it(self):
        self.run_job("STEP plan cut=剪辑 check=检查 out=成品\nSTEP cut done\nSTEP check -- sh -c 'exit 3'\nexit $?\n")
        m = self.merge()
        card = m["ended"][0]["card"]
        self.assertEqual((card["state"], [(s["label"], s["status"]) for s in card["steps"]]),
                         ("failed", [("剪辑", "done"), ("检查", "failed")]))       # 成品 will never run: not on the card
        self.assertEqual(card["steps"][1]["note"], "检查没通过，编号 3")
        self.assertEqual(busy.finished_items(self.root)[0]["exit_code"], 3)

    def test_a_failed_check_is_said_in_the_owners_language(self):
        self.run_job("STEP plan cut=剪辑 check=检查 own=自己写的\nSTEP cut -- sh -c 'kill -9 $$'\nSTEP check -- sh -c 'exit 3'\n"
                     "STEP own '第 2 遍' -- sh -c 'exit 4'\nexit 3\n")
        board = self.fresh()
        for lang, want in (("zh", ["检查没通过，编号 137", "检查没通过，编号 3", "第 2 遍"]), ("en", ["Check failed, code 137", "Check failed, code 3", "第 2 遍"]),
                           ("zh", ["检查没通过，编号 137", "检查没通过，编号 3", "第 2 遍"])):
            board.lang = lambda lang=lang: lang         # serve: the owner's language setting, read when the card is sent
            steps = self.merge(board)["ended"][0]["card"]["steps"]
            self.assertEqual([s["note"] for s in steps], want)
            self.assertNotIn("exit", json.dumps(steps))

    def test_ended_well_but_a_step_was_never_reported(self):
        self.run_job("STEP plan cut=剪辑 out=成品\nSTEP cut done\n")
        card = self.merge()["ended"][0]["card"]
        self.assertEqual((card["state"], [s["status"] for s in card["steps"]]), ("unknown", ["done", "unknown"]))

    def test_done_again_on_the_same_card(self):
        self.run_job("STEP plan cut=剪辑 out=成品\nSTEP cut done\nexit 1\n")
        task = self.merge()["ended"][0]["id"]
        old = json.loads(busy.progress_path(self.root, task).read_text().splitlines()[0])
        self.assertEqual((old["task"], old["run"], old["seq"]), (task, 1, 1))
        p = self.run_job("while [ ! -e go ]; do sleep .05; done\nSTEP cut done\nSTEP out done\n", "--redo", task, wait=False)
        m = self.until(lambda m: m["tasks"])
        self.assertEqual((m["tasks"][0]["card"]["task"], m["tasks"][0]["card"]["run"], self.states(m, task)), (task, 2, ["pending"] * 2))
        self.assertNotEqual(m["tasks"][0]["id"], task)            # its own id for the completion notice, the same card
        self.assertNotIn("ended", m)
        self.line(9, task, step="cut", status="failed")          # the first run speaks late
        self.assertEqual(self.states(self.merge(), task), ["pending"] * 2)
        (self.work / "go").touch()
        self.assertEqual(p.wait(30), 0)
        m = self.merge()
        self.assertEqual([(x["id"], x["card"]["state"], x["card"]["run"]) for x in m["ended"]], [(task, "done", 2)])

    def test_two_jobs_at_once_do_not_mix(self):
        text = "STEP plan cut={0} out=成品\nSTEP cut active {0}\nwhile [ ! -e go ]; do sleep .05; done\nSTEP cut done\nSTEP out done\n"
        a, b = (self.run_job(text.replace("{0}", x), wait=False) for x in ("甲片", "乙片"))
        m = self.until(lambda m: sum("active" in [s["status"] for s in t.get("card", {"steps": []})["steps"]] for t in m["tasks"]) == 2)
        self.assertEqual({(t["id"] == t["card"]["task"], t["card"]["steps"][0]["label"] == t["card"]["steps"][0]["note"]) for t in m["tasks"]}, {(True, True)})
        self.assertEqual({t["card"]["steps"][0]["label"] for t in m["tasks"]}, {"甲片", "乙片"})
        (self.work / "go").touch()
        self.assertEqual((a.wait(30), b.wait(30)), (0, 0))
        self.assertEqual(len(self.merge()["ended"]), 2)

    def test_killed_with_its_wrapper_is_unconfirmed(self):
        p = self.run_job("STEP plan cut=剪辑 out=成品\nSTEP cut active '12 / 30 段'\nexec sleep 60\n", wait=False)
        m = self.until(lambda m: m["tasks"] and m["tasks"][0].get("card", {}).get("steps", [{}])[0].get("note"))
        task = m["tasks"][0]["id"]
        child = json.loads((busy.items_dir(self.root) / (busy._safe(task) + ".json")).read_text())["child_pid"]
        os.kill(p.pid, signal.SIGKILL)
        os.killpg(child, signal.SIGKILL)
        p.wait(10)
        m = self.merge()
        self.assertEqual((m["task_count"], m["ended"][0]["card"]["state"]), (0, "unknown"))
        self.assertEqual(m["ended"][0]["card"]["steps"][0], {"label": "剪辑", "status": "unknown", "note": "12 / 30 段", "old": True})

    def test_only_the_wrapper_killed_and_the_program_finishes(self):
        """The registration is gone, the program is not: unconfirmed at first, its real result once every step is reported."""
        for last, state in (("done", "done"), ("failed", "failed")):
            with self.subTest(last):
                (self.work / "go").unlink(missing_ok=True)
                p = self.run_job("STEP plan cut=剪辑 out=成品\nSTEP cut active '3 / 9'\nwhile [ ! -e go ]; do sleep .05; done\n"
                                 f"STEP cut done\nSTEP out {last}\n", wait=False)
                task = self.until(lambda m: m["tasks"] and m["tasks"][0].get("card", {}).get("steps", [{}])[0].get("note"))["tasks"][0]["id"]
                os.kill(p.pid, signal.SIGKILL)
                p.wait(10)
                self.assertEqual(self.card(self.merge(), task)["state"], "unknown")
                (self.work / "go").touch()
                m = self.until(lambda m: self.states(m, task) == ["done", last])
                self.assertEqual((m["task_count"], self.card(m, task)["state"]), (0, state))

    def test_a_wrong_step_says_why_and_never_stops_the_job(self):
        code, _, err = self.run_job("set -e\nSTEP cut active\nSTEP plan 'bad id=剪辑'\nSTEP plan cut=剪辑 --quiet nosuch=5\nSTEP plan cut=剪辑\n"
                                    "STEP nosuch active\nSTEP cut dancing\nSTEP cut active " + "长" * 900 + "\nSTEP cut done\necho end > end.txt\n")
        self.assertEqual(code, 0)
        self.assertTrue((self.work / "end.txt").exists())
        for said in ("计划里没有「cut」这一步", ": bad id", ": nosuch", "计划里没有「nosuch」这一步", "用法 / usage"):
            self.assertIn(said, err)
        self.assertEqual(self.states(self.merge(), self.merge()["ended"][0]["id"]), ["done"])

    def test_outside_a_job_nothing_is_written_and_the_command_still_runs(self):
        r = subprocess.run([*CLI, "step", "check", "--", "sh", "-c", "echo ran; exit 4"], env=self.env, cwd=self.work, capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (4, "ran\n"))
        self.assertIn("不在 agentj busy run 启动的任务里", r.stderr)
        self.assertEqual(subprocess.run([*CLI, "step", "a", "done"], env=self.env, cwd=self.work, capture_output=True).returncode, 0)
        self.assertFalse((busy.items_dir(self.root) / "progress").exists())

    def test_a_job_without_steps_is_as_before(self):
        self.assertEqual(self.run_job("true\n")[0], 0)
        self.assertFalse((busy.items_dir(self.root) / "progress").exists())
        self.assertEqual({k for k in self.merge() if k in ("ended",)}, set())
        self.live()
        self.assertNotIn("card", self.merge()["tasks"][0])

    def test_unknown_job_to_redo_runs_as_a_new_one(self):
        code, _, err = self.run_job("STEP plan cut=剪辑\nSTEP cut done\n", "--redo", U)
        self.assertEqual(code, 0)
        self.assertIn("找不到要重做的任务", err)
        self.assertNotEqual(self.merge()["ended"][0]["id"], U)

    def test_expected_exit_code_is_a_good_end(self):
        self.run_job("STEP plan cut=剪辑\nSTEP cut done\nexit 1\n", "--ok-exit", "0,1")
        self.assertEqual(self.merge()["ended"][0]["card"]["state"], "done")


class Merge(Base):
    def setUp(self):
        super().setUp()
        self.live()
        self.line(1, plan=PLAN)

    def test_late_and_repeated_lines(self):
        self.line(2, step="cut", status="active", note="1")
        self.line(3, step="cut", status="done")
        self.merge()
        self.line(2, step="cut", status="active", note="1")       # repeated
        self.line(1, plan=PLAN)                                   # late
        m = self.merge()
        self.assertEqual((self.states(m), self.card(m)["seq"]), (["done", "pending", "pending"], 3))
        self.assertEqual(self.dropped(), ["old"])

    def test_the_clock_never_decides(self):
        self.line(2, at=9_000_000_000_000, step="cut", status="active")
        self.line(3, at=1000, step="cut", status="done")
        self.assertEqual(self.states(self.merge())[0], "done")

    def test_another_jobs_line_is_dropped(self):
        self.line(2, U, into=T, step="cut", status="done")
        self.assertEqual((self.states(self.merge())[0], self.dropped()), ("pending", ["task"]))

    def test_broken_lines_are_dropped_and_logged(self):
        with busy.progress_path(self.root, T).open("ab") as f:
            f.write(b"not json\n[1]\n\xff\xfe\n" + b"{" * 5000 + b"\n")
        for bad in (dict(plan=[]), dict(plan=[{"id": "a b", "label": "x"}]), dict(plan=PLAN * 5), dict(step="cut", status="unknown"),
                    dict(step="nosuch", status="done"), dict(end="maybe"), dict(), dict(step=["cut"], status="done"), dict(seq2=1, plan="x")):
            self.line(2, **bad)
        self.line(True, step="cut", status="done")
        self.line(2, step="cut", status="active", note="好")
        m = self.merge()
        self.assertEqual(self.card(m)["steps"][0], {"label": "剪辑", "status": "active", "note": "好"})
        self.assertEqual(sorted(self.dropped()), ["bad", "step"])
        self.assertEqual(sum(c.kwargs["count"] for c in self.log.call_args_list), 14)

    def test_a_half_written_line_waits(self):
        p = busy.progress_path(self.root, T)
        whole = json.dumps({"v": 1, "task": T, "run": 1, "seq": 2, "at": 1, "step": "cut", "status": "done"}) + "\n"
        with p.open("a") as f:
            f.write(whole[:40])
        self.assertEqual(self.states(self.merge())[0], "pending")
        with p.open("a") as f:
            f.write(whole[40:])
        self.assertEqual((self.states(self.merge())[0], self.dropped()), ("done", []))

    def test_ten_quiet_minutes_say_so_and_change_nothing(self):
        now = time.time()
        self.line(2, step="cut", status="active", note="12 / 30 段")
        self.assertNotIn("quiet", self.card(self.merge(now=now + 590)))
        m = self.merge(now=now + 700)
        self.assertEqual((self.card(m)["quiet"], self.states(m)[0], self.card(m)["state"]), (10, "active", "active"))
        self.assertEqual(self.card(self.merge(now=now + 5000)), self.card(m))          # one sentence, not a ticking message
        self.line(3, at=int((now + 5000) * 1000), step="cut", status="active", note="13 / 30 段")
        self.assertNotIn("quiet", self.card(self.merge(now=now + 5001)))

    def test_a_step_may_set_its_own_limit(self):
        now = time.time()
        self.line(2, plan=[{**PLAN[0], "quiet": 60}, *PLAN[1:]])
        self.line(3, step="cut", status="active")
        self.assertNotIn("quiet", self.card(self.merge(now=now + 3500)))
        self.assertEqual(self.card(self.merge(now=now + 3700))["quiet"], 60)
        self.line(4, step="cut", status="done")
        self.line(5, step="check", status="active")
        self.assertEqual(self.card(self.merge(now=now + 700))["quiet"], 10)

    def test_waiting_needs_a_question_that_is_open(self):
        self.asking = {"q1"}
        self.line(2, step="cut", status="waiting", ask="q1", note="用哪张封面？")
        m = self.merge(now=time.time() + 9000)
        self.assertEqual((self.states(m)[0], self.card(m)["state"]), ("waiting", "waiting"))
        self.assertNotIn("quiet", self.card(m))                                       # the owner's time does not count
        self.asking = set()
        self.assertEqual((self.states(self.merge())[0], self.card(self.merge())["state"]), ("unknown", "unknown"))
        later = time.time() + 9000                                                    # just answered: silence starts now
        self.assertNotIn("quiet", self.card(self.merge(now=later + 300)))
        self.assertEqual(self.card(self.merge(now=later + 700))["quiet"], 10)
        self.asking = {"q2"}
        self.line(3, step="cut", status="waiting", note="无编号")
        self.assertEqual(self.states(self.merge())[0], "unknown")

    def test_a_new_serve_goes_on_from_the_line_after(self):
        self.line(2, step="cut", status="active", note="12 / 30 段")
        first = self.merge()
        self.line(3, step="cut", status="done")                 # written while no serve ran
        board = self.fresh()
        m = self.merge(board)
        self.assertEqual((self.states(m), self.dropped()), (["done", "pending", "pending"], []))     # nothing was read twice
        self.assertEqual(self.card(first)["task"], self.card(m)["task"])
        self.line(4, end="done", title="新品短片", who=None, kind="temp", since=5)
        self.gone()
        kept = self.merge(board)["ended"]
        self.assertEqual(self.merge(self.fresh())["ended"], kept)                      # and the ended card is still there

    def test_an_ended_run_stays_ended(self):
        self.line(2, end="failed", title="甲")
        self.line(3, step="cut", status="done")
        self.gone()
        m = self.merge()
        self.assertEqual((m["ended"][0]["card"]["state"], self.dropped()), ("failed", ["old"]))

    def test_in_another_pid_namespace_two_minutes_decide(self):
        self.line(2, step="cut", status="active")
        busy.write_item(self.root, {**busy.item(T, "", "temp", "x", pid=2, ns="pid:[1]"), "proc_start": "0"})
        self.assertEqual(self.card(self.merge())["state"], "active")
        p = busy.items_dir(self.root) / (busy._safe(T) + ".json")
        os.utime(p, (time.time() - 130,) * 2)
        self.assertEqual(self.merge()["ended"][0]["card"]["state"], "unknown")

    def test_ended_cards_twenty_four_hours_and_ten(self):
        now = time.time()
        self.gone()
        self.line(2, end="done")
        self.assertEqual(len(self.merge(now=now + 86000)["ended"]), 1)
        self.assertNotIn("ended", self.merge(now=now + 86500))
        self.assertFalse(busy.progress_path(self.root, T).exists())
        for i in range(12):
            task = f"run:{i:012x}"
            self.line(1, task, at=int((now - 100 + i) * 1000), plan=PLAN)
            self.line(2, task, at=int((now - 100 + i) * 1000), end="done", title=str(i))
        self.live(U)
        self.line(1, U, plan=PLAN)
        m = self.merge(now=now)
        self.assertEqual([x["label"] for x in m["ended"]], [str(i) for i in range(11, 1, -1)])       # newest first, ten
        self.assertEqual(len(list((busy.items_dir(self.root) / "progress").iterdir())), 11)
        self.assertEqual((m["task_count"], m["live_process_count"], [t["id"] for t in m["tasks"]]), (1, 0, [U]))

    def test_only_running_work_counts(self):
        self.line(2, end="done")
        self.gone()
        m = self.merge()
        self.assertEqual((m["task_count"], m["unknown_count"], m["tasks"], self.board.items()), (0, 0, [], []))
        self.assertFalse(self.board.has_running_work())
        self.assertEqual(self.board.restart_split(), (0, 0))

    def test_notes_and_names_use_the_usual_redaction(self):
        key = "sk-ant-" + "api03-" + "A1b2C3d4" * 6
        self.line(2, step="cut", status="active", note="用 " + key)
        self.line(3, step="out", status="done", file=f"/home/someone/{key}.mp4")
        text = json.dumps(self.merge(), ensure_ascii=False)
        self.assertNotIn(key, text)
        self.assertNotIn("/home/someone", text)

    def test_a_link_cannot_be_followed_out_of_the_folder(self):
        secret = self.home / "elsewhere.jsonl"
        secret.write_text(json.dumps({"v": 1, "task": U, "run": 1, "seq": 1, "at": 1, "plan": PLAN}) + "\n")
        busy.progress_path(self.root, U).symlink_to(secret)
        self.assertIsNone(self.card(self.merge(), U))


class FileAndServe(Base):
    """The finished file is sent and opened like a reply's file; serve wires the pieces together."""

    def host(self):
        from agentj import serve
        st = state.State(self.root)
        h = serve.Host.__new__(serve.Host)
        h.__dict__.update(st=st, media=media.Media(st, str(self.work)), busy=self.board)
        return h

    def test_only_a_real_file_gets_a_link(self):
        h = self.host()
        self.live()
        self.line(1, plan=[{"id": x, "label": x} for x in "abcd"])
        (self.work / "ok.txt").write_text("成品")
        (self.work / "empty.txt").touch()
        (self.home / "outside.txt").write_text("x")
        for i, (s, name) in enumerate((("a", self.work / "ok.txt"), ("b", self.work / "empty.txt"), ("c", self.work / "none.txt"),
                                       ("d", self.home / "outside.txt"))):
            self.line(i + 2, step=s, status="done", file=str(name))
        files = [s["file"] for s in self.card(self.merge(attach=h._card_file))["steps"]]
        self.assertEqual([("item" in f, f["name"]) for f in files], [(True, "ok.txt"), (False, "empty.txt"), (False, "none.txt"), (False, "outside.txt")])
        item = files[0]["item"]
        self.assertEqual({"mid", "name", "mime", "kind", "bytes", "sha256", "ref"}, set(item))
        self.assertEqual(b"".join(x[1] for x in h.media.window(item["mid"], 0)), "成品".encode())
        # a new serve sends the same file; one that is gone at the end has no link
        again = media.Media(h.st, str(self.work))
        self.assertTrue(again.window(item["mid"], 0))
        (self.work / "ok.txt").unlink()
        self.line(6, end="done")
        self.gone()
        self.assertNotIn("item", self.merge(attach=h._card_file)["ended"][0]["card"]["steps"][0]["file"])

    def test_serve_pushes_when_only_an_ended_card_changed(self):
        import inspect
        from agentj import serve
        h = self.host()
        sent = []
        h.__dict__.update(busy_sent=None, wf=SimpleNamespace(last=None), _send_p33=None, _post=lambda f, g: sent.append(g(None)))
        h.st.agent_name = lambda: "Agent J"
        self.gone()
        self.line(1, plan=PLAN)
        self.line(2, end="done", title="甲")
        self.merge()
        h._busy_changed_now()
        h._busy_changed_now()
        self.assertEqual([len(m.get("ended", [])) for m in sent], [1])
        self.merge(now=time.time() + 90000)
        h._busy_changed_now()
        self.assertEqual([len(m.get("ended", [])) for m in sent], [1, 0])
        loop = inspect.getsource(serve.Host.busy_loop)
        self.assertLess(loop.index("refresh_outside"), loop.index("refresh_cards"))      # an end line is seen before its item is missed

    def test_danger_reads_redo_and_the_command_of_a_check_step(self):
        """--redo adds no confirmation; `busy step ID -- CMD` is judged as CMD, the same as `busy run -- CMD`."""
        from agentj import danger

        def rules(cmd):
            return danger.classify("Bash", {"command": cmd}).rules
        for tail in ("diff a b", "rm -rf /"):
            for head in ("busy run --redo run:0123456789ab --label x", "busy run --redo=run:0123456789ab", "busy step check",
                         "--instance t busy step check"):
                self.assertEqual(rules(f"agentj {head} -- {tail}"), rules(tail), (head, tail))
        self.assertTrue(rules("rm -rf /"))
        self.assertIn("opaque.too_deep", rules("agentj busy run --redo '$(id)' -- diff a b"))
        for plain in ("plan cut=剪辑 --quiet cut=60", "cut active 12/30", "check --"):
            self.assertFalse(rules("agentj busy step " + plain), plain)

    def test_detach_passes_redo_on(self):
        from agentj import busy_dispatch
        import inspect
        self.assertIn("'redo'", inspect.getsource(busy_dispatch.detach))


if __name__ == "__main__":
    unittest.main()
