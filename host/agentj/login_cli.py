"""ADR-0311-cli-login: validate and draw sign-in challenges supplied on stdin."""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import os
import re
import select
import time
from collections import deque
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode

MAX_INPUT = 64 * 1024
STDIN_TIMEOUT = 10
MAX_EXPIRY = 15 * 60
REQUEST_LIMIT = 6
REQUEST_WINDOW = 10 * 60
PREAUTH_LIMIT = 6  # attempts per second per kernel peer PID
PREAUTH_GLOBAL_LIMIT = 12
HISTORY_LIMIT = 64
HISTORY_WINDOW = 20 * 60
OUTER = "https://api.amemv.com/ucenter_web/app/aweme/scan_login/index/douyin_scan_code_login/cn/app/index.html"
INNER = "https://api.amemv.com/passport/open/scan_user_code/"
PARAMS = {"_pia_": "1", "hide_nav_bar": "1", "loader_name": "forest", "qr_source_aid": "1090048"}
CODE = re.compile(r"[0-9a-z]{32}")
EXPIRY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:[.,][0-9]+)?"
                    r"(?:Z|[+-](?:[01][0-9]|2[0-3]):?[0-5][0-9])")

CHALLENGE_MSG = {
    "not_pending": "扫码请求不是待扫码状态。/ The challenge is not pending.",
    "bad_qr_url": "扫码地址不符合抖音的官方扫码登录格式。/ The URL does not match Douyin's official scan-login format.",
    "bad_expiry": "扫码请求的有效期无效或已过期。/ The challenge expiry is invalid or has passed.",
    "render_failed": "无法生成二维码。/ Could not draw the QR code.",
}

SITES = {
    "douyin-open-cli": {
        "title": {"zh": "抖音开放 CLI", "en": "Douyin Open CLI"},
        "copy": {
            "zh": {
                "kicker": "抖音会显示要授权的权限，看清再同意。",
                "warning": "Agent J 无法核实这次授权给的是哪台电脑，扫码可能会授权给另一台电脑。只在你刚让 Agent 登录抖音时才扫。",
                "consent": "扫码会授予全部默认权限。撤销入口在抖音「设置 → 授权管理」。"
                           "关闭卡片不会撤销抖音的扫码请求。",
                "check": "我扫好了",
                "expired": "请让广场包申请新的二维码。",
            },
            "en": {
                "kicker": "Review the permissions shown in Douyin before approving.",
                "warning": "Agent J cannot verify which computer gets access. Scanning could authorize another computer. "
                           "Only scan if you just asked your Agent to sign in to Douyin.",
                "consent": "Scanning grants every default scope. Revoke access in Douyin under Settings → Authorization management. "
                           "Closing the card does not revoke the code at Douyin.",
                "check": "I scanned it",
                "expired": "Ask the package for a new QR code.",
            },
        },
    },
}


class ChallengeError(ValueError):
    pass


def spec(site) -> dict | None:
    return SITES.get(site) if isinstance(site, str) else None


def read_stdin(fd: int) -> str:
    deadline = time.monotonic() + STDIN_TIMEOUT
    raw = bytearray()
    while len(raw) <= MAX_INPUT:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            raise ChallengeError("stdin_timeout")
        chunk = os.read(fd, MAX_INPUT + 1 - len(raw))
        if not chunk:
            return raw.decode("utf-8")
        raw.extend(chunk)
    raise ChallengeError("bad_input")


def _reject_constant(_value):
    raise ValueError("non-JSON constant")


def parse_envelope(raw: str) -> dict:
    try:
        if not isinstance(raw, str) or len(raw) > MAX_INPUT or len(raw.encode("utf-8")) > MAX_INPUT:
            raise ValueError
        envelope = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        raise ChallengeError("bad_input") from None
    data = envelope.get("data") if isinstance(envelope, dict) else None
    if not isinstance(data, dict):
        raise ChallengeError("bad_input")
    if data.get("status") != "pending":
        raise ChallengeError("not_pending")
    return data


def _user_code(url) -> str:
    """Match both literal endpoints and return the validated code."""
    if (not isinstance(url, str) or len(url) > 2048 or not url.startswith(OUTER + "?")
            or not all("!" <= ch <= "~" for ch in url) or "#" in url):
        raise ChallengeError("bad_qr_url")
    try:
        fields = parse_qsl(url[len(OUTER) + 1:], keep_blank_values=True, strict_parsing=True,
                           errors="strict", max_num_fields=len(PARAMS) + 1)
    except ValueError:
        raise ChallengeError("bad_qr_url") from None
    query = dict(fields)
    inner = query.pop("verification_uri", "")
    prefix = INNER + "?user_code="
    code = inner.removeprefix(prefix)
    if (len(fields) != len(PARAMS) + 1 or query != PARAMS
            or not inner.startswith(prefix) or not CODE.fullmatch(code)):
        raise ChallengeError("bad_qr_url")
    return code


def challenge(raw: str, now: dt.datetime, history=None) -> tuple[str, float, bytes]:
    data = parse_envelope(raw)
    code = _user_code(data.get("verification_url"))
    digest = hashlib.sha256(code.encode("ascii")).digest()
    seen = history.get(digest) if history else None
    if seen is not None and seen.outcome is not None:
        raise ChallengeError("challenge_reused")
    expiry = data.get("expires_at")
    if isinstance(expiry, str) and EXPIRY.fullmatch(expiry):
        try:
            left = (dt.datetime.fromisoformat(expiry) - now).total_seconds()
            if 0 < left <= MAX_EXPIRY:
                inner = INNER + "?" + urlencode({"user_code": code})
                url = OUTER + "?" + urlencode({**PARAMS, "verification_uri": inner})
                return url, left, digest
        except (ValueError, OverflowError):
            pass
    raise ChallengeError("bad_expiry")


@dataclass
class SeenChallenge:
    first_seen: float
    expiry: float
    outcome: str | None = None


class Requests:
    """Per-Host CLI admission state, with challenge digests kept only in memory."""

    def __init__(self):
        self.history: dict[bytes, SeenChallenge] = {}
        self.recent: deque[float] = deque()
        self.preauth_second = -1
        self.preauth_counts: dict[int | None, int] = {}

    def begin_preauth(self, peer: int | None) -> bool:
        second = int(time.monotonic())
        if second != self.preauth_second:
            self.preauth_second = second
            self.preauth_counts.clear()
        count = self.preauth_counts.get(peer, 0)
        if count >= PREAUTH_LIMIT or sum(self.preauth_counts.values()) >= PREAUTH_GLOBAL_LIMIT:
            return False
        self.preauth_counts[peer] = count + 1
        return True

    def take_slot(self, now: float) -> bool:
        while self.recent and self.recent[0] <= now - REQUEST_WINDOW:
            self.recent.popleft()
        if len(self.recent) >= REQUEST_LIMIT:
            return False
        self.recent.append(now)
        return True

    def accept(self, raw: str, now: float, wall: dt.datetime) -> tuple[str, float, SeenChallenge]:
        while self.history:
            oldest = next(iter(self.history))
            if self.history[oldest].first_seen > now - HISTORY_WINDOW:
                break
            self.history.pop(oldest)
        url, left, digest = challenge(raw, wall, self.history)
        expiry = now + left
        seen = self.history.get(digest)
        if seen is None:
            if len(self.history) >= HISTORY_LIMIT:
                self.history.pop(next(iter(self.history)))
            seen = self.history[digest] = SeenChallenge(now, expiry)
        expiry = min(expiry, seen.expiry)
        if expiry <= now:
            raise ChallengeError("bad_expiry")
        return url, expiry, seen


def render(url: str) -> bytes:
    import segno
    buf = io.BytesIO()
    segno.make(url, micro=False).save(buf, kind="png", scale=6, border=4)
    return buf.getvalue()
