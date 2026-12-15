"""0.31.19 M5 (st_E-knnYNoNpyV0EEbb7o7vA, st_9er4VcNbQkbsbSOkyqbrJA): `agentj browser wait` ends on a done condition.

Text / URL / element: any hit prints `DONE: <kind>` and exits 0, with at most one confirming read after the hit; a miss
ends `BLOCKED: timeout` (3) or `BLOCKED: max_steps` (4). The page answers a fixed hit code only. A browser fault report
(any component, `at:browser.py`) now carries the last `agentj browser` commands as fixed codes and counts — never page
text, URL queries or condition strings. Real Chromium runs on a loopback page; the rest uses stand-ins."""
import _hermetic  # noqa: F401,I001
import argparse
import contextlib
import http.server
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from agentj import browser, browser_ego, browser_sites as bs, browser_until as bu, support_incident  # noqa: E402
from agentj.state import State  # noqa: E402
import test_p114 as browser_tests  # noqa: E402

SECRET_TEXT = "fixture-private-page-line"
SECRET_QUERY = "order=fixture-query-9917"


def args(**kw):
    base = dict(until_text=None, until_url=None, until_selector=None, timeout=60, max_steps=None, confirm=False,
                tab=None, json=False)
    return SimpleNamespace(**{**base, **kw})


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def run(a, ask):
    clock, out = Clock(), io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = bu.cmd(a, ask, sleep=clock.sleep, clock=clock)
    return rc, out.getvalue()


class Loop(unittest.TestCase):
    """The CLI loop against a stand-in host: exit codes, one output line, reads after the hit."""

    def asker(self, hit_at=None, kind="text", confirm_hit=True, fail=None):
        calls = []

        def ask(req):
            calls.append(req)
            if fail:
                return {"ok": False, "reason": fail}
            if req.get("confirm"):
                return {"ok": True, "hit": kind if confirm_hit else None}
            n = len(calls)
            return {"ok": True, "hit": kind if hit_at and n >= hit_at else None, "tab": "T1" if hit_at and n >= hit_at else None}
        return ask, calls

    def test_each_condition_kind_ends_done_with_no_read_after_the_hit(self):
        for kind in bu.KINDS:
            with self.subTest(kind=kind):
                ask, calls = self.asker(hit_at=3, kind=kind)
                rc, out = run(args(**{"until_" + kind: "x"}), ask)
                self.assertEqual(rc, 0)
                self.assertEqual(out.splitlines(), [out.strip()])
                self.assertTrue(out.startswith(f"DONE: {kind} steps=3"), out)
                self.assertIn("结束本轮 / end the turn", out)
                self.assertEqual(len(calls), 3, "no read after the hit")
                self.assertEqual(calls[0][kind], "x")

    def test_confirm_reads_exactly_once_after_the_hit(self):
        ask, calls = self.asker(hit_at=2)
        rc, out = run(args(until_text="x", confirm=True, json=True), ask)
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out), {"result": "DONE", "hit": "text", "steps": 3})
        self.assertEqual(len(calls), 3)
        self.assertTrue(calls[1]["hold"] and calls[2]["confirm"])
        self.assertEqual(calls[2]["tab"], "T1", "the confirming read looks at the tab that hit")
        ask, calls = self.asker(hit_at=1, confirm_hit=False)
        rc, out = run(args(until_text="x", confirm=True), ask)
        self.assertEqual((rc, len(calls)), (5, 2))
        self.assertTrue(out.startswith("BLOCKED: unconfirmed"))

    def test_timeout_and_max_steps_are_blocked_with_their_own_codes(self):
        ask, calls = self.asker()
        rc, out = run(args(until_url="/done", timeout=5), ask)
        self.assertEqual(rc, 3)
        self.assertTrue(out.startswith("BLOCKED: timeout steps=5"), out)
        self.assertTrue(calls[-1]["last"] and calls[-1]["why"] == "timeout")
        self.assertFalse(any(c["last"] for c in calls[:-1]))
        ask, calls = self.asker()
        rc, out = run(args(until_selector="#ok", max_steps=4, json=True), ask)
        self.assertEqual(rc, 4)
        self.assertEqual(json.loads(out), {"result": "BLOCKED", "reason": "max_steps", "steps": 4})
        self.assertEqual(len(calls), 4)

    def test_browser_problem_and_missing_condition(self):
        ask, calls = self.asker(fail="not_running")
        rc, out = run(args(until_text="x"), ask)
        self.assertEqual((rc, len(calls)), (1, 1))
        self.assertTrue(out.startswith("BLOCKED: not_running"))
        ask, calls = self.asker(fail="Free text?q=1")
        self.assertTrue(run(args(until_text="x"), ask)[1].startswith("BLOCKED: browser_unavailable"))
        rc, out = run(args(), ask)
        self.assertEqual(rc, 2)
        self.assertTrue(out.startswith("BLOCKED: no_condition"))

    def test_cli_parser_accepts_the_options(self):
        p = argparse.ArgumentParser()
        browser.add_parser(p.add_subparsers(dest="cmd"))
        a = p.parse_args(["browser", "wait", "--until-text", "发布成功", "--until-url", "/ok", "--until-selector", "#r",
                          "--max-steps", "3", "--timeout", "30", "--confirm", "--tab", "ABC", "--json"])
        self.assertEqual((a.bcmd, a.until_text, a.until_url, a.until_selector, a.max_steps, a.timeout, a.confirm, a.tab),
                         ("wait", "发布成功", "/ok", "#r", 3, 30, True, "ABC"))


class HostProbe(browser_tests.Base):
    """The host side without a browser: shapes, owner-run browsers, Ego Lite scope, logging."""

    def test_bad_shapes_and_owner_browser_need_a_tab(self):
        for req in ({}, {"text": ""}, {"text": "x" * 513}, {"text": 1}, {"text": "x", "tab": "a b"}):
            with self.subTest(req=req):
                self.assertEqual(bu.probe(self.st, {"action": "wait", **req})["reason"], "shape")
        with patch.object(bs, "connection", return_value=({"adopted": True, "ws": "ws://127.0.0.1:1/x"}, None)), \
                patch.object(bu, "_cdp", side_effect=AssertionError("owner tabs read")):
            self.assertEqual(bu.probe(self.st, {"text": "x"})["reason"], "tab_required")
        with patch.object(bs, "connection", return_value=(None, "ego_not_running")):
            self.assertEqual(browser.execute({"action": "wait", "text": "x"}, self.st)["reason"], "ego_not_running")

    def test_ego_lite_is_named_not_read(self):
        rt = {"backend": "ego-lite", "cli": "/x/ego", "profile_id": "prof-1"}
        with patch.object(bs, "connection", return_value=(rt, None)), \
                patch.object(browser_ego, "_invoke", side_effect=AssertionError("Ego Lite page read")):
            self.assertEqual(bu.probe(self.st, {"text": "x"}), {"ok": False, "reason": "ego_browser_cli"})

    def test_terminal_states_are_logged_once_with_codes_only(self):
        with patch.object(bs, "connection", return_value=({"ws": "ws://127.0.0.1:1/x"}, None)):
            with patch.object(bu, "_cdp", return_value=("", None)):
                bu.probe(self.st, {"text": SECRET_TEXT, "step": 1})                       # a miss mid-way: no row
                bu.probe(self.st, {"text": SECRET_TEXT, "step": 7, "last": True, "why": "max_steps"})
            with patch.object(bu, "_cdp", return_value=("url", "T9")):
                bu.probe(self.st, {"url": SECRET_QUERY, "step": 2, "hold": True})          # waiting for the confirm
                bu.probe(self.st, {"url": SECRET_QUERY, "step": 3, "confirm": True})
        rows = [json.loads(x) for x in self.st.log_path.read_text().splitlines()]
        rows = [{k: r.get(k) for k in ("action", "result", "reason", "kind", "count")} for r in rows if r["ev"] == "browser_cmd"]
        self.assertEqual(rows, [{"action": "wait", "result": "blocked", "reason": "max_steps", "kind": None, "count": 7},
                                {"action": "wait", "result": "done", "reason": None, "kind": "url", "count": 3}])
        self.assertNotIn(SECRET_TEXT, self.st.log_path.read_text())
        self.assertNotIn(SECRET_QUERY, self.st.log_path.read_text())


class Report(browser_tests.Base):
    """st_9er4: `agent unexpected-result at:browser.py` used to say only the file name."""

    def test_browser_fault_report_has_codes_and_counts_only(self):
        self.st.log("browser_start_failed", detail="/fixture/profile")
        bu.note(self.st, "check", "failed", "auth_required")
        bu.note(self.st, "open", "failed", "https://shop.example/pay?" + SECRET_QUERY)       # not a code: dropped
        bu.note(self.st, "wait", "blocked", "timeout", None, 30)
        bu.note(self.st, "wait", "done", None, "text", 4)
        body = support_incident.message(self.st, "agent", "unexpected-result", "browser.py")
        lines = body.splitlines()
        self.assertIn("Recent browser failure or exit events in host.log: browser_start_failed", lines)
        self.assertIn("Recent agentj browser commands in host.log: open failed; wait blocked reason=timeout steps=30; "
                      "wait done kind=text steps=4", lines)
        for leak in (SECRET_QUERY, "shop.example", "/fixture/profile", "?"):
            self.assertNotIn(leak, body)
        other = support_incident.message(self.st, "agent", "unexpected-result", None)
        self.assertNotIn("browser", other)

    def test_report_without_browser_rows_says_none_matched(self):
        body = support_incident.message(self.st, "other", "unexpected-result", "browser.py")
        self.assertIn("Recent agentj browser commands in host.log: none matched", body.splitlines())

    def test_forged_log_rows_cannot_carry_text(self):
        with self.st.log_path.open("a") as f:
            for row in ({"ev": "browser_cmd", "action": "wait", "result": "done", "kind": SECRET_TEXT, "count": 10 ** 9},
                        {"ev": "browser_cmd", "action": SECRET_TEXT, "result": SECRET_TEXT, "reason": "UPPER case"}):
                f.write(json.dumps(row) + "\n")
        out = bu.recent(self.st)
        self.assertEqual(out, "wait done")
        self.assertNotIn(SECRET_TEXT, out)

    def test_other_browser_commands_are_noted(self):
        with patch.object(browser, "wake", return_value=None), \
                patch.object(browser, "endpoint", return_value={"ok": False, "reason": "not_running"}):
            browser.execute({"action": "endpoint"}, self.st)
        self.assertEqual(bu.recent(self.st), "endpoint failed reason=not_running")


class Page:
    def __init__(self):
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                done = self.path.startswith("/done")
                body = (f"<!doctype html><meta charset=utf-8><title>t</title><p>{SECRET_TEXT}</p>"
                        + ("<div id=receipt>发布成功</div>" if done else "<p>editing</p>")).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(body)
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.origin = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@unittest.skipUnless(sys.platform.startswith("linux") and browser_tests.chrome_path(), "requires Linux Chromium")
class RealBrowser(browser_tests.Base):
    def setUp(self):
        super().setUp()
        self.page = Page()
        self.addCleanup(self.page.close)
        chrome = {"path": browser_tests.chrome_path(), "version": "sys", "platform": "linux-x64"}
        with patch.object(browser, "installed", return_value=chrome):
            proc, _ = browser.start_browser(self.st, headless=True)
        self.addCleanup(self.stop, proc)
        from agentj.browser_cdp import CDP
        self.cdp = CDP(browser.runtime(self.st)["ws"])
        self.addCleanup(self.cdp.close)
        self.tab = self.cdp.new_tab(self.page.origin + "/edit")
        self.addCleanup(self.cdp.close_tab, self.tab)

    @staticmethod
    def stop(proc):
        try:
            browser.stop_proc(proc)
        except subprocess.TimeoutExpired:     # a loaded host can be slow to close Chromium; still never leave it running
            proc.kill()
            proc.wait(30)

    def ask(self, calls):
        def ask(req):
            if len(calls) == 1 and not req.get("confirm"):
                s = self.cdp.attach(self.tab)        # the Agent's own click lands between two checks
                self.cdp.call("Page.navigate", {"url": self.page.origin + "/done?" + SECRET_QUERY}, session=s, timeout=30)
                self.cdp.detach(s)
                import time
                time.sleep(1.5)
            res = browser.execute(req, self.st)
            calls.append(res)
            return res
        return ask

    def test_text_url_and_element_each_end_done_on_a_real_page(self):
        for kw, kind in (({"until_text": "发布成功"}, "text"), ({"until_url": "/done?"}, "url"),
                         ({"until_selector": "#receipt"}, "selector")):
            with self.subTest(kind=kind):
                s = self.cdp.attach(self.tab)
                self.cdp.call("Page.navigate", {"url": self.page.origin + "/edit"}, session=s, timeout=30)
                self.cdp.detach(s)
                calls = []
                with patch.object(bu, "GAP", 0.2):
                    rc, out = run(args(confirm=True, timeout=30, **kw), self.ask(calls))
                self.assertEqual(rc, 0, out)
                self.assertTrue(out.startswith(f"DONE: {kind}"), out)
                first = next(i for i, r in enumerate(calls) if r.get("hit"))
                self.assertEqual(len(calls) - 1 - first, 1, "exactly the one confirming read after the hit")
        body = support_incident.message(self.st, "agent", "unexpected-result", "browser.py")
        self.assertIn("wait done kind=selector steps=", body)
        for leak in (SECRET_TEXT, SECRET_QUERY, "发布成功", "#receipt", "127.0.0.1"):
            self.assertNotIn(leak, body)
            self.assertNotIn(leak, self.st.log_path.read_text())

    def test_unmet_condition_times_out_and_bad_selector_is_named(self):
        with patch.object(bu, "GAP", 0.2):
            rc, out = run(args(until_text="never-on-this-page", timeout=1),
                          lambda req: browser.execute(req, self.st))
        self.assertEqual(rc, 3)
        self.assertTrue(out.startswith("BLOCKED: timeout"), out)
        res = browser.execute({"action": "wait", "selector": "##"}, self.st)
        self.assertEqual(res["reason"], "bad_selector")
        self.assertIn("wait blocked reason=timeout", bu.recent(self.st))


if __name__ == "__main__":
    unittest.main()
