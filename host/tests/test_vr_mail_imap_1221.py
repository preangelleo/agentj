import _hermetic  # noqa: F401
import asyncio
import imaplib
import io
import json
import pathlib
import ssl
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from agentj import mail, mail_read


class IMAP:
    def __init__(self, count, next_uid, failure=None):
        self.count = count
        self.untagged_responses = {"UIDVALIDITY": [b"9"], "UIDNEXT": [str(next_uid).encode()]}
        self.failure = failure
        self.commands = []

    def login(self, user, password):
        if self.failure == "login":
            return "NO", [b"[AUTHENTICATIONFAILED] redacted in production"]
        return "OK", [b""]

    def select(self, folder, readonly):
        if self.failure == "select_overlong":
            raise imaplib.IMAP4.error("got more than 1000000 bytes")
        if self.failure == "select":
            return "NO", [b""]
        return "OK", [str(self.count).encode()]

    def uid(self, cmd, *args):
        self.commands.append((cmd, args))
        if cmd == "SEARCH":
            if self.failure == "search":
                return "NO", [b""]
            if self.failure == "overlong" or "ALL" in args:
                client = object.__new__(imaplib.IMAP4)
                client.file = io.BytesIO(b"* SEARCH " + b"1" * 1000001 + b"\r\n")
                client.readline()
                raise AssertionError("imaplib accepted the oversized response")
            if args == (None, "5000"):
                return "OK", [b"5123"]
            if args == (None, "12"):
                return "OK", [b"11"]
            if args == (None, "UID", "11:65546"):
                return "OK", [b"11"]
            if args == (None, "UID", "65547:65547"):
                return "NO", [b""]
            assert args == (None, "UID", "11:12"), args
            return "OK", [b"11 12"]
        if self.failure == "fetch" and args[0] == "12":
            return "NO", [b""]
        uid = args[0].encode()
        if args[1] == "(RFC822.SIZE)":
            size = b"9" * 5000 if self.failure == "long_size" else b"4"
            return "OK", [b"1 (UID " + uid + b" RFC822.SIZE " + size + b")"]
        if self.failure == "truncated" and uid == b"12":
            return "OK", [(b"2 (UID 12 BODY[] {4}", b"t"), b")"]
        if self.failure == "wrong_uid":
            uid = b"99"
        return "OK", [(b"1 (BODY[] {4}", b"test"), b" UID " + uid + b")"]

    def logout(self):
        pass


class BoundedInbox(unittest.TestCase):
    cfg = {"username": "", "address": "example@invalid.example"}

    def poll(self, client, cursor=None, epoch=None):
        with patch.object(mail, "_imap", return_value=client), patch.object(mail, "_imap_id"), \
                patch.object(mail.mail_recovery, "reconnect", return_value=None):
            return mail.fetch_new(self.cfg, "synthetic", epoch, cursor)

    def test_large_and_empty_first_sync_do_not_search_all(self):
        for count, next_uid in ((1_000_001, 1_100_001), (0, 1)):
            with self.subTest(count=count):
                client = IMAP(count, next_uid)
                got = self.poll(client)
                self.assertEqual(got, {"uidvalidity": 9, "baseline": True, "max_uid": next_uid - 1, "mails": []})
                self.assertEqual(client.commands, [])

    def test_overlong_line_uses_fixed_search_code(self):
        with self.assertRaises(mail.MailError) as err:
            self.poll(IMAP(12, 13, "overlong"), 10, 9)
        self.assertEqual(err.exception.why, "imap_search_line_too_long")

    def test_phase_errors_and_next_poll_reuses_cursor(self):
        with patch.object(mail, "_imap", side_effect=OSError("redact")), \
                patch.object(mail.mail_recovery, "reconnect", return_value=None):
            with self.assertRaises(mail.MailError) as err:
                mail.fetch_new(self.cfg, "synthetic", 9, 10)
            self.assertEqual(err.exception.why, "imap_connect")

        for stage in ("login", "select", "search", "fetch"):
            with self.subTest(stage=stage), self.assertRaises(mail.MailError) as err:
                self.poll(IMAP(12, 13, stage), 10, 9)
            self.assertEqual(err.exception.why, "imap_" + stage)

        got = self.poll(IMAP(12, 13), 10, 9)
        self.assertFalse(got["baseline"])
        self.assertEqual(got["mails"], [(11, 4, b"test"), (12, 4, b"test")])

    def test_absent_uidnext_only_searches_last_sequence(self):
        for count, expected, commands in ((5000, 5123, [("SEARCH", (None, "5000"))]), (0, 0, [])):
            client = IMAP(count, 1)
            del client.untagged_responses["UIDNEXT"]
            self.assertEqual(self.poll(client)["max_uid"], expected)
            self.assertEqual(client.commands, commands)

    def test_bad_mailbox_metadata_cannot_baseline_even_after_epoch_change(self):
        for count, next_uid in ((12, 1), (12, 4294967296), (12, "bad"), (4294967296, 1)):
            for cursor, epoch in ((None, None), (10, 8)):
                with self.subTest(count=count, next_uid=next_uid, cursor=cursor), self.assertRaises(mail.MailError) as err:
                    self.poll(IMAP(count, next_uid), cursor, epoch)
                self.assertEqual(err.exception.why, "imap_select")
        client = IMAP(12, 1)
        del client.untagged_responses["UIDNEXT"]
        with self.assertRaises(mail.MailError) as err:
            self.poll(client)
        self.assertEqual(err.exception.why, "imap_search")

    def test_failed_second_uid_window_precedes_all_fetches(self):
        client = IMAP(12, 65548)
        with self.assertRaises(mail.MailError) as err:
            self.poll(client, 10, 9)
        self.assertEqual(err.exception.why, "imap_search")
        self.assertEqual(client.commands, [("SEARCH", (None, "UID", "11:65546")), ("SEARCH", (None, "UID", "65547:65547"))])

    def test_invalid_fetch_metadata_is_stage_specific(self):
        for flaw in ("truncated", "long_size", "wrong_uid"):
            with self.subTest(flaw=flaw), self.assertRaises(mail.MailError) as err:
                self.poll(IMAP(12, 13, flaw), 10, 9)
            self.assertEqual(err.exception.why, "imap_fetch")

    def test_wrong_server_size_does_not_stall_the_inbox(self):
        client = IMAP(12, 13)
        answer = client.uid
        def uid(cmd, *args):
            if args[-1] == "(RFC822.SIZE)" and args[0] == "11":
                return "OK", [b"1 (UID 11 RFC822.SIZE 9)"]
            return answer(cmd, *args)
        with patch.object(client, "uid", side_effect=uid):
            got = self.poll(client, 10, 9)
        self.assertEqual([(u, raw) for u, _, raw in got["mails"]], [(11, b"test"), (12, b"test")])

    def test_login_transport_does_not_attempt_recovery(self):
        for error in (TimeoutError, OSError, ssl.SSLError, imaplib.IMAP4.abort):
            client = IMAP(0, 1)
            with self.subTest(error=error), patch.object(client, "login", side_effect=error("do not expose")), \
                    patch.object(mail, "_imap", return_value=client), patch.object(mail, "_imap_id"), \
                    patch.object(mail.mail_recovery, "reconnect") as reconnect:
                with self.assertRaises(mail.MailError) as err:
                    mail.imap_login(self.cfg, "synthetic")
                self.assertEqual(err.exception.why, "imap_login_failed")
                reconnect.assert_not_called()

    def test_expect_retries_incomplete_header_batch_without_marking_examined(self):
        client = IMAP(2, 13)
        stamp = b' INTERNALDATE "21-Dec-2026 00:00:00 +0000"'
        def row(uid):
            return [(b"1 (UID " + str(uid).encode() + stamp + b" RFC822.SIZE 4 BODY[HEADER] {4}", b"test"), b")"]
        checked = set()
        with patch.object(mail, "imap_login", return_value=client), patch.object(mail_read, "latest_uids", return_value=[11, 12]), \
                patch.object(client, "uid", side_effect=[("OK", row(11)), ("OK", row(11) + row(12))]):
            with self.assertRaises(mail.MailError) as err:
                mail.expect_look(self.cfg, "synthetic", checked, 0)
            self.assertEqual(err.exception.why, "imap_fetch")
            self.assertEqual(checked, set())
            headers = mail.expect_look(self.cfg, "synthetic", checked, 0)
            self.assertEqual([(uid, size) for uid, _, _, size in headers], [(11, 4), (12, 4)])
            self.assertEqual(checked, {11, 12})

    def test_diagnostics_classify_overlong_select(self):
        with patch.object(mail, "imap_login", return_value=IMAP(0, 1, "select_overlong")), patch.object(mail, "smtp_open"):
            result = mail.test_connection(self.cfg, "synthetic")
        self.assertEqual(result["imap"], "imap_select_line_too_long")
        self.assertFalse(result["ok"])


class PersistedPoll(unittest.IsolatedAsyncioTestCase):
    async def test_failed_second_fetch_keeps_persisted_uid_and_retries_full_batch(self):
        class Store:
            def __init__(self, root):
                self.root = pathlib.Path(root)

            def write_private(self, path, data):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)

            def log(self, *_args, **_kwargs):
                pass

        with tempfile.TemporaryDirectory() as root:
            st = Store(root)
            host = SimpleNamespace(st=st, stopped=lambda: False, stopping=asyncio.Event())
            manager = mail.Mail(host)
            cfg = mail.blank_config()
            cfg.update(enabled=True, address="example@invalid.example", generation="synthetic",
                       imap={**cfg["imap"], "host": "imap.invalid"},
                       smtp={**cfg["smtp"], "host": "smtp.invalid"})
            mail.save_config(st, cfg)
            state = mail.read_state(st)
            state.update(uidvalidity=9, last_uid=10, last_ok=123)
            mail.save_state(st, state)
            received = []

            async def process(_cfg, uid, _size, _raw):
                received.append(uid)
                updated = mail.read_state(st)
                updated["last_uid"] = uid
                mail.save_state(st, updated)
                return "skipped"

            changed = IMAP(12, 1)
            changed.untagged_responses["UIDVALIDITY"] = [b"10"]
            second_window = IMAP(12, 65548)
            failures = [(changed, "imap_select"), (second_window, "imap_search"),
                        (IMAP(12, 13, "fetch"), "imap_fetch"), (IMAP(12, 13, "truncated"), "imap_fetch")]
            with patch.object(manager, "password", return_value="synthetic"), \
                    patch.object(manager, "recover", new=AsyncMock()), \
                    patch.object(manager, "reconcile_read", new=AsyncMock()), \
                    patch.object(manager, "one", side_effect=process), \
                    patch.object(mail, "_imap_id"), \
                    patch.object(mail, "_imap", side_effect=[c for c, _ in failures] + [IMAP(12, 13)]):
                for client, code in failures:
                    with self.subTest(code=code, failure=client.failure):
                        self.assertEqual((await manager.check())["why"], code)
                        after_failure = mail.read_state(st)
                        self.assertEqual((after_failure["uidvalidity"], after_failure["last_uid"]), (9, 10))
                        self.assertEqual(after_failure["last_error"], code)
                        self.assertEqual(after_failure["last_ok"], 123)
                        self.assertEqual(received, [])
                self.assertFalse(any(cmd == "FETCH" for cmd, _ in second_window.commands))
                self.assertTrue((await manager.check())["ok"])
                self.assertEqual(received, [11, 12])
                self.assertEqual(mail.read_state(st)["last_uid"], 12)

    async def test_incomplete_history_never_records_legacy_scan_completion(self):
        with tempfile.TemporaryDirectory() as root:
            root = pathlib.Path(root)
            (root / mail.CONFIG).touch()
            log = root / "mock-events"
            mid = "a" * 32
            log.write_text(json.dumps({"ev": "mail_baseline", "ts": (root / mail.CONFIG).stat().st_mtime}) + "\n"
                           + json.dumps({"ev": "mail_notice", "id": mid}) + "\n")
            m = SimpleNamespace(st=SimpleNamespace(log_path=log))
            receipt = {"rows": {}}
            client = IMAP(1, 12)
            with patch.object(mail, "read_config", return_value={}), \
                    patch.object(mail, "read_state", return_value={"seen": [mid], "last_uid": 11, "uidvalidity": 9}), \
                    patch.object(mail, "root", return_value=root), patch.object(mail_read, "load", return_value=receipt), \
                    patch.object(mail_read, "save") as save, patch.object(mail, "imap_login", return_value=client), \
                    patch.object(mail_read, "latest_uids", return_value=[11]), patch.object(client, "uid", return_value=("OK", [None])):
                with self.assertRaises(mail.MailError) as err:
                    await mail_read.reconcile(m, {}, "synthetic")
                self.assertEqual(err.exception.why, "imap_fetch")
                self.assertNotIn("legacy_scanned", receipt)
                save.assert_not_called()


class FinalReview(unittest.IsolatedAsyncioTestCase):
    def test_sequence_windows_require_complete_unique_results(self):
        client = IMAP(5000, 6000)
        for rows in ([b""], [b"21"], [b"21 21"], [b"21 22", b"23"]):
            with self.subTest(rows=rows), patch.object(client, "uid", return_value=("OK", rows)):
                with self.assertRaises(mail.MailError) as err:
                    mail_read.latest_uids(client, 2, 1000, 30)
                self.assertEqual(err.exception.why, "imap_search")

        def window(command, charset, bounds):
            lo, hi = map(int, bounds.split(":"))
            return "OK", [b" ".join(str(i + 100).encode() for i in range(lo, hi + 1))]

        with patch.object(client, "uid", side_effect=window) as search:
            self.assertEqual(mail_read.latest_uids(client, 5000, 1000, 1200), list(range(201, 1201)))
            self.assertEqual([c.args[-1] for c in search.call_args_list], ["905:5000", "1:904"])

    def test_diagnostic_sampling_disconnect_does_not_escape(self):
        client = IMAP(1, 2)
        with patch.object(mail, "imap_login", side_effect=[client, mail.MailError("imap_connect")]), \
                patch.object(mail, "smtp_open"):
            result = mail.test_connection({}, "synthetic")
        self.assertTrue(result["ok"])
        self.assertEqual(result["auth_sample"], {"checked": 0, "with_results": 0, "servid": None})

    async def test_expect_retries_when_literal_is_shorter_than_header_size(self):
        client = IMAP(1, 12)
        head = b"From: test@invalid.example\r\n\r\n"
        stamp = b' INTERNALDATE "21-Dec-2026 00:00:00 +0000"'
        prefix = b"1 (UID 11" + stamp + b" RFC822.SIZE %d BODY[HEADER] {%d}" % (len(head) + 4, len(head))
        bodies = [head + b"x", head + b"test"]
        def respond(cmd, *args):
            if cmd == "SEARCH":
                return "OK", [b"11"]
            if "HEADER" in args[1]:
                return "OK", [(prefix, head), b")"]
            body = bodies.pop(0)
            return "OK", [(b"1 (UID 11 BODY[] {%d}" % len(body), body), b")"]

        host = SimpleNamespace(st=None, stopped=lambda: False, stopping=asyncio.Event())
        manager = mail.Mail(host)
        now = mail.time.time()
        e = mail.Expect(id="test", pattern="test@invalid.example", subject_has="", since=0, started=now,
                        until=now + 2, event=asyncio.Event(), mails=[], rejected=0, found=0, status="waiting", error=None)
        with patch.object(mail, "read_config", return_value={"auth": "off"}), patch.object(manager, "password"), \
                patch.object(manager, "log"), patch.object(mail, "read_state", side_effect=OSError), \
                patch.object(mail, "imap_login", return_value=client), patch.object(client, "uid", side_effect=respond), \
                patch.object(mail, "EXPECT_EVERY", (0.01, 0.01, 10)):
            await manager._expect_run(e)
        self.assertEqual(e.status, "found")
        self.assertEqual(bodies, [])

    async def test_expect_accepts_a_steady_wrong_size_on_the_second_look(self):
        client = IMAP(1, 12)
        head = b"From: test@invalid.example\r\n\r\n"
        stamp = b' INTERNALDATE "21-Dec-2026 00:00:00 +0000"'
        prefix = b"1 (UID 11" + stamp + b" RFC822.SIZE %d BODY[HEADER] {%d}" % (len(head) + 9, len(head))
        looks = []
        def respond(cmd, *args):
            if cmd == "SEARCH":
                return "OK", [b"11"]
            if "HEADER" in args[1]:
                return "OK", [(prefix, head), b")"]
            looks.append(1)
            body = head + b"test"
            return "OK", [(b"1 (UID 11 BODY[] {%d}" % len(body), body), b")"]
        host = SimpleNamespace(st=None, stopped=lambda: False, stopping=asyncio.Event())
        manager = mail.Mail(host)
        now = mail.time.time()
        e = mail.Expect(id="test", pattern="test@invalid.example", subject_has="", since=0, started=now,
                        until=now + 2, event=asyncio.Event(), mails=[], rejected=0, found=0, status="waiting", error=None)
        with patch.object(mail, "read_config", return_value={"auth": "off"}), patch.object(manager, "password"), \
                patch.object(manager, "log"), patch.object(mail, "read_state", side_effect=OSError), \
                patch.object(mail, "imap_login", return_value=client), patch.object(client, "uid", side_effect=respond), \
                patch.object(mail, "EXPECT_EVERY", (0.01, 0.01, 10)):
            await manager._expect_run(e)
        self.assertEqual((e.status, len(looks)), ("found", 2))

    def test_partial_increment_rejected_only_when_count_impossible(self):
        for count, rows in ((12, b"12"), (1, b"11 12")):
            client = IMAP(count, 13)
            with patch.object(mail, "imap_login", return_value=client), \
                    patch.object(client, "uid", return_value=("OK", [rows])) as query:
                with self.assertRaises(mail.MailError) as err:
                    mail.fetch_new({}, "synthetic", 9, 10)
                self.assertEqual(err.exception.why, "imap_search")
                query.assert_called_once_with("SEARCH", None, "UID", "11:12")
        client = IMAP(11, 13)
        fetch = client.uid
        with patch.object(mail, "imap_login", return_value=client), \
                patch.object(client, "uid", side_effect=lambda cmd, *a: ("OK", [b"12"]) if cmd == "SEARCH" else fetch(cmd, *a)):
            self.assertEqual(mail.fetch_new({}, "synthetic", 9, 10)["mails"], [(12, 4, b"test")])

    def test_explicit_login_rejection_text_and_bytes_only(self):
        refusal = "[AUTHENTICATIONFAILED] synthetic"
        for exc, expected in ((imaplib.IMAP4.error(refusal), True), (imaplib.IMAP4.error(refusal.encode()), True),
                              (imaplib.IMAP4.abort(refusal), False), (imaplib.IMAP4.error("login interrupted"), False)):
            client = IMAP(0, 1)
            with self.subTest(kind=type(exc)), patch.object(client, "login", side_effect=exc), \
                    patch.object(mail, "_imap", return_value=client), patch.object(mail, "_imap_id"), \
                    patch.object(mail.mail_recovery, "recover", return_value=None) as recover:
                with self.assertRaises(mail.MailError) as err:
                    mail.mail_recovery.run(object(), mail.imap_login, BoundedInbox.cfg, "synthetic")
                self.assertEqual(err.exception.why, "imap_login" if expected else "imap_login_failed")
                self.assertEqual(recover.call_count, int(expected))
