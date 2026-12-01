import _hermetic  # noqa: F401
import asyncio
import json
import secrets
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from agentj import browser, browser_ego, browser_profile, controls, elevate, first_run, provenance, serve, wire
from test_l1 import Phone, _host, _state
from test_p115 import sign as sign_setup


class BrowserProfile(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.st = _state(self.directory.name)
        self.sent = []
        self.host = _host(self.st, self.sent)
        self.desktop, self.s_desktop = self.remote(1, "macOS Chrome")
        self.phone, self.s_phone = self.remote(2, "iOS Safari")
        self.plain, self.s_plain = self.remote(3, "Other browser", with_passkey=False)
        _, older_page = self.remote(4, "Old browser page")
        older_page.bprof1 = False
        self.profile = "fixture-agent-j-profile"
        self.enterContext(patch.object(browser, "backend", return_value="ego-lite"))
        self.enterContext(patch.object(browser, "runtime", side_effect=self.runtime))
        transport = {"backend": "ego-lite", "cli": "fixture-cli", "runtime_id": ("fixture-cli", "fixture-pid")}
        self.enterContext(patch.object(browser_ego, "_transport", return_value=(transport, None, True)))
        self.enterContext(patch.object(browser_ego, "_invoke", return_value=self.profile))
        self.resolve = self.enterContext(patch.object(browser_ego, "resolve_profile", return_value=(self.profile, None)))
        self.bind = self.enterContext(patch.object(browser_ego, "bind_profile", wraps=browser_ego.bind_profile))
        await self.host.elevate.start()
        self.addAsyncCleanup(self.host.elevate.stop)
        self.addAsyncCleanup(self.drain_host_tasks)

    async def drain_host_tasks(self):
        timer = self.host.browser_profile.timer
        if timer is not None:
            timer.cancel()
        # Canceling refresh does not stop its worker thread from writing the journal.
        while tasks := tuple(getattr(self.host, "_bg_tasks", ())):
            await asyncio.wait(tasks)

    def runtime(self, st):
        profile = browser_ego.binding_id(st)
        return {"backend": "ego-lite", "profile_id": profile} if profile else None

    def remote(self, cid, label, with_passkey=True):
        device = Phone(self.st, label, with_passkey=with_passkey)
        session = serve.Session(cid=cid, state="ready", device=device.did, name=label,
                                pub=device.pub, p33=True, bprof1=True, provenance=provenance.phone())
        self.host.sessions[cid] = session
        return device, session

    async def connect(self):
        return await asyncio.to_thread(elevate.client_request, self.st, {"t": "browser", "action": "connect"}, 10)

    def cards(self):
        return {cid: msg for cid, msg in self.sent if msg["t"] == "browser_profile_card"}

    def answer(self, device, card, *, decision="allow", fa=None, scope=None):
        action = browser_profile.ACTION
        target = {"id": card["id"], "scope": scope or card["scope"], "decision": decision}
        nonce, request, timestamp = secrets.token_hex(16), secrets.token_hex(8), int(time.time() * 1000)
        message = controls.signed_message(device.channel, device.did, action, nonce, timestamp,
                                          controls.object_digest(action, target))
        return {**target, "t": action, "r": request, "n": nonce, "ts": timestamp,
                "sig": wire.b64u(device.sk.sign(message)), "fa": fa}

    async def submit(self, session, request):
        await self.host._app(session, request)
        return next(msg for _, msg in self.sent if msg.get("r") == request["r"])

    def assertion(self, device, card, **kw):
        return device.auth.assert_(wire.unb64u(card["fa_ch"]), b"0", nonce=b"0", **kw)

    async def open_settings(self):
        await self.host._app(self.s_desktop, {"t": "setup_get", "r": "settingsopen", "open": True})
        return next(msg for _, msg in reversed(self.sent) if msg.get("r") == "settingsopen")

    async def test_settings_opens_fresh_checklist_and_requests_ego_consent_from_existing_row(self):
        self.assertFalse(first_run.path(self.st).exists())
        self.assertIsNone(browser._ego_offer(self.st))
        snap = await self.open_settings()
        self.assertNotEqual(snap["result"], "needs_setup", "Settings must give the owner a usable checklist")
        self.assertEqual({row["id"] for row in snap["items"]}, set(first_run.BY_ID))
        row = next(row for row in snap["items"] if row["id"] == "browser")
        self.assertEqual(row["reason"], "ego_profile_unapproved")
        self.assertIn("request_ego_profile", row["explain"]["next"])
        self.assertEqual(self.cards(), {})
        self.bind.assert_not_called()
        self.assertIsNone(browser._ego_offer(self.st))

        target = {"item": "browser", "choice": "request_ego_profile", "rev": snap["revision"]}
        unsigned = await self.submit(self.s_desktop, {"t": "setup_mark", "r": "unsigned1", **target})
        self.assertFalse(unsigned["ok"])
        self.assertIsNone(browser._ego_offer(self.st))
        request = sign_setup(self.desktop, target, {"t": "setup_mark", "r": "request01"})
        self.assertTrue((await self.submit(self.s_desktop, request))["ok"])
        card = self.cards()[1]
        self.bind.assert_not_called()
        approved = self.answer(self.desktop, card, fa=self.assertion(self.desktop, card))
        self.assertTrue((await self.submit(self.s_desktop, approved))["ok"])
        self.bind.assert_called_once_with(self.st, self.profile)
        row = next(row for row in first_run.status_(self.st)["items"] if row["id"] == "browser")
        self.assertEqual(row["state"], "verified")

    async def test_old_install_hint_refreshes_without_losing_closed_checklist_choices(self):
        rec = first_run._blank(self.st)
        rec["items"]["mail"]["choice"] = "unused"
        rec["items"]["browser"].update(state="waiting_local", reason="ego_profile_required")
        rec["closed"] = True
        first_run._save(self.st, rec)
        opened = await self.open_settings()
        rows = {row["id"]: row for row in opened["items"]}
        self.assertFalse(opened["closed"])
        self.assertEqual(rows["mail"]["choice"], "unused")
        self.assertEqual(rows["browser"]["reason"], "ego_profile_unapproved")
        self.assertIsNone(browser._ego_offer(self.st))

    async def test_closed_checklist_invalidates_a_waiting_signed_ego_request(self):
        snap = await self.open_settings()
        target = {"item": "browser", "choice": "request_ego_profile", "rev": snap["revision"]}
        request = sign_setup(self.desktop, target, {"t": "setup_mark", "r": "request01"})
        async with self.host.browser_profile.lock:
            waiting = asyncio.create_task(self.submit(self.s_desktop, request))
            await asyncio.sleep(0)
            await asyncio.to_thread(first_run.close, self.st)
        self.assertEqual((await waiting)["why"], "changed")
        self.resolve.assert_not_called()
        self.assertIsNone(browser._ego_offer(self.st))
        self.assertEqual(self.cards(), {})

    async def test_revoked_request_during_probe_cannot_replace_an_existing_offer(self):
        await self.connect()
        initial = browser._ego_offer(self.st)
        snap = await self.open_settings()
        target = {"item": "browser", "choice": "request_ego_profile", "rev": snap["revision"]}
        request = sign_setup(self.desktop, target, {"t": "setup_mark", "r": "request01"})
        entered, continuing = threading.Event(), threading.Event()

        def resolve(st, name):
            entered.set()
            if not continuing.wait(3):
                raise AssertionError("profile probe was not released")
            return "replacement-profile", None

        self.resolve.side_effect = resolve
        waiting = asyncio.create_task(self.submit(self.s_desktop, request))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 3))
            self.assertTrue(await asyncio.to_thread(self.st.remove_device, self.s_desktop.device))
        finally:
            continuing.set()
        self.assertEqual((await waiting)["why"], "not_paired")
        self.assertEqual(browser._ego_offer(self.st), initial)
        self.assertEqual(self.host.browser_profile.live_id(), initial["id"])
        self.assertEqual(self.cards()[2]["id"], initial["id"])
        self.bind.assert_not_called()

    async def test_connect_fans_out_and_binds_once_after_current_device_uv(self):
        self.assertFalse(first_run.path(self.st).exists())
        request = await self.connect()
        self.assertEqual((request["result"], request["card"]), ("confirm_on_phone", "sent"))
        cards = self.cards()
        self.assertEqual(set(cards), {1, 2})
        self.assertEqual(cards[1]["id"], cards[2]["id"])
        self.assertNotEqual(cards[1]["fa_ch"], cards[2]["fa_ch"])
        self.assertNotIn(self.profile, json.dumps((request, self.sent)))
        self.assertEqual({m["t"] for _, m in self.sent}, {"browser_profile_card", "setup_card"})
        self.assertEqual(self.host.open_cards(self.s_desktop)[-1]["id"], cards[1]["id"])
        self.assertFalse(any(m["t"] == "browser_profile_card" for m in self.host.open_cards(self.s_plain)))
        snap = first_run.status_(self.st)
        self.assertEqual(snap["browser_source"]["offer_id"], cards[1]["id"])
        legacy = sign_setup(self.desktop, {"item": "browser", "choice": "adopt_browser", "rev": snap["revision"]},
                            {"t": "setup_mark", "r": "legacy123"})
        self.assertEqual((await self.submit(self.s_desktop, legacy))["why"], "passkey_required")
        self.assertEqual((await self.submit(self.s_desktop, self.answer(self.desktop, cards[1])))["why"], "passkey_required")
        uv_other_device = self.assertion(self.phone, cards[2])
        self.assertEqual((await self.submit(self.s_desktop, self.answer(self.desktop, cards[1], fa=uv_other_device)))["why"],
                         "passkey_required")
        no_uv = self.assertion(self.desktop, cards[1], flags=1)
        self.assertEqual((await self.submit(self.s_desktop, self.answer(self.desktop, cards[1], fa=no_uv)))["why"],
                         "passkey_required")
        self.bind.assert_not_called()
        valid = self.answer(self.desktop, cards[1], fa=self.assertion(self.desktop, cards[1]))
        self.assertTrue((await self.submit(self.s_desktop, valid))["ok"])
        self.bind.assert_called_once_with(self.st, self.profile)
        self.assertEqual(browser_ego.binding_id(self.st), self.profile)
        self.assertNotIn("offer_id", first_run.status_(self.st)["browser_source"])
        self.assertTrue(any(cid == 2 and m["t"] == "browser_profile_done" and m["result"] == "connected"
                            for cid, m in self.sent))
        late = self.answer(self.phone, cards[2], fa=self.assertion(self.phone, cards[2]))
        self.assertEqual((await self.submit(self.s_phone, late))["why"], "expired")
        self.assertEqual(self.bind.call_count, 1)

    async def test_changed_profile_and_denial_leave_no_binding(self):
        await self.connect()
        original = self.cards()[1]
        self.resolve.return_value = ("replacement", None)
        altered = self.answer(self.desktop, original, fa=self.assertion(self.desktop, original))
        self.assertEqual((await self.submit(self.s_desktop, altered))["why"], "changed")
        await self.connect()
        replacement = self.cards()[1]
        self.assertNotEqual(original["id"], replacement["id"])
        old = self.answer(self.desktop, original, fa=self.assertion(self.desktop, original))
        self.assertEqual((await self.submit(self.s_desktop, old))["why"], "changed")
        self.assertTrue((await self.submit(self.s_desktop, self.answer(self.desktop, replacement, decision="deny")))["ok"])
        self.bind.assert_not_called()
        self.assertIsNone(browser._ego_offer(self.st))

    async def test_offline_eligible_remote_gets_live_offer_at_reconnect(self):
        self.host.sessions.pop(1)
        self.host.sessions.pop(2)
        result = await self.connect()
        self.assertEqual(result["card"], "no_eligible_remote")
        self.assertEqual(self.cards(), {})
        self.host.sessions[1] = self.s_desktop
        live = self.host.browser_profile.message(self.s_desktop)
        self.assertIsNotNone(live)
        self.host.browser_profile.close("expired")
        self.assertIsNone(self.host.browser_profile.message(self.s_desktop))
        late = self.answer(self.desktop, live, fa=self.assertion(self.desktop, live))
        self.assertEqual((await self.submit(self.s_desktop, late))["why"], "expired")
        self.bind.assert_not_called()

    async def test_expiring_during_connect_cannot_extend_the_previous_uv(self):
        await self.connect()
        original = self.cards()[1]
        old_uv = self.assertion(self.desktop, original)
        entered = threading.Event()
        continuing = threading.Event()

        def resolve(st, name):
            entered.set()
            if not continuing.wait(3):
                raise AssertionError("profile probe was not released")
            return self.profile, None

        self.resolve.side_effect = resolve
        requesting = asyncio.create_task(self.connect())
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 3))
            self.host.browser_profile.close("expired")
        finally:
            continuing.set()
        self.assertFalse((await requesting)["ok"])
        self.resolve.side_effect = None
        await self.connect()
        replacement = self.cards()[1]
        self.assertNotEqual(replacement["id"], original["id"])
        self.assertEqual((await self.submit(self.s_desktop, self.answer(self.desktop, replacement, fa=old_uv)))["why"],
                         "passkey_required")
        self.bind.assert_not_called()

    async def test_retirement_during_profile_probe_blocks_binding(self):
        await self.connect()
        original = self.cards()[1]
        entered = threading.Event()
        continuing = threading.Event()

        def resolve(st, name):
            entered.set()
            if not continuing.wait(3):
                raise AssertionError("profile probe was not released")
            return self.profile, None

        self.resolve.side_effect = resolve
        approving = asyncio.create_task(self.submit(
            self.s_desktop, self.answer(self.desktop, original, fa=self.assertion(self.desktop, original))))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 3))
            self.host._unbinding_all = True
        finally:
            continuing.set()
        self.assertFalse((await approving)["ok"])
        self.bind.assert_not_called()

    async def test_older_offer_makes_a_missing_checklist_recoverable_but_cannot_approve(self):
        browser.propose_ego(self.st)
        self.assertFalse(first_run.path(self.st).exists())
        await self.host._app(self.s_desktop, {"t": "setup_get", "r": "open1234", "open": True})
        result = next(m for _, m in self.sent if m.get("r") == "open1234")
        browser_row = next(row for row in result["items"] if row["id"] == "browser")
        self.assertEqual(browser_row["reason"], "ego_profile_retry")
        self.assertNotIn("offer_id", result["browser_source"])
        self.assertEqual(self.cards(), {})
        self.bind.assert_not_called()

    async def test_explicit_offer_is_visible_over_a_prior_unused_choice(self):
        rec = first_run._blank(self.st)
        rec["items"]["browser"].update(choice="unused", reason="owner_unused")
        first_run._save(self.st, rec)
        await self.connect()
        current = first_run.status_(self.st)
        row = next(i for i in current["items"] if i["id"] == "browser")
        self.assertEqual((row["choice"], row["state"], row["reason"]), ("undecided", "waiting_local", "ego_profile_offer"))
        self.assertEqual(first_run.read(self.st)["items"]["browser"]["choice"], "unused")
