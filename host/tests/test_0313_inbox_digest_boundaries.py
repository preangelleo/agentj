"""Independent inspector boundary cases for vr-inbox-digest-0313 (baseline ffbdbcf5fa)."""

import _hermetic  # noqa: F401
from _testtmp import TEST_TMP
import asyncio
from datetime import datetime, timezone
import json
import os
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from agentj import (application_ingress, approval_offlist, automation_grant, event_inbox, hook_service, hooks,
                    local_service_notice, preferences, trust_taint)
from test_p366_hooks import FakeHost, FakeOrders, meta_for, verified

THREAD_A = "st_" + "A" * 22
THREAD_B = "st_" + "B" * 22
RECEIPT = "必须给一条人话回执"

class Fixture(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.scratch = self.enterContext(tempfile.TemporaryDirectory(dir=TEST_TMP))
        self.host = FakeHost(self.scratch)
        self.host.notice_inbox = event_inbox.Inbox(self.host)
        self.svc = hook_service.HookService(self.host, orders=FakeOrders())
        self.svc.ensure_net = lambda: None
        self.enterContext(patch.object(event_inbox, "BATCH_S", 0.06))

    async def hook(self, name, *, target="main", preset="automation-report"):
        with verified():
            result = await self.svc.cli({"t": "create", "hook": {"name": name, "preset": preset, "target": target}})
        self.assertTrue(result.get("ok"))
        return self.svc.store.get(result["hook"]["id"])

    async def webhook(self, h, event, *, unit="nightly-backup", status="ok", summary="已完成 17 项", **fields):
        report = {"schema": "automation-report.v1", "source": "automation-report", "unit": unit, "event_id": event,
                  "status": status, "summary": summary, "run_url": "https://example.test/runs/" + event, **fields}
        body = json.dumps(report, ensure_ascii=False).encode()
        headers, token = hooks.sign_test(h, self.svc.store.keys(h["id"])[0], body)
        headers.pop("X-Request-Id", None)
        code, _ = await self.svc.handle(meta_for(h, headers, token), body)
        self.assertEqual(code, 200)

    def support(self, thread, what="新工单（刚到达，客服正在回答）", note=""):
        body = f"【support-desk · 客服 Agent 自动报告】\n{what}（会话 {thread}）：/tmp/fixture.md\n{note}"
        return local_service_notice.deliver(self.host, {"cmd": "local_service_notice", "body": body})

    def rows(self):
        p = self.host.st.root / "event-inbox" / "digest.jsonl"
        return [json.loads(line) for line in p.read_text().splitlines()] if p.exists() else []

    async def flush(self):
        await asyncio.sleep(0.15)
        return len(self.host.agent.sent)


class Boundaries(Fixture):
    async def test_ticket_three_paths_reverse_arrival(self):
        h = await self.hook("ticket-watch")
        await self.webhook(h, "watch-1", unit="support-ticket-watch", status="partial", summary=f"新工单 {THREAD_A}")
        self.support(THREAD_A)
        self.support(THREAD_A, "新的 bug 报告")
        counts = (await self.flush(), sum(r["kind"] == "supp" for r in self.rows()))
        self.assertEqual(counts, (1, 2), "expected (Agent turns, addenda)")

    async def test_support_duplicate_same_thread_within_window(self):
        self.support(THREAD_A)
        self.support(THREAD_A, note="同一工单的补充细节")
        counts = (await self.flush(), sum(r["kind"] == "supp" for r in self.rows()))
        self.assertEqual(counts, (1, 1), "expected (Agent turns, addenda)")

    async def test_cross_source_burst_uses_one_turn(self):
        h1 = await self.hook("health")
        h2 = await self.hook("maintenance")
        self.support(THREAD_B)
        await self.webhook(h1, "burst-1", notify="immediate")
        await self.webhook(h2, "burst-2", notify="immediate")
        self.assertEqual(await self.flush(), 1, "three distinct near-simultaneous notices")

    async def test_quiet_success_reaches_queue_only(self):
        h = await self.hook("maintenance")
        await self.webhook(h, "routine-1")
        self.assertEqual(await self.flush(), 0)
        self.assertEqual((len(self.host.pages), len(self.host.pushed)), (0, 0))
        self.assertEqual([(r["kind"], r["unit"], r["status"]) for r in self.rows()], [("ok", "nightly-backup", "ok")])

    async def test_success_digest_hook_wait_envelope_has_no_receipt_request(self):
        h = await self.hook("maintenance")
        await self.webhook(h, "routine-2")
        result = await self.svc.cli({"t": "wait", "id": h["id"], "timeout": 1})
        self.assertTrue(result.get("ok"))
        self.assertFalse(RECEIPT in result["text"], "accepted digest delivery exposed by hook wait still requires a receipt")

    async def test_legacy_automation_hook_is_quiet_by_default(self):
        h = await self.hook("existing")
        del h["notify"]
        self.svc.store.save()
        self.svc = hook_service.HookService(self.host, orders=FakeOrders())
        loaded = self.svc.store.get(h["id"])
        await self.webhook(loaded, "existing-ok")
        self.assertEqual((await self.flush(), len(self.rows())), (0, 1), "expected (Agent turns, digest rows)")

    async def test_owner_target_digest_does_not_push_each_success(self):
        h = await self.hook("owner-maintenance", target="owner")
        await self.webhook(h, "owner-ok")
        self.assertEqual((await self.flush(), len(self.host.pushed), len(self.rows())), (0, 0, 1),
                         "expected (Agent turns, owner pushes, digest rows)")

    async def test_publish_receipt_kept_immediate_by_default(self):
        h = await self.hook("publishing")
        await self.webhook(h, "publish-1", unit="thousand-nights-publish", summary="作品《本地样片》已发布")
        self.assertEqual((await self.flush(), len(self.rows())), (1, 0), "expected (Agent turns, digest rows)")

    async def test_failed_partial_decision_and_explicit_publish_immediate(self):
        for idx, (status, fields) in enumerate((("failed", {}), ("partial", {}), ("ok", {"needs_owner": True}),
                                                 ("ok", {"unit": "thousand-nights-publish", "notify": "immediate"}))):
            h = await self.hook(f"immediate-path-{idx}")
            await self.webhook(h, f"immediate-{idx}", status=status, **fields)
            self.assertEqual(await self.flush(), idx + 1)
            self.assertIn(RECEIPT, self.host.agent.sent[-1].text)
        self.assertEqual(self.rows(), [])

    def test_2100_jst_with_utc_host_timezone(self):
        self.addCleanup(time.tzset)
        self.enterContext(patch.dict(os.environ, {"TZ": "UTC"}))
        time.tzset()
        ib = self.host.notice_inbox
        at_utc = lambda h, m: datetime(2026, 12, 7, h, m, tzinfo=timezone.utc).timestamp()
        observed = (ib.due(at_utc(11, 59)), ib.due(at_utc(12, 0)), ib.due(at_utc(21, 0)))
        print(f"UTC-host due at 11:59, 12:00 (21:00 JST), 21:00 UTC: {observed}", flush=True)
        self.assertEqual(observed[:2], (None, "2026-12-07"))

    async def test_digest_contains_units_with_supplied_numbers_and_links(self):
        h = await self.hook("audit")
        for idx in range(61):
            rep = {"unit": f"routine-unit-{idx:02d}", "status": "ok", "summary": f"处理 {idx+10} 项",
                   "run_url": f"https://example.test/runs/{idx:02d}"}
            self.host.notice_inbox.queue(event_inbox.row(h["name"], rep, f"run-{idx:02d}"))
        self.assertEqual(self.host.notice_inbox.run_digest("2026-12-07"), "queued")
        src = self.host.pages[-1]
        self.assertEqual(len(self.host.agent.sent), 1)
        self.assertIn("routine-unit-00 (audit) | ok | 处理 10 项 | https://example.test/runs/00", src["text"])
        full_rows = sum(line.count(" | ") == 3 for line in src["text"].splitlines())
        self.assertEqual(full_rows, 61, "61 units with valid input, one complete row each")

class Followup(Fixture):
    async def test_late_publish_receipt_after_same_run_without_link_is_delivered(self):
        h = await self.hook("publishing")
        h["notify"] = "immediate"
        for event, url in (("start", ""), ("link", "https://example.test/watch/42"),
                           ("same-link", "https://example.test/watch/42"), ("new-link", "https://example.test/watch/43")):
            await self.webhook(h, event, unit="youtube-status-free", run_id="42", run_url=url)
            await self.flush()
        self.assertEqual(len(self.host.agent.sent), 3)
        self.assertIn("/watch/42", self.host.agent.sent[1].text)
        self.assertIn("/watch/43", self.host.agent.sent[2].text)
        self.assertEqual(self.rows(), [])

    async def test_mixed_batch_keeps_webhook_restrictions(self):
        h = await self.hook("health")
        self.support(THREAD_B)
        await self.webhook(h, "burst", notify="immediate")
        self.assertEqual(await self.flush(), 1)
        send = self.host.agent.sent[0]
        source = approval_offlist._from_normalized(self.host, send.source, send)
        self.assertEqual(source["trust"], "external")
        self.assertEqual(trust_taint.ingress_kind(send), "webhook")
        self.assertFalse(application_ingress._owner_source(send.source, send))
        self.assertIsNone(self.svc.store.get(send.hook_notice))
        self.assertIn(THREAD_B, send.text)
        self.assertIn("burst", send.text)

    async def test_hook_with_existing_grant_keeps_its_own_batch(self):
        h = await self.hook("health")
        bound = {"core": {"target": {"kind": "hook", "id": h["id"]}}}
        with patch.object(automation_grant, "load", return_value={"grants": {"live": bound}}):
            self.support(THREAD_B)
            await self.webhook(h, "with-grant", status="failed")
            self.assertEqual(await self.flush(), 2)
        hook_send = next(x for x in self.host.agent.sent if getattr(x, "hook_notice", None) == h["id"])
        self.assertNotIn(THREAD_B, hook_send.text)

    async def test_unrelated_hook_cannot_claim_a_support_ticket(self):
        h = await self.hook("other-publisher")
        await self.webhook(h, "foreign", unit="support-ticket-watch", status="partial", summary=THREAD_A)
        self.assertEqual(await self.flush(), 1)
        self.support(THREAD_A)
        self.assertEqual(await self.flush(), 2)
        self.assertEqual(self.rows(), [])

    async def test_owner_duplicate_routine_keeps_one_row_and_never_pushes(self):
        h = await self.hook("owner-maintenance", target="owner")
        await self.webhook(h, "routine-first", run_id="15")
        await self.webhook(h, "routine-repeat", run_id="15")
        self.assertEqual(await self.flush(), 0)
        self.assertEqual(len(self.host.pushed), 0)
        self.assertEqual([r["kind"] for r in self.rows()], ["ok"])

    async def test_pending_support_batch_does_not_survive_stop_and_resume(self):
        self.host.estop = {"on": False}
        self.host.hist_update = Mock()
        self.host.hist_add = Mock(side_effect=({"id": 1}, {"id": 2}))
        first = self.support(THREAD_B)
        self.host.estop = {"on": True}
        self.host.estop = {"on": False}
        second = self.support(THREAD_B)
        self.assertEqual(await self.flush(), 1)
        self.assertNotEqual(first["id"], second["id"])
        self.host.hist_update.assert_called_once_with(int(first["id"]), end="stopped")

    def test_owner_zone_with_dst_does_not_follow_host(self):
        self.host.preferences = preferences.validate({"notify": {"digest_timezone": "America/New_York"}})
        ib = self.host.notice_inbox
        at = lambda month, hour, minute: datetime(2026, month, 9, hour, minute, tzinfo=timezone.utc).timestamp()
        self.assertIsNone(ib.due(at(7, 0, 59)))
        self.assertEqual(ib.due(at(7, 1, 0)), "2026-07-08")
        self.assertIsNone(ib.due(at(12, 1, 59)))
        self.assertEqual(ib.due(at(12, 2, 0)), "2026-12-08")

    def test_legacy_urgent_addenda_are_not_in_tonights_digest(self):
        ib = self.host.notice_inbox
        for status in ("failed", "partial"):
            ib.fold(event_inbox.row("legacy", {"status": status, "summary": f"old-{status}"}, "old"))
        ib.queue(event_inbox.row("nightly", {"status": "ok", "summary": "routine-keep"}, "new"))
        self.assertEqual(ib.run_digest("2026-12-07"), "queued")
        text = self.host.agent.sent[0].text
        self.assertIn("routine-keep", text)
        self.assertNotIn("old-failed", text)
        self.assertNotIn("old-partial", text)

    def test_long_groups_fold_with_all_rows(self):
        ib = self.host.notice_inbox
        for i in range(101):
            report = {"unit": "runtime", "status": "ok", "summary": f"summary-{i:03d}",
                      "run_url": f"https://example.test/{i:03d}"}
            ib.queue(event_inbox.row("nightly", report, f"d{i}"))
            ib.fold(event_inbox.row("nightly", {"summary": f"addendum-{i:03d}"}, f"a{i}"))
        self.assertEqual(ib.run_digest("2026-12-07"), "queued")
        text = self.host.pages[-1]["text"]
        self.assertEqual(text.count("~~~details"), 2)
        for i in range(101):
            self.assertIn(f"summary-{i:03d}", text)
            self.assertIn(f"addendum-{i:03d}", text)
            self.assertIn(f"https://example.test/{i:03d}", text)
        self.assertEqual(len(self.host.agent.sent), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
