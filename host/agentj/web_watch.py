"""Owner-registered public webpage checks. Only fingerprints and host notices outlive a response."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
from html.parser import HTMLParser
import http.client
import ipaddress
import json
import os
import re
import secrets
import socket
import stat
import sys
import threading
import time
import unicodedata
from urllib.parse import parse_qsl, urljoin, urlsplit, urlunsplit

from .seat_api.callbacks import public_address

BODY_MAX = 512 * 1024
STATE_MAX = 64 * 1024
MAX_RULES = 12
REDIRECTS = 4
TIMEOUT = 10
FAILURE_COUNT = 3
FAILURE_WINDOW = 86400
NAME = re.compile(r"[a-z0-9][a-z0-9_.-]{0,47}")
LOGIN_PARAM = re.compile(
    r"(?:^|[._-])(?:token|secret|credential|signature|password|passwd|session|authorization|api[_-]?key|auth)(?:$|[._-])",
    re.I,
)
IGNORED = {"head", "script", "style", "noscript", "template", "svg", "iframe"}
BLOCK = set("address article aside blockquote br caption dd div dl dt footer form h1 h2 h3 h4 h5 h6 header hr li main "
            "nav ol p pre section table td th tr ul".split())
VOID = set("area base br col embed hr img input link meta param source track wbr".split())


class FetchError(ValueError):
    """A public reason code. Never put upstream data or URLs in exception text."""


def target_url(value):
    from .privacy import owner_text
    if (not isinstance(value, str) or not value or len(value) > 2048 or not value.isascii()
            or any(ord(ch) < 33 or ord(ch) == 127 for ch in value) or "\\" in value):
        raise FetchError("public_http_url_required")
    try:
        target = urlsplit(value)
        expected = {"http": 80, "https": 443}.get(target.scheme)
        params = parse_qsl(target.query, keep_blank_values=True, max_num_fields=64)
        if (not expected or not target.hostname or target.username is not None or target.password is not None
                or target.fragment or target.port not in (None, expected)
                or owner_text(value, mask_access_codes=True) != value
                or any(LOGIN_PARAM.search(key) or key.lower() in {"code", "accesskey", "accesstoken"} for key, _ in params)):
            raise FetchError("public_http_url_required")
    except ValueError:
        raise FetchError("public_http_url_required") from None
    host = target.hostname.rstrip(".")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if "." not in host or host.endswith((".local", ".localhost", ".internal", ".lan", ".home.arpa")):
            raise FetchError("public_address_required") from None
    else:
        if not public_address(str(address)):
            raise FetchError("public_address_required")
    return target


class ReadableText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden_tag = None
        self.hidden_depth = 0

    def handle_starttag(self, tag, attrs):
        if self.hidden_tag is not None:
            if tag == self.hidden_tag:
                self.hidden_depth += 1
        elif tag not in VOID and (tag in IGNORED or any(k == "hidden" for k, _ in attrs)):
            self.hidden_tag, self.hidden_depth = tag, 1
        elif tag in BLOCK:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if self.hidden_tag is not None:
            if tag == self.hidden_tag:
                self.hidden_depth -= 1
                if not self.hidden_depth:
                    self.hidden_tag = None
        elif tag in BLOCK:
            self.parts.append(" ")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_data(self, text):
        if self.hidden_tag is None:
            self.parts.append(text)


def fingerprint(body, content_type, charset):
    try:
        text = body.decode(charset or "utf-8-sig", errors="replace")
    except (LookupError, UnicodeError):
        raise FetchError("unsupported_text") from None
    if content_type != "text/plain":
        html = ReadableText()
        html.feed(text)
        html.close()
        text = "".join(html.parts)
    normalized = " ".join(unicodedata.normalize("NFC", text).split())
    return hashlib.sha256(normalized.encode()).hexdigest()


def _connect(target, address, timeout):
    if target.scheme == "https":
        from .jcards_cal_sync import pinned
        return pinned(target.hostname, address, timeout=timeout)
    conn = http.client.HTTPConnection(target.hostname, 80, timeout=timeout)
    conn._create_connection = lambda _server, *args: socket.create_connection((address, 80), *args)
    return conn


def _time_left(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise FetchError("timeout")
    return left


def _shutdown(sock):
    with contextlib.suppress(OSError):
        sock.shutdown(socket.SHUT_RDWR)


def fetch(url, *, resolver=socket.getaddrinfo, connection=_connect):
    """Read anonymous public text with all hops pinned. No environment proxies, redirects with credentials, or subresources."""
    deadline = time.monotonic() + TIMEOUT
    for hop in range(REDIRECTS + 1):
        target = target_url(url)
        try:
            answers = resolver(target.hostname, target.port or (443 if target.scheme == "https" else 80),
                               type=socket.SOCK_STREAM)
        except (OSError, UnicodeError):
            raise FetchError("dns") from None
        addresses = [row[4][0] for row in answers]
        if not addresses or not all(public_address(address) for address in addresses):
            raise FetchError("public_address_required")
        conn = connection(target, addresses[0], _time_left(deadline))
        alarm = None
        try:
            conn.connect()
            alarm = threading.Timer(_time_left(deadline), _shutdown, [conn.sock])
            alarm.daemon = True
            alarm.start()
            path = urlunsplit(("", "", target.path or "/", target.query, ""))
            conn.request("GET", path, headers={"Accept": "text/html, application/xhtml+xml, text/plain",
                                              "Accept-Encoding": "identity", "User-Agent": "AgentJ-WebWatch/1"})
            with conn.getresponse() as response:
                if response.status in (301, 302, 303, 307, 308):
                    location = response.getheader("Location")
                    if not location or hop == REDIRECTS:
                        raise FetchError("redirect_limit")
                    if any(ord(ch) < 33 or ord(ch) == 127 for ch in location):
                        raise FetchError("public_http_url_required")
                    url = urljoin(url, location)
                    if target.scheme == "https" and target_url(url).scheme != "https":
                        raise FetchError("https_downgrade")
                    continue
                if response.status != 200:
                    raise FetchError(f"http_{response.status}")
                media = response.headers.get_content_type()
                if not response.getheader("Content-Type") or media not in ("text/html", "application/xhtml+xml", "text/plain"):
                    raise FetchError("unsupported_text")
                if response.getheader("Content-Encoding", "identity").lower() != "identity":
                    raise FetchError("unsupported_encoding")
                body = response.read(BODY_MAX + 1)
                _time_left(deadline)
                if len(body) > BODY_MAX:
                    raise FetchError("body_too_large")
                return fingerprint(body, media, response.headers.get_content_charset())
        except TimeoutError:
            raise FetchError("timeout") from None
        except (OSError, http.client.HTTPException):
            _time_left(deadline)
            raise FetchError("network") from None
        finally:
            if alarm is not None:
                alarm.cancel()
            conn.close()


class WebWatch:
    def __init__(self, host, *, fetcher=fetch):
        self.host = host
        self.path = host.st.root / "web-watch.json"
        self.fetcher = fetcher
        self.rows = None
        self.lock = asyncio.Lock()
        self.tick_lock = asyncio.Lock()
        self.fetch_task = None
        self.failed_event = None

    async def _load(self):
        if self.rows is None:
            self.rows = await asyncio.to_thread(self._read)
        return self.rows

    def _read(self):
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
        except FileNotFoundError:
            return {}
        with os.fdopen(fd, "rb") as reader:
            if not stat.S_ISREG(os.fstat(reader.fileno()).st_mode):
                raise ValueError("invalid_watch_state")
            raw = reader.read(STATE_MAX + 1)
        if len(raw) > STATE_MAX:
            raise ValueError("invalid_watch_state")
        rows = json.loads(raw)
        if not isinstance(rows, dict) or len(rows) > MAX_RULES or not all(isinstance(v, dict) for v in rows.values()):
            raise ValueError("invalid_watch_state")
        return rows

    async def _save(self, rows):
        raw = json.dumps(rows, ensure_ascii=True, separators=(",", ":")).encode()
        await asyncio.to_thread(self.host.st.write_private, self.path, raw)
        self.rows = rows

    async def command(self, req, now=None, *, allowed=lambda: True):
        now = time.time() if now is None else now
        async with self.lock:
            if not allowed():
                return {"ok": False, "why": "owner_turn_required"}
            rows = await self._load()
            if not allowed():
                return {"ok": False, "why": "owner_turn_required"}
            op, name = req.get("op"), req.get("name")
            if op == "list":
                return {"ok": True, "rules": [{"name": key, **{k: row.get(k) for k in
                        ("url", "enabled", "minutes", "next_at", "last_ok", "last_checked", "why", "failures")}}
                        for key, row in sorted(rows.items())]}
            if not isinstance(name, str) or not NAME.fullmatch(name):
                return {"ok": False, "why": "invalid_watch_name"}
            row = rows.get(name)
            rows = rows.copy()
            if op == "add":
                if row is not None or len(rows) >= MAX_RULES:
                    return {"ok": False, "why": "already_exists" if row is not None else "too_many_watches"}
                minutes = req.get("minutes")
                if type(minutes) is not int or not 5 <= minutes <= 1440:
                    return {"ok": False, "why": "interval_5_to_1440_minutes"}
                url = req.get("url")
                target_url(url)
                rows[name] = {"url": url, "enabled": True, "minutes": minutes, "next_at": now,
                              "last_ok": None, "digest": None, "why": None, "failures": 0,
                              "failure_notice_at": None, "pending": None}
            elif op in ("pause", "resume", "remove"):
                if row is None:
                    return {"ok": False, "why": "not_found"}
                if op == "remove":
                    del rows[name]
                elif row["enabled"] != (op == "resume"):
                    rows[name] = {**row, "enabled": op == "resume", "next_at": now, "pending": None}
            else:
                return {"ok": False, "why": "invalid_watch_operation"}
            await self._save(rows)
            return {"ok": True}

    def _available(self):
        from .notify import enabled
        return not self.host.stopped() and enabled(self.host.preferences)

    async def _sample(self, url):
        self.fetch_task = asyncio.create_task(asyncio.to_thread(self.fetcher, url))
        try:
            return await asyncio.wait_for(asyncio.shield(self.fetch_task), TIMEOUT), None
        except FetchError as exc:
            return None, str(exc)
        except TimeoutError:
            # The resolver can outlive our wait on some systems. No second network
            # worker starts until this one ends; its late value cannot change state.
            self.fetch_task.add_done_callback(_settle_fetch)
            return None, "timeout"

    async def tick(self, now=None):
        from .heartbeat_check import quiet
        now = time.time() if now is None else now
        async with self.tick_lock:
            if not self._available():
                return
            async with self.lock:
                rows = await self._load()
                for name, row in rows.items():
                    if row["enabled"] and row.get("pending") and not quiet(self.host.preferences, now):
                        await self._deliver(name)
                        return
                if self.fetch_task is not None and not self.fetch_task.done():
                    return
                item = min(((name, row) for name, row in rows.items()
                            if row["enabled"] and not row.get("pending") and row["next_at"] <= now),
                           key=lambda item: item[1]["next_at"], default=None)
            if item is None:
                return
            name, row = item
            digest, why = await self._sample(row["url"])
            async with self.lock:
                if self.rows.get(name) is not row or not self._available():
                    return
                pending = None
                changed = {**row, "next_at": now + row["minutes"] * 60, "last_checked": now, "why": why}
                if why:
                    changed["failures"] += 1
                    last = row.get("failure_notice_at")
                    if changed["failures"] >= FAILURE_COUNT and (last is None or now - last >= FAILURE_WINDOW):
                        pending = "failure"
                        changed["failure_notice_at"] = now
                else:
                    changed.update(last_ok=now, digest=digest, failures=0)
                    if row["digest"] is not None and digest != row["digest"]:
                        pending = "change"
                if pending:
                    changed["pending"] = {"id": secrets.token_hex(12), "kind": pending}
                await self._save({**self.rows, name: changed})
                if pending and not quiet(self.host.preferences, now):
                    await self._deliver(name)

    async def _deliver(self, name):
        from .notify import Limiter, RATE_ALL
        if not self._available():
            return
        row = self.rows[name]
        pending = row["pending"]
        ident = pending["id"]
        host = self.host
        prior = next((page for page in reversed(host.hist.turns.values())
                      if page["src"].get("watch_event") == ident), None)
        limiter = getattr(host, "notify_limiter", None)
        if limiter is None:
            limiter = host.notify_limiter = Limiter()
        if prior is None:
            if not limiter.take("*", RATE_ALL):
                return
            if not host.hist.on:  # memory-only history cannot deduplicate an interrupted delivery after restart
                await self.acknowledge(name)
                if not self._available():
                    return
            text = message(host.lang, name, pending["kind"], row["why"])
            host.hist_add({"k": "sys", "text": "", "watch_event": ident}, text, "done")
            if not host.hist.last_write_ok:
                self.failed_event = ident
                return
        elif self.failed_event == ident:
            host.hist_update(prior["id"], text=prior["reply"]["text"])
            if not host.hist.last_write_ok:
                return
            self.failed_event = None
        if host.hist.on or prior is not None:
            await self.acknowledge(name)
        if prior is None and self._available():
            host.push_notify("reply")

    async def acknowledge(self, name):
        await self._save({**self.rows, name: {**self.rows[name], "pending": None}})

    async def loop(self):
        from .heartbeat import TICK
        while True:
            await asyncio.sleep(TICK)
            try:
                await self.tick()
            except (OSError, ValueError, KeyError, TypeError):
                self.host.st.log("web_watch_state_unavailable")


def _settle_fetch(task):
    with contextlib.suppress(Exception, asyncio.CancelledError):
        task.result()


def message(lang, name, kind, why):
    if kind == "change":
        return (f"网页监看「{name}」发现页面可读内容有变化。" if lang == "zh"
                else f"Page watch “{name}” detected a change in the page text.")
    return (f"网页监看「{name}」连续取样失败。原因：{why}。可运行 agentj heartbeat watch list 查看。"
            if lang == "zh" else f"Page watch “{name}” is failing ({why}). Check agentj heartbeat watch list.")


def owner(host):
    from . import application_ingress, provenance
    actor = application_ingress.actor(host)
    return (actor == "terminal" or actor == "native"
            and provenance.owner_turn_contract(host.agent) == "direct_owner_turn"
            or actor == "task_local" and provenance.same_owner_turn(host.agent))


async def handle(host, req, writer):
    from . import application_ingress
    from .shared_hook import peer_pid

    pid, uid = peer_pid(writer.get_extra_info("socket"))
    with application_ingress.native(host, writer, req, pid, uid):
        try:
            return await host.heartbeat.watch.command(req, allowed=lambda: owner(host))
        except FetchError as exc:
            return {"ok": False, "why": str(exc)}
        except (OSError, ValueError):
            return {"ok": False, "why": "watch_state_unavailable"}


def add_parser(commands):
    parser = commands.add_parser("watch", help="监看公开网页的内容变化 / watch public webpages for changes")
    ops = parser.add_subparsers(dest="watch_op", required=True)
    add = ops.add_parser("add", help="新增并开始监看 / add and start a watch")
    add.add_argument("watch_name", metavar="NAME")
    add.add_argument("url", metavar="URL")
    add.add_argument("--every", type=int, default=30, metavar="MINUTES", help="5–1440 分钟 / minutes (default 30)")
    ops.add_parser("list", help="查看监看状态 / show watch status").add_argument("--json", action="store_true")
    for op, explanation in (("pause", "暂停 / pause"), ("resume", "恢复 / resume"), ("remove", "删除 / remove")):
        ops.add_parser(op, help=explanation).add_argument("watch_name", metavar="NAME")


def cli(args):
    from .heartbeat import ask
    req = {"op": "web_watch", "watch_op": args.watch_op}
    if args.watch_op != "list":
        req["name"] = args.watch_name
    if args.watch_op == "add":
        req.update(url=args.url, minutes=args.every)
    res = ask(req)
    if res is None:
        sys.exit("Agent J 主机未运行 / Agent J host is not running")
    if not res.get("ok"):
        sys.exit("网页监看操作失败 / Page watch failed: " + str(res.get("why")))
    if args.watch_op != "list":
        print("网页监看已更新 / Page watch updated")
        return
    if args.json:
        print(json.dumps(res["rules"], ensure_ascii=False))
        return
    if not res["rules"]:
        print("没有网页监看 / No page watches")
    for row in res["rules"]:
        status = ("暂停 / paused" if not row["enabled"] else row["why"] or
                  ("正常 / checking" if row["last_ok"] is not None else "待首次取样 / awaiting first sample"))
        print(f'{row["name"]} · {row["url"]} · {row["minutes"]} min · {status}')
