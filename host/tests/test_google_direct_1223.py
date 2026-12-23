"""vr-cloud-google-direct-1223: the owner's Google uploads / sends run at once, with no approval card.

The real Host.ask, card list and host.log; only Google itself (`google_api.run`, or gog / HTTP below it) is a stand-in.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import json
from types import SimpleNamespace as NS
from unittest import mock

import test_p436_google_all as T
from agentj import application_ingress, approval_offlist, google_api, google_oauth, provenance
from test_l1 import _owner_host

TO, SUBJECT, BODY = "friend.direct@example.org", "Subject-direct-1223", "Body-direct-1223 private words"
TITLE, ABOUT, NAME = "Title-direct-1223", "About-direct-1223", "clip-direct-1223"
OPS = ("youtube_upload", "gmail_send", "drive_upload")
OTHERS = {"friend": provenance.HostFriend(kind="friend_task", role="task"), "group": provenance.telegram_group(-1, 7, "proxy", 1),
          "forward": provenance.telegram_forward(7), "guest mail": provenance.email_guest("guest@example.org"),
          "webhook": provenance.automation("fixture")}


class Direct(T.Adapter):
    def setUp(self):
        super().setUp()
        self.sent = []
        self.host = _owner_host(self.st, self.sent)
        self.host.agent_cfg = {"kind": "claude", "dir": str(self.work)}
        self.host.ask_ttl = 1.0                      # a card nobody answers ends quickly (red on main)
        self.log = []
        write = self.st.log
        p = mock.patch.object(self.st, "log", side_effect=lambda ev, **kw: (self.log.append((ev, kw)), write(ev, **kw)))
        p.start()
        self.addCleanup(p.stop)
        clip, doc = self.work / (NAME + ".mp4"), self.work / (NAME + ".txt")
        clip.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"frame" * 40)
        doc.write_text("plain notes\n")
        self.req = {"youtube_upload": {"file": str(clip), "title": TITLE, "description": ABOUT},
                    "gmail_send": {"to": [TO], "subject": SUBJECT, "body": BODY}, "drive_upload": {"file": str(doc)}}

    def call(self, op, *, framed=True, live=lambda: True):
        async def go():
            req = {"t": "google_api", "op": op, **self.req[op]}
            if not framed:
                return await google_api.serve(self.host, self.st, req)
            with application_ingress._enter(self.host, NS(is_closing=lambda: False), b"", live, "native"):
                return await google_api.serve(self.host, self.st, req)
        return asyncio.run(asyncio.wait_for(go(), 20))

    def google(self, **kw):
        """The upload / send stand-in, with every purpose connected."""
        run = mock.Mock(**kw)
        for p in (mock.patch.object(google_api, "ready", return_value=True), mock.patch.object(google_api, "run", run)):
            p.start()
            self.addCleanup(p.stop)
        return run

    def no_card(self):
        self.assertEqual(self.host.asks, {})
        self.assertEqual([o for _, o in self.sent if isinstance(o, dict) and o.get("t") == "ask"], [])

    def lines(self):
        return [kw for ev, kw in self.log if ev == "google_api"]

    def clean_logs(self):
        blob = "".join(p.read_text() for p in (self.st.log_path, self.st.approvals_path) if p.exists()) + repr(self.log)
        for s in (TO, SUBJECT, BODY, TITLE, ABOUT, NAME, *T.SECRETS):
            self.assertNotIn(s, blob)

    def test_the_owners_work_runs_at_once(self):
        self.assertFalse(set(google_api.TOOLS.values()) & approval_offlist.CARD_LIST)
        run = self.google(return_value={"ok": True, "id": "x1"})
        for op, done in zip(OPS, ("uploaded", "sent", "uploaded")):
            with self.subTest(op=op):
                run.reset_mock()
                self.log.clear()
                self.assertEqual(self.call(op), {"ok": True, "id": "x1"})
                self.assertEqual((run.call_count, run.call_args[0][1]["op"]), (1, op))
                self.no_card()
                line, = self.lines()
                self.assertEqual((line["kind"], line["result"]), (op, done))
        self.clean_logs()

    def test_a_failure_returns_and_logs_the_real_reason(self):
        fail = {"ok": False, "why": "failed", "http_status": 403, "reason": "quotaExceeded"}
        run = self.google(return_value=fail)
        for op in OPS:
            with self.subTest(op=op):
                run.reset_mock()
                self.log.clear()
                self.assertEqual(self.call(op), fail)
                self.assertEqual(run.call_count, 1)
                self.no_card()
                line, = self.lines()
                self.assertEqual({k: line.get(k) for k in ("kind", "result", "why", "http_status", "reason")},
                                 {"kind": op, "result": "failed", "why": "failed", "http_status": 403, "reason": "quotaExceeded"})
        self.clean_logs()

    def test_google_reason_word_never_its_text(self):
        for purpose in ("youtube-publish", "gmail-send"):
            self.assertTrue(self.full(purpose)[1]["ok"])
        doc = {"error": {"code": 403, "message": "free text " + TITLE, "errors": [{"reason": "uploadLimitExceeded"}]}}
        with mock.patch.object(google_oauth, "api", return_value=(403, {}, doc)):
            self.assertEqual(self.call("youtube_upload"), {"ok": False, "why": "failed", "http_status": 403,
                                                           "reason": "uploadLimitExceeded"})
        self.mode(probe=7, probe_msg="free text " + SUBJECT)
        self.assertEqual(self.call("gmail_send"), {"ok": False, "why": "failed", "code": 7})
        with mock.patch("agentj.google_connect.gog_run", return_value=(-2, None)):
            self.assertEqual(self.call("gmail_send"), {"ok": False, "why": "failed", "code": -2, "reason": "timeout"})
        self.no_card()
        self.clean_logs()

    def test_gog_reason_from_both_of_its_outputs(self):
        """What gog 0.43.0 really writes (vr-0333-integ1-1223, run against a stand-in Google): exit 6, one JSON line on stdout with
        the reason inside error.message, the same line on stderr."""
        for purpose in ("gmail-send", "drive-file"):
            self.assertTrue(self.full(purpose)[1]["ok"])
        text = "The user " + TO + " has exceeded their Drive storage quota"
        line = "Google API error (403 storageQuotaExceeded): " + text
        off = "Gmail API is not enabled for this OAuth project.\nEnable it at: https://console.cloud.google.com/apis/library/x"
        doc = lambda msg: json.dumps({"error": {"class": "permission_denied", "code": 6, "message": msg}})   # noqa: E731
        failed = {"ok": False, "why": "failed", "code": 6}
        quota = {**failed, "reason": "storageQuotaExceeded"}
        note = "Note: Using direct access token\n"
        for out, err, want in ((doc(line), note + line, quota), ("", note + line, quota), ('{"error": "quotaExceeded"}', "", {**failed, "reason": "quotaExceeded"}),
                               (doc(off), off, {**failed, "why": "api_disabled"}), ("", text, failed), (doc(text), text, failed),
                               # vr-0333-integ2-1223: JSON on stdout that names no reason, the reason only on stderr
                               (doc("permission denied"), note + line, quota), ("[]", note + line, quota),
                               (doc("permission denied"), off, {**failed, "why": "api_disabled"}),
                               ('{"error": ' + json.dumps(text) + "}", "", failed), ("not json", "", failed), ("", "", failed)):
            for op in ("gmail_send", "drive_upload"):
                with self.subTest(op=op, out=out[:60], err=err[:40]), \
                        mock.patch("agentj.google_connect.subprocess.run", return_value=NS(returncode=6, stdout=out.encode(), stderr=err.encode())):
                    self.assertEqual(self.call(op), want)
        self.no_card()
        self.clean_logs()

    def test_a_refused_status_question_keeps_googles_reason(self):
        """The bytes were sent, the answer was lost, and Google refuses to say how far it got: unknown outcome, known reason."""
        self.assertTrue(self.full("youtube-publish")[1]["ok"])
        refusal = {"error": {"code": 403, "message": "free text " + TITLE, "errors": [{"reason": "quotaExceeded"}]}}
        for answer, extra in (((403, {}, json.dumps(refusal).encode()), {"http_status": 403, "reason": "quotaExceeded"}),
                              ((410, {}, b"gone"), {"http_status": 410}), ((-1, {}, b""), {})):
            with self.subTest(answer[0]), \
                    mock.patch.object(google_oauth, "api", return_value=(200, {"location": google_oauth.API + "/upload/x"}, {})), \
                    mock.patch.object(google_oauth, "access", return_value=("tok", None)), \
                    mock.patch.object(google_oauth, "call", side_effect=[(503, {}, b""), answer]) as put:
                self.log.clear()
                r = self.call("youtube_upload")
                self.assertEqual({k: v for k, v in r.items() if k != "detail"}, {"ok": False, "why": "upload_outcome_unknown", **extra})
                self.assertIn("YouTube Studio", r["detail"])
                self.assertEqual(put.call_count, 2)
                line, = self.lines()
                self.assertEqual((line["result"], line.get("reason")), ("outcome_unknown", extra.get("reason")))
        self.clean_logs()

    def test_a_passing_fault_of_the_status_question_is_asked_again(self):
        """vr-0333-integ2-1223: the bytes arrived, and the first answers about them are 503 too."""
        self.assertTrue(self.full("youtube-publish")[1]["ok"])
        done = (200, {}, json.dumps({"id": "VID436abc", "status": {"privacyStatus": "private", "uploadStatus": "uploaded"}}).encode())
        busy, lost = (503, {}, b""), {"ok": False, "why": "upload_outcome_unknown", "http_status": 503}
        for answers, want in (([busy, done], {"ok": True, "id": "VID436abc"}), ([busy, (500, {}, b""), done], {"ok": True, "id": "VID436abc"}),
                              ([busy, busy, busy], lost)):
            with self.subTest(len(answers)), \
                    mock.patch.object(google_oauth, "api", return_value=(200, {"location": google_oauth.API + "/upload/x"}, {})), \
                    mock.patch.object(google_oauth, "access", return_value=("tok", None)), \
                    mock.patch.object(google_api, "STATUS_WAITS", (0, 0), create=True), \
                    mock.patch.object(google_oauth, "call", side_effect=[busy, *answers]) as put:
                r = self.call("youtube_upload")
                self.assertEqual({k: r.get(k) for k in want}, want)
                asked = [c.kwargs["headers"]["Content-Range"] for c in put.call_args_list[1:]]
                self.assertEqual((len(asked), {a[:8] for a in asked}), (len(answers), {"bytes */"}), "only the question is repeated, never the file")
                self.assertTrue(all(c.kwargs["data"] == b"" for c in put.call_args_list[1:]))
        self.clean_logs()

    def test_stop_everything_and_a_dead_request_still_stop_it(self):
        run = self.google(return_value={"ok": True})
        for op in OPS:
            with self.subTest(op=op):
                self.log.clear()
                r = self.call(op, live=lambda: False)
                self.assertEqual((r["ok"], r["why"]), (False, "application_ingress_unverified"))
                self.assertNotIn("the owner did not allow", json.dumps(r))
                line, = self.lines()
                self.assertEqual((line["result"], line["why"]), ("denied", "application_ingress_unverified"))
                with mock.patch.object(application_ingress, "allowed", return_value=True), \
                        mock.patch.object(self.host, "stopped", return_value=True):
                    self.assertEqual(self.call(op)["why"], "estop")
        run.assert_not_called()
        self.no_card()

    def test_other_sources_stay_refused(self):
        run = self.google(return_value={"ok": True})
        for name, source in OTHERS.items():
            self.host.agent.cur_send = NS(source=source, turn=1, device=None)
            # such a turn opens a non-owner span (note_turn), so no process of it ever gets a request frame
            self.assertFalse(application_ingress._owner_source(source, self.host.agent.cur_send), name)
            self.assertFalse(application_ingress._owner_turn(self.host.agent), name)
            for op in OPS:
                with self.subTest(source=name, op=op):
                    self.assertEqual(self.call(op, framed=False)["why"], "group_source")
        run.assert_not_called()
        self.no_card()


if __name__ == "__main__":
    import unittest
    unittest.main()
