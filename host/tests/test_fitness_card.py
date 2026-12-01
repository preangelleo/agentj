"""Fitness V0 over the public card catalogue and the authenticated phone handler."""
import _hermetic  # noqa: F401
import asyncio
from datetime import datetime
import json
import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock, Mock, patch

from agentj import jcards, serve, wire


class FitnessCardTest(unittest.TestCase):
    def setUp(self):
        base = tempfile.TemporaryDirectory(prefix="fitness-card-")
        self.addCleanup(base.cleanup)
        self.root = pathlib.Path(base.name)
        self.assertTrue(jcards.set_on(self.root, jcards.FITNESS_ID, True))
        from agentj import jcards_fitness
        self.fitness = jcards_fitness
        self.now = datetime(2030, 1, 7, 18)  # Monday
        clock = patch.object(jcards_fitness, "local_now", side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.first = self.session(b"A", "first")
        self.second = self.session(b"B", "second")
        self.st = SimpleNamespace(root=self.root, log=Mock(), is_allowed=Mock(return_value=True))
        self.host = SimpleNamespace(st=self.st, lang="en", agent_cfg=None, send_app=AsyncMock(return_value=True),
                                    stopped=Mock(return_value=False),
                                    sessions={s.cid: s for s in (self.first, self.second)})

    @staticmethod
    def session(byte, cid):
        pub = byte * 32
        return SimpleNamespace(pub=pub, device=wire.device_id(pub), cid=cid, state="ready", fg=True,
                               fitness_cards=True, p33=True)

    def ask(self, kind, session=None, **fields):
        asyncio.run(serve.Host.on_jcard(self.host, session or self.first, kind, {"r": "request1", "id": jcards.FITNESS_ID, **fields}))
        return self.host.send_app.await_args.args[1]

    def view(self, session=None):
        response = self.ask("jcard_get", session)
        self.assertTrue(response["ok"], response)
        return response["fitness"]

    def change(self, op, *, session=None, revision=None, **fields):
        if revision is None:
            revision = self.view(session)["revision"]
        return self.ask("jcard_fitness", session, op=op, revision=revision, **fields)

    def successful(self, op, **fields):
        result = self.change(op, **fields)
        self.assertTrue(result["ok"], result)
        return result["fitness"]

    def test_registry_scoping_and_revoke(self):
        self.assertIn("jcard_fitness", jcards.PHONE_TYPES)
        self.assertIn(jcards.FITNESS_ID, jcards.DEFAULT_OFF)
        for feature, listed in (({}, False), ({"fitness": 1}, False), ({"fitness": True}, True)):
            cards = self.ask("jcard_list", **feature)["cards"]
            self.assertEqual(jcards.FITNESS_ID in {card["id"] for card in cards}, listed)
        first = self.view()
        self.assertFalse(first["plan"]["confirmed"])
        self.assertEqual({s["id"]: s["minutes"] for s in first["scenes"]},
                         {"weekday": 10, "weekend": 30, "travel": 10})
        self.assertEqual(self.successful("record", project="My own movement", minutes=12, scene="weekday",
                                         note="quiet morning", device=self.second.device)["week"]["recorded"], 1)
        self.assertFalse(self.view(self.second)["records"])
        spoofed = self.ask("jcard_get", self.second, device=self.first.device)
        self.assertFalse(spoofed["fitness"]["records"])
        saved = self.view()
        self.st.is_allowed.return_value = False
        self.assertEqual(self.ask("jcard_get")["why"], "stopped")
        self.assertEqual(self.change("reset", revision=saved["revision"])["why"], "stopped")

    def test_existing_user_card_named_fitness_keeps_its_identity(self):
        folder = self.root / "owner-card"
        (folder / "sample").mkdir(parents=True)
        (folder / "card.json").write_text(json.dumps({
            "schemaVersion": 1, "id": "fitness", "version": "1",
            "name": {"zh": "运动日记", "en": "Movement Notes"},
            "description": {"zh": "原有笔记", "en": "My existing notes"},
            "icon": "note", "accent": "noir", "template": "notes", "data": {"file": "old.txt"},
        }), encoding="utf-8")
        (folder / "sample" / "old.txt").write_text("Original movement notes.", encoding="utf-8")
        installed = jcards.apply(self.root, folder)
        self.assertTrue(installed["ok"], installed)
        old = self.ask("jcard_list")["cards"]
        self.assertEqual([row["template"] for row in old if row["id"] == "fitness"], ["notes"])
        self.assertNotIn("official-fitness", {row["id"] for row in old})
        both = self.ask("jcard_list", fitness=True)["cards"]
        separate = {row["id"]: row["template"] for row in both if row["id"] in ("fitness", "official-fitness")}
        self.assertEqual(separate, {"fitness": "notes", "official-fitness": "fitness"})
        original = self.ask("jcard_get", id="fitness")
        self.assertTrue(original["ok"], original)
        self.assertEqual(original["template"], "notes")
        self.assertEqual(original["text"].strip(), "Original movement notes.")

    def test_progress_reschedule_skip_and_private_deletion(self):
        self.successful("plan", goal=2, days=[1, 6], time="19:00", reminders=True)
        initial = self.view()
        self.assertEqual(initial["current"]["scene"], "weekday")
        self.assertEqual(initial["week"], {"planned": 2, "recorded": 0, "rescheduled": 0,
                                           "minutes": 0, "rate": None})
        self.successful("reschedule", at="2030-01-08T18:30")
        self.assertIsNone(self.view()["current"])
        self.assertEqual(self.view()["week"]["rescheduled"], 1)
        self.now = datetime(2030, 1, 8, 18, 31)
        started = self.successful("start", scene="travel")
        self.assertEqual(started["current"]["status"], "started")
        recorded = self.successful("record", project="Free text project", minutes=11, note="A private note", scene="travel")
        self.assertEqual(recorded["week"]["rate"], 100)
        self.assertEqual(recorded["week"]["recorded"], 1)
        self.assertEqual(recorded["week"]["minutes"], 11)
        self.assertEqual(recorded["records"][0]["date"], "2030-01-08")
        self.now = datetime(2030, 1, 12, 19, 1)
        self.assertEqual(self.successful("skip")["week"]["rate"], 50)
        self.assertIsNone(self.view()["due"])
        after = self.successful("delete", entry=recorded["records"][0]["id"])
        self.assertEqual(after["week"]["recorded"], 0)
        self.assertEqual(self.successful("reset")["plan"]["confirmed"], False)

    def test_public_template_cannot_contain_private_state_and_requires_reconfirmation(self):
        self.successful("plan", goal=3, days=[1, 3, 6], time="22:13", reminders=True)
        state = self.successful("record", project="Unpublished private project", minutes=123, note="Private note", scene="weekday")
        template = state["publicTemplate"]
        self.assertEqual(set(template), {"schemaVersion", "goal", "scenes"})
        self.assertEqual(template["goal"], 3)
        self.assertNotIn("Unpublished private project", json.dumps(template))
        self.assertNotIn("22:13", json.dumps(template))
        self.assertEqual(self.change("import", template={**template, "records": state["records"]})["why"], "bad_request")
        forged = {**template, "scenes": [{**template["scenes"][0], "note": "forged"}, *template["scenes"][1:]]}
        self.assertEqual(self.change("import", template=forged)["why"], "bad_request")
        imported = self.successful("import", template=template)
        self.assertFalse(imported["plan"]["reminders"])
        self.assertFalse(imported["plan"]["confirmed"])
        self.assertEqual(imported["records"], state["records"])
        exported = self.root / "exported"
        self.assertTrue(jcards.export(jcards.FITNESS_ID, exported, root=self.root)["ok"])
        self.assertEqual(set(p.name for p in exported.rglob("*.json")), {"card.json", "plan.json"})

    def test_at_most_one_notice_for_the_enrolled_remote_after_restart(self):
        self.successful("plan", goal=2, days=[1, 6], time="19:00", reminders=True)
        self.now = datetime(2030, 1, 7, 19, 1)
        self.assertEqual(self.view()["due"], "session")
        self.first.fg = False
        self.host.send_app.reset_mock()
        asyncio.run(self.fitness.reminder_tick(self.host))
        self.host.send_app.assert_not_awaited()
        self.first.fg = True
        asyncio.run(self.fitness.reminder_tick(self.host))
        self.host.send_app.assert_awaited_once_with(self.first, {"t": "jcard_fitness_notice", "id": jcards.FITNESS_ID, "kind": "session"}, _fitness_notice=ANY)
        claim = self.host.send_app.await_args.kwargs["_fitness_notice"]
        self.assertIsNone(self.view()["due"])
        self.assertTrue(self.fitness.notice_live(self.host, self.first, *claim))
        self.host.preferences = {"notify": {"enabled": False}}
        self.assertFalse(self.fitness.notice_live(self.host, self.first, *claim))
        self.host.preferences = {}
        self.assertTrue(jcards.set_on(self.root, jcards.FITNESS_ID, False))
        self.assertFalse(self.fitness.notice_live(self.host, self.first, *claim))
        self.assertTrue(jcards.set_on(self.root, jcards.FITNESS_ID, True))
        self.now = datetime(2030, 1, 7, 18, 59)
        self.assertFalse(self.fitness.notice_live(self.host, self.first, *claim))
        self.now = datetime(2030, 1, 7, 19, 1)
        self.successful("skip")
        self.assertFalse(self.fitness.notice_live(self.host, self.first, *claim))
        self.host.send_app.reset_mock()
        asyncio.run(self.fitness.reminder_tick(self.host))
        self.host.send_app.assert_not_awaited()
        self.now = datetime(2030, 1, 13, 19, 1)
        self.assertEqual(self.view()["due"], "weekly")
        self.host.send_app.reset_mock()
        asyncio.run(self.fitness.reminder_tick(self.host))
        self.host.send_app.assert_awaited_once_with(self.first, {"t": "jcard_fitness_notice", "id": jcards.FITNESS_ID, "kind": "weekly"}, _fitness_notice=ANY)

    def test_midnight_and_reschedule_reminder_at_most_once(self):
        first = self.successful("plan", goal=2, days=[1, 2], time="19:00", reminders=True)
        same_day = self.successful("reschedule", at="2030-01-07T20:00")
        self.assertEqual(same_day["week"]["rescheduled"], 1)
        self.now = datetime(2030, 1, 7, 19, 1)
        self.assertIsNone(self.view()["due"])
        self.now = datetime(2030, 1, 7, 20, 1)
        self.assertEqual(self.view()["due"], "session")
        asyncio.run(self.fitness.reminder_tick(self.host))
        self.successful("reschedule", at="2030-01-08T18:30")
        self.now = datetime(2030, 1, 8, 18, 31)
        self.assertIsNone(self.view()["due"])
        self.assertEqual(self.change("skip", revision=same_day["revision"])["why"], "conflict")
        self.assertEqual(self.change("skip", revision=first["revision"])["why"], "conflict")
        stale = self.view()["revision"]
        self.now = datetime(2030, 1, 9, 18, 31)
        self.assertEqual(self.change("record", revision=stale, project="Late click", minutes=5, scene="weekday")["why"], "conflict")

    def test_reschedule_while_notice_waits_for_send_lock_rearms_reminder(self):
        self.successful("plan", goal=2, days=[1, 6], time="19:00", reminders=True)
        self.now = datetime(2030, 1, 7, 19, 1)
        revision = self.view()["revision"]

        async def race():
            self.host.send_lock = asyncio.Lock()
            self.host._op = AsyncMock()
            pending = asyncio.Event()

            async def send(session, message, **fields):
                pending.set()
                return await serve.Host.send_app(self.host, session, message, **fields)

            with patch.object(self.host, "send_app", send):
                async with self.host.send_lock:
                    reminder = asyncio.create_task(self.fitness.reminder_tick(self.host))
                    await asyncio.wait_for(pending.wait(), 3)
                    changed = await asyncio.to_thread(self.fitness.change, self.root, jcards.FITNESS_ID, self.first.device,
                                                      {"op": "reschedule", "at": "2030-01-07T20:00", "revision": revision})
                    self.assertTrue(changed["ok"], changed)
                await asyncio.wait_for(reminder, 3)
            self.host._op.assert_not_awaited()

        asyncio.run(race())
        self.assertIsNone(self.view()["due"])
        self.now = datetime(2030, 1, 7, 20, 1)
        self.assertEqual(self.view()["due"], "session")
        self.host.send_app.reset_mock()
        asyncio.run(self.fitness.reminder_tick(self.host))
        self.host.send_app.assert_awaited_once()
        self.assertIsNone(self.view()["due"])

    def test_notice_releases_lost_foreground_and_keeps_ambiguous_transport_attempt(self):
        self.successful("plan", goal=2, days=[1, 6], time="19:00", reminders=True)
        self.now = datetime(2030, 1, 7, 19, 1)
        original_claim = self.fitness._claim

        def background_after_claim(host, session, defaults):
            claimed = original_claim(host, session, defaults)
            if claimed:
                session.fg = False
            return claimed

        self.host.send_app.reset_mock()
        with patch.object(self.fitness, "_claim", side_effect=background_after_claim):
            asyncio.run(self.fitness.reminder_tick(self.host))
        self.host.send_app.assert_not_awaited()
        self.assertEqual(self.view()["due"], "session")

        self.first.fg = True
        self.host.send_app.side_effect = ConnectionError("ambiguous result")
        try:
            with self.assertRaises(ConnectionError):
                asyncio.run(self.fitness.reminder_tick(self.host))
        finally:
            self.host.send_app.side_effect = None
        self.assertIsNone(self.view()["due"])

    def test_releasing_an_old_claim_does_not_remove_its_replacement(self):
        plan = {"goal": 2, "days": [1, 6], "time": "19:00", "reminders": True}
        self.successful("plan", **plan)
        self.now = datetime(2030, 1, 7, 19, 1)
        card = jcards.find(self.root, jcards.FITNESS_ID)
        _, defaults = self.fitness.read_sample(card["doc"], card["dir"])
        original = self.fitness._claim(self.host, self.first, defaults)
        self.successful("reset")
        self.successful("plan", **plan)
        replacement = self.fitness._claim(self.host, self.first, defaults)
        self.assertEqual(original[0], replacement[0])
        self.assertNotEqual(original[1], replacement[1])
        self.fitness._release_unsent(self.host, self.first.device, original, defaults)
        self.assertTrue(self.fitness.notice_live(self.host, self.first, replacement, defaults))
        self.assertIsNone(self.view()["due"])

    def test_notice_stays_consumed_after_a_move_past_the_retention_window(self):
        self.successful("plan", goal=2, days=[1, 6], time="19:00", reminders=True)
        self.now = datetime(2030, 1, 7, 19, 1)
        asyncio.run(self.fitness.reminder_tick(self.host))
        self.successful("reschedule", at="2030-02-14T19:00")
        self.now = datetime(2030, 2, 14, 19, 1)
        self.host.send_app.reset_mock()
        asyncio.run(self.fitness.reminder_tick(self.host))
        self.host.send_app.assert_not_awaited()

    def test_unnegotiated_detached_or_stopped_remote_cannot_read_or_remind(self):
        self.successful("plan", goal=2, days=[1, 6], time="19:00", reminders=True)
        self.now = datetime(2030, 1, 7, 19, 1)
        for flag, undo in [
                (lambda: setattr(self.first, "fitness_cards", False), lambda: setattr(self.first, "fitness_cards", True)),
                (lambda: self.host.sessions.pop(self.first.cid), lambda: self.host.sessions.update(first=self.first)),
                (lambda: self.host.stopped.configure_mock(return_value=True), lambda: self.host.stopped.configure_mock(return_value=False))]:
            flag()
            self.assertEqual(self.ask("jcard_get")["why"], "stopped")
            self.host.send_app.reset_mock()
            asyncio.run(self.fitness.reminder_tick(self.host))
            self.host.send_app.assert_not_awaited()
            undo()
        self.assertEqual(self.view()["due"], "session")

    def test_unreadable_state_and_unsafe_requests_do_not_change_private_bytes(self):
        initial = self.view()
        self.assertEqual(self.change("plan", goal=True, days=[1, 6], time="19:00", reminders=True)["why"], "bad_request")
        self.assertEqual(self.change("record", project="x", minutes=True, note="", scene="weekday")["why"], "bad_request")
        self.assertEqual(self.change("record", project="x", minutes=6000, note="", scene="weekday")["why"], "bad_request")
        self.assertEqual(self.view(), initial)
        self.successful("record", project="x", minutes=10, note="", scene="weekday")
        self.assertEqual(self.change("reset", revision=initial["revision"])["why"], "conflict")
        private = next((self.root / "cards-fitness").glob("*.json"))
        self.assertEqual(private.stat().st_mode & 0o777, 0o600)
        private.write_bytes(b'{"unexpected":true}')
        self.assertEqual(self.ask("jcard_get")["why"], "unreadable")
        self.assertEqual(self.change("reset", revision="0" * 64)["why"], "unreadable")
        self.assertEqual(private.read_bytes(), b'{"unexpected":true}')
