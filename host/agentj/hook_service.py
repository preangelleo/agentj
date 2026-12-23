"""P366 webhooks inside `agentj serve` (AGENTJ-HOOKS-SPEC §2 – §8): the relay socket, `<state>/agentperm/hooks.sock` for
`agentj hook …` (also from inside the fence), the delivery pipeline and the phone's 「Webhook」 list. Policy lives in hooks.py.

Pipeline for one public request (fixed order; the first failure answers the sender and ends it):
  hook known & live (else 404 / 410) → enabled and not stopped (423) → source IP (403) → end-to-end hooks: open the sealed
  body (400) → signature + replay (401) → dedupe
  (200 duplicate) → per-hook minute (429) → seat day quota (429) → written to disk → `once` used up → delivered to its target
  (main · owner · wait · order:<id> · bot:<id>) AND the main Agent's triage notice (ordinary notices: ≤ 3 a minute per hook, then one
  merged notice) → 200.
A hook's wake rule (`hooks.wake_skip`) is read only after the signature, replay and duplicate checks: it can never let an
unverified request in, and an unverified body never decides anything. A delivery it skips takes the same limits and is written
to disk as `skipped`, but does not use up a `once` hook, start the main Agent, or reach any target, the digest or the phone.
The relay socket is opened only while at least one hook is live (no extra relay connection for hosts that never use hooks).
It authenticates with the friends seat certificate (§17.3; `PeerService._cert`) under its own signature prefix.
"""
from __future__ import annotations

import argparse
import asyncio
import collections
import contextlib
import contextvars
import hashlib
import json
import os
import pathlib
import re
import secrets
import shutil
import socket
import struct
import sys
import time

from . import event_inbox, hooks, privacy, provenance, relaydiag, wire

SOCK_NAME = "hooks.sock"
ENV = "AGENTJ_HOOKS_SOCK"
TOOL = "AgentJHook"                 # the resident hook's approval card (approval_level.HOST_CARDS: never auto-allowed)
REQ_MAX = 256 * 1024
WAIT_MAX = 86400
WAITERS_MAX = 8                     # concurrent `agentj hook wait` per hook
MERGE = 3                           # triage notices per hook per minute before they merge
WAKE_WAIT = 20
RECONNECT = (1.0, 60.0)
SAVE_RETRY = 20                     # s between tries to save a revocation the disk refused
DASHED_ID = re.compile(r"-[A-Za-z0-9_-]{7,21}")     # an id, or at least its first 8 characters (what `list` prints)
SECRET_DIR = "~/.local/share/agentj-hooks"
OWNER_TOOL = "agentj hook owner-channel"
PROOF_KEYS = ("rid", "device", "sig", "fa", "summary", "kind", "channel", "approval_v", "envelope")
_PEER = contextvars.ContextVar("agentj_hook_peer", default=None)     # hooks.sock kernel peer pid (on_client)
_PEER_FD = contextvars.ContextVar("agentj_hook_peer_fd", default=None)   # its SO_PEERPIDFD (Linux), closed with the connection


class OrderSink:
    """Hook deliveries for a Harness order (P359 `core/orders.py`). Without P359 in this build every call answers "no such
    order" (tests pass a stand-in). With it: an order is live while not terminal; `grants.hooks` in order.json is what its
    parent allowed ({"max": n, "life": [...], "ttl_max": s}); a delivery is one inbox message read at the next step."""

    def __init__(self, st_root=None):
        self.st_root = st_root

    def _orders(self):
        try:
            from .core import orders
            return orders
        except ImportError:
            return None

    def _get(self, oid: str):
        o = self._orders()
        if o is None:
            return None
        try:
            return o.get(oid, self.st_root)
        except Exception:  # noqa: BLE001 — bad id / no such order
            return None

    def live(self, oid: str) -> bool:
        o = self._get(oid)
        return o is not None and o.state() not in ("done", "failed", "stopped", "budget")

    def grant(self, oid: str) -> dict | None:
        o = self._get(oid)
        if o is None or not self.live(oid):
            return None
        g = ((o.meta.get("grants") or {}) if isinstance(o.meta.get("grants"), dict) else {}).get("hooks")
        return g if isinstance(g, dict) else None

    def deliver(self, oid: str, text: str, hook: str, delivery: str) -> bool:
        o = self._get(oid)
        if o is None or not self.live(oid):
            return False
        try:
            o.send(text)
            o.event("hook_delivered", hook=hook[:8], delivery=delivery)
            return True
        except Exception:  # noqa: BLE001
            return False


class HookService:
    def __init__(self, host, store: hooks.Store | None = None, orders: OrderSink | None = None, clock=time.time):
        self.host, self.st, self.clock = host, host.st, clock
        self.store = store or hooks.Store(self.st.root, clock=clock)
        with contextlib.suppress(AttributeError):
            self.store.on_end = self._grants_gone   # 0304 A3 F8: an ended / revoked hook takes its send grants with it
        from .external_mcp import Service
        self.mcp = Service(self)
        self.orders = orders or OrderSink(self.st.root)
        self._wake_task = None
        self.queues: dict[str, collections.deque] = {}           # hook id → deliveries waiting for `agentj hook wait`
        self.waiters: dict[str, list[asyncio.Future]] = {}
        self.minute: dict[str, collections.deque] = {}           # hook id → accepted times (per-hook minute limit)
        self.digest_pending: set[tuple[str, str]] = set()
        self.notes: dict[str, dict] = {}                         # hook id → triage notice merge state
        self.ws = None
        self.up = False
        self.last_down: dict | None = None
        self.net_task: asyncio.Task | None = None
        self.server = None
        self.cards: set[asyncio.Task] = set()
        self.widening: set[str] = set()                           # resident hooks with a widening card open
        self.held: collections.deque = collections.deque(maxlen=hooks.HOOKS_MAX)   # (hook id, new secret) not in force yet
        self.asked: collections.deque = collections.deque(maxlen=hooks.HOOKS_MAX)  # (id, secret, request) of hooks not made yet
        self._late: asyncio.Task | None = None                    # saves a revocation the disk refused
        self._ledger: tuple = (None, {})
        provenance.HOOK_LIVE = self.owner_live

    # ------------------------------------------------------------ helpers
    @property
    def lang(self) -> str:
        return "en" if str(getattr(self.host, "lang", "zh") or "").lower().startswith("en") else "zh"

    def log(self, ev: str, **kw) -> None:
        with contextlib.suppress(Exception):
            self.st.log(ev, **kw)

    def _grants_gone(self, hid: str) -> None:
        from . import automation_grant
        with contextlib.suppress(Exception):
            automation_grant.target_gone(self.st, "hook", hid)
        if hid in self.store.unsaved:
            self._save_later()

    def hb(self) -> str | None:
        k = self._keys()
        return hooks.hookbox_of(k.mbox) if k else None

    def _keys(self):
        from .peer import PeerKeys
        try:
            return PeerKeys.load_or_create(self.st)
        except Exception:  # noqa: BLE001
            return None

    def url(self, h: dict, token: str | None = None) -> str:
        return hooks.url_of(self.hb() or "<hb>", h, token)

    def ids_text(self) -> str:
        """The live (active) hook ids for the relay: an unknown id is answered 404 at the edge without using the box's
        window (review M4). The ids are in the public URLs anyway; nothing else about a hook is sent."""
        return json.dumps({"t": "ids", "h": [h["id"] for h in self.store.live() if h["state"] == "active"][:32],
                           "mcp": self.mcp.ids()},
                          separators=(",", ":"))

    def changed(self) -> None:
        if self.ws is not None and self.up:
            ws, text = self.ws, self.ids_text()
            t = asyncio.ensure_future(ws.send(text))
            self.cards.add(t)
            t.add_done_callback(lambda f: (self.cards.discard(f), f.cancelled() or f.exception()))
        with contextlib.suppress(Exception):
            self.host.peer_broadcast({"t": "hook_changed"})   # every ready p33 phone re-reads its 「Webhook」 list

    # ------------------------------------------------------------ start / stop
    async def start(self) -> None:
        try:
            await asyncio.to_thread(self.store.prune)
        except OSError:
            if not self.store.unsaved:
                raise
            self._save_later()                   # still no room for a revocation: stay up, refuse it, save it when there is
        st = self.st
        st.perm_dir.mkdir(mode=0o700, exist_ok=True)
        path = st.perm_dir / SOCK_NAME
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
        old = os.umask(0o077)
        try:
            self.server = await asyncio.start_unix_server(self.on_client, path=str(path), limit=REQ_MAX)
        finally:
            os.umask(old)
        os.chmod(path, 0o600)
        os.environ[ENV] = str(path)
        self.ensure_net()

    async def stop(self) -> None:
        for fut in [f for fs in self.waiters.values() for f in fs]:
            if not fut.done():
                fut.set_result({"ok": False, "why": "stopped"})
        if self.net_task:
            self.net_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self.net_task
        if self._late:
            self._late.cancel()
        if self.store.unsaved:
            with contextlib.suppress(OSError):
                self.store.save()
        if self.server:
            self.server.close()

    def _save_later(self) -> None:
        """A revocation is not on disk: keep trying (any other hook change that is saved completes it too)."""
        async def go():
            while self.store.unsaved:
                await asyncio.sleep(SAVE_RETRY)
                with contextlib.suppress(OSError):
                    if self.store.unsaved:
                        self.store.save()
            self.log("hook_revoke_saved")
            self.changed()
        if self._late is None or self._late.done():
            self._late = asyncio.ensure_future(go())

    def estop(self, on: bool) -> None:
        if on:
            for hid, fs in self.waiters.items():
                for f in fs:
                    if not f.done():
                        f.set_result({"ok": False, "why": "stopped"})

    def ensure_net(self) -> None:
        """Connect while a hook is live; drop the socket when none is."""
        want = bool(self.store.live())
        if want and (self.net_task is None or self.net_task.done()):
            self.net_task = asyncio.ensure_future(self.run_net())
        elif not want and self.net_task is not None and not self.net_task.done():
            self.net_task.cancel()

    # ------------------------------------------------------------ the relay socket (AGENTJ-HOOKS-SPEC §2)
    async def _cert(self) -> str | None:
        peers = getattr(self.host, "peers", None)
        if peers is None or not hasattr(peers, "_cert"):
            return None
        return await peers._cert()

    async def run_net(self) -> None:
        from websockets.asyncio.client import connect
        keys = self._keys()
        relay = (self.host.cfg.get("relay") or "").rstrip("/")
        if keys is None or not relay:
            return
        url = f"{relay}/v1/hook/{keys.mbox}"
        backoff = RECONNECT[0]
        while True:
            cert = None
            with contextlib.suppress(Exception):
                cert = await self._cert()
            if cert:
                phase = "connect"
                try:
                    async with connect(url, max_size=2 ** 18, ping_interval=20, ping_timeout=20, open_timeout=15) as ws:
                        phase = "auth"
                        ch = json.loads(await asyncio.wait_for(ws.recv(), 10))
                        n = ch.get("n") if isinstance(ch, dict) and ch.get("t") == "challenge" else None
                        await ws.send(auth_text(keys, n, cert))
                        ok = json.loads(await asyncio.wait_for(ws.recv(), 10))
                        if not isinstance(ok, dict) or ok.get("t") != "ok":
                            raise ValueError("relay refused auth")
                        phase = "up"
                        await ws.send(self.ids_text())
                        self.ws, self.up, self.last_down, backoff = ws, True, None, RECONNECT[0]
                        self.log("hook_net_up")
                        async for m in ws:
                            if isinstance(m, bytes) and len(m) >= 9 and m[0] == 0x41:
                                t = asyncio.ensure_future(self._frame(ws, m))
                                self.cards.add(t)          # keep a reference until it answers
                                t.add_done_callback(self.cards.discard)
                            elif isinstance(m, str) and len(m) <= 512:
                                with contextlib.suppress(ValueError, TypeError):
                                    self.edge_refusal(json.loads(m))

                except asyncio.CancelledError:
                    raise
                except Exception as e:  # noqa: BLE001 — network / refusal / replaced → back off and retry
                    d = relaydiag.classify(e, phase)
                    self.log("hook_net_down", phase=phase, code=d["code"], why=d["why"])
                    if phase != "up":
                        self.last_down = d
                finally:
                    self.ws, self.up = None, False
            else:
                self.last_down = {"phase": "seat", "why": "seat", "code": None, "http": None, "kind": "no_cert"}
            await asyncio.sleep(backoff if cert else 3600)
            backoff = min(backoff * 2, RECONNECT[1])

    def edge_refusal(self, event: dict) -> None:
        """Relay telemetry is untrusted. Only an existing local id may acquire a log row."""
        if not isinstance(event, dict) or event.get("t") != "refused":
            return
        hid, status, reason = event.get("h"), event.get("s"), event.get("r")
        if type(status) is not int or status not in (403, 404, 405, 408, 413, 429, 503):
            return
        if reason not in ("not_found", "method", "slow", "too_big", "rate", "offline", "ip"):
            return
        self.store.put_refusal(hid, event.get("m"), status, reason)

    async def _frame(self, ws, m: bytes) -> None:
        rid, n = struct.unpack(">II", m[1:9])
        try:
            meta = json.loads(m[9:9 + n])
            body = m[9 + n:]
            if isinstance(meta, dict):        # set by this host only (forward / after opening a sealed body), never by the relay
                meta.pop("local", None)
                meta.pop("sealed", None)
            status, obj = await self.handle(meta if isinstance(meta, dict) else {}, body)
        except Exception as e:  # noqa: BLE001 — a bug never takes the socket down; the sender retries
            self.log("hook_error", err=type(e).__name__)
            status, obj = 500, {"error": "host"}
        raw = json.dumps(obj, separators=(",", ":")).encode()[:512]
        with contextlib.suppress(Exception):
            await ws.send(b"\x42" + struct.pack(">IH", rid, status) + raw)

    # ------------------------------------------------------------ one public request
    async def handle(self, meta: dict, body: bytes, test: bool = False, peer=None) -> tuple[int, dict]:
        hid = meta.get("h")
        if isinstance(hid, str) and self.mcp.get(hid):
            return await self.mcp.handle(meta, body)
        h = self.store.get(hid) if isinstance(hid, str) and hooks.ID_RE.fullmatch(hid) else None
        if h is None or h["state"] == "pending":
            return 404, {"error": "not_found"}
        def refused(why, status):
            with contextlib.suppress(OSError):          # no room for the record: the answer is the same
                self.store.put_refusal(hid, meta.get("m"), status, why)
            return status, {"error": why}
        if h["state"] != "active":
            return refused("gone", 410)
        if not h.get("enabled", True):
            self.store.put_refusal(hid, meta.get("m"), 423, "paused")
            return 423, {"error": "paused", "retry": 300}
        if self.host.stopped():
            self.store.put_refusal(hid, meta.get("m"), 423, "stopped")
            return 423, {"error": "stopped", "retry": 300}
        if len(body) > hooks.BODY_MAX:
            return refused("too_big", 413)
        if not hooks.ip_ok(str(meta.get("ip") or ""), h.get("ip_allow") or []):
            self.store.log_refusal(h, "ip", meta.get("m"), 403)
            self.log("hook_refused", hook=hid[:8], reason="ip")
            return 403, {"error": "ip"}
        sealed, kid = hooks.seal_header(meta)
        if sealed or h.get("e2e"):
            # an end-to-end hook takes only sealed bodies from the public entry (a plain one already crossed the relay in the
            # clear: refusing it tells the sender at once); `forward` is local and may stay plain
            why = ""
            if not sealed:
                why = "" if meta.get("local") else "plain"
            elif not h.get("e2e") or kid == "?":
                why = "seal"
            else:
                plain = await asyncio.to_thread(hooks.unseal, self.store.seal_keys(hid), hid, body, kid)
                if plain is None:
                    why = "seal"
                else:
                    body, meta = plain, {**meta, "sealed": True}
            if why:
                self.store.log_refusal(h, why, meta.get("m"), 400)
                self.log("hook_refused", hook=hid[:8], reason=why)
                self._fail_warn(h)
                return 400, {"error": "sealed_required" if why == "plain" else "seal"}
        ok, why, keys = hooks.verify(h, self.store.keys(hid), meta, body, self.clock())
        if not ok:
            self.store.log_refusal(h, why, meta.get("m"), 405 if why == "method" else 401)
            self.log("hook_refused", hook=hid[:8], reason=why)
            self._fail_warn(h)
            return (405, {"error": "method"}) if why == "method" else (401, {"error": why})
        owner = None
        if not test and meta.get("local") and peer is not None and self.owner_name(h) and await asyncio.to_thread(peer):
            owner = provenance.hook_owner(hid, h["name"], h["owner"]["binding"])
        if self.store.seen_any(hid, keys):
            self.log("hook_duplicate", hook=hid[:8])
            return 200, {"ok": True, "duplicate": True}
        delivery_keys = {(hid, key) for key in keys}
        if not self.digest_pending.isdisjoint(delivery_keys):
            return 503, {"error": "digest_pending", "retry": 5}
        q = self.minute.setdefault(hid, collections.deque())
        now = self.clock()
        while q and now - q[0] >= 60:
            q.popleft()
        if len(q) >= hooks.PER_MIN:
            self.store.put_refusal(hid, meta.get("m"), 429, "rate")
            return 429, {"error": "rate", "retry": 60}
        skip = hooks.wake_skip(h, body)
        routine = skip is None and owner is None and not test and h["target"] in ("main", "owner", "wait") and self._routine(h, body)
        if h["target"] == "main" and not test and not routine and skip is None:
            if meta.get("local"):
                if not await self.main_up():
                    self.log("hook_main_down", hook=hid[:8])
                    return 503, {"error": "main_agent_unavailable", "retry": 300}
            elif callable(getattr(self.host.agent, "wake", None)) and not self.host.agent.readiness().get("ready"):
                self._wake_keep = asyncio.ensure_future(self.main_up())
        if not test and not self.store.take_day(hid):
            self.store.put_refusal(hid, meta.get("m"), 429, "quota")
            self.log("hook_refused", hook=hid[:8], reason="quota")
            return 429, {"error": "quota", "retry": 3600}
        q.append(now)
        if routine:
            quota_day = self.store.doc["usage"]["day"]
            self.digest_pending.update(delivery_keys)
        else:
            self.store.remember(hid, keys)
        once = h["life"] == "once" and not test and skip is None      # a skipped progress event must not end the hook
        if once:
            h["state"] = "used"
        delivery_hook = h.copy()       # Keep the routing decision consistent across the disk write.
        try:
            rec = await asyncio.to_thread(self.store.put_delivery, hid, meta, body, hooks.SKIPPED if skip else "ok",
                                          delivery_hook, **({"skip": skip} if skip else {}))
            if routine:
                # Publish neither dedupe key until the quiet delivery has a queue row.
                await self.deliver(delivery_hook, rec, test)
                self.store.remember(hid, keys)
        except event_inbox.DigestQueueError:
            if once:
                h["state"] = "active"
            self.store.refund_day(hid, quota_day)
            return 503, {"error": "digest_unavailable", "retry": 60}
        except (Exception, asyncio.CancelledError):
            if once:
                h["state"] = "active"
            raise
        finally:
            if routine:
                self.digest_pending.difference_update(delivery_keys)
        h["last"] = {"at": round(now), "result": hooks.SKIPPED if skip else "ok"}
        h["count"] = int(h.get("count") or 0) + 1
        if once:
            self.store.end(h, "used")
            self.ensure_net()
        else:
            self.store.save()
        self.log("hook_skipped" if skip else "hook_in", hook=hid[:8], bytes=len(body), target=h["target"].split(":")[0])
        if skip:
            self.changed()
            return 200, {"ok": True, "skipped": True}
        if not routine:
            await self.deliver(delivery_hook, rec, test, owner)
        self.changed()
        return 200, {"ok": True}

    async def main_up(self) -> bool:
        a = getattr(self.host, "agent", None)
        if a is None:
            return False
        try:
            ready = getattr(a, "readiness", None)
            if callable(ready) and ready().get("ready"):
                return True
            wake = getattr(a, "wake", None)
            if not callable(wake):
                return not (callable(getattr(a, "is_down", None)) and a.is_down())
            task = self._wake_task
            if task is None or task.done():
                task = self._wake_task = asyncio.ensure_future(wake("hook"))
            return bool(await asyncio.wait_for(asyncio.shield(task), WAKE_WAIT))
        except Exception:  # noqa: BLE001
            return False

    def _fail_warn(self, h: dict) -> None:
        f = h.get("fails") or {}
        if f.get("n", 0) >= hooks.FAIL_WARN and not f.get("warned"):
            f["warned"] = True
            self.store.save()
            self.host.agent_notice(("有人在反复试 Webhook「{n}」（1 小时内验签失败 {k} 次）。不是你在测试的话，建议轮换密钥："
                                    "agentj hook rotate {n}").format(n=h["name"], k=f["n"]) if self.lang != "en" else
                                   ("Someone keeps trying webhook 「{n}」 ({k} bad signatures within an hour). If that is not your "
                                    "test, rotate its secret: agentj hook rotate {n}").format(n=h["name"], k=f["n"]))

    # ------------------------------------------------------------ the targets + the main Agent's triage
    async def deliver(self, h: dict, rec: dict, test: bool = False, owner: dict | None = None) -> None:
        if owner is not None and await self._owner_turn(h, rec, owner):
            return
        t = h["target"]
        where = {"zh": "送到了主 Agent（就是你）", "en": "it was addressed to you, the main Agent"}
        env_text = None
        ib = getattr(self.host, "notice_inbox", None)
        rep = event_inbox.report(rec.get("body")) if rec.get("enc") == "utf8" else None
        key = event_inbox.key_of(rep, "d:" + rec["id"])
        severity = event_inbox.classify(h, rep, key, test)
        managed = ib is not None and not test and t in ("main", "owner", "wait")
        routine = managed and severity == 0
        ask = any((rep or {}).get(field) for field in event_inbox.ASK)
        ticket = event_inbox.ticket_report(h, rep, key)
        quiet = managed and self._quiet(ib, h, rec, rep, key, severity, ticket, ask)
        if t == "owner" and not quiet:
            text = hooks.owner_text(self.lang, h, rec, test)
            self.host.hist_add(hooks.input_source(h, rec, test), "", "done")
            with contextlib.suppress(Exception):
                self.host.push_notify("reply")
            self._telegram(text)
            where = {"zh": "主人已经在手机上看到了", "en": "the owner already sees it on the phone"}
        elif t.startswith("order:"):
            oid = t.split(":", 1)[1]
            env_text = hooks.envelope(self.lang, h, rec, "派单 " + oid if self.lang != "en" else "order " + oid, test=test)
            if self.orders.deliver(oid, env_text, h["id"], rec["id"]):
                where = {"zh": f"已送进派单 {oid} 的 inbox，CEO 下一步会读到", "en": f"handed to order {oid}'s inbox"}
            else:
                where = {"zh": f"原定的派单 {oid} 已结束或不存在，请你决定怎么处理",
                         "en": f"its order {oid} has ended or does not exist — decide what to do with it"}
        elif t.startswith("bot:"):
            where = {"zh": f"属于接待员 {t[4:12]}（不会进访客对话）", "en": f"it belongs to reception bot {t[4:12]} (not sent to any visitor)"}
        elif t == "wait":
            where = {"zh": "交给了等它的进程（agentj hook wait）", "en": "handed to the process waiting for it (agentj hook wait)"}
        self._enqueue(h, rec, env_text or hooks.envelope(self.lang, h, rec, where[self.lang], test=test, routine=routine))
        if quiet:
            return
        if ib is not None and not test and event_inbox.is_report(h, rep) and (
            severity == 2 or event_inbox.status_of(rep) == "partial" or ask or event_inbox.publish_links(rep or {})
        ):
            body = hooks.envelope(self.lang, h, rec, where[self.lang])
            src = hooks.input_source(h, rec, test)
            hid = h["id"]
            ib.immediate("hook:" + hid, body, src, lambda t, s, pending: self._to_agent(t, hid, s, batch=pending))
        else:
            shared = (ib is not None and not test and t in ("main", "owner") and not ask
                      and (h.get("preset") == "automation-report" or ticket) and self._can_share(h["id"]))
            self._triage(h, rec, where[self.lang], test, shared)

    async def _owner_turn(self, h: dict, rec: dict, src: dict) -> bool:
        """R-0081: the owner's own message in the main queue (serve._accept, as the owner's WeChat), labelled with the
        channel; on failure the delivery falls back to the ordinary webhook notice (data, no authority)."""
        from types import SimpleNamespace
        text = provenance.header(src) + "\n" + provenance.body(hooks.body_preview(rec), src)
        s = SimpleNamespace(device="hook:" + h["id"][:8], name=h["name"], cid=0, source_kind="hook", provenance=src)
        try:
            send = await self.host._accept(s, text, None, extra_src={**hooks.input_source(h, rec), "owner_channel": h["name"]})
        except Exception:  # noqa: BLE001
            send = None
        self.log("hook_owner_turn", hook=h["id"][:8], result="main" if send is not None else "failed")
        return send is not None

    def owner_name(self, h: dict | None) -> str | None:
        """R-0081: the hook's name while its owner-channel registration is live, its signed proof verifies, the host's
        approvals.log holds that answer and the registration was never voided (owner-off.log)."""
        o = h.get("owner") if h else None
        if (not isinstance(o, dict) or h.get("state") != "active" or h.get("target") != "main" or h.get("life") == "once"
                or o.get("binding") != self.store.owner_binding(h) or not isinstance(o.get("proof"), dict)
                or self.store.owner_revoked(o["proof"].get("rid"))
                or not owner_proof_ok(self.st, owner_card(h, o["binding"], o.get("sender")), o["proof"], self.ledger)):
            return None
        return h["name"]

    def owner_live(self, s: dict) -> bool:
        """provenance.owner_channel's live check of a HostHook source (security r1 M4: queued sends follow the registration)."""
        h = self.store.get(s.get("hook"))
        return h is not None and self.owner_name(h) == s.get("name") and h["owner"]["binding"] == s.get("binding")

    def ledger(self, rid):
        """The approvals.log line of an OWNER_TOOL answer (re-read when the file changes; lines of other tools skipped)."""
        p = self.st.approvals_path
        try:
            k = os.stat(p)
            k = (k.st_ino, k.st_size, k.st_mtime_ns)
            if k != self._ledger[0]:
                from . import approvals
                rows = {r.get("id"): r for r in approvals.read_log(self.st) if r.get("tool") == OWNER_TOOL}
                self._ledger = (k, rows)
        except OSError:
            return None
        return self._ledger[1].get(rid)

    async def _owner(self, h: dict, req: dict) -> dict:
        """R-0081 `agentj hook owner-channel NAME on|off`: on = one named fingerprint card (UV list) from a paired phone,
        asked only in an owner turn; off narrows at once."""
        if req.get("on") is not True:
            with self.store.whole(h):
                off = self.store.void_owner(h, "off")
                if off:
                    self.store.save()
            if off:
                self.log("hook_owner_channel", hook=h["id"][:8], on=False)
                self.changed()
            return {"ok": True, "hook": self.view(h)}
        if h["state"] != "active" or h["life"] == "once" or h["target"] != "main":
            return {"ok": False, "why": "owner_channel_shape"}
        try:
            hooks.e2e_ok(h["auth"])
        except hooks.HookError:
            return {"ok": False, "why": "owner_needs_hmac"}
        if not sys.platform.startswith("linux"):
            return {"ok": False, "why": "owner_sender_unsupported"}
        sender = req.get("sender")
        if not await asyncio.to_thread(sender_ok, sender):
            return {"ok": False, "why": "owner_sender"}
        if not await asyncio.to_thread(default_secret_ok, self.store, h):
            return {"ok": False, "why": "owner_needs_default_secret"}
        from . import automation_grant
        peer = _PEER.get()
        facts = await asyncio.to_thread(automation_grant.owner_facts, self.host, peer)
        if (req.get("order") or h["id"] in self.widening or not automation_grant.owner_turn(self.host, peer, facts)
                or automation_grant.context_refusal(self.host)
                or provenance.owner_channel(provenance.turn_source(self.host.agent)) == "hook"):
            return {"ok": False, "why": "owner_turn"}
        props = await asyncio.to_thread(_unit_show, sender)
        if props.get("ActiveState") != "active" or not str(props.get("MainPID") or "").isdigit() or int(props["MainPID"]) <= 1:
            return {"ok": False, "why": "owner_sender_inactive"}
        binding = self.store.owner_binding(h)
        text = owner_card(h, binding, sender)
        self.widening.add(h["id"])
        try:
            ans = await self.host.ask(OWNER_TOOL, {"summary": text}, batch=False, grant_info=True)
        except Exception:  # noqa: BLE001
            ans = {}
        finally:
            self.widening.discard(h["id"])
        proof = {k: v for k, v in (ans.get("grant_info") or {}).items() if k in PROOF_KEYS}
        cur = self.store.get(h["id"])
        if (ans.get("behavior") != "allow" or cur is None or cur["state"] != "active"
                or self.store.owner_binding(cur) != binding or not owner_proof_ok(self.st, text, proof, self.ledger)):
            self.log("hook_owner_channel", hook=h["id"][:8], on=True, result="refused")
            return {"ok": False, "why": "owner_not_approved"}
        with self.store.whole(cur):
            cur["owner"] = {"binding": binding, "sender": sender, "proof": proof, "at": round(self.clock())}
            cur.pop("owner_off", None)
            self.store.save()
        self.log("hook_owner_channel", hook=h["id"][:8], on=True, device=proof.get("device"), request=proof.get("rid"))
        self.changed()
        return {"ok": True, "hook": self.view(cur)}

    def _enqueue(self, h: dict, rec: dict, text: str) -> None:
        fs = [f for f in self.waiters.get(h["id"], []) if not f.done()]
        item = {"ok": True, "delivery": rec["id"], "hook": h["id"], "text": text, "at": rec["at"]}
        if fs:
            fs[0].set_result(item)
            self.waiters[h["id"]] = fs[1:]
            return
        q = self.queues.setdefault(h["id"], collections.deque(maxlen=hooks.QUEUE_MAX))
        q.append(item)

    def _quiet(self, ib, h, rec, rep, key, severity, ticket, ask) -> bool:
        if severity == 2 and key.startswith("ticket:"):
            # Keep a first failure actionable even when a sibling ticket notice already woke.
            failure_key = f"failed:{h['id']}:{key}"
            failure_sig = event_inbox.sig(rep) if ask else "*"
            if ask and not ib.admit(f"{failure_key}:{failure_sig}", severity)[0]:
                return True
            if not ib.admit(failure_key, severity, failure_sig)[0]:
                return True
        signature = None if ask or (ticket and severity == 2) else "*" if ticket else event_inbox.sig(rep)
        digest_row = event_inbox.row(h["name"], rep, rec["id"]) if severity == 0 else None
        wake, _ = ib.admit(key if ticket else h["id"] + ":" + key, severity, signature, digest_row=digest_row)
        if severity and wake:
            return False
        status = event_inbox.status_of(rep)
        if ticket and status == "partial":
            # The sibling notice was already handed over. Keep a reference, never the partial report.
            ib.fold(event_inbox.row(h["name"], {"summary": "同一工单已通知"}, rec["id"], "supp"))
        elif severity and status not in ("partial", "failed") and not event_inbox.publish_links(rep or {}):
            ib.fold(event_inbox.row(h["name"], rep, rec["id"], "supp"))
        self.log("hook_quiet", hook=h["id"][:8], result="folded" if severity else "digest", dup=not wake or None)
        return True

    def _triage(self, h, rec, where, test, shared=False) -> None:
        st = self.notes.setdefault(h["id"], {"times": collections.deque(), "held": None, "n": 0, "task": None})
        now = self.clock()
        while st["times"] and now - st["times"][0] >= 60:
            st["times"].popleft()
        if len(st["times"]) < MERGE:
            st["times"].append(now)
            self._wake(hooks.envelope(self.lang, h, rec, where, test=test), h["id"], hooks.input_source(h, rec, test), test, shared)
            return
        st["held"], st["n"] = (h, rec, where, test, shared), st["n"] + 1
        if st["task"] is None or st["task"].done():
            delay = max(1.0, 60 - (now - st["times"][0]))

            async def flush():
                await asyncio.sleep(delay)
                held, n = st["held"], st["n"]
                st["held"], st["n"] = None, 0
                if held:
                    hh, rr, ww, tt, ss = held
                    st["times"].append(self.clock())
                    self._wake(hooks.envelope(self.lang, hh, rr, ww, more=n - 1, test=tt), hh["id"], hooks.input_source(hh, rr, tt), tt, ss)
            st["task"] = asyncio.ensure_future(flush())

    def _routine(self, h: dict, body: bytes) -> bool:
        if getattr(self.host, "notice_inbox", None) is None:
            return False
        rep = event_inbox.report(body)
        return event_inbox.classify(h, rep, event_inbox.key_of(rep, "")) == 0

    def _can_share(self, hid: str) -> bool:
        from . import automation_grant
        try:
            return automation_grant.live_for(automation_grant.load(self.st), "hook", hid)[0] is None
        except (OSError, ValueError, AttributeError):
            return False

    def _wake(self, body: str, hid: str, src: dict, test: bool = False, shared: bool = False) -> None:
        ib = getattr(self.host, "notice_inbox", None)
        if ib is None or test:
            return self._to_agent(body, hid, src)
        ib.batch("hook:" + hid, body, src, lambda t, s, batch: self._to_agent(t, hid, s, batch=batch), shared=shared)

    def _to_agent(self, body: str, hid: str, src: dict | None = None, *, batch=None) -> str:
        a = getattr(self.host, "agent", None)
        if a is None or not callable(getattr(a, "submit", None)):
            if batch is None:
                self.log("hook_agent", hook=hid[:8], result="no_agent")
            return "no_agent"
        try:
            from . import provenance
            from .compose import Send
            page = batch["page"] if batch is not None else None
            if page is None:
                page = self.host.hist_add(src or {"k": "agent", "via": "hook", "text": privacy.owner_text(body)}, "", "open")["id"]
                if batch is not None:
                    batch["page"] = page
            s = Send("hook", secrets.token_urlsafe(16), page, text=body, by="hook")
            s.source = provenance.system()
            s.hook_notice = hid
            a.submit(s)
            return "queued"
        except Exception as e:  # noqa: BLE001 — direct notices are best effort; the inbox retries its batches
            if batch is not None:
                raise
            self.log("hook_agent", hook=hid[:8], result="failed", err=type(e).__name__)
            return "failed"

    def _telegram(self, text: str) -> None:
        tg = getattr(self.host, "telegram", None)
        if tg is None:
            return
        try:
            from .telegram import configuration
            cfg = configuration(self.st)
            if cfg and tg.enabled():
                tg.out.put_nowait((dict(cfg), text))
        except Exception:  # noqa: BLE001 — Telegram is a copy; the phone page is the record
            pass

    # ------------------------------------------------------------ hooks.sock (agentj hook …)
    async def on_client(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        pid = uid = pfd = None
        try:
            sock = w.get_extra_info("socket")
            if sock is not None and hasattr(socket, "SO_PEERCRED"):
                pid, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                if uid != os.getuid():
                    return
                pfd = peer_pidfd(sock)
                _PEER_FD.set(pfd)
            req = None
            try:
                req = json.loads(await asyncio.wait_for(r.readline(), 10))
                from . import application_ingress
                if pid is None and sys.platform == 'darwin':
                    from .core.process_evidence import peer_pid, peer_uid
                    pid = peer_pid(w); uid = peer_uid(w.get_extra_info('socket'))   # #0302 kernel LOCAL_PEERCRED
                _PEER.set(pid)
                with application_ingress.native(self.host, w, req, pid, uid):
                    res = await self.cli(req) if isinstance(req, dict) else {"ok": False, "why": "shape"}
            except (ValueError, asyncio.TimeoutError, asyncio.LimitOverrunError):
                res = {"ok": False, "why": "shape"}
            except OSError:                        # said as it is: without an answer the command reports "not running"
                res = {"ok": False, "why": "not_saved"}
            self.log("hook_cli", kind=str(req.get("t"))[:12] if isinstance(req, dict) else None,
                     result="ok" if res.get("ok") else str(res.get("why"))[:24])
            w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
            await w.drain()
        except (OSError, ConnectionError):
            pass
        finally:
            with contextlib.suppress(Exception):
                w.close()
            if pfd is not None:
                with contextlib.suppress(OSError):
                    os.close(pfd)

    def view(self, h: dict) -> dict:
        v = {k: h.get(k) for k in ("id", "name", "preset", "life", "expires", "target", "auth", "ip_allow", "enabled", "note",
                                   "created", "approved", "state", "ended", "last", "count", "seal",
                                   "notify", "notify_units")}
        if h.get("wake"):
            v["wake"] = h["wake"]
        v["e2e"] = bool(h.get("e2e"))      # false = the body crosses our relay in the clear (said on the CLI and the phone)
        if h["id"] in self.store.unsaved:  # revoked and refusing, but a restart could still read the old record
            v["unsaved"] = True
        v["owner_channel"] = self.owner_name(h)
        v["url"] = self.url(h)
        return v

    async def cli(self, req: dict) -> dict:
        t = req.get("t")
        try:
            if t == "presets":
                return {"ok": True, "presets": {k: {kk: vv for kk, vv in p.items()} for k, p in hooks.PRESETS.items()}}
            if t == "create":
                return await self._create(req)
            if t == "list":
                rows = self.store.all() if req.get("all") else self.store.live() + self.store.half_revoked()
                rows = [h for h in rows if self._owns(h, req)]
                return {"ok": True, "hooks": [self.view(h) for h in rows], "up": self.up, "net": self.last_down,
                        "quota": {"used": self.store.used_today(), "day_max": hooks.DAY_MAX, "hooks_max": hooks.HOOKS_MAX,
                                  "resident_max": hooks.RESIDENT_MAX}}
            h = self.store.find(req.get("id"))
            if t == "triage":
                return self._triage_set(req)
            if h is None:
                return {"ok": False, "why": "no_hook"}
            if self.mcp.get(h["id"]):
                return {"ok": False, "why": "phone_only"}
            if not self._owns(h, req):
                return {"ok": False, "why": "not_yours"}
            if t == "show":
                return {"ok": True, "hook": self.view(h), "deliveries": self.store.deliveries(h["id"], 10)}
            if t == "logs":
                if req.get("show"):
                    rec = self.store.delivery(req["show"])
                    if not rec or rec.get("hook") != h["id"]:
                        return {"ok": False, "why": "no_delivery"}
                    if str(rec.get("result", "")).startswith("refused "):
                        return {"ok": True, "text": f"{rec['result']} {rec['method']} HTTP {rec['status']}", "delivery": rec["id"]}
                    where = "（记录 / record）" + (_skip_text({}) if rec.get("skip") else "")   # the value is outside text: body only
                    return {"ok": True, "text": hooks.envelope(self.lang, h, rec, where), "delivery": rec["id"]}
                return {"ok": True, "deliveries": self.store.deliveries(h["id"], max(1, min(200, int(req.get("limit") or 20))))}
            if t == "wait":
                return await self._wait(h, req)
            if t == "revoke":
                with contextlib.suppress(OSError):   # revoked and refusing all the same: only its record is still to be written
                    self.store.end(h, "revoked")
                self.queues.pop(h["id"], None)
                for f in self.waiters.pop(h["id"], []):
                    if not f.done():
                        f.set_result({"ok": False, "why": "gone"})
                self.ensure_net()
                self.changed()
                saved = h["id"] not in self.store.unsaved
                self.log("hook_revoked", hook=h["id"][:8], **({} if saved else {"result": "not_saved"}))
                return {"ok": True, "hook": self.view(h)} if saved else {"ok": False, "why": "revoke_not_saved", "hook": self.view(h)}
            if t == "update":
                return await self._update(h, req)
            if t == "rotate":
                return await self._rotate(h, req)
            if t == "test":
                return await (self._test_via_relay(h, req) if req.get("via_relay") is True else self._test(h, req))
            if t == "forward":
                return await self._forward(h, req)
            if t == "owner":
                return await self._owner(h, req)
        except hooks.HookError as e:
            return {"ok": False, "why": e.code, "detail": e.detail}
        return {"ok": False, "why": "unknown"}

    def _owns(self, h: dict, req: dict) -> bool:
        """An order may change only the hooks it created; the main Agent / the owner any (resident widening → the card)."""
        oid = req.get("order")
        return not oid or h["created"]["by"] == "order:" + str(oid)

    async def _create(self, req: dict) -> dict:
        """A generated secret goes to a file the command line writes, so that takes two requests, as for `_rotate`: `hold` → the
        secret and the id the hook will have, nothing made; `take` (the secret's SHA-256) once the file is there → everything is
        checked again and the hook is made. If the file fails there is no hook."""
        held = None
        if req.get("take"):
            held = next((x for x in self.asked if hashlib.sha256(x[1]).hexdigest() == req["take"]), None)
            if held is None:                             # the host restarted meanwhile
                return {"ok": False, "why": "create_again"}
            self.asked.remove(held)
            req = held[2]                                # what was asked for then, not what comes with `take`
        spec = req.get("hook") if isinstance(req.get("hook"), dict) else {}
        by = "main"
        oid = req.get("order")
        if oid:
            if not isinstance(oid, str) or not hooks.TARGET_RE.fullmatch("order:" + oid):
                return {"ok": False, "why": "bad_order"}
            g = self.orders.grant(oid)
            if g is None:
                return {"ok": False, "why": "no_grant"}
            life = spec.get("life") or hooks.PRESETS.get(spec.get("preset") or "hmac", {}).get("life")
            if life == "resident":
                return {"ok": False, "why": "resident_needs_owner"}
            if life not in (g.get("life") or ["once", "ttl"]):
                return {"ok": False, "why": "no_grant", "detail": "life"}
            mine = [x for x in self.store.all() if x["created"]["by"] == "order:" + oid]
            if len(mine) >= int(g.get("max") or 1):
                return {"ok": False, "why": "no_grant", "detail": "max"}
            tgt = spec.get("target") or "order:" + oid
            if tgt not in ("order:" + oid, "wait"):
                return {"ok": False, "why": "bad_target", "detail": "an order delivers to itself or to wait"}
            spec = {**spec, "target": tgt}
            cap = int(g.get("ttl_max") or hooks.ONCE_DEF)
            spec["ttl"] = min(hooks.parse_duration(spec.get("ttl"), min(cap, hooks.ONCE_DEF), hooks.TTL_MAX), cap)
            by = "order:" + oid
        h = hooks.build(spec, by, self.clock())
        if held:
            h["id"] = held[0]
        h["notify"] = hooks.PRESETS[h["preset"]].get("notify", "immediate")
        event_inbox.set_mode(h, {k: spec[k] for k in ("notify", "notify_units") if k in spec})
        if h["target"].startswith("order:") and not self.orders.live(h["target"][6:]):
            return {"ok": False, "why": "bad_target", "detail": "no such live order"}
        # the stored key = the exact secret string the sender holds (HMAC key bytes / the bearer or URL token)
        key, src = held[1] if held else hooks.new_secret(), "generated"
        if isinstance(req.get("secret"), str) and req["secret"]:
            if h["auth"]["kind"] == "token" or not 8 <= len(req["secret"]) <= 512:
                return {"ok": False, "why": "bad_secret"}
            key, src = req["secret"].encode(), "file"
        elif h["auth"]["kind"] == "stripe":
            src = "stripe_later"           # Stripe makes the signing secret: until `rotate --secret-file`, nothing verifies
        h["secret_set"] = src != "stripe_later"
        self.store.room(h)
        resident = h["life"] == "resident"
        if resident:                      # decided before the first write: a refused resident hook leaves nothing behind
            if not self._admitted(h):
                return {"ok": False, "why": "application_ingress_unverified"}
            h.update(self._approval())
        hold = req.get("hold") is True and src == "generated" and not held
        if hold:
            self.asked.append((h["id"], key, req))
        else:
            self.store.add(h, key)
            self.log("hook_created", hook=h["id"][:8], life=h["life"], kind=h["auth"]["kind"], by=by.split(":")[0])
        out = {"ok": True, "hook": self.view(h), "secret_source": src, **({"held": True} if hold else {})}
        if src == "generated" and not held:       # with `take` the caller has it already
            out["secret"] = key.decode()          # → the CLI's --secret-out file, never printed
            if h["auth"]["kind"] == "token":
                out["url_secret"] = self.url(h, key.decode())
        if hold:
            return out
        if resident:
            self.log("hook_approved", hook=h["id"][:8], actor=h["approved"]["actor"])
        self.ensure_net()
        self.changed()
        return out

    def _admitted(self, h: dict) -> bool:
        """A resident hook as `h` describes it, asked for from the owner's own live frame. Reads only."""
        from . import application_ingress
        text = hooks.card_text(h, self.url(h), self.lang)
        return application_ingress.ordinary(self.host, TOOL, {"card": text, "hook": h["id"]})["behavior"] == "allow"

    def _approval(self) -> dict:
        from . import application_ingress
        return {"state": "active", "approved": {"actor": application_ingress.actor(self.host), "at": round(self.clock())}}

    def _edit(self, h: dict, u: dict, req: dict) -> tuple[dict, bool]:
        """→ (every field `hook update` changes with its new value, does it widen). Reads only; a bad field raises."""
        widen, edit = False, {}
        if "wake" in u:                                    # which deliveries wake anyone, not who may post: no card
            edit["wake"] = hooks.check_wake(u["wake"]) if u["wake"] is not None else None
        if u.get("e2e") is True and not h.get("e2e"):      # tightening: no card
            hooks.e2e_ok(h["auth"])
            edit["e2e"] = True
        quiet = dict(h)
        if event_inbox.set_mode(quiet, u):                 # quieter ok reports only: no card
            edit.update({k: quiet[k] for k in ("notify", "notify_units") if k in u})
        if u.get("e2e") is False and h.get("e2e"):         # back to plain through the relay: a widening (resident → card)
            edit.update(e2e=False, seal=None)
            widen = True
        if "name" in u:
            edit["name"] = hooks._clean_name(u["name"]) or h["name"]
        if "note" in u:
            note = str(u["note"] or "").strip()
            if len(note) > hooks.NOTE_MAX:
                raise hooks.HookError("too_long", "note")
            edit["note"] = note
        if "enabled" in u:
            edit["enabled"] = u["enabled"] is not False
            widen = widen or (edit["enabled"] and not h.get("enabled", True))
        if "ip_allow" in u:
            edit["ip_allow"] = hooks.check_ips(u["ip_allow"])
            widen = widen or (bool(h["ip_allow"]) and (not edit["ip_allow"] or not set(edit["ip_allow"]) <= set(h["ip_allow"])))
        if "target" in u:
            if not hooks.target_ok(u["target"]):
                raise hooks.HookError("bad_target", str(u["target"])[:60])
            if req.get("order") and u["target"] not in ("order:" + req["order"], "wait"):
                raise hooks.HookError("bad_target", "an order delivers to itself or to wait")
            edit["target"] = u["target"]
            widen = widen or u["target"] != h["target"]
        if "ttl" in u:
            if h["life"] == "resident":
                raise hooks.HookError("bad_life", "resident hooks do not expire")
            cap = hooks.ONCE_MAX if h["life"] == "once" else hooks.TTL_MAX
            edit["expires"] = round(self.clock() + hooks.parse_duration(u["ttl"], hooks.TTL_DEF, cap))
        return edit, widen

    def _commit(self, h: dict, edit: dict) -> None:
        """The one place `hook update` writes: every decided field in one save, or none."""
        was = bool(h.get("e2e"))
        with self.store.whole(h):
            if edit.get("e2e") and not was:
                self.store.new_seal(h)
            h.update(edit)
            if not h.get("wake"):
                h.pop("wake", None)
            if not h.get("e2e"):
                h["seal"] = None
            self.store.save()
        if not h.get("e2e"):
            self.store.drop_seal(h)          # the private key goes only after the record that needed it
        if bool(h.get("e2e")) != was:
            self.log("hook_e2e", hook=h["id"][:8], on=not was)
        if "notify" in edit or "notify_units" in edit:
            self.log("hook_notify", hook=h["id"][:8], mode=h["notify"] if "notify" in edit else None)
        if "wake" in edit:
            self.log("hook_wake", hook=h["id"][:8], on=bool(h.get("wake")))
        self.changed()

    async def _update(self, h: dict, req: dict) -> dict:
        """Check everything, get the owner's answer where one is needed, then save once: until then the hook runs on its old
        rules, and any refusal, timeout or restart leaves it exactly as it was."""
        if h["state"] == "pending":
            return {"ok": False, "why": "pending"}
        if h["state"] != "active":          # its secret is gone: no field can bring it back, so none is changed
            return {"ok": False, "why": "revoked" if h["state"] == "revoked" else "ended"}
        u = req.get("set") if isinstance(req.get("set"), dict) else {}
        edit, widen = self._edit(h, u, req)
        if u.get("life") == "resident" and h["life"] != "resident":
            if req.get("order"):
                return {"ok": False, "why": "resident_needs_owner"}
            edit.update(life="resident", expires=None)
            self.store.room({**h, **edit}, new=False)      # the same limit as for a new resident hook
            if not self._admitted({**h, **edit}):          # refused: the temporary hook stays until its own expiry
                return {"ok": False, "why": "application_ingress_unverified"}
            self._commit(h, {**edit, **self._approval()})
            self.ensure_net()
            self.log("hook_approved", hook=h["id"][:8], actor=h["approved"]["actor"])
            return {"ok": True, "hook": self.view(h)}
        if widen and h["life"] == "resident":
            # a resident hook widened (back on, IPs opened, re-routed): the owner's card; on allow every changed field of this
            # command is applied, and only when none of them changed meanwhile (a pause from the phone is never undone silently)
            edit = {k: v for k, v in edit.items() if h.get(k) != v}
            base = {k: h.get(k) for k in edit}
            if h["id"] in self.widening:
                return {"ok": False, "why": "pending"}
            from . import application_ingress
            if not application_ingress.allowed(self.host):
                return {"ok": False, "why": "application_ingress_unverified"}
            self.widening.add(h["id"])
            try:
                pend = {**h, **edit}
                text = hooks.card_text(pend, self.url(pend), self.lang, plain_again=bool(h.get("e2e")) and not pend.get("e2e"))
                answer = await self.host.ask(TOOL, {"card": text, "hook": h['id'], "update": True}, batch=False)
                cur = self.store.get(h['id'])
                if (answer.get('behavior') != 'allow' or not application_ingress.allowed(self.host)
                        or cur is None or cur['state'] != 'active' or not all(cur.get(k) == v for k, v in base.items())):
                    return {'ok': False, 'why': 'application_ingress_unverified'}
                self._commit(cur, edit)
                return {'ok': True, 'hook': self.view(cur)}
            finally:
                self.widening.discard(h['id'])
        self._commit(h, edit)
        return {"ok": True, "hook": self.view(h)}

    async def _rotate(self, h: dict, req: dict) -> dict:
        """A generated secret for a hook without a card goes to a file the command line writes (this host never writes to a path
        the caller names without the owner's answer), so that takes two requests: `hold` → the new secret, nothing changed;
        `take` (its SHA-256) once the file is there → it is in force. If the file fails, the old secret was never touched."""
        if h["state"] not in ("active", "pending"):        # its secret is gone: a new one would only be a stray key file
            return {"ok": False, "why": "revoked" if h["state"] == "revoked" else "ended"}
        grace = hooks.parse_duration(req.get("grace"), hooks.GRACE_DEF, hooks.GRACE_MAX) if req.get("grace") not in (0, "0") else 0
        given = isinstance(req.get("secret"), str) and req["secret"]
        if given and (h["auth"]["kind"] == "token" or not 8 <= len(req["secret"]) <= 512):
            return {"ok": False, "why": "bad_secret"}
        if h["state"] == "pending":
            return {"ok": False, "why": "pending"}
        if req.get("enc_key"):
            # the delivery key pair: anyone may encrypt to a public key (the HMAC still decides who may post), so a new pair
            # never widens anything — no card, even for a resident hook; the old private key opens bodies through the grace
            if not h.get("e2e"):
                return {"ok": False, "why": "not_e2e"}
            with self.store.whole(h):
                self.store.new_seal(h, grace)
                self.store.save()
            self.changed()
            self.log("hook_rotated", hook=h["id"][:8], src="enc_key")
            return {"ok": True, "hook": self.view(h), "enc_key": True}
        take = req.get("take")
        held = next((x for x in self.held if x[0] == h["id"] and hashlib.sha256(x[1]).hexdigest() == take), None) if take else None
        if take and (held is None or h["life"] == "resident"):      # restarted, or turned resident (its card decides) meanwhile
            return {"ok": False, "why": "changed"}
        if h["life"] == "resident" and h.get("secret_set", True):
            return await self._rotate_card(h, req["secret"].encode() if given else None, grace, req.get("secret_out"))
        if given:
            key = req["secret"].encode()
            with self.store.whole(h):
                self.store.set_key(h["id"], key, grace)
                h["secret_set"] = True
                self.store.save()
            self.log("hook_rotated", hook=h["id"][:8], src="file")
            return {"ok": True, "hook": self.view(h), "secret_source": "file"}
        key = held[1] if held else hooks.new_secret()
        hold = req.get("hold") is True and not held
        if hold:
            self.held.append((h["id"], key))
        else:
            with self.store.whole(h):
                self.store.set_key(h["id"], key, grace)
            if held:
                self.held.remove(held)
            self.log("hook_rotated", hook=h["id"][:8], src="generated")
        out = {"ok": True, "hook": self.view(h), "secret_source": "generated", **({"held": True} if hold else {})}
        if held:
            return out                         # the caller has it already
        out["secret"] = key.decode()
        if h["auth"]["kind"] == "token":
            out["url_secret"] = self.url(h, key.decode())
        return out

    def _stale_rotate_card(self, hid: str) -> bool:
        """Hotfix 2026-11-10 (chairman 12:49 deadlock): withdraw this hook's open rotate card once it can no longer be
        approved (card_turn), so it never blocks a new rotate until its TTL. A withdrawal is a deny (never a grant); a card
        whose issuing turn still stands is left alone — it stays approvable after that turn ended (0.31.1)."""
        asks = getattr(self.host, "asks", None) or {}
        for a in list(asks.values()):
            inp = getattr(a, "tool_input", None) or {}
            if getattr(a, "tool", None) != "agentj secret request" or inp.get("hook") != hid or not inp.get("rotate"):
                continue
            fut = getattr(a, "fut", None)
            if fut is None or fut.done() or getattr(a, "parked", False):
                continue
            from . import card_turn
            if card_turn.live(self.host, getattr(a, "card_issued", None)):
                return False
            a.withdrawn = "superseded"
            fut.set_result(("deny", None, None, None))
            self.log("hook_rotate_card", hook=hid[:8], result="superseded")
            return True
        return False

    async def _rotate_card(self, h: dict, key: bytes | None, grace: int, dest) -> dict:
        if h["id"] in self.widening:
            if not self._stale_rotate_card(h["id"]):
                return {"ok": False, "why": "pending"}
            for _ in range(50):                      # let the withdrawn card's ask unwind and release `widening`
                if h["id"] not in self.widening:
                    break
                await asyncio.sleep(0.02)
            if h["id"] in self.widening:
                return {"ok": False, "why": "pending"}
        from . import approval_review
        new = key or hooks.new_secret()
        target = dest or f"file:{SECRET_DIR}/{h['id']}.secret"
        path, target = _full_dest(target)
        # Every request to the hook's URL writes these three, also a refused one from a stranger: they say nothing about the hook.
        settings = lambda x: approval_review.digest({k: v for k, v in x.items() if k not in ('last', 'count', 'fails')})
        before_hook = settings(h)
        def generation():
            path = self.store._key_path(h['id'])
            try:
                before = path.stat()
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                after = path.stat()
                fields = lambda st: (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)
                return (*fields(before), digest) if fields(before) == fields(after) else None
            except OSError:
                return None
        before_keys = generation()
        if self.host.stopped() or h["state"] != "active" or before_keys is None:
            return {"ok": False, "why": "stopped" if self.host.stopped() else "gone" if h["state"] != "active"
                    else "key_unreadable"}
        self.widening.add(h["id"])
        bound = {'hook': h['id'], 'rotate': True, 'destination': target,
                 'replacement_sha256': hashlib.sha256(new).hexdigest(), 'grace': grace,
                 'hook_sha256': before_hook, 'key_generation': approval_review.digest(before_keys)}
        text = (f"给常驻 Webhook「{h['name']}」换密钥（旧密钥再有效 {grace // 3600} 小时）。新密钥{'来自你在密钥卡里存的文件' if key else '由 Agent J 主机生成，写进本机文件'}。"
                if self.lang != "en" else f"Rotate the secret of resident webhook 「{h['name']}」 (the old one stays valid "
                f"{grace // 3600} h). The new secret {'comes from the file you saved with a secret card' if key else 'is generated and written to a file on this computer'}.")

        try:
            try:
                ans = await self.host.ask("agentj secret request", {"card": text, **bound}, batch=False)
            except Exception:  # noqa: BLE001
                return {"ok": False, "why": "card_failed"}
            cur = self.store.get(h["id"])
            if ans.get("behavior") != "allow":
                return {"ok": False, "why": "not_approved", "detail": str(ans.get("reason") or "")[:40]}
            if (cur is None or cur["state"] != "active" or self.host.stopped() or before_keys is None
                    or generation() != before_keys or settings(cur) != before_hook):
                return {"ok": False, "why": "changed"}
            where = None
            url_file = f"{os.path.dirname(path)}/{h['id']}.url" if h["auth"]["kind"] == "token" else None
            with _files_whole([p for p in (path, url_file) if p] if key is None else []):
                if key is None:
                    try:
                        where = _write_secret(target, new.decode(), h["id"])
                        if url_file:
                            with contextlib.suppress(SystemExit):
                                _write_secret("file:" + url_file, self.url(h, new.decode()), h["id"])
                    except (SystemExit, OSError) as e:
                        raise _SecretFile from e
                with self.store.whole(h):
                    self.store.set_key(h["id"], new, grace)
                    h["secret_set"] = True
                    self.store.save()
            self.log("hook_rotated", hook=h["id"][:8], src="card")
            self.changed()
            return {"ok": True, "hook": self.view(cur), "secret_source": "file" if key else "generated",
                    **({"secret_file": where} if where else {})}
        except _SecretFile:
            self.log("hook_rotate_failed", hook=h["id"][:8])
            return {"ok": False, "why": "write_failed"}
        finally:
            self.widening.discard(h["id"])

    async def _test_via_relay(self, h: dict, req: dict) -> dict:
        """Explicit public probe; real delivery, real quotas, never follow redirects or report the URL/token."""
        import urllib.error
        import urllib.request

        keys = self.store.keys(h["id"])
        if not keys or not self.hb():
            return {"ok": False, "why": "no_secret", "route": "public_relay"}
        body = str(req.get("body") or '{"test": true, "from": "agentj hook test"}').encode()[:hooks.BODY_MAX]
        hd, tok = hooks.sign_test(h, keys[0], body, self.clock())
        if h.get("e2e") and h.get("seal"):
            body = hooks.seal(hooks.unb64u(h["seal"]["pub"]), h["id"], body)
            hd.update({hooks.SEAL_HEADER: f"{hooks.SEAL_V}; kid={h['seal']['kid']}", "Content-Type": "application/octet-stream"})
        url = hooks.url_of(self.hb(), h, tok)

        def send():
            class NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, request, fp, code, msg, headers, newurl):
                    return None
            opener = urllib.request.build_opener(NoRedirect)
            request = urllib.request.Request(url, data=body, headers=hd, method="POST")
            try:
                with opener.open(request, timeout=8) as reply:
                    return reply.status
            except urllib.error.HTTPError as error:
                return error.code

        try:
            status = await asyncio.to_thread(send)
        except (OSError, ValueError):
            return {"ok": False, "why": "offline", "route": "public_relay"}
        return {"ok": status == 200, "status": status, "route": "public_relay"}

    async def _test(self, h: dict, req: dict) -> dict:
        """Sign a delivery the way this hook's sender would and run it through the same pipeline (no quota)."""
        keys = self.store.keys(h["id"])
        if not keys:
            return {"ok": False, "why": "no_secret"}
        body = str(req.get("body") or '{"test": true, "from": "agentj hook test"}').encode()[:hooks.BODY_MAX]
        hd, tok = hooks.sign_test(h, keys[0], body, self.clock())
        if h.get("e2e") and h.get("seal"):        # sealed the way a sender would, with the published public key
            body = hooks.seal(hooks.unb64u(h["seal"]["pub"]), h["id"], body)
            hd.update({hooks.SEAL_HEADER: f"{hooks.SEAL_V}; kid={h['seal']['kid']}", "Content-Type": "application/octet-stream"})
        meta = {"m": "POST", "h": h["id"], "t": tok, "q": "", "hd": {k.lower(): v for k, v in hd.items()},
                "ip": (h.get("ip_allow") or [""])[0].split("/")[0]}
        status, obj = await self.handle(meta, body, test=True)
        return {"ok": status == 200, "status": status, "answer": obj, "net_up": self.up,
                "route": "local_direct_not_relay"}

    async def _forward(self, h: dict, req: dict) -> dict:
        """The self-built route (§10): an event the owner's own entry already checked comes in through hooks.sock and is
        checked again with this hook's own method, then handled exactly like a public request."""
        body = str(req.get("body") or "").encode()
        heads = req.get("headers") if isinstance(req.get("headers"), dict) else {}
        meta = {"m": "POST", "h": h["id"], "t": str(req.get("token") or ""), "q": "", "local": True,
                "hd": {str(k).lower()[:64]: str(v)[:2048] for k, v in list(heads.items())[:hooks.HEAD_MAX // 64]}, "ip": ""}
        o = h.get("owner")
        who = (_PEER.get(), _PEER_FD.get())        # checked by handle() only after this hook's own HMAC check passed
        peer = (lambda: _owner_peer(self.host, who, o.get("sender"))) if isinstance(o, dict) else None
        status, obj = await self.handle(meta, body, peer=peer)
        return {"ok": status == 200, "status": status, "answer": obj}

    async def _wait(self, h: dict, req: dict) -> dict:
        timeout = max(1, min(WAIT_MAX, int(req.get("timeout") or 1800)))
        q = self.queues.get(h["id"])
        while q:
            item = q.popleft()
            if self.clock() - item["at"] < hooks.QUEUE_TTL:
                return item
        if self.host.stopped():
            return {"ok": False, "why": "stopped"}
        if h["state"] != "active":
            return {"ok": False, "why": "gone"}
        if len([f for f in self.waiters.get(h["id"], []) if not f.done()]) >= WAITERS_MAX:
            return {"ok": False, "why": "busy"}
        fut = asyncio.get_running_loop().create_future()
        self.waiters.setdefault(h["id"], []).append(fut)
        try:
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            return {"ok": False, "why": "timeout"}
        finally:
            fs = self.waiters.get(h["id"], [])
            if fut in fs:
                fs.remove(fut)

    def _triage_set(self, req: dict) -> dict:
        did, verdict = req.get("delivery"), req.get("verdict")
        if verdict not in ("continue", "ask", "spam") or self.store.delivery(did) is None:
            return {"ok": False, "why": "bad_triage"}
        self.store.doc["triage"][did] = {"v": verdict, "why": str(req.get("why") or "")[:200], "at": round(self.clock())}
        self.store.save()
        self.log("hook_triage", verdict=verdict)
        self.changed()
        return {"ok": True}

    # ------------------------------------------------------------ the phone (Web App 「设置 → Webhook」)
    async def on_phone(self, s, t: str, obj: dict) -> None:
        r = obj.get("r")
        if not wire.is_rid(r):
            return
        if t == "hook_set" and str(obj.get("op", "")).startswith("mcp-"):
            result = await self.mcp.manage(obj.get("op"), obj, device=s.device)
            return await self.host.send_app(s, {"t": "hook_list_res", "r": r, **result, "connectors": self.mcp.views()})
        if t == "hook_set":
            h = self.store.find(obj.get("id"))
            op = obj.get("op")
            if h is None or self.mcp.get(h["id"]) or op not in ("pause", "resume", "revoke"):
                return await self.host.send_app(s, {"t": "hook_list_res", "r": r, "ok": False, "why": "shape"})
            if op == "revoke":
                res = await self.cli({"t": "revoke", "id": h["id"]})
                if not res["ok"]:
                    self.log("hook_phone", device=s.device, op=op, result=res["why"])
                    return await self.host.send_app(s, {"t": "hook_list_res", "r": r, "ok": False, "why": res["why"]})
            else:                       # resume: the owner on a paired phone turns back on what they approved before
                if h["state"] not in ("active", "pending"):
                    why = "revoked" if h["state"] == "revoked" else "ended"
                    self.log("hook_phone", device=s.device, op=op, result=why)
                    return await self.host.send_app(s, {"t": "hook_list_res", "r": r, "ok": False, "why": why})
                with self.store.whole(h):
                    h["enabled"] = op == "resume"
                    self.store.save()
            self.log("hook_phone", device=s.device, op=op)
        rows = self.store.all()

        def shown(d):          # the Web App calls a result it does not know 「已拒绝」; a skipped delivery was received, not refused
            return {**d, "result": "ok"} if d and d.get("result") == hooks.SKIPPED else d
        body = {"hooks": [{**self.view(h), "auth": h["auth"]["kind"], "seal": None, "last": shown(h.get("last"))} for h in rows if not self.mcp.get(h["id"]) and (h["state"] in ("active", "pending")
                          or h["id"] in self.store.unsaved or (h.get("ended") and self.clock() - h["ended"] < 86400))][:40],
                "connectors": self.mcp.views(),
                "recent": [shown(d) for d in self.store.deliveries(None, 50)], "up": self.up,
                "quota": {"used": self.store.used_today(), "day_max": hooks.DAY_MAX, "hooks_max": hooks.HOOKS_MAX}}
        await self.host.send_app(s, {"t": "hook_list_res", "r": r, "ok": True, **body})


GRANT_FIELDS = ("id", "preset", "life", "auth", "ip_allow", "target", "e2e", "note")


def grant_digest(h: dict) -> str:
    from .workflow_mail import digest
    return digest({k: h.get(k) for k in GRANT_FIELDS})


def _outside_agent(host, pid) -> bool:
    """R-0081: the forward's kernel peer is no Agent process (ctl_auth's owner-terminal claim test, without the TTY)."""
    from . import ctl_auth
    try:
        return type(pid) is int and ctl_auth.refusal(pid, os.getpid(), host._agent_pids()) is None
    except Exception:  # noqa: BLE001 — unknown is not outside
        return False


PROC = "/proc"
UNIT_DIRS = ("~/.config/systemd/user", "~/.local/share/systemd/user", "/etc/systemd/user", "/usr/local/lib/systemd/user",
             "/usr/lib/systemd/user")


def sender_ok(unit) -> bool:
    """R-0081 r1: a persistent systemd user service with a unit file (never run-*, never a scope or transient unit)."""
    import re
    if not isinstance(unit, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9:_.-]*(@[A-Za-z0-9:_.-]*)?\.service", unit) or unit.startswith("run-"):
        return False
    names = {unit, re.sub(r"@.*\.service$", "@.service", unit)}
    dirs = [os.path.join(os.environ.get("XDG_CONFIG_HOME") or "~/.config", "systemd/user"), *UNIT_DIRS]
    return any(os.path.isfile(os.path.join(os.path.expanduser(d), n)) for d in dirs for n in names)


def _unit_show(unit, run=None) -> dict:
    """`systemctl --user show` of the sender unit (local_service_notice.verified's source of MainPID / state)."""
    import subprocess
    try:
        r = (run or subprocess.run)(["/usr/bin/systemctl", "--user", "show", "--property=MainPID", "--property=ActiveState",
                                     "--property=LoadState", "--property=ControlGroup", "--", unit], capture_output=True, text=True, timeout=2)
        return dict(ln.split("=", 1) for ln in r.stdout.splitlines() if "=" in ln) if r.returncode == 0 else {}
    except (OSError, subprocess.SubprocessError):
        return {}


def caller_in_unit(pid, sender) -> bool:
    """security r2 M1 (local_service_notice.verified's rule): the unit is loaded and active, its real ControlGroup is under this
    user's manager and is exactly `pid`'s cgroup, and `pid` is its MainPID or reaches it through parents in that same cgroup
    (a process moved into that cgroup from outside has a parent outside: refused)."""
    from .peer_origin import _stat
    props, uid, proc = _unit_show(sender), os.getuid(), pathlib.Path(PROC)
    cg = props.get("ControlGroup") or ""
    try:
        main = int(props.get("MainPID") or 0)
        if (props.get("ActiveState") != "active" or props.get("LoadState") != "loaded" or main <= 1
                or not cg.startswith(f"/user.slice/user-{uid}.slice/user@{uid}.service/") or not cg.endswith("/" + sender)):
            return False
        for _ in range(16):
            if (proc / str(pid) / "cgroup").read_text().strip() != "0::" + cg:
                return False
            if pid == main:
                return True
            st = _stat(proc, pid)
            if st is None:
                return False
            pid = st[1]
    except (OSError, ValueError, TypeError):
        pass
    return False


def default_secret_ok(store, h) -> bool:
    """security r2 L3: the hook's current secret sits in the default file (listed and hidden), not a --secret-out path."""
    import hmac
    p = pathlib.Path(os.path.expanduser(SECRET_DIR)) / (h["id"] + ".secret")
    keys = store.keys(h["id"])
    try:
        return (bool(keys) and not p.is_symlink() and p.is_file()
                and hmac.compare_digest(p.read_bytes().rstrip(b"\n"), keys[0]))
    except OSError:
        return False


def peer_pidfd(sock):
    """security r3 M1: the hooks.sock peer as a pidfd (SO_PEERPIDFD, Linux ≥ 6.5); None elsewhere = never the owner."""
    try:
        return sock.getsockopt(socket.SOL_SOCKET, getattr(socket, "SO_PEERPIDFD", 77)) if sys.platform.startswith("linux") else None
    except OSError:
        return None


def _pidfd_alive(fd) -> bool:
    import signal
    try:
        signal.pidfd_send_signal(fd, 0)
        return True
    except (OSError, TypeError, AttributeError):
        return False


def _owner_peer(host, peer, sender) -> bool:
    """R-0081: the forward came from the bound sender unit's own process tree and from no Agent process tree. The walk uses
    the pid number; the peer's pidfd proves afterwards that the number still names that very process (same start time)."""
    from .peer_origin import _stat
    pid, fd = peer if isinstance(peer, tuple) and len(peer) == 2 else (None, None)
    if type(pid) is not int or fd is None or not sender_ok(sender):
        return False
    before = _stat(pathlib.Path(PROC), pid)
    ok = before is not None and caller_in_unit(pid, sender) and _outside_agent(host, pid)
    after = _stat(pathlib.Path(PROC), pid)
    return bool(ok and after is not None and after[1:] == before[1:] and _pidfd_alive(fd))


def owner_card(h: dict, binding: str, sender) -> str:
    n = h["name"]
    return (f"把 Webhook「{n}」登记为主人通道：本机服务 {sender} 用 agentj hook forward 送来、主机验签通过的消息，按「主人经 {n} 发来」"
            "交给主 Agent，可以派单、排队；付费、删除、改凭据、对外发布仍要你在手机上确认。经中继送来的仍是普通 Webhook。"
            "注意：本机能改动或重启这个服务（改它的代码或 unit）、或能在这个服务里运行代码的程序，以及共享模式下读得到密钥的未隔离主 Agent，都能以你的身份说话。改目标、换密钥、改验签方式或撤销后自动失效，要再批一次。\n"
            f"Make webhook 「{n}」 an owner channel: what the local service {sender} sends with agentj hook forward and the host "
            f"verifies reaches the main Agent as your own words via 「{n}」 (dispatch and queueing allowed); payments, deletions, "
            "credential changes and publishing still need your confirmation. Relay deliveries stay ordinary webhooks. A local "
            "program that can change or restart that service (its code or unit) or run code inside it, or an unfenced main Agent in shared mode that "
            "can read the secret, can speak as you. A new target, secret or auth "
            "method, or revoking it, ends this.\n"
            f"Hook {h['id'][:8]} · {h['auth']['kind']} {h['auth'].get('signed', '')} · local forward · sender {sender}\n"
            f"SHA256: {binding}")


def owner_proof_ok(st, text: str, proof, ledger=None) -> bool:
    """workflow_mail.proof_ok for OWNER_TOOL: the signed text is this card on this host, Ed25519 of a device still paired,
    and its stored WebAuthn assertion verifies against that device's current passkey (no live-counter advance)."""
    from . import approval_review, approvals, passkey
    try:
        channel = st.config()["channel"]
        if proof["summary"] != text or proof["channel"] != channel or proof["kind"] not in ("sandbox", "perm"):
            return False
        sk, pk = st.sign_key(proof["device"]), st.passkey_of_device(proof["device"])
        if not sk or not pk:
            return False
        v, env = proof.get("approval_v"), proof.get("envelope")
        if v is None:
            d = approvals.shown_digest(OWNER_TOOL, text)
        elif (type(v) is int and v == 2 and isinstance(env, dict) and env.get("v") == 2 and env.get("channel") == channel
              and env.get("request_id") == proof["rid"] and env.get("action") == OWNER_TOOL and env.get("plan") is None
              and env.get("details") == approval_review.safe_text(text, 24000)
              and env.get("input_sha256") == approvals.input_digest({"summary": text})):
            d = approval_review.digest(env)
        else:
            return False
        if not approvals.verify(sk, wire.unb64u(proof["sig"]), channel, proof["device"], proof["rid"], "allow", d,
                                **({"approval_v": 2} if v == 2 else {})):
            return False
        r = ledger(proof["rid"]) if ledger is not None else None
        if ledger is not None and (not r or r.get("decision") != "allow" or r.get("device") != proof["device"]
                                   or r.get("shown_sha256") != d or approvals.check_record(st, r) != "ok"):
            return False
        f = passkey.approval_fields(proof["fa"])
        if f["id"] != pk["id"]:
            return False
        passkey.verify_assertion({k: pk.get(k) for k in ("alg", "spki", "rp")}, f,
                                 passkey.elevate_challenge(channel, proof["device"], proof["rid"], proof["kind"], proof["rid"], d))
        return True
    except (KeyError, TypeError, ValueError, OSError, AttributeError, passkey.PasskeyError):
        return False


def owner_send(host, send) -> bool:
    """R-0081: `send` came from a registered owner channel and that very registration is still live (busy dispatch,
    owner launch windows, continuation roots re-ask this; a revoked / changed channel takes them with it)."""
    s = provenance.normalize(getattr(send, "source", None))
    svc = getattr(host, "hooks", None)
    return svc is not None and s.get("kind") == "hook" and provenance.owner_intent(s, send) and svc.owner_live(s)


def owner_turn(agent) -> bool:
    send = getattr(agent, "cur_send", None)
    return (send is not None and provenance.owner_channel_turn(agent) == "hook"
            and provenance.turn_source(agent) == provenance.normalize(send.source) and owner_send(getattr(agent, "host", None), send))


def auth_text(keys, n, cert: str) -> str:
    """The hook socket's answer to the relay challenge (§17.2's shape, its own prefix)."""
    import re
    if not isinstance(n, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", n):
        raise ValueError("bad challenge")
    sig = keys.ed.sign(f"agentj-hook-auth-v1\n{keys.mbox}\n{n}".encode())
    return json.dumps({"t": "auth", "x": wire.b64u(keys.x_pub), "pk": wire.b64u(keys.ed_pub), "sig": wire.b64u(sig),
                       "cert": cert}, separators=(",", ":"))


# ------------------------------------------------------------------ CLI side (owner terminal or an Agent, fenced or not)
def sock_paths() -> list[str]:
    out = []
    if os.environ.get(ENV):
        out.append(os.environ[ENV])
    with contextlib.suppress(Exception):
        from .state import State
        out.append(str(State().perm_dir / SOCK_NAME))
    return list(dict.fromkeys(out))


def ask(req: dict, timeout: float = 30) -> dict | None:
    for path in sock_paths():
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            try:
                s.connect(path)
                s.sendall((json.dumps(req, ensure_ascii=False) + "\n").encode())
                buf = b""
                while b"\n" not in buf:
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                return json.loads(buf.split(b"\n", 1)[0])
            except (OSError, ValueError):
                continue
    return None


ROUTES = ("两条路线 / two routes：没有自己的云和域名 → 用托管 Webhook（agentj hook create）；有且需要完全自定义 → 自己搭"
          "（Cloudflare Worker / Lambda），验签后用 agentj hook forward 转进 Agent J。/ No cloud or domain of your own → hosted "
          "hooks; your own cloud and full control → build it, then forward the checked event in.")
HONEST = ("诚实说明 / honest note：托管 Webhook 的请求会在我们的中继内存里以明文经过——我们承诺不看、不存、不记录。"
          "隐私要求高的：发送方能自定义请求就用端到端加密投递（--encrypt），否则用自建路线（自己的 Cloudflare / AWS）。"
          "/ A hosted webhook's request passes through our relay's memory in the clear; we commit not to read, store or log it. "
          "For private data: encrypt end to end (--encrypt) when the sender shapes its own request, or build your own entry.")

WHY = {
    "no_hook": "找不到这个 hook（agentj hook list）/ no such hook",
    "quota_hooks": "已有 20 个生效中的 hook，先撤销不用的（agentj hook list · agentj hook revoke <id>）/ 20 live hooks: revoke one first",
    "quota_resident": "常驻 hook 已有 10 个，先撤销不用的 / 10 resident hooks already",
    "no_grant": "这张派单没有建 hook 的授权（或已用完）：请上级在派单时给 grants.hooks / the order has no hooks grant",
    "resident_needs_owner": "常驻 hook 只能由主人在手机上批准，派单不能建 / resident hooks need the owner's card",
    "bad_target": "目标不对：main · owner · wait · order:<单号> · bot:<id> / bad target",
    "bad_preset": "没有这个预置（agentj hook presets）/ unknown preset",
    "bad_life": "寿命只能是 once · ttl · resident / life is once, ttl or resident",
    "bad_duration": "时长格式：30m · 24h · 7d（一次性最长 7 天，临时最长 30 天）/ duration like 30m, 24h, 7d",
    "bad_auth": "验签参数不对（agentj hook presets 看可选值）/ bad signature settings",
    "bad_header": "请求头名字只能用字母、数字和 - / bad header name",
    "bad_ip": "IP 白名单格式：1.2.3.4 或 1.2.3.0/24，最多 64 条 / bad IP list",
    "bad_secret": "密钥文件内容不对（8–512 个字符；URL 令牌方式不收外来密钥）/ bad secret file",
    "bad_order": "单号格式不对 / bad order id", "not_yours": "这个 hook 不是这张派单建的 / not this order's hook",
    "bad_notify": "通知方式只能是 immediate · digest，单元写成 单元=immediate|digest / notify is immediate or digest",
    "bad_wake": "叫醒规则写成 字段=值1,值2（GitHub 用 --actions opened,closed），最多 32 个值 / a wake rule is field=value1,value2 (GitHub: --actions opened,closed), up to 32 values",
    "too_long": "说明太长（≤ 200 字）/ note too long", "no_delivery": "找不到这条投递 / no such delivery",
    "bad_triage": "分诊：<投递号> continue|ask|spam / triage: <delivery> continue|ask|spam",
    "no_secret": "这个 hook 还没有密钥（Stripe：先 agentj hook rotate <id> --secret-file <whsec 文件>）/ no secret yet",
    "revoked": "这个 hook 已撤销，请新建（agentj hook create）/ this hook was revoked: create a new one",
    "ended": "这个 hook 已过期或已用完，请新建（agentj hook create）/ this hook has expired or was used: create a new one",
    "stopped": "已急停，恢复后再用 / stopped", "pending": "这个 hook 有一张卡在等主人批准，批完再改 / a card is waiting for the owner",
    "e2e_needs_hmac": "端到端加密只配 HMAC 且签 {时间戳}.{原文}（--auth hmac --signed ts.body；Bearer / URL 令牌会在密文旁明文经过；Stripe、GitHub 不能加密）/ --encrypt needs --auth hmac --signed ts.body",
    "not_e2e": "这个 hook 不是端到端加密的（agentj hook update <id> --encrypt）/ not an end-to-end hook",
    "not_approved": "主人没有批准（拒绝或 2 分钟内没确认），密钥没换；要换就再运行一次并请主人当场确认 / not approved, secret unchanged",
    "changed": "批准期间这个 hook 变了，密钥没换，请重新运行 / the hook changed meanwhile; nothing rotated",
    "not_saved": "写盘失败，没有保存成功（磁盘可能满了），处理后再运行一次 / could not save to disk (is it full?): fix that and run it again",
    "not_created": "密钥写不进目标文件，hook 没有建 / could not write the secret file, so no hook was created",
    "create_again": "建到一半时 Agent J 重启了，hook 没有建，请再运行一次 / Agent J restarted meanwhile and no hook was created: run it again",
    "revoke_not_saved": "已停止接收，但撤销还没写进磁盘（磁盘可能满了），还不算完全撤销：能写盘时 Agent J 会自动补写；在那之前重启，它可能恢复 / "
                        "it takes nothing any more, but the revocation is not on disk yet (is it full?): Agent J saves it as soon as it can; a restart before that may bring the hook back",
    "write_failed": "新密钥写不进目标文件，密钥没换 / could not write the new secret; nothing rotated",
    "card_failed": "审批卡发不出去，密钥没换 / the approval card could not be sent; nothing rotated",
    "owner_needs_hmac": "主人通道只配 HMAC 且签 {时间戳}.{原文}（防重放）/ an owner channel needs --auth hmac --signed ts.body",
    "owner_channel_shape": "主人通道要生效中、送到 main、不是一次性的 hook / an owner channel is a live, non-once hook to main",
    "owner_sender": "--sender 要写本机常驻的 systemd 用户服务名（有 unit 文件，不是 run-* / .scope）/ --sender must name a persistent systemd user service with a unit file",
    "owner_needs_default_secret": "主人通道的密钥要在默认位置（创建时别用 --secret-out）/ an owner channel needs its secret in the default file (no --secret-out)",
    "owner_sender_inactive": "--sender 的服务要正在运行（systemctl --user start 它）再登记 / start the --sender service first",
    "owner_sender_unsupported": "这台系统还不能绑定本机发送方，暂不支持主人通道 / owner channels need a bindable local sender (Linux systemd) on this system",
    "owner_turn": "只能在主人本人的回合（手机或本机终端）里登记主人通道 / register an owner channel from the owner's own turn",
    "owner_not_approved": "主人没有用指纹批准，或批准时 hook 变了；没有登记 / not approved with a fingerprint; nothing registered",
    "key_unreadable": "密钥文件读不出来，没发卡 / secret file unreadable; no card",
    "busy": "等这个 hook 的进程太多了（最多 8 个）/ too many waiters on this hook", "gone": "hook 已作废 / the hook has ended", "shape": "参数不对 / bad request",
}


def _why(res: dict) -> str:
    w = res.get("why")
    if w == "application_ingress_unverified":
        from .application_ingress import unverified_detail
        return unverified_detail()
    return WHY.get(w, str(w)) + (f"（{res['detail']}）" if res.get("detail") else "")


def _full_dest(dest: str) -> tuple[str, str]:
    """--secret-out → (its file, the same destination with that file's full path: the host runs in another directory)."""
    kind, _, rest = dest.partition(":")
    path, sep, key = rest.partition("#") if kind == "env" else (rest, "", "")
    path = os.path.abspath(os.path.expanduser(path))
    return path, f"{kind}:{path}{sep}{key}"


def _write_secret(dest: str, value: str, hid: str) -> str:
    """--secret-out: file:<path> (whole file) or env:<file>#KEY (one KEY=value line); 0600, never a symlink, never inside the
    Agent J state directory. → the path written."""
    from .state import state_dir
    dest = dest or f"file:{SECRET_DIR}/{hid}.secret"
    kind, _, rest = dest.partition(":")
    key = None
    if kind == "env":
        rest, _, key = rest.partition("#")
        key = key or "AGENTJ_HOOK_SECRET"
        if not key.replace("_", "").isalnum():
            raise SystemExit("✗ env:<文件>#KEY 的 KEY 只能是变量名 / bad variable name")
    elif kind != "file":
        raise SystemExit("✗ --secret-out 写 file:<路径> 或 env:<文件>#KEY / --secret-out file:<path> or env:<file>#KEY")
    p = pathlib.Path(os.path.expanduser(rest)).absolute()
    sd = os.path.realpath(state_dir())
    real_parent = os.path.realpath(p.parent)
    if real_parent == sd or real_parent.startswith(sd.rstrip(os.sep) + os.sep):
        raise SystemExit("✗ 密钥不能写进 Agent J 的状态目录 / not inside Agent J's state directory")
    d = pathlib.Path(real_parent)
    home = pathlib.Path(os.path.realpath(os.path.expanduser("~")))
    for up in (d, *d.parents):
        if up == home or up == up.parent:       # (a dotfiles repo at ~ itself does not count)
            break
        if (up / ".git").exists():
            raise SystemExit("✗ 密钥不能写进 git 仓库目录（换个位置，如默认的 ~/.local/share/agentj-hooks）/ not inside a git work tree")
    p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if p.is_symlink():
        raise SystemExit("✗ 目标是符号链接 / the destination is a symlink")
    if kind == "env":
        lines = []
        with contextlib.suppress(FileNotFoundError):
            lines = [ln for ln in p.read_text().splitlines() if not ln.startswith(key + "=")]
        data = "\n".join(lines + [f"{key}={value}"]) + "\n"
    else:
        data = value + "\n"
    tmp = p.with_name(f".{p.name}.{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(data)
        os.replace(tmp, p)
    except BaseException:
        hooks.with_suppress_unlink(tmp)       # never leave a secret in a stray file
        raise
    os.chmod(p, 0o600)
    return str(p) + (f"#{key}" if key else "")


class _SecretFile(Exception):
    """The new secret could not be written to the owner's file."""


@contextlib.contextmanager
def _files_whole(paths: list[str]):
    """Files outside the state directory that a change overwrites: when it fails they are put back as they were. The old file
    waits under a second name beside the new one, so putting it back takes no disk space."""
    kept: dict[pathlib.Path, pathlib.Path | None] = {}
    try:
        try:
            for p in map(pathlib.Path, paths):
                if not os.path.lexists(p):
                    kept[p] = None
                elif p.is_file() and not p.is_symlink():      # anything else `_write_secret` refuses to replace
                    old = p.with_name(f".{p.name}.{os.getpid()}.old")
                    hooks.with_suppress_unlink(old)           # left by a crash
                    try:
                        os.link(p, old)
                    except OSError:                           # no hard links here: a private copy
                        with os.fdopen(os.open(old, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                            kept[p] = old
                            f.write(p.read_bytes())
                        shutil.copystat(p, old)
                    kept[p] = old
        except OSError as e:
            kept, spare = {}, kept
            for old in filter(None, spare.values()):
                hooks.with_suppress_unlink(old)
            raise _SecretFile from e
        yield
    except BaseException:
        for p, old in kept.items():
            with contextlib.suppress(OSError):
                p.unlink(missing_ok=True) if old is None else os.replace(old, p)
        raise
    finally:
        for old in filter(None, kept.values()):
            hooks.with_suppress_unlink(old)


def _write_generated(dest: str | None, res: dict, take=None, failed: str = "write_failed") -> dict:
    """The secret (and URL) files of a create or a rotate. With `take`, the secret counts only once they are written: when a file
    or `take` fails, the files are put back and the hook is not made / the old secret is still the one in force. → the answer to
    show, no secret in it."""
    hid = res["hook"]["id"]
    path = _full_dest(dest or f"file:{SECRET_DIR}/{hid}.secret")[0]
    url_file = f"{os.path.dirname(path)}/{hid}.url" if res.get("url_secret") else None
    try:
        with _files_whole([p for p in (path, url_file) if p] if take else []):
            where = _write_secret(dest, res["secret"], hid)
            if url_file:
                _write_secret("file:" + url_file, res["url_secret"], hid)
            if take:
                res = take(hashlib.sha256(res["secret"].encode()).hexdigest())
                if not res.get("ok"):
                    raise _SecretFile
        return {**res, "secret_file": where}
    except (_SecretFile, OSError) as e:
        if not take:
            raise
        if not res.get("ok"):
            return res
        why = getattr(e.__cause__ or e, "strerror", None) if failed == "not_created" else None
        return {"ok": False, "why": failed, **({"detail": why} if why else {})}


def _read_secret(path: str) -> str:
    p = pathlib.Path(os.path.expanduser(path))
    if p.is_symlink() or not p.is_file():
        raise SystemExit("✗ 读不到密钥文件（不存在或是链接）/ secret file missing or a symlink")
    txt = p.read_text().strip()
    if "\n" in txt and "=" in txt.splitlines()[0]:     # an env file: the last KEY=value line
        txt = txt.splitlines()[-1].split("=", 1)[1].strip()
    elif txt.count("=") == 1 and txt.split("=", 1)[0].replace("_", "").isalnum():
        txt = txt.split("=", 1)[1].strip()
    return txt


def _call(req: dict, timeout: float = 30) -> dict:
    res = ask(req, timeout)
    if res is None:
        print("✗ Agent J 现在没在运行（agentj service status）/ Agent J is not running", file=sys.stderr)
        raise SystemExit(5)
    return res


def _skip_text(d: dict) -> str:
    s = d.get("skip") or {}
    return "已按规则跳过 / skipped by rule" + (f"（{s.get('field')}={s.get('value')}）" if s else "")


def _wake_arg(a) -> dict | None:
    """--actions a,b · --wake-on field=a,b → the wake rule (the host checks it); None = not given."""
    if a.actions is None and a.wake_on is None:
        return None
    field, _, values = ("action", "", a.actions) if a.actions is not None else a.wake_on.partition("=")
    return {"field": field, "values": [v for v in values.replace("，", ",").split(",") if v.strip()]}


def _fmt_hook(h: dict) -> str:
    exp = "" if not h.get("expires") else time.strftime(" · 到期 %m-%d %H:%M", time.localtime(h["expires"]))
    last = h.get("last") or {}
    lt = time.strftime("%m-%d %H:%M", time.localtime(last["at"])) + " " + (
        _skip_text({}) if last.get("result") == hooks.SKIPPED else str(last.get("result"))) if last.get("at") else "—"
    state = {"active": "✓", "pending": "… 等主人批准", "used": "· 已用", "revoked": "· 已撤销", "expired": "· 已过期"}.get(
        h["state"], h["state"])
    if h.get("unsaved"):
        state = "· 已撤销，还没写进磁盘 / revoked, not saved yet"
    if h["state"] == "active" and not h.get("enabled", True):
        state = "⏸ 暂停"
    auth = h["auth"]["kind"] if isinstance(h.get("auth"), dict) else h.get("auth")
    mode = (f"端到端加密 / end-to-end encrypted（kid {h['seal']['kid']}）" if h.get("e2e") and h.get("seal")
            else "明文经过中继 / plain through the relay")
    return (f"{state} {h['id'][:8]}  {h['name']}  [{h['preset']} · {h['life']} · {auth} → {h['target']}]{exp}\n"
            f"    {h['url']}\n    {mode}\n    最近：{lt} · 共 {h.get('count') or 0} 条"
            + (f"\n    通知：digest（例行成功进 21:00 摘要）{' · ' + ' '.join(f'{k}={v}' for k, v in (h.get('notify_units') or {}).items()) if h.get('notify_units') else ''}"
               if event_inbox.mode(h) == "digest" else "")
            + (f"\n    只叫醒 / wakes only on：{h['wake']['field']} = {', '.join(h['wake']['values'])}（其余记日志不叫醒 / the rest are only logged）"
               if h.get("wake") else "")
            + (f"\n    主人通道 / owner channel：「{h['owner_channel']}」" if h.get("owner_channel") else ""))


def _seal_lines(h: dict) -> str:
    """What the sender needs for an end-to-end hook: the public key (not a secret) and the header."""
    s = h.get("seal") or {}
    return (f"  投递公钥 / delivery public key（X25519, b64url，可公开）: {s.get('pub')}\n"
            f"  发送方：HPKE 加密 body（{hooks.SEAL_SUITE}，info = \"agentj-hook-seal-v1\\n{h['id']}\"），"
            f"带请求头 {hooks.SEAL_HEADER}: {hooks.SEAL_V}; kid={s.get('kid')}；HMAC 签的是加密前的原文。示例：agentj-hooks 技能 / /docs/webhooks/")


def cmd_hook(a) -> None:
    order = a.order or os.environ.get("AGENTJ_ORDER_ID") or None
    sub = a.hcmd
    if sub == "presets":                   # static: no serve needed
        res = {"ok": True, "presets": hooks.PRESETS}
        if a.json:
            print(json.dumps(res, ensure_ascii=False))
            return
        print(ROUTES + "\n")
        for k, p in res.get("presets", {}).items():
            print(f"  {k:9} {p['life']:8} {p['auth']['kind']:7} → {p['target']:6}  {p['zh']}")
        return
    if sub == "create":
        spec = {}
        if a.file:
            try:
                spec = json.loads(pathlib.Path(a.file).read_text())
            except (OSError, ValueError):
                raise SystemExit("✗ --file 读不到或不是 JSON / --file unreadable or not JSON")
            spec = {k: v for k, v in spec.items() if k not in ("id", "created", "approved", "state")}
        for k in ("preset", "name", "life", "ttl", "target", "note", "notify"):
            if getattr(a, k, None) is not None:
                spec[k] = getattr(a, k)
        auth = dict(spec.get("auth") or {})
        for k, v in (("kind", a.auth), ("header", a.header), ("algo", a.algo), ("encoding", a.encoding), ("prefix", a.prefix),
                     ("signed", a.signed), ("ts_header", a.ts_header), ("id_header", a.id_header)):
            if v is not None:
                auth[k] = v
        if auth:
            spec["auth"] = auth
        if a.ip:
            spec["ip_allow"] = a.ip
        if a.encrypt:
            spec["e2e"] = True
        if _wake_arg(a):
            spec["wake"] = _wake_arg(a)
        req = {"t": "create", "hook": spec, **({"order": order} if order else {})}
        if a.secret_file:
            req["secret"] = _read_secret(a.secret_file)
        res = _call({**req, "hold": True})
        url_secret = bool(res.get("url_secret"))
        if res.get("ok") and res.get("secret"):        # without `held` (a host not restarted since the upgrade) the hook exists already
            res = _write_generated(a.secret_out, res, (lambda tag: _call({**req, "take": tag})) if res.get("held") else None,
                                   "not_created")
        if not res.get("ok"):
            raise SystemExit("✗ " + _why(res))
        h, where = res["hook"], res.get("secret_file")
        if a.json:
            print(json.dumps({"hook": h, "pending": bool(res.get("pending")), "secret_file": where,
                              "secret_source": res.get("secret_source"), "e2e": bool(h.get("e2e")),
                              "honest": HONEST}, ensure_ascii=False))
            return
        print(_fmt_hook(h))
        if h.get("e2e"):
            print(_seal_lines(h))
        if where:
            print(f"  密钥已写入 / secret written to: {where}（0600，不会打印；交给发起方时用 $(cat 路径)）")
            if url_secret:
                print(f"  完整 URL（含令牌）/ full URL with token: {os.path.dirname(where.split('#')[0])}/{h['id']}.url")
        if res.get("secret_source") == "stripe_later":
            print("  Stripe 的签名密钥由 Stripe 生成：在 Stripe 后台建好 endpoint 后，用密钥卡把 whsec_… 存到文件，再运行\n"
                  f"  agentj hook rotate {h['id'][:8]} --secret-file <文件> --grace 0")
        if res.get("pending"):
            print("  常驻 hook：已发审批卡到主人手机，批准后才开始接收 / resident: the owner's approval card was sent")
        print("  " + HONEST)
        return
    if sub == "list":
        res = _call({"t": "list", "all": a.all})
        if a.json:
            print(json.dumps(res, ensure_ascii=False))
            return
        q = res.get("quota") or {}
        print(f"Webhook：今天 {q.get('used', 0)}/{q.get('day_max')} 条 · 连接 {'在线' if res.get('up') else '未连接'}"
              + ("（需要有效的 Agent J 席位）" if (res.get("net") or {}).get("why") == "seat" else ""))
        for h in res.get("hooks", []):
            print(_fmt_hook(h))
        if not res.get("hooks"):
            print("  （还没有 hook：agentj hook create --preset callback …；agentj hook presets 看场景）")
        return
    if sub == "wait":
        t = a.timeout
        secs = 1800 if not t else int(t) if str(t).isdigit() else None
        if secs is None:
            from .hooks import parse_duration
            try:
                secs = parse_duration(t, 1800, WAIT_MAX)
            except Exception:  # noqa: BLE001
                raise SystemExit("✗ " + WHY["bad_duration"]) from None
        res = _call({"t": "wait", "id": a.id, "timeout": secs}, timeout=secs + 15)
        if res.get("ok"):
            print(json.dumps(res, ensure_ascii=False) if a.json else res["text"])
            return
        code = {"timeout": 2, "gone": 3, "stopped": 4}.get(res.get("why"), 1)
        print(("等到超时，没有投递 / timed out" if code == 2 else "✗ " + _why(res)), file=sys.stderr)
        raise SystemExit(code)
    if sub == "triage":
        res = _call({"t": "triage", "delivery": a.delivery, "verdict": a.verdict, "why": a.why or ""})
        if not res.get("ok"):
            raise SystemExit("✗ " + _why(res))
        print("✓ 已记录 / recorded")
        return
    base = {"id": a.id, **({"order": order} if order else {})}
    if sub == "show":
        res = _call({"t": "show", **base})
    elif sub == "logs":
        res = _call({"t": "logs", **base, "limit": a.limit, "show": a.show})
    elif sub == "revoke":
        res = _call({"t": "revoke", **base})
    elif sub == "update":
        u = {}
        for k in ("name", "target", "ttl", "note", "life", "notify"):
            if getattr(a, k, None) is not None:
                u[k] = getattr(a, k)
        if a.notify_unit:
            u["notify_units"] = a.notify_unit
        if a.enable or a.disable:
            u["enabled"] = bool(a.enable)
        if a.ip or a.no_ip:
            u["ip_allow"] = [] if a.no_ip else a.ip
        if a.encrypt or a.no_encrypt:
            u["e2e"] = bool(a.encrypt)
        if a.wake_all or _wake_arg(a):
            u["wake"] = _wake_arg(a)
        res = _call({"t": "update", **base, "set": u}, timeout=300)     # the owner's card stays open ≤ 2 min, as for rotate
    elif sub == "rotate":
        req = {"t": "rotate", **base, "grace": a.grace, **({"enc_key": True} if a.enc_key else {})}
        if a.secret_file:
            req["secret"] = _read_secret(a.secret_file)
        if a.secret_out:                               # a resident hook's file is written by the host, after the owner's card
            req["secret_out"] = _full_dest(a.secret_out)[1]
        print("  （常驻 hook 换密钥要主人在手机上批准，本命令最多等 2 分钟 / a resident hook waits up to 2 min for the owner's card）",
              file=sys.stderr, flush=True)
        res = _call({**req, "hold": True}, timeout=300)
        if res.get("ok") and res.get("secret"):        # without `held` (a host not restarted since the upgrade) it is in force already
            res = _write_generated(a.secret_out, res, (lambda tag: _call({**req, "take": tag})) if res.get("held") else None)
    elif sub == "owner-channel":
        res = _call({"t": "owner", **base, "on": a.state == "on", "sender": a.sender}, timeout=300)
    elif sub == "test":
        body = a.body or ""
        if body.startswith("@"):
            body = pathlib.Path(body[1:]).read_text()[:hooks.BODY_MAX]
        res = _call({"t": "test", **base, "body": body, "via_relay": a.via_relay})
    elif sub == "forward":
        body = a.body or ""
        if body.startswith("@"):
            body = pathlib.Path(body[1:]).read_text()[:hooks.BODY_MAX]
        elif body == "-":
            body = sys.stdin.read(hooks.BODY_MAX + 1)
        heads = dict(x.split(":", 1) for x in (a.header or []) if ":" in x)
        res = _call({"t": "forward", **base, "body": body, "headers": {k.strip(): v.strip() for k, v in heads.items()},
                     "token": a.token or ""})
    else:
        raise SystemExit("用法：agentj hook {create|list|show|update|rotate|revoke|test|logs|wait|triage|forward|presets}")
    res.pop("secret", None)
    res.pop("url_secret", None)
    if a.json:
        print(json.dumps(res, ensure_ascii=False))
        return
    if sub == "test":
        print("公网中继（真实投递，占用配额）/ public relay (real delivery, uses quota)" if a.via_relay else
              "本机直连，未经过中继（不占配额）/ local direct, not through relay (no quota)")
    if not res.get("ok"):
        raise SystemExit("✗ " + (_why(res) if res.get("why") else f"HTTP {res.get('status')} {res.get('answer')}"))
    if res.get("text"):
        print(res["text"])
    elif res.get("hook"):
        print(_fmt_hook(res["hook"]))
        if res.get("pending"):
            print("  已发审批卡到主人手机，批准后生效 / sent to the owner's phone for approval")
        if res.get("secret_file"):
            print(f"  新密钥已写入 / new secret: {res['secret_file']}")
        if res["hook"].get("e2e") and (sub in ("show", "update") or res.get("enc_key")):
            print(_seal_lines(res["hook"]))
    if res.get("deliveries") is not None:
        for d in res["deliveries"]:
            tri = (d.get("triage") or {}).get("v") or ""
            print(f"  {d['id']}  {time.strftime('%m-%d %H:%M:%S', time.localtime(d['at']))}  {d['method']}  {d['bytes']} B  "
                  f"{_skip_text(d) if d['result'] == hooks.SKIPPED else d['result']}  {tri}")
    if "status" in res:
        print(f"✓ HTTP {res['status']} {json.dumps(res.get('answer'), ensure_ascii=False)}")


def _wake_flags(p, update: bool = False) -> None:
    g = p.add_mutually_exclusive_group()
    g.add_argument("--actions", metavar="A,B", help="GitHub 用：只有这些动作叫醒，如 opened,ready_for_review,closed；其余验签后只记日志。没有 action 的事件（如 push）照常叫醒"
                   " / GitHub: wake only on these actions; other deliveries are verified and logged only. Events without an action (push) still wake")
    g.add_argument("--wake-on", dest="wake_on", metavar="FIELD=A,B", help="通用：只有正文 JSON 顶层字段 FIELD 等于其中一个值才叫醒；字段缺失或正文解析不了照常叫醒"
                   " / wake only when this top-level JSON body field equals one of the values; a missing field or unreadable body still wakes")
    if update:
        g.add_argument("--wake-all", dest="wake_all", action="store_true", help="去掉叫醒规则，恢复每条都叫醒 / remove the wake rule")


class _HookParser(argparse.ArgumentParser):
    """A `hook` subcommand. Ids made before 1223 may start with `-`: the first word that is neither an option nor an option's
    value is the id, whatever it starts with. Real options keep their meaning; a mistyped short one stays an error."""

    def parse_known_args(self, args=None, namespace=None):
        args, i = list(sys.argv[1:] if args is None else args), 0
        while i < len(args) and (hit := self._named(args[i])):
            i += 1 if "=" in args[i] or all(x.nargs == 0 for x in hit) else 2
        dashed = args[i] if i < len(args) and any(x.dest == "id" for x in self._actions) else ""
        if not DASHED_ID.fullmatch(dashed):
            return super().parse_known_args(args, namespace)
        args[i] = "id"                       # a stand-in argparse takes for the positional it is
        ns, rest = super().parse_known_args(args, namespace)
        ns.id = dashed
        return ns, rest

    def _named(self, word: str) -> list:
        """The option(s) `word` names, abbreviations included; [] = not an option of this command."""
        name, have = word.partition("=")[0], self._option_string_actions
        if name in have:
            return [have[name]]
        return [v for k, v in have.items() if k.startswith(name)] if len(name) > 2 and name.startswith("--") else []


def add_parser(sub) -> None:
    hk = sub.add_parser("hook", help="Webhook：create · list · show · update · rotate · revoke · test · logs · wait · triage · "
                                     "forward · presets / webhooks", description=ROUTES)
    hs = hk.add_subparsers(dest="hcmd", required=True, parser_class=_HookParser)
    c = hs.add_parser("create", help="建一个 hook（预置见 agentj hook presets）/ create a hook")
    c.add_argument("--preset", choices=sorted(hooks.PRESETS), help="场景预置 / scenario preset")
    c.add_argument("--name", help="名字（≤ 40 字）")
    c.add_argument("--life", choices=hooks.LIFE, help="once 一次性 · ttl 临时 · resident 常驻（要主人手机批准）")
    c.add_argument("--ttl", help="有效期：30m · 24h · 7d（once ≤ 7d，ttl ≤ 30d）")
    c.add_argument("--target", help="送到：main · owner · wait · order:<单号> · bot:<id>")
    c.add_argument("--auth", choices=hooks.AUTH_KINDS, help="验签方式 / signature check")
    c.add_argument("--header", help="签名 / 令牌所在的请求头")
    c.add_argument("--algo", choices=sorted(hooks.ALGOS), help="HMAC 算法")
    c.add_argument("--encoding", choices=("hex", "base64"), help="HMAC 编码")
    c.add_argument("--prefix", help="签名前缀，如 sha256=")
    c.add_argument("--signed", choices=("body", "ts.body"), help="签名内容")
    c.add_argument("--ts-header", dest="ts_header", help="时间戳请求头（ts.body 用）")
    c.add_argument("--id-header", dest="id_header", help="去重用的事件 id 请求头")
    c.add_argument("--ip", action="append", help="来源 IP / CIDR 白名单（可重复）")
    note_help = "给 Agent 的用途和范围提示（≤ 200 字，不含凭据） / purpose and scope for the Agent (up to 200 characters, no secrets)"
    c.add_argument("--note", help=note_help)
    c.add_argument("--notify", choices=("immediate", "digest"), help="immediate：每条都交主 Agent；digest：成功的例行报告进每晚 21:00 摘要，失败、部分完成、要动作的仍即时 / digest: routine successes wait for 21:00")
    _wake_flags(c)
    c.add_argument("--secret-file", dest="secret_file", help="用别人生成的密钥（如 Stripe 的 whsec_…），从这个文件读")
    c.add_argument("--secret-out", dest="secret_out", help=f"生成的密钥写到 file:<路径> 或 env:<文件>#KEY（默认 {SECRET_DIR}/<id>.secret）")
    c.add_argument("--order", help="派单 CEO / sub-agent：给自己的单建（默认读 AGENTJ_ORDER_ID）")
    c.add_argument("--encrypt", action="store_true", help="端到端加密投递：发送方用这个 hook 的公钥加密 body，中继只转发密文"
                   "（只配 --auth hmac，签名默认 ts.body；Stripe / GitHub 不能用）/ end-to-end encrypted delivery")
    c.add_argument("--file", help="hook 定义 JSON（hooks.schema.json），参数覆盖文件")
    c.add_argument("--json", action="store_true")
    li = hs.add_parser("list", help="生效中的 hook、最近投递、今天用量")
    li.add_argument("--all", action="store_true", help="含 7 天内作废的")
    li.add_argument("--json", action="store_true")
    for name, hlp in (("show", "一个 hook 的定义 + 最近 10 条投递"), ("revoke", "立刻作废"),
                      ("test", "按这个 hook 的方式自签一条走一遍（不占额度）"), ("logs", "投递记录"),
                      ("update", "改名字 / 目标 / 有效期 / IP / 开关 / 叫醒规则；放宽常驻要主人批准"), ("rotate", "换密钥（旧的宽限期内仍有效）"),
                      ("forward", "自建入口验签后把事件转进来（本机）")):
        p = hs.add_parser(name, help=hlp)
        p.add_argument("id", help="hook id（前 8 位或名字也行）")
        p.add_argument("--order", help="派单号（默认读 AGENTJ_ORDER_ID）")
        p.add_argument("--json", action="store_true")
        if name == "logs":
            p.add_argument("--limit", type=int, default=20)
            p.add_argument("--show", help="看一条投递原文（包信封）")
        if name in ("test", "forward"):
            p.add_argument("--body", help="载荷文字，@文件 读文件" + ("，- 读标准输入" if name == "forward" else ""))
        if name == "test":
            p.add_argument("--via-relay", action="store_true", help="公网真实投递（占用配额）；默认本机直连")
        if name == "forward":
            p.add_argument("--header", action="append", help="请求头 K: V（可重复；按这个 hook 的验签方式带上签名 / 令牌）")
            p.add_argument("--token", help="URL 令牌方式的令牌")
        if name == "update":
            p.add_argument("--name")
            p.add_argument("--target")
            p.add_argument("--ttl")
            p.add_argument("--note", help=note_help)
            p.add_argument("--notify", choices=("immediate", "digest"), help="immediate：每条都交主 Agent；digest：成功的例行报告进每晚 21:00 摘要，失败、部分完成、要动作的仍即时 / digest: routine successes wait for 21:00")
            p.add_argument("--notify-unit", dest="notify_unit", action="append",
                           help="单元=immediate|digest，可重复，单元= 删掉单独设置 / per-unit override")
            _wake_flags(p, update=True)
            p.add_argument("--life", choices=("resident",), help="改成常驻（要主人手机批准）")
            p.add_argument("--ip", action="append")
            p.add_argument("--no-ip", dest="no_ip", action="store_true", help="去掉 IP 白名单（常驻要批准）")
            g = p.add_mutually_exclusive_group()
            g.add_argument("--enable", action="store_true")
            g.add_argument("--disable", action="store_true")
            e = p.add_mutually_exclusive_group()
            e.add_argument("--encrypt", action="store_true", help="改成端到端加密投递（立即生效）")
            e.add_argument("--no-encrypt", dest="no_encrypt", action="store_true", help="改回明文经过中继（常驻要批准）")
        if name == "rotate":
            p.add_argument("--grace", default="24h", help="旧密钥宽限：0 · 1h · 24h · 7d（默认 24h）")
            p.add_argument("--secret-file", dest="secret_file", help="换成别人生成的新密钥（如 Stripe）")
            p.add_argument("--secret-out", dest="secret_out", help="新密钥写到哪（同 create）")
            p.add_argument("--enc-key", dest="enc_key", action="store_true",
                           help="换端到端加密的投递密钥对（新公钥要交给发送方；旧私钥宽限期内仍能解密）")
    oc = hs.add_parser("owner-channel", help="把自建入口登记为主人通道（on 要主人手机指纹批准；off 立即生效）/ owner channel")
    oc.add_argument("id", help="hook id（前 8 位或名字也行）")
    oc.add_argument("state", choices=("on", "off"), help="on 登记（主人手机指纹卡）· off 撤销 / on: fingerprint card · off: revoke")
    oc.add_argument("--sender", help="on 必填：会调 agentj hook forward 的本机 systemd 用户服务，如 x-chat-bot.service / on: the local systemd user service that runs forward")
    oc.add_argument("--json", action="store_true")
    w = hs.add_parser("wait", help="挂起等这个 hook 的下一条投递（退出码 0 有 · 2 超时 · 3 已作废 · 4 急停）")
    w.add_argument("id")
    w.add_argument("--timeout", default="30m", help="最长等多久：90s · 30m · 24h（默认 30m）")
    w.add_argument("--json", action="store_true")
    t = hs.add_parser("triage", help="记录主 Agent 的分诊结论")
    t.add_argument("delivery", help="投递号 d…")
    t.add_argument("verdict", choices=("continue", "ask", "spam"))
    t.add_argument("--why", help="一句话理由")
    pr = hs.add_parser("presets", help="场景预置与默认值")
    pr.add_argument("--json", action="store_true")
    for p in (li, w, t, pr, oc):
        p.set_defaults(order=None)
    hk.set_defaults(fn=cmd_hook)
