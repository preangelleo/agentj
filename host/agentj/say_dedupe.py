"""vr-0322: one phone, the same words again within a few minutes under a NEW sid, after the first copy's say_res was
late (the host took >= LATE s to answer it, or its event loop stalled right after) = a re-send of a message whose answer
never reached the page (its wait is 30 s), not a second message. The Agent gets it once; the page is told it was
delivered to the turn it already has. Answers that went out on time keep every sid its own message; short words
("继续", "好") always go through. Memory only, per device, never persisted."""
from __future__ import annotations

import hashlib
import json
import time

WINDOW = 300        # seconds after the first copy was taken
MIN_CHARS = 20      # shorter words are never folded
LATE = 10           # seconds from frame to say_res that make the page's answer uncertain
REACH = 30          # a loop stall this soon after a say_res may have held it past the page's wait
KEEP = 8            # remembered messages per device


def key(text: str, reply_to=None, excerpt=None, more=None) -> str | None:
    words = text.strip()
    if len(words) < MIN_CHARS:
        return None
    raw = json.dumps([words, reply_to, excerpt, more], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def _book(host) -> dict:
    book = getattr(host, "_say_dedupe", None)
    if book is None:
        book = host._say_dedupe = {}
    return book


def earlier(host, device: str, k: str | None, now: float | None = None) -> int | None:
    """The page turn of the same words from this device, taken within WINDOW and answered late, else None."""
    if k is None:
        return None
    now = time.monotonic() if now is None else now
    for row in _book(host).get(device, ()):
        if row[0] == k and now - row[2] <= WINDOW and row[3]:
            return row[1]
    return None


def remember(host, device: str, k: str | None, turn, started: float, now: float | None = None) -> None:
    if k is None or type(turn) is not int:
        return
    now = time.monotonic() if now is None else now
    rows = [r for r in _book(host).get(device, ()) if now - r[2] <= WINDOW and r[0] != k]
    _book(host)[device] = (rows + [[k, turn, now, now - started >= LATE]])[-KEEP:]


def stalled(host, seconds: float, now: float | None = None) -> None:
    """The event loop just stalled `seconds`: say_res posted shortly before it may have reached the page too late."""
    now = time.monotonic() if now is None else now
    for rows in _book(host).values():
        for row in rows:
            if row[2] >= now - seconds - REACH:
                row[3] = True
