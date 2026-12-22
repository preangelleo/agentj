import _hermetic  # noqa: F401
import email
import email.policy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from agentj import mail, owner_channels, provenance, reply_choices, subscriptions


ADDRESS = "owner@example.invalid"


def body_data(raw, placement="first", uid=42):
    lit = b"BODY[] {%d}" % len(raw)
    if placement == "first":
        return [(b"1 (UID %d " % uid + lit, raw), b")"]
    if placement == "last":
        return [(b"1 (" + lit, raw), b" UID %d)" % uid]
    return [(b"1 (" + lit, raw), b")"]


class Mailbox:
    def __init__(self, raw, labels, body=None):
        self.raw, self.labels = raw, labels
        self.body = body_data(raw) if body is None else body
        self.untagged_responses = {"UIDVALIDITY": [b"7"], "UIDNEXT": [b"43"]}
        self.label_queries = []
        self.selected = False

    def select(self, folder, readonly):
        assert (folder, readonly) == ("INBOX", True)
        assert not self.selected
        self.selected = True
        return "OK", [b"1"]

    def uid(self, verb, *args):
        assert self.selected
        if verb == "SEARCH":
            return "OK", [b"42"]
        uid, fields = args
        assert uid == "42"
        if fields == "(RFC822.SIZE)":
            return "OK", [b"1 (UID 42 RFC822.SIZE %d)" % len(self.raw)]
        if fields == "(BODY.PEEK[])":
            return "OK", self.body
        assert fields == "(UID X-GM-LABELS)"
        self.label_queries.append(uid)
        return self.labels

    def logout(self):
        self.selected = False


def sample(extra="", *, body="Please summarize."):
    return (f"From: {ADDRESS}\r\nTo: {ADDRESS}\r\nMessage-ID: <one@example.invalid>\r\n"
            f"Subject: Task\r\n{extra}\r\n{body}\r\n").encode()


class GmailSelfSent(unittest.TestCase):
    def assert_guest(self, source):
        self.assertEqual(source, provenance.email_guest(ADDRESS))
        self.assertEqual(source["role"], "group")
        self.assertEqual(source["profile"], "proxy")
        self.assertIs(source["owner_id"], False)

    def verdict(self, raw, labels, *, host="imap.gmail.com", role="owner", seen=(), pin="", body=None):
        cfg = mail.blank_config()
        cfg.update(address=ADDRESS, allow=[{"addr": ADDRESS, "role": role}], auth_servid=pin)
        cfg["imap"].update(host=host)
        client = Mailbox(raw, labels, body)
        with patch.object(mail, "imap_login", return_value=client):
            got = mail.fetch_new(cfg, "mock", 7, 41)
        uid, _, body = got["mails"][0]
        evidence = mail._GMAIL_SENT if uid in got.get("_gmail_sent_uids", ()) else None
        parsed = email.message_from_bytes(body, policy=email.policy.default)
        return mail._judge(parsed, cfg, seen, body, _sent_evidence=evidence), client

    def test_gmail_sent_uid_becomes_owner(self):
        labels = "OK", [rb'1 (X-GM-LABELS (\Inbox \Sent "Course label") UID 42)']
        v, client = self.verdict(sample(), labels)
        self.assertEqual(client.label_queries, ["42"])
        self.assertTrue(v.ok)
        self.assertEqual(v.auth, "self_sent")
        self.assertEqual(mail.owner_source(v)["role"], "owner")
        v._sent_evidence = None
        self.assert_guest(mail.owner_source(v))

    def test_live_gmail_quotes_the_sent_label(self):
        # the shape imap.gmail.com really returns: a quoted string with an escaped backslash
        for labels in (rb'1 (X-GM-LABELS ("\\Sent") UID 42)', rb'1 (X-GM-LABELS ("\\Important" "\\Sent" "Course") UID 42)'):
            v, _ = self.verdict(sample(), ("OK", [labels]))
            self.assertEqual((v.ok, v.auth), (True, "self_sent"))
        for labels in (rb'1 (X-GM-LABELS ("Sent") UID 42)', rb'1 (X-GM-LABELS ("\\Sent mail") UID 42)',
                       rb'1 (X-GM-LABELS ("x\\Sent") UID 42)', rb'1 (X-GM-LABELS ("\\Sent") UID 43)'):
            v, _ = self.verdict(sample(), ("OK", [labels]))
            self.assertEqual((v.ok, v.detail), (False, "self"))

    def test_public_judge_has_no_mailbox_proof(self):
        cfg = mail.blank_config()
        cfg.update(address=ADDRESS, allow=[{"addr": ADDRESS, "role": "owner"}])
        cfg["imap"].update(host="imap.gmail.com")
        raw = sample("X-GM-LABELS: \\Sent\r\n")
        ordinary = mail.judge(email.message_from_bytes(raw, policy=email.policy.default), cfg, [], raw)
        self.assertEqual((ordinary.ok, ordinary.detail), (False, "self"))
        self.assert_guest(mail.owner_source(ordinary, servid="mx.google.com"))

    def test_gmail_repeats_remain_duplicates(self):
        labels = "OK", [rb'1 (UID 42 X-GM-LABELS (\Sent))']
        v, _ = self.verdict(sample(), labels, seen=[mail.id_hash("<one@example.invalid>")])
        self.assertEqual(v.reason, "duplicate")

    def test_missing_label_wrong_uid_and_unavailable_gmail_metadata_fail_closed(self):
        for labels in [("OK", [rb'1 (UID 42 X-GM-LABELS (\Inbox))']),
                       ("OK", [rb'1 (UID 43 X-GM-LABELS (\Sent))']),
                       ("OK", [rb'1 (UID 42 X-GM-LABELS ("Personal \\Sent label"))']),
                       ("NO", [b"unsupported"])]:
            with self.subTest(labels=labels):
                v, _ = self.verdict(sample(), labels)
                self.assertEqual((v.ok, v.reason, v.detail), (False, "auth", "self"))
                self.assert_guest(mail.owner_source(v))

    def test_authenticated_results_present_or_non_owner_never_get_sent_exception(self):
        labels = "OK", [rb'1 (UID 42 X-GM-LABELS (\Sent))']
        for header in ("Authentication-Results: mx.google.com; dmarc=fail\r\n",
                       "Authentication-Results: mx.google.com; none\r\n",
                       "ARC-Authentication-Results: i=1; mx.google.com; none\r\n"):
            v, client = self.verdict(sample(header), labels, pin="mx.google.com")
            self.assertFalse(v.ok)
            self.assertEqual(client.label_queries, [])
        for options in ({"role": "guest"}, {"host": "imap.example.invalid"}):
            v, client = self.verdict(sample(), labels, **options)
            self.assertEqual((v.ok, v.detail), (False, "self"))
            self.assertEqual(client.label_queries, [])


    def test_self_sent_body_uid_binding(self):
        raw = sample()
        valid_label = "OK", [rb"1 (UID 42 X-GM-LABELS (\Sent))"]
        for layout in ("first", "last"):
            with self.subTest(layout=layout):
                v, client = self.verdict(raw, valid_label, body=body_data(raw, layout))
                self.assertTrue(v.ok)
                self.assertEqual(client.label_queries, ["42"])
        for data in (body_data(raw, "missing"), body_data(raw, uid=43),
                     body_data(raw, "last", 43), body_data(raw) * 2,
                     [(b"1 (UID 42 BODY[] {1}", raw), b")"],
                     [(b"1 (UID 42 BODY[] {%d}" % len(raw), raw), b" UID 43)"]):
            with self.subTest(data=data):
                client = Mailbox(raw, valid_label, data)
                cfg = mail.blank_config()
                cfg.update(address=ADDRESS, allow=[{"addr": ADDRESS, "role": "owner"}])
                cfg["imap"].update(host="imap.gmail.com")
                with patch.object(mail, "imap_login", return_value=client), self.assertRaises(mail.MailError) as exc:
                    mail.fetch_new(cfg, "mock", 7, 41)
                self.assertEqual(exc.exception.why, "imap_fetch")
                self.assertEqual(client.label_queries, [])
        v, _ = self.verdict(raw, ("OK", [rb"1 (UID 43 X-GM-LABELS (\Sent))"]))
        self.assertFalse(v.ok)
        self.assert_guest(mail.owner_source(v))

    def test_self_sent_docs_consistent(self):
        repo = Path(__file__).resolve().parents[2]
        docs = repo / "site/content/docs/30-email"
        en, zh, src = ((docs / n).read_text(encoding="utf-8") for n in ("en.md", "zh.md", "zh.src.md"))
        for content in (zh, src):
            for phrase in ("普通来信", "固定校验服务器", "域名白名单", "同一收件箱 UID",
                           "关闭", "系统「已发送」标签", "访客、未验证"):
                self.assertIn(phrase, content)
            self.assertNotIn("自己发给自己会被挡下", content)
            self.assertNotIn("两档都会挡下所有信", content)
        self.assertEqual(zh.split("### 用同一个 Gmail")[1].split("## 会议纪要")[0],
                         src.split("### 用同一个 Gmail")[1].split("## 会议纪要")[0])
        for phrase in ("same Inbox UID", "system Sent label", "**Off**", "domain allowlist",
                       "only the confirmed server's results count", "guest and unverified"):
            self.assertIn(phrase, en)
        self.assertNotIn("A mailbox writing to itself is refused", en)
        self.assertNotIn("Standard and Strict refuse everything", en)


class GmailSelfConversation(unittest.IsolatedAsyncioTestCase):
    async def run_poll(self, raw, labels, *, host="imap.gmail.com", role="owner",
                       username="", auth="standard", allow=None, router=None, mailbox=None):
        cfg = mail.blank_config()
        cfg.update(enabled=True, address=ADDRESS, auth=auth, auth_servid="mx.google.com",
                   generation="offline", username=username,
                   allow=[{"addr": ADDRESS, "role": role}] if allow is None else allow)
        cfg["imap"].update(host=host)
        cfg["smtp"].update(host="smtp.example.invalid")
        client = mailbox or Mailbox(raw, labels)
        with TemporaryDirectory() as tmp:
            st = SimpleNamespace(root=Path(tmp), log=Mock(),
                                 write_private=lambda path, data: path.write_bytes(data))
            host = SimpleNamespace(st=st, agent=object(), stopped=lambda: False, lang="en",
                                   _accept=AsyncMock(return_value=SimpleNamespace(turn=5)))
            manager = mail.Mail(host)
            mail.save_config(st, cfg)
            state = mail.read_state(st)
            state.update(uidvalidity=7, last_uid=41)
            mail.save_state(st, state)
            event_router = router or SimpleNamespace(view=lambda: {"routes": {}}, ingest=AsyncMock())
            with patch.object(mail, "imap_login", return_value=client), \
                    patch.object(manager, "password", return_value="synthetic"), \
                    patch.object(manager, "recover", AsyncMock()), \
                    patch.object(manager, "reconcile_read", AsyncMock()), \
                    patch.object(owner_channels, "mail_draw", AsyncMock(return_value=None)) as draw, \
                    patch.object(subscriptions, "router", return_value=event_router), \
                    patch.object(reply_choices, "take", return_value="selected numeric option") as take:
                summary = await manager.check()
                return summary, mail.read_state(st), host._accept, take, draw, client

    async def test_self_source_only(self):
        labels = "OK", [rb"1 (UID 42 X-GM-LABELS (\Sent))"]
        summary, state, accept, take, draw, _ = await self.run_poll(sample(body="1"), labels)
        self.assertEqual(summary["delivered"], 1)
        accept.assert_awaited_once()
        session, text, _ = accept.await_args.args
        self.assertEqual(session.provenance, provenance.email_owner(ADDRESS))
        self.assertIn("verified by Gmail's Sent label for this Inbox message", text)
        self.assertNotIn("verified by the provider's SPF/DKIM/DMARC results", text)
        self.assertNotIn("selected numeric option", text)
        take.assert_not_called()
        draw.assert_not_awaited()
        route = state["routes"]["5"]
        self.assertEqual((route["role"], route["verified"]), ("guest", False))
        self.assertEqual(state.get("owner_threads", []), [])

        usual = sample("Authentication-Results: mx.google.com; dmarc=pass header.from=example.invalid\r\n", body="1")
        summary, state, accept, take, _, client = await self.run_poll(usual, labels)
        self.assertEqual(summary["delivered"], 1)
        self.assertEqual(accept.await_args.args[0].provenance, provenance.email_owner(ADDRESS))
        take.assert_called_once()
        self.assertEqual(client.label_queries, [])
        route = state["routes"]["5"]
        self.assertEqual((route["role"], route["verified"]), ("owner", True))
        self.assertEqual(state["owner_threads"][0]["addr"], ADDRESS)

    async def test_self_sent_refusal_reason(self):
        good = "OK", [rb"1 (UID 42 X-GM-LABELS (\Sent))"]
        no_sent = "OK", [rb"1 (UID 42 X-GM-LABELS (\Inbox))"]
        for raw, labels, opts, reason in (
            (sample(), good, {"host": "imap.example.invalid"}, "auth:self"),
            (sample(), no_sent, {}, "auth:self"),
            (sample(), good, {"role": "guest"}, "auth:self"),
            (sample(), good, {"username": "other@example.invalid"}, "auth:self"),
            (sample("Authentication-Results: mx.google.com; dmarc=fail\r\n"), good, {}, "auth:fail"),
            (sample("Authentication-Results: other.example.invalid; dmarc=pass\r\n"),
             good, {}, "auth:servid"),
            (sample(), good, {"auth": "off", "allow": [{"addr": "@example.invalid", "role": "guest"}]},
             "auth:self"),
        ):
            with self.subTest(opts=opts, reason=reason):
                summary, state, accept, _, _, _ = await self.run_poll(raw, labels, **opts)
                self.assertEqual((summary["delivered"], summary["skipped"]), (0, 1))
                accept.assert_not_awaited()
                self.assertEqual(state["blocked"][-1]["why"], reason)
        # The settings view maps the actual persisted reason; check both locale branches.
        ui = Path(__file__).resolve().parents[2] / "web/public/js/mail.js"
        js = ui.read_text(encoding="utf-8")
        self.assertIn("p[0] === 'auth' && p[1] === 'self'", js)
        self.assertIn("why(b.why, view.blocked_reasons)", js)
        self.assertIn("reasons?.['auth:self']?.[lang()] || t('mail.why.self')", js)
        with TemporaryDirectory() as tmp:
            st = SimpleNamespace(root=Path(tmp), log=Mock())
            manager = mail.Mail(SimpleNamespace(st=st, lang="en"))
            messages = manager.view()["blocked_reasons"]["auth:self"]
        for locale, phrase in (("zh", "未验明自发邮件"), ("en", "Self-mail not verified")):
            message = messages[locale]
            self.assertEqual(message, mail.why_text("auth:self", locale))
            self.assertIn(phrase, message)
            self.assertIn("Gmail", message)
            self.assertIn("已发送" if locale == "zh" else "Sent", message)

        summary, _, accept, take, _, client = await self.run_poll(sample(), good, auth="off")
        self.assertEqual(summary["delivered"], 1)
        self.assertEqual(accept.await_args.args[0].provenance, provenance.email_guest(ADDRESS))
        take.assert_not_called()
        self.assertEqual(client.label_queries, [])

    async def test_sent_proof_cannot_cross_duplicate_search_uids(self):
        first = sample()
        second = first.replace(b"one@", b"two@")
        labels = "OK", [rb"1 (UID 42 X-GM-LABELS (\Sent))"]

        class Repeated(Mailbox):
            def uid(self, verb, *args):
                if verb == "SEARCH":
                    return "OK", [b"42 42"]
                if args[-1] == "(BODY.PEEK[])":
                    result, self.body = self.body, body_data(second, uid=43)
                    return "OK", result
                return super().uid(verb, *args)

        summary, state, accept, _, _, client = await self.run_poll(first, labels, mailbox=Repeated(first, labels))
        self.assertEqual(summary, {"ok": False, "why": "imap_search"})
        self.assertEqual(state["last_uid"], 41)
        self.assertEqual(client.label_queries, [])
        accept.assert_not_awaited()

    async def test_self_sent_matching_subscription_does_not_wake_model(self):
        labels = "OK", [rb"1 (UID 42 X-GM-LABELS (\Sent))"]
        scope = dict(source="mail", sender=ADDRESS, thread="<one@example.invalid>")
        router = SimpleNamespace(view=lambda: {"routes": {"test": {"scope": scope}}},
                                 ingest=AsyncMock(return_value={"ok": True, "reason": "source_denied"}))
        _, state, accept, take, draw, _ = await self.run_poll(sample(), labels, router=router)
        accept.assert_not_awaited()
        router.ingest.assert_awaited_once()
        self.assertIs(router.ingest.await_args.kwargs["mail_authenticated"], False)
        self.assertFalse(state["routes"])
        take.assert_not_called()
        draw.assert_not_awaited()

    async def test_self_sent_other_auth_headers_are_not_absent(self):
        labels = "OK", [rb"1 (UID 42 X-GM-LABELS (\Sent))"]
        for header in ("Authentication-Results-Original", "Received-SPF", "X-Authentication-Results",
                       "ARC-Authentication-Results", "Authentication-Results"):
            with self.subTest(header=header):
                _, _, accept, _, _, client = await self.run_poll(sample(header + ": fail\r\n"), labels)
                accept.assert_not_awaited()
                self.assertEqual(client.label_queries, [])

    async def test_self_sent_size_and_epoch_must_match(self):
        labels = "OK", [rb"1 (UID 42 X-GM-LABELS (\Sent))"]
        raw = sample()

        class Changed(Mailbox):
            def uid(self, verb, *args):
                if args[-1] == "(UID X-GM-LABELS)":
                    self.untagged_responses["UIDVALIDITY"].append(b"8")
                return super().uid(verb, *args)

        for client in (Mailbox(raw + b"x", labels, body_data(raw)), Changed(raw, labels)):
            with self.subTest(kind=type(client).__name__):
                summary, state, accept, _, _, _ = await self.run_poll(raw, labels, mailbox=client)
                # A wrong server size withholds the self evidence but never stalls the inbox.
                self.assertTrue(summary["ok"], summary)
                self.assertEqual(state["last_uid"], 42)
                self.assertEqual(state["blocked"][-1]["why"], "auth:self")
                if not isinstance(client, Changed):
                    self.assertEqual(client.label_queries, [])
                accept.assert_not_awaited()

    async def test_reply_to_another_address_is_not_self_sent(self):
        labels = "OK", [rb"1 (UID 42 X-GM-LABELS (\Sent))"]
        for header in ("Reply-To: visitor@example.invalid\r\n", "Reply-To: not an address\r\n",
                       f"Reply-To: {ADDRESS}, visitor@example.invalid\r\n"):
            with self.subTest(header=header):
                _, state, accept, _, _, _ = await self.run_poll(sample(header), labels)
                self.assertEqual(state["blocked"][-1]["why"], "auth:self")
                accept.assert_not_awaited()
        _, _, accept, _, _, _ = await self.run_poll(sample(f"Reply-To: {ADDRESS}\r\n"), labels)
        accept.assert_awaited_once()

    async def test_no_sent_exception_for_other_from_or_recipient(self):
        labels = "OK", [rb"1 (UID 42 X-GM-LABELS (\Sent))"]
        for field in (b"From", b"To"):
            raw = sample().replace(field + b": owner@", field + b": other@")
            rows = [{"addr": a, "role": "owner"} for a in (ADDRESS, "other@example.invalid")]
            _, _, accept, _, _, _ = await self.run_poll(raw, labels, allow=rows)
            accept.assert_not_awaited()
