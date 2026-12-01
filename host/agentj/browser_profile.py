"""One fresh, paired owner decision for one exact Ego Lite profile."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import re
import time
from dataclasses import dataclass

from . import browser, browser_ego, controls, first_run, passkey, preferences, wire

ACTION = "browser_profile_decide"
TTL = 300
NOTE = {
    "sent": "已发「使用 Ego Lite」卡。请在已绑指纹的遥控器对话或首次准备清单确认。 / "
            "Confirm the Use Ego Lite card in chat or First-run checklist on a remote with a passkey.",
    "no_eligible_remote": "暂无可用的遥控器在线。请打开一台已绑指纹且支持此卡的遥控器。 / "
                          "No eligible remote is online. Open a compatible remote with a passkey.",
}


@dataclass(frozen=True)
class Offer:
    id: str
    profile: str
    scope: str
    expires: float
    safety_generation: int


class Desk:
    def __init__(self, host):
        self.host = host
        self.pending: Offer | None = None
        self.timer: asyncio.TimerHandle | None = None
        self.lock = asyncio.Lock()
        self.cancel_epoch = 0

    def stopped(self):
        return self.host.stopped() or controls.estop_state(self.host.st)["on"]

    def enabled(self) -> bool:
        h = self.host
        try:
            return (preferences.get(h.preferences, "browser.enabled", True) is not False
                    and preferences.get(preferences.effective(h.st), "browser.enabled", True) is not False)
        except (preferences.ConfigError, OSError, ValueError):
            return False

    def safety_generation(self) -> int | None:
        h = self.host
        control = getattr(h, "control", None)
        if h.stopping.is_set() or getattr(h, "_unbinding_all", False):
            return None
        if control is None:
            return 0
        return control.safety_generation if control.safety_ready() else None

    def live_id(self) -> str | None:
        offer = self.pending
        if (offer and offer.expires > time.monotonic() and not self.stopped()
                and self.safety_generation() == offer.safety_generation):
            return offer.id
        return None

    def paired_key(self, session):
        h = self.host
        if session.bprof1 and h._paired_live(session):
            pk = h.st.passkey_of_device(session.device)
            sk = h.st.sign_key(session.device)
            if pk and sk:
                return pk, sk, (h.st.devices().get(session.device) or {}).get("pair_revision")
        return None

    def challenge(self, session, offer):
        return passkey.elevate_challenge(self.host.channel, session.device, offer.id, ACTION, offer.id, offer.scope)

    def message(self, session) -> dict | None:
        offer = self.pending
        if not offer or self.live_id() != offer.id or not self.enabled():
            return None
        keys = self.paired_key(session)
        if not keys:
            return None
        return {"t": "browser_profile_card", "id": offer.id, "scope": offer.scope,
                "ttl_ms": max(1, int((offer.expires - time.monotonic()) * 1000)),
                "fa": keys[0]["id"], "fa_ch": wire.b64u(self.challenge(session, offer))}

    def close(self, result: str) -> None:
        self.cancel_epoch += 1
        offer = self.pending
        if not offer:
            return
        self.pending = None
        if self.timer:
            self.timer.cancel()
            self.timer = None
        self.host.st.log("browser_profile", id=offer.id, result=result)
        message = {"t": "browser_profile_done", "id": offer.id, "result": result}
        self.host._post(self.host._send_ready, lambda _: message)
        if result != "connected":
            self.host._bg(self.refresh(), "browser_profile_refresh")

    async def refresh(self, *, authorized: bool = False) -> None:
        try:
            snap = await asyncio.to_thread(first_run.sync_ego_offer, self.host.st, self.live_id(), authorized=authorized)
        except (first_run.SetupError, OSError):
            self.host.st.log("browser_profile", result="checklist_io")
            return
        if snap:
            self.host.push_setup(snap)

    def _request_refusal(self, initiator, revision):
        if initiator is None:
            return None
        if not self.host._paired_live(initiator) or not initiator.bprof1:
            return "not_paired"
        try:
            first_run.validate_ego_request(self.host.st, revision)
        except first_run.SetupError as e:
            return e.reason
        return None

    def _record_offer(self, profile, prior_id, generation, cancel_epoch, initiator, revision):
        st = self.host.st
        journal = first_run._lock(st) if initiator is not None else contextlib.nullcontext()
        with journal, browser.start_lock(st), st.config_lock(), st.devices_lock():
            if self.stopped():
                return None, "stopped"
            if not self.enabled() or cancel_epoch != self.cancel_epoch or self.safety_generation() != generation:
                return None, "request_cancelled"
            why = self._request_refusal(initiator, revision)
            if why:
                return None, why
            return browser._record_ego_offer(st, profile, prior_id), None

    async def connect(self, initiator=None, revision=None) -> dict:
        h = self.host
        async with self.lock:
            why = await asyncio.to_thread(self._request_refusal, initiator, revision) if initiator is not None else None
            if why:
                return {"ok": False, "reason": why}
            if self.stopped():
                return {"ok": False, "reason": "stopped"}
            if not self.enabled():
                return {"ok": False, "reason": "disabled"}
            generation = self.safety_generation()
            if generation is None:
                return {"ok": False, "reason": "request_cancelled"}
            prior_id = self.live_id()
            cancel_epoch = self.cancel_epoch
            result, profile = await asyncio.to_thread(browser.probe_ego_offer, h.st)
            if not profile:
                return result
            record, why = await asyncio.to_thread(self._record_offer, profile, prior_id, generation, cancel_epoch, initiator, revision)
            if why:
                return {"ok": False, "reason": why}
            if (not self.enabled() or cancel_epoch != self.cancel_epoch
                    or self.safety_generation() != generation):
                return {"ok": False, "reason": "request_cancelled"}
            if self.stopped():
                return {"ok": False, "reason": "stopped"}
            why = self._request_refusal(initiator, revision)
            if why:
                return {"ok": False, "reason": why}
            if self.live_id() != record["id"]:
                if record["id"] == prior_id:
                    return {"ok": False, "reason": "expired"}
                self.close("changed")
                # The raw profile ID remains on the host, never in the card or logs.
                scope = hashlib.sha256(controls.canonical_json(
                    ["ego-lite", record["id"], record["profile"]]).encode()).hexdigest()
                self.pending = Offer(record["id"], record["profile"], scope, time.monotonic() + TTL, generation)
                self.timer = asyncio.get_running_loop().call_later(TTL, self.close, "expired")
            sent = False
            for session in list(h.sessions.values()):
                message = self.message(session)
                if message:
                    sent = bool(await h.send_app(session, message)) or sent
            await self.refresh()
            state = "sent" if sent else "no_eligible_remote"
            return {**result, "card": state, "note": NOTE[state], "offer_id": record["id"]}

    def _commit(self, session, keys, offer, target, profile, obj, uv) -> str:
        st = self.host.st
        allow = target["decision"] == "allow"
        # No vendor calls or awaits in the effect boundary. The host config
        # lock blocks stop/config transitions and the roster lock blocks revokes.
        with browser.start_lock(st), st.config_lock(), st.devices_lock():
            if self.stopped():
                return "stopped"
            if not self.enabled():
                return "disabled"
            if self.pending is not offer or self.live_id() != offer.id:
                return "expired"
            if self.paired_key(session) != keys:
                return "no_passkey"
            record = browser._ego_offer(st)
            if not record or (record["id"], record["profile"]) != (offer.id, offer.profile):
                return "changed"
            if allow and (browser.backend() != "ego-lite" or profile != offer.profile):
                return "changed"
            controls.log(st, action=ACTION, device=session.device, result="authorized" if allow else "denied",
                         obj=target, sig=obj["sig"], n=obj["n"], ts=obj["ts"], extra={"id": offer.id, "uv": uv})
            if allow:
                browser_ego.bind_profile(st, profile)
            with contextlib.suppress(OSError):
                browser._ego_offer_path(st).unlink(missing_ok=True)
            return "connected" if allow else "denied"

    async def decide(self, session, obj) -> None:
        h = self.host
        request = obj.get("r")
        if not wire.is_rid(request) or not h._paired_live(session) or not session.bprof1:
            return
        target = {k: obj.get(k) for k in ("id", "scope", "decision")}
        async with self.lock:
            offer = self.pending
            if not offer or self.live_id() != offer.id:
                return await h._ctl_res(session, request, ACTION, False, why="expired")
            if (target["id"], target["scope"]) != (offer.id, offer.scope) or target["decision"] not in ("allow", "deny"):
                return await h._ctl_res(session, request, ACTION, False, why="changed")
            keys = self.paired_key(session)
            why = controls.check(h.st, h.nonces, h.channel, session.device, obj, ACTION, target) if keys else "no_passkey"
            count = None
            if not why and target["decision"] == "allow":
                try:
                    assertion = passkey.approval_fields(obj.get("fa"))
                    if assertion["id"] != keys[0]["id"]:
                        raise ValueError("credential mismatch")
                    count = passkey.verify_assertion(keys[0], assertion, self.challenge(session, offer))
                except (passkey.PasskeyError, ValueError):
                    why = "passkey_required"
            if why:
                controls.log(h.st, action=ACTION, device=session.device, result="refused:" + why)
                return await h._ctl_res(session, request, ACTION, False, why=why)
            try:
                profile = None
                if target["decision"] == "allow":
                    profile, _ = await asyncio.to_thread(browser_ego.resolve_profile, h.st, "Agent J")
                async with h.config_apply_lock:
                    outcome = self._commit(session, keys, offer, target, profile, obj, count is not None)
            except OSError:
                outcome = "io"
            success = outcome in ("connected", "denied")
            if outcome in ("connected", "denied", "stopped", "disabled", "changed", "expired") and self.pending is offer:
                self.close(outcome)
            if count is not None:
                with contextlib.suppress(OSError):
                    h.st.passkey_count(session.device, keys[0]["id"], count)
            if not success:
                with contextlib.suppress(OSError):
                    controls.log(h.st, action=ACTION, device=session.device, result=outcome, obj=target, extra={"id": offer.id})
            if outcome == "connected":
                await self.refresh(authorized=True)
            await h._ctl_res(session, request, ACTION, success, **({} if success else {"why": outcome}))
