"""P114 login cards keep QR images in memory and on paired encrypted sessions for up to 120 s.

The trusted browser check confirms sign-in. Daily checks and Telegram carry status only.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import datetime as _dt
import hashlib
import json
import re
import secrets
import threading
import time
import weakref
from dataclasses import dataclass

from . import bg, browser, browser_sites as bs, login_cli
from .browser_cdp import CDP, CDPError, capture_qr, present
try:
    from .browser_cdp import CDPTimeout, QRBlank, QRFrameLoading
except ImportError:
    class CDPTimeout(CDPError):
        pass

    class QRBlank(CDPError):
        pass

    class QRFrameLoading(CDPError):
        pass

CTX = "agentj.login.v1"
TTL_MAX = 120
QR_WAIT = 30.0
CAPTURE_TRIES = 3
CAPTURE_GRACE = 40.0
SETTLE = 1.5  # Two identical crops exclude a fade or spinner.
POLL = 2.0
MAX_OPEN = 4
PHONE_TYPES = ("login_qr_check", "login_qr_cancel", "login_qr_tg", "login_qr_refresh", "login_qr_shown")
_ID = re.compile(r"[0-9a-f]{32}")
WARN_DAYS = 3
QUIET = (22, 7)                 # no unprompted reminders between 22:00 and 07:00 local
LANDING_EVERY = 15.0            # #470: a login tab on a landing page re-runs the trusted check at most this often
# #470: why 「我扫好了，帮我确认」 did not confirm — the chat line under the card (the toast is the page's fixed text)
WHY = ("signed_out", "other_browser", "landing_unknown", "browser")
WHY_TEXT = {
    "signed_out": ("「{title}」：Agent J 主机的浏览器里检查下来仍是未登录。请再扫一次这张卡上的二维码。",
                   "{title}: the check in the Agent J host's browser still finds it signed out. Scan this card's QR code again."),
    "other_browser": ("「{title}」：Agent J 主机的浏览器还停在登录页，仍是未登录。你看到已登录的那个窗口很可能是另一个浏览器"
                      "（不是 Agent J 用的这个）；请扫这张卡上的二维码。",
                      "{title}: the Agent J host's browser is still on the sign-in page and signed out. The window you saw signed "
                      "in is most likely another browser (not the one Agent J uses); scan this card's QR code."),
    "landing_unknown": ("「{title}」：登录页跳到了 Agent J 不认识的页面（{site}），检查也没能确认登录。等几秒再点一次；"
                        "仍不行就在 Agent J 主机的浏览器里打开创作中心看看。",
                        "{title}: the sign-in page went to a page Agent J does not recognise ({site}) and the check could not "
                        "confirm a sign-in. Wait a few seconds and tap again; if it still fails, open the creator center in the "
                        "Agent J host's browser."),
    "browser": ("「{title}」：连不上 Agent J 主机的浏览器（登录页被关掉了，或浏览器没在运行），没法确认。点「刷新二维码」重来。",
                "{title}: cannot reach the Agent J host's browser (the sign-in tab was closed or the browser is not running), "
                "so nothing could be confirmed. Tap New QR code to start again."),
}


CHANNELS = "channels-weixin"
ISSUE_REASONS = ("browser_unavailable", "page_not_ready", "qr_not_found", "capture_timeout", "capture_blank")
ISSUE_RESULTS = ("no_qr", "no_browser", "no_device", "busy", "disabled", "stopped", "host_login",
                 "host_login_unavailable", "already", "gone", "refused", "failed")


@dataclass(frozen=True, eq=False)
class RequestPhone:
    session: weakref.ReferenceType
    device: str
    pub: bytes
    sign: bytes
    epoch: int
    revision: str | None

    @classmethod
    def from_session(cls, host, s):
        if not host._paired_live(s) or not s.sign_pub or host.st.sign_key(s.device) != s.sign_pub:
            return None
        rec = host.st.devices().get(s.device)
        if not rec or getattr(host, "_unbinding_all", False):
            return None
        return cls(weakref.ref(s), s.device, s.pub, s.sign_pub, getattr(host, "_pairing_epoch", 0), rec.get("pair_revision"))

    def still_paired(self, host):
        rec = host.st.devices().get(self.device)
        return (bool(rec) and not getattr(host, "_unbinding_all", False) and self.epoch == getattr(host, "_pairing_epoch", 0)
                and self.revision == rec.get("pair_revision") and host.st.is_allowed(self.pub)
                and host.st.sign_key(self.device) == self.sign)

    def matches(self, host, s):
        return (s is not None and s is self.session() and host._paired_live(s)
                and (s.device, s.pub, s.sign_pub) == (self.device, self.pub, self.sign)
                and self.still_paired(host))

    def same_pairing(self, other):
        return ((self.device, self.pub, self.sign, self.epoch, self.revision) ==
                (other.device, other.pub, other.sign, other.epoch, other.revision))


def _error_frame(site, op, result, cid=""):
    why = result.get("result")
    frame = {"t": "login_qr_err", "id": cid, "op": op,
             "why": why if why in ISSUE_RESULTS else "failed"}
    if site in bs.templates():
        frame["site"] = site
    if result.get("reason") in ISSUE_REASONS:
        frame["reason"] = result["reason"]
    return frame


def bind_digest(channel: str, site: str, cid: str, nonce: str, until: int) -> str:
    return hashlib.sha256("\n".join([CTX, channel or "", site, cid, nonce, str(until)]).encode()).hexdigest()


def _challenge_digest(png: bytes) -> str | None:
    """Compare the decoded QR across different capture encoders, in memory only."""
    from . import qrcrop
    image = qrcrop.png_decode(png)
    codes = qrcrop.find(image) if image is not None else []
    return codes[0][0] if len(codes) == 1 else None


def urlsplit_host(origin: str | None) -> str:
    """The host name of an origin (never a path or query)."""
    if not origin:
        return ""
    from urllib.parse import urlsplit
    return (urlsplit(origin).hostname or "")[:80]


def quiet(now: _dt.datetime | None = None) -> bool:
    h = (now or _dt.datetime.now()).hour
    return h >= QUIET[0] or h < QUIET[1]


class LoginCards:
    """Owned by elevate.Elevator (same Agent socket, same phone dispatch)."""

    def __init__(self, elev):
        self.elev = elev
        self.host = elev.host
        self.st = elev.st
        self.cards: dict[str, dict] = {}
        self.opening: dict[str, object] = {}
        self.tabs: dict[str, str] = {}          # site → the login tab this host opened (kept: it is the owner's page)
        self.qr_history: dict[str, dict] = {}  # bounded in-memory digests, never QR images or durable authority
        self.cli_requests = login_cli.Requests()
        self.last_recipient: dict[str, tuple] = {}  # last restricted card per packaged site, for status-only replies
        self.bg: set = set()                    # phone-initiated work running beside the receive loop

    # ---------------------------------------------------------- records (never the image)
    def _results_path(self):
        return browser.bdir(self.st) / "login-results.json"

    def _remember(self, cid: str, rec: dict) -> None:
        d = browser._read_json(self._results_path()) or {}
        d[cid] = {**d.get(cid, {}), **rec, "at": int(time.time())}
        if len(d) > 30:
            for k in sorted(d, key=lambda k: d[k].get("at", 0))[:-30]:
                d.pop(k, None)
        browser._write_json(self.st, self._results_path(), d)

    def _audit(self, c: dict, result: str, **kw) -> None:
        rec = {"ts": int(time.time()), "id": c["id"], "site": c["site"], "result": result}
        rec.update({k: v for k, v in kw.items() if v is not None})
        self.st.append_private(browser.bdir(self.st) / "login.log", json.dumps(rec, ensure_ascii=False))

    def _active(self, on: bool) -> None:
        p = browser.bdir(self.st) / "login-active.json"
        if on:
            browser._write_json(self.st, p, {"until": int(time.time()) + TTL_MAX + 30})
        elif not any(c.get("source") != "cli" for c in self.cards.values()):
            with contextlib.suppress(FileNotFoundError):
                p.unlink()

    # ---------------------------------------------------------- the Agent (or the owner's refresh) asks
    def _session_matches(self, s, binding) -> bool:
        return isinstance(binding, RequestPhone) and binding.matches(self.host, s)

    def _binding_live(self, binding):
        return isinstance(binding, RequestPhone) and binding.matches(self.host, binding.session())

    def _profile_live(self, c):
        profile = c.get("ego_profile")
        if profile is None:
            return True
        from .browser_ego import binding_id
        return browser.settings(self.st)["enabled"] and binding_id(self.st) == profile

    def _cli_approver(self, s):
        return (s.login_qr_cli and self.host._paired_live(s) and s.sign_pub
                and self.st.sign_key(s.device) == s.sign_pub)

    def _visible(self, c, s):
        if c.get("source") == "cli":
            return self._live(c) and not self.host.stopped() and self._cli_approver(s)
        if not self._profile_live(c):
            return False
        if c["site"] != CHANNELS and not c.get("restricted"):
            return True
        source_live = c.get("issuing_source")
        return (self._live(c) and self._session_matches(s, c.get("owner"))
                and (source_live is None or source_live()))

    def _restricted_owner(self, owner, old, source_live):
        if not self._binding_live(owner):
            return False
        if old is None or self._session_matches(owner.session(), old.get("owner")):
            return True
        previous = old.get("owner")
        return (source_live is not None and isinstance(previous, RequestPhone)
                and previous.same_pairing(owner) and not self._binding_live(previous))

    def claim_delivery(self, s, msg):
        """Called under the wire lock. An interrupted first attempt also consumes the disclosure."""
        c = self.cards.get(msg.get("id"))
        if c is None or not self._visible(c, s):
            return False
        if c.get("restricted") or c["site"] == CHANNELS:
            if c.get("attempted"):
                return False
            c["attempted"] = True
        return c

    async def _send_error(self, s, frame, binding, source_live=None):
        async with self.host.send_lock:
            if self._session_matches(s, binding) and (source_live is None or source_live()):
                try:
                    await self.host.send_app(s, frame, _already_locked=True)
                except OSError:
                    pass  # Losing the phone does not erase the original command result.

    async def request_from_agent(self, req, peer):
        site = req.get("site")
        if login_cli.spec(site):
            return await self._cli_request(site, req.get("qr_stdin"), peer)
        from . import approval_material
        binding = None
        source_live = None
        if type(peer) is int and isinstance(req.get("site"), str) and req["site"] in bs.templates():
            original = getattr(self.host.agent, "cur_send", None)
            if req["site"] == CHANNELS:
                await approval_material.observe_phone_delivery(self.host, peer)
            proof = await asyncio.to_thread(approval_material.verified_phone_chat, self.host, peer)
            if proof:
                agent, origin = proof
                send = getattr(agent, "cur_send", None)
                if (self.host.agent is agent and original is send and getattr(send, "turn", None) == origin["message_id"]
                        and str(self.host.hist.epoch) == origin["session"]):
                    native_live = None
                    if req["site"] == CHANNELS and getattr(agent, "kind", None) == "codex":
                        from . import browser_login_native
                        native_live = await browser_login_native.claim(agent, req, peer)
                        if native_live is None:
                            return await self.request(req, owner=None)
                    binding = getattr(send, "phone_binding", None)
                    def source_live():
                        return (self.host.agent is agent and getattr(agent, "cur_send", None) is send
                                and str(self.host.hist.epoch) == origin["session"]
                                and (native_live is None or (native_live() and send.approval_origin == origin))
                                and approval_material.phone_main_live(agent))
        res = await self.request(req, owner=binding, source_live=source_live)
        if (res.get("result") in ISSUE_RESULTS and res["result"] not in ("already", "host_login")
                and self._binding_live(binding) and source_live()):
            frame = _error_frame(req["site"], "request", res)
            await self._send_error(binding.session(), frame, binding, source_live)
        return res

    async def request(self, req: dict, by: str = "agent", *, owner=None, source_live=None) -> dict:
        site = req.get("site")
        if "qr_stdin" in req or login_cli.spec(site):
            return {"result": "failed", "reason": "bad_input"}
        tpl = bs.templates()
        if not isinstance(site, str) or site not in tpl and site not in bs.load(self.st)["sites"]:
            return {"result": "refused", "why": "unknown_site", "detail": "agentj browser sites list"}
        if self.host.stopped():
            return {"result": "stopped"}
        if not browser.settings(self.st)["enabled"]:
            return {"result": "disabled"}
        if site not in bs.load(self.st)["sites"]:
            await asyncio.to_thread(bs.add, self.st, site)
        rec = bs.load(self.st)["sites"][site]
        t = tpl.get(rec.get("template")) or {}
        old = next((c for c in self.cards.values() if c["site"] == site), None)
        restricted = site == CHANNELS or rec.get("template") == CHANNELS
        if restricted and (site != CHANNELS or rec.get("template") != CHANNELS
                           or not self._restricted_owner(owner, old, source_live)):
            return {"result": "refused", "why": "owner_phone_required", "detail": browser.CHANNELS_OWNER_HINT}
        rt, blocked = await asyncio.to_thread(bs.connection, self.st)
        # Another request may have issued a card while the browser was opening.
        old = next((c for c in self.cards.values() if c["site"] == site), None)
        if restricted and (not self._restricted_owner(owner, old, source_live)
                           or (source_live is not None and not source_live())):
            return {"result": "gone"}
        if not rt:
            if blocked:
                return {"result": "no_browser", **bs.ego_failure(blocked)}
            return {"result": "no_browser", "reason": "browser_unavailable"}
        refresh = req.get("refresh") is True or (old is not None and old["deadline"] - time.monotonic() <= 10)
        if site in self.opening:
            return {"result": "busy"}
        if restricted and old is not None and source_live is not None and (
                not self._session_matches(owner.session(), old.get("owner")) or old.get("display") != "shown"):
            # A fresh owner turn can rotate an unconfirmed code. A reconnected phone
            # gets a different browser code, never the previous session's image.
            self._end(old, "refreshed")
            old = None
            refresh = True
        if old is not None and not refresh:     # ordinary repeated good morning reuses the live card
            if restricted and not old.get("delivered"):
                return {"result": "failed", "why": "not_delivered"}
            if old.get("navigated") or old["runtime"] != self._runtime_id(rt):
                return {"result": "failed", "why": "browser"}
            res = {"result": "sent", "id": old["id"], "reused": True, "ttl": max(0, int(old["deadline"] - time.monotonic()))}
            return {**res, "display": old.get("display", "unconfirmed")} if restricted else res
        if not t.get("qr"):
            return await self._host_login(site, t, rec, rt)
        if not self.host._approvers():
            return {"result": "no_device"}
        if len(self.cards) >= MAX_OPEN and old is None:
            return {"result": "busy"}
        attempt = object()
        self.opening[site] = attempt
        if old is not None:
            old["revision"] += 1
            old["refreshing"] = True
        try:
            def current():
                return (self.opening.get(site) is attempt and (old is None or self._live(old))
                        and (source_live is None or source_live()))
            return await self._issue(site, t, rt, refresh, by, old, current, restricted, owner, source_live)
        finally:
            if self.opening.get(site) is attempt:
                del self.opening[site]
            if old is not None:
                old["refreshing"] = False

    async def _issue(self, site, t, rt, refresh, by, old, current, restricted=False, owner=None, source_live=None) -> dict:
        try:
            got = await asyncio.to_thread(self._open_and_capture, rt, site, t, refresh, old)
        except CDPError:
            if rt.get("backend") == "ego-lite":
                _, blocked = await asyncio.to_thread(bs.connection, self.st)
                if blocked:
                    self.st.log("login_qr_failed", site=site, reason=blocked)
                    return {"result": "no_browser", **bs.ego_failure(blocked)}
            self.st.log("login_qr_failed", site=site, reason="browser_unavailable")
            return {"result": "failed", "why": "browser", "reason": "browser_unavailable"}
        challenge = await asyncio.to_thread(_challenge_digest, got["png"]) if restricted and got.get("state") == "qr" else None
        same_runtime = True
        if got.get("cdp") and rt.get("backend") == "ego-lite":
            active = await asyncio.to_thread(browser.runtime, self.st)
            same_runtime = bool(active and self._runtime_id(active) == self._runtime_id(rt))
        if not same_runtime or not current() or (restricted and not self._binding_live(owner)):
            if got.get("cdp"):
                got["cdp"].close()
            return {"result": "gone"}
        generation = (rt.get("pid"), rt.get("starttime"), got.get("target") or self.tabs.get(site))
        digest = hashlib.sha256(got["png"]).hexdigest() if got.get("state") == "qr" else None
        previous = self.qr_history.get(site)
        same = (previous is not None and previous["sha256"] == digest and
                (previous["generation"] == generation or restricted and previous["deadline"] > time.monotonic()))
        seen_challenges = (previous or {}).get("challenges", ())
        no_fresh_challenge = restricted and previous is not None and (
            not challenge or not previous.get("verified") or challenge in seen_challenges)
        if got.get("state") == "qr" and (same or no_fresh_challenge
                                         or (refresh and old is not None and got["png"] == bytes(old["img"]))
                                         or site not in self.qr_history and len(self.qr_history) >= 32):
            got["cdp"].detach(got["session"])
            got["cdp"].close()
            return {"result": "failed", "why": "browser",
                    "hint": "未取得新的二维码，请稍后刷新或重新打开登录页。 / No new QR code; refresh later or reopen the sign-in page."}
        if got["state"] == "in":
            runtime_id = self._runtime_id(rt)
            same_card = old is not None and not old.get("navigated")
            def check_landing():
                try:
                    if old is not None and (old["runtime"] != runtime_id or old["target"] != got["target"]):
                        return "unavailable"
                    source = old if same_card else {**got, "lock": threading.Lock()}
                    return self._bound_probe(site, source, runtime_id, current)
                finally:
                    got["cdp"].close()
            status = await asyncio.to_thread(check_landing)
            if not current() or status != "logged_in":
                return {"result": "failed", "why": "browser"}
            if old is not None:
                self._end(old, "done" if same_card else "refreshed")
            return {"result": "already", "site": site}
        if got["state"] != "qr":
            result = {"result": "no_qr" if got.get("reason") == "qr_not_found" else "failed",
                      "headless": bool(rt.get("headless")), "site": site}
            if got.get("reason") in ISSUE_REASONS:
                result["reason"] = got["reason"]
            return result
        if old is not None:
            self._end(old, "refreshed")
        ttl = min(TTL_MAX, int((t.get("qr") or {}).get("ttl") or TTL_MAX))
        cid, nonce = secrets.token_hex(16), secrets.token_hex(16)
        until = int(time.time()) + ttl
        lang = bs._lang(self.st)
        c = {"id": cid, "site": site, "title": t["title"][lang], "img": bytearray(got["png"]), "nonce": nonce,
             "deadline": time.monotonic() + ttl, "until": until, "by": by, "cdp": got["cdp"], "session": got["session"],
             "bind": bind_digest(self.host.channel, site, cid, nonce, until), "lock": threading.Lock(),
             "runtime": self._runtime_id(rt), "target": got.get("target"), "revision": 0, "confirm_lock": asyncio.Lock(),
             "ego_profile": rt.get("profile_id") if rt.get("backend") == "ego-lite" else None}
        if restricted:
            c.update(restricted=True, owner=owner, issuing_source=source_live, display="unconfirmed",
                     chat_epoch=str(self.host.hist.epoch))
            self.last_recipient[site] = (cid, owner)
        if restricted or isinstance(generation[-1], str):
            self.qr_history[site] = {"generation": generation, "sha256": digest,
                                     "verified": bool(challenge),
                                     "challenges": (*seen_challenges[-15:], challenge) if challenge else (),
                                     "captured_at": c["deadline"] - ttl, "deadline": c["deadline"]}
        c["timer"] = asyncio.get_running_loop().call_later(ttl, lambda: self._end(c, "expired"))
        self.cards[cid] = c
        self._active(True)
        self._audit(c, "opened" if restricted else "sent", by=by)
        pending = {"site": site, "result": "pending", "until": until}
        self._remember(cid, {**pending, "display": "unconfirmed"} if restricted else pending)
        self.st.log("login_qr_card", id=cid, site=site, by=by)
        c["watch"] = asyncio.create_task(self._watch(c))
        if not restricted:
            self.host.push_notify("ask")
        try:
            await self.host._send_ready(lambda s: self.card_msg(c) if self._visible(c, s) and not c.get("attempted") else None)
        except OSError:
            if not restricted:
                raise
        finally:
            c.pop("issuing_source", None)
            if restricted and not c.get("delivered"):
                self._end(c, "not_delivered")
        if restricted and not c.get("delivered"):
            return {"result": "failed", "why": "not_delivered"}
        if restricted:
            self._audit(c, "sent", by=by)
            from . import card_reminder
            if (getattr(owner.session(), "special_receipt", False)
                    and card_reminder.channels(getattr(self.host, "preferences", {}))):
                self.host._bg(self._remind_unshown(c), "login_qr_reminder")
        tg = await self._telegram(c)
        res = {"result": "sent", "id": cid, "ttl": ttl, "site": site,
               "devices": 1 if restricted else len(self.host._approvers()), "telegram": tg}
        return {**res, "display": c["display"]} if restricted else res

    async def _host_login(self, site: str, t: dict, rec: dict, rt: dict) -> dict:
        url = t.get("login_url") or rec.get("check_url")
        rt = await asyncio.to_thread(browser.visible_runtime, self.st) or rt
        if rt.get("headless"):
            return {"result": "host_login_unavailable", "site": site,
                    "hint": "这台Agent J 主机没有屏幕：请在有屏幕的Agent J 主机上登录这个网站，或选支持扫码的网站 / no screen here"}
        res = await asyncio.to_thread(bs.open_url, self.st, url)
        if not res.get("ok"):
            return {"result": "host_login_unavailable", "site": site, "opened": False,
                    "hint": res.get("hint") or "登录页未打开，请检查 Agent J 浏览器。 / Could not open the sign-in page."}
        return {"result": "host_login", "site": site, "opened": True,
                "hint": "已在这台Agent J 主机的 Agent J 浏览器打开登录页：请主人在Agent J 主机前登录，然后运行 agentj browser check --site " + site
                        + " / opened the sign-in page on the Agent J host"}

    def _open_and_capture(self, rt: dict, site: str, t: dict, refresh=False, old=None) -> dict:
        """Capture a stable QR. The watcher keeps the CDP connection and the owner keeps the tab."""
        origins = [o for o in [*(t.get("origins") or []), *((t.get("qr") or {}).get("frame_origins") or [])]
                   if isinstance(o, str)]
        ego = rt.get("backend") == "ego-lite"
        if ego:
            from .browser_ego import EgoCDP
            cdp = EgoCDP(rt, qr_origins=t.get("origins") or [])
        else:
            cdp = CDP(rt["ws"])
        ok = False
        try:
            failure = "browser_unavailable"
            target = self.tabs.get(site)
            reused = bool(target and cdp.tab_alive(target))
            if not reused:
                target = cdp.new_tab(t["login_url"], background=bool(rt.get("headless")))
                self.tabs[site] = target
            session = cdp.attach(target)
            if ego:
                cdp.bind_login(session)
            failure = "page_not_ready"
            loader = None
            if refresh and reused:
                href, _ = cdp.location(session)
                signed_in = (bs.classify(href, t) == "in" and
                             not (t.get("out_dom") and present(cdp, session, t["out_dom"])))
                if not signed_in:
                    if old is not None and old["target"] == target:
                        old["navigated"] = True
                    navigation = cdp.call("Page.navigate", {"url": t["login_url"]}, session=session)
                    loader = navigation.get("loaderId")
                    if navigation.get("errorText") or navigation.get("isDownload") or not isinstance(loader, str) or not loader:
                        return {"state": "none", "reason": "page_not_ready"}
            end = time.monotonic() + QR_WAIT
            reason = "page_not_ready"
            misses, miss = 0, None      # crops of a located QR that failed, and why the last one did
            sels = t["qr"]["selectors"]
            crop = {"origins": origins}
            if site == CHANNELS:
                crop["root_origins"] = t["origins"]
            while time.monotonic() < (end + CAPTURE_GRACE if misses else end):
                failure = "page_not_ready"
                try:
                    href, ready = cdp.location(session)
                    page_state = bs.classify(href, t)
                    if page_state == "in" and not (t.get("out_dom") and present(cdp, session, t["out_dom"])):
                        ok = True
                        return {"state": "in", "cdp": cdp, "session": session, "target": target}
                    if loader:
                        current = cdp.call("Page.getFrameTree", session=session).get("frameTree", {}).get("frame", {}).get("loaderId")
                        if current != loader or ready != "complete":
                            time.sleep(0.2)
                            continue
                        loader = None
                    expected = ready == "complete" and (page_state in ("in", "out") or href == t["login_url"])
                    reason = "qr_not_found" if expected else "page_not_ready"
                    if ego and (not expected or not cdp.begin_qr(session)):
                        time.sleep(1.0)
                        continue
                    failure = None
                    try:
                        png = capture_qr(cdp, session, sels, **crop)
                    except QRFrameLoading:
                        reason = "page_not_ready"     # the embedded sign-in window has not finished loading
                        png = None
                    if not png:
                        if misses and time.monotonic() >= end:
                            break                     # the QR went away during a retry past the wait
                        time.sleep(1.0)
                        continue
                    time.sleep(SETTLE)
                    again = capture_qr(cdp, session, sels, **crop)
                    if again == png:
                        ok = True
                        return {"state": "qr", "png": png, "cdp": cdp, "session": session, "target": target}
                    miss = "capture_timeout"          # still changing (fade-in, spinner): not a stable code yet
                except QRBlank:
                    miss = "capture_blank"
                except QRFrameLoading:
                    miss = "capture_timeout"
                except CDPTimeout:
                    miss = failure or "capture_timeout"
                misses += 1
                if misses >= CAPTURE_TRIES:
                    return {"state": "none", "reason": miss}
                with contextlib.suppress(CDPError):  # the next crop needs a painted, front tab
                    cdp.call("Page.bringToFront", session=session, timeout=5)
                time.sleep(1.0)
            return {"state": "none", "reason": miss if misses else reason}
        except CDPTimeout:
            return {"state": "none", "reason": failure or "capture_timeout"}
        except CDPError:
            # An arbitrary protocol error during observation proves neither absence nor timeout.
            return {"state": "none", "reason": failure}
        finally:
            if not ok:
                cdp.close()

    def card_msg(self, c: dict) -> dict:
        msg = {"t": "login_qr", "id": c["id"], "n": c["nonce"], "site": c["site"], "title": c["title"],
               "img": base64.b64encode(bytes(c["img"])).decode(), "ttl": max(0, int(c["deadline"] - time.monotonic())),
               "bind": c["bind"], "tg": "none", "channel": ""}
        if c.get("source") == "cli":
            msg.update(source="cli", copy=login_cli.SITES[c["site"]]["copy"])
        return {**msg, "shown_ack": True} if c.get("restricted") else msg

    def open_msgs(self, s) -> list[dict]:
        # The initial dispatch is the only disclosure for WeChat Channels, including after reconnect.
        return [self.card_msg(c) for c in list(self.cards.values())
                if c["site"] != CHANNELS and not c.get("restricted")
                and (c.get("source") != "cli" or self._visible(c, s))]

    async def on_ready(self, s) -> None:
        for m in self.open_msgs(s):
            await self.host.send_app(s, m)

    # ---------------------------------------------------------- watching the login tab
    def _tab(self, c: dict) -> tuple[str, str | None]:
        """Read the login tab state and origin, which is safe to show without the path."""
        with c["lock"]:                         # the watcher and a phone's 「我扫好了」 share one connection
            rec = bs.load(self.st)["sites"].get(c["site"]) or {}
            rule = bs.templates().get(rec.get("template"))
            return self._tab_state(c["cdp"], c["session"], rule) if rule else ("gone", None)

    @staticmethod
    def _tab_state(cdp, session, rule: dict) -> tuple[str, str | None]:
        try:
            href, ready = cdp.location(session)
            state = bs.login_state(href, rule)
            if state in ("in", "landing"):
                if ready != "complete":
                    state = "none"
                elif rule.get("out_dom") and present(cdp, session, rule["out_dom"]):
                    state = "out"
            return state, bs._origin(href) if href else None
        except (CDPError, ValueError):
            return "gone", None

    async def _watch(self, c: dict) -> None:
        try:
            while c["id"] in self.cards:
                await asyncio.sleep(POLL)
                if c["id"] not in self.cards:
                    return
                if not self._profile_live(c):
                    self._end(c, "gone")
                    return
                try:
                    state, _ = await asyncio.to_thread(self._tab, c)
                except CDPError:
                    continue
                if state == "landing":           # #470: a landing page only triggers the trusted check, with a back-off
                    if time.monotonic() - c.get("landing_at", -LANDING_EVERY) < LANDING_EVERY:
                        continue
                    c["landing_at"] = time.monotonic()
                if state in ("in", "landing"):
                    if await self._success(c):
                        return
                else:
                    c.pop("checking", None)
        except asyncio.CancelledError:
            pass

    async def _success(self, c: dict) -> bool:
        """The login tab looks signed in: the trusted check (fresh tab, stable URL, sign-in form cross-check) decides."""
        return await self._confirm(c) == "logged_in"

    @staticmethod
    def _runtime_id(rt: dict) -> tuple:
        return (rt.get("backend"), rt.get("runtime_id"), rt.get("ws"), rt.get("pid"), rt.get("starttime"),
                rt.get("adopted", False))

    def _source_state(self, cdp, session, runtime_id, rule: dict) -> str:
        if not browser.settings(self.st)["enabled"]:
            return "gone"
        rt = browser.runtime(self.st)
        if not rt or self._runtime_id(rt) != runtime_id:
            return "gone"
        return self._tab_state(cdp, session, rule)[0]

    def _live(self, c: dict) -> bool:
        return self.cards.get(c["id"]) is c and time.monotonic() < c["deadline"]

    def _confirmable(self, c: dict, revision: int) -> bool:
        return self._live(c) and not c.get("refreshing") and c["revision"] == revision

    def _bound_probe(self, site, source, runtime_id, current) -> str:
        with source["lock"]:
            def source_state(rule):
                if not current():
                    return "gone"
                state = self._source_state(source["cdp"], source["session"], runtime_id, rule)
                return state if current() else "gone"
            return bs.check_login(self.st, site, source["cdp"], source_state)

    async def _confirm(self, c: dict) -> str | None:
        """Serialize the watcher and phone checks. Only a live card can consume an observation."""
        revision = c["revision"]
        async with c["confirm_lock"]:
            if not self._confirmable(c, revision):
                return None
            if c.get("navigated"):
                return "unavailable"
            await self._checking(c)
            if not self._confirmable(c, revision):
                return None
            status = await asyncio.to_thread(self._bound_probe, c["site"], c, c["runtime"],
                                             lambda: self._confirmable(c, revision))
            if not self._confirmable(c, revision):
                return None
            if status != "logged_in":
                return status
        self._end(c, "done")
        lang = getattr(self.host, "lang", "zh")
        hm = time.strftime("%H:%M")
        note = (f"「{c['title']}」已登录 {hm}（体检确认：{status}）" if lang != "en"
                else f"{c['title']} signed in at {hm} (check: {status})")
        with contextlib.suppress(Exception):
            self.host.hist_add({"k": "sys", "text": ""}, note, "done")
        return status

    async def _checking(self, c):
        owner = c.get("owner")
        if c.get("checking") or not isinstance(owner, RequestPhone):
            return
        async with self.host.send_lock:
            phone = owner.session()
            if self._visible(c, phone) and c.get("delivered"):
                c["checking"] = True
                with contextlib.suppress(OSError):
                    await self.host.send_app(phone, {"t": "login_qr_state", "id": c["id"], "state": "checking"}, _already_locked=True)

    async def _shown(self, s, obj):
        async with self.host.send_lock:
            cid = obj.get("id")
            c = self.cards.get(cid) if isinstance(cid, str) and _ID.fullmatch(cid) else None
            if (not c or not c.get("delivered") or c.get("display") != "unconfirmed"
                    or c.get("chat_epoch") != str(self.host.hist.epoch) or self.host.stopped()
                    or obj.get("n") != c["nonce"] or not self._visible(c, s)):
                return
            c["display"] = "shown"
            self._audit(c, "shown")
            self._remember(cid, {"display": "shown"})

    # ---------------------------------------------------------- the phone answers
    async def on_phone(self, s, obj: dict) -> None:
        t = obj.get("t")
        if not self.st.sign_key(s.device):            # only an approved device (same rule as the other cards)
            self.st.log("login_qr_refused", device=s.device, reason="no_key")
            return
        if t == "login_qr_tg":                         # old phones may still send a retired setting
            return
        if t == "login_qr_shown":
            return await self._shown(s, obj)
        if t == "login_qr_refresh":
            site = obj.get("site")
            if login_cli.spec(site):
                return
            sites = bs.load(self.st)["sites"]
            if not isinstance(site, str) or site not in sites:
                return
            cid = obj.get("id", "")
            if cid != "" and not (isinstance(cid, str) and _ID.fullmatch(cid)
                                  and self.result({"id": cid}).get("site") == site):
                return await self.host.send_app(s, {"t": "login_qr_err", "id": "", "why": "gone"})
            owner = None
            if site == CHANNELS or sites[site].get("template") == CHANNELS:
                c = self.cards.get(cid)
                if not c or c["site"] != site or not self._visible(c, s):
                    last = self.last_recipient.get(site)
                    if cid and not (last and last[0] == cid and self._session_matches(s, last[1])):
                        return await self.host.send_app(s, {"t": "login_qr_err", "id": "", "why": "gone"})
                    frame = _error_frame(site, "refresh", {"result": "gone"}, cid)
                    if last and cid == last[0]:
                        return await self._send_error(s, frame, last[1])
                    return await self.host.send_app(s, frame)
                owner = c["owner"]
            res = await self.request({"site": site, "refresh": True}, by=s.device, owner=owner)
            if res.get("result") != "sent":
                frame = _error_frame(site, "refresh", res, cid)
                if owner is not None:
                    return await self._send_error(s, frame, owner)
                await self.host.send_app(s, frame)
            return
        cid = obj.get("id")
        c = self.cards.get(cid) if isinstance(cid, str) and _ID.fullmatch(cid) else None
        if c is None or not self._visible(c, s) or obj.get("n") != c["nonce"]:
            return await self.host.send_app(s, {"t": "login_qr_err", "id": cid if c is not None and self._visible(c, s) else "", "why": "gone"})
        if t == "login_qr_cancel":
            return self._end(c, "cancelled", device=s.device)
        if t == "login_qr_check":
            return await self._check_tap(s, c)

    async def _check_tap(self, s, c: dict) -> None:
        """A scan tap runs the trusted check and explains any remaining wait."""
        if c.get("source") == "cli":
            self._end(c, "scanned", device=s.device)
            return
        if not self._live(c):
            return
        state, origin = await asyncio.to_thread(self._tab, c)
        status = await self._confirm(c)
        if status in (None, "logged_in") or not self._live(c):
            return
        if state == "gone" or status == "unavailable":
            why = "browser"
        elif status == "auth_required":
            why = "other_browser" if state == "out" else "signed_out"
        else:
            why = "landing_unknown"
        lang = getattr(self.host, "lang", "zh")
        text = WHY_TEXT[why][1 if lang == "en" else 0].format(title=c["title"], site=urlsplit_host(origin) or "?")
        self._audit(c, "check_waiting", why=why)
        c.pop("checking", None)
        self.st.log("login_qr_waiting", id=c["id"], site=c["site"], why=why, tab=state, status=status)
        with contextlib.suppress(Exception):
            self.host.hist_add({"k": "sys", "text": ""}, text, "done")
        await self.host.send_app(s, {"t": "login_qr_state", "id": c["id"], "state": "waiting", "why": why})

    async def _remind_unshown(self, c):
        """Only the original live login card can trigger a payload-free reminder."""
        from . import card_reminder

        def pending():
            return (self._live(c) and c.get("delivered") and c.get("display") == "unconfirmed"
                    and not self.host.stopped() and not c.get("refreshing") and not c.get("checking")
                    and c["chat_epoch"] == str(self.host.hist.epoch) and self._profile_live(c)
                    and c["owner"].still_paired(self.host))

        await asyncio.sleep(10)
        if pending():
            await card_reminder.deliver(self.host, c["id"], pending, login=True)

    # ---------------------------------------------------------- 0311: stdin sign-in challenges
    def _cli_failed(self, site: str, reason: str) -> dict:
        self.st.log("login_qr_failed", site=site, reason=reason)
        return {"result": "failed", "reason": reason}

    def _cli_busy(self, site: str) -> bool:
        return (site in self.opening or len(self.cards) >= MAX_OPEN
                or any(c.get("source") == "cli" or c["site"] == site for c in self.cards.values()))

    async def _cli_request(self, site: str, raw, peer) -> dict:
        from . import automation_grant

        host, requests = self.host, self.cli_requests
        if host.stopped():
            return {"result": "failed", "reason": "stopped"}
        _, task = await asyncio.to_thread(automation_grant.owner_facts, host, peer)
        if not automation_grant.owner_ingress(host, task=task):
            return {"result": "failed", "reason": "not_owner_turn"}
        now = time.monotonic()
        if not requests.take_slot(now):
            return {"result": "failed", "reason": "rate_limited"}
        if self._cli_busy(site):
            return {"result": "failed", "reason": "busy"}
        if not any(self._cli_approver(s) for s in host.sessions.values()):
            return self._cli_failed(site, "remote_too_old")
        issued_at = _dt.datetime.now(_dt.timezone.utc)
        try:
            url, expiry, seen = requests.accept(raw, now, issued_at)
        except login_cli.ChallengeError as exc:
            return self._cli_failed(site, str(exc))
        deadline = min(now + TTL_MAX, expiry)
        try:
            png = login_cli.render(url)  # bounded input, in memory
        except Exception:
            return self._cli_failed(site, "render_failed")
        if time.monotonic() >= deadline:
            return self._cli_failed(site, "bad_expiry")
        cid, nonce = secrets.token_hex(16), secrets.token_hex(16)
        until = int(issued_at.timestamp() + (deadline - now))
        title = login_cli.SITES[site]["title"][bs._lang(self.st)]
        c = {"id": cid, "site": site, "title": title, "img": bytearray(png), "nonce": nonce,
             "deadline": deadline, "until": until, "source": "cli", "challenge": seen,
             "bind": bind_digest(self.host.channel, site, cid, nonce, until)}
        browser.ensure_dir(self.st)
        self._audit(c, "sent", by="agent")
        self._remember(cid, {"site": site, "result": "pending", "until": until})
        c["timer"] = asyncio.get_running_loop().call_at(deadline, self._end, c, "expired")
        self.cards[cid] = c
        self.st.log("login_qr_card", id=cid, site=site, by="agent")
        self.host.push_notify("ask")
        await self.host._send_ready(lambda s: self.card_msg(c) if self._visible(c, s) else None)
        tg = await self._telegram(c) if self._live(c) else "none"
        return {"result": "sent", "id": cid, "ttl": max(0, int(deadline - time.monotonic())),
                "site": site, "telegram": tg}

    # ---------------------------------------------------------- Telegram text reminder
    async def _telegram(self, c: dict) -> str:
        if c.get("restricted") or c["site"] == CHANNELS or not self._profile_live(c):
            return "none"
        from . import telegram
        cfg = telegram.configuration(self.st)
        if not cfg or not (self.host.telegram and self.host.telegram.enabled()):
            return "none"
        secs = max(0, int(c["deadline"] - time.monotonic()))
        zh = getattr(self.host, "lang", "zh") != "en"
        text = (f"「{c['title']}」需要登录：请打开已配对的 Agent J 手机网页扫码（{secs} 秒内有效）。" if zh else
                f"{c['title']} needs a sign-in: open your paired Agent J phone page to scan ({secs} s).")
        try:
            await asyncio.to_thread(telegram.api, cfg, "sendMessage", {"chat_id": cfg["owner_id"], "text": text})
            self._audit(c, "telegram_text")
            return "text"
        except ValueError:
            self._audit(c, "telegram_failed")
            return "failed"

    # ---------------------------------------------------------- the end of a card
    def _end(self, c: dict, result: str, device: str | None = None) -> None:
        if self.cards.pop(c["id"], None) is None:
            return
        for k in ("timer", "watch"):
            with contextlib.suppress(Exception):
                c[k].cancel()
        c["img"][:] = b"\0" * len(c["img"])
        c["img"] = bytearray()
        if c.get("source") == "cli":
            c["challenge"].outcome = result
        else:
            # A cancelled asyncio.to_thread may still be probing. Close only after its CDP calls finish.
            def close_connection():
                with c["lock"]:
                    try:
                        c["cdp"].detach(c["session"])
                    finally:
                        c["cdp"].close()
            bg.spawn(asyncio.to_thread(close_connection), "login_cdp_close", bg.host_log(self.host))
            self._active(False)
        self._audit(c, result, device=device)
        self._remember(c["id"], {"site": c["site"], "result": result, "until": None})
        self.st.log("login_qr_done", id=c["id"], site=c["site"], result=result)
        done = {"t": "login_qr_done", "id": c["id"], "site": c["site"], "result": result}
        def done_for(s):
            if c.get("source") == "cli":
                return done if self._cli_approver(s) else None
            if not (c.get("restricted") or c["site"] == CHANNELS) or self._session_matches(s, c.get("owner")):
                return done
        with contextlib.suppress(RuntimeError):
            bg.spawn(self.host._send_ready(done_for), "login_qr_done", bg.host_log(self.host))

    def end_all(self, result: str) -> None:
        self.opening.clear()
        for c in list(self.cards.values()):
            self._end(c, result)

    def result(self, req: dict) -> dict:
        cid = req.get("id")
        d = browser._read_json(self._results_path()) or {}
        if not isinstance(cid, str) or cid not in d:
            return {"result": "unknown"}
        out = dict(d[cid])
        if out.get("result") == "pending" and out.get("until"):
            out["secs"] = max(0, out["until"] - int(time.time()))
        return out


# ---------------------------------------------------------------- the daily check (serve job)
async def daily_loop(host, every: float = 60.0) -> None:
    """Check sites daily. Notify once on sign-out outside quiet hours."""
    st = host.st
    reported = {}
    while True:
        await asyncio.sleep(every)
        with contextlib.suppress(Exception):
            now = _dt.datetime.now().astimezone()
            if not browser.settings(st)["enabled"] or not bs.load(st)["sites"] or not bs.daily_due(st, now):
                continue
            rt, blocked = await asyncio.to_thread(bs.connection, st)
            res = await asyncio.to_thread(bs.check, st, None, False, "daily") if rt else {}
            if rt and rt.get("backend") == "ego-lite" and not res.get("ok"):
                blocked = res.get("reason", "check_failed")
            if blocked and reported.get(blocked) != now.date():
                st.log("browser_daily_blocked", reason=blocked)
                reported[blocked] = now.date()
            if not rt or blocked:
                continue
            bs.daily_done(st, now)
            lost = [c for c in res.get("changed", []) if c["to"] == "auth_required"]
            if lost and not quiet():
                await notify_lost(host, lost)
            await warn_expiry(host)


async def warn_expiry(host, now: float | None = None) -> None:
    """One notice per login per cookie expiry, at most WARN_DAYS ahead; quiet hours postpone it."""
    now = now or time.time()
    if quiet(_dt.datetime.fromtimestamp(now)):
        return
    due = await asyncio.to_thread(_expiry_due, host.st, now)
    if not due:
        return
    zh = getattr(host, "lang", "zh") != "en"
    parts = []
    for title, e in due:
        left, day = -int((now - e) // 86400), _dt.datetime.fromtimestamp(e).strftime("%m-%d")
        parts.append((f"「{title}」" + (f"已过期（{day}）" if left <= 0 else f"约 {left} 天后过期（{day}）")) if zh else
                     f"{title} " + (f"expired ({day})" if left <= 0 else f"expires in {left} day{'s' * (left > 1)} ({day})"))
    await _tell(host, "登录快到期：" + "；".join(parts) + "。过期后后台发布会停，出门前方便时告诉我，我带你重新登录。" if zh else
                "Sign-in expiring: " + "; ".join(parts) + ". Background publishing stops after that; tell me before you head "
                "out and I will walk you through signing in again.")


def _expiry_due(st, now: float) -> list:
    ends = bs.expiry(st)
    if not ends:
        return []
    path = browser.bdir(st) / "expiry.json"
    told = browser._read_json(path)
    told = told if isinstance(told, dict) else {}
    rows = {r["site"]: r for r in bs.summary(st)}
    due = {s: e for s, e in ends.items() if e - now <= WARN_DAYS * 86400 and told.get(s) != e
           and s in rows and rows[s]["status"] != "auth_required"}
    if due:
        browser._write_json(st, path, {**told, **due})
        st.log("browser_expiry", sites=sorted(due))
    return [(rows[s]["title"], e) for s, e in sorted(due.items())]


async def notify_lost(host, lost: list[dict]) -> None:
    st = host.st
    titles = {x["site"]: x["title"] for x in bs.summary(st)}
    names = "、".join(titles.get(c["site"], c["site"]) for c in lost)
    zh = getattr(host, "lang", "zh") != "en"
    text = (f"每日登录体检：{names} 需要重新登录。方便时对我说「早上好」，我带你扫码或在Agent J 主机上登录。" if zh else
            f"Daily sign-in check: {names} needs a fresh sign-in. Say “good morning” when convenient and I will walk you through it.")
    await _tell(host, text)


async def _tell(host, text: str) -> None:
    st = host.st
    with contextlib.suppress(Exception):
        host.agent_notice(text)
    from . import telegram
    cfg = telegram.configuration(st)
    if cfg and host.telegram and host.telegram.enabled():
        with contextlib.suppress(ValueError):
            await asyncio.to_thread(telegram.api, cfg, "sendMessage", {"chat_id": cfg["owner_id"], "text": text})
