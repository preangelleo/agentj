"""Evening inbox inspector scenarios T5–T7 through signed hook delivery."""
import _hermetic  # noqa: F401
import asyncio
from unittest.mock import patch

from agentj import application_ingress, approval_offlist, silent, trust_taint
from test_0313_inbox_digest_boundaries import Fixture


class UrgentInbox(Fixture):
    async def test_t5_publish_copies_fold_after_interleaved_old_delivery(self):
        for interleaved in (False, True):
            with self.subTest(interleaved=interleaved):
                h = await self.hook(f"publish-{interleaved}", target="owner")
                url = "https://example.test/work/4"
                previous = (len(self.rows()), len(self.host.pushed), len(self.host.agent.sent))
                await self.webhook(h, "initial", run_id="run-4")
                await self.webhook(h, "published", run_id="run-4", work_url=url)
                if interleaved:
                    await self.webhook(h, "old-copy", run_id="run-4")
                await self.webhook(h, "linked-copy", run_id="run-4", work_url=url)
                await self.flush()
                actual = (len(self.rows()), len(self.host.pushed), len(self.host.agent.sent))
                self.assertEqual(actual, tuple(count + 1 for count in previous))
                self.assertIn(url, self.host.agent.sent[-1].text)

    async def _urgent_suffix(self, h):
        cases = (
            ("partial-accepted", {"status": "partial"}),
            ("decision-accepted", {"needs_owner": True}),
            ("link-accepted", {"work_url": "https://example.test/work/6"}),
        )
        for marker, fields in cases:
            await self.webhook(h, marker, summary=marker, **fields)
        return [marker for marker, _ in cases]

    def _assert_individual(self, h, notices, markers):
        self.assertEqual(len(notices), len(markers), [s.text for s in notices])
        for send, marker in zip(notices, markers):
            self.assertIn(marker, send.text)
            self.assertEqual(send.hook_notice, h["id"])
            self.assertEqual(trust_taint.ingress_kind(send), "webhook")
            self.assertEqual(approval_offlist._from_normalized(self.host, send.source, send)["trust"], "external")
            self.assertFalse(application_ingress._owner_source(send.source, send))
            self.assertFalse(silent.owner_send(send))

    async def test_t6_failures_and_following_urgent_reports_arrive_without_a_timer(self):
        h = await self.hook("urgent")
        for i in range(3):
            await self.webhook(h, f"failed-{i}", status="failed", summary=f"failed-{i}")
        immediate_failures = list(self.host.agent.sent)
        first_count = await self.flush()
        markers = await self._urgent_suffix(h)
        self._assert_individual(h, self.host.agent.sent[first_count:], markers)
        self._assert_individual(h, immediate_failures, [f"failed-{i}" for i in range(3)])
        self.assertFalse(self.host.notice_inbox.batches)
        self.assertEqual(self.rows(), [])

    async def test_t7_saturated_minute_neither_drops_nor_replays_urgent_reports(self):
        h = await self.hook("minute")
        h["notify"] = "immediate"
        started = self.svc.clock()
        now = [started]
        self.svc.clock = lambda: now[0]
        for i in range(3):
            await self.webhook(h, f"ordinary-{i}", summary=f"ordinary-{i}")
        self.assertEqual(await self.flush(), 1)
        now[0] = started + 59.5
        markers = await self._urgent_suffix(h)
        now[0] = started + 61
        await asyncio.sleep(1.25)  # The minute flush uses a minimum delay of one second.
        self._assert_individual(h, self.host.agent.sent[1:], markers)
        self.assertEqual(self.svc.notes[h["id"]]["n"], 0)

    async def test_urgent_retry_stays_individual_and_reuses_its_page(self):
        h = await self.hook("retry")
        agent = self.host.agent
        submit = agent.submit
        turns = []

        def fail_once(send):
            turns.append(send.turn)
            if len(turns) == 1:
                raise RuntimeError("fixture submit failure")
            submit(send)

        with patch.object(agent, "submit", side_effect=fail_once):
            await self.webhook(h, "retry-failure", status="failed")
            self.assertEqual(len(turns), 1)
            self.assertFalse(self.host.notice_inbox.batches)
            await self.webhook(h, "unblocked-partial", status="partial")
            self.assertEqual(len(agent.sent), 1)
            self.assertIn("unblocked-partial", agent.sent[0].text)
            await self.flush()
        self.assertEqual(len(agent.sent), 2)
        self.assertIn("retry-failure", agent.sent[1].text)
        self.assertEqual(turns[0], turns[2])
        self.assertEqual(len(self.host.pages), 2)

    async def test_same_run_with_boolean_asks_keeps_each_decision(self):
        h = await self.hook("run-decisions")
        actions = ["confirm export", "review totals"]
        for i, action in enumerate(actions):
            await self.webhook(h, f"ask-{i}", run_id="same-run", needs_owner=True, summary=action)
        self._assert_individual(h, self.host.agent.sent, actions)
        self.assertEqual(self.rows(), [])
